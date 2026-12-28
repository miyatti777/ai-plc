import contextlib, datetime, io, json, os, sys, tempfile, unittest
from pathlib import Path
import yaml
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import local_side, restricted
import progress_form as form

SECRET = "目印ハナコ"
TODAY = datetime.date.today().isoformat()
INTENT = """scope_id: L-TEST-9
scope_name: test
display_name: 架空の限定の案件
status: active
goal:
  description: 架空の目的
  success_criteria:
  - 'SC1: 文書がそろう'
classification:
  content_handling: local-only
"""
BACKLOG = """# この行は消えてはいけない
tasks:
  - id: T001
    name: "表を作る"
    status: pending
    dependencies: []
    output: 限定の置き場
    acceptance_criteria:
      - "表がある"
  - id: T002
    name: "要約を作る"
    status: pending
    dependencies: [T001]
    output: 限定の置き場
    acceptance_criteria:
      - "要約がある"
"""


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.layer, self.shared, self.work = self.root / "layer", self.root / "shared", self.root / "llm" / "LocalLLM"
        for d in (self.layer, self.shared / "to_llm", self.shared / "progress", self.work / "cases"):
            d.mkdir(parents=True)
        (self.layer / "intent.yaml").write_text(INTENT, encoding="utf-8")
        (self.layer / "backlog.yaml").write_text(BACKLOG, encoding="utf-8")
        self.case = self.work / "cases" / "L-TEST-9"
        self.out = self.shared / "progress" / "L-TEST-9.json"

    def run_it(self, f, *a):
        b = io.StringIO()
        with contextlib.redirect_stdout(b), contextlib.redirect_stderr(b):
            rc = f(list(a))
        return rc, b.getvalue()

    def claude(self, cmd, *a):
        return self.run_it(restricted.main, cmd, "--layer", str(self.layer), "--shared", str(self.shared), *a)

    def llm(self, cmd, *a):
        return self.run_it(local_side.main, cmd, "--work", str(self.work), "--shared", str(self.shared), *a)

    def ok(self, r):
        self.assertEqual(r[0], 0, r[1])
        return r[1]

    def stops(self, r, word=""):
        self.assertEqual(r[0], 1, r[1])
        self.assertIn(word, r[1])
        return r[1]

    def tasks(self):
        return {t["id"]: t for t in yaml.safe_load((self.layer / "backlog.yaml").read_text(encoding="utf-8"))["tasks"]}

    def do(self, tid="T001", status="completed", result="ok", **kw):
        """手元のLLMの代わりに、中身つきの成果物と結果を書く"""
        c = yaml.safe_load((self.case / "case.yaml").read_text(encoding="utf-8"))
        t = next(x for x in c["tasks"] if x["id"] == tid)
        (self.case / "output" / f"{tid}.md").write_text(f"{SECRET} の表", encoding="utf-8")
        t.update(status=status, note=f"{SECRET} のこと", check=[{"n": n + 1, "result": result, "evidence": f"{SECRET} の行がある"} for n in range(len(t["done_when"]))])
        c["log"].append(f"{TODAY} {SECRET}")
        c.update(kw)
        (self.case / "case.yaml").write_text(yaml.safe_dump(c, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def start(self):
        self.ok(self.claude("give", "--write"))
        self.ok(self.llm("sync"))


class Flow(Base):
    def test_round_trip_returns_only_progress(self):
        self.start()
        (self.case / "input" / f"{SECRET}.md").write_text(SECRET, encoding="utf-8")
        self.do()
        self.ok(self.llm("progress"))
        shown = self.ok(self.claude("take", "--write"))
        t = self.tasks()
        self.assertEqual((t["T001"]["status"], t["T001"]["executed_by"]), ("in_progress", "local-llm"))
        self.assertIn("本人の確認待ち", t["T001"]["local_llm"])
        self.ok(self.claude("take", "--reviewed", "T001", "--write"))
        self.assertEqual(self.tasks()["T001"]["status"], "completed")
        self.assertEqual(self.tasks()["T001"]["completed_at"], TODAY)
        self.assertEqual(self.tasks()["T002"]["status"], "pending")
        self.assertNotIn(SECRET, shown)
        for base in (self.layer, self.shared):
            for p in base.rglob("*"):
                self.assertNotIn(SECRET, p.name)
                if p.is_file():
                    self.assertNotIn(SECRET, p.read_text(encoding="utf-8"))
        self.assertTrue((self.layer / "backlog.yaml").read_text(encoding="utf-8").startswith("# この行は消えてはいけない"))

    def test_nothing_written_without_write(self):
        before = (self.layer / "backlog.yaml").read_text(encoding="utf-8")
        self.assertIn("表示だけ", self.ok(self.claude("give")))
        self.assertFalse(list((self.shared / "to_llm").iterdir()))
        self.start()
        self.do()
        self.ok(self.llm("progress"))
        now = (self.layer / "backlog.yaml").read_text(encoding="utf-8")
        self.ok(self.claude("take"))
        self.assertEqual((self.layer / "backlog.yaml").read_text(encoding="utf-8"), now)
        self.assertNotEqual(before, now)

    def test_give_before_setup(self):
        (self.shared / "to_llm").rmdir()
        before = (self.layer / "backlog.yaml").read_bytes()
        self.assertIn("表示だけ", self.ok(self.claude("give")))
        self.stops(self.claude("give", "--write"), "setup.md")
        self.assertEqual((self.layer / "backlog.yaml").read_bytes(), before)

    def test_unmarked_case_is_refused(self):
        for text in (INTENT.replace("local-only", "other"), INTENT.split("classification")[0]):
            (self.layer / "intent.yaml").write_text(text, encoding="utf-8")
            self.stops(self.claude("give", "--write"), "印")

    def test_reviewed_needs_completed(self):
        self.start()
        self.do(status="blocked", result="ng")
        self.ok(self.llm("progress"))
        self.stops(self.claude("take", "--reviewed", "T001", "--write"), "T001")

    def test_blocked_shows_no_reason(self):
        self.start()
        self.do(status="blocked", result="ng")
        self.ok(self.llm("progress"))
        self.assertNotIn(SECRET, self.ok(self.claude("take", "--write")))
        self.assertEqual(self.tasks()["T001"]["status"], "blocked")
        self.assertIn("条件 0/2", self.tasks()["T001"]["local_llm"])

    def test_whole_check(self):
        for result, word in (("ok", "合格"), ("ng", "不合格")):
            with self.subTest(result):
                self.start()
                self.do("T001"), self.do("T002", case_check=[{"n": 1, "result": result, "evidence": SECRET + " がある"}])
                self.ok(self.llm("progress"))
                self.assertIn(f"全体の確認: {word}\n", self.ok(self.claude("take")))

    def test_human_decision_is_kept(self):
        self.start()
        self.do()
        self.ok(self.llm("progress"))
        p = self.layer / "backlog.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("status: in_progress", "status: cancelled", 1), encoding="utf-8")
        self.ok(self.claude("take", "--write"))
        self.assertEqual(self.tasks()["T001"]["status"], "cancelled")

    def test_changed_layer_stops_then_give_keeps_results(self):
        self.start()
        self.do()
        self.ok(self.llm("progress"))
        p = self.layer / "backlog.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace('"要約がある"', '"短い要約がある"'), encoding="utf-8")
        self.stops(self.claude("take"), "もう一度 give")
        self.ok(self.claude("give", "--write"))
        self.stops(self.claude("take"), "より前のもの")  # 古い枠への進捗は取り込まない
        self.stops(self.llm("progress"), "枠と違う")
        self.ok(self.llm("sync"))
        c = yaml.safe_load((self.case / "case.yaml").read_text(encoding="utf-8"))
        self.assertEqual([t["status"] for t in c["tasks"]], ["completed", "pending"])
        self.assertIn(SECRET, (self.case / "output" / "T001.md").read_text(encoding="utf-8"))
        self.ok(self.llm("progress"))
        self.ok(self.claude("take", "--write"))

    def test_changed_condition_needs_new_check(self):
        self.start()
        self.do()
        p = self.layer / "backlog.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace('"表がある"', '"表が2つある"'), encoding="utf-8")
        self.ok(self.claude("give", "--write"))
        self.ok(self.llm("sync"))
        t = yaml.safe_load((self.case / "case.yaml").read_text(encoding="utf-8"))["tasks"][0]
        self.assertEqual((t["status"], t["check"]), ("in_progress", []))

    def test_progress_is_readable_by_the_other_user(self):
        self.start()
        self.do()
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.ok(self.llm("progress"))
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o644)

    def test_changed_note_reaches_llm(self):
        self.start()
        self.do("T001", status="blocked", result="ng")
        p = self.layer / "backlog.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace('    name: "表を作る"', '    name: "表を作る"\n    description: "列は3つ"')
                     .replace('    name: "要約を作る"', '    name: "要約を作る"\n    description: "短く"'), encoding="utf-8")
        self.ok(self.claude("give", "--write"))
        self.ok(self.llm("sync"))
        t = yaml.safe_load((self.case / "case.yaml").read_text(encoding="utf-8"))["tasks"]
        self.assertEqual(t[0]["status"], "blocked")
        self.assertIn("列は3つ", t[0]["note"])
        self.assertIn(SECRET, t[0]["note"])
        self.assertEqual(t[1]["note"], "説明が変わった: 短く")

    def test_broken_case_does_not_stop_others(self):
        self.start()
        other = json.loads((self.shared / "to_llm" / "L-TEST-9.json").read_text(encoding="utf-8"))
        (self.case / "case.yaml").write_text("a: [", encoding="utf-8")
        self.ok(self.llm("sync"))  # 枠が同じなら、壊れていても開ける
        (self.shared / "to_llm" / "L-TEST-Z.json").write_text(json.dumps({**other, "case_id": "L-TEST-Z"}), encoding="utf-8")
        (self.shared / "to_llm" / "L-TEST-9.json").write_text(json.dumps({**other, "goal": "別の目的"}), encoding="utf-8")
        self.stops(self.llm("sync"), "L-TEST-9: 止めた")
        self.assertTrue((self.work / "cases" / "L-TEST-Z" / "case.yaml").is_file())
        self.stops(self.llm("progress"), "L-TEST-Z: 進捗を出した")
        shown = self.ok(self.llm("progress", "--only", "L-TEST-Z"))
        self.assertNotIn("L-TEST-9", shown)

    def test_missing_case_is_made_again(self):
        self.start()
        (self.case / "case.yaml").unlink()
        self.ok(self.llm("sync"))
        self.assertTrue((self.case / "case.yaml").is_file())

    def test_removed_task(self):
        self.start()
        self.do()
        self.ok(self.llm("progress"))
        p = self.layer / "backlog.yaml"
        s = p.read_text(encoding="utf-8")
        p.write_text(s[:s.index("  - id: T002")], encoding="utf-8")
        self.stops(self.claude("take"), "もう一度 give")
        self.assertIn("T002", self.ok(self.claude("give", "--write")))
        self.ok(self.llm("sync"))
        self.ok(self.llm("progress"))
        self.ok(self.claude("take", "--reviewed", "T001", "--write"))
        self.assertEqual(self.tasks()["T001"]["status"], "completed")

    def test_old_progress_is_noticed(self):
        self.start()
        self.do()
        self.ok(self.llm("progress"))
        self.assertNotIn("注意", self.ok(self.claude("take")))
        for p, k in ((self.shared / "to_llm" / "L-TEST-9.json", "given"), (self.out, "date")):
            d = json.loads(p.read_text(encoding="utf-8"))
            p.write_text(json.dumps({**d, k: "2026-01-05"}), encoding="utf-8")
        self.assertIn("今日の分ではない", self.ok(self.claude("take")))

    def test_give_checks_tasks(self):
        self.stops(self.claude("give", "--task", "T009", "--write"), "T009")
        self.stops(self.claude("give", "--task", "T002", "--write"), "T001")
        p = self.layer / "backlog.yaml"
        p.write_text(BACKLOG.replace("status: pending", "status: completed", 1), encoding="utf-8")
        self.stops(self.claude("give", "--task", "T001", "--write"), "もう終わっている")
        p.write_text(BACKLOG.replace("T001", f"T1/{SECRET}"), encoding="utf-8")
        self.stops(self.claude("give", "--write"), "IDが使えない")
        p.write_text(BACKLOG, encoding="utf-8")
        p = self.layer / "backlog.yaml"
        p.write_text(BACKLOG.replace('    acceptance_criteria:\n      - "表がある"\n', ""), encoding="utf-8")
        self.stops(self.claude("give", "--write"), "完了条件が無い")
        p.write_text(BACKLOG.replace("status: pending", "status: completed"), encoding="utf-8")
        self.stops(self.claude("give", "--write"), "渡せるタスクが無い")
        (self.layer / "intent.yaml").write_text(INTENT.replace("架空の目的", '""'), encoding="utf-8")
        p.write_text(BACKLOG, encoding="utf-8")
        self.stops(self.claude("give", "--write"), "目的")


