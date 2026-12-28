"""quick_items.py と plc_query.py quick（軽い頼みごとの記録と一覧）。

どの DB も一時の SQLite、どの Flow も一時フォルダ。利用者のリポジトリの DB・設定は開かない。
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

try:  # unittest discovery imports test modules as top-level modules.
    from .test_sync_harness import DB_DIR
    from .test_post_migration_ops import _T012Base
except ImportError:  # pragma: no cover - exercised by discovery invocation.
    from test_sync_harness import DB_DIR
    from test_post_migration_ops import _T012Base

sys.path.insert(0, str(DB_DIR))
import quick_items  # noqa: E402

TZ = datetime.timezone(datetime.timedelta(hours=9), "JST")
NOW = datetime.datetime(2099, 1, 15, 10, 30, tzinfo=TZ)
ME = "claude-code"
DAY_DIR = "209901/2099-01-15/quick/"


class _QuickBase(_T012Base):
    config = "quick:\n  enabled: true\n"

    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.project = self.root / "project"
        (self.project / ".ai-plc").mkdir(parents=True)
        self.set_config(self.config)
        self.plc.QUICK_ROOT = str(self.project)
        self.plc._now = lambda: NOW
        self.flow = self.project / "Flow"
        self._create_legacy_db()
        with closing(self._connect()) as conn:
            quick_items.create_table(conn)

    def set_config(self, text):
        (self.project / ".ai-plc" / "config.yaml").write_text(text, encoding="utf-8")

    def quick(self, *args):
        return self._plc("quick", *args)

    def add(self, *extra, agent=ME, title="手順書の目次を直す", words="目次を章ごとにそろえて"):
        return self.quick("add", "--agent", agent, *extra, title, words)

    def item(self, quick_id):
        return self._row("SELECT * FROM quick_items WHERE quick_id=?", (quick_id,))

    def files(self):
        if not self.flow.exists():
            return {}
        return {p.relative_to(self.flow).as_posix(): p.read_text(encoding="utf-8")
                for p in sorted(self.flow.rglob("*")) if p.is_file()}

    def snapshot(self):
        with closing(self._connect()) as conn:
            return [tuple(r) for r in conn.execute("SELECT * FROM quick_items ORDER BY id")], self.files()


class AddDoneTest(_QuickBase):
    def test_add_then_done(self):
        code, out = self.add("--requested-by", "依頼者", "--via", "codex", "--due", "2099-01-20",
                             "--requested-at", "2099-01-15T00:53:00Z", "--related", "L-0114-2")
        self.assertEqual(0, code, out)
        self.assertIn("[ID] Q-0115 で受けます", out)
        self.assertIn("「文脈」", out)
        row = self.item("Q-0115")
        self.assertEqual(("doing", "Flow/" + DAY_DIR + "Q-0115.md", "2099-01-20", "L-0114-2"),
                         (row["status"], row["file_path"], row["due"], row["related_scope"]))
        fm, body = quick_items.parse_frontmatter(self.files()[DAY_DIR + "Q-0115.md"])
        self.assertEqual({"quick_id": "Q-0115", "status": "doing", "agent": ME, "requested_by": "依頼者",
                          "via": "codex", "due": "2099-01-20", "related": ["L-0114-2"]},
                         {k: fm[k] for k in ("quick_id", "status", "agent", "requested_by", "via", "due", "related")})
        self.assertIn("> 目次を章ごとにそろえて", body)
        self.assertIn("2099-01-15 09:53 JST（codex 経由）", body)
        code, out = self.quick("done", "Q-0115", "--as", ME, "--result", "章ごとに\nそろえた")
        self.assertEqual(0, code, out)
        row = self.item("Q-0115")
        self.assertEqual(("done", "章ごとに そろえた", "2099-01-15T10:30:00+09:00"),
                         (row["status"], row["result"], row["closed_at"]))
        text = self.files()[DAY_DIR + "Q-0115.md"]
        self.assertEqual("done", quick_items.parse_frontmatter(text)[0]["status"])
        self.assertTrue(text.endswith("- 2099-01-15 10:30 JST done: 章ごとに そろえた\n"))
        self.assertEqual(0, self.quick("check")[0])

    def test_context_is_written_or_marked_empty(self):
        self.add("--context", "古い版と見比べた")
        self.add()
        self.assertIn("## 文脈\n- 古い版と見比べた\n", self.files()[DAY_DIR + "Q-0115.md"])
        self.assertIn(quick_items.CONTEXT_BLANK, self.files()[DAY_DIR + "Q-0115-2.md"])
        for n, args in (("Q-0115", ("done", "--result", "x")), ("Q-0115-2", ("drop", "--reason", "x"))):
            self.assertEqual(0, self.quick(args[0], n, "--as", ME, *args[1:])[0])
        self.assertIn("- 古い版と見比べた\n", self.files()[DAY_DIR + "Q-0115.md"])
        text = self.files()[DAY_DIR + "Q-0115-2.md"]
        self.assertIn("## 文脈\n- （記入なし）\n", text)
        self.assertNotIn(quick_items.CONTEXT_BLANK, text)

    def test_headings_inside_the_words_are_not_taken_for_sections(self):
        words = "この見出しを直して\n\n## 結果 / 次にやること\n## 文脈\n---\nstatus: x"
        self.assertEqual(0, self.add(words=words)[0])
        self.assertEqual(0, self.quick("done", "Q-0115", "--as", ME, "--result", "直した")[0])
        text = self.files()[DAY_DIR + "Q-0115.md"]
        self.assertIn("> ## 結果 / 次にやること\n> ## 文脈\n> ---\n> status: x\n", text)
        self.assertTrue(text.endswith("done: 直した\n"))
        self.assertEqual(0, self.quick("check")[0])

    def test_words_from_stdin_are_kept_as_written(self):
        words = "--json を `echo X` と $(echo Y) と \"$HOME\" で\n\n## 文脈\n'終わり'"
        with mock.patch("sys.stdin", io.StringIO(words + "\n")):
            code, out = self.quick("add", "--agent", ME, "--words-stdin", "手順書の目次を直す")
        self.assertEqual(0, code, out)
        self.assertIn("\n".join("> " + x if x else ">" for x in words.split("\n")) + "\n—", self.files()[DAY_DIR + "Q-0115.md"])

    def test_words_from_stdin_refusals(self):
        before = self.snapshot()
        for text, rest in (("  \n", ("題名",)), ("言葉", ("題名", "引数の言葉")), ("言葉", ()), ("言葉", (" ",))):
            with self.subTest(text=text, rest=rest), mock.patch("sys.stdin", io.StringIO(text)):
                code, out = self.quick("add", "--agent", ME, "--words-stdin", *rest)
                self.assertEqual(2, code)
                self.assertIn("QUICK_USAGE", out)
        self.assertEqual(before, self.snapshot())

    def test_json_and_open_status(self):
        code, out = self.add("--tag", "mokuj", "--status", "open", "--json")
        data = json.loads(out)  # 標準出力は JSON だけ
        self.assertEqual((0, "Q-0115-mokuj", "mokuj", 1, "open", None),
                         (code, data["quick_id"], data["tag"], data["n"], data["status"], data["branch"]))
        self.assertTrue(Path(data["file"]).is_file())

    def test_update_and_drop(self):
        self.add("--tag", "aaa")
        self.assertEqual(0, self.quick("update", "aaa", "--as", ME, "--status", "open", "--due", "2099-01-30")[0])
        self.assertEqual(0, self.quick("update", "aaa", "--as", ME, "--no-due", "--agent", "codex")[0])
        row, text = self.item("Q-0115-aaa"), self.files()[DAY_DIR + "Q-0115-aaa.md"]
        fm = quick_items.parse_frontmatter(text)[0]
        self.assertEqual([("open", None, "codex")] * 2, [(x["status"], x["due"], x["agent"]) for x in (row, fm)])
        self.assertIn("agent claude-code→codex", text)
        self.assertEqual(0, self.quick("drop", "aaa", "--as", "codex", "--reason", "不要になった")[0])
        self.assertEqual("dropped", self.item("Q-0115-aaa")["status"])

    def test_numbers_and_tags(self):
        with closing(self._connect()) as conn:
            conn.executemany("INSERT INTO projects (scope_id, name, status) VALUES (?, 'x', 'active')",
                             [("L-0115",), ("L-0115-2-aaa",)])
            conn.commit()
        self.assertIn("[ID] Q-0115 ", self.add()[1])  # 番号は quick だけで数える
        self.assertIn("[ID] Q-0115-2-aa2 ", self.add("--tag", "aaa")[1])  # 短い名前は案件とも重ねない
        self.assertIn("[ID] Q-0114 ", self.add("--date", "2099-01-14")[1])


class ListShowCheckTest(_QuickBase):
    def test_list_filters(self):
        self.add("--tag", "aaa", "--due", "2099-01-14")
        self.add("--tag", "bbb", "--due", "2099-01-17", agent="codex", title="アンケートの集計")
        self.add("--tag", "ccc", agent="codex", title="名札の印刷")
        self.quick("done", "ccc", "--as", "codex", "--result", "済")

        def ids(*args):
            code, out = self.quick("list", "--json", *args)
            self.assertEqual(0, code, out)
            return [r["quick_id"] for r in json.loads(out)]
        self.assertEqual(["Q-0115-aaa", "Q-0115-2-bbb"], ids())
        self.assertEqual(["Q-0115-2-bbb", "Q-0115-3-ccc"], ids("--agent", "codex", "--status", "all"))
        self.assertEqual(["Q-0115-aaa"], ids("--due-by", "2099-01-15"))
        self.assertEqual([], ids("--date", "2099-01-16"))
        out = self.quick("list")[1]
        self.assertIn("2099-01-14（期限切れ）", out)
        self.assertNotIn("名札", out)
        self.assertIn("Quick: 0 open / 2 doing（期限切れ 1）", self._plc("dashboard")[1])

    def test_show(self):
        self.add("--tag", "aaa")
        code, out = self.quick("show", "aaa")
        self.assertEqual(0, code, out)
        self.assertIn("## 頼まれたこと", out)

    def test_check_finds_mismatch_missing_and_orphans(self):
        self.add("--tag", "aaa")
        self.add("--tag", "bbb")
        folder = self.flow / DAY_DIR
        a = folder / "Q-0115-aaa.md"
        a.write_text(a.read_text(encoding="utf-8").replace('status: "doing"', 'status: "done"')
                     .replace("## 文脈", "## メモ"), encoding="utf-8")
        (folder / "Q-0115-2-bbb.md").unlink()
        (folder / "Q-0115-9.md").write_text('---\nquick_id: "Q-0115-9"\n---\n', encoding="utf-8")
        code, out = self.quick("check", "--rebuild-plan")
        self.assertEqual(10, code, out)
        for part in ("[MISMATCH] Q-0115-aaa: status", "[HEADING_MISSING] Q-0115-aaa", "[FILE_MISSING] Q-0115-2-bbb",
                     "[NOT_IN_DB] Q-0115-9", '[PLAN] {"quick_id": "Q-0115-9"'):
            self.assertIn(part, out)
        self.assertIsNone(self.item("Q-0115-9"))


class RefusalTest(_QuickBase):
    def test_refusals_write_nothing(self):
        self.add("--tag", "aaa")
        self.add("--tag", "bbb")
        self.quick("done", "bbb", "--as", ME, "--result", "済")
        before = self.snapshot()
        add = ("add", "--agent", ME)
        for args, code in (
                ((*add, "--flow", str(self.root / "none"), "t", "w"), "QUICK_FLOW_INVALID"),
                ((*add, "--due", "2099-13-01", "t", "w"), "DUE_INVALID"),
                ((*add, "--requested-at", "2099-01-15T08:53", "t", "w"), "REQUESTED_AT_INVALID"),
                ((*add, "--date", "1/15", "t", "w"), "DATE_INVALID"),
                ((*add, "--tag", "main", "t", "w"), "TAG_INVALID"),
                ((*add, "--status", "done", "t", "w"), "QUICK_BAD_STATUS"),
                ((*add, "--nope", "t", "w"), "QUICK_USAGE"),
                (("add", "t", "w"), "QUICK_USAGE"),
                (("done", "Q-0115-7", "--as", ME, "--result", "x"), "QUICK_NOT_FOUND"),
                (("done", "L-0115", "--as", ME, "--result", "x"), "QUICK_ID_INVALID"),
                (("done", "aaa", "--as", "codex", "--result", "x"), "QUICK_NOT_OWNER"),
                (("done", "aaa", "--as", ME), "QUICK_USAGE"),
                (("done", "bbb", "--as", ME, "--result", "x"), "QUICK_BAD_STATUS"),
                (("update", "bbb", "--as", ME, "--status", "open"), "QUICK_BAD_STATUS"),
                (("update", "aaa", "--as", ME, "--status", "done"), "QUICK_BAD_STATUS"),
                (("list", "--status", "waiting"), "QUICK_BAD_STATUS"),
                (("nope",), "QUICK_USAGE")):
            with self.subTest(args=args):
                result, out = self.quick(*args)
                self.assertEqual(2, result, out)
                self.assertIn(code, out)
                self.assertEqual(before, self.snapshot())

    def test_insert_failure_leaves_nothing(self):
        with closing(self._connect()) as conn:
            conn.execute("CREATE TRIGGER fail_quick BEFORE INSERT ON quick_items "
                         "BEGIN SELECT RAISE(ABORT, 'boom'); END")
            conn.commit()
        code, out = self.add()
        self.assertNotEqual(0, code)
        self.assertIn("boom", out)
        self.assertFalse(self.flow.exists())  # 作ったフォルダも残さない

    def test_existing_file_is_not_overwritten(self):
        path = self.flow / DAY_DIR / "Q-0115.md"
        path.parent.mkdir(parents=True)
        path.write_text("mine", encoding="utf-8")
        code, out = self.add()
        self.assertEqual(2, code)
        self.assertIn("QUICK_FILE_EXISTS", out)
        self.assertEqual("mine", path.read_text(encoding="utf-8"))
        self.assertIsNone(self.item("Q-0115"))

    def test_file_write_failure_rolls_back_db(self):
        self.add()
        before = self.snapshot()
        with mock.patch.object(Path, "write_text", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.quick("done", "Q-0115", "--as", ME, "--result", "x")
        self.assertEqual(before, self.snapshot())

    def test_link_out_of_flow_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        self.flow.mkdir()
        os.symlink(outside, self.flow / "209901")
        code, out = self.add()
        self.assertEqual(2, code)
        self.assertIn("QUICK_FILE_INVALID", out)
        self.assertEqual([], list(outside.iterdir()))

    def test_file_written_on_another_branch(self):
        repo = self.root / "repo"
        (repo / "Flow").mkdir(parents=True)
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "side"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null",
                        "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        code, out = self.add("--flow", str(repo / "Flow"), "--json")
        self.assertEqual("side", json.loads(out)["branch"])
        self.flow.mkdir()
        code, out = self.quick("done", "Q-0115", "--as", ME, "--result", "x")
        self.assertEqual(2, code)
        self.assertIn("QUICK_FILE_NOT_FOUND", out)
        self.assertIn("side", out)
        self.assertEqual(0, self.quick("done", "Q-0115", "--flow", str(repo / "Flow"), "--as", ME, "--result", "x")[0])


class ConfigTest(_QuickBase):
    def test_off_by_default_and_quiet(self):
        (self.project / ".ai-plc" / "config.yaml").unlink()
        self.plc.DB_PATH = str(self.root / "no.db")  # 切ってあれば DB も開かない
        for text in (None, "ppm: {}\n", "quick:\n  enabled: false\n", "quick:\n"):
            if text is not None:
                self.set_config(text)
            for args in (("list",), ("add", "--agent", ME, "t", "w"), ("init", "--yes")):
                with self.subTest(config=text, args=args):
                    code, out = self.quick(*args)
                    self.assertEqual(0, code, out)
                    self.assertIn("[SKIP] quick は切ってあります", out)
        self.assertEqual(0, self.quick("help")[0])
        self.assertFalse(self.flow.exists() or (self.root / "no.db").exists())

    def test_dashboard_has_no_line_when_off(self):
        self.set_config("quick:\n  enabled: false\n")
        self.assertNotIn("Quick:", self._plc("dashboard")[1])

    def test_wrong_config_is_told(self):
        for text in ("quick: [\n", "quick: on it\n", "quick:\n  enabled: 'yes'\n", "quick:\n  enabled: true\n  flow_root: ../x\n",
                     "quick:\n  enabled: true\n  flow_root: /tmp\n", "quick:\n  enabled: true\n  dir: a/../b\n",
                     "quick:\n  enabled: true\n  default_status: done\n"):
            with self.subTest(text=text):
                self.set_config(text)
                code, out = self.add()
                self.assertEqual(2, code, out)
                self.assertIn("QUICK_CONFIG_INVALID", out)
        self.assertFalse(self.flow.exists())
        self.set_config("ppm: [\n")  # ほかの所の誤りは、quick を使わない人に知らせない
        self.assertEqual(0, self.quick("list")[0])

    def test_places_from_config(self):
        self.set_config("quick:\n  enabled: true\n  flow_root: work/log\n  dir: small\n  default_status: open\n")
        self.assertEqual(0, self.add()[0])
        self.assertTrue((self.project / "work/log/209901/2099-01-15/small/Q-0115.md").is_file())
        self.assertEqual(("open", "work/log/209901/2099-01-15/small/Q-0115.md"),
                         (self.item("Q-0115")["status"], self.item("Q-0115")["file_path"]))
        self.assertEqual(0, self.quick("check")[0])

    def test_missing_table(self):
        with closing(self._connect()) as conn:
            conn.execute("DROP TABLE quick_items")
            conn.commit()
        for args in (("add", "--agent", ME, "t", "w"), ("list",), ("check",)):
            code, out = self.quick(*args)
            self.assertEqual(2, code)
            self.assertIn("QUICK_TABLE_MISSING", out)
        self.assertFalse(self.flow.exists())
        self.assertIn("quick init", self._plc("dashboard")[1])
        self.assertIn("[DRY-RUN]", self.quick("init")[1])
        self.assertIsNone(self._row("SELECT name FROM sqlite_master WHERE name='quick_items'"))
        self.assertEqual(0, self.quick("init", "--yes")[0])
        self.assertIn("既にあります", self.quick("init", "--yes")[1])
        self.assertEqual(0, self.add()[0])

    def test_schema_tools_leave_quick_alone(self):
        self.add()
        with closing(sqlite3.connect(self.db_path)) as conn, contextlib.redirect_stdout(io.StringIO()):
            self.init_db.create_schema(conn)
            self.init_db._validate_schema_inventory(conn)
        self.assertIsNotNone(self.item("Q-0115"))


class InstalledShapeTest(unittest.TestCase):
    """導入先の形（<root>/.claude/db）で、別々のプロセスから動かす"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ai-plc-quick-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.db = self.root / ".claude" / "db"
        self.db.mkdir(parents=True)
        for name in ("init_db.py", "plc_query.py", "sync.py", "aiplc_paths.py", "quick_items.py", "scope_ids.py"):
            shutil.copy2(DB_DIR / name, self.db / name)
        (self.root / ".ai-plc").mkdir()
        (self.root / ".ai-plc" / "config.yaml").write_text("quick:\n  enabled: true\n", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if k != "AIPLC_DB"}
        subprocess.run([sys.executable, "-B", str(self.db / "init_db.py"), "--allow-production"], check=True,
                       capture_output=True, env=self.env)

    def start(self, *args):
        return subprocess.Popen([sys.executable, "-B", str(self.db / "plc_query.py"), *args], cwd=self.root,
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_parallel_adds_get_distinct_ids(self):
        out, err = self.start("quick", "init", "--yes").communicate(timeout=60)
        self.assertIn("[OK]", out, err)
        procs = [self.start("quick", "add", "--agent", "a", "--tag", "aaa", "--json", "--date", "2099-01-15", "t%d" % i, "w")
                 for i in range(8)]
        got = []
        for proc in procs:
            out, err = proc.communicate(timeout=60)
            self.assertEqual(0, proc.returncode, out + err)
            got.append(json.loads(out))
        self.assertEqual(set(range(1, 9)), {d["n"] for d in got})
        self.assertEqual(8, len({d["tag"] for d in got}))
        self.assertEqual(8, len(list((self.root / "Flow").rglob("Q-*.md"))))

    def test_guided_form_is_safe_in_a_real_shell(self):
        """README と使い方の形（<<'QUICK_END'）で、言葉の中の記号をシェルが動かさない"""
        self.start("quick", "init", "--yes").communicate(timeout=60)
        script = (f"'{sys.executable}' -B '{self.db / 'plc_query.py'}' quick add --agent a --words-stdin \"題名\" <<'QUICK_END'\n"
                  "`touch INJECTED` $(touch INJECTED) \"'\nQUICK_END\n")
        p = subprocess.run(["/bin/sh", "-c", script], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(0, p.returncode, p.stdout + p.stderr)
        self.assertIn("> `touch INJECTED` $(touch INJECTED) \"'\n", next((self.root / "Flow").rglob("Q-*.md")).read_text(encoding="utf-8"))
        self.assertFalse((self.root / "INJECTED").exists())

    def test_without_the_quick_files_the_rest_still_works(self):
        (self.db / "quick_items.py").unlink()
        (self.db / "scope_ids.py").unlink()
        for args, code in ((("dashboard",), 0), (("quick", "list"), 3)):
            proc = self.start(*args)
            out, err = proc.communicate(timeout=60)
            self.assertEqual(code, proc.returncode, out + err)


if __name__ == "__main__":
    unittest.main()
