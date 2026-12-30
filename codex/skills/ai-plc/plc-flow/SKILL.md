---
name: plc-flow
description: 決まった手順のフロー（.claude/flows/ の YAML 定義）を探し、名前で実行・再開する。「◯◯のフローを流して」「この手順をフローにして」で使用する。
---

# Codex adapter: plc-flow

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/plc-flow/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. ランナーは installer の対象外。AI-PLC リポジトリの `experimental/plc-flow` を `tools/plc-flow` に手でコピーしたときだけ、`tools/plc-flow/runner.py` を使う。無ければ正本のとおりコピー手順を伝えて止める。
3. llm の工程は、Codex から呼んでも `claude -p`（または定義に書いた手元の Ollama）で動く。Codex のモデルには替えない。`claude` が無い環境では、llm の工程の無いフローだけを使う。
4. gate の答えは利用者の明確な回答だけを渡す。
5. 正本が欠ける場合は実行せず、欠落内容を報告する。
