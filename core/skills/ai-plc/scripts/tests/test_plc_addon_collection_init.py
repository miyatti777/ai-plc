"""--stage collection_init reads only the declared initialization form at the end of Collection.

Synthetic fixtures only. Reuses the addon_init fixture without editing older tests.
"""
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]   # .claude/skills/ai-plc/scripts (core/skills/ai-plc/scripts in the source tree)
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "tests")]
import plc_addon as addon
from test_plc_addon import inventory, NOW
from test_plc_addon_init import AddonInitTests


class CollectionInitTests(AddonInitTests):
    def collection(self, form_id):
        return addon.task_inputs(self.case, allowed_roots=[self.case], verified_selections=[self.selection], now=NOW,
                                 stage="collection_init", form_selected=True, form_id=form_id)

    def test_declared_init_form_is_returned_without_task_or_writes(self):
        (self.case / "backlog.yaml").unlink()  # Collection runs before any backlog exists
        before = inventory(self.case)
        result = self.collection("project-init")
        self.assertEqual(result["route"], "init_inputs", result)
        self.assertTrue(result["is_init_form"])
        self.assertFalse(result["dispatch"])
        self.assertFalse(result["writes"])
        roles = [r["role"] for r in result["input_data"]]
        self.assertIn("form_ref", roles)
        self.assertIn("記録の箱の準備", [r for r in result["input_data"] if r["role"] == "form_ref"][0]["text"])
        self.assertEqual(before, inventory(self.case))

    def test_other_form_is_held(self):
        result = self.collection("weekly-judgment")
        self.assertEqual(result["route"], "held", result)

    def test_absent_declaration_is_held(self):
        del self.intent["addon_init"]
        self.save()
        self.assertEqual(self.collection("project-init")["route"], "held")

    def test_older_stages_unchanged(self):
        self.assertEqual(self.inception("project-init")["route"], "task_refs")


if __name__ == "__main__":
    unittest.main()
