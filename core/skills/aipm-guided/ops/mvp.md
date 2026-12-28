# pm-mvp｜試作のシートの操作（AIPM）

AIPM の箱の中の「試作のシート」（mvps.yaml。sheets_v1 は `Sheets/` の直下、それより前の形は `registers/` の中）を扱う操作の型です。試作のシートは、仮説を確かめるために作る試作（MVP）の一覧で、1つの試作ごとに名前・中身・状態・作る順番・試す仮説の番号・その試作で分かることと分からないことを持ちます。仮説は pm-hypothesis、質問票は pm-question、やることは pm-todo。

**依頼文の例**：「紙の予約票で手動の受付をする試作を足して」「MV2 は作り始めた」「H2 は MV1 と MV2 で試す」「H4 は名簿で数えられるので試作では試さない」「試作と仮説を照合して」

## 使える Layer（最初に確かめる）

`python3 .claude/skills/aipm-guided/package.py op --layer <Layer> --name check` を呼ぶ。`unselected`（AIPM を選んでいない・一覧を選んでいない）か `pass: false`（選択が Hold）なら、何も書かずに理由を伝えて止まる。

- **試作のシートの無い箱:** 試作のシートは契約 v8 からの箱（一覧つきの AIPM の箱）にある。それより前の箱では、7つの動きがすべて `held` で止まる。先に `python3 .claude/skills/aipm-guided/package.py add-mvps --layer <Layer> --apply` で試作のシートを横に添える（下の「既存の箱に試作のシートを添える・手作りの対応表を取り込む」）。添えた後は7つの動きがすべて使える
- **AIPM ライトモードの箱:** 仮説のシートが無いので使えない（`held`）
- **保存済みの箱:** 版を持てる保存済みの箱（archive 済みの sheets_v1・box_root_v1）で、試作のシートが契約にある箱（v8 以降）では、add・update・link は `held` で止まる（一覧の追記の流れ redit は試作のシートにまだ対応していない）。move（状態だけを書く）と skip（本人の判断を書く）は使える。一覧の追記（redit）をしたことのある箱では、move・skip の後に、最後の追記からの差として検査に警告（W_REDIT）が出る（ToDo の move・質問票の skip と同じ）。横に添えた試作のシートは保存した一覧に含まれないので、保存済みの箱でも7つの動きがすべて使える
- **私的・機密の Layer:** material・coverage は仮説の主張と試作の中身を返すので、私的・機密に当たる Layer では `held` で止まる。本人がその Layer を名指しで選んだときだけ、入力に `allow_sensitive: true` を書いて呼ぶ

## 動き

| 動き | 何をするか | 書くか |
| --- | --- | --- |
| material | 仮説の一覧（番号・種類・主張・状態）と、仮説ごとの試作・質問の番号、試作の一覧、次に振られる番号を返す | 書かない |
| add | 試作を1行以上足す。番号（MV1…）は続きから振る。`status` を省くと `idea` | 試す → `--apply` |
| update | 1行の欄を直す。空の値を渡すとその欄を消す。`status` は直せない（move を使う） | 試す → `--apply` |
| move | 1行の状態を変える。6つの状態のどれからどれへも変えられる | 試す → `--apply` |
| link | 仮説1つについて、試す試作の組を決める。同時に、その仮説について試作で分かること・分からないことを書ける | 試す → `--apply` |
| skip | 仮説に「試作では試さない」理由を書く（`untested_hypotheses`）。本人の回答の受け取り（receipt）が必須 | 試す → `--apply` |
| coverage | 仮説・質問票との照合の結果を返す | 書かない |

## 入力

| 動き | 入力できる欄 |
| --- | --- |
| add | `rows`（必須。行のリスト）。各行に `name`（必須）・`status`（省くと idea）・`summary`・`order`・`hypothesis_ids`・`shows`・`not_shows`・`note`・`sources` |
| update | `id`（必須）と、`name`・`summary`・`order`・`hypothesis_ids`・`shows`・`not_shows`・`note`・`sources`。空の値（`''`・`[]`）を渡すとその欄を消す（`name` は消せない）。`status` を渡すと止まる |
| move | `id`・`status`（どちらも必須） |
| link | `hypothesis_id`（必須）と、`mvp_ids`・`shows`・`not_shows`・`note` のうち1つ以上 |
| skip | `hypothesis_id`・`note`・`receipt`（以上必須）。取り消すときは `note` の代わりに `remove: true`（`receipt` は必須） |
| material・coverage | 入力なし（私的・機密の Layer では `allow_sensitive: true`） |

