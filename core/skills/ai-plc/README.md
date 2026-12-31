# AI-PLC (AI Product Lifecycle) System

Notion版AI-PLCパイプラインをClaude Code / Cursor環境に移植したスキル群。

## 4ステージパイプライン

| Stage | Skill | 概要 |
|-------|-------|------|
| 1. Collection | `01-collection/SKILL.md` | Goal設定・Context収集・Execution Context確立 |
| 2. Inception | `02-inception/SKILL.md` | Goal分析・再帰的分解・Backlog生成 |
| 3. Construction | `03-construction/SKILL.md` | Agent定義（要るときだけ: complex・platform_builder・慎重モード・委譲・長い実装。RUL_plc_adaptive §6） |
| 4. Operation | `04-operation/SKILL.md` | タスク実行・成果物生成・Post-Deliver Propagation |

## 自動完走モード

`/goal` の文で RUL_plc_session §10 を指すと、そのセッションの間は承認待ちで止めずに完走する（intent.yaml には何も記録しない）。Collection・Inception の完了報告の最後に Layer パスと開始列を埋めた短い `/goal` が1行出るので、それを貼る。新しい Goal から1本で走らせる「Goal から版」と、§10 の無い環境でも貼るだけで動く「自己完結版」も §10 にある。規定（自動で選ぶもの・保留する送信・停止・自動承認ログ）は RUL_plc_session §10 だけに定義。

## 関連ファイル

### Persistent Memory（`.claude/` 直下）
- `soul.md` — AIの行動原則・アイデンティティ
- `wiki/` — プロジェクト横断の知見ベース（LLM Wiki型: 概念ページ / sources / queries）
- CC native memory（`~/.claude/projects/<repo>/memory/`）— ユーザーモデル・好み・参照（PJ の状態は書かない。system §7 参照）

### Rules（`.claude/rules/`）
- `ai-plc-system.md` — ルートシステムルール（§1〜§22）
- `ai-plc-session.md` — セッション管理ルール
- `ai-plc-adaptive.md` — Adaptive Workflow + 深度判定

### Templates（`templates/` 配下）
- `templates/roles/` — ロールテンプレート（PM / architect / developer / content / tech_lead / generic）
- `templates/agents/` — エージェントテンプレート（research / implementation / coding / review / content / operation / task_patterns）

### Knowledge Wiki（`.claude/wiki/`）

LLM Wiki方式（Karpathy Second Brain系）の構造化知識ベース。規約は `wiki/wiki.md`（Schema）。

