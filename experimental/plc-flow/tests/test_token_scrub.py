#!/usr/bin/env python3
"""本物に近い長さのトークンでも、切られた一部が台帳・状態・出力に残らないこと。偽の値だけを使う。"""
import glob
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_runner_auth as base  # noqa: E402

PREFIX = "sk" + "-ant-" + "oat01-"
TOKEN = PREFIX + "A" * 95


class LongTokenScrubTest(base.AuthTest):
    def _run(self, tail=""):
        self.write_flow("auth-flow", base.LLM_FLOW)
        p = self.run_cli("run", "auth-flow", extra_env={
            "FAKE_AUTH_METHOD": "oauth_token", "CLAUDE_CODE_OAUTH_TOKEN": TOKEN,
            "FAKE_LLM_FAIL": "1", "FAKE_LLM_TAIL": tail})
        docs = os.path.join(self.root, "Flow", "209901", "2099-01-01", "flow-ledger", "Documents")
        texts = [p.stdout, p.stderr]
        for path in [os.path.join(docs, "flow_runs.md")] + glob.glob(os.path.join(docs, "flow_runs", "*.json")):
            with open(path, encoding="utf-8") as f:
                texts.append(f.read())
        return "\n".join(texts)

    def assert_no_fragment(self, text):
        for frag in (PREFIX + "AAAA", "A" * 20):
            self.assertNotIn(frag, text)

    def test_long_token_is_not_left_half_in_ledger(self):
        self.assert_no_fragment(self._run())

    def test_long_tail_after_token_does_not_leave_second_half(self):
        self.assert_no_fragment(self._run(tail=" " + "x" * 150))


if __name__ == "__main__":
    unittest.main()
