# pm-sheets refresh の案を書くときの指示

1つの Layer について、WBS と ToDo のシートに足す行の案を YAML で書く。書くのは案だけで、シートにも backlog にも触らない（書き込みは、本人が差分を確定した後に `package.py op --name sheets.refresh --apply` が行う）。一回限りの埋め戻しの指示（backfill-prompt.md）と決まりは同じで、違いは下の「backfill との違い」。

- 材料: `<Layer>/Context/aipm_light_backfill/packet.json`（`backfill_light.py packet --layer <Layer>` が作る。Goal・タスクの一覧・Documents の先頭の抜粋）と、今の `Sheets/wbs.yaml`・`Sheets/todo.yaml`（一覧のある箱は一覧の `wbs.yaml`・`todo.yaml`・`roadmap.yaml` と `sheets.status` の結果）。会議や連絡で増えたやることは、本人の言葉とその記録
- 書き先: Layer の中の YAML（例 `<Layer>/Context/pm_ops/sheets_<日付>.yaml`）。このファイルだけを書く

## 決まり

1. **WBS（成果物の単位）**
   - 成果物（output）のあるタスクのうち、まだ `wbs_id` の無いものから作る。成果のまとまり1つに1行で、同じ成果物を作る・直す・検証するタスクは1行にまとめる
   - 各行は `deliverable`（できあがるものを1行で。タスクの名前そのままにしない）・`exit_criteria`（何が揃えば完成か。タスクの acceptance_criteria の要点）・`from_tasks`（この行を指すタスクの id の一覧）
   - `status` は `planned`（形が決まっていない成果は `draft`）。完了した分の証拠と受け入れの候補は、書く段で道具が付けるので、`pending_acceptance`・`accepted`・`evidence_refs` は書かない
   - `owner` は、`from_tasks` のタスクの owner が全部同じときだけその値を書く。違う・1つでも無いときは書かない（`[unknown]` になる）
   - `from_tasks` は必ず書く（指すタスクの無い行は道具が止める）
   - management・coordination のタスク、成果物の無いタスク、運用タスク（recurrence）、cancelled のタスクは行にしない（`from_tasks` に書くと道具が止める）
   - 既に行のあるタスクは書かなくてよい（書いても道具が飛ばす）。成果が既にある行と同じなら、同じ `deliverable` を書いて `from_tasks` に新しいタスクを入れると、そのタスクが既存の行につながる
2. **ToDo（人がやることだけ）**
   - 人が自分で手を動かすもの（送る・決める・会う・確かめて承認する・支払う・申請する・人に頼む など）だけを入れる。AI が成果物を作る作業は入れない（backlog に残す）。owner の欄が `user`・`本人` でも、中身が AI の作業なら入れない
   - `title`（何をするか1行）。backlog のタスクに由来するなら `from_task`（1つ）、会議や連絡に由来するなら `source` に出どころを言葉で書く（I1・H2 のような id は書かない）。`from_task` と `source` は片方だけ
   - `status` は `todo`（始まっていれば `doing`）。`done` を書けるのは、`from_task` が completed のときだけ。人が済ませたかどうかを推測しない
   - `owner` は、`from_task` の owner を写すか、書かない（`[unknown]` になる）。それ以外の名前は書かない（本人に確かめた owner は、後から pm-todo で入れる）
   - `due` は、`from_task` に同じ期限が書いてあるときだけ
   - 任意で `done_when`（`task_completed`＝source のタスクの完了で終わる／`owner_action`＝本人が動く・決める／`external_event`＝相手の返事・承認が届く）、`note`
   - 同じ題名の行か、同じ `from_task` に由来する開いた行が既にシートにあるものは書かなくてよい（書いても道具が飛ばす）
3. **推測で埋めない:** packet と本人の言葉にあることだけを使う。分からない owner・期限は書かない
4. **私的な中身:** 口座番号・鍵・トークン・パスワードは書かない。必要なら「秘匿情報のため省略」とだけ書く
5. **節目の組（一覧〔registers〕のある箱だけ）:** `sheets.status` の `milestone_pairs_out_of_sync` に出た食い違いのうち、どの節目にそろえるかが本人の言葉か計画の文書（ロードマップ・定例の記録など）で分かるものだけを `milestones` に `{wbs_id, milestone_id}` で書く。今ある WBS の行と節目だけを使い、節目を足さない。分からない組は書かずに `notes` に残す（確定の質問で本人に聞く）。ライトモードの箱では書かない（道具が止める）
6. 足す行が無いときは `wbs: []`・`todo: []` にして、`notes` に理由を1行書く

## 書く形（YAML）

```yaml
scope_id: <packet の scope_id>          # 任意（書くなら Layer の scope_id と同じ。違うと道具が止める）
packet_sha256: <packet の packet_sha256>  # 任意（書くと digest に入る）
wbs:
- deliverable: ...
  exit_criteria: ...
  owner: ai
  status: planned
  from_tasks: [T001, T002]
todo:
- title: ...
  from_task: T005
  done_when: owner_action
- title: ...
  source: 11/28 の定例
milestones:                 # 一覧のある箱だけ。任意
- wbs_id: W1
  milestone_id: MS1
notes: ...
```