| 欄 | 中身 |
| --- | --- |
| `name` | 試作の名前 |
| `status` | idea（案）／planned（作ると決めた）／building（作成中）／built（できた）／tested（試し終えた）／dropped（やめた） |
| `summary` | 中身（何を作り、どう試すか） |
| `order` | 作る順番。1以上の整数。同じ数を複数の行に書ける（並行して作る） |
| `hypothesis_ids` | 試す仮説の番号のリスト（同じ箱の仮説の一覧にある番号だけ。無い番号は止まる） |
| `shows`・`not_shows` | この試作で分かること・分からないこと |
| `note` | 補足 |
| `sources` | 下書きの出どころ（会議名・文書のパスなど）のリスト |

**link の動き:**

- `mvp_ids` を渡したときだけ、試作との対応を書き換える。書いた組に入っている試作にはその仮説の番号を足し、入っていない試作からは外す。空のリスト（`mvp_ids: []`）なら、すべての試作からその仮説を外す
- 書き換えるのは、やめた試作（dropped）以外の行だけ。やめた試作の `hypothesis_ids` は変えない（何を試すつもりだったかの記録を残す）。`mvp_ids` にやめた試作や箱に無い番号を書くと止まる
- `shows`・`not_shows`・`note` は、先頭の `hypothesis_notes` のその仮説の件に書く（複数の試作を合わせて、その仮説について何が分かるか）。空の値を渡すとその欄を消し、3つとも無くなったら件ごと消す
- 試作の側から1行だけ直すときは、update の `hypothesis_ids` を使う

**「試作では試さない」と決めた仮説との食い違い:** `untested_hypotheses` にある仮説を、やめていない試作が試している状態を「食い違い」と呼ぶ。add・update・link・move・skip でこの状態になるときも書き、結果の `conflicts` に仮説と試作の番号を返す（検査も警告を出す）。本人が考えを変えて試作で試すことにした場面で、先に対応を書けるようにするため。食い違いは、skip の取り消し（`remove: true`。本人の受け取りが要る）か、対応を外すことで解く。結果に `conflicts` が出たら本人に伝える。

## 本人の回答の受け取り（receipt）

受け取りが要るのは skip だけ。「この仮説は試作では試さない」は本人の判断で、照合の結果を変えるため。試作の名前・中身・状態・対応は事実の記録と AI の下書きなので、受け取りは要らない。

```yaml
receipt:
  kind: user_reported
  actor: actual_user
  decision: skip_hypothesis_mvp
  quote: "<本人の回答の原文>"
  received_at: "2026-12-01T10:00:00+09:00"
  scope_ids: [<この Layer の scope_id>]
  rows: [H4]                          # 仮説の番号を1つ
```

- `note` は、`quote` の中にそのまま含まれる文字列でなければ書けない（空白と改行の違いは無視する）。AI が言い換えた文・要約した文は通らない
- `quote` には、この会話で本人が実際に言った文をそのまま入れる。AI が文を作って入れない。本人が理由を言っていないときは、skip を呼ばずに本人に聞く
- `received_at` は本人が答えた日時。先の日付は通らない
- 受け取りは、書いた後に Layer の `Context/mvp_confirmations.yaml` に1件ずつ残る。取り消し（`remove: true`）も1件として残り、その仮説は「確認の記録が無い」扱いに戻る。検査（validate）は、`untested_hypotheses` にあるのに確認の記録が無い仮説に警告を出す
- 同じ仮説にもう一度 skip すると理由が替わる（新しい受け取りが要る）

## 照合（coverage）が返すもの

