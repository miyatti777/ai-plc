# experimental/ppm-bar — PPMBar（メニューバーで今日の状況を見る・アルファ版 0.1.0-alpha）

Mac のメニューバーに、答えを待っている質問の件数を出します。押すと、今日の計画と進行中の案件が1つのパネルで見えます（既定では件数だけです。題名は、設定で許した案件の分だけ出ます）。見るだけの道具で、ファイルは書き換えません。

> ⚠️ **アルファ版です。** 画面・ファイル構成は予告なく変わります。UI は日本語だけです。macOS 専用です。

- **AI-PLC のインストーラーで入ります（v2.10.0〜）。** `install.sh` が `tools/PPMBar` に置きます（`--without-apps` を付けたときは入りません）。置くだけで、起動・設定の変更・通信は始まりません
- **バイナリは配っていません。** 自分の Mac でビルドします。ad-hoc 署名（配布用ではない、その Mac だけの署名）なので、できたアプリをほかの人に渡さないでください
- **外部送信はありません。** 自分のプロジェクトの `ppm_state.py` を起動して、返ってきた内容を表示するだけです

## 要るもの

- macOS 13 以上と Command Line Tools（`swiftc`）。Xcode は要りません
- PyYAML の入った Python 3
- AI-PLC v2.8.0 以降を入れたプロジェクト（`.claude/skills/ppm/ppm_state.py` か `.cursor/skills/ppm/ppm_state.py` を読みます）
- TODO の一覧と今日の計画（`/ppm-todo`・`/ppm-plan` などで作るもの）。まだ無ければ、その旨を表示します

## 入れ方・外し方

AI-PLC のリポジトリを checkout した場所で、いつもどおり実行します。更新も同じです。

```bash
./install.sh --target <プロジェクト> cc   # Cursor なら cursor、Codex なら codex
```

入ったソースを、自分の Mac でビルドします。

```bash
python3 <プロジェクト>/tools/PPMBar/build.py --repo <プロジェクト> --out ~/Applications
open ~/Applications/PPM.app
```

| 引数 | 意味 |
| --- | --- |
| `--repo` | 読むプロジェクト。**必須です。** 既定の場所はありません |
| `--out` | `PPM.app` を作るフォルダ。省くと `tools/PPMBar/build/` に作ります（git で管理しているなら `.gitignore` に足してください）。同じ場所に `PPM.app` があれば中身を置き換えます |
| `--python` | PyYAML の入った Python。省くと、`build.py` を動かした Python を使います |
| `--scope` | `work`（既定）は、設定（`state_reader`）で許した案件の題名だけを出し、残りは件数にします。`full` は題名を全部出します（下の「題名の出し方」） |
| `--vfsoverlay` | 下の「ビルドが止まるとき」 |

- プロジェクトと Python の場所は、ビルドのときにアプリに書き込みます。どちらかを移したら、ビルドし直してください
- 更新したら、動いているアプリを終了してビルドし直します（インストーラーはビルドしません）
- 外すときは、アプリを終了して `PPM.app` を消します。ソースも外すなら `./install.sh --target <プロジェクト> <入れたときの環境> --without-apps` です（アプリ8つがまとめて外れます）。設定ファイルやキャッシュは作りません
- ログイン時に自動で起動したいときは、システム設定 → 一般 → ログイン項目 に自分で追加します

## 何が見えるか

| 場所 | 内容 |
| --- | --- |
| メニューバー | チェックリストの印と「P」。答えを待っている質問があれば件数が付きます（例: `P 2`）。マウスを乗せると、進行中・答え待ち・今日の計画の件数が出ます |
| あなたの答えを待っている質問 | AI が答えを待って止まっている質問。会話で答えると消えます |
| 今日の計画 | 完了の数と割合。`--scope full` でビルドしたときは、最初の1件と残りの行も出ます。繰り越しなどの扱いが決まった行も、全体の数に入ります。毎日の決まった作業は別に数えます |
| 進行中の案件 | 開くと、仕事（小区分ごと）と私生活に分けて出ます。期限・止まっているか・始める時期の来たタスクの数を添えます |
| 読めなかった所 | 状態を読む途中で見つかった問題 |

