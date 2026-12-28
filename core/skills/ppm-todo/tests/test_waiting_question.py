"""waiting_question.py（答え待ちの質問を待ちの節に入れる・消す）のテスト。全部合成のデータ。

    python3 -m unittest discover -s core/skills/ppm-todo/tests
"""
import contextlib
import io
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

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


INBOX = """import json
from pathlib import Path
OUT = Path(__file__).with_name("notes")


def note(session, data):
    OUT.mkdir(exist_ok=True)
    (OUT / session).write_text(json.dumps(data), encoding="utf-8")
    return True


def clear_note(session):
    (OUT / session).unlink(missing_ok=True)
"""


class InboxNoteTest(Base):
    """要点・注意点・資料は、画面を入れた環境の補足にだけ残る"""
    ARGS = ("add", "--layer", "Flow/a", "どちらにするか", "--point", "違いは手間", "--caution", "戻せない", "--caution", "急ぎ", "--doc", "Flow/a/x.md")

    def setUp(self):
        super().setUp()
        self.inbox = self.root / ".claude/db/decision_inbox"
        p = mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "s-test"})
        p.start()
        self.addCleanup(p.stop)

    def install(self, text=INBOX):
        self.inbox.mkdir(parents=True, exist_ok=True)
        (self.inbox / "inbox.py").write_text(text, encoding="utf-8")

    def note(self):
        p = self.inbox / "notes/s-test"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def test_note_is_left_and_cleared(self):
        self.install()
        code, out, err = self.run_cli(*self.ARGS)
        self.assertEqual((code, err, len(out.splitlines())), (0, "", 1))
        key = out.split()[0]
        self.assertEqual(self.note(), {"title": "どちらにするか", "case": "手順書", "scope": "L-9001", "todo_key": key,
                                       "summary": "違いは手間", "cautions": ["戻せない", "急ぎ"], "docs": ["Flow/a/x.md"]})
        self.assertNotIn("違いは手間", self.text())
        self.assertEqual(self.run_cli("done", key)[0], 0)
        self.assertIsNone(self.note())
        self.assertEqual(self.text(), TODO)

    def test_note_is_left_without_a_list(self):
        self.install()
        self.todo.unlink()
        self.assertEqual(self.run_cli(*self.ARGS)[0], 0)
        self.assertEqual((self.note()["title"], self.note()["todo_key"]), ("どちらにするか", None))
        self.assertEqual(self.run_cli("done", "--layer", "Flow/a")[0], 0)
        self.assertIsNone(self.note())

    def test_no_screen_no_session_or_broken_screen_does_not_stop(self):
        def check():
            code, out, err = self.run_cli(*self.ARGS)
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(self.run_cli("done", out.split()[0])[0], 0)
            self.assertEqual(self.text(), TODO)
        check()
        self.assertFalse(self.inbox.exists())
        for broken in ("raise RuntimeError\n", "x = (\n", "def note(*a):\n    raise OSError\n"):
            with self.subTest(broken=broken):
                self.install(broken)
                check()
        self.install()
        with mock.patch.dict(os.environ):
            del os.environ["CLAUDE_CODE_SESSION_ID"]
            check()
        self.assertFalse((self.inbox / "notes").exists())


