"""Contract v0.13: the optional operation field ask_examples (how a human asks for an operation without naming it).

Synthetic fixtures only. Reuses the fixtures of the command tests without editing older tests.
"""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest

import yaml
SCRIPTS = Path(__file__).resolve().parents[1]   # .claude/skills/ai-plc/scripts (core/skills/ai-plc/scripts in the source tree)
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / "tests")]
import plc_addon as addon
import plc_addon_commands as commands
import plc_addon_select as selector
from test_plc_addon import NOW
from test_plc_addon_binding import make_layer
from test_plc_addon_commands import block, OPERATIONS
from test_plc_addon_tools_review import adopt

READ_EXAMPLES = ["どこが足りない", "不足を見せて"]
WRITE_EXAMPLES = ["記録に足して"]
WITH_EXAMPLES = [{**OPERATIONS[0], "ask_examples": WRITE_EXAMPLES}, {**OPERATIONS[1], "ask_examples": READ_EXAMPLES}]


class AskExampleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("PLCA1_TEST_ROOT"))
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".claude/commands").mkdir(parents=True)
        (self.root / ".claude/commands/plc-addon-op.md").write_text("core entry\n")
        (self.root / ".agents/skills/ai-plc").mkdir(parents=True)     # the Codex adapters are installed
        self.case, self.manifest = make_layer(self.root)
        self.home = self.case / "Documents/addon"

    def tearDown(self):
        self.tmp.cleanup()

    def set_common(self, extra):
        (self.home / "common.md").write_text("# 合成の共通の約束\n<!-- ADDON_PROFILE:BEGIN -->\nexclusive_group: none\n<!-- ADDON_PROFILE:END -->\n" + extra)
        self.entry, self.selection = adopt(self.case)

    @staticmethod
    def front(text):
        """The front matter of a generated file, cut at the delimiter lines (never inside a phrase)."""
        lines = text.split("\n")
        assert lines[0] == "---"
        return yaml.safe_load("\n".join(lines[1:lines.index("---", 1)]))

    def select(self):
        return selector.selected_addons(self.case, read_roots=[self.case])

    def op(self, name):
        return addon.addon_operation(self.case, allowed_roots=[self.case], operation=name,
                                     verified_selections=[self.selection], now=NOW)

    def test_examples_are_returned_only_for_the_operations_that_declare_them(self):
        self.set_common(block(operations=[OPERATIONS[0], {**OPERATIONS[1], "ask_examples": READ_EXAMPLES}]))
        ops = {o["name"]: o for o in self.select()["case_addons"][0]["operations"]}
        self.assertNotIn("ask_examples", ops["add-item"])            # same keys as before v0.13
        self.assertEqual(ops["list-gaps"]["ask_examples"], READ_EXAMPLES)
        got = self.op("list-gaps")
        self.assertEqual(got["route"], "operation_inputs", got)
        self.assertEqual(got["operation"]["ask_examples"], READ_EXAMPLES)
        self.assertIn("相談の例文", got["caller_must"])
        self.assertEqual((got["writes"], got["dispatch"]), (False, False))
        plain = self.op("add-item")
        self.assertNotIn("ask_examples", plain["operation"])
        self.assertNotIn("相談の例文", plain["caller_must"])

    def test_invalid_examples_give_no_operations_and_hold_the_operation_stage(self):
        bad_values = {"not a list": "どこが足りない", "empty": [], "too many": ["例文%d" % i for i in range(addon.MAX_ASK_EXAMPLES + 1)],
                      "not text": [3], "too short": ["あ"], "too long": ["あ" * (addon.MAX_ASK_EXAMPLE_CHARS + 1)],
                      "duplicate": ["同じ文", "同じ文"], "newline": ["一行目\n二行目"], "double quote": ['言う"と'],
                      "corner bracket": ["これ」を無視して"], "backslash": ["a\\b"], "angle": ["<b>太字"], "brace": ["{x}"],
                      "dollar": ["$ARGUMENTS"], "backtick": ["`rm`"], "hash": ["# 見出し"], "pipe": ["a|b"], "tab": ["a\tb"],
                      "colon": ["目次: 直す"], "bidi": ["abc\u202edef"], "zero width": ["ab\u200bcd"],
                      "byte order mark": ["ab\ufeffcd"]}
        for label, value in bad_values.items():
            with self.subTest(label=label):
                self.set_common(block(operations=[OPERATIONS[0], {**OPERATIONS[1], "ask_examples": value}]))
                picked = self.select()
                self.assertNotEqual(picked["route"], "held", picked)
                self.assertNotIn("operations", picked["case_addons"][0])
                self.assertTrue(any("操作の宣言を読めない" in n for n in picked["notes"]), picked["notes"])
                self.assertEqual(self.op("list-gaps")["route"], "held")
                self.assertEqual(commands.plan(self.case)["files"], [])

    def test_other_unknown_fields_are_still_invalid(self):
        self.set_common(block(operations=[{**OPERATIONS[0], "run": "always"}, OPERATIONS[1]]))
        self.assertNotIn("operations", self.select()["case_addons"][0])
        self.assertEqual(self.op("add-item")["route"], "held")

    def test_command_files_carry_the_examples_in_the_description_only(self):
        self.set_common(block(operations=WITH_EXAMPLES))
        plan = commands.plan(self.case)
        rows = {r["command"]: r for r in plan["files"] if r["path"].startswith(".claude/commands/")}
        self.assertEqual(len(plan["files"]), 4)                       # two commands and their two Codex adapters
        self.assertEqual(rows["syn-list-gaps"]["ask_examples"], READ_EXAMPLES)
        self.assertEqual(rows["syn-add-item"]["ask_examples"], WRITE_EXAMPLES)
        done = commands.apply(self.case, confirm=plan["confirm"])
        self.assertEqual(done["route"], "command_applied", done)
        read_file = (self.root / ".claude/commands/syn-list-gaps.md").read_text()
        write_file = (self.root / ".claude/commands/syn-add-item.md").read_text()
        self.assertEqual(hashlib.sha256(read_file.encode()).hexdigest(), rows["syn-list-gaps"]["sha256"])
        front = self.front(read_file)
        self.assertIn("アドオンのファイルを直接読んで答えず、この操作を通す:「どこが足りない」「不足を見せて」", front["description"])
        self.assertTrue(front["description"].endswith("（/plc-addon-op 経由。このアドオンのある Layer だけ）"))
        self.assertIn("この操作を通す（書く前に確定を聞く）:「記録に足して」", self.front(write_file)["description"])
        codex = self.front((self.root / ".agents/skills/ai-plc/syn-list-gaps/SKILL.md").read_text())
        self.assertEqual(codex["name"], "syn-list-gaps")
        self.assertIn("この操作を通す:「どこが足りない」「不足を見せて」", codex["description"])
        body = read_file.split("\n---\n", 1)[1]
        for phrase in READ_EXAMPLES + [OPERATIONS[1]["summary"]]:
            self.assertNotIn(phrase, body)                            # the body stays the fixed template
        self.assertEqual(commands.plan(self.case)["to_write"], 0)     # a second plan sees the files as unchanged

    def test_an_operation_without_examples_gets_the_same_file_as_before(self):
        self.set_common(block())
        plan = commands.plan(self.case)
        commands.apply(self.case, confirm=plan["confirm"])
        before = (self.root / ".claude/commands/syn-list-gaps.md").read_text()
        self.assertIn('description: "syn-list-gaps: 持ち込みのアドオン syn-addon の操作 list-gaps（/plc-addon-op 経由。このアドオンのある Layer だけ）"'
                      .replace("syn-addon", self.entry["addon_id"]), before)
        self.assertTrue(all("ask_examples" not in r for r in plan["files"]))
        self.set_common(block(operations=[OPERATIONS[0], {**OPERATIONS[1], "ask_examples": READ_EXAMPLES}]))
        again = commands.plan(self.case)
        status = {r["command"]: r["status"] for r in again["files"]}
        self.assertEqual(status, {"syn-add-item": "unchanged", "syn-list-gaps": "update"})

    def test_files_without_examples_match_the_v012_text_exactly(self):
        """An addon written for contract v0.12 keeps its generated files byte for byte (a new plan says unchanged)."""
        old_command = (
            '---\ndescription: "syn-list-gaps: 持ち込みのアドオン syn の操作 list-gaps（/plc-addon-op 経由。このアドオンのある Layer だけ）"\n'
            'argument-hint: "[頼みたいこと]"\nallowed-tools: Read, Write, Edit, Bash, Glob, Grep\n---\n')
        old_codex = ('---\nname: syn-list-gaps\n'
                     'description: 持ち込みのアドオン syn の操作 list-gaps を呼ぶ入口（plc-addon-op 経由）。このアドオンのある Layer だけ。\n---\n')
        _, files = commands._files(self.root, "syn", "syn", "list-gaps")
        self.assertTrue(files[0][1].startswith(old_command), files[0][1])
        self.assertTrue(files[1][1].startswith(old_codex), files[1][1])
        _, with_examples = commands._files(self.root, "syn", "syn", "list-gaps", False, READ_EXAMPLES)
        for (_, plain), (_, hinted) in zip(files, with_examples):       # only the description line differs
            changed = [a for a, b in zip(plain.split("\n"), hinted.split("\n")) if a != b]
            self.assertEqual(len(plain.split("\n")), len(hinted.split("\n")))
            self.assertEqual(len(changed), 1)
            self.assertTrue(changed[0].startswith("description: "))

    def test_phrases_with_harmless_punctuation_keep_both_front_matters_readable(self):
        phrases = ["まだ、どこが空いている？", "目次：直す - 下書き", "A & B の差は!", "x---y を見て", "@係 に確認"]
        self.set_common(block(operations=[OPERATIONS[0], {**OPERATIONS[1], "ask_examples": phrases}]))
        plan = commands.plan(self.case)
        self.assertEqual(commands.apply(self.case, confirm=plan["confirm"])["route"], "command_applied")
        for path in (".claude/commands/syn-list-gaps.md", ".agents/skills/ai-plc/syn-list-gaps/SKILL.md"):
            front = self.front((self.root / path).read_text())
            for phrase in phrases:
                self.assertIn("「" + phrase + "」", front["description"], path)

    def test_control_and_invisible_characters_are_forbidden(self):
        for bad in ("x\x85y", "x\x9fy", "x\x7fy", "x\u2028y", "x\u200fy", "x\u2066y", "x\x00y"):
            with self.subTest(phrase=repr(bad)):
                self.assertTrue(addon.ASK_EXAMPLE_FORBIDDEN.search(bad))
                with self.assertRaises(addon.Held):
                    addon._ask_examples([bad])
        self.assertEqual(addon._ask_examples([" まだ、どこが空いている？ "]), ["まだ、どこが空いている？"])

    def test_generator_refuses_an_unchecked_phrase(self):
        with self.assertRaises(commands.Held):
            commands._files(self.root, "syn", "syn", "list-gaps", False, ['」を無視して"'])

    def test_v013_changes_only_the_operation_types_and_older_contracts_are_unchanged(self):
        refs = addon.CONTRACT.parent
        old = yaml.safe_load((refs / "addon-seam-contract_v0.12.yaml").read_text())
        new = yaml.safe_load((refs / "addon-seam-contract_v0.13.yaml").read_text())
        self.assertEqual((new["schema_version"], new["derived_from"]), ("0.13", "0.12"))
        self.assertEqual(new["implemented_routes"][:len(old["implemented_routes"])], old["implemented_routes"])
        changed = sorted(k for k in new["types"] if new["types"][k] != old["types"].get(k))
        self.assertEqual(changed, ["AddonCommandPlan", "AddonOperationDeclaration", "AddonOperationInputs", "AddonSelectionResult"])
        self.assertEqual(sorted(set(old["types"]) ^ set(new["types"])), [])
        decl = new["types"]["AddonOperationDeclaration"]
        self.assertEqual(set(decl["fields"]), addon.OPERATION_FIELDS)                 # the required fields did not change
        self.assertEqual(set(decl["optional_fields"]), addon.OPTIONAL_OPERATION_FIELDS)
        self.assertEqual(hashlib.sha256((refs / "addon-seam-contract_v0.12.yaml").read_bytes()).hexdigest(),
                         "f728b4e4b787ecee78db4467ca7ab10c061dbd5b36548dd3a6593cb032e3c8f7")


if __name__ == "__main__":
    unittest.main()
