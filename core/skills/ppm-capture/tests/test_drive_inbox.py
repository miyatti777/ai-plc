"""drive_inbox.py のテスト。会議の題名・名前・ID は全部架空。Drive にはつながない。"""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import drive_inbox as di  # noqa: E402

DOC = "application/vnd.google-apps.document"
CONFIG = """version: 1
defaults:
  lookback_days: 7
sources:
  - id: tactiq-docs
    kind: drive_connector
    enabled: true
    visibility: company
    location:
      folder_id: "FOLDER123"
"""


def f(fid, title, created):
    return {"id": fid, "title": title, "createdTime": created, "mimeType": DOC}


FILES = {"files": [
    f("a1", "3 売り場づくり定例（5A） Thursday, Nov 26, 26", "2026-11-26T03:45:14.703Z"),
    f("a2", "3 売り場づくり定例（5A） Thursday, Nov 26, 26", "2026-11-26T03:45:15.393Z"),
    f("b1", "3 山田・Ken 1on1 Thursday, Nov 26, 26", "2026-11-26T07:15:15.697Z"),
    f("b2", "3 山田・Ken 1on1 Thursday, Nov 26, 26", "2026-11-26T07:15:17.239Z"),
    f("c1", "3 Taro / Jiro Thursday, Nov 26, 26", "2026-11-26T04:40:16.225Z"),
    f("d1", "3 [週次] Harbor Platform Tuesday, Nov 24, 26", "2026-11-24T02:30:18.107Z"),
    f("d2", "3 [週次] Harbor Platform Tuesday, Nov 24, 26", "2026-11-24T02:30:18.823Z"),
    {"id": "x1", "title": "資料.pdf", "createdTime": "2026-11-24T02:30:18.823Z", "mimeType": "application/pdf"},
]}


def run(root, *argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = di.main(["--root", str(root), *argv])
    return code, buf.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.set_tz("Asia/Tokyo")   # 日付の境目を、どの環境でも同じにする
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".ai-plc").mkdir()
        (self.root / ".claude").mkdir()
        (self.root / ".ai-plc" / "inbound_sources.yaml").write_text(CONFIG, encoding="utf-8")
        self.out = tempfile.TemporaryDirectory()
        self.files = Path(self.out.name) / "files.json"
        self.files.write_text(json.dumps(FILES, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()
        self.out.cleanup()

    def set_tz(self, name):
        old = os.environ.get("TZ")

        def back():
            os.environ.pop("TZ", None) if old is None else os.environ.__setitem__("TZ", old)
            time.tzset()
        self.addCleanup(back)
        os.environ["TZ"] = name
        time.tzset()

    def put(self, data):
        self.files.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def scan(self, *extra):
        code, out = run(self.root, "scan", "--files", str(self.files), "--json", *extra)
        self.assertEqual(code, 0)
        return json.loads(out)

    def scan_code(self, *extra):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _ = run(self.root, "scan", "--files", str(self.files), "--json", *extra)
        return code


class TitleTest(unittest.TestCase):
    def test_tactiq_title(self):
        self.assertEqual(di.parse_title("3 売り場づくり定例（5A） Thursday, Nov 26, 26"), ("売り場づくり定例（5A）", "2026-11-26"))
        self.assertEqual(di.parse_title("3 1on1_yamada/hana Friday, Nov 27, 26"), ("1on1_yamada/hana", "2026-11-27"))

    def test_other_title_kept(self):
        self.assertEqual(di.parse_title("ただのメモ"), ("ただのメモ", None))

    def test_sensitive(self):
        src = {}
        self.assertIsNotNone(di.sensitive_reason("山田・Ken 1on1", src))
        self.assertIsNotNone(di.sensitive_reason("Mtg2（給与テーブルの見直し）", src))
        self.assertIsNotNone(di.sensitive_reason("Taro / Jiro", src))
        self.assertIsNotNone(di.sensitive_reason("面談メモの書き方", src))
        for name in ("Taro と Jiro", "山田 と 鈴木", "TaroとJiro", "賞与の相談", "異動の件"):
            self.assertIsNotNone(di.sensitive_reason(name, src), name)
        for name in ("山田 と 鈴木 定例", "山田 と 鈴木の定例", "Taro と Jiro weekly", "Taro と Jiro sync", "鈴木さん との打ち合わせ", "山田さんと 鈴木さん", "けんと 山田", "Async と Bob"):
            self.assertIsNotNone(di.sensitive_reason(name, src), name)
        for name in ("ちょっと 相談", "ちゃんと 振り返り", "企画と制作の定例"):
            self.assertIsNone(di.sensitive_reason(name, src), name)
        self.assertIsNone(di.sensitive_reason("売り場づくり定例（5A）", src))
        self.assertIsNone(di.sensitive_reason("[週次] Harbor Platform", src))

    def test_sensitive_from_config(self):
        src = {"exclude": {"sensitive_title_patterns": ["harbor"], "sensitive_title_regex": []}}
        self.assertIsNotNone(di.sensitive_reason("[週次] Harbor Platform", src))
        self.assertIsNone(di.sensitive_reason("山田・Ken 1on1", src))
        self.assertIsNone(di.sensitive_reason("Taro / Jiro", src))


class QueryTest(Base):
    def test_first_query_uses_lookback(self):
        code, out = run(self.root, "query")
        d = json.loads(out)
        self.assertTrue(d["ok"])
        self.assertIn("parentId = 'FOLDER123' and createdTime > '", d["query"])
        self.assertIn("初回", d["since_basis"])

    def test_query_after_scan_uses_last_checked(self):
        self.scan("--write")
        d = json.loads(run(self.root, "query")[1])
        self.assertIn("前回", d["since_basis"])

    def test_unset_folder_does_not_stop(self):
        (self.root / ".ai-plc" / "inbound_sources.yaml").write_text(
            CONFIG.replace("FOLDER123", "<フォルダの ID>"), encoding="utf-8")
        code, out = run(self.root, "query")
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["ok"])

    def test_source_is_off_unless_enabled_true(self):
        p = self.root / ".ai-plc" / "inbound_sources.yaml"
        for line in ("    enabled: false\n", ""):
            p.write_text(CONFIG.replace("    enabled: true\n", line), encoding="utf-8")
            for args in (["query"], ["query", "--source", "tactiq-docs"]):
                self.assertFalse(json.loads(run(self.root, *args)[1])["ok"])

    def test_no_config_does_not_stop(self):
        (self.root / ".ai-plc" / "inbound_sources.yaml").unlink()
        code, out = run(self.root, "query")
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["ok"])


