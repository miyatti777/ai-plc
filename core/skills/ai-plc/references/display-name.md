# 案件の表示名を変える判断と手順

> 🏷️ **Type:** reference / **Context:** 案件（Layer）の表示名を、いつ・どう変えるかの細則。普段の要点は [ppm-registry](../../ppm-registry/SKILL.md) の「命名の判断と表示名の限定更新」にある。個別の OK の代わりに事前の許可で変えたいとき、変更を取り消したいとき、途中で止まったときに読む

表示名は、`intent.yaml` の `display_name`（未設定なら `scope_name`）と、Registry の `projects.name` の2か所にあります。変えるのはこの2つだけです。`scope_name`・Scope ID・パス・Goal・status は変えません。専用の道具はなく、`.claude/db/plc_query.py` と YAML の編集で行います。

## 1. 変えるかどうかの判断

- **見る節目は2つだけ:** 確定した目的や計画に意味のある変更があったとき（Re-Inception）と、検証（Phase 5.5）を通した成果が案件の目的の説明を変えるとき（Operation）。Task を足しただけ・状態が少し変わっただけでは見ない
- **今の名前で目的が分かるなら変えない。** 言い回しの好みで変えない。前に同じ根拠で「変えない」と判断していれば、その判断を使う
- **変えるなら案は1つだけ。** 何を対象に何をする案件かが分かる短い名前にする。未確認の成果・推測・管理番号だけの名前にしない
- 目的そのものが別のものになったなら、改名で済ませず `/01-collection` で新しい案件にするかを決める

**変えない案件:** cancelled・paused、Layer が見つからない・同じ Scope ID が2つある、Registry の行が1つに決まらない、同期の途中や食い違いが残っている、ほかの会話が書いている。

## 2. 承認

次を見せて、利用者の明確な OK をもらいます。Goal や分解への OK を、改名の OK として使いません。見せた後に名前か Goal が変わったら、見せ直します。

| 欄 | 内容 |
| --- | --- |
| 対象 | Scope ID と Layer のパス |
| 今の名前 → 新しい名前 | intent と Registry で違っていれば両方の今の名前 |
| 理由 | 目的のどこが変わったか。同じ案件だと言える理由 |
| 変わるもの | `display_name` と `projects.name` だけ |

## 3. 反映

1. **控える:** 今の `display_name`（未設定なら「未設定」）と Registry の行を読み、backlog の `refactoring_log` に §5 の形で `event: prepared` を書く
   ```bash
   python3 .claude/db/plc_query.py sql "SELECT id, scope_id, name, status, updated_at, last_sync_at FROM projects WHERE scope_id='<ID>'"
   ```
2. **Registry を変える:** 控えた値が今も同じときだけ当たる条件を付ける。名前の中の `'` は `''` にする
   ```bash
   python3 .claude/db/plc_query.py sql "UPDATE projects SET name='<新しい名前>' WHERE id=<id> AND scope_id='<ID>' AND name='<今の名前>' AND updated_at='<控えた updated_at>'"
   ```
3. **読み直す:** 1 の SELECT をもう一度実行し、新しい名前になっていて、ほかの列が変わっていないことを確かめる（`updated_at` は自動で変わる）。`sql` は失敗しても0行でも終了コードが 0 なので、終了コードで成功と判断しない
4. **intent を変える:** `display_name` だけを新しい名前にし、YAML として読み直す
5. **記録する:** 両方を確かめたら `event: applied` を書き、完了報告に「今の名前 → 新しい名前：理由」を1行添える

**途中で止まったら:** 片方だけ変わった・読み直した値が合わないときは `event: partial` と書いて止まり、今の値を利用者に見せる。推測でやり直したり、自動で戻したりしない。

Notion と同期している環境では、Registry の行が次の同期の対象になります。`last_sync_at` は書き換えません。同期は `/plc-db-sync` で別に行います。

## 4. 取り消し

利用者の OK をもらい、今の名前と `updated_at` が `applied` のときに控えた値と同じ場合だけ、§3 と同じ手順で前の名前に戻します。`display_name` が未設定だったなら、空文字にせず欄ごと外します。ほかの変更が入っていたら、止まって今の値を見せます。記録には `event: undone` と、元の変更の `change_id` を書きます。

## 5. 記録の形

```yaml
- date: "YYYY-MM-DD"
  trigger: "表示名の変更"
  reason: "<理由>"
  naming_change:
    change_id: "<この変更で固定する短い ID>"
    event: prepared          # prepared / applied / partial / undone
    before: {display_name: null, registry_name: "<前の名前>"}   # null は未設定
    after: {display_name: "<新しい名前>", registry_name: "<新しい名前>"}
    updated_at: "<控えた行の updated_at>"
    approval: "<利用者の返事の原文と日時、または方針の version>"
    undo_of: null
```

変えなかったときは、`refactoring_log` に「表示名は変えない（理由）」と1行書くだけにします。前の名前は消さずに残すので、古い名前からも `refactoring_log` を検索して案件を探せます。

## 6. 事前の許可（使いたいときだけ）

毎回の OK を省きたい利用者は、案件ごとに `intent.yaml` に方針を置けます。**利用者がこの案件について内容を見て、はっきり許可したときだけ書きます。** AI が雛形として自動で入れません。

```yaml
naming_policy:
  version: "1"
  state: active              # active / paused / revoked
  semantic_scope: "<この範囲の目的の変化なら変えてよい、という具体的な範囲>"
  expires_at: "YYYY-MM-DD"   # 期限。無期限は利用者がそう言ったときだけ null
  fixed_name: null           # 利用者が固定した名前があれば書く。ある間は変えない
  approval: "<利用者の返事の原文と日時>"
```

- 方針で省けるのは §2 の OK だけ。§1 の判断、変えない案件、§3 の確かめは同じ
- 反映の直前に、state が active・期限内・固定名なし・目的の変化が `semantic_scope` の中、を確かめる。1つでも外れるか分からなければ、§2 の個別の OK に戻る
- 方針の中身を変えるとき・固定名を外すとき・止めた方針を再開するときは、改めて利用者の OK をもらう
- 方針を止めても、変え終わった名前は戻らない（戻すなら §4）
