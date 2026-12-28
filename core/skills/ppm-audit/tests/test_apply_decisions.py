"""画面での選択を保存する cases.py と、反映する apply_decisions.py のテスト。一時の DB と案件だけを使う。

    python3 -m unittest discover -s core/skills/ppm-audit/tests

「決めること」の画面（experimental/decision-inbox/）とステータス点検の道具が無い環境では飛ばす。
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_decisions as ad
import test_close_candidates as base

TODAY, F = base.TODAY, base.F
cc = ad.cc
INBOX = next((d for d in (base.REPO / "experimental/decision-inbox", base.REPO / ".claude/db/decision_inbox") if (d / "cases.py").is_file()), None)
if INBOX:
    with mock.patch.dict(os.environ, {"AIPLC_DECISION_INBOX": str(INBOX)}):
        ad.connect(base.REPO)
cases = ad.cases
WBS = """wbs:
- id: W1
  deliverable: 比較の表
  exit_criteria: 3つを比べている
  owner: ai
  status: pending_acceptance
  evidence_refs:
  - Documents/result.md
- id: W2
  deliverable: まとめ
  exit_criteria: 1枚で読める
  status: pending_acceptance  # 残す
  evidence_refs: [Documents/result.md, Documents/data.bin]
- id: W3
  deliverable: 途中のもの
  status: pending_acceptance
  evidence_refs: []
"""
TASKS = """tasks:
- {id: T001, wbs_id: W1, name: 比べる, type: analysis, status: completed, completed_at: '2026-12-20'}
- {id: T002, wbs_id: W2, name: まとめる, status: completed, completed_at: '2026-12-14T10:00'}
- {id: T003, wbs_id: W3, name: 済み, status: completed, completed_at: '2026-12-20'}
- {id: T004, wbs_id: W3, name: 残り, status: pending}
refactoring_log:
- date: '2026-12-01'
  entry: はじめ
