#!/usr/bin/env python3
"""AI-PLC の案件（Layer）を手元のLLMの作業フォルダへ渡し、結果を戻す。

  渡す: python3 handoff.py give --layer <Layer> [--work <作業フォルダ>] [--task T001 ...] [--input <Layer の中のファイル> ...] [--write]
  戻す: python3 handoff.py take --layer <Layer> [--work <作業フォルダ>] [--reviewed T001 ...] [--write]
  取り消す: python3 handoff.py cancel --layer <Layer> [--work <作業フォルダ>] [--write]   （戻せなくなったとき。渡した分は消さずに _taken/ へ移す）

作業フォルダは、指定しなければ .ai-plc/config.yaml の local_llm.work_dir（既定 ~/LocalLLM-normal。無ければ作る）。戻す・取り消すでは、渡したときの場所。
つなぎ先の設定（local_llm）が無いときは、案内だけを出して終わる（終了コード 0）。設定の項目は settings.py の説明にある。
--write が無ければ、何が変わるかを表示するだけで書かない。
手元のLLMが完了にしたタスクは、--reviewed で「人かいつもの AI が資料と見比べた」と指定するまで Layer では完了にしない。
中身を Layer へ写すので、中身を LocalLLM 限定にする案件には使わない（restricted.py を使う）。
終了コード: 0=できた（または表示した） / 1=止めた（何も書いていない）
"""
import argparse, copy, datetime, difflib, hashlib, importlib.util, json, os, re, shutil, sqlite3, stat, sys
sys.dont_write_bytecode = True
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_case, settings
from check_case import yaml

KIT = Path(__file__).resolve().parent.parent / "Kit"
OPENER = "open_openwork.command"
OPEN = ("pending", "in_progress", "blocked")
WHOLE = "。案件全体の確認は"
WAIT = "手元のLLMの確認は合格。人かいつもの AI が資料と見比べるまで完了にしない"


class Stop(Exception):
    pass


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def file_sha(p):
    return sha(p.read_bytes()) if p.is_file() else None


def put(path, data):
    """途中で止まっても半端なファイルを残さないように書く"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    mode = stat.S_IMODE(path.stat().st_mode) if path.is_file() else None
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666 if mode is None else 0o600), "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    if mode is not None:  # 前のファイルの権限を引き継ぐ
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def load(path):
    try:
        d = yaml.load(path.read_text(encoding="utf-8"), check_case.Loader)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, TypeError, ValueError) as e:
        raise Stop(f"{path.name} を読めない: {str(e).splitlines()[0]}")
    if not isinstance(d, dict):
        raise Stop(f"{path.name} の形が違う")
    return d


def inside(base, rel, what):
    """base の中のパスだけを返す（リンクで外へ出るものも止める）"""
    p = (base / str(rel)).resolve()
    if not p.is_relative_to(base.resolve()) or p == base.resolve():
        raise Stop(f"{what}が決めた場所の外にある: {rel}")
    return p


LOCAL_ONLY = re.compile(r"""^[^#\n]*:[ \t]*["']?local-only\b""", re.M)


def has_mark(v, seen=()):
    """YAML として読んだ中に、値が local-only の項目があるか（書き方〔1行の形・次の行の値・型の印・別名〕によらない）"""
    if isinstance(v, str):
        return v.strip().lower().replace("_", "-") == "local-only"
    if not isinstance(v, (dict, list)) or id(v) in seen:
        return False
    return any(has_mark(x, (*seen, id(v))) for x in (v.values() if isinstance(v, dict) else v))


def local_only(intent, name):
    """intent.yaml に LocalLLM限定 の印があるか。YAML として読んだ値で見て、文字の形でも念のため見る。読めなければ止める"""
    try:
        text = intent.read_text(encoding="utf-8")
        return has_mark(yaml.safe_load(text)) or bool(LOCAL_ONLY.search(text))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, TypeError, ValueError, RecursionError):
        raise Stop(f"{name}の intent.yaml を読めず、LocalLLM限定 の印があるか確かめられない")


