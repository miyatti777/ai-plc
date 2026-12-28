#!/usr/bin/env python3
"""LocalLLM限定の案件の、localllm（手元のLLM専用の Mac 利用者）側の道具。Mac 付属の Python で動く。

  枠を取り込む: local_side.py sync       いつもの AI の側が渡した枠から cases/<案件ID>/ を作る。前の結果は残す
  進捗を出す:   local_side.py progress   状態・合格した数・日付だけを共有の場所へ書く。資料や成果物の文は書かない

止まった理由の詳しい中身は、この画面にだけ出る。共有の場所には書かない。"""
import argparse, datetime, json, os, shutil, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_case
from check_case import yaml
import progress_form as form


def each(shared, only, func):
    """枠ごとに func を動かす。1件が止まっても、ほかの案件は続ける"""
    bad = 0
    for p in sorted((shared / "to_llm").glob("*.json")):
        if only and p.stem != only:
            continue
        try:
            f = form.read_json(p, "渡された枠")
            if not form.good_id(p.stem) or f.get("case_id") != p.stem:
                raise form.Stop("枠の案件IDがファイル名と違う")
            func(f)
        except form.Stop as e:
            bad = 1
            print(f"{p.stem}: 止めた。{e}")
    return bad


def load(folder):
    try:
        d = yaml.load((folder / "case.yaml").read_text(encoding="utf-8"), check_case.Loader)
        form.fixed(d)
        return d
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as e:
        raise form.Stop(f"{folder.name} の case.yaml を読めない: {str(e).splitlines()[0]}")


def sync(work, shared, today, only=None):
    def one(f):
        folder = work / "cases" / f["case_id"]
        kept = folder / ".frame.json"
        last = form.read_json(kept, "前の枠") if kept.exists() else None
        if last == f and (folder / "case.yaml").exists():
            return  # 枠が同じなら case.yaml を読まない（LLM が形を壊していても、直す作業を続けられる）
        old = load(folder) if (folder / "case.yaml").exists() else None
        same = {t["id"]: t for t in old["tasks"]} if old else {}
        notes = {t["id"]: t["note"] for t in last["tasks"]} if last else {}
        tasks = []
        for t in f["tasks"]:
            now = {**{k: t[k] for k in ("id", "name", "depends_on")}, "status": "pending", "output": t["output"], "done_when": t["done_when"], "check": [], "note": t["note"]}
            was = same.get(t["id"])
            if was and all(was[k] == t[k] for k in ("name", "output", "done_when")):  # 変わっていないタスクは結果を残す
                now.update({k: was[k] for k in ("status", "check", "note") if k in was})
                if notes.get(t["id"]) != t["note"]:
                    now["note"] = f"説明が変わった: {t['note']}" + (f" ／前のメモ: {was['note']}" if was.get("status") != "pending" and was.get("note") else "")
            elif was and was.get("status") != "pending":  # 条件が変わったら、前の成果物を残して確認からやり直す
                now.update(status="in_progress", note=f"完了条件が変わった。{t['output']} を直して、確認をやり直す。{t['note']}")
            tasks.append(now)
        case = {**{k: f[k] for k in ("case_id", "name", "goal", "done_when")}, "tasks": tasks, "case_check": [],
                "log": (old.get("log") or [] if old else []) + [f"{today} 枠を取り込んだ"]}
        for d in ("input", "output"):
            (folder / d).mkdir(parents=True, exist_ok=True)
        if old:
            shutil.copyfile(folder / "case.yaml", folder / "case.before.yaml")
        tmp = folder / "case.yaml.tmp"
        tmp.write_text(yaml.safe_dump(case, allow_unicode=True, sort_keys=False, width=10 ** 6), encoding="utf-8")
        os.replace(tmp, folder / "case.yaml")
        kept.write_text(json.dumps(f, ensure_ascii=False), encoding="utf-8")
        print(f"{f['case_id']}: {'枠を新しくした' if old else '枠を取り込んだ'}。資料は {folder / 'input'} に入れる")
    return each(shared, only, one)


def progress(work, shared, today, only=None):
    def one(f):
        folder = work / "cases" / f["case_id"]
        if not folder.is_dir():
            raise form.Stop("まだ枠を取り込んでいない（1_open を実行する）")
        case = load(folder)
        if form.mark(case) != form.mark(f):
            raise form.Stop("目的・タスク・完了条件が、渡された枠と違う")
        problems, _ = check_case.check(folder)
        if problems:
            raise form.Stop("点検で問題が見つかった\n  - " + "\n  - ".join(problems))
        whole = case["case_check"]
        p = {"case_id": f["case_id"], "frame": form.mark(f), "date": today,
             "whole": "none" if not whole else "ok" if all(c["result"] == "ok" for c in whole) else "ng",
             "tasks": {t["id"]: {"status": t["status"], "ok": sum(c["result"] == "ok" for c in t["check"])} for t in case["tasks"]}}
        form.write_json(shared / "progress" / f"{f['case_id']}.json", form.verify(p, f))
        print(f"{f['case_id']}: 進捗を出した（" + "、".join(f"{i} {t['status']} {t['ok']}" for i, t in p["tasks"].items()) + "）")
    return each(shared, only, one)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("sync", "progress"))
    ap.add_argument("--work", type=Path, default=Path.home() / "LocalLLM")
    ap.add_argument("--shared", type=Path, default=Path(form.SHARED))
    ap.add_argument("--only", help="この案件だけ")
    a = ap.parse_args(argv)
    return {"sync": sync, "progress": progress}[a.cmd](a.work, a.shared, datetime.date.today().isoformat(), a.only)


if __name__ == "__main__":
    sys.exit(main())
