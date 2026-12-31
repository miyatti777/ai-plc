# 進み具合の画面（BacklogLive）を開く

> 🏷️ **Type:** reference / **Context:** Stage の実行中に、対象 Layer の進み具合をブラウザに出しておく任意の手順。01-collection〜04-operation の「ライブ表示」の1段落と、Codex の `codex-runtime.md` から参照する

BacklogLive は、`backlog.yaml` からタスクの流れと今の位置を図にする閲覧専用の画面です。v2.10.0 からインストーラーが入れます（`--without-apps` を付けた環境には無い）。画面の見方は `tools/BacklogLive/README.md` にあります。人への質問・承認・書き込みは伴いません。

## 開く条件

- リポジトリのルートに `tools/BacklogLive/server.py` があるときだけ行う。無ければ何もせず、何も言わない
- 本人が「開かないで」「ビューアは不要」と言った会話では行わない（画面の共有中など）
- サブエージェント・独立レビュアー・定期実行では行わない。開くのは、本人と話している会話だけ
- 対象 Layer の scope_id が決まった時点で、会話ごとに1回だけ開く（01 は intent.yaml を作った後、02〜04 は intent.yaml を読んだ時点）。同じ会話で対象の Layer が変わったら、URL を移す
- 自動完走中（RUL_plc_session §10）も同じ。手元だけの閲覧なので、保留や自動承認ログの対象にしない

**見える範囲:** 名前・Goal・タスクがそのまま表示され、「Layer を選ぶ」の一覧にはほかの Layer の名前も出る。伏せ字の表示は無い。

## 開き方

URL は `http://localhost:8770/?layer=<scope_id>`。

1. **動いているかを確かめる:** `curl -s --max-time 2 http://127.0.0.1:8770/api/layers`。JSON が返り、`available` が `true` で、`root` がこのリポジトリのルートの絶対パス（リンクを解いたもの。`pwd -P`）と同じなら使える（`root` が違う・無いときは、別のプロジェクトか前の版のサーバなので開かない。`false` は1つの Layer に固定して起動したもの。`?layer=` は効かない）
2. **応答が無ければ起動する:**
   - Claude Code デスクトップで `.claude/launch.json` に `backlog-live` があれば、そのプレビューで起動する。無ければ下と同じ
   - それ以外は、`python3 tools/BacklogLive/server.py --no-browser` をバックグラウンドで起動し、数秒後に 1 をもう一度行う
3. **URL を開く:** 実行環境にブラウザを開く道具があれば、上の URL を開く（この会話で開いたタブがあれば、そのタブを移す）。無ければ、URL を応答に1行添える

## 開けないとき

8770 が別の用途で使われている・固定で起動している・起動できないときは、何もせずに Stage の工程を続ける（止めない）。やり直しや原因の調査はしない。本人が画面のことを聞いたら、理由を伝える。

## しないこと

- 表示のために、backlog・intent・Registry・launch.json を書き換えない
- 別のポートで2つ目のサーバを立てない
- 動いているサーバを止めない（本人に頼まれたときを除く）
