#!/usr/bin/env python3
"""ppm-apply: ポートフォリオ層の下書き → 本人の OK → 正本への反映。

正本の置き場は、設定 `.ai-plc/config.yaml` の `portfolio.dir`（リポジトリのルートからの相対パス）で決める。
書いていなければ、案内を1行出して終わる（何も書かない・終了コード 0）。

  <portfolio.dir>/index/YYYY-MM-DD_work_portfolio_index.md          仕事の全体像（版を足す）
  <portfolio.dir>/rules/YYYY-MM-DD_work_portfolio_update_rules.md   更新ルール（版を足す）
  <portfolio.dir>/decisions.md                                      決めごと（末尾に足す）

下書きは日のフォルダ（設定 `ppm.day_dir`。既定は Flow/YYYYMM/YYYY-MM-DD）の portfolio_drafts/<draft_id>.md に
1件1ファイルで置く。

  new        下書きを1件作る（正本には書かない）
  list       判定待ちの下書きを一覧にする（書かない）
  template   承認ファイルのひな形を出す（書かない。採用・却下は本人が選ぶ）
  plan       承認ファイルで何がどこに入るかを見せる（書かない）
  apply      承認された下書きだけを正本に入れる（--yes のときだけ書く）
  latest     今の正本の版（全体像・更新ルール・決めごと）のパスを出す（書かない）

終了コード: 0＝できた・予定どおり・設定が無いので案内だけ、2＝止まった（理由を出す）
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True

try:
    import yaml
except ImportError:  # main が案内を出して止まる
    yaml = None

HERE = Path(__file__).resolve().parent
TARGETS = ("index", "rules", "decisions")
OPERATIONS = ("new_version", "append", "rewrite_candidate")
IMMUTABLE = ("draft_id", "created_at", "target", "operation", "base", "base_sha256", "author", "evidence")
SUFFIX = {"index": "_work_portfolio_index", "rules": "_work_portfolio_update_rules"}
VERSION_RE = {t: re.compile(rf"^(\d{{4}}-\d{{2}}-\d{{2}}){s}(?:_v([1-9]\d*))?\.md$") for t, s in SUFFIX.items()}
ASOF_RE = re.compile(r"^\*\*確認日時:\*\*\s*([^\s（(]+)", re.M)
FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)
DRAFTS = "portfolio_drafts"
DECISIONS_HEAD = "# 決めごと\n\n"
UNSET = ("仕事の全体像の置き場が設定されていないので、何もしない（使うときは `.ai-plc/config.yaml` に "
         "`portfolio: {dir: <置き場>}` を書く。例: Stock/portfolio）")


class Stop(Exception):
    """書かずに止まる理由。"""


def load_sibling(skill: str, filename: str, modname: str):
    """隣のスキルの部品を読む（配布の形 core/skills/… と導入先 .claude/skills/…・.cursor/skills/… の両方）。"""
    if modname in sys.modules:
        return sys.modules[modname]
    cands = [HERE.parent / skill / filename]
    cands += [Path.cwd() / d / "skills" / skill / filename for d in (".claude", ".cursor")]
    for f in cands:
        if f.is_file():
            spec = importlib.util.spec_from_file_location(modname, f)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[modname] = mod
            try:
                spec.loader.exec_module(mod)
            except BaseException:
                del sys.modules[modname]
                raise
            return mod
    raise ImportError(f"{skill}/{filename} が見つかりません")


def ppm_files():
    return load_sibling("ppm", "ppm_files.py", "ppm_files")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now_local(value: str | None) -> datetime:
    dt = datetime.fromisoformat(value) if value else datetime.now()
    return (dt if dt.tzinfo else dt.astimezone()).replace(microsecond=0)


# ---------- 設定 ----------

def portfolio_setting(root: Path, key: str) -> str | None:
    """設定 `portfolio.<key>`（ルートからの相対パス）。書いていなければ None。形が違えば ValueError。"""
    path = Path(root) / ".ai-plc" / "config.yaml"
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"{path} を YAML として読めません（{type(exc).__name__}）") from exc
    section = data.get("portfolio") if isinstance(data, dict) else None
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ValueError(f"{path}: portfolio は mapping にしてください")
    value = section.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path}: portfolio.{key} は空でない文字列にしてください（今の値: {value!r}）")
    try:
        rel = ppm_files().check_inside_path(value, f"portfolio.{key}")
    except ValueError as exc:
        raise ValueError(str(exc).replace("ppm.portfolio.", "portfolio.")) from None
    rel = os.path.normpath(rel.replace("\\", "/"))
    if rel == ".":
        raise ValueError(f"{path}: portfolio.{key} はリポジトリのルートそのものにできません")
    return rel


class Ctx:
    """リポジトリのルート・日次の設定・正本の置き場。home が None なら設定なし。"""

    def __init__(self, root=None, db=None):
        self.root, self.cfg = ppm_files().context(root)
        home = portfolio_setting(self.root, "dir")
        self.home = self.root / home if home else None
        self.db = db

    def rel(self, p: Path | None) -> str | None:
        return None if p is None else p.relative_to(self.root).as_posix()


# ---------- 正本の「今の版」 ----------

def asof(text: str) -> datetime:
    found = ASOF_RE.findall(text)
    if len(found) != 1:
        raise Stop("本文の **確認日時:** がちょうど1件ではありません")
    try:
        dt = datetime.fromisoformat(found[0].replace("Z", "+00:00"))
    except ValueError:
        raise Stop("**確認日時:** を日時として読めません") from None
    if dt.tzinfo is None:
        raise Stop("**確認日時:** にタイムゾーンがありません")
    return dt


def versions(ctx: Ctx, target: str) -> list[tuple[str, int, Path]]:
    """index・rules の版（日付, 版番号, パス）。名前の形が違う版があれば止まる（黙って古い版を選ばない）。"""
    out = []
    folder = ctx.home / target
    if folder.is_dir():
        for p in sorted(folder.glob(f"*{SUFFIX[target]}*.md")):
            m = VERSION_RE[target].fullmatch(p.name)
            if not m:
                raise Stop(f"版の名前の形が違うファイルがあります: {ctx.rel(p)}")
            out.append((m.group(1), int(m.group(2) or 1), p))
    return out


def latest_index(ctx: Ctx) -> Path | None:
    """確認日時が最大の版（ファイル名の日付や更新時刻では選ばない）。"""
    cands = [(asof(p.read_text(encoding="utf-8")), day, n, p) for day, n, p in versions(ctx, "index")]
    if not cands:
        return None
    top = max(c[0] for c in cands)
    newest = [c for c in cands if c[0] == top]
    if len({c[1] for c in newest}) > 1:
        raise Stop("同じ確認日時の全体像が、違う日付の名前で2つ以上あります")
    return max(newest, key=lambda c: c[2])[3]


def latest_rules(ctx: Ctx) -> Path | None:
    cands = versions(ctx, "rules")
    return max(cands)[2] if cands else None


def current_base(ctx: Ctx, target: str) -> Path | None:
    if target == "index":
        return latest_index(ctx)
    if target == "rules":
        return latest_rules(ctx)
    p = ctx.home / "decisions.md"
    return p if p.is_file() else None


def base_state(ctx: Ctx, target: str) -> tuple[str | None, str | None]:
    p = current_base(ctx, target)
    return ctx.rel(p), (sha(p.read_bytes()) if p else None)


# ---------- 下書き ----------

def split(text: str) -> tuple[dict, str]:
    m = FM_RE.match(text)
    if not m:
        raise Stop("下書きの先頭に --- で囲んだ項目がありません")
    meta = yaml.safe_load(m.group(1)) or {}
    if not isinstance(meta, dict):
        raise Stop("下書きの先頭の項目を読めません")
    return meta, text[m.end():]


def content_hash(meta: dict, body: str) -> str:
    """status・applied_at・applied_to は入れない（反映の印を書いても変わらない）。"""
    fixed = {k: meta.get(k) for k in IMMUTABLE}
    return sha((json.dumps(fixed, ensure_ascii=False, sort_keys=True, default=str) + "\n" + body).encode("utf-8"))


def read_draft(path: Path) -> tuple[dict, str, str]:
    meta, body = split(path.read_text(encoding="utf-8"))
    missing = [k for k in IMMUTABLE + ("status",) if k not in meta]
    if missing:
        raise Stop(f"{path.name}: 項目が足りません（{', '.join(missing)}）")
    if meta["target"] not in TARGETS or meta["operation"] not in OPERATIONS:
        raise Stop(f"{path.name}: target か operation の値が違います")
    if not re.fullmatch(r"\d{8}-\d{6}-[A-Za-z0-9_-]+-[0-9a-f]{4}", str(meta["draft_id"])):
        raise Stop(f"{path.name}: draft_id の形が違います")
    if meta["draft_id"] != path.stem:
        raise Stop(f"{path.name}: draft_id とファイル名が違います")
    return meta, body, content_hash(meta, body)


def created_at(meta: dict) -> datetime:
    value = meta["created_at"]
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        raise Stop("下書きの created_at を日時として読めません") from None
    return dt if dt.tzinfo else dt.astimezone()


def all_drafts(ctx: Ctx) -> list[Path]:
    """日のフォルダの形（ppm.day_dir）に当たる場所の portfolio_drafts/*.md。"""
    digits = {"{YYYYMM}": 6, "{YYYY}": 4, "{MM}": 2, "{DD}": 2}
    pattern = re.sub(r"([*?\[])", r"[\1]", os.path.normpath(ctx.cfg["day_dir"]))
    pattern = pattern.replace("{YYYY-MM-DD}", "-".join("[0-9]" * n for n in (4, 2, 2)))
    for key, n in digits.items():
        pattern = pattern.replace(key, "[0-9]" * n)
    return sorted(ctx.root.glob(f"{pattern}/{DRAFTS}/*.md"))


def find_draft(ctx: Ctx, draft_id: str) -> Path:
    hits = [p for p in all_drafts(ctx) if p.stem == draft_id]
    if len(hits) != 1:
        raise Stop(f"下書き {draft_id} が{'見つかりません' if not hits else '複数あります'}")
    return hits[0]


def cmd_new(ctx: Ctx, a) -> dict:
    if a.target == "decisions" and a.operation == "new_version":
        raise Stop("決めごとは追記（append）だけです")
    if a.target != "decisions" and a.operation == "append":
        raise Stop("全体像・更新ルールは新しい版（new_version）で入れます")
    now = now_local(a.now)
    body = Path(a.body_file).read_text(encoding="utf-8")
    if not body.strip():
        raise Stop("本文が空です")
    if not body.endswith("\n"):
        body += "\n"
    base, base_sha = base_state(ctx, a.target)
    author = re.sub(r"[^A-Za-z0-9_-]+", "-", a.author).strip("-") or "author"
    draft_id = f"{now:%Y%m%d-%H%M%S}-{author}-{secrets.token_hex(2)}"
    meta = {
        "draft_id": draft_id, "created_at": now.isoformat(), "target": a.target, "operation": a.operation,
        "base": base, "base_sha256": base_sha, "author": a.author, "evidence": list(a.evidence or []),
        "status": "未判定", "applied_at": None, "applied_to": None,
    }
    warning = None
    if a.target == "index" and a.operation == "new_version":
        try:
            new_at = asof(body)
            if base and new_at <= asof((ctx.root / base).read_text(encoding="utf-8")):
                warning = "確認日時が今の版より新しくない（このままでは反映で止まる）"
        except Stop as exc:
            warning = f"{exc}（このままでは反映で止まる）"
    folder = ppm_files().day_dir(ctx.root, ctx.cfg, now.date()) / DRAFTS
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{draft_id}.md"
    write_new(path, "---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False) + "---\n" + body)
    out = {"draft_id": draft_id, "path": ctx.rel(path), "content_sha256": content_hash(meta, body)}
    if warning:
        out["warning"] = warning
    return out


# ---------- 私生活の言葉 ----------

def private_layer(root: Path, layer: str | None) -> bool:
    """intent の classification.affiliation が private の Layer か、その下の Layer。読めなければ False。"""
    if not layer:
        return False
    folder = Path(os.path.normpath(root / layer))
    for d in (folder, *folder.parents):
        try:
            found = yaml.safe_load((d / "intent.yaml").read_text(encoding="utf-8"))["classification"]["affiliation"]
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
            continue
        if str(found or "").strip().lower() == "private":
            return True
    return False


def private_words(ctx: Ctx) -> list[str]:
    """私生活の Program・業務プロジェクトの名前と、TODO の一覧の私生活の案件（私生活の節か、intent の affiliation が
    private のもの）の題名・scope・Layer のフォルダ名。題名は、かっこの前までと、最初の「を」の前までも見る。"""
    words: set[str] = set()
    todo = ppm_files().read_todo(ctx.root, ctx.cfg)
    for sec in (todo or {}).get("sections", []):
        for it in sec["items"]:
            if not (sec["private"] or private_layer(ctx.root, it["layer"])):
                continue
            title = re.split(r"[（(]", it["title"])[0].strip()
            head = re.split("を", title)[0].strip()
            words.update(w for w in (title, head) if len(w) >= 4 and not (w == head != title and w.isascii()))
            if it["scope"]:
                words.add(it["scope"])
            slug = (it["layer"] or "").rstrip("/").split("/")[-1]
            if len(slug) >= 6:
                words.add(slug)
    con = None
    try:
        ip = load_sibling("ppm-todo", "inflight_programs.py", "ppm_inflight_programs")
        con, _ = ip.open_ro(ctx.db or ip.default_db(ctx.root), ctx.root)
        if con is not None and ip.business_tables_present(con):
            rows = con.execute(
                "SELECT b.display_name FROM business_projects b JOIN program_memberships m"
                " ON m.business_uid=b.business_uid AND m.target_kind='business_project' AND m.state='confirmed'"
                " JOIN programs g ON g.program_uid=m.program_uid WHERE g.display_group='private'"
                " UNION SELECT display_name FROM programs WHERE display_group='private'").fetchall()
            if any(r[1] == "visibility" for r in con.execute("PRAGMA table_info(business_projects)")):
                rows += con.execute("SELECT display_name FROM business_projects WHERE visibility='private'").fetchall()
            words.update(r[0] for r in rows if r[0])
    except (ImportError, sqlite3.Error) as exc:
        print(f"[WARN] Registry を読めないので、私生活の言葉は TODO の一覧の分だけで確かめる（{type(exc).__name__}）",
              file=sys.stderr)
    finally:
        if con is not None:
            con.close()
    return sorted(words)


def private_hits(body: str, words: list[str]) -> list[str]:
    hits = []
    for w in words:
        if w.isascii():  # ID・フォルダ名・英字の名前は、語の途中では当てない
            if re.search(rf"(?<![0-9A-Za-z_-]){re.escape(w)}(?![0-9A-Za-z_-])", body):
                hits.append(w)
        elif w in body:
            hits.append(w)
    return hits


# ---------- 一覧・ひな形・計画 ----------

def describe(ctx: Ctx, path: Path, words: list[str]) -> dict:
    meta, body, h = read_draft(path)
    first = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
    return {
        "draft_id": meta["draft_id"], "path": ctx.rel(path), "status": meta["status"],
        "target": meta["target"], "operation": meta["operation"], "author": meta["author"], "base": meta["base"],
        "fresh": base_state(ctx, meta["target"]) == (meta["base"], meta["base_sha256"]), "content_sha256": h,
        "summary": first[:80], "evidence": meta["evidence"], "private": private_hits(body, words),
    }


def cmd_list(ctx: Ctx, show_all: bool = False) -> list[dict]:
    words = private_words(ctx)
    out = []
    for p in all_drafts(ctx):
        try:
            d = describe(ctx, p, words)
        except (Stop, OSError, ValueError, yaml.YAMLError) as exc:
            out.append({"draft_id": p.stem, "path": ctx.rel(p), "status": "読めない", "invalid": str(exc)})
            continue
        if show_all or d["status"] == "未判定":
            out.append(d)
    return out


def cmd_template(ctx: Ctx, drafts=None) -> dict:
    entries = [{"draft_id": d["draft_id"], "content_sha256": d["content_sha256"], "decision": None, "private_ok": False}
               for d in cmd_list(ctx) if "invalid" not in d and (not drafts or d["draft_id"] in drafts)]
    return {"approval_version": 1, "approved_at": None, "owner_words": None, "entries": entries}


def load_approval(path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("approval_version") != 1 or not isinstance(data.get("entries"), list):
        raise Stop("承認ファイルの形が違います")
    if not data.get("approved_at") or not str(data.get("owner_words") or "").strip():
        raise Stop("承認ファイルに、承認した時刻と本人の言葉がありません")
    try:
        at = datetime.fromisoformat(str(data["approved_at"]))
    except ValueError:
        raise Stop("承認した時刻を日時として読めません") from None
    if at.tzinfo is None:
        raise Stop("承認した時刻にタイムゾーンがありません")
    ids = []
    for e in data["entries"]:
        if not isinstance(e, dict) or not isinstance(e.get("draft_id"), str):
            raise Stop("承認ファイルの entries の形が違います")
        if not isinstance(e.get("private_ok", False), bool):
            raise Stop(f"{e['draft_id']}: private_ok は true か false で書きます")
        if e.get("decision") not in ("採用", "却下"):
            raise Stop(f"{e['draft_id']}: 採用か却下かが選ばれていません")
        ids.append(e["draft_id"])
    if len(ids) != len(set(ids)):
        raise Stop("承認ファイルに同じ下書きが2回あります")
    data["_approved_at"] = at
    return data


def next_version_path(ctx: Ctx, target: str, day: str) -> Path:
    """その日の最大の版の次。更新ルールは、今の最新の版より新しくならなければ止める。"""
    have = versions(ctx, target)
    n = max((v for d, v, _ in have if d == day), default=0) + 1
    if target == "rules" and have and (day, n) <= max(have)[:2]:
        raise Stop("作る更新ルールの版が、今の最新の版より新しくならない（日付を確かめる）")
    return ctx.home / target / f"{day}{SUFFIX[target]}{'' if n == 1 else f'_v{n}'}.md"


def plan(ctx: Ctx, approval: dict, now: datetime) -> list[dict]:
    words = private_words(ctx)
    steps: list[dict] = []
    claimed: set[str] = set()
    for e in approval["entries"]:
        path = find_draft(ctx, e["draft_id"])
        meta, body, h = read_draft(path)
        step = {"draft_id": e["draft_id"], "path": ctx.rel(path), "decision": e["decision"], "action": None, "reason": None}
        steps.append(step)
        try:
            _plan_step(ctx, step, e, meta, body, h, approval["_approved_at"], now, words, claimed)
        except Stop as exc:
            step["action"], step["reason"] = "stop", str(exc)
    return steps


def _plan_step(ctx, step, e, meta, body, h, approved, now, words, claimed) -> None:
    if not created_at(meta) <= approved <= now:
        raise Stop("承認した時刻が、下書きを作った時刻より前か、今より後")
    if h != e.get("content_sha256"):
        raise Stop("承認の後に下書きの中身が変わった")
    if meta["status"] != "未判定":
        step["action"], step["reason"] = "skip", f"もう{meta['status']}"
        return
    if e["decision"] == "却下":
        step["action"] = "reject"
        return
    if meta["operation"] == "rewrite_candidate":
        step["action"], step["reason"] = "keep", "書き換えの候補は反映しない。新しい版か追記の下書きにし直す"
        return
    hits = private_hits(body, words)
    if hits and e.get("private_ok") is not True:
        raise Stop("私生活の言葉が入っている: " + "・".join(hits))
    target = meta["target"]
    base, base_sha = base_state(ctx, target)
    if (base, base_sha) != (meta["base"], meta["base_sha256"]):
        raise Stop("下書きを作った後に正本が変わった。下書きを作り直す")
    if target in claimed:
        raise Stop("同じ正本への採用が2件ある。1件ずつ反映する")
    claimed.add(target)
    if target == "decisions":
        step["action"], step["to"] = "append", ctx.rel(ctx.home / "decisions.md")
        return
    if target == "index":
        new_at = asof(body)
        if base and new_at <= asof((ctx.root / base).read_text(encoding="utf-8")):
            raise Stop("確認日時が今の版より新しくない")
    else:
        idx = latest_index(ctx)
        m = re.search(r"\]\(<?([^)>]*_work_portfolio_update_rules[^)>]*\.md)>?\)", idx.read_text(encoding="utf-8")) if idx else None
        if m and base and (idx.parent / m.group(1)).resolve() != (ctx.root / base).resolve():
            step["warning"] = "今の全体像が指す更新ルールと、更新ルールの最新の版が違う（次の全体像の版で指し直す）"
    step["to"] = ctx.rel(next_version_path(ctx, target, f"{now:%Y-%m-%d}"))
    step["action"] = "new_version"


# ---------- 書き込み ----------

def write_new(path: Path, text: str) -> None:
    """無ければ作る。同じ名前があれば FileExistsError。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def atomic_write(path: Path, text: str) -> None:
    path = path.resolve()  # シンボリックリンクなら、リンクは残して実体を書き換える
    mode = path.stat().st_mode & 0o777
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ppm-apply-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def set_status(path: Path, status: str, applied_at: str, applied_to: str | None) -> None:
    text = path.read_text(encoding="utf-8")
    m = FM_RE.match(text)
    if not m:
        raise Stop(f"{path.name}: 下書きの先頭の項目が壊れている")
    head = m.group(1)
    for key, val in (("status", status), ("applied_at", applied_at), ("applied_to", applied_to)):
        line = f"{key}: {json.dumps(val, ensure_ascii=False)}"
        head, n = re.subn(rf"^{key}:.*$", lambda _m, line=line: line, head, count=1, flags=re.M)
        if n != 1:
            head += "\n" + line
    atomic_write(path, "---\n" + head + "\n---\n" + text[m.end():])


def _apply_step(ctx: Ctx, hashes: dict, s: dict, stamp: str) -> None:
    if s["action"] not in ("reject", "append", "new_version"):
        return
    draft = ctx.root / s["path"]
    meta, body, h = read_draft(draft)
    if h != hashes[s["draft_id"]]:
        raise Stop(f"{s['draft_id']}: 書く直前に下書きが変わった")
    if s["action"] == "reject":
        set_status(draft, "却下", stamp, None)
        s["done"] = True
        return
    if base_state(ctx, meta["target"]) != (meta["base"], meta["base_sha256"]):
        raise Stop(f"{s['draft_id']}: 書く直前に正本が変わった")
    dest = ctx.root / s["to"]
    if s["action"] == "append" and dest.exists():
        old = dest.read_text(encoding="utf-8")
        atomic_write(dest, old + ("" if old.endswith("\n") else "\n") + body)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            write_new(dest, (DECISIONS_HEAD if s["action"] == "append" else "") + body)
        except FileExistsError:
            raise Stop(f"{s['to']}: 同じ名前のファイルが先にできた") from None
    s["canonical_written"] = True
    set_status(draft, "反映済み", stamp, s["to"])
    s["done"] = True


def cmd_apply(ctx: Ctx, approval_path, yes: bool, now: str | None = None) -> dict:
    approval = load_approval(approval_path)
    at = now_local(now)
    steps = plan(ctx, approval, at)
    if any(s["action"] == "stop" for s in steps):
        return {"written": False, "steps": steps, "message": "止まる理由があるので何も書いていません"}
    if not yes:
        return {"written": False, "steps": steps, "message": "--yes が無いので何も書いていません（予定だけ）"}
    hashes = {e["draft_id"]: e["content_sha256"] for e in approval["entries"]}
    current: dict = {}
    try:
        for current in steps:
            _apply_step(ctx, hashes, current, at.isoformat())
    except Exception as exc:  # noqa: BLE001 — どこまで入ったかを必ず返す
        current["failed"] = str(exc) if isinstance(exc, Stop) else f"{type(exc).__name__}: {exc}"
        return {"written": any(x.get("done") or x.get("canonical_written") for x in steps), "partial": True, "steps": steps,
                "message": "途中で止まりました。done の下書きは反映済み。failed の下書きは"
                           + ("正本に入ったが、反映済みの印が付いていない" if current.get("canonical_written") else "入っていない")
                           + "。それより後の下書きは手を付けていない"}
    return {"written": any(x.get("done") for x in steps), "steps": steps}


# ---------- CLI ----------

def show(result, as_json: bool) -> None:
    if as_json or not isinstance(result, list):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if not result:
        print("判定待ちの下書きはありません")
    for d in result:
        if "invalid" in d:
            print(f"- {d['path']}  読めない下書き（{d['invalid']}）")
            continue
        if d["status"] != "未判定":  # 反映・却下の済んだ下書きは正本と比べない
            mark = f"（{d['status']}）"
        else:
            mark = "" if d["fresh"] else "（正本が変わったので作り直しが要る）"
        priv = f"／私生活の言葉: {'・'.join(d['private'])}" if d["private"] else ""
        print(f"- {d['draft_id']}  {d['target']}・{d['operation']}  {d['summary']}{mark}{priv}")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="下書き → 本人の OK → 仕事の全体像の正本への反映")
    ap.add_argument("--root", default=None, help="リポジトリのルート（既定は導入先のリポジトリか今のフォルダ）")
    ap.add_argument("--db", default=None, help="Registry の DB（読むだけ。既定は共通の関数で決める）")
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("--target", required=True, choices=TARGETS)
    n.add_argument("--operation", required=True, choices=OPERATIONS)
    n.add_argument("--author", required=True)
    n.add_argument("--body-file", required=True)
    n.add_argument("--evidence", action="append")
    n.add_argument("--now", help="試験用")
    sub.add_parser("list").add_argument("--all", action="store_true")
    sub.add_parser("latest")
    sub.add_parser("template").add_argument("--draft", action="append")
    for name in ("plan", "apply"):
        p = sub.add_parser(name)
        p.add_argument("--approval", required=True)
        p.add_argument("--now", help="試験用")
        if name == "apply":
            p.add_argument("--yes", action="store_true")
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    if yaml is None:
        print("[ERROR] この道具は PyYAML を使います（pip install pyyaml）", file=sys.stderr)
        return 2
    try:
        ctx = Ctx(a.root, a.db)
        if ctx.home is None:
            print(json.dumps({"configured": False, "written": False, "message": UNSET}, ensure_ascii=False, indent=2)
                  if a.json else UNSET)
            return 0
        if a.cmd == "new":
            res = cmd_new(ctx, a)
        elif a.cmd == "list":
            res = cmd_list(ctx, a.all)
        elif a.cmd == "latest":
            res = {t: ctx.rel(current_base(ctx, t)) for t in TARGETS}
        elif a.cmd == "template":
            res = cmd_template(ctx, a.draft)
        elif a.cmd == "plan":
            res = {"written": False, "steps": plan(ctx, load_approval(a.approval), now_local(a.now))}
        else:
            res = cmd_apply(ctx, a.approval, a.yes, a.now)
    except (Stop, ImportError, OSError, ValueError, yaml.YAMLError) as exc:  # 設定の誤り・壊れた JSON も ValueError の仲間
        print(json.dumps({"stopped": str(exc)}, ensure_ascii=False))
        return 2
    show(res, a.json)
    stopped = isinstance(res, dict) and (res.get("partial") or any(s.get("action") == "stop" for s in res.get("steps", [])))
    return 2 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
