# pm-sheets｜WBS と ToDo のシートを最新にする・全シートのずれを見て一度に確定する（AIPM ライトモード・一覧のある箱）

箱の中の WBS と ToDo のシート（ライトモードは `Sheets/wbs.yaml`・`Sheets/todo.yaml`。一覧〔registers〕のある箱は一覧の `wbs.yaml`・`todo.yaml` と節目の `roadmap.yaml`）を、その Layer の backlog と成果物に合わせる操作の型です。AI-PLC の Stage（Collection〜Operation）は箱づくりを含めた外側の命令で、pm-sheets はその箱のシートに効きます。ToDo を1件ずつ扱うのは pm-todo。

**依頼文の例**：「この案件のシートを最新にして」「WBS が空のままなので埋めて」「シートと backlog がずれていないか見て」「全部のシートでどこが遅れているか見せて」「打合せの前に全部のシートを最新にして」「この成果の行を取りやめにして」

**いつ使うか**

- 既に進んだ Layer のシートが空・古い（分解のときに WBS の行を作らなかった Layer。行を作る手順が入る前に作った Layer など）
- 会議や連絡で、人がやることが後から増えた
- 何日も続く案件の定期の見直し（運用タスク「シートの見直し」から呼ぶ）
- タスクの完了（04-operation Phase 7）と Inception の終わりには、Stage の手順が `sheets.sweep` を自動で回す（状態だけの更新を書き、残ったずれを案として出すだけ。下の「タスクの完了と Inception の終わりの見回り」）。出た案を書くのがこの操作の refresh・batch
- 新しい Layer の分解のときに行を作るのは、この操作ではなく Stage の手順（aipm-guided SKILL.md の「AIPM ライトモード」の節の「WBS の行と wbs_id」。下の `wbs.add` を使う）

## 1. コアロジック（何を案に出し、何を出さないか）

### 使える Layer（最初に確かめる）

- AIPM ライトモード（aipm-light）の Layer、2つのシートを足した aipm の Layer（`Sheets/light_sheets.yaml` がある）、一覧（registers）のある aipm の Layer
- 一覧のある箱では、WBS・ToDo をライトモードと同じ行の形で扱い、加えて節目（`roadmap.yaml`）と WBS の行の組を合わせる（下の「節目の組」）。`wbs.add`・`wbs.move` はライトのシートだけで、一覧のある箱では止まる（WBS の行は refresh で足す）
- 版を持てる保存済み（archive 済み）の箱では refresh は止まる（`held`。redit の変更案から書く）。status は読めるので使える
- 中身が手元の LLM 限定の Layer（`intent.yaml` に `content_handling: local-only`。親の案件にある・親を確かめられないときも同じ）では、成果物・シート・メモの中身を読む・出す操作が `held` で止まる。`allow_sensitive` でも通らない
  - 止まる: 入力の束（packet・check-draft）、確定を取る refresh、batch、`stakeholder.list`、`question.material`・`mvp.material`、`capture.context`（会議のメモ）、文書と一覧の変更案（package.py の plan・draft・change・change-list・redit・redit-list・redit-extract）。一括の埋め戻しと、関係者を案件をまたいで集める操作は、その Layer を飛ばす
  - 続ける: status・overview・sweep と状態だけの更新（成果物のファイルがあるかだけを見る。中身は読まない）。sweep は案の入口を出さず「本人が手元で直す」と返す。1件ずつの操作（`todo.add` など）と、行を並べるだけの `issue.map`・`today.pick`・`todo.overdue` も続ける。これらに出るのは backlog のタスクの名前とシートの行の題名なので、限定の案件ではそこにも中身を書かない
  - 道具では止めない: 箱の保存（`archive`）・確定版の Stock への反映（`apply --push`）・出典の写し（`snapshot-sources`）。どれも文書の写しを Layer の中か保存先の Stock に作るので、限定の案件で使うかは本人が決め、頼まれていなければ AI から実行しない
- 私的・機密に当たる Layer（名前・フォルダのパス・Goal に、下の語がある。親の Layer が当たる SubLayer も）は、`held` で止まり何も読まない。普通の仕事でも、語が当たれば止まる（「取引先との面談の準備」など）。
  - 止まる主な語: 「家計」「保険」「確定申告」「キャリア」「転職」「人事」「給与」「報酬」「経費」「精算」「健康」「医療」「子ども」「口座」「請求書」「個人情報」「経営」「面談」「契約書」「投資」「買い物」「finance」「tax」「career」「personal」「bank」「NDA」（全部は `backfill_light.py` の `SENSITIVE`）
  - 止まったときは本人がその Layer を名指しで頼んだときだけ、入力に `allow_sensitive: true` を書いて呼ぶ。その Layer の中身（入力の束・案・差分）は、その Layer の中と本人との会話にだけ置き、別の Layer の文書へ書き写さない
- `classification.affiliation: private` だけの Layer（上の語に当たらない）では、見回りと状態だけの更新を続ける。Layer の中のシートに状態を書くだけで、外へ出さないため。名前と連絡の取り方を返す `stakeholder.list` は止まる（`ops/stakeholder.md`）

### 動き

