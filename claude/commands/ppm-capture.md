---
description: "ポートフォリオ層: 差し込みの「やること」を振り分けて記録する（今日中に実害→今日の日記の緊急／期日あり→その日の日記／期日なし→TODO の一覧の進行中か雑務／将来の案件→いつかやる／迷ったら明日）。今日の WillDo には足さない。長い文脈・文字起こし→合う案件を当てて Documents/meetings へ／inbox→Drive の新着の会議を取り込む（設定したときだけ）"
argument-hint: "やること（1〜2行） | 文字起こしのファイルか貼り付け | inbox"
allowed-tools: Read, Edit, Write, Bash, Glob, Grep
---

Read the skill at `.claude/skills/ppm-capture/SKILL.md` and execute it.

Input to capture: $ARGUMENTS

Steps:
0. Check the input shape first. `inbox` → read `.claude/skills/ppm-capture/inbox.md` and follow it instead of the steps below. Several short, independent to-dos, one per line → run the steps below for each. Other long context (3+ lines, over 120 characters, a file, a transcript) → follow the SKILL's 文脈の取り込み (candidates → draft → the user chooses → apply) instead of the steps below. Never write to a Layer before the user chooses.
1. Run `date +%Y-%m-%d` alone to fix today and tomorrow.
2. Rewrite the input into one plain line (the SKILL's P1–P6 check) before routing.
3. Route: urgent (ask the user first) → today's diary 緊急 / has a day → that day's diary 予定タスク / no day: future project → `python3 .claude/db/plc_query.py someday-add`, running project → TODO list in-progress section, small chore → TODO list misc section / unsure → tomorrow's diary. AIPM Layers → point to /pm-suggest and stop.
4. NEVER add to today's WillDo. Find places only through `.claude/skills/ppm/ppm_files.py`; create a missing diary from the template via `ppm_files.load_template`; ask before creating a missing TODO list.
5. Report the destination and the reason in one line.
