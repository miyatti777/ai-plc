"""Contract v0.8: pinned addon tools (AddonToolRef) and the review of stale Task addon_refs.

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


def adopt(case, **kwargs):
    """Write the binding the builder returns into intent.yaml (the caller's job) and return (entry, selection)."""
    result = builder.build(case, **kwargs)
    if result["route"] != "binding":
        raise AssertionError(result)
    intent = yaml.safe_load((case / "intent.yaml").read_text())
    intent = {k: v for k, v in intent.items() if k not in ("addons", "addon_init")}
    intent.update(yaml.safe_load(result["intent_block"]))
    (case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
    entry = result["addon_entry"]
    return entry, {k: entry[k] for k in ("addon_id", "addon_version", "selection_ref")}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT"))
        self.case, self.manifest = make_layer(self.tmp.name)
        self.home = self.case / "Documents/addon"
        (self.case / "backlog.yaml").write_text(yaml.safe_dump({"scope_id": "SYNTH-LAUNCH", "tasks": []}, allow_unicode=True))

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self):
        (self.home / "manifest.yaml").write_text(yaml.safe_dump(self.manifest, allow_unicode=True, sort_keys=False))

    def set_tasks(self, tasks):
        (self.case / "backlog.yaml").write_text(yaml.safe_dump({"scope_id": "SYNTH-LAUNCH", "tasks": tasks}, allow_unicode=True, sort_keys=False))

    def call(self, stage, selection, **kwargs):
        return addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[selection], now=NOW,
                                 stage=stage, form_selected=True, **kwargs)


