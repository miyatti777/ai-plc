#!/usr/bin/env python3
"""gate の問いの中身・秘密の inputs の伏せ字・費用の数え方・定義の形の検査。合成した仮リポジトリだけで確かめる。
実行: python3 -m unittest discover -s tools/plc-flow/tests
"""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_runner as base  # noqa: E402

runner_mod = base.runner_mod
read_text = base.read_text
SECRET = "ひみつ-SUPERSECRET123"


class Case(unittest.TestCase):
    """test_runner の仮リポジトリを借りる（継承すると元のテストも重ねて動くため、部品だけを使う）。"""
    setUp = base.RunnerTest.setUp
    tearDown = base.RunnerTest.tearDown
    write_flow = base.RunnerTest.write_flow
    run_cli = base.RunnerTest.run_cli
    setUp_fake_cmd = base.RunnerTest.setUp_fake_cmd
    last_json = base.RunnerTest.last_json
    state_of = base.RunnerTest.state_of

    def layer_texts(self):
        out = {}
        for dp, _, names in os.walk(self.layer_docs):
            for n in names:
                out[n] = read_text(os.path.join(dp, n))
        return out

    def assert_secret_nowhere(self, *procs):
        for name, text in self.layer_texts().items():
            self.assertNotIn("SUPERSECRET", text, name)
        for p in procs:
            self.assertNotIn("SUPERSECRET", p.stdout + p.stderr)


class GatePromptTest(Case):
    FLOW = """name: count
inputs:
  title: {type: string, required: true}
steps:
  - id: count
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({'headings': 3, 'names': ['a', 'b']}))"]
  - id: ok
    type: gate
    prompt: "「${inputs.title}」の見出しは ${steps.count.output.headings} 件です"
    options: [公開する, やめる]
    reject: [やめる]
"""
    ASK = "「目次」の見出しは 3 件です"

    def test_waiting_run_tells_the_rendered_question_and_options(self):
        self.write_flow("count", self.FLOW)
        p = self.run_cli("run", "count", "--input", "title=目次")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        out = self.last_json(p)
        self.assertEqual(out["gate"], {"step": "ok", "prompt": self.ASK, "options": ["公開する", "やめる"], "reject": ["やめる"]})
        self.assertEqual(self.state_of(out["run_id"])["steps"]["ok"]["gate_prompt"], self.ASK)

    def test_terminal_shows_the_rendered_question(self):
        self.write_flow("count", self.FLOW)
        defn = runner_mod.load_flow(self.root, "count")
        r = runner_mod.Runner(self.root, defn, {"title": "目次"}, None, False)
        with mock.patch("builtins.input", return_value="1"), mock.patch("builtins.print") as pr:
            code, _ = r.run()
        self.assertEqual(code, 0)
        shown = "\n".join(str(c[0][0]) for c in pr.call_args_list)
        self.assertIn(self.ASK, shown)
        self.assertNotIn("${", shown)

    def test_single_reference_and_control_characters(self):
        """問い全体が1つの参照でも文になり、端末の表示を変える文字は外す。"""
        self.write_flow("one", """name: one
steps:
  - id: s
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({'v': {'a': 'x' + chr(27) + '[2Jy'}}))"]
  - {id: g, type: gate, prompt: "${steps.s.output.v}"}
""")
        out = self.last_json(self.run_cli("run", "one"))
        self.assertEqual(out["gate"]["prompt"], '{"a": "x\\u001b[2Jy"}')
        self.write_flow("two", """name: two
steps:
  - id: s
    type: script
    run: ["python3", "-c", "import json; print(json.dumps({'v': 'x' + chr(27) + '[2Jy' + chr(10) + 'z'}))"]
  - {id: g, type: gate, prompt: "${steps.s.output.v}"}
""")
        self.assertEqual(self.last_json(self.run_cli("run", "two"))["gate"]["prompt"], "x[2Jy\nz")

    def test_child_gate_question_reaches_the_top(self):
        self.write_flow("count", self.FLOW)
        self.write_flow("mid", "name: mid\nsteps:\n  - {id: c, type: call, flow: count, with: {title: 目次}}\n")
        self.write_flow("top", "name: top\nsteps:\n  - {id: c, type: call, flow: mid}\n")
        out = self.last_json(self.run_cli("run", "top"))
        self.assertEqual(out["gate"]["prompt"], self.ASK)
        self.assertEqual(out["gate"]["options"], ["公開する", "やめる"])

    def test_bundled_summary_flow_asks_with_the_summary(self):
        self.setUp_fake_cmd()
        self.write_flow("sample-summary", read_text(os.path.join(base.HERE, "..", "flows", "sample-summary.flow.yaml")))
        p = self.run_cli("run", "sample-summary", "--input", "text=x", extra_env={"FAKE_LLM_RESULT": '{"summary": "目次を整理した"}'})
        self.assertIn("目次を整理した", self.last_json(p)["gate"]["prompt"])

    def test_secret_and_references_in_wrong_places_are_refused(self):
        head = "name: g\ninputs:\n  tok: {type: string, secret: true}\n  who: {type: string}\nsteps:\n"
        for body, word in (("prompt: '${inputs.tok} でよいですか'", "gate の prompt"),
                           ("prompt: x, options: ['${inputs.who}', 却下]", "参照は書けません")):
            self.write_flow("g", head + "  - {id: g, type: gate, " + body + "}\n")
            p = self.run_cli("validate", "g")
            self.assertEqual(p.returncode, 2, p.stdout)
            self.assertIn(word, p.stdout)


