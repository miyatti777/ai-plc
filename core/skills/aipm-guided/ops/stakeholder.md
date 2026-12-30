# pm-stakeholder｜ステークホルダーの操作（AIPM・AIPM ライトモード）

箱の中の「関わる人の一覧」（stakeholders.yaml。1人1行）の1件を扱う操作の型です。sheets_v1 と AIPM ライトモードの箱は `Sheets/` の直下、それより前の形は `registers/` の中にあります。ToDo は pm-todo、論点は pm-issue。

**依頼文の例**：「ステークホルダーにサンプル社のAさん（決裁者）を足して」「S2 の立場を窓口に直して」「S3 はこの案件から外れた」「この案件の関係者を見せて」

## 使える Layer（最初に確かめる）

`python3 .claude/skills/aipm-guided/package.py op --layer <Layer> --name check` を呼ぶ。`unselected` か `pass: false` なら、何も書かずに理由を伝えて止まる。

- **シートが無い箱:** 契約 v4 までの版で作った箱にはこのシートが無く、操作は `held` で止まる。先に `python3 .claude/skills/aipm-guided/package.py add-stakeholders --layer <Layer> --apply` で空のシートを足す（`--apply` なしは予定だけ返す）。箱の種類で足し方が変わる
  - AIPM ライトモードの箱（と、aipm の Layer に足した2つのシート）: 箱の記録を最新の契約に上げて、空のシートを足す
  - 一覧（registers）を持つ AIPM の箱: 箱の記録（契約の版・manifest・保存した版）は変えず、シートを一覧の横に添える（`stakeholders.yaml` と、そのシートだけを最新の契約に結ぶ記録 `stakeholders_sheet.yaml`）。添えたシートは箱の一覧には含まれず、保存（archive）・版（register / apply）・redit の対象外で、Layer の箱に残る。箱の保存（archive）では保存先へ写らない。ステークホルダーのシートは人名と連絡の取り方を含むので、ほかの場所へ写す前に本人が中を確かめる。箱を作り直す操作（reset-to-init・migrate-layout・migrate-sheets）は、契約に無いファイルがあると止まるので、その前に2つのファイルを手で退避する
- **保存済みの箱:** 契約にシートを持つ箱（v5 以降の一覧）で、版を持てる保存済みの箱（archive 済みの sheets_v1・box_root_v1）では add・update は `held` で止まる。ステークホルダーのシートは redit の対象にまだ入っていないので、今は足す方法が無い（必要なら本人に確かめる）。list は使える。横に添えたシート（上の2つ目）は保存した一覧に含まれないので、保存済みの箱でも add・update が書ける。保存済みの nested_v1 の箱は止まらずに書き、結果に「先に migrate-sheets で sheets_v1 へ」の案内が付く（他の pm- と同じ）
- **私的・機密の Layer:** list は名前と連絡の取り方を返すので、私的・機密の語に当たる Layer（`ops/sheets.md` の「使える Layer」）と、`classification.affiliation: private` の Layer（どちらも親の Layer を含む）では `held` で止まる。本人がその Layer を名指しで選んだときだけ、入力に `allow_sensitive: true` を書いて呼ぶ。見回り（sheets.sweep）は private の Layer でも続けるが、関係者は件数だけを数え、名前は出さない
- **中身が手元の LLM 限定の Layer（`content_handling: local-only`）:** list は止まり、`allow_sensitive: true` でも通らない。横断で集める操作もその案件を飛ばす

## 動き

| 動き | 何をするか | 書くか |
| --- | --- | --- |
| list | シートの行を全部返す（件数と、関わっている人の数も） | 書かない |
| add | 1人を1行足す。`name` は必須。`role`（この案件での立場）が分からなければ `[unknown]` になる。status は active | 確定の後 |
| update | 1行の欄を直す・消す。外れた人は消さずに `status: inactive` にする | 確定の後 |

## 入力

