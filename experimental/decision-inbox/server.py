#!/usr/bin/env python3
"""「決めること」の画面。この PC の中（127.0.0.1）からだけ開ける。

    python3 .claude/db/decision_inbox/server.py          # http://127.0.0.1:8788/

出すもの: 質問の画面で待っている質問（inbox.py の記録）、TODO の一覧の「答え待ち」の行（読むだけ）、成果の確認待ちと
止まった案件（cases.py。別のプログラムとして裏で調べる）、決めたことの履歴。
受けるもの: 質問への答え、届かなくなった質問を一覧から外す操作、成果と止まった案件の選択とその取り消しだけ。
案件や TODO の一覧は書き換えない。選択の反映は ppm-audit の apply_decisions.py が行う。
"""
import argparse
import importlib.util
import json
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cases  # noqa: E402
import inbox  # noqa: E402

TOKEN = secrets.token_urlsafe(24)
FILES = {"/app.css": "text/css", "/app.js": "text/javascript"}
HISTORY = 50
FRESH = 300  # 秒。案件を調べ直す間隔。画面を開いている間だけ調べる
ROOT = inbox.ROOT
WAITING = {}  # todo_waiting.py のモジュール（場所ごと）
SETTLED = {}  # 終わった質問（もう変わらない）。記録が増えても、毎回は読み直さない


