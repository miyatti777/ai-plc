# experimental/flow-viewer — FlowViewer（plc-flow のフローを図で見る・アルファ版 0.1.0-alpha）

`.claude/flows/<名前>.flow.yaml` の定義を読み、工程の流れを図で表示するローカル専用のビューアです。既定は閲覧だけです。`--allow-run` を付けて起動すると、画面からフローの実行と gate の回答もできます。

> ⚠️ **アルファ版です。** 画面・ファイル構成は予告なく変わります。UI は日本語だけです。

- **AI-PLC のインストーラーで入ります（v2.10.0〜）。** `install.sh` が `tools/FlowViewer` に置きます（`--without-apps` を付けたときは入りません）。置くだけで、起動・設定の変更・通信は始まりません
- 要るもの: Python 3.9 以上と PyYAML。フローの実行には `tools/plc-flow`（同じインストーラーで入ります）を使います
- 127.0.0.1 でだけ待ち受け、CDN なども読み込みません

## 入れ方・外し方

AI-PLC のリポジトリを checkout した場所で、いつもどおり実行します。更新も同じです。

```bash
./install.sh --target <プロジェクト> cc   # Cursor なら cursor、Codex なら codex
```

- 置き場は `<プロジェクト>/tools/FlowViewer` にしてください（`server.py` は2つ上のフォルダをリポジトリのルートとして `.claude/flows/` を探します）。
- 外すときは、本体ごとなら `uninstall.sh`、アプリだけなら `./install.sh --target <プロジェクト> <入れたときの環境> --without-apps` です（8つともまとめて外れます。自分で足したファイルは残ります）
- Claude Code デスクトップの右ペインで使うなら、プロジェクトの `.claude/launch.json` の `configurations` に次を足します

```json
{"name": "flow-viewer", "runtimeExecutable": "python3", "runtimeArgs": ["tools/FlowViewer/server.py", "--port", "8773", "--no-browser"], "port": 8773}
```

## 起動と停止

```bash
python3 tools/FlowViewer/server.py               # 閲覧だけ
python3 tools/FlowViewer/server.py --allow-run   # 画面から実行もできる
```

- `http://127.0.0.1:8773/` が開きます。端末で起動したときは Ctrl-C で止まり、実行中のフローも一緒に中止になります。ほかの方法（右ペインなど）で起動して止めたときは、実行中のフローが残ることがあります
- `--allow-run` のときは、ブラウザを自動では開きません。端末に出た `#token=` の付いた URL を開いてください。付いていない URL では、見るだけになります
- `--port`（0 で空いている番号）・`--root`（リポジトリの場所）・`--no-browser`（ブラウザを開かない）

## 何が見えるか

- フローの一覧と、フローごとの図（開始 → 工程 → 終了）。工程の型（script・llm・gate・call）で色を分けます
- 工程をクリックすると、コマンドや prompt・output_schema・条件（when）・時間の制限・選択肢などの詳細が出ます。call の工程からは、呼ぶ先のフローを開けます
- `${steps.<id>.output}` の参照は、図の右側に破線の矢印で出ます
- 定義を保存すると、再読込しなくても数秒で表示が変わります。壊れた YAML のフローはエラーになり、ほかのフローは表示し続けます
- **最近の実行:** 各 Layer の `Documents/flow_runs/` にある記録の新しい順（20 件まで）。端末から実行した分も出ます。探すのは `Flow/<月>/<日>/<Layer>` と、その1つ下の `sublayers/` だけです

## 画面から実行する（`--allow-run`）

- フローを選んで inputs を入れ、「実行する」を押すと、`tools/plc-flow/runner.py` がこの PC で動きます。定義の検査・台帳・予算は runner のものがそのまま効きます（予算の上限は、端末から実行するときと同じ `.ai-plc/config.yaml` の `plc_flow` の値です）
- 台帳の Layer は、画面の欄 → 定義の `ledger.layer` → `.ai-plc/config.yaml` の `plc_flow.ledger_layer` の順で決まります
- gate で止まると、参照を差し替えた後の問いと、選択肢が出ます。問いの中身が記録に無い run には、画面からは答えられません。押すと続きが動きます。call で呼んだ先の gate にも答えられます
- 秘密の inputs（`secret: true`）は、コマンドの引数に出さず、実行の間だけ在る一時ファイルで渡します。gate に答えるときは、同じ欄に入れたままにしてください
- `local: true`・`no_trace: true` のフローは、画面からは実行できません（出力の置き場の指定と、人が見る端末が要るため）。端末で実行してください

**`--allow-run` を付けると、script の工程があなたの権限で動きます。** 中身を確かめた定義だけを `.claude/flows/` に置き、使い終わったら止めてください。

## 安全のための作り

- 定義と台帳を書き換えません（台帳を書くのは runner です）
- Host が `127.0.0.1`・`localhost` 以外なら 403 を返します。POST には、起動ごとに変わるトークンが要ります。トークンは起動した端末に出す URL にだけ書き、画面の HTML や応答には入れません。URL を知っている人は実行できるので、ほかの人に渡さないでください。`--allow-run` が無ければ、トークンがあっても実行しません
- ほかのページの枠の中には表示できません（CSP の `frame-ancestors 'none'`）
- 見るだけならトークンは要りません。同じ PC を使うほかの利用者も、起動している間は、定義・最近の実行・gate の問いを `http://127.0.0.1:<ポート>/` で見られます
- フロー名は `.claude/flows/` にある定義、Layer は `Flow/` の下に在るフォルダだけを受けます
- 画面を共有するときは、prompt・コマンド・停止の理由が見えることに気をつけてください

## テスト

```bash
python3 -m unittest discover -s experimental/flow-viewer/tests   # AI-PLC のリポジトリで
```

一時フォルダの仮リポジトリで確かめます。実行のテストは、隣の `plc-flow` の runner をコピーして動かします（隣に無ければ省略）。画面のテストには `node` を使います（無ければ省略）。
