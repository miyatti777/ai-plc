#!/usr/bin/env python3
"""FlowViewer — plc-flow のフロー定義（.claude/flows/*.flow.yaml）を図で見るローカルサーバ。

既定は閲覧だけ。--allow-run を付けて起動したときだけ、画面からフローの実行と gate の回答ができる。
実行は新しい経路を作らず、tools/plc-flow/runner.py をそのまま呼ぶ。定義の検査・台帳・予算は runner が担い、
このサーバは定義も台帳も書かない。127.0.0.1 だけで待ち受け、Host の許可リストと、POST には起動ごとの
トークンを要求する。トークンは起動した端末に出す URL（# の後ろ）にだけ書き、応答には入れない。
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit, parse_qs

import yaml

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
STATIC_FILES = {
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
DEFAULT_PORT = 8773
REPO_ROOT = HERE.parents[1]
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
KEY_RE = re.compile(r"[^\s=]{1,80}")
RUN_ID_RE = re.compile(r"[0-9]{8}T[0-9]{6}-[0-9a-f]{8}")
REF_RE = re.compile(r"\$\{(steps|inputs)\.([A-Za-z0-9_-]+)((?:\.[A-Za-z0-9_-]+)*)\}")
MAX_BYTES = 1024 * 1024
MAX_NODES = 20000
MAX_INPUTS = 30
MAX_VALUE = 4000
RUNNER_REL = Path("tools") / "plc-flow" / "runner.py"
# runner の終了コード（README の「終了コード」）と、画面に出す状態
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
EXIT_STATUS = {0: "completed", 2: "rejected", 3: "gate_waiting", 4: "stopped", 5: "rejected"}


def _jsonable(value: Any, _stack: Optional[set] = None, _count: Optional[list] = None) -> Any:
    """YAML の値を JSON にできる形へ（日付などは文字列化。循環と alias の爆発は例外）。"""
    stack = _stack if _stack is not None else set()
    count = _count if _count is not None else [0]
    count[0] += 1
    if count[0] > MAX_NODES:
        raise ValueError("要素が多すぎます")
    if isinstance(value, (str, bool, int)) or value is None:
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, dict):
        if id(value) in stack:
            raise ValueError("循環参照があります")
        stack.add(id(value))
        try:
            return {str(k): _jsonable(v, stack, count) for k, v in value.items()}
        finally:
            stack.discard(id(value))
    if isinstance(value, (list, tuple)):
        if id(value) in stack:
            raise ValueError("循環参照があります")
        stack.add(id(value))
        try:
            return [_jsonable(v, stack, count) for v in value]
        finally:
            stack.discard(id(value))
    return str(value)


def _refs_in(value: Any, out: list) -> None:
    if isinstance(value, str):
        for m in REF_RE.finditer(value):
            out.append({"kind": m.group(1), "name": m.group(2), "expr": m.group(0)})
    elif isinstance(value, dict):
        for v in value.values():
            _refs_in(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _refs_in(v, out)


def summarize_step(raw: Any) -> dict:
    if not isinstance(raw, dict):
        return {"id": None, "type": None, "name": None, "error": "step が辞書ではありません"}
    step: dict[str, Any] = {
        "id": _jsonable(raw.get("id")),
        "type": _jsonable(raw.get("type")),
        "name": _jsonable(raw.get("name")),
        "when": _jsonable(raw.get("when")),
    }
    if raw.get("on_error") is not None:
        step["on_error"] = _jsonable(raw.get("on_error"))
    stype = raw.get("type")
    if stype == "script":
        step["run"] = _jsonable(raw.get("run"))
        if raw.get("cwd") is not None:
            step["cwd"] = _jsonable(raw.get("cwd"))
        if raw.get("timeout_sec") is not None:
            step["timeout_sec"] = _jsonable(raw.get("timeout_sec"))
        if raw.get("stdin") is not None:
            step["stdin"] = _jsonable(raw.get("stdin"))
    elif stype == "llm":
        step["prompt"] = _jsonable(raw.get("prompt"))
        step["output_schema"] = _jsonable(raw.get("output_schema"))
        if raw.get("tools") is not None:
            step["tools"] = _jsonable(raw.get("tools"))
        if raw.get("retries") is not None:
            step["retries"] = _jsonable(raw.get("retries"))
        if raw.get("provider") is not None:
            step["provider"] = _jsonable(raw.get("provider"))
        if raw.get("model") is not None:
            step["model"] = _jsonable(raw.get("model"))
    elif stype == "gate":
        step["prompt"] = _jsonable(raw.get("prompt"))
        if raw.get("options") is not None:
            step["options"] = _jsonable(raw.get("options"))
        if raw.get("reject") is not None:
            step["reject"] = _jsonable(raw.get("reject"))
    elif stype == "call":
        step["flow"] = _jsonable(raw.get("flow"))
        step["with"] = _jsonable(raw.get("with"))
    refs: list = []
    _refs_in(raw, refs)
    seen = set()
    step["refs"] = [r for r in refs if not (r["expr"] in seen or seen.add(r["expr"]))]
    return step


def summarize_flow(path: Path, root: Path) -> dict:
    stem = path.name[: -len(".flow.yaml")] if path.name.endswith(".flow.yaml") else path.stem
    base: dict[str, Any] = {"name": stem, "file": str(path.relative_to(root))}
    try:
        if path.stat().st_size > MAX_BYTES:
            return {**base, "error": "ファイルが大きすぎます"}
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # 壊れた定義でも他のフローは表示する
        return {**base, "error": "YAML を読めません: %s" % exc}
    if not isinstance(data, dict):
        return {**base, "error": "定義が辞書ではありません"}
    try:
        name = data.get("name")
        if isinstance(name, str) and NAME_RE.fullmatch(name):
            base["name"] = name
        base["description"] = _jsonable(data.get("description"))
        inputs = []
        raw_inputs = data.get("inputs")
        if isinstance(raw_inputs, dict):
            for key, spec in raw_inputs.items():
                spec = spec if isinstance(spec, dict) else {}
                inputs.append({
                    "key": str(key),
                    "type": _jsonable(spec.get("type")),
                    "required": bool(spec.get("required")),
                    "secret": bool(spec.get("secret")),
                })
        base["inputs"] = inputs
        raw_steps = data.get("steps")
        base["steps"] = (
            [summarize_step(s) for s in raw_steps] if isinstance(raw_steps, list) else []
        )
        # local / no_trace のフローは、出力の置き場（--out）と人の端末が要るので、画面からは実行しない
        base["terminal_only"] = data.get("local") is True or data.get("no_trace") is True
        ledger = data.get("ledger")
        base["ledger_layer"] = (
            _jsonable(ledger.get("layer")) if isinstance(ledger, dict) else None
        )
    except Exception as exc:  # 要約で落ちる定義も、他のフローを止めない
        return {**base, "error": "定義を要約できません: %s" % exc}
    return base


def load_flows(root: Path) -> dict:
    flows_dir = root / ".claude" / "flows"
    flows = []
    if flows_dir.is_dir():
        base = flows_dir.resolve()
        for path in sorted(flows_dir.glob("*.flow.yaml")):
            stem = path.name[: -len(".flow.yaml")]
            if path.resolve().parent != base:
                flows.append({"name": stem, "file": str(path.relative_to(root)),
                              "error": "リンク先が .claude/flows の外のため読みません"})
                continue
            flows.append(summarize_flow(path, root))
    flows.sort(key=lambda f: f["name"])
    return {"flows": flows}


def flow_definition(root: Path, name: str) -> Optional[dict]:
    for f in load_flows(root)["flows"]:
        if f["name"] == name:
            return f
    return None


def clean_layer(root: Path, value: Any) -> Optional[str]:
    """Flow/ の下に実在する Layer のフォルダなら、リポジトリからの相対パスを返す。違えば None。"""
    if not isinstance(value, str) or not value or len(value) > 512 or "\0" in value:
        return None
    if os.path.isabs(value):
        return None
    flow_root = (root / "Flow").resolve()
    try:
        real = (root / value).resolve()
        rel = real.relative_to(flow_root)
        if not rel.parts or not real.is_dir():
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return (Path("Flow") / rel).as_posix()


def configured_ledger_layer(root: Path) -> Optional[str]:
    """既定の台帳の Layer（runner と同じ .ai-plc/config.yaml の plc_flow.ledger_layer）。"""
    try:
        conf = yaml.safe_load((root / ".ai-plc" / "config.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    section = conf.get("plc_flow") if isinstance(conf, dict) else None
    return clean_layer(root, section.get("ledger_layer")) if isinstance(section, dict) else None


def resolve_ledger_layer(root: Path, flow_name: str, layer_arg: Optional[str]) -> Optional[str]:
    """台帳の Layer。runner と同じ順（指定 → 定義の ledger.layer → 設定）。決まらなければ None。"""
    if layer_arg:
        return clean_layer(root, layer_arg)
    f = flow_definition(root, flow_name)
    if f and f.get("ledger_layer"):
        return clean_layer(root, f["ledger_layer"])
    return configured_ledger_layer(root)


def _gate_step_view(step: Optional[dict], step_id: Any, rec: Any = None) -> dict:
    """gate の問いと選択肢。問いは runner が状態ファイルに残した文（参照を差し替えた後）を使う。"""
    options = (step or {}).get("options") or ["承認", "却下"]
    options = options if isinstance(options, list) else []
    reject = (step or {}).get("reject")
    reject = ["却下"] if reject is None else reject if isinstance(reject, list) else []
    asked = rec.get("gate_prompt") if isinstance(rec, dict) else None
    view: dict[str, Any] = {}
    if not isinstance(asked, str):
        asked = str((step or {}).get("prompt") or step_id)
        if REF_RE.search(asked):
            view["error"] = "問いの中身が記録に無いので、画面からは答えられません。端末で --resume を付けて確かめてください"
    return {
        **view,
        "gate_step": step_id,
        "prompt": asked,
        "options": [
            {"value": str(o), "reject": str(o) in [str(r) for r in reject],
             "answerable": isinstance(o, str) and bool(o)}
            for o in options
        ],
    }


def _find_step(fdef: Optional[dict], step_id: Any) -> Optional[dict]:
    if fdef:
        for s in fdef.get("steps") or []:
            if s.get("id") == step_id:
                return s
    return None


def gate_info(root: Path, flow_name: str, run_id: str, layer_arg: Optional[str]) -> dict:
    if not RUN_ID_RE.fullmatch(run_id or ""):
        return {"error": "run_id の形が違います"}
    layer = resolve_ledger_layer(root, flow_name, layer_arg)
    if layer is None:
        return {"error": "台帳の Layer が決まっていないか、Flow/ の下にありません"}
    state_dir = root / layer / "Documents" / "flow_runs"
    try:
        state = json.loads((state_dir / (run_id + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"error": "状態ファイルが見つかりません", "layer": layer}
    if not isinstance(state, dict):
        return {"error": "状態ファイルの形が違います", "layer": layer}
    if state.get("status") != "gate_waiting":
        return {"status": state.get("status"), "layer": layer}
    # gate_step が call step のときは、子 run の gate が実体（台帳は親と同じ場所）。
    # runner の call 上限は深さ3なので、状態の検査は深さ0〜3の4回要る
    cur_flow, cur_state = flow_name, state
    for _ in range(4):
        step_id = cur_state.get("gate_step")
        step = _find_step(flow_definition(root, cur_flow), step_id)
        steps = cur_state.get("steps")
        rec = steps.get(step_id) if isinstance(steps, dict) and isinstance(step_id, str) else None
        rec = rec if isinstance(rec, dict) else {}
        if step is None or step.get("type") != "call":
            view = _gate_step_view(step, step_id, rec)
            view.update({"status": "gate_waiting", "layer": layer, "flow": cur_flow})
            return view
        child_id = rec.get("child_run_id")
        if not isinstance(child_id, str) or not RUN_ID_RE.fullmatch(child_id):
            view = _gate_step_view(None, step_id)
            view.update({"status": "gate_waiting", "layer": layer, "flow": cur_flow,
                         "error": "子 run の状態が見つかりません"})
            return view
        try:
            cur_state = json.loads((state_dir / (child_id + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            view = _gate_step_view(None, step_id)
            view.update({"status": "gate_waiting", "layer": layer, "flow": cur_flow,
                         "error": "子 run の状態が見つかりません"})
            return view
        if not isinstance(cur_state, dict):
            return {"error": "状態ファイルの形が違います", "layer": layer}
        if cur_state.get("status") != "gate_waiting":
            return {"status": cur_state.get("status"), "layer": layer}
        cur_flow = str(step.get("flow"))
    return {"error": "call の段数が深すぎます", "layer": layer}


def run_ability(root: Path, allow_run: bool) -> dict:
    """画面から実行できるか。できないときは理由。"""
    if not allow_run:
        return {"can_run": False, "reason": "閲覧だけで起動しています。画面から実行するには --allow-run を付けて起動し直してください"}
    if not (root / RUNNER_REL).is_file():
        return {"can_run": False, "reason": "%s がありません。plc-flow を入れてください" % RUNNER_REL.as_posix()}
    return {"can_run": True, "reason": None}


# 台帳を探す場所: Layer と、その1つ下の SubLayer（Flow 全体は走査しない）
LEDGER_GLOBS = ("Flow/*/*/*/Documents/flow_runs", "Flow/*/*/*/sublayers/*/Documents/flow_runs")


def recent_results(root: Path, limit: int = 20) -> dict:
    """runner の状態ファイル（<Layer>/Documents/flow_runs/<run_id>.json）を新しい順に。子の run は出さない。"""
    files = []
    for pattern in LEDGER_GLOBS:
        for d in root.glob(pattern):
            layer = d.parent.parent.relative_to(root).as_posix()
            for p in d.glob("*.json"):
                if not RUN_ID_RE.fullmatch(p.stem):
                    continue
                try:
                    files.append((p.stat().st_mtime, p, layer))
                except OSError:
                    continue
    files.sort(key=lambda x: x[0], reverse=True)
    items: list = []
    for _, p, layer in files:
        if len(items) >= limit:
            break
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("parent_run"):
            continue
        items.append({"flow": data.get("flow"), "run_id": p.stem, "status": data.get("status"),
                      "started_at": data.get("started_at"), "layer": layer,
                      "reason": data.get("stopped_reason") if data.get("status") == "stopped" else None})
    return {"results": items}


def read_runner_output(root: Path, returncode: int, stdout: str) -> dict:
    """runner の最後の JSON と終了コードを、画面用の形にする。台帳の絶対パスは返さない。"""
    for line in reversed((stdout or "").strip().splitlines()):
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if not isinstance(j, dict) or "status" not in j:
            continue
        status = EXIT_STATUS.get(returncode, "failed")
        reason = j.get("reason")
        if reason is None and status == "stopped":
            reason = re.sub(r"^stopped: ", "", str(j["status"]))
        out = {"status": status, "flow": j.get("flow"), "run_id": j.get("run_id"),
               "llm_cost_usd": j.get("llm_cost_usd")}
        if reason:
            out["reason"] = str(reason).replace(str(root) + os.sep, "")
        return out
    return {"status": "failed", "reason": "runner の応答を読み取れませんでした（終了コード %s）" % returncode}


class Jobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._seq = 0

    def start(self, root: Path, argv: list, secret_inputs: dict, summary: dict) -> str:
        with self._lock:
            done = [k for k, v in self._jobs.items() if v["state"] == "done"]
            for k in done[: max(0, len(self._jobs) - 49)]:
                self._jobs.pop(k, None)
            self._seq += 1
            job_id = "job-%d" % self._seq
            self._jobs[job_id] = {"id": job_id, "state": "running",
                                  "request": summary, "result": None}
        t = threading.Thread(target=self._run, args=(job_id, root, argv, secret_inputs), daemon=True)
        t.start()
        return job_id

    def _run(self, job_id: str, root: Path, argv: list, secret_inputs: dict):
        """runner を1回呼ぶ。全体の制限時間は置かない（step ごとの制限時間は runner が見る）。
        秘密の値は引数に書かず、この間だけ在る一時ファイル（権限 600）で渡す。"""
        try:
            with tempfile.TemporaryDirectory(prefix="flowviewer-") as td:
                args = list(argv)
                for i, (key, value) in enumerate(secret_inputs.items()):
                    path = os.path.join(td, "in%d" % i)
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        f.write(value)
                    args.append("--input-file=%s=%s" % (key, path))
                proc = subprocess.run(args, cwd=str(root), stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, encoding="utf-8", errors="replace")
            result = read_runner_output(root, proc.returncode, proc.stdout)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result = {"status": "failed",
                      "reason": "runner を起動できませんでした: %s" % exc.__class__.__name__}
        with self._lock:
            self._jobs[job_id]["state"] = "done"
            self._jobs[job_id]["result"] = result

    def get(self, job_id: str) -> Optional[dict]:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None


def _check_request(root: Path, body: Any) -> tuple:
    """実行と gate の回答に共通の検査。(定義, Layer, inputs, error)。"""
    if not isinstance(body, dict):
        return None, None, None, "リクエストの形が違います"
    name = body.get("flow")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        return None, None, None, "フロー名の形が違います"
    fdef = flow_definition(root, name)
    if fdef is None or fdef.get("error"):
        return None, None, None, "そのフローは定義が読めません"
    if fdef.get("file") != ".claude/flows/%s.flow.yaml" % name:
        return None, None, None, "定義の名前とファイル名が一致しません"
    if fdef.get("terminal_only"):
        return None, None, None, "local / no_trace のフローは画面から実行できません。端末で実行してください"
    layer = body.get("layer") or None
    if layer is not None:
        layer = clean_layer(root, layer)
        if layer is None:
            return None, None, None, "Layer は Flow/ の下に在るフォルダのパスで書いてください"
    inputs = body.get("inputs") or {}
    if not isinstance(inputs, dict) or len(inputs) > MAX_INPUTS:
        return None, None, None, "inputs の形が違うか、多すぎます"
    declared = {i["key"] for i in fdef.get("inputs") or []}
    for k, v in inputs.items():
        if k not in declared:
            return None, None, None, "宣言されていない input です: %s" % k
        if not KEY_RE.fullmatch(k):
            return None, None, None, "input のキーの形が違います: %s" % k
        if not isinstance(v, str) or not v or len(v) > MAX_VALUE or "\0" in v:
            return None, None, None, "input の値は 1〜%d 字の文字列で書いてください: %s" % (MAX_VALUE, k)
    return fdef, layer, inputs, None


def _runner_argv(root: Path, fdef: dict, layer: Optional[str], inputs: dict) -> tuple:
    """(argv, 秘密の inputs)。値が `-` で始まっても引数と読まれないよう `--key=value` の形で渡す。"""
    argv = [sys.executable, str(root / RUNNER_REL), "--root", str(root), "run", fdef["name"], "--non-interactive"]
    if layer:
        argv.append("--layer=" + layer)
    secret_keys = {i["key"] for i in fdef.get("inputs") or [] if i.get("secret")}
    argv += ["--input=%s=%s" % (k, v) for k, v in inputs.items() if k not in secret_keys]
    return argv, {k: v for k, v in inputs.items() if k in secret_keys}


def validate_run_request(root: Path, body: Any) -> tuple:
    """(argv, 秘密の inputs, summary, error)。summary に値は入れない（キーだけ）。"""
    fdef, layer, inputs, err = _check_request(root, body)
    if err:
        return None, None, None, err
    for spec in fdef.get("inputs") or []:
        if spec.get("required") and spec["key"] not in inputs:
            return None, None, None, "必須の input がありません: %s" % spec["key"]
    argv, secret_inputs = _runner_argv(root, fdef, layer, inputs)
    return argv, secret_inputs, {"flow": fdef["name"], "layer": layer, "input_keys": list(inputs)}, None


def validate_gate_request(root: Path, body: Any) -> tuple:
    fdef, layer, inputs, err = _check_request(root, body)
    if err:
        return None, None, None, err
    run_id = body.get("run_id")
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        return None, None, None, "run_id の形が違います"
    info = gate_info(root, fdef["name"], run_id, layer)
    if info.get("status") != "gate_waiting" or info.get("error"):
        return None, None, None, "この run は gate の承認待ちではありません"
    answer = body.get("answer")
    if answer not in [o["value"] for o in info["options"] if o["answerable"]]:
        return None, None, None, "gate の答えが選択肢にありません"
    argv, secret_inputs = _runner_argv(root, fdef, layer, inputs)
    argv += ["--resume=" + run_id, "--gate-answer=" + answer]
    return argv, secret_inputs, {"flow": fdef["name"], "layer": layer, "run_id": run_id, "gate": True}, None


def make_handler(root: Path, token: str, jobs: Jobs, allow_run: bool):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # 静かにする
            pass

        def _host_ok(self) -> bool:
            host = self.headers.get("Host") or ""
            return host.split(":")[0].lower() in ALLOWED_HOSTS

        def _send(self, code: int, body: bytes, ctype: str, extra: Optional[dict] = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: Any):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", {"Cache-Control": "no-store"})

        def do_GET(self):
            if not self._host_ok():
                self._json(403, {"error": "host not allowed"})
                return
            parts = urlsplit(self.path)
            path = parts.path
            if path == "/api/flows":
                self._json(200, load_flows(root))
                return
            if path == "/api/config":
                self._json(200, run_ability(root, allow_run))
                return
            if path == "/api/results":
                self._json(200, recent_results(root))
                return
            if path.startswith("/api/jobs/"):
                job = jobs.get(path[len("/api/jobs/"):])
                if job is None:
                    self._json(404, {"error": "job not found"})
                else:
                    self._json(200, job)
                return
            if path == "/api/gate":
                q = parse_qs(parts.query)
                self._json(200, gate_info(root, (q.get("flow") or [""])[0],
                                          (q.get("run_id") or [""])[0],
                                          (q.get("layer") or [None])[0]))
                return
            if path == "/":
                fpath = STATIC / "index.html"
                if fpath.is_file():
                    self._send(200, fpath.read_bytes(),
                               "text/html; charset=utf-8", {"Cache-Control": "no-store"})
                    return
            entry = STATIC_FILES.get(path)
            if entry is not None:
                fpath = STATIC / entry[0]
                if fpath.is_file():
                    self._send(200, fpath.read_bytes(), entry[1])
                    return
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok():
                self._json(403, {"error": "host not allowed"})
                return
            try:
                token_ok = hmac.compare_digest(
                    self.headers.get("X-FlowViewer-Token") or "", token)
            except TypeError:
                token_ok = False
            if not token_ok:
                self._json(403, {"error": "トークンが無いか違います。起動した端末に出た URL（#token= の付いたもの）を開き直してください"})
                return
            ctype = self.headers.get("Content-Type") or ""
            if not ctype.startswith("application/json"):
                self._json(400, {"error": "application/json で送ってください"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > 65536:
                self._json(400, {"error": "リクエストの大きさが不正です"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._json(400, {"error": "JSON を読めません"})
                return
            path = urlsplit(self.path).path
            if path not in ("/api/run", "/api/gate"):
                self._json(404, {"error": "not found"})
                return
            ability = run_ability(root, allow_run)
            if not ability["can_run"]:
                self._json(403, {"error": ability["reason"]})
                return
            if path == "/api/run":
                argv, secret_inputs, summary, err = validate_run_request(root, body)
            else:
                argv, secret_inputs, summary, err = validate_gate_request(root, body)
            if err:
                self._json(400, {"error": err})
                return
            job_id = jobs.start(root, argv, secret_inputs, summary)
            self._json(202, {"job_id": job_id})

        def _readonly(self):
            self._json(405, {"error": "method not allowed"})

        do_PUT = _readonly
        do_DELETE = _readonly
        do_PATCH = _readonly
        do_HEAD = _readonly
        do_OPTIONS = _readonly
        do_TRACE = _readonly

    return Handler


def build_server(port: int, root: Path = REPO_ROOT, token: Optional[str] = None,
                 allow_run: bool = False) -> ThreadingHTTPServer:
    token = token or secrets.token_hex(16)
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(root, token, Jobs(), allow_run))


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="plc-flow のフロー定義を図で見る（127.0.0.1 だけ。--allow-run で実行もできる）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"既定 {DEFAULT_PORT}。0 で空いている番号")
    ap.add_argument("--root", default=str(REPO_ROOT), help="リポジトリの場所（.claude/flows の親）")
    ap.add_argument("--allow-run", action="store_true", help="画面からフローの実行と gate の回答をできるようにする")
    ap.add_argument("--no-browser", action="store_true", help="ブラウザを開かない（--allow-run のときは、いつも自動では開かない）")
    a = ap.parse_args(argv)
    root = Path(a.root).expanduser().resolve()
    token = secrets.token_hex(16)
    try:
        server = build_server(a.port, root, token=token, allow_run=a.allow_run)
    except OSError as exc:
        print(f"ポート {a.port} で起動できません（{exc}）。--port 0 を試してください", file=sys.stderr)
        return 2
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    mode = "実行もできる" if a.allow_run else "閲覧だけ"
    print(f"FlowViewer: {url}  （{mode}・root: {root}）  止めるときは Ctrl-C", flush=True)
    if a.allow_run:
        # トークンは # の後ろに書く（サーバにも送られない）。ブラウザを開くコマンドの引数はほかの利用者に見える
        # ことがあるので、自動では開かない
        print(f"画面から実行するときは、この URL をブラウザで開いてください（ほかの人に渡さない）: {url}#token={token}", flush=True)
    elif not a.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
