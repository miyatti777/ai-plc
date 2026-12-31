# experimental/plc-flow — plc-flow（決まった手順を YAML のフローで流す・アルファ版 0.1.0-alpha）

毎回同じ順で行う手順を `.claude/flows/<名前>.flow.yaml` に書いておき、上から順に実行するランナーです。工程は、コマンド（script）・LLM への1問（llm）・人の承認（gate）・別のフロー（call）の4種類です。どの工程をどの順で行うかは定義で決まり、LLM が実行時に手順を変えることはありません。

> ⚠️ **アルファ版です。** 定義の書き方・台帳の形は予告なく変わります。

- **AI-PLC のインストーラーで入ります（v2.10.0〜）。** `install.sh` が `tools/plc-flow` に置きます（`--without-apps` を付けたときは入りません）。置くだけで、起動・設定の変更・通信は始まりません
- 要るもの: Python 3.9 以上と PyYAML（`local: true` のフローは、`pip install --user` で入れた PyYAML を使えません。仮想環境などに入れ、その Python で動かしてください）。llm の工程を使うフローだけ、Claude Code（`claude` コマンド）のログインか、手元の Ollama が要ります
- 定義を図で見る画面は `experimental/flow-viewer`（置き場は `tools/FlowViewer/`）です。スキル `/plc-flow` は、この道具の使い方の入口です

## 入れ方・外し方

AI-PLC のリポジトリを checkout した場所で、いつもどおり実行します。更新も同じです。

```bash
./install.sh --target <プロジェクト> cc   # Cursor なら cursor、Codex なら codex
```

フローの定義は自分で置きます。見本を試すなら次のとおりです。

```bash
mkdir -p <プロジェクト>/.claude/flows
cp experimental/plc-flow/flows/sample-echo.flow.yaml <プロジェクト>/.claude/flows/
```

- 置き場は `<プロジェクト>/tools/plc-flow` にしてください（`runner.py` は2つ上のフォルダをリポジトリのルートとして `.claude/flows/` と `Flow/` を探します）
- Cursor だけの配置でも、定義の置き場は `.claude/flows/` です
- 外すときは、本体ごとなら `uninstall.sh`、アプリだけなら `./install.sh --target <プロジェクト> <入れたときの環境> --without-apps` です（8つともまとめて外れます。自分で足したファイルは残ります）。`.claude/flows/` の定義は、要らなくなったら自分で消します。台帳（`Documents/flow_runs*`）は Layer の記録なので残ります

台帳を付ける Layer の既定と、llm の予算の上限は、`.ai-plc/config.yaml` に書けます。どれも任意です（`ledger_layer` を書かなければ、毎回 `--layer` で指定します）。

```yaml
plc_flow:
  ledger_layer: Flow/<YYYYMM>/<YYYY-MM-DD>/<Layer のフォルダ>
  budget_per_run_usd: 3     # 1回の run の上限（ドル）。既定 3・最大 50
  budget_per_day_usd: 15    # 1日の合計の上限（ドル）。既定 15・最大 200
```

## 使い方

```bash
python3 tools/plc-flow/runner.py list
python3 tools/plc-flow/runner.py validate <フロー名>
python3 tools/plc-flow/runner.py run <フロー名> --input key=value [--layer <Layer のパス>]
python3 tools/plc-flow/runner.py run <フロー名> --resume <run_id> [--layer <Layer のパス>] [--gate-answer <選択肢>] [--input <秘密の key>=...]
```

