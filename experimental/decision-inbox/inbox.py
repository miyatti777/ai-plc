#!/usr/bin/env python3
"""AI の質問を画面に並べ、画面での答えを会話へ渡す。

Claude Code の hook から呼ぶ（設定は README.md）。質問の画面（AskUserQuestion）だけが対象。

    inbox.py hook     # PreToolUse: 質問を記録 / PermissionRequest: 画面の答えを待って渡す
                      # PostToolUse: 会話が受け取った答えを記録 / UserPromptSubmit: 答えないまま会話が先に進んだ質問を閉じる

記録は ~/.local/state/aiplc-inbox/<プロジェクト>-<場所の値>/（環境変数 AIPLC_INBOX_STATE で aiplc-inbox/ までの場所を変更）。
プロジェクトごとに分けるので、ほかのプロジェクトの質問や選択とは混ざらない。1つの質問につき次のファイル:
    <id>.q.json   質問（作った後は変えない）
    <id>.d.json   決めたこと。最初に作れた1つだけが有効（画面と会話が同時に答えても1つになる）
    <id>.r.json   会話が受け取った答え
    <id>.h.json   届いたか確認できない答えを、一覧から外した印
    <id>.lock     待っている hook が持つロック。離れていれば、画面の答えはもう届かない

hook が失敗しても質問は止めない。何も出力せず終わり、会話の中の質問の画面がそのまま使える。
この画面は AI への守りにはならない（同じ PC で動く AI もファイルを置ける）。取り返しにくい操作の承認は会話で行う。
標準ライブラリだけを使う（Python 3.9 以上。ファイルのロックに fcntl を使うので macOS と Linux だけ）。
"""
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from datetime import datetime
from pathlib import Path

WAIT_LIMIT = 86000      # 秒。設定の timeout（86400）より先に自分で終わる
LATE = 15               # 秒。画面の答えを会話が受け取るまで、これより長いと「確認できない」とする
# 別の会話からの連絡と、自動の通知の目印
AUTOMATIC = re.compile(r"<(cross-session-message|agent-message|task-notification|side-sessions-event|ci-monitor-event)\b|\[SYSTEM NOTIFICATION")
TOGETHER = 3            # 秒。この間に続けて出た質問は、並んで出たものとみなす
NOTE_LIFE = 900         # 秒。補足は、書いてからこの時間内に出た質問にだけ付ける
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,120}")
_WHO = (r"(?:先方|客|顧客|取引先|相手|チーム|上司|部長|課長|社長|同僚|担当|関係者|参加者|利用者|社内|社外|社員|全員|みんな|皆|メンバー|会員|委員|事務局|"
        r"さん|様(?![子式])|宛|slack|チャット|電話|口頭)")
# 「反映した案」「登録済みの◯◯」「10万回」のように普通に読める形でも、後に手を加える・止める・決めてしまう・外へ見せる言葉が続けば止める
_DOES = (r"(?:サイト|ウェブ|ページ|外[しすさせそ]|除[きくいか]|(?<!見)出[しすさせそ]|差し替え|入れ|置[きくい]|変え|変わ|変更|替え|換え|直[しす]|使[いうっ]|"
        r"クリア|リセット|アップデート|アーカイブ|ロック|凍結|停止|休止|中止|中断|廃止|ストップ|オフ(?!ィス|ライン|セット|会)|失効|処分|止[めまむ]|(?<!ま)とめ[たてまる]|やめ|辞め|終了|打ち切|"
        r"な[くか]す|なくし|なくそ|無[くか]?[すし]|無くそ|隠[しすさ]|非表示|閉じ|戻[しすさせそ]|復元|取り?下げ|移[しすさせそ動行っ]|うつ[しすさ]|"
        r"修正|訂正|更新|編集|改[めま]|適用|確定|決定|決め|承認|実行|実施|配[りるっらろ]|貼[りるっらろ]|貸[しすさせそ]|譲[りるっらろ]|発注|発表|開示)")
