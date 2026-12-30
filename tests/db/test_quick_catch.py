"""quick_catch.py のテスト。一時の会話の記録・一時の DB・一時の Flow だけを使う"""
import argparse
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DB = Path(__file__).resolve().parents[2] / "core" / "db"
sys.path.insert(0, str(DB))
import quick_catch as qc  # noqa: E402

LAYER = "Flow/209901/2099-01-15/some-case"


def user(text, **kw):
    return {"type": "user", "message": {"role": "user", "content": text}, **kw}


def tool(name, **kw):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": "します"}, {"type": "tool_use", "id": "t", "name": name, "input": kw}]}}


def result(text="ok"):
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": text}]}}


LOGGED = result("記録した: 直し（Q-0115-2）\nFlow/209901/2099-01-15/quick/Q-0115-2.md")
EDIT = tool("Edit", file_path="/x/memo.md", old_string="a", new_string="b")


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / LAYER).mkdir(parents=True)
        (self.root / LAYER / "intent.yaml").write_text("scope_id: L-1\n", encoding="utf-8")
        (self.root / ".ai-plc").mkdir()
        self.config = self.root / ".ai-plc/config.yaml"
        self.config.write_text("quick:\n  enabled: true\n", encoding="utf-8")
        self.log = self.root / "t.jsonl"
        self.log.write_text("", encoding="utf-8")
        for p in (mock.patch.object(tempfile, "gettempdir", return_value=self.tmp.name), mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("AIPLC_QUICK_CATCH", None)
        os.environ["CLAUDE_CODE_ENTRYPOINT"] = "claude-desktop"

    def turn(self, *entries, active=False, session="s1", **payload):
        with open(self.log, "a", encoding="utf-8") as f:
            f.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
        return qc.run_hook({"session_id": session, "transcript_path": str(self.log), "stop_hook_active": active, **payload}, self.root)

    def fresh(self, *entries, name):
        self.log.write_text("", encoding="utf-8")
        return self.turn(*entries, session=str(name))

    def test_asks_when_something_was_done(self):
        read = tool("Read", file_path="/x/manual.md")
        for name, entries in {
                "edit": [user("この文を直して"), EDIT], "web": [user("調べて"), tool("WebSearch", query="x")],
                "mail": [user("下書きして"), tool("mcp__mail__create_draft", to="x")], "agent": [user("調べて"), tool("Agent", prompt="x")],
                "one command": [user("名札を作って"), tool("Bash", command="python3 make_labels.py")], "skill": [user("名札を作って"), tool("Skill", skill="make-labels"), tool("mcp__Claude_Browser__computer", action="left_click")],
                "add to a list": [user("足して"), tool("mcp__x__add_list_record")], "model number": [user("ラベル用紙 T480 と S-1234 の違いを調べて"), tool("WebSearch", query="x")],
                "many reads": [user("手順書を調べて要約して"), *[read] * qc.LOOK_MIN], "word only": [user("ppm という言葉の意味を調べて"), EDIT],
                "reminder": [user("<system-reminder>/04-operation を使う</system-reminder>この文を直して"), EDIT],
                "grep of quick add": [user("直して"), EDIT, tool("Bash", command="grep 'quick add' README.md"), result("quick add の説明")],
                "failed log": [user("直して"), EDIT, tool("Bash", command="python3 quick_catch.py log"), result("[HOLD] 記録できなかった")],
                "redirect": [user("書いて"), tool("Bash", command="echo a > memo.txt")]}.items():
            with self.subTest(name=name):
                r = self.fresh(*entries, name=name)
                self.assertEqual((r or {}).get("decision"), "block")
                self.assertIn("log <<'QUICK_END_", r["reason"])
                self.assertIn(str(DB / "quick_catch.py"), r["reason"])

    def test_case_under_a_configured_flow_root(self):
        (self.root / "work/log/209901/2099-01-15/other-case").mkdir(parents=True)
        (self.root / "work/log/209901/2099-01-15/other-case/intent.yaml").write_text("scope_id: L-1\n", encoding="utf-8")
        case = tool("Write", file_path="/r/work/log/209901/2099-01-15/other-case/Documents/a.md", content="x")
        self.assertIsNotNone(self.fresh(user("続けて"), case, name="default"))
        self.config.write_text("quick:\n  enabled: true\n  flow_root: work/log\n", encoding="utf-8")
        self.assertIsNone(self.fresh(user("続けて"), case, name="configured"))

    def test_case_outside_the_dated_folders(self):
        """日付のフォルダに無い案件（.ai-plc/projects/ など）の作業でも聞かない"""
        for rel in (".ai-plc/projects/handbook", ".ai-plc/projects/team/labels", "Flow/survey", LAYER + "/sublayers/part"):
            (self.root / rel).mkdir(parents=True)
            (self.root / rel / "intent.yaml").write_text("scope_id: L-1\n", encoding="utf-8")
            for name, entries in {
                    "write": [user("続けて"), tool("Write", file_path=f"/r/{rel}/Documents/a.md", content="x")],
                    "bash": [user("続けて"), tool("Bash", command=f"cd {rel} && python3 x.py")],
                    "prompt": [user(f"{rel}を進めて"), EDIT]}.items():
                with self.subTest(rel=rel, name=name):
                    self.assertIsNone(self.fresh(*entries, name=rel + name))
        for path in (".ai-plc/projects/handbook-2/a.md", ".ai-plc/projects/notes.md", ".ai-plc/config.yaml", "Flow/memo.md", "Flow/../x.md"):
            with self.subTest(path=path):
                self.assertIsNotNone(self.fresh(user("直して"), tool("Write", file_path=f"/r/{path}", content="x"), name=path))

    def test_does_not_ask(self):
        look = [tool("Bash", command="ls -la && git -C Flow status --short | head"), tool("mcp__cal__list_events"), tool("Read", file_path="/x")]
        for name, entries in {
                "talk": [user("どう思う？")], "talk with style skill": [user("この案どう思う？"), tool("Skill", skill="writing-style")],
                "status": [user("今どうなってる？"), tool("Bash", command="python3 .claude/db/plc_query.py active"), tool("Bash", command="rg \"a|b\" x >/dev/null 2>&1")], "looked": [user("今どうなってる？"), *look],
                "case path": [user("続けて"), tool("Write", file_path=f"/r/{LAYER}/Documents/a.md", content="x")],
                "case in bash": [user("続けて"), tool("Bash", command=f"python3 x.py {LAYER}/backlog.yaml")],
                "case without Flow": [user("続けて"), tool("Bash", command="git -C Flow add 209901/2099-01-15/some-case/intent.yaml")],
                "case in prompt": [user(f"{LAYER}）を直して"), EDIT], "case then japanese": [user(f"{LAYER}を進めて"), EDIT],
                "case id": [user("L-0115-2 の続きをして"), EDIT], "task id": [user("T004 に進んで"), EDIT],
                "slash": [user("<command-message>ppm-plan</command-message>\n<command-name>/ppm-plan</command-name>"), EDIT],
                "typed": [user("/04-operation Layer: x"), EDIT], "skill": [user("片づけて"), tool("Skill", skill="ppm-audit"), EDIT],
                "recorded": [user("直して"), EDIT, tool("Bash", command="x"), LOGGED],
                "quick add": [user("直して"), EDIT, result("[OK] Quick added: Q-0115 - a（doing・x）")],
                "notice only": [user("<task-notification>done</task-notification>"), EDIT], "meta": [user("x", isMeta=True), EDIT],
                "other session": [user("Another Claude session sent a message:\n<cross-session-message from=\"a\">直して</cross-session-message>"), EDIT],
                "started by session": [user("<system-reminder>\nx\n</system-reminder>\n\nBackground (from the session that started this one):\n軽い作業です。\n\nTask:\n直して"), EDIT],
                "scheduled": [user("<scheduled-task name=\"a\">直して</scheduled-task>"), EDIT],
                "subagent": [user("どう？"), {**EDIT, "isSidechain": True}]}.items():
            with self.subTest(name=name):
                self.assertIsNone(self.fresh(*entries, name=name))

    def test_owner_request_in_a_started_session_is_seen(self):
        started = user("Background (from the session that started this one):\n軽い作業です。\n\nTask:\n直して")
        self.assertIsNone(self.turn(started, EDIT))
        self.assertIsNotNone(self.turn(user("この表も直して"), EDIT))

    def test_reply_that_goes_to_another_session_is_left_alone(self):
        """返事がほかの会話へ渡る回では聞かず、使っている人の頼みは次に聞く"""
        started = user("Background (from the session that started this one):\n軽い作業です。\n\nTask:\n直して")
        other = user("Another Claude session sent a message:\n<cross-session-message from=\"a\">直して</cross-session-message>")
        mine, wait = user("この表も直して"), {"background_tasks": [{"id": "x"}]}
        done = user("<task-notification>done</task-notification>")
        for name, steps in {
                "owner joins the first request": [([started, EDIT, mine, EDIT], {})],
                "other arrives while waiting": [([mine, EDIT], wait), ([other, EDIT], {})],
                "other arrives during the work": [([mine, EDIT, other, EDIT], {})],
                "first request waits": [([started, EDIT, mine, EDIT], wait), ([done], {})],
                "other request waits": [([user("どう？")], {}), ([mine, EDIT, other, EDIT], wait), ([done], {})]}.items():
            with self.subTest(name=name):
                self.log.write_text("", encoding="utf-8")
                for entries, payload in steps:
                    self.assertIsNone(self.turn(*entries, session=name, **payload))
                self.assertIsNotNone(self.turn(user("ありがとう"), session=name))

    def test_subagent_result_is_part_of_the_owner_request(self):
        back = user("Another Claude session sent a message:\n<agent-message from=\"a1\">\n[Subagent hand-back] The text below is the final report.\n結果\n</agent-message>")
        self.assertIsNone(self.turn(user("調べて"), tool("Agent", prompt="x"), background_tasks=[{"id": "x"}]))
        self.assertIsNotNone(self.turn(back))
        self.assertIsNone(self.turn(user("どう思う？"), back, session="talk"))

    def test_words_of_a_subagent_result_can_be_quoted(self):
        self.assertIsNotNone(self.turn(user("ログの [Subagent hand-back] という行を消して"), EDIT))
        other = user("Another Claude session sent a message:\n<cross-session-message from=\"a\">[Subagent hand-back] の行を消して</cross-session-message>")
        self.assertIsNone(self.turn(user("この表も直して"), EDIT, other, EDIT, session="other"))

    def test_tag_names_in_the_owner_words_are_not_a_relay(self):
        for text in ("<cross-session-message> と <agent-message> の違いを手順書に書いて", "手順書の <agent-message from=\"a\"> の行を消して"):
            with self.subTest(text=text):
                self.assertIsNotNone(self.fresh(user(text), EDIT, name=text))

    def test_reason_covers_a_request_from_another_session(self):
        self.assertIn("ほかの会話から", self.turn(user("直して"), EDIT)["reason"])

    def test_hint_after_case_work_for_another_session(self):
        other = user("Another Claude session sent a message:\n<cross-session-message from=\"a\">進めて</cross-session-message>")
        self.assertIsNone(self.turn(user("どう？"), other, tool("Write", file_path=f"/r/{LAYER}/Documents/a.md", content="x")))
        self.assertIn("直前まで案件", self.turn(user("ここも直して"), EDIT)["reason"])

    def test_state_file_with_missing_keys(self):
        self.turn(user("どう？"))
        file = next(self.root.glob("aiplc_quick_catch_*/*.json"))
        state = json.loads(file.read_text())
        file.write_text(json.dumps({k: state[k] for k in ("seen", "quiet", "case", "asked")}))
        self.assertIsNotNone(self.turn(user("直して"), EDIT))

    def test_started_request_alone_is_never_asked(self):
        started = user("Background (from the session that started this one):\nTask:\n直して")
        self.assertIsNone(self.turn(started, EDIT, background_tasks=[{"id": "x"}]))
        self.assertIsNone(self.turn(user("<task-notification>done</task-notification>"), EDIT))
        self.assertIsNone(self.turn(user("どう思う？")))
        self.assertIsNotNone(self.turn(user("直して"), EDIT))

    def test_request_kept_while_recording_then_other_session(self):
        other = user("Another Claude session sent a message:\n<agent-message from=\"a\">直して</agent-message>")
        self.assertIsNotNone(self.turn(user("a を直して"), EDIT))
        self.assertIsNone(self.turn(tool("Bash", command="x"), LOGGED, user("b を直して"), EDIT, active=True))
        self.assertIsNone(self.turn(other, EDIT))
        self.assertIsNotNone(self.turn(user("ありがとう")))

    def test_work_for_another_session_is_not_mixed_with_the_owner(self):
        other = user("Another Claude session sent a message:\n<cross-session-message from=\"a\">進めて</cross-session-message>")
        case = tool("Write", file_path=f"/r/{LAYER}/Documents/a.md", content="x")
        self.assertIsNone(self.turn(user("a を直して"), EDIT, other, case))     # 案件の作業に巻き込まれて消えない
        self.assertIsNotNone(self.turn(user("ありがとう")))
        self.assertIsNone(self.turn(user("この案どう思う？"), other, EDIT, session="talk"))   # 相談なのに聞かない
        self.assertIsNone(self.turn(user("なるほど"), session="talk"))

    def test_folder_without_intent_is_not_a_case(self):
        self.assertIsNotNone(self.turn(user("表を作って"), tool("Write", file_path="/r/Flow/209901/2099-01-15/memo/a.md", content="x")))

    def answer(self, *entries):
        self.assertIsNone(self.turn(user("Stop hook feedback: ...", isMeta=True), *entries, active=True))

    def test_every_request_is_seen_after_a_record(self):
        for n in range(3):
            self.assertIsNotNone(self.turn(user(f"{n} を直して"), EDIT))
            self.answer(tool("Bash", command="x"), LOGGED)
            self.assertIsNone(self.turn(user("ありがとう")))

    def test_rests_after_no_then_looks_at_all(self):
        self.assertIsNotNone(self.turn(user("直して"), EDIT))
        self.answer()
        got = [self.turn(user("これも直して"), EDIT) is not None for _ in range(qc.QUIET_TURNS + 1)]
        self.assertEqual(got, [False] * qc.QUIET_TURNS + [True])

    def test_request_before_case_work_is_not_lost(self):
        self.assertIsNotNone(self.turn(user("直して"), EDIT))
        self.answer()
        for _ in range(qc.QUIET_TURNS):
            self.assertIsNone(self.turn(user("別の文も直して"), EDIT))
        self.assertIsNone(self.turn(user("T004 に進んで"), EDIT))
        self.assertIsNotNone(self.turn(user("この文も直して"), EDIT))

    def test_request_that_comes_while_deciding_is_kept(self):
        self.assertIsNotNone(self.turn(user("一つ目を直して"), EDIT))  # 1: 返事を中断して次を頼んだ
        self.assertIsNone(self.turn(user("二つ目を直して"), EDIT))
        self.assertIsNone(self.turn(user("三つ目を直して"), EDIT))
        self.assertIsNotNone(self.turn(user("四つ目を直して"), EDIT))
        self.assertIsNotNone(self.turn(user("直して"), EDIT, session="b"))  # 2: 記録の途中で次の頼みが入った
        self.assertIsNone(self.turn(tool("Bash", command="x"), LOGGED, user("別の文も直して"), EDIT, active=True, session="b"))
        self.assertIsNotNone(self.turn(session="b"))
        self.assertIsNotNone(self.turn(user("直して"), EDIT, session="c"))  # 3: 記録の返事のときに裏の作業があった
        self.assertIsNone(self.turn(tool("Bash", command="x"), LOGGED, active=True, session="c", background_tasks=[{"id": "a"}]))
        self.assertIsNotNone(self.turn(user("別の文も直して"), EDIT, session="c"))

    def test_first_stop_that_returns_early_keeps_the_request(self):
        for name, kw in (("bg", {"background_tasks": [{"id": "a"}]}), ("other", {"active": True})):
            self.log.write_text("", encoding="utf-8")
            self.assertIsNone(self.turn(user("直して"), EDIT, session=name, **kw))
            self.assertIsNotNone(self.turn(user("どう思う？"), session=name))

    def test_own_record_does_not_hide_the_others(self):
        self.assertIsNotNone(self.turn(user("直して"), EDIT))
        self.answer()
        self.assertIsNone(self.turn(user("a を直して"), EDIT))
        self.assertIsNone(self.turn(user("b を直して"), EDIT, tool("Bash", command="x"), LOGGED))
        self.assertIsNone(self.turn(user("c を直して"), EDIT))
        self.assertIsNotNone(self.turn(user("d を直して"), EDIT))

    def test_hint_stays_after_no(self):
        self.assertIsNone(self.turn(user("T004 に進んで"), EDIT))
        self.assertIsNotNone(self.turn(user("OK進めて"), EDIT))
        self.answer()
        got = [self.turn(user("続けて"), EDIT) for _ in range(3)]
        self.assertIn("直前まで案件の作業", got[2]["reason"])

    def test_bash_looks(self):
        for c in ("rg 'a|b' x", 'grep "foo|bar" a | head -3', "jq '.a | .b' x", "cat a >/dev/null", "git branch --show-current", "ls; pwd"):
            self.assertTrue(qc.bash_looks(c), c)
        for c in ("git branch -D x", "sort -o a a", "echo $(rm x)", "ls & rm x", "find . -delete", "cat a > b", 'echo "`rm x`"', "python3 x.py", "lsof"):
            self.assertFalse(qc.bash_looks(c), c)

    def test_after_case_work_the_hint_is_given(self):
        self.assertIsNone(self.turn(user("T004 に進んで"), EDIT))
        self.assertIn("直前まで案件の作業", self.turn(user("ここも直して"), EDIT)["reason"])
        self.assertNotIn("直前まで案件の作業", self.turn(user("直して"), EDIT, session="s2")["reason"])

    def test_waits_for_background_work(self):
        task = [{"id": "a", "type": "subagent", "status": "running", "description": "x"}]
        self.assertIsNone(self.turn(user("調べて"), tool("Agent", prompt="x"), background_tasks=task))
        self.assertIsNotNone(self.turn(user("<task-notification>done</task-notification>"), background_tasks=[]))

    def test_other_hooks_and_unattended_runs(self):
        self.assertIsNone(self.turn(user("直して"), EDIT, active=True))
        self.assertIsNotNone(self.turn(user("ありがとう")) or self.turn(user("直して"), EDIT, session="s3"))
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            self.assertIsNone(self.turn(user("直して"), EDIT, session="s4"))

    def test_half_written_line_is_read_next_time(self):
        self.assertIsNone(self.turn(user("どう？")))
        line = json.dumps(user("直して"), ensure_ascii=False).encode()
        with open(self.log, "ab") as f:
            f.write(line[:30])
        self.assertIsNone(self.turn())
        with open(self.log, "ab") as f:
            f.write(line[30:] + b"\n")
        self.assertIsNotNone(self.turn(EDIT))

    def test_first_look_reads_only_the_last_request(self):
        self.assertIsNone(self.turn(user("直して"), EDIT, user("ところで、どう思う？")))

    def test_off_and_broken_input(self):
        for text in ("quick:\n  enabled: false\n", "", "quick: [\n", "quick:\n  enabled: 'true'\n"):
            self.config.write_text(text, encoding="utf-8")
            self.assertIsNone(self.turn(user("直して"), EDIT))
        self.config.unlink()
        self.assertIsNone(self.turn(user("直して"), EDIT))
        self.config.write_text("quick:\n  enabled: true\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"AIPLC_QUICK_CATCH": "0"}):
            self.assertIsNone(self.turn(user("直して"), EDIT))
        self.log.write_text("壊れた行\n[]\n1\n" + json.dumps({"type": "user", "message": None}) + "\n", encoding="utf-8")
        self.assertIsNone(self.turn(user("直して"), {"type": "assistant", "message": {"content": "x"}}))
        for data in ("", "{", "[]", '{"session_id":"a","transcript_path":"/none"}'):
            out = io.StringIO()
            with mock.patch("sys.stdin", io.StringIO(data)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(qc.main(["hook"]), 0)
            self.assertEqual(out.getvalue(), "")

    def test_state_keeps_no_words(self):
        self.turn(user("架空の頼み"), EDIT)
        states = list(self.root.glob("aiplc_quick_catch_*/*.json"))
        self.assertEqual(len(states), 1)
        self.assertEqual(set(json.loads(states[0].read_text())), {"seen", "looked", "relay", "quiet", "case", "asked"})
        self.assertEqual(states[0].parent.stat().st_mode & 0o777, 0o700)


class LogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "project"
        code = self.home / ".claude" / "db"
        code.mkdir(parents=True)
        for name in ("plc_query.py", "quick_items.py", "scope_ids.py", "quick_catch.py", "aiplc_paths.py"):
            shutil.copy2(DB / name, code / name)
        self.db = code / "ai_plc.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, scope_id TEXT UNIQUE, name TEXT, status TEXT)")
        con.commit()
        con.close()
        self.config = self.home / ".ai-plc" / "config.yaml"
        self.config.parent.mkdir()
        self.config.write_text("quick:\n  enabled: true\n", encoding="utf-8")
        for p in (mock.patch.object(qc, "HERE", code), mock.patch.object(qc, "ROOT", self.home)):
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "t",
                                         "GIT_AUTHOR_EMAIL": "t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t"})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("AIPLC_DB", None)
        self.flow = self.home / "Flow"
        self.flow.mkdir()
        done = qc.quick(self.home, "init", "--yes")
        self.assertEqual(done.returncode, 0, done.stderr)

    def git(self, where, *a):
        return subprocess.run(["git", "-C", str(where), *a], capture_output=True, text=True, check=True).stdout.strip()

    def log(self, *extra, words="アンケートの回答を数えて", result="表にまとめた", context="", title="アンケートの集計"):
        out, err = io.StringIO(), io.StringIO()
        note = f"題名: {title}\n結果: {result}\n" + (f"文脈: {context}\n" if context else "") + f"言葉:\n{words}\n"
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(note)):
            code = qc.log(self.args(*extra), self.home)
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def args(*extra):
        got = {"related": None, "agent": "claude-code", "via": "direct", "flow": None, "commit": "--commit" in extra}
        return argparse.Namespace(**got)

    def rows(self):
        con = sqlite3.connect(self.db)
        try:
            return con.execute("SELECT title, status, result, agent FROM quick_items").fetchall()
        finally:
            con.close()

    def test_log_writes_row_and_file_and_commits_only_it(self):
        self.git(self.flow, "init", "-q")
        (self.flow / "a.txt").write_text("a", encoding="utf-8")
        self.git(self.flow, "add", "a.txt")
        self.git(self.flow, "commit", "-qm", "a")
        (self.flow / "a.txt").write_text("書きかけ", encoding="utf-8")
        (self.flow / "b.txt").write_text("b", encoding="utf-8")
        self.git(self.flow, "add", "b.txt")
        code, out, err = self.log("--commit", context="回答の一覧だけを見た")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("記録した: アンケートの集計（Q-", out)
        self.assertEqual(self.rows(), [("アンケートの集計", "done", "表にまとめた", "claude-code")])
        files = self.git(self.flow, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertEqual(len(files), 1)
        text = (self.flow / files[0]).read_text(encoding="utf-8")
        for part in ("> アンケートの回答を数えて", "- 回答の一覧だけを見た", "done: 表にまとめた"):
            self.assertIn(part, text)
        self.assertEqual(self.git(self.flow, "status", "--porcelain").splitlines(), ["M a.txt", "A  b.txt"])

    def test_parent_pointer_is_committed(self):
        self.git(self.flow, "init", "-q")
        self.git(self.flow, "commit", "-qm", "a", "--allow-empty")
        self.git(self.home, "init", "-q")
        (self.home / ".gitmodules").write_text('[submodule "Flow"]\n\tpath = Flow\n\turl = ./Flow\n', encoding="utf-8")
        self.git(self.home, "add", ".gitmodules", "Flow")
        self.git(self.home, "commit", "-qm", "a")
        self.assertEqual(self.log("--commit")[0], 0)
        self.assertEqual(self.git(self.home, "rev-parse", "HEAD:Flow"), self.git(self.flow, "rev-parse", "HEAD"))
        real = qc.git

        def other_first(where, *a):  # ほかの会話が、先に親の位置を進めた
            if a[:2] == ("diff", "--quiet"):
                self.git(self.home, "commit", "-qm", "x", "--", "Flow")
            return real(where, *a)
        with mock.patch.object(qc, "git", other_first):
            self.assertEqual(self.log("--commit", title="次の集計")[0], 0)

    def test_commit_only_when_asked(self):
        self.git(self.flow, "init", "-q")
        self.assertEqual(self.log()[0], 0)
        self.assertTrue(self.git(self.flow, "status", "--porcelain").startswith("??"))
        self.config.write_text("quick:\n  enabled: true\n  commit: true\n", encoding="utf-8")
        self.assertEqual(self.log(title="次の集計")[0], 0)
        self.assertEqual(self.git(self.flow, "log", "--format=%s"), "quick: 次の集計（" + self.last_id() + "）")

    def last_id(self):
        return max((p.stem for p in self.flow.rglob("Q-*.md")), key=len)

    def test_empty_context_is_marked(self):
        self.assertEqual(self.log()[0], 0)
        self.assertIn("## 文脈\n- （記入なし）\n", next(self.flow.rglob("Q-*.md")).read_text(encoding="utf-8"))

    def test_off_or_wrong_config_writes_nothing(self):
        for text, code, words in (("quick:\n  enabled: false\n", 0, "[SKIP]"), ("", 0, "[SKIP]"), ("quick: [\n", 2, "[HOLD]")):
            self.config.write_text(text, encoding="utf-8")
            got = self.log()
            self.assertEqual(got[0], code)
            self.assertIn(words, got[1] + got[2])
        self.assertEqual((self.rows(), list(self.flow.iterdir())), ([], []))

    def test_refusals_write_nothing(self):
        key = "sk-ant" + "-abcdefgh1234"
        for kw in ({"words": " "}, {"result": " "}, {"title": " "}, *({"words": w} for w in (
                f"鍵は{key} です", "パスワードは「" + "a1" * 4 + "」", "password is " + "abc" + "12345", "口座番号は " + "0" * 7, "普通預金 " + "0" * 7, "-".join(["4000"] * 4),
                "API_KEY=" + "abcd" + "1234", "ＡＰＩ＿ＫＥＹ＝" + "abcd" + "1234", "口座番号は " + "０" * 7, "-----BEGIN " + "PRIVATE KEY-----", " ".join(["4000"] * 4), "Bearer " + "abcdef123456789"))):
            with self.subTest(kw=kw):
                self.assertEqual(self.log(**kw)[0], 2)
        with mock.patch("sys.stdin", io.StringIO("なにか\n")), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(qc.log(self.args(), self.home), 2)
        self.assertEqual((self.rows(), list(self.flow.iterdir())), ([], []))

    def test_plain_words_are_not_refused(self):
        for text in ("普通は10000円くらいする店", "口座は 10000円から", "tokenは100000まで", "max_token: 4096", "passwordは 2099-01-15 に変えた",
                     "1Passwordは2026年版", "2023 2024 2025 2026 の売上", "secret_management を見て", "投稿 " + "1" * 19, "-".join(["00", "0000", "0000"]) + " へ", "パスワードは8文字以上"):
            self.assertFalse(qc.SECRET_RE.search(text) or qc.CARD_RE.search(text), text)

    def test_words_are_kept_as_written(self):
        words = "--json を `echo X` と $(echo Y) と \"$HOME\" で\n\n## 結果 / 次にやること\n題名: これも言葉"
        self.assertEqual(self.log(words=words, title="--題名", result="--結果")[0], 0)
        text = next(self.flow.rglob("Q-*.md")).read_text(encoding="utf-8")
        self.assertIn("--json を `echo X` と $(echo Y) と \"$HOME\" で\n", text)
        self.assertIn("> ## 結果 / 次にやること\n> 題名: これも言葉", text)
        self.assertTrue(text.rstrip().endswith("done: --結果"))

    def test_instruction_form_is_safe_in_a_real_shell(self):
        script = (f"'{sys.executable}' '{self.home / '.claude/db/quick_catch.py'}' log <<'QUICK_END'\n題名: 試し\n結果: 済み\n言葉:\n"
                  "`touch INJECTED` $(touch INJECTED) \"'\nQUICK_END\n")
        p = subprocess.run(["/bin/zsh" if Path("/bin/zsh").exists() else "/bin/sh", "-c", script], cwd=self.home, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([r[0] for r in self.rows()], ["試し"])
        self.assertFalse((self.home / "INJECTED").exists())

    def test_failed_commit_is_told_and_leaves_no_mark(self):
        self.git(self.flow, "init", "-q")
        hook = self.flow / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\necho だめ >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        code, out, err = self.log("--commit")
        self.assertEqual(code, 4)
        self.assertIn("記録した: ", out)
        self.assertIn("だめ", err)
        self.assertTrue(self.git(self.flow, "status", "--porcelain").startswith("??"))


if __name__ == "__main__":
    unittest.main()
