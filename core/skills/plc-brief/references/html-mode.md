# HTMLモード — 内容から構成する図解資料

`HTML`・`--html`・`HTMLモード`・`HTMLページとして`・`--html-slides`は同じ入口。複数aliasの併記で形式確認は不要。HTMLの相談/質問だけ、`--output`だけでは生成しない。通常依頼は文章を返す。

[graphical-recipe.md](graphical-recipe.md)の内容判断を実行し、[slides-mode.md](slides-mode.md)の書式と`render_slides.py`のCLIを使う。`render_html.py`は本文の変換に使う部品で、HTMLの依頼を直接は送らない。

**中身を LocalLLM だけに渡す案件**（intent の `classification.content_handling` が `local-only`。親の案件も見る。確認できなければ限定とみなす）では、実成果・証拠・既存の説明本文を読まない。指定されても使わず、状態と記録だけで作った説明を元本文にする。

説明本文は一度だけ作る。既存本文指定ならそのbytesを使い、重要な事実/期待と実績/未知/出典/確認時点を保持して、短い表示Claimと図を組み立てる。描画と意味照合に失敗したら**図解HTML生成未達**と原因/未作成または不完全な新規pathを示す。文章を添える場合もHTML成功と称さない。

明示HTMLの新規一時Markdown/layout JSON・排他的な新規HTML1file・必要な日付directoryだけを保存する。対象Projectの管理正本/成果/Registry/WillDoは変更しない。保存root/canonical path/sole writerはcallerが確認し、保存前検査、生成後の全文/出典/実表示QAを行う。ローカルリンクと短い説明を返す。

## 入力書式と保存境界

対応は段落、`#`〜`######`見出し、平坦な箇条書き/番号リスト、引用、閉じたfenced code、inline code、`**太字**`/`__太字__`/`*斜体*`、`[表示名](URL)`。元の段落・見出しレベル・順序・番号・強調を保つ。raw HTMLは文字として表示する。URLはhttp/https/mailto/ローカル絶対file/ローカルパスだけで、リンクをクリックするまでアクセスしない。ローカルパスにquery/fragmentや`:行番号`は未対応。URL符号化されたローカルパスは復号して絶対file URLにする。空白入りは`[資料](<path with spaces.md>)`。コード中のHTMLは実行しない。

3重の強調記号、表、入れ子/継続インデントリスト、チェックリスト、画像、参照リンク定義、脚注、Setext見出し/水平線、未閉鎖codeは未対応としてエラー。その他のMarkdown拡張（単独underscore斜体、自動リンク、取り消し線等）は変換せず文字を表示する。この変換器を一般Markdownとして扱わない。必要な未対応形式が元本文にあれば説明を作り直さず、HTML化の未対応を明示して文章を返す。

出力はUTF-8の1ファイル。CSS内蔵、スクリプト/外部CSS/画像なし。スマホ用viewportと長い文字列の折返し、キーボードfocus表示を含む。クイズ・根拠にない効果の推定・サービス公開はHTML化に含めない。図解は元本文の事実/関係を保持して構成する。ソース本文のSHA-256をHTMLのmetaに残す。説明対象は読取専用、**明示HTML出力の新規ファイル・変換に必要な一時本文・必要な日付ディレクトリだけ**が保存の例外。AI-PLC の作業の記録は呼び出し元の案件で行い、説明対象の改変と混同しない。
