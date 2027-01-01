"""business_status.py のテスト。合成の DB（表の形は business_registry.py の DDL）と一時フォルダだけを使う。"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import business_status as bs  # noqa: E402

WS = "wsp_t"
TODAY = date(2026, 1, 25)
RECENT = "2026-01-20T00:00:00Z"
bs.business_folder("x")  # business_registry を読み込む
DDL = sys.modules["aiplc_business_registry"].DDL


def insert(con, table, **values):
    """NOT NULL の列は型に合う仮の値で埋める。"""
    row = {}
    for _, name, kind, notnull, default, pk in con.execute(f"PRAGMA table_info({table})"):
        if name in values:
            row[name] = values[name]
        elif notnull and default is None and not (pk and kind == "INTEGER"):
            row[name] = 2 if name.endswith("_version") else 1 if kind == "INTEGER" else "x"
    con.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))


def make_db(path: Path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE projects (id INTEGER PRIMARY KEY, workspace_id TEXT, scope_id TEXT, name TEXT, status TEXT,"
                " deadline TEXT, top_page_url TEXT, updated_at TEXT)")
    for sql in DDL:
        con.execute(sql)
    con.executemany("INSERT INTO projects VALUES (?,?,?,?,?,?,?,?)", [
        (1, WS, "X-1", "目次を決める", "active", "2026-01-10", "Flow/a/toc", RECENT),
        (2, WS, "X-2", "本棚を片づける", "active", None, "Flow/a/shelf", RECENT),
        (3, WS, "X-3", "設問を見直す", "active", "2026-03-01", "Flow/a/survey", RECENT),
        (4, WS, "X-4", "回収箱を置く", "completed", None, None, RECENT),
        (5, WS, "X-5", "去年の集計", "completed", None, None, "2025-08-01T00:00:00Z"),
        (6, WS, "X-6", "やめた件", "cancelled", None, None, RECENT),
        (7, WS, "X-7", "所属なし", "active", None, None, RECENT),
        (8, WS, "X-8", "関連だけ", "active", None, None, RECENT),
        (9, WS, "X-9", "URL だけの案件", "active", None, "https://example.com/x", RECENT),
        (10, WS, "X-10", "intent で中止", "active", None, "Flow/a/stopped", RECENT),
        (11, WS, "X-11", "Layer の無い案件", "active", None, None, RECENT),
        (12, WS, "S-1", "いつかやる", "planned", None, None, RECENT),
    ])
    for uid, name, group in (("prg_doc", "Manual", "work"), ("prg_ofc", "Office", "work"), ("prg_home", "Home", "private")):
        insert(con, "programs", program_uid=uid, workspace_id=WS, definition_key="stock:" + name, display_name=name,
               display_group=group, read_domain=group, state="active")
    for uid, name, purpose, prog in (
            ("bpr_doc", "手順書づくり", "手順書を読みやすくする", "prg_doc"),
            ("bpr_survey", "社内アンケート", "回答を増やす", "prg_ofc"),
            ("bpr_home", "家: 片づけ", "秘密の目的", "prg_home"),
            ("bpr_bad", ".hidden", "フォルダ名にできない名前", "prg_ofc"),
            ("bpr_slash", "FAQ/案内", "名前に区切り", "prg_ofc")):
        insert(con, "business_projects", business_uid=uid, workspace_id=WS, display_name=name, purpose=purpose, state="active")
        insert(con, "program_memberships", membership_uid="m_" + uid, program_uid=prog, workspace_id=WS,
               target_kind="business_project", business_uid=uid, state="confirmed")
    insert(con, "business_projects", business_uid="bpr_old", workspace_id=WS, display_name="終わった業務", state="archived")
    for uid, pid, rel in (("bpr_doc", 1, "primary"), ("bpr_home", 2, "primary"), ("bpr_survey", 3, "primary"),
                          ("bpr_survey", 4, "primary"), ("bpr_survey", 5, "primary"), ("bpr_survey", 6, "primary"),
                          ("bpr_doc", 8, "related"), ("bpr_doc", 9, "primary"), ("bpr_doc", 10, "primary"),
                          ("bpr_doc", 11, "primary"), ("bpr_doc", 12, "primary")):
        insert(con, "business_project_links", link_uid=f"l{pid}", workspace_id=WS, business_uid=uid, project_id=pid,
               relation_type=rel, state="confirmed")
    con.commit()
    con.close()


def write_layer(root: Path, rel: str, status="active", tasks=(), next_action=None, scope="x", deadline=None):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    intent = {"scope_id": scope, "status": status, **({"deadline": deadline} if deadline else {})}
    (d / "intent.yaml").write_text(yaml.safe_dump(intent), encoding="utf-8")
    body = {"tasks": list(tasks), **({"summary": {"next_action": next_action}} if next_action else {})}
    (d / "backlog.yaml").write_text(yaml.safe_dump(body, allow_unicode=True), encoding="utf-8")


def tree_sha(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


SURVEY = "Stock/programs/Office/projects/社内アンケート/business_status.md"


class BusinessStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db = self.root / ".claude/db/ai_plc.db"
        self.db.parent.mkdir(parents=True)
        make_db(self.db)
        write_layer(self.root, "Flow/a/toc", scope="X-1", next_action="T2 の下書きを作る",
                    tasks=[{"id": "T1", "status": "completed"}, {"id": "T2", "status": "pending"}])
        write_layer(self.root, "Flow/a/shelf", scope="X-2", tasks=[{"id": "T1", "status": "pending"}], next_action="寸法を測る")
        write_layer(self.root, "Flow/a/survey", scope="X-3",
                    tasks=[{"id": "T1", "status": "pending"}, {"id": "T2", "status": "in_progress", "recurrence": "weekly"}])
        write_layer(self.root, "Flow/b/url-only", scope="X-9", tasks=[{"id": "T1", "status": "pending"}])
        write_layer(self.root, "Flow/a/stopped", status="cancelled", scope="X-10")
        copy = self.root / "Flow/a/toc/Documents/copy"
        copy.mkdir(parents=True)
        (copy / "intent.yaml").write_text("scope_id: X-11\n", encoding="utf-8")
        (self.root / "Stock/programs/Office/projects/社内アンケート").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, today=TODAY, **kw):
        con, note = bs.open_registry(self.db, self.root)
        self.assertIsNone(note)
        try:
            return bs.build(con, self.root, today, **kw)
        finally:
            con.close()

    def entry(self, uid, **kw):
        return next(e for e in self.build(**kw)["business"] if e["business_uid"] == uid)

    def cli(self, *args, root=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bs.main(["--root", str(root or self.root), "--db", str(self.db), "--today", TODAY.isoformat(), *args])
        return code, out.getvalue(), err.getvalue()

    # --- 無い環境 ---

    def test_no_registry_or_tables_is_quiet(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            write_layer(root, "Flow/a/toc", scope="X-1")
            code, out, _ = self.cli("--db", str(root / "none.db"), root=root)
            self.assertEqual(code, 0)
            self.assertIn("Registry がまだ無い", out)
            db = root / "x.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE projects (scope_id TEXT, name TEXT)")
            con.execute("INSERT INTO projects VALUES ('X-1', '目次を決める')")
            con.commit()
            con.close()
            before = tree_sha(root)
            for args in ([], ["--write", "--allow-no-summary"], ["--json"]):
                code, out, _ = self.cli("--db", str(db), *args, root=root)
                self.assertEqual(code, 0)
                self.assertIn("表がまだ無い", out)
                self.assertNotIn("目次", out)
            self.assertEqual(tree_sha(root), before)

    def test_no_place_reads_but_does_not_write(self):
        for d in ("Stock/programs/Office/projects/社内アンケート", "Stock/programs/Office/projects", "Stock/programs/Office",
                  "Stock/programs", "Stock"):
            (self.root / d).rmdir()
        code, out, _ = self.cli("--write", "--allow-no-summary")
        self.assertEqual(code, 0)
        self.assertIn("置き場が決まっていない", out)
        self.assertFalse((self.root / "Stock").exists())

    def test_check_tells_whether_the_closing_may_write(self):
        """--check は、表と置き場の両方があるときだけ 0。--write を付けても何も書かない。"""
        before = tree_sha(self.root)
        code, out, _ = self.cli("--check", "--write", "--allow-no-summary")
        self.assertEqual((code, json.loads(out)), (0, {"ready": True, "reason": None, "business_dir": "Stock/programs"}))
        code, out, _ = self.cli("--check", "--db", str(self.root / "none.db"))
        self.assertEqual((code, json.loads(out)["ready"]), (1, False))
        self.assertIn("Registry がまだ無い", json.loads(out)["reason"])
        plain = self.root / "plain.db"
        con = sqlite3.connect(plain)
        con.execute("CREATE TABLE projects (scope_id TEXT, name TEXT)")
        con.commit()
        con.close()
        code, out, _ = self.cli("--check", "--db", str(plain))
        self.assertEqual((code, json.loads(out)["ready"]), (1, False))
        self.assertIn("表がまだ無い", json.loads(out)["reason"])
        plain.unlink()
        self.assertEqual(tree_sha(self.root), before)
        shutil.rmtree(self.root / "Stock")
        code, out, _ = self.cli("--check")
        self.assertEqual((code, json.loads(out)["ready"]), (1, False))
        self.assertIn("置き場が決まっていない", json.loads(out)["reason"])
        cfg = self.root / ".ai-plc/config.yaml"
        cfg.parent.mkdir()
        cfg.write_text("portfolio: {business_dir: notes/business}\n", encoding="utf-8")
        code, out, _ = self.cli("--check")
        self.assertEqual((code, json.loads(out)["business_dir"]), (0, "notes/business"))
        self.assertFalse((self.root / "notes").exists())
        cfg.write_text("portfolio: {business_dir: ../out}\n", encoding="utf-8")
        self.assertEqual(self.cli("--check")[0], 2)

    def test_a_place_that_is_not_a_folder_is_a_setting_error_everywhere(self):
        """置き場がファイルや切れたリンクなら、--check も --write も読むだけの実行も 2。何も書かない。"""
        shutil.rmtree(self.root / "Stock")
        cfg = self.root / ".ai-plc/config.yaml"
        cfg.parent.mkdir()

        def make(path, kind):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8") if kind == "file" else path.symlink_to(self.root / "gone")

        for kind in ("file", "broken link"):
            for setting, bad in (("", "Stock/programs"), ("portfolio: {business_dir: notes/business}\n", "notes/business"),
                                 ("portfolio: {business_dir: notes/business}\n", "notes")):
                with self.subTest(kind=kind, bad=bad, setting=setting):
                    cfg.write_text(setting, encoding="utf-8")
                    make(self.root / bad, kind)
                    before = tree_sha(self.root)
                    code, out, err = self.cli("--check")
                    self.assertEqual((code, json.loads(out)["ready"]), (2, False))
                    self.assertIn(f"{bad} がフォルダではない", json.loads(out)["reason"])
                    for args in (("--write", "--allow-no-summary"), ("--json",), ("--check", "--db", str(self.root / "none.db"))):
                        code, _, err = self.cli(*args)
                        self.assertEqual(code, 2, args)
                        self.assertIn("フォルダではない", err)
                    self.assertEqual(tree_sha(self.root), before)
                    (self.root / bad).unlink()
                    shutil.rmtree(self.root / "notes", ignore_errors=True)
        real = self.root / "real"   # フォルダへのリンクは、置き場として使える
        real.mkdir()
        cfg.write_text("portfolio: {business_dir: linked}\n", encoding="utf-8")
        (self.root / "linked").symlink_to(real, target_is_directory=True)
        self.assertEqual(self.cli("--check")[0], 0)
        self.assertEqual(self.cli("--write", "--allow-no-summary", "--business", "社内アンケート")[0], 0)
        self.assertTrue((real / "Office/projects/社内アンケート/business_status.md").is_file())

    def test_configured_place(self):
        cfg = self.root / ".ai-plc/config.yaml"
        cfg.parent.mkdir()
        cfg.write_text("portfolio: {business_dir: notes/business}\n", encoding="utf-8")
        code, _, _ = self.cli("--write", "--allow-no-summary", "--business", "社内アンケート")
        self.assertEqual(code, 0)
        self.assertTrue((self.root / "notes/business/Office/projects/社内アンケート/business_status.md").is_file())
        cfg.write_text("portfolio: {business_dir: ../out}\n", encoding="utf-8")
        self.assertEqual(self.cli()[0], 2)

    def test_installed_layout_finds_parts_and_db(self):
        core = Path(bs.__file__).resolve().parents[2]
        ignore = shutil.ignore_patterns("tests", "__pycache__")
        for name in ("ppm", "ppm-todo", "ppm-apply", "ppm-business"):
            shutil.copytree(core / "skills" / name, self.root / ".claude/skills" / name, ignore=ignore)
        for f in ("aiplc_paths.py", "business_registry.py"):
            shutil.copy(core / "db" / f, self.root / ".claude/db" / f)
        env = {k: v for k, v in os.environ.items() if not k.startswith("AIPLC_")}
        p = subprocess.run([sys.executable, "-B", str(self.root / ".claude/skills/ppm-business/business_status.py"), "--json"],
                           cwd=self.root, capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(json.loads(p.stdout)["business"]), 5)

    # --- 読む ---

    def test_partition_and_cancelled(self):
        r = self.build()
        survey = next(e for e in r["business"] if e["business_uid"] == "bpr_survey")
        self.assertEqual([[x["scope_id"] for x in survey[k]] for k in ("rows", "recent_done")], [["X-3"], ["X-4"]])
        self.assertEqual(survey["counts"]["old_done"], 1)
        t = r["totals"]
        self.assertEqual((t["projects"], t["in_business"] + t["unclassified"], t["intent_only_cancelled"]), (11, 11, 1))
        self.assertEqual(r["unclassified"], ["X-7", "X-8"])  # related だけの案件も未分類
        self.assertNotIn("bpr_old", [e["business_uid"] for e in r["business"]])

    def test_finished_projects_of_a_retired_business_are_not_unclassified(self):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE business_projects SET state='archived' WHERE business_uid='bpr_survey'")
        con.commit()
        con.close()
        r = self.build()
        self.assertEqual(r["unclassified"], ["X-3", "X-7", "X-8"])  # 終わっていない X-3 は出す
        t = r["totals"]
        self.assertGreater(t["in_retired"], 0)
        self.assertEqual(t["projects"], t["in_business"] + t["unclassified"] + t["in_retired"])

    def test_rows(self):
        row = self.entry("bpr_survey")["rows"][0]
        self.assertEqual((row["remaining"], row["total"], row["recurring"]), (1, 1, 1))
        doc = self.entry("bpr_doc")
        rows = {r["scope_id"]: r for r in doc["rows"]}
        self.assertTrue(rows["X-1"]["overdue"])
        self.assertEqual(rows["X-1"]["next_action"], "T2 の下書きを作る")
        self.assertEqual(rows["X-9"]["layer"], "Flow/b/url-only")  # URL の案件は scope_id で見つける
        self.assertIsNone(rows["X-11"]["remaining"])  # Documents の中の写しは数えない
        self.assertEqual(sorted(rows), ["X-1", "X-11", "X-9"])
        self.assertIn("Layer 不明", doc["markdown"])
        self.assertIn("いつかやる 1 件", doc["markdown"])

    def test_duplicate_layers_marked(self):
        write_layer(self.root, "Flow/c/d1", scope="X-11")
        write_layer(self.root, "Flow/c/d2", scope="X-11")
        doc = self.entry("bpr_doc")
        self.assertEqual(next(r for r in doc["rows"] if r["scope_id"] == "X-11")["layer_note"], "duplicate_layers")
        self.assertIn("Layer が2つ以上", doc["markdown"])

    def test_private_hides_purpose_next_action_and_summary(self):
        home = self.entry("bpr_home")
        self.assertEqual((home["private"], home["purpose"], home["rows"][0]["next_action"]), (True, None, ""))
        done = bs.write_documents(self.build(business="bpr_home"), self.root, {"bpr_home": "寸法は秘密"}, TODAY, "x")
        text = (self.root / done[0]["paths"][0]).read_text(encoding="utf-8")
        for word in ("寸法", "秘密"):
            self.assertNotIn(word, text)
        self.assertIn("私用のため件数と期限だけ", text)

    def test_private_business_outside_any_program(self):
        """Program から外れても、業務プロジェクト自身の印（visibility）で私用と分かる"""
        con = sqlite3.connect(self.db)
        con.execute("UPDATE business_projects SET visibility='private' WHERE business_uid='bpr_home'")
        con.execute("UPDATE program_memberships SET state='retired' WHERE business_uid='bpr_home'")
        con.commit()
        con.close()
        home = self.entry("bpr_home")
        self.assertEqual((home["private"], home["purpose"], home["rows"][0]["next_action"], home["skipped_reason"]),
                         (True, None, "", "no_program"))
        for word in ("寸法", "秘密"):
            self.assertNotIn(word, self.cli("--json")[1])

    def test_private_layer_in_a_work_business_hides_its_next_action(self):
        for rel, text in (("Flow/a/toc", "scope_id: X-1\nstatus: active\nclassification: {affiliation: private}\n"),
                          ("Flow/a", "scope_id: X-0\nclassification: {affiliation: private}\n")):
            write_layer(self.root, "Flow/a/toc", scope="X-1", next_action="T2 の下書きを作る", tasks=[{"id": "T2", "status": "pending"}])
            self.assertIn("T2 の下書き", self.entry("bpr_doc")["markdown"])
            (self.root / rel / "intent.yaml").write_text(text, encoding="utf-8")
            doc = self.entry("bpr_doc")
            self.assertNotIn("T2 の下書き", json.dumps(doc, ensure_ascii=False), rel)
            self.assertEqual((doc["private"], doc["purpose"]), (False, "手順書を読みやすくする"))

    def test_links_are_not_written_through(self):
        """文書や月の版がリンクなら（切れていても）、リンク先に書かない"""
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        target = Path(out.name) / "outside.md"
        monthly = self.root / SURVEY.replace("business_status", "2026-01_business_status")
        for link in (self.root / SURVEY, monthly):
            link.symlink_to(target)
            code, text, _ = self.cli("--write", "--allow-no-summary", "--business", "社内アンケート")
            self.assertEqual(code, 0)
            self.assertIn("リンク", text)
            self.assertFalse(target.exists())
            link.unlink()
        self.assertIn("書いた", self.cli("--write", "--force", "--allow-no-summary", "--business", "社内アンケート")[1])
        kept = (self.root / SURVEY).read_text(encoding="utf-8")   # この道具が作った文書を指すリンクにも書かない
        target.write_text(kept, encoding="utf-8")
        (self.root / SURVEY).unlink()
        (self.root / SURVEY).symlink_to(target)
        self.cli("--write", "--force", "--allow-no-summary", "--business", "社内アンケート")
        self.assertEqual(target.read_text(encoding="utf-8"), kept)

    def test_folders(self):
        doc = self.entry("bpr_doc")
        self.assertEqual(doc["rel_path"], "Stock/programs/Manual/projects/手順書づくり/business_status.md")
        self.assertTrue(doc["create_program_folder"] and doc["create_business_folder"])
        survey = self.entry("bpr_survey")
        self.assertEqual((survey["create_program_folder"], survey["create_business_folder"]), (False, False))
        self.assertEqual(self.entry("bpr_home")["folder"], "家： 片づけ")
        self.assertEqual(self.entry("bpr_slash")["folder"], "FAQ／案内")
        bad = self.entry("bpr_bad")
        self.assertTrue(bad["skipped_reason"].startswith("bad_business_name"))
        self.assertIsNone(bad["rel_path"])
        (self.root / "Stock/programs/manual").mkdir()
        self.assertEqual(self.entry("bpr_doc")["program_folder"], "manual")

    def test_overdue_changes_fingerprint(self):
        write_layer(self.root, "Flow/a/survey", scope="X-3", deadline="2026-01-26", tasks=[{"id": "T1", "status": "pending"}])
        before, after = self.entry("bpr_survey"), self.entry("bpr_survey", today=date(2026, 1, 27))
        self.assertEqual((before["rows"][0]["overdue"], after["rows"][0]["overdue"]), (False, True))
        self.assertNotEqual(before["fingerprint"], after["fingerprint"])
        self.assertEqual(before["fingerprint"], self.entry("bpr_survey")["fingerprint"])

    def test_read_only(self):
        before = tree_sha(self.root)
        code, out, _ = self.cli("--json")
        self.assertEqual(code, 0)
        json.loads(out)
        self.assertEqual(self.cli()[0], 0)
        self.assertEqual(tree_sha(self.root), before)
        con, _ = bs.open_registry(self.db, self.root)
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("UPDATE projects SET name='x'")
        con.close()

    def test_filters(self):
        self.assertEqual([e["business_uid"] for e in self.build(program_name="Manual")["business"]], ["bpr_doc"])
        self.assertEqual([e["business_uid"] for e in self.build(business="手順書づくり")["business"]], ["bpr_doc"])
        code, _, err = self.cli("--business", "無い名前")
        self.assertEqual(code, 0)
        self.assertIn("絞り込みに当たる", err)

    # --- 書く ---

    def test_write_changed_monthly_and_unchanged(self):
        r = self.build(business="bpr_survey")
        done = bs.write_documents(r, self.root, {"bpr_survey": "設問を直している。"}, TODAY, "2026-01-25 18:00")
        monthly = self.root / SURVEY.replace("business_status", "2026-01_business_status")
        self.assertEqual(done[0]["paths"], [SURVEY, monthly.relative_to(self.root).as_posix()])
        text = (self.root / SURVEY).read_text(encoding="utf-8")
        self.assertTrue(text.startswith(f"<!-- business_status_fingerprint: {r['business'][0]['fingerprint']} -->"))
        self.assertIn("設問を直している。", text)
        monthly.write_text("keep", encoding="utf-8")
        r2 = self.build(business="bpr_survey")
        self.assertEqual(bs.write_documents(r2, self.root, {}, TODAY, "x")[0]["action"], "unchanged")
        bs.write_documents(r2, self.root, {"bpr_survey": "もう一度。"}, TODAY, "x", force=True)
        self.assertEqual(monthly.read_text(encoding="utf-8"), "keep")  # 月の版は上書きしない
        write_layer(self.root, "Flow/a/survey", scope="X-3", tasks=[{"id": "T1", "status": "completed"}])
        self.assertTrue(self.entry("bpr_survey")["changed"])

    def test_needs_summary_and_touches_only_documents(self):
        before = tree_sha(self.root)
        r = self.build(business="bpr_doc")
        self.assertEqual(bs.write_documents(r, self.root, {}, TODAY, "x")[0]["reason"], "no_summary")
        self.assertFalse((self.root / "Stock/programs/Manual").exists())
        r = self.build()
        done = bs.write_documents(r, self.root, {e["business_uid"]: "要約" for e in r["business"]}, TODAY, "x")
        self.assertEqual([w["business_uid"] for w in done if w["action"] == "skipped"], ["bpr_bad"])
        after = tree_sha(self.root)
        self.assertEqual({k: v for k, v in after.items() if k in before}, before)
        self.assertTrue(all(k.endswith("business_status.md") for k in set(after) - set(before)))

    def test_handwritten_file_is_not_overwritten(self):
        (self.root / SURVEY).write_text("# 手で書いたメモ\n", encoding="utf-8")
        r = self.build(business="bpr_survey")
        self.assertTrue(r["business"][0]["skipped_reason"].startswith("not_ours"))
        self.assertEqual(bs.write_documents(r, self.root, {"bpr_survey": "x"}, TODAY, "x", force=True)[0]["action"], "skipped")
        self.assertEqual((self.root / SURVEY).read_text(encoding="utf-8"), "# 手で書いたメモ\n")

    def test_same_folder_skipped_even_when_filtered(self):
        con = sqlite3.connect(self.db)
        insert(con, "business_projects", business_uid="bpr_slash2", workspace_id=WS, display_name="FAQ／案内", state="active")
        insert(con, "program_memberships", membership_uid="m2", program_uid="prg_ofc", workspace_id=WS,
               target_kind="business_project", business_uid="bpr_slash2", state="confirmed")
        con.commit()
        con.close()
        for e in (self.entry("bpr_slash"), self.entry("bpr_slash2"), self.build(business="bpr_slash")["business"][0]):
            self.assertTrue(e["skipped_reason"].startswith("same_folder"))
            self.assertIsNone(e["rel_path"])

    def test_bad_summaries_stop(self):
        bad = self.root / "bad.json"
        for text in ('{"bpr_survey": 123}', "[]", "{"):
            bad.write_text(text, encoding="utf-8")
            self.assertEqual(self.cli("--write", "--summaries", str(bad))[0], 2)
        self.assertFalse((self.root / SURVEY).exists())


if __name__ == "__main__":
    unittest.main()