class ScanTest(Base):
    def test_duplicates_grouped_and_non_docs_dropped(self):
        d = self.scan()
        self.assertEqual(d["new"], 4)
        by = {i["title"]: i for i in d["items"]}
        self.assertEqual(by["売り場づくり定例（5A）"]["duplicates"], 2)
        self.assertEqual(by["Taro / Jiro"]["duplicates"], 1)
        self.assertNotIn("資料.pdf", by)

    def test_sensitive_has_no_file_id(self):
        d = self.scan()
        by = {i["title"]: i for i in d["items"]}
        self.assertIsNone(by["山田・Ken 1on1"]["file_id"])
        self.assertIsNone(by["Taro / Jiro"]["file_id"])
        self.assertEqual(by["売り場づくり定例（5A）"]["file_id"], "a1")
        self.assertEqual((d["readable"], d["title_only"]), (2, 2))

    def test_without_write_nothing_saved(self):
        self.scan()
        self.assertFalse((self.root / di.STATE_REL).exists())

    def test_second_scan_has_no_new(self):
        self.scan("--write")
        d = self.scan("--write")
        self.assertEqual(d["new"], 0)
        self.assertEqual(d["pending_before"], 4)

    def test_late_duplicate_joins_known_meeting(self):
        self.scan("--write")
        files = {"files": [f("c1", "3 Taro / Jiro Thursday, Nov 26, 26", "2026-11-26T04:40:16.225Z"),
                           f("c2", "3 Taro / Jiro Thursday, Nov 26, 26", "2026-11-26T04:40:19.502Z")]}
        self.put(files)
        d = self.scan("--write")
        self.assertEqual(d["new"], 0)
        by = {i["title"]: i for i in d["items"]}
        self.assertEqual(by["Taro / Jiro"]["duplicates"], 2)

    def test_same_title_other_day_is_another_meeting(self):
        files = {"files": [f("e1", "3 Hidamari Daily Scrum Tuesday, Nov 24, 26", "2026-11-24T01:00:00Z"),
                           f("e2", "3 Hidamari Daily Scrum Tuesday, Nov 24, 26", "2026-11-24T01:10:00Z")]}
        self.put(files)
        self.assertEqual(self.scan()["new"], 2)


