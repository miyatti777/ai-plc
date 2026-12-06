"""Build intent.addons / addon_init from an addon manifest (read-only).

Synthetic fixtures only.
"""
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
from test_plc_addon import inventory, NOW

ROOT = SCRIPTS.parents[1]   # .claude/skills (core/skills in the source tree)


def make_layer(base):
    case = Path(base) / "layer"
    (case / "Documents/addon/forms").mkdir(parents=True)
    (case / "Context").mkdir()
    (case / "Documents/addon/guide.md").write_text("# 合成の案内\n")
    (case / "Documents/addon/common.md").write_text("# 合成の共通の約束\n")
    (case / "Documents/addon/forms/init.md").write_text("記録の箱の準備（合成）\n")
    (case / "Documents/addon/forms/weekly.md").write_text("週次の型（合成）\n")
    manifest = {"addon_id": "synthetic-pmo", "addon_version": "0.3",
                "guide": {"path": "guide.md", "version": "0.4"}, "common": {"path": "common.md", "version": "0.5"},
                "forms": [{"form_id": "project-init", "path": "forms/init.md", "version": "0.1"},
                          {"form_id": "weekly", "path": "forms/weekly.md", "version": "0.2"}],
                "init_form_id": "project-init", "read_limits": {"max_guide_items": 1, "max_form_items": 2}}
    (case / "Documents/addon/manifest.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
    (case / "Context/addon-selection.md").write_text("- **選んだアドオン**：addon_id `synthetic-pmo`、addon_version `0.3`\n")
    (case / "intent.yaml").write_text(yaml.safe_dump({"scope_id": "SYNTH-LAUNCH", "status": "active"}, allow_unicode=True))
    return case, manifest


class BindingBuilderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT"))
        self.case, self.manifest = make_layer(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self):
        (self.case / "Documents/addon/manifest.yaml").write_text(yaml.safe_dump(self.manifest, allow_unicode=True, sort_keys=False))

    def test_builds_binding_and_init_that_the_helper_accepts_without_writes(self):
        before = inventory(self.case)
        result = builder.build(self.case)
        self.assertEqual(result["route"], "binding", result)
        self.assertFalse(result["writes"])
        self.assertFalse(result["selection_created"])
        self.assertEqual(before, inventory(self.case))
        entry = result["addon_entry"]
        self.assertEqual(entry["forms"][0]["form_ref"]["relative_name"], "Documents/addon/forms/init.md")
        self.assertEqual(result["addon_init"]["declared_in"], "Documents/addon/manifest.yaml")
        # the caller writes the block; the existing helper then accepts it at Inception
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        intent.update(yaml.safe_load(result["intent_block"]))
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        selection = {k: entry[k] for k in ("addon_id", "addon_version", "selection_ref")}
        for form_id, flag in (("project-init", True), ("weekly", False)):
            refs = addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[selection], now=NOW,
                                     stage="inception", form_selected=True, form_id=form_id)
            self.assertEqual(refs["route"], "task_refs", refs)
            self.assertIs(refs["is_init_form"], flag)

    def test_manifest_without_init_returns_no_addon_init(self):
        del self.manifest["init_form_id"]
        self.write_manifest()
        result = builder.build(self.case)
        self.assertEqual(result["route"], "binding", result)
        self.assertIsNone(result["addon_init"])
        self.assertNotIn("addon_init", yaml.safe_load(result["intent_block"]))

    def test_selection_record_missing_or_naming_another_addon_holds(self):
        (self.case / "Context/addon-selection.md").write_text("addon_id `synthetic-pmo`、addon_version `0.2`\n")
        self.assertEqual(builder.build(self.case)["route"], "held")
        (self.case / "Context/addon-selection.md").unlink()
        self.assertEqual(builder.build(self.case)["route"], "held")

    def test_selection_values_must_match_exactly(self):
        for text in ("addon_id `synthetic-pmo-x`、addon_version `0.3`\n",
                     "addon_id `synthetic-pmo`、addon_version `0.30`\n",
                     "addon_id `synthetic-pmo`、addon_version `10.3`\n",
                     "addon_id `synthetic-pmo`\n",
                     "addon_id `synthetic-pmo`、addon_version `0.3`\naddon_id `other`、addon_version `0.3`\n",
                     "選んだ：synthetic-pmo 0.3\n"):
            with self.subTest(text=text):
                (self.case / "Context/addon-selection.md").write_text(text)
                self.assertEqual(builder.build(self.case)["route"], "held")
        (self.case / "Context/addon-selection.md").write_text("addon_id: synthetic-pmo\naddon_version: \"0.3\"\n")
        self.assertEqual(builder.build(self.case)["route"], "binding")  # quoted YAML value is accepted
        (self.case / "Context/addon-selection.md").write_text("addon_id: synthetic-pmo\naddon_version: 0.3\n")
        self.assertEqual(builder.build(self.case)["route"], "binding")

    def test_selection_ref_must_be_a_selection_record_under_context(self):
        for ref in ("Documents/addon/manifest.yaml", "intent.yaml", "Context/notes.md", "../Context/addon-selection.md"):
            with self.subTest(ref=ref):
                self.assertEqual(builder.build(self.case, selection_ref=ref)["route"], "held")
        self.assertEqual(builder.build(self.case, addon_dir=".")["route"], "held")
        self.assertEqual(builder.build(self.case, addon_dir="Documents")["route"], "held")

    def test_invalid_manifests_hold(self):
        cases = [
            lambda m: m.update(unknown=True),
            lambda m: m.pop("guide"),
            lambda m: m.update(init_form_id="missing"),
            lambda m: m["forms"].append({"form_id": "weekly", "path": "forms/weekly.md", "version": "0.2"}),
            lambda m: m["forms"][0].update(path="../../outside.md"),
            lambda m: m["forms"][0].update(path="/etc/hosts"),
            lambda m: m["forms"][0].update(extra="x"),
            lambda m: m["read_limits"].update(max_form_items=1),
            lambda m: m.update(forms=[]),
        ]
        original = yaml.safe_dump(self.manifest)
        for change in cases:
            with self.subTest(change=change):
                self.manifest = yaml.safe_load(original)
                change(self.manifest)
                self.write_manifest()
                self.assertEqual(builder.build(self.case)["route"], "held")

    def test_missing_manifest_or_resource_holds(self):
        (self.case / "Documents/addon/forms/weekly.md").unlink()
        self.assertEqual(builder.build(self.case)["route"], "held")
        (self.case / "Documents/addon/manifest.yaml").unlink()
        self.assertEqual(builder.build(self.case)["route"], "held")

    def test_symlinked_resource_and_outside_addon_dir_hold(self):
        outside = Path(self.tmp.name) / "outside.md"
        outside.write_text("outside")
        (self.case / "Documents/addon/forms/weekly.md").unlink()
        (self.case / "Documents/addon/forms/weekly.md").symlink_to(outside)
        self.assertEqual(builder.build(self.case)["route"], "held")
        self.assertEqual(builder.build(self.case, addon_dir="../")["route"], "held")

    def test_cli_prints_json_and_exit_codes(self):
        ok = subprocess.run([sys.executable, "-B", str(SCRIPTS / "plc_addon_binding.py"), "--layer", str(self.case)],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn('"route": "binding"', ok.stdout)
        (self.case / "Context/addon-selection.md").unlink()
        held = subprocess.run([sys.executable, "-B", str(SCRIPTS / "plc_addon_binding.py"), "--layer", str(self.case)],
                              capture_output=True, text=True)
        self.assertEqual(held.returncode, 1)



def make_shared(base):
    """One addon in a shared root outside the Layers, and two Layers that select it."""
    base = Path(base)
    shared = base / "shared"
    (shared / "addons/synthetic-pmo/forms").mkdir(parents=True)
    home = shared / "addons/synthetic-pmo"
    (home / "guide.md").write_text("# 合成の案内（共通の置き場）\n")
    (home / "common.md").write_text("# 合成の共通の約束\n<!-- ADDON_PROFILE:BEGIN -->\nexclusive_group: none\n<!-- ADDON_PROFILE:END -->\n")
    (home / "forms/init.md").write_text("記録の箱の準備（合成）\n")
    (home / "forms/weekly.md").write_text("週次の型（合成）\n")
    manifest = {"addon_id": "synthetic-pmo", "addon_version": "0.3",
                "guide": {"path": "guide.md", "version": "0.4"}, "common": {"path": "common.md", "version": "0.5"},
                "forms": [{"form_id": "project-init", "path": "forms/init.md", "version": "0.1"},
                          {"form_id": "weekly", "path": "forms/weekly.md", "version": "0.2"}],
                "init_form_id": "project-init", "read_limits": {"max_guide_items": 1, "max_form_items": 2}}
    (home / "manifest.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
    layers = []
    for name in ("layer-a", "layer-b"):
        case = base / name
        (case / "Context").mkdir(parents=True)
        (case / "Context/addon-selection.md").write_text("- **選んだアドオン**：addon_id `synthetic-pmo`、addon_version `0.3`\n")
        (case / "intent.yaml").write_text(yaml.safe_dump({"scope_id": "SYNTH-" + name.upper(), "status": "active"}, allow_unicode=True))
        (case / "backlog.yaml").write_text(yaml.safe_dump({"scope_id": "SYNTH-" + name.upper(), "tasks": []}, allow_unicode=True))
        layers.append(case)
    return shared, home, layers


class CommonRootBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT"))
        self.shared, self.home, self.layers = make_shared(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def bind(self, case, **kwargs):
        kwargs.setdefault("addon_dir", "addons/synthetic-pmo")
        kwargs.setdefault("common_root", self.shared)
        return builder.build(case, **kwargs)

    def adopt(self, case):
        result = self.bind(case)
        self.assertEqual(result["route"], "binding", result)
        intent = yaml.safe_load((case / "intent.yaml").read_text())
        intent.update(yaml.safe_load(result["intent_block"]))
        (case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        entry = result["addon_entry"]
        return entry, {k: entry[k] for k in ("addon_id", "addon_version", "selection_ref")}

    def test_binding_from_the_shared_root_uses_scope_common_and_writes_nothing(self):
        before = inventory(Path(self.tmp.name))
        result = self.bind(self.layers[0])
        self.assertEqual(result["route"], "binding", result)
        self.assertEqual((result["scope"], result["writes"]), ("common", False))
        entry = result["addon_entry"]
        refs = [entry["guide_ref"], entry["common_contract_ref"]] + [f["form_ref"] for f in entry["forms"]]
        self.assertEqual({r["scope"] for r in refs}, {"common"})
        self.assertEqual(entry["guide_ref"]["relative_name"], "addons/synthetic-pmo/guide.md")
        self.assertEqual(entry["selection_ref"], "Context/addon-selection.md")
        self.assertEqual(result["addon_init"]["declared_scope"], "common")
        self.assertEqual(result["addon_init"]["declared_in"], "addons/synthetic-pmo/manifest.yaml")
        self.assertEqual(before, inventory(Path(self.tmp.name)))

    def test_two_layers_read_the_same_shared_addon_through_every_stage(self):
        import plc_addon_select as selector
        for case in self.layers:
            with self.subTest(layer=case.name):
                entry, selection = self.adopt(case)
                roots = [case, self.shared]
                common = dict(allowed_roots=roots, common_root=self.shared, verified_selections=[selection], now=NOW)
                self.assertEqual(addon.consult(case, **common)["route"], "operational_guidance")
                refs = addon.task_inputs(case, stage="inception", form_selected=True, form_id="weekly", **common)
                self.assertEqual((refs["route"], refs["is_init_form"]), ("task_refs", False), refs)
                init = addon.task_inputs(case, stage="collection_init", form_selected=True, form_id="project-init", **common)
                self.assertEqual(init["route"], "init_inputs", init)
                self.assertIn("記録の箱の準備", init["input_data"][-1]["text"])
                self.assertEqual(addon.recurring_templates(case, **common)["route"], "recurring_proposals")
                backlog = yaml.safe_load((case / "backlog.yaml").read_text())
                backlog["tasks"] = [{"id": "T1", "task_version": "v1", "status": "pending", "dependencies": [], "addon_refs": refs["addon_refs"]}]
                (case / "backlog.yaml").write_text(yaml.safe_dump(backlog, allow_unicode=True, sort_keys=False))
                run = addon.task_inputs(case, stage="operation", form_selected=True, task_id="T1", task_version="v1",
                                        approved_task_ids=["T1"], **common)
                self.assertEqual(run["route"], "task_inputs", run)
                self.assertIn("週次の型", run["input_data"][-1]["text"])
                picked = selector.selected_addons(case, read_roots=roots, common_root=self.shared)
                self.assertNotEqual(picked["route"], "held", picked)
                self.assertEqual(picked["case_addons"][0]["exclusive_group"], "none")

    def test_reading_scope_common_needs_the_common_root_and_a_permitted_read_root(self):
        case = self.layers[0]
        entry, selection = self.adopt(case)
        no_root = addon.task_inputs(case, allowed_roots=[case, self.shared], verified_selections=[selection], now=NOW,
                                    stage="inception", form_selected=True, form_id="weekly")
        self.assertEqual(no_root["route"], "held", no_root)
        self.assertIn("common root missing", no_root["reason"])
        not_permitted = addon.task_inputs(case, allowed_roots=[case], common_root=self.shared, verified_selections=[selection],
                                          now=NOW, stage="inception", form_selected=True, form_id="weekly")
        self.assertEqual(not_permitted["route"], "held", not_permitted)
        self.assertIn("read outside explicit permitted roots", not_permitted["reason"])

    def test_a_change_in_the_shared_addon_holds_every_layer_that_pinned_it(self):
        pinned = [(case, self.adopt(case)[1]) for case in self.layers]
        (self.home / "forms/weekly.md").write_text("週次の型（合成・改版）\n")
        for case, selection in pinned:
            result = addon.task_inputs(case, allowed_roots=[case, self.shared], common_root=self.shared,
                                       verified_selections=[selection], now=NOW, stage="collection_init",
                                       form_selected=True, form_id="project-init")
            self.assertEqual(result["route"], "init_inputs", result)   # the init form itself did not change
            refs = addon.task_inputs(case, allowed_roots=[case, self.shared], common_root=self.shared, verified_selections=[selection],
                                     now=NOW, stage="inception", form_selected=True, form_id="weekly")
            self.assertEqual(refs["route"], "task_refs", refs)   # Inception reads only guide/common
            backlog = yaml.safe_load((case / "backlog.yaml").read_text())
            backlog["tasks"] = [{"id": "T1", "task_version": "v1", "status": "pending", "dependencies": [], "addon_refs": refs["addon_refs"]}]
            (case / "backlog.yaml").write_text(yaml.safe_dump(backlog, allow_unicode=True, sort_keys=False))
            run = addon.task_inputs(case, allowed_roots=[case, self.shared], common_root=self.shared, verified_selections=[selection],
                                    now=NOW, stage="operation", form_selected=True, task_id="T1", task_version="v1", approved_task_ids=["T1"])
            self.assertEqual(run["route"], "held", run)          # the stage that reads the changed form holds
            self.assertIn("hash mismatch", run["reason"])
        (self.home / "manifest.yaml").write_text((self.home / "manifest.yaml").read_text() + "# changed\n")
        for case, selection in pinned:
            result = addon.task_inputs(case, allowed_roots=[case, self.shared], common_root=self.shared,
                                       verified_selections=[selection], now=NOW, stage="inception",
                                       form_selected=True, form_id="weekly")
            self.assertEqual(result["route"], "held", result)
            self.assertIn("manifest hash mismatch", result["reason"])

    def test_invalid_common_roots_and_folders_hold(self):
        import shutil
        case = self.layers[0]
        shutil.copytree(self.home, case / "Documents/addon")   # a complete addon inside the Layer: only the root check can hold it
        base = Path(self.tmp.name)
        outside = base / "outside"
        outside.mkdir()
        (outside / "guide.md").write_text("外の案内\n")
        os.symlink(self.shared, base / "shared-link")
        os.symlink(case, base / "layer-link")
        cases = {
            "root is the layer": (dict(common_root=case, addon_dir="Documents/addon"), "must be outside the Layer"),
            "root inside the layer": (dict(common_root=case / "Documents", addon_dir="addon"), "must be outside the Layer"),
            "root contains the layer": (dict(common_root=base, addon_dir=case.name + "/Documents/addon"), "must not contain it"),
            "root is a symlink to the layer": (dict(common_root=base / "layer-link", addon_dir="Documents/addon"), "must be outside the Layer"),
            "missing root": (dict(common_root=base / "nowhere"), "FileNotFoundError"),
            "root is a file": (dict(common_root=self.home / "guide.md"), "common_root must be a folder"),
            "parent traversal": (dict(addon_dir="../outside"), "must stay inside the addon folder"),
            "absolute folder": (dict(addon_dir=str(self.home)), "must stay inside the addon folder"),
            "empty folder": (dict(addon_dir="."), "addon_dir must name a folder under common_root"),
            "missing folder": (dict(addon_dir="addons/none"), "FileNotFoundError"),
        }
        for label, (kwargs, reason) in cases.items():
            with self.subTest(label=label):
                result = self.bind(case, **kwargs)
                self.assertEqual(result["route"], "held", result)
                self.assertIn(reason, result["reason"])
        # a symlinked root is resolved first: a link to the real shared root is the shared root
        self.assertEqual(self.bind(case, common_root=base / "shared-link")["route"], "binding")
        # symlinks inside the root are never followed: a linked file, and a linked folder on the way
        manifest = yaml.safe_load((self.home / "manifest.yaml").read_text())
        os.symlink(outside / "guide.md", self.home / "linked.md")
        (self.home / "manifest.yaml").write_text(yaml.safe_dump(dict(manifest, guide={"path": "linked.md", "version": "0.4"}), allow_unicode=True, sort_keys=False))
        self.assertEqual(self.bind(case)["route"], "held")
        (self.home / "manifest.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
        self.assertEqual(self.bind(case)["route"], "binding")
        os.symlink(self.shared / "addons", self.shared / "linked-addons")
        self.assertEqual(self.bind(case, addon_dir="linked-addons/synthetic-pmo")["route"], "held")

    def test_selection_record_stays_in_the_layer(self):
        case = self.layers[0]
        (case / "Context/addon-selection.md").unlink()
        (self.shared / "Context").mkdir()
        (self.shared / "Context/addon-selection.md").write_text("addon_id `synthetic-pmo` addon_version `0.3`\n")
        self.assertEqual(self.bind(case)["route"], "held")

    def test_declared_scope_rules(self):
        case = self.layers[0]
        entry, selection = self.adopt(case)
        intent = yaml.safe_load((case / "intent.yaml").read_text())
        common = dict(allowed_roots=[case, self.shared], common_root=self.shared, verified_selections=[selection], now=NOW,
                      stage="inception", form_selected=True, form_id="weekly")
        for label, change in (("unknown value", {"declared_scope": "elsewhere"}), ("case scope cannot find it", {"declared_scope": "case"})):
            with self.subTest(label=label):
                broken = dict(intent, addon_init=dict(intent["addon_init"], **change))
                (case / "intent.yaml").write_text(yaml.safe_dump(broken, allow_unicode=True, sort_keys=False))
                self.assertEqual(addon.task_inputs(case, **common)["route"], "held")
        other = dict(intent, addon_init={"addon_id": "another-addon", "addon_version": "1", "form_id": "x", "declared_scope": "elsewhere",
                                         "declared_in": "m.yaml", "manifest_sha256": "0" * 64})
        (case / "intent.yaml").write_text(yaml.safe_dump(other, allow_unicode=True, sort_keys=False))
        self.assertEqual(addon.task_inputs(case, **common)["route"], "held")   # the value is checked even for another addon's declaration
        alone = dict(intent, addon_init={k: v for k, v in intent["addon_init"].items() if k not in ("declared_in", "manifest_sha256")})
        (case / "intent.yaml").write_text(yaml.safe_dump(alone, allow_unicode=True, sort_keys=False))
        self.assertEqual(addon.task_inputs(case, **common)["route"], "held")   # declared_scope without declared_in

    def test_cli_accepts_common_root(self):
        script = Path(builder.__file__).resolve()
        proc = subprocess.run([sys.executable, "-B", str(script), "--layer", str(self.layers[0]), "--common-root", str(self.shared),
                               "--addon-dir", "addons/synthetic-pmo"], capture_output=True, text=True,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn('"scope": "common"', proc.stdout)


if __name__ == "__main__":
    unittest.main()