_SHOW = r"(?:見せ|見て(?:も|い?ただ|頂)|示[しすさせそ])"
_ACT = r"[^\n]{0,60}(?:" + _DOES + "|" + _WHO + r"[^\n]{0,15}" + _SHOW + "|" + _SHOW + r"[^\n]{0,15}" + _WHO + ")"
_CALL = r"[^\n]{0,60}(?:呼[ばびぶべぼんっ]|叩[かきくけい]|走ら|アクセス|リクエスト|問い合わせ)"
# 上の「普通に読める形」。動作が選択肢など別の行に書いてあるときも止めるため、sensitive() が全部の行を照らす
_PLAIN = re.compile(r"登録(?:順|日|済)|反映した|\d\s*[十百千]*[万億]\s*回")
_ELSEWHERE = re.compile(_DOES + "|" + _CALL.replace(r"[^\n]{0,60}", ""))
_HEARD = r"".join(r"(?<!%sを)" % w for w in ("意見", "指摘", "コメント", "感想", "要望", "助言"))
# 画面では答えさせない質問。取りこぼしより止めすぎを選ぶ。全角の英数字と半角のカナは、sensitive() でそろえてから照らす
SENSITIVE = re.compile(
    r"公開|公表|発信|配信|掲載|送信|送って|送る|送り|送付|投稿|返信|共有|招待|メール|アップロード|削除|消す|消し|消そ|消さ|消去|消える|破棄|捨て|上書き|初期化|"
    r"支払|払い|払う|払っ|払わ|払お|購入|買い|買う|買っ|注文|決済|振込|振り込|送金|課金|返金|契約|解約|申請|提出|予約|"
    r"マージ|デプロイ|リリース|プッシュ|コミット|権限|許可|パスワード|認証|トークン|"
    r"連絡|通知|知らせ|届け|流す|流し|流そ|転送|書き込|書込|ポスト|ツイート|シェア|除去|取り除|取り?消|空に[すし]|退会|解除|無効|"
    r"載せ|載る|(?<![橋見])渡[しすさせそ]|橋渡し(?:し|を(?:し|頼|お願|依頼))|廃棄|撤去|売却|巻き?戻|"
    r"(?<!何を)伝え(?!方|たい(?:こと|内容|点|順))|何を伝え(?!た[いく])|" + _WHO + r"[^\n]{0,15}伝え|伝え[^\n]{0,15}" + _WHO + r"|"
    r"反映(?!した(?:案|版|形|図|表|文|目次|見出し|原稿|下書き|内容|もの))|反映(?=" + _ACT + r")|" + _HEARD + r"反映|"
    r"登録(?!順|日|済み?の)|登録(?:順|日|済)(?=" + _ACT + r")|"
    r"入金|出金|引き出|チャージ|寄付|募金|有料|料金|請求|申し込|申込|応募|出品|"
    r"本番|(?<![A-Za-z])(?:main|master)\s*(?:ブランチ)?\s*[にへ]|インストール|"
    r"(?:設定|ルール|決まり).{0,8}(?:変|替|直|書き|足|追加|外)|(?:変更|変え|替え|書き換え).{0,8}(?:設定|ルール|決まり)|"
    r"[¥$€£]\s*\d|\d[\d,.]*\s*[千万億]*\s*(?:円|ドル|ユーロ|ポンド)|\d\s*[十百千]*[万億](?!\s*(?:件|人(?!民元)|行|回(?![線分])|文?字))|\d\s*[十百千]*[万億]\s*回(?=" + _ACT + r"|" + _CALL + r")|(?<![A-Za-z])(?:usd|jpy|eur)\s*\d|\d\s*(?:usd|jpy|eur|yen|dollars?)(?![A-Za-z])|"
    r"(?<![A-Za-z])git\s+clean(?![A-Za-z])|"
    r"(?<![A-Za-z])(?:push|merg|deploy|publish|releas|delet|remov|send|sent|post|upload|email|payment|pay|purchas|buy|order|rm|drop|dropp|reset|overwrit|token|password|"
    r"commit|committ|submit|submitt|tweet|repost|shar|truncat|wipe|wiping|eras|purg|destroy|revok|grant|cancel|cancell|unsubscrib|subscrib|"
    r"reply|repli|notify|notifi|notification|ship|shipp|production|public|migrat|migration|"
    r"transfer|transferr|charg|payout|refund|donat|withdraw|install|uninstall)"
    r"(?:e|es|ed|d|s|ing)?(?![A-Za-z])", re.I)


