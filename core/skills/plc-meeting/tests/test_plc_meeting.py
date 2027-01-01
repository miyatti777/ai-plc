"""plc-meeting のテスト。案件・Program・会議は全部架空。一時フォルダの中だけで動く。"""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import plc_meeting as pm  # noqa: E402
import meetings_store as ms  # noqa: E402

TACTIQ = """Transcript delivered by [Tactiq.io](https://tactiq.io/r/gd)

[View the full transcript](https://app.tactiq.io/api/2/u/m/r/{id})

Date: {date}

Speaker A: {body}
"""
LAYER = "Flow/sample/survey"
SURVEY = {"scope_id": "DEMO-1", "membership": {"read_domain": "work"}}
DDL = """
CREATE TABLE projects(id INTEGER PRIMARY KEY, scope_id TEXT, name TEXT);
CREATE TABLE programs(program_uid TEXT PRIMARY KEY, display_name TEXT, read_domain TEXT);
CREATE TABLE business_project_links(project_id INTEGER, business_uid TEXT, relation_type TEXT, state TEXT);
CREATE TABLE program_memberships(project_id INTEGER, business_uid TEXT, program_uid TEXT, target_kind TEXT, state TEXT);
INSERT INTO programs VALUES('prg_work','仕事','work'),('prg_priv','くらし','private');
"""


def make_db(path: Path, sql: str = ""):
    con = sqlite3.connect(path)
    con.executescript(DDL + sql)
    con.commit()
    con.close()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".ai-plc").mkdir()
        self.db = self.root / "t.db"
        make_db(self.db)
        for d, i, head, body in (("2026-10-20", "AAA11111", "Tuesday, Oct 20, 26", "アンケートの設問を確認"),
                                 ("2026-10-21", "BBB22222", "Wednesday, Oct 21, 26", "名札づくりの分担"),
                                 ("2026-09-01", "CCC33333", "Tuesday, Sep 01, 26", "アンケートの古い会議")):
            self.note(f"notes/{d}/Meeting {i}.md", TACTIQ.format(id=i, date=head, body=body))
        self.cfg(
            "version: 1\ndefaults: {lookback_days: 60}\nsources:\n"
            "  - id: notes\n    kind: tactiq_drive\n    visibility: company\n    account_binding: work\n"
            "    location: {path: notes, pattern: '*/*.md'}\n    exclude: {title_patterns: ['下書き']}\n"
            "  - id: personal\n    kind: local_folder\n    visibility: private\n    account_binding: personal\n    location: {path: priv}\n"
            "  - id: outside\n    kind: notion\n    visibility: company\n    location: {database_id: x}\n")
        self.intent({**SURVEY, "inbound": {"sources": ["notes", "personal", "outside", "ghost"], "filters": {"keywords": ["アンケート"]}}})

    def tearDown(self):
        self.tmp.cleanup()

    def note(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def cfg(self, text=None, replace=None):
        p = self.root / ".ai-plc/inbound_sources.yaml"
        if replace:
            text = p.read_text(encoding="utf-8")
            self.assertIn(replace[0], text)
            text = text.replace(*replace)
        p.write_text(text, encoding="utf-8")

    def intent(self, data, layer=LAYER):
        self.note(f"{layer}/intent.yaml", data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))

    def run_it(self, write=False, max_n=None, since="2026-10-01", layer=LAYER, **kw):
        return pm.run(self.root, layer, kw.pop("db", self.db), write, max_n, since, **kw)

    def has_note(self, out, *words):
        return any(all(w in n for w in words) for n in out["notes"] + out["config_notes"])


