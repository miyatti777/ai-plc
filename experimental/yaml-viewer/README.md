# experimental/yaml-viewer — YamlViewer（AI-PLC の YAML を読みやすく見る・アルファ版 0.4.1-alpha）

AI-PLC が出す YAML を、エディタの生の文字列ではなく「表＋札」で読むためのローカル専用・閲覧専用のビューアです。何も書きません。127.0.0.1 の中だけで動き、外に送りません。

> ⚠️ **アルファ版です。** 画面・ファイル構成は予告なく変わります。UI は日本語だけです。

- **AI-PLC のインストーラーで入ります（v2.10.0〜）。** `install.sh` が `tools/YamlViewer` に置きます（`--without-apps` を付けたときは入りません）。置くだけで、起動・設定の変更・通信は始まりません

## 入れ方・外し方

AI-PLC のリポジトリを checkout した場所で、いつもどおり実行します。更新も同じです。

```bash
./install.sh --target <プロジェクト> cc   # Cursor なら cursor、Codex なら codex
```

- 置き場は `<プロジェクト>/tools/YamlViewer` にしてください（`server.py` は2つ上のフォルダをリポジトリのルートとして `Flow/` を探します）
- 外すときは、本体ごとなら `uninstall.sh`、アプリだけなら `./install.sh --target <プロジェクト> <入れたときの環境> --without-apps` です（8つともまとめて外れます。自分で足したファイルは残ります）
- Claude Code デスクトップの右ペインで使うなら、プロジェクトの `.claude/launch.json` の `configurations` に次を足します

```json
{"name": "yaml-viewer", "runtimeExecutable": "python3", "runtimeArgs": ["tools/YamlViewer/server.py", "--port", "8772", "--no-browser"], "port": 8772}
```

## 何が見えるか

| 対象 | 見え方 |
| --- | --- |
| AIPM の箱の registers（仮説 hypotheses・論点 issues・WBS wbs・節目 roadmap・ToDo todo と、契約 v5 からのステークホルダー stakeholders、契約 v7 からの質問票 questions、契約 v8 からの試作 mvps。ファイルの無い箱ではそのタブは出ない） | ファイルごとのタブ。列を絞った表（ID・題名・状態・優先・期限・担当）。行を押すと右に全欄の札（長文は折り返し、配列は箇条書き、日程の入れ子はそのまま） |
| 質問票（questions。契約 v7 の箱と、`add-questions` で横に添えた箱。質問票の無い箱ではタブを出さない） | 列は ID・質問・仮説（番号のリンクと、その仮説の主張）・どこで・残すか・本人の理由・決めた日。本人の理由が空の行は「未確定」、理由の無い「残す」「外す」は「残す（案）」「外す（案）」と出る。表の上に、絞り込みのボタン（すべて／残す／残す（案）／外す／外す（案）／未定／未確定。件数つき。0件の区分は出さない。「未確定」は本人がまだ決めていない行＝理由が空の行と、理由はあるが残すか外すかが未定の行）と、照合の1行（つながらない質問・質問の無い仮説・質問を置かないと決めた仮説・食い違い。番号はリンク）。質問票のある箱では、仮説のタブに「質問」の列（その仮説を聞く質問の番号）が出る |
| 試作（mvps。契約 v8 の箱と、`add-mvps` で横に添えた箱。試作のシートの無い箱ではタブを出さない） | 上のボタンで2つの表を切り替える。「試作ごと」は ID・名前・状態（案／作ると決めた／作成中／できた／試し終えた／やめた）・順番・試す仮説（番号のリンクと、その仮説の主張）・分かること・分からないことで、作る順番の順に並ぶ。「仮説ごと」は箱の仮説の全部を1行ずつ出し、その仮説を試す試作・聞く質問（質問票を読めた箱だけ）・試作で分かること／分からないことを並べる（行は選べず、番号のリンクで飛ぶ）。表の上に、状態の絞り込みと照合の1行（どの仮説も試さない試作・試作でも質問でも確かめられない仮説・試作の無い仮説・確かめないと決めた仮説・食い違い。質問票の無い箱は「質問票なし」、読めない箱は「質問票を読めない」）。仮説のタブに「試作」の列が加わる。本文の中の MV1 などの番号も、その箱にある番号ならリンクになる。照合の決まりは aipm-guided の `mvps.py` と同じものをサーバが別に持ち、同じ見本と期待値を両方のテストに置いている |
| 相互参照（todo の WBS・wbs の節目や依存・roadmap の WBS・論点の答え／親・出典の中の ID） | リンク。押すとそのファイルのタブに移って該当行を選ぶ。リンクにするのは今その箱にある ID だけ |
| `[unknown]`・undecided・未記入 | 本文では薄い斜体、状態の札では点線の枠。本物の値の「未判定」「中止」は実線の枠（見分けがつく） |
| 状態・種類・優先 | 日本語の札（未判定／支持／反証、未解決／解決、下書き／受入待ち／受入、最重要／高 など。語彙は `.claude/skills/aipm-guided/registers_contract.yaml`） |
| Layer の intent・context・backlog（タブ「案件」「Context」「タスク」。箱のタブの右に仕切りで並ぶ） | 案件: Goal・成功条件・分類・業務所属・原要求。Context: 文書の名前と要約。タスク: ID・名前・状態・優先・依存・受入条件の数・実行時期・期限・成果物（行を押すと やること・受け入れ条件・結果）。進み具合の図は作らず、タスクの上の「BacklogLive で見る」で飛ぶ（8770。起動していないときは開けない） |

