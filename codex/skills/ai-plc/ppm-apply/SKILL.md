---
name: ppm-apply
description: ポートフォリオ層・下書きを正本に反映する。全体像・更新ルールの新しい版と決めごとの追記を下書きに置き、本人が採用した分だけを設定した置き場に入れる。
---

# Codex adapter: ppm-apply

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/ppm-apply/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. 道具は正本の `.claude/skills/ppm-apply/ppm_apply.py`。正本への書き込みは、本人が採用を明示した後の `apply --yes` だけ。
3. commit・push はしない。
4. 正本が欠ける場合は実行せず、欠落内容を報告する。