def registry(root):
    """root の台帳（DB）の場所。場所を決める部品（aiplc_paths.py）があればそれに従う"""
    for d in (root / ".claude/db", root / ".cursor/db"):
        if (d / "aiplc_paths.py").is_file():
            spec = importlib.util.spec_from_file_location("aiplc_paths", d / "aiplc_paths.py")
            spec.loader.exec_module(mod := importlib.util.module_from_spec(spec))
            p = Path(mod.db_path())
        else:
            p = d / "ai_plc.db"
        if p.is_file():
            return p
    return None


def ask_registry(db, scope):
    """台帳にある案件の (有無, LocalLLM限定 の印, Layer のパス)。印や場所の列が無い台帳では、その分は空にする"""
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        cols = lambda t: {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
        have, mark = cols("projects"), cols("project_classification")
        if "scope_id" not in have:
            return False, False, None
        row = con.execute(f"SELECT {'top_page_url' if 'top_page_url' in have else 'NULL'} FROM projects WHERE scope_id=?", (scope,)).fetchone()
        local = {"scope_id", "content_handling"} <= mark and con.execute(
            "SELECT 1 FROM project_classification WHERE scope_id=? AND content_handling='local-only'", (scope,)).fetchone()
        return bool(row), bool(local), row[0] if row else None
    except sqlite3.Error as e:
        raise Stop(f"親の案件の印を台帳で確かめられない: {e}")
    finally:
        con.close()


def parent_of(intent):
    """intent.yaml の parent_scope。none・null・空の文字は「親なし」（空の文字を返す）"""
    parent = str(intent.get("parent_scope") or "").strip()
    return "" if parent in ("null", "None", "none") else parent


def places(path):
    """リンクを解く前と解いた後の場所。リンクが無ければ1つ。.. のせいで解く前の場所が別の所になるときは、解いた後だけ"""
    real, seen = Path(path).resolve(), Path(os.path.abspath(path))
    return list(dict.fromkeys([seen, real] if seen.resolve() == real else [real]))


def seen_from(path, root=None):
    """案件のフォルダの場所。Flow がリポジトリの外へのリンクなら、リポジトリから見た場所と、解いた後の場所の両方"""
    root, real = settings.find_root(root), Path(path).resolve()
    flow = (root / "Flow").resolve()
    mine = [root / "Flow" / real.relative_to(flow)] if real.is_relative_to(flow) else []
    return list(dict.fromkeys(p for d in (*mine, path) for p in places(d)))


def marked_parent(folders, parent):
    """LocalLLM限定 の印がある親の案件。上のフォルダと parent_scope（パスか ID）をたどる。folders は seen_from() の場所"""
    up, starts, found = list(dict.fromkeys(p for f in folders for p in f.parents)), [], not parent
    if parent:
        starts = [d for b in (*folders, *up) for d in places(b / parent) if (d / "intent.yaml").is_file()]
        found = bool(starts)
        if not starts:
            starts = [d for d in up if (d / "intent.yaml").is_file() and load(d / "intent.yaml").get("scope_id") == parent]
        base, db = next(((d, p) for d in up if (p := registry(d))), (None, None))
        if not starts and db:
            found, mark, top = ask_registry(db, parent)
            if mark:
                return parent
            top = base / top if top and "://" not in top else None  # 台帳の top_page_url は Layer のパス
            if top and (top / "intent.yaml").is_file() and load(top / "intent.yaml").get("scope_id") == parent:
                starts = places(top)
            elif found:  # 台帳の印は写しなので、無いことの証拠にしない
                raise Stop(f"親の案件（{parent}）の intent.yaml を開けず、LocalLLM限定 の印があるか確かめられない（parent_scope に親の Layer のパスを書く。親が限定なら、この案件にも印を書く）")
        found = found or bool(starts)
    if not found:
        raise Stop(f"親の案件が見つからず、LocalLLM限定 の印があるか確かめられない: {parent}")
    for d in dict.fromkeys([*up, *(x for s in starts for x in (s, *s.parents))]):
        if (d / "intent.yaml").is_file() and local_only(d / "intent.yaml", f"親の案件（{d.name}）"):
            return d.name
    return None


class Layer:
    def __init__(self, path, active=True, restricted=False, root=None):
        self.path = Path(path).resolve()
        self.intent = load(self.path / "intent.yaml")
        self.text = ""
        self.backlog = load(self.path / "backlog.yaml")
        self.text = (self.path / "backlog.yaml").read_bytes().decode("utf-8")
        self.id = self.intent.get("scope_id")
        if not isinstance(self.id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", self.id):
            raise Stop("intent.yaml の scope_id が無いか、フォルダ名に使えない")
        if active and not restricted and local_only(self.path / "intent.yaml", "この案件"):
            raise Stop("中身が LocalLLM限定 の案件は、この道具では受け渡せない（restricted.py を使う）")
        if active and not restricted and (up := marked_parent(seen_from(path, root), parent_of(self.intent))):
            raise Stop(f"親の案件（{up}）が LocalLLM限定。この案件の intent.yaml にも content_handling: local-only を書き、restricted.py を使う")
        if active and self.intent.get("status") != "active":
            raise Stop(f"案件が進行中ではない（status: {self.intent.get('status')}）")
        tasks = self.backlog.get("tasks")
        if not isinstance(tasks, list) or not all(isinstance(t, dict) and isinstance(t.get("id"), str) for t in tasks):
            raise Stop("backlog.yaml のタスクの形が違う")
        self.tasks = {t["id"]: t for t in tasks}
        if len(self.tasks) != len(tasks):
            raise Stop("backlog.yaml のタスクの ID が重なっている")
        goal = self.intent.get("goal")
        self.goal = one_line(goal.get("description") if isinstance(goal, dict) else goal)
        self.criteria = items(goal.get("success_criteria") if isinstance(goal, dict) else None, "案件の完了条件")
        self.record = self.path / "Context" / "handoff" / "record.json"

    def state(self, ids, tasks=None):
        """渡したタスクと目的が、渡した後に変わっていないかを見るための値"""
        tasks = tasks or self.tasks
        return sha([self.goal, self.criteria, [tasks.get(i) for i in ids]])


def one_line(v):
    return " ".join(str(v or "").split())


def items(v, what):
    """完了条件などの一覧を、1行ずつの文にそろえる"""
    out = []
    if isinstance(v, dict):
        v = [{k: w} for k, w in v.items()]
    for x in v if isinstance(v, list) else [] if v is None else [v]:
        if isinstance(x, dict) and len(x) == 1:
            (k, w), = x.items()
            x = f"{k}: {w}" if isinstance(w, (str, int, float)) else None
        if not isinstance(x, (str, int, float)) or not one_line(x):
            raise Stop(f"{what}に、文ではない項目がある")
        out.append(one_line(x))
    return out


def needs(t):
    """タスクの dependencies（前に要るタスクの ID の一覧）"""
    v = t.get("dependencies")
    if v is not None and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
        raise Stop(f"{t['id']} の dependencies が、タスクの ID の一覧ではない")
    return v or []


def real_dir(path, what):
    if path.exists() and path.resolve() != path.parent.resolve() / path.name:
        raise Stop(f"{what}がリンクになっている: {path}")


def edit_tasks(text, changes):
    """backlog.yaml の指定したタスクの項目だけを書き換える。ほかの項目が1つでも変わるなら止める"""
    if "\r" in text:
        raise Stop("backlog.yaml の改行が CRLF になっている")
    before = yaml.safe_load(text)
    lines = text.split("\n")
    for tid, fields in changes.items():
        head = [i for i, l in enumerate(lines) if re.fullmatch(rf"\s*- id:\s*[\"']?{re.escape(tid)}[\"']?(?:\s+#.*|\s*)", l)]
        if len(head) != 1:
            raise Stop(f"backlog.yaml の {tid} の場所が分からない")
        pad = " " * (lines[head[0]].index("-") + 2)
        end = next((i for i in range(head[0] + 1, len(lines)) if lines[i].strip() and not lines[i].startswith(pad)), len(lines))
        for key, value in fields.items():
            at = [i for i in range(head[0], end) if lines[i].startswith(f"{pad}{key}:")]
            new = [] if value is None else [f"{pad}{key}: {value if key == 'status' else json.dumps(value, ensure_ascii=False)}"]
            if key == "status" and new and at and (m := re.search(r"\s+#.*$", lines[at[0]])):
                new[0] += m.group(0)  # 行末のコメントは残す
            if at:
                lines[at[0]:at[0] + 1] = new
                end += len(new) - 1
            elif new:
                lines[end:end] = new if lines[end - 1].strip() else []
                if not lines[end - 1].strip():
                    k = max(i for i in range(head[0], end) if lines[i].strip()) + 1
                    lines[k:k] = new
                end += 1
    out = "\n".join(lines)
    want = copy.deepcopy(before)
    for t in want["tasks"]:
        for key, value in changes.get(t["id"], {}).items():
            t.pop(key, None)
            if value is not None:
                t[key] = value
    try:
        ok = yaml.safe_load(out) == want
    except yaml.YAMLError:
        ok = False
    if not ok:
        raise Stop("backlog.yaml を安全に書き換えられない（1行で書かれていない項目がある）")
    return out


def case_text(d):
    q = lambda v: json.dumps(v, ensure_ascii=False)
    items = lambda v, pad: "".join(f"\n{pad}- {q(x)}" for x in v) if v else " []"
    s = f"case_id: {q(d['case_id'])}\nname: {q(d['name'])}\ngoal: {q(d['goal'])}\ndone_when:{items(d['done_when'], '  ')}\ntasks:\n"
    for t in d["tasks"]:
        s += (f"  - id: {q(t['id'])}\n    name: {q(t['name'])}\n    depends_on: {q(t['depends_on'])}\n    status: {t['status']}\n"
              f"    output: {q(t['output'])}\n    done_when:{items(t['done_when'], '      ')}\n    check: []\n    note: {q(t['note'])}\n")
    return s + f"case_check: []\nlog:{items(d['log'], '  ')}\n"


def fixed(case):
    """手元のLLMが変えてはいけない所"""
    return {"case_id": case["case_id"], "name": case["name"], "goal": case["goal"], "done_when": case["done_when"],
            "tasks": [{k: t[k] for k in ("id", "name", "depends_on", "output", "done_when")} for t in case["tasks"]]}


def show(name, a, b):
    print("".join(difflib.unified_diff((a or "").splitlines(True), b.splitlines(True), f"{name}（今）", f"{name}（後）", n=1)) or f"{name}: 変更なし")


def read_record(layer):
    if not layer.record.is_file():
        return None
    try:
        rec = json.loads(layer.record.read_text(encoding="utf-8"))
        return {**rec, "work": rec["work"], "set": rec["set"]}
    except (ValueError, KeyError, TypeError):
        raise Stop("渡したときの記録（Context/handoff/record.json）を読めない")


def same_work(rec, work):
    if rec["work"] != str(work):
        raise Stop(f"渡した作業フォルダと違う。--work は {rec['work']} にする")


def free(work, name):
    n = 1
    while (p := work / "cases" / "_taken" / f"{name}-{n}").exists():
        n += 1
    return p


def give(a):
    try:
        conf = settings.load(a.root)
    except settings.Bad as e:
        raise Stop(e)
    y, today = Layer(a.layer, root=a.root), datetime.date.today().isoformat()
    work, rec = Path(a.work or conf["work_dir"]).expanduser().resolve(), read_record(y)
    if work.is_relative_to(y.path) or y.path.is_relative_to(work):
        raise Stop("作業フォルダは Layer と別の場所にする")
    if not y.goal or not y.criteria:
        raise Stop("intent.yaml に目的か完了条件が無い")
    ids = list(dict.fromkeys(a.task)) or [i for i, t in y.tasks.items() if t.get("status") in OPEN]
    if not ids:
        raise Stop("渡せるタスクが無い")
    tasks, files, outs, drafts = [], {}, {}, {}

    def add(path):
        name = path.name
        if name in files and files[name] != path:
            raise Stop(f"同じ名前の資料が2つある: {name}")
        files[name] = path

    for i in ids:
        t = y.tasks.get(i)
        if not t or t.get("status") not in OPEN:
            raise Stop(f"{i} は無いか、もう終わっている")
        ac, out = items(t.get("acceptance_criteria"), f"{i} の完了条件"), t.get("output")
        if not ac:
            raise Stop(f"{i} に完了条件が無い")
        if not isinstance(out, str) or not out.startswith("Documents/") or not out.endswith((".md", ".txt", ".csv")):
            raise Stop(f"{i} の成果物が Documents/ の中の文書（md・txt・csv）ではない: {out}")
        dst = inside(y.path / "Documents", out[len("Documents/"):], f"{i} の成果物")
        name = "output/" + Path(out).name
        if name in outs.values():
            raise Stop(f"成果物の名前が重なっている: {name}")
        outs[i], deps = name, []
        for d in needs(t):
            s = (y.tasks.get(d) or {}).get("status")
            if d in ids:
                deps.append(d)
            elif s == "completed":
                p = inside(y.path, y.tasks[d].get("output"), f"{d} の成果物")
                if not p.is_file():
                    raise Stop(f"先に終わった {d} の成果物が無い: {y.tasks[d].get('output')}")
                add(p)
            else:
                raise Stop(f"{i} の前に要る {d} が終わっていない")
        words = [str(t.get("description") or "")] + [f"守ること: {g}" for g in items(t.get("guardrails"), f"{i} の守ること")]
        if dst.exists() and not (dst.is_file() and not dst.read_bytes().strip()):  # 空のファイルは書きかけとみなさない
            try:
                dst.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                raise Stop(f"{i} の書きかけの成果物を読めない")
            drafts[name] = dst
            words.insert(0, f"書きかけの {name} がある。最初に読み、残せる所を残して続ける。")
        note = one_line(" ".join(words))
        tasks.append({"id": i, "name": one_line(t.get("name")), "depends_on": deps, "status": "pending", "output": name,
                      "done_when": [x for x in ac if x.rstrip("。") != check_case.LAST] + [check_case.LAST], "note": note})
    for f in a.input:
        p = Path(f).resolve()
        if not p.is_relative_to(y.path) or not p.is_file():
            raise Stop(f"資料は Layer の中のファイルだけを渡せる: {f}")
        add(p)
    case = {"case_id": y.id, "name": one_line(y.intent.get("display_name") or y.intent.get("scope_name")), "goal": y.goal,
            "done_when": y.criteria, "tasks": tasks, "log": [f"{today} いつもの AI の側から渡した"]}
    folder, old = work / "cases" / y.id, None
    real_dir(work / "cases", "作業フォルダの cases")
    prev = Path(rec["work"]) / "cases" / y.id if rec else folder
    if (rec and not rec["taken_case"]) or (prev.exists() and (not rec or rec["taken_case"] != file_sha(prev / "case.yaml"))):
        raise Stop(f"前に渡した分がまだ戻っていない（先に take で戻すか、cancel で取り消す）: {prev}")
    if folder.exists():
        old = free(work, y.id)
    edit_tasks(y.text, {i: {"status": "completed", "local_llm": "x", "completed_at": today, "executed_by": "local-llm"} for i in ids})  # 戻すときに書ける形かを先に確かめる
    text = edit_tasks(y.text, {i: {"status": "in_progress", "local_llm": f"{today} 手元のLLMへ渡した"} for i in ids})
    new = {t["id"]: t for t in yaml.safe_load(text)["tasks"]}
    record = {"case_id": y.id, "work": str(work), "set": {i: "in_progress" for i in ids}, "given": today, "tasks": ids, "layer_states": [y.state(ids), y.state(ids, new)], "case_fixed": sha(fixed(case)),
              "inputs": {n: file_sha(p) for n, p in files.items()}, "outputs": {i: file_sha(y.path / y.tasks[i]["output"]) for i in ids}, "taken_case": None,
              "before": {i: {"status": y.tasks[i]["status"], "output": file_sha(y.path / y.tasks[i]["output"])} for i in ids}}
    print(f"渡すタスク: {', '.join(ids)}\n渡す資料: {', '.join(files) or 'なし'}\n渡す書きかけの成果物: {', '.join(drafts) or 'なし'}\n作業フォルダ: {folder}")
    if old:
        print(f"前に渡した分の移動先: {old}")
    show("case.yaml", "", case_text(case))
    show("backlog.yaml", y.text, text)
    kit = {"AGENTS.md": (KIT / "AGENTS.md").read_bytes(), "opencode.jsonc": settings.opencode(conf, conf["api_key_file"]).encode(), OPENER: settings.normal_opener(conf).encode()}
    if old_kit := [n for n, data in kit.items() if (work / n).is_file() and file_sha(work / n) != sha(data)]:
        print(f"注意: 作業フォルダの {', '.join(old_kit)} が、今の設定や手順書と違う（作り直すなら、別の名前に変えてからもう一度 give を動かす）")
    if warn := settings.notice(conf):
        print(warn)
    if not a.write:
        return print("表示だけ。書くには --write を付ける")
    if old:
        old.parent.mkdir(parents=True, exist_ok=True)
        os.replace(folder, old)
    for n, data in kit.items():
        if not (work / n).exists():
            put(work / n, data)
            os.chmod(work / n, 0o755 if n == OPENER else 0o644)
    put(y.record, json.dumps(record, ensure_ascii=False, indent=1))
    (folder / "output").mkdir(parents=True)
    (folder / "input").mkdir()
    for n, p in files.items():
        shutil.copyfile(p, folder / "input" / n)
    for n, p in drafts.items():
        shutil.copyfile(p, folder / n)
    put(folder / "case.yaml", case_text(case))
    put(y.path / "backlog.yaml", text)
    print("渡した")


def take(a):
    y, today = Layer(a.layer), datetime.date.today().isoformat()
    rec = read_record(y)
    if not rec or rec.get("case_id") != y.id:
        raise Stop("この案件を渡した記録が無い")
    work = Path(a.work or rec["work"]).expanduser().resolve()
    same_work(rec, work)
    ids, folder = rec["tasks"], work / "cases" / y.id
    for p, what in ((folder.parent, "作業フォルダの cases"), (folder, "案件のフォルダ"), (folder / "output", "output/"), (folder / "input", "input/")):
        real_dir(p, what)
    case_file = folder / "case.yaml"
    data = case_file.read_bytes() if case_file.is_file() else b""
    case = load(case_file)
    got = [t.get("id") for t in case["tasks"] if isinstance(t, dict)] if isinstance(case.get("tasks"), list) else []
    if unknown := [str(i) for i in got if i not in ids]:
        raise Stop(f"渡していないタスクがある: {', '.join(unknown)}")
    problems, _ = check_case.check(folder)
    if problems:
        raise Stop("点検で問題が見つかった\n  - " + "\n  - ".join(problems))
    if sha(fixed(case)) != rec["case_fixed"]:
        raise Stop("目的・タスク・完了条件のどれかが、渡したときから書き換わっている（手元のLLM側を元に戻すか、cancel で取り消して渡し直す）")
    inputs = {p.name: file_sha(p) for p in (folder / "input").iterdir() if p.name != ".gitkeep"} if (folder / "input").is_dir() else {}
    if inputs != rec["inputs"]:
        raise Stop("渡した資料が書き換わっているか、増減している")
    if y.state(ids) not in rec["layer_states"]:
        raise Stop("渡した後に、Layer 側の目的かタスクが変わっている（Layer を元に戻すか、cancel で取り消して渡し直す）")
    if bad := [i for i in a.reviewed if i not in ids or next(t for t in case["tasks"] if t["id"] == i)["status"] != "completed"]:
        raise Stop(f"--reviewed に、手元のLLMが完了にしていないタスクがある: {', '.join(bad)}")
    failed = [f"{case['done_when'][c['n'] - 1]}（{one_line(c['evidence'])}）" for c in case["case_check"] if c["result"] != "ok"]
    whole = "未実施" if not case["case_check"] else "合格" if not failed else "不合格: " + "／".join(failed)
    changes, copies, new_out = {}, {}, dict(rec["outputs"])
    for t in case["tasks"]:
        i, s = t["id"], t["status"]
        n_ok = sum(c["result"] == "ok" for c in t["check"])
        src = folder / t["output"]
        if src.is_file():
            src, dst = inside(folder / "output", Path(t["output"]).name, f"{i} の成果物"), inside(y.path / "Documents", y.tasks[i]["output"][len("Documents/"):], f"{i} の成果物")
            body, now = src.read_bytes(), file_sha(dst)
            try:
                body.decode("utf-8")
            except UnicodeDecodeError:
                raise Stop(f"{i} の成果物が文字のファイルではない")
            if not body.strip():
                raise Stop(f"{i} の成果物が空")
            if now not in (rec["outputs"][i], sha(body)):
                raise Stop(f"{i} の成果物が、渡した後に Layer 側で変わっている")
            if now != sha(body):
                copies[dst] = body
            new_out[i] = sha(body)
        if i in a.reviewed and new_out[i] != rec["outputs"][i]:
            raise Stop(f"{i} は、先に --reviewed なしで戻し、Layer に入った成果物を読んでから指定する")
        was_done = y.tasks[i].get("status") == "completed" and new_out[i] == rec["outputs"][i]
        suffix = f"{WHOLE}{whole}" if failed else ""
        if s == "completed" and was_done:
            line = str(y.tasks[i].get("local_llm") or "")
            if line.split(WHOLE)[0] + suffix != line:  # 全体の確認は全タスクの完了後に行うので、完了済みの行にも残す
                changes[i] = {"local_llm": line.split(WHOLE)[0] + suffix}
            continue
        reviewed, count = i in a.reviewed, f"条件 {n_ok}/{len(t['done_when'])} が合格"
        line = {"completed": f"手元のLLMが実行。{count}。" + ("人かいつもの AI が資料と見比べた" if reviewed else WAIT),
                "blocked": f"手元のLLMが実行。{count}。足りないこと: {one_line(t['note'])}",
                "in_progress": "手元のLLMが途中まで実行", "pending": "手元のLLMへ渡した"}[s]
        changes[i] = {"status": "in_progress" if s == "completed" and not reviewed else s,
                      "local_llm": f"{today} {line}{suffix}",
                      "completed_at": today if s == "completed" and reviewed else None}
        if s == "completed":
            changes[i]["executed_by"] = "local-llm"  # 台帳へは分類の道具（registry_viewer/classify.py sync）で写す
    text = edit_tasks(y.text, changes)
    print(f"点検: 問題なし\n案件全体の確認: {whole}")
    for dst, body in copies.items():
        show(str(dst.relative_to(y.path)), dst.read_text(encoding="utf-8") if dst.is_file() else "", body.decode("utf-8"))
    show("backlog.yaml", y.text, text)
    if wait := [t["id"] for t in case["tasks"] if t["status"] == "completed" and changes.get(t["id"], {}).get("status") == "in_progress"]:
        print(f"確認待ち: {', '.join(wait)}（資料と見比べた後に --reviewed で指定する）")
    if not a.write:
        return print("表示だけ。書くには --write を付ける")
    new = {t["id"]: t for t in yaml.safe_load(text)["tasks"]}
    for dst, body in copies.items():
        if dst.is_file():  # 置き換える前の版を残す
            put(y.record.parent / "replaced" / f"{dst.stem}-{file_sha(dst)[:8]}{dst.suffix}", dst.read_bytes())
        put(dst, body)
    put(y.record.with_name("last_case.yaml"), data)
    put(y.record, json.dumps({**rec, "layer_states": [y.state(ids), y.state(ids, new)], "outputs": new_out, "taken_case": sha(data),
                              "set": {i: new[i]["status"] for i in ids}}, ensure_ascii=False, indent=1))
    put(y.path / "backlog.yaml", text)
    print("戻した")


def cancel(a):
    y, today = Layer(a.layer, active=False), datetime.date.today().isoformat()
    rec = read_record(y)
    if not rec or rec.get("case_id") != y.id:
        raise Stop("この案件を渡した記録が無い")
    work = Path(a.work or rec["work"]).expanduser().resolve()
    same_work(rec, work)
    folder, changes = work / "cases" / y.id, {}
    real_dir(work / "cases", "作業フォルダの cases")
    real_dir(folder, "案件のフォルダ")
    if not folder.exists() and not a.missing:
        raise Stop(f"手元のLLM側のフォルダが無い: {folder}（本当に無くなったのなら --missing を付ける）")
    for i in rec["tasks"]:
        t, was = y.tasks.get(i), rec["before"][i]
        if t and t.get("status") != "completed" and "local_llm" in t:
            same = file_sha(inside(y.path, t.get("output"), f"{i} の成果物")) == was["output"]
            now = t.get("status")  # 渡した後に人やいつもの AI が決めた状態（中止・後回しなど）は変えない
            changes[i] = {"status": now if now != rec["set"][i] else was["status"] if same else "in_progress", "local_llm": f"{today} 手元のLLMへ渡したのを取り消した"}
    text, old, n = edit_tasks(y.text, changes), free(work, y.id), 1
    while (kept := y.record.with_name(f"cancelled-{n}.json")).exists():
        n += 1
    show("backlog.yaml", y.text, text)
    print(f"手元のLLM側の移動先: {old}" if folder.exists() else "手元のLLM側のフォルダは無い")
    if not a.write:
        return print("表示だけ。書くには --write を付ける")
    if folder.exists():
        old.parent.mkdir(parents=True, exist_ok=True)
        os.replace(folder, old)
    put(y.path / "backlog.yaml", text)
    os.replace(y.record, kept)
    print("取り消した。もう一度 give で渡せる")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, f in (("give", give), ("take", take), ("cancel", cancel)):
        s = sub.add_parser(name)
        s.set_defaults(func=f)
        s.add_argument("--layer", required=True)
        s.add_argument("--work")
        s.add_argument("--write", action="store_true")
        if name == "give":
            s.add_argument("--task", action="append", default=[])
            s.add_argument("--input", action="append", default=[])
            s.add_argument("--root", help="設定（.ai-plc/config.yaml）のあるリポジトリ。無ければこの道具の導入先")
        elif name == "take":
            s.add_argument("--reviewed", action="append", default=[])
        else:
            s.add_argument("--missing", action="store_true")
    a = p.parse_args(argv)
    try:
        a.func(a)
    except Stop as e:
        print(f"止めた: {e}")
        return 1
    except settings.NotConfigured:
        print(settings.GUIDE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
