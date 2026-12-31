# 内容適応HTMLの描画schema

普通HTMLとHTMLスライドは同義。`schema_version`は固定の文字列`"3.0"`、内容判断は[graphical-recipe.md](graphical-recipe.md)。1〜8枚を内容から選ぶ。決まった枚数や必須の欄はない。原文の短い量的/関係情報に合う部品の組合せを選ぶ。任意HTML/CSS/SVG/JS・外部font/画像/取得・公開・PDF/exportは入力しない。

## 共通CLIと保存

元本文はstrict UTF-8、1MiB以下。元bytesを変更せず`source_blocks`でP01/P02…を固定する。新規JSONは256KiB以下、重複key/NaN/Infinity/BOM/未知key/不正型を拒否。source hashは実bytesのlowercase SHA256。保存root内のcanonical新規pathとsole writerをcallerが確認する。親symlink/既存output/同名raceは拒否する。

`source_sha256`とblockの番号は、先に次で取り出す（何も保存しない。本文が対応形式かはここでは確認しない）。

```bash
python3 -B .claude/skills/plc-brief/scripts/render_slides.py --input /canonical/new-source.md --list-blocks
```

layoutを書いたら保存する。

```bash
python3 -B .claude/skills/plc-brief/scripts/render_slides.py \
  --input /canonical/new-source.md --layout /canonical/new-layout.json \
  --output /canonical/new-output.html --title '元本文に沿う説明名' \
  --scope '確認済みScope-ID' --checked-at '実際の日時とtimezone' \
  --source-kind current_brief --base-dir /absolute/repository/path
```

引数をシェル引用し本文を直接コマンドへ埋めない。保存済み本文なら`--source-kind saved_brief`。title80文字、scope80、checked-at160以内。base-dirは元リンクの基準。`--output`は必須。利用者が保存先を指定していなければ、`Flow/YYYYMM/YYYY-MM-DD/plc-brief-<制限したScope-ID>-<HHMMSS>-<unique>.html`の形で決めて渡す。親をls確認し必要な日付dirだけ作る。exit0は保存成功のみ、意味QA/実ブラウザQA/本人受入は別証拠。

## layoutの書式 — 厳密な安全部品

すべて表の必須keyだけを持つ。Claimは`text`（非空plain、240文字以下、LF8行まで/空行/TAB/CR/C0/DEL/bidi禁止）、`source_block_ids`（異なる実在Pnn1〜20件）、任意`strong_phrases`0〜4件（各120文字以下、一度だけ存在・重なりなし）。deck_titleとmain_messageは80文字/3行まで。出典ID一致は意味の証明ではない。

IDは`^[A-Za-z][A-Za-z0-9_-]{0,39}$`。slide IDはdeck内、component IDはslide内で一意。HTMLではslide番号でnamespace化する。入れ子JSON深度16まで、componentの親子深度4まで、各slide60/deck200部品まで。

| object | 必須key・許容値 |
| --- | --- |
| root | `schema_version:"3.0"`, `source_sha256`, `deck_title:Claim`, `slides`1〜8 |
| slide | `id`, `main_message:Claim`, `rationale`600文字plain（枚数/順/図/配置を選んだ理由、追加事実を書かない）, `components`1〜20 |
| group | `id`, `kind:"group"`, `arrangement` stack/grid, `columns`整数1〜4, `ratio` equal/wide-left/wide-right, `gap` compact/normal/wide, `surface` none/panel/dark/tinted, `children`1〜20 |
| text | `id`, `kind:"text"`, `role` title/heading/body/caption/metric, `claim:Claim`, `tone` neutral/info/success/pending |
| shape | `id`, `kind:"shape"`, `form` box/circle/diamond/rule, `claim:Claim`, `tone`同上 |
| connector | `id`, `kind:"connector"`, `from`, `to`, `label`100文字plain, `relation_kind` handoff/sequence/association/condition, `relation_source_block_ids`1〜20, `evidence_quote`1000文字以下・指定blockにexact substring |
| bars | `id`, `kind:"bars"`, `title:Claim`80文字以下, `unit:Claim`20文字以下, `scale` largest/total, `items`1〜12 |
| bar item | `label:Claim`80文字以下, `value`有限の非負数≤1e9（bool不可、少なくとも1正数）, `value_source_block_ids`1〜20, `evidence_quote`指定block内exact substring・同じ数値を含む。桁区切りのカンマ（`1,200`）と全角数字は読み替える。`3,5`を35とは読まない。引用が元本文の数の途中で切れている場合も拒否する。「万」「億」などの単位と、空白の桁区切りは読み替えないので、値と単位が合うかは作る側が確認する。式と分数（`2×10³`・`1/2`）も計算しない。数の直前のハイフンは負号と読み、上付きや分数が続く数と、空白のないカンマ区切りの列（`12,4,7`）は読まない |