| キー | 中身 |
| --- | --- |
| `unlinked_mvps` | どの仮説も試さない試作 |
| `hypotheses_without_mvp` | 試作の無い仮説（「試作では試さない」と決めた仮説を除く。質問があるかは問わない） |
| `hypotheses_unchecked` | 試作でも質問でも確かめられない仮説 |
| `hypotheses_decided_unchecked` | 確かめないと決めた仮説（試作も質問も無く、「試作では試さない」と決めてあり、質問票でも「質問を置かない」と決めてある。質問票の無い箱では「試作では試さない」だけでよい） |
| `conflicts` | 食い違い（上の節） |
| `by_hypothesis` | 仮説ごとの、試す試作の番号・聞く質問の番号・「試作では試さない」の有無 |
| `hypotheses_per_mvp` | 試作ごとの、試す仮説の数 |
| `counts` | 試作の行の数（`mvps`）、やめていない試作の数（`live`）、やめた試作の数（`dropped`） |
| `question_sheet_note` | 質問票が無い・読めないときの説明の文（読めたときは出ない） |
| `question_sheet` | 質問票の読み方。`ok`（読めた）／`none`（箱に質問票が無い。質問は0件として数える）／`unreadable`（ファイルを読めない。質問も「質問を置かない」の記録も0件として数えるので、確かめないと決めた仮説は出ない） |

- やめた試作（dropped）と、外した質問（`keep: drop`）は数えない
- 判定が済んだ仮説（supported・not_supported）は、`hypotheses_without_mvp`・`hypotheses_unchecked`・`hypotheses_decided_unchecked` に出ない。`conflicts` と `by_hypothesis` には出る
- 質問票は読むだけで、書き換えない。横に添えた質問票（契約 v6 までの箱）も読む
- 照合の結果はファイルに持たない。試作・仮説・質問を足すたびに変わるので、見るたびに coverage を呼ぶ

## 進め方

1. `mvp.material` で仮説の一覧と今の試作のシートを読み、試作の案（名前・中身・試す仮説・分かることと分からないこと）を会話で本人に見せる。試した結果や相手の反応を推測で書かない
2. 本人が直す・足すと言ったものを反映し、入力の YAML を Layer の中（例 `Context/pm_ops/mvp_<日付>.yaml`）に置いて、`package.py op --name mvp.add --layer <Layer> --input <YAML>` で**試す**（書かない。書いた後の検査で新しく出る問題を返す）。問題が無ければ同じコマンドに `--apply` を付けて書く
3. 状態が変わったら `mvp.move`、欄を直すなら `mvp.update`、仮説の側から対応を決めるなら `mvp.link`
4. 試作では試さない仮説があれば、本人の理由を `mvp.skip` で書く
5. 最後に `mvp.coverage` で照合し、どの仮説も試さない試作・試作でも質問でも確かめられない仮説・食い違いを本人に伝える

```yaml
# 例: Context/pm_ops/mvp_add.yaml（add。架空の案件「町のパン屋の予約アプリ」）
rows:
  - name: 紙の予約票とメッセージアプリでの手動の受付
    summary: 1店で2週間、取り置きをメッセージアプリで受けて紙の予約票に書き写す
    order: 1
    hypothesis_ids: [H1, H2]
    shows: 電話が減るか、常連客が前日の夜に頼むか
    not_shows: 店側の入力の手間
```

```yaml
# 例: Context/pm_ops/mvp_link_H2.yaml（link）
hypothesis_id: H2
mvp_ids: [MV1, MV2]
shows: MV1 と MV2 で、前日の夜の依頼がどれくらい来るかが分かる
not_shows: 常連客以外の客が使うかは分からない
```

```yaml
# 例: Context/pm_ops/mvp_skip_H4.yaml（skip）
hypothesis_id: H4
note: 店の数は商店街の名簿で数えられる
receipt:
  kind: user_reported
  actor: actual_user
  decision: skip_hypothesis_mvp
  quote: "H4 は試作では試さない。店の数は商店街の名簿で数えられる。"
  received_at: "2026-12-01T10:00:00+09:00"
  scope_ids: [L-XXXX-x]
  rows: [H4]
```

## 既存の箱に試作のシートを添える・手作りの対応表を取り込む

契約 v7 までの版で作った一覧つきの AIPM の箱には試作のシートが無い。`package.py add-mvps` で足す。`--apply` なしは予定だけを返し、何も書かない。

