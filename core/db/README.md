# AI-PLC ローカルDB（Project Registry / Tasks）

AI-PLC は、プロジェクト横断の台帳とタスクをローカル SQLite（`ai_plc.db`）で管理します。
インストール時に空のDBが作られます（個人データは含まれません）。

## 何に使うか

- **Project Registry（`projects` テーブル）** — Collection の Phase 3.5 で各プロジェクトを登録し、横断で状況を見る台帳
- **Tasks（`tasks` テーブル）** — **凍結して使わない**（v1.12.0〜）。タスクの正は各 Layer の `backlog.yaml` で、External Sync の既定は `projects` テーブル（RUL_plc_system §9）。新しく作った DB は最初から凍結され（`_metadata` の `task_sync_frozen`）、凍結中は `plc_query.py add-task` が書き込まずに `[SKIP]` を出し、`plc_query.py tasks` / `dashboard` は backlog.yaml を見る

> 核の4ステージループ（Collection→Operation）は DB が無くても動きます。DBは「横断管理」の追加レイヤーです。

## このフォルダの道具

| ファイル | 役割 |
| --- | --- |
| `init_db.py` | DB を作る・スキーマを保証する（下の「セットアップ」） |
| `plc_query.py` | 一覧・照会・`add-project` などの日常の操作 |
| `sync.py` | Notion との同期と、Identity v2.0 への移行（任意） |
| `aiplc_paths.py` | DB の場所を決める共通の関数（下の「DB の場所」）。`python3 .claude/db/aiplc_paths.py` で、決まった場所と理由を表示する |
| `project_lifecycle.py` | Project の中止（`cancelled`）と再開。`plc-lifecycle` スキルから使う |
| `plc_explain.py` | 案件ごとの説明の詳しさ（`intent.explanation.level`）の表示と保存 |
| `business_registry.py` | 業務Project の表（Program・業務Project・所属・AI-PLC 案件とのつながり）を作り、行を足し、改名・移動・付け替え・終了をする。案件を作るときの所属の候補と反映も出す（下の「Program・業務プロジェクトの表」）。AIPM の箱の保存先を決めるのに使う。前提は Identity v2.0（下の「Identity v2.0 への移行」） |
| `quick_items.py`・`scope_ids.py` | Layer を作らない軽い頼みごと（quick）の記録と一覧・番号。`plc_query.py quick` から使う。既定では切ってある（[README_quick.md](README_quick.md)） |
| `quick_catch.py` | 終わった頼みごとを quick へ1回で残す。Claude Code の Stop hook からも呼べる（設定は自分で足す。[README_quick.md](README_quick.md)） |
| `shared_stock.py` | 共有 Stock の書き込みの手順（試験用の一時の置き場と、発行ファイルで1組に絞った本番の置き場）。業務Project の表は読むだけで書かない |

## セットアップ

インストーラが自動で実行します。手動なら:

```bash
python3 .claude/db/init_db.py --allow-production            # 空DBを作成（新しく作るときだけタスク同期を凍結）
python3 .claude/db/init_db.py --allow-production --reset    # 作り直す
python3 .claude/db/init_db.py --db /tmp/try.db               # 別の DB で試す
```

- 既定の DB（下の「DB の場所」で決まる本番の DB）への書き込みは、まだ無いときも含めて `--allow-production` が無いと、DB を開く前に終了コード 3（`INIT_DB_PRODUCTION_WRITE_FORBIDDEN`）で止まります。`--db PATH` で別の DB を指したときは要りません
- 既存の DB に `init_db.py` を流しても、スキーマを保証するだけで凍結の印は足しません
- 業務Project の表（`business_projects`・`business_project_links`）がある DB には、`init_db.py` は何も書かず、`--reset` も含めて終了コード 3（`INIT_DB_BUSINESS_TABLES_PRESENT`）で止まります（業務Project の関係を消さないため）

## DB の場所

`plc_query.py`・`sync.py`・`init_db.py`・`business_registry.py`・Registry ビューア・`ppm-collection` は、`aiplc_paths.py` で同じ DB を選びます。上から順に、最初に当たったものを使います。

