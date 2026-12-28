#!/usr/bin/env python3
"""Per-operation commands for a brought-in addon (contract v0.12 AddonCommandPlan; v0.13 adds ask_examples).

An addon that declares `command_prefix` next to its operations gets one thin command per operation:
`.claude/commands/<prefix>-<operation>.md` (and, where the Codex adapters are installed,
`.agents/skills/ai-plc/<prefix>-<operation>/SKILL.md`). Each file is a fixed template of the core that calls the
shared entry (plc-addon-op) with the addon id and the operation name. The only text of the addon that goes into it
is the operation's ask_examples (contract v0.13): short phrases whose shape plc_addon.py has checked, placed inside
the fixed description so that a consultation that does not name the operation is routed to it. An operation without
ask_examples gets the same file as before v0.13.

`plan` and `list` only read. `apply` writes exactly the plan whose digest the caller passes with --confirm (the caller
shows the plan to the human and gets a confirmation first). Nothing here deletes a file: commands that are no longer
declared are returned as candidates for the human to remove.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import plc_addon as base            # noqa: E402
import plc_addon_select as selector  # noqa: E402

GENERATOR = "plc_addon_commands v1"
MARKER = re.compile(r"<!-- ADDON_COMMAND: addon_id=(\S+) operation=(\S+) generator=plc_addon_commands v\d+ -->")
ADDON_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
COMMANDS_DIR = ".claude/commands"
SKILLS_DIR = ".claude/skills"
CODEX_DIR = ".agents/skills/ai-plc"
MAX_FILE_BYTES = 64 * 1024

COMMAND_TEMPLATE = """---
description: "{description}"
argument-hint: "[頼みたいこと]"
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
---
{marker}

Read the skill at `.claude/skills/plc-addon-op/SKILL.md` and execute it for one operation: addon `{addon_id}`, operation `{operation}`.

Request: {addon_id} {operation} $ARGUMENTS
"""

COMMAND_DESCRIPTION = "{name}: 持ち込みのアドオン {addon_id} の操作 {operation}（/plc-addon-op 経由。このアドオンのある Layer だけ）"
CODEX_DESCRIPTION = "持ち込みのアドオン {addon_id} の操作 {operation} を呼ぶ入口（plc-addon-op 経由）。このアドオンのある Layer だけ。"
# contract v0.13: with ask_examples, the description also says which consultations go through this operation
EXAMPLES_READ = "次のような相談は、アドオンのファイルを直接読んで答えず、この操作を通す:{examples}"
EXAMPLES_WRITE = "次のような頼みごとは、この操作を通す（書く前に確定を聞く）:{examples}"

CODEX_TEMPLATE = """---
name: {name}
description: {codex_description}
---
{marker}

# Codex adapter: {name}

