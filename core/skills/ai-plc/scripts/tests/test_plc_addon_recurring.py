"""Recurring operation Task templates declared in the selected addon guide (contract v0.3).

Synthetic fixtures only. Reuses make_case without editing older tests.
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
from test_plc_addon import make_case, inventory, NOW


BLOCK = """
<!-- RECURRING_TEMPLATES:BEGIN -->
recurring_templates:
- name: 週次の締めと見直し（合成）
  recurrence: weekly
  description: 一週間の到達点を締め、次週の見直しを書く（合成）
  acceptance_criteria:
  - 今週の到達点と未達が1行ずつある
  - 次週に見直す点が1つ以上ある
<!-- RECURRING_TEMPLATES:END -->
"""


class RecurringTemplateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT"))
        self.case, self.intent, self.backlog, self.selection = make_case(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self):
        for name, value in [("intent.yaml", self.intent), ("backlog.yaml", self.backlog)]:
            (self.case / name).write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False))

    def set_guide(self, extra):
        guide = self.case / "guide.md"
        guide.write_text("# 合成案内\n週次判断の型を案内する。\n" + extra)
        self.intent["addons"][0]["guide_ref"]["sha256"] = hashlib.sha256(guide.read_bytes()).hexdigest()
        self.save()

    def call(self, **kwargs):
        kwargs.setdefault("verified_selections", [self.selection])
        return addon.recurring_templates(self.case, allowed_roots=[self.case], now=NOW, **kwargs)

    def test_declared_guide_gives_one_weekly_proposal_without_writes(self):
        self.set_guide(BLOCK)
        before = inventory(self.case)
        result = self.call()
        self.assertEqual(before, inventory(self.case))
        self.assertEqual(result["route"], "recurring_proposals", result)
        self.assertEqual(len(result["proposals"]), 1)
        task = result["proposals"][0]["task"]
        self.assertEqual(task, {"id": "R?", "name": "週次の締めと見直し（合成）",
                                "description": "一週間の到達点を締め、次週の見直しを書く（合成）",
                                "type": "operation", "recurrence": "weekly", "runs": [], "status": "pending",
                                "dependencies": [], "acceptance_criteria": ["今週の到達点と未達が1行ずつある",
                                                                           "次週に見直す点が1つ以上ある"]})
        self.assertEqual(result["proposals"][0]["source"]["addon_id"], "synthetic-addon")
        self.assertFalse(result["writes"])
        self.assertFalse(result["dispatch"])
        self.assertIn("承認の後に backlog に書く", result["registration"])

    def test_no_declaration_gives_zero(self):
        before = inventory(self.case)
        result = self.call()
        self.assertEqual(before, inventory(self.case))
        self.assertEqual(result["route"], "recurring_proposals", result)
        self.assertEqual(result["proposals"], [])
        self.assertIn("no recurring_templates", result["reason"])

    def test_empty_list_gives_zero(self):
        self.set_guide("<!-- RECURRING_TEMPLATES:BEGIN -->\nrecurring_templates: []\n<!-- RECURRING_TEMPLATES:END -->\n")
        result = self.call()
        self.assertEqual(result["route"], "recurring_proposals", result)
        self.assertEqual(result["proposals"], [])

    def test_unselected_layer_gives_zero(self):
        del self.intent["addons"]
        self.save()
        before = inventory(self.case)
        result = self.call()
        self.assertEqual(before, inventory(self.case))
        self.assertEqual(result["route"], "unselected")
        self.assertEqual(result["proposals"], [])

    def test_invalid_declarations_hold_with_reason_and_no_writes(self):
        template = yaml.safe_load(BLOCK.split("BEGIN -->")[1].split("<!--")[0])["recurring_templates"][0]
        def block(items):
            body = yaml.safe_dump({"recurring_templates": items}, allow_unicode=True, sort_keys=False)
            return "<!-- RECURRING_TEMPLATES:BEGIN -->\n" + body + "<!-- RECURRING_TEMPLATES:END -->\n"
        cases = {
            "unknown recurrence": (block([{**template, "recurrence": "quarterly"}]), "unknown recurring template recurrence"),
            "empty name": (block([{**template, "name": "  "}]), "name must be a nonempty string"),
            "missing name": (block([{k: v for k, v in template.items() if k != "name"}]), "name must be a nonempty string"),
            "empty ac": (block([{**template, "acceptance_criteria": []}]), "acceptance_criteria"),
            "blank ac": (block([{**template, "acceptance_criteria": [""]}]), "acceptance criterion"),
            "unknown field": (block([{**template, "owner": "誰か"}]), "unknown recurring template field"),
            "duplicate name": (block([template, copy.deepcopy(template)]), "duplicate recurring template name"),
            "too many": (block([{**template, "name": "n%d" % i, "acceptance_criteria": ["ac"]} for i in range(addon.MAX_TEMPLATES + 1)]), "bounded list"),
            "not a list": ("<!-- RECURRING_TEMPLATES:BEGIN -->\nrecurring_templates: weekly\n<!-- RECURRING_TEMPLATES:END -->\n", "bounded list"),
            "extra root key": ("<!-- RECURRING_TEMPLATES:BEGIN -->\nrecurring_templates: []\nother: 1\n<!-- RECURRING_TEMPLATES:END -->\n", "only recurring_templates"),
            "missing end": ("<!-- RECURRING_TEMPLATES:BEGIN -->\nrecurring_templates: []\n", "markers"),
            "two blocks": (BLOCK + BLOCK, "markers"),
            "empty block": ("<!-- RECURRING_TEMPLATES:BEGIN -->\n<!-- RECURRING_TEMPLATES:END -->\n", "only recurring_templates"),
        }
        for label, (extra, expected) in cases.items():
            with self.subTest(label=label):
                self.set_guide(extra)
                before = inventory(self.case)
                result = self.call()
                self.assertEqual(before, inventory(self.case))
                self.assertEqual(result["route"], "held", result)
                self.assertEqual(result["proposals"], [])
                self.assertIn(expected, result["reason"])

    def test_guide_hash_and_selection_are_checked(self):
        self.set_guide(BLOCK)
        (self.case / "guide.md").write_text("# 書き換えた案内\n" + BLOCK)
        self.assertIn("hash mismatch", self.call()["reason"])
        self.set_guide(BLOCK)
        self.assertEqual(self.call(verified_selections=[])["route"], "held")
        self.assertEqual(self.call(requested_addon="other-addon")["route"], "held")
        self.assertEqual(self.call(trial_requested=True)["route"], "held")

    def test_existing_same_task_in_backlog_is_not_proposed_again(self):
        self.set_guide(BLOCK)
        self.backlog["tasks"].append({"id": "R1", "name": "週次の締めと見直し（合成）", "recurrence": "weekly",
                                      "status": "in_progress", "runs": []})
        self.save()
        result = self.call()
        self.assertEqual(result["proposals"], [])
        self.assertEqual(result["already_in_backlog"], [{"name": "週次の締めと見直し（合成）", "recurrence": "weekly"}])

    def test_missing_backlog_is_allowed_for_new_inception(self):
        self.set_guide(BLOCK)
        (self.case / "backlog.yaml").unlink()
        result = self.call()
        self.assertEqual(len(result["proposals"]), 1, result)

    def test_existing_routes_unchanged_by_guide_block(self):
        self.set_guide(BLOCK)
        consult = addon.consult(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW)
        self.assertEqual(consult["route"], "operational_guidance", consult)
        refs = addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW,
                                 stage="inception", form_selected=True, form_id="weekly-judgment")
        self.assertEqual(refs["route"], "task_refs", refs)

    def test_old_contracts_unchanged_and_v03_extends_v02(self):
        v02 = yaml.safe_load(addon.TASK_CONTRACT.read_text())
        v03 = yaml.safe_load(addon.RECURRING_CONTRACT.read_text())
        self.assertEqual(addon.CONTRACT.name, "addon-seam-contract_v0.1.yaml")
        self.assertEqual(addon.TASK_CONTRACT.name, "addon-seam-contract_v0.2.yaml")
        self.assertEqual(v02["schema_version"], "0.2")
        self.assertEqual(v03["schema_version"], "0.3")
        for name, value in v02["types"].items():
            self.assertEqual(v03["types"][name], value, name)
        self.assertEqual(v03["implemented_routes"][:2], v02["implemented_routes"])

    def test_cli_returns_json_and_writes_nothing(self):
        self.set_guide(BLOCK)
        before = inventory(self.case)
        script = Path(addon.__file__).resolve()
        proc = subprocess.run([sys.executable, "-B", str(script), "--stage", "inception_recurring",
                               "--layer", str(self.case), "--read-root", str(self.case),
                               "--selection", json.dumps(self.selection, ensure_ascii=False)],
                              capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["proposals"][0]["task"]["recurrence"], "weekly")
        self.assertEqual(before, inventory(self.case))


    # Contract v0.7 adds recurrence monthly and the optional template field form_id
    def monthly_block(self, **extra):
        item = {"name": "月次の回（合成）", "recurrence": "monthly", "acceptance_criteria": ["今月の到達点が1行ある"], **extra}
        body = yaml.safe_dump({"recurring_templates": [item]}, allow_unicode=True, sort_keys=False)
        return "<!-- RECURRING_TEMPLATES:BEGIN -->\n" + body + "<!-- RECURRING_TEMPLATES:END -->\n"

    def test_monthly_template_gives_a_proposal_without_addon_refs(self):
        self.set_guide(self.monthly_block())
        before = inventory(self.case)
        result = self.call()
        self.assertEqual(result["route"], "recurring_proposals", result)
        task = result["proposals"][0]["task"]
        self.assertEqual(task["recurrence"], "monthly")
        self.assertNotIn("addon_refs", task)
        self.assertNotIn("form_id", result["proposals"][0])
        self.assertNotIn("caller_fills_with_addon_refs", result)   # the same top-level keys as before v0.7
        self.assertEqual(before, inventory(self.case))

    def test_form_id_also_works_with_the_older_recurrence_values(self):
        for kind in ("daily", "weekly", "per_meeting"):
            with self.subTest(kind=kind):
                item = {"name": "型つきの回（合成）", "recurrence": kind, "form_id": "weekly-judgment", "acceptance_criteria": ["確認が1つある"]}
                body = yaml.safe_dump({"recurring_templates": [item]}, allow_unicode=True, sort_keys=False)
                self.set_guide("<!-- RECURRING_TEMPLATES:BEGIN -->\n" + body + "<!-- RECURRING_TEMPLATES:END -->\n")
                task = self.call()["proposals"][0]["task"]
                self.assertEqual((task["recurrence"], task["addon_refs"][0]["form_id"]), (kind, "weekly-judgment"))

    def test_template_form_id_gives_the_same_addon_refs_as_inception(self):
        self.set_guide(self.monthly_block(form_id="weekly-judgment"))
        result = self.call()
        self.assertEqual(result["route"], "recurring_proposals", result)
        proposal = result["proposals"][0]
        refs = addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW,
                                 stage="inception", form_selected=True, form_id="weekly-judgment")
        self.assertEqual(proposal["task"]["addon_refs"], refs["addon_refs"])
        self.assertEqual(proposal["form_id"], "weekly-judgment")
        self.assertEqual(result["caller_fills_with_addon_refs"], ["task_version"])
        self.assertFalse(result["writes"])

    def test_registered_proposal_with_addon_refs_is_readable_at_operation(self):
        self.set_guide(self.monthly_block(form_id="weekly-judgment"))
        task = dict(self.call()["proposals"][0]["task"], id="R1", task_version="v1", status="in_progress")
        self.backlog["tasks"].append(task)
        self.backlog.pop("execution_contract")
        self.backlog.pop("execution_budget")
        self.save()
        result = addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW,
                                   stage="operation", form_selected=True, task_id="R1", task_version="v1",
                                   approved_task_ids=["R1"])
        self.assertEqual(result["route"], "task_inputs", result)
        self.assertEqual(result["authorization_mode"], "normal_single_task")
        self.assertEqual([r["role"] for r in result["input_data"]], ["guide_ref", "common_contract_ref", "form_ref"])
        again = self.call()   # the registered Task is not proposed twice
        self.assertEqual(again["proposals"], [])
        self.assertEqual(again["already_in_backlog"], [{"name": "月次の回（合成）", "recurrence": "monthly"}])

    def test_template_form_id_must_be_a_form_of_the_binding(self):
        for form_id, reason in (("no-such-form", "not declared in the current addon binding"), ("  ", "form_id must be a nonempty string"),
                                (["weekly-judgment"], "form_id must be a nonempty string")):
            with self.subTest(form_id=form_id):
                self.set_guide(self.monthly_block(form_id=form_id))
                before = inventory(self.case)
                result = self.call()
                self.assertEqual(result["route"], "held", result)
                self.assertEqual(result["proposals"], [])
                self.assertIn(reason, json.dumps(result, ensure_ascii=False))
                self.assertEqual(before, inventory(self.case))

    def test_v07_changes_only_the_recurring_types_and_older_files_are_unchanged(self):
        refs = addon.CONTRACT.parent
        pinned = {"0.1": "05f57f9284393c0caf3a51584749765e4e18a8e2563251ee2f36414bb8d1469e",
                  "0.2": "73ae76a6511e03aba6f98a95ef736718fd8a8db9e5921e64c5d48be694f98020",
                  "0.3": "b62fdce0f5d618f83f05a9deec0133f994c65b08aaf9d414ad69bccabd392811",
                  "0.4": "3fbea65be693b496aedff74debb3edc934c29960a2bf5d1e9d87e36fb7f8c1a7",
                  "0.5": "dbce14d418a4415644b53d58bdac792a336f2546b070b20a75dd44ae7f5ee548",
                  "0.6": "fe9491197a6f3d0d635b686a416fe0344079774a3d398e76977b5de3d5c9389f"}
        for version, digest in pinned.items():
            raw = (refs / ("addon-seam-contract_v%s.yaml" % version)).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest, version)
        v06 = yaml.safe_load((refs / "addon-seam-contract_v0.6.yaml").read_text())
        v07 = yaml.safe_load(addon.RECURRING_CONTRACT_CURRENT.read_text())
        self.assertEqual((v07["schema_version"], v07["derived_from"]), ("0.7", "0.6"))
        changed = sorted(name for name in v07["types"] if v07["types"][name] != v06["types"].get(name))
        self.assertEqual(changed, ["RecurringTaskProposal", "RecurringTaskTemplate"])
        self.assertEqual(sorted(v07["types"]), sorted(v06["types"]))
        self.assertEqual(v07["types"]["RecurringTaskTemplate"]["fields"]["recurrence"]["values"], list(addon.RECURRENCE_VALUES))
        self.assertEqual(set(v07["types"]["RecurringTaskTemplate"]["fields"]), addon.TEMPLATE_FIELDS)
        self.assertEqual({k: v07[k] for k in ("implemented_routes", "unavailable_routes")},
                         {k: v06[k] for k in ("implemented_routes", "unavailable_routes")})


if __name__ == "__main__":
    unittest.main()