| 動き | 何をするか | 書くか |
| --- | --- | --- |
| status | 今のずれを一覧にする: 行を持たない成果物のタスク、指す行が無い wbs_id、完了したのに成果物が行の証拠に付いていないタスク、source のタスクが完了したのに開いたままの ToDo、（一覧のある箱）節目と WBS の行の組の食い違い | 書かない |
| overview | 8つのシート（WBS・ToDo・節目・仮説・論点・質問票・試作・ステークホルダー）のずれを1回で一覧にする。今ある読み取りの操作を呼んで並べるだけ（下の「全シートのずれの一覧」） | 書かない |
| refresh | 案（AI が書いた WBS と ToDo の行）と今のシート・backlog を比べ、差分を出す。本人が差分を確定したら書く | 確定の後（状態だけの更新は確定なしで書ける。下の「状態だけの更新」） |
| batch | 全シートの差分の案（1つの YAML に、今ある書き込みの操作を順に並べたもの）をまとめて試し、1つの確定の質問にする。確定の後に同じ順で各操作を書く（下の「全シートの差分をまとめて確定する」） | 確定の後（各操作が書く） |
| sweep | タスクの完了（04-operation Phase 7）と Inception の終わりに自動で回す見回り。状態だけの更新を書き、その後の overview を返し、残ったずれは案として出すだけ（下の「タスクの完了と Inception の終わりの見回り」） | 状態だけの更新だけ確定なしで書く。ほかは書かない |
| wbs.add | WBS の行を足し、指したタスクに wbs_id を書く（分解のとき・1行だけ足すとき） | 確定の後 |
| wbs.move | WBS の行の状態を変える（draft ⇄ planned、draft・planned → cancelled だけ） | 確定の後 |

### refresh が書くもの・書かないもの

| 書く | 書かない |
| --- | --- |
| 行を持たない成果物のタスクの WBS の行（`draft` か `planned`） | 既にある行の書き換え・削除（deliverable・owner・期限などは変えない） |
| そのタスクの `wbs_id`（backlog に1行足すだけ） | 既に付いている wbs_id（`none` を含む）の変更 |
| 完了したタスクの成果物を、行の証拠に足す（wbs-candidate）。同じ行のタスクが全部完了なら受け入れの候補（pending_acceptance）にする | `accepted`・`partially_accepted`（受け入れは人） |
| 人がやることの ToDo の行（同じ題名の行か、同じタスクに由来する開いた行が既にあれば足さない。同じタスクにもう1件足したいときは pm-todo） | AI が成果物を作る作業（backlog の Task に残す） |
| `done_when: task_completed` の ToDo で、source のタスクが全部完了している行を done にする | `owner_action`・`external_event` の ToDo を done にすること（人が済ませたか・相手から届いたかを AI は決めない） |
| （一覧のある箱）案の `milestones` に書いた組: WBS の行の `milestone_id` と、その節目の `wbs_ids`。行が別の節目の `wbs_ids` に載っていれば、そこから外す | 節目の行の追加・削除、`milestone`・`period`・`status` の書き換え（計画と redit で扱う）。今ある行だけを組にする（この案で足す行は、書いた後にもう一度 refresh で組にする） |

### 案を書くときの決まり

- 案は `references/sheets-refresh-prompt.md` に従って書く（自分で書いても、Subagent に書かせてもよい）
- **WBS:** 成果のまとまり1つに1行。management・coordination、成果物の無いタスク、運用タスクは行にしない。`from_tasks` にその行を指すタスクを書く
- **ToDo:** 人が自分で手を動かすもの（送る・決める・会う・確かめて承認する・申請する・人に頼む）だけ。backlog のタスクに由来するなら `from_task`、会議や連絡に由来するなら `source` に出どころを言葉で書く
- **owner と期限は推測しない:** owner は元のタスク（`from_task`・`from_tasks`）の owner か `[unknown]`。期限は元のタスクに同じ期限が書いてあるときだけ。合わない案は道具が止める。会議などから来た ToDo の owner・期限は `[unknown]`・空で足し、本人に確かめてから pm-todo で埋める
- **行にできるタスクだけを指す:** `from_tasks` に書けるのは、成果物（output）があり、management・coordination・運用タスク・cancelled でないタスクだけ
- **既にある成果の行:** 既存の行と同じ `deliverable` を書くと、新しい行は作らず、`from_tasks` のタスクがその行につながる。その行が cancelled・受け入れの候補・受け入れ済みのときと、`from_tasks` の一部が別の成果の行に付いているときは、つながずに `skipped` に理由が出る（付いた wbs_id は後から変えられないため、違う行へは黙ってつながない）
- **WBS の行には `from_tasks` が要る**（指すタスクの無い行には証拠が付かない）。ToDo は `from_task` か `source` の片方だけを書く
- 鍵・トークン・パスワード・口座番号は行に書かない

### 節目の組（一覧のある箱だけ）

- WBS の行の `milestone_id` と roadmap の節目の `wbs_ids` は、両側で一致していなければならない（一覧の検査 `E_REGISTERS` が見る）。status の `milestone_pairs_out_of_sync` に、片側にしか無い組・指す先が無い組・別の節目を指している組が出る
- 案に書くのは、どの成果（WBS の行）をどの節目にそろえるかの組だけ（`milestones: [{wbs_id: W1, milestone_id: MS1}]`）。どちらが正しいかは計画の中身なので、AI は推測で選ばず、本人の言葉か計画の文書（ロードマップ・定例の記録など）にあるものだけを書く。分からない組は書かずに `notes` に残し、確定の質問で本人に聞く
- 組は本人の確定の後に書く。状態だけの更新（`state_only`）には入れられない（入れると止まる）
- 行がほかの節目の `wbs_ids` にも載っているときは、書くとそこから外れる（試した結果の `removed_from` に出る）。行の `milestone_id` を変えるとき（`milestone_id_before` が空でない）は、確定の質問でそのことを本人に伝える

### 状態だけの更新（1件ずつの確定なしで書ける範囲）

