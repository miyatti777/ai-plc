"""plc-flow: local flows (macOS only).

A flow with `local: true` runs its llm steps on Ollama on this Mac, and the whole run cannot reach
the outside:
  - `ollama serve` runs inside sandbox/no_outbound.sb (network only to localhost, name lookups refused)
  - the runner that executes the steps (and every script step it starts) runs inside
    sandbox/no_outbound_client.sb (network only to 127.0.0.1:11434)
  - before the run: the profiles are the pinned versions, port 11434 is free, Ollama listens on
    127.0.0.1 only with cloud disabled, the client side cannot reach the outside, the Ollama side
    cannot look up names or reach an IP directly
  - during the run: lsof is read every few seconds (a supporting check; the sandbox is the guard)
  - after the run: no connection other than 127.0.0.1, ~/.ollama/history unchanged, no request
    content in the Ollama log, Ollama stopped and port 11434 closed

The SHA-256 of both profiles is pinned below; a changed profile stops the run.
The Ollama log and the lsof record live in a private temporary folder outside the repository and
are removed at the end; only the check results are returned.
"""
import errno
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.join(HERE, "sandbox", "no_outbound.sb")
CLIENT_PROFILE = os.path.join(HERE, "sandbox", "no_outbound_client.sb")
# Pinned versions of the two profiles. When you change a profile, change the value here too
# (and then LOCAL_LLM_SHA in runner.py)
PROFILE_SHA = "236837efb2b3bdffcc8e5338d439f9fc1aa29db1c644a8822f033d13c1d5e175"
CLIENT_PROFILE_SHA = "c1da631f0444b508d5c68d9f9c08989fad5f34c306620625c8bdad35bf411a02"
OLLAMA_CANDIDATES = ("/opt/homebrew/bin/ollama", "/usr/local/bin/ollama")


def find_ollama():
    """PLC_FLOW_OLLAMA (absolute path) if set, otherwise the usual Homebrew / installer locations."""
    given = os.environ.get("PLC_FLOW_OLLAMA")
    if given:
        return given
    for path in OLLAMA_CANDIDATES:
        if os.access(path, os.X_OK):
            return path
    return OLLAMA_CANDIDATES[0]


SANDBOX_EXEC = "/usr/bin/sandbox-exec"
HOST, PORT = "127.0.0.1", 11434
BASE = f"http://{HOST}:{PORT}"
MODEL_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*(:[a-z0-9._-]+)?")
INNER_ENV = "PLC_FLOW_LOCAL_INNER"
DROP_ENV = ("OLLAMA_DEBUG", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
            "all_proxy", "NO_PROXY", "no_proxy",
            # local のフローは claude を使わない。トークンを Ollama と内側の runner に渡さない
            "CLAUDE_CODE_OAUTH_TOKEN")
WATCH_SEC = 5


