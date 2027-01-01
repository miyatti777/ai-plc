"""intake.py のテスト。案件・会議・名前は全部架空。一時フォルダの中だけで動く。"""
import json
import os
import subprocess
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import intake  # noqa: E402
import meetings_store as ms  # noqa: E402


def make_db(path: Path, root: Path | None = None):
    con = sqlite3.connect(path)
    con.executescript(("""
    CREATE TABLE projects(id INTEGER PRIMARY KEY, scope_id TEXT UNIQUE, name TEXT, goal TEXT, status TEXT, top_page_url TEXT);
    CREATE TABLE programs(program_uid TEXT PRIMARY KEY, display_name TEXT, read_domain TEXT);
    CREATE TABLE business_projects(business_uid TEXT PRIMARY KEY, display_name TEXT, purpose TEXT, state TEXT);
    CREATE TABLE business_project_links(project_id INTEGER, business_uid TEXT, relation_type TEXT, state TEXT);
    CREATE TABLE program_memberships(project_id INTEGER, business_uid TEXT, program_uid TEXT, target_kind TEXT, state TEXT);
    INSERT INTO programs VALUES('prg_work','仕事','work'),('prg_priv','くらし','private');
    INSERT INTO projects VALUES(1,'DEMO-1','Hidamari の来店予約を増やす','Hidamari の OKR と仮説を見直す','active','Flow/2026/d/hidamari-q4');
    INSERT INTO projects VALUES(2,'DEMO-2','AOBA 当番表 の試行','青葉商店街の 当番表','active','Flow/2026/d/aoba-toban');
    INSERT INTO projects VALUES(3,'DEMO-3','家計の見直し','貯金目標','active','Flow/2026/d/kakei');
    INSERT INTO projects VALUES(4,'DEMO-4','所属なしの案件','Hidamari のデモ動画','active','Flow/2026/d/nomember');
    INSERT INTO projects VALUES(5,'DEMO-5','Minatofm の朝の番組を準備する','Minatofm の朝の番組の台本と順番を決める','active','__ROOT__/Flow/2026/d/minatofm');
    INSERT INTO program_memberships VALUES(5,NULL,'prg_work','aiplc_project','confirmed');
    INSERT INTO business_projects VALUES('bpr_hidamari','Hidamariプロダクト開発','Hidamari を作る','active');
    INSERT INTO business_project_links VALUES(1,'bpr_hidamari','primary','confirmed');
    INSERT INTO program_memberships VALUES(NULL,'bpr_hidamari','prg_work','business_project','confirmed');
    INSERT INTO program_memberships VALUES(2,NULL,'prg_work','aiplc_project','confirmed');
    INSERT INTO program_memberships VALUES(3,NULL,'prg_priv','aiplc_project','confirmed');
    """).replace('__ROOT__', str(root or '')))
    con.commit(); con.close()


def make_layer(root: Path, rel: str, scope: str, program_uid: str | None, read_domain: str | None):
    d = root / rel
    d.mkdir(parents=True)
    intent = {"scope_id": scope, "status": "active"}
    if program_uid:
        intent["membership"] = {"program_uid": program_uid, "read_domain": read_domain}
    (d / "intent.yaml").write_text(json.dumps(intent, ensure_ascii=False), encoding="utf-8")
    return d


TACTIQ = """Transcript delivered by [Tactiq.io](https://tactiq.io/r/gd) - get it

[View the full transcript](https://app.tactiq.io/api/2/u/m/r/ABCdef123456)

Date: Friday, Sep 11, 26

Speaker A: Hidamari の Q4 OKR の仮説を確認したい。
Speaker B: 展示の反応を OKR に入れる。
"""


class Base(unittest.TestCase):
    def setUp(self):
        days = intake.HISTORY_DAYS
        self.addCleanup(setattr, intake, "HISTORY_DAYS", days)
        intake.HISTORY_DAYS = 36500   # 見本の会議の日付が古くなっても落ちないように
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".ai-plc").mkdir()
        (self.root / "todo").mkdir()
        (self.root / "todo" / "todo.md").write_text("## 進行中の仕事\n\n- [ ] Hidamari の来店予約\n  <!-- layer: Flow/2026/d/hidamari-q4 scope: DEMO-1 -->\n", encoding="utf-8")
        self.db = self.root / "test.db"; make_db(self.db, self.root)  # DEMO-5 は絶対パスの top_page_url
        self.work = make_layer(self.root, "Flow/2026/d/hidamari-q4", "DEMO-1", "prg_work", "work")
        self.priv = make_layer(self.root, "Flow/2026/d/kakei", "DEMO-3", "prg_priv", "private")
        self.nomem = make_layer(self.root, "Flow/2026/d/nomember", "DEMO-4", None, None)
        make_layer(self.root, "Flow/2026/d/aoba-toban", "DEMO-2", "prg_work", "work")
        make_layer(self.root, "Flow/2026/d/minatofm", "DEMO-5", "prg_work", "work")
        self.cfg = ms.load_config(self.root)

    def tearDown(self):
        self.tmp.cleanup()


