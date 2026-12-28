---
name: plc-local
description: AI-PLC の案件のタスクを手元の LLM（OpenWork）に渡し、結果を戻す。LocalLLM 限定の案件は進捗だけを受け取る。「手元のLLMに渡して」「手元のLLMから戻して」「進捗を受け取って」で使用。
---

# Codex adapter: plc-local

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/plc-local/SKILL.md` を最後まで読み、その手順を正本として実行する。つなぎ先は `.ai-plc/config.yaml` の `local_llm:` で決まる。
2. LocalLLM 限定の案件では、資料・成果物・Mac の利用者 `localllm` のホームを読まない。sudo を使わない。
3. 正本が欠ける場合は実行せず、欠落内容を報告する。
