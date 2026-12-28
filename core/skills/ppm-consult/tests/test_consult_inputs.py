"""consult_inputs.py のテスト。一時フォルダと合成のデータだけを使う（題名・パス・ID は架空）。"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import yaml

sys.dont_write_bytecode = True
SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL))
import consult_inputs as ci  # noqa: E402

TODAY = date(2026, 1, 14)  # 水曜

TODO = """# TODO

## 進行中の仕事

### 主軸

- [ ] 手順書の目次を決める（1/15 まで）
  <!-- layer: Flow/202601/2026-01-05/manual-toc scope: X-0105 -->

- [ ] 名札をつくる
  <!-- layer: Flow/202601/2026-01-06/name-tags scope: X-0106 -->

### 支援課題

- [ ] 掲示板を整理する
  <!-- source: memo.md candidate: board -->

## 進行中の私生活

- [ ] 本棚を片づける
  <!-- layer: Flow/202601/2026-01-07/bookshelf scope: X-0107 -->
- [x] 写真を選ぶ
  <!-- layer: Flow/202601/2026-01-08/photos scope: X-0108 -->

## 待ち／要確認

- 会議室：来週わかる
- 手順書の目次を決める（X-0105）：章は5つでよいか（1/13 10:00 から答え待ち）

## いつでもいい雑務

- [ ] 傘を持って帰る :15
"""

WILLDO = """# WillDo 2026-01-14

## 1. First Task
- [ ] 名札をつくる :30

## 2. 差し込み
- [ ] 棚の札を直す :20 → やめた
- [ ] 案内を見直す :30 → TODO へ
- [ ] 議事録をまとめる :20 → 繰り越し: 決定だけ抜く :10

## 3. 繰り越し
- [x] 回覧を出す :30

## 4. TODOから
- [ ] A → B の順に試す :15