1. 環境変数 `AIPLC_DB`（試験・一時の DB 用。`init_db.py` の既定の対象と本番の守りの基準には使わない。`init_db.py` で別の DB を作るときは `--db PATH`）
2. `.ai-plc/config.yaml` の `id_allocation.db_path`（相対パスは作業ツリーから）
3. `id_allocation.mode` が `local-db` か `git-ref` のとき: git の共通ディレクトリから求めた本体の作業ツリーの `.claude/db/ai_plc.db`（あるとき）
4. どれも無いとき（既定）: スクリプトの隣の `ai_plc.db`（Claude Code は `.claude/db/ai_plc.db`、Cursor は `.cursor/db/ai_plc.db`）

設定も環境変数も無ければ、今までどおり隣の `ai_plc.db` を使います。`aiplc_paths.py` が無い単体のコピーでも隣の DB を使います。

書き込むコマンドは、決まった DB が git の worktree の中の写しなら `DB_NOT_MAIN`（終了コード 3）で止まり、何も書きません（`AIPLC_DB` で同じパスを明示したときは通します）。読むだけのコマンドは警告を出して続けます。`plc_query.py sql` は、`SELECT`・`WITH`・`EXPLAIN` で始まる文を読むだけの接続で実行し、書き込みを含んでいれば書き込みとして扱い直します。

## 使い方

```bash
python3 .claude/db/plc_query.py projects        # プロジェクト一覧
python3 .claude/db/plc_query.py tasks           # タスク一覧（凍結中は backlog.yaml を表示）
python3 .claude/db/plc_query.py tasks L-1234    # 特定Scopeのタスク
python3 .claude/db/plc_query.py dashboard       # ダッシュボード
python3 .claude/db/plc_query.py sql "SELECT ..."  # 任意SQL
python3 .claude/db/plc_query.py add-project L-1234 "名前" "Goal"   # プロジェクトを登録
python3 .claude/db/plc_query.py classification [L-1234]   # 分類の一覧（読むだけ）
python3 .claude/db/plc_query.py quick help      # 軽い頼みごとの記録（既定では切ってある。README_quick.md）
```

Project の中止（`cancelled`）への出入りは `project_lifecycle.py`（`plc-lifecycle` スキル）だけで行います。`plc_query.py sql` で `cancelled` に変える・戻す文は、終了コード 3（`PROJECT_LIFECYCLE_COMMAND_REQUIRED`）で取り消されます。

## Program・業務プロジェクトの表（任意）

案件（Layer）を、業務プロジェクトと、その上の Program の下に束ねる表です。使わなければ何も変わりません。表の列は版を上げても変わっていないので、前の版で作った表をそのまま使えます。前提は Identity v2.0 です（下の「Identity v2.0 への移行」）。

書き込むコマンドは、`--yes` を付けなければ予定を出すだけです。

```bash
B=.claude/db/business_registry.py
python3 $B init --yes
python3 $B add-program Sample --yes                      # 私生活の分は --private
python3 $B add-business Sample "見本の業務" --purpose "目的を1行で" --yes
python3 $B list
```

**案件の所属を選ぶ。** `/01-collection` が候補を出し、選んだものを intent.yaml の `membership` に書きます。Registry には、確認の後にまとめて入れます。

```bash
python3 $B suggest --layer <Layer>                       # 候補（読むだけ）
python3 $B choose --layer <Layer> --business <業務プロジェクト> --yes   # intent.yaml に書く
python3 $B reflect                                       # 未反映の一覧と番号
python3 $B reflect --expect <番号> --yes                  # まとめて反映。1件でも合わなければ全部書かない
```

`reflect` が扱うのは仕事の案件の分だけです。私生活の案件の分は、`--private` を付けて別に反映します（名前が1つの一覧に混ざらないようにするため）。`--layer` で案件を指したときは、その案件だけを反映します（`--private` は要りません）。

