"""XIngest のテスト（合成データを一時フォルダで取り込む。ネットワークには接続しない）。

実行: python3 -m unittest discover -s experimental/x-ingest/tests
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ingest  # noqa: E402


def tweet(tid, created, text="本文", refs=None, likes=0, note=None, author="1"):
    t = {
        "id": tid,
        "author_id": author,
        "created_at": created,
        "text": text,
        "public_metrics": {"like_count": likes, "retweet_count": 0},
    }
    if refs:
        t["referenced_tweets"] = [{"type": k, "id": v} for k, v in refs]
    if note:
        t["note_tweet"] = {"text": note}
    return t


def page(data, inc_tweets=(), users=None):
    return {
        "data": list(data),
        "includes": {
            "tweets": list(inc_tweets),
            "users": users or [{"id": "1", "username": "me"}, {"id": "2", "username": "other"}],
        },
        "meta": {"result_count": len(data)},
    }


def sample(likes=0):
    src_long = tweet("900", "2026-10-01T00:00:00.000Z", text="省略…", note="元投稿の全文", author="2")
    src_quote = tweet("901", "2026-10-01T00:00:00.000Z", text="引用元", author="2")
    return [
        page(
            [
                tweet("110", "2026-10-03T00:00:00.000Z", text="RT @other: 省略…", refs=[("retweeted", "900")], likes=likes),
                tweet("111", "2026-10-03T01:00:00.000Z", text="引用のコメント", refs=[("quoted", "901")]),
                tweet("112", "2026-10-03T02:00:00.000Z", text="返信", refs=[("replied_to", "800")]),
            ],
            [src_long, src_quote],
        ),
        page(
            [
                tweet("100", "2026-09-30T23:00:00.000Z", text="短い", note="長文の全文"),
                tweet("101", "2026-09-30T23:30:00.000Z", text="もう一度RT", refs=[("retweeted", "900")]),
                tweet("102", "2026-09-30T23:40:00.000Z", text="引用かつ返信", refs=[("quoted", "901"), ("replied_to", "800")]),
            ],
            [src_long, src_quote],
        ),
    ]


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "x_api"

    def tearDown(self):
        self.tmp.cleanup()

    def write_input(self, name, pages):
        p = self.dir / name
        p.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
        return p

    def rows(self):
        out = {}
        for f in sorted(self.out.glob("posts_*.jsonl")):
            out[f.name] = [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()]
        return out

    def test_second_ingest_adds_nothing(self):
        inp = self.write_input("a.json", sample())
        r1 = ingest.ingest([inp], self.out)
        snapshot = {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")}
        r2 = ingest.ingest([inp], self.out)
        self.assertEqual((r1["added"], r1["store_after"]), (6, 6))
        self.assertEqual((r2["added"], r2["metrics_updated"], r2["unchanged"], r2["store_after"]), (0, 0, 6, 6))
        self.assertEqual(snapshot, {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")})

    def test_records_split_by_month_with_all_fields(self):
        ingest.ingest([self.write_input("a.json", sample())], self.out)
        rows = self.rows()
        self.assertEqual(sorted(rows), ["posts_2026-09.jsonl", "posts_2026-10.jsonl"])
        self.assertEqual([len(rows[k]) for k in sorted(rows)], [3, 3])
        for recs in rows.values():
            for rec in recs:
                self.assertEqual(tuple(rec), ingest.FIELDS)

    def test_kind_text_and_source(self):
        ingest.ingest([self.write_input("a.json", sample())], self.out)
        by_id = {r["post_id"]: r for recs in self.rows().values() for r in recs}
        self.assertEqual(
            {k: by_id[k]["kind"] for k in by_id},
            {"100": "original", "101": "retweet", "102": "quote", "110": "retweet", "111": "quote", "112": "reply"},
        )
        self.assertIsNone(by_id["110"]["text"])
        self.assertEqual(by_id["110"]["source_text"], "元投稿の全文")
        self.assertEqual(by_id["110"]["source_author"], "other")
        self.assertEqual(by_id["100"]["text"], "長文の全文")
        self.assertEqual(by_id["102"]["in_reply_to_id"], "800")
        self.assertEqual(by_id["102"]["source_post_id"], "901")
        self.assertEqual(by_id["111"]["url"], "https://x.com/me/status/111")

    def test_refetch_overwrites_metrics_only(self):
        ingest.ingest([self.write_input("a.json", sample(likes=0))], self.out, fetched_at="2026-10-03T03:00:00Z")
        changed = sample(likes=5)
        changed[0]["data"][0]["text"] = "書き換わった本文"
        r2 = ingest.ingest([self.write_input("b.json", changed)], self.out, fetched_at="2026-10-04T00:00:00Z")
        rec = next(r for recs in self.rows().values() for r in recs if r["post_id"] == "110")
        self.assertEqual((r2["added"], r2["metrics_updated"], r2["changed_non_metric_fields"]), (0, 1, 0))
        self.assertEqual(rec["metrics"]["like_count"], 5)
        self.assertEqual(rec["fetched_at"], "2026-10-03T03:00:00Z")

    def test_bundles_and_coverage(self):
        r = ingest.ingest([self.write_input("a.json", sample())], self.out)
        self.assertEqual(r["bundles"], {"source_ids_with_records": 2, "source_ids_with_2plus_records": 2})
        cov = r["source_coverage"]
        self.assertEqual((cov["rt_quote_total"], cov["source_in_includes"], cov["source_with_note_tweet"]), (4, 4, 2))

    def test_failure_keeps_cursor_and_posts(self):
        good = self.write_input("a.json", sample())
        ingest.ingest([good], self.out)
        state_before = json.loads((self.out / "state.json").read_text())
        posts_before = {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")}
        bad = self.write_input("bad.json", [{"meta": {}}])
        with self.assertRaises(ingest.IngestError):
            ingest.ingest([bad], self.out)
        state_after = json.loads((self.out / "state.json").read_text())
        self.assertEqual(state_after["newest_id"], state_before["newest_id"])
        self.assertIn("data 配列が無い", state_after["last_error"])
        self.assertEqual(posts_before, {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")})
        ingest.ingest([good], self.out)
        self.assertIsNone(json.loads((self.out / "state.json").read_text())["last_error"])

    def test_crash_while_replacing_posts_keeps_previous_files(self):
        ingest.ingest([self.write_input("a.json", sample())], self.out)
        state_before = json.loads((self.out / "state.json").read_text())
        posts_before = {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")}
        more = sample()
        more[0]["data"].append(tweet("999", "2026-10-05T00:00:00.000Z", text="新しい投稿"))
        real_replace = ingest.os.replace

        def failing_replace(src, dst):
            if Path(dst).name.startswith("posts_"):
                raise OSError("disk full")
            return real_replace(src, dst)

        ingest.os.replace = failing_replace
        try:
            with self.assertRaises(ingest.IngestError):
                ingest.ingest([self.write_input("b.json", more)], self.out)
        finally:
            ingest.os.replace = real_replace
        self.assertEqual(posts_before, {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")})
        self.assertEqual(list(self.out.glob(".*.tmp")), [])
        state_after = json.loads((self.out / "state.json").read_text())
        self.assertEqual(state_after["newest_id"], state_before["newest_id"])
        self.assertIn("disk full", state_after["last_error"])

    def test_crash_in_second_month_leaves_files_whole_and_cursor_unmoved(self):
        ingest.ingest([self.write_input("a.json", sample())], self.out)
        state_before = json.loads((self.out / "state.json").read_text())
        more = sample()
        more[0]["data"].append(tweet("998", "2026-09-29T00:00:00.000Z", text="9月の追加"))
        more[0]["data"].append(tweet("999", "2026-10-05T00:00:00.000Z", text="10月の追加"))
        real_replace = ingest.os.replace

        def failing_replace(src, dst):
            if Path(dst).name == "posts_2026-10.jsonl":
                raise OSError("disk full")
            return real_replace(src, dst)

        ingest.os.replace = failing_replace
        try:
            with self.assertRaises(ingest.IngestError):
                ingest.ingest([self.write_input("b.json", more)], self.out)
        finally:
            ingest.os.replace = real_replace
        ids = {r["post_id"] for recs in self.rows().values() for r in recs}
        self.assertIn("998", ids)
        self.assertNotIn("999", ids)
        self.assertEqual(json.loads((self.out / "state.json").read_text())["newest_id"], state_before["newest_id"])
        r = ingest.ingest([self.write_input("b.json", more)], self.out)
        self.assertEqual((r["added"], r["store_after"], r["state"]["newest_id"]), (1, 8, "999"))

    def test_missing_created_at_stops_before_writing(self):
        broken = sample()
        del broken[0]["data"][1]["created_at"]
        with self.assertRaises(ingest.IngestError) as ctx:
            ingest.ingest([self.write_input("a.json", broken)], self.out)
        self.assertIn("created_at", str(ctx.exception))
        self.assertEqual(list(self.out.glob("posts_*.jsonl")), [])

    def test_month_uses_utc_for_offset_timestamps(self):
        pages = [page([tweet("1", "2026-11-01T08:00:00+09:00"), tweet("2", "2026-10-31T23:30:00-01:00")])]
        ingest.ingest([self.write_input("a.json", pages)], self.out)
        rows = self.rows()
        self.assertEqual({k: [r["post_id"] for r in v] for k, v in rows.items()},
                         {"posts_2026-10.jsonl": ["1"], "posts_2026-11.jsonl": ["2"]})

    def test_missing_includes_keeps_source_fields_null(self):
        pages = [{"data": [tweet("5", "2026-10-01T00:00:00.000Z", text="RT @x: …", refs=[("retweeted", "4")])]}]
        r = ingest.ingest([self.write_input("a.json", pages)], self.out)
        rec = self.rows()["posts_2026-10.jsonl"][0]
        self.assertEqual((rec["source_post_id"], rec["source_text"], rec["source_author"]), ("4", None, None))
        self.assertEqual(r["source_coverage"]["source_missing_post_ids"], ["5"])

    def test_newest_id_compares_numerically(self):
        (self.out).mkdir()
        (self.out / "state.json").write_text(json.dumps({"newest_id": "99"}), encoding="utf-8")
        r = ingest.ingest([self.write_input("a.json", [page([tweet("100", "2026-10-01T00:00:00.000Z")])])], self.out)
        self.assertEqual(r["state"]["newest_id"], "100")
        (self.out / "state.json").write_text(json.dumps({"newest_id": "1000"}), encoding="utf-8")
        r = ingest.ingest([self.write_input("b.json", [page([tweet("200", "2026-10-01T00:00:00.000Z")])])], self.out)
        self.assertEqual(r["state"]["newest_id"], "1000")

    def test_corrupt_state_is_not_overwritten(self):
        self.out.mkdir()
        (self.out / "state.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(ingest.IngestError):
            ingest.ingest([self.write_input("a.json", sample())], self.out)
        self.assertEqual((self.out / "state.json").read_text(encoding="utf-8"), "{broken")
        self.assertEqual(list(self.out.glob("posts_*.jsonl")), [])
        report_path = self.dir / "report.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = ingest.main(["--input", str(self.dir / "a.json"), "--out", str(self.out), "--report", str(report_path)])
        self.assertEqual(code, 1)
        self.assertIn("state_error", json.loads(report_path.read_text(encoding="utf-8")))
        (self.out / "state.json").write_text(json.dumps({"newest_id": "abc"}), encoding="utf-8")
        with self.assertRaises(ingest.IngestError):
            ingest.ingest([self.write_input("a.json", sample())], self.out)
        self.assertEqual(list(self.out.glob("posts_*.jsonl")), [])

    def test_no_state_mode_leaves_cursor_to_caller(self):
        r = ingest.ingest([self.write_input("a.json", sample())], self.out, update_state=False)
        self.assertFalse((self.out / "state.json").exists())
        self.assertEqual((r["added"], r["newest_id_candidate"]), (6, "112"))

    def test_later_input_wins_for_metrics(self):
        old = self.write_input("old.json", sample(likes=1))
        new = self.write_input("new.json", sample(likes=7))
        ingest.ingest([old, new], self.out)
        rec = next(r for recs in self.rows().values() for r in recs if r["post_id"] == "110")
        self.assertEqual(rec["metrics"]["like_count"], 7)

    def test_files_are_for_the_user_only(self):
        report = self.dir / "report.json"
        old = os.umask(0o022)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ingest.main(["--input", str(self.write_input("a.json", sample())), "--out", str(self.out), "--report", str(report)])
        finally:
            os.umask(old)
        for f in [*self.out.glob("posts_*.jsonl"), self.out / "state.json", report]:
            self.assertEqual(f.stat().st_mode & 0o777, 0o600, f.name)

    def test_legacy_failure_happens_before_any_write(self):
        ingest.ingest([self.write_input("a.json", sample())], self.out)
        state_before = json.loads((self.out / "state.json").read_text())
        posts_before = {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")}
        more = sample()
        more[0]["data"].append(tweet("999", "2026-10-05T00:00:00.000Z"))
        with self.assertRaises(ingest.IngestError):
            ingest.ingest([self.write_input("b.json", more)], self.out, legacy=self.dir / "missing.json")
        self.assertEqual(posts_before, {f.name: f.read_bytes() for f in self.out.glob("posts_*.jsonl")})
        self.assertEqual(json.loads((self.out / "state.json").read_text())["newest_id"], state_before["newest_id"])

    def test_legacy_overlap_does_not_modify_file(self):
        legacy = self.dir / "old_list.json"
        legacy.write_text(json.dumps([{"id": "100"}, {"tweet": {"id": "900"}}, {"id_str": "5"}]), encoding="utf-8")
        r = ingest.ingest([self.write_input("a.json", sample())], self.out, legacy=legacy)
        self.assertEqual(r["legacy"]["post_id_overlap"], 1)
        self.assertEqual(r["legacy"]["source_post_id_overlap"], 1)
        self.assertEqual(r["legacy"]["sha256_before"], r["legacy"]["sha256_after"])


if __name__ == "__main__":
    unittest.main()
