---
name: ppm-business
description: ポートフォリオ層・業務プロジェクトの状況の文書。Registry の業務プロジェクトごとに、下の案件（Layer）の表と3〜5行の要約を business_status.md に書く。全部・Program 1つ・業務プロジェクト1つ・作り直し・見るだけを選べる。終業（/ppm-close）の最後にも、業務プロジェクトの表と文書の置き場がある環境でだけ動く。「業務プロジェクトの状況を更新して」「この Program の分だけ更新して」「◯◯の業務プロジェクトの今を見せて」「全部作り直して」で使う。
---

# ppm-business（業務プロジェクトの状況の文書）

> 層: ポートフォリオ層 ／ 道具: `business_status.py`（このフォルダ）

業務プロジェクト1件ごとに、その下の案件の状況を1枚の文書にする。案件を1件ずつ開く代わりに、この文書を読めばその業務の今が分かる。文書は作った時点の写しで、正本は各案件の intent・backlog と Registry。

- **前提:** Registry に業務プロジェクトの表があること（`python3 .claude/db/business_registry.py init` で作り、`add-program`・`add-business`・`link` で案件をつなぐ）。表や Registry が無ければ、道具は案内を1行出して終わる
- **置き場:** `<business_dir>/<Program>/projects/<業務プロジェクト>/business_status.md`。`business_dir` は設定 `.ai-plc/config.yaml` の `portfolio.business_dir`（リポジトリのルートからの相対パス）。書いていなければ、`Stock/programs/` があるときだけそこを使う。どちらも無ければ `--write` は案内だけ出して何も書かない

```yaml
portfolio:
  business_dir: Stock/programs
```

`Stock/programs` を設定に書くと、フォルダが無くてもこのスキルが作る。AIPM の箱の保存先（`aipm_archive.where`）が `auto` だと、`Stock/programs/` ができた時点で箱の保存先もそちらに変わる。変えたくなければ `aipm_archive: {where: layer}` を書くか、別の置き場を選ぶ。

**終業の最後に自動で回る。** `/ppm-close` は、上の前提と置き場がそろう環境（`business_status.py --check` の終了コードが 0）でだけ、最後に下の「更新の手順」を行う。そろわない環境では何もせず、案内も出さない。その日だけ止めるなら、終業のときに「業務プロジェクトの状況は更新しない」と伝える。終業で更新されないときは、`--check` の `reason` に足りないものが出る。

## コアロジック（環境に依存しない）

### 入口（依頼の言葉 → すること）

| 依頼の例 | すること | 書き込み |
| --- | --- | --- |
| 「業務プロジェクトの状況を更新して」 | 変わったものだけを「更新の手順」で更新 | 状況の文書だけ |
| 「◯◯の Program の分だけ」 | `--program <表示名>` を付けて「更新の手順」 | 同上 |
| 「◯◯の業務プロジェクトを更新して」 | `--business <表示名か UID>`（完全一致）を付けて「更新の手順」 | 同上 |
| 「全部作り直して」 | `changed` を問わず対象にし、`--force` を付ける（要約も書き直す） | 同上 |
| 「何が変わったか見せて」「今を見せて」 | 一覧か、`--json` の `markdown`、または今の文書を読んで見せる | なし |

名前が当たらないと `[WARN]` が出る。`--json` の `program`・`business_name` から近い名前を示し、どれかを1問で聞く（推測で別の業務プロジェクトを書かない）。

### 更新の手順

