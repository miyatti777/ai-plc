---
name: plc-local
description: AI-PLC の案件（Layer）のタスクを、手元の LLM（自分の PC やネットワークの中で動かす LLM。画面は OpenWork）に渡して進めさせ、結果を戻す。普通の案件は成果物ごと受け渡し、LocalLLM 限定の案件は中身をクラウドの AI が読めない Mac の別の利用者に置いて、進捗だけを受け取る。「この案件を手元のLLMに渡して」「手元のLLMから戻して」「進捗を受け取って」「この案件は LocalLLM 限定で」で使う。LLM そのものの導入や不具合は扱わない。
---

# plc-local — 手元のLLMに案件のタスクを渡す・戻す

> 論理名: SKL_plc_local ／ 利用者向けの使い方: [usage.md](usage.md) ／ つなぎ方の設定と、限定の置き場の準備: [setup.md](setup.md)

使うかどうかは任意。前提は、OpenAI 互換の入口を持つ LLM が手元で動いていることと、`.ai-plc/config.yaml` の `local_llm:` に、つなぎ先を書いてあること。設定が無ければ、道具は案内を出して何もせずに終わる。OpenWork を開く起動ファイルと、限定の案件の準備は macOS 用。

## 守ること
- **どちらの案件かを先に決める。** 本人が「限定」と言ったもの、`intent.yaml` の `classification.content_handling` が `local-only` のもの、**親の案件にその印があるもの**は限定（子の `intent.yaml` にも印を書く）。クラウドの AI に見せない決まりの資料が入力なら、見る前に限定かを本人に聞く
- 限定の案件では、資料・成果物・Mac の利用者 `localllm` のホームを読もうとしない。`localllm` の画面を操作しない。sudo を使わない。名前や中身を本人に尋ねない
- 限定の案件の `intent.yaml`・`backlog.yaml` に、名前・事情・中身を書かない（どちらもクラウドの AI に見える所に残る）
- 手元のLLMが完了にしても、そのまま完了にしない。普通の案件は成果物を資料と見比べてから、限定の案件は**本人が「成果物を確認した」と言ってから** `--reviewed` を付ける
- 限定の案件を新しく作るときは、中身に当たる資料・メール・過去の文書を探さない
- 合言葉（`local_llm.api_key_file` のファイル）を読まない・表示しない。LLM の側の設定は変えない

## 渡す・戻す
道具は `.claude/skills/plc-local/Tools/`（Cursor だけの配置では `.claude/` を `.cursor/` に読み替える）。リポジトリのルートで動かす。まず `--write` なしで実行して変わる内容を見せ、本人の OK の後に `--write` を付ける（本人の依頼が「渡して」「戻して」で、対象がはっきりしているときは続けて書いてよい。限定の案件で初めて渡すときは、渡す文を必ず見せる）。

| | 普通の案件 | 限定の案件 |
| --- | --- | --- |
| 渡す | `python3 .claude/skills/plc-local/Tools/handoff.py give --layer <Layer> --task <ID> --input <Layer>/Context/<資料>` | `intent.yaml` の `classification` に `content_handling: local-only` を書き、`python3 .claude/skills/plc-local/Tools/restricted.py give --layer <Layer> --task <ID>` |
| 戻す | `handoff.py take --layer <Layer>` | `restricted.py take --layer <Layer>` |
| 完了にする | 見比べた後に `take … --reviewed <ID>` | 本人の確認の後に `take … --reviewed <ID>` |
| 取り消す | `handoff.py cancel --layer <Layer>` | `give` で渡し直す |

- 渡せるのは、成果物が `Documents/` の中の文書（md・txt・csv）のタスク
- 「設定がまだ無い」と出たら、[setup.md](setup.md) の「つなぎ先を設定する」を案内して止まる。つなぎ先やモデルの名前を推測で書かない。今の設定は `python3 .claude/skills/plc-local/Tools/settings.py` で見られる
- 渡した後は、本人がする操作（usage.md の「普通の案件」「限定の案件」の順番）を、案件IDとタスクIDを入れて短く案内する
- 分類の道具（Registry ビューアに入っている `.claude/db/registry_viewer/classify.py`）があれば、印を書いた後と、戻した後に `python3 .claude/db/registry_viewer/classify.py sync --layer <Layer> --yes` で台帳に写す。無ければ省く。印の正本は `intent.yaml` で、台帳に印の列が無くても受け渡しはできる
- 道具が「止めた」と出したら、理由を伝えて止まる。渡した記録や進捗のファイルを手で書き換えない
- 「注意: このサーバーへ資料を送る」と出たら、出たつなぎ先が利用者の機械かを確かめてから `--write` を付ける
- 「親の案件の intent.yaml を開けず…」で止まったら、親が限定でないかを本人に確かめ、限定ならこの案件にも印を書く。違えば `parent_scope` に親の Layer のパス（リポジトリから）を書いてやり直す
- `restricted.py` が「受け渡しの場所がまだ無い」と言うときは、[setup.md](setup.md) の準備がまだ。利用者の追加と sudo は本人が行う

## 普通の案件を見比べるとき
手元のLLMは、合計の誤りや、資料に無い文を見逃すことがある。数字・日付・名前を資料と1つずつ照らし、資料に無い文が無いかを見る。ずれがあれば、手元のLLMに頼む文（「<案件ID> の <タスクID> を直して。〜」）を本人に渡す。

## 終わりに
渡した・戻したタスク、その状態、本人が次にすることを短く伝え、共通の決まり（`.claude/rules/ai-plc-session.md` §7.4）のとおり「次のアクション」と「次のプロンプト」を添える。