## 全シートの差分の案（batch。一覧〔registers〕のある箱）

一覧のある箱で全シートを一度に最新にするときは、上の refresh の案を1つの手順として、ほかのシートの案と一緒に `steps` に並べる（書く先は `<Layer>/Context/pm_ops/sheets_batch_<日付>.yaml`。手順と返るものは `ops/sheets.md` の「全シートの差分をまとめて確定する」）。

- 材料: `sheets.overview` の結果（どのシートがずれているか）、packet、backlog・成果物、Layer の `Documents/meetings` の会議の記録と本人の言葉。読んだ記録は `materials` にパスで書く
- 手順の形: `{op, input, why}`。`input` はその操作が受け取る入力そのまま（各操作の本文 `ops/<名前>.md` の入力の例）。`why` に出どころを言葉で書く（例「12/5 の定例で先方が言った」）
- 使う操作: `sheets.refresh`（WBS・ToDo・節目。1回だけ）・`hypothesis.add`・`hypothesis.propose`・`issue.add`・`issue.split`・`issue.propose`・`question.add`・`question.update`・`mvp.add`・`mvp.update`・`mvp.link`・`mvp.move`・`stakeholder.add`・`stakeholder.update`・`todo.add`・`todo.move`・`todo.link`。本人の判定・決定が要る操作（`issue.resolve`・`issue.close`・`question.decide`・`question.skip`・`mvp.skip`）は、本人の言葉と記録（receipt など）があるときだけ書く。無ければ書かずに `notes` に残し、確定の質問で本人に聞く
- 推測で埋めない: 上の決まり3と同じ。本人が済んだと言った ToDo は、refresh の `owner_done`（原文と言った日。`ops/sheets.md` の「状態だけの更新」）で書く。owner・期限・判定（仮説の verdict、論点の答え）・受け入れは、本人の言葉か記録にあるものだけ。仮説の判定の案は `hypothesis.propose`、論点の答えの案は `issue.propose` で、案として書く（決めるのは本人）。ステークホルダーの立場・影響・関心は記録に書いてあることだけ
- 出どころは packet と本人の言葉（とその記録）にあるものだけ（上の決まり3）。つなぎ（`mvp.link`・`hypothesis_ids`・`question.update` で仮説を指すなど）も同じで、記録に無いつなぎは手順に書かずに `notes` に「AI の見立て（記録には無い）」として出し、確定の質問で本人に聞く。`why` には実際の出どころだけを書き、記録に無いことを記録が出どころのように書かない
- 前の手順が足す行の id を後の手順で指さない（各手順は今の Layer に対して試すので「無い」で止まる）。つなぐのは、書いた後の次の batch で
- 同じ行を2つの手順で触らない（試すと `conflict` で止まる）。試作と仮説の対応を変える手順（`mvp.link`・`mvp.skip`・`hypothesis_ids` を書く `mvp.update`・`mvp.add`）は1つの batch に1つだけにし、`mvp.move` とも一緒にしない。同じ名前の人を2回足さない（別の人なら両方に `allow_same_name: true`）
- 会議の記録の文をそのまま長く写さない。シートの行には要点を1行で書き、出どころは `why`・`sources`・`note` に記録のパスで残す
- 足すものが無いシートは手順を書かない。全部無いときは batch を呼ばず、そのことを本人に伝える

```yaml
materials: [Documents/meetings/2026-12-05_定例.md]
steps:
- op: sheets.refresh
  input: {wbs: [], todo: [{title: ..., source: 12/5 の定例}], milestones: []}
- op: issue.add
  input: {question: ..., sources: [Documents/meetings/2026-12-05_定例.md]}
  why: 12/5 の定例で先方が出した問い
- op: question.add
  input: {rows: [{text: ..., sources: [Documents/meetings/2026-12-05_定例.md]}]}
  why: 12/5 の定例で答えが出なかった点を、次の聞き取りで聞く
notes: ...
```

## backfill との違い

| 項目 | 一回限りの埋め戻し（backfill-prompt.md） | pm-sheets refresh |
| --- | --- | --- |
| 対象 | 一括適用（bulk_light.py）で空のシートを足した Layer | 1つの Layer（いつでも） |
| 前提 | シートが空 | 行が既にあってよい（足すだけ。既存の行は変えない） |
| モデル | 安いモデルに固定 | 固定しない |
| WBS の status | 完了した分は `pending_acceptance` と証拠を案に書く | `draft`・`planned` だけ。証拠と候補は道具が付ける |
| 書き込みの承認 | 本人が計画の digest を承認（まとめて） | 本人が差分を確定（1 Layer ずつ） |