stackはcolumns1/ratioequal。非equal比率はgrid2列。gridは800px以下で各列を縦にし、430px以下で余白/見出しを調整する。LLMはこの安全部品の順序・入れ子・列数・幅比・強調・表面を選ぶ。rendererは入力の順序/構成をそのまま描く。安全tokenに表せない配置は未対応と明示し、固定semantic templateへ埋め直さない。

shapeはラベル付きの箱/円/菱形を示すdiamond記号/罫線。図中ラベルを切り取るclipや絶対座標を使わない。connectorは同じslide内の異なるtext/shape IDを参照する**明示関係の図**（両端にリンク付きnodeラベル、固定SVG線/矢印、文字の関係ラベル）。隣接順を強制せず分岐・逆向き・非隣接が可能。同じpair重複/不存在nodeは拒否。associationは方向のない線。lineの位置が因果/時系列を新しく暗示しないかcallerが確認する。

barsの幅は実valueから計算し、largestは最大値、totalは表示値合計を100%として尺度ラベルを付ける。LLMは幅を手入力できない。label/unit/分類/母数・値の意味は元本文との意味QAで確認する。引用に数値があることだけで同じ測定だとは判断しない。metricの数字もClaim自身の出典・単位・意味を確認する。

色は意味を補助するだけ。状態が重要な箇所は「未確認」「提案」「実績」等をClaim本文で明示する。rationaleは構成の理由で、本文や図の新しい根拠ではない。source correspondence・各数値引用・全文decoded元文・元hash/確認時点を補足に残す。

## 保存前の意味照合と失敗

rendererは、ID・引用・数値が元本文にあることだけを検査する。関係や状態の意味が正しいかは判定できないので、callerが保存前に要点・図の端点・関係・状態を元本文と読み合わせる。例えば、根拠が「効果は未確認です」の箇所を引いて「効果は実証済み」と表示するlayoutは、検査を通っても保存しない。

blockは元本文の空行で区切る（閉じたfenced code内の空行では区切らない）。順にP01、P02…を付け、`source-Pnn`の出典anchorへ置く。decoded全文は原文欄へ保持し、CRはHTML entityで保全する。元本文のNUL・C0（TAB/LF/CR以外）・DEL、未対応のMarkdown、危険なURLは拒否する。

読取・検査・描画・8MiB以下へのencodeを全て終えてから、binary exclusive `xb`で1fileを新規作成する。入力はregular fileだけ。既存file・同名race・出力や親のsymlinkは拒否する。保存前の失敗はexit 2でoutputを作らない。作成後のwrite/close障害はexit 2で不完全な新規pathを示し、完成としない。親directoryの入替を完全には防げないので、sole writerと保存rootの確認をcaller側で維持する。

検査入口：`python3 -B -m unittest discover -s .claude/skills/plc-brief/tests -p 'test_render_*.py'`。単体検査の成功と、実ブラウザでの表示・本人の受け入れは別の証拠として扱う。