> ⚠️ **関係者のシート（stakeholders）は、名前・立場・所属・連絡の取り方が伏せ字なしで出ます。** 画面を共有する・写真に撮る・ほかの人の前で開くときは、関係者のタブを開く前に確かめてください。

箱の形は両方読めます: 新しい形 `<Layer>/Sheets/`、古い形 `<Layer>/Documents/aipm_project/registers/`。見る案件は画面の左上の「案件を選ぶ」で選びます（下の「案件を選ぶ」）。箱の無い Layer も一覧に出ます（タブは案件・Context・タスクだけ）。

YAML が壊れている（保存の途中など）ときは、画面上部に赤い1行を出し、最後に正しく読めた状態を表示し続けます。保存すると数秒で表示が変わります（再読込は要りません）。

## 起動と停止

**Claude Code デスクトップ（右ペイン）:** `.claude/launch.json` の `yaml-viewer`（ポート 8772）をプレビューとして起動します。チャットで「yaml-viewer を右ペインに出して」と頼めば開きます。止めるときは「yaml-viewer を止めて」（ペインのタブを閉じてもサーバは止まりません）。

**ターミナル:**

```bash
python3 tools/YamlViewer/server.py
```

- `http://127.0.0.1:8772/` が開きます。Ctrl-C で止まります。常駐はしません
- Flow の外の箱を見る: `python3 tools/YamlViewer/server.py --path <Layer のフォルダ>`（`--path` は複数可。箱・Layer・registers フォルダのどれを渡してもよい）
- Flow を走査しない: `--no-flow`（`--path` だけ）。別のポート: `--port 0`（空いている番号）
- 画面の位置は URL の `?layer=<scope_id>` と `#i=<置き場の番号>&tab=<ファイル>&id=<行の ID>` に残ります。置き場の番号はサーバを起動し直すと変わることがあるので、ブックマークには `?layer=` の付いた URL を使います（番号がずれていたら、画面が scope_id から引き直します）

### 案件を選ぶ

画面の左上の「案件を選ぶ（N 件）」を押すと、検索欄つきの一覧が開きます。BacklogLive の「Layer を選ぶ」と同じ考え方です。

