# experimental/x-ingest — XIngest（X の投稿の取得結果を手元に積む・アルファ版 0.1.0-alpha）

X API v2 で取得した、1つのアカウントの投稿の一覧（JSON）を、手元のフォルダに1行1件で積むスクリプトです。同じ投稿を何度取り込んでも重複せず、いいねなどの数だけが新しくなります。

> ⚠️ **アルファ版です。** ファイルの形・引数は予告なく変わります。

- **X には接続しません。取得の機能は入っていません。** 取得は、利用者が自分の X API の認証で行い、保存した JSON をこの道具に渡します。鍵やトークンは受け取らず、読みもしません
- **AI-PLC のインストーラーで入ります（v2.10.0〜）。** `install.sh` が `tools/XIngest` に置きます（`--without-apps` を付けたときは入りません）。置くだけで、起動・設定の変更・通信は始まりません
- 必要なもの: Python 3.9 以上（標準ライブラリだけ）。`apply_inbox.py` は macOS・Linux で動きます（ファイルのロックに `fcntl` を使うため）

## 入れ方・外し方

AI-PLC のリポジトリを checkout した場所で、いつもどおり実行します。更新も同じです。

```bash
./install.sh --target <プロジェクト> cc   # Cursor なら cursor、Codex なら codex
```

外すときは、本体ごとなら `uninstall.sh`、アプリだけなら `./install.sh --target <プロジェクト> <入れたときの環境> --without-apps` です（8つともまとめて外れます。自分で足したファイルは残ります）。取り込んだデータは、引数で渡した保存先に残ります。

## 渡す JSON の形

X API v2 の「ユーザーの投稿の一覧」（`GET /2/users/:id/tweets`）の応答を、ページごとに並べた JSON 配列です（1ページだけなら応答そのままでも `ingest.py` は読めます）。

| 場所 | 使い道 |
| --- | --- |
| `data[]` の `id`・`text`・`created_at` | 必須。`created_at` が無いと、月を決められないので何も書かずに止まります |
| `data[]` の `author_id`・`public_metrics`・`referenced_tweets`・`note_tweet` | 著者・いいねなどの数・リポスト／引用／返信の区別・長文の全文 |
| `includes.tweets`・`includes.users` | リポスト・引用の元の投稿と、その著者 |

取得するときに、`tweet.fields` に `created_at,author_id,public_metrics,referenced_tweets,note_tweet`、`expansions` に `author_id,referenced_tweets.id,referenced_tweets.id.author_id` を指定すると、上の欄がそろいます。指定のしかた・料金・回数の上限は X の公式の文書で確かめてください。

## 使い方1: ファイルを直接取り込む（ingest.py）

```bash
python3 tools/XIngest/ingest.py \
  --input <取得した JSON> \
  --out <保存先フォルダ> \
  --fetched-at 2026-01-20T21:30:00Z \
  --report <実行結果.json>
```

- 保存先に既定値はありません。毎回 `--out` で渡します
- `--input` は複数指定できます。同じ投稿が複数の入力にあれば、後に渡した入力の内容を採ります
- `--fetched-at` を省くと `fetched_at` は null になります（推測で埋めないため）
- `--legacy <一覧.json>` を付けると、別の形で持っている投稿の一覧（`id` か `id_str` を持つ JSON 配列）と ID を突き合わせて、重なる件数を結果に出します。そのファイルは変えません
- `--no-state` を付けると `state.json` に触れません。結果の `newest_id_candidate` を見て、呼び出す側が進めるときに使います
- 終了コード: 0＝成功、1＝失敗（`newest_id` は進めません。理由は出力と `state.json` の `last_error` に残します。`state.json` 自体が壊れているときは上書きしません）、2＝引数の誤り

### 保存先にできるもの

| ファイル | 中身 |
| --- | --- |
| `posts_YYYY-MM.jsonl` | 1行1件。月は `created_at` を UTC に直した月。post_id の昇順 |
| `state.json` | `newest_id`（取り込んだ最大の ID。次に取得するときの `since_id` に使えます）・`last_run_at`・`last_error` |

1行の欄: `post_id`／`kind`（original・reply・quote・retweet）／`created_at`／`fetched_at`／`text`／`url`／`source_post_id`／`source_author`／`source_text`／`in_reply_to_id`／`metrics`。

- **kind:** リポストなら retweet、引用なら quote（返信も兼ねる引用は quote にして `in_reply_to_id` も残す）、返信だけなら reply、それ以外は original です
- **text:** 長文は `note_tweet` の全文を採ります。リポストの本文は「RT @…」の省略形なので null にし、元の投稿を `source_text` に入れます
- **重複:** 同じ post_id が既にあれば `metrics` だけを上書きし、ほかの欄は変えません
- **書き込み:** 月のファイルごとに、一時ファイルへ書いてから置き換えます。複数の月にまたがる回の途中で失敗すると一部の月だけ新しくなりますが、同じ入力で実行し直すとそろいます
- **順番:** metrics は最後に取り込んだ入力の値になります。取得した順に取り込んでください

## 使い方2: 受け口のフォルダから検証つきで取り込む（apply_inbox.py）

