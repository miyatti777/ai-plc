"""waiting_question.py（答え待ちの質問を待ちの節に入れる・消す）のテスト。全部合成のデータ。

    python3 -m unittest discover -s core/skills/ppm-todo/tests
"""
import contextlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime
from pathlib import Path

sys.dont_write_bytecode = True
SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL))
import todo_summary as ts  # noqa: E402
import waiting_question as wq  # noqa: E402

tw = wq.tw
CFG = tw.ppm_files().default_config()
SCRIPT = str(SKILL / "waiting_question.py")
TODO = """# TODO

## 進行中の仕事

- [ ] 手順書の目次を決める
  <!-- layer: Flow/a scope: L-9001 -->

## 待ち／要確認


## 未再計画（旧案件）

- 議事録の様式をそろえる
"""


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for d, scope, name in (("Flow/a", "L-9001", "手順書"), ("Flow/b", "docs_2026.b", "週報")):
            (self.root / d).mkdir(parents=True)
            (self.root / d / "intent.yaml").write_text(
                f"scope_id: {scope}\nscope_name: slug\ndisplay_name: {name}\nstatus: active\n", encoding="utf-8")
        (self.root / "todo").mkdir()
        self.todo = self.root / "todo/todo.md"
        self.write(TODO)

    def write(self, text):
        self.todo.write_bytes(text.encode("utf-8"))

    def text(self):
        return self.todo.read_bytes().decode("utf-8")

    def rows(self, cfg=CFG):
        return [i["body"] for i in tw.parse_waiting(self.text(), cfg)]

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wq.main([args[0], "--root", str(self.root), *args[1:]])
        return code, out.getvalue(), err.getvalue()

    def config(self, text):
        (self.root / ".ai-plc").mkdir(exist_ok=True)
        (self.root / ".ai-plc/config.yaml").write_text(text, encoding="utf-8")


class AddDoneTest(Base):
    def test_add_then_done_restores_file(self):
        code, out, _ = self.run_cli("add", "--layer", "Flow/a", "この案で進めてよいか")
        self.assertEqual(code, 0)
        self.assertRegex(self.rows()[0], r"^手順書（L-9001）：この案で進めてよいか（\d+/\d+ \d\d:\d\d から答え待ち）$")
        self.assertIn(self.rows()[0], self.run_cli("list")[1])
        self.assertEqual(self.run_cli("done", out.split()[0])[0], 0)
        self.assertEqual(self.text(), TODO)

    def test_layouts_restore(self):
        for text in (TODO, TODO.replace("\n", "\r\n"), "## 待ち／要確認", "## 待ち／要確認\n", "## 待ち／要確認\n## 次\n",
                     "## 待ち／要確認\n\n- 前からある行\n  続き\n\n決めごとの段落\n\n## 次\n- x\n"):
            with self.subTest(text=text[-40:]):
                self.write(text)
                before = self.rows()
                _, out, _ = self.run_cli("add", "--name", "机の買い替え", "どちらにするか")
                self.assertEqual(self.rows()[:-1], before)
                self.assertEqual(len(self.rows()), len(before) + 1)
                self.assertEqual(self.run_cli("done", out.split()[0])[0], 0)
                self.assertEqual(self.text(), text)

    def test_same_question_is_not_added_twice(self):
        body = wq.make_body("手順書", "L-9001", "よいか", datetime(2026, 1, 20, 9, 5))
        self.assertTrue(wq.add(self.todo, self.root, CFG, body)[0])
        self.assertFalse(wq.add(self.todo, self.root, CFG, body)[0])
        self.assertEqual(self.rows(), ["手順書（L-9001）：よいか（1/20 09:05 から答え待ち）"])

    def test_row_is_split_back(self):
        now = datetime(2026, 1, 20, 9, 5)
        for name, scope, text, want in (
                ("ある（仮）の仕事", "L-9001", "A：B のどちらか（急ぎ）", ("ある（仮）の仕事", "A：B のどちらか（急ぎ）")),
                ("記事：仕組みの話", "my-project", "C：D のどちらか", ("記事：仕組みの話", "C：D のどちらか")),
                ("案（甲）：続き", "L-9001", "（乙）：でよいか", ("案（甲）:続き", "（乙）：でよいか")),
                ("机（A4）", None, "買うか", ("机（A4）:買うか", None)),
                ("机：棚", None, "甲（乙）：丙", ("机:棚", "甲（乙）:丙"))):
            with self.subTest(name=name, text=text):
                if want[1] is None:  # 「名前（…）」で終わる案件の無い行は、案件の ID と紛れるので断る
                    with self.assertRaises(tw.ApplyError):
                        wq.make_body(name, scope, text, now)
                    continue
                self.write(TODO)
                wq.add(self.todo, self.root, CFG, wq.make_body(name, scope, text, now))
                q = tw.open_questions(self.text(), CFG)[0]
                self.assertEqual((q["name"], q["scope"], q["question"], q["since"]), (want[0], scope, want[1], "1/20 09:05"))

    def test_done_by_layer(self):
        self.run_cli("add", "--layer", "Flow/a", "一つ目")
        self.run_cli("add", "--layer", "Flow/b", "別の案件")
        self.assertEqual(self.run_cli("done", "--layer", "Flow/a")[0], 0)
        self.assertEqual(self.run_cli("done", "--layer", "Flow/a")[0], 1)
        self.run_cli("add", "--layer", "Flow/b", "二つ目")
        before = self.text()
        code, out, _ = self.run_cli("done", "--layer", "Flow/b")
        self.assertEqual((code, len(out.splitlines()), self.text()), (1, 2, before))

    def test_done_never_removes_handwritten_row(self):
        text = TODO.replace("## 待ち／要確認\n\n", "## 待ち／要確認\n\n- 請求書の返事を待つ（L-9001）：済みか\n")
        self.write(text)
        self.assertEqual(self.run_cli("done", tw.parse_waiting(text, CFG)[0]["key"])[0], 1)
        self.assertEqual(self.run_cli("done", "--layer", "Flow/a")[0], 1)
        self.assertEqual(self.text(), text)

    def test_bad_input_writes_nothing(self):
        for args in (("--layer", "Flow/a", "一行目\n二行目"), ("--layer", "Flow/a", "  "), ("--layer", "Flow/a", "あ" * 101),
                     ("--layer", "Flow/a", "<!-- x"), ("--layer", "Flow/none", "よいか"), ("--name", "", "よいか")):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli("add", *args)[0], 2)
                self.assertEqual(self.text(), TODO)

    def test_done_stops_when_a_note_was_added_below(self):
        _, out, _ = self.run_cli("add", "--layer", "Flow/a", "よいか")
        self.write(self.text().replace("から答え待ち）\n", "から答え待ち）\n  あとで足したメモ\n"))
        before = self.text()
        code, _, err = self.run_cli("done", out.split()[0])
        self.assertEqual((code, self.text()), (2, before))
        self.assertIn("あとで足したメモ", err)

    def test_mode_is_kept(self):
        os.chmod(self.todo, 0o600)
        self.run_cli("add", "--layer", "Flow/a", "よいか")
        self.assertEqual(stat.S_IMODE(os.stat(self.todo).st_mode), 0o600)


