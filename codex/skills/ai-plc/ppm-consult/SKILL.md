---
name: ppm-consult
description: ポートフォリオ層・今どの仕事をやるべきか、どう進めるかの相談。今やるべき1〜3件と理由・進め方・開始文を返す。読み取り専用。
---

# Codex adapter: ppm-consult

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/ppm-consult/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. 道具は正本の `.claude/skills/ppm-consult/consult_inputs.py`（読み取り専用。部品は `.claude/skills/ppm/` ほか日次のスキル）。TODO の一覧・WillDo・Layer・Registry には書かない。
3. 決まったことの反映は、正本の「決まったら渡して止まる」の入口を `$` の形で案内して止まる。
4. 正本が欠ける場合は実行せず、欠落内容を報告する。