class IntakeTest(Base):
    def test_classify(self):
        self.assertEqual(intake.classify("Hidamari の最初の業務候補を決める :30", False)["kind"], "task")
        self.assertEqual(intake.classify(TACTIQ, False)["kind"], "context")
        self.assertEqual(intake.classify("x", True)["kind"], "context")

    def test_candidates_max3_and_reasons(self):
        out = intake.candidates(self.root, TACTIQ, self.db, cfg=self.cfg)
        self.assertTrue(out["none_option"])
        self.assertLessEqual(len(out["candidates"]), 3)
        self.assertEqual(out["candidates"][0]["scope_id"], "DEMO-1")
        self.assertTrue(any("TODO の一覧" in r for r in out["candidates"][0]["reasons"]))
        self.assertNotIn("DEMO-3", [c["scope_id"] for c in out["candidates"]])  # private の Layer は company の候補に出ない

    def test_private_source_only_private_layers(self):
        out = intake.candidates(self.root, "家計 の 貯金目標 と Hidamari", self.db, source_vis="private", cfg=self.cfg)
        self.assertEqual([c["scope_id"] for c in out["candidates"]], ["DEMO-3"])

    def test_no_program_no_hint_not_in_private(self):
        out = intake.candidates(self.root, "Hidamari のデモ動画を作る", self.db, source_vis="private", cfg=self.cfg)
        self.assertNotIn("DEMO-4", [c["scope_id"] for c in out["candidates"]])  # 推せない案件は private の文脈に出ない

    def test_draft_writes_nothing_in_layer(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        self.assertEqual(meta["item_id"], "ABCdef123456")
        self.assertEqual(meta["meeting_date"], "2026-09-11")
        self.assertFalse((self.work / "Documents").exists())
        self.assertTrue((self.root / ".ai-plc/inbound_drafts" / f"{meta['draft_id']}.md").exists())

    def test_apply_then_duplicate(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        res = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        self.assertTrue(res["ok"]); self.assertEqual(res["body"], "full")
        p = self.root / res["path"]
        text = p.read_text(encoding="utf-8")
        self.assertIn("item_id: ABCdef123456", text)
        self.assertNotIn("tactiq.io", text)  # URL を書かない
        self.assertTrue((self.work / "Documents/meetings/index.md").exists())
        # 2回目は書かない
        res2 = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        self.assertEqual(res2["error"], "ALREADY_APPLIED")
        meta2 = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        res3 = intake.apply(self.root, meta2["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        self.assertEqual(res3["action"], "skip")
        self.assertEqual(len(list((self.work / "Documents/meetings").glob("2026-*.md"))), 1)
        rows, bad = ms.ledger_rows(self.root)
        self.assertEqual(bad, 0); self.assertEqual(rows[0]["state"], "imported")

    def test_company_to_private_layer_refused(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        res = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/kakei", "owner", "OK", self.db, self.cfg)
        self.assertEqual(res["error"], "VISIBILITY")

    def test_private_source_to_work_layer_refused_and_held(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", "private", "personal", None, self.db, self.cfg)
        res = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        self.assertEqual(res["error"], "VISIBILITY")
        res2 = intake.apply(self.root, meta["draft_id"], None, "owner", "OK", self.db, self.cfg)
        self.assertEqual(res2["error"], "HELD_PRIVATE")
        res3 = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/kakei", "owner", "OK", self.db, self.cfg)
        self.assertTrue(res3["ok"]); self.assertEqual(res3["body"], "header_only")
        self.assertIn("本文は元の情報源にあります", (self.root / res3["path"]).read_text(encoding="utf-8"))

    def test_no_membership_header_only_then_fill(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        res = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/nomember", "owner", "OK", self.db, self.cfg)
        self.assertTrue(res["ok"]); self.assertEqual(res["body"], "header_only")
        # membership が付いたら同じファイルに本文が入る
        (self.nomem / "intent.yaml").write_text(json.dumps({"scope_id": "DEMO-4", "membership": {"program_uid": "prg_work", "read_domain": "work"}}), encoding="utf-8")
        meta2 = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        res2 = intake.apply(self.root, meta2["draft_id"], "Flow/2026/d/nomember", "owner", "OK", self.db, self.cfg)
        self.assertEqual(res2["action"], "replace_body")
        self.assertEqual(len(list((self.nomem / "Documents/meetings").glob("2026-*.md"))), 1)
        self.assertIn("Speaker A", (self.root / res2["path"]).read_text(encoding="utf-8"))

    def test_intake_when_no_layer(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        res = intake.apply(self.root, meta["draft_id"], None, "owner", "どれでもない", self.db, self.cfg)
        self.assertTrue(res["ok"]); self.assertIn("Flow/202609/2026-09-11/intake/", res["path"])

    def test_config_missing_is_note_not_error(self):
        self.assertTrue(any("設定なし" in n for n in self.cfg["notes"]))
        (self.root / ".ai-plc/inbound_sources.yaml").write_text("version: 2\n", encoding="utf-8")
        self.assertTrue(any("version" in n for n in ms.load_config(self.root)["notes"]))

    def test_config_private_source_wins_over_cli(self):
        (self.root / ".ai-plc/inbound_sources.yaml").write_text(
            "version: 1\nsources:\n  - id: personal-meetings\n    kind: local_folder\n    visibility: private\n    account_binding: personal\n    location: {path: x}\n", encoding="utf-8")
        cfg = ms.load_config(self.root)
        meta = intake.draft(self.root, TACTIQ, None, "personal-meetings", "company", "company-main", None, self.db, cfg)
        self.assertEqual(meta["visibility"], "private"); self.assertEqual(meta["account_binding"], "personal")
        res = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, cfg)
        self.assertEqual(res["error"], "VISIBILITY")

    def test_todo_only_inflight_sections(self):
        (self.root / "todo" / "todo.md").write_text(
            "## 進行中の仕事\n\n- [ ] A\n  <!-- layer: Flow/a scope: L-A -->\n\n## 未再計画（旧案件）\n\n- B\n  <!-- layer: Flow/b scope: L-B -->\n", encoding="utf-8")
        self.assertEqual(intake.todo_layers(self.root), {"Flow/a"})

    def test_unrelated_text_gives_no_candidates(self):
        out = intake.candidates(self.root, "今日の会議の資料を確認して共有する。次回の対応を検討。", self.db, cfg=self.cfg)
        self.assertEqual(out["candidates"], [])

    def test_registry_mismatch_stops(self):
        (self.priv / "intent.yaml").write_text(json.dumps({"scope_id": "DEMO-3", "membership": {"program_uid": "prg_priv", "read_domain": "work"}}), encoding="utf-8")
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        res = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/kakei", "owner", "OK", self.db, self.cfg)
        self.assertEqual(res["error"], "MEMBERSHIP_MISMATCH")

    def test_parent_mismatch_stops_and_is_not_a_candidate(self):
        for parent, child in (("private", "work"), ("work", "private")):
            for source_vis in ("company", "private"):
                with self.subTest(parent=parent, child=child, source=source_vis):
                    (self.root / "Flow/2026/d/intent.yaml").write_text(
                        json.dumps({"scope_id": "DEMO-UP", "membership": {"read_domain": parent}}), encoding="utf-8")
                    (self.nomem / "intent.yaml").write_text(
                        json.dumps({"scope_id": "DEMO-4", "membership": {"read_domain": child}}), encoding="utf-8")
                    out = intake.candidates(self.root, "Hidamari のデモ動画を作る", self.db, source_vis=source_vis, cfg=self.cfg)
                    self.assertNotIn("DEMO-4", [c["scope_id"] for c in out["candidates"]])
                    meta = intake.draft(self.root, TACTIQ, None, "manual", source_vis, "main", None, self.db, self.cfg)
                    res = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/nomember", "owner", "OK", self.db, self.cfg)
                    self.assertEqual(res["error"], "MEMBERSHIP_MISMATCH", res)
                    self.assertFalse((self.nomem / "Documents").exists())

    def test_same_draft_two_layers_and_relative_ledger_paths(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        r1 = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        r2 = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/aoba-toban", "owner", "両方に", self.db, self.cfg)
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertEqual(intake.apply(self.root, meta["draft_id"], "Flow/2026/d/aoba-toban", "owner", "OK", self.db, self.cfg)["error"], "ALREADY_APPLIED")
        rows, _ = ms.ledger_rows(self.root)
        for r in rows:
            for t in r.get("targets", []):
                self.assertFalse(str(t["path"]).startswith("/"), t)

    def test_layer_outside_flow_refused(self):
        outside = make_layer(self.root, "elsewhere/x", "DEMO-X", "prg_work", "work")
        meta = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        self.assertEqual(intake.apply(self.root, meta["draft_id"], "elsewhere/x", "owner", "OK", self.db, self.cfg)["error"], "LAYER_OUTSIDE")
        self.assertEqual(intake.apply(self.root, meta["draft_id"], "../outside", "owner", "OK", self.db, self.cfg)["error"], "LAYER_OUTSIDE")

    def test_name_collision_gets_suffix_and_ledger_note(self):
        self.cfg["sources"]["other-src"] = {"id": "other-src", "visibility": "company"}
        t2 = TACTIQ.replace("Speaker B", "Speaker C")  # 同じ id・違う内容・別の情報源
        m1 = intake.draft(self.root, TACTIQ, None, "manual", "company", "company-main", None, self.db, self.cfg)
        m2 = intake.draft(self.root, t2, None, "other-src", "company", "company-main", None, self.db, self.cfg)
        intake.apply(self.root, m1["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        r = intake.apply(self.root, m2["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        self.assertTrue(r["ok"]); self.assertTrue(r["path"].endswith("-2.md"))
        rows, _ = ms.ledger_rows(self.root)
        self.assertTrue(any(x.get("error_code") == "name_collision" for x in rows))

    # --- 公開範囲を確かめられないときは止める ---
    def _config(self, text):
        (self.root / ".ai-plc/inbound_sources.yaml").write_text(text, encoding="utf-8")
        return ms.load_config(self.root)

    def test_numeric_source_id_keeps_private(self):
        cfg = self._config("version: 1\nsources:\n  - {id: 2026, kind: drive_connector, visibility: private, enabled: true}\n")
        meta = intake.draft(self.root, TACTIQ, None, "2026", None, None, None, self.db, cfg)
        self.assertEqual(meta["visibility"], "private")
        self.assertEqual(meta["account_binding"], "unknown")
        r = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, cfg)
        self.assertFalse(r["ok"])
        self.assertFalse((self.work / "Documents").exists())

    def test_unknown_duplicate_or_unreadable_source_stops(self):
        one = "version: 1\nsources:\n  - {id: my-private, visibility: private}\n"
        cases = [(one, "my_private", "SOURCE_UNKNOWN"),
                 (one + "  - {id: my-private, visibility: company}\n", "my-private", "SOURCE_UNKNOWN"),
                 ("version: 1\nsources: [\n", "my-private", "CONFIG_UNREADABLE"), ("version: 1\nsources: [\n", "manual", "CONFIG_UNREADABLE"),
                 ("version: 9\n", "manual", "CONFIG_UNREADABLE")]
        good = intake.draft(self.root, TACTIQ, None, "manual", None, None, None, self.db, self.cfg)
        for text, source, error in cases:
            cfg = self._config(text)
            with self.subTest(source=source, error=error):
                out = intake.draft(self.root, TACTIQ, None, source, "company", None, None, self.db, cfg)
                self.assertEqual((out["ok"], out["error"]), (False, error))
                self.assertEqual(len(list((self.root / ".ai-plc/inbound_drafts").glob("*.json"))), 1)
                if error == "CONFIG_UNREADABLE":
                    self.assertEqual(intake.apply(self.root, good["draft_id"], "Flow/2026/d/hidamari-q4", "o", "OK", self.db, cfg)["error"], error)
                p = subprocess.run([sys.executable, "-B", str(HERE / "intake.py"), "--root", str(self.root), "--db", str(self.db),
                                    "candidates", "--text", TACTIQ, "--source", source], capture_output=True, text=True)
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertNotIn("candidates", json.loads(p.stdout))
        self.assertFalse((self.work / "Documents").exists())

    def test_source_turned_private_after_draft_stops(self):
        cfg = self._config("version: 1\nsources:\n  - {id: box, visibility: company}\n")
        meta = intake.draft(self.root, TACTIQ, None, "box", None, None, None, self.db, cfg)
        for text, error in (("  - {id: box, visibility: private}\n", "VISIBILITY_CHANGED"), ("  - {id: other}\n", "SOURCE_UNKNOWN")):
            cfg = self._config("version: 1\nsources:\n" + text)
            for layer in ("Flow/2026/d/hidamari-q4", None):
                self.assertEqual(intake.apply(self.root, meta["draft_id"], layer, "o", "OK", self.db, cfg)["error"], error)
        self.assertFalse((self.work / "Documents").exists())

    def test_date_argument_and_bold_date_line(self):
        d = lambda text, **kw: intake.draft(self.root, text, None, "manual", None, None, "会議", self.db, self.cfg, **kw)
        self.assertEqual(d("**Date:** Tuesday, Dec 29, 26\n\n本文\n")["meeting_date"], "2026-12-29")
        self.assertEqual(d("本文だけ\n", date_arg="2026-12-28")["meeting_date"], "2026-12-28")
        self.assertEqual(d("本文だけ\n", date_arg="2026-02-30")["error"], "DATE_INVALID")

    def test_same_file_name_in_two_folders_is_two_meetings(self):
        for body in ("会議アルファの話\n", "会議ベータの話\n"):
            m = intake.draft(self.root, body, "memo.md", "manual", None, None, None, self.db, self.cfg)
            self.assertTrue(intake.apply(self.root, m["draft_id"], "Flow/2026/d/hidamari-q4", "o", "OK", self.db, self.cfg)["ok"])
        self.assertNotIn("古い版", (self.work / "Documents/meetings/index.md").read_text(encoding="utf-8"))

    def test_same_second_drafts_do_not_overwrite(self):
        ids = {intake.draft(self.root, TACTIQ, None, "manual", None, None, t, self.db, self.cfg)["draft_id"] for t in ("甲", "乙", "丙")}
        self.assertEqual(len(ids), 3)
        for i in ids:
            intake.load_draft(self.root, i)

    def test_target_subdir_with_parent_falls_back_like_plc_meeting(self):
        intent = json.loads((self.work / "intent.yaml").read_text(encoding="utf-8"))
        intent["inbound"] = {"target_subdir": "Documents/../secret"}
        (self.work / "intent.yaml").write_text(json.dumps(intent), encoding="utf-8")
        m = intake.draft(self.root, TACTIQ, None, "manual", None, None, None, self.db, self.cfg)
        r = intake.apply(self.root, m["draft_id"], "Flow/2026/d/hidamari-q4", "o", "OK", self.db, self.cfg)
        self.assertIn("/Documents/meetings/", r["path"]); self.assertFalse((self.work / "secret").exists())

    def test_short_task_list_is_asked_and_bad_input_exits_2(self):
        self.assertEqual(intake.classify("牛乳を買う\n資料を印刷する\n山田さんに電話する", False)["kind"], "unsure")
        base = [sys.executable, "-B", str(HERE / "intake.py"), "--root", str(self.root), "--db", str(self.db)]
        self.assertEqual(subprocess.run(base + ["draft", "--file", str(self.root / "no.md")], capture_output=True).returncode, 2)
        m = intake.draft(self.root, TACTIQ, None, "manual", None, None, None, self.db, self.cfg)
        (self.root / ".ai-plc/inbound_drafts" / (m["draft_id"] + ".json")).write_text("{}")
        self.assertEqual(intake.apply(self.root, m["draft_id"], None, "o", "OK", self.db, self.cfg)["error"], "DRAFT_NOT_FOUND")
        self.assertIsNone(intake.title_key(20261))   # 台帳の題名が数字でも落ちない

    def test_title_strips_url_and_index_escapes_pipe(self):
        text = "https://example.com/x | 件名\n\n本文1\n本文2\n"
        meta = intake.draft(self.root, text, None, "manual", "company", "company-main", None, self.db, self.cfg)
        self.assertNotIn("http", meta["title"])
        r = intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "owner", "OK", self.db, self.cfg)
        self.assertTrue(r["ok"])
        self.assertIn("\\|", (self.work / "Documents/meetings/index.md").read_text(encoding="utf-8"))

    def test_classify_unsure(self):
        self.assertEqual(intake.classify("Date: Friday, Sep 11, 26", False)["kind"], "unsure")

    def test_title_proper_noun_brings_minatofm_layer(self):
        # 本文は Hidamari の一般語ばかりで Minatofm は題名にしか無い
        body = "Date: Monday, Sep 07, 26\n\n" + "\n".join(f"Speaker A: Hidamari のスキルの状態をプロダクトの本番で確認する。実行の仕組を経由して改善する。{i}" for i in range(40))
        out = intake.candidates(self.root, body, self.db, cfg=self.cfg, title="minatofmに向けた準備-1")
        ids = [c["scope_id"] for c in out["candidates"]]
        self.assertIn("DEMO-5", ids)
        c = next(c for c in out["candidates"] if c["scope_id"] == "DEMO-5")
        self.assertTrue(c["title_hit"]); self.assertTrue(any("題名" in r for r in c["reasons"]))
        self.assertLessEqual(len(out["candidates"]), 3)

    def test_coverage_not_frequency(self):
        # 1語を200回くり返した本文より、別々の語が3つ当たる本文の方が点が高い
        one = intake.candidates(self.root, "Date: x\n\nHidamari " * 200, self.db, cfg=self.cfg)
        three = intake.candidates(self.root, "Date: x\n\nHidamari の OKR と仮説", self.db, cfg=self.cfg)
        s1 = next(c["score"] for c in one["candidates"] if c["scope_id"] == "DEMO-1")
        s3 = next(c["score"] for c in three["candidates"] if c["scope_id"] == "DEMO-1")
        self.assertGreater(s3, s1)

    def test_no_title_means_no_title_weight(self):
        body = "Date: Monday, Sep 07, 26\n\nCreated by: Someone\n\nSpeaker A: Hidamari の相談\n"
        out = intake.candidates(self.root, body, self.db, cfg=self.cfg)
        self.assertEqual(out["title_tokens"], [])
        self.assertFalse(any(c["title_hit"] for c in out["candidates"]))
        self.assertTrue(any("題名が無い" in n for n in out["notes"]))

    def test_long_goal_not_favoured(self):
        # Goal が長いだけの案件（一般語を多く含む）が、題名も一致語も少ない案件に勝たない
        con = sqlite3.connect(self.db)
        words = ["項目" + c for c in "甲乙丙丁戊己庚辛壬癸"] + ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet", "kilo", "lima", "mike", "november", "oscar", "papa", "quebec", "romeo", "sierra", "tango"]
        con.execute("INSERT INTO projects VALUES(6,'DEMO-6','長い案件','" + " ".join(words) + " Hidamari の OKR','active','Flow/2026/d/long')")
        con.execute("INSERT INTO program_memberships VALUES(6,NULL,'prg_work','aiplc_project','confirmed')")
        con.commit(); con.close()
        out = intake.candidates(self.root, "Date: x\n\nHidamari の OKR と仮説", self.db, cfg=self.cfg)
        ids = [c["scope_id"] for c in out["candidates"]]
        self.assertEqual(ids[0], "DEMO-1"); self.assertNotIn("DEMO-6", ids[:1])
        # DEMO-6 は 30 語超の Goal で hidamari・okr の2語が当たるが、平方根で割られて DEMO-1 に負ける
        s6 = next((c["score"] for c in out["candidates"] if c["scope_id"] == "DEMO-6"), 0)
        s1 = next(c["score"] for c in out["candidates"] if c["scope_id"] == "DEMO-1")
        self.assertGreater(s1, s6)

    def test_draft_title_skips_meta_lines_and_relative_dotdot_rejected(self):
        meta = intake.draft(self.root, "Date: Monday, Sep 07, 26\n\nCreated by: Someone\n\nSpeaker A: 本題の最初の行\n", None, "manual", "company", "company-main", None, self.db, self.cfg)
        self.assertNotIn("Created by", meta["title"]); self.assertIn("本題", meta["title"])
        self.assertIsNone(intake._norm_layer(self.root, "Flow/../Stock/x"))
        self.assertIsNone(intake._norm_layer(self.root, "/etc/passwd"))
        self.assertEqual(intake._norm_layer(self.root, str(self.root / "Flow/2026/d/hidamari-q4")), "Flow/2026/d/hidamari-q4")

    def test_header_forbids_url_and_path(self):
        rec = ms.MeetingRecord(source="s", item_id="x", account_binding="https://evil", meeting_date="", title="t", visibility="company", content_sha256="h", imported_by="t")
        with self.assertRaises(ValueError):
            ms.render(rec, "body")


class RoutingTest(Base):
    """履歴の別枠・AI の足した案件・新規立ち上げ。"""

    # 話題が複数ある定例。題名は案件の語に当たらず、本文の一般語は別の案件（AOBA）に多く当たる
    MIXED = "Date: Thursday, Nov 26, 26\n\n" + "\n".join(
        f"Speaker A: 青葉商店街の 当番表の試行の話。ヒダマリの位置づけをチームにどう伝えるかも議論する。{i}" for i in range(20))

    def _import_to(self, layer, text=None, title="売り場づくり定例（5A）"):
        meta = intake.draft(self.root, text or self.MIXED, None, "manual", "company", "company-main", title, self.db, self.cfg)
        return intake.apply(self.root, meta["draft_id"], layer, "owner", "この案件に", self.db, self.cfg)

    def test_title_key(self):
        self.assertEqual(intake.title_key("売り場づくり定例（5A）"), intake.title_key("売り場づくり定例 (5C)"))
        self.assertEqual(intake.title_key("[週次] Harbor Platform"), intake.title_key("Harbor Platform"))
        self.assertNotEqual(intake.title_key("売り場づくり定例"), intake.title_key("売り場づくり定例初回の準備"))
        for g in ["Meeting Transcription", "untitled", "定例", "MTG", "ab", None, "", "1on1 A / B", "Ken 1on1", "週次定例", "Weekly Sync"]:
            self.assertIsNone(intake.title_key(g), g)

    def test_title_key_title_variants(self):
        # 題名の形の違い（plc-meeting の行は曜日と日付つき。clean_title は先頭の [ を落とす）
        k = intake.title_key
        self.assertEqual(k("Weekly Notes Friday, Sep 11, 26"), k("Weekly Notes Friday, Oct 02, 26"))
        self.assertEqual(k("Weekly Notes Friday, Sep 11, 26"), k("Weekly Notes"))
        self.assertEqual(k(ms.clean_title("[週次] Harbor Platform Tuesday, Sep 08, 26")), k("[週次] Harbor Platform"))
        self.assertEqual(k("週次] Harbor Platform Tuesday, Sep 08, 26"), "harborplatform")
        self.assertEqual(k("2026-11-26 売り場づくり定例（5A）"), k("売り場づくり定例（5C） 2026-12-03"))
        self.assertNotEqual(k("Hidamari Daily Scrum Tuesday, Sep 08, 26"), k("Weekly Notes Friday, Sep 11, 26"))

    def test_first_time_tool_alone_misses_then_ai_add_brings_it(self):
        out = intake.candidates(self.root, self.MIXED, self.db, cfg=self.cfg, title="売り場づくり定例（5A）", shortlist=10)
        self.assertEqual(out["candidates"][0]["scope_id"], "DEMO-2")          # 語の一致だけでは AOBA が先頭
        self.assertTrue(all(c["via"] == "match" for c in out["candidates"]))
        self.assertIn("shortlist", out)
        out = intake.candidates(self.root, self.MIXED, self.db, cfg=self.cfg, title="売り場づくり定例（5A）",
                                add=[("DEMO-1", "後半が Hidamari の位置づけの議論")])
        c = out["candidates"][0]
        self.assertEqual((c["scope_id"], c["via"]), ("DEMO-1", "ai"))
        self.assertIn("AI が本文から: 後半が Hidamari の位置づけの議論", c["reasons"][0])
        self.assertLessEqual(len(out["candidates"]), 3)

    def test_history_brings_same_title_meeting_first(self):
        self.assertTrue(self._import_to("Flow/2026/d/hidamari-q4")["ok"])
        nxt = self.MIXED.replace("Nov 26", "Dec 03").replace("話。", "続きの話。")
        out = intake.candidates(self.root, nxt, self.db, cfg=self.cfg, title="売り場づくり定例（5C）")
        c = out["candidates"][0]
        self.assertEqual((c["scope_id"], c["via"]), ("DEMO-1", "history"))
        self.assertIn("前に同じ題名の会議をこの案件に入れた（1 回", c["reasons"][0])
        # 別の題名には効かない
        out = intake.candidates(self.root, nxt, self.db, cfg=self.cfg, title="営業定例")
        self.assertTrue(all(c["via"] != "history" for c in out["candidates"]))

    def test_history_counts_and_generic_title_ignored(self):
        self._import_to("Flow/2026/d/hidamari-q4", title="Meeting Transcription")
        out = intake.candidates(self.root, self.MIXED + "x", self.db, cfg=self.cfg, title="Meeting Transcription")
        self.assertTrue(all(c["via"] != "history" for c in out["candidates"]))

    def test_history_and_add_respect_visibility(self):
        # private の案件（DEMO-3）は company の文脈では、履歴でも AI の追加でも出ない
        ms.ledger_append(self.root, {"provider": "manual", "item_id": "X1", "title": "家計の相談", "meeting_date": "2026-11-01",
                                     "state": "imported", "targets": [{"layer": "DEMO-3", "path": "x"}]})
        out = intake.candidates(self.root, self.MIXED, self.db, cfg=self.cfg, title="家計の相談",
                                add=[("DEMO-3", "家計の話"), ("DEMO-9999", "無い案件"), ("DEMO-1", "")])
        ids = [c["scope_id"] for c in out["candidates"]]
        self.assertNotIn("DEMO-3", ids); self.assertNotIn("DEMO-9999", ids)
        self.assertTrue(all(c["via"] == "match" for c in out["candidates"]))
        self.assertEqual(sum("3 件は候補にできない" in n for n in out["notes"]), 1)   # 履歴の DEMO-3・追加の DEMO-3 と DEMO-9999
        self.assertFalse(any("DEMO-3" in n for n in out["notes"]))                    # private の案件の名前は出さない
        self.assertEqual(sum("理由が無い" in n for n in out["notes"]), 1)

    def test_skipped_rows_are_not_history(self):
        ms.ledger_append(self.root, {"provider": "manual", "item_id": "X2", "title": "売り場づくり定例", "meeting_date": "2026-11-01",
                                     "state": "skipped_duplicate", "targets": [{"layer": "DEMO-2", "path": None}]})
        out = intake.candidates(self.root, self.MIXED, self.db, cfg=self.cfg, title="売り場づくり定例（5A）")
        self.assertTrue(all(c["via"] != "history" for c in out["candidates"]))

    def test_max3_with_history_and_adds(self):
        self._import_to("Flow/2026/d/hidamari-q4")
        out = intake.candidates(self.root, self.MIXED + "y", self.db, cfg=self.cfg, title="売り場づくり定例（5A）",
                                add=[("DEMO-2", "AOBA の話"), ("DEMO-4", "デモの話"), ("DEMO-5", "番組の話")])
        self.assertEqual(len(out["candidates"]), 3)
        self.assertEqual([c["via"] for c in out["candidates"]], ["history", "ai", "ai"])

    def test_draft_keeps_ai_add_and_writes_nothing(self):
        meta = intake.draft(self.root, self.MIXED, None, "manual", "company", "company-main", "売り場づくり定例（5A）", self.db, self.cfg,
                            add=[("DEMO-1", "Hidamari の議論")])
        self.assertEqual(meta["candidates"][0]["via"], "ai")
        self.assertTrue(meta["new_project_option"])
        self.assertFalse((self.work / "Documents").exists())
        self.assertFalse((self.root / "Flow" / "202611").exists())

    def test_new_project_goes_to_intake_and_returns_start_prompt(self):
        meta = intake.draft(self.root, self.MIXED, None, "manual", "company", "company-main", "新しい相談", self.db, self.cfg)
        self.assertFalse((self.root / "Flow" / "202611").exists())            # 選ぶまで何も書かれない
        res = intake.apply(self.root, meta["draft_id"], None, "owner", "新規で立てる", self.db, self.cfg,
                           new_project="問い合わせ対応の  新規事業を検証する")
        self.assertTrue(res["ok"])
        self.assertIn("Flow/202611/2026-11-26/intake/", res["path"])
        self.assertEqual(res["start_prompt"], f"/01-collection を実行してください / Goal: 問い合わせ対応の 新規事業を検証する / 材料: {res['path']}")
        self.assertEqual(len(list((self.root / "Flow").glob("*/*/*/intent.yaml"))), 5)   # 案件は作らない（元の5つのまま）

    def test_new_project_guards(self):
        meta = intake.draft(self.root, self.MIXED, None, "manual", "company", "company-main", "新しい相談", self.db, self.cfg)
        self.assertEqual(intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "o", "q", self.db, self.cfg, new_project="x")["error"], "NEW_PROJECT_WITH_LAYER")
        self.assertEqual(intake.apply(self.root, meta["draft_id"], None, "o", "q", self.db, self.cfg, new_project="  ")["error"], "NEW_PROJECT_EMPTY")
        pm_ = intake.draft(self.root, self.MIXED + "p", None, "manual", "private", "private-main", "私の相談", self.db, self.cfg)
        self.assertFalse(pm_["new_project_option"])
        self.assertEqual(intake.apply(self.root, pm_["draft_id"], None, "o", "q", self.db, self.cfg, new_project="x")["error"], "NEW_PROJECT_PRIVATE")
        # Layer に入れた後は新規立ち上げに使えない
        self.assertTrue(intake.apply(self.root, meta["draft_id"], "Flow/2026/d/hidamari-q4", "o", "q", self.db, self.cfg)["ok"])
        self.assertEqual(intake.apply(self.root, meta["draft_id"], None, "o", "q", self.db, self.cfg, new_project="x")["error"], "ALREADY_APPLIED")

    def test_new_project_same_meeting_twice_and_goal_separator(self):
        m1 = intake.draft(self.root, self.MIXED, None, "manual", "company", "company-main", "新しい相談", self.db, self.cfg)
        r1 = intake.apply(self.root, m1["draft_id"], None, "o", "q", self.db, self.cfg, new_project="A / Goal: B")
        self.assertIn("Goal: A／Goal: B / 材料:", r1["start_prompt"])
        m2 = intake.draft(self.root, self.MIXED, None, "manual", "company", "company-main", "新しい相談", self.db, self.cfg)
        r2 = intake.apply(self.root, m2["draft_id"], None, "o", "q", self.db, self.cfg, new_project="A")
        self.assertFalse(r2["ok"]); self.assertNotIn("start_prompt", r2); self.assertIn("もう intake にある", r2["reason"])

    def test_minatofm_case_via_add_and_history_with_absolute_layer_path(self):
        # DEMO-5 は Registry の top_page_url が絶対パス
        body = "Date: Monday, Sep 07, 26\n\n" + "\n".join(f"Speaker A: Hidamari のスキルの状態をプロダクトの本番で確認する。{i}" for i in range(30))
        out = intake.candidates(self.root, body, self.db, cfg=self.cfg, title="minatofmに向けた準備-1")
        self.assertIn("DEMO-5", [c["scope_id"] for c in out["candidates"]])          # 題名の語
        out = intake.candidates(self.root, body, self.db, cfg=self.cfg, title="番組の準備", add=[("DEMO-5", "Minatofm 番組の準備の話")])
        self.assertEqual((out["candidates"][0]["scope_id"], out["candidates"][0]["via"]), ("DEMO-5", "ai"))
        ms.ledger_append(self.root, {"provider": "manual", "item_id": "N1", "title": "番組の準備-1", "meeting_date": "2026-11-20",
                                     "state": "imported", "targets": [{"layer": "DEMO-5", "path": "x"}]})
        out = intake.candidates(self.root, body, self.db, cfg=self.cfg, title="番組の準備-2")
        self.assertEqual((out["candidates"][0]["scope_id"], out["candidates"][0]["via"]), ("DEMO-5", "history"))

    def test_history_robust_to_odd_rows_old_rows_and_order(self):
        p = self.root / ms.LEDGER_REL
        p.parent.mkdir(exist_ok=True)
        rows = [["x"], {"title": "企画定例", "state": "imported", "targets": ["x", {"layer": None}]},
                {"title": "企画定例", "state": "imported", "meeting_date": "2026-01-05", "item_id": "o", "targets": [{"layer": "DEMO-2"}]},
                {"title": "企画定例", "state": "imported", "meeting_date": "2026-11-05", "item_id": "a", "targets": [{"layer": "DEMO-2"}]},
                {"title": "企画定例", "state": "imported", "meeting_date": "2026-11-12", "item_id": "b", "targets": [{"layer": "DEMO-2"}]},
                {"title": "企画定例", "state": "imported", "meeting_date": "2026-11-19", "item_id": "c", "targets": [{"layer": "DEMO-1"}]}]
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        intake.HISTORY_DAYS = 120
        h = intake.history_layers(self.root, "企画定例（5A）", today="2026-11-27")
        self.assertEqual([(x["scope_id"], x["count"]) for x in h], [("DEMO-1", 1), ("DEMO-2", 2)])   # 新しい順。1月の行は数えない

    def test_add_unknown_domain_layer_without_match_is_not_candidate(self):
        # Program に入っておらず公開範囲も分からない案件（DEMO-4）は、語の一致が無ければ AI の追加でも候補にしない
        out = intake.candidates(self.root, "まったく関係のない文章です。" * 5, self.db, cfg=self.cfg, title="雑談", add=[("DEMO-4", "なんとなく")])
        self.assertNotIn("DEMO-4", [c["scope_id"] for c in out["candidates"]])

    def test_cli_add_and_shortlist(self):
        import contextlib, io
        f = self.root / "m.md"; f.write_text(self.MIXED, encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            intake.main(["--root", str(self.root), "--db", str(self.db), "candidates", "--file", str(f), "--title", "売り場づくり定例（5A）",
                         "--shortlist", "5", "--add", "DEMO-1=Hidamari の位置づけ=後半"])
        out = json.loads(buf.getvalue())
        self.assertEqual(out["candidates"][0]["via"], "ai")
        self.assertIn("Hidamari の位置づけ=後半", out["candidates"][0]["reasons"][0])
        self.assertLessEqual(len(out["shortlist"]), 5)


class GuardTest(Base):
    """公開範囲と LocalLLM 限定の守り（plc-meeting と同じ判定）。"""

    def intent(self, d, **kw):
        (d / "intent.yaml").write_text(json.dumps({"scope_id": "DEMO-4", **kw}), encoding="utf-8")

    def ids(self, vis="company"):
        out = intake.candidates(self.root, "Hidamari のデモ動画を作る", self.db, source_vis=vis, cfg=self.cfg)
        return [c["scope_id"] for c in out["candidates"]]

    def put(self, layer, vis="company", text=TACTIQ):
        meta = intake.draft(self.root, text, None, "manual", vis, "work", None, self.db, self.cfg)
        return intake.apply(self.root, meta["draft_id"], layer, "owner", "OK", self.db, self.cfg)

    def test_domain_from_intent(self):
        self.assertIn("DEMO-4", self.ids())
        self.intent(self.nomem, membership={"read_domain": "private"})
        self.assertNotIn("DEMO-4", self.ids())
        self.assertIn("DEMO-4", self.ids("private"))
        self.assertEqual(self.put("Flow/2026/d/nomember")["error"], "VISIBILITY")
        self.assertFalse((self.nomem / "Documents").exists())
        self.assertEqual(self.put("Flow/2026/d/nomember", "private")["body"], "header_only")

    def test_local_only_layer_and_child(self):
        self.intent(self.nomem, classification={"content_handling": "local-only"})
        child = make_layer(self.root, "Flow/2026/d/nomember/sublayers/c", "DEMO-41", None, "work")
        self.assertNotIn("DEMO-4", self.ids())
        for rel in ("Flow/2026/d/nomember", "Flow/2026/d/nomember/sublayers/c"):
            self.assertEqual(self.put(rel)["error"], "LOCAL_ONLY")
        self.assertFalse((child / "Documents").exists())

    def test_without_program_tables(self):
        db = self.root / "plain.db"
        con = sqlite3.connect(db)
        con.executescript("""CREATE TABLE projects(id INTEGER PRIMARY KEY, scope_id TEXT, name TEXT, goal TEXT, status TEXT, top_page_url TEXT);
            INSERT INTO projects VALUES(1,'DEMO-4','デモ動画','Hidamari のデモ動画','active','Flow/2026/d/nomember');""")
        con.close()
        self.db = db
        self.assertEqual(self.ids(), ["DEMO-4"])
        self.assertEqual(self.ids("private"), [])
        self.assertEqual(self.put("Flow/2026/d/nomember")["body"], "full")

    def test_target_subdir_of_layer_and_link_outside(self):
        self.intent(self.nomem, inbound={"target_subdir": "Documents/kaigi"})
        self.assertIn("/Documents/kaigi/", self.put("Flow/2026/d/nomember")["path"])
        out = self.root / "out"
        out.mkdir()
        self.intent(self.nomem, inbound={"target_subdir": "link"})
        os.symlink(out, self.nomem / "link")
        self.assertEqual(self.put("Flow/2026/d/nomember")["error"], "TARGET_OUTSIDE")
        self.assertEqual(list(out.iterdir()), [])

    def test_draft_is_private_file_and_bad_draft_id(self):
        meta = intake.draft(self.root, TACTIQ, None, "manual", None, "work", None, self.db, self.cfg)
        self.assertEqual(meta["visibility"], "company")
        for ext in ("md", "json"):
            self.assertEqual((self.root / intake.DRAFTS_REL / f"{meta['draft_id']}.{ext}").stat().st_mode & 0o777, 0o600)
        for bad in ("../x", "D-20260101-000000-abcdef"):
            self.assertEqual(intake.apply(self.root, bad, None, "o", "q", self.db, self.cfg)["error"], "DRAFT_NOT_FOUND")

    def test_unknown_visibility_goes_nowhere(self):
        self.cfg["sources"]["x"] = {"id": "x", "visibility": "Private"}
        meta = intake.draft(self.root, TACTIQ, None, "x", None, "work", None, self.db, self.cfg)
        self.assertEqual(meta["candidates"], [])
        self.assertEqual(intake.apply(self.root, meta["draft_id"], None, "o", "q", self.db, self.cfg)["error"], "HELD_PRIVATE")

    def test_missing_registry_and_installed_layout(self):
        # 導入先の配置で、別のフォルダから呼んでも、隣のスキルの部品とリポジトリのルートを見つける
        for base in (".claude", ".cursor"):
            repo = self.root / f"repo{base}"
            (repo / base).mkdir(parents=True)
            os.symlink(HERE.parent, repo / base / "skills")
            f = self.root / "m.md"
            f.write_text(TACTIQ, encoding="utf-8")
            for name, args in (("intake.py", ["candidates", "--file", str(f)]), ("drive_inbox.py", ["query"])):
                r = subprocess.run([sys.executable, "-B", str(HERE / name), "--root", str(repo), *args], cwd=self.root,
                                   capture_output=True, text=True, env={**os.environ, "AIPLC_DB": str(self.root / "none.db")})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("設定なし", r.stdout)


if __name__ == "__main__":
    unittest.main()