- **ねらい:** 状態だけの更新まで1件ずつの確定で止めると、シートが実際の進みに遅れるため、済みと日付・証拠だけは確定なしで書く
- **範囲の内（確定なしで書く。2種だけ）:**
  1. **ToDo を done にして日付を書く:** ① `done_when: task_completed` の開いた ToDo で、source のタスクが全部 completed、かつそのタスクの成果物（output）が全部 Layer の中にあるもの（証拠の成果物）／② 本人が「済んだ」と言った開いた ToDo（本人の言葉。原文と言った日を入力の `owner_done` に書く。`owner_action`・`external_event` の ToDo を done にできるのはこの②だけ。回答・選択だけで終わる行は、本人がその会話で質問に答えたことを「済んだ」と扱い、原文は「質問『…』に『…』と回答」と質問文と選んだ言葉を変えずに書く。送る・作る・返事を待つなどの動作が残る行と、AI が自動で選んだ回答は含めない）。status を `done`、`updated_on` をその日（①は書いた日、②は本人が言った日）にし、note の末尾に出どころを1文足す
  2. **WBS の行に証拠の成果物を足す:** 完了したタスクの成果物が Layer の中にあり、まだ行の証拠に無いもの（wbs-candidate。04-operation Phase 6 と同じ処理）。同じ行のタスクが全部完了なら、行は受け入れの候補（`pending_acceptance`）になる（Phase 6 と同じ。accepted にするのは人）
- **範囲の外（今までどおり本人の確定が要る）:** 新しい行（WBS・ToDo）・タスクへの wbs_id・owner・期限・`accepted`・行の削除や取りやめ・deliverable などの書き換え。状態だけの入力（`state_only: true`）にこれらの案（`wbs`・`todo`）を混ぜると、何も書かずに止まる（`held`）。確定を取って普段の refresh で書く
- **証拠が無いものは書かない:** 成果物が Layer に無いタスクに由来する ToDo は飛ばし、理由を `skipped` に出す。本人の言葉の無い `owner_action`・`external_event` の ToDo は案に出さない。AI の見立てや会話の要約は「本人の言葉」にしない（原文だけ）
- **手で書いたコメントと書式は消さない:** シートを書き直すと、手で書いたコメントが消えるか、手で整えた書式が変わるときは、書かずに止まる（`held`。理由は sweep の `line` にも出る）。道具が書いたままのシートは、今までどおり書く。確定を取る refresh と、1件ずつの操作では、失われるものを結果の `format_lost`（ファイルと「コメント」か「書式」）に出すので、確定の質問に添える。タスクの完了（04-operation Phase 6）で直接呼ぶ `package.py wbs-candidate` は、コメントのある `wbs.yaml` には書かずに理由を返し、書式だけなら書き直す
- **保存済みの箱には書かない:** 保存済み（archive 済み）の箱は、版を持てない古い形（nested_v1 など）でも止まる。先に migrate-sheets で sheets_v1 へ移すよう案内する。箱の保存の記録（manifest.yaml）を読めず、保存済みかどうかが分からないときも止まる（ほかの書き込みの操作も同じ）
- **成果物のパスが Layer の外のタスク:** 絶対パス・`..`・リンクの output は証拠にせず、そのタスクだけを `evidence_skipped` に出して、ほかのタスクは続ける
- **案件ごとの Sheets の決まりが先:** 案件に Sheets の書き方の決まり（例「Sheets は決まった手順以外で書かない」）があれば、範囲の内の更新でも書かずに止まり（`held`）、見つけた決まりの文と置き場を返す。タスクの完了で直接呼ぶ `package.py wbs-candidate` も同じ決まりを見て、証拠も受け入れの候補の印も書かずに理由（`reason`）と `sheets_rules` を返す。その案件はその決まりの手順で書く。ほかの案件の決まりは本人の承認なしに変えない。決まりを探す場所と探し方:
  - backlog の一番上の `sheets_rules`（文の一覧）。空でなければ決まりとして扱う。`sheets_rules: []` は「この案件に Sheets の決まりは無い」と本人が確かめた印で、下の探し方を使わない（書くのは本人の確定の後だけ。AI の判断で書かない）
  - `sheets_rules` が無ければ、backlog の `decisions`・intent の `constraints`・まだ終わっていないタスク（completed・cancelled・retired_at のあるものを除く）の `guardrails` の文から探す。終わったタスクの guardrails はそのタスクの作業中の制限のことが多いので止める根拠にせず、結果の `sheets_rules_reference` に参考として出す（案件の決まりなら、まだ開いているタスクか decisions にも同じ文があるのがふつう）。シートを指す語（Sheets・シート・一覧（registers）・registers・wbs.yaml・todo.yaml・WBS・ToDo。スプレッドシートと、ただの「一覧」は数えない）を対象にして書き方を絞る言い方（「Sheets は〜以外で書かない」「Sheets に書かない」「Sheets を直接編集しない」「Sheets は redit でのみ更新する」「Sheets は AI が書かない」など）がある文を決まりとみなす。別の案件の scope_id や「ほかの案件」を含む文は、その案件の話として数えない。backlog の `sheets_rules` が文の一覧でない（null・文字など）ときは、状態だけの更新は止まり、普段の refresh は結果に `sheets_rules_error` を添えて続ける。言い方の違いで見落とすことがあるので、決まりを持つ案件は `sheets_rules` に書いておくのが確か
  - 見つけた決まりは、普段の（確定を取る）refresh の試した結果にも `sheets_rules` として出す。確定の質問に添えて、本人が決まりと照らして判断できるようにする
