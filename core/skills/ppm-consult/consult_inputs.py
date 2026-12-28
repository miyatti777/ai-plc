#!/usr/bin/env python3
"""ppm-consult の材料を1つの事実の表にまとめる。読むだけで、どこにも書かない。

    python3 .claude/skills/ppm-consult/consult_inputs.py --now 13:30 --no-busy
    python3 .claude/skills/ppm-consult/consult_inputs.py --json --work 09:00-14:00 --busy 10:30-10:45 --busy 12:00-12:30

並べるのは事実だけ（点数は付けない。どれを選ぶかは SKILL.md の手順で AI が理由つきで決める）:
- TODO の一覧の進行中の案件ごとに、期限までの日数・区分・最後に動いてからの日数・残りのタスクの数・自分が関わる
  未完了のタスクの数・次の一手と開始文・期限が7日前〜7日後の P0・P1 のタスク
- 実行時期の来たタスク・AIPM の箱の期限・今日の WillDo と日記の緊急の未完了・待ちの数
- 空き時間（--work の仕事の時間から --busy の予定を引く。--now で今の時刻から数える。--busy も --no-busy も無ければ未取得）

一覧・節の名前・日のフォルダは、共通の部品 ppm_files が設定 `.ai-plc/config.yaml` の `ppm:` から決める。
期限・待ち・実行時期・AIPM の箱・次の一手は、ppm-todo・ppm-plan・ppm-status・ppm の部品をそのまま使う。
読めなかった材料は missing に入れて続ける。TODO の一覧が無ければ、案内だけ出して終わる（終了コード 0。案件の名前は出さない）。
外（予定表・メール・Notion など）には接続しない。予定は呼ぶ側が渡す。

私生活の案件は題名までにとどめ、タスクの名前・論点の本文は JSON にも入れない。Layer のパス・ID・開始文も伏せる
（出すときは --show-private）。私生活の案件とは、私生活の節（設定 `ppm.todo.private_sections`）にあるもの、intent の
`classification.affiliation` が private のもの、intent を読めず区分が分からないもの、その子と、そのフォルダの下の案件。今日の WillDo と日記の行は、私生活の
案件の題名・タスクの名前・ID と一致するものを件数だけにする（言い換えた行は見つけられない）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

sys.dont_write_bytecode = True

try:
    import yaml
except ImportError:  # main が案内を出して止まる
    yaml = None

HERE = Path(__file__).resolve().parent
DONE = {"completed", "done", "cancelled", "dropped"}
SOON_DAYS = 7
SUB_DEPTH = 5
WORK = "09:00-18:00"
STAGE_TEXT = {"01-collection": "背景を集めるところ", "02-inception": "作業の分解", "03-construction": "実行の準備",
              "04-operation": "作業の続き"}
KIND_TEXT = {"hold": "いまは止まっている（先に終わらせる作業が残っているか、保留中か、始める時期の前）",
             "paused": "いまは止めている（再開するかを決める）", "closed": "案件はもう閉じている",
             "done": "タスクは全部済み（閉じるかを確かめる）",
             "running": "決まった作業は全部済み（繰り返しの作業が続いている）"}
HIDDEN = "（私生活のため名前は出さない）"
PARTS = {"pf": ("ppm", "ppm_files.py", "ppm_files"), "route": ("ppm", "ppm_route.py", "ppm_route"),
         "ts": ("ppm-todo", "todo_summary.py", "ppm_todo_summary"), "tw": ("ppm-todo", "todo_waiting.py", "ppm_todo_waiting"),
         "ip": ("ppm-todo", "inflight_programs.py", "ppm_inflight_programs"),
         "li": ("ppm-inflight", "list_inflight.py", "ppm_list_inflight"),
         "ooc": ("ppm-status", "owner_open_count.py", "ppm_owner_open_count"),
         "st": ("ppm-plan", "scheduled_today.py", "ppm_scheduled_today"),
         "adi": ("ppm-plan", "aipm_due_items.py", "ppm_aipm_due_items")}


def part(key: str):
    """隣のスキルの部品を読む（ほかの日次の道具と同じ名前で読み、同じモジュールを使い回す）。"""
    skill, filename, modname = PARTS[key]
    if modname not in sys.modules:
        f = HERE.parent / skill / filename
        if not f.is_file():
            raise ImportError(f"{skill}/{filename} が見つかりません")
        spec = importlib.util.spec_from_file_location(modname, f)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules[modname]
            raise
    return sys.modules[modname]


# ---------- 空き時間 ----------

def _clock(text: str) -> int:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", text)
    if not m or int(m[2]) > 59 or int(m[1]) * 60 + int(m[2]) > 24 * 60:
        raise ValueError(f"時刻は HH:MM で渡す（{text}）")
    return int(m[1]) * 60 + int(m[2])


def _span(text: str) -> tuple[int, int]:
    a, sep, b = text.partition("-")
    if not sep:
        raise ValueError(f"時間の範囲は HH:MM-HH:MM で渡す（{text}）")
    start, end = _clock(a), _clock(b)
    if end <= start:
        raise ValueError(f"時間の範囲が逆（{text}）")
    return start, end


def free_minutes(work: str | None, busy: list[str] | None, now: str | None = None) -> int | None:
    """仕事の時間から予定を引いた空き時間（分）。予定が渡されなければ None（未取得）。now より前は数えない。"""
    if busy is None:
        return None
    start, end = _span(work or WORK)
    at = max(start, _clock(now)) if now else start
    free = 0
    for s, e in sorted(_span(b) for b in busy):
        free += max(0, min(s, end) - at)
        at = max(at, e)
    return free + max(0, end - at)


# ---------- 案件 ----------

def folder_of(root: Path, rel: str) -> Path | None:
    """Layer のフォルダ。リポジトリの外は、置き場（Flow など）自体がリンクのときだけ認める。"""
    d = part("st").layer_dir(root, rel)
    if d is None:
        try:
            d = part("route").resolve_layer(rel, root)
        except ValueError:
            return None
    return d if d.is_dir() else None


def read_yaml(path: Path) -> dict:
    data = part("li")._read_yaml(path)
    return data if isinstance(data, dict) else {}


def tasks_of(backlog: dict) -> list[dict]:
    tasks = backlog.get("tasks")
    return [t for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []


def status_of(node) -> str:
    return str((node.get("status") if isinstance(node, dict) else None) or "").strip().lower()


def idle_days(folder: Path, today: date) -> int | None:
    """intent・backlog・Documents のうち、いちばん新しい更新からの日数。"""
    files = [folder / "intent.yaml", folder / "backlog.yaml"]
    if (folder / "Documents").is_dir():
        files += (folder / "Documents").iterdir()
    stamps = [p.stat().st_mtime for p in files if p.is_file()]
    return (today - datetime.fromtimestamp(max(stamps)).date()).days if stamps else None


def with_children(root: Path, tops: list[str], edges: list | None = None) -> dict:
    """{Layer のパス: {"scope", "top"}}。backlog の sublayers をたどり、閉じていない子の案件も入れる。
    edges には、見つけた（親, 子）の組を足す（一覧に自分の行がある子も）。"""
    out: dict = {}
    stack = [(rel, rel, 0) for rel in reversed(tops)]
    while stack:
        rel, top, depth = stack.pop()
        folder = folder_of(root, rel)
        if folder is None or rel in out:
            continue
        intent = read_yaml(folder / "intent.yaml")
        if depth and status_of(intent) in DONE:
            continue
        out[rel] = {"scope": str(intent.get("scope_id") or rel), "top": top}
        subs = read_yaml(folder / "backlog.yaml").get("sublayers")
        for sub in subs if isinstance(subs, list) and depth < SUB_DEPTH else []:
            path = str(sub.get("path") or "").strip() if isinstance(sub, dict) else ""
            if not path or status_of(sub) in DONE or Path(path).is_absolute():
                continue
            for child in (part("li")._norm(f"{rel}/{path}"), part("li")._norm(path)):  # 親のフォルダからか、リポジトリから
                f = folder_of(root, child) if child else None
                if f is not None and (f / "intent.yaml").is_file():
                    if edges is not None:
                        edges.append((rel, child))
                    if child not in tops:  # 一覧に自分の行がある子は、その行の側で数える
                        stack.append((child, top, depth + 1))
                    break
    return out


def private_layers(text: str, todo: dict, root: Path) -> set:
    """私生活の節に書いてある Layer（完了の行・2つ目以降の注記も含む）。仕事の節にも書かれていれば、伏せる側に倒す。"""
    lines = text.splitlines()
    starts = [s["line"] for s in todo["sections"]] + [len(lines) + 1]
    out = set()
    for sec, end in zip(todo["sections"], starts[1:]):
        if sec["private"]:
            for m in part("pf").LAYER_RE.finditer("\n".join(lines[sec["line"]:end - 1])):
                out.add(part("li")._norm(m.group(1), root))
    return out - {None}


def is_private(rel: str | None, top: str | None, private: set) -> bool:
    """私生活の案件か、その子の案件（親が私生活か、私生活の Layer のフォルダの下）。"""
    return bool({rel, top} & private) or any(str(rel or "").startswith(p + "/") for p in private)


def _above(root: Path, rel: str) -> list[Path]:
    """Layer のフォルダの実体と、その上のフォルダ（近い順）。"""
    folder = folder_of(root, rel)
    if folder is None:
        return []
    real = folder.resolve()
    return [real, *real.parents]


def _same(paths) -> set:
    """フォルダの実体の印。リンクや大文字違いのパスでも、同じフォルダなら同じ印になる。"""
    return {(s.st_dev, s.st_ino) for s in (p.stat() for p in paths)}


def _marked_private(folder: Path) -> bool:
    """intent の affiliation が private か。intent（か classification）を読めず、区分が分からないときも伏せる側にする。"""
    intent = read_yaml(folder / "intent.yaml")
    found = intent.get("classification") or {}
    return not intent or not isinstance(found, dict) or str(found.get("affiliation") or "").strip().lower() == "private"


def all_private(root: Path, private: set, layers: list[str], edges: list) -> set:
    """private に、layers のうち私生活のものを足す: 実体が私生活の Layer かその下にある・自分か上のフォルダの intent の
    affiliation が private か intent を読めない・親（edges）が私生活。"""
    known = _same(p for rel in private for p in _above(root, rel)[:1])
    out = set(private)
    for rel in layers:
        above = _above(root, rel)
        if _same(above) & known or any((p / "intent.yaml").is_file() and _marked_private(p) for p in above):
            out.add(rel)
    while True:
        more = {child for parent, child in edges if is_private(parent, None, out)} - out
        if not more:
            return out
        out |= more


# ---------- 今日の行 ----------

def _plain(text) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or ""))).casefold()


def private_names(root: Path, titles: list[str], private: set) -> set:
    """私生活の案件の題名（かっこの前まで）・表示名・ID・タスクの名前。"""
    names = {re.split(r"[（(]", t)[0] for t in titles}
    for rel in private:
        folder = folder_of(root, rel)
        if folder is not None:
            intent = read_yaml(folder / "intent.yaml")
            names |= {intent.get(k) for k in ("scope_id", "scope_name", "display_name")}
            names |= {t.get("name") for t in tasks_of(read_yaml(folder / "backlog.yaml"))}
    return {_plain(n) for n in names} - {""}


def is_private_row(line: str, names: set) -> bool:
    """行が名前と同じか、5文字以上の名前を含むか、4文字以上の行が名前に含まれるか。短い名前は、同じときだけ当てる。"""
    line = _plain(line)
    return any(line == n or (len(n) >= 5 and n in line) or (len(line) >= 4 and line in n) for n in names)


def next_step(rel: str, folder: Path, root: Path, today: date, tasks: list[dict], pattern) -> dict:
    """次の一手。kind: start（開始文で始められる）・confirm（まだ始めていない）・hold・paused・done・running・closed。
    yours は、その Task の担当に自分が入っているか（設定 `ppm.owner_words`）。"""
    data = part("route").route("resume", layer=rel, root=root, today=today)
    action, stage, tid = data["action"], data.get("stage"), data.get("task_id")
    if action in ("completed", "reopen"):
        kind = "closed"
    elif action == "hold":
        kind = "paused" if status_of(read_yaml(folder / "intent.yaml")) in ("paused", "deferred") else "hold"
    elif not stage:  # 点検（通常のタスクは全部済み）
        kind = "running" if data.get("recurring_task_ids") else "done"
    else:
        kind = "confirm" if action == "confirm_start" else "start"
    task = next((t for t in tasks if tid and str(t.get("id")) == tid), None)
    prompt = f"/{stage} を実行してください / Layer: {rel}" + (f" / Task: {tid}" if tid else "") if stage else None
    return {"kind": kind, "stage": stage, "task_id": tid, "task_name": str((task or {}).get("name") or ""),
            "yours": part("ooc").is_owner_open_task(task, pattern), "prompt": prompt}


def due_soon(rel: str, folder: Path, today: date) -> list[dict]:
    """期限（due か due_date）が今日の7日前〜7日後の、未完了の P0・P1 の通常のタスク。止まっているものも状態を添えて出す。"""
    rows = []
    for t in tasks_of(read_yaml(folder / "backlog.yaml")):
        prio = str(t.get("priority") or "").strip().upper()
        due = part("st").scheduled_date(t.get("due") or t.get("due_date"))
        if (t.get("recurrence") or status_of(t) in DONE or prio not in ("P0", "P1")
                or due is None or abs((due - today).days) > SOON_DAYS):
            continue
        rows.append({"layer": rel, "task_id": t.get("id"), "name": str(t.get("name") or ""), "priority": prio,
                     "status": status_of(t), "due": due.isoformat(), "days_left": (due - today).days})
    return rows


# ---------- まとめる ----------

def build(root: Path, cfg: dict, today: date, work: str | None = None, busy: list[str] | None = None,
          now: str | None = None, db=None, show_private: bool = False) -> dict:
    root = Path(root).resolve()
    pf, li = part("pf"), part("li")
    missing: list[str] = []
    out = {"date": today.isoformat(), "guide": None, "items": [], "scheduled": [], "aipm_due": [], "willdo_undone": [],
           "willdo_private": 0, "urgent_undone": [], "urgent_private": 0, "waiting": {"stale": 0, "ask": 0, "questions": 0}, "free_minutes": None,
           "calendar": cfg["sources"]["calendar"], "missing": missing}
    path = pf.todo_path(root, cfg)
    if not path.is_file():
        out["guide"] = f"TODO の一覧がまだ無い（{path.relative_to(root)}）。/ppm-plan か /ppm-capture で作ると、相談できる"
        return out
    text = path.read_text(encoding="utf-8")
    todo = pf.parse_todo(text, cfg)
    if not any(s["kind"] == "inflight" for s in todo["sections"]):
        missing.append("進行中の案件（一覧に進行中の節の見出しが無い。設定 ppm.todo.inflight_sections を確かめる）")

    def attempt(label: str, fn, default):
        """読めない材料があっても止めずに、見ていないものとして残す。"""
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            missing.append(f"{label}（{type(exc).__name__}）")
            return default

    summary = part("ts").build(root, cfg, today, db)
    if not summary["registry_ok"]:
        missing.append("Registry（Layer の無い案件が閉じたかは分からない）")
    asked = [w for w in summary["waiting_ask"] if w["asked"]]
    out["waiting"] = {"stale": len(summary["waiting_stale"]), "ask": len(summary["waiting_ask"]) - len(asked),
                      "questions": len(asked)}

    private = private_layers(text, todo, root)
    pattern = part("ooc").owner_pattern(cfg["owner_words"])
    for it, src in zip(summary["items"], pf.inflight_items(todo)):  # どちらも一覧の順の、未完了の行
        rel = li._norm(src["layer"], root)
        row = {"title": it["title"], "group": "私生活" if it["private"] else it["group"], "private": it["private"],
               "deadline": it["deadline"].isoformat() if it["deadline"] else None,
               "days_left": (it["deadline"] - today).days if it["deadline"] else None, "closed": it["closed"], "layer": rel,
               "open_tasks": None, "owner_open_tasks": None, "idle_days": None, "next": None, "due_soon": []}
        out["items"].append(row)
        folder = folder_of(root, rel) if rel else None
        if rel and folder is None:
            missing.append(f"「{it['title']}」の案件のフォルダ")
        elif rel:
            tasks = tasks_of(read_yaml(folder / "backlog.yaml"))
            row["open_tasks"] = sum(1 for t in tasks if not t.get("recurrence") and status_of(t) not in DONE)
            row["owner_open_tasks"] = part("ooc").count_owner_open_tasks(tasks, pattern)
            row["idle_days"] = attempt(f"「{it['title']}」の更新日", lambda: idle_days(folder, today), None)
            if not it["closed"]:
                row["next"] = attempt(f"「{it['title']}」の次の一手", lambda: next_step(rel, folder, root, today, tasks, pattern), None)

    # 子の案件も含めて、期限の近いタスク・実行時期の来たタスク・AIPM の箱の期限を集める
    rows = {r["layer"]: r for r in reversed(out["items"]) if r["layer"] and not r["closed"]}
    edges: list = []
    layers = attempt("子の案件", lambda: with_children(root, list(reversed(rows)), edges), {rel: {"scope": rel, "top": rel} for rel in rows})
    private = all_private(root, private, [i["layer"] for i in out["items"] if i["layer"]] + list(layers), edges)
    listed = {rel: info["scope"] for rel, info in layers.items()}
    for rel, info in layers.items():
        rows[info["top"]]["due_soon"] += attempt("期限の近いタスク", lambda: due_soon(rel, folder_of(root, rel), today), [])
    warned: list[str] = []
    out["scheduled"] = attempt("実行時期の来たタスク", lambda: part("st").collect(root, listed, today, warn=warned.append), [])
    if warned:
        missing.append(f"時期か期限を読めないタスク {len(warned)}件")

    def aipm():
        ops = part("adi").pm_ops(root)
        if ops is None:
            raise ImportError("aipm-guided")
        due, unreadable = part("adi").due_items(root, listed, today, ops, part("st").layer_dir)
        if unreadable:
            missing.append(f"AIPM の箱 {len(unreadable)}件")
        return due
    out["aipm_due"] = attempt("AIPM の箱の期限", aipm, [])

    titles = [i["title"] for s in todo["sections"] if s["private"] for i in s["items"]]
    titles += [i["title"] for i in out["items"] if i["private"] or is_private(i["layer"], None, private)]
    names = private_names(root, titles, private)

    for row in out["items"]:
        row["due_soon"].sort(key=lambda r: (r["due"], r["priority"], str(r["task_id"])))
        row["due_soon"] = [_public(r, row["layer"], private, show_private) for r in row["due_soon"]]
        row["private"] = row["private"] or is_private(row["layer"], None, private)
        if row["private"]:
            if row["next"]:
                row["next"]["task_name"] = ""
            if not show_private:
                row["layer"] = None
                if row["next"]:
                    row["next"].update(task_id=None, prompt=None)
    for key in ("scheduled", "aipm_due"):
        out[key] = [dict(_public(r, layers[r["layer"]]["top"], private, show_private),
                         parent_title=rows[layers[r["layer"]]["top"]]["title"]) for r in out[key]]

    def day_rows(reader, pick):
        found = reader(root, cfg, today)
        return None if found is None else [i["title"] for i in pick(found)
                                           if not i["done"] and i["disposition"] not in ("to_todo", "dropped")]
    undone = attempt("今日の WillDo", lambda: day_rows(pf.read_will_do, lambda w: [
        i for k, v in w["sections"].items() if k != "daily" for i in v]), [])
    if undone is None:
        missing.append("今日の WillDo（まだ組んでいない）")
    urgent = attempt("今日の日記", lambda: day_rows(pf.read_task_diary, lambda d: d["urgent"]), [])
    for key, found in (("willdo", undone or []), ("urgent", urgent or [])):
        out[f"{key}_undone"] = [t for t in found if not is_private_row(t, names)]
        out[f"{key}_private"] = len(found) - len(out[f"{key}_undone"])
    if busy is None:
        missing.append("空き時間（予定が渡されていない）")
    else:
        out["free_minutes"] = attempt("空き時間", lambda: free_minutes(work, busy, now), None)
    return out


def _public(row: dict, top: str | None, private: set, show_private: bool) -> dict:
    """子の案件かの印を付け、私生活の案件のタスクの名前・論点の本文（と、show_private でなければ場所と ID）を外す。"""
    row = dict(row, child=row["layer"] != top)
    if not is_private(row["layer"], top, private):
        return row
    row["private"] = True
    if "candidates" in row:
        row["count"] = sum(len(c.get("items") or []) for c in row.pop("candidates"))
    if "name" in row:
        row["name"] = ""
    if not show_private:
        for key in ("layer", "scope", "task_id"):
            row.pop(key, None)
    return row


# ---------- 本人向けの文 ----------

def _md(text: str, ref: str) -> str:
    """今日と年が違う日付は年も出す。"""
    d = date.fromisoformat(text)
    return ("" if text[:4] == ref[:4] else f"{d.year}/") + f"{d.month}/{d.day}（{'月火水木金土日'[d.weekday()]}）"


def _left(days: int) -> str:
    return "今日" if days == 0 else f"あと{days}日" if days > 0 else f"{-days}日過ぎた"


def _next_text(nxt: dict) -> str:
    if nxt["kind"] in KIND_TEXT:
        return KIND_TEXT[nxt["kind"]]
    if nxt["task_name"]:
        said = f"次は「{nxt['task_name']}」"
    elif nxt["stage"] == "04-operation":
        said = "次のタスクあり"
    else:
        said = f"次は{STAGE_TEXT.get(nxt['stage'], '次の段階')}から"
    return ("まだ始めていない（始めるかを決める）・" if nxt["kind"] == "confirm" else "") + said + ("（あなたが関わる）" if nxt["yours"] else "")


def format_text(r: dict) -> str:
    today = r["date"]
    lines = [f"## 相談の材料（{_md(today, today)}時点・読むだけ）", ""]
    if r["guide"]:
        return "\n".join(lines + [r["guide"], ""])
    if r["free_minutes"] is not None:
        lines.append(f"今日の空き時間はおよそ {r['free_minutes']}分。")
    for key, label in (("willdo", "今日の WillDo で終わっていない行"), ("urgent", "今日の緊急で終わっていない行")):
        shown, hidden = r[f"{key}_undone"], r[f"{key}_private"]
        if shown or hidden:
            rest = [f"{'ほかに' if shown else ''}私生活の行 {hidden}件"] if hidden else []
            lines.append(f"{label}が {len(shown) + hidden}件ある：" + "／".join(shown + rest))
    lines += ["", "**案件（期限の近い順）**"]
    items = [i for i in r["items"] if not i["closed"]]
    for i in sorted(items, key=lambda i: (i["days_left"] is None, i["days_left"] or 0)):
        facts = [f"期限 {_md(i['deadline'], today)}（{_left(i['days_left'])}）"] if i["deadline"] else []
        if i["open_tasks"] is not None:
            facts.append(f"残りのタスク {i['open_tasks']}件")
        if (i["idle_days"] or 0) >= 7:
            facts.append(f"最後に更新してから{i['idle_days']}日")
        if i["next"]:
            facts.append(_next_text(i["next"]))
        lines.append(f"- {i['title']}（{i['group']}）" + ("：" + "・".join(facts) if facts else ""))
        for d in i["due_soon"]:
            held = {"blocked": "・止まっている", "deferred": "・後回しにしている"}.get(d["status"], "")
            lines.append(f"  - 期限の近いタスク{'（子の案件）' if d['child'] else ''}："
                         + (HIDDEN if d.get("private") else f"「{d['name'] or d['task_id']}」")
                         + f"（{d['priority']}・{_md(d['due'], today)}・{_left(d['days_left'])}{held}）")
    if not items:
        lines.append("- なし")
    closed = [i["title"] for i in r["items"] if i["closed"]]
    if closed:
        lines += ["", "一覧にあるが案件はもう閉じている：" + "／".join(closed)]
    if r["scheduled"]:
        lines += ["", f"実行時期の来たタスクが {len(r['scheduled'])}件ある："]
        for s in r["scheduled"]:
            name = HIDDEN if s.get("private") else f"「{s['name'] or s['task_id']}」"
            lines.append(f"- {s['parent_title']}{'（子の案件）' if s['child'] else ''}：{name}"
                         f"（{_md(s['scheduled_for'], today)}{'・時期を過ぎている' if s['overdue'] else ''}）")
    due = sum(a["count"] if "count" in a else sum(len(c.get("items") or []) for c in a["candidates"]) for a in r["aipm_due"])
    if due:
        lines.append(f"AIPM の箱に、期限の近い論点と期限を過ぎた ToDo が {due}件ある。")
    w = r["waiting"]
    if any(w.values()):
        lines.append(f"待ち：日付が過ぎたか解消した行 {w['stale']}件・あなたに聞く行 {w['ask']}件・答えを待っている質問 {w['questions']}件。")
    if r["missing"]:
        lines += ["", "見ていないもの：" + "／".join(r["missing"])]
    return "\n".join(lines + [""])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="相談の材料を集める（読むだけ）")
    ap.add_argument("--root", default=None, help="リポジトリのルート（既定は導入先のリポジトリか今のフォルダ）")
    ap.add_argument("--db", default=None, help="Registry の DB（読むだけ。既定は共通の関数で決める）")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD（既定は今日）")
    ap.add_argument("--now", default=None, help="今の時刻 HH:MM（空き時間をここから数える）")
    ap.add_argument("--work", default=None, help=f"仕事の時間 HH:MM-HH:MM（既定 {WORK}）")
    ap.add_argument("--busy", action="append", default=None, help="予定 HH:MM-HH:MM（くり返し可）")
    ap.add_argument("--no-busy", action="store_true", help="予定は無い")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--show-private", action="store_true", help="私生活の案件の Layer のパス・ID・開始文も出す（JSON）")
    a = ap.parse_args(argv)
    if yaml is None:
        print("[ERROR] この道具は PyYAML を使います（pip install pyyaml）", file=sys.stderr)
        return 2
    try:
        today = date.fromisoformat(a.date) if a.date else date.today()
        pf = part("pf")
        root = pf.find_root(a.root)
        root, cfg = pf.context(root if a.root else part("tw").shared_root(root))
        db = a.db or part("ip").default_db(root)
        r = build(root, cfg, today, a.work, [] if a.no_busy else a.busy, a.now, db, a.show_private)
    except (ImportError, OSError, ValueError) as exc:  # 設定の誤り（PpmConfigError）も ValueError の仲間
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2, default=str))
    else:
        sys.stdout.write(format_text(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
