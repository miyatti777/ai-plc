# FlowViewer の実行まわりのテスト。一時フォルダの仮リポジトリに隣の plc-flow の runner をコピーし、本物の runner を動かす
# （script と gate だけのフロー。claude も Ollama も呼ばない）。利用者の定義・台帳には触らない。
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve()
TOOL_DIR = HERE.parents[1]
PLC_FLOW = TOOL_DIR.parent / "plc-flow"  # リポジトリでは experimental/plc-flow、コピーした先では tools/plc-flow
sys.path.insert(0, str(TOOL_DIR))

import server as fv  # noqa: E402

TOKEN = "testtoken"
LAYER = "Flow/209901/2099-01-01/flow-ledger"
OTHER_LAYER = "Flow/209901/2099-01-01/名札づくり"

FLOWS = {
    "echo-flow": """name: echo-flow
description: "入力をそのまま返す"
inputs:
  message: {type: string, required: true}
steps:
  - id: say
    type: script
    name: "返す"
    run: ["python3", "-c", "import json,sys; print(json.dumps({'said': sys.argv[1]}))", "${inputs.message}"]
""",
    "gate-flow": """name: gate-flow
description: "gate で止まる"
inputs:
  message: {type: string, required: true}
  token: {type: string, required: false, secret: true}
steps:
  - id: ask
    type: gate
    name: "進めてよいか"
    prompt: "このまま進めますか"
    options: [go, stop]
    reject: [stop]
  - id: after
    type: script
    name: "秘密の長さだけを返す"
    run: ["python3", "-c", "import json,sys; print(json.dumps({'n': len(sys.argv[1])}))", "${inputs.token}"]
""",
    "jp-gate-flow": """name: jp-gate-flow
description: "既定の選択肢の gate"
steps:
  - {id: ask, type: gate, name: "聞く", prompt: "進めますか"}
""",
    "mid-flow": "name: mid-flow\nsteps:\n  - {id: c, type: call, flow: jp-gate-flow}\n",
    "top-flow": "name: top-flow\nsteps:\n  - {id: c, type: call, flow: mid-flow}\n",
    "top3-flow": "name: top3-flow\nsteps:\n  - {id: c, type: call, flow: top-flow}\n",
    "summary-gate": """name: summary-gate
steps:
  - id: s
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({'text': '目次を3段にした'}))"]
  - {id: ask, type: gate, prompt: "この要約でよいですか: ${steps.s.output.text}"}
""",
    "mid-summary": "name: mid-summary\nsteps:\n  - {id: c, type: call, flow: summary-gate}\n",
    "fail-flow": """name: fail-flow
steps:
  - id: boom
    type: script
    run: ["python3", "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"]
""",
    "badledger-flow": "name: badledger-flow\nledger: {layer: ../outside}\nsteps:\n  - {id: ask, type: gate, prompt: x}\n",
    "local-flow": """name: local-flow
local: true
no_trace: true
steps:
  - {id: s, type: script, run: ["true"]}
""",
}


@unittest.skipUnless((PLC_FLOW / "runner.py").is_file(), "隣に plc-flow が無い環境では省略")
class ExecBase(unittest.TestCase):
    allow_run = True

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="flowviewer-exec-")).resolve()
        self.root = self.tmp / "repo"
        flows = self.root / ".claude" / "flows"
        flows.mkdir(parents=True)
        for name, text in FLOWS.items():
            (flows / (name + ".flow.yaml")).write_text(text, encoding="utf-8")
        for layer in (LAYER, OTHER_LAYER):
            (self.root / layer).mkdir(parents=True)
        (self.root / ".ai-plc").mkdir()
        (self.root / ".ai-plc" / "config.yaml").write_text("plc_flow:\n  ledger_layer: %s\n" % LAYER, encoding="utf-8")
        tool = self.root / "tools" / "plc-flow"
        tool.mkdir(parents=True)
        for f in ("runner.py", "local_llm.py"):
            shutil.copy(PLC_FLOW / f, tool / f)
        self.server = fv.build_server(0, self.root, token=TOKEN, allow_run=self.allow_run)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def request(self, path, body=None, token=None, headers=None, raw=None):
        h = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        if token is not None:
            h["X-FlowViewer-Token"] = token
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def post_and_wait(self, path, body):
        status, data = self.request(path, body, token=TOKEN)
        self.assertEqual(status, 202, data)
        deadline = time.time() + 30
        while time.time() < deadline:
            _, job = self.request("/api/jobs/" + data["job_id"])
            if job["state"] == "done":
                return job
            time.sleep(0.05)
        self.fail("job が終わりません")

    def state(self, run_id, layer=LAYER):
        return json.loads((self.root / layer / "Documents" / "flow_runs" / (run_id + ".json")).read_text(encoding="utf-8"))