class MarkTest(Base):
    def key_of(self, title):
        return next(i["key"] for i in self.scan("--write")["items"] if i["title"] == title)

    def test_imported_leaves_list_dismissed_too(self):
        k1 = self.key_of("売り場づくり定例（5A）")
        k2 = self.key_of("[週次] Harbor Platform")
        self.assertEqual(run(self.root, "mark", "--key", k1, "--status", "imported", "--item-id", "T1")[0], 0)
        self.assertEqual(run(self.root, "mark", "--key", k2, "--status", "dismissed")[0], 0)
        titles = [i["title"] for i in self.scan("--write")["items"]]
        self.assertNotIn("売り場づくり定例（5A）", titles)
        self.assertNotIn("[週次] Harbor Platform", titles)
        self.assertIn("山田・Ken 1on1", titles)

    def test_mark_expect_status_does_not_overwrite(self):
        # 別の回で処理済みの会議を、後から来た回答で上書きしない
        k = self.key_of("[週次] Harbor Platform")
        self.assertEqual(run(self.root, "mark", "--key", k, "--status", "imported", "--expect-status", "pending")[0], 0)
        code, out = run(self.root, "mark", "--key", k, "--status", "dismissed", "--expect-status", "pending")[:2]
        self.assertEqual(code, 2)
        code, out = run(self.root, "status", "--key", k)[:2]
        self.assertEqual(code, 0)
        self.assertIn("imported", str(out))

    def test_reveal_returns_file_id_and_keeps_pending(self):
        k = self.key_of("山田・Ken 1on1")
        self.assertEqual(run(self.root, "mark", "--key", k, "--reveal")[0], 2)
        code, out = run(self.root, "mark", "--key", k, "--reveal", "--approved-quote", "Ken さんの 1on1 を読んで")
        self.assertEqual(json.loads(out)["file_id"], "b1")
        st = json.loads((self.root / di.STATE_REL).read_text(encoding="utf-8"))
        self.assertEqual(st["sources"]["tactiq-docs"]["meetings"][k]["reveals"][0]["approved_quote"], "Ken さんの 1on1 を読んで")
        self.assertIn("山田・Ken 1on1", [i["title"] for i in self.scan()["items"]])

    def test_unknown_key(self):
        self.scan("--write")
        self.assertEqual(run(self.root, "mark", "--key", "m-none", "--status", "imported")[0], 2)

    def test_status_has_no_titles(self):
        self.scan("--write")
        out = run(self.root, "status")[1]
        self.assertNotIn("売り場づくり", out)
        self.assertEqual(json.loads(out)["sources"]["tactiq-docs"]["counts"], {"pending": 4})


