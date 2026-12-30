---
name: ppm-audit
description: AI-PLCのステータス点検。intent.yaml・backlog.yaml・Registry・todo/todo.md（あれば）の食い違い（閉じ忘れ・Layer不明・停滞・Registry漏れ）を読み取り専用で洗い出し、人が承認した行だけ反映する。「ステータス点検して」「閉じ忘れを探して」「食い違いを見て」「status audit」で使う。止まっている案件・閉じ忘れの案件を並べ、1件ずつ「続ける・中止・完了」を選んで片づける。「止まっている案件を片づけて」「閉じる候補を見せて」「画面で決めたことを反映して」で使う。
---

# ppm-audit（ステータス点検）

> 論理名: SKL_plc_status_audit ／ 包むもの: `.claude/ai-plc-jev/scripts/aiplc_status_audit.py`（挙動は変えない）／ 詳しい使い方: `.claude/ai-plc-jev/scripts/README_status_audit.md`

スクリプトは Jev 実験版パッケージ（installer の `--with-jev`）に入っている。`.claude/ai-plc-jev/scripts/aiplc_status_audit.py` が無ければ「ステータス点検は Jev 実験版を入れたときだけ使えます」と伝えて止める。点検そのものは読み取りだけで、外部送信はない（`--jev` を付けたときを除く）。実験版に入っている点検は、その実験版の版の判定だけを持つ（運用タスク・実行時期の判定など、新しい判定が無いことがある）。下の「止まっている案件を片づける」の道具も同じスクリプトを使い、無ければ同じように伝えて止まる（「画面で決めたことを反映する」のうち、成果の受け取り・差し戻しだけは無くても動く）。

Cursor だけの配置では実験版が入らないので、このスキルは使えない。

## 使い方

| やりたいこと | コマンド | 書き込み |
| --- | --- | --- |
| 件数だけ見る | `python3 .claude/ai-plc-jev/scripts/aiplc_status_audit.py --brief` | なし |
| 1つの Layer だけ見る（04-operation Phase 7 と同じ） | `python3 .claude/ai-plc-jev/scripts/aiplc_status_audit.py --brief --layer <Layerのパス>` | なし |
| 候補の一覧を読む | `python3 .claude/ai-plc-jev/scripts/aiplc_status_audit.py --quiet` → 出力された report.md を読む | レポートだけ |
| 承認ファイルの雛形を作る | `python3 .claude/ai-plc-jev/scripts/aiplc_status_audit.py --quiet --approval-template [--layer <パス>]` | レポートと雛形 |
| 反映の予定を見る（dry-run） | `python3 .claude/ai-plc-jev/scripts/aiplc_status_audit.py --apply <承認ファイル>` | なし |
| 反映する | `python3 .claude/ai-plc-jev/scripts/aiplc_status_audit.py --apply <承認ファイル> --yes` | あり |
| 片づける候補を見る | `python3 .claude/skills/ppm-audit/close_candidates.py list`（`--limit N`・`--all`・`--json`） | なし |
| 1件の理由と成功条件を見る | `python3 .claude/skills/ppm-audit/close_candidates.py show --layer <パス>` | なし |
| 続ける・中止・完了を反映する | `python3 .claude/skills/ppm-audit/close_candidates.py keep\|cancel\|complete --layer <パス> --quote - …`（本人の言葉は標準入力で渡す。引数はファイルの冒頭） | `--yes` のときだけ |
| 画面で決めたことを並べる・反映する | `python3 .claude/skills/ppm-audit/apply_decisions.py start` → `apply --key <key> [--yes]`（ほかの操作はファイルの冒頭） | `--yes` のときだけ（選択の記録は案件の外） |

`--brief` の終了コード: 0 = 食い違いなし / 10 = 候補あり / 2 = DB や scope_id が無い。

## 手順