class ExecTests(ExecBase):
    def test_config_says_can_run(self):
        self.assertEqual(self.request("/api/config"), (200, {"can_run": True, "reason": None}))

    def test_post_guards(self):
        body = {"flow": "echo-flow", "inputs": {"message": "a"}}
        self.assertEqual(self.request("/api/run", body)[0], 403)
        self.assertEqual(self.request("/api/run", body, token="wrong")[0], 403)
        self.assertEqual(self.request("/api/run", body, token=TOKEN, headers={"Host": "evil.example.com"})[0], 403)
        self.assertEqual(self.request("/api/run", raw=b"{}", token=TOKEN, headers={"Content-Type": "text/plain"})[0], 400)
        self.assertEqual(self.request("/api/run", {"flow": "x" * 70000}, token=TOKEN)[0], 400)
        self.assertEqual(self.request("/api/nope", body, token=TOKEN)[0], 404)

    def test_run_completes_with_free_text(self):
        """日本語・空白・`-` で始まる値も、引数として読まれずにそのまま届く。"""
        for text in ("名札 10 枚", "--layer=/tmp"):
            job = self.post_and_wait("/api/run", {"flow": "echo-flow", "inputs": {"message": text}})
            self.assertEqual(job["result"]["status"], "completed", job)
            self.assertEqual(job["request"]["input_keys"], ["message"])
            self.assertNotIn(text, json.dumps(job, ensure_ascii=False))
            self.assertNotIn(str(self.root), json.dumps(job, ensure_ascii=False))
            self.assertEqual(self.state(job["result"]["run_id"])["steps"]["say"]["output"]["said"], text)

    def test_run_in_given_layer(self):
        job = self.post_and_wait("/api/run", {"flow": "echo-flow", "layer": OTHER_LAYER, "inputs": {"message": "a"}})
        self.assertEqual(job["result"]["status"], "completed", job)
        self.state(job["result"]["run_id"], OTHER_LAYER)
        for bad in ("../outside", "Flow", "Flow/../..", str(self.root / LAYER), "Flow/209901/2099-01-01/none"):
            status, data = self.request("/api/run", {"flow": "echo-flow", "layer": bad, "inputs": {"message": "a"}}, token=TOKEN)
            self.assertEqual(status, 400, bad)
            self.assertIn("Layer", data["error"])

    def test_run_rejects_bad_requests(self):
        for body, word in (({"flow": "../x"}, "フロー名"), ({"flow": "none"}, "定義"),
                           ({"flow": "echo-flow"}, "必須"),
                           ({"flow": "echo-flow", "inputs": {"message": "a", "nosuch": "x"}}, "nosuch"),
                           ({"flow": "echo-flow", "inputs": {"message": "a" * 5000}}, "message"),
                           ({"flow": "local-flow"}, "端末")):
            status, data = self.request("/api/run", body, token=TOKEN)
            self.assertEqual(status, 400, body)
            self.assertIn(word, data["error"])

    def test_failure_shows_reason(self):
        job = self.post_and_wait("/api/run", {"flow": "fail-flow"})
        self.assertEqual(job["result"]["status"], "stopped")
        self.assertIn("boom", job["result"]["reason"])

    def test_gate_roundtrip_with_secret(self):
        job = self.post_and_wait("/api/run", {"flow": "gate-flow", "inputs": {"message": "a", "token": "sekret1"}})
        self.assertEqual(job["result"]["status"], "gate_waiting", job)
        run_id = job["result"]["run_id"]
        _, info = self.request("/api/gate?flow=gate-flow&run_id=" + run_id)
        self.assertEqual((info["status"], info["prompt"]), ("gate_waiting", "このまま進めますか"))
        self.assertEqual([(o["value"], o["reject"], o["answerable"]) for o in info["options"]],
                         [("go", False, True), ("stop", True, True)])
        status, data = self.request("/api/gate", {"flow": "gate-flow", "run_id": run_id, "answer": "maybe"}, token=TOKEN)
        self.assertEqual(status, 400)
        job = self.post_and_wait("/api/gate", {"flow": "gate-flow", "run_id": run_id, "answer": "go",
                                               "inputs": {"token": "sekret1"}})
        self.assertEqual(job["result"]["status"], "completed", job)
        self.assertEqual(self.state(run_id)["steps"]["after"]["output"]["n"], 7)
        for p in (self.root / LAYER).rglob("*"):
            if p.is_file():
                self.assertNotIn("sekret1", p.read_text(encoding="utf-8"), str(p))
        status, _ = self.request("/api/gate", {"flow": "gate-flow", "run_id": run_id, "answer": "go"}, token=TOKEN)
        self.assertEqual(status, 400)

    def test_gate_shows_the_question_with_its_content(self):
        for flow in ("summary-gate", "mid-summary"):
            run_id = self.post_and_wait("/api/run", {"flow": flow})["result"]["run_id"]
            url = "/api/gate?flow=%s&run_id=%s" % (flow, run_id)
            _, info = self.request(url)
            self.assertEqual(info["prompt"], "この要約でよいですか: 目次を3段にした")
        # 問いの中身が記録に無い run は、中身を見ないまま答えさせない
        path = self.root / LAYER / "Documents" / "flow_runs" / (run_id + ".json")
        child = json.loads(path.read_text(encoding="utf-8"))["steps"]["c"]["child_run_id"]
        path = path.with_name(child + ".json")
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["steps"]["ask"]["gate_prompt"]
        path.write_text(json.dumps(data), encoding="utf-8")
        _, info = self.request(url)
        self.assertIn("問いの中身", info["error"])
        status, _ = self.request("/api/gate", {"flow": flow, "run_id": run_id, "answer": "承認"}, token=TOKEN)
        self.assertEqual(status, 400)
        for text in ("[]", '{"status": "gate_waiting", "steps": []}'):
            path.write_text(text, encoding="utf-8")
            self.assertEqual(self.request(url)[0], 200)

    def test_token_is_only_in_the_printed_url(self):
        for path in ("/", "/app.js"):
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, path), timeout=5) as r:
                self.assertNotIn(TOKEN, r.read().decode("utf-8") + str(r.headers))
        for allow in (True, False):
            srv = mock.Mock(server_address=("127.0.0.1", 9))
            srv.serve_forever.side_effect = KeyboardInterrupt
            with mock.patch.object(fv, "build_server", return_value=srv) as build, mock.patch.object(fv.webbrowser, "open") as opened, \
                    mock.patch("builtins.print") as pr:
                self.assertEqual(fv.main(["--root", str(self.root)] + (["--allow-run"] if allow else [])), 0)
            token = build.call_args[1]["token"]
            shown = " ".join(str(c[0][0]) for c in pr.call_args_list)
            self.assertEqual("http://127.0.0.1:9/#token=" + token in shown, allow)
            # ブラウザを開くコマンドの引数はほかの利用者に見えることがあるので、トークンつきの URL は渡さない
            self.assertNotIn(token, str(opened.call_args))
            self.assertEqual(opened.called, not allow)

    def test_secret_is_not_on_the_command_line(self):
        argv, secret_inputs, summary, err = fv.validate_run_request(
            self.root, {"flow": "gate-flow", "inputs": {"message": "a", "token": "sekret1"}})
        self.assertIsNone(err)
        self.assertNotIn("sekret1", json.dumps([argv, summary]))
        self.assertEqual(secret_inputs, {"token": "sekret1"})

    def test_child_gate_and_default_options(self):
        """call の先（3段まで）の gate を見つけ、既定の「承認／却下」で答えられる。"""
        for flow, answer, expect in (("mid-flow", "承認", "completed"), ("top-flow", "承認", "completed"),
                                     ("top3-flow", "却下", "stopped")):
            run_id = self.post_and_wait("/api/run", {"flow": flow})["result"]["run_id"]
            _, info = self.request("/api/gate?flow=%s&run_id=%s" % (flow, run_id))
            self.assertEqual((info["status"], info["flow"]), ("gate_waiting", "jp-gate-flow"), flow)
            self.assertEqual([o["value"] for o in info["options"]], ["承認", "却下"])
            job = self.post_and_wait("/api/gate", {"flow": flow, "run_id": run_id, "answer": answer})
            self.assertEqual(job["result"]["status"], expect, job)

    def test_gate_info_rejects_bad_layer(self):
        _, info = self.request("/api/gate?flow=gate-flow&run_id=20990101T120000-abcd1234&layer=../../etc")
        self.assertIn("error", info)
        self.assertIsNone(fv.resolve_ledger_layer(self.root, "badledger-flow", None))

    def test_results_listed_without_child_runs(self):
        run_id = self.post_and_wait("/api/run", {"flow": "mid-flow"})["result"]["run_id"]
        self.post_and_wait("/api/run", {"flow": "echo-flow", "layer": OTHER_LAYER, "inputs": {"message": "a"}})
        _, data = self.request("/api/results")
        got = {(x["flow"], x["status"], x["layer"]) for x in data["results"]}
        self.assertEqual(got, {("mid-flow", "gate_waiting", LAYER), ("echo-flow", "completed", OTHER_LAYER)})
        self.assertIn(run_id, [x["run_id"] for x in data["results"]])

    def test_missing_runner_is_explained(self):
        os.remove(self.root / "tools" / "plc-flow" / "runner.py")
        _, conf = self.request("/api/config")
        self.assertFalse(conf["can_run"])
        self.assertIn("runner.py", conf["reason"])


