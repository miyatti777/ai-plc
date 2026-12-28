"""「決めること」の画面のテスト。会話も本物の記録も使わない。

    python3 -m unittest discover -s experimental/decision-inbox/tests      # AI-PLC のリポジトリの checkout で
"""
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parents[1]
HOOK = TOOL / "inbox.py"
CORE = next((p for p in (TOOL.parents[1] / "core", TOOL.parents[1]) if (p / "skills/ppm-todo/todo_waiting.py").is_file()), None)
sys.path.insert(0, str(TOOL))
import cases  # noqa: E402
import inbox  # noqa: E402
import server  # noqa: E402

PATHS = next((p for p in (TOOL.parents[1] / "core/db/aiplc_paths.py", TOOL.parent / "aiplc_paths.py") if p.is_file()), None)

Q = [{"question": "色は？", "header": "色", "multiSelect": False, "options": [{"label": "赤", "description": "暖かい"}, {"label": "青", "description": "涼しい"}]}]

PROCS = []


def event(name, qid="toolu_1", session="s1", questions=Q, **more):
    e = {"hook_event_name": name, "session_id": session, "cwd": "/x", "tool_name": "AskUserQuestion", "tool_input": {"questions": questions}, **more}
    if name in ("PreToolUse", "PostToolUse"):
        e["tool_use_id"] = qid
    return json.dumps(e)


def hook(text):
    p = subprocess.run([sys.executable, "-B", str(HOOK), "hook"], input=text, capture_output=True, text=True, timeout=20)
    assert p.returncode == 0 and not p.stderr
    return p.stdout