- 終了コード: 0 完了 / 2 定義・引数の検証エラー / 3 gate の承認待ち / 4 停止（工程の失敗・予算の超過・gate の却下） / 5 実行の競合（同じ run が実行中・同じ引数の run が未完了）
- gate は、対話できる端末ではその場で聞きます。問いの中の参照は、差し替えた文で出ます。対話できないときは「承認待ち」で止まり、結果の JSON の `gate` に問いと選択肢を出します（問いは状態ファイルの `gate_prompt` にも残ります）。中身を読んで決めてから、`--resume` に `--gate-answer` を添えて再開します。call で呼んだ子フローの gate も、親の run を再開すれば続きから答えられます
- 再開では、済んだ工程を実行し直しません。却下した run は再開で覆せません
- `--input` の中身はシェルの履歴と `ps` に出ます。出したくない値は `--input-file key=<ファイル>` でファイルから読ませます

### 台帳

付け先の Layer は、`--layer` → 定義の `ledger.layer` → 設定の `plc_flow.ledger_layer` の順で決まります。どれも無いときと、フォルダが無いときは止まります。再開では、元の run と同じ付け先を指定します。

| ファイル（Layer の `Documents/` の下） | 中身 |
| --- | --- |
| `flow_runs.md` | run ごとの1行（始め・承認待ち・完了・停止） |
| `flow_runs/<run_id>.json` | 工程ごとの状態と出力。再開に使う |
| `claude_p_runs.md` | llm の工程で `claude -p` を起動した1回ごとの1行（モデル・費用の目安） |

## 同梱の見本（`flows/`）

使うものだけ `.claude/flows/` にコピーします。

| 名前 | すること | 要るもの |
| --- | --- | --- |
| `sample-echo` | 入力を script で受け渡すだけ | なし |
| `sample-summary` | 短い文を LLM で要約し、人が承認する | Claude Code のログイン（使用量がかかる） |
| `local-sample` | 短い文を手元の Ollama で要約する（外へ出さない・残さない） | macOS・Ollama・モデル `qwen3:8b` |
| `task-complete` | backlog のタスク1件を completed にする | なし |

`task-complete` は status・completed_at・result の3欄だけを書き換え、ほかの行とコメントを変えません。**成果物の検証はしません。** `/04-operation` の検証（Phase 5.5）が済んだ後に使ってください。

```bash
python3 tools/plc-flow/runner.py run task-complete --layer <Layer のパス> \
  --input layer=<Layer のパス> --input task=T003 --input result="目次を3段に整理した"
```

## 定義の書き方

```yaml
name: handbook-check          # ファイル名（handbook-check.flow.yaml）と同じにする
description: "手順書の目次を数え、公開してよいかを聞く"
inputs:
  path: {type: string, required: true}     # type は string / number / boolean。secret: true も付けられる
steps:
  - id: count
    type: script
    name: "見出しを数える"
    run: ["python3", "scripts/count_headings.py", "${inputs.path}"]
    timeout_sec: 60
  - id: confirm
    type: gate
    when: "${steps.count.output.headings} != 0"
    prompt: "見出しは ${steps.count.output.headings} 件です。公開してよいですか"
    options: [公開する, やめる]
    reject: [やめる]
```

| 型 | 主な欄 |
| --- | --- |
| `script` | `run`（引数の配列。シェルは通さない）・`cwd`・`timeout_sec`（既定 300）・`stdin`・`on_error: continue`。標準出力が JSON ならその値、違えば `{stdout: …}` が出力になる |
| `llm` | `prompt`・`output_schema`（必須。JSON Schema の一部）・`retries`（0 か 1）・`tools`（`none` か `read`）。Ollama を使うときは `provider: ollama`・`model`・`options` |
| `gate` | `prompt`・`options`（既定は「承認／却下」）・`reject`（止める選択肢。`options` を自分で書いて「却下」が無いときは必須。止める選択肢が無ければ `[]`）。選択肢は文字で書く（`yes`・`no`・`on`・`off` と数は `"yes"` のように引用符で囲む） |
| `call` | `flow`（呼ぶフローの名前）・`with`（渡す inputs）。3段まで |

- 参照は `${inputs.<key>}` と `${steps.<id>.output.<項目>}` です
- `when` に書けるのは、参照・`'文字列'`・数・`true`/`false`・`==`・`!=`・`in`・`and`・`or`・`not`・括弧だけです。偽なら工程を飛ばします