class ScanAndWriteTest(Base):
    def test_list_only_does_not_write(self):
        out = self.run_it()
        self.assertEqual([c["item_id"] for c in out["candidates"]], ["AAA11111"])
        self.assertFalse((self.root / LAYER / "Documents").exists())
        self.assertFalse((self.root / ms.LEDGER_REL).exists())
        self.assertFalse((self.root / ms.LOCK_REL).exists())
        self.assertTrue(self.has_note(out, "notion"))
        self.assertTrue(self.has_note(out, "ghost"))
        self.assertTrue(self.has_note(out, "personal", "visibility"))

    def test_write_then_skip(self):
        out = self.run_it(True)
        self.assertEqual(len(out["written"]), 1)
        text = (self.root / out["written"][0]["path"]).read_text(encoding="utf-8")
        self.assertIn("item_id: AAA11111", text)
        self.assertIn("アンケートの設問を確認", text)
        self.assertNotIn("tactiq.io", text)
        self.assertTrue((self.root / LAYER / "Documents/meetings/index.md").exists())
        self.assertTrue(self.run_it()["candidates"][0]["already"])
        out2 = self.run_it(True)
        self.assertEqual(out2["written"], [])
        self.assertEqual(out2["skipped"][0]["action"], "skip")

    def test_changed_content_becomes_v2(self):
        self.run_it(True)
        self.note("notes/2026-10-20/Meeting AAA11111.md", TACTIQ.format(id="AAA11111", date="Tuesday, Oct 20, 26", body="アンケートの設問を追記"))
        out = self.run_it(True)
        self.assertTrue(out["written"][0]["path"].endswith("_v2.md"))
        index = (self.root / LAYER / "Documents/meetings/index.md").read_text(encoding="utf-8")
        self.assertIn("| v2 |", index)
        self.assertIn("履歴（古い版）", index)

    def test_nothing_without_inbound_or_config(self):
        self.intent(SURVEY)
        out = self.run_it(True)
        self.assertEqual(out["candidates"], [])
        self.assertTrue(self.has_note(out, "inbound"))
        self.intent({**SURVEY, "inbound": {"sources": ["notes"]}})
        (self.root / ".ai-plc/inbound_sources.yaml").unlink()
        out = self.run_it(True)
        self.assertEqual((out["candidates"], out["exit_code"]), ([], 0))
        self.assertTrue(self.has_note(out, "設定なし"))

    def test_broken_config_and_intent_do_not_crash(self):
        for text in ("- just\n- a list\n", "version: 2\n", "version: [1\n", "version: 1\n", "version: 1\ndefaults: nope\nsources: nope\n"):
            self.cfg(text)
            out = self.run_it(True)
            self.assertEqual((out["candidates"], out["exit_code"]), ([], 0), text)
            self.assertTrue(out["notes"] or out["config_notes"], text)
        self.intent("scope_id: [broken\n")
        self.assertEqual(self.run_it(True)["exit_code"], 2)

    def test_single_values_instead_of_lists(self):
        self.intent({**SURVEY, "inbound": {"sources": "notes", "filters": {"keywords": "アンケート"}}})
        self.assertEqual([c["item_id"] for c in self.run_it()["candidates"]], ["AAA11111"])

    def test_exclude_title_recorded_once(self):
        self.note("notes/2026-10-20/下書き.md", TACTIQ.format(id="DDD44444", date="Tuesday, Oct 20, 26", body="アンケート"))
        for _ in range(3):
            out = self.run_it(True)
        self.assertTrue(any(s.get("reason", "").startswith("除外") for s in out["skipped"]))
        rows, _ = ms.ledger_rows(self.root)
        self.assertEqual(sum(1 for r in rows if r["state"] == "skipped_excluded" and r["item_id"] == "DDD44444"), 1)

    def test_participants_match_speakers_only(self):
        self.intent({**SURVEY, "inbound": {"sources": ["notes"], "filters": {"participants": ["speaker a"]}}})
        self.assertEqual(len(self.run_it()["candidates"]), 2)
        self.intent({**SURVEY, "inbound": {"sources": ["notes"], "filters": {"participants": ["名札"]}}})
        self.assertEqual(self.run_it()["candidates"], [])

    def test_limit_keeps_newest_across_sources(self):
        self.cfg(replace=("  - id: outside", "  - id: second\n    kind: local_folder\n    location: {path: second}\n  - id: outside"))
        self.note("second/2026-10-25 newest.md", "アンケートの最新\n")
        self.intent({**SURVEY, "inbound": {"sources": ["notes", "second"], "filters": {"keywords": ["アンケート"]}}})
        out = self.run_it(max_n=1, since="2026-01-01")
        self.assertEqual([c["source"] for c in out["candidates"]], ["second"])
        self.assertTrue(self.has_note(out, "max_items"))

    def test_bad_limit_and_target_fall_back(self):
        for bad in (".", "../x", "/abs"):
            self.intent({**SURVEY, "inbound": {"sources": ["notes"], "target_subdir": bad, "max_items_per_run": "many"}})
            out = self.run_it(True)
            self.assertTrue(self.has_note(out, "target_subdir"), bad)
            self.assertTrue(self.has_note(out, "max_items_per_run"), bad)
        self.assertEqual(len(list((self.root / LAYER / "Documents/meetings").glob("2026-*.md"))), 2)
        self.assertEqual(self.run_it(max_n=-1)["candidates"], [])

    def test_unreachable_source_hides_path(self):
        self.cfg(replace=("path: notes,", "path: /nonexistent/hidden-place,"))
        out = self.run_it(True)
        self.assertTrue(self.has_note(out, "届かない"))
        self.assertNotIn("hidden-place", json.dumps(out))
        self.assertFalse((self.root / LAYER / "Documents").exists())

    def test_missing_path_and_bad_pattern(self):
        self.cfg(replace=("path: notes, pattern: '*/*.md'", "pattern: '*/*.md'"))
        self.assertEqual(self.run_it()["source_status"]["notes"], "unreachable")
        self.cfg(replace=("{pattern: '*/*.md'}", "{path: notes, pattern: '/*.md'}"))
        self.assertEqual(self.run_it()["source_status"]["notes"], "bad_pattern")

    def test_layers_and_imported_copies_are_not_sources(self):
        self.intent({**SURVEY, "inbound": {"sources": ["notes"], "filters": {"keywords": ["アンケート"]}, "target_subdir": "Documents/mtg"}})
        out = self.run_it(True)
        copy = (self.root / out["written"][0]["path"]).read_text(encoding="utf-8")
        self.note("notes/2026-10-22/copy.md", copy)
        self.cfg(replace=("path: notes, pattern: '*/*.md'", "path: ., pattern: '**/*.md'"))
        for _ in range(2):
            out = self.run_it(True)
            self.assertEqual(out["written"], [])
        self.assertEqual(len(list((self.root / LAYER / "Documents/mtg").glob("2026-*.md"))), 1)

    def test_copies_written_by_ppm_capture_and_index_are_not_sources(self):
        for by in ("plc-meeting", "ppm-capture"):
            self.assertTrue(pm.ms.is_our_copy(f"---\nsource: notes\nimported_by: {by}\n---\n\n本文\n"))
        self.assertTrue(pm.ms.is_our_copy(pm.ms.INDEX_HEAD))
        self.assertFalse(pm.ms.is_our_copy("---\ntitle: x\n---\n\nimported_by: ppm-capture\n"))

    def test_same_id_twice_in_config_is_not_used(self):
        self.cfg("version: 1\nsources:\n  - {id: notes, kind: tactiq_drive, visibility: private, location: {path: notes}}\n"
                 "  - {id: notes, kind: tactiq_drive, visibility: company, location: {path: notes}}\n")
        out = self.run_it(write=True)
        self.assertEqual(out["written"], []); self.assertTrue(any("同じ id" in n for n in out["config_notes"]))

    def test_yaml_date_and_undated(self):
        self.intent("scope_id: DEMO-1\nmembership: {read_domain: work}\ninbound:\n  sources: [notes]\n  filters: {keywords: [アンケート], since: 2026-10-01}\n")
        self.note("notes/misc/nodate.md", "アンケート 日付なし\n")
        out = self.run_it(True, since=None)
        self.assertEqual([w["item_id"] for w in out["written"]], ["AAA11111"])
        self.assertEqual([c["excluded"] for c in out["candidates"] if c["item_id"] == "misc/nodate.md"], ["日付不明"])

    def test_date_from_frontmatter_and_mtime(self):
        self.assertEqual(pm.date_of(Path("a.md"), "---\nmeeting_date: 2026-10-03\n---\nx\n", "frontmatter"), "2026-10-03")
        self.assertEqual(pm.date_of(Path("2026-10-04/a.md"), "x\n", "frontmatter"), "2026-10-04")
        p = self.note("m.md", "x")
        os.utime(p, (0, 1791028800))
        self.assertTrue(pm.date_of(p, None, "mtime").startswith("2026-10-0"))

    def test_too_large_is_note_not_truncated(self):
        self.note("notes/2026-10-20/big.md", TACTIQ.format(id="BIG00001", date="Tuesday, Oct 20, 26", body="アンケート " * 60000))
        out = self.run_it(True)
        self.assertTrue(self.has_note(out, "大きすぎ"))
        self.assertFalse(any(w["item_id"] == "BIG00001" for w in out["written"]))

    def test_source_filter_and_status(self):
        out = self.run_it(only_sources=["notes", "zzz"])
        self.assertEqual(out["source_status"], {"zzz": "not_in_layer", "notes": "ok"})
        out = self.run_it()
        self.assertEqual(out["source_status"], {"notes": "ok", "personal": "visibility_mismatch", "outside": "unsupported", "ghost": "unknown_id"})

    @unittest.skipIf(ms.fcntl is None, "lock の無い環境")
    def test_locked_write_is_note_exit3(self):
        with ms.workspace_lock(self.root):
            out = self.run_it(True)
        self.assertEqual((out["exit_code"], out["written"]), (3, []))
        self.assertEqual(out["source_status"]["notes"], "locked")

    def test_absolute_layer_path_and_outside(self):
        self.intent({"inbound": {"sources": ["notes"]}, "membership": {"read_domain": "work"}})
        self.run_it(True, layer=str(self.root / LAYER))
        self.assertNotIn(str(self.root), (self.root / ms.LEDGER_REL).read_text(encoding="utf-8"))
        self.assertEqual(self.run_it(True, layer="notes")["exit_code"], 2)

    def test_header_rejects_urls_and_absolute_paths(self):
        home = "/" + "Users" + "/someone/x"
        self.assertEqual(ms.check_header_safe({"a": "https://example.com", "b": home, "c": "メモ " + home, "d": "misc/home/ok.md"}), ["a", "b", "c"])

    def test_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = pm.main(["--root", str(self.root), "--db", str(self.db), "--layer", LAYER, "--since", "2026-10-01"])
        self.assertEqual(code, 0)
        self.assertIn("一覧だけ", buf.getvalue())
        self.assertIn("2026-10-20", buf.getvalue())


