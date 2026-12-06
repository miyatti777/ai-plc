"""Intent.addon_init_record (the record of the brought-in addon's initialization).

intent.mode_init stays the record of the bundled method's initialization, so one Layer can hold both.
Synthetic fixtures only. Reuses the addon_init fixture without editing older tests.
"""
from pathlib import Path
import sys
import unittest

import yaml

SCRIPTS = Path(__file__).resolve().parents[1]   # .claude/skills/ai-plc/scripts (core/skills/ai-plc/scripts in the source tree)
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "tests")]
import plc_addon as addon
from test_plc_addon import inventory, NOW
from test_plc_addon_init import AddonInitTests

DONE = {"state": "done", "done_at": "2026-11-29T17:00:00+09:00",
        "outputs": [{"path": "Documents/addon_box/table.yaml", "sha256": "a" * 64}]}


class AddonInitRecordTests(AddonInitTests):
    def record(self, **fields):
        base = {k: self.intent["addon_init"][k] for k in ("addon_id", "addon_version", "form_id")}
        self.intent["addon_init_record"] = {**base, **fields}
        self.save()

    def stage(self, stage, **kwargs):
        return addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW,
                                 stage=stage, form_selected=True, **kwargs)

    def register(self):
        refs = self.inception("weekly-judgment")
        self.backlog["tasks"] = [{"id": "T1", "task_version": "v1", "status": "pending", "dependencies": [],
                                  "addon_refs": refs["addon_refs"]}]
        self.backlog.pop("execution_contract")
        self.backlog.pop("execution_budget")
        self.save()

    def test_absent_record_keeps_previous_behavior(self):
        result = self.inception("weekly-judgment")
        self.assertEqual(result["route"], "task_refs", result)
        self.assertIsNone(result["addon_init_record_state"])

    def test_pending_holds_later_stages_but_the_init_form_is_readable(self):
        self.register()
        self.record(state="pending")
        before = inventory(self.case)
        init = self.stage("collection_init", form_id="project-init")
        self.assertEqual((init["route"], init["addon_init_record_state"]), ("init_inputs", "pending"), init)
        held = [self.inception("weekly-judgment"), self.inception("project-init"),
                self.stage("construction", task_id="T1", task_version="v1"),
                self.stage("operation", task_id="T1", task_version="v1", approved_task_ids=["T1"]),
                addon.recurring_templates(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW)]
        for result in held:
            self.assertEqual(result["route"], "held", result)
            self.assertIn("addon initialization is not done", result["reason"])
        self.assertEqual(before, inventory(self.case))

    def test_done_lets_every_stage_through(self):
        self.register()
        self.record(**DONE)
        self.assertEqual(self.inception("weekly-judgment")["addon_init_record_state"], "done")
        self.assertEqual(self.stage("construction", task_id="T1", task_version="v1")["route"], "task_refs")
        run = self.stage("operation", task_id="T1", task_version="v1", approved_task_ids=["T1"])
        self.assertEqual(run["route"], "task_inputs", run)
        self.assertEqual(addon.recurring_templates(self.case, allowed_roots=[self.case], verified_selections=[self.selection],
                                                   now=NOW)["route"], "recurring_proposals")

    def test_the_method_record_and_the_addon_record_are_independent(self):
        # the bundled method's own record (mode_init) is not read by the helper; both records can sit in one intent
        self.intent["mode_init"] = {"state": "done", "done_at": "2026-11-29T16:00:00+09:00",
                                    "outputs": [{"path": "Sheets/wbs.yaml", "sha256": "b" * 64}]}
        self.record(**DONE)
        self.assertEqual(self.inception("weekly-judgment")["route"], "task_refs")
        self.intent["mode_init"] = {"state": "pending"}
        self.save()
        self.assertEqual(self.inception("weekly-judgment")["route"], "task_refs")   # the Stage SKILL holds on mode_init, not the helper

    def test_consultation_stays_readable_while_pending(self):
        self.record(state="pending")
        result = addon.consult(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW)
        self.assertEqual(result["route"], "operational_guidance", result)

    def test_invalid_records_hold(self):
        base = {k: self.intent["addon_init"][k] for k in ("addon_id", "addon_version", "form_id")}
        cases = {
            "not a mapping": "done",
            "unknown field": {**base, **DONE, "note": "x"},
            "missing state": dict(base),
            "unknown state": {**base, "state": "skipped"},
            "another addon": {**base, **DONE, "addon_id": "another-addon"},
            "another version": {**base, **DONE, "addon_version": "9.9"},
            "another form": {**base, **DONE, "form_id": "weekly-judgment"},
            "done without done_at": {**base, "state": "done", "outputs": []},
            "outputs not a list": {**base, "state": "done", "done_at": "2026-11-29T17:00:00+09:00", "outputs": "x"},
            "output with extra key": {**base, **DONE, "outputs": [{"path": "a.yaml", "sha256": "a" * 64, "kind": "x"}]},
            "done_at is not a time": {**base, "state": "done", "done_at": True, "outputs": []},
            "sha256 is not a digest": {**base, **DONE, "outputs": [{"path": "a.yaml", "sha256": "abc"}]},
            "output outside the Layer": {**base, **DONE, "outputs": [{"path": "../a.yaml", "sha256": "a" * 64}]},
            "absolute output": {**base, **DONE, "outputs": [{"path": "/tmp/a.yaml", "sha256": "a" * 64}]},
        }
        for label, value in cases.items():
            with self.subTest(label=label):
                self.intent["addon_init_record"] = value
                self.save()
                for result in (self.inception("weekly-judgment"), self.stage("collection_init", form_id="project-init")):
                    self.assertEqual(result["route"], "held", result)
                    self.assertIn("addon_init_record", result["reason"])

    def test_calls_that_select_no_form_do_not_check_the_record(self):
        # the Stage SKILLs hold on the record; an unselected call returns as before (pinned so the document stays true)
        self.backlog["tasks"] = [{"id": "T0", "task_version": "v1", "status": "pending", "dependencies": []}]
        self.backlog.pop("execution_contract")
        self.backlog.pop("execution_budget")
        self.record(state="pending")
        common = dict(allowed_roots=[self.case], verified_selections=[self.selection], now=NOW)
        self.assertEqual(addon.task_inputs(self.case, stage="inception", form_selected=False, **common)["route"], "unselected")
        self.assertEqual(addon.task_inputs(self.case, stage="operation", form_selected=False, task_id="T0", task_version="v1",
                                           approved_task_ids=["T0"], **common)["route"], "unselected")

    def test_the_init_form_stays_readable_after_done(self):
        self.record(**DONE)
        result = self.stage("collection_init", form_id="project-init")
        self.assertEqual((result["route"], result["addon_init_record_state"]), ("init_inputs", "done"), result)

    def revise(self, change_init_form=False):
        """A revision: the addon version goes up in the binding and in addon_init; optionally the init form changes too."""
        import hashlib
        binding = self.intent["addons"][0]
        binding["addon_version"] = "0.2"
        self.intent["addon_init"]["addon_version"] = "0.2"
        self.selection = {**self.selection, "addon_version": "0.2"}
        if change_init_form:
            (self.case / "init.md").write_text("記録の箱の準備（合成・改版）")
            form = [f for f in binding["forms"] if f["form_id"] == "project-init"][0]
            form["form_ref"]["sha256"] = hashlib.sha256((self.case / "init.md").read_bytes()).hexdigest()
        self.save()

    def pins(self):
        """The values Collection copies into the record: what --stage collection_init returns."""
        return self.stage("collection_init", form_id="project-init")["init_record_pins"]

    def test_collection_init_returns_the_pins_for_the_record(self):
        pins = self.pins()
        form = [f for f in self.intent["addons"][0]["forms"] if f["form_id"] == "project-init"][0]
        self.assertEqual(pins, {"form_sha256": form["form_ref"]["sha256"], "tools_sha256": addon._tools_digest({})})
        self.assertNotIn("init_record_pins", self.inception("weekly-judgment"))

    def test_done_record_carries_over_a_revision_through_every_stage(self):
        self.register()
        self.record(**DONE, **self.pins())
        self.revise()
        refs = self.inception("weekly-judgment")
        self.assertEqual((refs["route"], refs["addon_init_record_state"]), ("task_refs", "done"), refs)
        self.backlog["tasks"][0]["addon_refs"] = refs["addon_refs"]      # re-attached after the revision
        self.save()
        self.assertEqual(self.stage("construction", task_id="T1", task_version="v1")["route"], "task_refs")
        self.assertEqual(self.stage("operation", task_id="T1", task_version="v1", approved_task_ids=["T1"])["route"], "task_inputs")
        self.assertEqual(self.stage("collection_init", form_id="project-init")["addon_init_record_state"], "done")
        self.assertEqual(addon.recurring_templates(self.case, allowed_roots=[self.case], verified_selections=[self.selection],
                                                   now=NOW)["route"], "recurring_proposals")
        held = addon.addon_operation(self.case, allowed_roots=[self.case], operation="no-such-op",
                                     verified_selections=[self.selection], now=NOW)
        self.assertNotIn("addon_init_record", held["reason"])            # it stops on the unknown name, not on the record
        self.assertEqual(self.intent["addon_init_record"]["addon_version"], "0.1")   # the record itself is not rewritten

    def test_revision_holds_when_the_init_form_changed(self):
        self.record(**DONE, **self.pins())
        self.revise(change_init_form=True)
        for result in (self.inception("weekly-judgment"), self.stage("collection_init", form_id="project-init"),
                       addon.recurring_templates(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW)):
            self.assertEqual(result["route"], "held", result)
            self.assertIn("does not match intent.addon_init", result["reason"])
        self.record(state="pending")            # a new pending record for the new version lets the init form be read again
        self.assertEqual(self.stage("collection_init", form_id="project-init")["route"], "init_inputs")

    def test_revision_holds_when_a_pinned_tool_changed(self):
        self.record(**DONE, **self.pins())
        self.revise()
        self.assertEqual(self.inception("weekly-judgment")["route"], "task_refs")
        binding = self.intent["addons"][0]
        binding["schema_version"] = "0.2"
        binding["tools"] = [{"tool_id": "box-tool", "tool_ref": {"kind": "file", "scope": "case", "version": "0.1",
                                                                 "relative_name": "tool.py", "sha256": "c" * 64}}]
        self.save()
        self.assertEqual(self.inception("weekly-judgment")["route"], "held")    # the record was made without this tool

    def test_a_record_made_without_tools_holds_when_the_binding_pins_tools_in_the_same_version(self):
        self.record(**DONE, form_sha256=self.pins()["form_sha256"])     # no tools_sha256 = made without tools
        self.assertEqual(self.inception("weekly-judgment")["route"], "task_refs")
        binding = self.intent["addons"][0]
        binding["schema_version"] = "0.2"
        binding["tools"] = [{"tool_id": "box-tool", "tool_ref": {"kind": "file", "scope": "case", "version": "0.1",
                                                                 "relative_name": "tool.py", "sha256": "c" * 64}}]
        self.save()
        self.assertEqual(self.inception("weekly-judgment")["route"], "held")

    def test_old_record_without_the_form_hash_does_not_carry_over(self):
        self.record(**DONE)
        self.assertEqual(self.inception("weekly-judgment")["route"], "task_refs")   # same version: as before v0.11
        self.revise()
        self.assertEqual(self.inception("weekly-judgment")["route"], "held")

    def test_pending_record_of_an_old_version_does_not_carry_over(self):
        self.record(state="pending", **self.pins())
        self.revise()
        self.assertEqual(self.stage("collection_init", form_id="project-init")["route"], "held")

    def test_a_wrong_form_hash_holds_even_within_one_version(self):
        good = self.pins()
        self.record(**DONE, form_sha256="d" * 64)
        self.assertEqual(self.inception("weekly-judgment")["route"], "held")
        self.record(**DONE, form_sha256="abc")
        self.assertEqual(self.inception("weekly-judgment")["route"], "held")
        self.record(**DONE, tools_sha256=good["tools_sha256"])          # the tools pin without the form pin
        self.assertEqual(self.inception("weekly-judgment")["route"], "held")
        self.record(**DONE, **{**good, "tools_sha256": "xyz"})
        self.assertEqual(self.inception("weekly-judgment")["route"], "held")

    def test_carry_over_needs_exactly_one_well_formed_binding(self):
        import copy
        self.record(**DONE, **self.pins())
        self.revise()
        base = copy.deepcopy(self.intent)
        def held_with(change):
            self.intent = copy.deepcopy(base)
            change(self.intent)
            self.save()
            return self.inception("weekly-judgment")["route"]
        twin = copy.deepcopy(base["addons"][0])
        self.assertEqual(held_with(lambda i: i["addons"].append(twin)), "held")                      # two bindings of the addon
        self.assertEqual(held_with(lambda i: i["addons"][0].update(forms="broken")), "held")         # forms is not a list
        self.assertEqual(held_with(lambda i: [f.pop("form_ref") for f in i["addons"][0]["forms"]]), "held")
        self.assertEqual(held_with(lambda i: i["addons"][0].update(addon_id="renamed-addon")), "held")   # no binding of the record's addon
        self.assertEqual(held_with(lambda i: None), "task_refs")

    def test_contract_v011_names_the_same_fields_as_the_code(self):
        import hashlib
        refs = addon.CONTRACT.parent
        v010 = yaml.safe_load((refs / "addon-seam-contract_v0.10.yaml").read_text())
        v011 = yaml.safe_load((refs / "addon-seam-contract_v0.11.yaml").read_text())
        self.assertEqual((v011["schema_version"], v011["derived_from"]), ("0.11", "0.10"))
        self.assertEqual(sorted(set(v011["types"]) - set(v010["types"])), ["AddonInitDeclaration", "AddonInitRecord"])
        self.assertEqual([k for k in v010["types"] if v011["types"][k] != v010["types"][k]], [])
        decl, rec = v011["types"]["AddonInitDeclaration"], v011["types"]["AddonInitRecord"]
        self.assertEqual(set(decl["required_fields"]) | set(decl["optional_fields"]), addon.ADDON_INIT_FIELDS)
        self.assertEqual(set(rec["required_fields"]) | set(rec["optional_fields"]), addon.ADDON_INIT_RECORD_FIELDS)
        self.assertEqual(hashlib.sha256((refs / "addon-seam-contract_v0.10.yaml").read_bytes()).hexdigest(), "8a80d2ccb0bb6159accecae078095381ec316a3b752ae92df96cad38ca0f607e")

    def test_record_without_the_declaration_holds(self):
        self.record(**DONE)
        del self.intent["addon_init"]
        self.save()
        result = self.inception("weekly-judgment")
        self.assertEqual(result["route"], "held", result)
        self.assertIn("does not match intent.addon_init", result["reason"])

    def test_done_at_may_be_an_unquoted_yaml_timestamp(self):
        self.record(**DONE)
        text = (self.case / "intent.yaml").read_text().replace("'2026-11-29T17:00:00+09:00'", "2026-11-29T17:00:00+09:00")
        (self.case / "intent.yaml").write_text(text)
        self.assertNotIn("'2026-11-29T17", text)
        self.assertEqual(self.inception("weekly-judgment")["route"], "task_refs")
        self.assertIsNotNone(yaml.safe_load(text)["addon_init_record"]["done_at"])


if __name__ == "__main__":
    unittest.main()
