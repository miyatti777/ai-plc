#!/usr/bin/env python3
"""AI-PLC の手順を通さずに頼まれた軽い仕事を、忘れずに quick へ残す。使い方は README_quick.md。

    python3 .claude/db/quick_catch.py log <<'QUICK_END'     # 受けた記録と終えた記録を1回で書く
    題名: <短い題名>
    結果: <1行の結果>
    文脈: <調べた場所・前提。無ければ書かない>
    言葉:
    <頼まれた言葉をそのまま。何行でもよい。記号もそのまま書いてよい>
    QUICK_END
    python3 .claude/db/quick_catch.py hook        # Claude Code の Stop hook が呼ぶ（標準入力に JSON）

頼まれた言葉をコマンドの引数に書かない（中の記号をシェルが命令として動かすため）。必ず上のように標準入力で渡す。

hook は、使う人が自分で設定に足したときだけ動く（この道具も installer も、設定のファイルを書き換えない）。AI の返事が
終わるたびに、前に見た所から後の会話の記録だけをこの機械の中で読む。AI が手を動かしていて、案件の作業でも記録済みでもない
頼みごとがあるときだけ、AI に「残すか」を1回考えさせる。会話の中身は保存も送信もしない。
読めない・形が違うなど、うまくいかないときは何もせずに会話を終わらせる。止めたいときは環境変数 AIPLC_QUICK_CATCH=0。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import quick_items  # noqa: E402

QUIET_TURNS = 2            # AI が「残さない」と判断した後、聞くのを休む頼みごとの数（休んだ分は、次に聞くときにまとめて見る）
LOOK_MIN = 5               # 見る・探すだけの道具は、1つの頼みごとでこの回数から「調べた」とみなす
MAX_READ = 30 * 1024 * 1024
STATE_DAYS = 14
DO_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "WebSearch", "WebFetch", "Agent", "Task"}  # Skill は数えない（相談でもスキルを読むことがあるため）
LOOK_TOOLS = {"Read", "Grep", "Glob", "LS"}
MCP_SKIP = re.compile(r"^mcp__(?:ccd_|visualize__|mcp-registry__)")
MCP_DO = re.compile(r"(?:^|[_-])(?:create|add|update|delete|remove|send|post|write|insert|move|copy|set|reply|upload|append|edit|publish|draft|cancel|run|execute|click|type|navigate|open|play)(?:[_-]|$)", re.I)
MCP_LOOK = re.compile(r"(?:^|[_-])(?:list|get|read|search|find|query|status|fetch|view|screenshot|show)(?:[_-]|$)", re.I)
BASH_LOOK = re.compile(r"\s*(?:(?:cd|ls|cat|head|tail|wc|grep|rg|find|pwd|echo|date|which|file|stat|du|df|ps|pgrep|sort|uniq|cut|diff|cmp|jq|true|sed\s+-n)(?:\s|$)"
                       r"|git(?:\s+-C\s+\S+)?\s+(?:(?:status|log|diff|show|rev-parse|ls-files|blame)(?:\s|$)|branch(?:\s+(?:-a|-v|-vv|--show-current|--list))*\s*$)"
                       r"|python3?\s+(?:-B\s+)?\S*(?:plc_query\.py\s+(?:active|dashboard|quick\s+(?:list|show))|todo_summary\.py|list_inflight\.py|ppm_state\.py|waiting_question\.py\s+list))")
SKILL = r"(?:0[1-4]-(?:collection|inception|construction|operation)|plc-[a-z-]+|ppm(?:-[a-z-]+)?|pm-[a-z-]+)"
COMMAND_RE = re.compile(r"(?:^|\n)\s*/" + SKILL + r"(?![\w/.-])|<command-name>\s*/?" + SKILL + r"\s*</command-name>|<scheduled-task")
CASE_RE = re.compile(r"(?<![A-Za-z0-9])(?:L-\d{4}|S-\d{4}-[0-9a-z]|T0\d\d(?!\d))")
FOLDER_RE = re.compile(r"(\d{6}/\d{4}-\d{2}-\d{2})/(?=([^\n\"]{1,300}))")  # 後ろは読むだけにして、同じ行の2つ目の場所も見る
RECORDED_RE = re.compile(r"記録した: .*（Q-|\[OK\] (?:Quick|Project|Someday) added: ")
NOT_PROMPT = ("<task-notification", "<local-command", "<ci-monitor-event", "<side-sessions-event", "Stop hook feedback", "[Request interrupted",
              "<bash-", "Caveat:")
SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:AKIA|ASIA|AIza|sk-|pk-|rk-|xai-|gh[opsu]_|github_pat_|xox[a-z]-|ntn_|glpat-|eyJ)[A-Za-z0-9._\-]{8,}|(?<![A-Za-z0-9_])secret_[A-Za-z0-9]{16,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY|(?i:bearer)\s+[A-Za-z0-9._\-]{12,}|hooks\.slack\.com/services/"
    r"|(?:パスワード|暗証番号|(?<![A-Za-z0-9])(?i:password|passwd))\s*(?:[:：=]|は|(?i:is))\s*[「『\"'`]?(?!\d{4}[-/年])(?=[!-~]*\d)[!-~]{4,}"
    r"|(?<![A-Za-z0-9])(?i:(?:[a-z]+[_-])?(?:api[ _-]?key|token|secret))\s*(?:[:：=]|は|(?i:is))\s*[「『\"'`]?(?=[!-~]*\d)(?=[!-~]*[A-Za-z])[A-Za-z0-9._\-]{8,}"
    r"|(?:口座番号|口座|普通預金|当座預金)\s*[:：=は]?\s*\d[\d-]{4,}\d(?!\s*円|\d)")
CARD_RE = re.compile(r"(?<!\d)[3-6]\d{3}([ -]?)\d{4}\1\d{4}\1\d{4}(?!\d)")
REASON = """この会話で頼まれた仕事のうち、どこにも記録されていないものがありそうです（自動の確認。使っている人の発言ではありません）。%s次の決まりで、残すかを自分で判断してください。使っている人には聞かず、仕事の続きや見直しもしないでください。