1. [Codex実行環境の読み替え](../references/codex-runtime.md)を読み、リポジトリルートの `.claude/skills/plc-addon-op/SKILL.md` を最後まで読んで正本として使う。
2. 正本の「操作を1つ実行する」を、アドオン `{addon_id}` の操作 `{operation}` に対して行う。「最初に確かめる」を省かない。
"""


class Held(Exception):
    pass


def _marker(addon_id, operation):
    return "<!-- ADDON_COMMAND: addon_id=%s operation=%s generator=%s -->" % (addon_id, operation, GENERATOR)


def _repo_root(layer, repo_root):
    """The folder that holds .claude: the explicit one, or the nearest ancestor of the Layer."""
    if repo_root is not None:
        root = Path(repo_root).resolve(strict=True)
    else:
        root = next((p for p in Path(layer).resolve(strict=True).parents if (p / ".claude").is_dir()), None)
        if root is None:
            raise Held("no .claude folder above the Layer; pass --repo-root")
    if not (root / ".claude").is_dir() or (root / ".claude").is_symlink():
        raise Held("repo root has no .claude folder")
    return root


def _inside(root, relative):
    """root/relative, refusing symlinks on the way and anything that resolves outside the root."""
    path = root
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            raise Held("symlink in the command path: " + relative)
    if root not in path.resolve().parents:
        raise Held("command path leaves the repo root: " + relative)
    return path


def _read_marker(path):
    """(addon_id, operation) of a generated file, else None. Unreadable or large files are not generated files."""
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        found = MARKER.search(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    return (found.group(1), found.group(2)) if found else None


def generated(repo_root):
    """Every generated command file under the repo root: [{path, addon_id, operation}] (read-only)."""
    root = Path(repo_root).resolve(strict=True)
    rows = []
    folder = root / COMMANDS_DIR
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        owner = _read_marker(path)
        if owner:
            rows.append({"path": path.relative_to(root).as_posix(), "addon_id": owner[0], "operation": owner[1]})
    folder = root / CODEX_DIR
    for path in sorted(folder.glob("*/SKILL.md")) if folder.is_dir() else []:
        owner = _read_marker(path)
        if owner:
            rows.append({"path": path.relative_to(root).as_posix(), "addon_id": owner[0], "operation": owner[1]})
    return rows


def _descriptions(fields, writes, ask_examples):
    """(command description, Codex description). Without ask_examples they are the same text as before v0.13."""
    command, codex = COMMAND_DESCRIPTION.format(**fields), CODEX_DESCRIPTION.format(**fields)
    if not ask_examples:
        return command, codex
    for phrase in ask_examples:   # the declaration reader already checked these; never write an unchecked phrase
        if (not isinstance(phrase, str) or base.ASK_EXAMPLE_FORBIDDEN.search(phrase)
                or not base.MIN_ASK_EXAMPLE_CHARS <= len(phrase) <= base.MAX_ASK_EXAMPLE_CHARS):
            raise Held("ask example cannot be written into a command description")
    hint = (EXAMPLES_WRITE if writes else EXAMPLES_READ).format(examples="".join("「" + p + "」" for p in ask_examples))
    head, tail = command.split("（/plc-addon-op 経由。")
    return head + "。" + hint + "（/plc-addon-op 経由。" + tail, codex + hint + "。"


def _files(root, addon_id, prefix, operation, writes=False, ask_examples=None):
    name = prefix + "-" + operation
    fields = {"name": name, "addon_id": addon_id, "operation": operation, "marker": _marker(addon_id, operation)}
    fields["description"], fields["codex_description"] = _descriptions(fields, writes, ask_examples)
    files = [(COMMANDS_DIR + "/" + name + ".md", COMMAND_TEMPLATE.format(**fields))]
    if (root / CODEX_DIR).is_dir():
        files.append((CODEX_DIR + "/" + name + "/SKILL.md", CODEX_TEMPLATE.format(**fields)))
    return name, files


def plan(layer, *, repo_root=None, read_roots=None, common_root=None):
    """The command files to make for the Layer's brought-in addons. Reads only; writes nothing."""
    return _plan(layer, repo_root=repo_root, read_roots=read_roots, common_root=common_root)[0]


