#!/usr/bin/env python3
"""task-complete フローの helper: backlog.yaml の該当タスクを completed にする。

使い方:
  complete_task.py check  --backlog <path> --task <id>
  complete_task.py apply  --backlog <path> --task <id> [--result <text>]
  complete_task.py verify --backlog <path> --task <id>

方針:
- 書き換えは対象タスクのブロック内の status / completed_at / result だけ。コメントや他のタスクには触らない（テキストの最小手術）
- 書き込み前に、書き換え後の全体を YAML として読み直し、「対象タスクの3欄以外は書き換え前と一致する」ことを確かめてから、原子的に置き換える
- 既に completed のタスクへの apply は変更なしで正常終了（冪等）。cancelled は拒否する
終了コード: 0 正常 / 4 失敗（理由は stderr）
依存: Python 3.9+ と PyYAML のみ。
"""
import argparse
import copy
import datetime
import json
import os
import re
import stat
import sys
import tempfile

import yaml


def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(4)


def today_local():
    return datetime.datetime.now().strftime("%Y-%m-%d")


def load_backlog(path):
    if not os.path.exists(path):
        fail(f"backlog が見つかりません: {path}")
    try:
        with open(path, encoding="utf-8", newline="") as f:   # 改行（LF / CRLF）を変えずに読む
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        fail(f"backlog を読めません: {e}")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        fail(f"backlog の YAML が読めません: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        fail("backlog に tasks の一覧がありません")
    return text, data


def find_task(data, task_id):
    for t in data["tasks"]:
        if isinstance(t, dict) and t.get("id") == task_id:
            return t
    fail(f"タスクが見つかりません: {task_id}")


def cmd_check(args):
    _, data = load_backlog(args.backlog)
    t = find_task(data, args.task)
    print(json.dumps({"task": args.task, "name": t.get("name"), "status": t.get("status")}, ensure_ascii=False))
    return 0


def cmd_verify(args):
    _, data = load_backlog(args.backlog)
    t = find_task(data, args.task)
    if t.get("status") != "completed":
        fail(f"タスク {args.task} の status が completed ではありません: {t.get('status')}")
    if not t.get("completed_at"):
        fail(f"タスク {args.task} に completed_at がありません")
    print(json.dumps({"task": args.task, "status": "completed", "completed_at": str(t["completed_at"])}, ensure_ascii=False))
    return 0


def find_block(lines, task_id):
    """tasks の一覧の中で `- id: <task_id>` の行から、そのタスクのブロックの [開始, 終了) を返す。"""
    id_re = re.compile(r"^(\s*)-\s+id:\s*[\"']?" + re.escape(task_id) + r"[\"']?(?:\s+#.*|\s*)$")
    start = None
    item_indent = None
    for i, line in enumerate(lines):
        m = id_re.match(line)
        if m:
            start = i
            item_indent = len(m.group(1))
            break
    if start is None:
        fail(f"テキスト上でタスクの行が見つかりません: {task_id}")
    end = len(lines)
    sibling_re = re.compile(r"^\s{0," + str(item_indent) + r"}-\s")
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if line.strip() == "":
            continue
        if re.match(r"^\S", line) or sibling_re.match(line):
            end = j
            break
    return start, end, item_indent


# 1行の値（引用符つき・なし）と、行末の空白とコメント
VALUE = r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|(?:(?!\s#)[^\r\n])*?)"""
TAIL = r"(?P<tail>(?:\s+#[^\r\n]*)?)\s*$"


def field_re(key):
    return re.compile(rf"^(?P<indent>\s+){key}:(?:\s+{VALUE})?{TAIL}")


def line_end(line):
    return "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""


def cmd_apply(args):
    text, data = load_backlog(args.backlog)
    task = find_task(data, args.task)
    status = task.get("status")
    if status == "completed":
        print(json.dumps({"task": args.task, "changed": False, "status": "completed"}, ensure_ascii=False))
        return 0
    if status == "cancelled":
        fail(f"タスク {args.task} は cancelled のため completed にはしません")
    today = today_local()
    lines = text.splitlines(keepends=True)
    start, end, _ = find_block(lines, args.task)
    patterns = {k: field_re(k) for k in ("status", "completed_at", "result")}
    at = {}
    for j in range(start, end):
        for key, pattern in patterns.items():
            if key not in at and pattern.match(lines[j]):
                at[key] = j
    if "status" not in at:
        fail(f"タスク {args.task} のブロックに status の行がありません")
    indent = patterns["status"].match(lines[at["status"]]).group("indent")
    eol = next((line_end(l) for l in lines if line_end(l)), "\n")
    values = {"status": "completed", "completed_at": f'"{today}"'}
    if args.result:
        values["result"] = json.dumps(args.result, ensure_ascii=False)
    after, new_lines = at["status"], []
    for key, value in values.items():
        if key in at:   # 行末のコメントは残す
            j = at[key]
            lines[j] = f"{indent}{key}: {value}{patterns[key].match(lines[j]).group('tail')}{line_end(lines[j])}"
        else:
            new_lines.append(f"{indent}{key}: {value}{eol}")
    if new_lines:
        if not line_end(lines[after]):
            lines[after] += eol
        lines[after + 1:after + 1] = new_lines
    new_text = "".join(lines)
    # 書き込み前の照合: 全体を読み直し、対象タスクの3欄以外が一致すること
    try:
        new_data = yaml.safe_load(new_text)
    except yaml.YAMLError as e:
        fail(f"書き換え後の YAML が読めません（書き込みはしません）: {e}")
    expected = copy.deepcopy(data)
    et = find_task(expected, args.task)
    et["status"] = "completed"
    et["completed_at"] = today
    if args.result:
        et["result"] = args.result
    if json.dumps(new_data, sort_keys=True, ensure_ascii=False, default=str) != json.dumps(expected, sort_keys=True, ensure_ascii=False, default=str):
        fail("書き換え後の内容が想定と一致しません（書き込みはしません）")
    # 原子的に置き換える
    d = os.path.dirname(os.path.abspath(args.backlog))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".backlog-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            os.chmod(tmp, stat.S_IMODE(os.stat(args.backlog).st_mode))   # 元のファイルの権限を引き継ぐ
            f.write(new_text)
        os.replace(tmp, args.backlog)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        fail(f"backlog への書き込みに失敗しました: {e}")
    print(json.dumps({"task": args.task, "changed": True, "status": "completed", "completed_at": today}, ensure_ascii=False))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="complete_task")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "apply", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--backlog", required=True)
        p.add_argument("--task", required=True)
        if name == "apply":
            p.add_argument("--result", default="")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        return cmd_check(args)
    if args.cmd == "apply":
        return cmd_apply(args)
    return cmd_verify(args)


if __name__ == "__main__":
    sys.exit(main())