class SecretMaskTest(Case):
    def flow(self, name, code, extra="", timeout=30):
        self.write_flow(name, f"name: {name}\ninputs:\n  token: {{type: string, required: true, secret: true}}\nsteps:\n"
                        f"  - id: s\n    type: script\n    timeout_sec: {timeout}\n    run: [python3, -c, {json.dumps(code)}, '${{inputs.token}}']\n" + extra)

    def test_timeout_does_not_leave_the_command(self):
        self.flow("slow", "import time; time.sleep(20)", timeout=1)
        p = self.run_cli("run", "slow", "--input", "token=" + SECRET)
        self.assertEqual(p.returncode, 4)
        self.assertIn("1 秒で時間切れ", self.last_json(p)["status"])
        self.assert_secret_nowhere(p)

    def test_failure_message_and_output_are_masked(self):
        # 切る前に伏せるので、長い文の途中で切れた秘密も残らない
        self.flow("boom", "import sys; sys.stderr.write('x' + sys.argv[1] + 'y' * 285); sys.exit(1)")
        p = self.run_cli("run", "boom", "--input", "token=" + SECRET)
        self.assertEqual(p.returncode, 4)
        self.assert_secret_nowhere(p)
        for name, text in self.layer_texts().items():
            self.assertNotIn("SECRET123", text, name)

    def test_quoted_secret_is_masked_too(self):
        tricky = 'SUPERSECRET"\\q'
        self.flow("quoted", "import json,sys; print('v=' + json.dumps(sys.argv[1]))")
        p = self.run_cli("run", "quoted", "--input", "token=" + tricky)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assert_secret_nowhere(p)

    def test_spaces_and_line_breaks_around_the_secret(self):
        """前後の空白や改行を落とす前に伏せる。script が落として出したとき・改行の形が変わったときも残さない。"""
        spaced = "  " + SECRET + " \n"
        self.flow("tail", "import sys; sys.stderr.write(sys.argv[1]); sys.exit(1)")
        self.flow("strip", "import sys; print(sys.argv[1].strip())")
        self.flow("inner", "import sys; sys.stderr.write(sys.argv[1]); sys.exit(1)")
        for name, value, code in (("tail", spaced, 4), ("strip", spaced, 0), ("inner", "ab\r\n" + SECRET, 4)):
            with self.subTest(name):
                p = self.run_cli("run", name, "--input", "token=" + value)
                self.assertEqual(p.returncode, code, p.stdout + p.stderr)
                self.assert_secret_nowhere(p)

    def test_gate_masks_before_it_drops_control_characters(self):
        self.write_flow("ctl", "name: ctl\ninputs:\n  token: {type: string, required: true, secret: true}\nsteps:\n"
                        "  - {id: s, type: script, run: [python3, -c, 'import json,sys; print(json.dumps({\"v\": sys.argv[1]}))', '${inputs.token}']}\n"
                        "  - {id: g, type: gate, prompt: '${steps.s.output.v}'}\n")
        p = self.run_cli("run", "ctl", "--input", "token=ab\x1b" + SECRET)
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertEqual(self.last_json(p)["gate"]["prompt"], "***")
        self.assert_secret_nowhere(p)

    def test_number_secret_is_masked_as_a_whole_number_too(self):
        code = "import json,sys; n = float(sys.argv[1]); print(json.dumps({'a': int(n), 'b': str(int(n)), 'c': n}))"
        self.write_flow("num", "name: num\ninputs:\n  pin: {type: number, required: true, secret: true}\nsteps:\n"
                        f"  - {{id: s, type: script, run: [python3, -c, {json.dumps(code)}, '${{inputs.pin}}']}}\n")
        p = self.run_cli("run", "num", "--input", "pin=987654")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for name, text in self.layer_texts().items():
            self.assertNotIn("987654", text, name)
        self.assertEqual(self.state_of(self.last_json(p)["run_id"])["steps"]["s"]["output"], {"a": "***", "b": "***", "c": "***"})

    def test_a_mistyped_input_is_not_echoed(self):
        self.flow("typo", "print(1)")
        p = self.run_cli("run", "typo", "--input", "token:" + SECRET)
        self.assertEqual(p.returncode, 2)
        self.assert_secret_nowhere(p)

    AFTER = ("  - {id: g, type: gate, prompt: '確認'}\n"
             "  - id: use\n    type: script\n    run: [python3, -c, 'import json,sys; print(json.dumps({\"n\": len(sys.argv[1])}))', '${steps.s.output.%s}']\n")

    def test_masked_output_is_not_reused_after_resume(self):
        """伏せた出力を、伏せ字のまま次の工程へ渡さない。秘密を含まない項目はそのまま使える。"""
        code = "import json,sys; print(json.dumps({'v': 'a' + sys.argv[1], 'w': 'ok'}))"
        for field, expect in (("v", 2), ("w", 0)):
            name = "keep-" + field
            self.flow(name, code, self.AFTER % field)
            p = self.run_cli("run", name, "--input", "token=" + SECRET)
            self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
            p2 = self.run_cli("run", name, "--resume", self.last_json(p)["run_id"], "--gate-answer", "承認", "--input", "token=" + SECRET)
            self.assertEqual(p2.returncode, expect, p2.stdout + p2.stderr)
            self.assert_secret_nowhere(p, p2)
            if expect:
                self.assertIn("始めから", p2.stdout)

    def test_secret_through_output_does_not_stay_in_the_child(self):
        """script の出力を通して子フローへ渡った秘密も、子の状態と台帳に残さない。"""
        self.write_flow("kid", "name: kid\ninputs:\n  word: {type: string}\nsteps:\n"
                        "  - {id: k, type: script, run: [python3, -c, 'import sys; sys.stderr.write(sys.argv[1]); sys.exit(1)', '${inputs.word}']}\n")
        self.flow("dad", "import json,sys; print(json.dumps({'v': sys.argv[1]}))",
                  "  - {id: c, type: call, flow: kid, with: {word: '${steps.s.output.v}'}}\n")
        p = self.run_cli("run", "dad", "--input", "token=" + SECRET)
        self.assertEqual(p.returncode, 4)
        self.assert_secret_nowhere(p)

    def test_undecodable_output_does_not_leave_bytes(self):
        self.flow("bin", "import sys; sys.stdout.buffer.write(sys.argv[1].encode() + bytes([255]))")
        p = self.run_cli("run", "bin", "--input", "token=" + SECRET)
        self.assertEqual(p.returncode, 4)
        self.assertIn("UTF-8", self.last_json(p)["status"])
        self.assert_secret_nowhere(p)

    def test_repository_path_is_not_in_ledgers(self):
        self.setUp_fake_cmd()
        self.write_flow("ask", base.RunnerTest.LLM_FLOW)
        self.assertEqual(self.run_cli("run", "ask").returncode, 0)
        self.write_flow("trace", "name: trace\nsteps:\n  - {id: s, type: script, run: [python3, -c, 'import os,sys; sys.exit(os.getcwd() + \"/x.py\")']}\n")
        self.assertEqual(self.run_cli("run", "trace").returncode, 4)
        for name, text in self.layer_texts().items():
            self.assertNotIn(self.root, text, name)


