"""ppm_state.py（状態を1つの JSON で返す）のテスト。全部合成のデータ（架空の題名）。

    python3 -m unittest discover -s core/skills/ppm/tests
"""
import contextlib
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ppm_state as ps  # noqa: E402

DAY = date(2026, 1, 20)
SECRET = "sk" + "-ant-" + "a1b2c3d4e5f6g7h8i9j0k1l2"
TODO = f"""# TODO

## 進行中の仕事

### 主軸

- [ ] 受付の手順書（2/15 まで）。費用は 12,000円
  <!-- layer: Flow/work scope: L-9001 -->
  2026-01-01: 本文のメモ
- [ ] 英会話の練習
  <!-- layer: Flow/career scope: L-9002 -->
- [ ] 道具の改修
  <!-- layer: Flow/tool scope: L-9003 -->
- [ ] 案件の無い仕事

### 支援課題

- [x] 済んだ仕事
  <!-- layer: Flow/work2 scope: L-9009 -->
- [ ] 印のある名簿の整理
  <!-- layer: Flow/marked scope: L-9004 -->

## 進行中の私生活

- [ ] 家の本棚の整理
  <!-- layer: Flow/life scope: L-9005 -->

## 待ち／要確認

- 受付の手順書（L-9001）：案の https://example.com/x を見てよいか（1/20 22:50 から答え待ち）
- 英会話の件（L-9002）：どの教材にするか（1/20 22:51 から答え待ち）
- 用紙の案件（L-9007）：進めてよいか（1/20 22:52 から答え待ち）
- 知らない案件（L-9008）：よいか（1/20 22:53 から答え待ち）
- 机の買い替え：どちらにするか（1/20 22:54 から答え待ち）
- 手で書いた待ち
"""
PLAN = """# WillDo 2026-01-20
## 1. First Task
- [ ] 骨子を書く :90 → 繰り越し
## 2. 差し込み
- [x] 返事をする :10（理由: 急ぎ）
- [ ] 名札の準備 :30
## 5. Daily Task
- [ ] 体操 :1
- [x] 洗濯 :15
## 確認してほしいこと
- [ ] 数えない行
"""


class PpmStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name, sid, aff, kind, extra in (
                ("work", "L-9001", "company", "ops", ""), ("career", "L-9002", "private", "research", ""),
                ("tool", "L-9003", "private", "aiplc", ""), ("marked", "L-9004", "company", "ops", "extensions: [privacy]\n"),
                ("life", "L-9005", "company", "ops", ""), ("other", "L-9007", "c1", "dev", "")):
            d = self.root / "Flow" / name
            d.mkdir(parents=True)
            (d / "intent.yaml").write_text(f"scope_id: {sid}\nstatus: active\nclassification:\n  affiliation: {aff}\n  kind: {kind}\n{extra}",
                                           encoding="utf-8")
            (d / "backlog.yaml").write_text(
                f"tasks:\n- id: T001\n  name: 秘密のタスク名\n  status: pending\n  scheduled_for: '2026-01-19'\n"
                "- id: T002\n  name: 先のタスク\n  status: pending\n  scheduled_for: '2026-01-25'\n", encoding="utf-8")
        (self.root / ".ai-plc").mkdir()
        self.config = self.root / ".ai-plc/config.yaml"
        self.config.write_text("state_reader:\n  share_affiliations: [company, c1]\n  share_kinds: [aiplc]\n", encoding="utf-8")
        self.db = self.root / "t.db"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE projects (scope_id TEXT, status TEXT, top_page_url TEXT, parent_scope TEXT)")
        con.execute("INSERT INTO projects VALUES ('L-9007', 'active', 'Flow/other', NULL)")
        con.commit()
        con.close()
        (self.root / "todo").mkdir()
        self.todo = self.root / "todo/todo.md"
        self.todo.write_text(TODO, encoding="utf-8")
        self.plan = self.root / "Flow/202601/2026-01-20/will_do.md"
        self.plan.parent.mkdir(parents=True)
        self.plan.write_text(PLAN, encoding="utf-8")

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ps.main(["--root", str(self.root), "--db", str(self.db), "--date", DAY.isoformat(), *args])
        return code, out.getvalue(), err.getvalue()

    def test_default_returns_only_work(self):
        code, out, err = self.run_cli()
        self.assertEqual((code, err), (0, ""))
        d = json.loads(out)
        self.assertEqual((d["format"], d["scope"], d["date"], d["problems"]), (1, "work", "2026-01-20", []))
        self.assertEqual([r["id"] for r in d["in_progress"]], ["L-9001", "L-9003"])
        self.assertEqual(d["in_progress"][0], {"id": "L-9001", "title": "受付の手順書（2/15 まで）。費用は （金額）", "group": "work", "subgroup": "主軸",
                                               "status": "active", "deadline": "2026-02-15", "waiting": 1, "ready_tasks": 1})
        self.assertEqual([(w["id"], w["question"], w["since"]) for w in d["waiting"]],
                         [("L-9001", "案の （伏せた） を見てよいか", "1/20 22:50"), ("L-9007", "進めてよいか", "1/20 22:52")])
        self.assertEqual(d["today"], {"state": "ok", "done": 1, "left": 1, "moved": 1, "daily_done": 1, "daily_left": 1})
        self.assertEqual(d["hidden"], {"in_progress": 4, "waiting": 3})
        for word in ("英会話", "本棚", "机", "印のある", "案件の無い", "名札", "秘密", "Flow/", "12,000", "example", "本文", "知らない"):
            self.assertNotIn(word, out)

    def family(self, child_extra="", parent_extra="", plan="", kid="Flow/par/sublayers/kid"):
        for rel, sid, aff, extra in (("Flow/par", "L-9010", "private", parent_extra), (kid, "L-9011", "company", child_extra)):
            d = self.root / rel
            d.mkdir(parents=True)
            (d / "intent.yaml").write_text(f"scope_id: {sid}\nstatus: active\nclassification: {{affiliation: {aff}}}\n{extra}", encoding="utf-8")
        (self.root / "Flow/par/backlog.yaml").write_text(plan or "tasks: []\n", encoding="utf-8")
        self.todo.write_text(f"## 進行中の仕事\n- [ ] 子の題名\n  <!-- layer: {kid} -->\n## 待ち／要確認\n"
                             "- 子の題名（L-9011）：進めてよいか（1/20 22:50 から答え待ち）\n", encoding="utf-8")
        out = self.run_cli()[1]
        return "子の題名" in out, json.loads(out)["hidden"]

    def test_child_of_a_hidden_parent_is_hidden_by_its_folder(self):
        self.assertEqual(self.family(), (False, {"in_progress": 1, "waiting": 1}))

    def test_child_listed_only_by_the_parent_is_hidden(self):
        self.assertEqual(self.family(kid="Flow/kid", plan="sublayers:\n- id: L-9011\n"), (False, {"in_progress": 1, "waiting": 1}))

    def test_child_listed_by_path_is_hidden(self):
        self.assertEqual(self.family(kid="Flow/kid", plan="sublayers:\n- name: x\n  path: Flow/kid\n")[0], False)

    def test_child_in_sub_agent_scopes_is_hidden(self):
        self.assertEqual(self.family(kid="Flow/kid", parent_extra="sub_agent_scopes: [L-9011]\n")[0], False)

    def test_child_in_loosely_written_lists_is_hidden(self):
        for n, (plan, extra) in enumerate((
                ("sublayers:\n- name: L-9011 子の案件\n", ""), ("sublayers:\n  L-9011: {status: active}\n", ""),
                ("sublayers:\n- name: x\n  path: Flow/kid%d/intent.yaml\n", ""), ("sublayers:\n- id: L-9011\n  name: [壊れた\n", ""),
                ("", 'sub_agent_scopes: ["L-9011（子の案件）: completed"]\n'))):
            with self.subTest(n):
                kid = f"Flow/kid{n}"
                self.assertEqual(self.family(kid=kid, plan=plan.replace("%d", str(n)), parent_extra=extra)[0], False)
                shutil.rmtree(self.root / "Flow/par")
                shutil.rmtree(self.root / kid)

    def test_child_listed_by_a_nested_parent_is_hidden(self):
        d = self.root / "Flow/top/sublayers/mid"
        d.mkdir(parents=True)
        (d / "intent.yaml").write_text("scope_id: L-9012\nclassification: {affiliation: private}\n", encoding="utf-8")
        (d / "backlog.yaml").write_text("sublayers:\n- id: L-9011\n", encoding="utf-8")
        self.assertEqual(self.family(kid="Flow/kid")[0], False)

    def test_similar_id_or_mention_in_a_task_is_not_a_parent(self):
        self.assertEqual(self.family(kid="Flow/kid", plan="sublayers:\n- id: L-9011-SG1\n- id: L-90110\ntasks:\n- name: L-9011 を見る\n")[0], True)

    def test_id_in_a_comment_line_is_not_a_child(self):
        self.assertEqual(self.family(kid="Flow/kid", plan="sublayers: []\n# L-9011 で直した\ntasks: []\n",
                                     parent_extra="sub_agent_scopes: []\n# L-9011 で直した\n")[0], True)

    def test_unreadable_place_in_a_list_does_not_stop(self):
        self.assertEqual(self.family(kid="Flow/kid", plan="sublayers:\n- path: a\0b\n- path: Flow/kid\n")[0], False)

    def test_unreadable_place_elsewhere_does_not_stop(self):
        b = self.root / "Flow/work/backlog.yaml"
        b.write_text(b.read_text(encoding="utf-8") + 'sublayers:\n- {path: "a\\0b", status: active}\n- {path: ../../../x, status: active}\n', encoding="utf-8")
        self.todo.write_text(TODO.replace("- [ ] 案件の無い仕事\n", "- [ ] 場所の壊れた仕事\n  <!-- layer: Flow/a\0b -->\n"), encoding="utf-8")
        for args in ((), ("--full",)):
            with self.subTest(args=args):
                code, out, _ = self.run_cli(*args)
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(out)["in_progress"][0]["ready_tasks"], 1)

    def test_sublayer_without_a_readable_parent_is_hidden(self):
        self.assertEqual(self.family(kid="Flow/gone/sublayers/kid")[0], False)

    def test_unrelated_folder_is_shown(self):
        self.assertEqual(self.family(kid="Flow/kid"), (True, {"in_progress": 0, "waiting": 0}))

    def test_private_section_after_the_end_marker_with_layer_only(self):
        self.todo.write_text("## 進行中の仕事\n## 待ち／要確認\n- 旅の支度（L-9005）：宿はどこか（1/20 22:50 から答え待ち）\n"
                             "## 未再計画\n## 進行中の私生活\n- [ ] 旅の支度\n  <!-- layer: Flow/life -->\n", encoding="utf-8")
        d = json.loads(self.run_cli()[1])
        self.assertEqual((d["waiting"], d["hidden"]["waiting"]), ([], 1))

    def test_masks_password_without_digits_and_volumes(self):
        self.assertEqual(ps.clean("password: abcdefgh と /Volumes/x/y.md"), "password（伏せた） と （伏せた）")

    def test_full(self):
        d = json.loads(self.run_cli("--full")[1])
        self.assertEqual(d["scope"], "full")
        self.assertEqual(len(d["in_progress"]), 6)
        self.assertEqual(len(d["waiting"]), 5)
        self.assertEqual(d["hidden"], {"in_progress": 0, "waiting": 0})
        self.assertEqual(d["today"]["items"], [
            {"title": "骨子を書く", "first": True, "done": False, "moved": "繰り越し"},
            {"title": "返事をする（理由: 急ぎ）", "first": False, "done": True, "moved": None},
            {"title": "名札の準備", "first": False, "done": False, "moved": None}])
        for word in ("秘密", "先のタスク", "Flow/", "12,000", "体操", "本文"):
            self.assertNotIn(word, self.run_cli("--full")[1])

    def shown(self, *args):
        d = json.loads(self.run_cli(*args)[1])
        return [r["id"] for r in d["in_progress"]], [w["id"] for w in d["waiting"]], d

    def intent(self, name, text):
        (self.root / "Flow" / name / "intent.yaml").write_text(text, encoding="utf-8")

    def test_marked_or_unknown_cases_are_hidden(self):
        base = "scope_id: L-9001\nstatus: active\nclassification:\n  affiliation: company\n"
        for extra in ("confidentiality: restricted\n", "handling:\n  confidentiality: 限られた人向け\n", "extensions: privacy\n",
                      "extensions: {privacy: true}\n", "extensions: [{name: privacy}]\n", "extensions: [data-privacy]\n", "機密区分: 社外秘\n"):
            with self.subTest(extra=extra):
                self.intent("work", base + extra)
                rows, waits, _ = self.shown()
                self.assertNotIn("L-9001", rows + waits)
        for aff in ("Private", "personal", "個人", "unknown", "none", "[company]", "null"):
            with self.subTest(aff=aff):
                self.intent("work", base.replace("company", aff))
                rows, waits, _ = self.shown()
                self.assertNotIn("L-9001", rows + waits)

    def test_local_only_cases_are_hidden(self):
        """中身を手元の LLM に限った案件は、所属が許されていても、題名も質問も出さない（子の案件も）"""
        base = "scope_id: L-9001\nstatus: active\nclassification:\n  affiliation: company\n"
        self.assertIn("L-9001", self.shown()[0])
        for text in (base + "  content_handling: local-only\n", base + "  content_handling: 別の値\n", base + "content_handling: local-only\n"):
            with self.subTest(text=text):
                self.intent("work", text)
                rows, waits, d = self.shown()
                self.assertNotIn("L-9001", rows + waits)
                self.assertNotIn("受付の手順書", json.dumps(d, ensure_ascii=False))
        self.intent("other", "scope_id: L-9007\nstatus: active\nclassification: {affiliation: company}\nparent_scope: L-9001\n")
        self.assertNotIn("L-9007", self.shown()[1])
        self.intent("work", base + "  content_handling:\n")
        self.assertIn("L-9001", self.shown()[0])

    def test_no_config_shows_nothing(self):
        self.config.unlink()
        rows, waits, d = self.shown()
        self.assertEqual((rows, waits), ([], []))
        self.assertIn("設定されていない", d["problems"][0])

    def test_questions_follow_section_and_parents(self):
        line = "- 子（L-9010）：秘密の質問か（1/20 23:00 から答え待ち）\n- 私（L-9005）：秘密の質問か（1/20 23:01 から答え待ち）\n"
        self.todo.write_text(TODO.replace("- [ ] 家の本棚", "- [x] 家の本棚") + line, encoding="utf-8")
        d = self.root / "Flow/child"
        d.mkdir()
        text = "scope_id: L-9010\nstatus: active\nclassification: {affiliation: company}\n"
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO projects VALUES ('L-9010', 'active', 'Flow/child', NULL)")
        con.commit()
        for parent, reg, shown in (("L-9002", None, False), ("null", "L-9002", False), ("L-9999", None, False), ("L-9001", "L-9002", False),
                                   ("L-9001", "L-9001", True), ("null", None, True)):
            with self.subTest(parent=parent, reg=reg):
                (d / "intent.yaml").write_text(text + f"parent_scope: {parent}\n", encoding="utf-8")
                con.execute("UPDATE projects SET parent_scope=? WHERE scope_id='L-9010'", (reg,))
                con.commit()
                waits = self.shown()[1]
                self.assertEqual("L-9010" in waits, shown)
                self.assertNotIn("L-9005", waits)
        con.close()

    def test_status_is_a_fixed_word(self):
        self.intent("work", "scope_id: L-9001\nstatus: active（費用 12000円）\nclassification: {affiliation: company}\n")
        self.assertIsNone(self.shown()[2]["in_progress"][0]["status"])

    def test_no_yaml_stops(self):
        with mock.patch.object(ps, "yaml", None):
            code, out, err = self.run_cli()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("PyYAML", err)

    def test_masks(self):
        h, m = "（伏せた）", "（金額）"

        def tel(form):  # 電話番号の形だけを作る（実在しうる番号をここに書かない）
            return form.replace("N", "0")
        for text, want in (
                (f"鍵 {SECRET} を替える", f"鍵 {h} を替える"), ("AKIA" + "IOSFODNN7EXAMPLE を消す", f"{h} を消す"),
                ("パスワード: hunter2 を替える", f"パスワード{h} を替える"), ("口座 1234567 へ", f"口座{h} へ"),
                ("a.b+c" + "@" + "mail.example.com に送る", f"{h} に送る"), ("案（https://example.com/x）を見てよいか", f"案（{h}）を見てよいか"),
                ("Flow/202601/x/T005.md を見てよいか", f"{h} を見てよいか"), ("/Users/name/b の件", f"{h} の件"),
                (f"電話 {tel('0N-NNNN-NNNN')} へ", f"電話 {h} へ"), (f"{tel('090NNNNNNNN')} へ", f"{h} へ"), (f"{tel('+81-90-NNNN-NNNN')} へ", f"{h} へ"),
                ("¥1,200,000 と 3.5万円", f"{m} と {m}"), ("１２，０００円の件", f"{m}の件"), ("JPY 12000 と 100 USD", f"{m} と {m}"),
                ("五十万円を払う", f"{m}を払う"), ("予算300万で", f"予算{m}で"),
                ("[案内](https://example.com/a)を読む", "案内を読む"), ("1/20 までに 3件・L-9001-2-abc", None),
                ("2026-01-20-a-long-folder-name-example を直す", None), ("10〜12月の案・10万件・3億人", None),
                ("2026-01-20 23:05 の版 1.2.3", None), ("トークンの使い方を決める", None), ("パスワードは後で決める", None),
                ("鍵は" + "AKIA" + "IOSFODNN7EXAMPLEを消す", f"鍵は{h}を消す"), ("鍵は" + "sk-ant" + "-abc.DEF123.ghiを", f"鍵は{h}を"),
                ("鍵" + "xoxb" + "-1234567890-abcdefghij", f"鍵{h}"), ("番号1f2e3d4c-5b6a-4789-8abc-1234567890abを", f"番号{h}を"),
                ("費用はUSD 100を", f"費用は{m}を"), ("費用は100 USDを払う", f"費用は{m}を払う"), ("12000yenを", f"{m}を"),
                ("3億5000万円の件", f"{m}の件"), ("3億5000万人の件", None), ("口座番号1234567", f"口座番号{h}"), ("口座 2つを比べる", None),
                ("Documents/T005.mdを見てよいか", f"{h}"), ("Stock/Flow の使い分け", None), ("token 3件を直す", None),
                ("トークン: 使い方を決める", None), ("AI/ML と PR/FAQ の案", None)):
            with self.subTest(text=text):
                self.assertEqual(ps.clean(text), text if want is None else want)

    def test_missing_and_broken_files(self):
        self.plan.unlink()
        self.assertEqual(json.loads(self.run_cli()[1])["today"], {"state": "missing"})
        self.plan.write_bytes("## 1. あ\n".encode("cp932"))
        d = json.loads(self.run_cli()[1])
        self.assertEqual(d["today"], {"state": "unreadable"})
        self.assertEqual(len(d["problems"]), 1)
        self.plan.write_text(PLAN, encoding="utf-8")
        (self.root / "Flow/work/backlog.yaml").write_text("a: [", encoding="utf-8")
        d = json.loads(self.run_cli()[1])
        self.assertIsNone(d["in_progress"][0]["ready_tasks"])
        self.assertEqual(d["problems"], ["タスクの一覧を読めなかった案件（下の案件を含む）が 1件ある（ready_tasks は null）"])
        self.intent("work", "a: [")
        d = json.loads(self.run_cli()[1])
        self.assertEqual([r["id"] for r in d["in_progress"]], ["L-9003"])
        self.assertIn("案件のファイルを読めなかったものが 1件", d["problems"][0])
        self.db.unlink()
        d = json.loads(self.run_cli()[1])
        self.assertTrue(any("Registry を読めない" in p for p in d["problems"]))
        self.assertEqual((d["in_progress"], d["waiting"]), ([], []))
        self.assertEqual(len(json.loads(self.run_cli("--full")[1])["in_progress"]), 6)

    def test_broken_child_backlog_gives_null(self):
        d = self.root / "Flow/work/sublayers/c"
        d.mkdir(parents=True)
        (d / "intent.yaml").write_text("scope_id: L-9001-SG1\nstatus: active\n", encoding="utf-8")
        b = self.root / "Flow/work/backlog.yaml"
        b.write_text(b.read_text(encoding="utf-8") + "sublayers:\n- scope_id: L-9001-SG1\n  path: sublayers/c\n  status: active\n", encoding="utf-8")
        (d / "backlog.yaml").write_text("tasks: [", encoding="utf-8")
        got = self.shown()[2]
        self.assertIsNone(got["in_progress"][0]["ready_tasks"])
        self.assertEqual(len(got["problems"]), 1)

    def test_config_written_as_a_word(self):
        self.config.write_text("state_reader:\n  share_affiliations: company\n", encoding="utf-8")
        self.assertEqual(self.shown()[0], ["L-9001"])

    def test_no_list_and_no_config_is_not_an_error(self):
        self.todo.unlink()
        self.config.unlink()
        for args in ((), ("--full",)):
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                d = json.loads(out)
                self.assertEqual((code, err, d["in_progress"], d["waiting"]), (0, "", [], []))
                self.assertIn("TODO の一覧がまだ無い", d["problems"])
                self.assertNotIn("受付", out)

    def test_empty_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(ps.main(["--root", tmp]), 0)
            d = json.loads(out.getvalue())
            self.assertEqual((d["in_progress"], d["waiting"], d["today"]), ([], [], {"state": "missing"}))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_broken_list_or_config_stops(self):
        self.config.write_text("ppm:\n  todo:\n    path: 5\n", encoding="utf-8")
        code, out, err = self.run_cli()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("[HOLD]", err)
        self.config.unlink()
        self.todo.write_bytes("## 進行中\n".encode("cp932"))
        self.assertEqual(self.run_cli()[0], 2)

    def test_names_come_from_the_config(self):
        self.config.write_text(self.config.read_text(encoding="utf-8") + "ppm:\n  todo:\n    path: my.md\n    inflight_sections: [Doing, Home]\n"
                               "    private_sections: [Home]\n    waiting_section: Waiting\n", encoding="utf-8")
        (self.root / "my.md").write_text(
            "## Doing\n\n- [ ] 甲\n  <!-- layer: Flow/work scope: L-9001 -->\n\n## Home\n\n- [ ] 乙\n  <!-- layer: Flow/tool scope: L-9003 -->\n\n"
            "## Waiting\n\n- 甲（L-9001）：よいか（1/20 22:50 から答え待ち）\n", encoding="utf-8")
        rows, waits, d = self.shown()
        self.assertEqual((rows, waits, d["hidden"]["in_progress"]), (["L-9001"], ["L-9001"], 1))
        self.assertEqual((d["in_progress"][0]["subgroup"], d["in_progress"][0]["waiting"]), (None, 1))

    def test_same_id_in_two_folders_needs_both(self):
        d = self.root / "Flow/copy"
        d.mkdir()
        (d / "intent.yaml").write_text("scope_id: L-9001\nstatus: active\nclassification: {affiliation: private}\n", encoding="utf-8")
        rows, waits, _ = self.shown()
        self.assertNotIn("L-9001", rows + waits)

    def test_layer_outside_the_repository_is_not_read(self):
        self.todo.write_text("## 進行中の仕事\n\n- [ ] 外\n  <!-- layer: ../outside scope: L-9001 -->\n", encoding="utf-8")
        self.assertEqual(self.shown()[0], [])

    def test_ready_tasks_include_open_children(self):
        b = self.root / "Flow/work/backlog.yaml"
        b.write_text(b.read_text(encoding="utf-8") + "sublayers:\n- {scope_id: a, path: sublayers/a, status: active}\n"
                     "- {scope_id: b, path: Flow/work/sublayers/b, status: active}\n- {scope_id: c, path: sublayers/c, status: active}\n", encoding="utf-8")
        for name, status in (("a", "active"), ("b", "active"), ("c", "completed")):
            d = self.root / "Flow/work/sublayers" / name
            d.mkdir(parents=True)
            (d / "intent.yaml").write_text(f"scope_id: L-9001-{name}\nstatus: {status}\n", encoding="utf-8")
            (d / "backlog.yaml").write_text("tasks:\n- {id: T1, status: pending, scheduled_for: 2026-01-10}\n"
                                            "- {id: T2, status: completed, scheduled_for: 2026-01-10}\n"
                                            "- {id: T3, status: pending, scheduled_for: 2026-01-10, recurrence: weekly}\n", encoding="utf-8")
        self.assertEqual(self.shown()[2]["in_progress"][0]["ready_tasks"], 3)

    def test_nothing_is_written(self):
        def tree():
            return {str(p): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        before = tree()
        self.run_cli()
        self.run_cli("--full")
        self.assertEqual(tree(), before)


if __name__ == "__main__":
    unittest.main()
