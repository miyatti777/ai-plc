# FlowViewer の表示のテスト。合成した仮リポジトリ（tmp 配下）だけで検証し、本物の定義には触らない。
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from pathlib import Path

HERE = Path(__file__).resolve()
TOOL_DIR = HERE.parents[1]
sys.path.insert(0, str(TOOL_DIR))

import server as fv  # noqa: E402

FIXTURES = {
    "task-complete.flow.yaml": """name: task-complete
description: "対象 Layer の backlog の該当タスクを completed にする（検証・読み戻しつき）"
inputs:
  layer: {type: string, required: true}
  task: {type: string, required: true}
  result: {type: string, required: true}
steps:
  - id: check
    type: script
    name: "対象タスクの実在と現在の状態を確認"
    timeout_sec: 60
    run: ["python3", "x.py", "check", "${inputs.layer}", "${inputs.task}"]
  - id: apply
    type: script
    name: "status を completed にする"
    when: "${steps.check.output.status} != 'completed'"
    run: ["python3", "x.py", "apply", "${inputs.layer}", "${inputs.task}", "${inputs.result}"]
  - id: verify
    type: script
    name: "読み戻して確認"
    on_error: continue
    run: ["python3", "x.py", "verify", "${inputs.layer}", "${inputs.task}"]
""",
    "sample-echo.flow.yaml": """name: sample-echo
description: "入力した文を script step で受け渡すだけのサンプル"
inputs:
  message: {type: string, required: true}
steps:
  - id: first
    type: script
    name: "入力を JSON で返す"
    run: ["python3", "-c", "x", "${inputs.message}"]
  - id: second
    type: script
    name: "前 step の出力を受けて ok を返す"
    run: ["python3", "-c", "x", "${steps.first.output.echo}"]
  - id: never
    type: gate
    name: "when が false のため skip される gate（デモ）"
    when: "${steps.second.output.ok} == false"
    prompt: "ここは表示されません"
""",
    "all-types.flow.yaml": """name: all-types
description: "llm と call を含む合成フロー"
inputs:
  topic: {type: string, required: true}
  token: {type: string, required: false, secret: true}
ledger:
  layer: "Flow/209901/2099-01-01/flow-ledger"
steps:
  - id: think
    type: llm
    name: "要点を考える"
    prompt: "${inputs.topic} の要点を3つ挙げる"
    output_schema: {type: object, properties: {points: {type: array}}, required: [points]}
    tools: read
    model: opus
  - id: ask
    type: gate
    name: "進めてよいか聞く"
    prompt: "このまま進めますか"
    options: [go, stop]
    reject: [stop]
  - id: sub
    type: call
    name: "サブフローを呼ぶ"
    flow: sample-echo
    with: {message: "${steps.think.output.points}"}
""",
    "weird.flow.yaml": """name: weird
description: "日付として解釈される値と循環 alias を含む定義"
steps:
  - id: dated
    type: gate
    name: "日付の prompt"
    prompt: 2099-01-01
  - id: cyclic
    type: llm
    name: "循環する output_schema"
    prompt: "x"
    output_schema: &a {type: object, self: *a}
""",
    "broken.flow.yaml": "name: broken\nsteps: [unclosed\n",
}


def make_root() -> Path:
    root = Path(tempfile.mkdtemp(prefix="flowviewer-test-"))
    flows = root / ".claude" / "flows"
    flows.mkdir(parents=True)
    for name, text in FIXTURES.items():
        (flows / name).write_text(text, encoding="utf-8")
    return root


ROOT = make_root()


def tearDownModule():
    shutil.rmtree(ROOT, ignore_errors=True)


def flow_by_name(name):
    for f in fv.load_flows(ROOT)["flows"]:
        if f["name"] == name:
            return f
    raise AssertionError("flow not found: %s" % name)


