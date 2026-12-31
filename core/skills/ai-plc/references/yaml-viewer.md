# 箱の一覧の画面（YamlViewer）を開く

> 🏷️ **Type:** reference / **Context:** AIPM の箱（WBS・ToDo などのシート）を作った後に、その中身をブラウザで読めるように出しておく任意の手順。01-collection の Phase 7.5「YamlViewer（任意）」と、Codex の `codex-runtime.md` から参照する

YamlViewer は、箱の一覧と Layer の intent・context・backlog を表で読む閲覧専用の画面です。v2.10.0 からインストーラーが入れます（`--without-apps` を付けた環境には無い）。画面の見方は `tools/YamlViewer/README.md` にあります。進み具合の図は [BacklogLive](live-viewer.md) で、別の画面です。

## 開く条件

- リポジトリのルートに `tools/YamlViewer/server.py` があり、`tools/YamlViewer/VERSION` が 0.2.0-alpha 以降のときだけ行う。無ければ何もせず、何も言わない
- 箱の初期化が済み、箱（`Sheets/`。古い形は `Documents/aipm_project/registers/`）がある直後に、会話ごとに1回だけ開く。初期化が失敗・保留のときは開かない
- 本人が「開かないで」と言った会話（BacklogLive について言ったときも同じ）、サブエージェント・独立レビュアー・定期実行では行わない
- 自動完走中（RUL_plc_session §10）も同じ。手元だけの閲覧なので、保留や自動承認ログの対象にしない

**見える範囲:** 名前・Goal・タスク・箱の中身がそのまま表示され、「案件を選ぶ」の一覧にはほかの Layer の名前と Goal も出る。伏せ字の表示は無い。

## 開き方

URL は `http://127.0.0.1:8772/?layer=<scope_id>`。

1. **動いているかを確かめる:** `curl -s --max-time 2 "http://127.0.0.1:8772/api/find?layer=<scope_id>"`。`"ok": true` が返り、`root` がこのリポジトリのルートの絶対パス（リンクを解いたもの。`pwd -P`）と同じなら、その Layer を開ける
2. **応答が無ければ起動する:** Claude Code デスクトップで `.claude/launch.json` に `yaml-viewer` があれば、そのプレビューで起動する。それ以外は `python3 tools/YamlViewer/server.py --no-browser` をバックグラウンドで起動し、1秒おきに3回まで 1 をやり直す
3. **URL を開く:** 実行環境にブラウザを開く道具があれば、上の URL を開く（BacklogLive のタブは残す）。無ければ URL を添えるだけにする。どちらも、初期化の結果を伝える応答に URL を1行書く

`"ok": true` が返らないとき:

| 返ったもの | 意味 | すること |
| --- | --- | --- |
| `candidates` がある | 同じ scope_id の Layer が複数ある | `at` がこの Layer のパスと同じ候補があれば、`&at=<パス>`（URL エンコードする）を足して 1 をやり直し、`"ok": true` なら URL にも同じ `&at=` を足して開く。無ければ開かない |
| `"ok": false` だけ | Layer が見つからない | 開かない |
| `root` が違う・無い | 別のプロジェクトのサーバか、前の版のサーバが動いている | 開かない。サーバは止めない |
| 404 など、ほかの応答 | 前の版のサーバか、別の道具が 8772 を使っている | 開かない。サーバは止めない |

## 開けないとき

何もせずに工程を続ける（止めない）。原因の調査はしない。本人が画面のことを聞いたら、理由を伝える。

## しないこと

- 表示のために、intent・backlog・箱のシート・Registry・launch.json を書き換えない
- 別のポートで2つ目のサーバを立てない
- 動いているサーバを止めない（本人に頼まれたときを除く）
