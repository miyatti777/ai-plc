---
description: "ポートフォリオ層: 下書きを正本に反映する。判定待ちの下書きを見せ、本人が採用した分だけを、設定した置き場（portfolio.dir）の正本に入れる"
argument-hint: "依頼（例: 判定待ちの下書きを見せて／この決めごとを下書きに入れて）"
allowed-tools: Read, Write, Edit, Glob, Grep, Bash, AskUserQuestion
---

Read the skill at `.claude/skills/ppm-apply/SKILL.md` and execute it.

Request: $ARGUMENTS

Steps:
1. Run `date` alone. If the tool says the place is not configured, relay the guidance and stop.
2. If asked to add a draft, write the body to a scratch file and run `python3 .claude/skills/ppm-apply/ppm_apply.py new ...`. Never write to the canonical folder directly.
3. Run `python3 .claude/skills/ppm-apply/ppm_apply.py list` and show the pending drafts in plain Japanese (target, gist, evidence, freshness, private-word marks). Private cases by title only.
4. Ask adopt/reject one draft at a time, putting the gist in the question text. Only after the user's explicit answer, create the approval file with `template` and fill decision, approved_at and owner_words (verbatim). Set private_ok to true only when the user explicitly allowed it for that draft.
5. Run `plan` and show the result, then `apply --yes`. If anything stops, report the reason and write nothing more.
6. Read back what was written and report it. Do not commit or push; leave that to the user's own repository rules.
