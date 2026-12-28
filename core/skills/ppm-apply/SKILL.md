---
name: ppm-apply
description: ポートフォリオ層・下書きを正本に反映する。仕事の全体像の新しい版・更新ルールの新しい版・決めごとの追記を下書きとして置き、本人が採用した分だけを、設定した置き場の正本に入れて、反映済みの印を残す。二度入れない・承認の後に変わっていたら止まる。「下書きを正本に反映して」「判定待ちの下書きを見せて」「この決めごとを下書きに入れて」で使う。
---

# ppm-apply（下書き → OK → 正本への反映）

> 層: ポートフォリオ層 ／ 道具: `ppm_apply.py`（このフォルダ）

案件をまたぐ正本（仕事の全体像・更新ルール・決めごと）へは、AI が直接書かない。まず下書きに置き、本人が下書きごとに採用・却下を選び、採用した分だけをこのスキルで入れる。

- **使わなくてもよい:** 置き場を設定していなければ、道具は案内を出すだけで何も書かない

## 設定（`.ai-plc/config.yaml` の `portfolio:`）

| キー | 既定値 | 意味 |
| --- | --- | --- |
| `portfolio.dir` | なし（＝使わない） | 仕事の全体像の正本の置き場。このスキルと ppm-portfolio・ppm-consult が使う |
| `portfolio.business_dir` | なし（`Stock/programs/` があればそこ） | 業務プロジェクトの状況の文書の置き場（ppm-business） |

```yaml
portfolio:
  dir: Stock/portfolio
```

どちらもリポジトリのルートからの相対パス。リポジトリの外・`.git`・`.claude`・`.ai-plc` の中は指せない。下書きの置き場は日のフォルダ（`ppm.day_dir`）に従う。

## コアロジック（環境に依存しない）

### 正本と下書き

| 入れ先（target） | 正本 | 入れ方（operation） |
| --- | --- | --- |
| index | `<dir>/index/YYYY-MM-DD_work_portfolio_index.md` | new_version（新しい日付の版を足す。同じ日の2つ目は `_v2`。前の版は上書きしない） |
| rules | `<dir>/rules/YYYY-MM-DD_work_portfolio_update_rules.md` | new_version |
| decisions | `<dir>/decisions.md` | append（末尾に足す。無ければ作る） |
| どれでも | — | rewrite_candidate（既にある版を直したい、など。**採用されても入れない**。新しい版か追記の下書きにし直すよう案内する） |

下書きは `<日のフォルダ>/portfolio_drafts/<draft_id>.md` に1件1ファイル。先頭の項目に、入れ先・作ったときの正本とその hash・作り手・根拠・状態（未判定／反映済み／却下）を持つ。本文は、新しい版なら全文、決めごとなら足す行。

### 手順

1. **下書きを置く（頼まれたとき）。** 決めごとの追記や、ppm-portfolio が作った新しい版の全文を `new` で下書きにする。全体像の新しい版は、本文に `**確認日時:** <時差つきの ISO 日時>` をちょうど1件入れ、今の版より新しい時刻にする
2. **見せる。** `list` で判定待ちを一覧にし、自然な日本語で伝える（入れ先・中身の要点・根拠・作った後に正本が変わっていないか・私生活の言葉の有無）。決めごとは足す行をそのまま、新しい版は今の版との違いの要点を見せる
3. **採用・却下を聞く。** 下書きごとに1つずつ聞く（中身の要点は質問文に入れる）。本人が明示したら、`template` で承認ファイルを作り、`decision`（採用／却下）・`approved_at`（答えた時刻。時差つき）・`owner_words`（本人の言葉の原文）を書く。私生活の言葉が出ている下書きは、本人が「入れてよい」と明示したときだけ `private_ok: true`。**本人の明示の無い採用を書かない**
4. **予定を見せる。** `plan` で、何がどこに入るか・止まる理由を見せる（書かない）
5. **反映する。** `apply --yes` で採用分だけを入れ、下書きに印を書く。止まる理由が1つでもあれば何も書かない
6. **確かめて報告する。** 入れた先のファイルを読み戻し、残った下書き（書き換えの候補・止まったもの）も報告する。git の commit・push はこの手順に入れない。利用者が自分のリポジトリの決まりで行う

### 止まるとき（何も書かない）

- 承認の後に下書きの中身が変わった
- 下書きを作った後に正本が変わった → 下書きを作り直す
- 同じ入れ先への採用が2件ある → 1件ずつ反映する
- 全体像の `**確認日時:**` がちょうど1件でない・時差が無い・今の版より新しくない
- 私生活の言葉が入っていて、本人の明示の OK が無い。見るのは、TODO の一覧の私生活の案件（私生活の節〔`ppm.todo.private_sections`〕にあるものと、`intent.yaml` の `classification.affiliation` が `private` のもの）の題名・ID・Layer のフォルダ名と、Registry の私用の Program・業務プロジェクトの名前。**言葉の一致を見るだけの簡易な検査で、言い換えは見逃しうる**。見せる段で本人にも中身を見てもらう
- 承認ファイルに本人の言葉・承認した時刻・採用か却下かが無い／`--yes` が無い（予定だけ見せる）

途中で失敗したときは、そこで止め、反映済みの下書き（done）と失敗した下書き（failed）を報告する。「正本に入ったが印が付いていない」と出た分は、正本を確かめてから本人に伝える。読めない `.md` が下書きの置き場にあっても一覧は止めない。

### 守ること

- 正本への書き込みは、このスキルの `apply --yes` だけ。TODO の一覧・WillDo・Layer・Registry には書かない
- 下書きを消さない（印を書くだけ）
- 私生活・未公表の情報を正本に入れない。見せる一覧でも私生活の案件は題名まで

## ストレージ操作（ローカル実装）

リポジトリのルートで実行する。`--json` はサブコマンドの前に付ける。

```bash
python3 .claude/skills/ppm-apply/ppm_apply.py new --target index|rules|decisions --operation new_version|append|rewrite_candidate --author <作り手> --body-file <本文のファイル> [--evidence <根拠> ...]
python3 .claude/skills/ppm-apply/ppm_apply.py list [--all]
python3 .claude/skills/ppm-apply/ppm_apply.py --json latest      # 今の正本の版のパス
python3 .claude/skills/ppm-apply/ppm_apply.py --json template [--draft <draft_id> ...] > <日のフォルダ>/portfolio_drafts/approval-<時刻>.json
python3 .claude/skills/ppm-apply/ppm_apply.py plan --approval <承認ファイル>
python3 .claude/skills/ppm-apply/ppm_apply.py apply --approval <承認ファイル> --yes
```

- 終了コード: 0＝できた・予定どおり・設定が無いので案内だけ、2＝止まった（理由を出力）
- 結果の `written`: 正本か下書きの印に何か書いたら true
- 本文のファイルは会話の一時の置き場に作る
- Cursor だけの配置では `.claude/` を `.cursor/` に読み替える
- テスト: `python3 -m unittest discover -s .claude/skills/ppm-apply/tests`