class ToolPinTests(Base):
    def setUp(self):
        super().setUp()
        (self.home / "tools").mkdir()
        (self.home / "tools/box_tool.py").write_text("print('synthetic tool')\n")
        self.manifest["tools"] = [{"tool_id": "box-tool", "path": "tools/box_tool.py", "version": "0.1"}]
        self.write_manifest()

    def test_manifest_tools_give_a_schema_02_binding_with_pinned_hashes(self):
        before = inventory(self.case)
        result = builder.build(self.case)
        self.assertEqual(result["route"], "binding", result)
        entry = result["addon_entry"]
        self.assertEqual(entry["schema_version"], "0.2")
        raw = (self.home / "tools/box_tool.py").read_bytes()
        self.assertEqual(entry["tools"], [{"tool_id": "box-tool", "tool_ref": {
            "kind": "file", "scope": "case", "version": "0.1", "relative_name": "Documents/addon/tools/box_tool.py",
            "sha256": hashlib.sha256(raw).hexdigest()}}])
        self.assertEqual(before, inventory(self.case))

    def test_manifest_without_tools_keeps_the_01_binding(self):
        del self.manifest["tools"]
        self.write_manifest()
        entry = builder.build(self.case)["addon_entry"]
        self.assertEqual(entry["schema_version"], "0.1")
        self.assertNotIn("tools", entry)

    def test_form_stages_check_the_tools_and_other_stages_do_not_read_them(self):
        entry, selection = adopt(self.case)
        init = self.call("collection_init", selection, form_id="project-init")
        self.assertEqual(init["route"], "init_inputs", init)
        self.assertEqual([(t["tool_id"], t["verified"]) for t in init["tools"]], [("box-tool", True)])
        self.assertNotIn("text", init["tools"][0])                      # the body of a tool is never returned
        self.assertFalse(init["dispatch"])
        refs = self.call("inception", selection, form_id="weekly")
        self.assertEqual(refs["route"], "task_refs", refs)
        self.assertNotIn("tools", refs)
        self.set_tasks([{"id": "T1", "task_version": "v1", "status": "pending", "dependencies": [], "addon_refs": refs["addon_refs"]}])
        run = self.call("operation", selection, task_id="T1", task_version="v1", approved_task_ids=["T1"])
        self.assertEqual(run["route"], "task_inputs", run)
        self.assertEqual(run["tools"][0]["ref"]["sha256"], entry["tools"][0]["tool_ref"]["sha256"])
        self.assertEqual(addon.consult(self.case, allowed_roots=[self.case], verified_selections=[selection], now=NOW)["route"],
                         "operational_guidance")
        self.assertNotEqual(selector.selected_addons(self.case, read_roots=[self.case])["route"], "held")

    def test_a_changed_tool_holds_the_form_stages_only(self):
        entry, selection = adopt(self.case)
        refs = self.call("inception", selection, form_id="weekly")
        self.set_tasks([{"id": "T1", "task_version": "v1", "status": "pending", "dependencies": [], "addon_refs": refs["addon_refs"]}])
        (self.home / "tools/box_tool.py").write_text("print('synthetic tool!')\n")   # one byte more
        for result in (self.call("collection_init", selection, form_id="project-init"),
                       self.call("operation", selection, task_id="T1", task_version="v1", approved_task_ids=["T1"])):
            self.assertEqual(result["route"], "held", result)
            self.assertIn("tool hash mismatch: box-tool", result["reason"])
        self.assertEqual(self.call("inception", selection, form_id="weekly")["route"], "task_refs")
        (self.home / "tools/box_tool.py").unlink()
        self.assertEqual(self.call("collection_init", selection, form_id="project-init")["route"], "held")

    def test_invalid_tool_declarations_do_not_bind(self):
        outside = Path(self.tmp.name) / "outside.py"
        outside.write_text("x\n")
        os.symlink(outside, self.home / "tools/linked.py")
        (self.home / "tools/big.py").write_bytes(b"#" * (addon.MAX_TOOL_BYTES + 1))
        tool = self.manifest["tools"][0]
        cases = {
            "empty list": [],
            "not a list": "tools/box_tool.py",
            "unknown key": [{**tool, "run": "always"}],
            "missing version": [{"tool_id": "box-tool", "path": "tools/box_tool.py"}],
            "blank id": [{**tool, "tool_id": " "}],
            "duplicate id": [tool, dict(tool)],
            "outside the addon folder": [{**tool, "path": "../../outside.py"}],
            "absolute path": [{**tool, "path": str(outside)}],
            "symlink": [{**tool, "path": "tools/linked.py"}],
            "missing file": [{**tool, "path": "tools/none.py"}],
            "too large": [{**tool, "path": "tools/big.py"}],
            "too many": [{**tool, "tool_id": "t%d" % i} for i in range(addon.MAX_TOOLS + 1)],
        }
        for label, value in cases.items():
            with self.subTest(label=label):
                self.manifest["tools"] = value
                self.write_manifest()
                self.assertEqual(builder.build(self.case)["route"], "held")

    def test_binding_rules_for_the_tools_field(self):
        entry, selection = adopt(self.case)
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        def held_with(change):
            broken = copy.deepcopy(intent)
            change(broken["addons"][0])
            (self.case / "intent.yaml").write_text(yaml.safe_dump(broken, allow_unicode=True, sort_keys=False))
            return self.call("inception", selection, form_id="weekly")
        cases = {
            "tools in a 0.1 binding": lambda b: b.update(schema_version="0.1"),
            "tools without schema_version": lambda b: b.pop("schema_version"),
            "unknown schema": lambda b: b.update(schema_version="0.3"),
            "empty tools": lambda b: b.update(tools=[]),
            "tool in another place": lambda b: b["tools"][0]["tool_ref"].update(scope="common"),
            "bad hash": lambda b: b["tools"][0]["tool_ref"].update(sha256="xyz"),
            "extra tool key": lambda b: b["tools"][0].update(run=True),
            "duplicate tool id": lambda b: b["tools"].append(copy.deepcopy(b["tools"][0])),
        }
        for label, change in cases.items():
            with self.subTest(label=label):
                self.assertEqual(held_with(change)["route"], "held")
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        self.assertEqual(self.call("inception", selection, form_id="weekly")["route"], "task_refs")

    def test_schema_02_without_tools_is_accepted(self):
        del self.manifest["tools"]
        self.write_manifest()
        entry, selection = adopt(self.case)
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        intent["addons"][0]["schema_version"] = "0.2"
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        self.assertEqual(self.call("inception", selection, form_id="weekly")["route"], "task_refs")


