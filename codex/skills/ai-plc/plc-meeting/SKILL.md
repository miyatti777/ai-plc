---
name: plc-meeting
description: AI-PLC の1つの案件に、設定した手元のフォルダ（会議の議事録・文字起こし）から関連する会議を探して Documents/meetings に取り込む。既定は一覧だけ、頼まれたときだけ --write で書く。
---

# Codex adapter: plc-meeting

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/plc-meeting/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. `.ai-plc/inbound_sources.yaml` に書かれた情報源の場所（パス）を、会話や成果物に写さない。情報源は id で示す。
3. 書くのは利用者が取り込むと言ったときの `--write` だけ。リポジトリの外の情報源を読むのに許可が要る環境では、利用者の許可を得てから実行する。案内する入口は `$skill-name` に読み替えて示す。
4. 正本が欠ける場合は実行せず、欠落内容を報告する。