選ばずに直接つなぐ `link <scope_id> <業務プロジェクト> --yes` も今までどおり使えます。

**作った後に整理する。**

| コマンド | 変わるもの | 止まるとき |
| --- | --- | --- |
| `rename-program <Program> <新しい名前>` | 表示名だけ（フォルダ名は変わらない） | 同じ名前の Program がある |
| `rename-business <業務プロジェクト> <新しい名前>` | 名前と、次からの保存先 | 同じ Program に、同じフォルダになる名前がある |
| `move-business <業務プロジェクト> <Program>` | 属する Program と、次からの保存先 | 仕事と私生活をまたぐ／終わっていない案件に、元の Program で作った AIPM の箱がある |
| `relink <scope_id> <業務プロジェクト>` | 案件の主なつながり | 上と同じ／主なつながりがまだ無い（`link` を使う） |
| `retire-business <業務プロジェクト>` | 終了にする | 終わっていない案件が残っている（一覧と、移すコマンドが出る）／その業務プロジェクトを選んでいるかもしれない intent.yaml が読めない |
| `retire-program <Program>` | 終了にする | 有効な業務プロジェクトか、終わっていない案件が残っている |

- 保存済みのファイルは動かしません。前の場所・残っている数・移し方を表示します
- `move-business` と `relink` は、案件の intent.yaml に書いてある `membership` も同じ内容にそろえます。intent.yaml が見つからない・安全に書き換えられないときは、`[NOTICE]` で直し方を出します。途中で失敗したら、DB も intent.yaml も元に戻します
- 主な所属を替えるときは `relink` を使ってください。`unlink` してから `link` すると、intent.yaml はそろいません（同じ業務プロジェクトへ `relink` すればそろいます）
- `Flow/` と `.ai-plc/projects/` の案件を探します。Layer の中の `Documents/`・`Context/` などにある intent.yaml は、写しとみなして読みません
- Registry と案件のファイルが別の場所にあるとき（git の worktree から実行したときなど）は `ROOT_NEEDED` で止まります。`python3 $B --root <リポジトリ> <コマンド>` で、そろえる側を指定します
- 終了を戻すコマンドはありません。終わった案件のつながりは記録として残ります。終了した Program のキー（フォルダ名）は、新しい Program には使えません
- 共有 Stock（`shared_stock.py`）に結び付けた Program・業務プロジェクトは、改名・移動・終了ができません
- intent.yaml を読むコマンドには PyYAML が要ります

## タスク同期の凍結（`tasks-sync`）

```bash
python3 .claude/db/sync.py tasks-sync --status                                   # 凍結しているか
python3 .claude/db/sync.py tasks-sync --freeze --approved-by <名前> [--reason "<理由>"]   # 凍結する
python3 .claude/db/sync.py tasks-sync --unfreeze --approved-by <名前>             # 戻す
```

- v1.11.0 以前から使っている DB は、installer が書き換えないので凍結されていません。更新の後に `--freeze` を1回実行してください
- 凍結しても tasks テーブルの行は消えません（古い写しとして残るだけ）。凍結中、`sync.py` の pull / push / sync / status は Projects だけを扱い、Notion の Tasks DB には問い合わせません（`AI_PLC_TASKS_DB_ID` も不要）
- Notion の設定が無くても `tasks-sync` は使えます
- 凍結の印が壊れていると、`tasks-sync --status` は `MALFORMED` と出して終了コード 3、`sync.py` の pull / push / sync / status も止まります（`plc_query.py` は凍結として扱い、警告を1行出します）。`tasks-sync --unfreeze --approved-by <名前>` で壊れた印を履歴（`task_sync_unfrozen:<日時>`）に退避して消し、必要なら `--freeze` し直します
- 凍結中の `plc_query.py tasks` は、プロジェクトのルートから intent.yaml を探して backlog.yaml を読みます。隠しフォルダ・`node_modules`・`Documents` などは見ず、シンボリックリンクはたどりません。同じ scope_id の Layer が複数あるときは最初に見つかった1つだけを表示します

## Notion 同期（任意・上級）

