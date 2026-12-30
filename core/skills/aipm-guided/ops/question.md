# pm-question｜質問票の操作（AIPM）

AIPM の箱の中の「質問票」（questions.yaml。sheets_v1 は `Sheets/` の直下、それより前の形は `registers/` の中）を扱う操作の型です。質問票は、調査や相手への依頼で聞く項目の一覧で、1項目ごとに対応する仮説・なぜ聞くか・答えで何が変わるか・残すかどうか・本人の言葉での理由を持ちます。仮説は pm-hypothesis、論点は pm-issue、やることは pm-todo。

**依頼文の例**：「仮説から質問票の下書きを作って」「Q3 は残す。入力の時間は初回で必ず聞きたいから」「H4 は統計で分かるので質問は置かない」「質問票と仮説を照合して」

## 使える Layer（最初に確かめる）

`python3 .claude/skills/aipm-guided/package.py op --layer <Layer> --name check` を呼ぶ。`unselected`（AIPM を選んでいない・一覧を選んでいない）か `pass: false`（選択が Hold）なら、何も書かずに理由を伝えて止まる。

- **質問票の無い箱:** 質問票は契約 v7 からの箱（一覧つきの AIPM の箱）にある。それより前の箱では、6つの動きがすべて `held` で止まる。先に `python3 .claude/skills/aipm-guided/package.py add-questions --layer <Layer> --apply` で質問票を横に添える（下の「既存の箱に質問票を添える・手作りの質問票を取り込む」）。添えた後は6つの動きがすべて使える
- **AIPM ライトモードの箱:** 仮説のシートが無いので使えない（`held`）
- **保存済みの箱:** 版を持てる保存済みの箱（archive 済みの sheets_v1・box_root_v1）では、add・update は `held` で止まる（一覧の追記の流れ redit は質問票にまだ対応していない）。decide・skip は本人の判断を書く操作なので使える。ただし decide が書くのは判断の欄（`keep`・`owner_reason`・`owner_decision`・`decided_on`）だけで、`text` などの同時の修正を入力に入れると止まる。一覧の追記（redit）をしたことのある箱では、decide・skip の後に、最後の追記からの差として検査に警告（W_REDIT）が出る（仮説の判定 judge・論点の resolve と同じ）。material・coverage は使える。保存済みの nested_v1 の箱は止まらずに書き、add・update の結果に「先に migrate-sheets で sheets_v1 へ」の案内が付く。**横に添えた質問票**（契約 v6 までの箱に add-questions で足したもの）は保存した一覧に含まれないので、保存済みの箱でも add・update が書け、decide は文の修正も同時に書ける
- **私的・機密の Layer:** material・coverage は質問の文と本人の言葉を返すので、私的・機密に当たる Layer では `held` で止まる。本人がその Layer を名指しで選んだときだけ、入力に `allow_sensitive: true` を書いて呼ぶ

## 動き

| 動き | 何をするか | 書くか |
| --- | --- | --- |
| material | 仮説の一覧（番号・種類・主張・状態）と、仮説ごとの質問の番号、未確定の質問の行、次に振られる番号を返す | 書かない |
| add | 質問を1行以上足す（AI の下書き）。番号は続きから振る | 試す → `--apply` |
| update | 未確定の行の下書きの欄を直す。確定済みの行は直せない（直すなら decide） | 試す → `--apply` |
| decide | 1行を確定する。残す（keep）か外す（drop）と、本人の理由を書く。本人の回答の受け取り（receipt）が必須 | 試す → `--apply` |
| skip | 仮説に「質問を置かない」理由を書く（`uncovered_hypotheses`）。本人の回答の受け取りが必須 | 試す → `--apply` |
| coverage | 仮説との照合の結果（つながらない質問・質問の無い仮説・質問を置かないと決めた仮説・食い違い）と、未確定の行の番号を返す | 書かない |

**未確定と確定済み:** `owner_reason`（本人の理由）があり、`keep` が `keep` か `drop` の行が確定済み。それ以外は未確定。add・update で `keep` に `keep`・`drop` を入れても、本人の理由が無い間は AI の案の扱い。

## 入力