class VisibilityTest(Base):
    INBOUND = {"sources": ["notes", "personal"]}

    def domain(self, **kw):
        return ms.layer_read_domain(self.root, self.root / kw.get("layer", LAYER), kw.get("db", self.db))[0]

    def sql(self, sql):
        con = sqlite3.connect(self.db)
        con.executescript(sql)
        con.commit()
        con.close()

    def test_unknown_in_divided_registry_is_header_only_then_filled(self):
        self.intent({"scope_id": "DEMO-1", "inbound": {"sources": ["notes"], "filters": {"keywords": ["アンケート"]}}})
        out = self.run_it(True)
        path = self.root / out["written"][0]["path"]
        self.assertIn("本文は元の情報源にあります", path.read_text(encoding="utf-8"))
        self.sql("INSERT INTO projects VALUES(1,'DEMO-1','x'); INSERT INTO program_memberships VALUES(1,NULL,'prg_work','aiplc_project','confirmed');")
        out = self.run_it(True)
        self.assertEqual(out["written"][0]["action"], "replace_body")
        self.assertIn("設問を確認", path.read_text(encoding="utf-8"))

    def test_no_program_table_or_no_db_imports_body(self):
        self.intent({"scope_id": "DEMO-1", "inbound": self.INBOUND})
        plain = self.root / "plain.db"
        con = sqlite3.connect(plain)
        con.execute("CREATE TABLE projects(id INTEGER, scope_id TEXT)")
        con.commit()
        con.close()
        for db in (plain, self.root / "none.db", None):
            out = self.run_it(db=db)
            self.assertEqual({c["body"] for c in out["candidates"]}, {"full"})
            self.assertEqual(out["source_status"]["personal"], "visibility_mismatch")

    def test_unreadable_db_is_header_only(self):
        bad = self.root / "bad.db"
        bad.write_text("not a database " * 100, encoding="utf-8")
        self.intent({"scope_id": "DEMO-1", "inbound": self.INBOUND})
        self.assertEqual({c["body"] for c in self.run_it(db=bad)["candidates"]}, {"header_only"})

    def test_domain_through_business_project(self):
        self.intent({"scope_id": "DEMO-1"})
        self.sql("INSERT INTO projects VALUES(1,'DEMO-1','x'); INSERT INTO business_project_links VALUES(1,'b1','primary','confirmed');"
                 "INSERT INTO program_memberships VALUES(NULL,'b1','prg_priv','business_project','confirmed');")
        self.assertEqual(self.domain(), "private")
        self.sql("INSERT INTO business_project_links VALUES(1,'b2','related','confirmed');"
                 "INSERT INTO program_memberships VALUES(NULL,'b2','prg_work','business_project','confirmed');")
        self.assertIsNone(self.domain())

    def test_sublayer_uses_parent(self):
        self.intent({"scope_id": "DEMO-1", "membership": {"read_domain": "private"}})
        sub = LAYER + "/sublayers/SG1"
        self.intent({"scope_id": "DEMO-1-SG1"}, sub)
        self.assertEqual(self.domain(layer=sub), "private")
        self.assertEqual(self.domain(layer=sub, db=None), "private")

    def family(self, parent, child, sub=LAYER + "/sublayers/SG1", **more):
        """親と、会議を取り込む子の Layer を作る。値は read_domain（None は書かない）。"""
        self.intent({"scope_id": "DEMO-1", **({"membership": {"read_domain": parent}} if parent else {})})
        self.intent({"scope_id": "DEMO-1-SG1", "inbound": {**self.INBOUND, "filters": {"keywords": ["アンケート"]}},
                     **({"membership": {"read_domain": child}} if child else {}), **more}, sub)
        return sub

    def assert_stops(self, sub, db):
        out = self.run_it(True, layer=sub, db=db)
        self.assertEqual((out["exit_code"], out["candidates"], out["written"]), (2, [], []), out)
        self.assertTrue(self.has_note(out, "MISMATCH", "親"), out)
        self.assertFalse((self.root / sub / "Documents").exists())

    def test_parent_and_child_mismatch_stops(self):
        self.note("priv/2026-10-22 trip.md", "アンケートの旅行の相談\n")
        self.cfg(replace=("lookback_days: 60", "lookback_days: 60, private_body_allowed: true"))
        for parent, child in (("private", "work"), ("work", "private")):
            for db in (self.db, None):
                with self.subTest(parent=parent, child=child, db=bool(db)):
                    self.assert_stops(self.family(parent, child), db)

    def test_parent_and_child_match_or_one_side_only(self):
        for parent, child, want in (("work", "work", "work"), ("private", "private", "private"), ("private", None, "private"),
                                    (None, "work", "work"), (None, "private", "private")):
            with self.subTest(parent=parent, child=child):
                self.assertEqual(self.domain(layer=self.family(parent, child)), want)
        self.assertEqual(len(self.run_it(True, layer=self.family("work", "work"))["written"]), 1)

    def test_grandparent_mismatch_stops(self):
        sub = self.family("private", "work", LAYER + "/sublayers/mid/sublayers/SG1")
        self.intent({"scope_id": "DEMO-1-MID"}, LAYER + "/sublayers/mid")
        self.assert_stops(sub, self.db)

    def test_parent_in_another_folder_mismatch_stops(self):
        """親が別のフォルダにあるとき: intent の parent_scope（パス・ID）、その親の親、台帳だけに書かれた親"""
        sub = self.family("private", "work", "Flow/other/child", parent_scope=LAYER)
        self.assert_stops(sub, None)
        self.intent({"scope_id": "DEMO-5", "parent_scope": LAYER}, "Flow/other/mid")
        self.family("private", "work", sub, parent_scope="Flow/other/mid")
        self.assert_stops(sub, None)
        self.sql("ALTER TABLE projects ADD COLUMN top_page_url; ALTER TABLE projects ADD COLUMN parent_scope;"
                 f"INSERT INTO projects VALUES(1,'DEMO-1','x','{LAYER}',NULL),(2,'DEMO-1-SG1','y','{sub}',NULL);")
        self.family("private", "work", sub, parent_scope="DEMO-1")
        self.assert_stops(sub, self.db)
        self.family("private", "work", sub, parent_scope=None)
        self.assertEqual(self.domain(layer=sub), "work")
        self.sql("UPDATE projects SET parent_scope='DEMO-1' WHERE scope_id='DEMO-1-SG1';")
        self.assert_stops(sub, self.db)
        self.family("private", None, sub)
        self.assertEqual(self.domain(layer=sub), "private")

    def test_folders_above_a_linked_parent_are_checked(self):
        sub = self.family("work", "work", LAYER + "/sublayers/SG1", parent_scope="Flow/m/link")
        (self.root / "Flow/m").mkdir()
        (self.root / "Flow/m/link").symlink_to(self.root / LAYER)
        self.intent({"scope_id": "DEMO-7", "membership": {"read_domain": "private"}}, "Flow/m")
        self.assert_stops(sub, self.db)
        self.intent({"scope_id": "DEMO-7", "classification": {"content_handling": "local-only"}}, "Flow/m")
        out = self.run_it(True, layer=sub)
        self.assertEqual((out["candidates"], out["written"]), ([], []))
        self.assertTrue(self.has_note(out, "親", "LocalLLM 限定"))

    def test_mismatch_stops_even_if_registry_membership_is_unreadable(self):
        self.sql("DROP TABLE program_memberships;")
        self.assert_stops(self.family("private", "work"), self.db)
        self.assertIsNone(self.domain(layer=self.family("work", "work")))   # 食い違いが無ければ見出しだけ

    def test_registry_parent_or_grandparent_that_cannot_be_checked_takes_nothing(self):
        self.sql("ALTER TABLE projects ADD COLUMN top_page_url; ALTER TABLE projects ADD COLUMN parent_scope;"
                 "INSERT INTO projects VALUES(2,'DEMO-1-SG1','y',NULL,'DEMO-GONE');")
        sub = self.family(None, "work", "Flow/other/child")
        for _ in range(2):
            out = self.run_it(True, layer=sub)
            self.assertEqual((out["candidates"], out["written"], out["exit_code"]), ([], [], 0))
            self.assertTrue(self.has_note(out, "親の案件", "確かめられない"))
            sub = self.family(None, "work", "Flow/other/child", parent_scope="Flow/other/up")   # 2回目は親の親
            self.intent({"scope_id": "DEMO-9", "parent_scope": "DEMO-GONE"}, "Flow/other/up")
        self.intent({"scope_id": "DEMO-9", "parent_scope": LAYER}, "Flow/other/up")
        self.assertEqual(len(self.run_it(True, layer=sub)["written"]), 1)
        self.intent({"scope_id": "DEMO-1", "classification": {"content_handling": "local-only"}})
        self.assertEqual(self.run_it(layer=sub)["candidates"], [])

    def test_parents_that_point_at_each_other_do_not_loop(self):
        self.intent({"scope_id": "DEMO-1", "parent_scope": "Flow/other/up", "membership": {"read_domain": "work"}})
        self.intent({"scope_id": "DEMO-9", "parent_scope": LAYER}, "Flow/other/up")
        self.assertEqual(self.domain(), "work")

    def test_a_looped_link_written_as_grandparent_is_a_note(self):
        (self.root / "Flow/l1").symlink_to(self.root / "Flow/l2")
        (self.root / "Flow/l2").symlink_to(self.root / "Flow/l1")
        sub = self.family("work", "work")
        self.intent({"scope_id": "DEMO-1", "parent_scope": "Flow/l1"})
        out = self.run_it(True, layer=sub)
        self.assertEqual((out["candidates"], out["written"]), ([], []))
        self.assertTrue(self.has_note(out, "確かめられない"))

    def test_registry_domain_is_used_for_the_comparison(self):
        sub = self.family(None, "work")
        self.sql("INSERT INTO projects VALUES(1,'DEMO-1','x'); INSERT INTO program_memberships VALUES(1,NULL,'prg_priv','aiplc_project','confirmed');")
        self.assert_stops(sub, self.db)
        self.family("private", None)   # 子は台帳で work と private の両方に属し、親は private
        self.sql("INSERT INTO projects VALUES(2,'DEMO-1-SG1','y');"
                 "INSERT INTO program_memberships VALUES(2,NULL,'prg_work','aiplc_project','confirmed'),(2,NULL,'prg_priv','aiplc_project','confirmed');")
        self.assert_stops(sub, self.db)

    def test_private_layer(self):
        self.note("priv/2026-10-22 trip.md", "観葉植物の置き場の相談\n")
        self.intent({"scope_id": "DEMO-1", "membership": {"read_domain": "private"}, "inbound": self.INBOUND})
        out = self.run_it(True)
        self.assertEqual([w["item_id"] for w in out["written"]], ["2026-10-22 trip.md"])
        path = self.root / out["written"][0]["path"]
        self.assertNotIn("観葉植物", path.read_text(encoding="utf-8"))
        self.assertEqual(out["source_status"]["notes"], "visibility_mismatch")
        self.cfg(replace=("lookback_days: 60", "private_body_allowed: 'false'"))   # 文字列は許可とみなさない
        self.assertEqual(self.run_it()["candidates"][0]["body"], "header_only")
        self.cfg(replace=("private_body_allowed: 'false'", "private_body_allowed: true"))
        self.run_it(True)
        self.assertIn("観葉植物", path.read_text(encoding="utf-8"))

    def test_mismatch_stops(self):
        self.sql("INSERT INTO projects VALUES(1,'DEMO-1','x'); INSERT INTO program_memberships VALUES(1,NULL,'prg_priv','aiplc_project','confirmed');")
        out = self.run_it(True)
        self.assertEqual((out["exit_code"], out["written"]), (2, []))
        self.assertTrue(self.has_note(out, "MISMATCH"))

    def test_unknown_visibility_value_is_not_used(self):
        self.cfg(replace=("visibility: company\n    account_binding: work", "visibility: secret\n    account_binding: work"))
        self.assertEqual(self.run_it()["source_status"]["notes"], "visibility_mismatch")


