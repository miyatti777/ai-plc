"""close_candidates.py（止まっている案件の片づけ）のテスト。一時の DB と一時の案件だけを使う。

    python3 -m unittest discover -s core/skills/ppm-audit/tests

ステータス点検の道具（experimental/jev/scripts/）が無い環境では、要るテストを飛ばす。
"""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import yaml

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import close_candidates as cc  # noqa: E402

TODAY = date(2026, 12, 21)
REPO = cc.HERE.parents[2]  # AI-PLC のリポジトリでは <repo>/core/skills/ppm-audit、導入先では <project>/.claude/skills/ppm-audit
AUDIT_DIR = next((d for d in (REPO / "experimental/jev/scripts", REPO / ".claude/ai-plc-jev/scripts")
                  if (d / "aiplc_status_audit.py").is_file()), None)
MODULES = ("aiplc_status_audit", "jev_client", "project_lifecycle", "aiplc_paths", "init_db", "tidy_candidates", "ppm_files")
F = "Flow/202611/2026-11-01/"


def intent(sid, name, criteria=("一つ目が動く", "二つ目が動く")):
    return (f"# 先頭のコメント\nscope_id: {sid}\nscope_name: slug\ndisplay_name: {name}\nstatus: active  # 残す\n"
            "goal:\n  description: 試験の目的\n  success_criteria:\n" + "".join(f"  - {c}\n" for c in criteria))


def backlog(*tasks, tail="refactoring_log:\n- date: '2026-11-01'\n  entry: はじめ\n"):
    rows = "".join(f"- id: T{i:03}\n  name: 仕事{i}\n  status: {s}\n" + (f"  completed_at: '{d}'\n" if d else "")
                   for i, (s, d) in enumerate(tasks, 1))
    return f"# メモ\ntasks:\n{rows}summary:\n  status: active\n{tail}"