def _plan(layer, *, repo_root=None, read_roots=None, common_root=None):
    """(the plan, {path: content} of every planned file). Reads only; writes nothing."""
    contents = {}
    try:
        case = Path(layer).resolve(strict=True)
        root = _repo_root(case, repo_root)
        chosen = selector.selected_addons(case, read_roots=read_roots or [case], common_root=common_root)
        if chosen.get("route") == "held":
            return {"route": "held", "reason": "addon selection is held", "hold_reasons": chosen.get("hold_reasons"),
                    "writes": False}, {}
        existing = generated(root)
        layer_addons = [c["addon_id"] for c in chosen.get("case_addons") or []]
        files, notes, planned, seen = [], list(chosen.get("notes") or []), set(), {}
        declared = {}   # prefix -> the addons of this Layer that declare it
        for entry in chosen.get("case_addons") or []:
            if entry.get("operations") and entry.get("command_prefix"):
                declared.setdefault(entry["command_prefix"], set()).add(str(entry["addon_id"]))
        for entry in chosen.get("case_addons") or []:
            addon_id, prefix = entry["addon_id"], entry.get("command_prefix")
            if not entry.get("operations") or not prefix:
                continue
            if not isinstance(addon_id, str) or not ADDON_ID.fullmatch(addon_id):
                notes.append("addon_id をコマンドに書けない形なので作らない（" + str(addon_id)[:40] + "）")
                continue
            foreign = sorted({row["addon_id"] for row in existing
                              if Path(row["path"]).name != "SKILL.md" and Path(row["path"]).stem.startswith(prefix + "-")
                              and row["addon_id"] != addon_id} | (declared[prefix] - {addon_id}))
            for operation in entry["operations"]:
                name, targets = _files(root, addon_id, prefix, operation["name"], operation["writes"],
                                       operation.get("ask_examples"))
                for relative, content in targets:
                    path = _inside(root, relative)
                    owner = _read_marker(path)
                    if foreign:
                        status, why = "conflict", "接頭辞 " + prefix + " は別のアドオンも使っている（" + ", ".join(foreign) + "）"
                    elif name in seen and seen[name] != addon_id:
                        status, why = "conflict", "同じ名前のコマンドを別のアドオンも宣言している（" + seen[name] + "）"
                    elif (root / SKILLS_DIR / name).exists():
                        status, why = "conflict", "同じ名前のスキルがある（" + SKILLS_DIR + "/" + name + "）"
                    elif not path.exists() and not path.is_symlink():
                        status, why = "create", None
                    elif owner != (addon_id, operation["name"]):
                        status, why = "conflict", "同じ名前のファイルが既にあり、このアドオンのこの操作のために作ったものではない"
                    elif path.read_text(encoding="utf-8") == content:
                        status, why = "unchanged", None
                    else:
                        status, why = "update", None
                    row = {"path": relative, "command": name, "addon_id": addon_id, "operation": operation["name"],
                           "status": status, "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()}
                    if why:
                        row["reason"] = why
                    if operation.get("ask_examples"):   # the caller shows these with the file before the confirmation
                        row["ask_examples"] = list(operation["ask_examples"])
                    files.append(row)
                    contents[relative] = content
                    planned.add(relative)
                seen.setdefault(name, addon_id)
        remove_candidates = [row for row in existing if row["addon_id"] in layer_addons and row["path"] not in planned]
        to_write = [f for f in files if f["status"] in ("create", "update")]
        conflicts = [f for f in files if f["status"] == "conflict"]
        digest = hashlib.sha256(json.dumps([[f["path"], f["status"], f["sha256"]] for f in to_write],
                                           ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        return {"route": "command_plan", "repo_root": str(root), "files": files, "remove_candidates": remove_candidates,
                "conflicts": len(conflicts), "to_write": len(to_write),
                "confirm": digest if to_write and not conflicts else None, "notes": notes, "writes": False,
                "caller_must": "作るファイルの一覧を本人に示して確定を取ってから apply を呼ぶ。conflict が1件でもあれば作らない。"
                               "ask_examples のあるファイルは、説明文に入る例文も示す。"
                               "remove_candidates は消す候補の一覧で、この道具は消さない"}, contents
    except (Held, base.Held) as exc:
        return {"route": "held", "reason": str(exc), "writes": False}, {}
    except (OSError, ValueError) as exc:
        return {"route": "held", "reason": type(exc).__name__ + ": " + str(exc)[:200], "writes": False}, {}


def apply(layer, *, confirm, repo_root=None, read_roots=None, common_root=None):
    """Write the planned files when --confirm matches the current plan. Writes nothing if the plan has a conflict; never deletes."""
    current, planned = _plan(layer, repo_root=repo_root, read_roots=read_roots, common_root=common_root)
    if current["route"] != "command_plan":
        return current
    if current["conflicts"]:
        return {"route": "held", "reason": "the plan has conflicts; nothing written", "files": current["files"], "writes": False}
    if not current["to_write"]:
        return {"route": "command_applied", "written": [], "reason": "nothing to write", "writes": False}
    if not isinstance(confirm, str) or confirm != current["confirm"]:
        return {"route": "held", "reason": "confirm does not match the current plan; show the new plan and confirm again",
                "writes": False}
    root = Path(current["repo_root"])
    try:
        contents = {row["path"]: planned[row["path"]] for row in current["files"] if row["status"] in ("create", "update")}
        for row in current["files"]:   # a guard against a bug here; the confirm digest is what ties the plan to these bytes
            if row["path"] in contents and hashlib.sha256(contents[row["path"]].encode("utf-8")).hexdigest() != row["sha256"]:
                raise Held("planned content does not match the plan")
        written = []
        for relative, content in contents.items():
            path = _inside(root, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            _inside(root, relative)   # the parent just made must still be inside the root
            status = next(r["status"] for r in current["files"] if r["path"] == relative)
            with open(path, "x" if status == "create" else "w", encoding="utf-8") as handle:
                handle.write(content)
            written.append(relative)
        return {"route": "command_applied", "written": written, "remove_candidates": current["remove_candidates"],
                "writes": True}
    except (Held, OSError) as exc:
        return {"route": "held", "reason": type(exc).__name__ + ": " + str(exc)[:200], "writes": bool(locals().get("written"))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("action", choices=["plan", "apply", "list"])
    parser.add_argument("--layer")
    parser.add_argument("--repo-root")
    parser.add_argument("--read-root", action="append")
    parser.add_argument("--common-root")
    parser.add_argument("--confirm")
    args = parser.parse_args(argv)
    if args.action == "list":
        if not args.repo_root:
            parser.error("list needs --repo-root")
        result = {"route": "command_list", "generated": generated(args.repo_root), "writes": False}
    elif not args.layer:
        parser.error(args.action + " needs --layer")
    elif args.action == "plan":
        result = plan(args.layer, repo_root=args.repo_root, read_roots=args.read_root, common_root=args.common_root)
    else:
        result = apply(args.layer, confirm=args.confirm, repo_root=args.repo_root, read_roots=args.read_root,
                       common_root=args.common_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["route"] != "held" else 2


if __name__ == "__main__":
    sys.exit(main())
