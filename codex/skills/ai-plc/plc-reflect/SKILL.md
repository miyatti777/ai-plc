---
name: plc-reflect
description: いまの会話を振り返り、使ったスキル・ルールの修正案を採用案・却下・後回しに分けて出し、本人が選んだものだけを直す。2回起きた間違いは自動チェックやテストで防ぐ案を先に出す。頼まれたときだけ動く。作業中の訂正への対応には使わない。
---

# Codex adapter: plc-reflect

1. [Codex実行環境の読み替え](../references/codex-runtime.md)を読み、リポジトリルートの `.claude/skills/plc-reflect/SKILL.md` を最後まで読んで正本として使う。
2. 材料は現在の会話の中で見える範囲と、渡された Layer の backlog の `[reflect]` の行だけにする。Claude Code と Codex の会話の記録ファイル（`*.jsonl` など）は読まない。Claude の native memory を検索できないときは、その旨を報告に書く。
3. 本人が選ぶまでどのファイルも変えない。質問は現在の tool schema の質問UIで行う。
