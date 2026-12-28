#!/usr/bin/env python3
"""complete_task.py と task-complete フローのテスト。合成した仮リポジトリだけで検証し、本物の Flow には触らない。
実行: python3 -m unittest discover -s tools/plc-flow/tests
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.join(HERE, "..", "scripts", "complete_task.py")
RUNNER = os.path.join(HERE, "..", "runner.py")
FLOW_DEF = os.path.join(HERE, "..", "flows", "task-complete.flow.yaml")

BACKLOG = """# backlog.yaml — テスト用（コメントが残ることも確かめる）
# 先頭コメント
tasks:
  - id: T001
    name: "終わっているタスク"
    status: completed
    completed_at: "2099-01-01"
    result: "既存の結果"
  # T002 の前のコメント
  - id: T002
    name: "対象のタスク"
    status: in_progress
    started_at: "2099-01-02"
  - id: T003
    name: "取り消したタスク"
    status: cancelled
summary:
  task_count: 3
"""


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class CompleteTaskHelperTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.backlog = os.path.join(self.tmp, "backlog.yaml")
        with open(self.backlog, "w", encoding="utf-8") as f:
            f.write(BACKLOG)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, *argv):
        return subprocess.run([sys.executable, HELPER] + list(argv), capture_output=True, text=True)

    def test_check(self):
        p = self.call("check", "--backlog", self.backlog, "--task", "T002")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual(out["status"], "in_progress")

    def test_check_missing_task(self):
        p = self.call("check", "--backlog", self.backlog, "--task", "T999")
        self.assertEqual(p.returncode, 4)

    def test_apply_and_verify(self):
        p = self.call("apply", "--backlog", self.backlog, "--task", "T002", "--result", "確認して完了")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertTrue(out["changed"])
        text = read_text(self.backlog)
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        self.assertIn(f'completed_at: "{today}"', text)
        self.assertIn('result: "確認して完了"', text)
        # 他のタスクとコメントがそのまま残っている
        self.assertIn("# 先頭コメント", text)
        self.assertIn("# T002 の前のコメント", text)
        self.assertIn('result: "既存の結果"', text)
        self.assertIn("status: cancelled", text)
        import yaml
        data = yaml.safe_load(text)
        tasks = {t["id"]: t for t in data["tasks"]}
        self.assertEqual(tasks["T002"]["status"], "completed")
        self.assertEqual(tasks["T001"]["status"], "completed")
        self.assertEqual(str(tasks["T001"]["completed_at"]), "2099-01-01")
        v = self.call("verify", "--backlog", self.backlog, "--task", "T002")
        self.assertEqual(v.returncode, 0, v.stderr)

    def write_bytes(self, data):
        with open(self.backlog, "wb") as f:
            f.write(data)

    def test_comments_at_line_end_are_kept(self):
        self.write_bytes(BACKLOG.replace("- id: T002", "- id: T002  # 番号").replace(
            "status: in_progress", 'status: in_progress   # 覚え書き\n    completed_at: null  # 日付\n    result: "前の # メモ"  # 結果').encode())
        p = self.call("apply", "--backlog", self.backlog, "--task", "T002", "--result", "できた")
        self.assertEqual(p.returncode, 0, p.stderr)
        text = read_text(self.backlog)
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        for line in ("status: completed   # 覚え書き", f'completed_at: "{today}"  # 日付', 'result: "できた"  # 結果', "- id: T002  # 番号"):
            self.assertIn("    " * (not line.startswith("-")) + line + "\n", text)

    def test_permissions_and_line_ends_are_kept(self):
        self.write_bytes(BACKLOG.replace("\n", "\r\n").encode())
        for mode in (0o664, 0o600):
            with self.subTest(oct(mode)):
                os.chmod(self.backlog, mode)
                p = self.call("apply", "--backlog", self.backlog, "--task", "T002", "--result", "x")
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(os.stat(self.backlog).st_mode & 0o777, mode)
                with open(self.backlog, "rb") as f:
                    data = f.read()
                self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))
                self.assertIn(b"status: completed\r\n", data)
                self.write_bytes(BACKLOG.replace("\n", "\r\n").encode())

    def test_status_on_the_last_line_without_newline(self):
        self.write_bytes(b"tasks:\n  - id: T002\n    status: pending")
        p = self.call("apply", "--backlog", self.backlog, "--task", "T002", "--result", "x")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_apply_idempotent(self):
        self.call("apply", "--backlog", self.backlog, "--task", "T002")
        before = read_text(self.backlog)
        p = self.call("apply", "--backlog", self.backlog, "--task", "T002")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(json.loads(p.stdout)["changed"])
        self.assertEqual(read_text(self.backlog), before)

    def test_apply_already_completed_no_change(self):
        before = read_text(self.backlog)
        p = self.call("apply", "--backlog", self.backlog, "--task", "T001")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(read_text(self.backlog), before)

    def test_apply_cancelled_refused(self):
        before = read_text(self.backlog)
        p = self.call("apply", "--backlog", self.backlog, "--task", "T003")
        self.assertEqual(p.returncode, 4)
        self.assertEqual(read_text(self.backlog), before)

    def test_verify_fails_before_apply(self):
        p = self.call("verify", "--backlog", self.backlog, "--task", "T002")
        self.assertEqual(p.returncode, 4)


class TaskCompleteFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.root, ".claude", "flows"))
        os.makedirs(os.path.join(self.root, "tools", "plc-flow", "scripts"))
        self.layer_rel = os.path.join("Flow", "209901", "2099-01-01", "test-layer")
        docs = os.path.join(self.root, self.layer_rel, "Documents")
        os.makedirs(docs)
        shutil.copy(FLOW_DEF, os.path.join(self.root, ".claude", "flows", "task-complete.flow.yaml"))
        shutil.copy(HELPER, os.path.join(self.root, "tools", "plc-flow", "scripts", "complete_task.py"))
        self.backlog = os.path.join(self.root, self.layer_rel, "backlog.yaml")
        with open(self.backlog, "w", encoding="utf-8") as f:
            f.write(BACKLOG)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_flow(self, *extra):
        env = dict(os.environ)
        env["PLC_FLOW_NONINTERACTIVE"] = "1"
        return subprocess.run([sys.executable, RUNNER, "--root", self.root, "run", "task-complete",
                               "--layer", self.layer_rel,
                               "--input", f"layer={self.layer_rel}",
                               "--input", "task=T002",
                               "--input", "result=フロー確認して完了"] + list(extra),
                              capture_output=True, text=True, env=env)

    def test_flow_end_to_end(self):
        p = self.run_flow()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = json.loads([l for l in p.stdout.strip().splitlines() if l.strip()][-1])
        self.assertEqual(out["status"], "completed")
        import yaml
        data = yaml.safe_load(read_text(self.backlog))
        tasks = {t["id"]: t for t in data["tasks"]}
        self.assertEqual(tasks["T002"]["status"], "completed")
        self.assertEqual(tasks["T002"]["result"], "フロー確認して完了")
        self.assertEqual(tasks["T003"]["status"], "cancelled")
        ledger = os.path.join(self.root, self.layer_rel, "Documents", "flow_runs.md")
        self.assertIn("task-complete", read_text(ledger))

    def test_flow_validate(self):
        p = subprocess.run([sys.executable, RUNNER, "--root", self.root, "validate", "task-complete"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