## 5. Daily Task
- [ ] 日報 :5
"""

DIARY = "# 2026-01-14\n\n## 緊急\n- [ ] 鍵の場所を伝える（理由: 相手が待っている）\n\n## 予定タスク\n- [ ] 予定だけの行\n"


def task(tid, name, **kw):
    return {"id": tid, "name": name, "status": "pending", "priority": "P1", **kw}


def digest(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.put("todo/todo.md", TODO)
        self.put("Flow/202601/2026-01-14/will_do.md", WILLDO)
        self.put("Flow/202601/2026-01-14/task_diary.md", DIARY)
        self.toc = "Flow/202601/2026-01-05/manual-toc"
        self.tags = "Flow/202601/2026-01-06/name-tags"
        self.shelf = "Flow/202601/2026-01-07/bookshelf"
        self.layer(self.toc, "X-0105", [task("T001", "章の案を並べる", owner="本人・AI"),
                                        task("T002", "清書する", dependencies=["T001"])], deadline="2026-01-20")
        self.layer(self.tags, "X-0106", [task("T001", "紙を選ぶ", status="completed")])
        self.layer(self.shelf, "X-0107", [task("T001", "秘密の寸法を測る", scheduled_for="2026-01-12", due="2026-01-16")])

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def layer(self, rel, scope, tasks=(), sublayers=(), status="active", **intent):
        for name, data in (("intent", {"scope_id": scope, "scope_name": scope, "status": status, "workflow_depth": "simple", **intent}),
                           ("context", {"scope_id": scope}),
                           ("backlog", {"scope_id": scope, "tasks": list(tasks), "sublayers": list(sublayers)})):
            self.put(f"{rel}/{name}.yaml", yaml.safe_dump(data, allow_unicode=True))

    def build(self, **kw):
        root, cfg = ci.part("pf").context(self.root, warn=lambda _m: None)
        return ci.build(root, cfg, TODAY, **{"busy": [], **kw})

    def item(self, r, word):
        return next(i for i in r["items"] if word in i["title"])

    def cli(self, *args, root=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ci.main(["--root", str(root or self.root), "--db", str(self.root / "none.db"), "--date", TODAY.isoformat(), *args])
        return code, out.getvalue(), err.getvalue()


class FreeMinutesTests(unittest.TestCase):
    def test_free_minutes(self):
        self.assertIsNone(ci.free_minutes("09:30-14:00", None))
        self.assertEqual(ci.free_minutes("09:30-14:00", []), 270)
        self.assertEqual(ci.free_minutes("09:30-14:00", ["13:30-15:00", "10:30-10:45", "10:40-11:00"]), 270 - 30 - 30)
        self.assertEqual(ci.free_minutes(None, [], now="16:00"), 120)  # 過ぎた分は数えない
        self.assertEqual(ci.free_minutes("09:30-14:00", ["10:30-10:45"], now="10:35"), 195)
        self.assertEqual(ci.free_minutes("09:30-14:00", ["08:00-09:00", "15:00-16:00"], now="13:00"), 60)
        self.assertEqual(ci.free_minutes("09:30-14:00", ["09:00-15:00"]), 0)
        self.assertEqual(ci.free_minutes("09:30-14:00", [], now="15:00"), 0)

    def test_bad_times(self):
        for work, busy, now in (("14:00-09:30", [], None), ("9時から", [], None), (None, ["10:00"], None), (None, [], "25:99")):
            with self.assertRaises(ValueError):
                ci.free_minutes(work, busy, now)


class MissingEnvironmentTests(Base):
    def test_no_todo_is_quiet_and_shows_no_titles(self):
        (self.root / "todo/todo.md").unlink()
        before = digest(self.root)
        for args in ([], ["--json"]):
            code, out, err = self.cli("--no-busy", *args)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("TODO の一覧がまだ無い", out)
            for word in ("手順書", "名札", "本棚", "X-0105", "manual-toc"):
                self.assertNotIn(word, out)
        self.assertEqual(digest(self.root), before)

    def test_empty_repository(self):
        with tempfile.TemporaryDirectory() as t:
            code, out, err = self.cli(root=t)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("TODO の一覧がまだ無い", out)
            self.assertEqual(list(Path(t).iterdir()), [])

    def test_missing_registry_day_files_and_busy(self):
        shutil.rmtree(self.root / "Flow/202601/2026-01-14")
        code, out, _ = self.cli()
        self.assertEqual(code, 0)
        self.assertIn("今日の WillDo（まだ組んでいない）", out)
        self.assertIn("空き時間（予定が渡されていない）", out)
        self.assertIn("手順書の目次", out)

    def test_missing_parts_do_not_stop(self):
        with mock.patch.object(ci.part("adi"), "pm_ops", return_value=None), \
                mock.patch.object(ci.part("route"), "route", side_effect=ValueError("x")):
            r = self.build()
        self.assertTrue(any("AIPM の箱の期限" in m for m in r["missing"]))
        self.assertTrue(any("次の一手" in m for m in r["missing"]))
        self.assertEqual(len(r["items"]), 4)
        self.assertIn("手順書", ci.format_text(r))

    def test_broken_registry_and_layer(self):
        self.put("bad.db", "not a database" * 100)
        shutil.rmtree(self.root / self.tags)
        r = self.build(db=self.root / "bad.db")
        self.assertTrue(any(m.startswith("Registry") for m in r["missing"]))
        self.assertTrue(any("名札をつくる" in m for m in r["missing"]))

    def test_broken_config_stops_with_message(self):
        self.put(".ai-plc/config.yaml", "ppm: {todo: {path: 3}}\n")
        code, out, err = self.cli()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("ppm.todo.path", err)
        self.assertEqual(self.cli("--date", "1/14")[0], 2)


class FactsTests(Base):
    def test_item_facts(self):
        r = self.build(work="09:30-14:00", busy=["10:30-10:45"])
        toc = self.item(r, "手順書")
        self.assertEqual((toc["group"], toc["deadline"], toc["days_left"], toc["open_tasks"], toc["owner_open_tasks"]),
                         ("主軸", "2026-01-15", 1, 2, 1))
        self.assertEqual((toc["next"]["kind"], toc["next"]["task_name"], toc["next"]["yours"]), ("start", "章の案を並べる", True))
        self.assertEqual(toc["next"]["prompt"], f"/04-operation を実行してください / Layer: {self.toc} / Task: T001")
        self.assertEqual(self.item(r, "名札")["next"]["kind"], "done")
        self.assertIsNone(self.item(r, "掲示板")["layer"])
        self.assertEqual(r["free_minutes"], 255)
        self.assertEqual(r["willdo_undone"], ["名札をつくる", "議事録をまとめる", "A → B の順に試す"])
        self.assertEqual(len(r["urgent_undone"]), 1)
        self.assertEqual(r["waiting"], {"stale": 0, "ask": 1, "questions": 1})

    def test_configured_places_and_headings(self):
        self.put(".ai-plc/config.yaml", "ppm:\n  todo:\n    path: lists/t.md\n    inflight_sections: [Doing, Home]\n    work_subgroups: []\n"
                                        "    private_sections: [Home]\n    waiting_section: null\n  day_dir: days/{YYYY-MM-DD}\n")
        self.put("lists/t.md", f"## Doing\n\n- [ ] 会議室の案内\n\n## Home\n\n- [ ] 棚\n  <!-- layer: {self.shelf} -->\n")
        self.put("days/2026-01-14/will_do.md", "# WillDo 2026-01-14\n\n## 1. First Task\n- [ ] 別の置き場の行 :10\n")
        r = self.build()
        self.assertEqual([(i["title"], i["group"]) for i in r["items"]], [("会議室の案内", "仕事"), ("棚", "私生活")])
        self.assertEqual(r["willdo_undone"], ["別の置き場の行"])
        self.assertNotIn("秘密", json.dumps(r, ensure_ascii=False))

    def test_missing_heading_is_told(self):
        self.put("todo/todo.md", "## べつの見出し\n\n- [ ] 行\n")
        r = self.build()
        self.assertEqual(r["items"], [])
        self.assertTrue(any("進行中の節の見出しが無い" in m for m in r["missing"]))

    def test_next_step_kinds(self):
        rec = task("T9", "毎週の集計", recurrence="weekly")
        done = task("T1", "済み", status="completed")
        cases = [("active", [done, rec], "running"), ("active", [done], "done"), ("paused", [task("T1", "x")], "paused"),
                 ("deferred", [task("T1", "x")], "paused"), ("blocked", [task("T1", "x")], "hold"),
                 ("active", [task("T1", "x", status="blocked")], "hold"),
                 ("active", [task("T1", "x", scheduled_for="2026-02-01")], "hold"),
                 ("planned", [task("T1", "x")], "confirm"), ("planned", [done], "done"),
                 ("planned", [task("T1", "x", status="blocked")], "hold"),
                 ("completed", [done], "closed"), ("cancelled", [done], "closed")]
        for status, tasks, want in cases:
            self.layer(self.toc, "X-0105", tasks, status=status)
            nxt = ci.next_step(self.toc, self.root / self.toc, self.root, TODAY, tasks, None)
            self.assertEqual(nxt["kind"], want, (status, tasks))
            text = ci._next_text(nxt)
            for word in ("paused", "deferred", "blocked", "planned", "02-inception"):
                self.assertNotIn(word, text)
        self.layer(self.toc, "X-0105", [], workflow_depth="standard")
        nxt = ci.next_step(self.toc, self.root / self.toc, self.root, TODAY, [], None)
        self.assertEqual(nxt["prompt"], f"/02-inception を実行してください / Layer: {self.toc}")
        self.assertEqual(ci._next_text(nxt), "次は作業の分解から")

    def test_closed_case(self):
        self.layer(self.tags, "X-0106", [task("T1", "残り", due="2026-01-15")], status="completed")
        r = self.build()
        self.assertEqual((self.item(r, "名札")["closed"], self.item(r, "名札")["due_soon"]), (True, []))
        self.assertIn("案件はもう閉じている：名札をつくる", ci.format_text(r))

    def test_children_due_soon_and_scheduled(self):
        sub = f"{self.toc}/sublayers/SG1"
        self.layer(self.toc, "X-0105", [task("T001", "近い", priority="P0", due="2026-01-20"), task("T002", "遠い", due="2026-02-20"),
                                        task("T003", "低い", priority="P2", due="2026-01-15")],
                   [{"id": "SG1", "path": "sublayers/SG1", "status": "active"}, {"id": "SG2", "path": self.tags, "status": "active"},
                    {"id": "SG3", "path": "sublayers/SG3", "status": "completed"}, {"id": "SG4", "path": "../../../../..", "status": "active"}])
        self.layer(sub, "X-0105-SG1", [task("T001", "子の作業", due_date="2026-01-13", status="blocked"),
                                       task("T002", "子の時期", scheduled_for="2026-W03")])
        self.layer(self.tags, "X-0106", [task("T001", "紙を選ぶ", due="2026-01-14")])
        r = self.build()
        self.assertEqual([(d["name"], d["days_left"], d["child"]) for d in self.item(r, "手順書")["due_soon"]],
                         [("子の作業", -1, True), ("近い", 6, False)])
        self.assertEqual([d["name"] for d in self.item(r, "名札")["due_soon"]], ["紙を選ぶ"])  # 自分の行がある子は自分の行で
        text = ci.format_text(r)
        self.assertIn("  - 期限の近いタスク（子の案件）：「子の作業」（P1・1/13（火）・1日過ぎた・止まっている）", text)
        self.assertIn("手順書の目次を決める（1/15 まで）（子の案件）：「子の時期」（1/12（月）・時期を過ぎている）", text)

    def test_text_is_plain_and_sorted(self):
        text = ci.format_text(self.build(work="09:30-14:00", busy=["10:30-10:45"]))
        self.assertIn("今日の空き時間はおよそ 255分。", text)
        self.assertIn("期限 1/15（木）（あと1日）", text)
        self.assertLess(text.index("手順書の目次を決める（1/15"), text.index("- 本棚を片づける"))
        for word in ("傘", "X-01", "Flow/", "scope", "None"):
            self.assertNotIn(word, text)


class PrivateTests(Base):
    def test_only_title_is_shown(self):
        r = self.build()
        shelf = self.item(r, "本棚")
        self.assertEqual((shelf["private"], shelf["layer"], shelf["next"]["prompt"], shelf["next"]["task_name"]), (True, None, None, ""))
        self.assertEqual((len(shelf["due_soon"]), len(r["scheduled"])), (1, 1))
        text = ci.format_text(r)
        self.assertIn("期限の近いタスク：（私生活のため名前は出さない）", text)
        self.assertIn("- 本棚を片づける：（私生活のため名前は出さない）", text)
        for word in ("秘密", "bookshelf", "X-0107"):
            self.assertNotIn(word, text + json.dumps(r, ensure_ascii=False))
        shown = self.build(show_private=True)
        self.assertIn(self.shelf, self.item(shown, "本棚")["next"]["prompt"])
        self.assertNotIn("秘密", json.dumps(shown, ensure_ascii=False))

    def test_children_and_done_rows_are_hidden(self):
        """私生活の案件の子と、私生活の節の完了の行の案件は、仕事の案件の子として読まれても伏せる"""
        photos = "Flow/202601/2026-01-08/photos"
        self.layer(photos, "X-0108", [task("T1", "秘密の一枚", due="2026-01-15")])
        self.layer(self.toc, "X-0105", [], [{"id": "a", "path": photos, "status": "active"}])
        sub = f"{self.shelf}/sublayers/SG1"
        self.layer(self.shelf, "X-0107", [], [{"id": "b", "path": "sublayers/SG1", "status": "active"}])
        self.layer(sub, "X-0107-SG1", [task("T1", "秘密の板", due="2026-01-15", scheduled_for="2026-01-14")])
        r = self.build()
        self.assertEqual([len(self.item(r, w)["due_soon"]) for w in ("手順書", "本棚")], [1, 1])
        for word in ("秘密", "photos", "SG1"):
            self.assertNotIn(word, ci.format_text(r) + json.dumps(r, ensure_ascii=False))

    def leaks(self, *words):
        r = self.build()
        said = ci.format_text(r) + json.dumps(r, ensure_ascii=False)
        return r, [w for w in words if w in said]

    def test_affiliation_private_is_hidden_wherever_the_row_stands(self):
        """仕事の節にあっても、intent の affiliation が private の案件・その子・その下にある案件は伏せる"""
        private = {"classification": {"affiliation": "private"}}
        away = "Flow/202601/2026-01-09/away"
        self.layer(self.toc, "X-0105", [task("T1", "秘密の章", due="2026-01-15", scheduled_for="2026-01-14")],
                   [{"id": "a", "path": away, "status": "active"}, {"id": "b", "path": self.tags, "status": "active"}], **private)
        self.layer(away, "X-0109", [task("T1", "秘密の外の作業", due="2026-01-15")])
        self.layer(self.tags, "X-0106", [task("T1", "秘密の紙", due="2026-01-15")])  # 一覧に自分の行がある子
        r, leaked = self.leaks("秘密", "manual-toc", "away", "name-tags", "X-0105")
        self.assertEqual(leaked, [])
        self.assertEqual([self.item(r, w)["private"] for w in ("手順書", "名札", "掲示板")], [True, True, False])
        self.assertEqual(len(self.item(r, "手順書")["due_soon"]), 2)

        self.layer(self.toc, "X-0105", [])
        self.layer(self.tags, "X-0106", [])
        parent = "Flow/202601/2026-01-11/home"
        self.layer(parent, "X-0111", [], **private)
        self.layer(f"{parent}/sublayers/SG1", "X-0111-SG1", [task("T1", "秘密の下の作業", due="2026-01-15")])
        self.put("todo/todo.md", TODO.replace(self.tags, f"{parent}/sublayers/SG1"))
        self.assertEqual(self.leaks("秘密", "SG1")[1], [])
        self.layer(parent, "X-0111", [], classification={"affiliation": "company"})
        self.assertEqual(self.leaks("秘密")[1], ["秘密"])  # 仕事の案件は今までどおり出す

    def test_affiliation_private_child_of_a_work_case(self):
        sub = f"{self.toc}/sublayers/SG1"
        self.layer(self.toc, "X-0105", [task("T1", "章の案", due="2026-01-15")], [{"id": "a", "path": "sublayers/SG1", "status": "active"}])
        self.layer(sub, "X-0105-SG1", [task("T1", "秘密の作業", due="2026-01-15")], classification={"affiliation": "private"})
        r, leaked = self.leaks("秘密", "SG1")
        self.assertEqual((leaked, sorted(d["name"] for d in self.item(r, "手順書")["due_soon"])), ([], ["", "章の案"]))

    def test_an_unreadable_intent_is_hidden(self):
        """intent を読めず区分が分からない案件は、自分・上のフォルダ・子のどれでも伏せる側に置く"""
        sub = f"{self.toc}/sublayers/SG1"
        self.layer(self.toc, "X-0105", [task("T1", "秘密の章", due="2026-01-15")], [{"id": "a", "path": "sublayers/SG1", "status": "active"}])
        self.layer(sub, "X-0105-SG1", [task("T1", "秘密の作業", due="2026-01-15")])
        for text in ("classification: {affiliation: private\n", "- 一覧\n", ""):
            with self.subTest(text):
                self.put(f"{self.toc}/intent.yaml", text)
                r, leaked = self.leaks("秘密", "manual-toc", "SG1")
                self.assertEqual((leaked, self.item(r, "手順書")["private"]), ([], True))
        self.layer(self.toc, "X-0105", [task("T1", "章の案", due="2026-01-15")], [{"id": "a", "path": "sublayers/SG1", "status": "active"}])
        self.put(f"{sub}/intent.yaml", "a: [\n")
        r, leaked = self.leaks("秘密", "SG1")
        self.assertEqual((leaked, self.item(r, "手順書")["private"]), ([], False))
        (self.root / self.toc / "intent.yaml").write_bytes("scope_name: 目次".encode("shift_jis"))
        self.assertEqual(self.leaks("章の案")[1], [])

    def test_a_link_or_another_spelling_of_a_private_layer_is_hidden(self):
        """sublayers が、私生活の Layer をリンクや大文字違いのパスで指しても伏せる"""
        self.layer(self.shelf, "X-0107", [task("T1", "秘密の寸法を測る", due="2026-01-15")])
        link = self.root / "Flow/202601/2026-01-06/alias"
        link.symlink_to(self.root / self.shelf, target_is_directory=True)
        upper = self.shelf.replace("bookshelf", "BookShelf")
        for path in ["Flow/202601/2026-01-06/alias"] + ([upper] if (self.root / upper).is_dir() else []):
            self.layer(self.toc, "X-0105", [], [{"id": "a", "path": path, "status": "active"}])
            r, leaked = self.leaks("秘密", "alias", "BookShelf")
            self.assertEqual((leaked, len(self.item(r, "手順書")["due_soon"])), ([], 1), path)

    def test_day_rows_of_private_cases_become_a_count(self):
        self.layer("Flow/202601/2026-01-08/photos", "X-0108", [task("T1", "台紙")])
        self.put("Flow/202601/2026-01-14/will_do.md", WILLDO.replace("- [ ] 名札をつくる :30", """- [ ] 名札をつくる :30
