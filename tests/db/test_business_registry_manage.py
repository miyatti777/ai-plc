#!/usr/bin/env python3
"""business_registry.py の、作った後の整理（改名・移動・付け替え・終了）と、案件を作るときの所属
（suggest・choose・reflect）を、合成の DB と一時フォルダだけで確かめる。

    python3 -m unittest tests/db/test_business_registry_manage.py -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import sys
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import yaml

try:
    from . import test_business_registry as base
    from .test_sync_harness import load_module
except ImportError:  # pragma: no cover
    import test_business_registry as base
    from test_sync_harness import load_module

TABLES = ("programs", "business_projects", "program_memberships", "business_project_links")


class ManageCase(unittest.TestCase):
    setUpBase = base.BusinessRegistryTest.setUp
    _adopt = base.BusinessRegistryTest._adopt
    _run = base.BusinessRegistryTest._run
    _setup_business = base.BusinessRegistryTest._setup_business

    def setUp(self):
        self.setUpBase()
        self._setup_business()  # Program Sample / 業務 Alpha Work / L-TEST-1 が主
        self.flow = self.root / "Flow" / "202612" / "2026-12-01"
        for args in (("add-program", "Other"), ("add-program", "Home", "--private"),
                     ("add-business", "Sample", "Beta Work", "--purpose", "second"),
                     ("add-business", "Other", "Gamma Work", "--purpose", "third"),
                     ("add-business", "Home", "Hobby", "--purpose", "home things")):
            self.ok(*args, "--yes")

    # ---- helpers
    def ok(self, *args):
        code, out = self._run(*args)
        self.assertEqual(0, code, out)
        return out

    def refused(self, code_name, *args, exit_code=2):
        before = self.dump(), self.files()
        code, out = self._run(*args)
        self.assertEqual(exit_code, code, out)
        self.assertIn(code_name, out)
        self.assertEqual(before, (self.dump(), self.files()), "a refusal must write nothing")
        return out

    def rows(self, sql, *args):
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql, args).fetchall()

    def dump(self):
        return [self.rows("SELECT * FROM %s ORDER BY 1" % t) for t in TABLES]

    def files(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for top in ("Flow", "Stock")
                for p in (self.root / top).rglob("*") if p.is_file()}

    def uid(self, name):
        return self.rows("SELECT business_uid FROM business_projects WHERE display_name=?", name)[0][0]

    def prg(self, name):
        return self.rows("SELECT program_uid FROM programs WHERE display_name=?", name)[0][0]

    def layer(self, scope, name="alpha", extra=""):
        path = self.flow / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "intent.yaml").write_text("scope_id: \"%s\"  # id\nstatus: active\n%s" % (scope, extra), encoding="utf-8")
        return path

    def member(self, layer):
        return (yaml.safe_load((layer / "intent.yaml").read_text(encoding="utf-8")).get("membership"))

    def full(self, business, program, **more):
        values = {"business_uid": self.uid(business), "program_uid": self.prg(program), **more}
        return "membership:\n" + "".join("  %s: %s  # note\n" % kv for kv in values.items()) + "tail: 1  # keep\n"

    def box(self, layer, program="Sample"):
        (self.root / "Stock/programs").mkdir(parents=True, exist_ok=True)
        (layer / "Sheets").mkdir(exist_ok=True)
        (layer / "Sheets/format_contract.yaml").write_text("bindings: {program_id: %s}\n" % program)
        return layer

    def primary(self, scope):
        rows = self.rows("SELECT b.display_name FROM business_project_links l JOIN projects p ON p.id=l.project_id "
                         "JOIN business_projects b ON b.business_uid=l.business_uid WHERE p.scope_id=? "
                         "AND l.state='confirmed' AND l.relation_type='primary'", scope)
        self.assertLessEqual(len(rows), 1)
        return rows[0][0] if rows else None

    def status(self, scope, value):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("PRAGMA ignore_check_constraints=ON")  # cancelled は、中止を使い始めた表だけが受ける
            conn.execute("UPDATE projects SET status=? WHERE scope_id=?", (value, scope))
            conn.commit()

    def module(self):
        return load_module(self.db_dir / "business_registry.py", "business_manage_%d" % id(self))

    def main(self, module, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {"AIPLC_DB": str(self.db)}):
            code = module.main(list(args))
        return code, out.getvalue()


class RenameMoveRelinkRetire(ManageCase):
    def test_nothing_is_written_without_yes(self):
        layer = self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))
        before = self.dump(), self.files()
        for args in (("rename-program", "Sample", "New"), ("rename-business", "Alpha Work", "New"),
                     ("move-business", "Alpha Work", "Other"), ("relink", "L-TEST-1", "Beta Work"),
                     ("retire-business", "Beta Work")):
            self.assertIn("[PLAN]", self.ok(*args))
        self.assertEqual(before, (self.dump(), self.files()))
        self.assertTrue(layer.is_dir())

    def test_rename_program_keeps_the_folder(self):
        self.ok("rename-program", "Sample", "見本の部門", "--yes")
        self.assertEqual("Stock/programs/Sample/projects/Alpha Work/<project>/\n", self.ok("where", "L-TEST-1"))
        self.assertIn("no change", self.ok("rename-program", "見本の部門", "見本の部門", "--yes"))
        self.refused("PROGRAM_EXISTS", "rename-program", "Other", "見本の部門", "--yes")
        self.refused("PROGRAM_EXISTS", "rename-program", "Other", "Sample", "--yes")  # key とも紛れない
        self.refused("NAME_INVALID", "rename-program", "Other", "a\nb", "--yes")

    def test_rename_business_moves_the_target_but_not_the_files(self):
        old = self.root / "Stock/programs/Sample/projects/Alpha Work/box/documents"
        old.mkdir(parents=True)
        (old / "a.md").write_text("x")
        out = self.ok("rename-business", "Alpha Work", "Alpha: 改", "--yes")
        self.assertIn("folder after:  Stock/programs/Sample/projects/Alpha： 改/", out)
        self.assertIn("1 saved file(s) stay", out)
        self.assertIn("move-archive", out)
        self.assertTrue((old / "a.md").is_file())
        self.assertIn("projects/Alpha： 改/", self.ok("where", "L-TEST-1"))
        self.assertEqual("Alpha: 改", self.primary("L-TEST-1"))
        self.refused("BUSINESS_EXISTS", "rename-business", "Beta Work", "ALPHA: 改", "--yes")
        self.refused("NAME_INVALID", "rename-business", "Beta Work", ".hidden", "--yes")
        self.ok("rename-business", "Beta Work", "BETA WORK", "--yes")  # 自分自身とは重ならない

    def test_move_business_follows_with_every_layer(self):
        layer = self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))
        text = (layer / "intent.yaml").read_text(encoding="utf-8")
        waiting = self.layer("L-TEST-2", "waiting", self.full("Alpha Work", "Sample", registry_state="pending"))
        self.ok("move-business", "Alpha Work", "Other", "--yes")
        self.assertEqual("Stock/programs/Other/projects/Alpha Work/<project>/\n", self.ok("where", "L-TEST-1"))
        for place in (layer, waiting):
            self.assertEqual(self.prg("Other"), self.member(place)["program_uid"])
        # 値のほかは1字も変わらない（コメントと並び）
        self.assertEqual(text.replace(self.prg("Sample"), '"%s"' % self.prg("Other")),
                         (layer / "intent.yaml").read_text(encoding="utf-8"))
        self.assertEqual([("confirmed",), ("retired",)], sorted(self.rows(
            "SELECT state FROM program_memberships WHERE business_uid=?", self.uid("Alpha Work"))))
        self.assertIn("no change", self.ok("move-business", "Alpha Work", "Other", "--yes"))

    def test_work_and_private_are_not_mixed(self):
        self.refused("DOMAIN_MISMATCH", "move-business", "Alpha Work", "Home", "--yes")
        self.refused("DOMAIN_MISMATCH", "relink", "L-TEST-1", "Hobby", "--yes")
        layer = self.layer("L-TEST-2", "home", "membership: {read_domain: private}\n")
        self.refused("DOMAIN_MISMATCH", "choose", "--layer", str(layer), "--business", "Alpha Work", "--yes")

    def test_move_refuses_a_shared_folder_name(self):
        self.ok("add-business", "Other", "ALPHA work", "--purpose", "same folder", "--yes")
        self.refused("BUSINESS_EXISTS", "move-business", "Alpha Work", "Other", "--yes")

    def test_relink_keeps_one_primary_and_aligns_the_intent(self):
        layer = self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample", registry_state="reflected"))
        self.ok("relink", "L-TEST-1", "Gamma Work", "--yes")
        self.assertEqual("Gamma Work", self.primary("L-TEST-1"))
        member = self.member(layer)
        self.assertEqual((self.uid("Gamma Work"), self.prg("Other"), "reflected"),
                         (member["business_uid"], member["program_uid"], member["registry_state"]))
        self.assertIn("no change", self.ok("relink", "L-TEST-1", "Gamma Work", "--yes"))
        self.refused("NO_PRIMARY", "relink", "L-TEST-2", "Gamma Work", "--yes")

    def test_relink_promotes_a_related_link(self):
        self.ok("link", "L-TEST-1", "Beta Work", "--related", "--yes")
        self.ok("relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertEqual([("primary",)], self.rows("SELECT relation_type FROM business_project_links WHERE state='confirmed'"))

    def test_relink_leaves_an_intent_that_only_names_the_domain(self):
        layer = self.layer("L-TEST-1", extra="membership: {read_domain: work}\n")
        before = (layer / "intent.yaml").read_bytes()
        self.ok("relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertEqual(before, (layer / "intent.yaml").read_bytes())

    def test_missing_or_duplicate_layer_is_told_with_the_fix(self):
        out = self.ok("relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertIn("[NOTICE] no Layer with scope_id L-TEST-1", out)
        self.assertIn(self.uid("Beta Work"), out)
        self.layer("L-TEST-1", "one")
        self.layer("L-TEST-1", "two")
        self.assertIn("2 Layers have scope_id", self.ok("relink", "L-TEST-1", "Alpha Work", "--yes"))

    def test_unreadable_intent_is_told_and_relink_again_aligns_it(self):
        layer = self.layer("L-TEST-1", extra="membership:\n  business_uid: %s\n  bad: [\n" % self.uid("Alpha Work"))
        self.assertIn("is not valid YAML", self.ok("relink", "L-TEST-1", "Beta Work", "--yes"))
        self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))
        self.ok("relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertEqual(self.uid("Beta Work"), self.member(layer)["business_uid"])

    def test_a_failure_in_the_middle_restores_both_sides(self):
        self.ok("link", "L-TEST-2", "Alpha Work", "--yes")
        self.layer("L-TEST-1", "one", self.full("Alpha Work", "Sample"))
        self.layer("L-TEST-2", "two", self.full("Alpha Work", "Sample"))
        module, before = self.module(), (self.dump(), self.files())
        real, calls = module._atomic_write, []

        def second_fails(path, raw):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("disk full")
            real(path, raw)
        with mock.patch.object(module, "_atomic_write", second_fails):
            code, out = self.main(module, "move-business", "Alpha Work", "Other", "--yes")
        self.assertEqual(3, code, out)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(before, (self.dump(), self.files()))

    def test_retire_business_stops_while_projects_are_open(self):
        self.layer("L-TEST-2", "waiting", self.full("Alpha Work", "Sample", registry_state="pending"))
        out = self.refused("OPEN_PROJECTS", "retire-business", "Alpha Work", "--yes")
        self.assertIn("relink L-TEST-1", out)
        self.assertIn("L-TEST-2 (chosen in intent.yaml", out)
        self.ok("choose", "--layer", str(self.flow / "waiting"), "--business", "Beta Work", "--yes")
        for state in ("planned", "paused"):
            self.status("L-TEST-1", state)
            self.refused("OPEN_PROJECTS", "retire-business", "Alpha Work", "--yes")
        self.status("L-TEST-1", "completed")
        self.ok("retire-business", "Alpha Work", "--yes")
        self.assertEqual("Alpha Work", self.primary("L-TEST-1"))  # 記録として残る
        self.refused("BUSINESS_NOT_UNIQUE", "rename-business", "Alpha Work", "x", "--yes")
        self.refused("BUSINESS_NOT_UNIQUE", "link", "L-TEST-2", "Alpha Work", "--yes")
        self.status("L-TEST-1", "active")  # 再開した案件は付け替えられる
        self.ok("relink", "L-TEST-1", "Beta Work", "--yes")

    def test_retire_business_offers_unlink_for_related(self):
        self.ok("link", "L-TEST-1", "Beta Work", "--related", "--yes")
        out = self.refused("OPEN_PROJECTS", "retire-business", "Beta Work", "--yes")
        self.assertIn("unlink L-TEST-1 %s --yes" % self.uid("Beta Work"), out)

    def test_retire_program_needs_no_active_business(self):
        out = self.refused("ACTIVE_BUSINESS", "retire-program", "Other", "--yes")
        self.assertIn("move-business %s" % self.uid("Gamma Work"), out)
        self.ok("move-business", "Gamma Work", "Sample", "--yes")
        self.ok("retire-program", "Other", "--yes")
        self.refused("PROGRAM_NOT_UNIQUE", "move-business", "Gamma Work", "Other", "--yes")
        self.refused("retired Program keeps its key", "add-program", "Other", "--yes")

    def test_box_of_another_program_blocks_only_open_projects(self):
        layer = self.box(self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample")))
        self.assertIn("no change", self.ok("move-business", "Alpha Work", "Sample", "--yes"))
        self.refused("BOX_IN_OTHER_PROGRAM", "move-business", "Alpha Work", "Other", "--yes")
        self.refused("BOX_IN_OTHER_PROGRAM", "relink", "L-TEST-1", "Gamma Work", "--yes")
        self.ok("relink", "L-TEST-1", "Beta Work", "--yes")  # 同じ Program の中なら動かせる
        self.status("L-TEST-1", "completed")
        self.assertIn("saved copies stay there", self.ok("move-business", "Beta Work", "Other", "--yes"))

    def test_shared_stock_binding_is_protected(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TABLE stock_bindings(binding_id TEXT, program_uid TEXT, business_uid TEXT)")
            conn.execute("INSERT INTO stock_bindings VALUES('b',?,?)", (self.prg("Sample"), self.uid("Beta Work")))
            conn.commit()
        for args in (("rename-program", "Sample", "x"), ("rename-business", "Beta Work", "x"),
                     ("move-business", "Beta Work", "Other"), ("retire-business", "Beta Work")):
            self.refused("SHARED_STOCK_BOUND", *args, "--yes")

    def test_box_is_ignored_when_its_place_does_not_come_from_the_registry(self):
        self.box(self.layer("L-TEST-1"))
        config = self.root / ".ai-plc/config.yaml"
        config.parent.mkdir(exist_ok=True)
        config.write_text("aipm_archive: {where: stock}\n")
        self.refused("BOX_IN_OTHER_PROGRAM", "relink", "L-TEST-1", "Gamma Work", "--yes")
        for text in ("aipm_archive: {where: layer}\n", "aipm_archive: {business: none}\n"):
            config.write_text(text)
            self.assertIn("[PLAN]", self.ok("relink", "L-TEST-1", "Gamma Work"))

    def test_copies_inside_a_layer_are_not_layers(self):
        layer = self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))
        copies = [self.layer("L-TEST-1", "alpha/" + sub, self.full("Alpha Work", "Sample"))
                  for sub in ("Documents/before", "Context/old")]
        before = [(c / "intent.yaml").read_bytes() for c in copies]
        self.assertNotIn("[NOTICE]", self.ok("relink", "L-TEST-1", "Beta Work", "--yes"))
        self.assertEqual(self.uid("Beta Work"), self.member(layer)["business_uid"])
        self.ok("move-business", "Beta Work", "Other", "--yes")
        self.assertEqual(self.prg("Other"), self.member(layer)["program_uid"])
        self.assertEqual(before, [(c / "intent.yaml").read_bytes() for c in copies])

    def test_layers_under_the_other_base_and_the_registered_place(self):
        base_dir = self.root / ".ai-plc/projects/one"
        base_dir.mkdir(parents=True)
        (base_dir / "intent.yaml").write_text("scope_id: L-TEST-1\n" + self.full("Alpha Work", "Sample"))
        self.ok("relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertEqual(self.uid("Beta Work"), self.member(base_dir)["business_uid"])
        other = self.layer("L-TEST-1", "copy", self.full("Alpha Work", "Sample"))  # 2つあれば Registry の場所を使う
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("UPDATE projects SET top_page_url=? WHERE scope_id='L-TEST-1'", (str(other.relative_to(self.root)),))
            conn.commit()
        self.ok("relink", "L-TEST-1", "Gamma Work", "--yes")
        self.assertEqual(self.uid("Gamma Work"), self.member(other)["business_uid"])
        self.assertEqual(self.uid("Beta Work"), self.member(base_dir)["business_uid"])

    def test_relink_refuses_other_domains_registries_and_shared_stock(self):
        for extra, code in ((self.full("Alpha Work", "Sample", read_domain="private"), "DOMAIN"),
                            (self.full("Alpha Work", "Sample", workspace_id="wsp_other"), "WORKSPACE_MISMATCH"),
                            ("classification: {affiliation: private}\nmembership: {read_domain: work}\n", "DOMAIN_CONFLICT"),
                            ("aipm: {stock_selector: s}\n", "SHARED_STOCK_BOUND")):
            with self.subTest(code=code):
                self.layer("L-TEST-1", extra=extra)
                self.refused(code, "relink", "L-TEST-1", "Beta Work", "--yes")

    def test_an_edit_between_reading_and_writing_is_kept(self):
        layer = self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))
        module, before = self.module(), self.dump()
        commit = module._Changes.commit

        def late(changes, conn):
            (layer / "intent.yaml").write_text("scope_id: L-TEST-1\nmine: 1\n")
            return commit(changes, conn)
        with mock.patch.object(module._Changes, "commit", late):
            code, out = self.main(module, "relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertEqual(2, code, out)
        self.assertIn("INTENT_CHANGED", out)
        self.assertEqual(before, self.dump())
        self.assertIn("mine: 1", (layer / "intent.yaml").read_text())

    def test_move_tells_a_layer_that_was_not_found(self):
        self.assertIn("no Layer with scope_id L-TEST-1", self.ok("move-business", "Alpha Work", "Other", "--yes"))

    def test_retire_needs_to_know_every_choice(self):
        self.status("L-TEST-1", "cancelled")  # 中止も、終わった案件
        self.layer("L-TEST-2", "broken", "membership:\n  business_uid: %s\n  x: [\n" % self.uid("Alpha Work"))
        self.assertIn("not valid YAML", self.refused("OPEN_PROJECTS", "retire-business", "Alpha Work", "--yes"))
        self.layer("L-TEST-2", "broken")
        self.ok("retire-business", "Alpha Work", "--yes")

    def test_retire_program_checks_direct_projects_and_shared_stock(self):
        self.ok("add-program", "Empty", "--yes")
        uid = self.prg("Empty")
        with closing(sqlite3.connect(self.db)) as conn:
            conn.row_factory = sqlite3.Row
            row = dict(conn.execute("SELECT * FROM program_memberships LIMIT 1").fetchone())
            project = conn.execute("SELECT id, sync_uid FROM projects WHERE scope_id='L-TEST-2'").fetchone()
            row.update(membership_uid="pmb_direct", program_uid=uid, target_kind="aiplc_project", business_uid=None,
                       project_id=project["id"], aiplc_uid=project["sync_uid"], project_epoch=1, project_version=2,
                       identity_snapshot="{}")
            conn.execute("INSERT INTO program_memberships(%s) VALUES(%s)" % (",".join(row), ",".join("?" * len(row))),
                         list(row.values()))
            conn.execute("CREATE TABLE stock_bindings(binding_id TEXT, program_uid TEXT, business_uid TEXT)")
            conn.execute("INSERT INTO stock_bindings VALUES('b',?,NULL)", (uid,))
            conn.commit()
        self.assertIn("L-TEST-2", self.refused("OPEN_PROJECTS", "retire-program", "Empty", "--yes"))
        self.status("L-TEST-2", "completed")
        self.refused("SHARED_STOCK_BOUND", "retire-program", "Empty", "--yes")

    def test_a_program_name_stays_unique_after_a_rename(self):
        self.ok("rename-program", "Sample", "New", "--yes")
        self.refused("PROGRAM_EXISTS", "add-program", "New", "--yes")
        self.refused("NAME_INVALID", "rename-program", "Other", "stock:Sample", "--yes")

    def test_a_registry_of_another_tree_needs_a_root(self):
        module = self.module()
        self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))
        for args in (("move-business", "Alpha Work", "Other"), ("relink", "L-TEST-1", "Beta Work"),
                     ("retire-business", "Beta Work"), ("reflect",)):
            with mock.patch.object(module, "HERE", Path("/elsewhere/.claude/db")):
                before = self.dump(), self.files()
                code, out = self.main(module, "--db", str(self.db), *args, "--yes")
                self.assertEqual((2, True), (code, "ROOT_NEEDED" in out), out)
                self.assertEqual(before, (self.dump(), self.files()))
        sync = module._sync()
        with mock.patch.object(module, "HERE", Path("/elsewhere/.claude/db")), \
                mock.patch.object(module, "_sync", lambda: sync):
            code, out = self.main(module, "--db", str(self.db), "--root", str(self.root), "relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertEqual(0, code, out)

    def test_a_registry_placed_by_this_trees_config_needs_no_root(self):
        import shutil
        layer = self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))
        moved = self.root / "data/ai_plc.db"
        moved.parent.mkdir()
        for name in ("ai_plc.db", "workspace_identity.json"):
            if (self.db.parent / name).is_file():
                shutil.copy2(self.db.parent / name, moved.parent / name)
        (self.root / ".ai-plc").mkdir(exist_ok=True)
        (self.root / ".ai-plc/config.yaml").write_text("id_allocation: {db_path: data/ai_plc.db}\n")
        module = self.module()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ):
            os.environ.pop("AIPLC_DB", None)
            code = module.main(["relink", "L-TEST-1", "Beta Work", "--yes"])
        self.assertEqual(0, code, out.getvalue())
        self.assertEqual(self.uid("Beta Work"), self.member(layer)["business_uid"])
        other = self.root / "other/.claude/db"  # 設定で指していても、別のリポジトリの DB なら止める
        other.mkdir(parents=True)
        for path in moved.parent.iterdir():
            shutil.copy2(path, other / path.name)
        config = self.root / ".ai-plc/config.yaml"
        config.write_text("id_allocation: {db_path: %s}\n" % json.dumps(str(other / "ai_plc.db")))
        out, before = io.StringIO(), self.files()
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ):
            os.environ.pop("AIPLC_DB", None)
            code = module.main(["relink", "L-TEST-1", "Gamma Work", "--yes"])
        self.assertEqual((2, True, before), (code, "ROOT_NEEDED" in out.getvalue(), self.files()))
        paths = module._load_sibling("p", "aiplc_paths.py")
        with mock.patch.object(paths, "main_root", lambda start: Path("/main")), \
                mock.patch.object(module, "_load_sibling", lambda *a: paths):  # linked worktree の設定は写し
            self.assertFalse(module._configured_here(module.HERE.parents[1], moved.resolve()))

    def test_the_registered_place_is_used_only_inside_the_layer_folders(self):
        outside = self.root.parent / (self.root.name + "-outside")
        outside.mkdir()
        self.addCleanup(lambda: ((outside / "intent.yaml").unlink(), outside.rmdir()))
        (outside / "intent.yaml").write_text("scope_id: L-TEST-1\n" + self.full("Alpha Work", "Sample"))
        copy = self.layer("L-TEST-1", "alpha/Documents/before", self.full("Alpha Work", "Sample"))
        before = (outside / "intent.yaml").read_bytes(), (copy / "intent.yaml").read_bytes()
        targets = ("Beta Work", "Alpha Work", "Beta Work")
        for url, target in zip((str(outside), "../" + outside.name, str(copy.relative_to(self.root))), targets):
            with closing(sqlite3.connect(self.db)) as conn:
                conn.execute("UPDATE projects SET top_page_url=? WHERE scope_id='L-TEST-1'", (url,))
                conn.commit()
            self.assertIn("no Layer with scope_id", self.ok("relink", "L-TEST-1", target, "--yes"))
        self.assertEqual(before, ((outside / "intent.yaml").read_bytes(), (copy / "intent.yaml").read_bytes()))

    def test_an_existing_folder_with_the_new_name_is_told(self):
        place = self.root / "Stock/programs/Sample/projects/Taken"
        place.mkdir(parents=True)
        (place / "x.md").write_text("x")
        self.assertIn("already exists and is not empty", self.ok("rename-business", "Alpha Work", "Taken", "--yes"))

    @unittest.skipUnless(base.PACKAGE.is_file(), "aipm-guided is not in this checkout")
    def test_box_archive_follows_each_change(self):
        sys.path.insert(0, str(base.PACKAGE.parent))
        self.addCleanup(sys.path.remove, str(base.PACKAGE.parent))
        package = load_module(base.PACKAGE, "manage_package_%d" % id(self))
        layer = self.layer("L-TEST-1", extra=self.full("Alpha Work", "Sample"))

        def target(program):
            with mock.patch.object(package, "build_contract", return_value={"bindings": {"project_id": "box"}}):
                return package.archive_business(layer, self.root, program, registry_db=self.db)["target_rel"]
        self.assertEqual("Stock/programs/Sample/projects/Alpha Work/box", target("Sample"))
        self.ok("rename-business", "Alpha Work", "Renamed", "--yes")
        self.assertEqual("Stock/programs/Sample/projects/Renamed/box", target("Sample"))
        self.ok("move-business", "Renamed", "Other", "--yes")
        self.assertEqual("Stock/programs/Other/projects/Renamed/box", target("Other"))
        self.ok("relink", "L-TEST-1", "Beta Work", "--yes")
        self.assertEqual("Stock/programs/Sample/projects/Beta Work/box", target("Sample"))


class ChooseAndReflect(ManageCase):
    def pick(self, scope, name, business, *more):
        layer = self.layer(scope, name)
        self.ok("choose", "--layer", str(layer), "--business", business, *more, "--yes")
        return layer

    def test_choose_then_reflect_then_where(self):
        layer = self.layer("L-TEST-2", "new")
        out = self.ok("suggest", "--layer", str(layer))
        self.assertIn("Sample / Beta Work", out)
        self.assertNotIn("Hobby", out)
        self.assertNotIn("Home", out)
        self.assertIn("1 private business project(s) are not shown", out)
        before = self.dump()
        self.ok("choose", "--layer", str(layer), "--business", "Beta Work", "--yes")
        self.assertEqual(before, self.dump())  # choose は Registry に書かない
        self.assertEqual("pending", self.member(layer)["registry_state"])
        plan = self.ok("reflect")
        self.assertEqual(before, self.dump())
        code = plan.split("--expect ")[1].split()[0]
        self.ok("reflect", "--expect", code, "--yes")
        self.assertEqual("Beta Work", self.primary("L-TEST-2"))
        self.assertEqual("reflected", self.member(layer)["registry_state"])
        self.assertIn("projects/Beta Work/", self.ok("where", "L-TEST-2"))
        after = self.dump(), self.files()
        self.assertIn("nothing to reflect", self.ok("reflect", "--yes"))
        self.assertEqual(after, (self.dump(), self.files()))
        self.assertIn("already linked", self.ok("suggest", "--layer", str(layer)))

    def test_one_mismatch_writes_nothing(self):
        good = self.pick("L-TEST-2", "good", "Beta Work")
        bad = self.layer("L-TEST-9", "bad", self.full("Alpha Work", "Sample", registry_state="pending"))
        self.assertIn("L-TEST-9", self.refused("REFLECT_MISMATCH", "reflect", "--yes"))
        self.ok("reflect", "--layer", str(good), "--yes")  # 絞れば進める
        self.assertEqual("Beta Work", self.primary("L-TEST-2"))
        self.assertEqual("pending", self.member(bad)["registry_state"])

    def test_reflect_refuses_what_changed_since_the_choice(self):
        layer = self.pick("L-TEST-2", "new", "Beta Work")
        self.refused("PLAN_CHANGED", "reflect", "--expect", "000000000000", "--yes")
        text = (layer / "intent.yaml").read_text(encoding="utf-8")
        (layer / "intent.yaml").write_text(text.replace(self.prg("Sample"), self.prg("Other")), encoding="utf-8")
        self.refused("PROGRAM_MISMATCH", "reflect", "--yes")
        (layer / "intent.yaml").write_text(text, encoding="utf-8")
        self.layer("L-TEST-2", "copy")
        self.refused("SCOPE_DUPLICATED", "reflect", "--yes")

    def test_existing_link_is_not_replaced(self):
        layer = self.layer("L-TEST-1")
        self.refused("PRIMARY_EXISTS", "choose", "--layer", str(layer), "--business", "Beta Work", "--yes")
        self.ok("choose", "--layer", str(layer), "--business", "Alpha Work", "--yes")
        self.assertEqual("reflected", self.member(layer)["registry_state"])
        self.layer("L-TEST-1", extra=self.full("Beta Work", "Sample", registry_state="pending"))
        self.refused("PRIMARY_EXISTS", "reflect", "--yes")

    def test_domain_only_membership_is_kept(self):
        layer = self.layer("L-TEST-2", "home", "membership: {read_domain: private, note: mine}  # c\ntail: 1\n")
        out = self.ok("suggest", "--layer", str(layer))
        self.assertIn("Hobby", out)
        self.assertNotIn("Alpha Work", out)
        self.ok("choose", "--layer", str(layer), "--business", "Hobby", "--yes")
        member = self.member(layer)
        self.assertEqual(("private", "mine", self.uid("Hobby")), (member["read_domain"], member["note"], member["business_uid"]))
        self.assertIn("# c\ntail: 1\n", (layer / "intent.yaml").read_text(encoding="utf-8"))

    def test_private_is_stated_not_guessed(self):
        layer = self.layer("L-TEST-2", "home")
        self.assertNotIn("Hobby", self.ok("suggest", "--layer", str(layer)))
        self.ok("choose", "--layer", str(layer), "--business", "Hobby", "--private", "--yes")
        self.assertEqual("private", self.member(layer)["read_domain"])
        self.layer("L-TEST-2", "home", "classification: {affiliation: private}\n")
        self.assertIn("Hobby", self.ok("suggest", "--layer", str(layer)))
        self.layer("L-TEST-2", "home", "membership: {read_domain: personal}\n")
        self.refused("DOMAIN_INVALID", "suggest", "--layer", str(layer))

    def test_boxes_are_checked_when_choosing_and_reflecting(self):
        layer = self.box(self.layer("L-TEST-2", "new"))
        self.refused("BOX_IN_OTHER_PROGRAM", "choose", "--layer", str(layer), "--business", "Gamma Work", "--yes")
        self.layer("L-TEST-2", "new", self.full("Gamma Work", "Other", registry_state="pending"))
        self.refused("BOX_IN_OTHER_PROGRAM", "reflect", "--yes")
        self.status("L-TEST-2", "completed")
        self.assertIn("saved copies stay there", self.ok("reflect"))

    def test_choosing_outside_the_searched_places_says_how_to_reflect(self):
        layer = self.root / "Flow/Production"
        layer.mkdir(parents=True)
        (layer / "intent.yaml").write_text("scope_id: L-TEST-2\n")
        self.assertIn("reflect --layer", self.ok("choose", "--layer", str(layer), "--business", "Beta Work", "--yes"))
        self.assertIn("nothing to reflect", self.ok("reflect", "--yes"))
        self.ok("reflect", "--layer", str(layer), "--yes")
        self.assertEqual("Beta Work", self.primary("L-TEST-2"))

    def test_reflect_refuses_every_kind_of_mismatch(self):
        for more, code in (({"read_domain": "private"}, "DOMAIN"), ({"workspace_id": "wsp_other"}, "WORKSPACE_MISMATCH")):
            layer = self.layer("L-TEST-2", "new", self.full("Beta Work", "Sample", registry_state="pending", **more))
            self.refused(code, "reflect", "--layer", str(layer), "--yes")
        self.layer("L-TEST-2", "new", self.full("Beta Work", "Sample", registry_state="pending"))
        self.ok("link", "L-TEST-2", "Beta Work", "--related", "--yes")
        self.refused("LINK_EXISTS", "reflect", "--yes")

    def test_a_pending_choice_that_cannot_be_read_stops_the_batch(self):
        self.pick("L-TEST-2", "good", "Beta Work")
        self.layer("L-TEST-1", "bad", "membership:\n  registry_state: pending\n  x: [\n")
        self.refused("REFLECT_MISMATCH", "reflect", "--yes")
        self.layer("L-TEST-1", "bad", "x: [\n")  # 所属を選んでいない案件の書き間違いでは止めない
        self.ok("reflect", "--yes")

    def test_work_and_private_are_reflected_apart(self):
        home = self.pick("L-TEST-2", "home", "Hobby", "--private")
        out = self.ok("reflect", "--yes")
        self.assertNotIn("Hobby", out)
        self.assertNotIn("L-TEST-2", out)
        self.assertIn("1 private choice(s) also wait", out)
        self.assertIsNone(self.primary("L-TEST-2"))
        self.assertIn("Home / Hobby", self.ok("reflect", "--private", "--yes"))
        self.assertEqual("reflected", self.member(home)["registry_state"])
        self.assertIn("Hobby", self.ok("suggest", "--layer", str(home)))

    def test_names_of_the_other_side_are_not_told(self):
        layer = self.layer("L-TEST-2", "new")
        out = self.refused("DOMAIN", "choose", "--layer", str(layer), "--business", self.uid("Hobby"), "--yes")
        self.assertNotIn("Hobby", out)
        out = self.refused("DOMAIN", "relink", "L-TEST-1", self.uid("Hobby"), "--yes")
        self.assertNotIn("Hobby", out)
        self.ok("link", "L-TEST-2", "Hobby", "--yes")
        self.assertIn("already linked", self.ok("suggest", "--layer", str(layer)))  # 書いていなければ、つなぎ先に合わせる
        self.layer("L-TEST-2", "new", "membership: {read_domain: work}\n")
        self.assertNotIn("Hobby", self.refused("DOMAIN_CONFLICT", "suggest", "--layer", str(layer)))

    def test_what_cannot_be_rewritten_exactly_is_refused(self):
        for text in ("scope_id: L-TEST-2\na: &a work\nmembership: {read_domain: *a}\n", "scope_id: L-TEST-2\ntail: |\n  a"):
            layer = self.layer("L-TEST-2", "odd")
            (layer / "intent.yaml").write_text(text, encoding="utf-8")
            self.refused("INTENT_NOT_EDITABLE", "choose", "--layer", str(layer), "--business", "Beta Work", "--yes")

    def test_parent_is_marked(self):
        layer = self.layer("L-TEST-2", "child", "parent_scope: L-TEST-1\n")
        self.assertIn("[same as the parent project]", self.ok("suggest", "--layer", str(layer)))
        data = json.loads(self.ok("suggest", "--layer", str(layer), "--json"))
        self.assertEqual(self.uid("Alpha Work"), data["parent_business_uid"])

    def test_every_yaml_shape_is_edited_in_place(self):
        shapes = ("", "membership:\ntail: 1\n", "membership: null\ntail: 1\n", "membership: {}\ntail: 1\n",
                  "membership:\n    note: 日本語  # c\ntail: 1\n", "membership: {\n  note: x\n}\ntail: 1\n",
                  "membership:\n  business_uid:\n  program_uid: ~\ntail: |\n  a\n  b\n")
        for n, shape in enumerate(shapes):
            for newline in ("\n", "\r\n"):
                with self.subTest(shape=shape, newline=newline):
                    layer = self.layer("L-TEST-2", "shape")
                    path = layer / "intent.yaml"
                    text = "\ufeff" * (n == 1) + ("scope_id: L-TEST-2\n" + shape).replace("\n", newline)
                    path.write_bytes(text.encode("utf-8"))
                    old = yaml.safe_load(text)
                    self.ok("choose", "--layer", str(layer), "--business", "Beta Work", "--yes")
                    new = yaml.safe_load(path.read_bytes().decode("utf-8"))
                    self.assertEqual(self.uid("Beta Work"), new["membership"]["business_uid"])
                    self.assertEqual({k: v for k, v in old.items() if k != "membership"},
                                     {k: v for k, v in new.items() if k != "membership"})
                    self.assertEqual(newline == "\r\n", b"\r\n" in path.read_bytes())

    def test_intent_that_cannot_be_edited_is_left_alone(self):
        for text in ("scope_id: L-TEST-2\nmembership: [a]\n", "scope_id: L-TEST-2\nx: [\n",
                     "scope_id: L-TEST-2\nmembership: {note: 1}\nmembership: {note: 2}\n"):
            layer = self.layer("L-TEST-2", "odd")
            (layer / "intent.yaml").write_text(text, encoding="utf-8")
            self.refused("INTENT_", "choose", "--layer", str(layer), "--business", "Beta Work", "--yes")


class WithoutTables(unittest.TestCase):
    setUp = base.BusinessRegistryTest.setUp
    _run = base.BusinessRegistryTest._run

    def test_suggest_asks_nothing_without_tables_or_registry(self):
        layer = self.root / "Flow/x"
        layer.mkdir(parents=True)
        (layer / "intent.yaml").write_text("scope_id: L-TEST-1\n")
        code, out = self._run("suggest", "--layer", str(layer))
        self.assertEqual((0, True), (code, out.startswith("[SKIP]")), out)
        self.assertEqual([], json.loads(self._run("suggest", "--layer", str(layer), "--json")[1])["candidates"])
        self.db.write_bytes(b"not a database" * 100)
        code, out = self._run("suggest", "--layer", str(layer))
        self.assertEqual((3, True), (code, out.startswith("[BLOCKED] DB_ERROR")), out)
        self.db.unlink()
        code, out = self._run("suggest", "--layer", str(layer))
        self.assertEqual((0, True), (code, out.startswith("[SKIP]")), out)
        self.assertFalse(self.db.exists())


if __name__ == "__main__":
    unittest.main()