- 並びは、`--path` で渡した置き場が先、その後に Flow の Layer が**保存の新しい順**（箱のシート・intent・context・backlog のうち最後に保存された時刻）。一度に並べるのは 200 件までで、超える分は言葉で絞ります
- 検索欄に言葉を入れると、scope_id・案件の名前・Goal・Layer のパスで絞れます（空白で区切ると、全部を含むもの。大文字小文字は区別しない）
- 行には scope_id・名前・Goal・パスと保存時刻、札（指定＝`--path`／箱なし／旧 registers／一般の YAML／完了・中止・保留・予定）が出ます
- キーボード: 「案件を選ぶ」に移って Enter で開く → 言葉を打つ → ↓↑ で行を移る → Enter で開く（検索欄で Enter を押すと先頭の行を開く）。Esc か外側のクリックで閉じます
- 選ぶと URL が `?layer=<scope_id>` に変わり、ブラウザの「戻る」で前の案件に戻れます
- 探す範囲は `--path` で渡した置き場と、Flow の**全部の月**です。全体の走査は 30 秒ごと、その間は 5 秒ごとに新しい日付フォルダと見つけ済みの `sublayers/` だけを見ます。動かした・消した Layer は一覧から外れます
- URL に何も付けずに開いたときは、`--path` で渡した置き場、無ければ箱のある Layer で最後に保存したものを出します

### Layer を指定して開く

`http://127.0.0.1:8772/?layer=<scope_id>`（`<scope_id>` は Layer の intent.yaml の scope_id）で、その Layer が選ばれた状態で開きます。BacklogLive の `?layer=` と同じ書き方です。

- サーバを起動した後にできた Layer も、起動し直さずに開けます（指定されたときに Flow を探し直す）。箱の無い Layer も開けます（タブは案件・Context・タスクだけ。後から箱ができたら、数秒で箱のタブが出る）
- 古い月の Layer も開けます（Flow の全部の月から探します）。見つからないときは画面の上に「Layer … が見つかりません」と出し、別の案件を表示します
- **同じ scope_id の Layer が複数あるとき**は、「案件を選ぶ」が開いて候補が並びます。選ぶと URL に `&at=<Layer のパス>` が付き、その URL を開き直すと同じ Layer が開きます（BacklogLive の `&at=` と同じ）。`at` は見つけ済みの Layer のパスと照らすだけで、パスとしては開きません。`at` が無いときに `--path` で渡した置き場が同じ scope_id なら、そちらを開きます
- **タスクの行**は `?layer=<scope_id>&task=<タスクの ID>` で開けます（BacklogLive と同じ形。ポートを 8770 に替えると同じタスクの BacklogLive の詳細になります）。タスクの行を選ぶと、URL にも `&task=` が付きます
- 今までの `#i=<番号>`・`#tab=<ファイル>&id=<行の ID>` もそのまま使えます（例: `?layer=<scope_id>#tab=todo`）。`?layer=` と `#i=` の両方があるときは `?layer=` を優先します（開いている画面で `#i=` を手で書き換えて別の置き場へ移るときは、`?layer=` を外した URL にします）
- 受けるのは scope_id の文字（英数字で始まり、英数字と `.` `_` `:` `-` を使う 80 字まで）と、`at`（512 字まで）・検索の言葉（200 字まで）だけです。パスとして開く値は受け取りません
- AIPM ライトの箱（WBS と ToDo だけ）のように、無いファイルのあるタブは「なし」と出し、開いたときはファイルのあるタブを選びます

## 一般の YAML（汎用モード）

箱でも Layer でもない YAML（設定ファイル・Documents の中のメモなど）を開くと、タブ「YAML」に Markdown 風で出ます: 最上位のキーが見出し、mapping は「キー: 値」の一覧、list は箇条書き、mapping の list は札（題名は title／name／id など最初の文字列。押すと開閉）、深い所は「N 件」「N 項目」で折りたたみ。ID のリンクや `[unknown]` の薄さは同じです。