1. まず `--brief`（範囲を絞るなら `--layer` か `--scope`）で件数を見せる
2. 候補があれば、1行ずつ「何が食い違っているか・推奨の反映」を示す。**自動で閉じない。** 完了にするかは人が決める
3. 反映を頼まれたら: 雛形を作る → 承認する行だけ `approve` にした承認ファイルをユーザーと確認 → dry-run → `--yes`
4. 反映後にもう一度 `--brief` で件数が減ったことを確かめる

## 止まっている案件を片づける

「片づける候補」は、30日以上更新が無い案件と、タスクが全部終わって7日たっても閉じていない案件。運用タスク（週次など）が30日以内に動いている案件と、本人が「続ける」と決めて30日たっていない案件は出ない（決まりは `tidy_candidates.py`。Registry ビューアの「片づける候補」と同じ）。

1. `close_candidates.py list` で5件ずつ出す（案件を指定されたら `show`）。名前・目的・理由・残りのタスクを、出力の日本語のまま見せる
2. 1件ずつ、質問の画面で「続ける・中止・完了」を選んでもらう（1つの質問に1件。§9.1 の「1問ずつ」の例外として、続けて片づけるときは1回の画面に4問まで並べてよい。まとめて1つの答えにしない）。AI の見立てを添えるときは、根拠（案件のファイルで見たこと）も書く。日数だけを根拠に中止を勧めない（ファイルをまとめて書き直した日が、更新日になっていることがある）
3. 選ばれた結果を1件ずつ反映する。`--yes` を付ける前に、付けずに予定を確かめる。本人の言葉はそのまま、`--quote -` を付けて標準入力で渡す（コマンドの最後に `<<'QUOTE_END'`、次の行から言葉、最後に `QUOTE_END` だけの行。引数に書くと、言葉の中の記号をシェルが動かすことがある）。`--reason` は引数で渡すので、`` ` `` や `$` を入れない
   - **続ける** → `keep`。30日のあいだ候補から外れる（期限は案件の記録に残る）
   - **中止** → `cancel`。理由を1文で書く（本人が言わなければ聞く）。タスクと成果物は残る。初めて中止するときだけ、先に Registry の DB の移行が1回要る（道具が `[HOLD]` で止まって知らせる）。[plc-lifecycle](../plc-lifecycle/SKILL.md) の「スキーマ移行」の手順を、本人の確認を取ってから行う（予定に `already_migrated: true` と出ても、記録の表が無いことがあるので、`migrate --backup <控えのパス> --yes` まで行う）。戻すときは [plc-lifecycle](../plc-lifecycle/SKILL.md)
   - **完了** → 運用タスクが残っていれば、終える日と理由（`retired_at`・`retired_reason`）を本人に確かめて書き、その Task の status を completed にしてから。先に、案件の成功条件を1つずつ、成果物を開いて確認する。判定と証拠の場所を案件の `Documents/completion_check.yaml` に書き、本人に見せてから `complete`。証拠には成果物を示す（案件の管理ファイルや確認の記録そのものは使えない）。1つでも達成でなければ完了にしない（道具も止める）。残りのタスクがある案件は `/04-operation` で終えてから。`[途中で停止]` が出たら、同じコマンドをもう一度動かす
4. 反映の後に、残りの件数を伝える。TODO の一覧の進行中に載っている案件を閉じたら、その行をどうするかを `/ppm-todo` で決めるよう案内する。続きをするかは本人が決める

タスクが全部終わった案件を、上の「反映する」（`--apply`）で直接完了にしない。成功条件の確認が抜けるため、この手順を通す（`/04-operation` の中で、同じ会話で成功条件を確認し終えた案件の反映は除く）。

## 画面で決めたことを反映する

「決めること」の画面（`.claude/db/decision_inbox/`。AI-PLC の `experimental/decision-inbox` を手で入れた環境だけ）で本人が選んだ、成果の「受け取る・差し戻す」と、止まった案件の「続ける・中止・完了」を案件に反映する。本人が会話で「画面で決めたことを反映して」と頼んだときに行う。画面での選択は、本人が1件ずつ決めた答えとして扱う（もう一度聞かない）。画面を入れていない環境では、道具が案内を1行出して終わる。

1. `python3 .claude/skills/ppm-audit/apply_decisions.py start` で、待っている選択と、終わっていないやり直しを並べる。どちらも0件なら報告して終わる
2. 1件ずつ反映する。先に `apply --key <key>` で予定を確かめ、`--yes` を付けて反映する。`[次の回へ]` と出たら、そのまま残して次へ進む。`[HOLD]` と出たら、直そうとせずに次へ進む（理由は画面に出る）。`[途中で停止]` は、案件の名前を伝え、本人と一緒に直す
3. 「完了にする」は、すぐには閉じない。案件の成功条件を1つずつ、成果物を開いて確認する
   - 全部達成していれば、`close_candidates.py` の冒頭の形で確認の結果を一時の場所に書き、`checked --key <key> --check <そのファイル>`。結果が画面に出て、本人がもう一度「この内容で完了にする」を選ぶと、次の反映で閉じる
   - 1つでも達成していない・確かめられないなら、`fail --key <key> --reason "<どの条件が、なぜ達成と言えないか>"`。人が読む文で書く
4. 「差し戻す」を反映すると、理由の原文を書いたやり直しの Task が案件に足される。続けて `/04-operation` でその Task を行うかは、本人に聞く。終えると WBS の行は確認待ちに戻り、受け取るかは本人が画面でもう一度決める。始められないときは `rework-note --key <key> --reason "<理由>"` で画面に出す
5. 報告は、反映した件数・できなかった件数と理由・残っているやり直し・書いたファイル（道具が表示する）。案件の名前を書く

- **道具は git を使わない。** 書いたファイルを commit するかは、プロジェクトの決まりか本人の指示に従う
- **定期実行に組み込むのは、使う人が自分で決めたときだけ。** その場合も、1・2 と、3 の確認までにとどめる。差し戻しのやり直しは、直すものがその案件の `Documents/` の文書だけで、理由から直す内容が1つに決まり、送信・公開・削除・お金・ルールやスキルの変更が要らないときだけ行い、ほかは `rework-note` で理由を残す。ほかの会話が同じ案件を書いている時間を避ける（道具は書く直前に中身を読み直すが、未保存の作業までは分からない）
- 成果の受け取り・差し戻しは、Jev 実験版が無くても反映できる。止まった案件の分は、点検スクリプトが要る
- 選んだ後に同じフォルダが別の案件に替わっていたら、道具は反映せずに理由を画面に出す
- 画面に無い案件を片づけない。選択を AI が作らない・書き換えない。TODO の一覧は書かない（進行中の行の扱いは `/ppm-todo`）

## 注意

- 既定は読み取り専用。書き込むのは `--apply … --yes`、`apply_decisions.py apply … --yes` と、`close_candidates.py` の keep・cancel・complete に `--yes` を付けたときだけ（中止〔cancel〕と、画面で決めた成果の受け取り・差し戻しは、予定の確認でも案件のフォルダにロック用の空のファイル `.project-lifecycle.lock` を作る）
- `intent.yaml` の `classification.content_handling` が `local-only` の案件（親の案件も見る）は、成功条件を確認するために成果物を開かない。本人に自分で確認してもらうか、[plc-local](../plc-local/SKILL.md) に渡す。画面で「完了にする」が選ばれていたら、`fail` でその旨を残す
- `--jev` は外部送信を伴う（非機密の停滞 Layer だけ）。頼まれたときだけ使う
- `todo/todo.md`（あれば読む）と native memory は書かない。点検のスクリプトは `.ai-plc/config.yaml` の `ppm.todo.path` を読まないので、TODO の一覧の置き場を替えているときは `--todo <パス>` で渡す
- いつかやるストック（Registry の planned かつ `S-` 始まりで Layer の無い行）は候補に出ない