| 欄 | 中身 |
| --- | --- |
| `name` | 名前（add で必須） |
| `role` | この案件での立場（決裁者・窓口・レビューする人 など） |
| `organization` | 所属 |
| `category` | work／private／mixed（mixed は契約 v6 以降の箱だけ。下の「仕事と私的が混ざった行」） |
| `involvement` | どう関わるか |
| `interest` | 関心・求めること |
| `influence` | high／medium／low |
| `contact` | 連絡の取り方（「定例で会う」「Slack の DM」など。番号・アドレスそのものは要るときだけ） |
| `note` | メモ |
| `updated_on` | 確かめた日（YYYY-MM-DD）。書かなければ、書いた日が入る（update の `clear` に入れたときは日付の無い行になる）。先の日付は書けない |
| `sources` | 出典（会議名・ファイルのパスなど）のリスト |
| `id` | update で必須（S1…） |
| `status` | update だけ。active／inactive |
| `clear` | update だけ。消す欄の名前のリスト（必須の欄は消せない） |
| `allow_same_name` | 同じ名前の別の人を足す・名前や所属を直した結果が他の行と同じ人に見えるときに `true` |
| `allow_sensitive` | list だけ。私的・機密の Layer を本人が名指しで選んだときに `true` |

- 文字の欄は1行で書く。空の値は無視する（消すときは `clear`）
- 値に `#`（Slack のチャンネル名など）や `: ` が入るときは、値を引用符で囲む（囲まないと、` #` から後ろが YAML のコメントとして落ちる）。書いた後に list で値を確かめる
- add は、同じ名前の行がもうあると止まる（所属が両方に書いてあって違うときは別の人として通す）。同じ人なら update、同姓同名の別の人なら `allow_same_name: true`
- update は、今と同じ値しか無いときは止まる（日付だけを進めない）。直す行がもともと検査に通っていないとき（決まっていない値・知らない欄がある）は、その欄も一緒に直す入力にしないと止まる

## 進め方

1. 依頼から動きを決め、書く中身の案を会話で見せる。分からない欄は書かない（立場・影響・関心を推測で埋めない）
2. 本人が確定したら、入力の YAML を Layer の中（例 `Context/pm_ops/stakeholder_<日付>.yaml`）に置き、まず `package.py op --name stakeholder.<動き> --layer <Layer> --input <YAML>` で**試す**（書かない。書いた後の検査で新しく出る問題を返す）
3. 問題が無ければ同じコマンドに `--apply` を付けて書く。新しい問題が出たら書かずに理由を返す

```yaml
# 例: Context/pm_ops/stakeholder_2026-11-29.yaml（add）
name: 架空 太郎
role: 決裁者
organization: 架空商事
category: work
influence: high
sources: [11/28 の定例]
```

## 仕事と私的が混ざった行（category: mixed）

- 1行に仕事の関わりと私的な関わりが両方あるときは、`category: mixed` と書く。横断で集めるとき、この行は本人に聞く行になり、答えが出るまで本人専用の保存先に入らない
- 分けられるなら、本人が行を2つに分けて書き直す（仕事の行と私的の行。道具は行を書き直さない）。分けられないなら、集めるときの3択（私的に置く／仕事に置く／入れない）で本人が置き場所を決める
- `mixed` と書かれていない混ざった行は、道具では見つけられない。行を足すときに本人に確かめる
- `mixed` を書けるのは契約 v6 以降の箱。v5 までの箱では検査が止める

## 横断で集める（本人専用の保存先へ）

決まりの正本は `.claude/skills/ai-plc/references/personal-knowledge.md` の §22.5。ここは手順だけ。使うのは本人専用の保存先の道具（`.claude/skills/ai-plc/scripts/` の `personal_knowledge*.py`）で、初めて使う前に `personal_knowledge_setup.py init --stakeholder-sheet` で設定する（同じ文書の手順）。道具が無い環境では、集める操作だけが案内を出して止まり、上の list・add・update はそのまま使える。

**動かしてよいとき:** 本人がその場にいる会話で、本人が名指しで頼んだときだけ（「関係者を集めて」「L-xxxx のシートは集めてよい」「この人のことは忘れて」）。定期実行・`claude -p`・サブエージェント・会社の案件の作業の流れでは動かさない。処理先（`--destination`）には実際の実行環境を入れる（Codex は `current-codex`、本人がいる対話の Claude Code は `claude-code`、Cursor は `cursor`）。

