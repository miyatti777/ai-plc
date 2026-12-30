#!/usr/bin/env python3
"""「決めること」の画面のための hook を、Claude Code の設定に入れる・外す。使う人が自分で実行する（AI は実行しない）。

    python3 .claude/db/decision_inbox/setup.py            # 入れると設定がどう変わるかを表示するだけ
    python3 .claude/db/decision_inbox/setup.py --write    # 入れる
    python3 .claude/db/decision_inbox/setup.py --remove   # 外す

書き換えるのは .claude/settings.local.json の hooks だけ（この PC だけの設定）。
書く前に、記録の置き場（inbox.py の state_dir）に控えを作る（リポジトリの中に置くと commit に混ざるため）。
"""
import argparse
import json
import os
import shlex
import sys
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox  # noqa: E402

MARK = "decision_inbox/inbox.py"
# ファイルが無いときは何もしない（Python に任せると終了コード 2 になり、質問が止まる）。exec は、会話が終わったことを hook が気づくため
PYTHON = shlex.quote(sys.executable)
COMMAND = f'f="$CLAUDE_PROJECT_DIR/.claude/db/decision_inbox/inbox.py"; [ -f "$f" ] && [ -x {PYTHON} ] && exec {PYTHON} "$f" hook; exit 0'
WANT = {"PreToolUse": ("AskUserQuestion", 10), "PermissionRequest": ("AskUserQuestion", 86400), "PostToolUse": ("AskUserQuestion", 10), "UserPromptSubmit": (None, 10)}


def without(settings):
    hooks = {}
    for event, groups in (settings.get("hooks") or {}).items():
        kept = []
        for g in groups:
            rest = [h for h in g.get("hooks", []) if MARK not in str(h.get("command"))]
            if rest or not g.get("hooks"):
                kept.append(dict(g, hooks=rest) if g.get("hooks") else g)
        if kept or not groups:
            hooks[event] = kept
    out = dict(settings, hooks=hooks)
    if not hooks and not settings.get("hooks") == {}:
        out.pop("hooks")
    return out


def with_hooks(settings):
    out = without(settings)
    hooks = dict(out.get("hooks") or {})
    for event, (matcher, timeout) in WANT.items():
        group = {"hooks": [{"type": "command", "command": COMMAND, "timeout": timeout}]}
        if matcher:
            group = dict(matcher=matcher, **group)
        hooks[event] = [*hooks.get(event, []), group]
    return dict(out, hooks=hooks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--file", type=Path, default=None, help="設定ファイル（既定は、導入先の .claude/settings.local.json）")
    a = ap.parse_args()
    if not a.file:
        home = Path(__file__).resolve().parents[2]
        if home.name != ".claude":
            sys.exit("プロジェクトの .claude/db/decision_inbox/ に置いてから実行してください（README の「入れ方」）。")
        a.file = home / "settings.local.json"
    try:
        old = json.loads(a.file.read_text(encoding="utf-8")) if a.file.exists() else {}
        assert isinstance(old, dict)
    except (ValueError, AssertionError):
        sys.exit(f"設定ファイルを読めないので、何も変えていません: {a.file}")
    new = without(old) if a.remove else with_hooks(old)
    if new == old:
        return print("変更はありません。")
    print(f"対象: {a.file}")
    for event in WANT:
        print(f"  {event}: {'この画面の hook を外す' if a.remove else 'この画面の hook を1つ足す'}")
    print("ほかの設定は変えません。")
    if not (a.write or a.remove):
        return print("まだ書いていません。入れるときは --write を付けて実行してください。")
    if a.file.exists():
        keep = inbox.state_dir() / f"{a.file.name}.bak-{datetime.now():%Y%m%d%H%M%S%f}"
        with open(os.open(keep, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(a.file.read_bytes())
        print(f"控え: {keep}")
    target = a.file.resolve()
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, target.stat().st_mode & 0o777 if target.exists() else 0o600)
    os.replace(tmp, target)
    print("外しました。" if a.remove else "入れました。今動いている会話にも効くことがあります。")


if __name__ == "__main__":
    main()
