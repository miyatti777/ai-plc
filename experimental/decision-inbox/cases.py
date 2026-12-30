#!/usr/bin/env python3
"""「決めること」の画面に出す、成果の確認待ちと止まった案件。

    cases.py collect [--root <プロジェクト>]    # 案件のファイルを読んで一覧を JSON で出す（読むだけ。画面のプログラムが裏で呼ぶ）

画面が受けるのは人の選択までで、案件のファイルは書かない。反映は .claude/skills/ppm-audit/apply_decisions.py が、
今ある手順（close_candidates.py と WBS の受け入れ）で行う。

記録は inbox.py と同じ場所に置く:
    <対象の id>.<連番>.c.json   画面での選択（作った後は変えない）
    <対象の id>.<連番>.x.json   結果。最初に作れた1つだけが有効（applied / failed / confirm / withdrawn）
    <key>.w.json / .n.json      次の回へ回した理由 / やり直しを進められない理由（画面に出す。書き換える）
    <key>.j.json                反映の途中の控え（apply_decisions.py が使う）
    reflect.json                反映を最後に動かした時刻

並べる成果: 進行中の案件の WBS で受け入れ待ち（pending_acceptance）の行のうち、その行のタスクが全部終わり、
最後に終わった日が7日以内のもの。ほかの受け入れ待ちは、件数と場所だけを出す。
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox  # noqa: E402

RECENT = 7                                  # 日。並べる成果の範囲
WBS = ("Sheets/wbs.yaml", "Documents/aipm_project/registers/wbs.yaml")
SKIP = {"Documents", "Sheets", "node_modules", "__pycache__", "venv", "site-packages"}
ITEM_RE = re.compile(r"[rs]-[0-9a-f]{12}")
READABLE = (".md", ".yaml", ".yml", ".txt")
CHOICES = {"accept": "受け取る", "return": "差し戻す", "keep": "続ける", "cancel": "中止する", "complete": "完了にする",
           "close": "この内容で完了にする"}
NEEDS_REASON = ("return", "cancel")
TOO_LONG = 2000


def one_line(value):
    return " ".join(str(value or "").split())


def item_id(kind, *parts):
    return "%s-%s" % (kind, hashlib.sha256("|".join(parts).encode()).hexdigest()[:12])


def inside(root, base, ref, hidden=False):
    """案件から見たパスを、リポジトリの中の実際の場所にする。外は None。隠しフォルダは hidden のときだけ（中身の照合用で、画面では開かない）"""
    name = str(ref).split("#")[0].strip()
    for start in (base, root):
        p = (start / name).resolve()
        if name and p.exists() and root in p.parents and (hidden or not any(x.startswith(".") for x in p.relative_to(root).parts)):
            return p
    return None


def documents(root, base, refs):
    """画面に並べる成果物。フォルダは、中の文書を並べる"""
    out = []
    for ref in refs or []:
        p = inside(root, base, ref)
        files = sorted(x for x in p.rglob("*.md") if x.is_file() and not any(y.startswith(".") for y in x.relative_to(p).parts))[:10] if p and p.is_dir() else [p] if p else []
        for f in files:
            can = f.is_file() and f.suffix in READABLE and root in f.resolve().parents
            out.append({"name": title_of(f) if can else str(ref), "path": f.relative_to(root).as_posix(), "open": can})
        if not files:
            out.append({"name": str(ref), "path": None, "open": False})
    return out


def title_of(path):
    """文書の最初の見出し。無ければファイル名"""
    if path.suffix == ".md":
        with path.open(encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(40), f):
                if line.startswith("# "):
                    return one_line(re.sub(r"[*`]", "", line[2:])) or path.name
    return path.name


def fingerprint(root, base, row):
    """選んだ後に成果が変わっていないかを確認するための値"""
    h = hashlib.sha256(json.dumps([row.get("deliverable"), row.get("exit_criteria"), row.get("evidence_refs")], ensure_ascii=False, default=str).encode())
    for ref in row.get("evidence_refs") or []:
        p = inside(root, base, ref, hidden=True)
        files = [p] if p and p.is_file() else sorted(x for x in p.rglob("*") if x.is_file() and x.name != ".DS_Store")[:500] if p else []
        for f in files:
            st = f.stat()
            h.update(str(f.relative_to(root)).encode())
            h.update(f.read_bytes() if st.st_size < 5000000 else str((st.st_size, st.st_mtime)).encode())
    return h.hexdigest()[:16]


# ---- 案件のファイルを読む ----
def read(path):
    import yaml
    return yaml.load(path.read_text(encoding="utf-8"), getattr(yaml, "CSafeLoader", yaml.SafeLoader))


def layers(root):
    """(案件のフォルダ, wbs.yaml)。案件は Flow/ か .ai-plc/ の下の、intent.yaml のあるフォルダ。控えや試験用の写しは見ない"""
    for base in ("Flow", ".ai-plc"):
        for at, folders, files in os.walk(root / base):
            folders[:] = sorted(d for d in folders if not d.startswith(".") and d not in SKIP)
            if "intent.yaml" in files:
                found = next((Path(at) / rel for rel in WBS if (Path(at) / rel).is_file()), None)
                if found:
                    yield Path(at), found


def finished(tasks, wid):
    """行のタスクが全部終わっていれば、最後に終わった日。残りがある・日付が分からないときは None"""
    mine = [t for t in tasks if isinstance(t, dict) and t.get("wbs_id") == wid and t.get("status") != "cancelled"]
    if not mine or any(t.get("status") != "completed" and not t.get("retired_at") for t in mine):
        return None
    days = []
    for t in mine:
        try:
            days.append(date.fromisoformat(str(t.get("completed_at") or "").strip()[:10]))
        except ValueError:
            pass
    return max(days) if days else None


def reviews(root, today):
    items, rest, broken = [], [], 0
    for folder, path in layers(root):
        try:
            if "pending_acceptance" not in path.read_text(encoding="utf-8"):
                continue
            rows = [r for r in (read(path) or {}).get("wbs") or [] if isinstance(r, dict) and r.get("status") == "pending_acceptance"]
            if not rows:
                continue
            intent, backlog = read(folder / "intent.yaml") or {}, read(folder / "backlog.yaml") or {}
            name = one_line(intent.get("display_name") or intent.get("scope_name") or folder.name)
            rel, tasks, show = folder.relative_to(root).as_posix(), backlog.get("tasks") or [], []
            for r in rows:
                day = finished(tasks, r.get("id"))
                if intent.get("status") in ("active", "blocked") and day and 0 <= (today - day).days <= RECENT:
                    show.append({"id": item_id("r", rel, str(r["id"])), "row": str(r["id"]), "title": one_line(r.get("deliverable")),
                                 "criteria": one_line(r.get("exit_criteria")), "done": day.isoformat(), "docs": documents(root, folder, r.get("evidence_refs")), "digest": fingerprint(root, folder, r)})
        except Exception:  # 読めない案件が1つあっても、ほかは出す
            broken += 1
            continue
        if show:
            items.append({"id": "case-" + item_id("r", rel), "kind": "review", "layer": rel, "case": name, "scope": intent.get("scope_id"),
                          "last": max(x["done"] for x in show), "rows": show})
        if len(rows) > len(show):
            rest.append({"case": name, "count": len(rows) - len(show), "path": path.relative_to(root).as_posix()})
    items.sort(key=lambda i: i["last"], reverse=True)
    return items, rest, broken


def work(folder):
    """案件の作業を、残っているもの（状態と止まっている理由つき）と終わったものに分ける。運用の作業（recurrence）は数えない"""
    left, done = [], []
    for t in (read(folder / "backlog.yaml") or {}).get("tasks") or []:
        if not isinstance(t, dict) or t.get("recurrence"):
            continue
        name, state = one_line(t.get("name") or t.get("id")), one_line(t.get("status")).lower().replace("-", "_")
        if state in ("completed", "done", "完了", "cancelled", "dropped"):  # 終わりの状態は aiplc_status_audit.py と同じ
            done.append(name if state in ("completed", "done", "完了") else name + "（取りやめ）")
        else:
            left.append({"name": name, "state": state, "why": one_line(t.get("blocked_reason"))})
    return left, done


def remaining(root, r):
    """止まった案件に残っているもの。下の案件は、名前と残りの作業まで出す"""
    folder, kids = root / r["layer"], {}
    try:  # まだフォルダの無い下の案件は、親の記録にある名前と目的を出す
        for x in read(folder / "backlog.yaml").get("sublayers") or []:
            if x.get("id") in r["open_children"]:
                kids[x["id"]] = {"name": one_line(x.get("name") or x["id"]), "goal": one_line(x.get("goal")), "left": None, "done": 0}
    except Exception:
        pass
    for p in sorted(folder.glob("sublayers/**/intent.yaml")):
        try:
            d = read(p) or {}
            sid = str(d.get("scope_id"))
        except Exception:
            continue
        if sid in r["open_children"]:
            kids[sid] = {"name": one_line(d.get("display_name") or d.get("scope_name") or sid), "goal": "", "left": None, "done": 0, "unread": True}
            try:
                left, done = work(p.parent)
                kids[sid].update(left=left, done=len(done), unread=False)
            except Exception:
                pass
    children = [kids.get(sid) or {"name": sid, "goal": "", "left": None, "done": 0} for sid in r["open_children"]]
    try:
        left, done = work(folder)
    except Exception:  # 読めなくても、名前だけは出す
        left, done = [{"name": n, "state": "", "why": ""} for n in r["open"]], []
    return {"left": left, "done": done, "children": children}


def stalled(root):
    tool = next((p for p in (root / d / "skills" / "ppm-audit" / "close_candidates.py" for d in (".claude", ".cursor")) if p.is_file()), None)
    if not tool:
        raise RuntimeError("ppm-audit のスキルが入っていない")
    # macOS 標準の Python は、WAL の DB に -shm が無いと mode=ro で開けない。ここで開いておくと、その間は -shm が残る
    sys.path.insert(0, str(tool.parents[2] / "db"))
    conn = None
    try:
        import aiplc_paths
        conn = aiplc_paths.open_ro(aiplc_paths.db_path(root))
    except Exception:  # 開けない理由は、下の道具が伝える
        pass
    try:
        p = subprocess.run([sys.executable, "-B", str(tool), "list", "--root", str(root), "--all", "--json"], capture_output=True, text=True, timeout=120)
    finally:
        if conn:
            conn.close()
    if p.returncode:
        raise RuntimeError(p.stderr.strip().replace("[HOLD] ", "")[-200:])
    return [dict(r, id=item_id("s", r["layer"]), kind="stalled", case=r["name"], scope=r["scope_id"], **remaining(root, r)) for r in json.loads(p.stdout)["items"]]


def rework(root):
    """差し戻しで足したやり直しの Task の状態。key → status"""
    out = {}
    for c in records():
        tid = (c["result"] or {}).get("task")
        if tid:
            try:
                intent = read(root / c["layer"] / "intent.yaml") or {}
                if not same(c, intent.get("scope_id")):  # 同じフォルダが、別の案件に替わった
                    out[c["key"]] = "unknown"
                    continue
                closed = intent.get("status") not in ("active", "blocked")
                out[c["key"]] = "closed" if closed else next(str(t.get("status")) for t in read(root / c["layer"] / "backlog.yaml")["tasks"] if t.get("id") == tid)
            except Exception:
                out[c["key"]] = "unknown"
    return out


def collect(root, today=None):
    found, rest, broken = reviews(root, today or date.today())
    out = {"at": inbox.now(), "reviews": found, "rest": rest, "broken": broken, "stalled": [], "problem": None, "rework": rework(root)}
    try:
        out["stalled"] = stalled(root)
    except Exception as exc:
        out["problem"] = "止まった案件は出せません（%s）。" % one_line(exc)[:200]
    return out


# ---- 画面での選択と、その結果 ----
def records(item=None):
    """選択の一覧（古い順）。それぞれに key と result を付ける"""
    out = []
    for p in inbox.state_dir().glob("%s.*.c.json" % (item or "[rs]-*")):
        c = inbox.load(p)
        key = p.name[:-len(".c.json")]
        if isinstance(c, dict) and c.get("choice") in CHOICES and re.fullmatch(ITEM_RE.pattern + r"\.\d+", key):
            out.append(dict(c, key=key, n=int(key.split(".")[1]), result=inbox.load(inbox.state_dir() / (key + ".x.json"))))
    return sorted(out, key=lambda c: (c["at"], c["n"]))


def latest():
    return {c["item"]: c for c in records()}


def same(c, scope):
    """選んだ案件と、いまその場所にある案件が同じか（案件の ID で比べる）"""
    return one_line(c.get("scope")) == one_line(scope)


def prior(c, scope):
    """この案件の前の選択。同じ場所に前にあった別の案件の、済んだ選択は使わない（待っている選択は、反映のときに断る）"""
    return c if c and (not c["result"] or same(c, scope)) else None


@contextmanager
def lock(wait=0):
    """反映と取り消しが同時に動かないようにする。取れなければ False"""
    f = open(inbox.state_dir() / "cases.lock", "w")
    try:
        end = time.time() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield True
                return
            except BlockingIOError:
                if time.time() >= end:
                    yield False
                    return
                time.sleep(0.1)
    finally:
        f.close()


def finish(key, state, message, **more):
    return inbox.create(inbox.state_dir() / (key + ".x.json"), dict(more, state=state, message=message, at=inbox.now()))


def options(kind, last):
    """この対象で、いま選べるもの"""
    if last and not last.get("result"):
        return ()
    if kind == "review":
        return ("accept", "return")
    return ("close", "keep", "cancel") if last and last["result"]["state"] == "confirm" else ("keep", "cancel", "complete")


def targets(snap):
    """対象の id → (種類, 中身)"""
    out = {}
    for i in snap.get("reviews") or []:
        for r in i["rows"]:
            out[r["id"]] = ("review", dict(r, layer=i["layer"], case=i["case"], scope=i["scope"]))
    for s in snap.get("stalled") or []:
        out[s["id"]] = ("stalled", dict(s, title=s["case"]))
    return out


def choose(snap, picks):
    """画面の選択を保存する。picks = [{id, choice, reason}]"""
    if not isinstance(picks, list) or not 1 <= len(picks) <= 30 or not all(isinstance(p, dict) for p in picks):
        return False, "選んだ内容を読めませんでした。"
    known, last, ready = targets(snap), latest(), []
    if len({str(p.get("id")) for p in picks}) != len(picks):
        return False, "同じものが2回入っています。"
    for p in picks:
        kind, t = known.get(str(p.get("id")), (None, None))
        if not t:
            return False, "一覧が変わりました。画面を読み直してください。"
        newest, choice, reason = last.get(t["id"]), p.get("choice"), str(p.get("reason") or "").strip()
        before = prior(newest, t["scope"])
        if choice not in options(kind, before):
            return False, "「%s」は、もう決めてあるか、いまは選べません。" % t["title"]
        if choice in NEEDS_REASON and not reason:
            return False, "「%s」の理由を書いてください。" % CHOICES[choice]
        if len(reason) > TOO_LONG:
            return False, "理由は%d字までにしてください。" % TOO_LONG
        if kind == "review" and p.get("seen") != t["digest"]:  # 画面で見た時の中身と、いまの中身が違う
            return False, "「%s」の中身が、画面で見た後に変わりました。もう一度見てから決めてください。" % t["title"]
        n = newest["n"] + 1 if newest else 1
        ready.append((t["id"], n, {"item": t["id"], "kind": kind, "choice": choice, "reason": reason, "layer": t["layer"], "case": t["case"],
                                   "scope": t["scope"], "title": t["title"], "row": t.get("row"),
                                   "digest": before["result"].get("digest") if choice == "close" else t.get("digest"),
                                   "check": before["result"].get("check") if choice == "close" else None, "at": inbox.now()}))
    saved = [inbox.create(inbox.state_dir() / ("%s.%d.c.json" % (i, n)), data) for i, n, data in ready]
    return (True, "決めました。次の反映で案件に書き込みます。") if all(saved) else (False, "先に別の選択が保存されていました。画面を読み直してください。")


def undo(key):
    if not re.fullmatch(ITEM_RE.pattern + r"\.\d+", key or "") or not (inbox.state_dir() / (key + ".c.json")).is_file():
        return False, "この選択は見つかりません。"
    with lock() as got:
        if not got:
            return False, "いま反映しているところです。終わってから確認してください。"
        if (inbox.state_dir() / (key + ".j.json")).exists():
            return False, "反映の途中で止まっているので、取り消せません。次の反映で続きをします。"
        ok = finish(key, "withdrawn", "画面で取り消した")
    return (True, "取り消しました。") if ok else (False, "もう反映が済んでいるので、取り消せません。")


# ---- 画面に渡す形 ----
REDO = {"pending": "まだ始めていません。", "in_progress": "いま直しています。", "completed": "直し終わりました。", "cancelled": "取りやめました。",
        "closed": "案件を閉じたので、行いません。"}


def slim(c, redo=None):
    if not c:
        return None
    r = c["result"]
    w = inbox.load(inbox.state_dir() / (c["key"] + (".n.json" if r else ".w.json"))) or {}
    said = [r.get("message") if r else w.get("message")]
    if r and r["state"] == "applied":
        said += [REDO.get(redo, ""), w.get("message") if redo not in ("completed", "cancelled", "closed") else ""]
    return {"key": c["key"], "choice": c["choice"], "label": CHOICES[c["choice"]], "reason": c["reason"], "at": c["at"],
            "state": r["state"] if r else "waiting",
            "message": "".join(x for x in said if x) or None, "criteria": r.get("criteria") if r else None}


def board(snap):
    """画面に出す一覧。反映が済んだものは、次に調べ直すまでの間も出さない"""
    last = latest()

    def open_(i, scope):
        c = prior(last.get(i), scope)
        return not (c and c["result"] and c["result"]["state"] == "applied" and c["result"]["at"] >= snap["at"])
    found = []
    for i in snap.get("reviews") or []:
        rows = [dict(r, last=slim(prior(last.get(r["id"]), i["scope"]))) for r in i["rows"] if open_(r["id"], i["scope"])]
        if rows:
            found.append(dict(i, rows=rows))
    return {"at": snap["at"], "reviews": found, "rest": snap["rest"], "broken": snap["broken"], "problem": snap["problem"],
            "stalled": [dict(s, last=slim(prior(last.get(s["id"]), s["scope"]))) for s in snap["stalled"] if open_(s["id"], s["scope"])],
            "reflected_at": (inbox.load(inbox.state_dir() / "reflect.json") or {}).get("at")}


def history(snap=None):
    redo = (snap or {}).get("rework") or {}
    return [dict(slim(c, redo.get(c["key"])), kind=c["kind"], case=c["case"], title=c["title"], result_at=(c["result"] or {}).get("at"))
            for c in records() if not (c["result"] and c["result"]["state"] == "withdrawn")]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Collect deliverables and stalled projects for the decision screen (read only).")
    ap.add_argument("cmd", choices=["collect"])
    ap.add_argument("--root", type=Path, default=inbox.ROOT)
    args = ap.parse_args()
    try:
        import yaml  # noqa: F401
    except ImportError:
        sys.exit("PyYAML が無いので読めません（pip install pyyaml）")
    inbox.ROOT = args.root.resolve()
    print(json.dumps(collect(inbox.ROOT), ensure_ascii=False, default=str))
