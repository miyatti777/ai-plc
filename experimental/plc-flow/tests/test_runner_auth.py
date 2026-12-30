#!/usr/bin/env python3
"""plc-flow runner の認証まわりのテスト。
合成した仮リポジトリと偽 claude だけで検証し、本物の Flow には触らない。
実行: python3 -m unittest discover -s tools/plc-flow/tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "..", "runner.py")

FAKE_LLM = '''import json, os, sys
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "authMethod": os.environ.get("FAKE_AUTH_METHOD", "claude.ai")}))
    sys.exit(0)
if os.environ.get("FAKE_LLM_FAIL"):
    sys.stderr.write("boom token=" + os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "") + os.environ.get("FAKE_LLM_TAIL", "") + "\\n")
    sys.exit(1)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": "{\\"answer\\": \\"ok\\"}", "total_cost_usd": 0.01,
                  "usage": {"input_tokens": 10, "output_tokens": 5},
                  "modelUsage": {"claude-test": {"inputTokens": 10, "outputTokens": 5}},
                  "session_id": "fake-session", "duration_ms": 12, "num_turns": 1}))
'''

LLM_FLOW = """name: auth-flow
description: "認証まわりの確認用"
steps:
  - id: ask
    type: llm
    name: "聞く"
    prompt: "質問"
    output_schema: {type: object}
    retries: 0
"""

SCRIPT_FLOW = """name: env-flow
description: "script の環境の確認用"
steps:
  - id: peek
    type: script
    name: "環境を見る"
    run: ["%s", "-c", "import json, os; print(json.dumps({'has_token': 'CLAUDE_CODE_OAUTH_TOKEN' in os.environ}))"]
"""


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.root, ".claude", "flows"))
        os.makedirs(os.path.join(self.root, "Flow", "209901", "2099-01-01",
                                 "flow-ledger", "Documents"))
        os.makedirs(os.path.join(self.root, ".ai-plc"))
        with open(os.path.join(self.root, ".ai-plc", "config.yaml"), "w", encoding="utf-8") as f:
            f.write("plc_flow:\n  ledger_layer: Flow/209901/2099-01-01/flow-ledger\n")
        fake = os.path.join(self.tmp, "fake_llm.py")
        with open(fake, "w", encoding="utf-8") as f:
            f.write(FAKE_LLM)
        wrapper = os.path.join(self.tmp, "fake_llm_cmd")
        with open(wrapper, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable, fake))
        os.chmod(wrapper, 0o755)
        self.wrapper = wrapper

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_flow(self, name, text):
        with open(os.path.join(self.root, ".claude", "flows", "%s.flow.yaml" % name),
                  "w", encoding="utf-8") as f:
            f.write(text)

    def run_cli(self, *argv, extra_env=None):
        env = dict(os.environ)
        env["PLC_FLOW_LLM_CMD"] = self.wrapper
        env["PLC_FLOW_NONINTERACTIVE"] = "1"
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run([sys.executable, RUNNER, "--root", self.root] + list(argv),
                              capture_output=True, text=True, env=env)

    def test_auth_matrix(self):
        self.write_flow("auth-flow", LLM_FLOW)
        cases = [
            # (token env, authMethod, 期待: 0=完了 / それ以外=停止)
            (None, "claude.ai", 0),          # 従来のキーチェーン経路
            (None, "oauth_token", 4),        # トークンが無いのに oauth_token は受けない
            (None, "none", 4),
            ("dummy-token-value-123456", "oauth_token", 0),   # トークン経路
            ("dummy-token-value-123456", "claude.ai", 0),
            ("dummy-token-value-123456", "none", 4),
        ]
        for token, method, expect in cases:
            env = {"FAKE_AUTH_METHOD": method}
            if token:
                env["CLAUDE_CODE_OAUTH_TOKEN"] = token
            p = self.run_cli("run", "auth-flow", extra_env=env)
            self.assertEqual(p.returncode, expect, (token, method, p.stdout, p.stderr))
            self.assertNotIn("dummy-token-value", p.stdout + p.stderr)

    def test_api_key_rejected_even_with_token(self):
        self.write_flow("auth-flow", LLM_FLOW)
        p = self.run_cli("run", "auth-flow", extra_env={
            "FAKE_AUTH_METHOD": "oauth_token",
            "CLAUDE_CODE_OAUTH_TOKEN": "dummy-token-value-123456",
            "ANTHROPIC_API_KEY": "dummy-not-a-key",
        })
        self.assertEqual(p.returncode, 4)
        self.assertIn("ANTHROPIC_API_KEY", p.stdout + p.stderr)

    def test_llm_failure_does_not_leak_token(self):
        self.write_flow("auth-flow", LLM_FLOW)
        token = "dummy-token-value-123456"
        p = self.run_cli("run", "auth-flow", extra_env={
            "FAKE_AUTH_METHOD": "oauth_token",
            "CLAUDE_CODE_OAUTH_TOKEN": token,
            "FAKE_LLM_FAIL": "1"})
        self.assertEqual(p.returncode, 4, p.stdout + p.stderr)
        docs = os.path.join(self.root, "Flow", "209901", "2099-01-01",
                            "flow-ledger", "Documents")
        with open(os.path.join(docs, "flow_runs.md"), encoding="utf-8") as f:
            ledger = f.read()
        self.assertNotIn(token, ledger)
        self.assertIn("***", ledger)
        state_dir = os.path.join(docs, "flow_runs")
        states = [x for x in os.listdir(state_dir) if x.endswith(".json")]
        self.assertEqual(len(states), 1)
        with open(os.path.join(state_dir, states[0]), encoding="utf-8") as f:
            state_text = f.read()
        self.assertNotIn(token, state_text)
        self.assertNotIn(token, p.stdout + p.stderr)

    def test_script_env_has_no_token(self):
        self.write_flow("env-flow", SCRIPT_FLOW % sys.executable.replace("\\", "\\\\"))
        p = self.run_cli("run", "env-flow", extra_env={
            "CLAUDE_CODE_OAUTH_TOKEN": "dummy-token-value-123456"})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        state_dir = os.path.join(self.root, "Flow", "209901", "2099-01-01",
                                 "flow-ledger", "Documents", "flow_runs")
        states = [x for x in os.listdir(state_dir) if x.endswith(".json")]
        self.assertEqual(len(states), 1)
        with open(os.path.join(state_dir, states[0]), encoding="utf-8") as f:
            state = json.load(f)
        self.assertEqual(state["steps"]["peek"]["output"]["has_token"], False)
        # 台帳・状態にトークンの値が出ていないこと
        self.assertNotIn("dummy-token-value", json.dumps(state))


if __name__ == "__main__":
    unittest.main()
