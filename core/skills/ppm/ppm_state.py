#!/usr/bin/env python3
"""進行中の案件・答えを待っている質問・今日の計画を、1つの JSON で返す。読むだけ。

    python3 .claude/skills/ppm/ppm_state.py            # 外の道具に渡す範囲（設定で許した仕事の案件の題名・状態・日付と、件数）
    python3 .claude/skills/ppm/ppm_state.py --full     # 手元の道具だけで使う（私生活の案件と、今日の計画の行の題名も入る）

出力の形と、何を伏せるかは README_ppm_state.md。どの範囲でも、タスクの名前・案件のファイルの場所・本文は返さない。
設定（.ai-plc/config.yaml の state_reader）が無ければ、題名は1つも出さず件数だけを返す。TODO の一覧が無い環境でも止まらない。
終了コード: 0＝返した（読めなかった所は problems に出る）／2＝TODO の一覧か設定が壊れている・PyYAML が無い・引数の誤り（JSON は出さない）
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

try:
    import yaml
except ImportError:  # main が案内を出して止まる
    yaml = None

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
FORMAT = 1
SUB_DEPTH = 5
DONE = {"completed", "done", "cancelled", "dropped"}
STATUSES = {"pending", "pending_init", "pending_inception", "planned", "active", "in_progress", "blocked", "deferred", "paused",
            "completed", "done", "cancelled"}
ASCII = str.maketrans("０１２３４５６７８９，．￥－＋＠", "0123456789,.¥-+@")
HIDE, MONEY = "（伏せた）", "（金額）"
_NUM = r"\d[\d,.]{0,20}"
_L, _R = r"(?<![A-Za-z0-9_])", r"(?![A-Za-z0-9_])"  # \b は日本語のすぐ隣で切れ目にならないので使わない
MASKS = (  # 題名や質問に書かれていても、どの範囲でも出さない。順番に当てる
    (re.compile(r"(?:https?|file|ssh)://[A-Za-z0-9\-._~:/?#@!$&'*+,;=%\[\]]+"), HIDE),
    (re.compile(_L + r"[A-Za-z0-9_.+-]+@[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+"), HIDE),
    (re.compile(r"(?<![A-Za-z0-9_/])(?:(?:Flow|Stock|Documents|Context|Sheets|scripts|tools|todo|Users|private|\.[a-z][A-Za-z0-9_-]*)/"
                r"(?=[^\s（）()「」、。]*[/.\d])|~/|/(?:Users|Volumes|private|tmp|opt|usr|etc)/)[^\s（）()「」、。]*"), HIDE),
    (re.compile(r"(口座(?:番号)?)\s*[:：=は]?\s*\d[\d-]{4,}"), r"\1" + HIDE),
    (re.compile(r"(パスワード|暗証番号|合言葉|トークン|(?i:password|passwd|token|secret|api[ _-]?key|PIN))"
                r"(?:\s*[:：=]\s*|(?:\s*は\s*|\s+)(?=[!-~]*\d))[!-~]{4,}"), r"\1" + HIDE),
    (re.compile(_L + r"(?:AKIA|ASIA|AIza|sk-|pk-|rk-|gh[opsu]_|github_pat_|xox[a-z]-|ntn_|secret_|glpat-|eyJ)[A-Za-z0-9._\-]{6,}"), HIDE),
    (re.compile(_L + r"[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}" + _R), HIDE),
    (re.compile(_L + r"(?:(?=[A-Za-z0-9_]*\d)(?=[A-Za-z0-9_]*[A-Za-z])[A-Za-z0-9_]{20,}|[A-Za-z0-9_]{32,})"), HIDE),
    (re.compile(r"(?<![\d/.\-])(?:\+81[- ]?\d|[（(]?0\d)\d{0,3}[）)]?[- ]?[（(]?\d{2,4}[）)]?[- ]?\d{3,4}(?![\d\-])"), HIDE),
    (re.compile(r"[¥$€]\s*" + _NUM + r"(?:\s*[万億千])?(?:\s*円)?|" + _L + r"(?i:JPY|USD|EUR)\s*" + _NUM + r"(?:\s*[万億千])?|"
                r"(?:" + _NUM + r"\s*[万億千]\s*){0,3}" + _NUM + r"\s*[万億千]{0,2}\s*(?:円|ドル|ユーロ|(?i:yen|jpy|usd|eur|dollars?)" + _R + r")|"
                r"[一二三四五六七八九十百千万億]{1,12}円|"
                + _NUM + r"\s*[万億](?!\s*(?:\d|件|人|個|回|行|字|文字|枚|本|社|歩|台|冊|語|秒|分|時間|トークン|PV|DL))"), MONEY),
)


def _load(skill: str, filename: str, modname: str):
    """隣のスキルの部品を読む（ほかの日次の道具と同じ名前で読み、同じモジュールを使い回す）"""
    if modname not in sys.modules:
        f = HERE.parent / skill / filename
        if not f.is_file():
            raise ImportError(f"{skill}/{filename} が見つからない")
        spec = importlib.util.spec_from_file_location(modname, f)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules[modname]
            raise
    return sys.modules[modname]


def _pf():
    return _load("ppm", "ppm_files.py", "ppm_files")


def _tw():
    return _load("ppm-todo", "todo_waiting.py", "ppm_todo_waiting")


def _li():
    return _load("ppm-inflight", "list_inflight.py", "ppm_list_inflight")


def _st():
    return _load("ppm-plan", "scheduled_today.py", "ppm_scheduled_today")


def _ip():
    return _load("ppm-todo", "inflight_programs.py", "ppm_inflight_programs")


def layer_dir(root: Path, rel: str) -> Path | None:
    """リポジトリの中のフォルダ。外を指すもの・場所として読めない文字は None"""
    try:
        return _st().layer_dir(root, rel)
    except (OSError, ValueError):
        return None


def clean(text: str) -> str:
    text = " ".join(_tw().LINK_RE.sub(lambda m: re.sub(r"^\[([^\]]*)\]\(.*$", r"\1", m.group(0)), text or "").translate(ASCII).split())
    for pattern, word in MASKS:
        text = pattern.sub(word, text)
    return text


def share_rule(root: Path) -> tuple[set, set]:
    """設定（.ai-plc/config.yaml の state_reader）で、題名を出してよいと決めた所属と種類。無ければ空＝何も出さない"""
    try:
        node = (yaml.safe_load((root / ".ai-plc" / "config.yaml").read_text(encoding="utf-8")) or {}).get("state_reader") or {}
        values = (node.get(k) or [] for k in ("share_affiliations", "share_kinds"))
        return tuple({str(x).strip() for x in ([v] if isinstance(v, str) else v)} - {"", "None"} for v in values)
    except Exception:  # noqa: BLE001 — 読めなければ出さない側に倒す
        return set(), set()


def marked(node) -> bool:
    """案件のどこかに、機密の欄（confidential… / 機密…）・privacy の印・中身の扱いの印（content_handling。手元の LLM 限定）があるか"""
    if isinstance(node, dict):
        for k, v in node.items():
            key = str(k).lower()
            if ("confidential" in key or "機密" in key or key.replace("-", "_") == "content_handling") and v not in (None, False, "", [], {}):
                return True
            if key == "extensions" and "privacy" in str(v).lower():
                return True
            if marked(v):
                return True
    return isinstance(node, list) and any(marked(v) for v in node)


def outside_ok(intent: dict, rule: tuple[set, set]) -> bool:
    """外の道具に題名を渡してよい案件か。設定で許した所属か種類で、機密の印の無いものだけ"""
    c = intent.get("classification")
    if not isinstance(c, dict) or marked(intent):
        return False
    aff, kind = (str(c.get(k) or "").strip() for k in ("affiliation", "kind"))
    return aff in rule[0] or kind in rule[1]


def _status(node) -> str:
    return str((node.get("status") if isinstance(node, dict) else None) or "").strip().lower()


def block(text: str, key: str) -> str:
    """YAML の本文から、いちばん上の段の key の部分だけを文字のまま取り出す（コメントの行は除く。無ければ空）"""
    if text.lstrip().startswith("{"):
        return text if key in text else ""
    out, inside = [], False
    for line in text.split("\n"):
        if line[:1] not in ("", " ", "\t", "-", "#", "]", "}"):
            inside = re.match(rf"[\"']?{key}[\"']?\s*:", line) is not None
        if inside and not line.lstrip().startswith("#"):
            out.append(line + "\n")
    return "".join(out)


class Cases:
    """案件の intent・親・見せてよいか"""

    def __init__(self, todo: dict | None, text: str, root: Path, db, full: bool):
        self.root, self.full, self.rule, self.broken = root, full, share_rule(root), 0
        self.private, self.reg_parent, self.cache = set(), {}, {}
        self.by_scope: dict[str, list] = {}   # scope → [案件のフォルダ…]（同じ ID のフォルダが複数あれば全部）
        self.kids: list | None = None  # [(親のフォルダ, 子の案件の一覧の本文, 一覧に書かれた場所)]
        self.registry_ok = self._read_registry(db)
        for p, inside in _li().iter_intents(root):
            if inside:
                self.read(p.parent.relative_to(root).as_posix(), count=False)
        if todo is None:
            return
        for it in _pf().inflight_items(todo, include_done=True):
            scope = str(self.read(it["layer"], count=not it["done"]).get("scope_id") or "").strip()
            if it["group"] == "private":  # 済みの行も含める
                self.private.update(filter(None, (scope, it["scope"])))
        lines = text.split("\n")
        starts = [s["line"] for s in todo["sections"]] + [len(lines) + 1]
        for s, end in zip(todo["sections"], starts[1:]):  # 案件のファイルを読めなくても、行に書かれた ID で私生活と分かるように
            if s["private"]:
                for line in lines[s["line"]:end - 1]:
                    self.private.update(re.findall(r"\bscope:\s*(\S+)", line))
                    for layer in re.findall(r"\blayer:\s*(.+?)\s*(?:\bscope:|-->|$)", line):
                        self.private.update(filter(None, [str(self.read(layer, count=False).get("scope_id") or "").strip()]))

    def _read_registry(self, db) -> bool:
        con = None
        try:
            con, _ = _ip().open_ro(db if db is not None else _ip().default_db(self.root), self.root)
            if con is None:
                return False
            cols = {x[1] for x in con.execute("PRAGMA table_info(projects)")}
            parent = "parent_scope" if "parent_scope" in cols else "NULL"
            self.reg_parent = {str(a): str(b or "") for a, b in con.execute(f"SELECT scope_id, {parent} FROM projects")}
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            if con is not None:
                con.close()

    def folder(self, layer) -> Path | None:
        """layer の注記の場所。リポジトリの外を指すものは読まない"""
        layer = str(layer or "").strip().rstrip("/")
        return None if not layer or "://" in layer else layer_dir(self.root, layer)

    def read(self, layer, count: bool = True) -> dict:
        d = self.folder(layer)
        if d is None:
            return {}
        self.read_folder(d)
        self.broken += bool(count and not self.cache[d])
        return self.cache[d]

    def read_folder(self, d: Path) -> dict:
        if d not in self.cache:
            data = _li()._read_yaml(d / "intent.yaml")
            data = data if isinstance(data, dict) else {}
            self.cache[d] = data
            scope = str(data.get("scope_id") or "").strip()
            if scope:
                self.by_scope.setdefault(scope, []).append(d)
        return self.cache[d]

    def parents(self, scope: str, folder: Path) -> set:
        """親の案件の ID。案件のファイルの parent_scope のほか、置き場所（親のフォルダの中）と、親の側に書かれた子の一覧も見る。
        親がいるはずなのに ID が分からなければ None を入れる"""
        out = {str(self.read_folder(folder).get("parent_scope") or "").strip()} - {"", "null", "None", "none"}
        above = [d for d in folder.parents if d != self.root and d.is_relative_to(self.root) and (d / "intent.yaml").is_file()]
        if folder.parent.name == "sublayers" and folder.parent.parent not in above:
            out.add(None)
        for d in above:
            out.add(str(self.read_folder(d).get("scope_id") or "").strip() or None)
        if self.kids is None:
            self.kids = list(self.child_lists())
        word = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(scope) + r"(?![A-Za-z0-9_-])")
        for d, text, places in self.kids:
            if d != folder and (folder in places or word.search(text)):
                out.add(str(self.read_folder(d).get("scope_id") or "").strip() or None)
        return out

    def child_lists(self):
        """案件（下の案件も）の backlog.yaml の sublayers と intent.yaml の sub_agent_scopes の部分。書き方がまちまちで、YAML が
        壊れていることもあるので、文字のまま照らす（ID が書いてあれば子とみなす。伏せる側に倒す）"""
        for base in _li().LAYER_BASES:
            for p in (self.root / base).rglob("intent.yaml"):
                d = p.parent
                if any(x in ("Documents", "Context") or x.startswith(".") for x in d.relative_to(self.root / base).parts):
                    continue
                text = ""
                for name, key in (("backlog.yaml", "sublayers"), ("intent.yaml", "sub_agent_scopes")):
                    try:
                        text += block((d / name).read_text(encoding="utf-8", errors="replace"), key)
                    except OSError:
                        continue
                if text:
                    paths = [x.strip().removesuffix("/intent.yaml") for x in re.findall(r"\bpath[\"']?\s*:\s*[\"']?([^\"'\n,}#]+)", text)]
                    places = set()
                    for x in filter(None, paths):
                        try:
                            places |= {(d / x).resolve(), (self.root / x).resolve()}
                        except (OSError, ValueError):  # 場所として読めない文字は飛ばす
                            continue
                    yield d.resolve(), text, places

    def show(self, scope, seen: tuple = ()) -> bool:
        """案件と、その親（parents と Registry の両方）を全部たどって、どれも見せてよいときだけ True。たどれなければ見せない
        （Registry を読めないときは、親が分からないので全部見せない）"""
        if self.full:
            return True
        if not self.registry_ok or not scope or scope in seen or scope in self.private:
            return False
        folders = self.by_scope.get(scope) or []
        if not folders or not all(outside_ok(self.read_folder(d), self.rule) for d in folders):
            return False
        parents = {self.reg_parent.get(scope, "").strip()} - {"", "null", "None", "none"}
        for d in list(folders):
            parents |= self.parents(scope, d)
        return all(self.show(p, (*seen, scope)) for p in parents - {scope})


def ready_tasks(root: Path, folder: Path, day: date) -> int | None:
    """始める時期の来たタスクの数（閉じていない子の案件の分も足す）。どこかの backlog.yaml を読めなければ None"""
    total, stack, seen = 0, [(folder, 0)], set()
    while stack:
        d, depth = stack.pop()
        if d in seen or not (d / "backlog.yaml").exists():
            continue
        seen.add(d)
        data = _li()._read_yaml(d / "backlog.yaml")
        if not isinstance(data, dict):
            return None
        tasks = data.get("tasks")
        for t in tasks if isinstance(tasks, list) else []:
            if isinstance(t, dict) and not t.get("recurrence") and _status(t) not in DONE:
                when = _st().scheduled_date(t.get("scheduled_for"))
                total += bool(when and when <= day)
        subs = data.get("sublayers")
        for sub in subs if isinstance(subs, list) and depth < SUB_DEPTH else []:
            if not isinstance(sub, dict) or _status(sub) in DONE or not str(sub.get("path") or "").strip():
                continue
            rel = str(sub["path"]).strip()
            for base in (d, root):  # 親のフォルダから見たパスか、リポジトリから見たパス
                child = layer_dir(root, (base / rel).relative_to(root).as_posix()) if not Path(rel).is_absolute() else None
                if child is not None and (child / "intent.yaml").is_file():
                    if _status(_li()._read_yaml(child / "intent.yaml")) not in DONE:
                        stack.append((child, depth + 1))
                    break
    return total


def deadline_of(title: str, intent: dict, day: date) -> date | None:
    dates = _tw().find_dates(title, day)
    return min(dates) if dates else _li()._as_date(intent.get("deadline"))


def plan_of(root: Path, cfg: dict, day: date, full: bool, problems: list) -> dict:
    out = {"state": "ok", "done": 0, "left": 0, "moved": 0, "daily_done": 0, "daily_left": 0}
    try:
        plan = _pf().read_will_do(root, cfg, day)
    except (OSError, ValueError) as exc:
        problems.append(f"今日の計画を読めない（{type(exc).__name__}）")
        return {"state": "unreadable"}
    if plan is None:
        return {"state": "missing"}
    words, items = dict(_pf().DISPOSITIONS), []
    for key, rows in plan["sections"].items():
        for it in rows:
            if key == "daily":
                out["daily_done" if it["done"] else "daily_left"] += 1
                continue
            out["done" if it["done"] else "moved" if it["disposition"] else "left"] += 1
            items.append({"title": clean(it["title"]), "first": key == "first", "done": it["done"],
                          "moved": words[it["disposition"]] if it["disposition"] and not it["done"] else None})
    if full:
        out["items"] = items
    return out


def build(root: Path, cfg: dict, day: date, full: bool = False, db=None) -> dict:
    root = Path(root).resolve()
    pf, tw = _pf(), _tw()
    problems: list[str] = []
    path = pf.todo_path(root, cfg)
    if path.exists():
        text = tw._read(path)
        todo = pf.parse_todo(text, cfg)
        questions = tw.open_questions(text, cfg)
    else:
        text, todo, questions = "", None, []
        problems.append("TODO の一覧がまだ無い")
    cases = Cases(todo, text, root, db, full)
    rows, hidden, no_backlog = [], 0, 0
    for it in pf.inflight_items(todo) if todo else []:
        intent = cases.read(it["layer"], count=False)
        scope = str(intent.get("scope_id") or "").strip() or None
        if not (full or (it["group"] != "private" and cases.show(scope))):
            hidden += 1
            continue
        folder = cases.folder(it["layer"])
        count = ready_tasks(root, folder, day) if folder else 0
        no_backlog += count is None
        status, deadline = _status(intent), deadline_of(it["title"], intent, day)
        rows.append({"id": scope, "title": clean(it["title"]), "group": it["group"],
                     "subgroup": clean(it["subgroup"]) if it["subgroup"] else None,
                     "status": status if status in STATUSES else None,
                     "deadline": deadline.isoformat() if deadline else None,
                     "waiting": sum(1 for q in questions if scope and q["scope"] == scope), "ready_tasks": count})
    waiting = [{"id": q["scope"], "title": clean(q["name"]), "question": clean(q["question"]), "since": q["since"]}
               for q in questions if cases.show(q["scope"])]
    if cases.broken:
        problems.append(f"案件のファイルを読めなかったものが {cases.broken}件ある（既定の範囲では伏せた数に入る）")
    if no_backlog:
        problems.append(f"タスクの一覧を読めなかった案件（下の案件を含む）が {no_backlog}件ある（ready_tasks は null）")
    if not cases.registry_ok:
        problems.append("Registry を読めないので、親の案件を確かめられない（既定の範囲では題名を全部伏せた）")
    if not full and not any(cases.rule):
        problems.append("題名を出してよい案件が設定されていない（.ai-plc/config.yaml の state_reader）")
    return {"format": FORMAT, "date": day.isoformat(), "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "scope": "full" if full else "work", "in_progress": rows, "waiting": waiting,
            "today": plan_of(root, cfg, day, full, problems),
            "hidden": {"in_progress": hidden, "waiting": len(questions) - len(waiting)}, "problems": problems}


def read(day: date, full: bool = False, root=None, db=None) -> dict:
    """場所を決めて読む（コマンドと MCP の口の両方が使う）"""
    pf = _pf()
    here = pf.find_root(root)
    base, cfg = pf.context(here if root is not None else _tw().shared_root(here), warn=lambda _msg: None)
    return build(base, cfg, day, full, db)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Portfolio state as one JSON document (read-only).")
    ap.add_argument("--full", action="store_true", help="私生活の案件と、今日の計画の行の題名も入れる（手元の道具だけで使う）")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD（既定は今日）")
    ap.add_argument("--root", default=None, help="リポジトリのルート（既定は導入先のリポジトリか今のフォルダ）")
    ap.add_argument("--db", default=None, help="Registry の DB（既定は共通の関数で決める）")
    args = ap.parse_args(argv)
    if yaml is None:
        print(f"[HOLD] この Python（{sys.executable}）に PyYAML が無いので読めない（pip install pyyaml）", file=sys.stderr)
        return 2
    try:
        day = date.fromisoformat(args.date) if args.date else date.today()
        data = read(day, args.full, args.root, args.db)
    except (_tw().ApplyError, ImportError, OSError, ValueError) as exc:
        print(f"[HOLD] 状態を読めない: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