class LocalError(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def sha256(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def clean_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k not in DROP_ENV}
    env.update(extra or {})
    return env


def sandboxed(profile, cmd):
    return [SANDBOX_EXEC, "-f", profile] + list(cmd)


LSOF = shutil.which("lsof") or "/usr/sbin/lsof"


def check_lsof():
    if not os.access(LSOF, os.X_OK):
        raise LocalError(f"通信を確かめる lsof がありません: {LSOF}")


def check_inner_python():
    """The inner runner is started with `python -I`, which ignores the per-user site-packages."""
    p = subprocess.run([sys.executable, "-I", "-c", "import yaml"], capture_output=True)
    if p.returncode != 0:
        raise LocalError(f"この Python（{sys.executable}）は -I を付けると PyYAML を読めません。`pip install --user` で入れた分は使えないので、"
                         "仮想環境などに PyYAML を入れ、その Python で runner.py を動かしてください")


def port_listening():
    p = subprocess.run([LSOF, "-nP", f"-iTCP:{PORT}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True)
    return [x for x in p.stdout.split() if x.strip()]


def inside_client_sandbox():
    """True when this process runs under no_outbound_client.sb: a connection to any local port other
    than 11434 is refused by the sandbox (EPERM), not by the port (ECONNREFUSED)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect((HOST, 9))
    except OSError as e:
        return e.errno in (errno.EPERM, errno.EACCES)
    finally:
        s.close()
    return False


# ---------- calling Ollama (used inside the client sandbox) ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _post(path, payload, timeout):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    if req.host != f"{HOST}:{PORT}":
        raise LocalError("127.0.0.1:11434 以外には送りません")
    with _OPENER.open(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def check_model(model):
    """Only a model that is already on this Mac and is not a cloud model. Nothing is pulled."""
    if not MODEL_NAME.fullmatch(model or "") or "cloud" in model:
        raise LocalError(f"モデル名はローカルのモデルにしてください（cloud を含まない）: {model}")
    try:
        info = _post("/api/show", {"model": model}, 30)
    except urllib.error.HTTPError:
        raise LocalError(f"モデル {model} がこの Mac にありません（新しいモデルは入れません）")
    except (urllib.error.URLError, OSError) as e:
        raise LocalError(f"Ollama に届きません: {e}")
    if any(k in info for k in ("remote_host", "remote_model")):
        raise LocalError(f"{model} はクラウドのモデルです")


def chat(model, prompt, schema, options=None, timeout=900):
    """One call. The schema goes to Ollama as `format`; the runner still validates the answer."""
    opts = {"temperature": 0, "seed": 0, "num_ctx": 16384}
    opts.update(options or {})
    body = {"model": model, "stream": False, "think": False, "format": schema, "options": opts,
            "keep_alive": "5m", "messages": [{"role": "user", "content": prompt}]}
    t0 = time.time()
    try:
        res = _post("/api/chat", body, timeout)
    except (urllib.error.URLError, OSError) as e:
        raise LocalError(f"Ollama の応答がありません: {e}")
    content = ((res.get("message") or {}).get("content")) or ""
    meta = {"model": res.get("model"), "prompt_eval_count": res.get("prompt_eval_count"),
            "eval_count": res.get("eval_count"), "duration_ms": int((time.time() - t0) * 1000),
            "done_reason": res.get("done_reason")}
    if (res.get("prompt_eval_count") or 0) >= opts["num_ctx"] - 256:
        meta["truncated_risk"] = True
    return content, meta


# ---------- the outer side: start Ollama, run the inner runner, check the end ----------

class LocalSession:
    """Starts `ollama serve` in the sandbox, checks it, and runs the end checks on close."""

    def __init__(self):
        self.tmp = None
        self.server = None
        self.checks = []
        self.violations = []
        self.watch_pids = []
        self._stop = threading.Event()
        self._watcher = None
        self.hist = os.path.expanduser("~/.ollama/history")
        self.hist_before = None

    def say(self, text):
        self.checks.append(text)

    def _hist_stat(self):
        try:
            st = os.stat(self.hist)
            return (st.st_mtime, st.st_size)
        except OSError:
            return None

    def start(self):
        if not sys.platform.startswith("darwin") or not os.path.exists(SANDBOX_EXEC):
            raise LocalError("ローカルのフローは macOS の sandbox-exec が要ります")
        check_lsof()
        check_inner_python()
        ollama = find_ollama()
        if not os.path.isabs(ollama) or not os.access(ollama, os.X_OK):
            raise LocalError(f"Ollama がありません: {ollama}（置き場が違うときは PLC_FLOW_OLLAMA に絶対パスを書く）")
        if sha256(PROFILE) != PROFILE_SHA or sha256(CLIENT_PROFILE) != CLIENT_PROFILE_SHA:
            raise LocalError("sandbox の設定が決めた版と違います（tools/plc-flow/sandbox）")
        self.say(f"守りの設定: 2つとも決めた版（{PROFILE_SHA[:12]}・{CLIENT_PROFILE_SHA[:12]}）")
        if port_listening():
            raise LocalError("11434 番をすでに何かが使っています。Ollama.app やほかの ollama serve を止めてから回してください")
        self.tmp = tempfile.mkdtemp(prefix="plc-flow-local-")
        os.chmod(self.tmp, 0o700)
        self.hist_before = self._hist_stat()
        log = open(os.path.join(self.tmp, "ollama_serve.log"), "w")
        env = clean_env({"OLLAMA_NO_CLOUD": "1", "OLLAMA_HOST": f"{HOST}:{PORT}"})
        self.server = subprocess.Popen(sandboxed(PROFILE, [ollama, "serve"]), stdout=subprocess.DEVNULL,
                                       stderr=log, env=env)
        log.close()
        for _ in range(30):
            try:
                with _OPENER.open(BASE + "/api/version", timeout=2):
                    break
            except (urllib.error.URLError, OSError):
                time.sleep(0.5)
        else:
            raise LocalError("Ollama が起動しません")
        owners = port_listening()
        if owners != [str(self.server.pid)]:
            raise LocalError("11434 番を持っているのが、この実行で起動した Ollama ではありません")
        with open(os.path.join(self.tmp, "ollama_serve.log"), encoding="utf-8", errors="replace") as f:
            if "Ollama cloud disabled: true" not in f.read():
                raise LocalError("Ollama のログに cloud disabled: true がありません")
        p = subprocess.run([LSOF, "-nP", "-a", "-p", str(self.server.pid), "-iTCP", "-sTCP:LISTEN"],
                           capture_output=True, text=True)
        if any("LISTEN" in ln and "127.0.0.1:" not in ln for ln in p.stdout.splitlines()):
            raise LocalError("Ollama が 127.0.0.1 以外で待ち受けています")
        self.say("Ollama: sandbox の中で起動（127.0.0.1:11434 だけ・cloud disabled）")
        self.preflight()
        self._watcher = threading.Thread(target=self._watch, daemon=True)
        self._watcher.start()
        return self

    def _curl(self, profile, url):
        cmd = ["/usr/bin/curl", "-s", "-m", "5", "-o", "/dev/null", url]
        if profile:
            cmd = sandboxed(profile, cmd)
        return subprocess.run(cmd, env=clean_env(), capture_output=True).returncode == 0

    def preflight(self):
        reach = self._curl(None, "https://ollama.com")
        self.say("比べる元: sandbox の外からは https://ollama.com に届く" if reach else
                 "比べる元: sandbox の外からも届かない（ネットが切れている。守りが効いた証拠にはならない）")
        if self._curl(CLIENT_PROFILE, "https://ollama.com"):
            raise LocalError("道具の側の sandbox から外へ届きました")
        if not self._curl(CLIENT_PROFILE, BASE + "/api/version"):
            raise LocalError("道具の側から 127.0.0.1:11434 へ届きません")
        self.say("道具の側: 127.0.0.1:11434 だけに届く")
        # 7 = 名前の引きが断られた。ほかの終了コード（python が動かないなど）は「断られた」と数えない
        dns = subprocess.run(sandboxed(PROFILE, [sys.executable, "-I", "-c",
                                                 "import socket, sys\n"
                                                 "try:\n    socket.getaddrinfo('ollama.com', 443)\n"
                                                 "except OSError:\n    sys.exit(7)\n"]),
                             env=clean_env(), capture_output=True)
        if dns.returncode == 0:
            raise LocalError("Ollama の側の sandbox で名前の引き（DNS）が通りました")
        if dns.returncode != 7:
            raise LocalError(f"Ollama の側の sandbox で名前の引き（DNS）を確かめられません（終了コード {dns.returncode}）")
        if self._curl(PROFILE, "https://1.1.1.1"):
            raise LocalError("Ollama の側の sandbox から IP を直接指定した外へ届きました")
        self.say("Ollama の側: 名前の引き（DNS）と IP 直接の外への通信は断られた")

    def _descendants(self):
        """見張る pid（内側の runner）とその子孫（script の工程）。"""
        p = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True)
        children = {}
        for ln in p.stdout.splitlines():
            parts = ln.split()
            if len(parts) == 2:
                children.setdefault(parts[1], []).append(parts[0])
        found, todo = [], [str(x) for x in self.watch_pids]
        while todo:
            pid = todo.pop()
            if pid not in found:
                found.append(pid)
                todo += children.get(pid, [])
        return found

    def _check_lsof(self):
        for ln in self._lsof_lines():
            if ("TCP" in ln or "UDP" in ln) and "127.0.0.1" not in ln and "[::1]" not in ln:
                self.violations.append(ln)

    def _lsof_lines(self):
        lines = []
        p = subprocess.run([LSOF, "-nP", "-a", "-c", "ollama", "-c", "llama-server", "-i"],
                           capture_output=True, text=True)
        lines += p.stdout.splitlines()
        for pid in self._descendants():
            p = subprocess.run([LSOF, "-nP", "-a", "-p", str(pid), "-i"], capture_output=True, text=True)
            lines += p.stdout.splitlines()
        return lines

    def _watch(self):
        self.watch_count = 0
        while not self._stop.is_set():
            self._check_lsof()
            self.watch_count += 1
            self._stop.wait(WATCH_SEC)

    def stop_server(self):
        if self.server and self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(10)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(5)

    def close(self):
        """End checks. Returns a list of failures (empty when all passed). Always cleans up."""
        fails = []
        try:
            self._stop.set()
            if self._watcher:
                self._watcher.join(15)
                self._check_lsof()   # 最後の見回りから終わりまでの間も見る
                self.watch_count = getattr(self, "watch_count", 0) + 1
                if self.violations:
                    fails.append("127.0.0.1 以外の通信がありました")
                else:
                    self.say(f"lsof: 127.0.0.1 以外の通信なし（{getattr(self, 'watch_count', 0)} 回、{WATCH_SEC} 秒ごと。主な守りは sandbox）")
            if self.server is not None:
                if self._hist_stat() != self.hist_before:
                    fails.append("~/.ollama/history が変わりました")
                else:
                    self.say("~/.ollama/history: 変わっていない")
                logp = os.path.join(self.tmp, "ollama_serve.log")
                with open(logp, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                if re.search(r'level=DEBUG|msg="chat request"|"content"', text):
                    fails.append("Ollama のログに中身らしい行があります")
                else:
                    self.say("Ollama のログ: 中身なし")
            self.stop_server()
            if self.server is not None:
                if port_listening():
                    fails.append("Ollama が止まっていません（11434 番が開いたまま）")
                else:
                    self.say("Ollama を止めた（11434 番は閉じた）")
        finally:
            self.stop_server()
            if self.tmp:
                shutil.rmtree(self.tmp, ignore_errors=True)
        return fails


def run_inner(argv, session):
    """Runs the runner again inside the client sandbox. Its stdout is the usual result JSON."""
    cmd = sandboxed(CLIENT_PROFILE, [sys.executable, "-I", "-B", os.path.join(HERE, "runner.py")] + list(argv))
    env = clean_env({INNER_ENV: "1"})
    # stdout は端末へ（gate の表示と問いを、端末の前の人に見せる）。結果は PLC_FLOW_RESULT_FILE で受け取る
    proc = subprocess.Popen(cmd, env=env)
    session.watch_pids.append(proc.pid)
    proc.wait()
    return proc.returncode, None