| 動き | 入力できる欄 |
| --- | --- |
| add | `rows`（必須。行のリスト）。各行に `text`（必須）・`keep`（案。省くと undecided）・`where`・`hypothesis_ids`・`problems`・`candidate`・`why`・`changes`・`note`・`sources` |
| update | `id`（必須）と、add の行と同じ欄。空の値（`''`・`[]`）を渡すとその欄を消す（`text`・`keep` は消せない） |
| decide | `id`・`keep`（keep か drop）・`owner_reason`・`receipt`（以上必須）、`owner_decision`、同時に直す `text`・`where`・`hypothesis_ids`・`why`・`changes`・`note` |
| skip | `hypothesis_id`・`note`・`receipt`（以上必須）。取り消すときは `note` の代わりに `remove: true`（`receipt` は必須） |
| material・coverage | 入力なし（私的・機密の Layer では `allow_sensitive: true`） |

| 欄 | 中身 |
| --- | --- |
| `text` | 質問の文 |
| `keep` | undecided（未定）／keep（残す）／drop（外す） |
| `where` | どこで・誰に聞くか（面談・メール・アンケート など） |
| `hypothesis_ids` | 対応する仮説の番号のリスト（同じ箱の仮説の一覧にある番号だけ。無い番号は検査で止まる） |
| `problems`・`candidate` | 文字列のリスト（参照の検査はしない） |
| `why` | なぜ聞くか |
| `changes` | 答えで何が変わるか（答えによって次の動きがどう分かれるか） |
| `note` | 補足 |
| `sources` | 下書きの出どころ（会議名・文書のパスなど）のリスト |
| `owner_reason` | 残す・外す理由。**本人の言葉そのまま**（decide だけ） |
| `owner_decision` | 本人の決定をひとことで（decide だけ・任意） |

`owner_reason`・`owner_decision`・`decided_on` を add・update の入力に書くと止まる。`decided_on` は decide が受け取りの日付から入れる（入力には書かない）。

## 本人の回答の受け取り（receipt）

decide と skip は、本人の回答の受け取りを入力に持つときだけ通る。

```yaml
receipt:
  kind: user_reported
  actor: actual_user
  decision: decide_question_row      # skip のときは skip_hypothesis_question
  quote: "<本人の回答の原文>"
  received_at: "2026-11-28T10:00:00+09:00"
  scope_ids: [<この Layer の scope_id>]
  rows: [Q3]                          # skip のときは仮説の番号（例 [H4]）
```

- `owner_reason` と `owner_decision`（skip では `note`）は、`quote` の中にそのまま含まれる文字列でなければ書けない（空白と改行の違いは無視する）。AI が言い換えた文・要約した文は通らない。本人の言葉が短いときは、短いまま書く
- `keep`（残す・外す）は `quote` の本人の言葉の向きと合わせる。道具は向きまでは照合しないので、AI が確かめる
- decide で `text` などを同時に直したときは、確定した時点の質問の文と直した欄の名前も確認の記録に残る。直した文は `--apply` の前に本人に見せる
- `quote` には、この会話で本人が実際に言った文をそのまま入れる。AI が文を作って入れない。本人が理由を言っていないときは、decide を呼ばずに本人に聞く
- `received_at` は本人が答えた日時。その日付が `decided_on` になる。先の日付は通らない
- `rows` は確定する1行だけ。1回の decide で確定するのは1行（1項目ずつ本人が理由を言う使い方に合わせている）
- 受け取りは、書いた後に Layer の `Context/question_confirmations.yaml` に1件ずつ残る。検査（validate）は、`owner_reason` があるのにこの記録が無い行に警告を出す
- **決め直し:** 確定済みの行にもう一度 decide できる（新しい受け取りが要る）。行は新しい値になり、前の受け取りは `question_confirmations.yaml` に残る。skip も同じで、同じ仮説にもう一度 skip すると理由が替わる

## 進め方