- 残す: AI が手を動かした頼みごと（調べた・作った・直した・操作した）。まだ残していないものが2つ以上あれば、1つずつ
- 残さない: 相談・雑談・知識だけで答えた質問・状況を見ただけのもの・案件（Layer）の中の作業・毎日の計画や締め・「記録しないで」と言われたもの・まだ終わっていないもの
- 重い仕事・複数の工程の仕事・取り返しにくい操作（公開・送信・削除・お金・ルールの変更）や、同じ目的の案件が既にあるもの（`python3 %s active` で分かる）は、quick に残さず「/plc-backfill で案件に記録できます」と1行で提案する

残すとき（頼みごと1つにつき1回。下の形のまま標準入力で渡す。言葉をコマンドの引数に書かない）:
python3 %s log <<'%s'
題名: <短い題名>
結果: <1行の結果。成果物があれば場所>
文脈: <調べた場所・前提を1行で。無ければこの行を書かない>
言葉:
<頼まれた言葉をそのまま>
%s
鍵・パスワード・口座番号は書かない（頼まれた言葉にあれば「（伏せた）」に替える）。

直前の頼みがほかの会話から届いたものなら、最後の返事がその会話へ渡る。記録が済んだら、頼まれた仕事の結果をもう一度全部書いて終える（次の「返事は短く」は当てはめない）。