```bash
python3 .claude/skills/aipm-guided/package.py add-mvps --layer <Layer>            # 予定を見る
python3 .claude/skills/aipm-guided/package.py add-mvps --layer <Layer> --apply    # 空の試作のシートを横に添える
```

- **足されるもの:** 一覧の置き場（sheets_v1 は `Sheets/`、古い形は `registers/`）に `mvps.yaml` と記録 `mvps_sheet.yaml` の2つ。記録が、このシートだけを最新の契約の試作のシートの定義に結ぶ。箱の契約・manifest・他のシート・保存した版は変わらない。添えたシートは箱の一覧に含まれず、保存（archive）・版（register / apply）・redit の対象外で、Layer の箱に残る。箱の保存（archive）では保存先へ写らない
- **添えた後:** 7つの動きと検査（validate）が、契約にあるシートと同じように動く。照合は、契約にある質問票も、横に添えた質問票（契約 v6 までの箱）も読む
- **止まるとき:** `Context/mvp_confirmations.yaml` が読めない・形が違う（取り込みの前に確かめ、何も書かない）／一覧の無い Layer・AIPM ライトモードの箱（仮説のシートが無い）／同じ名前のファイルが記録なしで既にあり、空でない／足した後の検査で新しいエラーが出る（足した2つを取り除いて止まる）。契約に試作のシートを持つ箱（v8 以降）では何も足さない
- **取り込みの記録だけ書けなかったとき:** シートと記録 `mvps_sheet.yaml` を書いた後で `Context/mvp_confirmations.yaml` への書き込みに失敗すると、シートは残り、`confirmed_untested` の取り込みの記録だけが付かない（検査が「確認の記録が無い」と警告する）。もう一度 `add-mvps` を呼んでも「既にある」で止まるので、その仮説は `mvp.skip`（本人の受け取りつき）で確定する

**手で作った対応表を取り込む:** 受けるのは、見本 `references/handmade-mvps.example.yaml` の形（先頭に `mvps`・`map`・`not_mapped`）だけ。違う形の表は、先にこの形へ書き直してから取り込む。取り込みの指定を Layer の中（例 `Context/pm_ops/mvp_import.yaml`）に置き、`--input` で渡す。

```yaml
source: Sheets/hypothesis_test_map.yaml        # 手で作ったファイル（Layer から見たパス）
status_map: {できた: built, これから: planned}   # 手で作ったファイルの state の値 → idea / planned / building / built / tested / dropped
confirmed_untested: [H4]                        # 任意。「試作では試さない」の行のうち、本人が自分の判断だと確かめた仮説
```

```bash
python3 .claude/skills/aipm-guided/package.py add-mvps --layer <Layer> --input Context/pm_ops/mvp_import.yaml           # 変換の結果を見る（書かない）
python3 .claude/skills/aipm-guided/package.py add-mvps --layer <Layer> --input Context/pm_ops/mvp_import.yaml --apply
```

1. まず `--apply` なしで呼ぶ。`state` に語彙の外の値があり `status_map` に無ければ、その値の一覧を返して止まる。値の対応は AI が推測で決めず、本人に確かめて `status_map` に書く。`state` が空の行があるときも止まる（元のファイルに状態を書いてから取り込む）
2. 結果の `import` を本人に見せる: 取り込む試作の件数（`mvps`）・仮説ごとのメモの件数（`hypothesis_notes`）・「試作では試さない」の行（`untested_hypotheses`）・振り直した番号（`renumbered`）・先頭の版や更新日（`source_top`）・取り込まなかったもの（`unmapped_row_keys`・`unmapped_top_keys`・`not_imported_short`）・照合の結果（`coverage`）
3. 「試作では試さない」の行は、本人が「自分の判断だ」と確かめた仮説の番号だけを `confirmed_untested` に書く。書いた行には取り込みの記録（`kind: imported`・元のファイルのパスと sha256）が `Context/mvp_confirmations.yaml` に残る。書かなかった行は取り込まれるが、検査が「確認の記録が無い」と警告する（結果の `untested_without_record`）。後から `mvp.skip`（受け取りつき）で確定できる。AI が本人の代わりに `confirmed_untested` を埋めない
4. 本人が確かめた後に `--apply`。元のファイルは残る（消さない・書き換えない）