class Leak(Base):
    def setUp(self):
        super().setUp()
        self.start()
        self.do()
        self.ok(self.llm("progress"))
        self.good = json.loads(self.out.read_text(encoding="utf-8"))

    def refuse(self, text):
        self.out.write_text(text, encoding="utf-8")
        before = (self.layer / "backlog.yaml").read_bytes()
        shown = self.stops(self.claude("take", "--write"))
        self.assertNotIn(SECRET, shown)  # 断る文にも中身を出さない
        self.assertEqual((self.layer / "backlog.yaml").read_bytes(), before)

    def test_free_text_anywhere_is_refused(self):
        paths = [("case_id",), ("frame",), ("date",), ("whole",), ("tasks",), ("tasks", "T001"), ("tasks", "T001", "status"), ("tasks", "T001", "ok"), ("tasks", "T002", "status"), ("tasks", "T002", "ok")]
        for path in paths:
            for value in (SECRET, [SECRET], {SECRET: SECRET}, None, True, 10 ** 12, -1, 1.5):
                with self.subTest(path=path, value=value):
                    d = json.loads(json.dumps(self.good))
                    at = d
                    for k in path[:-1]:
                        at = at[k]
                    at[path[-1]] = value
                    self.refuse(json.dumps(d, ensure_ascii=False))
        for path in ((), ("tasks",), ("tasks", "T001")):  # 項目を足す・項目の名前に書く
            with self.subTest(add=path):
                d = json.loads(json.dumps(self.good))
                at = d
                for k in path:
                    at = at[k]
                at[SECRET] = {"status": "pending", "ok": 0} if path == ("tasks",) else 1
                self.refuse(json.dumps(d, ensure_ascii=False))
        for path in (("whole",), ("tasks", "T002"), ("tasks", "T001", "ok")):
            with self.subTest(remove=path):
                d = json.loads(json.dumps(self.good))
                at = d
                for k in path[:-1]:
                    at = at[k]
                del at[path[-1]]
                self.refuse(json.dumps(d))

    def test_free_text_in_finished_case_is_refused(self):
        self.do("T002")
        self.ok(self.llm("progress"))
        good = json.loads(self.out.read_text(encoding="utf-8"))
        self.ok(self.claude("take"))
        for value in (SECRET, [SECRET], None, 1):
            self.refuse(json.dumps({**good, "whole": value}, ensure_ascii=False))

    def test_odd_files_are_refused(self):
        good = json.dumps(self.good)
        self.refuse(SECRET)
        self.refuse(good + SECRET)
        self.refuse(json.dumps([self.good]))
        self.refuse(good[:-1] + f', "whole": "{SECRET}", "whole": "none"}}')
        self.refuse(good + " " * 200_001)
        self.refuse("[" * 100_000)
        self.refuse(json.dumps({**self.good, "date": "2020-01-01"}))
        self.refuse(json.dumps({**self.good, "date": "2999-01-01"}))
        self.refuse(json.dumps({**self.good, "date": TODAY.replace("-", "")}))
        self.refuse(json.dumps({**self.good, "whole": "ok"}))
        self.refuse(json.dumps({**self.good, "tasks": {**self.good["tasks"], "T001": {"status": "completed", "ok": 1}}}))
        self.out.unlink()
        self.stops(self.claude("take"), "まだ無い")
        real = self.root / "secret.json"
        real.write_text(good, encoding="utf-8")
        self.out.symlink_to(real)
        self.stops(self.claude("take"), "読めない")
        self.out.unlink()
        os.mkfifo(self.out)
        self.stops(self.claude("take"), "読めない")

    def test_llm_side_writes_nothing_when_case_is_wrong(self):
        good = (self.case / "case.yaml").read_text(encoding="utf-8")
        c = yaml.safe_load(good)
        change = [lambda d: d.update(name=SECRET), lambda d: d["tasks"][0].update(name=SECRET), lambda d: d["tasks"][0].update(status=SECRET),
                  lambda d: d["tasks"][0].update(id=SECRET), lambda d: d["tasks"].append({**d["tasks"][0], "id": SECRET}), lambda d: d["tasks"].pop(),
                  lambda d: d.update({SECRET: 1}), lambda d: d["tasks"][0]["check"][0].update(result=SECRET), lambda d: d["tasks"][0].update(check=[]),
                  lambda d: d.update(tasks=SECRET), lambda d: d["tasks"][0].update(output=SECRET)]
        for n, f in enumerate(change):
            with self.subTest(n):
                self.out.unlink()
                d = json.loads(json.dumps(c))
                f(d)
                (self.case / "case.yaml").write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
                self.stops(self.llm("progress"))
                self.assertFalse(self.out.exists())
                (self.case / "case.yaml").write_text(good, encoding="utf-8")
                self.ok(self.llm("progress"))
        self.out.unlink()
        (self.case / "output" / "T001.md").write_text(" \n", encoding="utf-8")
        self.stops(self.llm("progress"), "成果物")
        self.assertFalse(self.out.exists())
        (self.case / "case.yaml").write_text("a: [", encoding="utf-8")
        self.stops(self.llm("progress"), "読めない")

    def test_progress_before_sync(self):
        other = json.loads((self.shared / "to_llm" / "L-TEST-9.json").read_text(encoding="utf-8"))
        (self.shared / "to_llm" / "L-NEW.json").write_text(json.dumps({**other, "case_id": "L-NEW"}), encoding="utf-8")
        self.stops(self.llm("progress"), "まだ枠を取り込んでいない")

    def test_frame_name_must_match(self):
        p = self.shared / "to_llm" / "L-TEST-9.json"
        os.rename(p, p.with_name("L-OTHER.json"))
        self.stops(self.llm("sync"), "ファイル名と違う")


if __name__ == "__main__":
    unittest.main()
