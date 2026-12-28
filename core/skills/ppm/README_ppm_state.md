# 状態を1つの JSON で読む（`ppm_state.py`）

進行中の案件・答えを待っている質問・今日の計画を、1つのコマンドで返します。読むだけで、書き込みや起動はありません。

```bash
python3 .claude/skills/ppm/ppm_state.py          # 外の道具に渡す範囲
python3 .claude/skills/ppm/ppm_state.py --full   # 手元の道具だけで使う
```

`--date YYYY-MM-DD` で別の日の計画を読めます。終了コードは 0＝返した、2＝TODO の一覧か `ppm:` の設定が壊れていて読めない・PyYAML が無い・引数の誤り（JSON は出ません）。TODO の一覧がまだ無い環境では、0 で終わり、案件は空で、`problems` に「TODO の一覧がまだ無い」と入ります。

TODO の一覧と今日の計画の置き場・見出しは、ほかの日次の入口と同じ設定（`.ai-plc/config.yaml` の `ppm:`。[README.md](README.md)）で決まります。Cursor だけの配置では `.claude/` を `.cursor/` に読み替えてください。

## 2つの範囲

| | 既定（`scope: work`） | `--full`（`scope: full`） |
| --- | --- | --- |
| 設定で許した仕事の案件の題名・状態・期限 | 入る | 入る |
| 設定で許していない案件・私生活の節の案件・機密の印か `content_handling` の印のある案件 | 件数だけ（`hidden`） | 題名も入る |
| 答えを待っている質問 | 上の決まりで見せてよい案件の分だけ。残りは件数 | 全部 |
| 今日の計画 | 件数だけ | 行の題名も入る（毎日の決まった作業は件数だけ） |

- 題名を出すのは、`.ai-plc/config.yaml` の `state_reader` に書いた所属（`share_affiliations`）か種類（`share_kinds`）の案件だけです。ここに無い値の案件と、分類の無い案件は伏せます。**節が無ければ題名は1つも出さず、件数だけを返します**（既定）
- 所属と種類は、案件の `intent.yaml` の `classification` に書いた値と比べます

  `.ai-plc/config.yaml`（いちばん上の段に書きます。`ppm:` の中ではありません）:

  ```yaml
  state_reader:
    share_affiliations: [company]
  ```

  案件の `intent.yaml`:

  ```yaml
  classification:
    affiliation: company
    kind: dev
  ```

- `share_kinds` は、所属にかかわらず種類で許すときだけ書きます。**所属か種類のどちらか一方に当たれば出ます。** たとえば `share_kinds: [dev]` と書くと、個人の所属の案件でも、種類が `dev` なら題名が出ます。「会社の開発案件だけ」のように両方で絞る書き方はありません
- Registry ビューアの分類の一覧（`classification_vocab.yaml`）で所属に付けた `confidential: true` は、ここでは見ません。出したくない所属は、`share_affiliations` に書かず、その所属の案件に使う種類も `share_kinds` に書かないでください
- 許した案件でも、次のどれかに当たれば伏せます: TODO の一覧の私生活の節に（済みの行も含めて）ある／`intent.yaml` のどこかに機密の欄（`confidentiality` など）か `extensions` の `privacy` がある／`content_handling: local-only`（中身を手元の LLM だけに扱わせる印）が付いている／親の案件が伏せる案件である（`parent_scope`・Registry・親のフォルダの中の置き場所・親の側に書かれた子の一覧のどれかで分かる親）。Registry を読めないときは、親を確かめられないので全部伏せます
- どちらの範囲でも、タスクの名前・案件のファイルの場所・本文は返しません
- 題名と質問に書かれた URL・メールアドレス・電話番号・ファイルの場所・鍵やパスワードらしい文字は「（伏せた）」に、金額は「（金額）」に置き換えます。**文字の形で見つけているので、全部は防げません。** 題名と質問には、もともと書かないでください
- 題名に書かれた会社名や人の名前は、そのまま出ます。会社の情報を渡してよくない道具には、既定の範囲も渡さないでください
- `--full` を付けるかどうかは、使う側の約束です。コマンドを動かせる道具は、どちらでも読めます