- ブラウザ／ターミナル: `python3 tools/YamlViewer/server.py --path <ファイル.yaml>`（箱・Layer のファイルを渡すと、その箱・Layer として開きそのタブが選ばれる）
- 箱か Layer かの決め方: 開いたファイルが registers（hypotheses・questions・mvps・issues・wbs・roadmap・todo・stakeholders）の1つで、隣に別の registers のファイルがある（または親が Layer の中の Sheets／registers）なら箱、intent・context・backlog の1つで隣に intent.yaml があれば Layer、それ以外（variables.yaml・Sheets/meta.yaml・Documents の中の YAML など）は汎用モード
- 大きい YAML: 札は 200 件ずつ「さらに表示」で出し、折りたたみの中身は開いたときに作る（8MB 超・要素 20 万超・深すぎるものは案内1行）。汎用モードでは絞り込みは使えない
- `---` で区切った複数のドキュメント（k8s の manifest など）は一覧（1, 2, …）として出す。数値・真偽値のキーは文字（`1`・`true`）で出す（YAML の決まりで `1:` と `true:` は同じキーに重なり、片方しか残らない）。キーが多い mapping・長い list も 200〜500 ずつ「さらに表示」。ファイルを保存し直すと表示は作り直され、開いていた札は閉じる

## 既存のビューアとの役割分担

| 道具 | 見るもの | かぶらない点 |
| --- | --- | --- |
| **YamlViewer（これ。ブラウザ／右ペイン）** | 箱の registers・Layer の intent/context/backlog を「読む」 | 書かない。図は作らない |
| BacklogLive（`experimental/backlog-live`。置き場は `tools/BacklogLive/`、8770） | backlog.yaml の進み具合を図（流れ・いま）で見る | backlog の図はこちら。YamlViewer の「タスク」のタブからリンクで飛ぶ |
| Registry ビューア（`experimental/registry-viewer`、8765） | Registry DB の projects の一覧と詳細 | DB を見る道具。YAML のファイルは読まない |
| registers への追記 | `pm-issue`・`pm-todo`・`pm-hypothesis`・`pm-question`・`pm-mvp`・`pm-stakeholder`、WBS と ToDo をまとめて合わせるのは `pm-sheets`、保存した箱は `package.py` の改訂の操作 | 書くのはこちら。YamlViewer は読むだけ |

## 作法（守っていること）

- 書き込みの口が無い（POST/PUT/PATCH/DELETE は 405）。listen は 127.0.0.1 だけ。Host が 127.0.0.1／localhost 以外なら 403
- 画面から任意のパスを受け取らない（サーバが見つけた、または `--path` で渡した一覧の番号と、`?layer=` の scope_id だけ。scope_id からの置き場探しはサーバが Flow の中で行う。`at` と検索の言葉は、見つけ済みの一覧との照合だけに使う）。8MB を超えるファイルは読まない
- 外部ライブラリは PyYAML だけ（Python 3.9 以上。`python3 -c "import yaml"` が通ればよい）
- 画面の文字は textContent／createElement で組み立て、innerHTML は使わない

## 知っておく制約

- ID のリンクは「今の置き場にある ID」だけに付きます。文章の中の「別の案件の T003」のように別の案件の番号でも、今の Layer の backlog に同じ番号があれば今の Layer のタスクへ飛びます（別の案件へは飛びません）
- サーバを起動して最初に一覧を出すときだけ、全部の Layer の intent.yaml を読むので時間がかかります（Layer が数百件あると数秒。2回目以降はすぐ返ります）
- 「案件を選ぶ」の一覧には、Flow にある全部の Layer の名前と Goal が出ます。人に見せたくない案件があるときは、画面を共有する間は開かないか、`--no-flow --path <Layer>` で起動します
- 画面側（JS）の自動テストはありません（サーバ側の合成テストと、作成時のブラウザ確認のみ）

## テスト

```bash
python3 -m unittest discover -s experimental/yaml-viewer/tests   # AI-PLC のリポジトリで
```

合成の箱を一時フォルダに作って、両方の形の検出・`--path`・壊れた YAML の保持・GET 以外の拒否・Host の検査・Layer の指定（起動後にできた箱、箱の無い Layer、読めない ID の拒否）・全部の月の走査と走査の間隔・検索・同じ scope_id の候補と at・動かした Layer を確かめます。本物の箱には触りません。