- **一覧（registers）つきの箱でも同じ:** この範囲・条件・決まりの優先は、シートの種類によらない。一覧つきの箱の refresh でも、ToDo と WBS の行には同じ範囲で効く（節目の組は範囲の外）
- **自動で回すとき:** 自動完走（RUL_plc_session §10）や無人の実行でも、状態だけの更新は書いてよい（Layer の中のシートだけで、範囲の内に限る）。本人の言葉（②）は、本人がその場で言ったときだけ使う

### 全シートのずれの一覧（overview）

- 何を見るか: シートごとに、今ある読み取りの操作の結果をそのまま並べる（作り直さない）。どれも読むだけ

| シート | 呼ぶ操作 | 出すずれ（`drift`） |
| --- | --- | --- |
| WBS | `sheets.status` | 行を持たない成果物のタスク・指す行が無い wbs_id・証拠が付いていない完了タスク |
| ToDo | `sheets.status`・`todo.overdue` | source のタスクが完了した開いた ToDo・期限を過ぎた ToDo |
| 節目 | `sheets.status` | 節目と WBS の行の組の食い違い |
| 仮説 | `mvp.coverage`（試作のシートが無い箱は `question.coverage`） | 質問でも試作でも確かめていない仮説（状態ごとの件数も） |
| 論点 | `issue.map` | 期限を過ぎて開いたままの論点（開いた件数・解決の割合も） |
| 質問票 | `question.coverage` | 仮説につながらない質問・質問の無い仮説・食い違い・本人がまだ決めていない質問 |
| 試作 | `mvp.coverage` | 仮説につながらない試作・試作の無い仮説・確かめていない仮説・食い違い |
| ステークホルダー | `stakeholder.list` | 件数だけ（名前・連絡先はここに出さない。会議の記録に出た新しい人は、候補を本人に見せてから /pm-stakeholder で足す） |

- 返るもの: `sheets`（上の順の8つ。各シートの `state` は `drift`・`in_sync`・`none`〔この箱にそのシートが無い。古い版の箱やライトモード〕・`held`〔読めない。理由つき〕・`not_checked`〔仮説だけ。質問票も試作のシートも無いか読めず、確かめていない仮説を数えられない〕、`counts`、`drift`、ずれがあれば直す入口の `next`）、`drifted`・`held`・`none`・`not_checked`・`in_sync`（全部のシートが `in_sync` か `none` のとき true）、`meetings`
- 確かめていない仮説（`hypotheses_unchecked`）は、仮説と試作の両方の `drift` に出る（同じものを2か所で数えている）。論点の期限切れと仮説の状態ごとの件数だけは、overview が `issue.map` の結果とシートから数える（既存の操作に無い値のため）
- 会議の記録（`Documents/meetings`）: 中身は読まず、場所と日付（名前の日付、無ければファイルの日時）だけを出す。シートのファイルが最後に変わった日と同じ日か、それより後の記録は `after_last_sheet_change` に出る（ファイルの日時は戻したり写したりすると変わるので目安）。会議の記録はシートではないので、読めなくても（`meetings` の `state: held`）全体の `held`・`in_sync` には数えない。記録からの差分の案は、下の batch で作る
- シートが無い・読めないシートがあっても止まらず、ほかのシートは続けて見る。私的・機密の Layer は status と同じく `held` で止まり、何も読まない（本人が名指しで頼んだときだけ `allow_sensitive: true`。呼ぶ操作にも同じ許しを渡す）
- 保存済み（archive 済み）の箱でも読める。版を持つ保存済みの箱で final の検証が落ちているときは（保存した後にシートを手で直した・検査の決まりが後から厳しくなった）、上に `final`（`pass`・`errors`・`note`）が出る。redit で書く一覧（論点・仮説・ToDo・WBS・節目）のうち、エラーが指すシートの `next` は「redit では直せない。扱いは本人が決める（手で直すなら、直したことを Layer の記録に残し、final が通るのを確かめる）」になり、そのシートに `final_errors` が付く。ほかのずれた一覧の `next` には「final を先に直すまで redit では書けない」が付く。横に添えたシート（質問票・試作・ステークホルダー）は redit を通らないので変わらない。final を実行できないとき（例外）は `final.pass` が null で、note に理由が出る。sweep の1行にも final が落ちていることが出る（redit_apply は書く前に final の合格を求める）。読むだけなのは変わらない

### タスクの完了と Inception の終わりの見回り（sweep）

