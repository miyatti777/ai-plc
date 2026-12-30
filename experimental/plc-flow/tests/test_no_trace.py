#!/usr/bin/env python3
"""残さない実行（no_trace: true）の試験。合成した仮リポジトリだけで回し、実行の後に
リポジトリの中に入力・出力の中身が無いこと、台帳が時刻・フロー名・成否だけであることを確かめる。
実行: python3 -B -m unittest discover -s tools/plc-flow/tests
"""
import importlib.util
import json
import os
import shutil
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "..", "runner.py")
_spec = importlib.util.spec_from_file_location("plc_flow_runner_nt", RUNNER)
runner_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner_mod)

MARK = "架空の秘密の一文-ZQX"

FLOW = """name: nt
local: true
no_trace: true
inputs:
  text: {type: string, required: true}
result: {step: build, field: text}
steps:
  - id: first
    type: script
    run: ["python3", "-c", "import json,sys; print(json.dumps({'echo': sys.argv[1]}))", "${inputs.text}"]
  - id: build
    type: script
    run: ["python3", "-c", "import json,sys; print(json.dumps({'text': '# 下書き\\\\n' + sys.argv[1]}))", "${steps.first.output.echo}"]
"""


class NoTraceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.root, ".claude", "flows"))
        os.makedirs(os.path.join(self.root, ".ai-plc"))
        with open(os.path.join(self.root, ".ai-plc", "config.yaml"), "w", encoding="utf-8") as f:
            f.write("plc_flow:\n  ledger_layer: Flow/209901/2099-01-01/flow-ledger\n")
        self.docs = os.path.join(self.root, "Flow", "209901", "2099-01-01", "flow-ledger", "Documents")
        os.makedirs(self.docs)
        # 利用者のホームを見ないように、仮のホームを使う
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, "Library", "Mobile Documents"))
        self.outdir = os.path.join(self.tmp, "outside")
        os.makedirs(self.outdir)
        self.write("nt", FLOW)
        subprocess.run(["git", "init", "-q", self.root], check=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, name, text):
        with open(os.path.join(self.root, ".claude", "flows", f"{name}.flow.yaml"), "w", encoding="utf-8") as f:
            f.write(text)

    def cli(self, *argv):
        """sandbox の内側の runner として回す（Ollama と sandbox は起動しない。外側は test_local で確かめる）。"""
        buf = io.StringIO()
        env = {"HOME": self.home, "PLC_FLOW_NONINTERACTIVE": "1", runner_mod.local_llm.INNER_ENV: "1"}
        with mock.patch.dict(os.environ, env), mock.patch.object(runner_mod.local_llm, "inside_client_sandbox", return_value=True), \
                contextlib.redirect_stdout(buf):
            os.environ.pop("PLC_FLOW_RESULT_FILE", None)
            code = runner_mod.main(["--root", self.root] + list(argv))
        return code, json.loads(buf.getvalue().strip().splitlines()[-1])

    def ledger_text(self):
        with open(os.path.join(self.docs, "flow_runs.md"), encoding="utf-8") as f:
            return f.read()

    def repo_texts(self):
        out = []
        for dp, dn, fn in os.walk(self.root):
            if ".git" in dp.split(os.sep):
                continue
            for n in fn:
                with open(os.path.join(dp, n), encoding="utf-8", errors="replace") as f:
                    out.append((os.path.join(dp, n), f.read()))
        return out

    def test_completed_run_leaves_nothing_but_the_ledger_row(self):
        out = os.path.join(self.outdir, "draft.md")
        code, res = self.cli("run", "nt", "--input", f"text={MARK}", "--out", out)
        self.assertEqual(code, 0, res)
        with open(out, encoding="utf-8") as f:
            self.assertEqual(f.read(), f"# 下書き\n{MARK}")
        self.assertEqual(oct(os.stat(out).st_mode & 0o777), "0o600")
        self.assertFalse(os.path.exists(os.path.join(self.docs, "flow_runs")))
        for path, text in self.repo_texts():
            self.assertNotIn(MARK, text, path)
            self.assertNotIn("draft.md", text, path)
        ledger = self.ledger_text()
        row = ledger.strip().splitlines()[-1]
        self.assertIn("| nt | （残さない実行） | 完了 | - |", row)
        status = subprocess.run(["git", "-C", self.root, "status", "--porcelain"], capture_output=True, text=True).stdout
        self.assertEqual(sorted(x[3:] for x in status.splitlines()), [".ai-plc/", ".claude/", "Flow/"])

    def test_failed_run_writes_only_stop(self):
        self.write("nt", FLOW.replace("sys.argv[1]}))\", \"${inputs.text}\"]",
                                      "sys.argv[1]})); sys.stderr.write(sys.argv[1]); sys.exit(3)\", \"${inputs.text}\"]"))
        code, res = self.cli("run", "nt", "--input", f"text={MARK}", "--out", os.path.join(self.outdir, "x.md"))
        self.assertEqual(code, 4)
        self.assertFalse(os.path.exists(os.path.join(self.outdir, "x.md")))
        for path, text in self.repo_texts():
            self.assertNotIn(MARK, text, path)
        self.assertIn("| 停止 | - |", self.ledger_text())

    def test_resume_is_refused(self):
        code, res = self.cli("run", "nt", "--resume", "20990101-000000-abcdef", "--out", os.path.join(self.outdir, "y.md"))
        self.assertEqual(code, 2)
        self.assertIn("再開できません", res["reason"])

    def test_out_inside_repo_or_existing_is_refused(self):
        code, res = self.cli("run", "nt", "--input", "text=a", "--out", os.path.join(self.docs, "d.md"))
        self.assertEqual(code, 2)
        self.assertIn("リポジトリ（Flow を含む）の中", res["reason"])
        existing = os.path.join(self.outdir, "e.md")
        open(existing, "w").close()
        code, res = self.cli("run", "nt", "--input", "text=a", "--out", existing)
        self.assertIn("上書きしません", res["reason"])
        code, res = self.cli("run", "nt", "--input", "text=a")
        self.assertIn("--out", res["reason"])
        code, res = self.cli("run", "nt", "--input", "text=a", "--out", "rel.md")
        self.assertIn("絶対パス", res["reason"])

    def test_out_through_a_link_into_the_repo_is_refused(self):
        """親フォルダがリンクで、先がリポジトリや同期されるフォルダの中でも断る。"""
        for i, (target, word) in enumerate(((self.docs, "リポジトリ（Flow を含む）の中"),
                                            (os.path.join(self.home, "Library", "Mobile Documents"), "同期"))):
            link = os.path.join(self.outdir, f"link{i}")
            os.symlink(target, link)
            code, res = self.cli("run", "nt", "--input", f"text={MARK}", "--out", os.path.join(link, "d.md"))
            self.assertEqual(code, 2, res)
            self.assertIn(word, res["reason"])
            self.assertFalse(os.path.exists(os.path.join(target, "d.md")))

    def test_gate_waiting_stops_without_state(self):
        self.write("nt", FLOW + "  - id: g\n    type: gate\n    prompt: ok?\n")
        code, res = self.cli("run", "nt", "--input", f"text={MARK}", "--out", os.path.join(self.outdir, "g.md"))
        self.assertEqual(code, 4)
        self.assertTrue(res["status"].startswith("stopped"))
        self.assertFalse(os.path.exists(os.path.join(self.docs, "flow_runs")))

    def test_definition_rules(self):
        self.write("bad", FLOW.replace("local: true\nno_trace: true\n", "").replace("name: nt", "name: bad"))
        with self.assertRaises(runner_mod.FlowError) as cm:
            runner_mod.validate_flow(self.root, runner_mod.load_flow(self.root, "bad"))
        self.assertIn("no_trace: true のフローで使います", cm.exception.reason)
        # 残さないフローと、そうでないフローは、どちらの向きにも call でつなげない
        self.write("child", "name: child\nsteps:\n  - id: s\n    type: script\n    run: [\"true\"]\n")
        self.write("par", "name: par\nlocal: true\nno_trace: true\nsteps:\n  - id: c\n    type: call\n    flow: child\n")
        with self.assertRaises(runner_mod.FlowError) as cm:
            runner_mod.validate_flow(self.root, runner_mod.load_flow(self.root, "par"))
        self.assertIn("call でつなげません", cm.exception.reason)
        self.write("par2", "name: par2\nsteps:\n  - id: c\n    type: call\n    flow: nt\n    with: {text: a}\n")
        with self.assertRaises(runner_mod.FlowError) as cm:
            runner_mod.validate_flow(self.root, runner_mod.load_flow(self.root, "par2"))
        self.assertIn("call でつなげません", cm.exception.reason)

    def test_stop_reason_is_not_in_result_json(self):
        """停止の理由（中身入り）は結果の JSON に出さない。"""
        self.write("nt", FLOW.replace("sys.argv[1]}))\", \"${inputs.text}\"]",
                                      "sys.argv[1]})); sys.stderr.write(sys.argv[1]); sys.exit(3)\", \"${inputs.text}\"]"))
        code, res = self.cli("run", "nt", "--input", f"text={MARK}", "--out", os.path.join(self.outdir, "s.md"))
        self.assertEqual(code, 4)
        self.assertNotIn(MARK, json.dumps(res, ensure_ascii=False))

    def test_out_with_other_letter_case_is_refused(self):
        """macOS は大文字・小文字を区別しないので、表記を変えても断る。"""
        upper = self.docs.replace("/Flow/", "/FLOW/").replace("/repo/", "/REPO/")
        if not os.path.isdir(upper):
            self.skipTest("大文字・小文字を区別するファイルシステム")
        code, res = self.cli("run", "nt", "--input", "text=a", "--out", os.path.join(upper, "c.md"))
        self.assertEqual(code, 2)
        self.assertIn("リポジトリ（Flow を含む）の中", res["reason"])
        lib = os.path.join(self.home, "library", "Mobile Documents")
        if os.path.isdir(lib):
            code, res = self.cli("run", "nt", "--input", "text=a", "--out", os.path.join(lib, "c.md"))
            self.assertIn("同期", res["reason"])

    def test_input_file_keeps_content_off_the_command_line(self):
        src = os.path.join(self.outdir, "in.txt")
        with open(src, "w", encoding="utf-8") as f:
            f.write(MARK + "\n")
        out = os.path.join(self.outdir, "f.md")
        code, res = self.cli("run", "nt", "--input-file", f"text={src}", "--out", out)
        self.assertEqual(code, 0, res)
        with open(out, encoding="utf-8") as f:
            self.assertEqual(f.read(), f"# 下書き\n{MARK}")

    def test_out_in_synced_folder_is_refused(self):
        code, res = self.cli("run", "nt", "--input", "text=a", "--out", os.path.join(self.home, "Library", "Mobile Documents", "x.md"))
        self.assertEqual(code, 2)
        self.assertIn("同期", res["reason"])


if __name__ == "__main__":
    unittest.main()
