---
name: plc-jev-monitor
description: AI-PLC の Jev 判定（/04-operation-jev の Backtrack の異常ヒントなど）のうち、まだ確認していないものを一覧し、妥当（accept）か外れ（reject）かを記録する。「Jevの判定を回収して」「未確認のJev判定」「Jev判定 X・Y は accept」で使う。実験版（--with-jev）に入っている。
---

# plc-jev-monitor（Jev 判定の回収と記録）

> 論理名: SKL_plc_jev_monitor ／ 包むもの: `.claude/ai-plc-jev/scripts/jev_bt_monitor.py`（挙動は変えない）／ 対象: intent.yaml に `jev_monitor: true` がある Layer だけ ／ 設定: `.claude/ai-plc-jev/scripts/README_jev.md`

コマンドはプロジェクトのルートで実行する。

## 使い方

| やりたいこと | コマンド | 書き込み |
| --- | --- | --- |
| 未確認の判定を見る | `python3 .claude/ai-plc-jev/scripts/jev_bt_monitor.py --pending --layer <Layer のパス>` | なし |
| 1件を記録 | `python3 .claude/ai-plc-jev/scripts/jev_bt_monitor.py --override <decision_id> accept\|reject` | あり（`.claude/db/jev_overrides.jsonl`） |
| 示した分をまとめて記録 | `python3 .claude/ai-plc-jev/scripts/jev_bt_monitor.py --override-pending accept\|reject --layer <パス> --only <ID> <ID> … [--except <ID> …]` | あり |
| 外れの割合を見る | `python3 .claude/ai-plc-jev/scripts/jev_bt_monitor.py --noise-report [--use-case bt_monitor\|prompt_hook\|coverage\|status_audit]` | なし |

## 手順

0. 対象 Layer の `intent.yaml` に `jev_monitor: true` があるかを確かめる。無ければ「この Layer は Jev 監視の対象外」と伝えて止める
1. `--pending` の出力を見せる。出力の「貼り付け用」の1行（`Jev判定 X・Y は accept`）は、記憶で書かず、毎回コマンドの出力から写す
2. 利用者が「Jev判定 X・Y は accept」「全部 accept」などと答えたら、**示した ID だけ**を `--only` に渡して `--override-pending` で記録する（示した後にできた判定を巻き込まないため、`--only` を省かない）。違う判定にするものは、先に `--override <ID> reject` で記録し、`--except` で除く
3. 記録は、次のタスクの実行より先に行う

## 注意

- Jev の判定はヒントで、作業を止める権限は無い。Backtrack の判断はメインのモデルと利用者が行う
- 判定そのもの（`--layer … --phase 5.5b|6b`）は、`jev_monitor: true` の Layer のタスク実行（`/04-operation-jev`）の中で呼ぶ。このスキルは回収と記録だけを扱い、外部へは何も送らない
- Jev のキーが未設定の環境や、送信禁止の区分に当たる Layer では、何も出ない（エラーではない）
