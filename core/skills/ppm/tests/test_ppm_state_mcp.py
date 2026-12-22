"""ppm_state_mcp.py（MCP の口）のテスト。

    python3 -m unittest discover -s core/skills/ppm/tests
"""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL))
import ppm_state_mcp as m  # noqa: E402

STATE = {"format": 1, "scope": "work", "in_progress": [{"title": "見本\n2行目"}]}
NEW = {"_meta": {m.VERSION_KEY: m.MODERN, m.CLIENT_KEY: {}}}


def ask(method, params=None, rid=1):
    msg = {"jsonrpc": "2.0", "method": method}
    if rid is not None:
        msg["id"] = rid
    if params is not None:
        msg["params"] = params
    return m.handle(json.dumps(msg))


class PpmStateMcpTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(m, "read_state", return_value=STATE)
        self.read = p.start()
        self.addCleanup(p.stop)

    def test_legacy_flow(self):
        r = ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})["result"]
        self.assertEqual((r["protocolVersion"], r["capabilities"], r["serverInfo"]["name"]), ("2025-06-18", {"tools": {}}, "ppm-state"))
        self.assertEqual(ask("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"], "2025-11-25")
        self.assertIsNone(ask("notifications/initialized", rid=None))
        r = ask("tools/list")["result"]
        self.assertEqual(list(r), ["tools"])
        self.assertEqual([t["name"] for t in r["tools"]], ["ppm_state"])
        r = ask("tools/call", {"name": "ppm_state", "arguments": {}}, "a")
        self.assertEqual((r["id"], json.loads(r["result"]["content"][0]["text"]), r["result"]["isError"]), ("a", STATE, False))
        self.assertEqual(ask("ping")["result"], {})

    def test_modern_flow(self):
        r = ask("server/discover", NEW)["result"]
        self.assertEqual((r["resultType"], r["supportedVersions"][0]), ("complete", "2026-07-28"))
        self.assertEqual(ask("tools/list", NEW)["result"]["resultType"], "complete")
        r = ask("tools/call", {**NEW, "name": "ppm_state"})["result"]
        self.assertEqual((r["resultType"], r["isError"]), ("complete", False))
        e = ask("tools/list", {"_meta": {m.VERSION_KEY: "2030-01-01"}})["error"]
        self.assertEqual((e["code"], e["data"]["requested"]), (-32022, "2030-01-01"))

        self.assertEqual(ask("ping", NEW)["error"]["code"], -32601)
        for method, meta in (("tools/list", {m.VERSION_KEY: m.MODERN}), ("tools/list", {m.VERSION_KEY: m.MODERN, m.CLIENT_KEY: 1}),
                             ("server/discover", {}), ("server/discover", {m.VERSION_KEY: "2025-11-25", m.CLIENT_KEY: {}})):
            with self.subTest(method=method, meta=meta):
                self.assertEqual(ask(method, {"_meta": meta})["error"]["code"], -32602)
        self.assertEqual(ask("server/discover")["error"]["code"], -32602)

    def test_id_is_returned_when_readable(self):
        self.assertEqual(m.handle('{"jsonrpc":"2.0","id":7}')["id"], 7)
        self.assertIsNone(m.handle('{"jsonrpc":"2.0","id":true,"method":"ping"}')["id"])

    def test_no_yaml_is_told(self):
        with mock.patch.object(m.ppm_state, "yaml", None):
            r = ask("tools/call", {"name": "ppm_state"})["result"]
        self.assertEqual((r["isError"], r["content"][0]["text"]), (True, m.NO_YAML))

    def test_errors(self):
        for line, code in (("{", -32700), ("[]", -32600), ("1", -32600), ('{"id":1,"method":"ping"}', -32600),
                           ('{"jsonrpc":"2.0","id":1}', -32600), ('{"jsonrpc":"2.0","id":null,"method":"ping"}', -32600),
                           ('{"jsonrpc":"2.0","id":1,"method":"resources/list"}', -32601),
                           ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"x"}}', -32602),
                           ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[1]}', -32602)):
            with self.subTest(line=line):
                self.assertEqual(m.handle(line)["error"]["code"], code)
        self.read.assert_not_called()
        self.assertIsNone(ask("tools/call", {"name": "ppm_state"}, rid=None))
        self.assertIsNone(m.handle('{"jsonrpc":"2.0","id":5,"result":{}}'))

    def test_full_scope_cannot_be_asked_for(self):
        for arguments in ({"full": True}, {"root": "/"}, ["--full"]):
            r = ask("tools/call", {"name": "ppm_state", "arguments": arguments})["result"]
            self.assertTrue(r["isError"])
        self.read.assert_not_called()

    def test_failure_does_not_show_details(self):
        self.read.side_effect = OSError("/home/name/secret")
        with mock.patch("sys.stderr"):
            r = ask("tools/call", {"name": "ppm_state"})["result"]
        self.assertTrue(r["isError"])
        self.assertNotIn("secret", json.dumps(r))

    def test_default_scope_is_used(self):
        mock.patch.stopall()
        with mock.patch.object(m.ppm_state, "read", return_value=STATE) as read:
            m.read_state()
        self.assertEqual(len(read.call_args.args), 1)
        self.assertEqual(read.call_args.kwargs, {})

    def test_process_speaks_one_line_per_message(self):
        lines = ['{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25"}}',
                 '{"jsonrpc":"2.0","method":"notifications/initialized"}', "", "壊れた行", '{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}', '{"jsonrpc":"2.0","id":2,"method":"tools/list"}']
        p = subprocess.run([sys.executable, str(SKILL / "ppm_state_mcp.py")], input="\n".join(lines) + "\n", capture_output=True,
                           text=True, encoding="utf-8", timeout=30)
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertEqual([json.loads(x)["id"] for x in p.stdout.splitlines()], [1, None, "\ud800", 2])


if __name__ == "__main__":
    unittest.main()
