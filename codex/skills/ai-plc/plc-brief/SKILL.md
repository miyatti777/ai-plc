---
name: plc-brief
description: AI-PLC Projectの目的・成果・使い方・期待効果を根拠から平易に説明する。説明対象は読取専用、HTML/HTMLスライド明示時は新規ローカルHTMLを保存。「このPJを説明して」「結局何ができた？」「HTMLモードで説明して」で使用。変更案の相談はplc-consult。
---

# Codex adapter: plc-brief

実行前に [Codex実行環境の読み替え](../references/codex-runtime.md)を読む。正本の手順・入力・モードは実行時に読み込み、以下は環境差分として適用する。

1. リポジトリルートの `.claude/skills/plc-brief/SKILL.md` を最後まで読み、その手順を正本として実行する。
2. 読取専用で目的・出来た成果・使い方・期待効果をつながった文章で説明し、重要な残件/不確実性を添えて止まる。通常は工程表や管理記録を列挙しない。説明対象のintent/backlog/成果物/Registryを変更しない。 用語と前提の補足・段落と短い見出し・要点だけの太字、必要場面の図解提案、本人希望時の対話/クイズは正本の出力ルールに従う。
   `HTML`・`--html`・`HTMLモード`・`HTMLページとして`・`--html-slides`の明示は、同じ図解HTMLの入口。正本の`references/html-mode.md`→`graphical-recipe.md`→`slides-mode.md`を読み、内容から枚数・順序・図解・組版を選んで`schema_version: "3.0"`のlayoutを作り、`render_slides.py`へ渡す。HTMLについての質問だけ・`--output`だけでは生成しない。保存するのは新規の一時Markdown/layout JSONと新規HTML1つ、必要な日付ディレクトリだけで、既存ファイルを上書きしない。根拠不足・未対応・不正入力なら理由を示して止め、黙って文章へ替えない。生成後の表示確認が未実施なら、そのことを書く。

3. 案内する `/plc-*` はCodexでは同名の `$skill` 指定に読み替える。スキル未掲載なら共通文書に従い実在するSKILL.mdの絶対パスで案内する。
4. 正本が欠ける場合は実行せず、欠落内容を報告する。