### 定義の検査で止めるもの

- `run` の先頭（実行するコマンド）に参照を書くこと、llm の出力を `run` や call の `with` に渡すこと。LLM にコマンドを作らせないためです。llm の出力を script で使うときは `stdin` で渡します（JSON で届きます）。llm の出力を別の script の出力を通して渡す形までは検査していないので、そのような書き方はしないでください
- `cwd` がリポジトリの外か、参照を含むこと
- 秘密の inputs を llm や gate の `prompt` に入れること、gate の `options` に参照を書くこと
- 欄の形の違い（`steps`・`inputs`・`with`・`options` など）
- フロー名が英数字・`-`・`_` でないこと（パスや `.yaml` の指定は受けません）

### 秘密の inputs

`secret: true` を付けた値は、台帳と状態ファイルに `***` で残ります。再開のときは渡し直します。script の出力・停止の理由に同じ値が出たときも `***` にします。伏せた出力は再開では使えないので、その項目を使う工程まで進むと、始めから回し直すよう案内して止まります。

伏せられるのは、値がそのまま（または、前後の空白を落とした形・引用符や改行を書き換えた形・数を整数で書いた形で）出たときだけです。値が1文字など短いと、関係の無い同じ文字まで `***` になり、伏せた出力は再開で使えません。長い値にだけ使ってください。値の一部や、符号化・加工した値は残るので、秘密を出力する script は書かないでください。

## llm の工程と予算（claude）

- `claude -p` を、決まった引数でだけ起動します: `--output-format json --model opus --effort low --max-budget-usd <この run の残り> --permission-mode dontAsk --restricted --strict-mcp-config`。既定はツールなしで、`tools: read` の工程だけ Read・Grep・Glob を足します。書き込みやコマンドの実行はできません。これらの引数を受け付ける版の Claude Code が要ります
- 読ませない場所: `~/.ssh`・`~/.aws`・`~/.gnupg`・`~/.claude` と、リポジトリの中の `.env` 類・`.claude/settings*.json`
- claude.ai のログイン（または `CLAUDE_CODE_OAUTH_TOKEN`）でだけ起動します。`ANTHROPIC_API_KEY` が設定されていると止まります
- 上限は、既定では1回の run で $3（call で呼んだ分を含む）、1日で $15 です。1日の分は、`Flow/` の下の全部の `claude_p_runs.md` の当日の行を足して数えます。使用量が読めない行は1回の上限（$3 より下げていれば $3）と数え、ファイルが読めないときは llm を使うフローを始めません。費用が分からないまま失敗した起動（時間切れなど）は、その回の上限額を使ったと数えるので、同じ run の再開では llm の工程を続けられないことがあります。そのときは新しく実行してください。1日の上限に達すると、llm を使わないフローも含めて、残さない実行のほかは始められません。金額は Claude Code が返す定価換算の目安で、請求額ではありません
- **上限を変えるとき**は、`.ai-plc/config.yaml` の `plc_flow` に `budget_per_run_usd`・`budget_per_day_usd`（ドル）を書きます。書かない項目は既定のままです。フローの定義や実行の引数からは変えられません
  - 書けるのは 0.01 以上の数で、1回は 50 まで、1日は 200 までです。数でない値・範囲の外の値・1回の上限が1日の上限より大きい組・名前に `budget` を含む知らない項目（`Budget_per_run_usd`・`max_budget_usd`・`budget-per-run-usd` のような書き間違い。大文字と小文字は区別しない）があると、案内を出して止まります（終了コード 2。既定の額では動かしません）。`run` だけで見て、残さない実行（`no_trace: true`）では見ません
  - 1回の上限を 15 より大きくするときは、1日の上限も一緒に上げてください
  - 再開のときは、その時点の設定の値で数え直します
  - 設定に誤りがあるとき（`config.yaml` を YAML として読めないときも同じ）は、llm を使わないフローの `run` も止まります