- **ねらい:** タスクの完了や Inception のたびに、確定の要らない範囲だけを自動で進め、残りのずれを見える所に出す
- **いつ:** 04-operation Phase 7 のチェックリストの後の「シートの見回り」と、02-inception Phase 6 の完了報告の前（Re-Inception も）。呼ぶのは Stage の手順で、本人に頼まれなくても回す
- **何をするか（1回の呼び出しで）:** ① 状態だけの更新（上の「状態だけの更新」の範囲の内。`state_only: true` の refresh をそのまま呼ぶ。本人の言葉〔`owner_done`〕は使わない）を書く ② その後のシートで overview を作る ③ overview のずれから、①で片づいた分を除いたものを `proposals`（シートごとの件数と直す入口）にする。WBS の新しい行・wbs_id・owner・期限・受け入れ・節目の組と、仮説・論点・質問票・試作・ステークホルダーは、どれも案として出すだけで書かない
- **質問を足さない:** proposals について質問UIで聞かない。完了報告に `line`（1行の要約）を出し、直すなら `/pm-sheets` で差分の案を1つにまとめ（`sheets.batch`、WBS・ToDo だけなら確定ありの refresh）、本人の確定の後に書く、と添えるだけ。本人が今やると言ったときに batch の手順へ進む
- **止まるとき（今の各操作と同じ）:** 私的・機密の Layer は何も読まずに止まる（本人が名指しで頼んだときだけ `allow_sensitive: true`）。案件に Sheets の決まりがあれば①は書かずに止まり、②③は出す（`sheets_rules` と、直す入口として「その決まりの手順」を返す）。保存済みの箱でも①は止まり（版を持てる箱は redit、持てない箱は migrate-sheets の後に扱う）、②③は出す。書き直すとコメントか書式が失われるシートでも①は止まる。前の refresh の試しの控えが残っていれば何もせずに止まる。①が例外で止まっても②③は続ける（`state_update.state: error`）
- **範囲の内かは返却で決める:** 状態だけの更新で閉じるのは、返却の `state_update.todo_close` に出た ToDo だけ。`done_when: task_completed` でも、source が Task の ID だけでない行（「T003 と見直し」など）は閉じず、案（`proposals`）にも出ないことがある。`todo_close` に出なかった行は、範囲の外として本人に確かめる。ただし `state_update.skipped` に出た行（成果物が Layer に無いなど。行は題名〔`todo`〕で出る）は聞かずに理由を完了報告に出す（`line` にも出る）。成果物のファイルが Layer に無い・Layer の外にある完了タスクは、`line` に「証拠を付けられなかったタスク」として出る（「ずれなし」とは言わない）
- **シートの無い Layer:** AIPM（一覧〔registers〕つき）も AIPM ライトモードも選んでいない Layer では、`route: none` と1行（`シートの見回り: シートなし→スキップ`）だけを返す
- **自動完走中（RUL_plc_session §10。明示 force の §10.1 も同じ）:** ①と②③までは同じに回す。proposals があれば、返却の `hold_log`（「保留: シートの案（…）」）を backlog の refactoring_log に1行残して先へ進む（案は書かない）

### 全シートの差分をまとめて確定する（batch）

