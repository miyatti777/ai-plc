---
name: ppm-business
description: ポートフォリオ層・業務プロジェクトの状況の文書。Registry の業務プロジェクトごとに、案件の表と短い要約を business_status.md に書く。終業（ppm-close）の最後にも、表と置き場がある環境でだけ動く。
---

# Codex adapter: ppm-business

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/ppm-business/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. 道具は正本の `.claude/skills/ppm-business/business_status.py`（既定は読むだけ。`--write` のときだけ状況の文書を書く。`--check` は書ける環境かを終了コードで返す）。
3. Registry・Layer には書かない。commit・push はしない。
4. 正本が欠ける場合は実行せず、欠落内容を報告する。
