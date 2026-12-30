---
description: "設定した手元のフォルダ（議事録・文字起こし）から、この案件に関連する会議を探して Documents/meetings に取り込む（既定は一覧だけ。書くのは頼まれたとき）"
argument-hint: "[Layer のパス] [絞り込みや期間]"
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
---

Read the skill at `.claude/skills/plc-meeting/SKILL.md` and execute it.

Request: $ARGUMENTS

Steps:
1. Resolve the Layer (path in the request, else the Layer last handled in this conversation). If its `intent.yaml` has no `inbound`, or `.ai-plc/inbound_sources.yaml` is missing, say so in one line and offer the SKILL's first-time setup; import nothing.
2. List first: `python3 .claude/skills/plc-meeting/plc_meeting.py --layer <Layer>`; show the candidates (date, title, source, full or header only, excluded, already imported).
3. Write only when the user asks (`--write`). Then add `<target_subdir>/index.md` to context.yaml once, and report written, skipped and unreachable sources by id (never their paths).
