"""Contract v0.12: per-operation commands for a brought-in addon that declares command_prefix.

Synthetic fixtures only. Reuses the binding fixtures without editing older tests.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml
SCRIPTS = Path(__file__).resolve().parents[1]   # .claude/skills/ai-plc/scripts (core/skills/ai-plc/scripts in the source tree)
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "tests")]
import plc_addon as addon
import plc_addon_commands as commands
import plc_addon_select as selector
from test_plc_addon import inventory, NOW
from test_plc_addon_binding import make_layer
from test_plc_addon_tools_review import adopt

OPERATIONS = [{"name": "add-item", "form_id": "weekly", "writes": True, "summary": "記録に1件足す（合成）"},
              {"name": "list-gaps", "form_id": "project-init", "writes": False, "summary": "不足を一覧にする（合成）"}]


def block(prefix="syn", operations=OPERATIONS):
    body = {"operations": operations} if prefix is None else {"command_prefix": prefix, "operations": operations}
    return "<!-- ADDON_OPERATIONS:BEGIN -->\n" + yaml.safe_dump(body, allow_unicode=True, sort_keys=False) + "<!-- ADDON_OPERATIONS:END -->\n"


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT"))
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".claude/commands").mkdir(parents=True)
        (self.root / ".claude/commands/plc-addon-op.md").write_text("core entry\n")
        self.case, self.manifest = make_layer(self.root)
        self.home = self.case / "Documents/addon"
        self.set_common(block())

    def tearDown(self):
        self.tmp.cleanup()

    def set_common(self, extra):
        (self.home / "common.md").write_text("# 合成の共通の約束\n<!-- ADDON_PROFILE:BEGIN -->\nexclusive_group: none\n<!-- ADDON_PROFILE:END -->\n" + extra)
        self.entry, self.selection = adopt(self.case)

    def plan(self):
        return commands.plan(self.case)

    def apply(self, confirm):
        return commands.apply(self.case, confirm=confirm)

    def test_selector_returns_the_prefix_only_when_declared(self):
        entry = selector.selected_addons(self.case, read_roots=[self.case])["case_addons"][0]
        self.assertEqual(entry["command_prefix"], "syn")
        self.assertEqual([o["name"] for o in entry["operations"]], ["add-item", "list-gaps"])
        self.set_common(block(prefix=None))
        entry = selector.selected_addons(self.case, read_roots=[self.case])["case_addons"][0]
        self.assertNotIn("command_prefix", entry)
        self.assertEqual(len(entry["operations"]), 2)
        self.assertEqual(self.plan()["files"], [])          # no prefix: nothing to make, same as before v0.12

    def test_invalid_prefix_gives_no_operations_and_holds_the_operation_stage(self):
        for bad in ("plc", "pm", "ppm", "S", "x", "has-hyphen", "9lead", "toolongprefix1", 3, ""):
            with self.subTest(prefix=bad):
                self.set_common(block(prefix=bad))
                result = selector.selected_addons(self.case, read_roots=[self.case])
                self.assertNotIn("operations", result["case_addons"][0])
                self.assertTrue(any("操作の宣言を読めない" in n for n in result["notes"]), result["notes"])
                held = addon.addon_operation(self.case, allowed_roots=[self.case], operation="add-item",
                                             verified_selections=[self.selection], now=NOW)
                self.assertEqual(held["route"], "held", held)
                self.assertEqual(self.plan()["files"], [])

    def test_plan_reads_only_and_apply_writes_exactly_the_plan(self):
        before = inventory(self.root)
        plan = self.plan()
        self.assertEqual(inventory(self.root), before)
        self.assertEqual(plan["route"], "command_plan", plan)
        self.assertEqual([(f["path"], f["status"]) for f in plan["files"]],
                         [(".claude/commands/syn-add-item.md", "create"), (".claude/commands/syn-list-gaps.md", "create")])
        self.assertEqual(self.apply("0" * 64)["route"], "held")     # a wrong confirmation writes nothing
        self.assertEqual(self.apply(None)["route"], "held")
        self.assertEqual(inventory(self.root), before)
        done = self.apply(plan["confirm"])
        self.assertEqual(done["route"], "command_applied", done)
        self.assertEqual(done["written"], [".claude/commands/syn-add-item.md", ".claude/commands/syn-list-gaps.md"])
        after = self.plan()
        self.assertEqual({f["status"] for f in after["files"]}, {"unchanged"})
        self.assertIsNone(after["confirm"])
        self.assertEqual(self.apply(None)["written"], [])            # nothing to write needs no confirmation

    def test_generated_file_is_the_fixed_template_without_addon_text(self):
        self.apply(self.plan()["confirm"])
        text = (self.root / ".claude/commands/syn-add-item.md").read_text()
        self.assertIn("Request: synthetic-pmo add-item $ARGUMENTS", text)
        self.assertIn(".claude/skills/plc-addon-op/SKILL.md", text)
        self.assertIn("<!-- ADDON_COMMAND: addon_id=synthetic-pmo operation=add-item generator=plc_addon_commands v1 -->", text)
        for addon_text in ("記録に1件足す", "合成の共通の約束", "週次の型", "合成の案内"):
            self.assertNotIn(addon_text, text)
        plan = self.plan()["files"][0]
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), plan["sha256"])

    def test_name_collisions_stop_the_whole_plan(self):
        cases = {
            "a file that is not generated": lambda: (self.root / ".claude/commands/syn-add-item.md").write_text("written by hand\n"),
            "a skill with the same name": lambda: (self.root / ".claude/skills/syn-list-gaps").mkdir(parents=True),
            "another addon uses the prefix": lambda: (self.root / ".claude/commands/syn-other.md").write_text(
                "<!-- ADDON_COMMAND: addon_id=another-addon operation=other generator=plc_addon_commands v1 -->\n"),
            "the same command made for another addon": lambda: (self.root / ".claude/commands/syn-add-item.md").write_text(
                "<!-- ADDON_COMMAND: addon_id=another-addon operation=add-item generator=plc_addon_commands v1 -->\n"),
        }
        for label, make in cases.items():
            with self.subTest(label=label), tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT")):
                for leftover in list((self.root / ".claude/commands").glob("syn-*")):
                    leftover.unlink()
                if (self.root / ".claude/skills").exists():
                    for folder in (self.root / ".claude/skills").iterdir():
                        folder.rmdir()
                make()
                before = inventory(self.root)
                plan = self.plan()
                self.assertGreaterEqual(plan["conflicts"], 1, plan)
                self.assertIsNone(plan["confirm"])
                self.assertTrue(all(f.get("reason") for f in plan["files"] if f["status"] == "conflict"))
                self.assertEqual(self.apply("0" * 64)["route"], "held")
                self.assertEqual(inventory(self.root), before)

    def test_two_addons_of_one_layer_with_the_same_prefix_conflict_before_anything_is_written(self):
        chosen = selector.selected_addons(self.case, read_roots=[self.case])
        first = chosen["case_addons"][0]
        second = dict(first, addon_id="another-addon", operations=[{"name": "other", "form_id": "weekly", "writes": False, "summary": "x"}])
        before = inventory(self.root)
        with mock.patch.object(selector, "selected_addons", return_value=dict(chosen, case_addons=[first, second])):
            plan = self.plan()
            self.assertEqual({f["status"] for f in plan["files"]}, {"conflict"}, plan)
            self.assertEqual(len(plan["files"]), 3)
            self.assertIsNone(plan["confirm"])
            self.assertEqual(self.apply("0" * 64)["route"], "held")
        self.assertEqual(inventory(self.root), before)

    def test_removed_and_renamed_operations_become_candidates_and_nothing_is_deleted(self):
        self.apply(self.plan()["confirm"])
        self.set_common(block(operations=OPERATIONS[:1]))            # the addon dropped list-gaps
        plan = self.plan()
        self.assertEqual([r["path"] for r in plan["remove_candidates"]], [".claude/commands/syn-list-gaps.md"])
        self.assertTrue((self.root / ".claude/commands/syn-list-gaps.md").is_file())
        self.set_common(block(prefix="other"))                       # the addon changed its prefix
        plan = self.plan()
        self.assertEqual(sorted(r["path"] for r in plan["remove_candidates"]),
                         [".claude/commands/syn-add-item.md", ".claude/commands/syn-list-gaps.md"])
        self.assertEqual({f["status"] for f in plan["files"]}, {"create"})
        listed = commands.generated(self.root)
        self.assertEqual({row["addon_id"] for row in listed}, {"synthetic-pmo"})
        self.assertEqual(len(listed), 2)

    def test_codex_adapters_are_made_only_where_they_are_installed(self):
        (self.root / ".agents/skills/ai-plc").mkdir(parents=True)
        plan = self.plan()
        self.assertEqual(len(plan["files"]), 4)
        self.apply(plan["confirm"])
        text = (self.root / ".agents/skills/ai-plc/syn-add-item/SKILL.md").read_text()
        self.assertIn("name: syn-add-item", text)
        self.assertIn("../references/codex-runtime.md", text)
        self.assertIn(".claude/skills/plc-addon-op/SKILL.md", text)
        self.assertNotIn("記録に1件足す", text)

    def test_symlinked_command_folder_holds(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / ".claude/commands/plc-addon-op.md").unlink()
        (self.root / ".claude/commands").rmdir()
        (self.root / ".claude/commands").symlink_to(outside)
        self.assertEqual(self.plan()["route"], "held")
        self.assertEqual(list(outside.iterdir()), [])

    def test_layer_without_the_addon_refuses_the_generated_command(self):
        """A generated command passes its addon id; a Layer that has not selected that addon gets no form."""
        result = addon.addon_operation(self.case, allowed_roots=[self.case], operation="add-item",
                                       verified_selections=[self.selection], requested_addon="another-addon", now=NOW)
        self.assertEqual(result["route"], "held", result)
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        intent.pop("addons"), intent.pop("addon_init", None)
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True))
        result = addon.addon_operation(self.case, allowed_roots=[self.case], operation="add-item",
                                       requested_addon="synthetic-pmo", now=NOW)
        self.assertEqual(result["route"], "unselected", result)
        self.assertEqual(self.plan()["files"], [])

    def test_cli_plan_and_list(self):
        run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "plc_addon_commands.py"), "plan", "--layer", str(self.case)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('"route": "command_plan"', run.stdout)
        run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "plc_addon_commands.py"), "list", "--repo-root", str(self.root)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('"generated": []', run.stdout)

    def test_v012_adds_only_the_command_types_and_older_contracts_are_unchanged(self):
        refs = addon.CONTRACT.parent
        old = yaml.safe_load((refs / "addon-seam-contract_v0.11.yaml").read_text())
        new = yaml.safe_load((refs / "addon-seam-contract_v0.12.yaml").read_text())
        self.assertEqual((new["schema_version"], new["derived_from"]), ("0.12", "0.11"))
        self.assertEqual(new["implemented_routes"][:len(old["implemented_routes"])], old["implemented_routes"])
        changed = sorted(k for k in new["types"] if new["types"][k] != old["types"].get(k))
        self.assertEqual(changed, ["AddonCommandPlan", "AddonOperationDeclaration"])
        self.assertEqual(sorted(set(old["types"]) - set(new["types"])), [])
        self.assertEqual(hashlib.sha256((refs / "addon-seam-contract_v0.11.yaml").read_bytes()).hexdigest(), "03c5a5d88e2acb42090e058151fd2c0a3d111e9f04e93b3b617245eb68100d9e")


if __name__ == "__main__":
    unittest.main()