class RobustTest(Base):
    """題名の判定・検索結果の形・state の守り。"""

    def test_variants_are_sensitive(self):
        for t in ["経営会議", "取締役会", "役員定例", "１ｏｎ１ 山田", "1-on-1 Ken", "1 on 1 佐藤",
                  "Jiro Yamada / Taro Suzuki", "山田×鈴木", "Hana _ Jiro", "yamada * suzuki",
                  "候補者 選考会", "オファー面談"]:
            self.assertIsNotNone(di.sensitive_reason(t, {}), t)
        for t in ["AOBA定例前_Internal", "Hidamari Daily Scrum", "Weekly Notes", "備品の相談"]:
            self.assertIsNone(di.sensitive_reason(t, {}), t)

    def test_bad_regex_fails_closed(self):
        src = {"exclude": {"sensitive_title_patterns": [], "sensitive_title_regex": ["("]}}
        self.assertIsNotNone(di.sensitive_reason("Weekly Notes", src))

    def test_missing_title_not_grouped_and_title_only(self):
        self.put({"files": [
            {"id": "a", "name": "3 山田 1on1 Thursday, Nov 26, 26", "createdTime": "2026-11-26T01:00:00Z", "mimeType": DOC},
            {"id": "b", "createdTime": "2026-11-26T01:01:00Z", "mimeType": DOC},
            {"id": "c", "createdTime": "2026-11-26T01:01:30Z", "mimeType": DOC},
        ]})
        d = self.scan()
        self.assertEqual(d["new"], 3)
        self.assertTrue(all(i["file_id"] is None for i in d["items"]))

    def test_non_tactiq_title_is_title_only(self):
        self.put({"files": [f("z1", "ただのメモ", "2026-11-26T01:00:00Z")]})
        self.assertIsNone(self.scan()["items"][0]["file_id"])

    def test_config_change_applies_to_known_meeting(self):
        self.scan("--write")
        cfg = self.root / ".ai-plc" / "inbound_sources.yaml"
        cfg.write_text(CONFIG + "    exclude:\n      sensitive_title_patterns: [\"harbor\"]\n      sensitive_title_regex: []\n", encoding="utf-8")
        by = {i["title"]: i for i in self.scan()["items"]}
        self.assertIsNone(by["[週次] Harbor Platform"]["file_id"])
        self.assertIsNone(by["山田・Ken 1on1"]["file_id"])   # 前に「読まない」とした会議は読まないまま

    def test_error_response_does_not_advance(self):
        for bad in [{"error": "x"}, {"files": "x"}, "oops"]:
            self.put(bad)
            self.assertEqual(self.scan_code("--write"), 2)
        self.assertFalse((self.root / di.STATE_REL).exists())

    def test_empty_result_warns(self):
        self.put({"files": []})
        d = self.scan("--write")
        self.assertTrue(d["warnings"])

    def test_empty_object_is_no_result(self):
        self.put({})
        d = self.scan("--write")
        self.assertEqual(d["new"], 0)
        self.assertTrue(d["warnings"])
        self.assertIn("前回", json.loads(run(self.root, "query")[1])["since_basis"])

    def test_pages_keep_all_meetings_and_advance_on_last(self):
        self.put({"files": [f("p1", "3 定例A Thursday, Nov 26, 26", "2026-11-26T01:00:00Z")], "nextPageToken": "t"})
        d = self.scan("--write")
        self.assertTrue(d["warnings"])
        self.assertIn("初回", json.loads(run(self.root, "query")[1])["since_basis"])   # 確認時刻は進んでいない
        self.put({"files": [f("p2", "3 定例B Thursday, Nov 26, 26", "2026-11-26T02:00:00Z")]})
        d = self.scan("--write")
        self.assertEqual(sorted(i["title"] for i in d["items"]), ["定例A", "定例B"])
        self.assertIn("前回", json.loads(run(self.root, "query")[1])["since_basis"])

    def test_more_pages_done_advances(self):
        self.put({**FILES, "nextPageToken": "t"})
        self.scan("--write", "--more-pages-done")
        self.assertIn("前回", json.loads(run(self.root, "query")[1])["since_basis"])

    def test_leading_number_is_not_dropped_for_judgement(self):
        self.put({"files": [f("n1", "1 on 1 Ken Thursday, Nov 26, 26", "2026-11-26T01:00:00Z"),
                            f("n2", "3 1 on 1 Ken Thursday, Nov 26, 26", "2026-11-26T05:00:00Z")]})
        self.assertTrue(all(i["file_id"] is None for i in self.scan()["items"]))

    def test_more_variants(self):
        for t in ["山田・鈴木", "山田と鈴木", "Hana vs Jiro", "Hana - Jiro", "Yamada and Hana", "ワンオンワン", "1対1",
                  "Hiring sync", "Performance review", "HR定例", "HR sync"]:
            self.assertIsNotNone(di.sensitive_reason(t, {}), t)
        for t in ["Three amigos 定例", "営業と開発の定例会", "Hidamari Daily Scrum", "[週次] Harbor Platform",
                  "AOBA定例前_Internal", "売り場づくり定例（5A）", "Meeting Transcription"]:
            self.assertIsNone(di.sensitive_reason(t, {}), t)

    def test_two_ascii_names_joined_by_hyphen(self):
        for t in ["taro-jiro", "Taro-Jiro", "taro_s-jiro.k", "taro‐jiro", "taro−jiro", "山田-鈴木"]:
            self.assertIsNotNone(di.sensitive_reason(t, {}), t)
        for t in ["Weekly Notes", "AOBA定例前_Internal", "売り場づくり定例（5A）", "Q4-2026-plan-review", "A-B",
                  "kick-off", "follow-up", "check-in", "design-review", "Hidamari-weekly", "aoba-sync", "sprint-planning"]:
            self.assertIsNone(di.sensitive_reason(t, {}), t)

    def test_chained_duplicate_arrives_later(self):
        self.put({"files": [f("c1", "3 定例 Thursday, Nov 26, 26", "2026-11-26T04:40:00Z"),
                            f("c2", "3 定例 Thursday, Nov 26, 26", "2026-11-26T04:41:50Z")]})
        self.scan("--write")
        self.put({"files": [f("c3", "3 定例 Thursday, Nov 26, 26", "2026-11-26T04:43:40Z")]})
        d = self.scan("--write")
        self.assertEqual((d["new"], d["items"][0]["duplicates"]), (0, 3))

    def test_broken_source_shape_holds(self):
        (self.root / di.STATE_REL).write_text('{"version": 1, "sources": {"tactiq-docs": []}}', encoding="utf-8")
        self.assertEqual(self.scan_code(), 2)

    def test_since_without_zone_is_local(self):
        d = json.loads(run(self.root, "query", "--since", "2026-11-20T10:00")[1])
        self.assertIn("createdTime > '2026-11-20T01:00:00Z'", d["query"])

    def test_files_inside_repo_refused(self):
        inside = self.root / "files.json"
        inside.write_text(json.dumps(FILES, ensure_ascii=False), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _ = run(self.root, "scan", "--files", str(inside))
        self.assertEqual(code, 2)

    def test_same_id_twice_counts_once(self):
        self.put({"files": [f("a1", "3 定例 Thursday, Nov 26, 26", "2026-11-26T01:00:00Z")] * 2})
        self.assertEqual(self.scan()["items"][0]["duplicates"], 1)

    def test_naive_and_bad_times(self):
        self.put({"files": [f("a1", "3 定例 Thursday, Nov 26, 26", "2026-11-26T01:00:00"),
                            f("a2", "3 定例 Thursday, Nov 26, 26", "2026-11-26T01:00:01Z"),
                            f("a3", "3 定例 Thursday, Nov 26, 26", 12345),
                            f("a4", "3 定例 Thursday, Nov 26, 26", "いつか")]})
        d = self.scan()
        self.assertEqual((d["new"], d["items"][0]["duplicates"]), (1, 2))
        self.assertTrue(d["warnings"])

    def test_late_duplicate_with_other_file_id(self):
        self.put({"files": [f("c1", "3 定例 Thursday, Nov 26, 26", "2026-11-26T04:40:16Z")]})
        self.scan("--write")
        self.put({"files": [f("c2", "3 定例 Thursday, Nov 26, 26", "2026-11-26T04:40:19Z")]})
        d = self.scan("--write")
        self.assertEqual((d["new"], d["items"][0]["duplicates"]), (0, 2))

    def test_other_folder_dropped(self):
        x = f("o1", "3 定例 Thursday, Nov 26, 26", "2026-11-26T01:00:00Z")
        x["parentId"] = "OTHER"
        self.put({"files": [x]})
        self.assertEqual(self.scan()["new"], 0)

    def test_state_is_0600_and_broken_state_holds(self):
        self.scan("--write")
        p = self.root / di.STATE_REL
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        p.write_text('{"version": 1, "sources": {"tactiq-docs": {"meetings": {"m-x": {}}}}}', encoding="utf-8")
        self.assertEqual(self.scan_code(), 2)

    def test_folder_id_quote_escaped(self):
        cfg = self.root / ".ai-plc" / "inbound_sources.yaml"
        cfg.write_text(CONFIG.replace("FOLDER123", "A'B"), encoding="utf-8")
        self.assertIn("parentId = 'A\\'B'", json.loads(run(self.root, "query")[1])["query"])


class RenamedTest(Base):
    def one(self, title):
        self.files.write_text(json.dumps({"files": [f("z1", title + " Thursday, Nov 26, 26", "2026-11-26T03:45:14.703Z")]}), encoding="utf-8")
        code, out = run(self.root, "scan", "--files", str(self.files), "--write", "--json")
        self.assertEqual(code, 0)
        return out

    def test_known_meeting_renamed_to_private_looking_title_is_hidden(self):
        self.assertIn('"z1"', self.one("売り場づくり定例"))
        out = self.one("Ken 1on1")
        self.assertNotIn('"z1"', out); self.assertIn("Ken 1on1", out); self.assertNotIn("売り場づくり定例", out)
        self.assertNotIn('"z1"', self.one("売り場づくり定例"))   # 題名を戻しても、読む側へは戻さない

    def test_missing_file_and_broken_state_hold(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(run(self.root, "scan", "--files", str(self.files) + ".none")[0], 2)
            self.one("売り場づくり定例")
            p = self.root / di.STATE_REL
            state = json.loads(p.read_text(encoding="utf-8")); state["sources"]["tactiq-docs"]["last_checked_at"] = "きのう"
            p.write_text(json.dumps(state), encoding="utf-8")
            self.assertEqual(run(self.root, "query")[0], 2)
            state["sources"]["tactiq-docs"]["last_checked_at"] = None
            for bad in ("x", 5, None):
                next(iter(state["sources"]["tactiq-docs"]["meetings"].values()))["created_at"] = bad
                p.write_text(json.dumps(state), encoding="utf-8")
                self.assertEqual(run(self.root, "scan", "--files", str(self.files))[0], 2)


if __name__ == "__main__":
    unittest.main()
