#!/usr/bin/env python3
"""LocalLLM限定の案件を、別の Mac 利用者（localllm）の手元のLLMへ渡し、進捗だけを戻す。いつもの AI の側で使う。

  渡す: python3 restricted.py give --layer <Layer> [--task T001 ...] [--write]
  戻す: python3 restricted.py take --layer <Layer> [--reviewed T001 ...] [--write]

渡すのは案件名・目的・タスク・完了条件の枠だけ。どれもいつもの AI が読む文なので、名前や事情を書かない。
資料と成果物は localllm の中にだけ置き、この道具は扱わない。戻るのは状態・合格した数・日付だけ。
手元のLLMが完了にしたタスクは、本人が localllm の側で成果物を確認し、--reviewed で指定するまで完了にしない。
終了コード: 0=できた（または表示した） / 1=止めた（何も書いていない）"""
import argparse, datetime, sys
sys.dont_write_bytecode = True
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_case, handoff
import progress_form as form
from handoff import Stop, items, one_line


def layer(path):
    intent = handoff.load(Path(path).resolve() / "intent.yaml")
    c = intent.get("classification")
    if not isinstance(c, dict) or c.get("content_handling") != "local-only":
        raise Stop("LocalLLM限定の印（classification.content_handling: local-only）が無い案件。親の案件が限定なら、この案件にも印を書く。普通の案件は handoff.py を使う")
    return handoff.Layer(path, restricted=True)


def frame(y, ids, given):
    """枠を作る。成果物の名前はタスクのIDだけにする（名前から中身が分からないように）"""
    tasks = []
    for i in ids:
        t = y.tasks.get(i)
        if not t or not form.good_id(i):
            raise Stop(f"タスクが無いか、IDが使えない: {i}")
        ac = items(t.get("acceptance_criteria"), f"{i} の完了条件")
        if not ac:
            raise Stop(f"{i} に完了条件が無い")
        for d in handoff.needs(t):
            if d not in ids and (y.tasks.get(d) or {}).get("status") != "completed":
                raise Stop(f"{i} の前に要る {d} が終わっていない")
        note = [str(t.get("description") or "")] + [f"守ること: {g}" for g in items(t.get("guardrails"), f"{i} の守ること")]
        tasks.append({"id": i, "name": one_line(t.get("name")), "depends_on": [d for d in handoff.needs(t) if d in ids],
                      "output": f"output/{i}.md", "note": one_line(" ".join(note)),
                      "done_when": [x for x in ac if x.rstrip("。") != check_case.LAST] + [check_case.LAST]})
    if not y.goal or not y.criteria:
        raise Stop("intent.yaml に目的か完了条件が無い")
    return {"case_id": y.id, "name": one_line(y.intent.get("display_name") or y.intent.get("scope_name")), "goal": y.goal,
            "done_when": y.criteria, "given": given, "tasks": tasks}


def give(a):
    y, today = layer(a.layer), datetime.date.today().isoformat()
    path = Path(a.shared) / "to_llm" / f"{y.id}.json"
    if a.write and not path.parent.is_dir():
        raise Stop(f"受け渡しの場所がまだ無い: {path.parent}（setup.md の準備を先に行う）")
    before = [t["id"] for t in form.read_json(path, "前に渡した枠")["tasks"]] if path.exists() else []
    if gone := [i for i in before if i not in y.tasks]:
        print(f"backlog から無くなったタスクは、枠から外す: {', '.join(gone)}")
        before = [i for i in before if i in y.tasks]
    for i in a.task:
        if (y.tasks.get(i) or {}).get("status") not in handoff.OPEN:
            raise Stop(f"{i} は無いか、もう終わっている")
    ids = list(dict.fromkeys(before + (a.task or [i for i, t in y.tasks.items() if t.get("status") in handoff.OPEN])))
    if not ids or ids == before and not any(y.tasks.get(i, {}).get("status") in handoff.OPEN for i in ids):
        raise Stop("渡せるタスクが無い")
    f = frame(y, ids, today)
    new = {i: {"status": "in_progress", "local_llm": f"{today} 手元のLLMへ渡した（LocalLLM限定）"} for i in ids if i not in before}
    handoff.edit_tasks(y.text, {i: {"status": "completed", "local_llm": "x", "completed_at": today, "executed_by": "local-llm"} for i in ids})
    text = handoff.edit_tasks(y.text, new)
    print("渡す文（全部いつもの AI が読める。名前や事情が無いことを確認する）:")
    print(handoff.case_text({**f, "tasks": [{**t, "status": "pending"} for t in f["tasks"]], "log": []}))
    handoff.show("backlog.yaml", y.text, text)
    if not a.write:
        return print("表示だけ。書くには --write を付ける")
    form.write_json(path, f)
    handoff.put(y.path / "backlog.yaml", text)
    print("渡した。localllm の画面で「1_open」から始める")