1. **変わったものを調べる:** `business_status.py --json` を読む。`changed: true` のものだけが対象。無ければ「変化なし」と1行出して終わる（要約を作らない）
2. **要約を書く:** 対象ごとに、`markdown`（表）と `counts` だけを材料に「いまの様子」を3〜5行で書く。書くこと: 最近終わったこと、期限が固まっている時期、止まっている案件・期限切れ、決めると軽くなること。Layer の中の文書は読まない（表から言えることだけ）
3. **書かないもの:** 金額・口座・人の名前・取引先の内部の事情・未公表の方針。私用の業務プロジェクト（Program の read_domain か、業務プロジェクトの visibility が private）は要約を書かなくてよい（渡しても使わず、道具が件数と期限だけの定型文にする）
4. **書く:** 要約を `{"<business_uid>": "<文>"}` の JSON にして会話の一時の置き場に置き、`--write --summaries <JSON>` で書く。今の状況 `business_status.md` は上書き、その月に初めて書いたときだけ `YYYY-MM_business_status.md` も残す（月の版は上書きしない）
5. **確かめる:** 「書いた:」のパスを読み戻し、先頭の指紋の行・要約・表があることを見る。飛ばしたものは理由を1行ずつ伝える（下の表）
6. **残すかは利用者が決める:** git の commit・push はこの手順に入れない。利用者が自分のリポジトリの決まりで行う。ほかの人と共有するリポジトリなら、書いた文書の一覧を見せて、入れてよいかを確かめてもらう

| `skipped_reason` | 意味と直し方 |
| --- | --- |
| no_program | 業務プロジェクトがどの Program にも入っていない |
| bad_program_name・bad_business_name | フォルダ名にできない名前。Registry の名前を直す |
| ambiguous_…_folder | 大文字と小文字だけが違うフォルダが2つ以上ある |
| same_folder | 2つの業務プロジェクトが同じフォルダになる。どちらも書かない |
| not_ours | 同じ場所に、この道具が作ったものではない `business_status.md` がある。上書きしない |
| link | `business_status.md` がリンク（切れたものも）。リンク先に書かないように止める。月の版がリンクのときは、月の版だけを書かない。途中のフォルダがリンクのときは、置き場として使っているものとみなして書く |

### 文書の形

- 1行目は `<!-- business_status_fingerprint: <16桁> -->`（変化の判定と、この道具が作った印。手で消さない）
- 見出しの1行 → 更新日時 → 「いまの様子」（要約）→「案件」（目的・件数・表・最近終わった案件）
- 表の列: 案件・状態・残り Task・期限・次の一手（backlog の `summary.next_action` の先頭80字。私用の業務プロジェクトと、`intent.yaml` の `classification.affiliation` が `private` の案件では空）
- 数えないもの: 中止の案件、30日より前の完了（件数だけ）、いつかやる（件数だけ）。Layer の見つからない案件は「Layer 不明」と出し、残り Task に数えない
- 私用の業務プロジェクトの文書にも、案件の名前・状態・期限は載る。共有のリポジトリに置かない

### 読む側

業務プロジェクトの今を知りたいときは、Layer を1件ずつ開く前にこの文書を読む。パスは `--json` の `rel_path` で引く（名前からフォルダ名を手で作らない。`:` と `/` は全角になる）。

## ストレージ操作（ローカル実装）

```bash
python3 .claude/skills/ppm-business/business_status.py [--json] [--program <名前>] [--business <名前か UID>]
python3 .claude/skills/ppm-business/business_status.py --check
python3 .claude/skills/ppm-business/business_status.py --write --summaries <JSON> [--force] [--allow-no-summary]
```

- Registry は読み取り専用で開く。intent・backlog・TODO の一覧にも書かない
- `--allow-no-summary` は、要約の無い業務プロジェクトも表だけで書く
- 終了コード: 0＝できた・案内だけ、2＝設定や引数の誤り・読めない DB
- `--check` は、書ける環境かだけを `{"ready", "reason", "business_dir"}` の JSON で返す（読むだけ。0＝書ける、1＝表か置き場が無い、2＝設定の誤り・読めない DB。2 のときも `reason` に理由が入る）。置き場が在るのにフォルダでない（ファイル・切れたリンク）ときも設定の誤りで、`--write` などほかの使い方でも 2 で止まる
- 業務プロジェクトの名前や所属を直すのは `business_registry.py`（手順は ppm-registry の「Program・業務プロジェクトの整理」）で、このスキルではしない
- 使う部品: `ppm/`・`ppm-todo/inflight_programs.py`・`ppm-apply/ppm_apply.py`（設定の読み方）・`.claude/db/business_registry.py`
- Cursor だけの配置では `.claude/` を `.cursor/` に読み替える
- テスト: `python3 -m unittest discover -s .claude/skills/ppm-business/tests`
