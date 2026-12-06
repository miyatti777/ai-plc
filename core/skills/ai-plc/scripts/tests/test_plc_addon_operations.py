"""Contract v0.10: operations a brought-in addon declares in its common file.

Synthetic fixtures only. Reuses the binding fixtures without editing older tests.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml
SCRIPTS = Path(__file__).resolve().parents[1]   # .claude/skills/ai-plc/scripts (core/skills/ai-plc/scripts in the source tree)
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "tests")]
import plc_addon as addon
import plc_addon_binding as builder
import plc_addon_select as selector
from test_plc_addon import inventory, NOW
from test_plc_addon_binding import make_layer, make_shared
from test_plc_addon_tools_review import adopt

BLOCK = """<!-- ADDON_OPERATIONS:BEGIN -->
operations:
- {name: add-entry, form_id: weekly, writes: true, summary: 記録を1件足す（合成）}
- {name: list-gaps, form_id: project-init, writes: false, summary: 不足を一覧にする（合成）}
<!-- ADDON_OPERATIONS:END -->
"""


def block(items):
    return "<!-- ADDON_OPERATIONS:BEGIN -->\n" + yaml.safe_dump({"operations": items}, allow_unicode=True, sort_keys=False) + "<!-- ADDON_OPERATIONS:END -->\n"


class OperationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT"))
        self.case, self.manifest = make_layer(self.tmp.name)
        self.home = self.case / "Documents/addon"
        self.set_common(BLOCK)

    def tearDown(self):
        self.tmp.cleanup()

    def set_common(self, extra):
        (self.home / "common.md").write_text("# 合成の共通の約束\n<!-- ADDON_PROFILE:BEGIN -->\nexclusive_group: none\n<!-- ADDON_PROFILE:END -->\n" + extra)
        self.entry, self.selection = adopt(self.case)

    def op(self, name, **kwargs):
        kwargs.setdefault("verified_selections", [self.selection])
        return addon.addon_operation(self.case, allowed_roots=[self.case], operation=name, now=NOW, **kwargs)

    def select(self):
        return selector.selected_addons(self.case, read_roots=[self.case])

    def test_declared_operations_are_listed_by_the_selector(self):
        before = inventory(self.case)
        result = self.select()
        self.assertNotEqual(result["route"], "held", result)
        self.assertEqual(result["case_addons"][0]["operations"], [
            {"name": "add-entry", "form_id": "weekly", "writes": True, "summary": "記録を1件足す（合成）"},
            {"name": "list-gaps", "form_id": "project-init", "writes": False, "summary": "不足を一覧にする（合成）"}])
        self.assertFalse(result["writes"])
        self.assertEqual(before, inventory(self.case))

    def test_addon_without_the_block_returns_the_same_keys_as_before(self):
        self.set_common("")
        entry = self.select()["case_addons"][0]
        self.assertEqual(sorted(entry), ["addon_id", "addon_version", "exclusive_group"])
        self.set_common(block([]))                      # an empty list is no operation either
        self.assertNotIn("operations", self.select()["case_addons"][0])

    def test_operation_stage_returns_the_form_body_without_task_or_writes(self):
        (self.case / "backlog.yaml").unlink(missing_ok=True)   # no Task and no backlog are needed
        before = inventory(self.case)
        result = self.op("add-entry")
        self.assertEqual(result["route"], "operation_inputs", result)
        self.assertEqual(result["operation"], {"addon_id": "synthetic-pmo", "name": "add-entry", "form_id": "weekly", "writes": True,
                                               "summary": "記録を1件足す（合成）"})
        self.assertEqual([r["role"] for r in result["input_data"]], ["guide_ref", "common_contract_ref", "form_ref"])
        self.assertIn("週次の型", result["input_data"][-1]["text"])
        self.assertEqual(result["addon_refs"], addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[self.selection],
                                                                 now=NOW, stage="inception", form_selected=True, form_id="weekly")["addon_refs"])
        self.assertEqual((result["dispatch"], result["writes"]), (False, False))
        self.assertIn("確定を取るまで書かない", result["caller_must"])
        self.assertNotIn("tools", result)
        self.assertEqual(before, inventory(self.case))
        readonly = self.op("list-gaps")
        self.assertEqual((readonly["operation"]["writes"], readonly["route"]), (False, "operation_inputs"))
        self.assertIn("書かない", readonly["caller_must"])

    def test_unknown_or_malformed_operation_names_hold(self):
        for name in ("no-such-op", "Add-Entry", "", "add entry", None, "../x"):
            with self.subTest(name=name):
                result = self.op(name)
                self.assertEqual(result["route"], "held", result)

    def test_invalid_declarations(self):
        good = {"name": "add-entry", "form_id": "weekly", "writes": True, "summary": "足す"}
        cases = {
            "two blocks": BLOCK + BLOCK,
            "end only": "<!-- ADDON_OPERATIONS:END -->\n",
            "other root key": "<!-- ADDON_OPERATIONS:BEGIN -->\nops: []\n<!-- ADDON_OPERATIONS:END -->\n",
            "not a list": "<!-- ADDON_OPERATIONS:BEGIN -->\noperations: add-entry\n<!-- ADDON_OPERATIONS:END -->\n",
            "unknown field": block([{**good, "run": "always"}]),
            "missing summary": block([{k: v for k, v in good.items() if k != "summary"}]),
            "bad name": block([{**good, "name": "Add Entry"}]),
            "duplicate name": block([good, dict(good)]),
            "form not in binding": block([{**good, "form_id": "no-such-form"}]),
            "writes not boolean": block([{**good, "writes": "yes"}]),
            "blank summary": block([{**good, "summary": " "}]),
            "long summary": block([{**good, "summary": "あ" * (addon.MAX_OPERATION_SUMMARY + 1)}]),
            "too many": block([{**good, "name": "op-%d" % i} for i in range(addon.MAX_OPERATIONS + 1)]),
        }
        for label, extra in cases.items():
            with self.subTest(label=label):
                self.set_common(extra)
                picked = self.select()
                self.assertNotEqual(picked["route"], "held", picked)          # the selector never Holds on this
                self.assertNotIn("operations", picked["case_addons"][0])
                self.assertTrue(any("操作の宣言を読めない" in n for n in picked["notes"]), picked["notes"])
                held = self.op("add-entry")
                self.assertEqual(held["route"], "held", held)                 # the stage that reads the form does

    def test_holds_before_reading_a_form(self):
        self.assertEqual(self.op("add-entry", verified_selections=[])["route"], "held")
        self.assertEqual(self.op("add-entry", trial_requested=True)["route"], "held")
        self.assertEqual(self.op("add-entry", no_write_requested=True)["route"], "held")
        self.assertEqual(self.op("add-entry", requested_addon="another-addon")["route"], "held")
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        for change in ({"status": "paused"}, {"status": "cancelled"}, {"trial_policy": {"effect": "observe_only"}},
                       {"addon_init_record": {**{k: intent["addon_init"][k] for k in ("addon_id", "addon_version", "form_id")}, "state": "pending"}}):
            with self.subTest(change=list(change)):
                (self.case / "intent.yaml").write_text(yaml.safe_dump({**intent, **change}, allow_unicode=True, sort_keys=False))
                self.assertEqual(self.op("add-entry")["route"], "held")
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        self.assertEqual(self.op("add-entry")["route"], "operation_inputs")

    def test_addon_init_must_match_the_binding_like_the_task_stages(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        intent["addon_init"]["addon_version"] = "9.9"
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        held = self.op("add-entry")
        self.assertEqual(held["route"], "held", held)
        self.assertIn("addon_init does not match", held["reason"])

    def test_deferred_and_blocked_layers_hold(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        for status in ("deferred", "blocked"):
            (self.case / "intent.yaml").write_text(yaml.safe_dump({**intent, "status": status}, allow_unicode=True, sort_keys=False))
            self.assertEqual(self.op("add-entry")["route"], "held", status)

    def test_an_unrelated_binding_with_a_broken_common_holds_unless_the_addon_is_named(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        (self.home / "other_common.md").write_text("# 別の約束\n")
        twin = copy.deepcopy(intent["addons"][0])
        twin["addon_id"] = "synthetic-twin"
        twin["common_contract_ref"] = {**twin["common_contract_ref"], "relative_name": "Documents/addon/other_common.md", "sha256": "0" * 64}
        intent["addons"].append(twin)
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        both = [self.selection, {**self.selection, "addon_id": "synthetic-twin"}]
        self.assertEqual(self.op("add-entry", verified_selections=both)["route"], "held")
        named = self.op("add-entry", verified_selections=both, requested_addon="synthetic-pmo")
        self.assertEqual(named["route"], "operation_inputs", named)

    def test_declaration_details(self):
        good = {"name": "add-entry", "form_id": "weekly", "writes": True, "summary": "足す"}
        self.set_common(block([{**good, "summary": "1行目\n2行目"}]))
        self.assertEqual(self.op("add-entry")["route"], "held")
        self.set_common("<!-- ADDON_OPERATIONS:BEGIN -->\noperations:\n- &a {name: add-entry, form_id: weekly, writes: true, summary: 足す}\n<!-- ADDON_OPERATIONS:END -->\n")
        self.assertEqual(self.op("add-entry")["route"], "held")          # YAML anchors are not accepted
        self.set_common(block([{**good, "summary": "  足す  "}]))
        self.assertEqual(self.op("add-entry")["operation"]["summary"], "足す")

    def test_changed_files_hold(self):
        for name in ("common.md", "forms/weekly.md", "guide.md"):
            with self.subTest(name=name):
                original = (self.home / name).read_text()
                (self.home / name).write_text(original + "改版\n")
                self.assertEqual(self.op("add-entry")["route"], "held")
                (self.home / name).write_text(original)
        self.assertEqual(self.op("add-entry")["route"], "operation_inputs")

    def test_pinned_tools_are_checked(self):
        (self.home / "tools").mkdir()
        (self.home / "tools/box_tool.py").write_text("print('synthetic tool')\n")
        self.manifest["tools"] = [{"tool_id": "box-tool", "path": "tools/box_tool.py", "version": "0.1"}]
        (self.home / "manifest.yaml").write_text(yaml.safe_dump(self.manifest, allow_unicode=True, sort_keys=False))
        self.entry, self.selection = adopt(self.case)
        result = self.op("add-entry")
        self.assertEqual([(t["tool_id"], t["verified"]) for t in result["tools"]], [("box-tool", True)])
        (self.home / "tools/box_tool.py").write_text("print('changed')\n")
        self.assertIn("tool hash mismatch: box-tool", self.op("add-entry")["reason"])

    def test_no_binding_is_unselected(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        del intent["addons"], intent["addon_init"]
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        self.assertEqual(self.op("add-entry")["route"], "unselected")

    def test_two_addons_declaring_the_same_name_need_the_addon_id(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        twin = copy.deepcopy(intent["addons"][0])
        twin["addon_id"] = "synthetic-twin"
        intent["addons"].append(twin)
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        both = [self.selection, {**self.selection, "addon_id": "synthetic-twin"}]
        self.assertEqual(self.op("add-entry", verified_selections=both)["route"], "held")
        chosen = self.op("add-entry", verified_selections=both, requested_addon="synthetic-twin")
        self.assertEqual((chosen["route"], chosen["operation"]["addon_id"]), ("operation_inputs", "synthetic-twin"))
        self.assertEqual(self.op("add-entry", verified_selections=[self.selection], requested_addon="synthetic-pmo")["route"], "held")

    def test_cli(self):
        script = Path(addon.__file__).resolve()
        proc = subprocess.run([sys.executable, "-B", str(script), "--stage", "addon_operation", "--operation", "list-gaps",
                               "--layer", str(self.case), "--read-root", str(self.case),
                               "--selection", json.dumps(self.selection, ensure_ascii=False)],
                              capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["operation"]["name"], "list-gaps")
        proc = subprocess.run([sys.executable, "-B", str(script), "--stage", "addon_operation", "--layer", str(self.case),
                               "--read-root", str(self.case), "--selection", json.dumps(self.selection, ensure_ascii=False)],
                              capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(json.loads(proc.stdout)["route"], "held")   # no --operation
        proc = subprocess.run([sys.executable, "-B", str(script), "--stage", "addon_operation", "--operation", "add-entry",
                               "--requested-addon", "synthetic-pmo", "--layer", str(self.case), "--read-root", str(self.case),
                               "--selection", json.dumps(self.selection, ensure_ascii=False)],
                              capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(json.loads(proc.stdout)["operation"]["addon_id"], "synthetic-pmo")


class SharedOperationTests(unittest.TestCase):
    def test_operations_of_an_addon_in_the_shared_root(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT")) as tmp:
            shared, home, layers = make_shared(tmp)
            (home / "common.md").write_text((home / "common.md").read_text() + BLOCK)
            case = layers[0]
            entry, selection = adopt(case, addon_dir="addons/synthetic-pmo", common_root=shared)
            picked = selector.selected_addons(case, read_roots=[case, shared], common_root=shared)
            self.assertEqual([o["name"] for o in picked["case_addons"][0]["operations"]], ["add-entry", "list-gaps"])
            result = addon.addon_operation(case, allowed_roots=[case, shared], common_root=shared, operation="add-entry",
                                           verified_selections=[selection], now=NOW)
            self.assertEqual(result["route"], "operation_inputs", result)
            missing = addon.addon_operation(case, allowed_roots=[case, shared], operation="add-entry",
                                            verified_selections=[selection], now=NOW)
            self.assertEqual(missing["route"], "held")
            self.assertNotIn("operations", selector.selected_addons(case, read_roots=[case, shared])["case_addons"][0])


class ContractV010Tests(unittest.TestCase):
    def test_v010_adds_the_operation_types_and_older_files_are_unchanged(self):
        refs = addon.CONTRACT.parent
        v09 = yaml.safe_load((refs / "addon-seam-contract_v0.9.yaml").read_text())
        v010 = yaml.safe_load(addon.OPERATION_CONTRACT.read_text())
        self.assertEqual((v010["schema_version"], v010["derived_from"]), ("0.10", "0.9"))
        self.assertEqual(sorted(set(v010["types"]) - set(v09["types"])), ["AddonOperationDeclaration", "AddonOperationInputs"])
        self.assertEqual([k for k in v09["types"] if v010["types"][k] != v09["types"][k]], ["AddonSelectionResult"])
        decl = v010["types"]["AddonOperationDeclaration"]
        self.assertEqual(set(decl["fields"]), addon.OPERATION_FIELDS)
        self.assertEqual(decl["max_items"], addon.MAX_OPERATIONS)
        self.assertIn(addon.OPERATIONS_BEGIN, decl["candidate_location"])
        self.assertEqual(v010["implemented_routes"][:len(v09["implemented_routes"])], v09["implemented_routes"])
        pins = {"0.8": "a00e7578b79f5769abaf21a185a0deaf569240bcbe7b15284d30ca1dc9c93ca2", "0.9": "1c8886c6f4ac27bb487aee8c81fe9b78b0fde675a38a654af85b2673850b5185"}
        for version, digest in pins.items():
            raw = (refs / ("addon-seam-contract_v%s.yaml" % version)).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest, version)


if __name__ == "__main__":
    unittest.main()
