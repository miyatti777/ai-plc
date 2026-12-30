#!/usr/bin/env python3
"""AI が人に出した質問を、TODO の一覧の待ちの節（既定「待ち／要確認」）へ1行入れ、答えが届いたら消す。

    python3 .claude/skills/ppm-todo/waiting_question.py add --layer <Layer のパス> "差分の案を承認するか"
    python3 .claude/skills/ppm-todo/waiting_question.py add --layer <Layer のパス> "どちらの案で進めるか" --point "2案の違いは…" --caution "A は戻せない" --doc <資料の .md>
    python3 .claude/skills/ppm-todo/waiting_question.py add --name "机の買い替え" "どちらの机にするか"   # 案件の無い会話
    python3 .claude/skills/ppm-todo/waiting_question.py done <key>                # add が返した key の行を消す
    python3 .claude/skills/ppm-todo/waiting_question.py done --layer <Layer のパス>  # key が分からないとき（その案件の質問が1行だけなら消す）
    python3 .claude/skills/ppm-todo/waiting_question.py list                      # 答えを待っている質問の一覧（読むだけ）

いつ入れるか・何を書くかは ai-plc/references/question-ui.md の「答え待ちを一覧に残す」。
TODO の一覧の場所と節の名前は、ほかの日次の入口と同じ設定（.ai-plc/config.yaml の ppm:）から決める。

行の形: - <案件の表示名>（<案件の ID>）：<質問の要点>（1/20 22:50 から答え待ち）

書き方の約束:
- TODO の一覧が無い・待ちの節を使わない設定・一覧に待ちの節が無いときは、何も書かずに「入れていない」と1行出して 0 で終わる
  （日次の入口を使わない人の仕事を止めない。一覧や節を勝手に作らない）
- 足すのは待ちの節の1行、消すのはこの道具の形の行だけ（下にメモが書き足されていれば消さずに止まる）。ほかの行は1文字も変えない
- 同時に書かれても行を失わないよう、todo_waiting.py と同じロックの中で読み直して書く。ロックを使わない書き手
  （エディタなど）が間に書いたときは、読み直してやり直す
- --point（要点）・--caution（注意点。何回でも）・--doc（読む資料。何回でも）は一覧に書かず、「決めること」の画面
  （.claude/db/decision_inbox/）で、この会話が次に出す質問に付ける。画面を入れていない環境では何もしない

知らせる（任意。既定は切）: .ai-plc/config.yaml のいちばん上の段に書いたときだけ動く
    waiting_question:
      notify: true
- 新しく足したときだけ、2行目に「通知に使う文: …」を出し、Mac なら通知センターにも1件出す（この道具は、どこへも送らない）。
  スマホなど外へ送る通知には、2行目の文をそのまま使う。環境変数 AIPLC_NOTIFY=0 の間は、通知センターには出さない
- 案件の名前を出すのは、state_reader で題名を出してよいと決めた案件だけ（判定は ppm_state.py と同じ。説明は
  ppm/README_ppm_state.md）。ほかの案件・案件の無い会話・判定できないときは、名前の無い文にする
- 知らせに失敗しても、足した行は残る

終了コード: 0＝できた（入れる一覧が無いときを含む）／1＝消す行が見つからない・1つに決まらない／2＝書かずに止まった
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
MAX_TEXT = 100
TRIES = 20
PLAIN = "答えを待っています"
NOTIFY_SCRIPT = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"


def _todo_waiting():
    name = "ppm_todo_waiting"  # todo_summary.py と同じ名前で読み、同じモジュールを使い回す
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, HERE / "todo_waiting.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


tw = _todo_waiting()


class NoList(Exception):
    """入れる一覧が無い（エラーにしない）"""


def one_line(value: str, label: str, limit: int | None = MAX_TEXT) -> str:
    text = (value or "").strip()
    if not text:
        raise tw.ApplyError(f"{label}が空")
    if any(c in text for c in tw.LINE_BREAKS):
        raise tw.ApplyError(f"{label}は1行で書く")
    if "<!--" in text or "-->" in text:
        raise tw.ApplyError(f"{label}に <!-- と --> は使えない（後ろの行を読めなくなる）")
    if limit and len(text) > limit:
        raise tw.ApplyError(f"{label}が長い（{len(text)}字）。{limit}字までにする")
    return text


def case_label(layer: str, root: Path) -> tuple[str, str]:
    """案件の (表示名, ID)。intent.yaml が読めなければ止まる"""
    try:
        import yaml
    except ImportError:
        raise tw.ApplyError("PyYAML が無いので intent.yaml を読めない（pip install pyyaml）。--name で仕事の名前を渡してもよい") from None
    path = Path(root) / layer / "intent.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise tw.ApplyError(f"案件の intent.yaml を読めない: {path}（{type(exc).__name__}）") from None
    data = data if isinstance(data, dict) else {}
    scope = str(data.get("scope_id") or "").strip()
    name = str(data.get("display_name") or data.get("scope_name") or scope).strip()
    if not scope:
        raise tw.ApplyError(f"intent.yaml に案件の ID（scope_id）が無い: {path}")
    return one_line(name, "案件の名前", None), one_line(scope, "案件の ID")


def make_body(name: str, scope: str | None, text: str, now: datetime) -> str:
    """行の本文。読むときに名前・ID・質問へ分けられるよう、区切りと紛らわしい「）：」（案件の無い行の名前では「：」）は半角にする"""
    name = name.replace("）：", "）:")
    if scope is None:
        name, text = name.replace("：", ":"), text.replace("）：", "）:")
    who = f"{name}（{scope}）" if scope else name
    body = f"{who}：{text}（{now.month}/{now.day} {now:%H:%M} から答え待ち）"
    m = next(filter(None, (p.match(body) for p in tw.QUESTION_RES)), None)
    if not m or (m["name"], m.groupdict().get("scope"), m["question"]) != (name, scope, text):
        raise tw.ApplyError("案件の名前か ID に、行の区切りと紛れる文字がある。--name で短い名前を渡す")
    return body


def waiting_heading(text: str, cfg: dict) -> int | None:
    """待ちの節の見出しの行（0 始まり）"""
    return next((s["line"] - 1 for s in tw.ppm_files().parse_todo(text, cfg)["sections"] if s["kind"] == "waiting"), None)


def insert(text: str, body: str, cfg: dict) -> str:
    """待ちの節の最後の行の後ろ（行が無ければ見出しの下）に1行足した全文"""
    if not tw._plain_newlines(text):
        raise tw.ApplyError("TODO の一覧に \\n 以外の改行の文字がある。行の位置がずれるので書かない（手で直す）")
    head = waiting_heading(text, cfg)
    if head is None:
        raise NoList(f"TODO の一覧に「{cfg['todo']['waiting_section']}」の節が無い")
    lines = text.split("\n")
    parsed = tw.ppm_files().parse_todo(text, cfg)["sections"]
    end = next((s["line"] - 1 for s in parsed if s["line"] - 1 > head), len(lines))
    inside = [it for it in tw.parse_waiting(text, cfg) if head < it["start"] < end]
    if inside:
        at = inside[-1]["end"]
    else:
        at = head + 2 if head + 1 < end and not lines[head + 1].strip() else head + 1
    new = "\n".join(lines[:at] + [f"- {body}" + ("\r" if lines[head].endswith("\r") else "")] + lines[at:])
    before = [it["body"] for it in tw.parse_waiting(text, cfg)]
    after = [it["body"] for it in tw.parse_waiting(new, cfg)]
    if len(after) != len(before) + 1 or body not in after:
        raise tw.ApplyError("足した後の一覧が合わない。書かない")
    return new


def update(todo: Path, root: Path, change) -> tuple[bool, object]:
    """ロックの中で読み、change(全文) → (新しい全文 か None, 返り値) を書く。間に書かれたら読み直す"""
    with tw.locked(todo, root):
        for _ in range(TRIES):
            text = tw._read(todo)
            new, value = change(text)
            if new is None or new == text:
                return False, value
            if tw._read(todo) != text:
                continue
            tw._write_atomic(todo, new, root)
            return True, value
    raise tw.ApplyError("TODO の一覧が続けて書き換えられていて書けない。少し待ってやり直す")


def questions(text: str, cfg: dict) -> list[dict]:
    """この道具が書いた行（todo_waiting の行の形に、分けた scope を足す）"""
    parsed = {q["key"]: q for q in tw.open_questions(text, cfg)}
    return [dict(it, scope=parsed[it["key"]]["scope"]) for it in tw.parse_waiting(text, cfg) if it["key"] in parsed]


def add(todo: Path, root: Path, cfg: dict, body: str) -> tuple[bool, str]:
    def change(text):
        for it in tw.parse_waiting(text, cfg):
            if it["body"] == body:
                return None, it["key"]
        return insert(text, body, cfg), tw.item_key(body)
    return update(todo, root, change)


def done(todo: Path, root: Path, cfg: dict, key: str | None, scope: str | None) -> tuple[bool, object]:
    def change(text):
        rows = questions(text, cfg)
        hit = [q for q in rows if q["key"] == key] if key else [q for q in rows if q["scope"] == scope]
        if len(hit) != 1:
            return None, hit
        if len(hit[0]["lines"]) > 1:
            raise tw.ApplyError("質問の行の下にメモが書かれているので消さない。メモをどうするかを本人に聞く: "
                                + " / ".join(l.strip() for l in hit[0]["lines"][1:]))
        new, _ = tw.apply(text, {"todo_sha256": tw.approval_sha(text, cfg),
                                 "items": [{"key": hit[0]["key"], "action": "delete"}]}, cfg)
        return new, hit
    return update(todo, root, change)


def leave_note(root: Path, data: dict | None) -> bool:
    """「決めること」の画面のために、この会話が次に出す質問の補足を残す（None なら消す）。残せなくても質問は止めない"""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    path = Path(root) / ".claude" / "db" / "decision_inbox" / "inbox.py"
    try:
        if not session or not path.is_file():
            return False
        spec = importlib.util.spec_from_file_location("aiplc_decision_inbox", path)
        inbox = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(inbox)
        return bool(inbox.clear_note(session) if data is None else inbox.note(session, data))
    except Exception:  # noqa: BLE001 — 画面の都合で質問を止めない
        return False


def notify_on(root: Path) -> bool:
    """設定（waiting_question.notify）で知らせると決めているか。読めなければ知らせない"""
    try:
        import yaml
        data = yaml.safe_load((Path(root) / ".ai-plc" / "config.yaml").read_text(encoding="utf-8"))
        return data["waiting_question"]["notify"] is True
    except Exception:  # noqa: BLE001
        return False


def public_name(layer: str | None, here: Path, root: Path, cfg: dict, todo: Path) -> str | None:
    """知らせに出してよい案件の名前。出してよいと確かめられなければ None（判定に失敗したときも None）"""
    if not layer:
        return None
    try:
        ps = tw.load_sibling("ppm", "ppm_state.py", "ppm_state")
        text = tw._read(todo)
        cases = ps.Cases(tw.ppm_files().parse_todo(text, cfg), text, Path(root).resolve(), None, False)
        folder = (Path(here) / layer).resolve()
        # 判定はこのリポジトリの案件のファイルで行う。別の場所（ほかの worktree など）の写しなら、親を確かめられないので出さない
        intent = cases.read_folder(folder) if folder.is_relative_to(cases.root) else {}
        if not cases.show(str(intent.get("scope_id") or "").strip()):
            return None
        return ps.clean(str(intent.get("display_name") or intent.get("scope_name") or "")) or None
    except Exception:  # noqa: BLE001
        return None


def notify(label: str) -> bool:
    """Mac の通知センターに1件出す。出せない環境・失敗は黙って False（行はもう書いてある）"""
    if os.environ.get("AIPLC_NOTIFY", "1") == "0" or sys.platform != "darwin" or not shutil.which("osascript"):
        return False
    try:
        return subprocess.run(["osascript", "-e", NOTIFY_SCRIPT, "答えを待っている質問が増えました", label],
                              capture_output=True, timeout=5).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def asked(args, here: Path) -> tuple[str, str, str | None]:
    """add の引数から (質問の要点, 案件か話の名前, 案件の ID)"""
    text = one_line(args.text, "質問の要点")
    return (text, *(case_label(args.layer, here) if args.layer else (one_line(args.name, "名前"), None)))


def note_of(args, text: str, name: str, scope: str | None, key: str | None) -> dict:
    return {"title": text, "case": name, "scope": scope, "todo_key": key,
            "summary": args.point, "cautions": args.caution, "docs": args.doc}


def show(rows: list[dict]) -> None:
    for q in rows:
        print(f"{q['key']}  {q['body']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record questions waiting for a human answer in the TODO list.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=None, help="リポジトリのルート（既定は導入先のリポジトリか今のフォルダ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", parents=[common], help="質問を1行足す")
    who = a.add_mutually_exclusive_group(required=True)
    who.add_argument("--layer", help="案件のフォルダ（リポジトリから見たパスか絶対パス）")
    who.add_argument("--name", help="案件の無い会話のとき、何の話かの名前")
    a.add_argument("text", help="質問の要点")
    a.add_argument("--point", help="判断に要る要点（「決めること」の画面だけに出す）")
    a.add_argument("--caution", action="append", default=[], help="注意点（画面だけに出す。何回でも）")
    a.add_argument("--doc", action="append", default=[], help="読む資料の Markdown（リポジトリから見たパス。何回でも）")
    d = sub.add_parser("done", parents=[common], help="答えが届いた質問の行を消す")
    which = d.add_mutually_exclusive_group(required=True)
    which.add_argument("key", nargs="?")
    which.add_argument("--layer")
    sub.add_parser("list", parents=[common], help="答えを待っている質問の一覧")
    args = ap.parse_args(argv)
    try:
        pf = tw.ppm_files()
        here = pf.find_root(args.root)
        root, cfg = pf.context(tw.shared_root(here) if args.root is None else here)
        todo = pf.todo_path(root, cfg)
        if args.cmd == "done":
            leave_note(root, None)
        if not cfg["todo"]["waiting_section"]:
            raise NoList("待ちの節を使わない設定になっている")
        if not todo.exists():
            raise NoList("TODO の一覧がまだ無い")
        if args.cmd == "list":
            rows = questions(tw._read(todo), cfg)
            show(rows)
            if not rows:
                print("答えを待っている質問は無い")
            return 0
        if args.cmd == "add":
            text, name, scope = asked(args, here)
            body = make_body(name, scope, text, datetime.now())
            wrote, key = add(todo, root, cfg, body)
            print(f"{key}  {body}" + ("" if wrote else "  ※同じ行がもうある"))
            leave_note(root, note_of(args, text, name, scope, key))
            if wrote and notify_on(root):
                shown = public_name(args.layer, here, root, cfg, todo)
                print(f"通知に使う文: {PLAIN}" + (f"：{shown}" if shown else ""))
                notify(shown or "どの案件かは、一覧で確認してください")
            return 0
        scope = case_label(args.layer, here)[1] if args.layer else None
        wrote, hit = done(todo, root, cfg, args.key, scope)
    except NoList as exc:
        if args.cmd == "add":  # 一覧を使わない環境でも、画面の補足は残す
            try:
                leave_note(root, note_of(args, *asked(args, here), None))
            except tw.ApplyError:
                pass
        print({"list": "答えを待っている質問は無い", "done": "消す行は無い",
               "add": "一覧には入れていない。質問はそのまま出す"}[args.cmd] + f"（{exc}）")
        return 0
    except (tw.ApplyError, ImportError, OSError, ValueError) as exc:  # PpmConfigError は ValueError の仲間
        print(f"[HOLD] {exc}", file=sys.stderr)
        return 2
    if wrote:
        print(f"消した: {hit[0]['body']}")
        return 0
    if hit:
        print("この案件の質問が2行以上ある。消す行の key を指定する", file=sys.stderr)
        show(hit)
    else:
        print("消す行が見つからない（もう消えているか、書き直されている）。list で確かめる", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