- **何をするか:** overview で見つけたずれと、backlog・成果物・会議の記録から、全シートの差分の案を1つの YAML（`steps`）に書く。batch はシートを自分では書かない。各手順は今ある書き込みの操作（`sheets.refresh`・`hypothesis.*`・`issue.*`・`question.*`・`mvp.*`・`stakeholder.*`・`todo.*`）で、その操作が受け取る入力をそのまま書く。新しい書き込み口は無いので、各 pm- の決まり（本人の回答の受け取りが要る欄・推測しない欄・保存済みの箱での禁止）がそのまま効く
- **順番:** WBS・ToDo・節目（`sheets.refresh`、1回だけ）→ 仮説 → 論点 → 質問票 → 試作 → ステークホルダー → ToDo（pm-todo の操作）。違う順で書いても、この順に並べ替えて試す（結果の `reordered` に出る）。`wbs.add`・`wbs.move` は使えない（WBS の行は `sheets.refresh` の `wbs` に書く）
- **試す:** 各手順の操作を `--apply` なしで呼び、結果を1つに並べる（`steps` の各 `state`: `ready`＝書ける／`empty`＝書くものが無い〔refresh だけ〕／`problems`＝書くとシートの検査に新しい問題が出る／`held`＝その操作が止めた。理由は `result`／`conflict`＝2つ以上の手順が同じ既存の行を触る〔例: refresh が閉じる ToDo を todo.move でも動かす〕。書くと後の手順が前の手順を上書きするので、1つの手順にまとめる。試作と仮説の対応を変える手順〔mvp.link・mvp.skip・hypothesis_ids を書く mvp.update と mvp.add〕は、1つの batch に1つだけ。mvp.move も、この対応を変える手順と同じ batch には入れない〔mvp.link は捨てた試作を見直さないので、先に試作を捨てる・戻すと link の結果が変わる。mvp.move どうしは、違う試作なら一緒に書ける〕。同じ名前の人を足す・その名前に直す stakeholder の手順も conflict になる〔書くと後の手順が同じ人の検査で止まる。どの手順にも `allow_same_name: true` があれば別の人として通す〕）。Layer は変わらない。ある手順を試した後にシートか backlog が元に戻っていなければ（他の人が同時に変えた・操作が戻せなかった）、残りは試さずに `layer_changed: true` で止まる。全体の `digest` は、手順・各手順の試した結果・シートと backlog の中身に加えて、手順の入力が指すファイル（`confirmed_ref`・`evidence_refs`）、`materials`、本人の回答の記録（`Context/todo_confirmations.yaml`・`question_confirmations.yaml`・`mvp_confirmations.yaml`）の中身から作る
- **手順どうしは独立に試す:** 各手順は今の Layer に対して試すので、前の手順が足す行の id を後の手順で指すことはできない（試すと「無い」で止まる）。そういう組は、前の手順を書いた後に次の batch で扱う。同じシートに行を足す手順が2つあると、試した結果の新しい id と書いたときの id がずれることがある（確定の質問では id ではなく中身を見せる）
- **確定の質問:** 試した結果を1つの質問にまとめる。`ready` の手順ごとに、どのシートに何を足す・変えるか（refresh は「人が決めること」と同じ項目）と、手順の `why`（出どころ）を入れる。`held`・`problems`・`conflict` の手順が1つでもあれば書けないので、直すか外してから試し直す
- **書く:** 入力に `digest` を足して `--apply`。もう一度全部を試し、digest が合えば（試した後にシートも backlog も変わっていなければ）、同じ順で各操作を `--apply` で呼ぶ。refresh には試したときの refresh の digest を渡す。途中の手順が書かずに止まったら、残りは書かずに、書いた分（`written`）・残り（`remaining`）・止まった理由（`stopped_at`）を返す。書いた分は戻さない（各操作が書いた記録は今までどおり残る）。止まった手順が例外を出したとき（`stopped_at.raised: true`）は、その手順が途中まで書いたことがあるので、sheets.status と各操作の記録で確かめてから続ける。書くものが1つも無かったときは `applied: false`。書き始める前に `Context/pm_sheets/batch_<日時>.yaml`（`batch_record`）を作り、手順・digest・`materials`・書いた分・残りを1手順ごとに書き直す（`state`: writing → done か stopped。stopped は `stopped_at` も）。途中で会話が切れても、どこまで書いたかはこのファイルで分かる。残りは理由を直してから、残りの手順だけで試し直して確定を取る
- **会議の記録:** 案を書くときに読んだ会議の記録や文書は、Layer の中のパスを `materials` に書く。結果にはパスだけが出て、中身は出ない。手順の出どころは `why` に言葉で書く。会議の記録の中身を Layer の外へ写さない
- **保存済み（archive 済み）の箱:** シートは書かず、redit の入力を作るところで止まる。足す行（論点・仮説・ToDo・WBS の行）、ToDo の wbs_id、節目の組、WBS の行の証拠（`evidence_refs` の append）を redit の入力にまとめ、redit にできない手順は `not_converted` に理由と一緒に出す（backlog のタスクの wbs_id、質問票・試作・ステークホルダー、答えや判定の案など）。`sheets.refresh` の手順は、保存されていない箱と同じ差分（refresh が書くはずのもの）を計算してから変換する: 足す行は差分の `wbs_add`・`todo_add` だけ（既にある行と同じ成果の行は足さず、`not_converted` に「既存の行 W<n> につなぐ案」〔`part: wbs_attach`〕と出す）。証拠は backlog で既にその行を指すタスクの分だけ append にし、この案でつなぐタスクの証拠は `part: evidence` で後に回す。ToDo を閉じる案（`part: todo_close`。/pm-todo の todo.move で1件ずつ）・本人が済んだと言った ToDo（`owner_done`）・受け入れの候補にする行（`candidate`。status は redit で書かない）・refresh が書かない案（`skipped`）も、id を添えて `not_converted` に出す（黙って落とさない）。節目の組は、WBS の行が既に同じ節目を指していれば節目の `wbs_ids` の append だけにする。行が別の節目を指している・別の節目の `wbs_ids` にも載っている組は、redit で外せないので `not_converted` に出す。状態だけの更新（`state_only: true`）も同じ変換で、案件の Sheets の決まりがあれば止まる（`part: sheets_rules`）。保存済みの箱でもそのまま使える操作（`todo.move`・`issue.resolve`・`issue.close`・`question.decide`・`question.skip`・`mvp.move`・`mvp.skip`）も、この束ねでは書かず、各 pm- で1件ずつ呼ぶように出す。各手順の入力は、その操作と同じ鍵の検査を先に通す（合わない手順は `not_converted`）。足す行（WBS・ToDo・論点）の owner・期限は redit の入力に入れない（`[unknown]`・空で足し、本人に確かめた後に redit の fill で埋める）。試すと redit の入力と、redit 自身の試しの結果（`redit_check`。提案になる数と `held` の理由）と `ready`・`digest` が返る。`redit_check` がエラー（例: 保存済みだが版が無い箱。本人の承認の後に `package.py register` で版を作る）か `held` があれば `ready: false` で、`--apply` しても何も書かない。箱の final の検証が落ちているときも `ready: false` で、`final`（`pass`・`errors`）と、先頭のエラーと直し方（redit では直せない。扱いは本人が決める）を `note` に出す（redit_apply は書く前に final の合格を求めるので、本人が判定した後に止まる案を作らない）。`ready: true` のとき、確定の後に入力へ `digest` を足して `--apply` すると、redit の入力のファイル（`Context/pm_ops/redit_sheets_<日時>.yaml`）だけを書く。その後は redit の手順（redit → redit-list → 本人の返事を redit-judge → redit-apply）で書く
- **使える Layer:** status・refresh と同じ。AIPM ライトモードの箱では、`sheets.refresh`・`todo.*`・`stakeholder.*` の手順だけが書ける（ほかは `held`）。私的・機密の Layer は止まる（本人が名指ししたときだけ、一番上に `allow_sensitive: true`。refresh の手順に渡す）

### 人が決めること

- 差分を書いてよいか（確定。状態だけの更新を除く。batch は全手順で1回の確定）。確定の質問には、足す行の deliverable と、どのタスクを指すか、足す ToDo の題名、閉じる ToDo、（一覧のある箱）そろえる節目の組を入れる（質問文だけで判断できるように）
- 受け入れの候補になった行を accepted にするか
- owner・期限が `[unknown]`・空の行を埋めるか

## 2. ストレージ操作（どのコマンドで何を読み書きするか）

どのコマンドも `python3 .claude/skills/aipm-guided/package.py op --layer <Layer> --name <op> [--input <Layer の中の YAML>] [--apply]`。入力の YAML は Layer の中に置く（例 `Context/pm_ops/sheets_<日付>.yaml`）。

### status

```bash
python3 .claude/skills/aipm-guided/package.py op --layer <Layer> --name sheets.status
```

