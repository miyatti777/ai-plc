---
description: "ポートフォリオ層: 今どの仕事をやるべきか・どう進めるかの相談。今やるべき1〜3件と理由・進め方・開始文を返す。往復でき、読み取り専用"
argument-hint: "相談（例: 今日2時間ある。何やる？／手順書とアンケート、どっちが先？）"
allowed-tools: Read, Glob, Grep, Bash
---

Read the skill at `.claude/skills/ppm-consult/SKILL.md` and execute it.

Request: $ARGUMENTS

Steps:
1. Run `date` alone. Read the request for available time, mood/constraints, and cases to compare.
2. Run `python3 .claude/skills/ppm-consult/consult_inputs.py --json --now <current HH:MM> [--work ...] [--busy ... | --no-busy]`. If it returns `guide`, relay it and stop. If `calendar` is `auto` and a calendar tool is available, read today's events (read-only) and pass meetings as `--busy`; otherwise use the user's words or leave free time unknown.
3. Pick 1–3 cases with reasons grounded in the facts and the user's words; add how to proceed and a start prompt taken only from `items[].next.prompt`. Answer in plain Japanese without system terms; private cases by title only (use `--show-private` only after the user picks one).
4. If the user pushes back ("無理", "もっと短いの"), offer the next candidates in the same form.
5. When decided, point to the existing entry (/04-operation, /ppm-capture, /ppm-plan, /ppm-todo, /plc-lifecycle, /ppm-someday) and stop. Do not write any repository file and do not add rows to today's WillDo.