**4ページタイプ:**
- **概念ページ**（wiki直下・ASCIIスラッグ名）— テーマ別知見の本体。例: `ai-plc-operations.md`（AI-PLC運用知見）
- **sources/** — 1次ソース1本=1ページのサマリー
- **queries/** — 問いと回答のファイリング
- **特別** — `index.md`（索引・最初に読む）/ `log.md`（append-only履歴）

**運用:**
- **命名**: ファイル名=ASCIIスラッグ（kebab-case）必須。表示名（日本語）はH1+index表示名列 → `wiki/wiki.md`
- **Query運用**: いつ・誰がqueryを作り還元するか → `wiki/queries/README.md`
- **Lint**: 軽量（open 矛盾・非ASCII名・Last Updated 欠落・60KB超）を Phase 7 で月1回必須、フル6項目は手動 → `04-operation/knowledge-lint.md`（§10）

**📎 エディタ拡張（推奨）**: wikilink `[[slug]]` をクリック到達させるには Foam（`foam.foam-vscode`）等のwikilink対応拡張を導入する（`.vscode/extensions.json` に推奨登録済み）。本wikiはプレーン `[[slug]]` のみ使用（エイリアス `[[slug|表示名]]` は非対応拡張があるため使わない — 実測）。既に `[[...]]` が飛ぶ環境なら追加不要。
  - Cursorは大きな.md（例: `log.md`）のプレビュークラッシュ回避のため .md をrawテキストで開く設定（`.vscode/MARKDOWN_CRASH_TROUBLESHOOTING.md`）。Foamはraw編集画面でも `[[slug]]` を Cmd/Ctrl+click で辿れるため、プレビュー不要でナビゲートできる。

## 命名規則

| プレフィクス | 体系 | 例 |
|---|---|---|
| SKL_plc_* | Skills | SKL_plc_01_collection |
| RUL_plc_* | Rules | RUL_plc_system |
| TPL_* | Templates | TPL_role_developer |
| AGT_plc_* | Agents | AGT_plc_linter |

上は論理名。Claude Code で打つ名前は、パイプライン Stage が `/01-collection`〜`/04-operation`（Jev 実験版 `--with-jev` を入れると、Jev 監視つきの `/01-collection-jev`〜`/04-operation-jev` も使える — RUL_plc_adaptive §5 ルール6）、ユーティリティが `/plc-<機能>`（`.claude/skills/plc-<機能>/SKILL.md`。この `ai-plc/` の下ではなく `.claude/skills/` 直下に置く）、案件をまたいで見る・振るもの（AI-PLC の PPM スキル）と、任意で使える日次の入口が `/ppm`・`/ppm-<機能>`（同じく直下。日次の入口は使わなくても Stage の動きは変わらない。設定と書式は `.claude/skills/ppm/README.md`）。定義は RUL_plc_system §6、3層の区別は references/three-tiers.md。

| ユーティリティ | 用途 |
|---|---|
| `/ppm-someday` | いつかやるPJストック（登録・一覧・着手・取り消し） |
| `/ppm-registry` | Project Registry の照会・追加 |
| `/ppm-audit` | ステータス点検（食い違いの洗い出しと承認後の反映） |
| `/ppm-viewer` | Registry ビューアの起動 |
| `/ppm-pmo` | 複数案件の PMO（週次の整理・案件間の依存・共有資源の競合・判断メモ・決定の案件別の要求と反映の照合） |
| `/ppm-scan` | 指定した範囲の Notion・本人の公開 Slack 発言から案件の候補を1回だけ集め、収集メモにする |
| `/ppm-collection` | 依頼に似た既存の案件を最大3件出し、行き先を勧める（読み取り専用。`/01-collection` の前に呼べる） |
| `/ppm-consult` | 「今どれをやるべきか」の相談。TODO の一覧・WillDo・期限・空き時間から1〜3件と開始文を返す（読み取り専用） |
| `/ppm-business` | 業務プロジェクトごとに、下の案件の表と短い要約を `business_status.md` に書く（Registry の業務プロジェクトの表が要る。表と置き場があれば `/ppm-close` の最後にも動く） |
| `/ppm-portfolio` | 仕事の全体像の新しい版を下書きに作る（`.ai-plc/config.yaml` の `portfolio.dir` を書いたときだけ） |
| `/ppm-apply` | 採用した下書きと決めごとだけを `portfolio.dir` の正本に入れる |
| `/ppm` | 日次の入口（任意）。依頼の目的から日次の入口・他の PPM スキル・Stage のどれを使うかを1つ選び、既存の案件の再開も判定する |
| `/ppm-plan` | 日次（任意）。翌日の WillDo を First Task → 差し込み → 繰り越し → TODO から → Daily Task の順で組み、空き時間と件数の上限に収めて案を見せ、OK の後に保存（溢れた分は翌日の日記へ） |
| `/ppm-status` | 日次（任意）。進行中の案件を TODO の一覧から、今日やることをその日の WillDo から読み、短く見せる（読み取り専用） |
| `/ppm-todo` | 日次（任意）。Layer と TODO の一覧の差分と待ちの行の見直しを提案し、承認した行だけ一覧に書く（WillDo には足さない） |
| `/ppm-capture` | 日次（任意）。差し込みの「やること」を、今日の日記（緊急）・期日の日の日記・TODO の一覧・いつかやるへ振り分けて記録（迷ったら明日）。会議の文字起こしは、合う案件を当てて `Documents/meetings` へ。`inbox` で Google Drive に届いた会議も取り込める（設定したときだけ） |
| `/ppm-update` | 日次（任意）。終わった仕事に合わせて WillDo の行を `- [x]` にし、載っていない仕事は振り返りの「DONE（WillDo外）」に書く（行は足さない） |
| `/ppm-close` | 日次（任意）。終業。実行率を数え、振り返りを下書きし、未完了の行を振り分けて OK の後に書き、翌日の WillDo を組む（`/ppm-plan`） |
| `/ppm-inflight` | 日次（任意）。Layer の intent から進行中の候補を集め、TODO の一覧との差分を示す（読み取り専用。反映は `/ppm-todo`） |
| `/plc-jev-monitor` | Jev 判定の回収と記録（Jev 実験版パッケージ `--with-jev` に入っている。無ければ使わない） |
| `/plc-consult` | アイデア相談（判定と次のコマンドだけ返す・読み取り専用） |
| `/plc-backfill` | スキルを通さずに済ませた作業の事後記録（承認後に backlog へ ad-hoc で追加し Phase 5.5〜7 を通す） |
| `/plc-db-sync` | ローカル DB ⇔ Notion DB の同期（旧 `ai-plc-db-sync`） |
| `/plc-brief` | PJ の目的・できたこと・使い方を成果物と根拠から平易に説明（読み取り専用。頼めば図解つきの HTML 1ファイルにする） |
| `/plc-next` | 欠けた Next Action の選択肢・おすすめ・開始文を補う（読み取り専用） |
| `/plc-decision` | 承認・選択の質問1件を背景・変更範囲・推奨根拠つきで解説（読み取り専用・承認は代行しない） |
| `/plc-lifecycle` | Project の中止（cancelled）と再計画後の再開（RUL_plc_system §21） |
| `/plc-auto` | 対象 Layer の自動完走の開始・状態確認・停止（RUL_plc_session §10） |
| `/plc-model-routing` | タスクに合う担当モデルと Advisor 相談の選択（明示依頼か `model_routing` 指定時） |
| `/plc-addon-op` | 持ち込みのアドオンが宣言した操作を呼ぶ入口（操作の一覧・1つの操作の実行・操作ごとのコマンドの作成・相談の例文からの呼び出し。持ち込みのアドオンのある Layer だけ） |
| `/plc-arena-idea` | 案を評価なしで8〜10個並べ、直感で選ぶ（企画・提案・名前など、案の選択で成果が変わる仕事で、頼まれたときだけ） |
| `/plc-arena-inception` | 分解の前に、進め方の違う分解と今の手順どおりの分解を並べ、選んだ表を `/02-inception` に渡す（企画・提案など、進め方で成果が変わる仕事で、頼まれたときだけ） |
| `/plc-reflect` | 会話を振り返り、使ったスキル・ルールの修正案を出して、選んだものだけを直す（頼まれたときだけ） |
| `/plc-meeting` | 設定した手元のフォルダ（議事録・文字起こし）から、案件に関連する会議を `Documents/meetings` に取り込む（既定は一覧だけ） |
| `/plc-local` | タスクを手元の LLM に渡して進めさせ、結果を戻す（LocalLLM 限定の案件は進捗だけを受け取る。任意） |
| `/plc-flow` | 決まった手順を YAML のフローに書き、名前で呼んで順番どおりに実行・再開する（`tools/plc-flow` がある環境だけ） |
| `/codex-troubleshoot` | Codex の作業スレッドの不調（ブラウザやツールが使えない・エラーで続けられない）の切り分けと引継ぎ |
| `/oss-leak-check` | 公開リポジトリに鍵・個人情報・固有名が残っていないかの点検 |

## 正本

公開版の正本は本リポジトリの `core/`（rules・skills）。Notion版の規定と同一内容を保つよう同期している。
CC/Cursor/Codex向けの配置は installer（`install.sh`）が行う。

<!-- AIPM-OPT-IN:BEGIN -->

## AIPM方式の明示選択

本人が対象Layerで明示選択した AIPM 方式（同梱の PM アドオン。目録 references/addon-catalog.yaml の aipm。新しい Layer は intent の addons に同梱の1件で書く。旧い Layer の work_style: aipm も同じに読む）は、既存modeと独立した方式。[共通Skill](../aipm-guided/SKILL.md)に従って箱（新しい箱は Layer の直下の `Sheets/`、それより前の形は `Documents/aipm_project/`）の中に標準Projectと指定形式文書を順に作る。方式（目録の work_method）は必須で、本人が選ばない・答えが無いときは Collection が既定の AIPM ライトモード（aipm-light。WBS と TODO のシートだけ）を記録する。通常Stageから条件付きで参照するためCodex adapterや広域設定を変更しない。コースは質問ベース1ペルソナのInit/Discovery01〜04。

<!-- AIPM-OPT-IN:END -->