class NoListTest(Base):
    def all_commands(self):
        for args in (("add", "--layer", "Flow/a", "よいか"), ("add", "--name", "机", "よいか"), ("done", "abcd1234"),
                     ("done", "--layer", "Flow/a"), ("list",)):
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual((code, err), (0, ""))
                self.assertTrue(out.strip())

    def test_no_list_is_not_an_error(self):
        self.todo.unlink()
        self.all_commands()
        self.assertEqual(os.listdir(self.root / "todo"), [])
        (self.root / "todo").rmdir()
        self.all_commands()
        self.assertFalse((self.root / "todo").exists())

    def test_section_disabled(self):
        self.config("ppm:\n  todo:\n    waiting_section: null\n")
        self.all_commands()
        self.assertEqual(self.text(), TODO)

    def test_list_without_the_section(self):
        self.write("# 見出しの無い一覧\n")
        self.assertEqual(self.run_cli("add", "--layer", "Flow/a", "よいか")[0], 0)
        self.assertEqual(self.text(), "# 見出しの無い一覧\n")

    def test_configured_place_and_name(self):
        self.config("ppm:\n  todo:\n    path: lists/my.md\n    waiting_section: Waiting\n")
        (self.root / "lists").mkdir()
        mine = self.root / "lists/my.md"
        mine.write_text("## Waiting\n\n## Later\n", encoding="utf-8")
        self.assertEqual(self.run_cli("add", "--layer", "Flow/b", "よいか")[0], 0)
        self.assertRegex(mine.read_text(encoding="utf-8"), r"^## Waiting\n\n- 週報（docs_2026\.b）：よいか（.+ から答え待ち）\n## Later\n$")
        self.assertEqual(self.text(), TODO)
        self.assertEqual(self.run_cli("done", "--layer", "Flow/b")[0], 0)
        self.assertEqual(mine.read_text(encoding="utf-8"), "## Waiting\n\n## Later\n")

    def test_broken_config_stops(self):
        self.config("ppm:\n  todo:\n    path: 5\n")
        self.assertEqual(self.run_cli("add", "--layer", "Flow/a", "よいか")[0], 2)