- 読むもの: `Sheets/wbs.yaml`・`Sheets/todo.yaml`（一覧のある箱は一覧の `wbs.yaml`・`todo.yaml`・`roadmap.yaml`）・`backlog.yaml`・`intent.yaml`。書くものは無い
- 返るもの: `tasks_without_wbs`・`wbs_id_without_row`・`completed_without_evidence`・`todo_closable`・`in_sync`。一覧のある箱では `roadmap_rows`・`milestone_pairs_out_of_sync`（`wbs_id`・`milestone_id`・`problem`）も
- 期限を過ぎた ToDo は `sheets.overview` か `todo.overdue` で見る

### overview

```bash
python3 .claude/skills/aipm-guided/package.py op --layer <Layer> --name sheets.overview [--input <Layer の中の YAML>]
```

- 入力（任意）: `today: YYYY-MM-DD`（期限を比べる日。省くと今日）・`allow_sensitive: true`（本人が名指ししたときだけ）。ほかの鍵は止まる
- 読むもの: その箱のシート（無いものは `none`）・`backlog.yaml`・`intent.yaml`・`Documents/meetings` のファイルの名前と日時。書くものは無い
- 返るもの: 上の「全シートのずれの一覧」。ずれのあるシートは `next` の入口（`/pm-sheets` の refresh・`/pm-todo`・`/pm-issue` など）で直す

### refresh

1. **材料を集める:** `python3 .claude/skills/aipm-guided/backfill_light.py packet --layer <Layer>`（私的・機密の Layer は本人が選んだときだけ `--allow-sensitive`）。Layer の中の `Context/aipm_light_backfill/packet.json` に、Goal・タスクの一覧・Documents の先頭の抜粋が入る
2. **案を書く:** `references/sheets-refresh-prompt.md` に従い、`wbs`・`todo`（一覧のある箱は `milestones` も）の案を Layer の中の YAML に書く。会議や連絡で増えた人の ToDo は、本人の言葉やその記録から足す
3. **試す:** `--name sheets.refresh --input <案の YAML>`（`--apply` なし）。返却の `diff`（`wbs_add`・`wbs_attach`・`task_wbs`・`todo_add`・`todo_close`・`evidence_tasks`・`skipped`。一覧のある箱は `milestone_pairs` も）と `digest`、`new_problems`（書いた場合にシートの検査へ新しく出る問題。空でなければ案を直す）を見る。Layer は変わらない（一覧のある箱は、ほかの pm- の操作と同じくその場で書いて検査し、元のバイトと日時に戻す。試す間だけ、書く前の中身を `Context/pm_sheets/_trial_<時刻>/` に控え、終われば消す。試しが途中で止まってこのフォルダが残っていると、status・refresh は `held` で止まる。控えの `<名前>.before` と今のファイルを比べ、戻すかを本人が決めてから、フォルダを片づけて呼び直す）。`new_problems` は、2つのシートを足した aipm の Layer と、`allow_sensitive` で呼んだ AIPM ライトモードの Layer では返らない（検査は書いた後に行い、問題があれば書いた分を戻す）
4. **本人に見せて確定を取る:** 差分を質問UIで見せる（上の「人が決めること」）。確定の言葉は Layer の Context に残す
5. **書く:** 案の YAML に `digest: <試したときの digest>` を足し、同じコマンドに `--apply`。試した後にシートか backlog が変わっていると digest が合わず、書かずに止まる（差分を見せ直す）
6. **結果:** 書く前のファイル（WBS・ToDo・backlog。一覧のある箱は roadmap も）は `Context/pm_sheets/<日時>/before/` に、書いた差分は同じフォルダの `applied.yaml` に残る。途中で失敗したら、この実行が書いたままのファイルだけを書く前に戻す（他の人が触ったファイルは戻さずに止まり、名前を返す）。返却の `acceptance_candidates` は完了報告で「accepted の候補」として出す

### refresh（状態だけの更新）

```yaml
# Context/pm_ops/sheets_state_<日付>.yaml
state_only: true
owner_done:                 # 任意。本人が「済んだ」と言った ToDo だけ
  - id: D3
    quote: "見積はもう送りました"   # 本人の言葉の原文（要約しない）
    said_on: 2026-12-07           # 本人が言った日（省くと今日）。今日より後は止まる
```

1. `--name sheets.refresh --input <この YAML>` で試す（`--apply` なし。省いてもよい）。返却の `diff` は `todo_close`（成果物が証拠の ToDo）・`todo_done_by_owner`（本人の言葉の ToDo）・`evidence_tasks`（行に証拠を足すタスク）と `skipped`
2. 同じ入力に `--apply`。digest は要らない（本人の確定を取らない範囲のため）。書く前の検査・途中で失敗したときの戻し・`Context/pm_sheets/<日時>/` の記録（`applied.yaml` の `mode: state_only` と、本人の言葉の原文）は普段の refresh と同じ
3. 止まるとき: 案件に Sheets の決まりがある（返却の `sheets_rules` に文と置き場）／入力に `wbs`・`todo`・`milestones` の案がある（範囲の外）／`owner_done` の id が無い・開いていない・原文が空。どれも何も書かない
4. 書いたことは完了報告か会話で本人に1行で伝える（何を done にし、どの行に証拠を足したか）

### batch

```yaml
# Context/pm_ops/sheets_batch_<日付>.yaml
materials: [Documents/meetings/2026-12-05_定例.md]   # 任意。案を書くときに読んだ記録（パスだけが結果に出る）
source: {kind: meeting, ref: Documents/meetings/2026-12-05_定例.md}   # 任意。保存済みの箱で redit の入力の出どころにする（省くと conversation）
steps:
  - op: sheets.refresh
    input: {wbs: [...], todo: [...], milestones: [...]}   # refresh の案と同じ形（digest は書かない）
  - op: hypothesis.add
    input: {kind: problem, claim: "[hypothesis] ..."}
    why: 12/5 の定例で出た見立て                         # 任意。出どころを言葉で
  - op: issue.add
    input: {question: "..."}
  - op: todo.add
    input: {title: "...", done_when: owner_action}       # owner・期限は書かない（本人に確かめてから pm-todo）
```