class CostTest(Case):
    def test_unknown_cost_counts_as_the_cap(self):
        """費用の分からない失敗は、その回の上限額を使ったと数え、再開で上限を越えて使わない。"""
        self.setUp_fake_cmd()
        self.write_flow("ask", base.RunnerTest.LLM_FLOW)
        with open(self.fake_llm, "w", encoding="utf-8") as f:
            f.write(base.FAKE_LLM.replace("result = os.environ", "sys.exit(7)\nresult = os.environ"))
        log = os.path.join(self.tmp, "argv.jsonl")
        p = self.run_cli("run", "ask", extra_env={"FAKE_LLM_ARGV": log})
        self.assertEqual(p.returncode, 4)
        out = self.last_json(p)
        self.assertAlmostEqual(out["llm_cost_usd"], 3.0)
        self.assertAlmostEqual(runner_mod.today_claude_cost(self.root), 3.0)
        p2 = self.run_cli("run", "ask", "--resume", out["run_id"], extra_env={"FAKE_LLM_ARGV": log})
        self.assertEqual(p2.returncode, 4)
        self.assertIn("上限", p2.stdout)
        self.assertEqual(len(read_text(log).splitlines()), 1)

    def test_timeout_and_interrupt_count_too(self):
        self.write_flow("ask", base.RunnerTest.LLM_FLOW)
        defn = runner_mod.load_flow(self.root, "ask")
        for exc, word in ((runner_mod.subprocess.TimeoutExpired(["claude", "命令文"], 900), "900 秒で時間切れ"), (KeyboardInterrupt(), "中止")):
            r = runner_mod.Runner(self.root, defn, {}, None, True)
            r._auth_checked = True
            with mock.patch.object(runner_mod.subprocess, "run", side_effect=exc):
                code, status = r.run()
            self.assertEqual(code, 4)
            self.assertIn(word, status)
            self.assertNotIn("命令文", status)
            self.assertAlmostEqual(r.state["llm_cost_usd"], 3.0)
        self.assertAlmostEqual(runner_mod.today_claude_cost(self.root), 6.0)


    def test_unreadable_cost_record_stops_flows_with_llm(self):
        """開けない費用の記録を 0 と数えない。llm を使わないフローは回せる。"""
        self.write_flow("ask", base.RunnerTest.LLM_FLOW)
        self.write_flow("plain", "name: plain\nsteps:\n  - {id: a, type: script, run: ['true']}\n")
        docs = os.path.join(self.root, "Flow", "other", "Documents")
        os.makedirs(docs)
        with open(os.path.join(docs, "claude_p_runs.md"), "wb") as f:
            f.write(b"| \xff |\n")
        p = self.run_cli("run", "ask")
        self.assertEqual((p.returncode, p.stderr), (4, ""), p.stdout)
        self.assertIn("費用の記録を読めない", p.stdout)
        self.assertEqual(self.run_cli("run", "plain").returncode, 0)