class ConcurrencyTest(Base):
    def cmd(self, *args):
        return [sys.executable, "-B", SCRIPT, args[0], "--root", str(self.root), *args[1:]]

    def test_many_processes_add_and_done(self):
        n = 16
        procs = [subprocess.Popen(self.cmd("add", "--layer", "Flow/a" if i % 2 else "Flow/b", f"質問{i}"),
                                  stdout=subprocess.PIPE, text=True) for i in range(n)]
        keys = [p.communicate()[0].split()[0] for p in procs]
        self.assertEqual([p.returncode for p in procs], [0] * n)
        self.assertEqual(sorted(int(re.search(r"質問(\d+)（", b).group(1)) for b in self.rows()), list(range(n)))
        procs = [subprocess.Popen(self.cmd("done", k), stdout=subprocess.PIPE, text=True) for k in keys]
        for p in procs:
            p.communicate()
        self.assertEqual({p.returncode for p in procs}, {0})
        self.assertEqual(self.text(), TODO)
        self.assertEqual(os.listdir(self.root / "todo"), ["todo.md"])

    def test_write_by_others_between_read_and_write_is_kept(self):
        real, state = tw._read, {"n": 0}

        def read(path):
            state["n"] += 1
            if state["n"] == 2:  # 読んだ後・書く直前に、ロックを使わない書き手が書いた
                self.write(self.text() + "- 足された行\n")
            return real(path)
        tw._read = read
        try:
            self.assertEqual(self.run_cli("add", "--layer", "Flow/a", "よいか")[0], 0)
        finally:
            tw._read = real
        self.assertIn("- 足された行", self.text())
        self.assertEqual(len(self.rows()), 1)

    def test_lock_timeout(self):
        old, tw.LOCK_SECONDS = tw.LOCK_SECONDS, 0.1
        try:
            with tw.locked(self.todo, self.root):
                got = []
                t = threading.Thread(target=lambda: got.append(self.run_cli("add", "--layer", "Flow/a", "よいか")[0]))
                t.start()
                t.join()
            self.assertEqual(got, [2])
        finally:
            tw.LOCK_SECONDS = old


class ReviewTest(Base):
    def approve(self, body):
        text = self.text()
        key = next(i["key"] for i in tw.parse_waiting(text, CFG) if i["body"] == body)
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        path = Path(out.name) / "a.json"
        path.write_text(json.dumps({"todo_sha256": tw.review(text, CFG, self.root, date(2026, 1, 20))["todo_sha256"],
                                    "items": [{"key": key, "action": "delete"}]}), encoding="utf-8")
        return ["--root", str(self.root), "--apply", str(path), "--write"]

    def quiet(self, args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return tw.main(args)

    def test_approval_survives_questions_but_not_other_changes(self):
        with_row = TODO.replace("## 待ち／要確認\n\n", "## 待ち／要確認\n\n- 返事を待つ\n")
        self.write(with_row)
        args = self.approve("返事を待つ")
        self.run_cli("add", "--layer", "Flow/a", "よいか")
        self.assertEqual(self.quiet(args), 0)
        self.assertEqual(len(self.rows()), 1)
        self.write(with_row)
        args = self.approve("返事を待つ")
        self.write(self.text().replace("- 議事録", "- 別の議事録"))
        self.assertEqual(self.quiet(args), 2)

    def test_approved_write_uses_the_same_lock(self):
        self.write(TODO.replace("## 待ち／要確認\n\n", "## 待ち／要確認\n\n- 返事を待つ\n"))
        args, before = self.approve("返事を待つ"), self.text()
        old, tw.LOCK_SECONDS = tw.LOCK_SECONDS, 0.1
        try:
            with tw.locked(self.todo, self.root):
                self.assertEqual(self.quiet(args), 2)
        finally:
            tw.LOCK_SECONDS = old
        self.assertEqual(self.text(), before)

    def test_old_question_is_kept_and_shown_whole(self):
        body = wq.make_body("とても長い名前の案件" * 5, "L-9001", "1/2 の案でよいか", datetime(2026, 1, 3, 9, 5))
        wq.add(self.todo, self.root, CFG, body)
        r = tw.review(self.text(), CFG, self.root, date(2026, 1, 20))
        item = r["items"][0]
        self.assertEqual((item["kind"], item["action"], item["asked"]), ("unknown", "ask", "2026-01-03"))
        self.assertIn("1/3 に AI が出した質問", item["reason"])
        self.assertIn(body, tw.format_review(r))
        out = ts.format_summary(ts.build(self.root, CFG, date(2026, 1, 20)))
        self.assertIn(f"- AI の質問：{body}", out)
        self.assertNotIn("続いているか分からない行", out)

    def test_question_of_closed_case_is_offered_for_delete(self):
        self.run_cli("add", "--layer", "Flow/a", "よいか")
        p = self.root / "Flow/a/intent.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("active", "completed"), encoding="utf-8")
        item = tw.review(self.text(), CFG, self.root, date.today())["items"][0]
        self.assertEqual((item["kind"], item["action"]), ("resolved", "delete"))


if __name__ == "__main__":
    unittest.main()