1. 試す: `--name sheets.batch --input <この YAML>`（`--apply` なし）。返却の `steps`（手順ごとの `state` と、その操作の試した結果 `result`。`conflict` の手順は同じ行を触る相手も）・`stopped`（止まった手順の番号）・`ready`・`digest` を見る。案件に Sheets の決まりがあれば `sheets_rules` にも出る（確定の質問に添える）
2. 本人に1つの質問で確定を取る（上の「確定の質問」）。確定の言葉は Layer の Context に残す
3. 書く: 入力に `digest: <試したときの digest>` を足し、同じコマンドに `--apply`。返却の `written`（書いた手順と各操作の結果の要点）・`remaining`・`stopped_at`・`batch_record`（この batch の記録のパス）。全部書けたら `remaining: []`
4. 入力の一番上の鍵は `steps`・`digest`・`allow_sensitive`・`materials`・`source`・`notes` だけ。各手順の鍵は `op`・`input`・`why` だけで、`digest`・`allow_sensitive` は手順の中に書かない（止まる）
5. 保存済みの箱: 試すと `saved: true` と `redit_input`・`not_converted`・`redit_check`・`ready`・`digest` が返る。`ready: false`（final の検証が落ちている・redit_check のエラー・held。理由は `note`）なら書けない。`ready: true` のとき、入力に `digest` を足して `--apply` すると、redit の入力を `Context/pm_ops/redit_sheets_<日時>.yaml` に書き（シートは書かない）、`redit_input_path` を返す

### sweep

```bash
python3 .claude/skills/aipm-guided/package.py op --layer <Layer> --name sheets.sweep --apply
```

- 入力（任意）: `today: YYYY-MM-DD`（overview の期限を比べる日）・`allow_sensitive: true`（本人が名指ししたときだけ）。ほかの鍵（`owner_done`・`state_only` など）は止まる。本人が「済んだ」と言った ToDo は、refresh の状態だけの更新に `owner_done` を書いて閉じる
- `--apply` を付けると①を書く（確定なし。上の「状態だけの更新」の範囲の内だけ）。付けなければ何も書かず、①は書ける中身（`state_update.state: trial`）として返る
- 読むもの: refresh（状態だけ）と overview が読むもの。書くもの: ①の分のシート（WBS・ToDo）と `Context/pm_sheets/<日時>/`（refresh の記録。`applied.yaml` の `mode: state_only`）。ほかのシート・backlog のタスクの状態は書かない
- 返るもの: `state_update`（`state` は `written`・`trial`・`nothing`・`held`〔理由。決まりなら `sheets_rules`〕・`problems`・`error`。書いた・書ける ToDo の id は `todo_close`、証拠を足すタスクは `evidence_tasks`、受け入れの候補は `acceptance_candidates`、記録は `record`）・`overview`（overview の返却そのもの）・`proposals`（`sheet`・`name`・`counts`・`next`）・`line`・`note`。proposals があれば `entry`（直す入口）と `hold_log`（自動完走のログの1行）。Sheets の決まりがあれば `sheets_rules` と、`entry` はその決まりの手順
- シートの無い Layer: `route: none` と `line`。箱が壊れている・選び方が止まっている・私的・機密の Layer・試しの控えが残っているときは `route: held` と `line`。intent.yaml が無い・壊れているときは package.py が `pass: false` と `error`（終了コード 1）を返す。案件に Sheets の決まりがあれば、`line` と `hold_log` の入口もその決まりの手順になる

### wbs.add・wbs.move

```yaml
# wbs.add の入力
rows:
  - deliverable: "できあがるものを1行で"
    exit_criteria: "何が揃えば完成か"
    owner: ai            # 行を指すタスクの owner。分からなければ書かない
    status: planned      # draft か planned
    tasks: [T001, T002]  # この行を指すタスク
attach:
  W1: [T007]             # 既にある行に、後から足したタスクをつなぐ
```

```yaml
# wbs.move の入力
id: W2
status: cancelled
```

- まず `--apply` なしで試し、問題が無ければ同じ入力に `--apply`
- `--input` は Layer から見た相対パスで書く（絶対パスは止まる）
- `wbs.move` で cancelled にできるのは、指しているタスクがすべて cancelled の行だけ
- `wbs.add` は `Sheets/wbs.yaml` に行を足し、`backlog.yaml` の該当のタスクに `wbs_id:` の行を足す（ほかは書き換えない）。backlog の書き込みに失敗したら wbs.yaml を書く前に戻す

## 守ること

- AI-PLC の backlog のタスクの状態は変えない（書くのは `wbs_id` だけ）
- 本人の確定なしに `--apply` を付けない（batch も同じ。1回の確定で全手順）。自動完走中（RUL_plc_session §10）は試すところまでで、書くのは保留してログに残す。例外は状態だけの更新（`state_only: true`。上の「状態だけの更新」の範囲の内だけ）と、それだけを書く sweep で、確定なしに `--apply` してよい
- 一度に扱うのは1つの Layer。複数の Layer をまとめて埋めない
- 人は役割・所属で書き、名前・評価・連絡先は書かない（名前と連絡の取り方を持つのはステークホルダーのシートだけ）。鍵・トークン・パスワード・口座番号は書かない
