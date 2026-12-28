import contextlib, io, json, os, sqlite3, sys, tempfile, unittest
from pathlib import Path
import yaml
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import check_case, handoff

INTENT = """scope_id: L-TEST-1
scope_name: test
display_name: 架空の案件
status: active
goal:
  description: 架空の目的
  success_criteria:
  - 'SC1: 文書がそろう'
"""
BACKLOG = """# この行は消えてはいけない
tasks:
  - id: T000
    name: "前のタスク"
    status: completed
    dependencies: []
    output: Documents/T000_memo.md
    acceptance_criteria: ["あ"]
  - id: T001
    name: "表を作る"
    description: "説明: \\"引用\\" も入る"
    status: pending   # 覚え書き
    dependencies: [T000]
    output: Documents/T001_table.md
    acceptance_criteria:
      - "表がある"
    guardrails:
      - "架空だけ"

  - id: T002
    name: "議題を作る"
    status: pending
    dependencies: [T001]
    output: Documents/T002_agenda.md
    acceptance_criteria:
      - "議題がある"
summary:
  task_count: 3
"""


class Handoff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.layer, self.work = root / "layer", root / "work"
        (self.layer / "Documents").mkdir(parents=True)
        (self.layer / "Context").mkdir()
        (self.layer / "intent.yaml").write_text(INTENT, encoding="utf-8")
        (self.layer / "backlog.yaml").write_text(BACKLOG, encoding="utf-8")
        (self.layer / "Documents/T000_memo.md").write_text("前の結果\n", encoding="utf-8")
        (self.layer / "Context/memo.md").write_text("資料\n", encoding="utf-8")
        self.case = self.work / "cases/L-TEST-1"
        self.root = root / "repo"
        self.config('local_llm:\n  base_url: https://llm.example.test:8089/v1\n  model: my-model\n')

    def config(self, text):
        (self.root / ".ai-plc").mkdir(parents=True, exist_ok=True)
        (self.root / ".ai-plc/config.yaml").write_text(text, encoding="utf-8")

    def run_tool(self, cmd, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = handoff.main([cmd, "--layer", str(self.layer), "--work", str(self.work), *(["--root", str(self.root)] if cmd == "give" else []), *args])
        return rc, out.getvalue()

    def ok(self, cmd, *args):
        rc, out = self.run_tool(cmd, *args)
        self.assertEqual(rc, 0, out)
        return out

    def snapshot(self):
        return {str(p): p.read_bytes() for r in (self.layer, self.work) if r.exists() for p in r.rglob("*") if p.is_file()}

    def stops(self, word, cmd, *args):
        before = self.snapshot()
        rc, out = self.run_tool(cmd, *args)
        self.assertEqual(rc, 1, out)
        self.assertIn(word, out)
        self.assertEqual(before, self.snapshot())

    def give(self, *args):
        return self.ok("give", "--input", str(self.layer / "Context/memo.md"), "--write", *args)

    def llm(self, tid="T001", status="completed", body="| 表 |\n", change=None):
        """手元のLLMの代わりに結果を書く"""
        d = yaml.safe_load((self.case / "case.yaml").read_text(encoding="utf-8"))
        t = next(x for x in d["tasks"] if x["id"] == tid)
        t["status"], t["note"] = status, "" if status == "completed" else "足りない"
        if status in ("completed", "blocked"):
            t["check"] = [{"n": n + 1, "result": "ok", "evidence": "ある"} for n in range(len(t["done_when"]))]
            if status == "blocked":
                t["check"][0]["result"] = "ng"
        else:
            t["check"] = []
        if body is not None:
            (self.case / t["output"]).write_text(body, encoding="utf-8")
        if change:
            change(d, t)
        (self.case / "case.yaml").write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def task(self, tid="T001"):
        return next(t for t in yaml.safe_load((self.layer / "backlog.yaml").read_text(encoding="utf-8"))["tasks"] if t["id"] == tid)

    # 渡す
    def test_give_shows_first_and_writes_only_when_told(self):
        before = self.snapshot()
        self.assertIn("表示だけ", self.ok("give"))
        self.assertEqual(before, self.snapshot())
        self.give()
        self.assertEqual(check_case.check(self.case), ([], False))
        d = yaml.safe_load((self.case / "case.yaml").read_text(encoding="utf-8"))
        self.assertEqual((d["goal"], d["done_when"]), ("架空の目的", ["SC1: 文書がそろう"]))
        self.assertEqual([(t["id"], t["name"], t["depends_on"], t["status"]) for t in d["tasks"]],
                         [("T001", "表を作る", [], "pending"), ("T002", "議題を作る", ["T001"], "pending")])
        self.assertIn('"引用" も入る 守ること: 架空だけ', d["tasks"][0]["note"])
        self.assertEqual(sorted(p.name for p in (self.case / "input").iterdir()), ["T000_memo.md", "memo.md"])
        self.assertTrue((self.work / "AGENTS.md").is_file() and (self.work / "opencode.jsonc").is_file())
        self.assertTrue(os.access(self.work / handoff.OPENER, os.X_OK))
        text = (self.layer / "backlog.yaml").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# この行は消えてはいけない"))
        self.assertEqual(self.task()["status"], "in_progress")
        self.assertEqual(self.task("T000"), yaml.safe_load(BACKLOG)["tasks"][0])

    def test_give_without_settings_only_guides(self):
        (self.root / ".ai-plc/config.yaml").unlink()
        before = self.snapshot()
        self.assertIn("設定がまだ無い", self.ok("give", "--write"))
        self.assertEqual(before, self.snapshot())
        self.config("local_llm:\n  base_url: http://llm.example.test/v1\n  model: m\n")
        self.stops("https にする", "give", "--write")

    def test_work_folder_from_settings_and_record(self):
        self.config(f'local_llm:\n  base_url: http://127.0.0.1:1/v1\n  model: m\n  work_dir: {json.dumps(str(self.work))}\n')
        def run(cmd, *a):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(handoff.main([cmd, "--layer", str(self.layer), "--write", *a]), 0, out.getvalue())
            return out.getvalue()
        run("give", "--root", str(self.root))
        self.assertEqual(json.loads((self.work / "opencode.jsonc").read_text(encoding="utf-8"))["model"], "local-llm/m")
        self.llm()
        run("take")
        self.config("local_llm:\n  base_url: http://127.0.0.1:2/v1\n  model: m\n")
        self.assertIn("opencode.jsonc が、今の設定や手順書と違う", self.ok("give"))
        run("cancel")

    def test_give_refuses(self):
        outside = self.layer.parent / "secret.md"
        outside.write_text("x", encoding="utf-8")
        (self.layer / "Context/link.md").symlink_to(outside)
        self.stops("Layer の中", "give", "--input", str(outside), "--write")
        self.stops("Layer の中", "give", "--input", str(self.layer / "Context/link.md"), "--write")
        self.stops("T001 が終わっていない", "give", "--task", "T002", "--write")
        self.stops("もう終わっている", "give", "--task", "T000", "--write")
        self.stops("もう終わっている", "give", "--task", "T999", "--write")
        (self.layer / "Context/T000_memo.md").write_text("別", encoding="utf-8")
        self.stops("同じ名前の資料", "give", "--input", str(self.layer / "Context/T000_memo.md"), "--write")
        (self.layer / "Documents/T000_memo.md").unlink()
        self.stops("T000 の成果物が無い", "give", "--write")

    def test_give_refuses_bad_layer(self):
        for name, a, b, word in (("intent.yaml", "status: active", "status: cancelled", "進行中ではない"), ("intent.yaml", "L-TEST-1", "../x", "scope_id"),
                                 ("intent.yaml", "  description: 架空の目的\n", "", "目的か完了条件"), ("backlog.yaml", "Documents/T001_table.md", "../T001.md", "Documents/ の中"),
                                 ("backlog.yaml", "Documents/T001_table.md", "Documents/../../T001.md", "場所の外"), ("backlog.yaml", "id: T002", "id: T001", "重なっている"),
                                 ("backlog.yaml", "Documents/T002_agenda.md", "Documents/a/T001_table.md", "名前が重なって"), ("backlog.yaml", '      - "表がある"\n', "", "完了条件が無い")):
            with self.subTest(word):
                f = self.layer / name
                keep = f.read_text(encoding="utf-8")
                f.write_text(keep.replace(a, b), encoding="utf-8")
                self.stops(word, "give", "--write")
                f.write_text(keep, encoding="utf-8")
        self.work = self.layer / "Documents"
        self.stops("別の場所", "give", "--write")

    def test_give_refuses_strange_backlog(self):
        f = self.layer / "backlog.yaml"
        for text, word in (("tasks: 3\n", "タスクの形"), ("tasks:\n  - x\n", "タスクの形"), ("tasks:\n  - id: 1\n", "タスクの形"),
                           (BACKLOG.replace("status: pending", "status: completed"), "渡せるタスクが無い"),
                           (BACKLOG.replace('  - id: T001\n    name: "表を作る"\n', '  - name: "表を作る"\n    id: T001\n'), "T001 の場所が分からない")):
            f.write_text(text, encoding="utf-8")
            self.stops(word, "give", "--write")

    def test_give_twice(self):
        self.give()
        self.stops("まだ戻っていない", "give", "--write")
        self.llm()
        self.ok("take", "--write")
        self.give()
        self.assertTrue((self.work / "cases/_taken/L-TEST-1-1/case.yaml").is_file())

    # 戻す
    def test_round_trip(self):
        self.give()
        self.llm()
        before = self.snapshot()
        self.assertIn("| 表 |", self.ok("take"))
        self.assertEqual(before, self.snapshot())
        self.stops("先に --reviewed なしで", "take", "--reviewed", "T001", "--write")
        self.assertIn("確認待ち: T001", self.ok("take", "--write"))
        self.assertEqual((self.layer / "Documents/T001_table.md").read_text(encoding="utf-8"), "| 表 |\n")
        self.assertEqual((self.task()["status"], self.task("T002")["status"]), ("in_progress", "pending"))
        self.assertIn("見比べるまで完了にしない", self.task()["local_llm"])
        self.ok("take", "--reviewed", "T001", "--write")
        t = self.task()
        self.assertEqual((t["status"], "見比べた" in t["local_llm"], "completed_at" in t), ("completed", True, True))
        self.llm("T002", body="議題\n")
        self.ok("take", "--write")
        self.ok("take", "--reviewed", "T002", "--write")
        self.assertEqual((self.task(), self.task("T002")["status"]), (t, "completed"))
        self.assertTrue((self.layer / "backlog.yaml").read_text(encoding="utf-8").startswith("# この行は消えてはいけない"))

    def test_reviewed_task_changed_later_goes_back_to_waiting(self):
        self.give()
        self.llm()
        self.ok("take", "--write")
        self.ok("take", "--reviewed", "T001", "--write")
        self.llm(body="変えた\n")
        self.ok("take", "--write")
        self.assertEqual((self.task()["status"], "completed_at" in self.task()), ("in_progress", False))

    def test_blocked_and_in_progress(self):
        self.give()
        self.llm(status="blocked")
        self.ok("take", "--write")
        self.assertEqual(self.task()["status"], "blocked")
        self.assertIn("1/2 が合格。足りないこと: 足りない", self.task()["local_llm"])
        self.stops("完了にしていない", "take", "--reviewed", "T001", "--write")
        self.llm(status="in_progress")
        self.ok("take", "--write")
        self.assertEqual(self.task()["status"], "in_progress")

    def test_take_refuses_changed_case(self):
        self.give()
        self.llm()
        keep = (self.case / "case.yaml").read_text(encoding="utf-8")
        extra = {"id": "T009", "name": "n", "depends_on": [], "status": "pending", "output": "output/x.md", "done_when": ["a"], "check": [], "note": ""}
        for word, ch in (("渡していないタスクがある: T009", lambda d, t: d["tasks"].append(extra)), ("書き換わっている", lambda d, t: d["tasks"].pop()),
                         ("書き換わっている", lambda d, t: d.update(goal="別の目的")), ("書き換わっている", lambda d, t: t["done_when"].__setitem__(0, "ゆるい条件")),
                         ("書き換わっている", lambda d, t: t.update(name="別")), ("書き換わっている", lambda d, t: d.update(done_when=["別"])),
                         ("点検で問題", lambda d, t: t["check"][0].update(result="ng")), ("計算が合わない", lambda d, t: t["check"][0].update(evidence="1＋1＝3"))):
            with self.subTest(word):
                (self.case / "case.yaml").write_text(keep, encoding="utf-8")
                self.llm(change=ch)
                self.stops(word, "take", "--write")
        for raw in ('case_id: "L-TEST-1\n - [', "- a\n", "", "tasks: 3\n"):
            (self.case / "case.yaml").write_text(raw, encoding="utf-8")
            self.stops("", "take", "--write")

    def test_take_refuses_changed_input_or_output(self):
        self.give()
        self.llm()
        f = self.case / "input/memo.md"
        f.write_text("書き換え", encoding="utf-8")
        self.stops("渡した資料", "take", "--write")
        f.write_text("資料\n", encoding="utf-8")
        (self.case / "output/T001_table.md").write_bytes(b"\xff\xfe\x00")
        self.stops("文字のファイルではない", "take", "--write")
        secret = self.layer.parent / "secret.md"
        secret.write_text("外の中身", encoding="utf-8")
        (self.case / "output/T001_table.md").unlink()
        (self.case / "output/T001_table.md").symlink_to(secret)
        self.stops("外", "take", "--write")
        self.llm(status="in_progress", body=None)
        self.stops("外", "take", "--write")

    def test_take_refuses_changed_layer(self):
        self.give()
        self.llm()
        for name, a, b in (("intent.yaml", "架空の目的", "別の目的"), ("intent.yaml", "文書がそろう", "別"), ("backlog.yaml", "表がある", "別"), ("backlog.yaml", '"議題を作る"', '"別"')):
            f = self.layer / name
            keep = f.read_text(encoding="utf-8")
            f.write_text(keep.replace(a, b), encoding="utf-8")
            self.stops("Layer 側の目的かタスク", "take", "--write")
            f.write_text(keep, encoding="utf-8")
        (self.layer / "Documents/T001_table.md").write_text("いつもの AI が書いた", encoding="utf-8")
        self.stops("Layer 側で変わっている", "take", "--write")

    def test_unrelated_change_in_layer_is_fine(self):
        self.give("--task", "T001")
        self.llm()
        f = self.layer / "backlog.yaml"
        f.write_text(f.read_text(encoding="utf-8").replace("議題がある", "議題が3つある"), encoding="utf-8")
        self.ok("take", "--write")
        self.assertEqual(self.task("T002")["acceptance_criteria"], ["議題が3つある"])

    def test_output_link_in_layer(self):
        self.give()
        self.llm()
        outside = self.layer.parent / "outside.md"
        (self.layer / "Documents/T001_table.md").symlink_to(outside)
        self.stops("場所の外", "take", "--write")
        self.assertFalse(outside.exists())

    def test_retry_after_interruption(self):
        """途中で止まっても、もう一度 take すれば続きから戻せる"""
        for n in range(1, 4):
            with self.subTest(n):
                self.setUp()
                self.give()
                self.llm()
                real, count = handoff.put, [0]

                def broken(p, d):
                    count[0] += 1
                    if count[0] > n:
                        raise OSError("止まった")
                    real(p, d)
                handoff.put = broken
                try:
                    with self.assertRaises(OSError):
                        self.run_tool("take", "--write")
                finally:
                    handoff.put = real
                self.ok("take", "--write")
                self.assertEqual(self.task()["status"], "in_progress")
                self.assertTrue((self.layer / "Documents/T001_table.md").is_file())

    def test_record(self):
        self.stops("渡した記録が無い", "take", "--write")
        self.stops("渡した記録が無い", "cancel", "--write")
        self.give()
        (self.layer / "Context/handoff/record.json").write_text("{", encoding="utf-8")
        self.stops("記録（Context/handoff/record.json）を読めない", "take", "--write")

    def test_draft_goes_along_and_old_version_is_kept(self):
        draft = self.layer / "Documents/T001_table.md"
        draft.write_text("いつもの AI の書きかけ\n", encoding="utf-8")
        self.assertIn("書きかけの成果物: output/T001_table.md", self.give())
        self.assertEqual((self.case / "output/T001_table.md").read_text(encoding="utf-8"), "いつもの AI の書きかけ\n")
        self.assertIn("書きかけの output/T001_table.md がある", (self.case / "case.yaml").read_text(encoding="utf-8"))
        self.llm(status="in_progress", body=" \n")
        self.stops("成果物が空", "take", "--write")
        self.llm(status="in_progress", body="続き\n")
        self.ok("take", "--write")
        self.assertEqual(draft.read_text(encoding="utf-8"), "続き\n")
        self.assertEqual([p.read_text(encoding="utf-8") for p in (self.layer / "Context/handoff/replaced").iterdir()], ["いつもの AI の書きかけ\n"])

    def test_unreadable_draft(self):
        (self.layer / "Documents/T001_table.md").write_bytes(b"\xff\xfe")
        self.stops("書きかけの成果物を読めない", "give", "--write")

    def test_existing_result_is_untouched(self):
        for extra in ('    result: "大事な経緯"\n', "    result:\n      a: 1\n      b: [2]\n", "    result: >\n      長い\n      文\n", '    handoff: "別の用途"\n'):
            with self.subTest(extra):
                self.setUp()
                text = BACKLOG.replace('    name: "表を作る"\n', '    name: "表を作る"\n' + extra)
                (self.layer / "backlog.yaml").write_text(text, encoding="utf-8")
                want = next(t for t in yaml.safe_load(text)["tasks"] if t["id"] == "T001")
                self.give()
                self.llm()
                self.ok("take", "--write")
                self.ok("take", "--reviewed", "T001", "--write")
                got = self.task()
                self.assertEqual(got["executed_by"], "local-llm")
                self.assertEqual({k: got[k] for k in want if k != "status"}, {k: v for k, v in want.items() if k != "status"})

    def test_give_refuses_task_that_could_not_come_back(self):
        f = self.layer / "backlog.yaml"
        f.write_text(BACKLOG.replace('    name: "表を作る"\n', '    name: "表を作る"\n    completed_at: >\n      長い\n      文\n'), encoding="utf-8")
        self.stops("安全に書き換えられない", "give", "--write")
        f.write_bytes(BACKLOG.replace("\n", "\r\n").encode("utf-8"))
        self.stops("CRLF", "give", "--write")

    def test_criteria_shapes(self):
        (self.layer / "intent.yaml").write_text(INTENT.replace("- 'SC1: 文書がそろう'", "- SC1: 文書がそろう"), encoding="utf-8")
        f = self.layer / "backlog.yaml"
        f.write_text(BACKLOG.replace('    acceptance_criteria:\n      - "表がある"', "    acceptance_criteria: 表がある"), encoding="utf-8")
        self.give()
        d = yaml.safe_load((self.case / "case.yaml").read_text(encoding="utf-8"))
        self.assertEqual((d["done_when"], d["tasks"][0]["done_when"][0]), (["SC1: 文書がそろう"], "表がある"))
        self.setUp()
        f = self.layer / "backlog.yaml"
        for bad in ("[{a: 1, b: 2}]", "[{a: [1]}]", "['']", "[[x]]"):
            f.write_text(BACKLOG.replace('    acceptance_criteria:\n      - "表がある"', f"    acceptance_criteria: {bad}"), encoding="utf-8")
            self.stops("文ではない項目", "give", "--write")

    def test_cancel_and_give_again(self):
        """止まった後に、取り消して渡し直せる"""
        for breaks in ("llm", "layer", "gone"):
            with self.subTest(breaks):
                self.setUp()
                self.give()
                self.llm(change=(lambda d, t: d.update(goal="別")) if breaks == "llm" else None)
                if breaks == "layer":
                    f = self.layer / "backlog.yaml"
                    f.write_text(f.read_text(encoding="utf-8").replace("表がある", "表が2つある"), encoding="utf-8")
                if breaks == "gone":
                    os.rename(self.case, self.work / "gone")
                self.stops("", "take", "--write")
                before = self.snapshot()
                more = ["--missing"] if breaks == "gone" else []
                if more:
                    self.stops("フォルダが無い", "cancel", "--write")
                self.ok("cancel", *more)
                self.assertEqual(before, self.snapshot())
                self.ok("cancel", "--write", *more)
                self.assertEqual((self.task()["status"], self.task("T002")["status"]), ("pending", "pending"))
                self.assertEqual((self.work / "cases/_taken/L-TEST-1-1/output/T001_table.md").is_file(), breaks != "gone")
                self.give()
                self.llm()
                self.ok("take", "--write")

    def test_cancel_after_take_keeps_result(self):
        self.give()
        self.llm()
        self.ok("take", "--write")
        self.ok("cancel", "--write")
        self.assertEqual((self.task()["status"], self.task("T002")["status"]), ("in_progress", "pending"))
        self.assertTrue((self.layer / "Documents/T001_table.md").is_file())

    def test_whole_case_result_is_reported(self):
        self.give("--task", "T001")
        ng = [{"n": 1, "result": "ng", "evidence": "議題が無い"}]
        self.llm(change=lambda d, t: d.update(case_check=ng))
        self.assertIn("案件全体の確認: 不合格: SC1: 文書がそろう（議題が無い）", self.ok("take", "--write"))
        self.ok("take", "--reviewed", "T001", "--write")
        self.assertIn("案件全体の確認は不合格", self.task()["local_llm"])

    def test_completed_task_blocked_later(self):
        self.give()
        self.llm()
        self.ok("take", "--write")
        self.ok("take", "--reviewed", "T001", "--write")
        self.llm(status="blocked")
        self.ok("take", "--write")
        self.assertEqual((self.task()["status"], "completed_at" in self.task()), ("blocked", False))

    def test_whole_case_checked_after_completion(self):
        self.give("--task", "T001")
        self.llm()
        self.ok("take", "--write")
        self.ok("take", "--reviewed", "T001", "--write")
        done = self.task()
        for result, tail in (("ng", "。案件全体の確認は不合格: SC1: 文書がそろう（理由）"), ("ng", "。案件全体の確認は不合格: SC1: 文書がそろう（理由）"), ("ok", "")):
            self.llm(change=lambda d, t: d.update(case_check=[{"n": 1, "result": result, "evidence": "理由"}]))
            self.ok("take", "--write")
            self.assertEqual(self.task(), {**done, "local_llm": done["local_llm"] + tail})

    def test_give_interrupted(self):
        """渡す途中で止まっても、取り消せば渡し直せる"""
        for n in range(1, 5):
            with self.subTest(n):
                self.setUp()
                real, count = handoff.put, [0]

                def broken(p, d):
                    count[0] += 1
                    if count[0] > n:
                        raise OSError("止まった")
                    real(p, d)
                handoff.put = broken
                try:
                    with self.assertRaises(OSError):
                        self.run_tool("give", "--write")
                finally:
                    handoff.put = real
                if handoff.read_record(handoff.Layer(self.layer)):
                    self.ok("cancel", "--missing", "--write")
                self.ok("give", "--write")
                self.assertEqual(check_case.check(self.case), ([], False))
                self.assertEqual(self.task()["status"], "in_progress")

    def test_wrong_work_folder(self):
        self.give()
        self.llm()
        right, self.work = self.work, self.layer.parent / "other"
        for cmd in ("take", "cancel"):
            self.stops("渡した作業フォルダと違う", cmd, "--write")
        self.stops("まだ戻っていない", "give", "--write")
        self.work = right
        self.ok("take", "--write")
        self.work = self.layer.parent / "other"
        self.ok("give", "--write")
        self.assertTrue((self.work / "cases/L-TEST-1/case.yaml").is_file())

    def test_cancel_keeps_status_set_by_people(self):
        for st in ("cancelled", "deferred", "blocked", "completed"):
            with self.subTest(st):
                self.setUp()
                self.give()
                f = self.layer / "backlog.yaml"
                text = f.read_text(encoding="utf-8")
                f.write_text(handoff.edit_tasks(text, {"T001": {"status": st}}), encoding="utf-8")
                self.ok("cancel", "--write")
                self.assertEqual((self.task()["status"], self.task("T002")["status"]), (st, "pending"))

    def test_empty_draft_and_old_record(self):
        (self.layer / "Documents/T002_agenda.md").write_text("", encoding="utf-8")
        self.assertIn("書きかけの成果物: なし", self.give())
        self.llm()
        self.ok("take", "--write")
        f = self.layer / "Context/handoff/record.json"
        rec = json.loads(f.read_text(encoding="utf-8"))
        del rec["set"]
        f.write_text(json.dumps(rec), encoding="utf-8")
        for cmd in ("give", "take", "cancel"):
            self.stops("record.json）を読めない", cmd, "--write")

    def test_local_only_case_is_refused(self):
        f = self.layer / "intent.yaml"
        plain = f.read_text(encoding="utf-8")
        marked = plain + "\nclassification:\n  content_handling: local-only\n"
        f.write_text(marked, encoding="utf-8")
        self.stops("LocalLLM限定", "give", "--write")
        f.write_text(plain + "\n# content_handling: local-only\n", encoding="utf-8")
        self.give()
        self.llm()
        f.write_text(marked, encoding="utf-8")
        self.stops("LocalLLM限定", "take", "--write")
        self.ok("cancel", "--write")

    MARKS = ("classification: {kind: memo, content_handling: local-only}", "classification:\n  content_handling:\n    local-only",
             "classification:\n  content_handling: !!str local-only", "classification: {content_handling: 'local-only'}",
             "classification:\n  content_handling: >-\n    local-only", "classification:\n  content_handling: Local_Only",
             "x: &m local-only\nclassification:\n  content_handling: *m")

    def test_local_only_mark_in_any_yaml_form(self):
        f, up = self.layer / "intent.yaml", self.layer.parent / "intent.yaml"
        plain = f.read_text(encoding="utf-8")
        for m in self.MARKS:
            with self.subTest(m):
                f.write_text(plain + m + "\n", encoding="utf-8")
                self.stops("LocalLLM限定", "give", "--write")
                f.write_text(plain, encoding="utf-8")
                up.write_text("scope_id: L-UP\n" + m + "\n", encoding="utf-8")
                self.stops("親の案件", "give", "--write")
                up.unlink()
        up.write_text("a: [\n", encoding="utf-8")   # 読めない親は、印が無いとみなさない
        self.stops("確かめられない", "give", "--write")

    def test_permissions_and_notice(self):
        backlog = self.layer / "backlog.yaml"
        backlog.chmod(0o600)
        self.assertIn("注意: このサーバーへ資料を送る: https://llm.example.test:8089/v1", self.give("--task", "T001"))
        self.assertEqual(backlog.stat().st_mode & 0o777, 0o600)

    def test_comments_and_strange_dependencies(self):
        out = handoff.edit_tasks(BACKLOG.replace("- id: T001", "- id: T001  # 番号"), {"T001": {"status": "in_progress"}})
        self.assertIn("status: in_progress   # 覚え書き\n", out)
        self.assertIn("- id: T001  # 番号\n", out)
        for v in ("3", "[{T000: x}]", "T000"):
            (self.layer / "backlog.yaml").write_text(BACKLOG.replace("dependencies: [T000]", "dependencies: " + v), encoding="utf-8")
            self.stops("dependencies", "give", "--task", "T001", "--write")

    def test_local_only_parent_is_refused(self):
        root, f = self.layer.parent, self.layer / "intent.yaml"
        plain = f.read_text(encoding="utf-8")
        mark = "scope_id: L-UP\nclassification:\n  content_handling: local-only\n"
        up = root / "intent.yaml"  # 上のフォルダの案件
        up.write_text(mark, encoding="utf-8")
        self.stops("親の案件", "give", "--write")
        up.write_text("scope_id: L-UP\n", encoding="utf-8")
        other = root / "other" / "sub"  # parent_scope にパスを書いた案件と、その上のフォルダ
        other.mkdir(parents=True)
        (other / "intent.yaml").write_text("scope_id: L-O\n", encoding="utf-8")
        f.write_text(plain + "\nparent_scope: other/sub\n", encoding="utf-8")
        self.ok("give")
        (other.parent / "intent.yaml").write_text(mark, encoding="utf-8")
        self.stops("親の案件（other）", "give", "--write")
        f.write_text(plain + "\nparent_scope: L-ID\n", encoding="utf-8")  # ID だけを書いた案件は台帳で見る
        self.stops("親の案件が見つからず", "give", "--write")
        (root / ".claude/db").mkdir(parents=True)
        con = sqlite3.connect(root / ".claude/db/ai_plc.db")
        con.execute("CREATE TABLE projects (scope_id)")
        con.commit()
        self.stops("親の案件が見つからず", "give", "--write")
        con.execute("CREATE TABLE project_classification (scope_id)")  # 印の列が無い台帳でも止まらない
        con.execute("INSERT INTO projects VALUES ('L-ID')")
        con.commit()
        self.stops("確かめられない", "give", "--write")
        con.execute("ALTER TABLE projects ADD COLUMN top_page_url")
        for top in (None, "", "other/moved", "https://example.com/page", "other/sub"):  # 親を開けない・別の案件になっている
            con.execute("UPDATE projects SET top_page_url = ?", (top,))
            con.commit()
            self.stops("確かめられない", "give", "--write")
        (other / "intent.yaml").write_text("scope_id: L-ID\n", encoding="utf-8")  # 台帳の Layer のパスから、親の intent.yaml を見る
        self.stops("親の案件（other）", "give", "--write")
        con.execute("DELETE FROM projects")
        con.execute("DROP TABLE project_classification")
        con.execute("CREATE TABLE project_classification (scope_id, content_handling)")
        con.commit()
        self.stops("親の案件が見つからず", "give", "--write")
        (other.parent / "intent.yaml").unlink()
        con.execute("INSERT INTO projects VALUES ('L-ID', 'other/sub')")
        con.commit()
        self.give()
        self.llm()
        con.execute("INSERT INTO project_classification VALUES ('L-ID', 'local-only')")
        con.commit()
        con.close()
        self.stops("親の案件（L-ID）", "take", "--write")
        self.ok("cancel", "--write")

    def test_parent_is_checked_when_flow_is_a_link(self):
        repo, real = self.root, self.root.parent / "elsewhere" / "Flow"
        (real / "sample").mkdir(parents=True)
        os.rename(self.layer, real / "sample/layer")
        (repo / "Flow").symlink_to(real)
        seen, plain = repo / "Flow/sample/layer", INTENT
        (repo / ".claude/db").mkdir(parents=True)
        con = sqlite3.connect(repo / ".claude/db/ai_plc.db")
        con.executescript("CREATE TABLE projects (scope_id, top_page_url); INSERT INTO projects VALUES ('DEMO-9', 'Flow/other/up');")
        con.commit()
        con.close()
        up = real / "other/up/intent.yaml"
        up.parent.mkdir(parents=True)
        for self.layer in (seen, real / "sample/layer"):   # リンクを通したパスでも、解いた後のパスでも同じ
            for parent in ("DEMO-9", "Flow/other/up", "../../other/up"):
                with self.subTest(layer=self.layer, parent=parent):
                    (self.layer / "intent.yaml").write_text(plain + f"parent_scope: {parent}\n", encoding="utf-8")
                    up.write_text("scope_id: DEMO-9\nclassification: {content_handling: local-only}\n", encoding="utf-8")
                    self.stops("親の案件（up）", "give", "--write")
                    up.unlink()
                    self.stops("確かめられない", "give", "--write")
                    up.write_text("scope_id: DEMO-9\n", encoding="utf-8")
                    self.ok("give")
                    (repo / "intent.yaml").write_text("classification: {content_handling: local-only}\n", encoding="utf-8")   # リンクの手前の、上のフォルダの印
                    self.stops("親の案件（repo）", "give", "--write")
                    (repo / "intent.yaml").unlink()
        self.layer = seen
        self.give()
        self.llm()
        self.ok("take", "--write")

    def test_a_parent_written_as_none_is_no_parent(self):
        f = self.layer / "intent.yaml"
        plain = f.read_text(encoding="utf-8")
        for word in ("", "null", "none", "None", '"null"', '""', '" none "', "' '"):
            with self.subTest(word):
                f.write_text(plain + f"\nparent_scope: {word}\n", encoding="utf-8")
                self.ok("give")
        (self.layer.parent / "intent.yaml").write_text("scope_id: L-UP\nclassification:\n  content_handling: local-only\n", encoding="utf-8")
        self.stops("親の案件", "give", "--write")   # 上のフォルダの印は今までどおり見る

    def test_parent_id_found_in_upper_folder(self):
        f = self.layer / "intent.yaml"
        f.write_text(f.read_text(encoding="utf-8") + "\nparent_scope: L-UP\n", encoding="utf-8")
        self.stops("親の案件が見つからず", "give", "--write")
        (self.layer.parent / "intent.yaml").write_text("scope_id: L-UP\n", encoding="utf-8")
        self.ok("give")

    def test_registry_place_follows_aiplc_paths(self):
        root, f = self.layer.parent, self.layer / "intent.yaml"
        f.write_text(f.read_text(encoding="utf-8") + "\nparent_scope: L-ID\n", encoding="utf-8")
        (root / ".cursor/db").mkdir(parents=True)
        (root / ".cursor/db/aiplc_paths.py").write_text(f"def db_path():\n    return {str(root / 'moved.db')!r}\n", encoding="utf-8")
        con = sqlite3.connect(root / "moved.db")
        con.execute("CREATE TABLE projects (scope_id)")
        con.execute("CREATE TABLE project_classification (scope_id, content_handling)")
        con.execute("INSERT INTO project_classification VALUES ('L-ID', 'local-only')")
        con.commit()
        con.close()
        self.stops("親の案件（L-ID）", "give", "--write")

    def test_items(self):
        self.assertEqual(handoff.items({"AC1": "表", "AC2": "図"}, "x"), ["AC1: 表", "AC2: 図"])
        self.assertEqual((handoff.items(3, "x"), handoff.items(None, "x"), handoff.items("表", "x")), (["3"], [], ["表"]))

    def test_linked_folders(self):
        self.give()
        self.llm()
        real = self.work / "real"
        for p, word in ((self.case / "output", "output/"), (self.case / "input", "input/"), (self.case, "案件のフォルダ"), (self.work / "cases", "cases")):
            with self.subTest(word):
                os.rename(p, real)
                p.symlink_to(real)
                self.stops(word + "がリンク", "take", "--write")
                if p in (self.case, self.work / "cases"):
                    self.stops(word + "がリンク", "cancel", "--write")
                if p == self.work / "cases":
                    self.stops(word + "がリンク", "give", "--write")
                p.unlink()
                os.rename(real, p)
        self.ok("take", "--write")

    def test_edit_refuses_multiline(self):
        text = BACKLOG.replace("status: pending   # 覚え書き", "status: pending\n    result: >\n      長い\n      文")
        with self.assertRaises(handoff.Stop):
            handoff.edit_tasks(text, {"T001": {"result": "x"}})


if __name__ == "__main__":
    unittest.main()