`sync.py` で、この SQLite を自分の Notion DB と双方向同期できます。使う場合のみ、環境変数で対象を指定:

```bash
export NOTION_API_TOKEN=<あなたのNotionトークン>
export AI_PLC_PROJECTS_DB_ID=<あなたの Projects DB のID>
export AI_PLC_TASKS_DB_ID=<あなたの Tasks DB のID>   # タスク同期を凍結していれば不要

python3 .claude/db/sync.py preflight    # Notion の DB の列と、保存済みのページのつながりを読むだけで確かめる
python3 .claude/db/sync.py status       # 差分プレビュー
python3 .claude/db/sync.py sync         # 双方向同期
```

使わない場合はローカルDBだけで完結します。コマンドの一覧は `sync.py` の冒頭の Usage にあります。

### Notion の DB に要る列

`sync.py preflight` は、Notion の DB に次の列が**この名前と型で全部**あるかを調べ、足りない・型が違う列があれば `SCHEMA_MISMATCH` で止まります（終了コード 3）。古い版から使っている Notion の DB には、Identity の列（Sync UID など）を Notion の画面で足してください。タスク同期を凍結しているときは Tasks DB を調べません。

| Projects DB の列 | 型 | Tasks DB の列 | 型 |
| --- | --- | --- | --- |
| PJ名 | title | タスク名 | title |
| Goal | rich_text | Task ID | rich_text |
| Scope ID | rich_text | Scope ID | rich_text |
| Owner | people | ステータス | status |
| ステータス | status | タイプ | select |
| モード | select | 優先度 | select |
| 深度 | select | 見積(日) | number |
| システム | select | 成果物 | url |
| 親Scope | rich_text | 完了日 | date |
| トップページ | url | Project Sync UID | rich_text |
| 開始日 | date | Workspace ID | rich_text |
| 期限 | date | Project Ownership Epoch | number |
| Sync UID | rich_text | Identity Version | number |
| Workspace ID | rich_text | | |
| Ownership Epoch | number | | |
| Identity Version | number | | |

### Identity v2.0 への移行（`adopt-existing`）

Identity v2.0 は、各 Project に変わらない ID（`sync_uid`）と、その DB の持ち主を表す `workspace_id` を付ける形です。業務Project の表（`business_registry.py`）はこの形を前提にします。まだ移していない DB（今までの `init_db.py` で作った DB を含む）は、次の手順で移します。Notion を使っていなくても移せます（この手順は Notion に書き込みません）。

> この移行は合成の DB を使った試験で確かめたもので、実際の Notion のワークスペースでの確認はしていません。始める前に `ai_plc.db` の写しを取ってください。

1. Notion と同期している人は、上の列を足してから `python3 .claude/db/sync.py preflight` が `PASS` になることを確かめます
2. 親の Project が無いタスクの行（孤児）を一覧します。この行ごとに扱いを決める必要があります

   ```bash
   python3 .claude/db/plc_query.py sql "SELECT t.scope_id || '/' || t.task_id AS routing_key FROM tasks t LEFT JOIN projects p ON p.scope_id = t.scope_id WHERE p.id IS NULL"
   ```