答え待ちの質問を入れる道具（`ppm-todo/waiting_question.py`）も、知らせに案件の名前を出してよいかを、この決まりで判定します。知らせは既定で切れていて、`.ai-plc/config.yaml` のいちばん上の段に次を書いたときだけ動きます（新しい質問のときに「通知に使う文」を1行出し、Mac なら通知センターにも出します。外へは送りません）。

```yaml
waiting_question:
  notify: true
```

## 出力の形（`format: 1`）

| 欄 | 中身 |
| --- | --- |
| `format` | 形の番号。欄を消すか意味を変えたときに上げます（足すだけなら上げません） |
| `date` / `generated_at` | 対象の日 / 作った時刻 |
| `scope` | `work` か `full` |
| `in_progress[]` | TODO の一覧の進行中の案件（済みの印のある行は除く）。順番は一覧のとおり |
| 　`id` / `title` | 案件の ID（無ければ null）/ 題名 |
| 　`group` / `subgroup` | `work`（仕事）か `private`（私生活。`--full` のときだけ）/ 一覧の小区分の名前（既定の名前なら `主軸`・`支援課題`。無ければ null） |
| 　`status` | 案件の `intent.yaml` の状態（`active`・`blocked`・`completed` など。決まった値でなければ null） |
| 　`deadline` | 期限（YYYY-MM-DD。無い・外したときは null） |
| 　`waiting` | この案件で答えを待っている質問の数 |
| 　`ready_tasks` | 始める時期の来たタスクの数（子の案件の分も足す）。数えられなければ null。同じ案件が2行あれば、`waiting` とこの数は両方の行に入ります |
| `waiting[]` | 答えを待っている質問。`id`（案件の無い会話では null）・`title`・`question`・`since`（`1/20 22:50` の形。年は付きません） |
| `today.state` | `ok`・`missing`（計画がまだ無い）・`unreadable` |
| `today.done` / `left` / `moved` | 計画の行のうち、終わった・残っている・繰り越しなどの扱いが決まった数 |
| `today.daily_done` / `daily_left` | 毎日の決まった作業の数 |
| `today.items[]` | `--full` のときだけ。`title`・`first`（最初の1件か）・`done`・`moved` |
| `hidden` | 伏せた進行中の案件と質問の数 |
| `problems[]` | 読めなかった所の説明。件数と種類だけで、案件の名前は書きません。空でないときは、数が欠けていることがあります |

「今日の計画」は、その日の WillDo（既定は `will_do.md`）です。カレンダーの予定は入りません（このコマンドは外のサービスに接続しません）。

## コマンドを動かせない道具から読む（MCP。`ppm_state_mcp.py`）

MCP は、AI の道具どうしをつなぐ決まった接続の形です。つなぐ道具の設定に書きます。書き方は道具ごとに違います。次は `mcpServers` の形を使う道具の例です（場所は自分の環境に合わせます）。

```json
{"mcpServers": {"ppm-state": {"command": "/path/to/python3", "args": ["/path/to/your/project/.claude/skills/ppm/ppm_state_mcp.py"]}}}
```

- 使える道具は `ppm_state` の1つだけで、引数はありません。返すのは既定の範囲（`scope: work`）だけです。`--full` の範囲は、この口からは読めません
- つなぐ道具が起動し、道具が閉じると終わります。常に動くものや、ネットワークの口は作りません。別の機械やコンテナの中の道具からは、そのままではつながりません
- `command` には、PyYAML の入った Python を絶対パスで書きます（画面のアプリから起動すると、`python3` だけでは別の Python になることがあります）。「PyYAML が無い」と返ってきたら、ここを直します
- 応える版は 2026-07-28・2025-11-25・2025-06-18・2024-11-05 です
- 案件が多いと、1回読むのに数秒かかります
- Claude Code・Codex のように、このリポジトリでコマンドを動かせる道具には要りません。上のコマンドを使います
- つないだ道具の AI には、見せてよい案件の題名が渡ります。会社の情報を渡してよくない道具にはつながないでください
