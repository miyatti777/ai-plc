---
name: pm-sheets
description: "pm-sheets: WBS と ToDo のシートを backlog と成果物に合わせて最新にする。ずれを見る・案を出して確定後に書く・WBS の行を足す（AIPM ライトモードの Layer。一覧〔registers〕のある箱では節目と WBS の組も合わせ、全シートのずれを1回で一覧にし、全シートの差分を一度の確定で書く。タスクの完了と Inception の終わりには状態だけの更新と全シートのずれの一覧を自動で回す）"
---

# Codex adapter: pm-sheets

1. [Codex実行環境の読み替え](../references/codex-runtime.md)を読み、リポジトリルートの `.claude/skills/aipm-guided/ops/sheets.md` を最後まで読んで正本として使う。
2. 正本の「使える Layer」の確かめ方・動き・進め方・守ることをそのまま守る。書く操作は試す→本人の確定→`--apply` の順で、本人の確定なしに `--apply` しない（例外は正本の「状態だけの更新」と `sheets.sweep` だけ）。
3. `/pm-*`・`/01-collection`〜`/04-operation`・`/plc-*` は同名の `$skill` に読み替える。
