---
name: plc-addon-op
description: 持ち込みのアドオンが宣言した操作の一覧を出す・1つ実行する共通の入口。持ち込みのアドオンのある Layer だけ。同梱の方式の操作は pm-。
---

# Codex adapter: plc-addon-op

1. [Codex実行環境の読み替え](../references/codex-runtime.md)を読み、リポジトリルートの `.claude/skills/plc-addon-op/SKILL.md` を最後まで読んで正本として使う。
2. 正本の「最初に確かめる」を省かない。helper が held を返したら、型のファイルを直接読んで代行しない。
3. 操作ごとのコマンドを作るとき（`--commands`）も、作るファイルの一覧を本人に示して確定を取るまで書かない。
4. `writes: true` の操作は、変更の内容を本人に示して確定を取るまで書かない。質問UIは現在の tool schema のものを使う。
