"""分類の「実行する AI」local-llm と「中身の扱い」content_handling（init_db.py・plc_query.py・classify.py）。

土台は Registry ビューアの test_classify.py と同じ（一時 DB・一時 Layer・一時の語彙だけを使う）。
"""
import contextlib
import importlib.util
import io
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "experimental" / "registry-viewer" / "tests"))
from test_classify import INTENT, Base, classify, init_db  # noqa: E402


def load_plc():
    spec = importlib.util.spec_from_file_location("_content_plc_query", REPO / "core" / "db" / "plc_query.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ContentHandlingTests(Base):
    def _make_former(self):
        """v2.8.0 までの形（local-llm と中身の扱いが無い）に作り直し、行を1つずつ入れる"""
        conn = sqlite3.connect(self.db)
        conn.executescript("""
            DROP TABLE project_classification; DROP TABLE task_execution;
            CREATE TABLE project_classification (scope_id TEXT PRIMARY KEY, affiliation TEXT, kind TEXT,
                executor TEXT CHECK(executor IS NULL OR executor IN ('claude-code','codex','cursor')),
                source TEXT NOT NULL DEFAULT 'intent' CHECK(source IN ('intent','backfill')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')));
            CREATE TABLE task_execution (scope_id TEXT NOT NULL, task_id TEXT NOT NULL,
                executed_by TEXT NOT NULL CHECK(executed_by IN ('claude-code','codex','cursor')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')), PRIMARY KEY (scope_id, task_id));
            INSERT INTO project_classification VALUES ('L-OLD','private','dev','cursor','backfill','2099-01-01T00:00:00Z');
            INSERT INTO task_execution VALUES ('L-OLD','T001','codex','2099-01-01T00:00:00Z');
        """)
        conn.close()

    def test_migrate_adds_local_llm_and_content_handling(self):
        self._make_former()
        conn = sqlite3.connect(self.db)
        self.assertEqual(classify.outdated_tables(conn), ["project_classification", "task_execution"])
        done = init_db.migrate_classification_executors(conn)
        self.assertEqual(done, {"project_classification": (1, 1), "task_execution": (1, 1)})
        self.assertEqual(classify.outdated_tables(conn), [])
        q = "SELECT name, sql FROM sqlite_master WHERE name IN ('project_classification','task_execution')"
        got = {n: " ".join(s.split()) for n, s in conn.execute(q)}
        conn.close()
        fresh = sqlite3.connect(":memory:")
        init_db.create_classification_tables(fresh)  # 作り直した表と、新しく作った表が同じ形
        self.assertEqual(got, {n: " ".join(s.split()) for n, s in fresh.execute(q)})
        fresh.close()
        self.assertEqual(self.q("SELECT scope_id, affiliation, kind, executor, content_handling, source, updated_at FROM project_classification"),
                         [("L-OLD", "private", "dev", "cursor", None, "backfill", "2099-01-01T00:00:00Z")])
        self.assertEqual(self.q("SELECT * FROM task_execution"), [("L-OLD", "T001", "codex", "2099-01-01T00:00:00Z")])

    def test_old_db_can_be_read_but_not_written(self):
        self._make_former()
        d = self.layer("L-9203", "pj", "x", extra="classification:\n  affiliation: private\n  kind: dev\n  executor: codex\n")
        rc, out = self.run_cli("sync", "--layer", str(d), "--yes")
        self.assertNotEqual(rc, 0)
        self.assertIn("migrate --yes", out)
        rc, out = self.run_cli("show")
        self.assertEqual(rc, 0, out)

    def test_executor_and_content_handling_are_separate(self):
        for sid, ex, mark in (("L-9204", "local-llm", None), ("L-9205", "local-llm", "local-only"), ("L-9206", "claude-code", "local-only")):
            extra = f"classification:\n  affiliation: private\n  kind: dev\n  executor: {ex}\n" + (f"  content_handling: {mark}\n" if mark else "")
            d = self.layer(sid, sid.lower(), "x", extra=extra, backlog="tasks:\n  - id: T001\n    executed_by: local-llm\n")
            rc, out = self.run_cli("sync", "--layer", str(d), "--yes")
            self.assertEqual(rc, 0, out)
            self.assertEqual(self.q(f"SELECT executor, content_handling FROM project_classification WHERE scope_id='{sid}'"), [(ex, mark)])
        self.assertEqual(self.q("SELECT DISTINCT executed_by FROM task_execution"), [("local-llm",)])

    def test_content_handling_mistakes_are_not_synced(self):
        for n, line in enumerate(("content_handling: localonly", "content_handeling: local-only", "contnet_handing: local-only", "contnet_handing: localonly", "llm: local-only")):
            sid = f"L-921{n}"
            d = self.layer(sid, sid.lower(), "x", extra=f"classification:\n  affiliation: private\n  kind: dev\n  executor: codex\n  {line}\n")
            rc, out = self.run_cli("sync", "--layer", str(d), "--yes")
            self.assertEqual(rc, 1, out)
            self.assertIn("skipped", out)
            self.assertEqual(self.q(f"SELECT COUNT(*) FROM project_classification WHERE scope_id='{sid}'"), [(0,)])
        conn = sqlite3.connect(self.db)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO project_classification (scope_id, content_handling) VALUES ('X','open')")
        finally:
            conn.close()

    def test_misplaced_mark_is_not_silent(self):
        ok = "classification:\n  affiliation: private\n  kind: dev\n"
        for n, extra in enumerate((ok + "content_handling: local-only\n", "classification: local-only\n",
                                   ok + "  executor: local-only\n", ok + "Content_Handling: local_only\n",
                                   ok + "content_handling: localonly\n", "classification: [private]\n",
                                   "classifcation:\n  content_handling: localonly\n",
                                   "classifcation:\n  kind: dev\n  content_handling: local-only\n", "clasification:\n  x: local-only\n",
                                   "classification:\n  affiliation: nowhere\n  content_handling: local-only\n")):
            d = self.layer(f"L-922{n}", f"l-922{n}", "x", extra=extra)
            rc, out = self.run_cli("sync", "--layer", str(d), "--yes")
            self.assertEqual(rc, 1, extra + out)
            self.assertIn("印を Registry に写せていない", out)
        d = self.layer("L-9239", "l-9239", "x", extra=ok + "  executor_note: 覚え書き\n")
        self.assertEqual(self.run_cli("sync", "--layer", str(d), "--yes")[0], 0)

    def test_mark_on_existing_row_is_added_and_removed(self):
        d = self.layer("L-9230", "l-9230", "x", extra="classification:\n  affiliation: private\n  kind: dev\n")
        text = (d / "intent.yaml").read_text(encoding="utf-8")
        for body, want in ((text, None), (text.replace("  kind: dev\n", "  kind: dev\n  content_handling: local-only\n"), "local-only"), (text, None)):
            (d / "intent.yaml").write_text(body, encoding="utf-8")
            self.assertEqual(self.run_cli("sync", "--layer", str(d), "--yes")[0], 0)
            self.assertEqual(self.q("SELECT content_handling FROM project_classification WHERE scope_id='L-9230'"), [(want,)])

    def test_child_of_marked_parent_needs_mark(self):
        ok = "classification:\n  affiliation: private\n  kind: dev\n"
        parent = self.layer("L-9240", "l-9240", "x", extra=ok + "  content_handling: local-only\n")
        child = self.layer("L-9240-SG1", "l-9240-sg1", "x", extra=ok)
        f = child / "intent.yaml"
        f.write_text(f.read_text(encoding="utf-8").replace("parent_scope: null", 'parent_scope: "L-9240"'), encoding="utf-8")
        rc, out = self.run_cli("sync", "--layer", str(parent), "--layer", str(child), "--yes")
        self.assertEqual(rc, 1, out)
        rc, out = self.run_cli("sync", "--layer", str(child), "--yes")  # 親がRegistryにだけある
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.q("SELECT COUNT(*) FROM project_classification WHERE scope_id='L-9240-SG1'"), [(0,)])
        f.write_text(f.read_text(encoding="utf-8").replace("  kind: dev\n", "  kind: dev\n  content_handling: local-only\n"), encoding="utf-8")
        self.assertEqual(self.run_cli("sync", "--layer", str(child), "--yes")[0], 0)

    def test_marked_parent_is_found_by_folder_and_path(self):
        ok = "classification:\n  affiliation: private\n  kind: dev\n"
        parent = self.layer("L-9250", "l-9250", "x", extra=ok + "  content_handling: local-only\n")  # 親はまだRegistryに無い
        def child(folder, ref):
            folder.mkdir(parents=True)
            (folder / "intent.yaml").write_text(INTENT.format(sid=folder.name, name="子", goal="x", extra=ok)
                                                .replace("parent_scope: null", f'parent_scope: "{ref}"'), encoding="utf-8")
            return folder
        rel = os.path.relpath(parent, self.root)
        for name, folder, ref, want in (("下のフォルダ", parent / "sublayers" / "L-9250-A", "../../", 1), ("孫", parent / "sublayers" / "a" / "sublayers" / "L-9250-B", "", 1),
                                        ("相対パス", parent.parent / "L-9250-C", rel, 1), ("絶対パス", parent.parent / "L-9250-D", str(parent), 1),
                                        ("関係の無い案件", parent.parent / "L-9250-E", "L-0000", 0)):
            with self.subTest(name):
                d = child(folder, ref)
                rc, out = self.run_cli("sync", "--layer", str(d), "--yes")
                self.assertEqual(rc, want, out)
                self.assertEqual(self.q(f"SELECT COUNT(*) FROM project_classification WHERE scope_id='{d.name}'"), [(1 - want,)])

    def test_failed_migration_leaves_everything(self):
        self._make_former()
        real = sqlite3.connect(self.db)

        class Broken:  # 2つ目の表を移した所で止まる
            isolation_level = real.isolation_level

            def execute(self, q, *a):
                if q.startswith("DROP TABLE task_execution"):
                    raise sqlite3.OperationalError("止まった")
                return real.execute(q, *a)
        broken, before = Broken(), list(real.iterdump())
        real.isolation_level = None
        with self.assertRaises(sqlite3.OperationalError):
            init_db.migrate_classification_executors(broken)
        self.assertFalse(real.in_transaction)
        real.close()
        after = sqlite3.connect(self.db)
        self.assertEqual(list(after.iterdump()), before)
        after.close()

    def test_apply_keeps_content_handling(self):
        d = self.layer("L-9207", "keep", "実装", extra="classification:\n  affiliation: private\n  content_handling: local-only\n")
        row = {"scope_id": "L-9207", "decision": "approve", "affiliation": "private", "kind": "dev", "executor": "codex",
               "from": {"affiliation": "private", "kind": None, "executor": None}}
        res = classify.apply(self.root, self.db, classify.load_vocab(), {"kind": "classify.approval", "rows": [row]}, True, self.root / "log.jsonl")
        self.assertEqual(res[0]["result"], "applied", res)
        self.assertEqual(classify.layer_classification(d)[1],
                         {"affiliation": "private", "kind": "dev", "executor": "codex", "content_handling": "local-only"})

    def test_cli_migrate_keeps_rows_and_takes_a_backup(self):
        self._make_former()
        with mock.patch.object(classify, "_init_db_module", return_value=init_db):
            rc, out = self.run_cli("--state-dir", str(self.root / "st"), "migrate")
            self.assertEqual(rc, 0, out)
            self.assertIn("予定", out)
            self.assertFalse((self.root / "st").exists())
            rc, out = self.run_cli("--state-dir", str(self.root / "st"), "migrate", "--yes")
            self.assertEqual(rc, 0, out)
            self.assertIn("変更なし", self.run_cli("migrate", "--yes")[1])
        self.assertEqual(self.q("SELECT scope_id, executor, content_handling FROM project_classification"), [("L-OLD", "cursor", None)])
        self.assertEqual(len(list((self.root / "st").glob("*.db"))), 1)

    def test_former_init_db_is_not_used(self):
        """ビューアだけを新しくした環境: 古い init_db.py で古い形の表を作らない・作り直したことにしない"""
        former = self.root / "db"
        former.mkdir()
        (former / "init_db.py").write_text("CLASSIFICATION_EXECUTORS = ('codex',)\n\ndef create_classification_tables(conn):\n    raise SystemExit\n",
                                           encoding="utf-8")
        self._make_former()
        with mock.patch.object(classify, "DB_DIR", former):
            self.assertIsNone(classify._init_db_module())
            rc, out = self.run_cli("migrate", "--yes")
            self.assertEqual(rc, 2)
            self.assertIn("本体を更新", out)
            fresh = sqlite3.connect(":memory:")
            classify.create_tables(fresh)
            self.assertEqual(classify.outdated_tables(fresh), [])
            fresh.close()

    def test_same_values_in_both_places(self):
        self.assertEqual((classify.EXECUTORS, tuple(classify.CONTENT)), (init_db.CLASSIFICATION_EXECUTORS, init_db.CLASSIFICATION_CONTENT))

    def test_plc_query_classification(self):
        d = self.layer("L-9260", "l-9260", "x", extra="classification:\n  affiliation: c1\n  kind: dev\n  executor: codex\n  content_handling: local-only\n",
                       backlog="tasks:\n  - id: T001\n    executed_by: local-llm\n")
        self.layer("L-9261", "l-9261", "x")
        self.assertEqual(self.run_cli("sync", "--layer", str(d), "--yes")[0], 0)
        plc = load_plc()
        plc.DB_PATH = str(self.db)

        def show(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertFalse(plc.main(["plc_query.py", "classification", *args]))
            return out.getvalue()
        got = show("L-9260")
        for word in ("c1", "dev", "codex", "local-only", "local-llm"):
            self.assertIn(word, got)
        self.assertNotIn("L-9261", got)
        self.assertNotIn("秘密の顧客", got)
        self.assertIn("L-9261", show())
        self._make_former()
        self.assertIn("content_handling", show())
        conn = sqlite3.connect(self.db)
        conn.executescript("DROP TABLE project_classification; DROP TABLE task_execution;")
        conn.close()
        self.assertIn("分類の表がありません", show())


if __name__ == "__main__":
    unittest.main()
