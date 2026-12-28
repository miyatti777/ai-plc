#!/usr/bin/env python3
"""local: true のフローの試験。Ollama と sandbox は起動せず、定義の検査・内側の印・Ollama 呼び出しの
受け渡し・外側の流れを偽物で確かめる。実機での動きは、見本の local-sample を macOS で回して確かめる。
実行: python3 -B -m unittest discover -s tools/plc-flow/tests
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..")
sys.path.insert(0, TOOL)
_spec = importlib.util.spec_from_file_location("plc_flow_runner_local", os.path.join(TOOL, "runner.py"))
runner_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner_mod)
local_llm = runner_mod.local_llm

# 説明用に予約された番号（実在の機器のものではない）
INSIDE = ".".join(["198", "51", "100", "5"])
OUTSIDE = ".".join(["203", "0", "113", "34"])

LOCAL_FLOW = """name: loc
local: true
no_trace: true
inputs:
  text: {type: string, required: true}
steps:
  - id: ask
    type: llm
    provider: ollama
    model: qwen3:8b
    prompt: "要約: ${inputs.text}"
    output_schema:
      type: object
      required: [summary]
      properties:
        summary: {type: string}
"""


class LocalValidateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.root, ".claude", "flows"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, text):
        with open(os.path.join(self.root, ".claude", "flows", f"{name}.flow.yaml"), "w", encoding="utf-8") as f:
            f.write(text)

    def errors(self, name):
        try:
            runner_mod.validate_flow(self.root, runner_mod.load_flow(self.root, name))
        except runner_mod.FlowError as e:
            return e.reason
        return ""

    def test_local_flow_with_ollama_is_valid(self):
        self.write("loc", LOCAL_FLOW)
        self.assertEqual(self.errors("loc"), "")

    def test_claude_llm_in_local_flow_is_rejected(self):
        self.write("loc", LOCAL_FLOW.replace("    provider: ollama\n    model: qwen3:8b\n", ""))
        self.assertIn("local: true のフローでは claude の llm は使えません", self.errors("loc"))

    def test_ollama_outside_local_flow_is_rejected(self):
        self.write("loc", LOCAL_FLOW.replace("local: true\n", ""))
        self.assertIn("provider: ollama は local: true のフローでだけ", self.errors("loc"))
        self.assertIn("組で使います", self.errors("loc"))

    def test_local_without_no_trace_is_rejected(self):
        self.write("loc", LOCAL_FLOW.replace("no_trace: true\n", ""))
        self.assertIn("組で使います", self.errors("loc"))

    def test_cloud_or_bad_model_is_rejected(self):
        self.write("loc", LOCAL_FLOW.replace("qwen3:8b", "gpt-oss:120b-cloud"))
        self.assertIn("ローカルのモデル名", self.errors("loc"))
        self.write("loc", LOCAL_FLOW.replace("    model: qwen3:8b\n", ""))
        self.assertIn("ローカルのモデル名", self.errors("loc"))

    def test_tools_and_unknown_options_are_rejected(self):
        self.write("loc", LOCAL_FLOW.replace("    model: qwen3:8b\n", "    model: qwen3:8b\n    tools: read\n"))
        self.assertIn("tools を使えません", self.errors("loc"))
        self.write("loc", LOCAL_FLOW.replace("    model: qwen3:8b\n", "    model: qwen3:8b\n    options: {host: x}\n"))
        self.assertIn("options に書けるのは", self.errors("loc"))

    def test_option_values_must_be_numbers(self):
        self.write("loc", LOCAL_FLOW.replace("    model: qwen3:8b\n", "    model: qwen3:8b\n    options: {num_ctx: \"4096\"}\n"))
        self.assertIn("数で書いてください", self.errors("loc"))

    def test_local_and_non_local_cannot_call_each_other(self):
        self.write("loc", LOCAL_FLOW)
        self.write("outer", "name: outer\nsteps:\n  - id: c\n    type: call\n    flow: loc\n    with: {text: a}\n")
        self.assertIn("call でつなげません", self.errors("outer"))

    def test_local_flow_does_not_count_toward_claude_budget(self):
        self.write("loc", LOCAL_FLOW)
        defn = runner_mod.load_flow(self.root, "loc")
        self.assertFalse(runner_mod.flow_uses_llm(self.root, defn))


class LocalExecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.root, ".claude", "flows"))
        self.ledger = os.path.join(self.tmp, "ledger")
        os.makedirs(self.ledger)
        with open(os.path.join(self.root, ".claude", "flows", "loc.flow.yaml"), "w", encoding="utf-8") as f:
            f.write(LOCAL_FLOW)
        self.defn = runner_mod.load_flow(self.root, "loc")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def runner(self):
        return runner_mod.Runner(self.root, self.defn, {"text": "架空の文"}, None, True, ledger=self.ledger)

    def test_ollama_step_refuses_outside_inner(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(local_llm.INNER_ENV, None)
            code, status = self.runner().run()
        self.assertEqual(code, 4)
        self.assertIn("外へ出られない状態", status)

    def test_ollama_step_passes_schema_and_validates(self):
        calls = []

        def fake_chat(model, prompt, schema, options=None, timeout=900):
            calls.append((model, prompt, schema))
            return json.dumps({"summary": "要約"}), {"model": model, "duration_ms": 5}
        with mock.patch.dict(os.environ, {local_llm.INNER_ENV: "1"}), \
                mock.patch.object(local_llm, "check_model"), mock.patch.object(local_llm, "chat", fake_chat):
            r = self.runner()
            code, status = r.run()
        self.assertEqual((code, status), (0, "completed"))
        self.assertEqual(calls[0][0], "qwen3:8b")
        self.assertIn("架空の文", calls[0][1])
        self.assertEqual(calls[0][2]["required"], ["summary"])
        self.assertEqual(r.state["steps"]["ask"]["output"], {"summary": "要約"})
        self.assertEqual(r.state["llm_cost_usd"], 0.0)
        self.assertFalse(os.path.exists(os.path.join(self.ledger, "claude_p_runs.md")))

    def test_ollama_schema_failure_stops_after_retry(self):
        n = []

        def bad_chat(*a, **k):
            n.append(1)
            return json.dumps({"other": 1}), {}
        with mock.patch.dict(os.environ, {local_llm.INNER_ENV: "1"}), \
                mock.patch.object(local_llm, "check_model"), mock.patch.object(local_llm, "chat", bad_chat):
            code, status = self.runner().run()
        self.assertEqual(code, 4)
        self.assertIn("スキーマ検証に失敗", status)
        self.assertEqual(len(n), 2)

    def test_missing_model_stops(self):
        def no_model(model):
            raise local_llm.LocalError(f"モデル {model} がこの Mac にありません（新しいモデルは入れません）")
        with mock.patch.dict(os.environ, {local_llm.INNER_ENV: "1"}), mock.patch.object(local_llm, "check_model", no_model):
            code, status = self.runner().run()
        self.assertEqual(code, 4)
        self.assertIn("ありません", status)

    def test_inner_mark_outside_sandbox_is_refused(self):
        with mock.patch.dict(os.environ, {local_llm.INNER_ENV: "1"}), \
                mock.patch.object(local_llm, "inside_client_sandbox", return_value=False), \
                mock.patch("builtins.print") as pr:
            code = runner_mod.main(["--root", self.root, "run", "loc", "--input", "text=a"])
        self.assertEqual(code, 2)
        self.assertIn("sandbox）の外", pr.call_args[0][0])


class OuterTest(unittest.TestCase):
    def test_inner_python_without_pyyaml_is_explained(self):
        """内側の runner は python -I で動く。そこから PyYAML を読めなければ、Ollama を起動する前に案内して止まる。"""
        with mock.patch.object(local_llm.subprocess, "run", return_value=mock.Mock(returncode=1)) as run:
            with self.assertRaises(local_llm.LocalError) as cm:
                local_llm.check_inner_python()
        self.assertIn("-I", run.call_args[0][0])
        self.assertIn("PyYAML", cm.exception.reason)

    def test_missing_lsof_is_explained(self):
        with mock.patch.object(local_llm, "LSOF", "/nonexistent/lsof"), self.assertRaises(local_llm.LocalError) as cm:
            local_llm.check_lsof()
        self.assertIn("lsof", cm.exception.reason)

    def test_start_error_is_a_result_not_a_trace(self):
        session = mock.Mock(checks=[], tmp=None)
        session.start.side_effect = OSError(13, "Permission denied")
        session.close.return_value = []
        with mock.patch.object(local_llm, "LocalSession", return_value=session), mock.patch("builtins.print") as pr:
            self.assertEqual(runner_mod.run_local_outer("/r", {"name": "loc"}, ["run", "loc"]), 4)
        self.assertIn("Permission denied", pr.call_args[0][0])

    def test_end_check_failure_turns_result_into_stop(self):
        class FakeSession:
            def __init__(self):
                self.tmp = tempfile.mkdtemp()
                self.checks = ["守りの設定: 2つとも決めた版"]

            def start(self):
                return self

            def close(self):
                shutil.rmtree(self.tmp, ignore_errors=True)
                return ["~/.ollama/history が変わりました"]

        def fake_inner(argv, session):
            self.assertEqual(argv[:2], ["--root", "/r"])
            self.assertNotIn("/old", argv)
            with open(os.environ["PLC_FLOW_RESULT_FILE"], "w") as f:
                json.dump({"run_id": "x", "status": "completed"}, f)
            return 0, ""
        with mock.patch.object(local_llm, "LocalSession", FakeSession), \
                mock.patch.object(local_llm, "run_inner", fake_inner), mock.patch("builtins.print") as pr:
            code = runner_mod.run_local_outer("/r", {"name": "loc"}, ["--root", "/old", "run", "loc"])
        out = json.loads(pr.call_args[0][0])
        self.assertEqual(code, 4)
        self.assertIn("終わりの確認で NG", out["status"])
        self.assertEqual(out["local_checks"], ["守りの設定: 2つとも決めた版"])

    def test_end_check_failure_adds_a_stop_row_to_the_ledger(self):
        ledger = tempfile.mkdtemp()

        class FakeSession:
            def __init__(self):
                self.tmp = tempfile.mkdtemp()
                self.checks = []

            def start(self):
                return self

            def close(self):
                shutil.rmtree(self.tmp, ignore_errors=True)
                return ["127.0.0.1 以外の通信がありました"]

        def fake_inner(argv, session):
            with open(os.environ["PLC_FLOW_RESULT_FILE"], "w") as f:
                json.dump({"run_id": "r1", "status": "completed", "out": "/x/o.md", "ledger": ledger}, f)
            return 0, None
        with mock.patch.object(local_llm, "LocalSession", FakeSession), \
                mock.patch.object(local_llm, "run_inner", fake_inner), mock.patch("builtins.print") as pr:
            code = runner_mod.run_local_outer("/r", {"name": "loc"}, ["run", "loc"])
        out = json.loads(pr.call_args[0][0])
        self.assertEqual(code, 4)
        self.assertIn("out_note", out)
        with open(os.path.join(ledger, "flow_runs.md"), encoding="utf-8") as f:
            self.assertIn("| r1 | loc | （残さない実行） | 停止（終わりの確認で NG） | - |", f.read())
        shutil.rmtree(ledger, ignore_errors=True)

    def test_lsof_check_flags_only_outside_addresses(self):
        sess = local_llm.LocalSession()
        lines = ["ollama 1 u 4u IPv4 0x1 0t0 TCP 127.0.0.1:11434 (LISTEN)",
                 "python 2 u 5u IPv4 0x2 0t0 TCP 127.0.0.1:50000->127.0.0.1:11434 (ESTABLISHED)",
                 "python 2 u 6u IPv4 0x3 0t0 TCP " + INSIDE + ":50001->" + OUTSIDE + ":443 (ESTABLISHED)"]
        with mock.patch.object(sess, "_lsof_lines", return_value=lines):
            sess._check_lsof()
        self.assertEqual(len(sess.violations), 1)
        self.assertIn(OUTSIDE, sess.violations[0])

    def test_profiles_are_pinned_copies(self):
        self.assertEqual(local_llm.sha256(local_llm.PROFILE), local_llm.PROFILE_SHA)
        self.assertEqual(local_llm.sha256(local_llm.CLIENT_PROFILE), local_llm.CLIENT_PROFILE_SHA)


class TokenNotPassedTest(unittest.TestCase):
    """local のフローには claude のトークンを渡さない。結果の JSON にも値を出さない。"""

    def test_clean_env_drops_token(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "tok-fake-123"}):
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", local_llm.clean_env({"X": "1"}))

    def test_emit_scrubs_token(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "tok-fake-123"}):
            os.environ.pop(local_llm.INNER_ENV, None)
            with redirect_stdout(buf):
                runner_mod.emit({"status": "error", "reason": "x tok-fake-123 y"})
        self.assertNotIn("tok-fake-123", buf.getvalue())
        self.assertIn("***", buf.getvalue())

    def test_local_llm_version_is_pinned(self):
        import io
        from contextlib import redirect_stdout
        self.assertEqual(runner_mod.local_llm.__file__, os.path.join(runner_mod.HERE_DIR, "local_llm.py"))
        with mock.patch.object(runner_mod, "LOCAL_LLM_SHA", "0" * 64), redirect_stdout(io.StringIO()) as buf:
            with self.assertRaises(SystemExit):
                runner_mod._load_local_llm()
        self.assertIn("LOCAL_LLM_SHA", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
