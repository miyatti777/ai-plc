"""drive_result.py のテスト（会話の記録は合成。実際の会議の中身は使わない）。"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drive_result as dr  # noqa: E402

BODY_TOOL = "mcp__x__read_file_content"
FILES_TOOL = "mcp__x__search_files"


def use(uid, name, inp):
    return {"message": {"content": [{"type": "tool_use", "id": uid, "name": name, "input": inp}]}}


def result(uid, content, is_error=False, at="2026-01-01T00:00:00Z"):
    return {"timestamp": at,
            "message": {"content": [{"type": "tool_result", "tool_use_id": uid, "content": content, "is_error": is_error}]}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.projects = self.root / "projects"
        (self.projects / "p1").mkdir(parents=True)
        self.transcript = self.projects / "p1" / "s1.jsonl"
        self.out = self.root / "scratch" / "body.md"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rows):
        with open(self.transcript, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def run_cli(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return dr.main(list(args) + ["--projects-dir", str(self.projects), "--repo-root", str(self.repo)])


class BodyTest(Base):
    def test_body_saved_0600_and_last_read_wins(self):
        self.write([
            use("u1", BODY_TOOL, {"fileId": "F1"}),
            result("u1", json.dumps({"fileContent": "古い本文", "title": "t"})),
            use("u2", BODY_TOOL, {"fileId": "F2"}),
            result("u2", json.dumps({"fileContent": "別の文書", "title": "x"})),
            use("u3", BODY_TOOL, {"fileId": "F1"}),
            result("u3", [{"type": "text", "text": json.dumps({"fileContent": "新しい本文", "title": "t"})}]),
        ])
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", str(self.out)), 0)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "新しい本文")
        self.assertEqual(os.stat(self.out).st_mode & 0o777, 0o600)

    def test_not_found_and_error_result(self):
        self.write([use("u1", BODY_TOOL, {"fileId": "F1"}), result("u1", "Error: nope", is_error=True)])
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", str(self.out)), 3)
        self.assertEqual(self.run_cli("body", "--file-id", "F9", "--out", str(self.out)), 3)
        self.assertFalse(self.out.exists())

    def test_out_inside_repo_or_relative_refused(self):
        self.write([use("u1", BODY_TOOL, {"fileId": "F1"}), result("u1", json.dumps({"fileContent": "本文"}))])
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", str(self.repo / "x.md")), 1)
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", "x.md"), 1)
        self.assertFalse((self.repo / "x.md").exists())

    def test_long_result_saved_elsewhere_only_under_tool_results(self):
        saved_dir = self.transcript.with_suffix("") / "tool-results"
        saved_dir.mkdir(parents=True)
        saved = saved_dir / "r1.txt"
        saved.write_text(json.dumps({"fileContent": "長い本文", "title": "t"}), encoding="utf-8")
        outside = self.root / "other.txt"
        outside.write_text(json.dumps({"fileContent": "外のファイル"}), encoding="utf-8")
        self.write([
            use("u1", BODY_TOOL, {"fileId": "F1"}),
            result("u1", f"Error: result exceeds maximum allowed tokens. Output has been saved to {saved}.\nFormat: JSON"),
            use("u2", BODY_TOOL, {"fileId": "F2"}),
            result("u2", f"Output has been saved to {outside}.\n"),
        ])
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", str(self.out)), 0)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "長い本文")
        self.assertEqual(self.run_cli("body", "--file-id", "F2", "--out", str(self.root / "scratch" / "b2.md")), 3)

    def test_persisted_output_notice_only_under_tool_results(self):
        # 大きい結果の今の案内文（<persisted-output>）。後ろのプレビューに前の形の文があっても、案内文の保存先を使う
        def notice(path):
            return (f"<persisted-output>\nOutput too large (70.9KB). Full output saved to: {path}\n\n"
                    f"Preview (first 2KB):\n{{\"fileContent\": \"Output has been saved to {self.root}/decoy.txt.\n...\n</persisted-output>")

        saved_dir = self.transcript.with_suffix("") / "tool-results"
        saved_dir.mkdir(parents=True)
        outside = self.root / "other.txt"
        outside.write_text(json.dumps({"fileContent": "外のファイル"}), encoding="utf-8")
        rows = []
        for fid, name in (("F1", "r1.txt"), ("F2", "r2.json")):
            (saved_dir / name).write_text(json.dumps({"fileContent": f"長い本文 {fid}", "title": "t"}), encoding="utf-8")
            rows += [use(fid, BODY_TOOL, {"fileId": fid}), result(fid, notice(saved_dir / name))]
        rows += [use("u3", BODY_TOOL, {"fileId": "F3"}), result("u3", notice(outside)),
                 use("u4", BODY_TOOL, {"fileId": "F4"}), result("u4", notice(saved_dir / ".." / ".." / ".." / ".." / "other.txt"))]
        self.write(rows)
        for fid in ("F1", "F2"):
            self.assertEqual(self.run_cli("body", "--file-id", fid, "--out", str(self.out)), 0)
            self.assertEqual(self.out.read_text(encoding="utf-8"), f"長い本文 {fid}")
        for fid in ("F3", "F4"):
            out = self.root / "scratch" / f"{fid}.md"
            self.assertEqual(self.run_cli("body", "--file-id", fid, "--out", str(out)), 3)
            self.assertFalse(out.exists())

    def test_old_transcript_is_not_searched(self):
        self.write([use("u1", BODY_TOOL, {"fileId": "F1"}), result("u1", json.dumps({"fileContent": "本文"}))])
        old = 1_000_000_000
        os.utime(self.transcript, (old, old))
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", str(self.out)), 3)
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", str(self.out), "--transcript", str(self.transcript)), 0)


class AcrossTranscriptsTest(Base):
    def test_newest_call_wins_across_transcripts_and_broken_lines_skipped(self):
        # 別の会話の記録の方が後から更新されていても、呼び出しの時刻が新しい結果を使う
        (self.projects / "p2").mkdir()
        other = self.projects / "p2" / "s2.jsonl"
        with open(self.transcript, "w", encoding="utf-8") as f:
            f.write("{broken read_file_content\n")
            f.write(json.dumps(use("u1", BODY_TOOL, {"fileId": "F1"})) + "\n")
            f.write(json.dumps(result("u1", json.dumps({"fileContent": "今の会話"}), at="2026-01-02T10:00:00Z"), ensure_ascii=False) + "\n")
        with open(other, "w", encoding="utf-8") as f:
            f.write(json.dumps(use("u9", BODY_TOOL, {"fileId": "F1"})) + "\n")
            f.write(json.dumps(result("u9", json.dumps({"fileContent": "別の会話の古い結果"}), at="2026-01-02T09:00:00Z"), ensure_ascii=False) + "\n")
        self.assertEqual(self.run_cli("body", "--file-id", "F1", "--out", str(self.out)), 0)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "今の会話")


class FilesTest(Base):
    def test_files_by_exact_query_and_page(self):
        q = "parentId = 'X' and createdTime > '2026-01-01T00:00:00Z'"
        self.write([
            use("u1", FILES_TOOL, {"query": q}),
            result("u1", json.dumps({"files": [{"id": "a"}], "nextPageToken": "T2"})),
            use("u2", FILES_TOOL, {"query": q, "pageToken": "T2"}),
            result("u2", json.dumps({"files": [{"id": "b"}, {"id": "c"}]})),
            use("u3", FILES_TOOL, {"query": "parentId = 'Y'"}),
            result("u3", json.dumps({"files": []})),
        ])
        out1 = self.root / "scratch" / "p1.json"
        out2 = self.root / "scratch" / "p2.json"
        self.assertEqual(self.run_cli("files", "--query", q, "--out", str(out1)), 0)
        self.assertEqual([f["id"] for f in json.loads(out1.read_text(encoding="utf-8"))["files"]], ["a"])
        self.assertEqual(self.run_cli("files", "--query", q, "--page-token", "T2", "--out", str(out2)), 0)
        self.assertEqual(len(json.loads(out2.read_text(encoding="utf-8"))["files"]), 2)
        self.assertEqual(self.run_cli("files", "--query", q + " ", "--out", str(out1)), 3)

    def test_empty_object_result_is_kept(self):
        q = "parentId = 'X'"
        self.write([use("u1", FILES_TOOL, {"query": q}), result("u1", "{}")])
        out = self.root / "scratch" / "p.json"
        self.assertEqual(self.run_cli("files", "--query", q, "--out", str(out)), 0)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), {})


if __name__ == "__main__":
    unittest.main()