def project_root():
    """導入先（<プロジェクト>/.claude/db/decision_inbox/）ならそのプロジェクト、そうでなければ今のフォルダ"""
    here = Path(__file__).resolve().parent
    if here.parent.name == "db" and here.parents[1].name in (".claude", ".cursor"):
        return here.parents[2]
    return Path.cwd().resolve()


ROOT = project_root()   # server.py・cases.py・apply_decisions.py は --root で替える


def state_dir():
    named = os.environ.get("AIPLC_INBOX_STATE")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", ROOT.name)[:40] or "project"
    own = "%s-%s" % (slug, hashlib.sha256(str(ROOT).encode()).hexdigest()[:8])  # 場所を指定したときも、プロジェクトごとに分ける
    p = (Path(named).expanduser() if named else Path.home() / ".local" / "state" / "aiplc-inbox") / own
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    return p


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def create(path, data):
    """中身のそろったファイルを、まだ無いときだけ作る。作れたら True"""
    fd, tmp = tempfile.mkstemp(dir=str(Path(path).parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.link(tmp, str(path))
        return True
    except FileExistsError:
        return False
    finally:
        os.unlink(tmp)


def digest(questions):
    keep = [[q.get("question"), [o.get("label") for o in q.get("options") or []]] for q in questions]
    return hashlib.sha256(json.dumps(keep, ensure_ascii=False).encode()).hexdigest()[:16]


def sensitive(questions, extra=None):
    extra = extra or {}
    parts = [extra.get("title"), extra.get("summary"), *(extra.get("cautions") or [])]
    for q in questions:
        parts += [q.get("question"), q.get("header")]
        for o in q.get("options") or []:
            parts += [o.get("label"), o.get("description"), o.get("preview")]
    text = unicodedata.normalize("NFKC", "\n".join(str(p) for p in parts if p))
    m = SENSITIVE.search(text)
    if m:
        return m.group(0)
    # 「登録済みの◯◯をどうしますか」と聞いて、選択肢に「停止する」と書く形と、「停止する名札はどれですか。登録済みの中から…」のように
    # 動作が言葉より前にある形。SENSITIVE が見るのは言葉の後ろだけなので、言葉があるときは全部の行を見る
    lines = text.split("\n")
    plain = {i for i, line in enumerate(lines) if _PLAIN.search(line)}
    if plain:
        for i, line in enumerate(lines):
            m = _ELSEWHERE.search(line)
            if m:
                return m.group(0)
        m = re.search(_WHO + r"[^\n]{0,15}" + _SHOW + "|" + _SHOW + r"[^\n]{0,15}" + _WHO, text, re.I)
        if m:
            return m.group(0)
        show, who = ({i for i, line in enumerate(lines) if re.search(w, line, re.I)} for w in (_SHOW, _WHO))
        if show and who:   # 相手と「見せ」が同じ行で離れている形も止める
            return re.search(_SHOW, text).group(0)
    return None


# ---- 質問の一生 ----
def note(session, data):
    """次に出す質問に付ける補足（案件・要点・注意点・資料）を残す。waiting_question.py add から呼ぶ"""
    if not ID_RE.fullmatch(session or ""):
        return False
    path = state_dir() / f"{session}.note.json"
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dict(data, at=time.time()), f, ensure_ascii=False)
    os.replace(tmp, str(path))
    return True


def clear_note(session):
    """使われなかった補足を消す。後の別の質問に付けないため"""
    if ID_RE.fullmatch(session or ""):
        try:
            (state_dir() / f"{session}.note.json").unlink()
        except OSError:
            pass


def take_note(session):
    path = state_dir() / f"{session}.note.json"
    data = load(path)
    try:
        path.unlink()
    except OSError:
        return {}
    return data if data and time.time() - data.get("at", 0) < NOTE_LIFE else {}


def register(ev, qid):
    session, questions = ev["session_id"], ev["tool_input"]["questions"]
    if (state_dir() / f"{qid}.q.json").exists():
        return qid
    withdraw(session, "次の質問が出た", keep_waiting=True)
    extra = take_note(session)
    create(state_dir() / f"{qid}.q.json", {
        "id": qid, "session": session, "cwd": ev.get("cwd"), "asked_at": now(), "digest": digest(questions), "questions": questions,
        "blocked_by": sensitive(questions, extra),
        **{k: extra.get(k) for k in ("title", "case", "scope", "todo_key", "summary", "cautions", "docs")}})
    return qid


def ids():
    return [p.name[:-len(".q.json")] for p in sorted(state_dir().glob("*.q.json"), key=lambda p: p.stat().st_mtime)]


def open_ids(session):
    d = state_dir()
    out = []
    for qid in ids():
        if not (d / f"{qid}.d.json").exists():
            q = load(d / f"{qid}.q.json")
            if isinstance(q, dict) and q.get("session") == session:
                out.append(qid)
    return out


def decide(qid, via, answers=None, reason=None):
    return create(state_dir() / f"{qid}.d.json", {"via": via, "answers": answers or {}, "reason": reason, "at": now()})


def withdraw(session, reason, keep_waiting=False):
    for qid in open_ids(session):
        if keep_waiting and (waiting(qid) or time.time() - (state_dir() / f"{qid}.q.json").stat().st_mtime < TOGETHER):
            continue  # 同じ会話で2つ並んで出た質問は、どちらも待っている（待ち始める前のこともある）
        decide(qid, "withdrawn", reason=reason)


def waiting(qid):
    """答えを待つ hook が動いているか"""
    try:
        with open(state_dir() / f"{qid}.lock") as f:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)  # 確認どうしはぶつからない
        return False
    except BlockingIOError:
        return True
    except OSError:
        return False