"""


@unittest.skipUnless(base.AUDIT_DIR and INBOX, "ステータス点検の道具か「決めること」の画面が無い")
class ApplyTests(base.CloseCandidatesTests):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"AIPLC_INBOX_STATE": str(self.root / "state"), "AIPLC_DECISION_INBOX": str(INBOX)})
        p.start()
        self.addCleanup(p.stop)
        self.root = self.root.resolve()
        p = mock.patch.object(cases.inbox, "ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.box = self.add("review", "L-9009", "確認を待つ案件", TASKS, days=0)
        (self.box / "Sheets").mkdir()
        (self.box / "Sheets/wbs.yaml").write_text(WBS, encoding="utf-8")
        (self.box / "Documents/data.bin").write_bytes(b"x")

    def snap(self):
        found, rest, broken = cases.reviews(self.root, TODAY)
        items = json.loads(self.run_cli("list", "--all", "--json")[1])["items"]
        return {"at": cases.inbox.now(), "reviews": found, "rest": rest, "broken": broken, "problem": None,
                "stalled": [dict(r, id=cases.item_id("s", r["layer"]), kind="stalled", case=r["name"], scope=r["scope_id"]) for r in items]}

    def seen(self, s, item):
        return cases.targets(s)[item][1].get("digest")

    def rid(self, row="W1"):
        return cases.item_id("r", F + "review", row)

    def sid(self, folder):
        return cases.item_id("s", F + folder)

    def pick(self, item, choice, reason="", ok=True):
        s = self.snap()
        got, message = cases.choose(s, [{"id": item, "choice": choice, "reason": reason, "seen": self.seen(s, item)}])
        self.assertEqual(got, ok, message)
        return cases.latest()[item]["key"] if ok else message

    def run_ad(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ad.main([args[0], "--root", str(self.root), "--db", str(self.db), "--today", TODAY.isoformat(), *args[1:]])
        return code, out.getvalue() + err.getvalue()

    def go(self, key, code=0):
        got, text = self.run_ad("apply", "--key", key, "--yes")
        self.assertEqual(got, code, text)
        return next(c for c in cases.records() if c["key"] == key)["result"]

    def read(self, name, folder="review"):
        return yaml.safe_load((self.root / F / folder / name).read_text(encoding="utf-8"))

    # ---- 一覧 ----
    def test_only_recent_finished_rows_of_active_cases_are_listed(self):
        s = self.snap()
        self.assertEqual([[r["row"] for r in i["rows"]] for i in s["reviews"]], [["W1", "W2"]])
        self.assertEqual([(r["count"], r["path"]) for r in s["rest"]], [(1, F + "review/Sheets/wbs.yaml")])
        self.assertEqual([d["open"] for d in s["reviews"][0]["rows"][1]["docs"]], [True, False])
        found, rest, _ = cases.reviews(self.root, date(2026, 12, 22))  # W2 は8日前になる
        self.assertEqual(([r["row"] for r in found[0]["rows"]], rest[0]["count"]), (["W1"], 2))
        p = self.box / "intent.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("status: active", "status: completed"), encoding="utf-8")
        self.assertEqual(cases.reviews(self.root, TODAY)[0], [])

    def test_files_outside_the_repository_are_not_opened(self):
        for ref in ("../../../../../../etc/hosts", "/etc/hosts", ".hidden/a.md", ""):
            self.assertIsNone(cases.inside(self.root, self.box, ref))

    # ---- 選択 ----
    def test_reason_is_required_and_one_choice_at_a_time(self):
        self.assertIn("理由", self.pick(self.rid(), "return", " ", ok=False))
        self.assertIn("理由", self.pick(self.sid("stale"), "cancel", ok=False))
        self.pick(self.rid(), "close", ok=False)
        self.pick(self.sid("done"), "close", ok=False)  # 確認の前に、いきなり完了にはできない
        key = self.pick(self.rid(), "accept")
        self.pick(self.rid(), "return", "やっぱり", ok=False)
        self.assertTrue(cases.undo(key)[0])
        self.assertFalse(cases.undo(key)[0])
        self.assertEqual(ad.pending(), [])
        self.assertEqual(self.pick(self.rid(), "return", "数字が古い").split(".")[1], "2")

    def test_nothing_is_saved_when_one_of_the_picks_is_wrong(self):
        ok, _ = cases.choose(self.snap(), [
            {"id": self.rid(), "choice": "accept", "seen": self.seen(self.snap(), self.rid())}, {"id": self.rid("W2"), "choice": "return"}])
        self.assertFalse(ok)
        self.assertEqual(cases.records(), [])
        for bad in (None, [], [1], [{"id": "x", "choice": "accept"}], [{"id": self.rid(), "choice": "accept"}] * 2):
            self.assertFalse(cases.choose(self.snap(), bad)[0])

    # ---- 反映 ----
    def test_accept(self):
        key = self.pick(self.rid("W2"), "accept")
        self.assertEqual(self.run_ad("apply", "--key", key)[0], 0)  # 予定だけなら書かない
        self.assertEqual((self.box / "Sheets/wbs.yaml").read_text(encoding="utf-8"), WBS)
        self.assertEqual(self.go(key)["state"], "applied")
        self.assertIn("status: accepted  # 残す", (self.box / "Sheets/wbs.yaml").read_text(encoding="utf-8"))
        self.assertEqual([r["status"] for r in self.read("Sheets/wbs.yaml")["wbs"]], ["pending_acceptance", "accepted", "pending_acceptance"])
        self.assertIn("「受け取る」", self.read("backlog.yaml")["refactoring_log"][-1]["entry"])
        self.assertEqual(self.run_ad("apply", "--key", key, "--yes")[0], 2)  # 2回は反映しない

    def test_return_makes_a_task_with_the_reason(self):
        result = self.go(self.pick(self.rid(), "return", "数字が古い\n直して"))
        t = self.read("backlog.yaml")["tasks"][-1]
        self.assertEqual((t["id"], t["wbs_id"], t["status"], t["priority"], t["type"]), ("T005", "W1", "pending", "P0", "analysis"))
        self.assertIn("数字が古い\n直して", t["description"])
        self.assertEqual(result["task"], "T005")
        self.assertEqual(self.read("Sheets/wbs.yaml")["wbs"][0]["status"], "planned")

    def test_changed_deliverable_is_not_accepted(self):
        key = self.pick(self.rid(), "accept")
        (self.box / "Documents/result.md").write_text("別の中身\n", encoding="utf-8")
        self.assertIn("中身が変わりました", self.go(key, 2)["message"])
        self.assertEqual((self.box / "Sheets/wbs.yaml").read_text(encoding="utf-8"), WBS)
        board = cases.board(self.snap())
        self.assertEqual(board["reviews"][0]["rows"][0]["last"]["state"], "failed")
        self.pick(self.rid(), "accept")  # 新しい中身で、もう一度決められる

    def rename_case(self, folder, sid):
        p = self.root / F / folder / "intent.yaml"
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        p.write_text(yaml.safe_dump(dict(d, scope_id=sid), allow_unicode=True, sort_keys=False), encoding="utf-8")
        return p, p.read_text(encoding="utf-8")

    def test_another_case_in_the_same_folder_is_not_touched(self):
        for folder, item, choice in (("stale", self.sid("stale"), "keep"), ("listed", self.sid("listed"), "cancel"), ("review", self.rid(), "accept"),
                                     ("review", self.rid("W2"), "return")):
            with self.subTest(choice=choice):
                key = self.pick(item, choice, "理由")
                old = self.root / F / folder / "intent.yaml"
                before = old.read_text(encoding="utf-8")
                p, text = self.rename_case(folder, "L-9099")
                files = {x: x.read_bytes() for x in p.parent.rglob("*") if x.is_file()}
                self.assertEqual(self.run_ad("apply", "--key", key)[0], 2)  # 予定の確認でも分かる
                self.assertIn("別の案件", self.go(key, 2)["message"])
                self.assertEqual({x: x.read_bytes() for x in p.parent.rglob("*") if x.is_file()}, files)
                p.write_text(before, encoding="utf-8")

    def test_check_of_another_case_in_the_same_folder_is_refused(self):
        key = self.pick(self.sid("done"), "complete")
        path = self.root / "check.yaml"
        path.write_text(yaml.safe_dump({"criteria": [{"text": t, "result": "達成", "evidence": "Documents/result.md"} for t in ("一つ目が動く", "二つ目が動く")]},
                                       allow_unicode=True), encoding="utf-8")
        self.rename_case("done", "L-9099")
        code, text = self.run_ad("checked", "--key", key, "--check", str(path))
        self.assertEqual(code, 2)
        self.assertIn("別の案件", text)

    def test_rework_of_another_case_is_not_listed(self):
        self.go(self.pick(self.rid(), "return", "数字を直して"))
        self.rename_case("review", "L-9099")
        self.assertNotIn("終わっていないやり直し", self.run_ad("start")[1])

    def test_choices_of_another_project_are_not_listed(self):
        self.pick(self.rid(), "accept")
        with tempfile.TemporaryDirectory() as other, contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                self.assertEqual(ad.main(["list", "--root", other]), 0)
            finally:
                cases.inbox.ROOT = self.root
        self.assertIn("待っている選択は無い", out.getvalue())

    def test_wbs_written_by_hand(self):
        for text in ("wbs:\n- status: pending_acceptance\n  id: W1\n- id: W2\n  status: planned\n",
                     "wbs:\n- {id: W1, status: pending_acceptance}  # 残す\n- {id: W2, status: planned}\n",
                     "wbs:\n  - id: 'W1'  # 表\n    status: \"pending_acceptance\"  # 残す\n  - id: W2\n    status: planned\n"):
            with self.subTest(text=text):
                new = ad.set_status(text, "W1", "accepted")
                self.assertEqual([r["status"] for r in yaml.safe_load(new)["wbs"]], ["accepted", "planned"])
                self.assertEqual(new.count("#"), text.count("#"))
        shared = "x: &s pending_acceptance\nwbs:\n- {id: W1, status: *s}\n- {id: W2, status: *s}\n"
        with self.assertRaises(cc.Hold):
            ad.set_status(shared, "W1", "accepted")  # ほかの行まで変わる

    def test_keep_and_cancel(self):
        self.go(self.pick(self.sid("stale"), "keep"))
        self.assertIn("「続ける」", self.read("backlog.yaml", "stale")["refactoring_log"][-1]["entry"])
        self.go(self.pick(self.sid("listed"), "cancel", "もう要らない"))
        d = self.read("Documents/project-cancellation-decision.yaml", "listed")
        self.assertIn("もう要らない", d["reason"])
        self.assertIn("画面での本人の回答", d["approval_ref"])
        self.assertEqual(self.read("intent.yaml", "listed")["status"], "cancelled")

    def test_complete_needs_the_check_and_a_second_choice(self):
        first = self.pick(self.sid("done"), "complete")
        self.assertEqual(self.run_ad("apply", "--key", first, "--yes")[0], 2)
        self.assertEqual(self.read("intent.yaml", "done")["status"], "active")
        path = self.root / "check.yaml"
        rows = [{"text": t, "result": "達成", "evidence": "Documents/result.md"} for t in ("一つ目が動く", "二つ目が動く")]
        path.write_text(yaml.safe_dump({"criteria": [rows[0], dict(rows[1], result="未達")]}, allow_unicode=True), encoding="utf-8")
        self.assertEqual(self.run_ad("checked", "--key", first, "--check", str(path))[0], 2)
        path.write_text(yaml.safe_dump({"criteria": rows}, allow_unicode=True), encoding="utf-8")
        self.assertEqual(self.run_ad("checked", "--key", first, "--check", str(path))[0], 0)
        self.assertEqual(self.read("intent.yaml", "done")["status"], "active")
        self.assertFalse((self.root / F / "done/Documents/completion_check.yaml").exists())
        item = next(i for i in cases.board(self.snap())["stalled"] if i["scope_id"] == "L-9001")
        self.assertEqual((item["last"]["state"], len(item["last"]["criteria"])), ("confirm", 2))
        self.go(self.pick(self.sid("done"), "close"))
        self.assertEqual(self.read("intent.yaml", "done")["status"], "completed")
        self.assertEqual(len(self.read("Documents/completion_check.yaml", "done")["criteria"]), 2)

    def test_fail_shows_the_reason(self):
        key = self.pick(self.sid("done"), "complete")
        self.run_ad("fail", "--key", key, "--reason", "成功条件2の証拠が無い")
        item = next(i for i in cases.board(self.snap())["stalled"] if i["scope_id"] == "L-9001")
        self.assertEqual((item["last"]["state"], item["last"]["message"]), ("failed", "成功条件2の証拠が無い"))

    def test_content_changed_before_choosing_is_refused(self):
        old = self.seen(self.snap(), self.rid())
        (self.box / "Documents/result.md").write_text("別\n", encoding="utf-8")
        ok, message = cases.choose(self.snap(), [{"id": self.rid(), "choice": "accept", "seen": old}])
        self.assertTrue(not ok and "変わりました" in message)

    def test_evidence_changed_after_the_check_is_not_closed(self):
        key = self.pick(self.sid("done"), "complete")
        path = self.root / "check.yaml"
        path.write_text(yaml.safe_dump({"criteria": [{"text": t, "result": "達成", "evidence": "Documents/result.md"} for t in ("一つ目が動く", "二つ目が動く")]},
                                       allow_unicode=True), encoding="utf-8")
        self.run_ad("checked", "--key", key, "--check", str(path))
        key = self.pick(self.sid("done"), "close")
        (self.root / F / "done/Documents/result.md").write_text("", encoding="utf-8")
        self.assertIn("証拠の成果物が変わりました", self.go(key, 2)["message"])
        self.assertEqual(self.read("intent.yaml", "done")["status"], "active")

    def test_crash_in_the_middle_is_continued(self):
        key, real, n = self.pick(self.rid(), "return", "直して"), cc.write, []

        def crash(path, *a):
            n.append(path)
            if len(n) == 2:
                raise KeyboardInterrupt
            real(path, *a)
        with mock.patch.object(cc, "write", crash), self.assertRaises(KeyboardInterrupt):
            self.run_ad("apply", "--key", key, "--yes")
        self.assertIn("途中で止まっている", cases.undo(key)[1])
        self.assertIn("続き", self.run_ad("apply", "--key", key)[1])
        self.assertEqual(self.go(key)["task"], "T005")
        self.assertEqual([t["id"] for t in self.read("backlog.yaml")["tasks"]], ["T001", "T002", "T003", "T004", "T005"])
        self.assertEqual(self.read("Sheets/wbs.yaml")["wbs"][0]["status"], "planned")

    def test_second_file_failing_puts_the_first_back(self):
        key, real, text = self.pick(self.rid(), "return", "直して"), cc.write, (self.box / "backlog.yaml").read_text(encoding="utf-8")

        def write(path, *a):
            if path.name == "wbs.yaml":
                raise cc.Hold("wbs.yaml が途中で書き換えられた")
            real(path, *a)
        with mock.patch.object(cc, "write", write):
            self.assertEqual(self.go(key, 2)["state"], "failed")
        self.assertEqual((self.box / "backlog.yaml").read_text(encoding="utf-8"), text)
        self.pick(self.rid(), "return", "直して")

    def test_crash_before_the_result_is_kept_as_done(self):
        key = self.pick(self.sid("stale"), "keep")
        with mock.patch.object(cases, "finish", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_ad("apply", "--key", key, "--yes")
        self.assertIn("待っている選択は無い", self.run_ad("start")[1])
        self.assertIn("続けると記録", cases.latest()[self.sid("stale")]["result"]["message"])


    def test_setup_failure_leaves_a_reason(self):
        key = self.pick(self.sid("stale"), "keep")
        with mock.patch.object(cc, "Env", side_effect=cc.Hold("道具が無い")):
            self.assertEqual(self.run_ad("apply", "--key", key, "--yes")[0], 3)
        self.assertIn("道具が無い", cases.history()[0]["message"])

    def test_crash_followed_by_another_change_says_so(self):
        key = self.pick(self.sid("stale"), "keep")
        with mock.patch.object(cc, "keep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_ad("apply", "--key", key, "--yes")
        p = self.root / F / "stale/backlog.yaml"
        p.write_text(p.read_text(encoding="utf-8") + "# x\n", encoding="utf-8")
        self.assertIn("途中で止まりました", self.go(key, 2)["message"])


    def test_closed_case_and_unexpected_errors_leave_a_reason(self):
        key, other = self.pick(self.rid(), "return", "直して"), self.pick(self.rid("W2"), "accept")
        p = self.box / "intent.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("status: active", "status: cancelled"), encoding="utf-8")
        self.assertIn("閉じたか止まりました", self.go(key, 2)["message"])
        with mock.patch.object(ad, "review", side_effect=TypeError("x")):
            self.assertIn("予想していない理由", self.go(other, 2)["message"])

    def test_missing_evidence_is_not_accepted(self):
        (self.box / "Documents/data.bin").unlink()
        self.assertIn("見つかりません", self.go(self.pick(self.rid("W2"), "accept"), 2)["message"])


    def test_rework_is_listed_until_done_and_its_reason_goes_away(self):
        key = self.pick(self.rid(), "return", "数字を直して")
        self.assertEqual(self.run_ad("rework-note", "--key", key, "--reason", "x")[0], 2)  # まだ反映していない
        self.go(key)
        self.assertIn("終わっていないやり直し 1件", self.run_ad("start")[1])
        self.assertEqual(self.run_ad("rework-note", "--key", key, "--reason", "会話で頼んでください")[0], 0)
        said = lambda: cases.history({"rework": cases.rework(self.root)})[0]["message"]  # noqa: E731
        self.assertIn("会話で頼んでください", said())
        b = self.box / "backlog.yaml"
        d = yaml.safe_load(b.read_text(encoding="utf-8"))
        d["tasks"][-1]["status"] = "completed"
        b.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False), encoding="utf-8")
        self.assertNotIn("終わっていないやり直し", self.run_ad("start")[1])
        self.assertTrue(said().endswith("直し終わりました。"), said())

    def test_written_files_are_shown_and_git_is_not_used(self):
        key = self.pick(self.rid(), "accept")
        with mock.patch("subprocess.Popen", side_effect=AssertionError("外のコマンドを呼んだ")):
            code, text = self.run_ad("apply", "--key", key, "--yes")
        self.assertEqual(code, 0, text)
        self.assertEqual([x.strip() for x in text.split("書いたファイル:\n")[1].splitlines()], [F + "review/backlog.yaml", F + "review/Sheets/wbs.yaml"])

    def test_deliverables_do_not_need_the_audit_tool(self):
        key = self.pick(self.rid(), "accept")
        with mock.patch.object(cc, "Env", side_effect=cc.Hold("道具が無い")):
            self.assertEqual(self.go(key)["state"], "applied")

    def test_without_the_screen_it_ends_quietly(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("AIPLC_DECISION_INBOX")
            code, text = self.run_ad("start")
        self.assertEqual(code, 0)
        self.assertIn("入れていない", text)

    def test_undo_is_refused_while_applying(self):
        key = self.pick(self.rid(), "accept")
        with cases.lock() as got:
            self.assertTrue(got)
            self.assertFalse(cases.undo(key)[0])
        self.assertTrue(cases.undo(key)[0])

    def test_start_records_the_time(self):
        self.pick(self.rid(), "accept")
        self.assertIn("待っている選択 1件", self.run_ad("start")[1])
        self.assertTrue(cases.board(self.snap())["reflected_at"])


for name in [n for n in dir(base.CloseCandidatesTests) if n.startswith("test_")]:
    setattr(ApplyTests, name, None)  # 土台のテストは、元のファイルで動かす

if __name__ == "__main__":
    unittest.main()