3. 決めたことを JSON ファイル（`--decisions`）に書きます。孤児が無ければ次の最小の形です

   ```json
   {"adopt_decisions_version": 1, "decisions": []}
   ```

   孤児があるときは、その全部（`routing_key` は 2 の出力の `<scope_id>/<task_id>`）を1件ずつ書きます。足りない・余分・重複があると止まります（`ADOPT_ADJUDICATION_INCOMPLETE`・`ADOPT_DECISION_NOT_ORPHAN`・`ADOPT_DUPLICATE_DECISION`）。同じ Scope の孤児には同じ扱いを書きます（`ADOPT_DECISION_CONFLICT`）。
   - 移さない（`legacy_excluded`）: キーはこの3つだけ。`evidence_digest` は `sha256:` と16進64桁の形かだけを確かめます

     ```json
     {"routing_key": "L-9001/T001", "decision": "legacy_excluded", "evidence_digest": "sha256:<16進64桁>"}
     ```

   - 親の Project を新しく作って移す（`fixed_mapping`）: キーはこの6つだけ。`intent_path` はその Scope の intent.yaml（相対パスは decisions のファイルのあるフォルダから）で、最上位の `scope_id` が孤児の Scope と同じでなければなりません。`evidence_digest` はそのファイルの中身の sha256（`sha256:<16進64桁>`。macOS なら `shasum -a 256 <ファイル>`）、`project_status` は `planned`・`active`・`completed`・`paused` のどれか

     ```json
     {"routing_key": "L-9001/T001", "decision": "fixed_mapping", "evidence_digest": "sha256:<intent.yaml の sha256>",
      "intent_path": "path/to/intent.yaml", "project_name": "<名前>", "project_status": "active"}
     ```

   ファイルの形が違うと `ADOPT_DECISIONS_INVALID`（最上位のキーは `adopt_decisions_version` と `decisions` の2つだけ）、1件の形が違うと `ADOPT_DECISION_INVALID` で止まります（どちらも終了コード 2）。
4. 計画を作ります（DB は書き換えません）。`--writer-id` はこの DB に書く人・端末の名前で、英数字で始まり、英数字と `.`・`_`・`-` だけの64文字以内（例 `writer-main`）

   ```bash
   python3 .claude/db/sync.py adopt-existing --dry-run --decisions decisions.json --writer-id writer-main --plan-out adopt-plan.json
   ```

   出力の `plan_id`（`sha256:` で始まる値）を控えます。同じ `--plan-out` で dry-run をやり直すと、作り直さずに同じ計画を確かめ直します。
5. 計画を実行し、結果を確かめます

   ```bash
   python3 .claude/db/sync.py adopt-existing --plan adopt-plan.json --plan-id <plan_id>
   python3 .claude/db/sync.py adopt-existing --status --plan adopt-plan.json   # state が verified なら完了
   ```

   スクリプトの隣（`.claude/db/`）に `workspace_identity.json` が作られます。途中で止まったときは、同じコマンドで続きから実行します。
6. Notion のページとつながっている行があるときは、Notion のページに Identity の列の値を書き込みます

   ```bash
   python3 .claude/db/sync.py backfill-remote-identity --dry-run --plan-out backfill-plan.json
   python3 .claude/db/sync.py backfill-remote-identity --plan backfill-plan.json --plan-id <plan_id>
   python3 .claude/db/sync.py backfill-remote-identity --status --plan backfill-plan.json
   ```

## スキーマ

- `projects`: scope_id / name / goal / owner / status（planned・active・completed・paused・cancelled。`cancelled` は Goal 未達のまま意図して中止した Project） / mode / depth / system / parent_scope / deadline …。Identity v2.0 の後は workspace_id・sync_uid・ownership_epoch・identity_version も
- `tasks`: task_id / scope_id / name / status / type / priority / estimate_days / output_url / completed_at …。新しく作った DB の status は Notion と同じ日本語（未着手・進行中・完了）。v1.14.0 までの公開版で作った DB の英語の status も `plc_query.py` はそのまま数えます
- `project_classification`・`task_execution`: 分類の写し（正本は各 Layer の intent.yaml の `classification` と backlog.yaml の `executed_by`）。`executor`・`executed_by` は claude-code・codex・cursor・local-llm（手元で動かす LLM）。`content_handling` は `local-only`（中身は手元の LLM 限定。クラウドの AI に見せない）か空（指定なし）。**見分けるための印で、これだけでは読み取りを防げない**。`plc_query.py classification` で見て、Registry ビューアの `classify.py` で書く。v2.8.0 までに作った DB は `classify.py migrate --yes` で新しい形に作り直す（行は残る。先に控えを取る）
- `quick_items`: quick の一覧。`quick init --yes` を実行したときだけ作る。Notion には同期しない
- `_metadata`: schema_version・タスク同期の凍結の印（`task_sync_frozen`）など
