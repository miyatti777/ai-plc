---
name: pm-mvp
description: "pm-mvp: AIPM の試作のシート（箱の mvps.yaml）の試作を足す・状態を変える・仮説と結ぶ・仮説と質問票に照合する（試作のシートのある AIPM の Layer だけ）"
---

# Codex adapter: pm-mvp

1. [Codex実行環境の読み替え](../references/codex-runtime.md)を読み、リポジトリルートの `.claude/skills/aipm-guided/ops/mvp.md` を最後まで読んで正本として使う。
2. 正本の「使える Layer」の確かめ方・動き・進め方・守ることをそのまま守る。書く操作は試す→本人の確定→`--apply` の順で、本人の確定なしに `--apply` しない。
3. `/pm-*`・`/01-collection`〜`/04-operation`・`/plc-*` は同名の `$skill` に読み替える。