返事は短く、残したら「記録しました: <題名>（<番号>）」、残さないなら「記録は不要です」の1行だけ。道具が [HOLD]・[SKIP] や commit の失敗を出したら、それも1行で書く。"""


STARTED_BY = "Background (from the session"  # ほかの会話から起動された会話の、最初の文の書き出し（アプリが付ける）
RELAY = re.compile(r"^\s*<(?:cross-session-message|agent-message)\s+[a-z_-]+=", re.M)  # 行の頭にあり、送り手の欄が付いたものだけ（言葉の中に名前が出てくるだけの頼みは除く）
HANDBACK = re.compile(r"<agent-message[^>]*>\s*\[Subagent hand-back\]")  # サブエージェントの結果。ほかの会話の文と同じ形で届くが、返事は使っている人へ渡る


# ---------- 会話の記録を読む ----------

def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def prompt_text(entry: dict) -> str:
    """頼みの文（差し込まれた知らせを除く）"""
    return re.sub(r"<system-reminder[\s\S]*?</system-reminder[^>]*>", "", text_of((entry.get("message") or {}).get("content"))).strip()


def is_message(entry: dict) -> bool:
    """会話に届いた文か。道具の結果・差し込みは除く"""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain") or entry.get("isCompactSummary"):
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
        return False
    return bool(prompt_text(entry))


def is_relayed(entry: dict) -> bool:
    """ほかの会話から届いた文か（起動の最初の文を含む）。返事がそのまま相手へ渡る"""
    text = prompt_text(entry) if is_message(entry) else ""
    if HANDBACK.search(text[:600]):
        return False
    return bool(RELAY.search(text[:300])) or text.startswith(STARTED_BY)


def is_prompt(entry: dict) -> bool:
    """使っている人からの頼みの文か。自動の知らせ・サブエージェントの結果・ほかの会話から届いた文は除く"""
    text = prompt_text(entry)
    return is_message(entry) and not is_relayed(entry) and not HANDBACK.search(text[:600]) and not text.startswith(NOT_PROMPT)


def read_new(path: Path, seen: int | None) -> tuple[list[tuple[int, dict]], int, bool]:
    """前に見た所から後の (位置, 1件) と、終わりの位置と、前に見た所が分かっていたか"""
    size = path.stat().st_size
    known = seen is not None and seen <= size
    start = max(seen if known else 0, size - MAX_READ)
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(size - start)
    data = data[:data.rfind(b"\n") + 1]  # 書きかけの行は、次に読む
    entries, at = [], start
    for line in data.split(b"\n"):
        try:
            e = json.loads(line)
        except ValueError:
            e = None
        if isinstance(e, dict):
            entries.append((at, e))
        at += len(line) + 1
    return entries, start + len(data), known


def from_last_prompt(entries: list[tuple[int, dict]]) -> list[tuple[int, dict]]:
    last = max((i for i, (_, e) in enumerate(entries) if is_prompt(e)), default=None)
    return entries[last:] if last is not None else []


def blocks(entries: list[dict], kind: str) -> list[dict]:
    out = []
    for e in entries:
        content = (e.get("message") or {}).get("content") if not e.get("isSidechain") else None
        out += [c for c in content if isinstance(c, dict) and c.get("type") == kind] if isinstance(content, list) else []
    return out


def bash_looks(command: str) -> bool:
    """見るだけのコマンドか（つないだコマンドは全部）。記録のための見分けで、安全の判定ではない"""
    plain = re.sub(r"'[^']*'", "Q", command)
    if "`" in plain or "$(" in plain:
        return False
    plain = re.sub(r"\d?>\s*/dev/null|\d>&\d", "", re.sub(r'"[^"]*"', "Q", plain))
    if re.search(r">|(?<!&)&(?!&)|\s-(?:delete|exec|execdir|ok|fprint\w*)\b|\bsort\b[^|;]*\s-o", plain):
        return False
    parts = [p for p in re.split(r"&&|\|\||[;|\n]", plain) if p.strip()]
    return bool(parts) and all(BASH_LOOK.match(p) for p in parts)


def mcp_does(name: str) -> bool:
    tool = name.rsplit("__", 1)[-1]
    return not MCP_SKIP.match(name) and (bool(MCP_DO.search(tool)) or not MCP_LOOK.search(tool))


def worked(uses: list[dict]) -> bool:
    looks = 0
    for u in uses:
        name, data = str(u.get("name") or ""), u.get("input") or {}
        if name in DO_TOOLS or (name.startswith("mcp__") and mcp_does(name)):
            return True
        if name == "Bash" and not bash_looks(str(data.get("command") or "")):
            return True
        looks += name in LOOK_TOOLS or name == "Bash" or (name.startswith("mcp__") and not MCP_SKIP.match(name))
    return looks >= LOOK_MIN


def leads_to_case(base: Path, rest: str) -> bool:
    """base から rest の文字をたどって、案件（intent.yaml のあるフォルダ）に着くか。後ろに日本語が続いていても、フォルダの名前で始まれば当てる"""
    try:
        names = [p.name for p in base.iterdir() if rest.startswith(p.name) and p.is_dir()]
    except OSError:
        return False
    for n in names:
        after = rest[len(n):]
        if (base / n / "intent.yaml").is_file() and not re.match(r"[A-Za-z0-9_-]", after):
            return True
        if after.startswith("/") and leads_to_case(base / n, after[1:]):
            return True
    return False


def in_case(text: str, root: Path, flow_root: str = "Flow") -> bool:
    """案件の中のファイルに触れているか。日付のフォルダ・Flow のほかの場所・.ai-plc（projects/ など）を見る"""
    if any(leads_to_case(flow / day, rest) for day, rest in FOLDER_RE.findall(text) for flow in (root / flow_root, root)):
        return True
    return any(leads_to_case(root / base, rest) for base in (flow_root, ".ai-plc")
               for rest in re.findall(r"(?<![A-Za-z0-9_-])" + re.escape(base) + r"/(?=([^\n\"]{1,300}))", text))


def split_turns(entries: list[tuple[int, dict]]) -> list[tuple[int, list[dict]]]:
    """頼みの文と、ほかの会話から届いた文ごとに分けた (始まりの位置, 中身)。最初の文より前の分は、続きの作業として1つにまとめる"""
    turns: list[tuple[int, list[dict]]] = []
    for at, e in entries:
        if is_prompt(e) or is_relayed(e) or not turns:
            turns.append((at, []))
        turns[-1][1].append(e)
    return turns


def judge(turn: list[dict], root: Path, flow_root: str = "Flow") -> str:
    """idle＝手を動かしていないか、ほかの会話の頼み／case＝案件か決まった手順の作業／recorded＝記録した／ask＝記録が無さそう"""
    uses, asked = blocks(turn, "tool_use"), prompt_text(turn[0]) if is_prompt(turn[0]) else ""
    relayed = is_relayed(turn[0])
    if not relayed and any(RECORDED_RE.search(c if isinstance(c, str) else text_of(c)) for c in (b.get("content") for b in blocks(turn, "tool_result"))):
        return "recorded"
    if COMMAND_RE.search(asked) or CASE_RE.search(asked) or in_case(asked, root, flow_root) or any(
            (u.get("name") == "Skill" and re.fullmatch("/?" + SKILL, str((u.get("input") or {}).get("skill") or "")))
            or in_case(json.dumps(u.get("input") or {}, ensure_ascii=False), root, flow_root) for u in uses):
        return "case"
    return "ask" if asked and worked(uses) else "idle"


# ---------- Stop hook ----------

def state_path(session: str) -> Path:
    folder = Path(tempfile.gettempdir()) / f"aiplc_quick_catch_{os.getuid()}"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.stat().st_uid != os.getuid():
        raise PermissionError(folder)
    for old in folder.glob("*.json"):
        if time.time() - old.stat().st_mtime > STATE_DAYS * 86400:
            old.unlink()
    return folder / (hashlib.sha256(session.encode()).hexdigest()[:24] + ".json")


def unattended() -> bool:
    """人が見ていない実行（claude -p・SDK）。最後の返事を呼び出し元が使うので、何もしない"""
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")


def run_hook(payload: dict, root: Path = ROOT) -> dict | None:
    """会話を終わらせてよければ None。考えさせるときは Stop hook の返事"""
    session, path = str(payload.get("session_id") or ""), payload.get("transcript_path")
    if os.environ.get("AIPLC_QUICK_CATCH") == "0" or unattended() or not session or not path:
        return None
    cfg = quick_items.load_config(root)
    if not cfg["enabled"]:
        return None
    flow_root = cfg["flow_root"]
    state_file = state_path(session)
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}

    def save(**new) -> None:
        tmp = state_file.with_suffix(f".{os.getpid()}")
        tmp.write_text(json.dumps({**{"seen": None, "looked": 0, "relay": False, "quiet": 0, "case": False, "asked": False}, **state, **new}), encoding="utf-8")
        os.replace(tmp, state_file)
    entries, end, known = read_new(Path(path), state.get("seen"))
    # 前に会話が止まった後に、ほかの会話の文が届いていれば、今の返事はその会話へ渡る。1行の返事で答えを消さないように、今回は聞かない
    looked = int(state.get("looked") or 0) if known else 0
    relay = bool(state.get("relay")) or any(is_relayed(e) for at, e in entries if at >= looked)
    if not known:
        entries = from_last_prompt(entries)
    turns, active = split_turns(entries), bool(payload.get("stop_hook_active"))
    if payload.get("background_tasks") or (active and not state.get("asked")):
        # 裏の作業がまだ動いているか、ほかの仕掛けが続けさせている途中。見る位置と、返事がほかの会話へ渡るかだけを覚えて、終わってから見る
        save(seen=state["seen"] if known else turns[0][0] if turns else end, looked=end, relay=relay)
        return None
    quiet, case = int(state.get("quiet") or 0), bool(state.get("case"))
    if state.get("asked"):  # 前に聞いた。最初の頼みの文より前が、その返事
        reply = turns.pop(0)[1] if turns and not is_prompt(turns[0][1][0]) and not is_relayed(turns[0][1][0]) else []
        done = bool(reply) and judge(reply, root, flow_root) == "recorded"
        quiet, case = (0, False) if done else (QUIET_TURNS, case)
    left, first, hint = 0, end, case
    for at, turn in turns:
        verdict = judge(turn, root, flow_root)
        if verdict == "case":
            case = True
        elif verdict == "ask":
            if not left:
                first, hint = at, case
            left += 1
    ask = left > quiet and not active and not relay
    # 聞かずに残した頼みごとがあれば、その始まりまでしか進めず、次に聞くときにまとめて見る
    save(seen=first if left and not ask else end, looked=end, relay=False, quiet=quiet, case=hint if left else case, asked=ask)
    if not ask:
        return None
    mark = "QUICK_END_" + secrets.token_hex(3)  # 言葉の中に同じ行があって切れることが無いように、毎回変える
    text = "直前まで案件の作業をしていた会話です。その続きなら残しません。" if hint else ""
    return {"decision": "block", "reason": REASON % (text, shlex.quote(str(HERE / "plc_query.py")), shlex.quote(str(HERE / "quick_catch.py")), mark, mark)}


# ---------- 1回で残す ----------

def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    for n in range(3):
        p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
        if p.returncode == 0 or "index.lock" not in p.stderr:
            return p
        time.sleep(1 + n)
    return p


def commit(file: Path, message: str) -> str:
    """そのファイルだけを手元で commit する。Flow がサブモジュールなら、親のリポジトリが指す位置も進める。push はしない。
    できたら空の文字列、できなければ理由"""
    repo = file.parent
    steps = [(repo, [str(file)])]
    parent = git(repo, "rev-parse", "--show-superproject-working-tree").stdout.strip()
    if parent:
        steps.append((Path(parent), [git(repo, "rev-parse", "--show-toplevel").stdout.strip()]))
    for where, paths in steps:
        name = "記録のファイル" if where == repo else "親のリポジトリの位置"
        if git(where, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
            return f"{name}を commit していない（ほかの会話が merge の途中）"
        if where == repo:
            git(where, "add", "--", *paths)
        elif git(where, "diff", "--quiet", "HEAD", "--", *paths).returncode == 0:
            continue  # ほかの会話が先に進めた
        p = git(where, "commit", "-q", "-m", message, "--", *paths)
        if p.returncode != 0:
            if where == repo:  # 足した印だけを外す（ファイルは残る）。ほかの会話の commit に混ざらないように
                git(where, "update-index", "--force-remove", "--", *paths)
            return f"{name}を commit できなかった（{' '.join((p.stderr or p.stdout).split())[:160] or '理由不明'}）"
    return ""


def quick(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HERE / "plc_query.py"), "quick", *args], capture_output=True, text=True, cwd=root)


FIELDS = {"題名": "title", "結果": "result", "文脈": "context", "言葉": "words"}


def parse_note(text: str) -> dict[str, str]:
    """「題名:」「結果:」「文脈:」の行と、「言葉:」の後の全部"""
    out, lines = dict.fromkeys(FIELDS.values(), ""), text.replace("\r\n", "\n").split("\n")
    for n, line in enumerate(lines):
        m = re.match(r"\s*(題名|結果|文脈|言葉)\s*[:：]\s*(.*)$", line)
        if m and m[1] == "言葉":
            out["words"] = "\n".join([m[2], *lines[n + 1:]]).strip()
            break
        if m:
            out[FIELDS[m[1]]] = " ".join(m[2].split())
        elif line.strip():
            raise ValueError(f"読めない行がある: {line.strip()[:40]}")
    return out


def said(p: subprocess.CompletedProcess) -> str:
    return " ".join(x for x in (p.stdout + "\n" + p.stderr).split("\n") if x.strip() and not x.startswith("[DB]"))


def log(args, root: Path = ROOT, stdin=None) -> int:
    cfg = quick_items.load_config(root)
    if cfg["problem"]:
        print(f"[HOLD] {cfg['problem']}", file=sys.stderr)
        return 2
    if not cfg["enabled"]:
        print("[SKIP] quick は切ってあるので、残していない（使うときは .ai-plc/config.yaml の quick.enabled を true にする）")
        return 0
    try:
        values = parse_note((stdin or sys.stdin).read())
    except ValueError as exc:
        print(f"[HOLD] {exc}。「題名:」「結果:」「言葉:」の形で標準入力に渡す", file=sys.stderr)
        return 2
    if not values["title"] or not values["words"] or not values["result"]:
        print("[HOLD] 題名・結果・言葉は空にできない（標準入力で渡す）", file=sys.stderr)
        return 2
    if any(SECRET_RE.search(v) or CARD_RE.search(v) for x in values.values() for v in (x, unicodedata.normalize("NFKC", x))):  # 全角の英数字も見る
        print("[HOLD] 鍵・パスワード・口座番号らしい文字がある。「（伏せた）」に替えてからやり直す（違うなら、書き方を少し変える）", file=sys.stderr)
        return 2
    where = ["--flow", args.flow] if args.flow else []
    # quick は「--」で始まる文をオプションと読むので、頭に空白を足して渡す（受けた側で外れる）
    title, words = (f" {v}" if v.startswith("--") else v for v in (values["title"], values["words"]))
    p = quick(root, "add", *where, "--agent", args.agent, "--via", args.via, "--json",
              *(["--related", args.related] if args.related else []),
              *([f"--context={values['context']}"] if values["context"] else []), title, words)
    if p.returncode != 0:
        print(f"[HOLD] 記録できなかった: {said(p)}", file=sys.stderr)
        return 2
    info = json.loads(p.stdout.strip().splitlines()[-1])
    qid, file = info["quick_id"], Path(info["file"])
    p = quick(root, "done", qid, *where, "--as", args.agent, f"--result={values['result']}")
    if p.returncode != 0:
        print(f"[途中] {qid} を受けた記録は書いたが、終えた記録を書けなかった: {said(p)}", file=sys.stderr)
        return 3
    bad = commit(file, f"quick: {values['title']}（{qid}）") if args.commit or cfg["commit"] else ""
    print(f"記録した: {values['title']}（{qid}）\n{info['file_path']}")
    if bad:
        print(f"[commit していない] {bad}。commit するファイル: {info['file_path']}", file=sys.stderr)
        return 4
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record small requests that bypassed the AI-PLC procedure.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hook")
    p = sub.add_parser("log")
    p.add_argument("--related", help="関わる案件の ID")
    p.add_argument("--agent", default="claude-code")
    p.add_argument("--via", default="direct")
    p.add_argument("--flow", help="Flow のフォルダ（既定は設定の quick.flow_root）")
    p.add_argument("--commit", action="store_true", help="記録のファイルだけを手元で commit する（既定は設定の quick.commit）")
    args = ap.parse_args(argv)
    if args.cmd == "log":
        return log(args)
    try:
        reply = run_hook(json.load(sys.stdin))
    except Exception as exc:  # 会話の終わりを邪魔しない
        print(f"[quick_catch] {type(exc).__name__}", file=sys.stderr)
        return 0
    if reply:
        print(json.dumps(reply, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