1. `question.material` で仮説の一覧と今の質問票を読み、質問の下書き（質問の文・対応する仮説・なぜ聞くか・答えで何が変わるか）を会話で本人に見せる。相手の事情や答えを推測で書かない
2. 本人が直す・足すと言ったものを反映し、入力の YAML を Layer の中（例 `Context/pm_ops/question_<日付>.yaml`）に置いて、`package.py op --name question.add --layer <Layer> --input <YAML>` で**試す**（書かない。書いた後の検査で新しく出る問題を返す）。問題が無ければ同じコマンドに `--apply` を付けて書く
3. 1項目ずつ、残すか外すかと理由を本人に聞く。本人が言ったら、その原文を `quote` に入れて `question.decide` を試し、`--apply` で書く。下書きの文を直すだけなら `question.update`
4. 質問を置かない仮説があれば、本人の理由を `question.skip` で書く
5. 最後に `question.coverage` で照合し、つながらない質問・質問の無い仮説・未確定の行を本人に伝える

```yaml
# 例: Context/pm_ops/question_add.yaml（add。架空の案件「町のパン屋の予約アプリ」）
rows:
  - text: 取り置きの電話は何時ごろに多いですか
    where: 店主への面談
    hypothesis_ids: [H1]
    why: 仕込みの時間と重なっているかを知るため
    changes: 重なっているなら、受付を前日の夜に寄せる機能を先に作る
```

```yaml
# 例: Context/pm_ops/question_decide_Q1.yaml（decide）
id: Q1
keep: keep
owner_reason: 最初に何を作るかがこれで決まる
receipt:
  kind: user_reported
  actor: actual_user
  decision: decide_question_row
  quote: "Q1 は残す。最初に何を作るかがこれで決まる。"
  received_at: "2026-11-28T10:00:00+09:00"
  scope_ids: [L-XXXX-x]
  rows: [Q1]
```

## 既存の箱に質問票を添える・手作りの質問票を取り込む

契約 v6 までの版で作った一覧つきの AIPM の箱には質問票が無い。`package.py add-questions` で足す。`--apply` なしは予定だけを返し、何も書かない。

```bash
python3 .claude/skills/aipm-guided/package.py add-questions --layer <Layer>            # 予定を見る
python3 .claude/skills/aipm-guided/package.py add-questions --layer <Layer> --apply    # 空の質問票を横に添える
```

- **足されるもの:** 一覧の置き場（sheets_v1 は `Sheets/`、古い形は `registers/`）に `questions.yaml` と記録 `questions_sheet.yaml` の2つ。記録が、このシートだけを最新の契約の質問票の定義に結ぶ。箱の契約・manifest・他のシート・保存した版は変わらない。添えたシートは箱の一覧に含まれず、保存（archive）・版（register / apply）・redit の対象外で、Layer の箱に残る。箱の保存（archive）では保存先へ写らない。質問票は本人の言葉での理由を含むので、ほかの場所へ写す前に本人が中を確かめる
- **止まるとき:** `Context/question_confirmations.yaml` が読めない・形が違う（取り込みの前に確かめ、何も書かない）／一覧の無い Layer・AIPM ライトモードの箱（仮説のシートが無い）／同じ名前のファイルが記録なしで既にあり、空でない／足した後の検査で新しいエラーが出る（足した2つを取り除いて止まる）。契約に質問票を持つ箱（v7 以降）では何も足さない

**手で作った質問票を取り込む:** 受けるのは、見本 `references/handmade-questions.example.yaml` の形（先頭に `items`）か、標準の形（先頭に `questions`）だけ。違う形の表は、先に見本の形へ書き直してから取り込む。取り込みの指定を Layer の中（例 `Context/pm_ops/question_import.yaml`）に置き、`--input` で渡す。

```yaml
source: Sheets/question_map.yaml        # 手で作ったファイル（Layer から見たパス）
keep_map: {残す: keep, 外す: drop, 検討中: undecided}   # 手で作ったファイルの keep の値 → undecided / keep / drop
```

```bash
python3 .claude/skills/aipm-guided/package.py add-questions --layer <Layer> --input Context/pm_ops/question_import.yaml           # 変換の結果を見る（書かない）
python3 .claude/skills/aipm-guided/package.py add-questions --layer <Layer> --input Context/pm_ops/question_import.yaml --apply
```

