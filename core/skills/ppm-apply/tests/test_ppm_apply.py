"""ppm_apply.py のテスト。一時フォルダと合成のデータだけを使う（題名・パス・ID は架空）。"""
import contextlib
import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ppm_apply as pa  # noqa: E402

NOW = "2026-01-15T09:00:00+09:00"
HOME = "docs/portfolio"
INDEX = f"{HOME}/index/2026-01-14_work_portfolio_index.md"

TODO = """# TODO

## 進行中の仕事

- [ ] 手順書の目次を決める

## 進行中の私生活

- [ ] 写真の棚を片づける（1/31 まで）
  <!-- layer: Flow/202601/2026-01-10/photo-shelf-cleanup scope: X-0110-6 -->

## 待ち／要確認
"""


def index_text(asof, extra=""):
    return ("# 全体像\n\n[ルール](<../rules/2026-01-14_work_portfolio_update_rules.md>)\n\n"
            f"**確認日時:** {asof}\n\n{extra}本文\n")


def digest(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.put(".ai-plc/config.yaml", f"portfolio:\n  dir: {HOME}\n")
        self.put(INDEX, index_text("2026-01-14T11:15:40+09:00"))
        self.put(f"{HOME}/rules/2026-01-14_work_portfolio_update_rules.md", "# ルール\n")
        self.put(f"{HOME}/decisions.md", "# 決めごと\n\n| 日付 | 決めたこと | 根拠 |\n| --- | --- | --- |\n")
        self.put("todo/todo.md", TODO)
        self.db = self.root / "reg.db"
        con = sqlite3.connect(self.db)
        con.executescript(
            "CREATE TABLE projects(scope_id);"
            "CREATE TABLE business_project_links(link_uid);"
            "CREATE TABLE programs(program_uid, display_name, display_group, state);"
            "CREATE TABLE business_projects(business_uid, display_name);"
            "CREATE TABLE program_memberships(program_uid, business_uid, target_kind, state);"
            "INSERT INTO programs VALUES('p1','HomeBox','private','active'),('p2','社内の改善','work','active');"
            "INSERT INTO business_projects VALUES('b1','庭の花の記録'),('b2','名札づくり');"
            "INSERT INTO program_memberships VALUES('p1','b1','business_project','confirmed'),"
            "('p2','b2','business_project','confirmed');")
        con.commit()
        con.close()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    @property
    def ctx(self):
        return pa.Ctx(self.root, str(self.db))

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pa.main(["--root", str(self.root), "--db", str(self.db), "--json", *args])
        return code, out.getvalue(), err.getvalue()

    def new(self, target, operation, body, now="2026-01-15T08:00:00+09:00"):
        f = self.put("body.md", body)
        return pa.cmd_new(self.ctx, SimpleNamespace(target=target, operation=operation, author="ppm-portfolio",
                                                    body_file=str(f), evidence=["会話"], now=now))

    def approval(self, decisions, private_ok=()):
        t = pa.cmd_template(self.ctx)
        t["entries"] = [e for e in t["entries"] if e["draft_id"] in decisions]
        for e in t["entries"]:
            e["decision"] = decisions[e["draft_id"]]
            e["private_ok"] = e["draft_id"] in private_ok
        t["approved_at"], t["owner_words"] = "2026-01-15T08:30:00+09:00", "採用します"
        return self.put("approval.json", json.dumps(t, ensure_ascii=False))

    def apply(self, approval, yes=True):
        return pa.cmd_apply(self.ctx, approval, yes, NOW)

    def meta(self, draft):
        return pa.read_draft(self.root / draft["path"])[0]


class TestSetting(Base):
    def test_unset_is_quiet_and_writes_nothing(self):
        body = self.put("body.md", "x\n")
        for text in (None, "ppm: {}\n", "portfolio: null\n", "portfolio: {}\n"):
            cfg = self.root / ".ai-plc/config.yaml"
            cfg.unlink(missing_ok=True)
            if text is not None:
                cfg.write_text(text, encoding="utf-8")
            before = digest(self.root)
            for args in (["latest"], ["list"], ["template"], ["apply", "--approval", "none.json", "--yes"],
                         ["new", "--target", "decisions", "--operation", "append", "--author", "a", "--body-file", str(body)]):
                code, out, _ = self.cli(*args)
                self.assertEqual((code, json.loads(out)["configured"]), (0, False), args)
                self.assertNotIn("手順書", out)
                self.assertNotIn("写真", out)
            self.assertEqual(digest(self.root), before)

    def test_bad_setting_stops(self):
        for text in ("portfolio: {dir: ../out}\n", "portfolio: {dir: /abs}\n", "portfolio: {dir: .}\n", "portfolio: {dir: 3}\n",
                     "portfolio: {dir: .claude/x}\n", "portfolio: [a]\n", "portfolio: {dir: [\n"):
            self.put(".ai-plc/config.yaml", text)
            code, out, _ = self.cli("latest")
            self.assertEqual(code, 2, text)
            self.assertIn("stopped", out)
            self.assertNotIn("ppm.portfolio", out)

    def test_first_use_without_folder_db_or_todo(self):
        self.put(".ai-plc/config.yaml", "portfolio: {dir: notes/overview}\n")
        (self.root / "todo/todo.md").unlink()
        self.db.unlink()
        code, out, _ = self.cli("latest")
        self.assertEqual((code, json.loads(out)), (0, {"index": None, "rules": None, "decisions": None}))
        d1 = self.new("decisions", "append", "- 2026-01-15: 週報は金曜に出す\n")
        d2 = self.new("index", "new_version", index_text("2026-01-15T08:00:00+09:00"), now="2026-01-15T08:01:00+09:00")
        res = self.apply(self.approval({d1["draft_id"]: "採用", d2["draft_id"]: "採用"}))
        self.assertTrue(res["written"])
        self.assertEqual(self.read("notes/overview/decisions.md"), "# 決めごと\n\n- 2026-01-15: 週報は金曜に出す\n")
        self.assertTrue((self.root / "notes/overview/index/2026-01-15_work_portfolio_index.md").is_file())

    def test_day_dir_setting_is_used(self):
        self.put(".ai-plc/config.yaml", f"portfolio: {{dir: {HOME}}}\nppm:\n  day_dir: 'log[a]/{{YYYY}}/{{MM}}-{{DD}}'\n")
        d = self.new("decisions", "append", "- x\n")
        self.assertTrue(d["path"].startswith("log[a]/2026/01-15/portfolio_drafts/"))
        self.assertEqual([x["draft_id"] for x in pa.cmd_list(self.ctx)], [d["draft_id"]])


class TestDrafts(Base):
    def test_new_places_draft_in_day_folder_and_not_canonical(self):
        before = digest(self.root / HOME)
        d = self.new("index", "new_version", index_text("2026-01-15T08:00:00+09:00"))
        self.assertTrue(d["path"].startswith("Flow/202601/2026-01-15/portfolio_drafts/"))
        self.assertEqual((self.meta(d)["base"], self.meta(d)["status"]), (INDEX, "未判定"))
        self.assertEqual(digest(self.root / HOME), before)

    def test_list_and_plan_do_not_write(self):
        d = self.new("decisions", "append", "| 2026-01-15 | 週報は金曜に出す | 会話 |\n")
        ap = self.approval({d["draft_id"]: "採用"})
        before = digest(self.root)
        out = pa.cmd_list(self.ctx)
        self.assertEqual([(x["draft_id"], x["fresh"]) for x in out], [(d["draft_id"], True)])
        self.assertEqual(pa.plan(self.ctx, pa.load_approval(ap), pa.now_local(NOW))[0]["action"], "append")
        self.assertFalse(self.apply(ap, yes=False)["written"])
        self.assertEqual(self.cli("apply", "--approval", str(ap), "--now", NOW)[0], 0)
        self.assertEqual(digest(self.root), before)

    def test_wrong_operation_for_target_refused(self):
        for target, op in (("decisions", "new_version"), ("index", "append")):
            with self.assertRaises(pa.Stop):
                self.new(target, op, "x\n")

    def test_new_warns_on_bad_index_asof(self):
        self.assertIn("warning", self.new("index", "new_version", "# 確認日時なし\n"))

    def test_list_marks_unreadable_md_and_ignores_json(self):
        d = self.new("decisions", "append", "| a | b | c |\n")
        folder = (self.root / d["path"]).parent
        (folder / "README.md").write_text("# メモ\n", encoding="utf-8")
        (folder / "approval-1.json").write_text("{}", encoding="utf-8")
        self.assertEqual(sorted(x["status"] for x in pa.cmd_list(self.ctx)), ["未判定", "読めない"])
        self.assertEqual([e["draft_id"] for e in pa.cmd_template(self.ctx)["entries"]], [d["draft_id"]])

    def test_show_marks_decided_draft_with_status_not_stale(self):
        base = {"draft_id": "d1", "target": "decisions", "operation": "append", "summary": "s", "private": []}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pa.show([dict(base, status="反映済み", fresh=False), dict(base, draft_id="d2", status="未判定", fresh=False)], False)
        first, second = buf.getvalue().splitlines()
        self.assertIn("（反映済み）", first)
        self.assertNotIn("作り直し", first)
        self.assertIn("作り直しが要る", second)


class TestApply(Base):
    def test_append_marks_applied_and_never_twice(self):
        d = self.new("decisions", "append", "| 2026-01-15 | 週報は金曜に出す | 会話 |\n")
        h = pa.read_draft(self.root / d["path"])[2]
        ap = self.approval({d["draft_id"]: "採用"})
        self.assertTrue(self.apply(ap)["written"])
        m = self.meta(d)
        self.assertEqual((m["status"], m["applied_to"]), ("反映済み", f"{HOME}/decisions.md"))
        self.assertTrue(m["applied_at"])
        self.assertEqual(h, pa.read_draft(self.root / d["path"])[2])  # 印を書いても中身の hash は同じ
        again = self.apply(ap)
        self.assertEqual((again["steps"][0]["action"], again["written"]), ("skip", False))
        self.assertEqual(self.read(f"{HOME}/decisions.md").count("週報は金曜"), 1)

    def test_new_version_index_keeps_old_and_v2_on_same_day(self):
        d1 = self.new("index", "new_version", index_text("2026-01-15T08:00:00+09:00"))
        res = self.apply(self.approval({d1["draft_id"]: "採用"}))
        self.assertEqual(res["steps"][0]["to"], f"{HOME}/index/2026-01-15_work_portfolio_index.md")
        self.assertTrue((self.root / INDEX).is_file())
        d2 = self.new("index", "new_version", index_text("2026-01-15T08:30:00+09:00"), now="2026-01-15T08:20:00+09:00")
        self.apply(self.approval({d2["draft_id"]: "採用"}))
        self.assertEqual(pa.latest_index(self.ctx).name, "2026-01-15_work_portfolio_index_v2.md")

    def test_version_gap_uses_max_plus_one(self):
        self.put(f"{HOME}/rules/2026-01-15_work_portfolio_update_rules_v3.md", "x\n")
        d = self.new("rules", "new_version", "# ルール\n")
        res = self.apply(self.approval({d["draft_id"]: "採用"}))
        self.assertEqual(res["steps"][0]["to"], f"{HOME}/rules/2026-01-15_work_portfolio_update_rules_v4.md")

    def test_reject_and_rewrite_candidate_leave_canonical(self):
        before = digest(self.root / HOME)
        d1 = self.new("decisions", "append", "| a | b | c |\n")
        d2 = self.new("index", "rewrite_candidate", "書き方を直したい\n", now="2026-01-15T08:01:00+09:00")
        res = self.apply(self.approval({d1["draft_id"]: "却下", d2["draft_id"]: "採用"}))
        self.assertEqual([s["action"] for s in res["steps"]], ["reject", "keep"])
        self.assertEqual((self.meta(d1)["status"], self.meta(d2)["status"]), ("却下", "未判定"))
        self.assertEqual(digest(self.root / HOME), before)

    def test_decisions_symlink_and_mode_are_kept(self):
        dec = self.root / HOME / "decisions.md"
        real = self.put("shared/decisions.md", dec.read_text(encoding="utf-8"))
        real.chmod(0o600)
        dec.unlink()
        dec.symlink_to(real)
        d = self.new("decisions", "append", "| a | b | c |\n")
        self.assertTrue(self.apply(self.approval({d["draft_id"]: "採用"}))["written"])
        self.assertTrue(dec.is_symlink())
        self.assertEqual(real.stat().st_mode & 0o777, 0o600)
        self.assertIn("| a | b | c |", real.read_text(encoding="utf-8"))

    def test_partial_failure_is_reported(self):
        d1 = self.new("decisions", "append", "| 1 | 1 | 1 |\n")
        d2 = self.new("index", "new_version", index_text("2026-01-15T08:00:00+09:00"), now="2026-01-15T08:01:00+09:00")
        ap = self.approval({d1["draft_id"]: "採用", d2["draft_id"]: "採用"})
        orig, calls = pa.set_status, []

        def boom(path, *a):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("disk")
            return orig(path, *a)
        pa.set_status = boom
        try:
            res = self.apply(ap)
        finally:
            pa.set_status = orig
        self.assertTrue(res["partial"])
        self.assertTrue([x for x in res["steps"] if x.get("failed")][0]["canonical_written"])
        self.assertIn("印が付いていない", res["message"])
        self.assertEqual([x["draft_id"] for x in res["steps"] if x.get("done")], [d1["draft_id"]])


class TestStops(Base):
    def stopped(self, ap, word):
        res = self.apply(ap)
        self.assertFalse(res["written"])
        self.assertIn(word, " ".join(s["reason"] or "" for s in res["steps"]))

    def test_draft_changed_after_approval(self):
        d = self.new("decisions", "append", "| a | b | c |\n")
        ap = self.approval({d["draft_id"]: "採用"})
        p = self.root / d["path"]
        p.write_text(p.read_text(encoding="utf-8").replace("| a |", "| A |"), encoding="utf-8")
        self.stopped(ap, "下書きの中身が変わった")

    def test_canonical_changed_after_draft(self):
        d = self.new("decisions", "append", "| a | b | c |\n")
        ap = self.approval({d["draft_id"]: "採用"})
        self.put(f"{HOME}/decisions.md", self.read(f"{HOME}/decisions.md") + "| 別 | の | 行 |\n")
        self.stopped(ap, "正本が変わった")
        self.assertNotIn("| a | b | c |", self.read(f"{HOME}/decisions.md"))

    def test_second_new_version_stops_after_first_applied(self):
        d1 = self.new("index", "new_version", index_text("2026-01-15T08:00:00+09:00"))
        d2 = self.new("index", "new_version", index_text("2026-01-15T08:10:00+09:00"), now="2026-01-15T08:05:00+09:00")
        self.stopped(self.approval({d1["draft_id"]: "採用", d2["draft_id"]: "採用"}), "2件ある")
        self.apply(self.approval({d1["draft_id"]: "採用"}))
        self.stopped(self.approval({d2["draft_id"]: "採用"}), "正本が変わった")

    def test_private_words_unless_explicit_ok(self):
        words = pa.private_words(self.ctx)
        for text in ("庭の花の記録を群に入れる", "X-0110-6 を見る", "写真の棚の件", "HomeBox の話",
                     "[x](<../Flow/202601/2026-01-10/photo-shelf-cleanup/backlog.yaml>)"):
            self.assertTrue(pa.private_hits(text, words), text)
        self.assertFalse(pa.private_hits("名札づくりと手順書の目次。X-0110-61", words))
        d = self.new("decisions", "append", "| x | 庭の花の記録を群に入れる | y |\n")
        self.stopped(self.approval({d["draft_id"]: "採用"}), "庭の花の記録")
        self.assertTrue(self.apply(self.approval({d["draft_id"]: "採用"}, private_ok={d["draft_id"]}))["written"])

    def test_private_words_follow_the_configured_section(self):
        self.put(".ai-plc/config.yaml", f"portfolio: {{dir: {HOME}}}\nppm:\n  todo:\n    path: lists/t.md\n"
                                        "    inflight_sections: [Doing, Home]\n    private_sections: [Home]\n")
        self.put("lists/t.md", "## Doing\n\n- [ ] 会議室の案内を直す\n\n## Home\n\n- [ ] 本棚の並べ替えをする\n")
        words = pa.private_words(self.ctx)
        self.assertIn("本棚の並べ替え", words)
        self.assertNotIn("会議室の案内", words)

    def test_private_words_from_general_rules_only(self):
        self.put("todo/todo.md", "## 進行中の仕事\n\n- [ ] 名札を並べる\n  <!-- layer: Flow/202601/2026-01-11/name-tag-sort scope: X-0111 -->\n"
                                 "- [ ] 会議室の案内を直す\n  <!-- layer: Flow/202601/2026-01-12/room-guide scope: X-0112 -->\n\n"
                                 "## 進行中の私生活\n\n- [ ] 町内の集まりの準備を進める\n- [ ] 朝の散歩の参加者（3人）\n")
        self.put("Flow/202601/2026-01-11/name-tag-sort/intent.yaml", "classification: {affiliation: private}\n")
        self.put("Flow/202601/2026-01-12/room-guide/intent.yaml", "classification: {affiliation: company}\n")
        con = sqlite3.connect(self.db)
        con.execute("ALTER TABLE business_projects ADD COLUMN visibility")
        con.execute("INSERT INTO business_projects VALUES('b3','花だんの配置','private')")   # どの Program にも入っていない
        con.commit()
        con.close()
        words = pa.private_words(self.ctx)
        for word in ("町内の集まりの準備", "朝の散歩の参加者", "名札を並べる", "X-0111", "花だんの配置", "庭の花の記録"):
            self.assertIn(word, words)
        for word in ("町内の集まり", "朝の散歩", "名札", "会議室の案内", "X-0112", "名札づくり"):
            self.assertNotIn(word, words)

    def test_index_without_single_asof_or_not_newer(self):
        d = self.new("index", "new_version", "# 確認日時なし\n")
        self.stopped(self.approval({d["draft_id"]: "採用"}), "確認日時")
        d2 = self.new("index", "new_version", index_text("2026-01-13T00:00:00+09:00"), now="2026-01-15T08:05:00+09:00")
        self.stopped(self.approval({d2["draft_id"]: "採用"}), "新しくない")

    def test_bad_version_name_and_same_asof_stop(self):
        self.put(f"{HOME}/index/2026-01-13_work_portfolio_index.md", index_text("2026-01-14T11:15:40+09:00"))
        with self.assertRaises(pa.Stop):
            pa.latest_index(self.ctx)
        self.put(f"{HOME}/rules/最新_work_portfolio_update_rules.md", "x\n")
        with self.assertRaises(pa.Stop):
            pa.latest_rules(self.ctx)

    def test_approval_requires_words_time_and_decision(self):
        d = self.new("decisions", "append", "| a | b | c |\n")
        t = self.put("a.json", json.dumps(pa.cmd_template(self.ctx), ensure_ascii=False))
        self.assertEqual(self.cli("apply", "--approval", str(t), "--yes", "--now", NOW)[0], 2)
        self.assertEqual(self.meta(d)["status"], "未判定")
        ap = self.approval({d["draft_id"]: "採用"})
        data = json.loads(ap.read_text(encoding="utf-8"))
        for bad in ({"approved_at": "きのう"}, {"owner_words": "  "}, {"approved_at": "2026-01-15T08:30:00"}, {"entries": ["x"]}):
            ap.write_text(json.dumps(dict(data, **bad), ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(pa.Stop):
                pa.load_approval(ap)
        ap.write_text(json.dumps(dict(data, approved_at="2026-01-15T07:00:00+09:00"), ensure_ascii=False), encoding="utf-8")
        self.stopped(ap, "承認した時刻")
        for text in ("{", "[]"):
            ap.write_text(text, encoding="utf-8")
            code, out, _ = self.cli("plan", "--approval", str(ap))
            self.assertEqual(code, 2)
            self.assertIn("stopped", out)

    def test_rules_mismatch_gives_warning_not_stop(self):
        self.put(INDEX, self.read(INDEX).replace("../rules/2026-01-14", "../rules/2026-01-10"))
        d = self.new("rules", "new_version", "# ルール2\n")
        steps = pa.plan(self.ctx, pa.load_approval(self.approval({d["draft_id"]: "採用"})), pa.now_local(NOW))
        self.assertEqual(steps[0]["action"], "new_version")
        self.assertIn("warning", steps[0])


if __name__ == "__main__":
    unittest.main()