class NotifyTest(Base):
    """知らせるのは設定で入れたときだけ。名前は、出してよいと決めた案件だけに出る"""
    MAC_PLAIN = "どの案件かは、一覧で確認してください"
    ON = "waiting_question:\n  notify: true\n"
    RULE = "state_reader:\n  share_affiliations: [company]\n"

    def setUp(self):
        super().setUp()
        share, private = "classification: {affiliation: company}\n", "classification: {affiliation: private}\n"
        self.cases = {
            "open": ("L-9011", "名札づくり", None, share),
            "private": ("L-9012", "本棚の整理", None, private),
            "none": ("L-9013", "分類の無い仕事", None, ""),
            "secret": ("L-9014", "印のある仕事", None, share + "confidentiality: restricted\n"),
            "local": ("L-9018", "手元だけの仕事", None, "classification: {affiliation: company, content_handling: local-only}\n"),
            "child_hidden": ("L-9015", "伏せた親の子", "L-9012", share),
            "child_open": ("L-9016", "出せる親の子", "L-9011", share),
            "life": ("L-9017", "家の用事", None, share),
        }
        self.db = self.root / "r.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE projects (scope_id TEXT, status TEXT, top_page_url TEXT, parent_scope TEXT)")
        for d, (scope, name, parent, extra) in self.cases.items():
            self.case(f"Flow/{d}", scope, name, extra)
            con.execute("INSERT INTO projects VALUES (?,?,?,?)", (scope, "active", f"Flow/{d}", parent))
        con.commit()
        con.close()
        self.write("## 進行中の仕事\n\n## 進行中の私生活\n\n- [ ] 家の用事\n  <!-- layer: Flow/life scope: L-9017 -->\n\n## 待ち／要確認\n\n")
        self.config(self.ON + self.RULE)
        self.sent = []
        for p in (mock.patch.dict(os.environ, {"AIPLC_DB": str(self.db)}),
                  mock.patch.object(wq, "notify", side_effect=lambda label: self.sent.append(label) or True)):
            p.start()
            self.addCleanup(p.stop)

    def case(self, rel, scope, name, extra=""):
        (self.root / rel).mkdir(parents=True, exist_ok=True)
        (self.root / rel / "intent.yaml").write_text(
            f"scope_id: {scope}\nscope_name: slug\ndisplay_name: {name}\nstatus: active\n{extra}", encoding="utf-8")

    def add(self, *who):
        self.sent.clear()
        code, out, err = self.run_cli("add", *who, "要点の中身")
        self.assertEqual((code, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[1].startswith("通知に使う文: "))
        self.assertNotIn("要点の中身", lines[1])
        return lines[1].removeprefix("通知に使う文: "), self.sent[0]

    def test_off_by_default(self):
        for text in ("", self.RULE, "waiting_question:\n  notify: false\n", "waiting_question: true\n", 'waiting_question:\n  notify: "yes"\n'):
            with self.subTest(text=text):
                self.config(text)
                code, out, _ = self.run_cli("add", "--layer", "Flow/open", "要点の中身")
                self.assertEqual((code, len(out.splitlines()), self.sent), (0, 1, []))
                self.run_cli("done", out.split()[0])

    def test_allowed_cases_show_the_name(self):
        for d in ("open", "child_open"):
            with self.subTest(d):
                name = self.cases[d][1]
                self.assertEqual(self.add("--layer", f"Flow/{d}"), (f"{wq.PLAIN}：{name}", name))
        self.run_cli("done", "--layer", "Flow/open")
        self.assertEqual(self.add("--layer", str(self.root / "Flow/open"))[1], "名札づくり")

    def test_other_cases_hide_the_name(self):
        for who in (*(("--layer", f"Flow/{d}") for d in ("private", "none", "secret", "local", "child_hidden", "life")), ("--name", "机の買い替え")):
            with self.subTest(who):
                self.assertEqual(self.add(*who), (wq.PLAIN, self.MAC_PLAIN))

    def test_copy_outside_the_repository_hides_the_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "intent.yaml").write_text("scope_id: L-9011\ndisplay_name: 写しの名前\nclassification: {affiliation: company}\n", encoding="utf-8")
            self.assertEqual(self.add("--layer", tmp), (wq.PLAIN, self.MAC_PLAIN))

    def test_no_rule_no_registry_or_judge_failure_hides_the_name(self):
        ps = tw.load_sibling("ppm", "ppm_state.py", "ppm_state")
        with mock.patch.object(ps, "Cases", side_effect=RuntimeError):
            self.assertEqual(self.add("--layer", "Flow/open"), (wq.PLAIN, self.MAC_PLAIN))
        self.assertIn("要点の中身", self.text())
        with mock.patch.dict(os.environ, {"AIPLC_DB": str(self.root / "missing.db")}):
            self.assertEqual(self.add("--layer", "Flow/child_open"), (wq.PLAIN, self.MAC_PLAIN))
        self.config(self.ON)
        self.run_cli("done", "--layer", "Flow/open")
        self.assertEqual(self.add("--layer", "Flow/open"), (wq.PLAIN, self.MAC_PLAIN))

    def test_money_in_the_name_is_masked(self):
        self.case("Flow/open", "L-9011", "名札 300万円の相談", self.cases["open"][3])
        self.assertEqual(self.add("--layer", "Flow/open")[1], "名札 （金額）の相談")

    def test_same_row_done_list_and_hold_do_not_notify(self):
        self.add("--layer", "Flow/open")
        self.sent.clear()
        with mock.patch.object(wq, "datetime") as clock:  # 分をまたいでも同じ行になるように
            clock.now.return_value = datetime(2026, 1, 20, 9, 5)
            self.run_cli("add", "--name", "机", "よいか")
            self.assertEqual(len(self.sent), 1)
            out = self.run_cli("add", "--name", "机", "よいか")[1]
        self.assertNotIn("通知に使う文", out)
        self.assertEqual(self.run_cli("add", "--layer", "Flow/open", "二行の\n要点")[:2], (2, ""))
        self.run_cli("list")
        self.run_cli("done", "--layer", "Flow/open")
        self.assertEqual(len(self.sent), 1)


class NotifyCallTest(unittest.TestCase):
    def patched(self, **kw):
        for p in (mock.patch.dict(os.environ, {"AIPLC_NOTIFY": kw.get("env", "1")}), mock.patch.object(wq.sys, "platform", kw.get("platform", "darwin")),
                  mock.patch.object(wq.shutil, "which", return_value=kw.get("which", "/usr/bin/osascript"))):
            p.start()
            self.addCleanup(p.stop)

    def test_not_called_where_it_cannot_work(self):
        for kw in ({"env": "0"}, {"platform": "linux"}, {"which": None}):
            with self.subTest(kw), mock.patch.object(wq.subprocess, "run") as run:
                self.patched(**kw)
                self.assertFalse(wq.notify("a"))
                run.assert_not_called()
                self.doCleanups()

    def test_text_goes_as_arguments_not_into_the_script(self):
        self.patched()
        name = '案件"; do shell script "x'
        with mock.patch.object(wq.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(wq.notify(name))
        argv = run.call_args[0][0]
        self.assertEqual((argv[:3], argv[4]), (["osascript", "-e", wq.NOTIFY_SCRIPT], name))

    def test_failure_is_quiet(self):
        self.patched()
        for exc in (OSError, ValueError("embedded null byte")):
            with mock.patch.object(wq.subprocess, "run", side_effect=exc):
                self.assertFalse(wq.notify("a"))


if __name__ == "__main__":
    unittest.main()