class DefinitionShapeTest(Case):
    def test_wrong_shapes_are_errors_not_traces(self):
        ok = "  - {id: a, type: script, run: ['true']}\n"
        cases = {
            "steps: [\"a\"]\n": "step は",
            "inputs: [x]\nsteps:\n" + ok: "inputs",
            "inputs: {x: string}\nsteps:\n" + ok: "inputs.x",
            "ledger: Flow/x\nsteps:\n" + ok: "ledger",
            "steps:\n  - {id: 1, type: script, run: ['true']}\n": "id",
            "steps:\n  - {id: [a], type: script, run: ['true']}\n": "id",
            "steps:\n  - {id: a, type: script, run: ['true'], timeout_sec: soon}\n": "timeout_sec",
            "steps:\n  - {id: a, type: call, flow: [b]}\n": "flow",
            "steps:\n  - {id: a, type: call, flow: b, with: [c]}\n": "with",
            "steps:\n  - {id: a, type: gate, options: go}\n": "options",
            "steps:\n  - {id: a, type: gate, options: []}\n": "options",
            "steps:\n  - &s {id: a, type: script, run: ['true'], stdin: *s}\n": "循環",
        }
        self.write_flow("b", "name: b\nsteps:\n" + ok)
        for text, word in cases.items():
            with self.subTest(text):
                self.write_flow("bad", "name: bad\n" + text)
                p = self.run_cli("run", "bad")
                self.assertEqual((p.returncode, p.stderr), (2, ""), p.stdout)
                self.assertIn(word, p.stdout)

    def test_yes_no_options_need_quotes(self):
        self.write_flow("yn", "name: yn\nsteps:\n  - {id: g, type: gate, prompt: x, options: [yes, no], reject: [no]}\n")
        p = self.run_cli("validate", "yn")
        self.assertEqual(p.returncode, 2)
        self.assertIn("引用符", p.stdout)
        self.write_flow("yn", "name: yn\nsteps:\n  - {id: g, type: gate, prompt: x, options: ['yes', 'no'], reject: ['no']}\n")
        run_id = self.last_json(self.run_cli("run", "yn"))["run_id"]
        self.assertEqual(self.run_cli("run", "yn", "--resume", run_id, "--gate-answer", "yes").returncode, 0)

    def test_files_that_cannot_be_read(self):
        with open(os.path.join(self.root, ".claude", "flows", "sjis.flow.yaml"), "wb") as f:
            f.write("name: 名札".encode("shift_jis"))
        p = self.run_cli("validate", "sjis")
        self.assertEqual((p.returncode, p.stderr), (2, ""))
        self.write_flow("g", "name: g\nsteps:\n  - {id: g, type: gate, prompt: x}\n")
        run_id = self.last_json(self.run_cli("run", "g"))["run_id"]
        for text in ("{", "[]"):
            with open(os.path.join(self.layer_docs, "flow_runs", run_id + ".json"), "w", encoding="utf-8") as f:
                f.write(text)
            p = self.run_cli("run", "g", "--resume", run_id)
            self.assertEqual((p.returncode, p.stderr), (2, ""), p.stdout)

    def test_fresh_empty_lock_is_someone_else(self):
        """作られた直後でまだ番号の無いロックは、ほかの実行のものとして扱う。古ければ取り直す。"""
        path = os.path.join(self.tmp, "x.lock")
        open(path, "w").close()
        with self.assertRaises(runner_mod.FlowError) as cm:
            runner_mod.FileLock(path, "x").acquire()
        self.assertEqual(cm.exception.code, 5)
        os.utime(path, (time.time() - 60,) * 2)
        runner_mod.FileLock(path, "x").acquire().release()


if __name__ == "__main__":
    unittest.main()