@unittest.skipUnless(AUDIT_DIR, "aiplc_status_audit.py が無い")
class CloseCandidatesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for k in ("AIPLC_REPO", "AIPLC_DB", "AIPLC_STATUS_AUDIT"):
            os.environ.pop(k, None)
        os.environ["AIPLC_REPO"] = str(self.root)
        self.addCleanup(self.forget)
        self.forget()
        shutil.copytree(AUDIT_DIR, self.root / ".claude/ai-plc-jev/scripts")
        (self.root / ".claude/db").mkdir()
        for p in cc.DB_DIR.glob("*.py"):
            shutil.copy(p, self.root / ".claude/db" / p.name)
        self.db = self.root / ".claude/db/ai_plc.db"
        con = sqlite3.connect(self.db)
        with contextlib.redirect_stdout(io.StringIO()):
            cc.load("init_db", cc.DB_DIR / "init_db.py").create_schema(con)
        con.execute(cc.load("project_lifecycle", cc.DB_DIR / "project_lifecycle.py").EVENT_SQL)
        con.commit()
        con.close()
        self.add("done", "L-9001", "終わった案件", backlog(("completed", "2026-11-01"), ("completed", "2026-11-02")))
        self.add("stale", "L-9002", "止まった案件", backlog(("completed", "2026-10-01"), ("pending", None)))
        self.add("listed", "L-9003", "進行中に載る案件", backlog(("pending", None)))
        self.add("empty", "L-9004", "始めていない案件", None)
        self.add("fresh", "L-9005", "動いている案件", backlog(("pending", None)), days=1)
        self.add("justdone", "L-9006", "今日終わった案件", backlog(("completed", None)), days=0)
        (self.root / "todo").mkdir()
        (self.root / "todo/todo.md").write_text(
            f"## 進行中の仕事\n- [ ] x\n  <!-- layer: {F}listed scope: L-9003 -->\n## 未再計画\n- y\n  <!-- layer: {F}stale -->\n",
            encoding="utf-8")

    @staticmethod
    def forget():
        for name in MODULES:  # 点検の道具は読み込んだときのリポジトリを覚えるので、テストごとに読み直す
            sys.modules.pop(name, None)

    def add(self, folder, sid, name, text, days=40, criteria=("一つ目が動く", "二つ目が動く"), parent=None):
        d = self.root / F / folder
        (d / "Documents").mkdir(parents=True)
        (d / "Documents/result.md").write_text("結果\n", encoding="utf-8")
        (d / "intent.yaml").write_text(intent(sid, name, criteria), encoding="utf-8")
        if text is not None:
            (d / "backlog.yaml").write_text(text, encoding="utf-8")
        at = time.mktime((TODAY - timedelta(days=days)).timetuple()) + 3600
        for p in d.glob("*.yaml"):
            os.utime(p, (at, at))
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO projects (scope_id, name, goal, status, parent_scope, top_page_url) VALUES (?,?,?,?,?,?)",
                    (sid, name, "", "active", parent, F + folder))
        con.commit()
        con.close()
        return d

    def test_quote_from_stdin_is_kept_as_written(self):
        words = "`echo X` と $(echo Y) は\nまだ要る"
        with mock.patch("sys.stdin", io.StringIO(words + "\n")):
            self.assertEqual(self.run_cli("keep", "--layer", F + "stale", "--quote", "-", "--yes")[0], 0)
        self.assertIn("「`echo X` と $(echo Y) は まだ要る」", (self.root / F / "stale/backlog.yaml").read_text(encoding="utf-8"))
        with mock.patch("sys.stdin", io.StringIO(" \n")):
            self.assertEqual(self.run_cli("keep", "--layer", F + "stale", "--quote", "-", "--yes")[0], 2)

    def run_cli(self, *args, today=TODAY):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cc.main([args[0], "--root", str(self.root), "--db", str(self.db), "--today", today.isoformat(), *args[1:]])
        return code, out.getvalue(), err.getvalue()

    def test_cancel_before_the_migration_tells_what_to_do(self):
        con = sqlite3.connect(self.db)
        con.execute("DROP TABLE project_lifecycle_events")
        con.commit()
        con.close()
        code, _, err = self.run_cli("cancel", "--layer", F + "stale", "--reason", "不要", "--quote", "中止", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("migrate", err)
        self.assertFalse((self.root / F / "stale/Documents/project-cancellation-decision.yaml").exists())

    def test_cancel_does_not_write_through_a_link(self):
        out = self.root / "outside"
        out.mkdir()
        docs = self.root / F / "stale/Documents"
        shutil.rmtree(docs)
        docs.symlink_to(out)
        self.assertEqual(self.run_cli("cancel", "--layer", F + "stale", "--reason", "不要", "--quote", "中止", "--yes")[0], 2)
        self.assertEqual(list(out.iterdir()), [])

    def test_cancel_with_a_broken_task_list_stops(self):
        p = self.root / F / "stale/backlog.yaml"
        at = p.stat().st_mtime
        p.write_text("tasks:\n- ただの文字\n- id: T1\n  status: pending\n", encoding="utf-8")
        os.utime(p, (at, at))
        self.assertEqual(self.run_cli("cancel", "--layer", F + "stale", "--reason", "不要", "--quote", "中止")[0], 2)

    def test_keep_changes_only_the_added_lines_in_a_crlf_file(self):
        p = self.root / F / "stale/backlog.yaml"
        at = p.stat().st_mtime
        before = p.read_bytes().replace(b"\n", b"\r\n")
        p.write_bytes(before)
        os.utime(p, (at, at))
        self.assertEqual(self.run_cli("keep", "--layer", F + "stale", "--quote", "続ける", "--yes")[0], 0)
        after = p.read_bytes()
        self.assertTrue(after.startswith(before) and len(after) > len(before))
        self.assertEqual(after.count(b"\n"), after.count(b"\r\n"))

    def test_append_log_keeps_line_ends_and_comments(self):
        entry = {"date": "2026-12-21", "entry": "続ける"}
        for text in ("a: 1\r\nrefactoring_log:\r\n- entry: x\r\nb: 2\r\n", "refactoring_log: []  # メモ\nb: 2\n", "a: 1\r\n",
                     "refactoring_log:  # メモ\nb: 2\n", "refactoring_log: null\n", "refactoring_log: NULL\n",
                     "refactoring_log: Null\n", "refactoring_log: {}\n"):
            new = cc.append_log(text, "refactoring_log", entry)
            self.assertEqual("\r\n" in text, "\n" not in new.replace("\r\n", ""), text)
            self.assertEqual("# メモ" in text, "# メモ" in new, text)
            self.assertIn("続ける", new)

    def ids(self, today=TODAY):
        return [r["scope_id"] for r in json.loads(self.run_cli("list", "--all", "--json", today=today)[1])["items"]]

    def read(self, folder, name):
        return (self.root / F / folder / name).read_text(encoding="utf-8")

    def status(self, sid):
        con = sqlite3.connect(self.db)
        try:
            return con.execute("SELECT status FROM projects WHERE scope_id=?", (sid,)).fetchone()[0]
        finally:
            con.close()

    def tree(self):
        return {str(p): p.read_bytes() for p in (self.root / "Flow").rglob("*") if p.is_file() and p.suffix != ".lock"}, self.db.read_bytes()

    def test_list_order_and_reasons(self):
        self.assertEqual(self.ids(), ["L-9001", "L-9002", "L-9004", "L-9003"])
        code, out, _ = self.run_cli("list", "--limit", "2")
        self.assertEqual(code, 0)
        self.assertIn("片づける候補 4件のうち 2件", out)
        self.assertIn("タスク2件が全部終わっているのに、閉じていない（40日前から更新が無い）。最後にタスクを終えたのは 2026-11-02", out)
        self.assertIn("40日前から更新が無い。残りのタスクは2件中1件", out)
        self.assertIn("残り: 仕事2", out)
        self.assertIn("タスクがまだ1つも無い", self.run_cli("list", "--all")[1])

    def test_without_yes_nothing_is_written(self):
        check = self.check()
        before = self.tree()
        for args in (("keep", "--layer", F + "stale", "--quote", "続ける"),
                     ("cancel", "--layer", F + "stale", "--reason", "やめる", "--quote", "中止"),
                     ("complete", "--layer", F + "done", "--check", check, "--quote", "完了")):
            code, out, err = self.run_cli(*args)
            self.assertEqual((code, err), (0, ""), args)
            self.assertTrue(out.startswith("予定: "))
        self.assertEqual(self.tree(), before)

    def test_keep(self):
        before = self.read("stale", "backlog.yaml")
        self.assertEqual(self.run_cli("keep", "--layer", F + "stale", "--quote", "来月: 再開する # まだ要る", "--yes")[0], 0)
        after = self.read("stale", "backlog.yaml")
        self.assertTrue(after.startswith(before))
        last = yaml.safe_load(after)["refactoring_log"][-1]
        self.assertEqual(last["date"], "2026-12-21")
        self.assertIn("本人「来月: 再開する # まだ要る」", last["entry"])
        self.assertEqual(last["tidy_keep_until"], "2027-01-20")
        self.assertNotIn("L-9002", self.ids())
        self.assertEqual(self.run_cli("keep", "--layer", F + "empty", "--quote", "続ける", "--yes")[0], 0)
        self.assertEqual(len(yaml.safe_load(self.read("empty", "intent.yaml"))["review_log"]), 1)
        self.assertNotIn("L-9004", self.ids())

    def test_append_log_shapes(self):
        entry = {"date": "2026-12-21", "entry": "x"}
        for text in ("a: 1\n", "a: 1", "refactoring_log: []\nb: 2\n", "refactoring_log:\nb: 2\n",
                     "refactoring_log:\n  - date: '1'\n    entry: |\n      長い\n\n      文\n\n# 次の節\nb: 2\n",
                     "refactoring_log:\n- date: '1'\n  entry: y\n# 末尾\n", "log: 1\nrefactoring_log:   # メモ\n- a\nb: [1]\n"):
            with self.subTest(text=text):
                new = yaml.safe_load(cc.append_log(text, "refactoring_log", entry))
                old = yaml.safe_load(text)
                self.assertEqual(new, {**old, "refactoring_log": (old.get("refactoring_log") or []) + [entry]})
        for bad in ("refactoring_log: 文字\n", "- a\n", "refactoring_log: [1, 2]\n"):
            with self.subTest(bad=bad), self.assertRaises(cc.Hold):
                cc.append_log(bad, "refactoring_log", entry)

    def test_cancel(self):
        code, out, err = self.run_cli("cancel", "--layer", F + "stale", "--reason", "目的が変わった", "--quote", "中止でよい", "--yes")
        self.assertEqual((code, err), (0, ""))
        it = yaml.safe_load(self.read("stale", "intent.yaml"))
        self.assertEqual((it["status"], it["cancellation"]["reason"], self.status("L-9002")), ("cancelled", "目的が変わった", "cancelled"))
        self.assertIn("中止でよい", it["cancellation"]["approval_ref"])
        self.assertEqual([t["status"] for t in yaml.safe_load(self.read("stale", "backlog.yaml"))["tasks"]], ["completed", "pending"])
        self.assertNotIn("L-9002", self.ids())

    def test_cancel_refused_leaves_nothing(self):
        before = self.tree()
        for args in ((F + "empty", "理由"), (F + "stale", " "), (F + "fresh", "理由")):
            self.assertEqual(self.run_cli("cancel", "--layer", args[0], "--reason", args[1], "--quote", "中止", "--yes")[0], 2)
        self.assertEqual(self.tree(), before)

    def check(self, results=("達成", "達成"), texts=("一つ目が動く", "二つ目が動く"), evidence="Documents/result.md#結果",
              where="done/Documents/completion_check.yaml"):
        p = self.root / F / where
        p.write_text(yaml.safe_dump({"criteria": [{"text": t, "result": r, "evidence": evidence} for t, r in zip(texts, results)]},
                                    allow_unicode=True), encoding="utf-8")
        return str(p)

    def complete(self, folder, check):
        return self.run_cli("complete", "--layer", F + folder, "--check", check, "--quote", "完了でよい", "--yes",
                            "--state-dir", str(self.root / "state"))

    def test_keep_lasts_30_days_for_finished_tasks_too(self):
        self.assertEqual(self.run_cli("keep", "--layer", F + "done", "--quote", "続ける", "--yes")[0], 0)
        p = self.root / F / "done/backlog.yaml"
        at = time.mktime(TODAY.timetuple())
        os.utime(p, (at, at))
        for days, shown in ((8, False), (30, False), (31, True)):
            self.assertEqual("L-9001" in self.ids(TODAY + timedelta(days=days)), shown, days)

    def test_running_recurring_task_is_not_a_candidate(self):
        weekly = "- id: T009\n  name: 週次\n  status: in_progress\n  recurrence: weekly\n  runs:\n  - date: '2026-11-01'\n"
        base = backlog(("completed", None))
        self.add("weekly", "L-9120", "週次のある案件", base.replace("summary:", weekly + "summary:"), days=20)
        self.assertNotIn("L-9120", self.ids())
        self.assertIn("L-9120", self.ids(TODAY + timedelta(days=15)))
        self.assertIn("繰り返しのタスクを含めて、35日前から", self.run_cli("list", "--all", today=TODAY + timedelta(days=15))[1])
        code, _, err = self.complete("weekly", self.check(where="weekly/Documents/c.yaml"))
        self.assertEqual(code, 2)
        self.assertIn("動いている運用タスク", err)
        self.add("retired", "L-9121", "週次を終えた案件",
                 base.replace("summary:", weekly + "  retired_at: '2026-11-02'\nsummary:"))
        self.assertIn("L-9121", self.ids())

    def test_complete(self):
        code, out, err = self.complete("done", self.check())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.status("L-9001"), "completed")
        self.assertIn("status: completed  # 残す", self.read("done", "intent.yaml"))
        b = yaml.safe_load(self.read("done", "backlog.yaml"))
        self.assertEqual(b["summary"]["status"], "completed")
        self.assertRegex(b["refactoring_log"][-1]["entry"],
                         r"成功条件2件の達成を確認し、本人が完了と決めた（本人「完了でよい」。確認の記録 Documents/completion_check.yaml・sha256 [0-9a-f]{16}）")
        self.assertNotIn("L-9001", self.ids())

    def test_complete_resumes_after_a_failure_at_any_step(self):
        for n, target in enumerate(("registry.projects", "intent", "backlog.summary")):
            with self.subTest(target=target):
                name, sid = f"half{n}", f"L-920{n}"
                self.add(name, sid, "途中で止まる案件", backlog(("completed", None)))
                check = self.check(where=name + "/Documents/c.yaml")
                audit = cc.load("aiplc_status_audit", self.root / ".claude/ai-plc-jev/scripts/aiplc_status_audit.py")
                real = audit.Target.apply

                def fail(tgt, s, ch, frm):
                    if ch["target"] == target:
                        raise sqlite3.OperationalError("database is locked")
                    return real(tgt, s, ch, frm)
                with mock.patch.object(audit.Target, "apply", fail):
                    code, _, err = self.complete(name, check)
                self.assertEqual(code, 3)
                self.assertIn("もう一度動かす", err)
                b = self.root / F / name / "backlog.yaml"
                good = b.read_text(encoding="utf-8")
                b.write_text(good.replace("summary:", "- id: T099\n  name: 後から\n  status: pending\nsummary:"), encoding="utf-8")
                self.assertEqual(self.complete(name, check)[0], 2)  # 止まっている間にタスクが増えたら、完了にしない
                b.write_text(good, encoding="utf-8")
                self.assertEqual(self.complete(name, check)[::2], (0, ""))
                self.assertEqual(self.status(sid), "completed")
                self.assertIn("status: completed", self.read(name, "intent.yaml"))
                data = yaml.safe_load(self.read(name, "backlog.yaml"))
                self.assertEqual(data["summary"]["status"], "completed")
                self.assertEqual(sum(x.get("tidy_decision") == "complete" for x in data["refactoring_log"]), 1)

    def test_changed_check_is_recorded_again(self):
        audit = cc.load("aiplc_status_audit", self.root / ".claude/ai-plc-jev/scripts/aiplc_status_audit.py")
        with mock.patch.object(audit, "run_apply", side_effect=lambda *a, **k: (0, [{"result": "applied" if a[4] else "would_apply"}])):
            for text in ("結果", "結果", "結果2"):
                check = self.check(evidence="Documents/result.md#" + text)
                self.assertEqual(self.complete("done", check)[0], 0)
        log = yaml.safe_load(self.read("done", "backlog.yaml"))["refactoring_log"]
        self.assertEqual(sum(x.get("tidy_decision") == "complete" for x in log), 2)

    def test_finished_children_are_recognised(self):
        subs = ("sublayers:\n- id: L-9140-SG1\n  status: active\n- id: SG2\n  path: sublayers/b\n  status: active\n"
                "- scope_id: L-9140-SG3\n  status: completed（2026-11-01）\n")
        d = self.add("p40", "L-9140", "親", backlog(("completed", None)) + subs)
        self.add("c40", "L-9140-SG1", "子", backlog(("completed", None)), parent="L-9140")
        con = sqlite3.connect(self.db)
        con.execute("UPDATE projects SET status='completed' WHERE scope_id='L-9140-SG1'")
        con.commit()
        con.close()
        for path, text in (("sublayers/b", "scope_id: L-9140-SG2\nstatus: completed\n"),
                           ("Production/fixtures/sublayers/x", "scope_id: L-FIX\nstatus: active\n"),
                           ("sublayers/b/Production/fixtures/y", "scope_id: L-FIX2\nstatus: active\n")):
            (d / path).mkdir(parents=True)
            (d / path / "intent.yaml").write_text(text, encoding="utf-8")
        self.assertEqual([r["open_children"] for r in json.loads(self.run_cli("list", "--all", "--json")[1])["items"]
                          if r["scope_id"] == "L-9140"], [[]])
        (d / "sublayers/b/intent.yaml").write_text("scope_id: L-9140-SG2\nstatus: completed_pending\n", encoding="utf-8")
        self.refused("p40", self.check(where="p40/Documents/c.yaml"))

    def test_cancel_after_keep(self):
        self.assertEqual(self.run_cli("keep", "--layer", F + "stale", "--quote", "続ける", "--yes")[0], 0)
        os.utime(self.root / F / "stale/backlog.yaml", (1_600_000_000, 1_600_000_000))
        self.assertEqual(self.run_cli("cancel", "--layer", F + "stale", "--reason", "やめる", "--quote", "やはり中止", "--yes")[0], 0)
        self.assertEqual(self.status("L-9002"), "cancelled")

    def refused(self, folder, check):
        before = self.tree()
        self.assertEqual(self.complete(folder, check)[0], 2, folder)
        self.assertEqual(self.tree(), before)

    def test_complete_is_refused(self):
        self.add("nocrit", "L-9007", "条件の無い案件", backlog(("completed", None)), criteria=())
        self.add("dropped", "L-9008", "取りやめのある案件", backlog(("completed", None), ("cancelled", None)))
        for folder in ("stale", "empty", "nocrit", "dropped"):
            with self.subTest(folder=folder):
                self.refused(folder, self.check(where=folder + "/Documents/c.yaml"))

    def test_complete_is_refused_with_open_children(self):
        self.add("p0", "L-9130", "親", backlog(("completed", None)))
        self.add("c0", "L-9130-SG1", "子", backlog(("pending", None)), days=1, parent="L-9130")
        cases = ["p0"]
        for n, st in enumerate(("in_progress", "deferred", "paused", ""), 1):
            text = backlog(("completed", None)) + f"sublayers:\n- scope_id: L-9003{n}-SG1\n" + (f"  status: {st}\n" if st else "")
            self.add(f"p{n}", f"L-9003{n}", "親", text)
            cases.append(f"p{n}")
        d = self.add("p9", "L-9139", "親", backlog(("completed", None)))
        (d / "sublayers/x").mkdir(parents=True)
        (d / "sublayers/x/intent.yaml").write_text(intent("L-9139-SG1", "子"), encoding="utf-8")
        for folder in cases + ["p9"]:
            with self.subTest(folder=folder):
                self.refused(folder, self.check(where=folder + "/Documents/c.yaml"))
        (d / "sublayers/x/intent.yaml").write_text("scope_id: L-9139-SG1\nstatus: completed\n", encoding="utf-8")
        self.assertEqual(self.complete("p9", self.check(where="p9/Documents/c.yaml"))[0], 0)

    def test_complete_needs_every_criterion_and_evidence(self):
        (self.root / F / "outside.md").write_text("x", encoding="utf-8")
        for kw in ({"results": ("達成", "一部")}, {"texts": ("一つ目が動く",), "results": ("達成",)},
                   {"texts": ("一つ目が動く", "別の条件")}, {"evidence": "Documents/none.md"}, {"evidence": ""},
                   {"evidence": "../outside.md"}, {"evidence": "intent.yaml"}, {"evidence": "Documents/completion_check.yaml"},
                   {"where": "c.yaml"}, {"where": "stale/Documents/c.yaml"}):
            with self.subTest(kw=kw):
                self.refused("done", self.check(**kw))

    def test_locked_db_and_pending_recovery(self):
        con = sqlite3.connect(self.db)
        con.execute("BEGIN IMMEDIATE")
        before = self.tree()[0]
        with mock.patch("sqlite3.connect", side_effect=lambda *a, _c=sqlite3.connect, **k: _c(*a, **{**k, "timeout": 0.05})):
            self.assertEqual(self.run_cli("cancel", "--layer", F + "stale", "--reason", "x", "--quote", "y", "--yes")[0], 2)
        con.rollback()
        con.close()
        self.assertEqual(self.tree()[0], before)
        (self.root / F / "stale/.project-lifecycle-journal.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.run_cli("keep", "--layer", F + "stale", "--quote", "続ける", "--yes")[0], 2)

    def test_installed_copy_without_options(self):
        skills = self.root / ".claude/skills"
        for name in ("ppm", "ppm-audit"):
            shutil.copytree(cc.HERE.parent / name, skills / name, ignore=shutil.ignore_patterns("tests"))
        tool = [sys.executable, "-B", str(skills / "ppm-audit/close_candidates.py")]
        env = {k: v for k, v in os.environ.items() if k != "AIPLC_REPO"}

        def run(*args):
            return subprocess.run([*tool, *args], cwd=self.root.parent, env=env, capture_output=True, text=True)
        p = run("list", "--json", "--all", "--today", TODAY.isoformat())
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertEqual(json.loads(p.stdout)["total"], 4)
        p = run("complete", "--layer", F + "done", "--check", self.check(), "--quote", "完了", "--yes", "--today", TODAY.isoformat())
        self.assertEqual((p.returncode, p.stderr, self.status("L-9001")), (0, "", "completed"))

    def test_without_the_audit_tool(self):
        shutil.rmtree(self.root / ".claude/ai-plc-jev")
        self.forget()
        code, out, err = self.run_cli("list")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--with-jev", err)

    def test_no_todo_list(self):
        (self.root / "todo/todo.md").unlink()
        self.assertEqual(len(self.ids()), 4)

    def test_cancelled_project_is_not_a_candidate(self):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE projects SET status='cancelled' WHERE scope_id IN ('L-9001', 'L-9002')")
        con.commit()
        con.close()
        self.assertEqual(self.ids(), ["L-9004", "L-9003"])
        self.refused("done", self.check())

    def test_recent_run_keeps_a_recurring_project_out(self):
        text = backlog(("completed", None)).replace(
            "summary:", "- id: T009\n  name: 週次\n  status: in_progress\n  recurrence: weekly\n  runs:\n  - date: 2026-12-10\nsummary:")
        self.add("ran", "L-9022", "先週も回した案件", text)
        self.assertNotIn("L-9022", self.ids())
        self.assertIn("L-9022", self.ids(TODAY + timedelta(days=19)))

    def test_criteria_written_as_mappings(self):
        self.assertEqual(cc.success_criteria({"goal": {"success_criteria": [{"id": "SC1", "criterion": "動く"}, " ", "速い"]}}),
                         ["動く", "速い"])


if __name__ == "__main__":
    unittest.main()