取得を定期的に行う場合に使います。取得する側が受け口に置いた結果を、検証してから取り込みます。

```bash
python3 tools/XIngest/apply_inbox.py \
  --inbox <受け口フォルダ> \
  --stock <保存先フォルダ> \
  --user-id <対象のアカウントの数字の ID> \
  --classify-cmd "<分類コマンド>"
```

`--inbox`・`--stock`・`--user-id` に既定値はありません。受け口の下に `pending/`・`applied/`・`failed/` を作ります。

### 受け口に置く3つのファイル

`pending/` に、1回分として次の3つを置きます。`<取得日時>` は UTC の `YYYY-MM-DDTHHMMSSZ` です。

| ファイル | 中身 |
| --- | --- |
| `<取得日時>.json` | 上の「渡す JSON の形」のページ配列（1ページでも配列にします） |
| `<取得日時>.manifest.json` | 下の例の形 |
| `<取得日時>.run.json` | 取得の実行ログ。JSON なら中身は自由です（検証では有無だけを見ます） |

```json
{
  "schema": "aiplc.x_inbox.v1",
  "fetched_at": "2026-01-20T21:30:00Z",
  "user_id": "1001",
  "posts": 12,
  "truncated": false,
  "raw_file": "2026-01-20T213000Z.json",
  "raw_sha256": "<生データの sha256>",
  "run_file": "2026-01-20T213000Z.run.json"
}
```

`posts` は全ページの `data[]` の件数、`truncated` は回数などの上限で途中で打ち切ったかどうかです。ほかの欄を足してもかまいません。

### 1回分の処理

取得日時の古い順に、1回分ずつ進めます。

1. **検証。** 次のどれかに当たれば取り込まず、ファイルを `failed/` に移して `<取得日時>.result.json` に理由を書きます: ファイルや manifest の欄が足りない／`fetched_at`・`user_id`・件数・sha256 が合わない／JSON として読めない／`data[]` に対象のアカウント以外の投稿がある／`truncated: true`／シンボリックリンク／保存先の `raw/` に同名で中身の違うファイルがある／取り込み済みの最新の回より古い
2. **重複の確認。** 同じ中身の回を取り込み済みなら、取り込まずに `applied/duplicates/` へ移します
3. **取り込み。** `ingest.py` で取り込み、生データを保存先の `raw/YYYY-MM/` に置きます
4. **分類。** `--classify-cmd` のコマンドを実行します。終了コード 0 で成功です。環境変数 `X_INBOX_STEM`・`X_INBOX_RAW`・`X_INBOX_MANIFEST`・`X_INGEST_REPORT`・`X_STOCK_DIR` を渡します。同じ回でもう一度呼ばれることがあるので、何度呼ばれても同じ結果になるように作ってください
5. **終わり。** 保存先の `raw/applied.jsonl` に1行足し、ファイルを `applied/` へ移して、`state.json` の `newest_id` を進めます。途中で止まっても、次の実行で二重に取り込みません

- 分類をしないときは `--classify-cmd true` を渡します（何もせずに成功するコマンド）。省くと 3 までで止まり、ファイルは `pending/` に残ります（`pending_classification`）
- `failed/` にファイルが1つでもあると、後の回も処理せずに止まります（`blocked_by_failed`）
- 同時に2つは動きません（一時フォルダのロックファイルで止めます）。ロックファイルの場所にリンクやほかの人のファイルがあれば、開かずに失敗で終わります
- 終了コード: 0＝すべて済んだ（重複・空を含む）、1＝失敗・`failed/` の残り・実行中、2＝`pending_classification` か引数の誤り

### failed の再処理

1. `failed/<取得日時>.result.json` の `reason` を読んで、原因を直します。生データを直したら manifest の `raw_sha256` と `posts` も合わせます
2. `python3 tools/XIngest/apply_inbox.py --inbox <受け口フォルダ> --requeue <取得日時>` で `pending/` に戻します
3. もう一度取り込みます

打ち切った回（`truncated`）は、抜けた分を取り直してから `--requeue <取得日時> --accept-truncated --note "<理由>"` で戻します。取り込み済みの最新より古い回を承知で取り込むときは `--accept-out-of-order` です。

## データの扱い

- この道具が作るファイル（保存先の `posts_*.jsonl`・`state.json`・`raw/`、受け口の `result.json`、新しく作る `--report`）は、本人だけが読める 0600 にします。フォルダと、受け口に置いた元のファイルの権限は変えません
- 保存先には、投稿の本文と、リポスト・引用の元になった**ほかの人の投稿の本文とアカウント名**も入ります。公開のリポジトリに commit しないでください。プロジェクトを git で管理しているなら、保存先と受け口を `.gitignore` に足します
- 取得した投稿の保存・再配布・削除への対応は、X の開発者向けの規約に従ってください。この道具は、X で消された投稿を手元から消す処理を持ちません

## テスト

```bash
python3 -m unittest discover -s experimental/x-ingest/tests   # AI-PLC のリポジトリで
```

架空の投稿を一時フォルダに作って検証します。ネットワークには接続しません。