class SharedToolPinTests(unittest.TestCase):
    def test_tools_in_the_shared_root_are_pinned_and_checked(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT")) as tmp:
            shared, home, layers = make_shared(tmp)
            (home / "tools").mkdir()
            (home / "tools/box_tool.py").write_text("print('shared tool')\n")
            manifest = yaml.safe_load((home / "manifest.yaml").read_text())
            manifest["tools"] = [{"tool_id": "box-tool", "path": "tools/box_tool.py", "version": "0.1"}]
            (home / "manifest.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))
            case = layers[0]
            entry, selection = adopt(case, addon_dir="addons/synthetic-pmo", common_root=shared)
            self.assertEqual(entry["tools"][0]["tool_ref"]["scope"], "common")
            common = dict(allowed_roots=[case, shared], common_root=shared, verified_selections=[selection], now=NOW,
                          stage="collection_init", form_selected=True, form_id="project-init")
            self.assertEqual(addon.task_inputs(case, **common)["tools"][0]["verified"], True)
            (home / "tools/box_tool.py").write_text("print('changed')\n")
            self.assertIn("tool hash mismatch", addon.task_inputs(case, **common)["reason"])


class RefsReviewTests(Base):
    def setUp(self):
        super().setUp()
        self.entry, self.selection = adopt(self.case)
        refs = self.call("inception", self.selection, form_id="weekly")["addon_refs"]
        init = self.call("inception", self.selection, form_id="project-init")["addon_refs"]
        self.tasks = [
            {"id": "T1", "task_version": "v1", "status": "pending", "dependencies": [], "addon_refs": copy.deepcopy(refs)},
            {"id": "T2", "task_version": "v1", "status": "completed", "dependencies": [], "addon_refs": copy.deepcopy(refs)},
            {"id": "T3", "task_version": "v1", "status": "in_progress", "dependencies": [], "addon_refs": copy.deepcopy(init)},
            {"id": "T4", "task_version": "v1", "status": "pending", "dependencies": []},
        ]
        self.set_tasks(self.tasks)

    def review(self, selection=None, **kwargs):
        return addon.refs_review(self.case, allowed_roots=[self.case], verified_selections=[selection or self.selection],
                                 now=NOW, **kwargs)

    def revise_weekly(self):
        """A revision of one form: new file bytes, new addon version, a new selection record and a rebuilt binding."""
        (self.home / "forms/weekly.md").write_text("週次の型（合成・改版）\n")
        self.manifest["addon_version"] = "0.4"
        self.manifest["forms"][1]["version"] = "0.3"
        self.write_manifest()
        (self.case / "Context/addon-selection.md").write_text("- addon_id `synthetic-pmo`、addon_version `0.4`\n")
        self.entry, self.selection = adopt(self.case)

    def test_everything_current_before_a_revision(self):
        before = inventory(self.case)
        result = self.review()
        self.assertEqual(result["route"], "refs_review", result)
        self.assertEqual(result["summary"], {"current": 3, "stale": 0, "form_missing": 0, "addon_missing": 0, "invalid": 0})
        self.assertEqual(result["to_reattach"], [])
        self.assertEqual([t["task_id"] for t in result["tasks"]], ["T1", "T2", "T3"])   # T4 has no addon_refs
        self.assertFalse(result["writes"])
        self.assertEqual(before, inventory(self.case))

    def test_revision_marks_stale_tasks_and_the_proposal_lets_operation_through(self):
        self.revise_weekly()
        held = self.call("operation", self.selection, task_id="T1", task_version="v1", approved_task_ids=["T1"])
        self.assertEqual(held["route"], "held", held)          # the earlier behaviour: one Task at a time
        before = inventory(self.case)
        result = self.review()
        self.assertEqual(before, inventory(self.case))
        by = {t["task_id"]: t for t in result["tasks"]}
        self.assertEqual({k: v["state"] for k, v in by.items()}, {"T1": "stale", "T2": "stale", "T3": "stale"})
        self.assertEqual(result["to_reattach"], ["T1", "T3"])  # the completed Task is reported but not re-attached
        self.assertFalse(by["T2"]["needs_reattach"])
        proposal = by["T1"]["proposed_addon_refs"]
        self.assertEqual(proposal, self.call("inception", self.selection, form_id="weekly")["addon_refs"])
        self.assertEqual(proposal[0]["addon_version"], "0.4")
        # after the human approves the Re-Inception change, the caller writes the proposal and bumps the Task version
        self.tasks[0].update(addon_refs=proposal, task_version="v2")
        self.set_tasks(self.tasks)
        run = self.call("operation", self.selection, task_id="T1", task_version="v2", approved_task_ids=["T1"])
        self.assertEqual(run["route"], "task_inputs", run)
        self.assertEqual(self.review()["to_reattach"], ["T3"])

    def test_missing_form_missing_addon_and_invalid_refs(self):
        self.tasks[0]["addon_refs"][0]["form_id"] = "retired-form"
        self.tasks[2]["addon_refs"][0]["addon_id"] = "another-addon"
        self.tasks.append({"id": "T5", "status": "pending", "addon_refs": []})
        self.tasks.append({"id": "T6", "status": "pending", "addon_refs": [{"addon_id": "synthetic-pmo"}]})
        self.set_tasks(self.tasks)
        result = self.review()
        by = {t["task_id"]: t for t in result["tasks"]}
        self.assertEqual({k: v["state"] for k, v in by.items()},
                         {"T1": "form_missing", "T2": "current", "T3": "addon_missing", "T5": "invalid", "T6": "invalid"})
        self.assertTrue(all(by[k]["proposed_addon_refs"] is None for k in ("T1", "T3", "T5", "T6")))
        self.assertEqual(result["to_reattach"], ["T1", "T3", "T5", "T6"])

    def test_task_identity_and_open_states(self):
        self.revise_weekly()
        self.tasks[0]["status"] = "blocked"
        self.tasks[2]["status"] = "deferred"
        self.tasks.append({"id": "T7", "status": "cancelled", "addon_refs": copy.deepcopy(self.tasks[0]["addon_refs"])})
        self.set_tasks(self.tasks)
        self.assertEqual(self.review()["to_reattach"], ["T1", "T3"])     # blocked / deferred are still open; cancelled is closed
        for broken in ([dict(self.tasks[0], id="T2")] + self.tasks[1:], [{k: v for k, v in self.tasks[0].items() if k != "id"}] + self.tasks[1:]):
            self.set_tasks(broken)
            held = self.review()
            self.assertEqual(held["route"], "held", held)
            self.assertIn("task identities", held["reason"])

    def test_tasks_with_an_agent_definition_need_their_block_rebuilt(self):
        refs = self.tasks[0]["addon_refs"]
        (self.case / "Agents").mkdir()
        block = "<!-- ADDON_REFS:BEGIN -->\n" + yaml.safe_dump({"addon_refs": refs}, allow_unicode=True, sort_keys=False) + "<!-- ADDON_REFS:END -->\n"
        (self.case / "Agents/AGT_T1.md").write_text("# 合成の Agent 定義\n" + block)
        self.tasks[0]["command_template_ref"] = "Agents/AGT_T1.md"
        backlog = {"scope_id": "SYNTH-LAUNCH", "tasks": self.tasks, "construction": {"required": True, "tasks": ["T1"]}}
        write = lambda: (self.case / "backlog.yaml").write_text(yaml.safe_dump(backlog, allow_unicode=True, sort_keys=False))
        write()
        self.assertEqual(self.call("operation", self.selection, task_id="T1", task_version="v1", approved_task_ids=["T1"])["route"], "task_inputs")
        self.revise_weekly()
        by = {t["task_id"]: t for t in self.review()["tasks"]}
        self.assertEqual((by["T1"]["agent_block_update"], by["T3"]["agent_block_update"], by["T2"]["agent_block_update"]), (True, False, False))
        self.tasks[0].update(addon_refs=by["T1"]["proposed_addon_refs"], task_version="v2")
        write()
        held = self.call("operation", self.selection, task_id="T1", task_version="v2", approved_task_ids=["T1"])
        self.assertIn("AGT/Task addon refs differ", held["reason"])     # the Task alone is not enough
        fresh = self.call("construction", self.selection, task_id="T1", task_version="v2")["reference_block"]
        (self.case / "Agents/AGT_T1.md").write_text("# 合成の Agent 定義\n<!-- ADDON_REFS:BEGIN -->\n" + fresh + "<!-- ADDON_REFS:END -->\n")
        self.assertEqual(self.call("operation", self.selection, task_id="T1", task_version="v2", approved_task_ids=["T1"])["route"], "task_inputs")

    def test_broken_form_ref_is_invalid_and_stays_json(self):
        import datetime
        self.tasks[0]["addon_refs"][0]["form_ref"] = "not-a-reference"
        self.tasks[2]["addon_refs"] = [{"when": datetime.date(2026, 11, 29)}]
        self.tasks[1]["addon_refs"][0]["form_ref"]["checked_on"] = datetime.date(2026, 11, 29)   # an extra key in a well-shaped ref
        self.set_tasks(self.tasks)
        result = self.review()
        by = {t["task_id"]: t for t in result["tasks"]}
        self.assertEqual((by["T1"]["state"], by["T3"]["state"]), ("invalid", "invalid"))
        json.dumps(result, ensure_ascii=False)

    def test_two_bindings_of_the_same_addon_hold(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        intent["addons"].append(copy.deepcopy(intent["addons"][0]))
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        self.assertEqual(self.review()["route"], "held")

    def test_a_stopped_layer_still_gets_the_list(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        intent["status"] = "paused"
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        self.assertEqual(self.review()["route"], "refs_review")

    def test_addon_removed_from_the_intent(self):
        intent = yaml.safe_load((self.case / "intent.yaml").read_text())
        del intent["addons"], intent["addon_init"]
        (self.case / "intent.yaml").write_text(yaml.safe_dump(intent, allow_unicode=True, sort_keys=False))
        result = self.review()
        self.assertEqual(result["summary"]["addon_missing"], 3)
        self.set_tasks([{"id": "T4", "status": "pending"}])
        self.assertEqual(self.review()["route"], "unselected")

    def test_holds(self):
        self.assertEqual(addon.refs_review(self.case, allowed_roots=[self.case], verified_selections=[], now=NOW)["route"], "held")
        self.assertEqual(self.review(trial_requested=True)["route"], "held")
        self.assertEqual(self.review(no_write_requested=True)["route"], "held")
        (self.case / "backlog.yaml").write_text(yaml.safe_dump({"scope_id": "ANOTHER", "tasks": []}))
        held = self.review()
        self.assertEqual((held["route"], held["tasks"]), ("held", []))
        (self.case / "backlog.yaml").unlink()
        self.assertEqual(self.review()["route"], "held")

    def test_cli(self):
        script = Path(addon.__file__).resolve()
        proc = subprocess.run([sys.executable, "-B", str(script), "--stage", "refs_review", "--layer", str(self.case),
                               "--read-root", str(self.case), "--selection", json.dumps(self.selection, ensure_ascii=False)],
                              capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout)["summary"]["current"], 3)


class ContractV08Tests(unittest.TestCase):
    def test_v08_adds_two_types_and_older_files_are_unchanged(self):
        refs = addon.CONTRACT.parent
        v07 = yaml.safe_load((refs / "addon-seam-contract_v0.7.yaml").read_text())
        v08 = yaml.safe_load(addon.REVIEW_CONTRACT.read_text())
        self.assertEqual((v08["schema_version"], v08["derived_from"]), ("0.8", "0.7"))
        self.assertEqual(sorted(set(v08["types"]) - set(v07["types"])), ["AddonToolRef", "TaskAddonRefReview"])
        changed = sorted(name for name in v07["types"] if v08["types"][name] != v07["types"][name])
        self.assertEqual(changed, ["AddonBinding", "TaskAddonRef"])
        self.assertEqual(v08["types"]["AddonBinding"]["accepted_schema_versions"], list(addon.BINDING_SCHEMAS))
        self.assertEqual(v08["types"]["AddonToolRef"]["limits"], {"max_items": addon.MAX_TOOLS, "max_bytes": addon.MAX_TOOL_BYTES})
        self.assertEqual(sorted(v08["types"]["TaskAddonRefReview"]["task_states"]),
                         ["addon_missing", "current", "form_missing", "invalid", "stale"])
        self.assertEqual(v08["implemented_routes"][:len(v07["implemented_routes"])], v07["implemented_routes"])
        self.assertEqual(hashlib.sha256((refs / "addon-seam-contract_v0.7.yaml").read_bytes()).hexdigest(),
                         "914a0c9919d56a47fd2daf6234925094238ef856a6f176eedbd2719af2a16c04")


if __name__ == "__main__":
    unittest.main()