## ローカルのフロー（`local: true`・macOS だけ）

外に出したくない文を扱うフローは、llm の工程を手元の Ollama で回し、Ollama と runner の両方を、外へ通信できない状態で動かします。**macOS の `sandbox-exec` と `sandbox/*.sb` の設定を使うので、macOS でだけ動きます。** ほかの OS では案内を出して止まります（`local: true` でないフローは、どの OS でも使えます）。

```yaml
local: true
no_trace: true                # local と必ず組で書く
result: {step: ask, field: summary}
steps:
  - id: ask
    type: llm
    provider: ollama
    model: qwen3:8b           # 入れてあるモデルだけ。新しくは取ってこない・cloud は不可
    options: {num_ctx: 4096}  # 書けるのは num_ctx / temperature / num_predict
    prompt: "..."
    output_schema: {type: object, required: [summary], properties: {summary: {type: string}}}
```

1. 設定（`.sb`）が決めた版か、11434 番が空いているかを確かめます。Ollama のアプリが動いていると止まるので、先に終了してください
2. `ollama serve` を、localhost にだけ通信できる状態で起動します（Homebrew などの決まった場所に無いときは、環境変数 `PLC_FLOW_OLLAMA` に絶対パスを書きます）
3. 外に届かないことを、`https://ollama.com` と `https://1.1.1.1` への接続で確かめます
4. runner を、127.0.0.1:11434 にだけ通信できる状態で動かします。script の工程もその中で動きます
5. 終わりに、外への通信の記録・Ollama の履歴とログ・Ollama が止まったことを確かめます。どれかが通らなければ「停止」にします

`local_llm.py` や `.sb` を直したら、`local_llm.py` の `PROFILE_SHA`・`CLIENT_PROFILE_SHA` と、`runner.py` の `LOCAL_LLM_SHA` も直します（`shasum -a 256 <ファイル>` の値）。

**限界:** 止めるのは通信だけです。script の工程はファイルをどこにでも書け、`open`・`osascript` などで sandbox の外のプロセスに頼むこともできます。ローカルのフローで動かす script は、中身を確かめたものだけにしてください。通信の見張り（5 秒ごと）は補助で、短い通信は見逃すことがあります。runner を強制終了すると Ollama が残ることがあります。

## 残さない実行（`no_trace: true`）

```bash
python3 tools/plc-flow/runner.py run local-sample --layer <Layer のパス> \
  --input-file text=<ファイル> --out <リポジトリの外の、まだ無いファイルの絶対パス>
```

- 状態ファイルを書きません。そのため再開はできず、gate は対話できる端末でだけ使えます
- 台帳には、時刻・run_id・フロー名・完了か停止かだけを書きます
- 結果は、定義の `result` の値を `--out` にだけ書きます（権限 600）。`--out` には、リポジトリの外で、iCloud・OneDrive・Dropbox などに同期されないフォルダを指定します
- 停止の理由には中身が入りうるので、結果の JSON には書かず、端末の標準エラーにだけ出します。AI の会話の中や、AI が読める端末のパネルで実行すると、中身が会話に渡ることがあります。外に出したくない文では、別の端末で自分で実行してください

## 知っておく制約

- script の工程は、あなたの権限でそのまま動きます。人からもらった定義は、`run` と、呼んでいる script の中身を読んでから使ってください
- `timeout_sec` で止めるのは、起動したコマンドだけです。そのコマンドが裏で始めた別のプロセスは残ることがあります
- 同時に始めた2つのフローが、1日の予算の確認を同時に通ることがあります

## テスト

```bash
python3 -m unittest discover -s experimental/plc-flow/tests   # AI-PLC のリポジトリで
```

一時フォルダの仮リポジトリと偽の `claude` だけで確かめます。本物の `Flow/`・claude・Ollama は使いません。