class SummarizeTests(unittest.TestCase):
    def test_task_complete(self):
        f = flow_by_name("task-complete")
        self.assertNotIn("error", f)
        self.assertEqual([i["key"] for i in f["inputs"]], ["layer", "task", "result"])
        self.assertTrue(all(i["required"] for i in f["inputs"]))
        self.assertEqual([s["id"] for s in f["steps"]], ["check", "apply", "verify"])
        check, apply_step, verify = f["steps"]
        self.assertEqual(check["timeout_sec"], 60)
        self.assertEqual(apply_step["type"], "script")
        self.assertIn("steps.check", apply_step["when"])
        self.assertIn("${steps.check.output.status}", [r["expr"] for r in apply_step["refs"]])
        self.assertEqual(verify["on_error"], "continue")

    def test_sample_echo_gate(self):
        f = flow_by_name("sample-echo")
        gate = f["steps"][2]
        self.assertEqual(gate["type"], "gate")
        self.assertIn("prompt", gate)

    def test_all_types(self):
        f = flow_by_name("all-types")
        self.assertEqual(f["ledger_layer"], "Flow/209901/2099-01-01/flow-ledger")
        secret = [i for i in f["inputs"] if i["key"] == "token"][0]
        self.assertTrue(secret["secret"])
        think, ask, sub = f["steps"]
        self.assertEqual(think["type"], "llm")
        self.assertEqual(think["model"], "opus")
        self.assertIn("points", json.dumps(think["output_schema"]))
        self.assertEqual(ask["options"], ["go", "stop"])
        self.assertEqual(ask["reject"], ["stop"])
        self.assertEqual(sub["type"], "call")
        self.assertEqual(sub["flow"], "sample-echo")
        self.assertIn({"kind": "steps", "name": "think",
                       "expr": "${steps.think.output.points}"}, sub["refs"])

    def test_weird_values_do_not_break_others(self):
        # 日付として解釈される prompt は文字列化され、循環 alias の定義だけがエラーになる
        f = flow_by_name("weird")
        if "error" not in f:
            dated = f["steps"][0]
            self.assertEqual(dated["prompt"], "2099-01-01")
        self.assertNotIn("error", flow_by_name("task-complete"))
        data = fv.load_flows(ROOT)
        self.assertEqual(len(data["flows"]), 5)

    def test_broken_yaml_is_an_error_entry(self):
        f = flow_by_name("broken")
        self.assertIn("error", f)
        self.assertNotIn("error", flow_by_name("task-complete"))


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = fv.build_server(0, ROOT)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, path, method="GET", host=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path),
                                     method=method,
                                     data=b"{}" if method not in ("GET", "HEAD") else None)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def get(self, path, host=None):
        return self.request(path, "GET", host)

    def test_bind_is_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_api_flows(self):
        status, body = self.get("/api/flows")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(len(data["flows"]), 5)
        # 応答に絶対パスを含めない
        self.assertNotIn(str(ROOT), body.decode("utf-8"))

    def test_index_and_static(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"FlowViewer", body)
        status, _ = self.get("/app.js")
        self.assertEqual(status, 200)
        status, _ = self.get("/style.css")
        self.assertEqual(status, 200)

    def test_page_cannot_be_framed(self):
        for path in ("/", "/app.js", "/api/flows"):
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, path), timeout=5) as r:
                csp = r.headers["Content-Security-Policy"]
                for part in ("frame-ancestors 'none'", "base-uri 'none'", "form-action 'none'"):
                    self.assertIn(part, csp)
                self.assertEqual(r.headers["X-Frame-Options"], "DENY")

    def test_not_found(self):
        status, _ = self.get("/nope")
        self.assertEqual(status, 404)

    def test_write_methods_rejected(self):
        # POST は実行の口（トークン必須なので 403）。それ以外は 405
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS", "TRACE"):
            status, _ = self.request("/api/flows", method)
            self.assertEqual(status, 405, method)
        status, _ = self.request("/api/run", "POST")
        self.assertEqual(status, 403)

    def test_bad_host_rejected(self):
        status, _ = self.get("/api/flows", host="evil.example.com")
        self.assertEqual(status, 403)

    def test_reflects_edits_without_restart(self):
        target = ROOT / ".claude" / "flows" / "sample-echo.flow.yaml"
        original = target.read_text(encoding="utf-8")
        try:
            target.write_text(original.replace("受け渡すだけのサンプル", "書き換えテスト"),
                              encoding="utf-8")
            status, body = self.get("/api/flows")
            self.assertEqual(status, 200)
            self.assertIn("書き換えテスト", body.decode("utf-8"))
        finally:
            target.write_text(original, encoding="utf-8")


HARNESS_JS = r"""
"use strict";
const fs = require("fs");
const payload = JSON.parse(fs.readFileSync(process.argv[2], "utf-8"));
const appPath = process.argv[3];

class Stub {
  constructor(tag) {
    this.tagName = tag; this.attrs = {}; this.children = []; this.listeners = {}; this._text = ""; this.style = {};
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
global.fetch = async (url) => {
  if (String(url).startsWith("/api/flows")) return { ok: true, json: async () => payload };
  if (String(url).startsWith("/api/config")) return { ok: true, json: async () => ({ can_run: false, reason: "閲覧だけ" }) };
  if (String(url).startsWith("/api/results")) return { ok: true, json: async () => ({ results: [] }) };
  return { ok: false, json: async () => ({}) };
};
global.alert = () => {};
global.setInterval = () => 0;

eval(fs.readFileSync(appPath, "utf-8"));

(async () => {
  for (let i = 0; i < 10; i++) await new Promise(r => setImmediate(r));
  const out = {};
  out.listText = byId["flow-list"].textContent;
  const item = byId["flow-list"].children.find(c => c.textContent.includes("task-complete"));
  if (item && item.listeners.click) item.listeners.click[0]();
  const graphKids = byId["graph"].children;
  const svg = graphKids[graphKids.length - 1];
  out.svgText = svg ? svg.textContent : "";
  const nodes = (svg ? svg.children : []).filter(c => c.attrs && c.attrs.class === "node");
  out.nodeCount = nodes.length;
  const texts = nodes.map(n => n.textContent);
  const clickNode = (needle) => {
    const g = nodes[texts.findIndex(t => t.includes(needle))];
    if (g && g.listeners.click) g.listeners.click[0]();
    return byId["detail"].textContent;
  };
  out.detailApply = clickNode("apply");
  out.detailCheck = clickNode("check");
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(shutil.which("node"), "node が無い環境では app.js の実行テストを省略")
class AppJsTests(unittest.TestCase):
    def test_app_js_renders_graph_and_detail(self):
        payload = fv.load_flows(ROOT)
        with tempfile.TemporaryDirectory() as td:
            payload_path = Path(td) / "payload.json"
            harness_path = Path(td) / "harness.js"
            payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            harness_path.write_text(HARNESS_JS, encoding="utf-8")
            proc = subprocess.run(
                ["node", str(harness_path), str(payload_path),
                 str(TOOL_DIR / "static" / "app.js")],
                capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertIn("task-complete", out["listText"])
        self.assertEqual(out["nodeCount"], 3)
        self.assertIn("script · apply", out["svgText"])
        self.assertIn("${steps.check.output.status}", out["svgText"])
        self.assertIn("条件 (when)", out["detailApply"])
        self.assertIn("${steps.check.output.status}", out["detailApply"])
        self.assertIn("timeout_sec", out["detailCheck"])
        self.assertIn("60", out["detailCheck"])


if __name__ == "__main__":
    unittest.main()