1. まず `--apply` なしで呼ぶ。`keep` に語彙の外の値があり `keep_map` に無ければ、その値の一覧を返して止まる。値の対応は AI が推測で決めず、本人に確かめて `keep_map` に書く
2. 結果の `import` を本人に見せる: 取り込む件数・確定済みの件数・振り直した番号（`renumbered`）・先頭の版や更新日（`source_top`）・取り込まなかったキー（`unmapped_row_keys`・`unmapped_top_keys`）・照合の結果（`coverage`）
3. 本人が確かめた後に `--apply`。元のファイルは残る（消さない・書き換えない）

手で作ったファイルが、一覧の置き場の `questions.yaml` と同じ名前・同じ場所にあるときは、そのままでは添えられず（記録の無い、空でない同じ名前のファイルがあると止まる）、`source` にも指定できない（箱の質問票そのものは取り込めない）。先にそのファイルを Layer の `Context/`（例 `Context/handmade_questions.yaml`）へ本人が移し、移した先を `source` に書いて取り込む

| 手で作ったキー | 質問票の欄 | 扱い |
| --- | --- | --- |
| `items` | `questions` | 一覧のキーを替える |
| `id` | `id` | `Q<数字>` の形ならそのまま。違う形は、ファイルの中の Q の番号の最大の続きから振り直し、元の番号を `note` に残す |
| `where`・`text`・`why`・`changes`・`problems`・`candidate` | 同じ名前 | そのまま（空の値は書かない） |
| `hypotheses` | `hypothesis_ids` | 名前を替える。箱に無い仮説の番号があれば止まる |
| `keep` | `keep` | `keep_map` で語彙に直す。空なら undecided |
| `owner_reason`・`owner_decision` | 同じ名前 | そのまま（本人が手で書いた言葉として扱う）。`owner_reason` のある行ごとに、`Context/question_confirmations.yaml` へ取り込みの記録（`kind: imported`・元のファイルのパスと sha256）を残す。`decided_on` は書かない |
| `uncovered_hypotheses` の `id`・`note` | `hypothesis_id`・`note` | 名前を替える |
| 先頭の `version`・`updated`・`source` | — | シートには入れず、記録 `questions_sheet.yaml` の `imported_from` に残す。契約に質問票を持つ箱（v7 以降）に取り込むときは記録のファイルが無いので、結果の `source_top` に出るだけ（残したいときは本人が note などに書く） |
| 上に無いキー | — | 取り込まず、結果に一覧で出す |

- 取り込めるのは、まだ質問票が無い箱（横に添える）か、質問票が空の箱（契約 v7 以降。保存済みの箱を除く）だけ。行のある質問票には重ねて取り込まない
- 一覧のキーが `questions` のファイル（標準の形）は、すべての欄をそのまま写す（`keep_map` は要らない）。受け取りか取り込みの記録が既にある行には、取り込みの記録を足さない

**箱を作り直す操作の前に:** 添えた2つのファイルがあると、箱を作り直す操作（reset-to-init・migrate-layout・migrate-sheets）は「契約に無いファイルがある」と止まる（横に添えたステークホルダーのシートと同じ）。作り直すときは次の順に進める。

1. `questions.yaml` と `questions_sheet.yaml` を Layer の `Context/`（例 `Context/kept_questions.yaml`）に手で移す
2. 箱を作り直す
3. 取り込みの指定の `source` に移した `questions.yaml` を書き、`add-questions --input … --apply` で戻す（標準の形なのでそのまま写る）。本人の確認の記録は `Context/question_confirmations.yaml` にあるので残る

## 守ること

- 質問を残す・外す、質問を置かない仮説を AI が決めない。確定は本人の言葉があるときだけ
- 質問票に、聞いた後の答えは書かない。答えは会議の記録に残し、仮説の判定は `package.py judge`（本人・判断者）と pm-hypothesis の propose（AI の案）で行う
- 行は消さない。聞かないと決めた質問は、本人の理由を付けて `keep: drop` にする
- AI-PLC の backlog・Task の状態、仮説の一覧は変えない
- 人は役割・所属で書き、評価・連絡先は書かない。鍵・トークン・パスワード・口座番号は書かない。質問票は本人の言葉を含むので、共有の場所や公開のリポジトリへ写す前に、本人が中を確かめる
