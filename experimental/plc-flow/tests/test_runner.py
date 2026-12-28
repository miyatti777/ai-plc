#!/usr/bin/env python3
"""plc-flow runner のテスト。合成した仮リポジトリ（一時フォルダ）だけで検証し、本物の Flow には触らない。
実行: python3 -m unittest discover -s tools/plc-flow/tests
"""
import datetime
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "..", "runner.py")

_spec = importlib.util.spec_from_file_location("plc_flow_runner", RUNNER)
runner_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner_mod)

FAKE_LLM = '''import json, os, sys
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": os.environ.get("FAKE_AUTH_METHOD", "claude.ai")}))
    sys.exit(0)
argv_log = os.environ.get("FAKE_LLM_ARGV")
if argv_log:
    with open(argv_log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\\n")
result = os.environ.get("FAKE_LLM_RESULT", '{"answer": "ok"}')
cost = float(os.environ.get("FAKE_LLM_COST", "0.01"))
usage = {"input_tokens": 10, "output_tokens": 5}
model_usage = {"claude-test": {"inputTokens": 10, "outputTokens": 5}}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": result,
                  "total_cost_usd": cost, "usage": usage, "modelUsage": model_usage,
                  "session_id": "fake-session", "duration_ms": 12, "num_turns": 1}))
'''


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_json(path):
    return json.loads(read_text(path))


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.root, ".claude", "flows"))
        os.makedirs(os.path.join(self.root, ".ai-plc"))
        with open(os.path.join(self.root, ".ai-plc", "config.yaml"), "w", encoding="utf-8") as f:
            f.write("plc_flow:\n  ledger_layer: Flow/209901/2099-01-01/flow-ledger\n")
        # 既定の台帳 Layer（上の設定）
        self.layer_docs = os.path.join(self.root, "Flow", "209901", "2099-01-01", "flow-ledger", "Documents")
        os.makedirs(self.layer_docs)
        self.fake_llm = os.path.join(self.tmp, "fake_llm.py")
        with open(self.fake_llm, "w", encoding="utf-8") as f:
            f.write(FAKE_LLM)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_flow(self, name, text):
        with open(os.path.join(self.root, ".claude", "flows", f"{name}.flow.yaml"), "w", encoding="utf-8") as f:
            f.write(text)

    def run_cli(self, *argv, extra_env=None):
        env = dict(os.environ)
        env["PLC_FLOW_LLM_CMD"] = os.path.join(self.tmp, "fake_llm_cmd")
        env["PLC_FLOW_NONINTERACTIVE"] = "1"
        env.pop("ANTHROPIC_API_KEY", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run([sys.executable, RUNNER, "--root", self.root] + list(argv),
                              capture_output=True, text=True, env=env)

    def setUp_fake_cmd(self):
        wrapper = os.path.join(self.tmp, "fake_llm_cmd")
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write(f"#!/bin/sh\nexec {sys.executable} {self.fake_llm} \"$@\"\n")
        os.chmod(wrapper, 0o755)

    def last_json(self, proc):
        lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
        return json.loads(lines[-1])

    def state_of(self, run_id):
        return read_json(os.path.join(self.layer_docs, "flow_runs", run_id + ".json"))

    # --- 定義検証 ---
    def test_validate_duplicate_ids(self):
        self.write_flow("dup", "name: dup\nsteps:\n  - {id: a, type: script, run: ['true']}\n  - {id: a, type: script, run: ['true']}\n")
        p = self.run_cli("validate", "dup")
        self.assertEqual(p.returncode, 2)
        self.assertIn("重複", p.stdout)

    def test_validate_undeclared_ref(self):
        self.write_flow("badref", "name: badref\nsteps:\n  - {id: a, type: script, run: ['echo', '${inputs.nope}']}\n")
        p = self.run_cli("validate", "badref")
        self.assertEqual(p.returncode, 2)

    def test_validate_call_cycle(self):
        self.write_flow("loopa", "name: loopa\nsteps:\n  - {id: c, type: call, flow: loopb}\n")
        self.write_flow("loopb", "name: loopb\nsteps:\n  - {id: c, type: call, flow: loopa}\n")
        p = self.run_cli("validate", "loopa")
        self.assertEqual(p.returncode, 2)

    def test_validate_llm_requires_schema(self):
        self.write_flow("noschema", "name: noschema\nsteps:\n  - {id: l, type: llm, prompt: 'hi'}\n")
        p = self.run_cli("validate", "noschema")
        self.assertEqual(p.returncode, 2)

    def test_validate_llm_model_and_tools_rejected(self):
        self.write_flow("withmodel", "name: withmodel\nsteps:\n  - {id: l, type: llm, prompt: 'hi', model: sonnet, output_schema: {type: object}}\n")
        p = self.run_cli("validate", "withmodel")
        self.assertEqual(p.returncode, 2)
        self.assertIn("model", p.stdout)
        self.write_flow("withtools", "name: withtools\nsteps:\n  - {id: l, type: llm, prompt: 'hi', tools: write, output_schema: {type: object}}\n")
        p = self.run_cli("validate", "withtools")
        self.assertEqual(p.returncode, 2)

    # --- llm 起動の型 ---
    def test_llm_command_fixed_form(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PLC_FLOW_LLM_CMD", None)
            cmd = runner_mod.build_llm_command("/work/repo", "prompt")
            cmd_read = runner_mod.build_llm_command("/work/repo", "prompt", tools="read")
        def val_after(flag, c):
            return c[c.index(flag) + 1]
        self.assertEqual(val_after("--model", cmd), "opus")
        self.assertEqual(val_after("--effort", cmd), "low")
        self.assertEqual(val_after("--max-budget-usd", cmd), "3")
        self.assertEqual(val_after("--permission-mode", cmd), "dontAsk")
        self.assertIn("--restricted", cmd)
        self.assertIn("--strict-mcp-config", cmd)
        denied = val_after("--disallowedTools", cmd)
        self.assertIn("Agent", denied)
        self.assertIn("/**/.env", denied)
        self.assertIn("~/.ssh", denied)
        self.assertNotIn("--allowedTools", cmd)
        self.assertEqual(val_after("--allowedTools", cmd_read), "Read Grep Glob")

    # --- script 実行 ---
    SCRIPT_FLOW = """name: two-steps
inputs:
  message: {type: string, required: true}
steps:
  - id: first
    type: script
    run: ["python3", "-c", "import json,sys; print(json.dumps({'echo': sys.argv[1]}))", "${inputs.message}"]
  - id: second
    type: script
    run: ["python3", "-c", "import json,sys; print(json.dumps({'ok': True, 'heard': sys.argv[1]}))", "${steps.first.output.echo}"]
"""

    def test_script_flow_end_to_end(self):
        self.write_flow("two-steps", self.SCRIPT_FLOW)
        p = self.run_cli("run", "two-steps", "--input", "message=hello")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = self.last_json(p)
        self.assertEqual(out["status"], "completed")
        ledger = os.path.join(self.layer_docs, "flow_runs.md")
        self.assertTrue(os.path.exists(ledger))
        self.assertIn("two-steps", read_text(ledger))
        state = self.state_of(out["run_id"])
        self.assertEqual(state["steps"]["second"]["output"]["heard"], "hello")

    def test_script_failure_stops(self):
        self.write_flow("failflow", """name: failflow
steps:
  - id: boom
    type: script
    run: ["python3", "-c", "import sys; sys.exit(3)"]
  - id: never
    type: script
    run: ["python3", "-c", "print('must not run')"]
""")
        p = self.run_cli("run", "failflow")
        self.assertEqual(p.returncode, 4)
        out = self.last_json(p)
        state = self.state_of(out["run_id"])
        self.assertEqual(state["status"], "stopped")
        self.assertNotIn("never", state["steps"])

    def test_when_skip(self):
        self.write_flow("skipflow", """name: skipflow
steps:
  - id: a
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({'ok': True}))"]
  - id: gated
    type: gate
    when: "${steps.a.output.ok} == false"
    prompt: "表示されない"
""")
        p = self.run_cli("run", "skipflow")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = self.last_json(p)
        state = self.state_of(out["run_id"])
        self.assertEqual(state["steps"]["gated"]["status"], "skipped")

    # --- llm ---
    LLM_FLOW = """name: ask
steps:
  - id: l
    type: llm
    prompt: "答えてください"
    output_schema:
      type: object
      required: [answer]
      properties:
        answer: {type: string}
"""

    def test_llm_ok_and_cost_ledger(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_RESULT": '{"answer": "はい"}', "FAKE_LLM_COST": "0.02"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = self.last_json(p)
        self.assertAlmostEqual(out["llm_cost_usd"], 0.02)
        runs = read_text(os.path.join(self.layer_docs, "claude_p_runs.md"))
        self.assertIn("flow-llm", runs)
        state = self.state_of(out["run_id"])
        self.assertIn("modelUsage", state["steps"]["l"])
        self.assertIn("usage", state["steps"]["l"])

    def test_llm_schema_failure_stops(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_RESULT": '{"wrong": 1}'})
        self.assertEqual(p.returncode, 4)
        out = self.last_json(p)
        state = self.state_of(out["run_id"])
        self.assertEqual(state["status"], "stopped")
        self.assertIn("スキーマ", state["stopped_reason"])

    # --- gate と再開 ---
    GATE_FLOW = """name: gated-flow
steps:
  - id: before
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({'n': 1}))"]
  - id: check
    type: gate
    prompt: "進めてよいですか"
  - id: after
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({'done': True}))"]
"""

    def test_gate_wait_and_resume_approve(self):
        self.write_flow("gated-flow", self.GATE_FLOW)
        p = self.run_cli("run", "gated-flow")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        run_id = self.last_json(p)["run_id"]
        p2 = self.run_cli("run", "gated-flow", "--resume", run_id, "--gate-answer", "承認")
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        state = self.state_of(run_id)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["steps"]["after"]["status"], "done")

    def test_gate_resume_reject_stops(self):
        self.write_flow("gated-flow", self.GATE_FLOW)
        p = self.run_cli("run", "gated-flow")
        run_id = self.last_json(p)["run_id"]
        p2 = self.run_cli("run", "gated-flow", "--resume", run_id, "--gate-answer", "却下")
        self.assertEqual(p2.returncode, 4)
        state = self.state_of(run_id)
        self.assertEqual(state["status"], "stopped")
        self.assertNotIn("after", state["steps"])

    # --- 予算 ---
    def test_budget_blocks_new_run(self):
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        other_docs = os.path.join(self.root, "Flow", "209901", "2099-01-01", "some-layer", "Documents")
        os.makedirs(other_docs)
        with open(os.path.join(other_docs, "claude_p_runs.md"), "w", encoding="utf-8") as f:
            f.write(f"| {today} 09:00 | 20990101T090000-xxxxxxxx | read | Documents/x.md | done | $15.00 |\n")
        self.write_flow("two-steps", self.SCRIPT_FLOW)
        p = self.run_cli("run", "two-steps", "--input", "message=hi")
        self.assertEqual(p.returncode, 4)
        self.assertIn("予算", p.stdout)

    # --- 再開で done を再実行しない ---
    def test_resume_skips_done_steps(self):
        counter = os.path.join(self.tmp, "counter.txt")
        flow = f"""name: resumable
steps:
  - id: count
    type: script
    run: ["python3", "-c", "import json; p='{counter}'; n=int(open(p).read()) if __import__('os').path.exists(p) else 0; open(p,'w').write(str(n+1)); print(json.dumps({{'n': n+1}}))"]
  - id: mayfail
    type: script
    run: ["python3", "-c", "import os,sys; sys.exit(0 if os.path.exists('{counter}.go') else 1)"]
"""
        self.write_flow("resumable", flow)
        p = self.run_cli("run", "resumable")
        self.assertEqual(p.returncode, 4)
        run_id = self.last_json(p)["run_id"]
        with open(counter + ".go", "w", encoding="utf-8") as f:
            f.write("go")
        p2 = self.run_cli("run", "resumable", "--resume", run_id)
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        self.assertEqual(read_text(counter), "1")

    # --- call ---
    def test_call_flow(self):
        self.write_flow("child", """name: child
inputs:
  word: {type: string, required: true}
steps:
  - id: say
    type: script
    run: ["python3", "-c", "import json,sys; print(json.dumps({'said': sys.argv[1]}))", "${inputs.word}"]
""")
        self.write_flow("parent", """name: parent
steps:
  - id: c
    type: call
    flow: child
    with: {word: "こんにちは"}
""")
        p = self.run_cli("run", "parent")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


    # ---------- 台帳・予算・再開・call ----------

    def write_runs(self, layer, text):
        docs = os.path.join(self.root, "Flow", "209901", "2099-01-01", layer, "Documents")
        os.makedirs(docs, exist_ok=True)
        with open(os.path.join(docs, "claude_p_runs.md"), "w", encoding="utf-8") as f:
            f.write(text)

    def today(self):
        return datetime.datetime.now().strftime("%Y-%m-%d")

    def test_llm_launch_via_cli_uses_fixed_form_and_root_cwd(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        argv_log = os.path.join(self.tmp, "argv.jsonl")
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_ARGV": argv_log})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        call = json.loads(read_text(argv_log).splitlines()[0])
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "3")
        self.assertIn("--restricted", argv)
        self.assertIn("--strict-mcp-config", argv)
        self.assertNotIn("--allowedTools", argv)
        self.assertEqual(os.path.realpath(call["cwd"]), os.path.realpath(self.root))

    def test_llm_calls_recorded_and_one_ledger_row_per_launch(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_COST": "0.05"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        state = self.state_of(self.last_json(p)["run_id"])
        call = state["llm_calls"][0]
        self.assertEqual(call["actual_model"], "claude-test")
        self.assertEqual(call["session_id"], "fake-session")
        rows = [l for l in read_text(os.path.join(self.layer_docs, "claude_p_runs.md")).splitlines() if "flow-llm" in l]
        self.assertEqual(len(rows), 1)
        self.assertIn("session fake-session", rows[0])
        self.assertIn("$0.0500", rows[0])

    def test_llm_cost_logged_even_when_gate_waits(self):
        """llm → gate のフローが gate 待ちで止まっても、使った額は claude_p_runs.md に入る。"""
        self.setUp_fake_cmd()
        self.write_flow("ask-gate", self.LLM_FLOW.replace("name: ask", "name: ask-gate") + "  - id: g\n    type: gate\n    prompt: '進めますか'\n")
        p = self.run_cli("run", "ask-gate", extra_env={"FAKE_LLM_COST": "0.30"})
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertAlmostEqual(runner_mod.today_claude_cost(self.root), 0.30, places=4)

    def test_llm_refuses_api_key_or_non_subscription(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        p = self.run_cli("run", "ask", extra_env={"ANTHROPIC_API_KEY": "dummy-not-a-key"})
        self.assertEqual(p.returncode, 4)
        self.assertIn("ANTHROPIC_API_KEY", self.state_of(self.last_json(p)["run_id"])["stopped_reason"])
        self.write_flow("ask2", self.LLM_FLOW.replace("name: ask", "name: ask2"))
        p2 = self.run_cli("run", "ask2", extra_env={"FAKE_AUTH_METHOD": "api_key"})
        self.assertEqual(p2.returncode, 4)
        self.assertIn("authMethod", self.state_of(self.last_json(p2)["run_id"])["stopped_reason"])

    def test_today_cost_reads_other_ledger_formats(self):
        """他の Layer の書き方（使用量の列が途中・$ なし）も数え、別の日の行は数えない。"""
        t = self.today()
        self.write_runs("tail", "# claude -p 実行記録\n\n| 起動日時 | Task | session_id | cwd | 型 | usage目安 | 状態・出力 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
                        f"| {t}T08:09:07+09:00 | A1 | s1 | ~/repo | 読取り | 0.25（定価換算目安） | exit=0、{t} の記録 |\n"
                        "| 2020-01-01T08:00:00+09:00 | A0 | s0 | ~ | 読取り | 9.99 | 本文に " + t + " を含む別の日の行 |\n")
        self.write_runs("clp", "> メモ\n\n| 起動時刻 | session_id | cwd | Layer/Task | 型 | モデル（actual） | 使用量（total_cost_usd・目安） | duration | 状態 |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
                        f"| {t} 13:33 | s2 | /x | L/A3 | 読み取り | claude-test | 0.1933 | 44346 ms | 完了 |\n")
        self.write_runs("mine", f"| 日時 | run_id | kind | 手順書 | 結果 | 費用 |\n|---|---|---|---|---|---|\n| {t} 09:00 | r | write | x.md | done | $0.15 |\n"
                        f"| {t} 10:00 | r2 | write | x.md | 途中で落ちた | 不明 |\n")
        self.assertAlmostEqual(runner_mod.today_claude_cost(self.root), 0.25 + 0.1933 + 0.15 + 3.0, places=4)

    def test_budget_blocks_llm_flow_when_headroom_short(self):
        self.write_runs("other", f"| {self.today()} 09:00 | r | read | x.md | done | $12.50 |\n")
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        p = self.run_cli("run", "ask")
        self.assertEqual(p.returncode, 4)
        self.assertIn("予算", p.stdout)
        self.write_flow("two-steps", self.SCRIPT_FLOW)
        p2 = self.run_cli("run", "two-steps", "--input", "message=hi")
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)

    def test_resume_checks_budget(self):
        """停止した llm フローを、枠を超えた日に再開しない。"""
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_RESULT": '{"wrong": 1}'})
        self.assertEqual(p.returncode, 4)
        run_id = self.last_json(p)["run_id"]
        self.write_runs("other", f"| {self.today()} 09:00 | r | read | x.md | done | $14.00 |\n")
        p2 = self.run_cli("run", "ask", "--resume", run_id)
        self.assertEqual(p2.returncode, 4)
        self.assertIn("予算", p2.stdout)

    # --- 予算の上限を設定から読む ---
    def set_budget(self, *lines):
        with open(os.path.join(self.root, ".ai-plc", "config.yaml"), "w", encoding="utf-8") as f:
            f.write("plc_flow:\n  ledger_layer: Flow/209901/2099-01-01/flow-ledger\n" + "".join(f"  {x}\n" for x in lines))

    def budgets_given(self, log):
        calls = [json.loads(x)["argv"] for x in read_text(log).splitlines()]
        return [c[c.index("--max-budget-usd") + 1] for c in calls]

    def test_budget_defaults_and_values_from_the_config(self):
        self.assertEqual(runner_mod.configured_budget(self.root), (3.0, 15.0))
        self.set_budget("budget_per_run_usd: 1.5")
        self.assertEqual(runner_mod.configured_budget(self.root), (1.5, 15.0))
        self.set_budget("budget_per_run_usd: 50", "budget_per_day_usd: 200")
        self.assertEqual(runner_mod.configured_budget(self.root), (50.0, 200.0))
        os.remove(os.path.join(self.root, ".ai-plc", "config.yaml"))
        self.assertEqual(runner_mod.configured_budget(self.root), (3.0, 15.0))

    def test_budget_from_the_config_is_used(self):
        self.setUp_fake_cmd()
        # 定義に書いた値では変わらない
        self.write_flow("ask", self.LLM_FLOW.replace("name: ask", "name: ask\nbudget_per_run_usd: 40\nplc_flow: {budget_per_run_usd: 40}"))
        self.set_budget("budget_per_run_usd: 7.5", "budget_per_day_usd: 20")
        log = os.path.join(self.tmp, "argv3.jsonl")
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_ARGV": log, "FAKE_LLM_COST": "5"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.budgets_given(log), ["7.50"])
        # 5 ドル使った日の 1日の上限: 5 + 7.5 は 12 を超え、12.5 は超えない
        self.set_budget("budget_per_run_usd: 7.5", "budget_per_day_usd: 12")
        p = self.run_cli("run", "ask")
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertIn("予算枠 $12 ", p.stdout)
        self.set_budget("budget_per_run_usd: 7.5", "budget_per_day_usd: 12.5")
        self.assertEqual(self.run_cli("run", "ask").returncode, 0)

    def test_lowered_run_budget_stops_the_run_and_its_child(self):
        self.setUp_fake_cmd()
        self.set_budget("budget_per_run_usd: 1")
        self.write_flow("child-llm", self.LLM_FLOW.replace("name: ask", "name: child-llm"))
        self.write_flow("parent-llm", self.LLM_FLOW.replace("name: ask", "name: parent-llm") + "  - {id: c, type: call, flow: child-llm}\n")
        log = os.path.join(self.tmp, "argv4.jsonl")
        p = self.run_cli("run", "parent-llm", extra_env={"FAKE_LLM_COST": "0.75", "FAKE_LLM_ARGV": log})
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        self.assertEqual(self.budgets_given(log), ["1", "0.25"])
        self.assertIn("上限 $1 ", self.state_of(self.last_json(p)["run_id"])["stopped_reason"])

    def test_unreadable_cost_counts_as_the_larger_run_limit(self):
        self.write_runs("other", f"| 日時 | 結果 | 費用 |\n|---|---|---|\n| {self.today()} 10:00 | 途中で落ちた | 不明 |\n")
        for per_run, want in ((1.0, 3.0), (3.0, 3.0), (10.0, 10.0)):
            self.assertEqual(runner_mod.today_claude_cost(self.root, per_run), want)

    def test_bad_budget_stops_and_does_not_fall_back(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        self.write_flow("two-steps", self.SCRIPT_FLOW)
        log = os.path.join(self.tmp, "argv5.jsonl")
        run, day = "budget_per_run_usd", "budget_per_day_usd"
        for lines, word in (([f"{run}: たくさん"], run), ([f"{run}: '5'"], run), ([f"{run}: true"], run), ([f"{run}:"], run), ([f"{run}: [3]"], run),
                            ([f"{run}: 0"], run), ([f"{run}: -1"], run), ([f"{run}: .nan"], run), ([f"{run}: .inf"], run),
                            ([f"{run}: 50.5", f"{day}: 200"], run), ([f"{day}: 200.5"], day), ([f"{day}: 1000000"], day), ([f"{day}: 0"], day),
                            ([f"{run}: 16"], "より大きく"), ([f"{day}: 2"], "より大きく"), (["budget_per_run: 5"], "知らない項目"),
                            *(([f"{name}: 5"], name) for name in ("Budget_per_run_usd", "BUDGET_PER_DAY_USD", "max_budget_usd", "budget-per-run-usd", "per_run_budget", "dailyBudget"))):
            self.set_budget(*lines)
            for flow in (("ask",), ("two-steps", "--input", "message=hi")):
                with self.subTest(lines=lines, flow=flow[0]):
                    p = self.run_cli("run", *flow, extra_env={"FAKE_LLM_ARGV": log})
                    self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
                    self.assertIn(word, self.last_json(p)["reason"])
        with open(os.path.join(self.root, ".ai-plc", "config.yaml"), "w", encoding="utf-8") as f:
            f.write("plc_flow: [budget_per_run_usd]\n")
        self.assertEqual(self.run_cli("run", "ask", "--layer", "Flow/209901/2099-01-01/flow-ledger").returncode, 2)
        self.assertFalse(os.path.exists(log))
        self.assertFalse(os.path.exists(os.path.join(self.layer_docs, "flow_runs.md")))

    def test_only_budget_like_names_in_the_section_are_refused(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        log = os.path.join(self.tmp, "argv6.jsonl")
        self.set_budget("budget_per_run_usd: 2", "note: memo")
        with open(os.path.join(self.root, ".ai-plc", "config.yaml"), "a", encoding="utf-8") as f:
            f.write("max_budget_usd: 9\nother:\n  Budget_per_run_usd: 9\n")   # plc_flow の外は見ない
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_ARGV": log})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.budgets_given(log), ["2"])
        self.set_budget("max_budget_usd: 9")
        reason = self.last_json(self.run_cli("run", "ask"))["reason"]
        self.assertIn("budget_per_run_usd・budget_per_day_usd", reason)

    def test_resume_refused_while_run_is_live(self):
        """実行中（ロックの持ち主が生きている）の run には --resume できない。"""
        self.write_flow("gated-flow", self.GATE_FLOW)
        p = self.run_cli("run", "gated-flow")
        run_id = self.last_json(p)["run_id"]
        lock = os.path.join(self.layer_docs, "flow_runs", run_id + ".json.lock")
        with open(lock, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        p2 = self.run_cli("run", "gated-flow", "--resume", run_id, "--gate-answer", "承認")
        self.assertEqual(p2.returncode, 5, p2.stdout + p2.stderr)
        os.remove(lock)
        with open(lock, "w", encoding="utf-8") as f:
            f.write("999999")  # 居ないプロセスの古いロックは取り直す
        p3 = self.run_cli("run", "gated-flow", "--resume", run_id, "--gate-answer", "承認")
        self.assertEqual(p3.returncode, 0, p3.stdout + p3.stderr)
        self.assertFalse(os.path.exists(lock))

    def test_call_child_gate_resumes_same_child(self):
        """子フローの gate を親の再開で承認でき、子の done の step は再実行しない。"""
        counter = os.path.join(self.tmp, "child_counter.txt")
        self.write_flow("child-gate", f"""name: child-gate
steps:
  - id: count
    type: script
    run: ["python3", "-c", "import json,os; p='{counter}'; n=int(open(p).read()) if os.path.exists(p) else 0; open(p,'w').write(str(n+1)); print(json.dumps({{'n': n+1}}))"]
  - id: ok
    type: gate
    prompt: "子の確認"
  - id: after
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({{'done': True}}))"]
""")
        self.write_flow("parent-gate", "name: parent-gate\nsteps:\n  - {id: c, type: call, flow: child-gate}\n")
        p = self.run_cli("run", "parent-gate")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        run_id = self.last_json(p)["run_id"]
        p2 = self.run_cli("run", "parent-gate", "--resume", run_id, "--gate-answer", "承認")
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        self.assertEqual(read_text(counter), "1")
        child_id = self.state_of(run_id)["steps"]["c"]["child_run_id"]
        self.assertEqual(self.state_of(child_id)["status"], "completed")

    def test_call_child_rejected_cannot_be_overridden(self):
        self.write_flow("child-gate2", "name: child-gate2\nsteps:\n  - {id: ok, type: gate, prompt: '子の確認'}\n")
        self.write_flow("parent-gate2", "name: parent-gate2\nsteps:\n  - {id: c, type: call, flow: child-gate2}\n")
        p = self.run_cli("run", "parent-gate2")
        run_id = self.last_json(p)["run_id"]
        p2 = self.run_cli("run", "parent-gate2", "--resume", run_id, "--gate-answer", "却下")
        self.assertEqual(p2.returncode, 4)
        p3 = self.run_cli("run", "parent-gate2", "--resume", run_id, "--gate-answer", "承認")
        self.assertEqual(p3.returncode, 2, p3.stdout)
        self.assertIn("却下", p3.stdout)

    def test_child_shares_parent_run_budget(self):
        """親が $2.9 使った後、子は残りの $0.1 しか使えない。"""
        self.setUp_fake_cmd()
        self.write_flow("child-llm", self.LLM_FLOW.replace("name: ask", "name: child-llm"))
        self.write_flow("parent-llm", self.LLM_FLOW.replace("name: ask", "name: parent-llm") + "  - {id: c, type: call, flow: child-llm}\n")
        argv_log = os.path.join(self.tmp, "argv2.jsonl")
        p = self.run_cli("run", "parent-llm", extra_env={"FAKE_LLM_COST": "2.9", "FAKE_LLM_ARGV": argv_log})
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        calls = [json.loads(l)["argv"] for l in read_text(argv_log).splitlines()]
        self.assertEqual(calls[1][calls[1].index("--max-budget-usd") + 1], "0.10")
        self.assertIn("上限", self.state_of(self.last_json(p)["run_id"])["stopped_reason"])

    def test_validate_script_guardrails(self):
        """llm の出力を script の run に渡せない・run の先頭に参照を書けない・cwd はリポジトリの中だけ。"""
        self.write_flow("llm2script", self.LLM_FLOW.replace("name: ask", "name: llm2script")
                        + "  - id: s\n    type: script\n    run: ['bash', '-c', '${steps.l.output.answer}']\n")
        p = self.run_cli("validate", "llm2script")
        self.assertEqual(p.returncode, 2)
        self.assertIn("llm の出力", p.stdout)
        self.write_flow("headref", "name: headref\ninputs:\n  c: {type: string}\nsteps:\n  - {id: s, type: script, run: ['${inputs.c}']}\n")
        p2 = self.run_cli("validate", "headref")
        self.assertEqual(p2.returncode, 2)
        self.write_flow("evilcwd", "name: evilcwd\nsteps:\n  - {id: s, type: script, run: ['true'], cwd: '../repo-evil'}\n")
        p3 = self.run_cli("validate", "evilcwd")
        self.assertEqual(p3.returncode, 2)
        self.assertIn("cwd", p3.stdout)

    def test_gate_custom_options_need_reject(self):
        self.write_flow("custom", "name: custom\nsteps:\n  - {id: g, type: gate, prompt: 'どうする', options: [進める, やめる]}\n")
        p = self.run_cli("validate", "custom")
        self.assertEqual(p.returncode, 2)
        self.assertIn("reject", p.stdout)
        self.write_flow("custom2", "name: custom2\nsteps:\n  - {id: g, type: gate, prompt: 'どうする', options: [進める, やめる], reject: [やめる]}\n  - {id: after, type: script, run: ['true']}\n")
        p2 = self.run_cli("run", "custom2")
        run_id = self.last_json(p2)["run_id"]
        p3 = self.run_cli("run", "custom2", "--resume", run_id, "--gate-answer", "やめる")
        self.assertEqual(p3.returncode, 4)
        self.assertNotIn("after", self.state_of(run_id)["steps"])

    def test_secret_inputs_not_written(self):
        flow = "name: sec\ninputs:\n  token: {type: string, required: true, secret: true}\nsteps:\n  - id: g\n    type: gate\n    prompt: '確認'\n  - id: s\n    type: script\n    run: ['python3', '-c', 'import json,sys; print(json.dumps({\"n\": len(sys.argv[1])}))', '${inputs.token}']\n"
        self.write_flow("sec", flow)
        p = self.run_cli("run", "sec", "--input", "token=SUPERSECRET123")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        run_id = self.last_json(p)["run_id"]
        self.assertNotIn("SUPERSECRET123", read_text(os.path.join(self.layer_docs, "flow_runs.md")))
        self.assertNotIn("SUPERSECRET123", read_text(os.path.join(self.layer_docs, "flow_runs", run_id + ".json")))
        p2 = self.run_cli("run", "sec", "--resume", run_id, "--gate-answer", "承認")
        self.assertEqual(p2.returncode, 2)
        self.assertIn("渡し直して", p2.stdout)
        p3 = self.run_cli("run", "sec", "--resume", run_id, "--gate-answer", "承認", "--input", "token=SUPERSECRET123")
        self.assertEqual(p3.returncode, 0, p3.stdout + p3.stderr)
        self.assertEqual(self.state_of(run_id)["steps"]["s"]["output"]["n"], 14)
        self.assertNotIn("SUPERSECRET123", read_text(os.path.join(self.layer_docs, "flow_runs", run_id + ".json")))

    def test_ledger_row_not_broken_by_pipe_or_newline(self):
        self.write_flow("pipefail", "name: pipefail\nsteps:\n  - {id: s, type: script, run: ['python3', '-c', 'import sys; sys.stderr.write(\"a|b\\nc\"); sys.exit(1)']}\n")
        p = self.run_cli("run", "pipefail")
        self.assertEqual(p.returncode, 4)
        rows = [l for l in read_text(os.path.join(self.layer_docs, "flow_runs.md")).splitlines() if "pipefail" in l]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].count("|"), 7)

    def test_call_child_inputs_checked(self):
        self.write_flow("child-in", "name: child-in\ninputs:\n  word: {type: string, required: true}\nsteps:\n  - {id: s, type: script, run: ['true']}\n")
        self.write_flow("parent-in", "name: parent-in\nsteps:\n  - {id: c, type: call, flow: child-in, with: {nope: 'x'}}\n")
        p = self.run_cli("run", "parent-in")
        self.assertEqual(p.returncode, 2, p.stdout)

    def test_validate_retries_max_one(self):
        self.write_flow("retry2", self.LLM_FLOW.replace("name: ask", "name: retry2").replace("    prompt:", "    retries: 2\n    prompt:"))
        p = self.run_cli("validate", "retry2")
        self.assertEqual(p.returncode, 2)

    # ---------- 起動の引数・入れ子の call・秘密の inputs ----------

    def test_denied_tools_exact(self):
        """拒否の一覧の文字列（絶対パスは斜線2本）。"""
        self.assertEqual(
            runner_mod.llm_denied_tools("/work/repo"),
            "Read(~/.ssh/**) Read(~/.aws/**) Read(~/.gnupg/**) Read(~/.claude/**) "
            "Read(//work/repo/**/.env) Read(//work/repo/**/.env.*) "
            "Read(//work/repo/.claude/settings*.json) Agent")

    def test_prompt_after_double_dash(self):
        """命令文は -- の後ろの最後の引数。"""
        cmd = runner_mod.build_llm_command("/r", "--allowedTools=Write hello")
        self.assertEqual(cmd[-2:], ["--", "--allowedTools=Write hello"])
        self.assertEqual(cmd.count("--allowedTools=Write hello"), 1)

    def test_nested_call_gate_two_levels(self):
        """top → mid → leaf（gate）でも、最上段の再開で gate に答えられる。"""
        self.write_flow("leaf", "name: leaf\nsteps:\n  - {id: g, type: gate, prompt: '葉の確認'}\n  - {id: s, type: script, run: ['true']}\n")
        self.write_flow("mid", "name: mid\nsteps:\n  - {id: c2, type: call, flow: leaf}\n")
        self.write_flow("top", "name: top\nsteps:\n  - {id: c1, type: call, flow: mid}\n")
        p = self.run_cli("run", "top")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        run_id = self.last_json(p)["run_id"]
        p2 = self.run_cli("run", "top", "--resume", run_id, "--gate-answer", "承認")
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        # 却下も2段の先まで届く
        p3 = self.run_cli("run", "top")
        run_id3 = self.last_json(p3)["run_id"]
        p4 = self.run_cli("run", "top", "--resume", run_id3, "--gate-answer", "却下")
        self.assertEqual(p4.returncode, 4, p4.stdout + p4.stderr)
        self.assertTrue(self.state_of(run_id3).get("gate_rejected"))

    def test_llm_output_cannot_be_passed_to_call(self):
        """llm の出力を call の with で子へ渡せない（子の script のコマンドに届く抜け道）。"""
        self.write_flow("runner-child", "name: runner-child\ninputs:\n  arg: {type: string, required: true}\nsteps:\n  - {id: s, type: script, run: ['sh', '-c', '${inputs.arg}']}\n")
        self.write_flow("bypass", self.LLM_FLOW.replace("name: ask", "name: bypass")
                        + "  - {id: c, type: call, flow: runner-child, with: {arg: '${steps.l.output.answer}'}}\n")
        p = self.run_cli("validate", "bypass")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("call の with", p.stdout)

    def test_secret_passed_to_child_must_be_secret(self):
        """秘密の inputs を子へ渡すなら、子の inputs も secret。"""
        self.write_flow("secchild", "name: secchild\ninputs:\n  t: {type: string, required: true}\nsteps:\n  - {id: s, type: script, run: ['true']}\n")
        self.write_flow("secparent", "name: secparent\ninputs:\n  token: {type: string, required: true, secret: true}\nsteps:\n  - {id: c, type: call, flow: secchild, with: {t: '${inputs.token}'}}\n")
        p = self.run_cli("validate", "secparent")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("secret", p.stdout)
        self.write_flow("secchild", "name: secchild\ninputs:\n  t: {type: string, required: true, secret: true}\nsteps:\n  - {id: s, type: script, run: ['true']}\n")
        p2 = self.run_cli("run", "secparent", "--input", "token=SUPERSECRET123")
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        for name in os.listdir(os.path.join(self.layer_docs, "flow_runs")):
            self.assertNotIn("SUPERSECRET123", read_text(os.path.join(self.layer_docs, "flow_runs", name)))
        self.assertNotIn("SUPERSECRET123", read_text(os.path.join(self.layer_docs, "flow_runs.md")))

    def test_ledger_must_be_under_flow(self):
        """台帳は Flow/ の下の Layer だけ（合算から抜けないように）。"""
        self.write_flow("two-steps", self.SCRIPT_FLOW)
        p = self.run_cli("run", "two-steps", "--input", "message=hi", "--layer", "../outside")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("Flow/", p.stdout)
        self.write_flow("outl", "name: outl\nledger: {layer: /tmp}\nsteps:\n  - {id: s, type: script, run: ['true']}\n")
        p2 = self.run_cli("run", "outl")
        self.assertEqual(p2.returncode, 2, p2.stdout)

    def test_yaml_error_is_flow_error(self):
        with open(os.path.join(self.root, ".claude", "flows", "broken.flow.yaml"), "w", encoding="utf-8") as f:
            f.write("name: broken\nsteps: [\n")
        p = self.run_cli("validate", "broken")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("YAML", p.stdout)

    def test_failed_step_marked_failed(self):
        self.write_flow("failflow2", "name: failflow2\nsteps:\n  - {id: boom, type: script, run: ['python3', '-c', 'import sys; sys.exit(3)']}\n")
        p = self.run_cli("run", "failflow2")
        self.assertEqual(p.returncode, 4)
        st = self.state_of(self.last_json(p)["run_id"])["steps"]["boom"]
        self.assertEqual(st["status"], "failed")
        self.assertIn("終了コード 3", st["error"])

    def test_resume_stops_if_state_changed_after_read(self):
        """読み込んだ後に別の再開で状態が進んでいたら、古い状態で続けない。"""
        self.write_flow("gated-flow", self.GATE_FLOW)
        p = self.run_cli("run", "gated-flow")
        run_id = self.last_json(p)["run_id"]
        path = os.path.join(self.layer_docs, "flow_runs", run_id + ".json")
        state = read_json(path)
        defn = runner_mod.load_flow(self.root, "gated-flow")
        r = runner_mod.Runner(self.root, defn, state["inputs"], None, True, state=state)
        changed = dict(state)
        changed["updated_at"] = "2099-01-01 00:00:00"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(changed, f)
        with self.assertRaises(runner_mod.FlowError) as cm:
            r.run(gate_answer="承認")
        self.assertEqual(cm.exception.code, 5)

    # ---------- 台帳の付け先・当日の合算・フロー名 ----------

    def test_call_uses_parent_ledger_without_default_layer(self):
        """既定の Layer のフォルダが無くても、親の --layer の台帳で call が動き、既定の場所に何も作らない。"""
        shutil.rmtree(os.path.join(self.root, "Flow", "209901", "2099-01-01", "flow-ledger"))
        other = os.path.join(self.root, "Flow", "209901", "2099-01-01", "other-layer")
        os.makedirs(os.path.join(other, "Documents"))
        self.write_flow("kid", "name: kid\nledger: {layer: /tmp}\nsteps:\n  - {id: s, type: script, run: ['true']}\n")
        self.write_flow("dad", "name: dad\nsteps:\n  - {id: c, type: call, flow: kid}\n")
        p = self.run_cli("run", "dad", "--layer", "Flow/209901/2099-01-01/other-layer")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(len(os.listdir(os.path.join(other, "Documents", "flow_runs"))), 2)
        self.assertFalse(os.path.exists(os.path.join(self.root, "Flow", "209901", "2099-01-01", "flow-ledger")))

    def test_secret_input_cannot_go_into_llm_prompt(self):
        """秘密の inputs は llm の prompt に入れられない。"""
        self.write_flow("secllm", "name: secllm\ninputs:\n  tok: {type: string, required: true, secret: true}\n"
                        "steps:\n  - {id: l, type: llm, prompt: '${inputs.tok} を返して', output_schema: {type: object}}\n")
        p = self.run_cli("validate", "secllm")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("秘密", p.stdout)

    def test_today_cost_date_not_in_first_column(self):
        """日付が1列目に無い行・run_id 形の日付・/ 区切りも当日として数える。"""
        t = self.today()
        compact = t.replace("-", "")
        slash = t.replace("-", "/")
        self.write_runs("a", "| run_id | 種別 | 費用 |\n|---|---|---|\n"
                        f"| {compact}T101010-abcd | read | $0.40 |\n| 20200101T000000-x | read | $9.00 |\n")
        self.write_runs("b", f"| 種別 | 日時 | cost |\n|---|---|---|\n| read | {slash} 10:00 | 0.60 |\n")
        self.assertAlmostEqual(runner_mod.today_claude_cost(self.root), 1.0, places=4)

    def test_runner_row_starts_own_table_in_other_format_file(self):
        """別の形の claude_p_runs.md に足すときは自分の見出しで新しい表を始め、費用を正しく数える。"""
        self.write_runs("flow-ledger", "| 日時 | Task | session | 型 | usage | 状態 |\n|---|---|---|---|---|---|\n")
        self.setUp_fake_cmd()
        self.write_flow("ask", self.LLM_FLOW)
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_COST": "0.70"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        text = read_text(os.path.join(self.layer_docs, "claude_p_runs.md"))
        self.assertIn("| 日時 | run_id | kind | 手順書 | 結果 | 費用 |", text)
        self.assertAlmostEqual(runner_mod.today_claude_cost(self.root), 0.70, places=4)

    def test_flow_name_must_be_plain_name(self):
        """フローは .claude/flows の名前だけ。パス・.yaml の指定は受けない。"""
        docs_yaml = os.path.join(self.layer_docs, "x.yaml")
        with open(docs_yaml, "w", encoding="utf-8") as f:
            f.write("name: x\nsteps:\n  - {id: s, type: script, run: ['true']}\n")
        for name in (docs_yaml, "Flow/209901/2099-01-01/flow-ledger/Documents/x.yaml", "../x"):
            p = self.run_cli("run", name)
            self.assertEqual(p.returncode, 2, name + p.stdout)
        self.write_flow("viacall", f"name: viacall\nsteps:\n  - {{id: c, type: call, flow: '{docs_yaml}'}}\n")
        p = self.run_cli("validate", "viacall")
        self.assertEqual(p.returncode, 2, p.stdout)

    def test_ledger_layer_must_be_given_or_configured(self):
        """--layer・定義の ledger.layer・設定のどれも無ければ、案内を出して止まる。無いフォルダも作らない。"""
        self.write_flow("two-steps", self.SCRIPT_FLOW)
        p = self.run_cli("run", "two-steps", "--input", "message=hi", "--layer", "Flow/209901/2099-01-01/typo")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("フォルダがありません", p.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.root, "Flow", "209901", "2099-01-01", "typo")))
        conf = os.path.join(self.root, ".ai-plc", "config.yaml")
        with open(conf, "w", encoding="utf-8") as f:
            f.write("ppm: {}\n")
        p = self.run_cli("run", "two-steps", "--input", "message=hi")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("plc_flow.ledger_layer", p.stdout)
        with open(conf, "w", encoding="utf-8") as f:
            f.write("plc_flow: {ledger_layer: 3}\n")
        p = self.run_cli("run", "two-steps", "--input", "message=hi")
        self.assertEqual(p.returncode, 2, p.stdout)
        self.assertIn("文字列", p.stdout)

    def test_llm_output_reaches_script_by_stdin(self):
        self.setUp_fake_cmd()
        self.write_flow("pipe", self.LLM_FLOW.replace("name: ask", "name: pipe")
                        + "  - id: s\n    type: script\n    run: ['python3', '-c', 'import json,sys; print(json.dumps({\"got\": json.load(sys.stdin)}))']\n"
                          "    stdin: {a: '${steps.l.output.answer}'}\n")
        p = self.run_cli("run", "pipe", extra_env={"FAKE_LLM_RESULT": '{"answer": "はい"}'})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.state_of(self.last_json(p)["run_id"])["steps"]["s"]["output"], {"got": {"a": "はい"}})

    def test_bundled_flows_are_valid(self):
        """同梱の見本（flows/）は、どれも定義の検査を通る。"""
        src = os.path.join(HERE, "..", "flows")
        names = sorted(n for n in os.listdir(src) if n.endswith(".flow.yaml"))
        self.assertTrue(names)
        for n in names:
            shutil.copy(os.path.join(src, n), os.path.join(self.root, ".claude", "flows", n))
            p = self.run_cli("validate", n[:-len(".flow.yaml")])
            self.assertEqual(p.returncode, 0, n + p.stdout + p.stderr)

    def test_list_shows_flows(self):
        """list は .claude/flows の定義を名前で読む。"""
        self.write_flow("two-steps", self.SCRIPT_FLOW)
        p = self.run_cli("list")
        self.assertEqual(p.returncode, 0)
        self.assertIn("two-steps\t", p.stdout)
        self.assertNotIn("読み込みエラー", p.stdout)


if __name__ == "__main__":
    unittest.main()
