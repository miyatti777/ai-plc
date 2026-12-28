import copy, subprocess, sys, tempfile, unittest
from pathlib import Path
import yaml
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import check_case

BASE = {
    "case_id": "X-1", "name": "架空", "goal": "g", "done_when": ["d"], "log": [],
    "case_check": [{"n": 1, "result": "ok", "evidence": "a.md がある"}],
    "tasks": [{"id": "T001", "name": "n", "depends_on": [], "status": "completed", "output": "output/a.md",
               "done_when": ["a", check_case.LAST], "note": "",
               "check": [{"n": 1, "result": "ok", "evidence": "1,000円＋予備500円＝1,500円"}, {"n": 2, "result": "ok", "evidence": "5文とも資料にある"}]}]}


def second(**k):
    return {**copy.deepcopy(BASE["tasks"][0]), "id": "T002", **k}


class CheckCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def make(self, change=None, raw=None, body="本文", name="X-1"):
        f = self.root / name
        (f / "output").mkdir(parents=True, exist_ok=True)
        if body is not None:
            (f / "output/a.md").write_text(body, encoding="utf-8")
        d = copy.deepcopy(BASE)
        d["case_id"] = name
        if change:
            change(d, d["tasks"][0])
        (f / "case.yaml").write_text(raw or yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
        return f

    def has(self, word, **k):
        r, done = check_case.check(self.make(**k))
        self.assertTrue(any(word in x for x in r), (word, r))
        self.assertFalse(done)

    def test_good(self):
        self.assertEqual(check_case.check(self.make()), ([], True))

    def test_not_started_is_good_but_not_done(self):
        f = self.make(lambda d, t: (t.update(status="pending", check=[]), d.update(case_check=[])), body=None)
        self.assertEqual(check_case.check(f), ([], False))

    def test_tasks_done_but_case_not_checked(self):
        self.assertEqual(check_case.check(self.make(lambda d, t: d.update(case_check=[]))), ([], False))

    def test_sums(self):
        for s, want in (("18,500円＋12,300円＋9,800円＋27,000円＋予備12,500円＝80,000円", "80,100"), ("12台−7台＝7台", "5"),
                        ("30,800＋9,800＝40,600、40,600＋27,000＝66,700", "67,600"),
                        ("まえ\n- 予備: 80,000円−67,600円＝14,400円", "12,400"), ("- 18,500＋12,300＝30,900", "30,800"),
                        ("* 予備: 80,000円−67,600円＝14,400円", "12,400"), ("1. 予備: 80,000−67,600＝14,400", "12,400"),
                        ("**80,000−67,600＝14,400**", "12,400"), ("18,500＋12,300＝30,900.", "30,800"),
                        ("| 予備 | 80,000−67,600＝14,400 |", "12,400")):
            r = check_case.sums(s)
            self.assertEqual(len(r), 1, s)
            self.assertIn(f"正しくは {want}）", r[0])
        for s in ("12−7=5台", "−5＋10＝5", "1,000円＋500円＝1.5千円", "1.5＋1.5＝3", "1.5＋3＝4.5", "- 12−7＝5", "2026-12-25＝1", "2＋3×2＝8", "300＋450＝750、750＋120＝870"):
            self.assertEqual(check_case.sums(s), [], s)

    def test_sum_in_evidence_and_output(self):
        self.has("根拠の計算", change=lambda d, t: t["check"][0].update(evidence="1＋1＝3"))
        self.has("成果物の計算", body="1＋1＝3")

    def test_task_problems(self):
        for word, ch in {
            "全部の条件が ok": dict(check=[{"n": 1, "result": "ng", "evidence": "x"}, {"n": 2, "result": "ok", "evidence": "x"}]),
            "条件の数だけ無い": dict(check=[{"n": 1, "result": "ok", "evidence": "x"}]),
            "数だけ無い": dict(check=[{"n": 1, "result": "ok", "evidence": "x"}, {"n": 1, "result": "ok", "evidence": "x"}]),
            "結果の値が違う": dict(check=[{"n": 1, "result": "OK!", "evidence": "x"}, {"n": 2, "result": "ok", "evidence": "x"}]),
            "根拠が無い": dict(check=[{"n": 1, "result": "ok", "evidence": "確認した。"}, {"n": 2, "result": "ok", "evidence": "x"}]),
            "確認の結果の形": dict(check="ok"),
            "status の値": dict(status="done"),
            "依存先 T009 が無い": dict(depends_on=["T009"]),
            "depends_on の形": dict(depends_on="T001"),
            "done_when か": dict(done_when=[]) | dict(done_when="a"),
            "最後の条件": dict(done_when=["a", "b"]),
            "自分自身": dict(depends_on=["T001"]),
            "足りない条件が記録": dict(status="blocked"),
            "決まった形と違う": dict(extra=1),
            "成果物が無い": dict(output="output/none.md"),
        }.items():
            with self.subTest(word):
                self.has(word, change=lambda d, t, ch=ch: t.update(copy.deepcopy(ch)))

    def test_completed_without_conditions(self):
        self.has("全部の条件が ok", change=lambda d, t: t.update(done_when=[], check=[]))

    def test_output_outside_even_if_it_exists(self):
        (self.root / "real.md").write_text("外", encoding="utf-8")
        self.has("外になっている", change=lambda d, t: t.update(output="../real.md"))

    def test_empty_output(self):
        self.has("成果物が空", body=" \n")

    def test_old_check_left(self):
        for st in ("in_progress", "pending"):
            self.has("前の確認の結果", change=lambda d, t: t.update(status=st))

    def test_blocked(self):
        self.has("足りない条件が記録", change=lambda d, t: t.update(status="blocked", check=[]))
        ng = [{"n": 1, "result": "ng", "evidence": "x"}, {"n": 2, "result": "ok", "evidence": "x"}]
        self.assertEqual(check_case.check(self.make(lambda d, t: (t.update(status="blocked", check=ng), d.update(case_check=[])))), ([], False))

    def test_dependency_not_done(self):
        for st in ("in_progress", "completed"):
            def c(d, t):
                t["depends_on"] = ["T002"]
                t.update(status=st, check=[] if st == "in_progress" else t["check"])
                d["tasks"].append(second(status="pending", check=[]))
                d["case_check"] = []
            self.has("終わっていない", change=c)

    def test_case_problems(self):
        self.has("重なっている", change=lambda d, t: d["tasks"].append(second(id="T001")))
        self.has("フォルダ名と違う", change=lambda d, t: d.update(case_id="X-2"))
        self.has("目的か完了条件", change=lambda d, t: d.update(goal=""))
        self.has("目的か完了条件", change=lambda d, t: d.update(done_when=[], case_check=[]))
        self.has("項目が決まった形", change=lambda d, t: d.update(extra=1))
        self.has("log の形", change=lambda d, t: d.update(log="x"))
        self.has("tasks の形", change=lambda d, t: d.update(tasks=["x"]))
        self.has("終わっていないタスク", change=lambda d, t: d["tasks"].append(second(status="pending", check=[])))

    def test_unreadable(self):
        self.has("読めない", raw='case_id: "X-1\n  - : [')
        self.has("2回書かれている", raw='case_id: "X-1"\ncase_id: "X-1"\n')

    def test_wrong_types_do_not_crash(self):
        bad = [[1], {"a": 1}, 3, None, "x\0y", True]
        for key in check_case.TASK:
            for v in bad:
                with self.subTest(key=key, v=v):
                    r = check_case.check(self.make(lambda d, t: t.update({key: v})))[0]
                    if key not in ("name", "note") and not (key == "id" and isinstance(v, str)):
                        self.assertTrue(r)
        for key in ("result", "evidence"):
            for v in bad[:4]:
                self.assertTrue(check_case.check(self.make(lambda d, t: t["check"][0].update({key: v})))[0])

    def test_command_line(self):
        def run(*f):
            return subprocess.run([sys.executable, check_case.__file__, *map(str, f)], capture_output=True, text=True)
        good, bad = self.make(), self.make(lambda d, t: t.update(status=["completed"]), name="X-2")
        self.assertEqual(run(good).returncode, 0)
        r = run(bad, good)
        self.assertEqual(r.returncode, 1)
        self.assertIn("X-1: 問題なし", r.stdout)


if __name__ == "__main__":
    unittest.main()