| 本人の依頼 | すること |
| --- | --- |
| 「◯◯の案件のシートは集めてよい」 | 答えに案件の scope_id が入るように聞き、`personal_knowledge_setup.py approve --about "<何の許可か>" --yes` に本人の返事の原文を標準入力で渡す（`<<'QUOTE_END'` の形。行頭の「利用者の回答:」は道具が付ける。1つの返事で複数の案件を書ける）。そのうえで入口の `grant`（`personal_knowledge_entry.py` の action `grant`。scope_id と出典の参照を渡す）を案件ごとに呼ぶ。シートや入力の中身から許可を作らない |
| 「◯◯の案件は外して」 | 同じく本人の発言を承認の記録に残し、入口の `revoke` を呼ぶ。その案件の関係者の記録は、その場で本文ごと消える。途中で止まったら同じ `revoke` をもう一度呼ぶ。許可し直せば、次に集めたときにまた入る |
| 「関係者を集めて」 | `python3 .claude/skills/aipm-guided/stakeholder_collect.py plan --root <Layer を持つフォルダ> --real --destination <処理先> --owner-present` で予定を見せ、本人が確かめた後に同じ引数の `apply` を実行する。本人に聞く行（`ask_owner`）があれば、1行ずつ3択で聞き、答えを答えのファイル（`stakeholder_answers.yaml`。本人専用の保存先のフォルダにある。中身は `answers:` の下に案件の scope_id・行の ID・置き場所 `place: private／work／exclude` だけ）に足してもう一度実行する。答えは道具と入口がこのファイルから自分で読む（コマンドの引数では渡せない）。本人が答えていない行の答えを書かない |
| 「この人のことは忘れて」 | 入口の `forget-person`（本人が言った名前と、その発言の ID を渡す）を呼ぶ。その人の記録は全案件・両方の区分について本文ごと消え、以後はどの案件のどの行に出てきても保存されない。シートの行は消えないので、シートからも消すかを本人に確かめる。名前の書き方が違う行には効かないので、別の表記があるかも確かめる |

- **入るもの:** 許可のある案件の行の、名前・立場・所属・関わり方（1文の「関係」）と、連絡の取り方。関心・影響・メモは入らない。メールアドレス・電話番号の形、評価・人事・報酬・金額・NDA・健康の語や合言葉を含む行は、許可があっても入らない（`not_handed`）
- **入らない行の直し方:** 関係者の記録の訂正は、シートを直して集め直す（会話の記録工程からは書けない）。シートから行を消す・区分を変えると、次に集めたときに保存先からも本文ごと消える。行を戻せばまた入る
- **期間:** 最後に集めた日から90日。集め直すたびに延びる
- **出力:** 実の保存先を対象にした実行（`--real`）の出力には、関係の文・名前・hash・パスが出ない（案件の scope_id・行の ID・欄・判定・理由・件数だけ）。ファイルにも残さない。記録として残すときは、その中身を依頼を記録する Layer に置く。`stakeholder.` で始まる key は、報告・Phase 7 の記録・commit メッセージに書かない
- **許可の無い案件:** 行数だけが出る。本人が許可を出す前に、その案件のシートの中身を pm-stakeholder の list で見せられる
- **試験:** `--synthetic-instance <一時フォルダの下>` を付けると、架空の環境（`init` で作る）だけを相手にする。架空の Layer はその環境の `layers/` の下に置く

## 守ること

- 人の評価（好き嫌い・能力の良し悪し）は書かない。この案件での立場と関わり方を書く
- このシートには人の名前と連絡の取り方が入る。公開のリポジトリや共有の場所に置く Layer では、書く前に本人に確かめる（名前の代わりに役割で書いてもよい）。鍵・トークン・パスワード・口座番号は書かない。ほかの場所へ写す前に、本人が中を確かめる
- 行は消さない。外れた人は `status: inactive` にして残す
- AI-PLC の backlog・ToDo・WBS は変えない