- 60秒ごと、パネルを開いたとき、スリープから戻ったとき、「更新」を押したときに読み直します。案件が多いと、1回に数秒かかります
- 読み直しに失敗したときは、理由を出し、最後に読めた内容を残します
- 件数の決まり・置き場の設定（`.ai-plc/config.yaml` の `ppm:`）・題名を許す設定（`state_reader`）は、`.claude/skills/ppm/README_ppm_state.md` のとおりです

## 題名の出し方（`--scope`）

**既定（`work`）では、`.ai-plc/config.yaml` に `state_reader` を書くまで、件数しか出ません。** 題名を出してよい案件の所属か種類を、いちばん上の段に書きます。比べる相手は、案件の `intent.yaml` の `classification` です。

```yaml
state_reader:
  share_affiliations: [company]
```

- 許した案件でも、私生活の節にあるものや機密の印のあるものは、題名を伏せます。答え待ちの質問の文も、許した案件の分だけ出ます。今日の計画の行の文は、`work` では出ません。細かい決まりは `.claude/skills/ppm/README_ppm_state.md` にあります
- 設定は読み直しのたびに読むので、書いた後にビルドし直す必要はありません
- **題名を全部出したいときは、`--scope full` を付けてビルドし直します。** 私生活の案件や、機密の印のある案件の題名、答え待ちの質問の文も出ます
- **画面共有や発表のとき:** `full` でビルドしたパネルは開かないでください。`work` でも、許した案件の題名に書かれた会社名や人の名前はそのまま出ます。メニューバーの印には、どちらでも件数しか出ません

## ビルドが止まるとき

Command Line Tools の版によっては、`could not build module` で止まることがあります。`/Library/Developer/CommandLineTools/usr/include/swift` の `module.modulemap` と `bridging.modulemap` が、同じモジュール（`SwiftBridging`）を二重に定義しているためです。まず Command Line Tools を新しくしてください。できないときは、システムのファイルは動かさず、`module.modulemap` を空のファイルに見せる overlay（YAML）を作って `--vfsoverlay` で渡します。

```yaml
{"version": 0, "case-sensitive": "false", "roots": [
  {"name": "/Library/Developer/CommandLineTools/usr/include/swift", "type": "directory", "contents": [
    {"name": "module.modulemap", "type": "file", "external-contents": "/path/to/empty.modulemap"}]}]}
```

## ビルドした後に確かめること

1. `codesign --verify --strict ~/Applications/PPM.app` が何も出さずに終わる
2. `open ~/Applications/PPM.app` でパネルが開き、Dock には出ない。もう一度 `open` しても、メニューバーの印は1つのまま
3. パネルの件数が、`python3 .claude/skills/ppm/ppm_state.py`（`--scope full` でビルドしたなら `--full` を付ける）の件数と合う（進行中と答え待ちは、`in_progress`・`waiting` の数に `hidden` の同じ名前の数を足したもの。今日の計画は `today`）
4. 今日の計画の行にチェックを付けて保存し、「更新」を押すと、完了の数が変わる

## ファイル

| ファイル | 役割 |
| --- | --- |
| `Core.swift` | `ppm_state.py` を起動して JSON を読み、件数や文にする |
| `Panel.swift` | パネルの画面と読み直し |
| `App.swift` | メニューバーの印と、パネルの開閉 |
| `build.py` | ビルドと ad-hoc 署名 |

## テスト

```bash
python3 -m unittest discover -s experimental/ppm-bar/tests   # AI-PLC のリポジトリで
```

架空のプロジェクトを一時フォルダに作って検証します。画面は開きません。Swift のテストは、macOS と `swiftc` があるときだけ動きます（1分ほどかかります。無ければ skip）。
