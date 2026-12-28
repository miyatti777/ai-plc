---
name: ppm-portfolio
description: ポートフォリオ層・仕事の全体像の更新。各案件の記録と本人の報告から新しい版を下書きに作り、本人の OK の後に ppm-apply で反映する。
---

# Codex adapter: ppm-portfolio

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/ppm-portfolio/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. 作るのは下書きまで。正本に入れるのは `$ppm-apply` の手順だけ。
3. TODO の一覧・WillDo・Layer・Registry を変えない。commit・push はしない。
4. 正本が欠ける場合は実行せず、欠落内容を報告する。
