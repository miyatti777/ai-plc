#!/usr/bin/env python3
"""止まっている案件・閉じ忘れの案件を並べ、本人が選んだ結果（続ける・中止・完了）を1件ずつ反映する。

    python3 .claude/skills/ppm-audit/close_candidates.py list [--limit 5] [--all] [--json]
    python3 .claude/skills/ppm-audit/close_candidates.py show --layer <Layer>
    python3 .claude/skills/ppm-audit/close_candidates.py keep --layer <Layer> --quote - [--yes]
    python3 .claude/skills/ppm-audit/close_candidates.py cancel --layer <Layer> --reason "<理由>" --quote - [--yes]
    python3 .claude/skills/ppm-audit/close_candidates.py complete --layer <Layer> --check <確認の記録.yaml> --quote - [--yes]

本人の言葉は `--quote -` と書いて標準入力（<<'QUOTE_END'）で渡す。引数に書くと、言葉の中の記号をシェルが動かすことがある。

候補の決まりは隣の tidy_candidates.py（Registry ビューアと共通）。30日以上更新が無い案件と、タスクが全部終わって
7日たっても閉じていない案件を出す。書くのは --yes を付けたときだけ。1回に1件で、まとめて閉じる操作は無い。
ステータス点検の道具（aiplc_status_audit.py。Jev 実験版 --with-jev に入っている）が要る。無ければ使えないと伝えて止まる。

- keep: backlog.yaml の refactoring_log（backlog が無ければ intent.yaml の review_log）に、本人の言葉と、いつまで候補から外すか
  （30日後）を1件足す
- cancel: 判断の記録を Documents/project-cancellation-decision.yaml に作り、core の project_lifecycle.py で中止にする
- complete: 成功条件を1つずつ確認した記録（下の形。案件の Documents/ に置く）がそろい、残りのタスク・動いている運用タスク・
  終わっていない子の案件が無いときだけ、点検の道具の反映（--apply と同じ処理）で完了にする。先に記録を書いてから状態を変える。
  途中で止まったら、同じコマンドをもう一度動かすと続きから進む

確認の記録（YAML）:
    criteria:
    - text: <intent の成功条件の文。書かれている順に全部>
      result: 達成
      evidence: <案件の中の成果物のファイル（# の後ろに見出しなどを書ける）>

終了コード: 0＝できた／2＝書かずに止まった／3＝途中まで書いて止まった（出力の続け方に従う）
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import os
import re
import sqlite3
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

try:
    import yaml
except ImportError:
    print("[HOLD] PyYAML が無いので読めない（pip install pyyaml）", file=sys.stderr)
    raise SystemExit(2) from None

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
DB_DIR = HERE.parents[1] / "db"  # 導入先の .claude/db・.cursor/db と、配布の core/db のどれでも同じ位置
KEEP_DAYS = 30
AUDIT_API = ("audit", "Layer", "open_ro", "load_yaml", "norm", "to_date", "goal_text", "slim_change", "run_apply", "write_yaml_status",
             "ApplyError", "TASK_TERMINAL", "MEM_SCOPE_RE")
MANAGED = {"intent.yaml", "backlog.yaml", "context.yaml"}
CLOSED_RE = re.compile(r"(completed|done|cancelled|dropped)(?![A-Za-z_])", re.I)


class Hold(Exception):
    pass


class Partial(Exception):
    """途中まで書いて止まった"""


def load(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    if not path.is_file():
        raise Hold(f"{path} が無い")
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def audit_path(root: Path) -> Path:
    """ステータス点検の道具の場所（探す順番は Registry ビューアと同じ）"""
    named = os.environ.get("AIPLC_STATUS_AUDIT")
    for p in [Path(named)] if named else [root / "scripts" / "aiplc_status_audit.py",
                                          root / ".claude" / "ai-plc-jev" / "scripts" / "aiplc_status_audit.py"]:
        if p.is_file():
            return p
    raise Hold(f"AIPLC_STATUS_AUDIT のファイルが無い: {named}" if named else
               "止まっている案件の片づけは、Jev 実験版（installer の --with-jev）に入っているステータス点検の道具があるときだけ使える")


class Env:
    def __init__(self, root: Path, db: Path | None, today: date):
        self.root, self.today = root, today
        path = audit_path(root)
        os.environ.setdefault("AIPLC_REPO", str(root))  # 点検の道具は、自分のリポジトリをここから決める
        self.audit = load("aiplc_status_audit", path)
        lacking = [n for n in AUDIT_API if not hasattr(self.audit, n)]
        if lacking:
            raise Hold(f"ステータス点検の道具の版が合わない（{', '.join(lacking)} が無い）: {path}")
        self.paths = load("aiplc_paths", DB_DIR / "aiplc_paths.py")
        self.lifecycle = load("project_lifecycle", DB_DIR / "project_lifecycle.py")
        self.tidy = load("tidy_candidates", HERE / "tidy_candidates.py")
        self.pf = load("ppm_files", HERE.parent / "ppm" / "ppm_files.py")
        self.cfg = self.pf.load_config(root, warn=lambda _msg: None)
        self.db = db or Path(self.paths.resolve_db(root).path)
        if not self.db.is_file():
            raise Hold(f"Registry の DB が無い: {self.db}")
        self.explicit_db = db is not None

    def check_write(self):
        if not self.explicit_db:
            try:
                self.paths.check_write(self.db)
            except self.paths.DbNotMain as exc:
                raise Hold(str(exc)) from None

    def report(self) -> dict[str, list[dict]]:
        rep = self.audit.audit(self.db, self.root, self.today, todo_path=self.pf.todo_path(self.root, self.cfg),
                               memory_path=Path("/nonexistent"))
        out: dict[str, list[dict]] = {}
        for c in rep["candidates"]:
            if c["layer_path"]:
                out.setdefault(c["layer_path"].rstrip("/"), []).append(c)
        return out

    def child_layers(self, folder: Path) -> list[Path]:
        """sublayers/<名前>/（その下の sublayers も）にある子の案件のフォルダ。試験用の写しなど、ほかの場所は見ない"""
        out = []
        for p in sorted((folder / "sublayers").glob("*/intent.yaml")):
            if not p.parent.name.startswith("."):
                out += [p.parent, *self.child_layers(p.parent)]
        return out

    def open_children(self, c: dict) -> list[str]:
        """終わっていない子の案件。Registry と子の案件のファイルのうち、あるものが全部終わっていれば終わりとみなす。
        どちらにも無い子は、親のファイルに書かれた状態で決め、分からなければ終わっていないとみなす"""
        folder, layer = self.root / c["layer_path"], self.layer(c["layer_path"])
        found: dict[str, list] = {}  # 子の ID → Registry と子のファイルの状態
        by_path = {}
        for p in self.child_layers(folder):
            data, _ = self.audit.load_yaml(p / "intent.yaml")
            data = data if isinstance(data, dict) else {}
            sid = str(data.get("scope_id") or p.relative_to(folder).as_posix())
            by_path[p.resolve()] = sid
            found.setdefault(sid, []).append(data.get("status"))
        conn = self.audit.open_ro(self.db)
        try:
            reg = dict(conn.execute("SELECT scope_id, status FROM projects").fetchall())
            kids = [x[0] for x in conn.execute("SELECT scope_id FROM projects WHERE parent_scope=?", (c["scope_id"],))]
        finally:
            conn.close()
        written = {}  # 親のファイルに書かれた状態（Registry にも子のファイルにも無いときだけ使う）
        for src in (layer.backlog.get("sublayers"), layer.intent.get("sub_agent_scopes")):
            for x in src if isinstance(src, list) else []:
                x = x if isinstance(x, dict) else {"id": x}
                sid = str(x.get("scope_id") or x.get("id") or x.get("name") or "名前の無い子").strip()
                for base in (folder, self.root):
                    if x.get("path") and (base / str(x["path"])).resolve() in by_path:
                        sid = by_path[(base / str(x["path"])).resolve()]
                m = self.audit.MEM_SCOPE_RE.search(sid)
                if sid not in reg and sid not in found and m and (m.group(0) in reg or m.group(0) in found):
                    sid = m.group(0)
                written[sid] = x.get("status") or (sid if "status" not in x else None)
        out = []
        for sid in sorted(({*found, *kids, *written}) - {c["scope_id"]}):
            known = found.get(sid, []) + ([reg[sid]] if sid in reg else [])
            states = known or [re.sub(r"^.*?(?=completed)", "", str(written.get(sid) or ""))]
            if not all(CLOSED_RE.match(str(v or "").strip()) for v in states):
                out.append(sid)
        return out

    def layer(self, rel: str):
        args = (self.root, self.root / rel, self.today)  # 日付を受け取らない版の道具には渡さない
        return self.audit.Layer(*args[:len(inspect.signature(self.audit.Layer).parameters)])


def one_line(value, n: int | None = None) -> str:
    text = " ".join(str(value or "").split())
    return text if n is None or len(text) <= n else text[:n] + "…"


def success_criteria(intent: dict) -> list[str]:
    goal = intent.get("goal")
    sc = (goal.get("success_criteria") if isinstance(goal, dict) else None) or intent.get("success_criteria") or []

    def text(x) -> str:
        if isinstance(x, dict):
            x = next((x[k] for k in ("text", "criterion", "description", "condition") if x.get(k)),
                     " ".join(str(v) for v in x.values()))
        return one_line(x)
    return [t for t in map(text, sc if isinstance(sc, list) else [sc]) if t]


def in_progress_paths(env: Env) -> set[str]:
    """TODO の一覧の進行中の節に載っている案件のフォルダ（一覧が無い・読めないときは空）"""
    try:
        todo = env.pf.read_todo(env.root, env.cfg)
    except (OSError, ValueError):
        return set()
    return {k.rstrip("/") for k in env.pf.inflight_layers(todo, include_done=True)} if todo else set()


def row(env: Env, c: dict, t: dict, listed: set[str]) -> dict:
    layer = env.layer(c["layer_path"])
    a = env.audit
    open_tasks = [x for x in layer.raw_tasks if not x.get("recurrence")
                  and a.norm(x.get("status")) not in a.TASK_TERMINAL]
    done = [d for d in (a.to_date(x) for _, _, x in layer.tasks) if d]
    return {"scope_id": c["scope_id"], "layer": c["layer_path"].rstrip("/"), "all_done": t["all_done"],
            "name": one_line(layer.intent.get("display_name") or layer.intent.get("scope_name") or c["scope_id"]),
            "recurring": t["recurring"], "goal": one_line(a.goal_text(layer.intent)), "days": t["days"], "last": c["last_touched"],
            "last_done": max(done).isoformat() if done else None,
            "tasks": t["total"], "open": [one_line(x.get("name") or x.get("id")) for x in open_tasks],
            "in_progress": c["layer_path"].rstrip("/") in listed, "open_children": env.open_children(c)}


def rows(env: Env) -> list[dict]:
    """タスクが全部終わった案件 → TODO の一覧の進行中に無い案件 → 進行中に載っている案件の順。中では、最後にタスクを終えた日
    （無ければ最後の更新）の古い順。ファイルの更新日は、まとめて書き直されると新しくなるため"""
    listed, out = in_progress_paths(env), []
    for rel, cands in env.report().items():
        t = env.tidy.judge(cands, env.layer(rel), env.today)
        if t:
            out.append(row(env, cands[0], t, listed))
    return sorted(out, key=lambda r: (not r["all_done"], r["in_progress"], r["last_done"] or r["last"] or "", r["scope_id"]))


def why(r: dict) -> str:
    since = f"{r['days']}日前から更新が無い"
    if r["all_done"]:
        text = f"タスク{r['tasks']}件が全部終わっているのに、閉じていない（{since}）"
    elif r["recurring"]:
        text = f"繰り返しのタスクを含めて、{since}。残りのタスクは{r['tasks']}件中{len(r['open'])}件"
    elif r["tasks"] == 0:
        text = f"タスクがまだ1つも無い（{since}）"
    else:
        text = f"{since}。残りのタスクは{r['tasks']}件中{len(r['open'])}件"
    if r["last_done"]:
        text += f"。最後にタスクを終えたのは {r['last_done']}"
    return text


def show_rows(items: list[dict], total: int) -> None:
    if not total:
        print("片づける候補は無い")
        return
    done = sum(1 for r in items if r["all_done"])
    print(f"片づける候補 {total}件" + (f"のうち {len(items)}件" if len(items) < total else f"（タスクが全部終わった案件 {done}件）") + "\n")
    for n, r in enumerate(items, 1):
        print(f"{n}. {r['name']}（{r['scope_id']}）")
        print(f"   - 目的: {one_line(r['goal'], 90) or '書かれていない'}")
        print(f"   - 理由: {why(r)}")
        if r["open"]:
            print(f"   - 残り: {'／'.join(r['open'][:3])}" + (f" ほか{len(r['open']) - 3}件" if len(r["open"]) > 3 else ""))
        if r["in_progress"]:
            print("   - TODO の一覧の進行中に載っている")
        if r["open_children"]:
            print(f"   - この案件の下に、終わっていない案件がある: {'、'.join(r['open_children'])}")
        print(f"   - 場所: {r['layer']}")


def rel_of(env: Env, layer: str) -> str:
    p = Path(layer)
    return (p.resolve().relative_to(env.root.resolve()) if p.is_absolute() else p).as_posix().rstrip("/")


def find(env: Env, layer: str, ignore_keep: bool = False) -> tuple[dict, dict]:
    rel = rel_of(env, layer)
    cands = env.report().get(rel)
    t = env.tidy.judge(cands, env.layer(rel), env.today, ignore_keep) if cands else None
    if not t:
        raise Hold(f"{rel} は片づける候補に無い（もう片づいた・最近更新された・続けると決めた・動いている・パスが違う、のどれか）。候補でない案件を中止するときは /plc-lifecycle")
    return cands[0], t


def no_recovery_pending(folder: Path) -> None:
    if (folder / ".project-lifecycle-journal.json").exists():
        raise Hold("前の中止か再開が途中で止まっている。/plc-lifecycle の recover を先に行う")


def add_entry(env: Env, folder: Path, entry: dict) -> str:
    """案件の記録に1件足す。書いたファイルの名前を返す"""
    name, key = ("backlog.yaml", "refactoring_log") if (folder / "backlog.yaml").is_file() else ("intent.yaml", "review_log")
    with env.lifecycle.layer_write_lock(folder):
        no_recovery_pending(folder)
        before = read_raw(folder / name)
        write(folder / name, before, append_log(before, key, entry))
    return name


def check_entry(folder: Path, entry: dict) -> None:
    """書かずに、記録を足せる形かを確かめる"""
    no_recovery_pending(folder)
    name, key = ("backlog.yaml", "refactoring_log") if (folder / "backlog.yaml").is_file() else ("intent.yaml", "review_log")
    append_log(read_raw(folder / name), key, entry)


def read_raw(path: Path) -> str:
    """改行の文字（CRLF など）を変えずに読む"""
    with path.open(encoding="utf-8", newline="") as f:
        return f.read()


def append_log(text: str, key: str, entry: dict) -> str:
    """最上位の key の一覧の最後に entry を1件足した全文。ほかの行は変えない（読み直して照合する）"""
    old = yaml.safe_load(text) or {}
    if not isinstance(old, dict) or not isinstance(old.get(key) or [], list):
        raise Hold(f"{key} の形が違うので書き足せない")
    cr = "\r" if "\r\n" in text else ""
    if text and not text.endswith("\n"):
        text += cr + "\n"
    lines = text.split("\n")[:-1]
    at = next((i for i, l in enumerate(lines) if re.match(rf"{key}\s*:", l)), None)
    if at is None:
        lines, end, indent = lines + [f"{key}:{cr}"], len(lines) + 1, ""
    else:
        if not old.get(key):
            lines[at] = re.sub(rf"^({key}\s*:)[ \t]*(?:\[\s*\]|\{{\s*\}}|null|Null|NULL|~)?(?=\s|$)", r"\1", lines[at])  # 行末のコメントは残す
        end = at + 1
        while end < len(lines) and (not lines[end].strip() or lines[end][0] in " -#"):
            end += 1
        while end > at + 1 and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
            end -= 1
        first = next((l for l in lines[at + 1:end] if l.lstrip().startswith("- ")), "")
        indent = first[:len(first) - len(first.lstrip())]
    body = yaml.safe_dump([entry], allow_unicode=True, sort_keys=False, width=10 ** 6).rstrip("\n").split("\n")
    new = "\n".join(lines[:end] + [indent + b + cr for b in body] + lines[end:]) + "\n"
    try:
        ok = yaml.safe_load(new) == {**old, key: (old.get(key) or []) + [entry]}
    except yaml.YAMLError:
        ok = False
    if not ok:
        raise Hold(f"{key} に書き足すと、ほかの所が変わる。手で直す")
    return new


def write(path: Path, before: str | None, text: str) -> None:
    if (read_raw(path) if path.exists() else None) != before:
        raise Hold(f"{path.name} が途中で書き換えられた。やり直す")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".close_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(tmp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def quote_of(args) -> str:
    q = one_line(args.quote)
    if not q:
        raise Hold("本人の言葉（--quote）が空")
    return q


def keep(env: Env, args) -> str:
    c, t = find(env, args.layer)
    folder, until = env.root / c["layer_path"], env.today + timedelta(days=KEEP_DAYS)
    entry = {"date": env.today.isoformat(),
             "entry": f"止まっている案件の見直しで、本人が続けると決めた（{t['days']}日更新なし。本人「{quote_of(args)}」）",
             env.tidy.KEEP_FIELD: until.isoformat()}
    check_entry(folder, entry)
    if not args.yes:
        return f"予定: 続けると記録する（{until.month}/{until.day} まで候補から外れる）"
    name = add_entry(env, folder, entry)
    return f"続ける: {c['scope_id']}（{name} に記録した。{until.month}/{until.day} まで候補から外れる）"


def cancel(env: Env, args) -> str:
    c, _ = find(env, args.layer, ignore_keep=True)  # 続けると決めた後に、気が変わったときも使える
    folder = env.root / c["layer_path"]
    reason, quote = one_line(args.reason), quote_of(args)
    if not reason:
        raise Hold("中止の理由（--reason）が空")
    now = datetime.now().astimezone()
    decision = {"reason": reason, "decided_at": now.isoformat(timespec="seconds"), "approved_by": args.approved_by,
                "approval_ref": f"{args.where}での本人の回答（{now:%Y-%m-%d %H:%M}）「{quote}」", "retained_artifacts": ["."]}
    path = folder / "Documents" / "project-cancellation-decision.yaml"
    if path.exists():
        raise Hold("中止の判断の記録がもうある。plc-lifecycle の手順で中身を確かめて進める")
    if not (folder / "backlog.yaml").is_file():
        raise Hold("backlog.yaml が無い案件は、中止の道具が使えない。/plc-lifecycle で進める")
    if not path.parent.resolve().is_relative_to(folder.resolve()):
        raise Hold("案件の Documents が案件のフォルダの外を指しているので、中止の記録を書かない")
    left = env.open_children(c)
    note = f"。下の案件（{'、'.join(left)}）は中止にならず残る" if left else ""
    try:
        out = env.lifecycle.transition(env.db, folder, "cancelled", decision, apply=False)
    except ValueError as exc:
        if "PROJECT_LIFECYCLE_MIGRATION_REQUIRED" not in str(exc):
            raise
        raise Hold("この Registry は、まだ中止を記録できる形になっていない。最初の1回だけ、/plc-lifecycle の移行（project_lifecycle.py の "
                   "migrate。DB の控えを作ってから表を足す）を、本人の確認を取って行ってから、やり直す。"
                   "migrate の予定に already_migrated: true と出ても、記録の表が無いことがあるので、migrate --backup <控えのパス> --yes まで行う") from None
    except (AttributeError, TypeError, KeyError) as exc:
        raise Hold(f"intent.yaml か backlog.yaml の形が読めない（{type(exc).__name__}）。直してからやり直す") from None
    if not args.yes:
        return f"予定: {out['scope_id']} を {out['from']} から中止にする（タスクと成果物は残す{note}）"
    path.parent.mkdir(exist_ok=True)
    write(path, None, yaml.safe_dump(decision, allow_unicode=True, sort_keys=False))
    try:
        out = env.lifecycle.transition(env.db, folder, "cancelled", decision, apply=True)
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        now_status = str(env.layer(c["layer_path"]).status or "")
        if (folder / ".project-lifecycle-journal.json").exists() or now_status == "cancelled":
            raise Partial(f"中止が途中で止まった（{exc}）。/plc-lifecycle の recover で復旧する") from None
        path.unlink()  # 中止にはなっていないので、いま作った判断の記録を戻す
        raise Hold(f"中止にできなかった（{exc}）。ほかの会話が同じ案件を変えたかもしれないので、見直してからやり直す") from None
    return f"中止にした: {out['scope_id']}（タスクと成果物は残っている{note}）"


def check_record(folder: Path, criteria: list[str], path: Path) -> None:
    if not path.resolve().is_relative_to((folder / "Documents").resolve()):
        raise Hold("確認の記録は、案件の Documents/ の中に置く（後から確かめられるように）")
    check_items(folder, criteria, yaml.safe_load(path.read_text(encoding="utf-8")), path)


def check_items(folder: Path, criteria: list[str], record, path: Path | None = None) -> None:
    """確認の記録の中身を確かめる（apply_decisions.py は、案件に記録を書く前にも使う）"""
    items = record.get("criteria") if isinstance(record, dict) else None
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        raise Hold("確認の記録に criteria の一覧が無い")
    if [one_line(x.get("text")) for x in items] != criteria:
        raise Hold(f"確認の記録の成功条件が、案件の成功条件（{len(criteria)}件）と同じ文・同じ順でそろっていない")
    for n, x in enumerate(items, 1):
        if x.get("result") != "達成":
            raise Hold(f"成功条件 {n} が達成になっていない（{x.get('result')}）。残りは /04-operation か中止で扱う")
        ev = str(x.get("evidence") or "").split("#")[0].strip()
        target = (folder / ev).resolve()
        if not ev or not target.is_relative_to(folder.resolve()) or not target.is_file():
            raise Hold(f"成功条件 {n} の証拠のファイルが、案件のフォルダの中に無い（{ev or '空'}）")
        if target.name in MANAGED or (path and target == path.resolve()):
            raise Hold(f"成功条件 {n} の証拠が管理のファイルか確認の記録そのもの（{ev}）。成果物を示す")


def complete(env: Env, args) -> str:
    rel, quote = rel_of(env, args.layer), quote_of(args)
    c = next((x for x in env.report().get(rel, []) if x["primary"]), None)
    layer = env.layer(rel)
    folder = env.root / rel
    marks = [x for x in env.tidy.log_entries(layer) if x.get("tidy_decision") == "complete"]
    resume = bool(marks) and c is not None and c["kind"] == "intent_done_registry_open"  # 前の反映が途中で止まった
    if c is not None and str((c.get("registry") or {}).get("status")) == "cancelled":
        raise Hold("中止した案件。続けるときは /plc-lifecycle で再開してから")
    done = env.tidy.normal_statuses(layer)
    if c is not None and c["kind"] == env.tidy.STALE and done and all(s in env.tidy.TERMINAL for s in done) and not env.tidy.running(layer):
        raise Hold("終えた運用タスク（retired_at のあるもの）の status が completed になっていない。直してからやり直す")
    if env.tidy.running(layer):
        raise Hold(f"動いている運用タスクがある（{'、'.join(env.tidy.running(layer))}）。終える日と理由（retired_at・retired_reason）を書き、status を completed にしてから完了にする")
    if c is None or not (c["kind"] == env.tidy.ALL_DONE or resume):
        raise Hold("残りのタスクがあるか、タスクが1つも無いか、もう閉じている。残りがあれば /04-operation で終えてから完了にする")
    left = env.open_children(c)
    if left:
        raise Hold(f"この案件の下に、終わっていない案件がある（{'、'.join(left)}）。先にそちらを片づける")
    if not layer.all_terminal or any(s in ("cancelled", "dropped") for _, s, _ in layer.tasks) or not c["proposed_changes"]:
        raise Hold("終わっていないか取りやめたタスクがあるか、フォルダの写しが食い違う。/04-operation で目的の達成を確認する")
    criteria = success_criteria(layer.intent)
    if not criteria:
        raise Hold("案件に成功条件が書かれていない。/04-operation で目的の達成を確認する")
    check = Path(args.check) if Path(args.check).is_absolute() else env.root / args.check
    check_record(folder, criteria, check)
    where = check.resolve().relative_to(folder.resolve()).as_posix()
    digest = hashlib.sha256(check.read_bytes()).hexdigest()[:16]
    entry = {"date": env.today.isoformat(),
             "entry": f"成功条件{len(criteria)}件の達成を確認し、本人が完了と決めた（本人「{quote}」。確認の記録 {where}・sha256 {digest}）",
             "tidy_decision": "complete"}
    started = any(x.get("entry") == entry["entry"] for x in marks)  # 同じ言葉と同じ確認の記録で、もう書いてある
    a = env.audit
    approval = {"approvals": [{"candidate_id": c["candidate_id"], "decision": "approve", "alternative": None,
                               "from": [a.slim_change(x) for x in c["proposed_changes"]]}]}
    state = Path(args.state_dir) if args.state_dir else env.root / ".claude" / "db" / "status_hygiene"

    def apply(yes: bool):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "approval.json"
            path.write_text(json.dumps(approval, ensure_ascii=False), encoding="utf-8")
            code, results = a.run_apply(env.db, env.root, env.today, path, yes, state, echo=lambda *_: None)
        want = "applied" if yes else "would_apply"
        return None if not code and [r["result"] for r in results] == [want] else \
            "・".join(f"{r.get('result')}: {r.get('reason')}" for r in results) or f"code {code}"
    if not started:
        check_entry(folder, entry)
    bad = apply(False)
    if bad:
        hint = "。一度完了にしてから再開した案件は、/ppm-audit の反映（--allow-reapply）で進める" if "reapply" in bad else ""
        raise Hold(f"完了にできない（{bad}{hint}）")
    if not args.yes:
        return f"予定: {c['scope_id']} を完了にする（成功条件{len(criteria)}件は全部達成）"
    if not started:
        add_entry(env, folder, entry)
    try:
        bad = apply(True)
        if not bad and a.norm(env.layer(rel).summary_status) not in (None, "completed", "done"):
            a.write_yaml_status(folder / "backlog.yaml", "completed", summary=True)  # 前に途中で止まった分
    except (OSError, ValueError, sqlite3.Error, a.ApplyError) as exc:
        bad = str(exc)
    if bad:
        raise Partial(f"判断の記録は書いたが、状態の反映が止まった（{bad}）。同じコマンドをもう一度動かすと続きから進む")
    return f"完了にした: {c['scope_id']}（確認の記録 {where}）"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="List stalled or unclosed projects and apply the owner's choice one at a time.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=None, help="リポジトリのルート（既定は導入先のリポジトリか今のフォルダ）")
    common.add_argument("--db", default=None, help="Registry の DB（既定は共通の関数で決める）")
    common.add_argument("--today", default=None, help="YYYY-MM-DD（試験用）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    li = sub.add_parser("list", parents=[common])
    li.add_argument("--limit", type=int, default=5)
    li.add_argument("--all", action="store_true")
    li.add_argument("--json", action="store_true")
    for name in ("show", "keep", "cancel", "complete"):
        p = sub.add_parser(name, parents=[common])
        p.add_argument("--layer", required=True)
        if name != "show":
            p.add_argument("--quote", required=True, help="本人の言葉。- なら標準入力から読む")
            p.add_argument("--yes", action="store_true", help="書く（無ければ予定だけ）")
        if name == "cancel":
            p.add_argument("--reason", required=True)
            p.add_argument("--approved-by", default="本人")
            p.add_argument("--where", default="会話", help="本人が答えた場所（中止の記録に残す）")
        if name == "complete":
            p.add_argument("--check", required=True, help="成功条件の確認の記録（案件の Documents/ の中の YAML。リポジトリから見たパスか絶対パス）")
            p.add_argument("--state-dir", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if getattr(args, "quote", None) == "-":
        args.quote = sys.stdin.read()
    try:
        root = load("ppm_files", HERE.parent / "ppm" / "ppm_files.py").find_root(args.root)
        env = Env(root, Path(args.db) if args.db else None,
                  date.fromisoformat(args.today) if args.today else date.today())
        if args.cmd == "list":
            items = rows(env)
            part = items if args.all else items[:args.limit]
            if args.json:
                print(json.dumps({"total": len(items), "items": part}, ensure_ascii=False, indent=2))
            else:
                show_rows(part, len(items))
            return 0
        if args.cmd == "show":
            c, t = find(env, args.layer)
            show_rows([row(env, c, t, in_progress_paths(env))], 1)
            print("\n成功条件:")
            for n, t in enumerate(success_criteria(env.layer(c["layer_path"]).intent), 1):
                print(f"{n}. {t}")
            return 0
        if args.yes:
            env.check_write()
        print({"keep": keep, "cancel": cancel, "complete": complete}[args.cmd](env, args))
        return 0
    except Partial as exc:
        print(f"[途中で停止] {exc}", file=sys.stderr)
        return 3
    except (Hold, ValueError, RuntimeError, OSError, sqlite3.Error, yaml.YAMLError) as exc:
        print(f"[HOLD] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
