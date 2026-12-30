"""apply_inbox のテスト（モックの受け口を一時フォルダに作る。ネットワークには接続しない）。

実行: python3 -m unittest discover -s experimental/x-ingest/tests
"""
import contextlib
import hashlib
import io
import json
import shlex
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import apply_inbox  # noqa: E402

ME = "1001"


def post(tid, created, author=ME, likes=0, refs=None):
    t = {"id": tid, "author_id": author, "created_at": created, "text": f"本文{tid}",
         "public_metrics": {"like_count": likes}}
    if refs:
        t["referenced_tweets"] = [{"type": k, "id": v} for k, v in refs]
    return t


def pages(*posts, includes_tweets=()):
    return [{"data": list(posts),
             "includes": {"tweets": list(includes_tweets), "users": [{"id": ME, "username": "sample_user"}]},
             "meta": {"result_count": len(posts)}}]


def hook(code=0, marker=None):
    body = "import os,sys\n"
    if marker:
        body += (f"open({str(marker)!r},'a').write(os.environ['X_INBOX_STEM']+' '+"
                 "str(os.path.exists(os.environ['X_INGEST_REPORT']))+'\\n')\n")
    body += f"sys.exit({code})"
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(body)}"


class InboxCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.inbox = self.dir / "_x_inbox"
        self.stock = self.dir / "x_api"
        self.stock.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, stem, raw, *, raw_bytes=None, manifest_overrides=None, skip=()):
        pending = self.inbox / "pending"
        pending.mkdir(parents=True, exist_ok=True)
        body = raw_bytes if raw_bytes is not None else json.dumps(raw, ensure_ascii=False).encode()
        data = [t for p in raw for t in p["data"]] if raw_bytes is None else []
        manifest = {
            "schema": apply_inbox.SCHEMA,
            "fetched_at": apply_inbox.stem_to_iso(stem),
            "user_id": ME,
            "posts": len(data),
            "truncated": False,
            "raw_file": stem + ".json",
            "raw_sha256": hashlib.sha256(body).hexdigest(),
            "run_file": stem + ".run.json",
        }
        manifest.update(manifest_overrides or {})
        if "raw" not in skip:
            (pending / (stem + ".json")).write_bytes(body)
        if "manifest" not in skip:
            (pending / (stem + ".manifest.json")).write_text(json.dumps(manifest), encoding="utf-8")
        if "run" not in skip:
            (pending / (stem + ".run.json")).write_text(json.dumps({"status": "ok"}), encoding="utf-8")
        return manifest

    def run_apply(self, classify=None):
        return apply_inbox.apply(self.inbox, self.stock, ME, classify_cmd=classify)

    def rows(self):
        out = {}
        for f in sorted(self.stock.glob("posts_*.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                rec = json.loads(line)
                out[rec["post_id"]] = rec
        return out

    def snapshot_stock(self):
        return {str(p.relative_to(self.stock)): p.read_bytes() for p in sorted(self.stock.rglob("*")) if p.is_file()}

    def names(self, sub):
        d = self.inbox / sub
        return sorted(p.name for p in d.iterdir() if p.is_file()) if d.is_dir() else []

    def state(self):
        return json.loads((self.stock / "state.json").read_text())


class StoreTest(InboxCase):
    STEM = "2026-10-19T004500Z"
    RAW = pages(post("101", "2026-10-18T10:00:00.000Z"), post("102", "2026-10-18T11:00:00.000Z"))

    def test_raw_is_kept_byte_for_byte(self):
        body = json.dumps(self.RAW, ensure_ascii=False, indent=1).encode()
        self.put(self.STEM, self.RAW, raw_bytes=body, manifest_overrides={"posts": 2})
        code, report = self.run_apply(hook())
        res = report["results"][0]
        self.assertEqual((code, res["status"], res["ingest"]["added"], res["ingest"]["store_after"]), (0, "applied", 2, 2))
        self.assertEqual((self.stock / "raw/2026-10" / (self.STEM + ".json")).read_bytes(), body)
        self.assertEqual({r["fetched_at"] for r in self.rows().values()}, {"2026-10-19T00:45:00Z"})
        self.assertEqual(self.state()["newest_id"], "102")
        self.assertEqual(self.names("pending"), [])
        self.assertIn(self.STEM + ".result.json", self.names("applied"))

    def test_second_receipt_is_duplicate(self):
        self.put(self.STEM, self.RAW)
        self.run_apply(hook())
        posts_before = (self.stock / "posts_2026-10.jsonl").read_bytes()
        self.put(self.STEM, self.RAW)
        code, report = self.run_apply(hook())
        res = report["results"][0]
        self.assertEqual((code, res["status"], res["duplicate_of"]), (0, "duplicate", self.STEM))
        self.assertEqual((self.stock / "posts_2026-10.jsonl").read_bytes(), posts_before)
        self.assertEqual(self.names("pending"), [])
        self.assertTrue(any(".duplicate-" in n for n in self.names("applied")))


class CommandLineTest(InboxCase):
    def call(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return apply_inbox.main(["--inbox", str(self.inbox), *args])

    def test_store_and_user_id_are_required(self):
        for args in ((), ("--stock", str(self.stock)), ("--user-id", ME), ("--stock", str(self.stock), "--user-id", "@sample")):
            with self.subTest(args=args), self.assertRaises(SystemExit) as ctx:
                self.call(*args)
            self.assertEqual(ctx.exception.code, 2)
        self.assertFalse(self.inbox.exists())

    def test_runs_with_arguments_and_rejects_another_account(self):
        self.put("2026-10-20T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z")))
        self.assertEqual(self.call("--stock", str(self.stock), "--user-id", ME, "--classify-cmd", hook()), 0)
        self.put("2026-10-21T213000Z", pages(post("102", "2026-10-21T10:00:00.000Z")))
        self.assertEqual(self.call("--stock", str(self.stock), "--user-id", "1002", "--classify-cmd", hook()), 1)
        self.assertNotIn("102", self.rows())


class RejectBase(InboxCase):
    STEM = "2026-10-20T213000Z"

    def setUp(self):
        super().setUp()
        self.put("2026-10-19T213000Z", pages(post("100", "2026-10-19T10:00:00.000Z")))
        self.assertEqual(self.run_apply(hook())[0], 0)
        self.inbox_applied = self.names("applied")

    def assert_rejected(self, reason_part):
        before = self.snapshot_stock()
        code, report = self.run_apply(hook())
        self.assertEqual(code, 1)
        res = report["results"][0]
        self.assertEqual(res["status"], "failed")
        self.assertIn(reason_part, res["reason"])
        self.assertEqual(self.snapshot_stock(), before)
        self.assertIn(self.STEM + ".result.json", self.names("failed"))
        self.assertEqual(self.names("pending"), [])
        saved = json.loads((self.inbox / "failed" / (self.STEM + ".result.json")).read_text())
        self.assertEqual(saved["stage"], "validate")
        return saved


class RejectTest(RejectBase):
    def test_manifest_missing(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")), skip=("manifest",))
        self.assert_rejected("manifest が無い")

    def test_sha_mismatch(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")), manifest_overrides={"raw_sha256": "0" * 64})
        self.assert_rejected("sha256 が manifest と合わない")

    def test_wrapper_line_left(self):
        body = ("Tool result:\n" + json.dumps(pages(post("101", "2026-10-20T10:00:00.000Z")))).encode()
        self.put(self.STEM, None, raw_bytes=body, manifest_overrides={"posts": 1})
        self.assert_rejected("JSON として読めない")

    def test_foreign_author_in_data(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z"), post("102", "2026-10-20T11:00:00.000Z", author="999")))
        self.assert_rejected("対象のアカウント以外の投稿")

    def test_truncated(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")), manifest_overrides={"truncated": True})
        self.assert_rejected("truncated")

    def test_same_name_different_content_in_stock_raw(self):
        conflict = self.stock / "raw/2026-10" / (self.STEM + ".json")
        conflict.parent.mkdir(parents=True, exist_ok=True)
        conflict.write_text("[]", encoding="utf-8")
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")))
        self.assert_rejected("同名で中身の違うファイル")

    def test_fetched_at_must_match_name(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")), manifest_overrides={"fetched_at": "2026-10-20T21:31:00Z"})
        self.assert_rejected("fetched_at")

    def test_posts_count_must_match(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")), manifest_overrides={"posts": 2})
        self.assert_rejected("posts")


class MalformedInputTest(RejectBase):
    def test_non_dict_post_goes_to_failed(self):
        self.put(self.STEM, None, raw_bytes=json.dumps([{"data": [1], "includes": {}}]).encode(),
                 manifest_overrides={"posts": 1})
        self.assert_rejected("投稿でない要素")

    def test_broken_override_goes_to_failed(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")))
        (self.inbox / "pending" / (self.STEM + ".override.json")).write_text("{", encoding="utf-8")
        self.assert_rejected("override")

    def test_posts_must_be_int_not_bool(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")), manifest_overrides={"posts": True})
        self.assert_rejected("整数")

    def test_symlink_is_rejected(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")))
        raw = self.inbox / "pending" / (self.STEM + ".json")
        real = self.dir / "elsewhere.json"
        raw.rename(real)
        raw.symlink_to(real)
        self.assert_rejected("シンボリックリンク")


class DuplicateAndOrderGuardTest(InboxCase):
    def test_resend_after_applied_is_cleaned_is_not_ingested_again(self):
        stem = "2026-10-20T213000Z"
        raw = pages(post("101", "2026-10-20T10:00:00.000Z", likes=1))
        self.put(stem, raw)
        self.run_apply(hook())
        self.put("2026-10-21T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z", likes=9)))
        self.run_apply(hook())
        shutil.rmtree(self.inbox / "applied")
        ledger = [json.loads(x) for x in (self.stock / "raw/applied.jsonl").read_text().splitlines()]
        self.assertEqual([e["stem"] for e in ledger], [stem, "2026-10-21T213000Z"])
        posts_before = (self.stock / "posts_2026-10.jsonl").read_bytes()
        marker = self.dir / "hook.log"

        self.put(stem, raw)
        code, report = self.run_apply(hook(marker=marker))
        res = report["results"][0]
        self.assertEqual((code, res["status"], res["resumed_after_interruption"]), (0, "applied", True))

        self.put("2026-10-22T213000Z", raw)
        code, report = self.run_apply(hook(marker=marker))
        res = report["results"][0]
        self.assertEqual((code, res["status"], res["duplicate_of"]), (0, "duplicate", stem))
        dup_dirs = list((self.inbox / "applied/duplicates").iterdir())
        self.assertEqual(sorted(p.name for p in dup_dirs[0].iterdir()),
                         ["2026-10-22T213000Z.json", "2026-10-22T213000Z.manifest.json", "2026-10-22T213000Z.run.json"])

        self.assertFalse(marker.exists())
        self.assertEqual((self.stock / "posts_2026-10.jsonl").read_bytes(), posts_before)
        self.assertEqual(self.rows()["101"]["metrics"]["like_count"], 9)

    def test_same_name_different_content_after_cleanup_goes_through_validation(self):
        stem = "2026-10-20T213000Z"
        self.put(stem, pages(post("101", "2026-10-20T10:00:00.000Z")))
        self.run_apply(hook())
        for suffix in (".json", ".manifest.json", ".run.json"):
            (self.inbox / "applied" / (stem + suffix)).unlink()
        self.put(stem, pages(post("999", "2026-10-20T12:00:00.000Z")))
        code, report = self.run_apply(hook())
        res = report["results"][0]
        self.assertEqual((code, res["status"]), (1, "failed"))
        self.assertIn("同名で中身の違うファイル", res["reason"])
        self.assertNotIn("999", self.rows())

    def test_corrupt_ledger_stops(self):
        (self.stock / "raw").mkdir()
        (self.stock / "raw/applied.jsonl").write_text("{broken\n", encoding="utf-8")
        self.put("2026-10-20T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z")))
        code, report = self.run_apply(hook())
        self.assertEqual((code, report["status"]), (1, "error"))
        self.assertEqual(len(self.names("pending")), 3)

    def test_older_fetch_after_newer_is_rejected_unless_accepted(self):
        self.put("2026-10-21T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z", likes=9)))
        self.run_apply(hook())
        self.put("2026-10-20T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z", likes=1)))
        before = self.snapshot_stock()
        code, report = self.run_apply(hook())
        self.assertEqual((code, report["results"][0]["status"]), (1, "failed"))
        self.assertIn("より古い", report["results"][0]["reason"])
        self.assertEqual(self.snapshot_stock(), before)
        self.assertEqual(apply_inbox.requeue(self.inbox, "2026-10-20T213000Z", accept_out_of_order=True,
                                             note="承知で取り込む")[0], 0)
        code, report = self.run_apply(hook())
        self.assertEqual((code, report["results"][0]["status"]), (0, "applied"))

    def test_requeue_respects_lock(self):
        with apply_inbox.inbox_lock(self.inbox) as got:
            self.assertTrue(got)
            code, rq = apply_inbox.requeue(self.inbox, "2026-10-20T213000Z")
            code2, rep = self.run_apply(hook())
        self.assertEqual((code, rq["status"], code2, rep["status"]), (1, "locked", 1, "locked"))


class InterruptionTest(InboxCase):
    STEM = "2026-10-20T213000Z"

    def test_crash_after_ledger_before_result_is_finished_without_reingest(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")))
        with mock.patch.object(apply_inbox, "write_result", side_effect=OSError("停止")):
            with self.assertRaises(OSError):
                self.run_apply(hook())
        self.assertEqual(len(self.names("pending")), 3)
        self.assertFalse((self.stock / "state.json").exists())
        posts_before = (self.stock / "posts_2026-10.jsonl").read_bytes()
        marker = self.dir / "hook.log"
        code, report = self.run_apply(hook(marker=marker))
        res = report["results"][0]
        self.assertEqual((code, res["status"], res["resumed_after_interruption"]), (0, "applied", True))
        self.assertFalse(marker.exists())
        self.assertEqual((self.stock / "posts_2026-10.jsonl").read_bytes(), posts_before)
        self.assertEqual(self.names("pending"), [])
        self.assertIn(self.STEM + ".result.json", self.names("applied"))
        self.assertEqual(self.state()["newest_id"], "101")

    def test_crash_in_middle_of_move_is_completed(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")))
        self.run_apply(hook())
        for suffix in (".manifest.json", ".run.json"):
            (self.inbox / "applied" / (self.STEM + suffix)).rename(self.inbox / "pending" / (self.STEM + suffix))
        code, report = self.run_apply(hook())
        res = report["results"][0]
        self.assertEqual((code, res["status"], res.get("resumed_after_interruption")), (0, "applied", True))
        self.assertEqual(self.names("pending"), [])
        self.assertEqual(self.names("failed"), [])
        self.assertEqual(len([n for n in self.names("applied") if n.startswith(self.STEM)]), 4)

    def test_partial_move_with_different_content_is_not_resumed(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")))
        self.run_apply(hook())
        for suffix in (".json", ".manifest.json", ".run.json"):
            (self.inbox / "applied" / (self.STEM + suffix)).unlink()
        self.put(self.STEM, pages(post("999", "2026-10-20T12:00:00.000Z")), skip=("run",))
        code, report = self.run_apply(hook())
        res = report["results"][0]
        self.assertEqual((code, res["status"]), (1, "failed"))
        self.assertNotIn("999", self.rows())


class LockFileTest(InboxCase):
    def setUp(self):
        super().setUp()
        self.locks = self.dir / "locks"
        self.locks.mkdir()
        patcher = mock.patch.object(apply_inbox.tempfile, "gettempdir", return_value=str(self.locks))
        patcher.start()
        self.addCleanup(patcher.stop)

    def lock_file(self):
        with apply_inbox.inbox_lock(self.inbox) as got:
            self.assertTrue(got)
        [path] = self.locks.iterdir()
        return path

    def test_a_link_at_the_lock_name_is_refused_and_its_target_is_kept(self):
        path = self.lock_file()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        path.unlink()
        target = self.dir / "note.txt"
        target.write_text("keep", encoding="utf-8")
        path.symlink_to(target)
        for more in (["--stock", str(self.stock), "--user-id", ME], ["--requeue", "2026-10-19T004500Z"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = apply_inbox.main(["--inbox", str(self.inbox), *more])
            self.assertEqual((code, json.loads(out.getvalue())["status"]), (1, "error"))
            self.assertIn("ロックファイル", json.loads(out.getvalue())["reason"])
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")

    def test_an_existing_lock_file_is_not_emptied(self):
        path = self.lock_file()
        path.write_text("keep", encoding="utf-8")
        self.lock_file()
        self.assertEqual(path.read_text(encoding="utf-8"), "keep")

    def test_a_named_pipe_does_not_hang(self):
        path = self.lock_file()
        path.unlink()
        apply_inbox.os.mkfifo(path)
        with self.assertRaises(apply_inbox.LockError):
            with apply_inbox.inbox_lock(self.inbox):
                pass


class PrivateFilesTest(InboxCase):
    def test_everything_written_is_for_the_user_only(self):
        stem = "2026-10-19T004500Z"
        self.put(stem, pages(post("101", "2026-10-18T10:00:00.000Z")))
        report = self.dir / "report.json"
        with contextlib.redirect_stdout(io.StringIO()):
            code = apply_inbox.main(["--inbox", str(self.inbox), "--stock", str(self.stock), "--user-id", ME,
                                     "--classify-cmd", hook(), "--report", str(report)])
        self.assertEqual(code, 0)
        made = [p for p in self.stock.rglob("*") if p.is_file()] + [self.inbox / "applied" / (stem + ".result.json"), report]
        self.assertGreaterEqual(len(made), 5)
        for f in made:
            self.assertEqual(f.stat().st_mode & 0o777, 0o600, f.name)


class BlockAndRequeueTest(InboxCase):
    def test_failed_blocks_later_and_requeue_reprocesses(self):
        bad = "2026-10-20T213000Z"
        later = "2026-10-21T213000Z"
        self.put(bad, pages(post("101", "2026-10-20T10:00:00.000Z"), post("102", "2026-10-20T11:00:00.000Z", author="999")))
        self.put(later, pages(post("103", "2026-10-21T10:00:00.000Z")))
        code, report = self.run_apply(hook())
        self.assertEqual((code, report["status"], len(report["results"])), (1, "failed", 1))
        self.assertEqual(self.names("pending"), [later + ".json", later + ".manifest.json", later + ".run.json"])

        code, report = self.run_apply(hook())
        self.assertEqual((code, report["status"]), (1, "blocked_by_failed"))
        self.assertEqual(self.names("pending"), [later + ".json", later + ".manifest.json", later + ".run.json"])
        self.assertFalse((self.stock / "state.json").exists())

        fixed = pages(post("101", "2026-10-20T10:00:00.000Z"))
        body = json.dumps(fixed).encode()
        failed = self.inbox / "failed"
        (failed / (bad + ".json")).write_bytes(body)
        m = json.loads((failed / (bad + ".manifest.json")).read_text())
        m.update({"raw_sha256": hashlib.sha256(body).hexdigest(), "posts": 1})
        (failed / (bad + ".manifest.json")).write_text(json.dumps(m))

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(apply_inbox.main(["--inbox", str(self.inbox), "--requeue", bad]), 0)
        self.assertEqual(self.names("failed"), [])
        self.assertEqual(len(list((failed / "resolved").iterdir())), 1)

        code, report = self.run_apply(hook())
        self.assertEqual((code, [r["status"] for r in report["results"]]), (0, ["applied", "applied"]))
        self.assertEqual(sorted(self.rows()), ["101", "103"])
        self.assertEqual(self.state()["newest_id"], "103")

    def test_truncated_requeued_with_accept(self):
        stem = "2026-10-20T213000Z"
        self.put(stem, pages(post("101", "2026-10-20T10:00:00.000Z")), manifest_overrides={"truncated": True})
        self.assertEqual(self.run_apply(hook())[0], 1)
        code, rq = apply_inbox.requeue(self.inbox, stem, accept_truncated=True, note="gap を埋めた")
        self.assertEqual(code, 0)
        self.assertIn(stem + ".override.json", rq["moved_to_pending"])
        code, report = self.run_apply(hook())
        res = report["results"][0]
        self.assertEqual((code, res["status"], res["accepted_truncated"]), (0, "applied", True))
        self.assertIn(stem + ".override.json", self.names("applied"))


class ClassifyHookTest(InboxCase):
    STEM = "2026-10-20T213000Z"

    def test_without_hook_stops_at_ingest_and_rerun_has_no_duplicates(self):
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z"), post("102", "2026-10-20T11:00:00.000Z")))
        code, report = self.run_apply()
        self.assertEqual((code, report["status"]), (2, "pending_classification"))
        self.assertEqual(len(self.names("pending")), 3)
        self.assertEqual(len(self.rows()), 2)
        self.assertFalse((self.stock / "state.json").exists())

        code, report = self.run_apply()
        self.assertEqual(code, 2)
        self.assertEqual(report["results"][0]["ingest"]["added"], 0)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(report["results"][0]["stock_raw"]["action"], "already_present")

        marker = self.dir / "hook.log"
        code, report = self.run_apply(hook(marker=marker))
        self.assertEqual((code, report["results"][0]["status"]), (0, "applied"))
        self.assertEqual(marker.read_text(), f"{self.STEM} True\n")
        self.assertEqual(self.state()["newest_id"], "102")
        self.assertIsNone(self.state()["last_error"])

    def test_hook_failure_moves_to_failed_and_keeps_cursor(self):
        self.put("2026-10-19T213000Z", pages(post("100", "2026-10-19T10:00:00.000Z")))
        self.run_apply(hook())
        self.put(self.STEM, pages(post("101", "2026-10-20T10:00:00.000Z")))
        code, report = self.run_apply(hook(code=3))
        res = report["results"][0]
        self.assertEqual((code, res["status"], res["stage"]), (1, "failed", "classify"))
        self.assertEqual(self.state()["newest_id"], "100")
        self.assertIn("終了コード 3", self.state()["last_error"])
        self.assertIn(self.STEM + ".json", self.names("failed"))


class OrderTest(InboxCase):
    def test_processed_in_fetch_order_later_metrics_win(self):
        self.put("2026-10-21T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z", likes=9)))
        self.put("2026-10-20T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z", likes=1)))
        code, report = self.run_apply(hook())
        self.assertEqual([r["stem"] for r in report["results"]], ["2026-10-20T213000Z", "2026-10-21T213000Z"])
        self.assertEqual(self.rows()["101"]["metrics"]["like_count"], 9)
        self.assertEqual(self.rows()["101"]["fetched_at"], "2026-10-20T21:30:00Z")

    def test_includes_only_page_is_allowed(self):
        src = post("900", "2026-10-01T00:00:00.000Z", author="2")
        raw = pages(post("101", "2026-10-20T10:00:00.000Z", refs=[("retweeted", "900")]))
        raw.append({"data": [], "includes": {"tweets": [src], "users": [{"id": "2", "username": "other"}]}})
        self.put("2026-10-20T213000Z", raw)
        code, _ = self.run_apply(hook())
        self.assertEqual(code, 0)
        rec = self.rows()["101"]
        self.assertEqual((rec["kind"], rec["source_post_id"], rec["source_author"]), ("retweet", "900", "other"))
        self.assertNotIn("900", self.rows())


class NoNetworkTest(InboxCase):
    def test_runs_with_sockets_disabled(self):
        self.put("2026-10-20T213000Z", pages(post("101", "2026-10-20T10:00:00.000Z")))
        with mock.patch.object(socket, "socket", side_effect=AssertionError("ネットワーク接続を試みた")):
            code, _ = self.run_apply(hook())
        self.assertEqual(code, 0)

    def test_empty_inbox_is_ok(self):
        code, report = self.run_apply(hook())
        self.assertEqual((code, report["status"], report["results"]), (0, "ok", []))


if __name__ == "__main__":
    unittest.main()
