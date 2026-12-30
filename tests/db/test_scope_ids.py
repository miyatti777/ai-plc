"""scope_ids.py（ID の形・番号・短い名前）の単体テスト。DB もファイルも使わない。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "db"))
import scope_ids  # noqa: E402


class ScopeIdsTest(unittest.TestCase):
    def test_shapes(self):
        for sid in ("Q-0115", "Q-0115-2", "Q-0115-mokuj", "Q-0115-2-mokuj", "L-0115-2-mokuj-SG1", "L-0115-SG2-SG1"):
            self.assertEqual(sid, scope_ids.format_id(**scope_ids.parse(sid)))
        self.assertEqual({"prefix": "Q", "mmdd": "0115", "n": 2, "tag": "mokuj", "subs": ()}, scope_ids.parse("Q-0115-2-mokuj"))
        self.assertEqual("Q-0115", scope_ids.format_id("Q", "0115", 1))
        for sid in ("Q-0115-toolong", "L-0115-AB", "L001-SG1", "", None):  # 読めない形は触らない
            self.assertIsNone(scope_ids.parse(sid))

    def test_sort_key_orders_numbers_numerically(self):
        ids = ["Q-0115-10", "Q-0115-2-ab", "L-0115-AB", "Q-0115", "Q-0114-3"]
        self.assertEqual(["Q-0114-3", "Q-0115", "Q-0115-2-ab", "Q-0115-10", "L-0115-AB"], sorted(ids, key=scope_ids.sort_key))

    def test_numbers_count_every_form_and_never_fill_gaps(self):
        ids = ["Q-0115", "Q-0115-2-ab", "Q-0115-5", "Q-01159", "L-0115-8", "Q-0115-7x", "Q-0116-AB"]
        self.assertEqual({1, 2, 5}, scope_ids.used_numbers(ids, "Q", "0115"))
        self.assertEqual(("Q-0115-6", 6), scope_ids.allocate(ids, "Q", "0115"))
        self.assertEqual(("Q-0116-2", 2), scope_ids.allocate(ids, "Q", "0116"))
        self.assertEqual(("Q-0117-ab", 1), scope_ids.allocate(ids, "Q", "0117", "ab"))

    def test_tags(self):
        for bad in ("A", "ab-c", "1ab", "toolong", "sg1", "test", "main", "a", "Ab", "ab\n", None):
            with self.assertRaises(scope_ids.TagError, msg=bad):
                scope_ids.validate_tag(bad)
        self.assertEqual("mokuj", scope_ids.dedupe_tag("mokuj", set()))
        self.assertEqual("moku4", scope_ids.dedupe_tag("mokuj", {"mokuj", "moku2", "moku3"}))
        with self.assertRaises(scope_ids.TagExhausted):
            scope_ids.dedupe_tag("mokuj", {"mokuj"} | {"moku%d" % d for d in range(2, 10)})
        self.assertEqual({"ab", "cd"}, scope_ids.used_tags(["L-0115-ab", "Q-0115-2-cd", "Q-0116-ef", "L-0115-AB"], "0115"))

    def test_short_names(self):
        for short in ("Q-0115-2-ab", "ab", "0115-ab"):
            self.assertTrue(scope_ids.matches_short("Q-0115-2-ab", short))
        self.assertFalse(scope_ids.matches_short("Q-0115-2-ab", "2-ab"))
        self.assertFalse(scope_ids.matches_short("L-0115-ab-SG1", "ab"))


if __name__ == "__main__":
    unittest.main()