- [ ] 秘密の寸法を測る :20
- [ ] 本棚を片づける：板を外す :20
- [ ] X-0107 の続き :10
- [ ] 台紙 :10
- [ ] 台紙の見本を取引先に送る :10"""))
        self.put("Flow/202601/2026-01-14/task_diary.md", DIARY.replace("## 予定タスク", "- [ ] 写真を選ぶ\n\n## 予定タスク"))
        r, leaked = self.leaks("秘密", "板を外す", "X-0107", "写真を選ぶ")
        self.assertEqual(leaked, [])
        self.assertEqual(r["willdo_undone"], ["名札をつくる", "台紙の見本を取引先に送る", "議事録をまとめる", "A → B の順に試す"])
        self.assertEqual((r["willdo_private"], len(r["urgent_undone"]), r["urgent_private"]), (4, 1, 1))
        self.assertIn("今日の WillDo で終わっていない行が 8件ある：", ci.format_text(r))
        self.assertIn("／ほかに私生活の行 4件", ci.format_text(r))

    def test_aipm_items_become_a_count(self):
        due = [{"scope": "X-0107", "layer": self.shelf, "candidates": [{"reason": "期限", "items": [{"id": "I1", "question": "秘密の論点"}]}]},
               {"scope": "X-0105", "layer": self.toc, "candidates": [{"reason": "期限", "items": [{"id": "D1", "title": "章の数"}]}]}]
        with mock.patch.object(ci.part("adi"), "due_items", return_value=(due, ["X-9"])):
            r = self.build()
        self.assertEqual([(a["parent_title"], a.get("count")) for a in r["aipm_due"]],
                         [("本棚を片づける", 1), ("手順書の目次を決める（1/15 まで）", None)])
        self.assertNotIn("秘密", json.dumps(r, ensure_ascii=False))
        self.assertIn("期限を過ぎた ToDo が 2件ある", ci.format_text(r))
        self.assertIn("AIPM の箱 1件", r["missing"])


class CliTests(Base):
    def test_read_only(self):
        before = digest(self.root)
        code, out, _ = self.cli("--json", "--no-busy")
        self.assertEqual((code, json.loads(out)["free_minutes"]), (0, 540))
        self.assertEqual(self.cli("--now", "13:00", "--no-busy")[0], 0)
        self.assertEqual(digest(self.root), before)

    def test_installed_layout(self):
        core = SKILL.parents[1]
        ignore = shutil.ignore_patterns("tests", "__pycache__")
        for name in ("ai-plc", "aipm-guided", "ppm", "ppm-audit", "ppm-consult", "ppm-inflight", "ppm-plan", "ppm-status", "ppm-todo"):
            shutil.copytree(core / "skills" / name, self.root / ".claude/skills" / name, ignore=ignore)
        (self.root / ".claude/db").mkdir()
        shutil.copy(core / "db/aiplc_paths.py", self.root / ".claude/db/")
        con = sqlite3.connect(self.root / ".claude/db/ai_plc.db")
        con.execute("CREATE TABLE projects (scope_id TEXT, status TEXT)")
        con.close()
        env = {k: v for k, v in os.environ.items() if not k.startswith("AIPLC_")}
        p = subprocess.run([sys.executable, "-B", str(self.root / ".claude/skills/ppm-consult/consult_inputs.py"), "--json",
                            "--no-busy", "--date", TODAY.isoformat()], cwd=self.root, capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        r = json.loads(p.stdout)
        self.assertEqual((len(r["items"]), r["missing"]), (4, []))


if __name__ == "__main__":
    unittest.main()