class ReadOnlyTests(ExecBase):
    allow_run = False

    def test_run_and_gate_are_refused(self):
        """--allow-run が無ければ、正しいトークンでも実行しない。"""
        _, conf = self.request("/api/config")
        self.assertFalse(conf["can_run"])
        for path in ("/api/run", "/api/gate"):
            status, data = self.request(path, {"flow": "echo-flow", "inputs": {"message": "a"}}, token=TOKEN)
            self.assertEqual(status, 403)
            self.assertIn("--allow-run", data["error"])
        self.assertFalse((self.root / LAYER / "Documents").exists())


HARNESS_JS = r"""
"use strict";
const fs = require("fs");
const payload = JSON.parse(fs.readFileSync(process.argv[2], "utf-8"));
const appPath = process.argv[3];
const calls = [];

class Stub {
  constructor(tag) {
    this.tagName = tag; this.attrs = {}; this.children = []; this.listeners = {};
    this._text = ""; this.value = ""; this.disabled = false; this.style = {};
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  appendChild(c) { this.children.push(c); return c; }
  append(...cs) { for (const c of cs) this.children.push(typeof c === "string" ? { _text: c, children: [] } : c); }
  replaceChildren(...cs) { this.children = []; this.append(...cs); }
  addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent || c._text || "").join(""); }
}
const byId = {};
for (const id of ["meta", "flow-list", "inputs", "graph", "detail", "run-panel", "gate-panel", "results"]) byId[id] = new Stub("div");
global.document = {
  getElementById: id => byId[id],
  createElement: tag => new Stub(tag),
  createElementNS: (ns, tag) => new Stub(tag),
};
const stored = {};
global.sessionStorage = { getItem: k => (k in stored ? stored[k] : null), setItem: (k, v) => { stored[k] = v; } };
global.location = { hash: process.argv[4] === "notoken" ? "" : "#token=tok123", pathname: "/" };
global.history = { replaceState: (a, b, url) => { global.location.hash = ""; stored.replaced = url; } };
global.fetch = async (url, opts) => {
  calls.push({ url: String(url), opts: opts || {} });
  if (String(url).startsWith("/api/flows")) return { ok: true, json: async () => payload };
  if (String(url).startsWith("/api/config")) return { ok: true, json: async () => ({ can_run: process.argv[4] !== "readonly", reason: "閲覧だけで起動しています" }) };
  if (String(url).startsWith("/api/results")) return { ok: true, json: async () => ({ results: [] }) };
  if (String(url) === "/api/run") return { ok: true, json: async () => ({ job_id: "job-1" }) };
  if (String(url).startsWith("/api/jobs/")) return { ok: true, json: async () => ({ state: "done", request: { flow: "echo-flow" }, result: { status: "completed", run_id: "20990101T120000-abcd1234" } }) };
  return { ok: false, json: async () => ({}) };
};
global.setInterval = () => 0;
global.setTimeout = (fn) => 0;
global.alert = (msg) => { calls.push({ alert: String(msg) }); };

eval(fs.readFileSync(appPath, "utf-8"));

function walk(node, out) {
  out = out || [];
  for (const c of (node.children || [])) { out.push(c); walk(c, out); }
  return out;
}

(async () => {
  for (let i = 0; i < 12; i++) await new Promise(r => setImmediate(r));
  const out = {};
  const item = byId["flow-list"].children.find(c => c.textContent.includes("echo-flow"));
  if (item && item.listeners.click) item.listeners.click[0]();
  for (let i = 0; i < 6; i++) await new Promise(r => setImmediate(r));
  const panelKids = walk(byId["run-panel"]);
  out.panelText = byId["run-panel"].textContent;
  const inputs = panelKids.filter(c => c.tagName === "input");
  out.inputKeys = inputs.map(c => c.attrs["data-key"]);
  for (const inp of inputs) {
    if (inp.attrs["data-key"] === "message") inp.value = "名札 10 枚";
    if (inp.attrs["data-key"] === "__layer") inp.value = "";
    if (inp.listeners.input) inp.listeners.input[0]();
  }
  const btn = panelKids.find(c => c.tagName === "button" && c.textContent.includes("実行する"));
  out.hasRunButton = !!btn;
  if (btn && btn.listeners.click) btn.listeners.click[0]();
  for (let i = 0; i < 12; i++) await new Promise(r => setImmediate(r));
  out.calls = calls.map(c => ({ url: c.url, method: (c.opts && c.opts.method) || "GET",
                                token: c.opts && c.opts.headers ? c.opts.headers["X-FlowViewer-Token"] : null,
                                body: c.opts ? c.opts.body : null, alert: c.alert || null }));
  out.hash = global.location.hash; out.replaced = stored.replaced;
  out.panelAfter = byId["run-panel"].textContent;
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(shutil.which("node"), "node が無い環境では app.js の実行テストを省略")
class AppJsExecTests(ExecBase):
    def run_harness(self, mode):
        payload_path = self.tmp / "payload.json"
        harness_path = self.tmp / "harness.js"
        payload_path.write_text(json.dumps(fv.load_flows(self.root), ensure_ascii=False), encoding="utf-8")
        harness_path.write_text(HARNESS_JS, encoding="utf-8")
        proc = subprocess.run(["node", str(harness_path), str(payload_path), str(TOOL_DIR / "static" / "app.js"), mode],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_run_panel_and_post(self):
        out = self.run_harness("run")
        self.assertTrue(out["hasRunButton"])
        self.assertEqual(out["inputKeys"], ["message", "__layer"])
        run_calls = [c for c in out["calls"] if c["url"] == "/api/run"]
        self.assertEqual(len(run_calls), 1, out["calls"])
        self.assertEqual((run_calls[0]["method"], run_calls[0]["token"]), ("POST", "tok123"))
        body = json.loads(run_calls[0]["body"])
        self.assertEqual((body["flow"], body["inputs"]), ("echo-flow", {"message": "名札 10 枚"}))
        self.assertIn("completed", out["panelAfter"])
        self.assertEqual((out["hash"], out["replaced"]), ("", "/"))   # アドレス欄にトークンを残さない

    def test_page_opened_without_token_explains(self):
        out = self.run_harness("notoken")
        self.assertFalse(out["hasRunButton"])
        self.assertIn("端末に出た URL", out["panelText"])

    def test_readonly_panel_has_no_run_button(self):
        out = self.run_harness("readonly")
        self.assertFalse(out["hasRunButton"])
        self.assertIn("閲覧だけで起動しています", out["panelText"])


if __name__ == "__main__":
    unittest.main()