# ---- hook ----
def find(ev):
    want = digest(ev["tool_input"]["questions"])
    for qid in reversed(open_ids(ev["session_id"])):
        if load(state_dir() / f"{qid}.q.json").get("digest") == want:
            return qid
    return None


def unattended():
    """人が見ていない実行（claude -p・SDK）。画面の答えを待たせない"""
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def wait(ev):
    qid = find(ev)
    if not qid:
        return
    q = load(state_dir() / f"{qid}.q.json")
    if q["blocked_by"]:
        return
    parent = os.getppid()
    claude = os.environ.get("CLAUDE_PID", "")
    lock = open(state_dir() / f"{qid}.lock", "w")
    for n in range(100):  # 画面の確認と重なったら、少し待って取り直す
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if n == 99:
                raise
            time.sleep(0.02)
    end = time.time() + WAIT_LIMIT
    while time.time() < end:
        d = load(state_dir() / f"{qid}.d.json")
        if d:
            if d["via"] == "screen":
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {
                    "behavior": "allow", "updatedInput": dict(ev["tool_input"], answers=d["answers"])}}}, ensure_ascii=False), flush=True)
            return
        if os.getppid() != parent or (claude.isdigit() and not alive(int(claude))):
            return
        time.sleep(0.4)


def received(ev):
    r = ev.get("tool_response")
    answers = r.get("answers") if isinstance(r, dict) else None
    answers = answers or ev["tool_input"].get("answers") or {}
    d = state_dir()
    qid = ev.get("tool_use_id")
    if not (d / f"{qid}.q.json").exists():
        qid = find(ev)
    if not qid:
        return
    decide(qid, "conversation", answers)
    create(d / f"{qid}.r.json", {"answers": answers, "at": now()})