def take(a):
    y, today = layer(a.layer), datetime.date.today().isoformat()
    f = form.read_json(Path(a.shared) / "to_llm" / f"{y.id}.json", "渡した枠")
    ids = [t["id"] for t in f["tasks"]]
    if set(ids) - set(y.tasks) or form.mark(frame(y, ids, f["given"])) != form.mark(f):
        raise Stop("渡した後に、Layer 側の目的・タスク・完了条件が変わっている（もう一度 give で渡す）")
    p = form.read_json(Path(a.shared) / "progress" / f"{y.id}.json", "進捗")
    if type(p) is dict and p.get("frame") != form.mark(f):
        raise Stop("進捗が、最後に渡した内容より前のもの。localllm の画面で「1_open」→「2_progress」の順に開き直す")
    p = form.verify(p, f)
    if bad := [i for i in a.reviewed if (p["tasks"].get(i) or {}).get("status") != "completed"]:
        raise Stop(f"--reviewed に、手元のLLMが完了にしていないタスクがある: {', '.join(bad)}")
    changes, wait = {}, []
    whole = {"none": "未実施", "ok": "合格", "ng": "不合格"}[p["whole"]]
    for t in f["tasks"]:
        i, s, ok, now = t["id"], p["tasks"][t["id"]]["status"], p["tasks"][t["id"]]["ok"], y.tasks[t["id"]].get("status")
        if now not in handoff.OPEN and now != "completed" or now == s == "completed":
            continue  # 人が中止・後回しにしたタスクと、終わったタスクは変えない
        done = s == "completed" and i in a.reviewed
        word = {"completed": "本人が成果物を確認した" if done else "本人の確認待ち", "blocked": "足りないことがある（中身は localllm の側で見る）",
                "in_progress": "途中か、確認待ち", "pending": "まだ始めていない"}[s]
        changes[i] = {"status": s if s != "completed" or done else "in_progress", "completed_at": today if done else None,
                      "local_llm": f"{p['date']} 手元のLLMが実行（LocalLLM限定）。条件 {ok}/{len(t['done_when'])} が合格。{word}"}
        if s == "completed":
            changes[i]["executed_by"] = "local-llm"
            wait += [] if done else [i]
    text = handoff.edit_tasks(y.text, changes)
    if p["date"] != today:
        print("注意: 進捗が今日の分ではない。新しくするには localllm の画面で「2_progress」を開く")
    print(f"進捗の形: 問題なし（{p['date']} の分）\n案件全体の確認: {whole}")
    handoff.show("backlog.yaml", y.text, text)
    if wait:
        print(f"本人の確認待ち: {', '.join(wait)}")
    if not a.write:
        return print("表示だけ。書くには --write を付ける")
    handoff.put(y.path / "backlog.yaml", text)
    print("戻した")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, func in (("give", give), ("take", take)):
        s = sub.add_parser(name)
        s.set_defaults(func=func)
        s.add_argument("--layer", required=True)
        s.add_argument("--shared", default=form.SHARED)
        s.add_argument("--write", action="store_true")
        s.add_argument("--task" if name == "give" else "--reviewed", action="append", default=[])
    a = ap.parse_args(argv)
    try:
        a.func(a)
    except (Stop, form.Stop) as e:
        print(f"止めた: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