class GuardTest(Base):
    MARK = {"classification": {"content_handling": "local-only"}}

    def full(self, **more):
        return {**SURVEY, "inbound": {"sources": ["notes"], "filters": {"keywords": ["アンケート"]}}, **more}

    def assert_closed(self, layer=LAYER):
        out = self.run_it(True, layer=layer)
        self.assertEqual((out["candidates"], out["written"], out["exit_code"]), ([], [], 0), out)
        self.assertTrue(self.has_note(out, "LocalLLM 限定"), out)
        self.assertFalse((self.root / layer / "Documents").exists())

    def test_local_only_layer_takes_nothing(self):
        self.intent(self.full(**self.MARK))
        self.assert_closed()
        self.intent("scope_id: DEMO-1\ninbound: {sources: [notes]}\nclassification:\n  content_handling:\n    !!str local-only\n")
        self.assert_closed()

    def test_local_only_parent_takes_nothing(self):
        sub = LAYER + "/sublayers/a"
        self.intent(self.full(), sub)
        self.intent({"scope_id": "DEMO-1", **self.MARK})
        self.assert_closed(sub)
        # 別の場所の親: パス・ID（台帳の印・台帳の Layer のパス）
        self.intent({"scope_id": "DEMO-9", **self.MARK}, "Flow/other/up")
        self.intent(self.full(parent_scope="Flow/other/up"))
        self.assert_closed()
        self.intent(self.full(parent_scope="DEMO-9"))
        self.assert_closed()   # 台帳に無く、確かめられない
        con = sqlite3.connect(self.db)
        con.executescript("ALTER TABLE projects ADD COLUMN top_page_url; INSERT INTO projects VALUES(9,'DEMO-9','x','Flow/other/up');")
        con.commit()
        self.assert_closed()
        self.intent({"scope_id": "DEMO-9"}, "Flow/other/up")
        self.assertEqual(len(self.run_it(True)["written"]), 1)
        con.executescript("CREATE TABLE project_classification(scope_id, content_handling); INSERT INTO project_classification VALUES('DEMO-9','local-only');")
        con.commit()
        con.close()
        out = self.run_it()
        self.assertEqual(out["candidates"], [])

    def test_a_parent_written_as_none_is_no_parent(self):
        for word in ("none", "None", "null", "", " none ", None):
            with self.subTest(word):
                self.intent(self.full(parent_scope=word))
                out = self.run_it()
                self.assertFalse(self.has_note(out, "LocalLLM 限定"), out)
                self.assertEqual(len(out["candidates"]), 1)

    def test_parent_known_by_id_but_not_opened_takes_nothing(self):
        """台帳に親の行はあるが、親の Layer を開けないとき（場所が空・移動済み・URL・別の案件になっている・場所の列が無い）"""
        self.intent(self.full(parent_scope="DEMO-9"))
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO projects VALUES(9,'DEMO-9','x')")
        con.commit()
        self.assert_closed()
        con.execute("ALTER TABLE projects ADD COLUMN top_page_url")
        self.intent({"scope_id": "DEMO-8"}, "Flow/other/reused")
        for top in (None, "", "Flow/other/moved", "https://example.com/page", "Flow/other/reused"):
            with self.subTest(top):
                con.execute("UPDATE projects SET top_page_url=?", (top,))
                con.commit()
                self.assert_closed()
        self.intent({"scope_id": "DEMO-9"}, "Flow/other/up")
        con.execute("UPDATE projects SET top_page_url='Flow/other/up'")
        con.commit()
        con.close()
        self.assertEqual(len(self.run_it(True)["written"]), 1)

    def test_unknown_read_domain_value_stops(self):
        for value in ("Private", "privte", ["private"]):
            with self.subTest(value):
                self.intent(self.full(membership={"read_domain": value}))
                for db in (self.db, None):
                    out = self.run_it(True, db=db)
                    self.assertEqual((out["exit_code"], out["candidates"], out["written"]), (2, [], []))
                    self.assertTrue(self.has_note(out, "read_domain", "work か private"))
        sub = LAYER + "/sublayers/a"
        self.intent(self.full(membership={}), sub)
        self.assertEqual(self.run_it(True, layer=sub, db=None)["exit_code"], 2)   # 親の書き間違いも同じ

    def test_title_is_checked_before_it_is_cut(self):
        mail = "taro" + "@" + "example.com"
        self.note("notes/2026-10-20/アンケート" + "あ" * 46 + mail + ".md", TACTIQ.format(id="EEE55555", date="Tuesday, Oct 20, 26", body="アンケート"))
        out = self.run_it(True)
        self.assertNotIn("taro", json.dumps(out["written"]))
        self.assertTrue(any("見出しに書けない値" in s["reason"] for s in out["skipped"]), out["skipped"])

    def test_new_files_follow_umask_and_existing_mode_is_kept(self):
        old = os.umask(0o027)
        try:
            out = self.run_it(True)
            path, index = self.root / out["written"][0]["path"], self.root / out["index"]
            self.assertEqual([p.stat().st_mode & 0o777 for p in (path, index)], [0o640, 0o640])
            index.chmod(0o664)
            ms.rebuild_index(index.parent)
            self.assertEqual(index.stat().st_mode & 0o777, 0o664)
        finally:
            os.umask(old)

    def test_strange_ids_do_not_crash(self):
        self.intent({**self.full(), "inbound": {"sources": [{"id": "notes"}, ["notes"], "notes"]}})
        out = self.run_it()
        self.assertTrue(self.has_note(out, "sources", "id の文字"))
        self.assertEqual(out["source_status"], {"notes": "ok"})
        self.cfg(replace=("  - id: outside", "  - id: [a]\n    kind: local_folder\n  - id: outside"))
        self.assertTrue(self.has_note(self.run_it(), "id の形"))

    def test_target_link_to_another_layer_is_refused(self):
        self.intent({"scope_id": "DEMO-2"}, "Flow/sample/badges")
        other = self.root / "Flow/sample/badges/Documents"
        other.mkdir()
        (self.root / LAYER / "Documents").symlink_to(other)
        out = self.run_it(True)
        self.assertEqual((out["written"], out["exit_code"], list(other.iterdir())), ([], 2, []))

    def test_flow_folder_may_be_a_link(self):
        real = Path(self.tmp.name).resolve() / "elsewhere"
        (self.root / "Flow").rename(real)
        (self.root / "Flow").symlink_to(real)
        out = self.run_it(True)
        self.assertEqual(out["exit_code"], 0, out)
        self.assertTrue(out["written"][0]["path"].startswith(LAYER + "/Documents/meetings/"))
        self.assertEqual(out["index"], LAYER + "/Documents/meetings/index.md")


    def test_parent_is_checked_when_flow_is_a_link(self):
        out_of_repo = tempfile.TemporaryDirectory()
        self.addCleanup(out_of_repo.cleanup)
        real = Path(out_of_repo.name).resolve()
        (self.root / "Flow").rename(real / "Flow")
        (self.root / "Flow").symlink_to(real / "Flow")
        con = sqlite3.connect(self.db)
        con.executescript("ALTER TABLE projects ADD COLUMN top_page_url; INSERT INTO projects VALUES(9,'DEMO-9','x','Flow/other/up');")
        con.commit()
        con.close()
        for parent in ("DEMO-9", "Flow/other/up", "../../other/up"):
            with self.subTest(parent):
                self.intent(self.full(parent_scope=parent))
                self.intent({"scope_id": "DEMO-9", **self.MARK}, "Flow/other/up")
                self.assert_closed()
                (self.root / "Flow/other/up/intent.yaml").unlink()
                self.assert_closed()
                self.intent({"scope_id": "DEMO-9"}, "Flow/other/up")
                out = self.run_it()
                self.assertEqual(len(out["candidates"]), 1, out)
                (self.root / "intent.yaml").write_text("classification: {content_handling: local-only}\n", encoding="utf-8")   # リンクの手前の、上のフォルダの印
                self.assert_closed()
                (self.root / "intent.yaml").unlink()


class ExampleTest(unittest.TestCase):
    def test_example_config_loads(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / ".ai-plc").mkdir()
            (root / ms.CONFIG_REL).write_text((HERE / "inbound_sources.example.yaml").read_text(encoding="utf-8"), encoding="utf-8")
            cfg = ms.load_config(root)
        self.assertEqual(cfg["notes"], [])
        self.assertEqual([k for k, s in cfg["sources"].items() if s["enabled"]], ["meeting-notes"])


if __name__ == "__main__":
    unittest.main()