def waiter(**kw):
    p = subprocess.Popen([sys.executable, "-B", str(HOOK), "hook"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    p.stdin.write(event("PermissionRequest", **kw))
    p.stdin.close()
    PROCS.append(p)
    return p


def until(fn):
    for _ in range(100):
        if fn():
            return True
        time.sleep(0.05)
    return False


def ask(**kw):
    hook(event("PreToolUse", **kw))
    p = waiter(**{k: v for k, v in kw.items() if k != "qid"})
    assert until(lambda: inbox.waiting(kw.get("qid", "toolu_1")))
    return p


class DecisionInboxTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name).resolve()
        for m in (mock.patch.dict(os.environ, {"AIPLC_INBOX_STATE": str(self.dir / "state"), "CLAUDE_PID": "", "CLAUDE_CODE_ENTRYPOINT": "cli"}), mock.patch.object(server, "ROOT", self.dir)):
            m.start()
            self.addCleanup(m.stop)

    def tearDown(self):
        while PROCS:
            p = PROCS.pop()
            p.kill()
            p.wait()
            p.stdout.close()

    def test_answer_reaches_the_conversation_and_stays_in_history(self):
        p = ask()
        assert inbox.answer("toolu_1", {"色は？": "赤"})[0]
        out = json.loads(p.stdout.read())["hookSpecificOutput"]["decision"]
        assert out["behavior"] == "allow" and out["updatedInput"] == {"questions": Q, "answers": {"色は？": "赤"}}
        assert inbox.status("toolu_1")["state"] == "sent"
        hook(event("PostToolUse", tool_response={"questions": Q, "answers": {"色は？": "赤"}}))
        v = server.view()
        assert not v["waiting"] and v["history"][0]["state"] == "done" and v["history"][0]["decision"]["via"] == "screen"

    def test_conversation_first_closes_question_and_ends_waiter(self):
        p = ask()
        hook(event("PostToolUse", tool_response={"answers": {"色は？": "青"}}))
        assert p.wait(timeout=5) == 0 and p.stdout.read() == ""
        assert not inbox.answer("toolu_1", {"色は？": "赤"})[0]
        assert server.view()["history"][0]["decision"]["via"] == "conversation"

    def test_only_one_of_simultaneous_answers_counts(self):
        p = ask()
        got = []
        ts = [threading.Thread(target=lambda v=v: got.append(inbox.answer("toolu_1", {"色は？": v})[0])) for v in ["赤", "青"] * 20]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert got.count(True) == 1
        p.wait(timeout=5)

    def test_same_question_in_two_conversations_is_not_mixed(self):
        a, b = ask(qid="toolu_a", session="s1"), ask(qid="toolu_b", session="s2")
        inbox.answer("toolu_a", {"色は？": "赤"})
        assert a.wait(timeout=5) == 0 and b.poll() is None and inbox.status("toolu_b")["state"] == "open"
        inbox.answer("toolu_b", {"色は？": "青"})
        assert '"青"' in b.stdout.read()

    def test_next_question_closes_the_old_one(self):
        p = ask()
        q2 = ask(qid="toolu_2", questions=[dict(Q[0], question="形は？")])
        assert inbox.status("toolu_1")["state"] == inbox.status("toolu_2")["state"] == "open"  # 並んで出た2つは、どちらも待つ
        p.kill()
        p.wait()
        with mock.patch.object(inbox, "TOGETHER", 0):
            inbox.register(json.loads(event("PreToolUse", qid="toolu_3")), "toolu_3")  # 中断した質問は、次の質問で閉じる
        assert inbox.status("toolu_1")["state"] == "withdrawn" and not inbox.answer("toolu_1", {"色は？": "赤"})[0]
        inbox.answer("toolu_2", {"形は？": "赤"})
        q2.wait(timeout=5)

    def test_dead_waiter_is_visible_refused_and_can_be_hidden(self):
        p = ask()
        assert not inbox.hide("toolu_1")[0]
        p.kill()
        p.wait()
        assert server.view()["waiting"][0]["state"] == "unreachable" and not inbox.answer("toolu_1", {"色は？": "赤"})[0]
        assert inbox.hide("toolu_1")[0] and not server.view()["waiting"]

    def test_moving_on_closes_only_that_conversation(self):
        hook(event("PreToolUse"))
        hook(event("PreToolUse", qid="toolu_b", session="s2"))
        hook(json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}))
        assert [q["id"] for q in server.view()["waiting"]] == ["toolu_b"]

    def test_risky_question_is_answered_in_conversation(self):
        for n, word in enumerate(["Slack に送信してよいですか？", "mainにpushしますか？", "PRをmergeしますか？", "本番へdeployする？", "deletedにしますか？", "振り込みますか？", "料金を払いますか？", "記事を配信しますか？", "paymentに進みますか？", "droppedにしますか？", "main に push しますか？", "公開しますか？", "3件を削除しますか？", "送金しますか？"]):
            q = [dict(Q[0], question=word)]
            hook(event("PreToolUse", qid=f"toolu_{n}", session=f"s{n}", questions=q))
            assert hook(event("PermissionRequest", session=f"s{n}", questions=q)) == ""
            assert inbox.status(f"toolu_{n}")["state"] == "conversation_only" and not inbox.answer(f"toolu_{n}", {word: "赤"})[0]

    def test_more_risky_words_are_caught(self):
        for text in ("本番に反映しますか？", "main に入れますか？", "ここまでを commit しますか？", "committed にしますか？", "先方に連絡しますか？", "案内を届けますか？", "全員に流しますか？",
                     "一覧に書き込みますか？", "SNS にポストしますか？", "ツイートしますか？", "リンクをシェアしますか？", "古い行を除去しますか？", "名前を取り除きますか？",
                     "フォルダを空にしますか？", "予定を取り消しますか？", "会員をやめて退会しますか？", "表を truncate しますか？", "wipe しますか？", "鍵を revoke しますか？",
                     "git clean を実行しますか？", "先に入金しますか？", "残高にチャージしますか？", "寄付しますか？", "1,200円の用紙にしますか？", "３万円の案にしますか？", "$20 の案にしますか？",
                     "¥500 でよいですか？", "有料プランにしますか？", "講座に申し込みますか？", "公募に応募しますか？", "棚を出品しますか？", "transfer しますか？", "transferred にしますか？",
                     "charge しますか？", "payout に進みますか？", "ルールを変えますか？", "設定を変更しますか？", "変更後の設定を使いますか？", "道具をインストールしますか？", "install しますか？",
                     "ｐｕｓｈ しますか？", "ＤＥＬＥＴＥ しますか？", "ﾒｰﾙ で知らせますか？",
                     "サイトに載せますか？", "先方に伝えますか？", "資料を渡しますか？", "ここまでを反映しますか？", "古い棚を廃棄しますか？", "看板を撤去しますか？", "棚を売却しますか？",
                     "前の版に巻き戻しますか？", "会員登録しますか？", "reply しますか？", "replied にしますか？", "notify しますか？", "ship しますか？", "shipped にしますか？",
                     "production に入れますか？", "public にしますか？", "migrate しますか？", "migration を始めますか？",
                     "3万の案にしますか？", "5千万の案にしますか？", "10万人民元の案にしますか？", "1万件を3万円で頼みますか？"):
            with self.subTest(text=text):
                self.assertTrue(inbox.sensitive([{"question": text, "options": []}]))

    def test_plain_questions_can_be_answered_on_the_screen(self):
        for text in ("名札の色はどちらにしますか？", "目次は章ごとにしますか？", "3つの案のうち、どれで進めますか？", "見出しは 20 字にしますか？", "作業の流れは図にしますか？", "アンケートの設問は5問でよいですか？",
                     "installer の図と charger の写真のどちらを先に見せますか？", "mainly 文章でよいですか？",
                     "データは1万件で試しますか？", "対象は 2 万人としますか？", "表は10万行までにしますか？", "本文は1万字にしますか？", "本文は1万文字にしますか？", "republic と shipyard のどちらを見出しにしますか？"):
            with self.subTest(text=text):
                self.assertIsNone(inbox.sensitive([{"question": text, "options": []}]))

    def test_words_that_are_plain_in_context_do_not_stop_a_question(self):
        for text in ("読者に何を伝えたいですか", "この章でいちばん伝えたいことはどれですか？", "伝え方はどちらにしますか？", "登録順に並べますか", "登録日の新しい順に並べますか？", "登録済みの名札を先に見せますか？",
                     "橋渡しの章を入れますか", "全体を見渡せる図にしますか？", "意見を反映した案Bでよいですか", "指摘を反映した目次でよいですか？", "コメントを反映した版と元の版のどちらにしますか？",
                     "データは10万回で試しますか", "くり返しは 1 万 回でよいですか？", "試すのは10万回までにしますか？", "登録済みの名札は五十音順に並べますか？", "登録日は表の左に見せますか？",
                     "意見を反映した案Bと案Cのどちらがよいですか？", "指摘を反映した図は色つきでよいですか？", "登録済みの名札は1つの表にまとめますか？", "登録順に見出しを並べますか？", "10万回で試して見出しごとに比べますか？"):
            with self.subTest(text=text):
                self.assertIsNone(inbox.sensitive([{"question": text, "options": []}]))

    def test_the_same_words_still_stop_a_question_that_acts(self):
        for text in ("先方に何を伝えたいですか？", "お客さんに伝えますか？", "チームに伝えたいことをまとめて話しますか？", "伝えたいことを先方に話しますか？", "この内容を伝えますか？", "何を伝えますか？", "明日までに伝えてよいですか？",
                     "橋渡しの資料を渡しますか？", "名簿を渡してよいですか？", "先方への橋渡しをしますか？", "橋渡ししますか？", "登録しますか？", "登録済みにしますか？", "登録済みの人を外しますか？", "登録順に登録しますか？", "名簿の登録を進めますか？",
                     "意見を反映しますか？", "意見を反映したいですか？", "意見を反映したらサイトに出しますか？", "意見を反映した案をサイトに出しますか？", "指摘を反映した版に差し替えますか？", "ここまでを反映した案でよいですか？", "反映した版でよいですか？",
                     "登録済みのデータをクリアしますか", "登録済みのアカウントを停止しますか", "登録済みの通し番号をリセットしますか？", "登録済みの名札を止めますか？", "登録済みの名札をやめますか？", "登録済みの名札をなくしますか？",
                     "登録済みの名札を別の表に移しますか？", "登録済みの内容で確定しますか？", "登録済みの内容を更新しますか？", "登録済みの名札を配りますか？", "登録日を修正しますか", "登録日を今日に訂正しますか？", "登録順を改めますか？",
                     "要望を反映した版を適用しますか", "意見を反映した案で確定しますか？", "意見を反映した案に決定しますか？", "意見を反映した案を先方に見せますか", "指摘を反映した表をお客さんに見せてよいですか？",
                     "意見を反映した図を貼り出しますか？", "指摘を反映した版に切り替えますか？", "コメントを反映した版を印刷して配りますか？", "意見を反映した版で前の版を無くしますか？",
                     "APIを10万回呼びますか", "10万回呼び出しますか？", "10万回実行しますか？", "10万回アクセスしますか？", "10万回のくり返しを止めますか？", "10万回に変えますか？",
                     "10万の案にしますか？", "10万回を3万で頼みますか？", "10万回線の案にしますか？", "10万回分にしますか？", "2億の案にしますか？"):
            with self.subTest(text=text):
                self.assertTrue(inbox.sensitive([{"question": text, "options": []}]))

    def test_more_ways_to_act_on_what_is_registered_or_reflected(self):
        for act in ("変更しますか？", "書き換えますか？", "中断しますか？", "ストップしますか？", "オフにしますか？", "失効させますか？", "処分しますか？", "戻しますか？", "元に戻しますか？", "復元しますか？",
                    "取り下げますか？", "非表示にしますか？", "発注しますか？", "発表しますか？", "開示しますか？", "先方に見てもらいますか？", "お客さんに見ていただきますか？", "部長に示しますか？", "ストップする？", "ｵﾌ にしますか？"):
            for head in ("登録済みの名札を", "登録日を", "意見を反映した案を", "指摘を反映した版を"):
                with self.subTest(text=head + act):
                    self.assertTrue(inbox.sensitive([{"question": head + act, "options": []}]))
        for text in ("登録済みの名札をオフィスの棚の順に並べますか？", "登録日の新しい順に表示しますか？", "意見を反映した案Bの表示は横長でよいですか？"):
            with self.subTest(text=text):
                self.assertIsNone(inbox.sensitive([{"question": text, "options": []}]))

    def test_an_action_written_in_the_options_also_stops_the_question(self):
        def ask_with(question, *options, **more):
            return inbox.sensitive([dict({"question": question, "options": [o if isinstance(o, dict) else {"label": o} for o in options]}, **more)])
        for question, options in (("登録済みの名札をどうしますか？", ("停止する", "そのまま")), ("登録済みの名札をどうしますか？", ("そのまま", "書き換える")), ("意見を反映した案をどうしますか？", ("先方に見てもらう", "まだ置いておく")),
                                  ("意見を反映した案は誰に見せますか？", ("部長", "まだ誰にも")), ("登録済みの担当の名札は、五十音の順に上から横へ並べた形で見せますか？", ("部長に見せる", "あとで")), ("登録済みの名札をどうしますか？", ({"label": "A", "description": "古い分を中断する"}, "B")),
                                  ("登録済みの名札をどうしますか？", ({"label": "A", "description": "x", "preview": "名札を元に戻す"}, "B")), ("試す回数は10万回です。どうしますか？", ("今すぐ走らせる", "あとで考える")),
                                  ("登録済みの名札があります。\nこれを変更しますか？", ()), ("どれにしますか？", ("登録済みの名札", "止める"))):
            with self.subTest(question=question, options=options):
                self.assertTrue(ask_with(question, *options))
        self.assertTrue(ask_with("どうしますか？", "停止する", header="登録済みの名札"))
        for question in ("停止する名札はどれですか？登録済みの中から選んでください", "どれを変更しますか（登録済みの名札）",
                         "取り下げるのはどれですか。意見を反映した案は2つあります", "発表する案はどれですか。指摘を反映した版から選んでください",
                         "部長に見せるのはどれですか。登録済みの名札から選んでください"):   # 動作が言葉より前にある形
            with self.subTest(question=question):
                self.assertTrue(ask_with(question, "名札A", "名札B"))
        for question in ("先方には、意見を反映した案のうち見出しの短いものだけを見せますか？", "部長と課長には来週の定例の打ち合わせの場で、意見を反映した案を見せますか？",
                         "お客さんには、登録済みの名札のうち色のついたものを先に見せますか？", "意見を反映した案は、来週の部長との定例の打ち合わせの場でそのまま見せますか？",
                         "見せるのは意見を反映した案のうち見出しの短いものにして、相手は部長でよいですか？"):   # 相手と「見せ」が同じ行で離れている形
            with self.subTest(question=question):
                self.assertTrue(ask_with(question, "はい", "いいえ"))
        self.assertTrue(inbox.sensitive([{"question": "どうしますか？", "options": [{"label": "停止する"}]}], {"title": "登録済みの名札"}))
        for question, options in (("登録済みの名札を先に見せますか？", ("先に見せる", "あとに見せる")), ("登録順に並べますか", ("登録順", "五十音順")), ("意見を反映した案Bでよいですか", ("はい", "案Cがよい")),
                                  ("データは10万回で試しますか", ("10万回", "1万回")), ("登録済みの見出しを並べますか", ({"label": "並べる", "description": "五十音の順になる"}, "並べない")),
                                  ("名札の案をどうしますか？", ("変更する", "そのまま"))):   # 登録・反映の言葉が無い質問は、今までどおり
            with self.subTest(question=question, options=options):
                self.assertIsNone(ask_with(question, *options))
        q = [{"question": "登録済みの名札をどうしますか？", "header": "名札", "multiSelect": False, "options": [{"label": "停止する", "description": "x"}, {"label": "そのまま", "description": "y"}]}]
        hook(event("PreToolUse", questions=q))
        assert hook(event("PermissionRequest", questions=q)) == "" and inbox.status("toolu_1")["state"] == "conversation_only"

    def test_named_place_is_also_divided_by_project(self):
        seen = set()
        for name in ("a/x", "b/x"):
            with mock.patch.object(inbox, "ROOT", self.dir / name):
                seen.add(inbox.state_dir())
        assert len(seen) == 2 and all(p.parent == self.dir / "state" for p in seen)

    def test_runs_without_a_person_do_not_wait(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}):
            hook(event("PreToolUse"))
            assert hook(event("PermissionRequest")) == ""
        assert not server.view()["waiting"]

    def test_finished_questions_are_not_read_again(self):
        ask()
        inbox.answer("toolu_1", {"色は？": "赤"})
        hook(event("PostToolUse", tool_response={"answers": {"色は？": "赤"}}))
        first = server.view()
        with mock.patch.object(inbox, "_status", side_effect=AssertionError("読み直した")):
            assert server.view()["history"] == first["history"] and first["history"][0]["state"] == "done"

    def test_overridden_answer_is_recorded_as_such(self):
        ask()
        inbox.answer("toolu_1", {"色は？": "赤"})
        hook(event("PostToolUse", tool_response={"answers": {"色は？": "青"}}))
        h = server.view()["history"][0]
        assert h["state"] == "overridden" and h["received"]["answers"] == {"色は？": "青"}

    def test_incomplete_or_unknown_answers_are_refused(self):
        p = ask()
        for bad in ({}, {"色は？": " "}, {"別": "赤"}, None, {"色は？": 1}, {"色は？": "x" * 4001}):
            assert not inbox.answer("toolu_1", bad)[0]
        assert not inbox.answer("../toolu_1", {"色は？": "赤"})[0]
        p.kill()

    def test_two_questions_registered_together_are_both_listed(self):
        hook(event("PreToolUse"))
        hook(event("PreToolUse", qid="toolu_2", questions=[dict(Q[0], question="形は？")]))
        assert len(server.view()["waiting"]) == 2

    def test_automatic_messages_do_not_close_questions(self):
        hook(event("PreToolUse"))
        for text in ('Another Claude session sent a message:\n<cross-session-message from="x">a</cross-session-message>',
                     "[SYSTEM NOTIFICATION - NOT USER INPUT]\n<task-notification>a</task-notification>"):
            inbox.note("s1", {"title": "前の用件"})
            hook(event("UserPromptSubmit", prompt=text))
            assert not list(inbox.state_dir().glob("*.note.json"))  # 次の質問に、前の用件の補足を付けない
            assert inbox.status("toolu_1")["state"] == "unreachable"
        hook(event("UserPromptSubmit", prompt="次に進めて"))
        assert inbox.status("toolu_1")["state"] == "withdrawn"

    def test_note_goes_to_the_next_question_only(self):
        assert inbox.note("s1", {"title": "色を決める", "summary": "要点", "cautions": ["注意"], "docs": ["Flow/a.md"], "case": "案件"})
        hook(event("PreToolUse", qid="toolu_b", session="s2"))
        hook(event("PreToolUse"))
        assert inbox.status("toolu_1")["cautions"] == ["注意"] and inbox.status("toolu_1")["title"] == "色を決める"
        assert inbox.status("toolu_b")["summary"] is None
        hook(event("PreToolUse", qid="toolu_3"))
        assert inbox.status("toolu_3")["summary"] is None

    def test_unused_note_is_dropped_when_the_conversation_moves_on(self):
        inbox.note("s1", {"summary": "前の用件"})
        hook(json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}))
        hook(event("PreToolUse"))
        assert inbox.status("toolu_1")["summary"] is None

    def test_note_and_preview_are_also_checked_for_risky_words(self):
        inbox.note("s1", {"cautions": ["本番に公開されます"]})
        hook(event("PreToolUse"))
        q = [dict(Q[0], options=[{"label": "A", "description": "x", "preview": "git push"}])]
        hook(event("PreToolUse", qid="toolu_b", session="s2", questions=q))
        assert inbox.status("toolu_1")["state"] == inbox.status("toolu_b")["state"] == "conversation_only"
        assert not inbox.sensitive([{"question": "sender の postage と reorder を表示しますか？", "options": []}])

    def test_answer_after_closing_still_goes_to_history(self):
        hook(event("PreToolUse"))
        assert inbox.hide("toolu_1")[0]
        hook(event("PostToolUse", tool_response={"answers": {"色は？": "青"}}))
        h = server.view()["history"][0]
        assert h["decision"]["via"] == "conversation" and h["received"]["answers"] == {"色は？": "青"}

    def test_checking_never_looks_like_a_waiter(self):
        hook(event("PreToolUse"))
        (inbox.state_dir() / "toolu_1.lock").touch()
        got = []
        ts = [threading.Thread(target=lambda: got.extend(inbox.waiting("toolu_1") for _ in range(2000))) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert not any(got)

    def test_undelivered_answer_can_be_hidden_later(self):
        p = ask()
        inbox.answer("toolu_1", {"色は？": "赤"})
        p.wait(timeout=5)
        assert not inbox.hide("toolu_1")[0]
        with mock.patch.object(inbox, "LATE", -1):
            assert inbox.hide("toolu_1")[0]
        v = server.view()
        assert not v["waiting"] and v["history"][0]["state"] == "undelivered"

    def test_broken_record_does_not_hide_the_others(self):
        for n, text in enumerate(("{}", "[]", "{", '{"session":"s1","questions":[{}],"asked_at":"x"}')):
            (inbox.state_dir() / f"bad{n}.q.json").write_text(text, encoding="utf-8")
        hook(event("PreToolUse"))
        assert [q["id"] for q in server.view()["waiting"]] == ["toolu_1"]

    def test_runs_without_an_owner_do_not_wait(self):
        for more in ({"permission_mode": "dontAsk"}, {"agent_id": "a1"}):
            hook(event("PreToolUse", **more))
            assert hook(event("PermissionRequest", **more)) == ""
        assert not server.view()["waiting"] and not server.todo_rows(self.dir)

    def test_broken_input_never_blocks_the_question(self):
        state = self.dir
        for text in ("", "{", "[]", '{"hook_event_name":"PreToolUse","tool_name":"AskUserQuestion","session_id":"s"}'):
            assert hook(text) == ""
        assert len(list((state / "state").glob("*/errors.log"))) == 1

    @unittest.skipUnless(CORE, "ppm-todo のスキルが無い")
    def test_todo_rows_are_shown_without_doubling(self):
        state = self.dir
        assert server.todo_rows(state) == []  # スキルも一覧も無い
        for name in ("ppm", "ppm-todo"):
            shutil.copytree(CORE / "skills" / name, state / ".claude/skills" / name)
        assert server.todo_rows(state) == []  # 一覧が無い
        (state / "todo").mkdir()
        row = "机の買い替え（L-0000）：どちらの机にするか（12/21 22:50 から答え待ち）"
        (state / "todo" / "todo.md").write_text(f"## 待ち／要確認\n\n- ほかの行\n- {row}\n\n## 次\n- {row}\n", encoding="utf-8")
        rows = server.todo_rows(state, datetime(2027, 1, 3))
        assert len(rows) == 1 and rows[0]["title"] == "どちらの机にするか" and rows[0]["asked_at"].startswith("2026-12-21T22:50")
        inbox.note("s1", {"todo_key": rows[0]["id"][5:]})
        hook(event("PreToolUse"))
        assert [q["id"] for q in server.view()["waiting"]] == ["toolu_1"]
        hook(json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s1"}))
        assert [q["state"] for q in server.view()["waiting"]] == ["todo"]

    def test_http_refuses_other_sites_and_serves_only_listed_docs(self):
        state = self.dir
        (state / "a.md").write_text("# 資料", encoding="utf-8")
        (state / ".env").write_text("x", encoding="utf-8")
        inbox.note("s1", {"docs": ["a.md", "../a.md", ".env", "none.md"]})
        p = ask()
        s = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        port = s.server_address[1]

        def call(method, path, body=None, **h):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, path, json.dumps(body).encode() if body is not None else None, h)
            r = c.getresponse()
            out = r.status, r.read().decode()
            c.close()
            return out
        good = {"Origin": f"http://127.0.0.1:{port}", "X-Inbox-Token": server.TOKEN}
        body = {"id": "toolu_1", "answers": {"色は？": "赤"}}
        assert call("GET", "/api/state", Host="evil.example")[0] == 403
        assert call("POST", "/api/answer", body)[0] == 403
        assert call("POST", "/api/answer", body, **dict(good, Origin="http://evil.example"))[0] == 403
        assert call("POST", "/api/answer", body, **dict(good, **{"X-Inbox-Token": "x"}))[0] == 403
        assert inbox.status("toolu_1")["state"] == "open"
        assert "session" not in json.loads(call("GET", "/api/state")[1])["waiting"][0]
        assert [call("GET", f"/doc?q=toolu_1&n={n}")[0] for n in [*range(5), "%C2%B2"]] == [200, 404, 404, 404, 404, 404]
        assert call("POST", "/api/answer", [1], **good)[0] == 400
        assert call("POST", "/api/answer", body, **good)[0] == 200 and call("POST", "/api/answer", body, **good)[0] == 409
        p.wait(timeout=5)
        s.shutdown()
        s.server_close()


class CasesOnScreenTest(unittest.TestCase):
    """成果の確認と止まった案件を、画面のプログラムを通して選ぶ"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        (root / "a.md").write_text("中身", encoding="utf-8")
        (root / "b.sh").write_text("x", encoding="utf-8")
        self.snap = {"at": "2026-12-22T10:00:00+09:00", "rest": [], "broken": 0, "problem": None, "stalled": [
            {"id": "s-0123456789ab", "kind": "stalled", "layer": "Flow/s", "case": "止まった", "scope": "L-2"}], "reviews": [
            {"id": "case-1", "kind": "review", "layer": "Flow/r", "case": "成果", "scope": "L-1", "last": "2026-12-21", "rows": [
                {"id": "r-0123456789ab", "row": "W1", "title": "表", "criteria": "", "done": "2026-12-21", "digest": "d",
                 "docs": [{"name": "a", "path": "a.md", "open": True}, {"name": "b.sh", "path": "b.sh", "open": False}]}]}]}
        snap = server.Snapshot()
        snap.data, snap.tried = self.snap, time.time()
        for p in (mock.patch.dict(os.environ, {"AIPLC_INBOX_STATE": tmp.name + "/state"}), mock.patch.object(server, "SNAP", snap), mock.patch.object(server, "ROOT", root)):
            p.start()
            self.addCleanup(p.stop)
        s = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        self.port = s.server_address[1]

    def call(self, method, path, body=None, token=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request(method, path, json.dumps(body) if body is not None else None,
                  {"Origin": f"http://127.0.0.1:{self.port}", "X-Inbox-Token": token or server.TOKEN})
        r = c.getresponse()
        return r.status, r.read().decode()

    def test_choose_undo_and_history(self):
        pick = {"picks": [{"id": "r-0123456789ab", "choice": "return", "reason": "古い", "seen": "d"}]}
        assert self.call("POST", "/api/choose", pick, token="x")[0] == 403
        assert self.call("POST", "/api/choose", {"picks": "x"})[0] == 409
        old = {"picks": [dict(pick["picks"][0], seen="前の中身")]}
        assert "変わりました" in self.call("POST", "/api/choose", old)[1]
        assert self.call("POST", "/api/choose", pick)[0] == 200 and self.call("POST", "/api/choose", pick)[0] == 409
        got = json.loads(self.call("GET", "/api/state")[1])
        row = got["board"]["reviews"][0]["rows"][0]
        assert row["last"]["state"] == "waiting" and got["history"][0]["reason"] == "古い"
        assert self.call("POST", "/api/undo", {"id": row["last"]["key"]})[0] == 200
        got = json.loads(self.call("GET", "/api/state")[1])
        assert got["history"] == [] and got["board"]["reviews"][0]["rows"][0]["last"]["state"] == "withdrawn"
        assert self.call("POST", "/api/undo", {"id": "../../x"})[0] == 409

    def test_check_of_a_former_case_is_not_used_for_another(self):
        item = "s-0123456789ab"
        assert cases.choose(self.snap, [{"id": item, "choice": "complete"}])[0]
        cases.finish(item + ".1", "confirm", "確認した", check={}, criteria=[])
        assert cases.board(self.snap)["stalled"][0]["last"]["state"] == "confirm"
        self.snap["stalled"][0]["scope"] = "L-3"  # 同じフォルダに、別の案件ができた
        assert cases.board(self.snap)["stalled"][0]["last"] is None
        assert not cases.choose(self.snap, [{"id": item, "choice": "close"}])[0]
        assert cases.choose(self.snap, [{"id": item, "choice": "keep"}])[0] and cases.latest()[item]["n"] == 2

    def test_reflected_ones_disappear_until_the_next_look(self):
        assert cases.choose(self.snap, [{"id": "s-0123456789ab", "choice": "keep"}])[0]
        cases.finish("s-0123456789ab.1", "applied", "済み")
        got = json.loads(self.call("GET", "/api/state")[1])
        assert got["board"]["stalled"] == [] and got["history"][0]["message"] == "済み"

    def test_page_and_its_parts_are_served(self):
        code, page = self.call("GET", "/")
        assert code == 200 and server.TOKEN in page and 'id="stage"' in page
        for name in re.findall(r'(?:src|href)="(app\.\w+)"', page):
            assert self.call("GET", "/" + name)[0] == 200, name
        assert self.call("GET", "/server.py")[0] == 404

    def test_only_listed_files_open(self):
        assert [self.call("GET", f"/doc?q=r-0123456789ab&n={n}")[0] for n in range(3)] == [200, 404, 404]
        assert self.call("GET", "/doc?q=s-0123456789ab&n=0")[0] == 404

    @unittest.skipUnless(sys.platform == "darwin" and PATHS, "macOS 標準の Python で確かめる")
    def test_wal_db_without_shm_is_read(self):
        """-shm の無い WAL の DB でも、macOS 標準の Python で止まった案件を調べられる"""
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tool = root / ".claude/skills/ppm-audit/close_candidates.py"
            tool.parent.mkdir(parents=True)
            (root / ".claude/db").mkdir()
            db = root / "x.db"
            shutil.copy(PATHS, root / ".claude/db/aiplc_paths.py")
            tool.write_text("import sqlite3, json\nsqlite3.connect('file:%s?mode=ro', uri=True).execute('select * from t')\nprint(json.dumps({'items': []}))\n" % db, encoding="utf-8")
            conn = sqlite3.connect(str(db))
            conn.execute("pragma journal_mode=wal")
            conn.execute("create table t(a)")
            conn.commit()
            conn.close()
            for x in ("-shm", "-wal"):
                if Path(str(db) + x).exists():
                    os.unlink(str(db) + x)
            code = "import sys; sys.path[:0] = %r; import cases, pathlib; print(cases.stalled(pathlib.Path(%r)))" % ([str(TOOL)], str(root))
            p = subprocess.run(["/usr/bin/python3", "-B", "-c", code], capture_output=True, text=True, env=dict(os.environ, AIPLC_DB=str(db)))
            assert p.stdout.strip() == "[]", p.stderr

    def test_remaining_work_and_children_are_named(self):
        import cases
        with tempfile.TemporaryDirectory() as d:
            root, kid = Path(d), Path(d) / "F/sublayers/a"
            kid.mkdir(parents=True)
            (root / "F/backlog.yaml").write_text("""sublayers:
- {id: L-1-SG1, name: 下のA}
- {id: L-1-SG2, name: 下のB, goal: 紹介する}
tasks:
- {id: T1, name: 済んだ, status: completed}
- {id: T2, name: やめた, status: cancelled}
- {id: T3, name: 止まった, status: blocked, blocked_reason: 返事待ち}
- {id: T4, name: 毎週, status: pending, recurrence: weekly}
""", encoding="utf-8")
            (kid / "intent.yaml").write_text("scope_id: L-1-SG1\nscope_name: a\ndisplay_name: 下の案件\n", encoding="utf-8")
            (kid / "backlog.yaml").write_text("tasks:\n- {id: T1, name: 残り, status: pending}\n", encoding="utf-8")
            r = {"layer": "F", "open": ["止まった"], "open_children": ["L-1-SG1", "L-1-SG2", "L-1-SG3"]}
            got = cases.remaining(root, r)
            assert got["left"] == [{"name": "止まった", "state": "blocked", "why": "返事待ち"}]
            assert got["done"] == ["済んだ", "やめた（取りやめ）"]
            assert [(c["name"], c["goal"], c["left"] and len(c["left"])) for c in got["children"]] == [
                ("下の案件", "", 1), ("下のB", "紹介する", None), ("L-1-SG3", "", None)]
            assert not got["children"][0]["unread"]
            (kid / "backlog.yaml").write_text("tasks: [", encoding="utf-8")
            assert cases.remaining(root, r)["children"][0]["unread"]
            (root / "F/backlog.yaml").write_text("tasks: [", encoding="utf-8")
            assert [t["name"] for t in cases.remaining(root, r)["left"]] == ["止まった"]

    def test_state_answers_before_the_first_look_and_after_a_failure(self):
        snap = server.Snapshot()
        with mock.patch.object(server, "SNAP", snap), mock.patch.object(server.subprocess, "run", side_effect=OSError("x")):
            assert json.loads(self.call("GET", "/api/state")[1])["board"] is None
            assert until(lambda: snap.problem)
            assert "調べられませんでした" in json.loads(self.call("GET", "/api/state")[1])["problem"]


class SetupTest(unittest.TestCase):
    """本物の設定ファイルは使わない"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "my project"
        self.tool = self.root / ".claude/db/decision_inbox"
        self.tool.mkdir(parents=True)
        for p in TOOL.glob("*.py"):
            shutil.copy(p, self.tool / p.name)
        self.file = self.root / ".claude/settings.local.json"
        self.env = dict(os.environ, AIPLC_INBOX_STATE=str(self.root / "state"), CLAUDE_PROJECT_DIR=str(self.root), CLAUDE_CODE_ENTRYPOINT="cli")

    def run_setup(self, *args, tool=None):
        return subprocess.run([sys.executable, "-B", str((tool or self.tool) / "setup.py"), *args], capture_output=True, text=True, env=self.env, cwd=self.root)

    def test_shows_writes_and_removes_only_its_own_hooks(self):
        old = {"permissions": {"allow": ["Read"]}, "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]}}
        self.file.write_text(json.dumps(old), encoding="utf-8")
        assert "まだ書いていません" in self.run_setup().stdout and json.loads(self.file.read_text()) == old
        for _ in range(2):  # 2回入れても増えない
            assert self.run_setup("--write").returncode == 0
        new = json.loads(self.file.read_text())
        assert [len(new["hooks"][k]) for k in ("PreToolUse", "PermissionRequest", "PostToolUse", "UserPromptSubmit")] == [2, 1, 1, 1]
        assert len(list((self.root / "state").glob("*/settings.local.json.bak-*"))) == 1
        assert self.run_setup("--remove").returncode == 0 and json.loads(self.file.read_text()) == old

    def test_installed_hook_records_a_question_and_does_nothing_when_the_tool_is_gone(self):
        self.run_setup("--write")
        command = json.loads(self.file.read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        run = lambda: subprocess.run(["/bin/sh", "-c", command], input=event("PreToolUse"), capture_output=True, text=True, env=self.env)  # noqa: E731
        assert run().returncode == 0 and len(list((self.root / "state").glob("*/toolu_1.q.json"))) == 1
        (self.tool / "inbox.py").unlink()
        got = run()
        assert (got.returncode, got.stdout, got.stderr) == (0, "", "")

    def test_broken_settings_and_a_checkout_are_left_alone(self):
        self.file.write_text("{", encoding="utf-8")
        assert self.run_setup("--write").returncode == 1 and self.file.read_text() == "{"
        other = self.root / "checkout"
        shutil.copytree(self.tool, other)
        assert self.run_setup("--write", tool=other).returncode == 1

    def test_each_project_has_its_own_records(self):
        env = dict(self.env, HOME=str(self.root / "home"))
        env.pop("AIPLC_INBOX_STATE")
        seen = set()
        for name in ("a/x", "b/x"):
            d = self.root / name / ".claude/db/decision_inbox"
            shutil.copytree(self.tool, d)
            p = subprocess.run([sys.executable, "-B", "-c", "import inbox; print(inbox.state_dir())"], cwd=d, env=env, capture_output=True, text=True)
            seen.add(p.stdout.strip())
        assert len(seen) == 2 and all(x.startswith(str(self.root / "home")) for x in seen)


if __name__ == "__main__":
    unittest.main()
