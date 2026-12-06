"""plc_auto: which recurring operation tasks are due (named in the stop/finish note; auto runs do not run them). Fictional temp Layers."""
import datetime
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

SPEC = importlib.util.spec_from_file_location("plc_auto_recurring", Path(__file__).parents[1] / "scripts/plc_auto.py")
plc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(plc)


class DueRecurringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.layer = self.root / "layer"
        self.layer.mkdir()
        (self.layer / "intent.yaml").write_text("workflow_depth: simple\n")
        self.patch = patch.multiple(plc, ROOT=self.root, STATE=self.root / "state.json")
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def due(self, tasks, today):
        (self.layer / "backlog.yaml").write_text(yaml.safe_dump({"tasks": tasks}, allow_unicode=True))
        return plc.due_recurring("layer", datetime.date.fromisoformat(today))

    def test_weekly_gap_start_and_unknown_kind(self):
        weekly = {"id": "R1", "status": "in_progress", "recurrence": "weekly", "runs": [{"date": "2030-03-07"}]}
        self.assertEqual(self.due([weekly], "2030-03-14"), ["R1"])          # 7 days after the last run
        self.assertEqual(self.due([weekly], "2030-03-13"), [])              # 6 days
        self.assertEqual(self.due([{"id": "M", "recurrence": "per_meeting"}], "2030-03-14"), [])   # called after a meeting, not by date
        self.assertEqual(self.due([{"id": "X", "recurrence": "quarterly"}], "2030-03-14"), [])     # unknown kind: not named

    def test_monthly_is_due_once_per_calendar_month(self):
        monthly = {"id": "M1", "status": "in_progress", "recurrence": "monthly", "runs": [{"date": "2030-03-29"}]}
        self.assertEqual(self.due([monthly], "2030-03-31"), [])              # same month
        self.assertEqual(self.due([monthly], "2030-04-01"), ["M1"])          # the month changed
        self.assertEqual(self.due([dict(monthly, runs=[{"date": "2030-12-20"}])], "2031-01-02"), ["M1"])   # year change
        self.assertEqual(self.due([dict(monthly, runs=[])], "2030-03-22"), ["M1"])                          # never ran
        self.assertEqual(self.due([dict(monthly, runs=[{"date": "2030-04-05"}])], "2030-03-22"), ["M1"])    # a future run is not counted
        self.assertEqual(self.due([dict(monthly, runs=[{"date": "2030-03-03"}, {"date": "2030-04-05"}])], "2030-03-22"), [])   # this month's run counts
        self.assertEqual(self.due([dict(monthly, scheduled_for="2030-04-10", runs=[])], "2030-04-01"), [])   # starts later
        self.assertEqual(self.due([dict(monthly, retired_at="2030-03-30")], "2030-04-01"), [])


if __name__ == "__main__":
    unittest.main()