def hook():
    ev = json.load(sys.stdin)
    name, session = ev.get("hook_event_name"), ev.get("session_id") or ""
    if name == "UserPromptSubmit":
        clear_note(session)
        if AUTOMATIC.search(str(ev.get("prompt") or "")[:2000]):
            return  # 人が書いた文ではないので、答えていない質問は残す
        return withdraw(session, "会話が先に進んだ")
    if ev.get("tool_name") != "AskUserQuestion" or not ID_RE.fullmatch(session):
        return
    if name != "PostToolUse" and (ev.get("permission_mode") == "dontAsk" or ev.get("agent_id") or unattended()):
        return  # 人が答えられない実行では、待たずにいつもの動きに任せる
    if name == "PreToolUse":
        qid = ev.get("tool_use_id") or ""
        if ID_RE.fullmatch(qid):
            register(ev, qid)
    elif name == "PermissionRequest":
        wait(ev)
    elif name == "PostToolUse":
        received(ev)


# ---- 画面が読む形 ----
def status(qid):
    try:
        return _status(qid)
    except Exception:  # 壊れた記録が1つあっても、ほかの質問は出す
        return None


def _status(qid):
    d = state_dir()
    q, dec, got = load(d / f"{qid}.q.json"), load(d / f"{qid}.d.json"), load(d / f"{qid}.r.json")
    if not q or not all(x["question"] and x["options"] for x in q["questions"]) or not q["asked_at"]:
        return None
    if got and dec and dec["via"] == "withdrawn":  # 閉じた後に、会話で答えが届いた
        dec = {"via": "conversation", "answers": got["answers"], "reason": None, "at": got["at"]}
    if not dec:
        s = "conversation_only" if q["blocked_by"] else "open" if waiting(qid) else "unreachable"
    elif dec["via"] == "withdrawn":
        s = "withdrawn"
    elif not got:
        s = "undelivered" if (d / f"{qid}.h.json").exists() else "sent"
    elif dec["via"] == "screen" and got["answers"] != dec["answers"]:
        s = "overridden"
    else:
        s = "done"
    return dict(q, state=s, decision=dec, received=got)


def answer(qid, answers):
    """画面の答えを保存する。(保存できたか, 画面に出す文)"""
    if not ID_RE.fullmatch(qid or ""):
        return False, "この質問は見つかりません。"
    q = status(qid)
    if not q:
        return False, "この質問は見つかりません。"
    if q["decision"]:
        done = {"screen": "すでに画面で答えています。", "conversation": "すでに会話で答えています。"}
        return False, done.get(q["decision"]["via"], "この質問は、もう答えを待っていません。")
    if q["state"] == "conversation_only":
        return False, "この質問には、会話の中で答えてください。"
    if q["state"] != "open":
        return False, "会話に届けられません。会話を開いて答えてください。"
    names = [x["question"] for x in q["questions"]]
    if not isinstance(answers, dict) or set(answers) != set(names) or not all(isinstance(v, str) and v.strip() and len(v) <= 4000 for v in answers.values()):
        return False, "すべての質問に答えてください。"
    if not decide(qid, "screen", {n: answers[n].strip() for n in names}):
        return False, "先に別の答えが届いていました。"
    return True, "答えを送りました。"


def hide(qid):
    """もう届かない質問を、一覧から外す"""
    q = status(qid) if ID_RE.fullmatch(qid or "") else None
    if q and q["state"] == "sent" and (datetime.now().astimezone() - datetime.fromisoformat(q["decision"]["at"])).total_seconds() > LATE:
        return create(state_dir() / f"{qid}.h.json", {"at": now()}), "一覧から外しました。"
    if not q or q["state"] not in ("unreachable", "conversation_only"):
        return False, "この質問は、一覧から外せません。"
    return decide(qid, "withdrawn", reason="一覧から外した"), "一覧から外しました。"


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["hook"]:
            hook()
    except Exception as exc:  # 質問を止めない。理由だけ残す
        try:
            with open(state_dir() / "errors.log", "a", encoding="utf-8") as f:
                f.write(f"{now()} {type(exc).__name__}: {str(exc)[:200]}\n")
        except OSError:
            pass