def todo_waiting(root):
    """TODO の一覧の待ちの節を読む部品（ppm-todo のスキル）。無い・読めないときは None"""
    path = next((p for p in (root / d / "skills" / "ppm-todo" / "todo_waiting.py" for d in (".claude", ".cursor")) if p.is_file()), None)
    if path not in WAITING:
        WAITING[path] = None
        try:
            spec = importlib.util.spec_from_file_location("inbox_todo_waiting", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            WAITING[path] = mod
        except Exception:  # 古い版・PyYAML が無いなど。質問の画面は止めない
            pass
    return WAITING[path]


def todo_rows(root, today=None):
    """TODO の一覧の待ちの節にある、AI の質問の行。一覧や節を使っていない・読めないときは空"""
    mod = todo_waiting(root)
    try:
        pf = mod.ppm_files()
        home = mod.shared_root(root)
        cfg = pf.load_config(home, warn=lambda _msg: None)
        path = pf.todo_path(home, cfg)
        if not cfg["todo"]["waiting_section"] or not path.exists():
            return []
        rows = mod.open_questions(path.read_text(encoding="utf-8"), cfg)
    except Exception:
        return []
    today, out = today or datetime.now(), []
    for r in rows:
        try:
            day, clock = r["since"].split()
            (month, date), (hour, minute) = day.split("/"), clock.split(":")
            at = datetime(today.year, int(month), int(date), int(hour), int(minute))
            asked = (at.replace(year=at.year - 1) if at > today else at).astimezone().isoformat()
        except ValueError:
            asked = None
        out.append({"id": "todo-" + r["key"], "state": "todo", "case": r["name"], "title": r["question"], "asked_at": asked, "questions": []})
    return out


class Snapshot:
    """案件の一覧。調べるのに数秒かかるので裏で行い、その間は前の結果を出す"""
    def __init__(self):
        self.data, self.tried, self.problem, self.lock = None, 0, None, threading.Lock()

    def get(self):
        reflected = (inbox.load(inbox.state_dir() / "reflect.json") or {}).get("at") or ""
        stale = time.time() - self.tried > FRESH or bool(self.data and self.data["at"] < reflected and time.time() - self.tried > 30)
        if stale and self.lock.acquire(blocking=False):
            self.tried = time.time()
            threading.Thread(target=self.run, daemon=True).start()
        return self.data

    def run(self):
        try:
            p = subprocess.run([sys.executable, "-B", str(HERE / "cases.py"), "collect", "--root", str(ROOT)], capture_output=True, text=True, timeout=150)
            if p.returncode:
                raise RuntimeError(p.stderr.strip()[-200:])
            self.data, self.problem = json.loads(p.stdout), None
        except Exception as exc:  # 質問の画面は止めない
            self.problem = "案件を調べられませんでした（%s）。" % str(exc)[:200]
        finally:
            self.lock.release()


SNAP = Snapshot()


def view():
    waiting, history, keys, place = [], [], set(), inbox.state_dir()
    for qid in inbox.ids():
        q = SETTLED.get((place, qid)) or inbox.status(qid)
        if not q:
            continue
        if q["state"] in ("done", "overridden"):
            SETTLED[place, qid] = q
        q = dict(q)
        if q["state"] not in ("withdrawn", "undelivered"):  # 答えずに閉じた質問は、TODO の一覧の行のほうを出す
            keys.add("todo-%s" % q.get("todo_key"))
        if q["state"] in ("open", "sent", "unreachable", "conversation_only"):
            waiting.append(q)
        elif q["state"] in ("done", "overridden", "undelivered"):
            history.append(q)
    waiting += [r for r in todo_rows(ROOT) if r["id"] not in keys]
    for q in waiting + history:
        for k in ("cwd", "session", "digest"):
            q.pop(k, None)
        q["docs"] = [Path(p).stem for p in q.get("docs") or []]
    snap = SNAP.get()
    history = [dict(q, at=q["decision"]["at"]) for q in history] + cases.history(snap)
    history.sort(key=lambda q: q["at"], reverse=True)
    return {"waiting": waiting, "history": history[:HISTORY], "total": len(history),
            "board": cases.board(snap) if snap else None, "problem": SNAP.problem}


def document(qid, n):
    if cases.ITEM_RE.fullmatch(qid):  # 成果の確認。一覧に載せたファイルだけを開く
        docs = [d["path"] if d["open"] else "" for d in (cases.targets(SNAP.data or {}).get(qid) or (0, {}))[1].get("docs") or []]
    else:
        docs = ((inbox.status(qid) if inbox.ID_RE.fullmatch(qid) else None) or {}).get("docs") or []
    if not ROOT or not re.fullmatch(r"[0-9]{1,3}", n) or int(n) >= len(docs) or not docs[int(n)]:
        return None
    p = (ROOT / docs[int(n)]).resolve()
    if p.suffix not in cases.READABLE or ROOT not in p.parents or any(x.startswith(".") for x in p.relative_to(ROOT).parts) or not p.is_file():
        return None
    return p.read_bytes()


def busy(port):
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in {"Content-Type": f"{ctype}; charset=utf-8", "Content-Length": str(len(body)), "Cache-Control": "no-store",
                     "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def hosts(self):
        port = self.server.server_address[1]
        return (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if self.headers.get("Host") not in self.hosts():  # 別のサイトの名前で開かせない
            return self.reply(403, {})
        url = urlsplit(self.path)
        if url.path == "/":
            return self.reply(200, (HERE / "web" / "index.html").read_text(encoding="utf-8").replace("%TOKEN%", TOKEN).encode(), "text/html")
        if url.path in FILES:
            return self.reply(200, (HERE / "web" / url.path[1:]).read_bytes(), FILES[url.path])
        if url.path == "/api/state":
            return self.reply(200, view())
        if url.path == "/doc":
            a = parse_qs(url.query)
            body = document(a.get("q", [""])[0], a.get("n", [""])[0])
            if body is not None:
                return self.reply(200, body, "text/markdown")
        self.reply(404, {})

    def do_POST(self):
        host = self.headers.get("Host")
        size = self.headers.get("Content-Length", "")
        if (host not in self.hosts() or self.headers.get("Origin") != f"http://{host}"
                or not secrets.compare_digest(self.headers.get("X-Inbox-Token", "").encode(), TOKEN.encode())
                or not size.isdigit() or int(size) > 65536):
            self.close_connection = True
            return self.reply(403, {"ok": False, "message": "画面を開き直してください。"})
        try:
            data = json.loads(self.rfile.read(int(size)))
            qid, answers = str(data.get("id")), data.get("answers")
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, {"ok": False, "message": "答えを読めませんでした。"})
        if self.path == "/api/answer":
            ok, message = inbox.answer(qid, answers)
        elif self.path == "/api/hide":
            ok, message = inbox.hide(qid)
        elif self.path == "/api/choose":
            ok, message = cases.choose(SNAP.data or {}, data.get("picks"))
        elif self.path == "/api/undo":
            ok, message = cases.undo(qid)
        else:
            return self.reply(404, {})
        self.reply(200 if ok else 409, {"ok": ok, "message": message})

    def log_message(self, *a):
        pass


def main():
    global ROOT
    ap = argparse.ArgumentParser(description="Local screen for questions, deliverables and stalled projects.")
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--root", type=Path, default=inbox.ROOT, help="プロジェクトのフォルダ（既定は、この道具を入れたプロジェクトか今のフォルダ）")
    a = ap.parse_args()
    ROOT = inbox.ROOT = a.root.resolve()
    if a.port and busy(a.port):  # 全アドレスで待ち受けるプログラムとは同時に起動できてしまうので、先に確認する
        sys.exit(f"{a.port} は、ほかのプログラムが使っています。--port で別の番号を付けてください。")
    s = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"http://127.0.0.1:{s.server_address[1]}/", flush=True)
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
