#!/usr/bin/env python3
"""業務プロジェクトごとの状況の文書（ppm-business）。

Registry の業務プロジェクトの表（`.claude/db/business_registry.py init` で作る）を読み、業務プロジェクト1件ごとに、
その下の案件（Layer）の表の Markdown と、変化を判定する指紋を出す。既定は読むだけ。--write のときだけ文書を書く:
- 書くのは「今の状況」の business_status.md（上書き）と、その月の初回だけ YYYY-MM_business_status.md（上書きしない）
- 書くのは前回から変わった業務プロジェクトだけ（--force で全部）。フォルダが無ければ作る
- 同じ名前のファイルがあっても、先頭に指紋の行が無ければ（この道具が作ったものでなければ）書き換えない
- AI の要約は --summaries <JSON>（{business_uid: 要約の文}）で受け取る。要約の無い業務プロジェクトは書かない
  （--allow-no-summary で表だけ書く）
- Registry・intent・backlog・TODO の一覧には、--write でも書かない

置き場: `<business_dir>/<Program>/projects/<業務プロジェクト>/business_status.md`。business_dir は設定
`.ai-plc/config.yaml` の `portfolio.business_dir`（ルートからの相対パス）。書いていなければ、`Stock/programs` が
あるときだけそこを使う。どちらも無ければ、読むことはできるが --write は案内だけ出して何も書かない。
Registry・業務プロジェクトの表が無いときも、案内を出して終わる（終了コード 0）。

    python3 .claude/skills/ppm-business/business_status.py              # Program ごとの件数の一覧
    python3 .claude/skills/ppm-business/business_status.py --json       # 業務プロジェクトごとの全部
    python3 .claude/skills/ppm-business/business_status.py --check      # 書ける環境か（終業の手順が使う。読むだけ）
    python3 .claude/skills/ppm-business/business_status.py --program <Program> --business <名前か UID> --json

決め事:
- 案件は business_project_links の confirmed な primary で1つの業務プロジェクトに入る。primary の無い案件は「未分類」
- cancelled は外す。completed は Registry の updated_at が 30 日以内のものだけ「最近終わった」に出す（古い完了は件数だけ）
- 私用の業務プロジェクト（Program の read_domain か、業務プロジェクトの visibility が private）では、目的と次の一手を
  空にし、要約は件数と期限だけの定型文にする。仕事の業務プロジェクトの中でも、intent の classification.affiliation が
  private の案件（その下の案件も）は、次の一手を空にする
- 文書がリンクなら書かない（リンク先の、リポジトリの外のファイルを書き換えないため）
- 指紋には時刻を入れない（何も変わらない日は同じ値）
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True

try:
    import yaml
except ImportError:  # main が案内を出して止まる
    yaml = None

HERE = Path(__file__).resolve().parent
DEFAULT_DIR = "Stock/programs"
STATUS_FILE = "business_status.md"
FINGERPRINT_RE = re.compile(r"<!--\s*business_status_fingerprint:\s*([0-9a-f]{16})\s*-->")
RECENT_DAYS = 30
NEXT_ACTION_MAX = 80
PURPOSE_MAX = 80
DONE = {"completed", "done"}
CANCELLED = {"cancelled", "dropped"}
NOT_RUNNING = {"paused", "deferred"}
LAYER_BASES = ("Flow", ".ai-plc/projects")
SKIP_DIRS = {"Documents", "Context", "Agents", "Runtime", "Production", "Sheets", "node_modules"}
SCOPE_LINE_RE = re.compile(r"^scope_id:\s*[\"']?([^\s\"'#]+)[\"']?\s*(?:#.*)?$", re.M)
NO_TABLES = ("業務プロジェクトの表がまだ無いので、何もしない（使うときは `python3 .claude/db/business_registry.py init` で作り、"
             "Program と業務プロジェクトを足して案件をつなぐ）")
NO_DIR = (f"文書の置き場が決まっていないので、何も書いていない（`.ai-plc/config.yaml` に `portfolio: {{business_dir: <置き場>}}` を書くか、"
          f"`{DEFAULT_DIR}/` を用意する）")


def load_sibling(skill: str, filename: str, modname: str):
    """隣のスキルの部品を読む（配布の形 core/skills/… と導入先 .claude/skills/…・.cursor/skills/… の両方）。"""
    if modname in sys.modules:
        return sys.modules[modname]
    cands = [HERE.parent / skill / filename]
    cands += [Path.cwd() / d / "skills" / skill / filename for d in (".claude", ".cursor")]
    for f in cands:
        if f.is_file():
            return _load(f, modname)
    raise ImportError(f"{skill}/{filename} が見つかりません")


def _load(path: Path, modname: str):
    spec = importlib.util.spec_from_file_location(modname, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[modname] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        del sys.modules[modname]
        raise
    return mod


def business_folder(name: str, root: Path | None = None) -> str:
    """業務プロジェクトの名前 → フォルダ名（business_registry.py と同じ規則）。フォルダにできなければ ValueError。"""
    if "aiplc_business_registry" not in sys.modules:
        base = root or Path.cwd()
        for d in (HERE.parents[1] / "db", base / ".claude" / "db", base / ".cursor" / "db"):
            if (d / "business_registry.py").is_file():
                _load(d / "business_registry.py", "aiplc_business_registry")
                break
        else:
            raise ImportError("db/business_registry.py が見つかりません")
    try:
        return sys.modules["aiplc_business_registry"].business_folder(name)
    except RuntimeError as exc:
        raise ValueError("bad_folder_name") from exc


# ---------- Registry（読むだけ） ----------

def open_registry(db, root: Path):
    """(読み取り専用の接続 or None, 案内 or None)。業務プロジェクトの表が無い DB も None。"""
    ip = load_sibling("ppm-todo", "inflight_programs.py", "ppm_inflight_programs")
    path = db or ip.default_db(root)
    if not path or not Path(path).is_file():
        return None, "Registry がまだ無いので、何もしない"
    con, _ = ip.open_ro(path, root)
    if con is None:
        raise ValueError(f"Registry を読めません: {path}")
    if not ip.business_tables_present(con):
        con.close()
        return None, NO_TABLES
    return con, None


def read_registry(con: sqlite3.Connection) -> dict:
    programs = {(r["workspace_id"], r["program_uid"]): dict(r) for r in con.execute(
        "SELECT program_uid, workspace_id, definition_key, display_name, read_domain FROM programs WHERE state='active'")}
    has_visibility = any(r[1] == "visibility" for r in con.execute("PRAGMA table_info(business_projects)"))
    business: dict = {}
    for r in con.execute(
        "SELECT b.business_uid, b.workspace_id, b.display_name, b.purpose, m.program_uid,"
        f" {'b.visibility' if has_visibility else 'NULL'} AS visibility"
        " FROM business_projects b"
        " LEFT JOIN program_memberships m ON m.workspace_id=b.workspace_id AND m.business_uid=b.business_uid"
        "  AND m.target_kind='business_project' AND m.state='confirmed'"
        " WHERE b.state='active' ORDER BY b.display_name, m.program_uid"
    ):
        business.setdefault((r["workspace_id"], r["business_uid"]), dict(r))
    retired = {(r["workspace_id"], r["business_uid"]) for r in con.execute(
        "SELECT workspace_id, business_uid FROM business_projects WHERE state<>'active'")}
    projects = [dict(r) for r in con.execute(
        "SELECT id, workspace_id, scope_id, name, status, deadline, top_page_url, updated_at FROM projects"
        " WHERE status <> 'cancelled' ORDER BY scope_id")]
    primary = {(r["workspace_id"], r["project_id"]): r["business_uid"] for r in con.execute(
        "SELECT workspace_id, project_id, business_uid FROM business_project_links"
        " WHERE relation_type='primary' AND state='confirmed'")}
    return {"programs": programs, "business": business, "projects": projects, "primary": primary, "retired": retired}


# ---------- Layer（読むだけ） ----------

def _yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value or "").strip()[:10])
    except ValueError:
        return None


def layer_index(root: Path) -> dict:
    """scope_id → Layer のパス（子の Layer も含む。Documents などの中の写しは除く）。同じ scope_id が2つ以上なら None。"""
    index: dict = {}
    stack = [root / b for b in LAYER_BASES if (root / b).is_dir()]
    while stack:
        d = stack.pop()
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if e.name not in SKIP_DIRS and not e.name.startswith(".") and not e.is_symlink():
                    stack.append(e)
            elif e.name == "intent.yaml":
                try:
                    m = SCOPE_LINE_RE.search(e.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
                if m:
                    index[m.group(1)] = None if m.group(1) in index else e.parent.relative_to(root).as_posix()
    return index


def locate_layer(root: Path, top_page_url, scope_id: str, index: dict) -> str | None:
    url = str(top_page_url or "").strip().rstrip("/")
    if url and "://" not in url and not Path(url).is_absolute() and ".." not in Path(url).parts \
            and (root / url / "intent.yaml").is_file():
        return url
    return index.get(scope_id)


def private_layer(root: Path, layer: str) -> bool:
    """intent の affiliation が private の Layer か、その下の Layer。"""
    for d in [layer, *(p.as_posix() for p in Path(layer).parents)]:
        found = _yaml(root / d / "intent.yaml").get("classification")
        if isinstance(found, dict) and str(found.get("affiliation") or "").strip().lower() == "private":
            return True
    return False


def build_row(project: dict, root: Path, private: bool, today: date, index: dict) -> dict:
    sid = project["scope_id"]
    layer = locate_layer(root, project.get("top_page_url"), sid, index)
    private = private or bool(layer and private_layer(root, layer))
    intent = _yaml(root / layer / "intent.yaml") if layer else {}
    backlog = _yaml(root / layer / "backlog.yaml") if layer else {}
    tasks = [t for t in backlog["tasks"] if isinstance(t, dict)] if isinstance(backlog.get("tasks"), list) else []
    normal = [t for t in tasks if not t.get("recurrence")]
    status = str(intent.get("status") or project.get("status") or "").strip().lower() or "不明"
    deadline = _date(intent.get("deadline")) or _date(project.get("deadline"))
    summary = backlog.get("summary") if isinstance(backlog.get("summary"), dict) else {}
    left = sum(1 for t in normal if str(t.get("status") or "").strip().lower() not in DONE | CANCELLED)
    return {
        "scope_id": sid,
        "name": " ".join(str(intent.get("display_name") or project.get("name") or sid).split()),
        "status": status,
        "layer": layer,
        "layer_note": None if layer else ("duplicate_layers" if sid in index else "no_layer"),
        "remaining": left if layer else None,
        "total": len(normal) if layer else None,
        "recurring": len(tasks) - len(normal),
        "deadline": deadline.isoformat() if deadline else None,
        "overdue": bool(deadline and deadline < today and status not in DONE | NOT_RUNNING),
        "next_action": "" if private else " ".join(str(summary.get("next_action") or "").split())[:NEXT_ACTION_MAX],
        "updated_at": project.get("updated_at"),
    }


# ---------- フォルダ ----------

def documents_dir(root: Path) -> str | None:
    """文書の置き場（ルートからの相対パス）。設定 → Stock/programs があればそこ → None。
    置き場か、設定した置き場の途中が、在るのにフォルダでない（ファイル・切れたリンクなど）ときは ValueError。"""
    given = load_sibling("ppm-apply", "ppm_apply.py", "ppm_apply").portfolio_setting(root, "business_dir")
    base = Path(given or DEFAULT_DIR)
    for part in ([base, *base.parents] if given else [base]):
        if os.path.lexists(root / part) and not (root / part).is_dir():
            raise ValueError(f"文書の置き場 {part.as_posix()} がフォルダではない（ファイルか、切れたリンク）。フォルダにするか、"
                             "`.ai-plc/config.yaml` の `portfolio.business_dir` を別の場所にする")
    return given or (DEFAULT_DIR if (root / DEFAULT_DIR).is_dir() else None)


def _match_dir(parent: Path, name: str) -> tuple[str, bool]:
    """(使うフォルダ名, 作る必要があるか)。NFC にそろえて比べ、完全一致 → 大文字小文字だけ違う1つ → 作る。"""
    try:
        names = {unicodedata.normalize("NFC", p.name) for p in parent.iterdir() if p.is_dir()}
    except OSError:
        names = set()
    if name in names:
        return name, False
    same = [n for n in names if n.casefold() == name.casefold()]
    if len(same) > 1:
        raise ValueError("ambiguous_folder")
    return (same[0], False) if same else (name, True)


def place(root: Path, base: str, program: dict | None, business_name: str) -> dict:
    """文書のパスと、作るフォルダ。置けないときは skipped_reason。"""
    out = {"rel_path": None, "program_folder": None, "create_program_folder": False, "folder": None,
           "create_business_folder": False, "skipped_reason": None}
    if program is None:
        return dict(out, skipped_reason="no_program")
    what = "program"
    try:
        key = program["definition_key"] or program["display_name"] or ""
        pf, create_p = _match_dir(root / base, business_folder(key.split(":", 1)[-1], root))
        what = "business"
        bf, create_b = _match_dir(root / base / pf / "projects", business_folder(business_name, root))
    except ValueError as exc:
        if str(exc) == "ambiguous_folder":
            return dict(out, skipped_reason=f"ambiguous_{what}_folder")
        return dict(out, skipped_reason=f"bad_{what}_name（フォルダ名にできない名前）")
    return dict(out, rel_path=f"{base}/{pf}/projects/{bf}/{STATUS_FILE}", program_folder=pf, create_program_folder=create_p,
                folder=bf, create_business_folder=create_b)


def read_fingerprint(doc: Path) -> str | None:
    try:
        m = FINGERPRINT_RE.match(doc.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return m.group(1) if m else None


def fingerprint(entry: dict) -> str:
    """文書に出す値だけで作る（時刻は入れない。期限切れの判定は入れる）。"""
    rows = [[r[k] for k in ("scope_id", "name", "status", "layer_note", "remaining", "total", "recurring", "deadline",
                            "overdue", "next_action")] for r in entry["rows"]]
    c = entry["counts"]
    payload = [entry["business_name"], entry["program"], entry["purpose"], rows,
               [[r["scope_id"], r["name"]] for r in entry["recent_done"]], c["old_done"], c["someday"]]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


# ---------- 文書 ----------

def _cell(text) -> str:
    return str(text if text is not None else "").replace("|", "／").replace("\n", " ")


def render(entry: dict) -> str:
    """案件の節の Markdown（要約は入れない）。"""
    c = entry["counts"]
    lines = [f"- 目的: {_cell(entry['purpose'])}"] if entry["purpose"] else []
    lines += [f"- 進行中の案件 {c['active']} 件・残り Task {c['remaining']}・期限切れ {c['overdue']} 件・最近終わった {c['recent_done']} 件"
              f"（{RECENT_DAYS} 日より前の完了 {c['old_done']} 件は数だけ）" + (f"・いつかやる {c['someday']} 件" if c["someday"] else ""), ""]
    if entry["rows"]:
        lines += ["| 案件 | 状態 | 残り Task | 期限 | 次の一手 |", "| --- | --- | --- | --- | --- |"]
        for r in entry["rows"]:
            if r["remaining"] is None:
                rem = "Layer が2つ以上" if r["layer_note"] == "duplicate_layers" else "Layer 不明"
            else:
                rem = f"{r['remaining']}/{r['total']}" + (f"（運用 {r['recurring']}）" if r["recurring"] else "")
            due = (r["deadline"] or "—") + ("（期限切れ）" if r["overdue"] else "")
            lines.append(f"| {_cell(r['name'])}（{r['scope_id']}） | {_cell(r['status'])} | {rem} | {due} | {_cell(r['next_action']) or '—'} |")
    else:
        lines.append("進行中の案件はありません。")
    lines.append("")
    if entry["recent_done"]:
        lines += ["最近終わった案件:", ""] + [f"- {_cell(r['name'])}（{r['scope_id']}）" for r in entry["recent_done"]] + [""]
    return "\n".join(lines)


def private_summary(entry: dict) -> str:
    """私用の業務プロジェクトの要約は、AI の文を使わず件数と期限だけの定型文にする（中身の言葉を出さない）。"""
    c = entry["counts"]
    dates = sorted(r["deadline"] for r in entry["rows"] if r["deadline"] and not r["overdue"])
    near = f"・いちばん近い期限 {dates[0]}" if dates else ""
    return f"進行中 {c['active']} 件・期限切れ {c['overdue']} 件・最近終わった {c['recent_done']} 件{near}（私用のため件数と期限だけ）"


def render_document(entry: dict, summary: str | None, generated_at: str) -> str:
    """文書の全文。先頭は指紋の行（次回の変化の判定と、この道具が作った印）。"""
    text = private_summary(entry) if entry["private"] else (summary or "").strip()
    return "\n".join([
        f"<!-- business_status_fingerprint: {entry['fingerprint']} -->",
        f"> 🏷️ **Project:** {entry['business_name']}（{entry['program']}） / **Type:** status / **Context:** "
        "業務プロジェクトの下の案件の状況（ppm-business が作る。手で直さない）",
        "",
        f"- 更新: {generated_at}（変わったときだけ更新。正本は各案件の intent・backlog と Registry）",
        "", "### いまの様子", "", text or "（要約なし。表だけ）", "", "### 案件", "", entry["markdown"],
    ]).rstrip("\n") + "\n"


# ---------- まとめ ----------

def build(con: sqlite3.Connection, root: Path, today: date, base: str = DEFAULT_DIR,
          program_name: str | None = None, business: str | None = None) -> dict:
    reg = read_registry(con)
    index = layer_index(root)
    buckets: dict = {}
    unclassified, in_retired = [], 0
    for p in reg["projects"]:
        key = (p["workspace_id"], reg["primary"].get((p["workspace_id"], p["id"])))
        if key in reg["business"]:
            buckets.setdefault(key, []).append(p)
        elif key in reg["retired"] and p["status"] in DONE:  # 終えた業務プロジェクトの終わった案件は、未分類ではない
            in_retired += 1
        else:
            unclassified.append(p["scope_id"])

    entries, intent_cancelled = [], 0
    for key, biz in sorted(reg["business"].items(), key=lambda kv: (kv[1]["program_uid"] or "", kv[1]["display_name"])):
        prog = reg["programs"].get((key[0], biz["program_uid"]))
        private = bool(prog and prog["read_domain"] == "private") or biz["visibility"] == "private"
        rows = [build_row(p, root, private, today, index) for p in buckets.get(key, [])]
        intent_cancelled += sum(1 for r in rows if r["status"] in CANCELLED)
        rows = [r for r in rows if r["status"] not in CANCELLED]
        someday = [r for r in rows if r["status"] == "planned" and r["scope_id"].startswith("S-") and not r["layer"]]
        active = [r for r in rows if r["status"] not in DONE and r not in someday]
        done = [r for r in rows if r["status"] in DONE]
        recent = [r for r in done if (_date(r["updated_at"]) or date.min) >= today - timedelta(days=RECENT_DAYS)]
        active.sort(key=lambda r: (not r["overdue"], r["deadline"] or "9999", r["scope_id"]))
        entry = {
            "program": prog["display_name"] if prog else "（Program なし）", "program_uid": biz["program_uid"],
            "business_uid": biz["business_uid"], "business_name": biz["display_name"],
            "purpose": None if private else (" ".join(str(biz["purpose"] or "").split())[:PURPOSE_MAX] or None),
            "private": private,
            "counts": {"active": len(active), "remaining": sum(r["remaining"] or 0 for r in active),
                       "layer_unknown": sum(1 for r in active if r["remaining"] is None),
                       "overdue": sum(1 for r in active if r["overdue"]), "recent_done": len(recent),
                       "old_done": len(done) - len(recent), "someday": len(someday)},
            "rows": active, "recent_done": recent, **place(root, base, prog, biz["display_name"]),
        }
        entry["markdown"] = render(entry)
        entry["fingerprint"] = fingerprint(entry)
        entries.append(entry)

    by_path: dict = {}
    for e in entries:
        if e["rel_path"]:
            by_path.setdefault(e["rel_path"].casefold(), []).append(e)
    for same in by_path.values():
        if len(same) > 1:  # 2つの業務プロジェクトが同じフォルダになる → どちらも書かない（交互の上書きを防ぐ）
            for e in same:
                e.update(skipped_reason="same_folder: " + "・".join(x["business_name"] for x in same), rel_path=None,
                         create_program_folder=False, create_business_folder=False)
    for e in entries:
        doc = root / e["rel_path"] if e["rel_path"] else None
        e["previous_fingerprint"] = read_fingerprint(doc) if doc else None
        if doc and doc.is_symlink():
            e["skipped_reason"] = f"link（{e['rel_path']} がリンクなので書かない。ふつうのファイルにするか、リンクを外す）"
        elif doc and doc.exists() and e["previous_fingerprint"] is None:
            e["skipped_reason"] = f"not_ours（{e['rel_path']} は、この道具が作った文書ではない。名前を変えるか移す）"
        e["changed"] = e["skipped_reason"] is None and e["previous_fingerprint"] != e["fingerprint"]
    # 絞り込みは同じフォルダの判定の後（相手が絞りの外にいても重なりを見落とさない）
    want = unicodedata.normalize("NFC", business) if business else None
    entries = [e for e in entries if (not program_name or e["program"] == program_name)
               and (not want or want in (e["business_uid"], unicodedata.normalize("NFC", e["business_name"])))]
    return {
        "available": True, "generated_for": today.isoformat(), "business": entries, "unclassified": sorted(unclassified),
        "totals": {
            "projects": len(reg["projects"]), "in_business": sum(len(v) for v in buckets.values()),
            "unclassified": len(unclassified), "in_retired": in_retired, "intent_only_cancelled": intent_cancelled,
            "business": len(entries), "changed": sum(1 for e in entries if e["changed"]),
            "layer_unknown": sum(e["counts"]["layer_unknown"] for e in entries),
        },
    }


def write_documents(result: dict, root: Path, summaries: dict, today: date, generated_at: str,
                    force: bool = False, allow_no_summary: bool = False) -> list[dict]:
    """変わった業務プロジェクトの文書を書く。書いたもの・飛ばしたものを1件ずつ返す。"""
    out = []
    for e in result["business"]:
        uid, summary = e["business_uid"], summaries.get(e["business_uid"])
        if e["skipped_reason"]:
            out.append({"business_uid": uid, "action": "skipped", "reason": e["skipped_reason"]})
        elif not (e["changed"] or force):
            out.append({"business_uid": uid, "action": "unchanged"})
        elif not (summary or allow_no_summary or e["private"]):
            out.append({"business_uid": uid, "action": "skipped", "reason": "no_summary"})
        else:
            doc = root / e["rel_path"]
            doc.parent.mkdir(parents=True, exist_ok=True)
            text = render_document(e, summary, generated_at)
            doc.write_text(text, encoding="utf-8")
            paths = [e["rel_path"]]
            monthly = doc.with_name(f"{today:%Y-%m}_{STATUS_FILE}")
            if monthly.is_symlink():
                out.append({"business_uid": uid, "action": "skipped", "reason": "monthly_link",
                            "path": monthly.relative_to(root).as_posix()})
            elif not monthly.exists():
                monthly.write_text(text, encoding="utf-8")
                paths.append(monthly.relative_to(root).as_posix())
            out.append({"business_uid": uid, "action": "written", "paths": paths})
    return out


def format_summary(result: dict) -> str:
    t = result["totals"]
    lines = [f"業務プロジェクト {t['business']} 件（前回から変わった {t['changed']} 件）・案件 {t['projects']} 件"
             f"（業務プロジェクトに入る {t['in_business']}・未分類 {t['unclassified']}"
             + (f"・終えた業務プロジェクトで終わった {t['in_retired']}" if t["in_retired"] else "") + "）"]
    lines += [f"飛ばす: {e['business_name']}（{e['skipped_reason']}）" for e in result["business"] if e["skipped_reason"]]
    if t["intent_only_cancelled"]:
        lines.append(f"intent だけが中止で外した案件: {t['intent_only_cancelled']} 件（/ppm-audit で食い違いを見る）")
    if t["layer_unknown"]:
        lines.append(f"Layer を見つけられない進行中の案件: {t['layer_unknown']} 件（残り Task は数えていない）")
    by_prog: dict = {}
    for e in result["business"]:
        by_prog.setdefault(e["program"], []).append(e["counts"])
    lines += [f"- {prog}: 業務プロジェクト {len(cs)}・進行中の案件 {sum(c['active'] for c in cs)}・期限切れ {sum(c['overdue'] for c in cs)}"
              for prog, cs in by_prog.items()]
    names = {e["business_uid"]: e["business_name"] for e in result["business"]}
    for w in result.get("written", []):
        if w["action"] == "written":
            lines.append("書いた: " + "、".join(w["paths"]))
        elif w.get("reason") == "no_summary":
            lines.append(f"要約が無いので書かなかった: {names[w['business_uid']]}")
        elif w.get("reason") == "monthly_link":
            lines.append(f"月の版がリンクなので書かなかった: {w['path']}")
    if result.get("message"):
        lines.append(result["message"])
    return "\n".join(lines) + "\n"


def read_summaries(path: str | None) -> dict:
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"要約の JSON を読めません（{type(exc).__name__}）") from exc
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("要約の JSON は {business_uid: 文（文字列）} の形にしてください")
    return data


def check(db, root: Path) -> dict:
    """文書を書ける環境か（業務プロジェクトの表があり、置き場が決まっている）。何も書かない。"""
    base = documents_dir(root)   # 設定の誤りは、Registry の有無より先に分かるようにする（ほかの入口と同じ順）
    con, note = open_registry(db, root)
    if con is None:
        return {"ready": False, "reason": note}
    con.close()
    return {"ready": base is not None, "reason": None if base else NO_DIR, "business_dir": base}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="業務プロジェクトごとの状況の文書（既定は読むだけ）")
    ap.add_argument("--root", default=None, help="リポジトリのルート（既定は導入先のリポジトリか今のフォルダ）")
    ap.add_argument("--db", default=None, help="Registry の DB（読むだけ。既定は共通の関数で決める）")
    ap.add_argument("--program", help="Program の表示名で絞る")
    ap.add_argument("--business", help="業務プロジェクトの UID か表示名（完全一致）で絞る")
    ap.add_argument("--today", help="YYYY-MM-DD（試験用）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--check", action="store_true",
                    help="文書を書ける環境かだけを JSON で返す（終了コード 0＝書ける／1＝条件がそろっていない／2＝設定の誤り）。何も書かない")
    ap.add_argument("--write", action="store_true", help="変わった業務プロジェクトの文書を書く")
    ap.add_argument("--summaries", help="AI の要約の JSON（{business_uid: 文}）")
    ap.add_argument("--force", action="store_true", help="変わっていなくても書く")
    ap.add_argument("--allow-no-summary", action="store_true", help="要約の無い業務プロジェクトも表だけで書く")
    a = ap.parse_args(argv)
    if yaml is None:
        print("[ERROR] この道具は PyYAML を使います（pip install pyyaml）", file=sys.stderr)
        return 2
    now = datetime.now().astimezone()
    try:
        today = date.fromisoformat(a.today) if a.today else now.date()
        root = load_sibling("ppm", "ppm_files.py", "ppm_files").find_root(a.root)
        if a.check:
            found = check(a.db, root)
            print(json.dumps(found, ensure_ascii=False))
            return 0 if found["ready"] else 1
        summaries = read_summaries(a.summaries)
        base = documents_dir(root)
        con, note = open_registry(a.db, root)
        if con is None:
            print(json.dumps({"available": False, "message": note, "business": []}, ensure_ascii=False, indent=2) if a.json else note)
            return 0
        try:
            result = build(con, root, today, base or DEFAULT_DIR, a.program, a.business)
        finally:
            con.close()
        for uid in sorted(set(summaries) - {e["business_uid"] for e in result["business"]}):
            print(f"[WARN] 要約の JSON に、対象に無い UID がある: {uid}", file=sys.stderr)
        if (a.program or a.business) and not result["business"]:
            print("[WARN] 絞り込みに当たる業務プロジェクトが無い（名前は完全一致。一覧は --json の program・business_name）", file=sys.stderr)
        if a.write and base is None:
            result.update(written=[], message=NO_DIR)
        elif a.write:
            result["written"] = write_documents(result, root, summaries, today, now.strftime("%Y-%m-%d %H:%M %Z"),
                                                a.force, a.allow_no_summary)
    except (ImportError, OSError, ValueError, sqlite3.Error) as exc:
        if a.check:
            print(json.dumps({"ready": False, "reason": str(exc)}, ensure_ascii=False))
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(format_summary(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