手で作ったファイルが、一覧の置き場の `mvps.yaml` と同じ名前・同じ場所にあるときは、そのままでは添えられず（記録の無い、空でない同じ名前のファイルがあると止まる）、`source` にも指定できない。先にそのファイルを Layer の `Context/`（例 `Context/handmade_mvps.yaml`）へ本人が移し、移した先を `source` に書いて取り込む

| 手で作ったキー | 試作のシートの欄 | 扱い |
| --- | --- | --- |
| `mvps[].id` | `id` | `MV<数字>` の形ならそのまま。違う形は、ファイルの中の MV の番号の最大の続きから振り直し、元の番号を `note` に残す。`map[].tests` の中の番号も同じ対応で替える。同じ番号が2行にあると止まる |
| `mvps[].name` | `name` | そのまま |
| `mvps[].state` | `status` | `status_map` で語彙に直す（語彙と同じ値はそのまま） |
| `map[].hypothesis` | `hypothesis_notes[].hypothesis_id` | 箱に無い仮説の番号があれば止まる。同じ仮説が2件あると止まる |
| `map[].tests` | 各試作の `hypothesis_ids` | 向きを替える（書いてある試作の行に、その仮説の番号を足す）。`mvps` に無い番号があれば止まる |
| `map[].shows`・`not_shows` | `hypothesis_notes[].shows`・`not_shows` | そのまま（どちらも空の仮説には件を作らない） |
| `map[].short` | — | 取り込まず、結果の `not_imported_short` に出す（仮説の主張は仮説のシートが持つ） |
| `not_mapped[].hypothesis`・`note` | `untested_hypotheses[].hypothesis_id`・`note` | 名前を替える。`note` が空の行があると止まる。確認の記録は `confirmed_untested` に書いた仮説だけ |
| 先頭の `version`・`updated` | — | シートには入れず、記録 `mvps_sheet.yaml` の `imported_from` に残す。契約に試作のシートを持つ箱（v8 以降）に取り込むときは記録のファイルが無いので、結果の `source_top` に出るだけ |
| 上に無いキー | — | 取り込まず、結果に一覧で出す |

- 取り込めるのは、まだ試作のシートが無い箱（横に添える）か、試作のシートが空の箱（契約 v8 以降。保存済みの箱を除く）だけ。行のあるシートには重ねて取り込まない
- 手で作った形と見なすのは、行に `state` があるか、先頭に `map`・`not_mapped` があるファイル。それ以外で先頭が `mvps` のファイル（標準の形）は、すべての欄をそのまま写す（`status_map` は要らない）。両方の形が混ざったファイルは止まる
- 取り込んだ試作の行には `summary`・`order`・`shows`・`not_shows` が無いので、取り込みの後に `mvp.update` で足す
- 標準の形を取り込むとき、受け取りか取り込みの記録が既にある「試作では試さない」の行には、記録を足さない（箱を作り直しても `Context/` の記録は残る）

**箱を作り直す操作の前に:** 添えた2つのファイルがあると、箱を作り直す操作（reset-to-init・migrate-layout・migrate-sheets）は「契約に無いファイルがある」と止まる（横に添えた質問票・ステークホルダーのシートと同じ）。作り直すときは次の順に進める。

1. `mvps.yaml` と `mvps_sheet.yaml` を Layer の `Context/`（例 `Context/kept_mvps.yaml`）に手で移す
2. 箱を作り直す
3. 取り込みの指定の `source` に移した `mvps.yaml` を書き、`add-mvps --input … --apply` で戻す（標準の形なのでそのまま写る）。本人の確認の記録は `Context/mvp_confirmations.yaml` にあるので残る

## 守ること

- 「試作では試さない」を AI が決めない。書くのは本人の言葉があるときだけ
- 試作のシートに、試した結果は書かない。結果は会議の記録に残し、仮説の判定は `package.py judge`（本人・判断者）と pm-hypothesis の propose（AI の案）で行う
- 行は消さない。やめた試作は `mvp.move` で `dropped` にする
- AI-PLC の backlog・Task の状態、仮説の一覧、質問票は変えない
- 人は役割・所属で書き、評価・連絡先は書かない。鍵・トークン・パスワード・口座番号は書かない
