---
name: ppm-registry
description: AI-PLC Project Registry（.claude/db/ai_plc.db）の照会と追加、Program・業務プロジェクトの整理（改名・移動・付け替え・終了）と所属の反映。「Registry見せて」「プロジェクト一覧」「業務プロジェクトの名前を変えて」「所属を反映して」で使用する。
---

# Codex adapter: ppm-registry

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/ppm-registry/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. コマンドとデータは正本に記載された `.claude/db/` 配下（`plc_query.py`・`business_registry.py`・`ai_plc.db`）を使用する。
3. 照会（dashboard / projects / tasks / SELECT）は自由に実行してよい。add-project / add-task / UPDATE はユーザーが求めた範囲だけ実行する。`business_registry.py` の書き込みは、予定を見せて確認を得てから `--yes` を付ける。
4. 正本が欠ける場合は実行せず、欠落内容を報告する。
