#!/usr/bin/env python3
"""「決めること」の画面（experimental/decision-inbox）で本人が選んだ結果（成果の受け取り・差し戻し、止まった案件の続ける・中止・完了）を、
1件ずつ案件のファイルに反映する。

    python3 .claude/skills/ppm-audit/apply_decisions.py start                       # 反映を始めた時刻を残し、待っている選択を並べる
    python3 .claude/skills/ppm-audit/apply_decisions.py list                        # 並べるだけ
    python3 .claude/skills/ppm-audit/apply_decisions.py apply --key <key> [--yes]   # 1件を反映する（--yes が無ければ予定だけ）
    python3 .claude/skills/ppm-audit/apply_decisions.py checked --key <key> --check <確認の結果.yaml>
                                                    # 「完了にする」: 成功条件の確認の結果を画面に出し、本人がもう一度決めるのを待つ
    python3 .claude/skills/ppm-audit/apply_decisions.py fail --key <key> --reason "<理由>"   # 反映できない理由を画面に出す
    python3 .claude/skills/ppm-audit/apply_decisions.py rework-note --key <key> --reason "<やり直しを始められない理由>"

- accept: WBS の行を accepted にし、案件の記録に本人の選択を残す
- return: 行を planned に戻し、差し戻しの理由を書いたやり直しの Task を backlog に足す
- keep・cancel・close: close_candidates.py の keep・cancel・complete と同じ処理（ステータス点検の道具が要る）
- complete: このコマンドでは反映しない。AI が成功条件を1つずつ確認してから checked か fail を呼ぶ。確認の結果の形は close_candidates.py の冒頭
- 選んだ後に成果が変わっていたら反映しない。同じフォルダが別の案件（scope_id が違う）に替わっていたときも反映しない
- --yes が無ければ案件の中身は書かない（受け取り・差し戻しと中止は、予定の確認でもロック用の空のファイルを案件のフォルダに作る）
- 途中で落ちたら、次の start か apply が控え（<key>.j.json）を見て、続きから書くか、止まった理由を画面に出す
- git は使わない。書いたファイルを表示するので、commit するかは使う人が決める。1回に1件で、まとめて反映する操作は無い
- 画面を入れていない環境では、案内を1行出して終わる

終了コード: 0＝できた（画面を入れていないときを含む）／2＝反映できず、理由を画面に出した（または使い方の誤り）／3＝次の回へ回した
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import close_candidates as cc  # noqa: E402

import yaml  # noqa: E402  (PyYAML が無いときの案内は close_candidates が出す)

CHECK = "Documents/completion_check.yaml"
CANCEL = "Documents/project-cancellation-decision.yaml"
cases = inbox = None  # connect() が入れる


def connect(root: Path) -> bool:
    """画面の記録を読む部品（画面のフォルダにある cases.py）を読み込む。画面が無ければ False"""
    global cases, inbox
    named = os.environ.get("AIPLC_DECISION_INBOX")
    places = [Path(named)] if named else [root / ".claude" / "db" / "decision_inbox", root / ".cursor" / "db" / "decision_inbox"]
    folder = next((p for p in places if (p / "cases.py").is_file()), None)
    if not folder:
        return False
    cases = cc.load("cases", folder / "cases.py")
    inbox = cases.inbox
    inbox.ROOT = root
    return True


def pending() -> list[dict]:
    return [c for c in cases.records() if not c["result"]]


def quote(c: dict) -> str:
    return f"{cases.CHOICES[c['choice']]}" + (f"。理由: {cc.one_line(c['reason'])}" if c["reason"] else "")


def sha(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def disk(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def side(key: str, kind: str) -> Path:
    return inbox.state_dir() / f"{key}.{kind}.json"


def put(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# ---- WBS の行 ----
def set_status(text: str, wid: str, status: str) -> str:
    """wbs.yaml の1行の status だけを変えた全文。ほかの行は変えない（読み直して照合する）"""
    old = yaml.safe_load(text)
    want = yaml.safe_load(text)
    hit = [r for r in want.get("wbs") or [] if isinstance(r, dict) and str(r.get("id")) == wid]
    if len(hit) != 1:
        raise cc.Hold(f"WBS に {wid} の行が1つに決まらない")
    hit[0]["status"] = status
    rows = next(v for k, v in yaml.compose(text, Loader=yaml.SafeLoader).value if k.value == "wbs").value
    for pairs in ({k.value: v for k, v in r.value} for r in rows if isinstance(r, yaml.MappingNode)):
        at = pairs.get("status")
        if getattr(pairs.get("id"), "value", None) == wid and getattr(at, "value", None) == "pending_acceptance":
            new = text[:at.start_mark.index] + status + text[at.end_mark.index:]
            try:
                if yaml.safe_load(new) == want and old != want:
                    return new
            except yaml.YAMLError:  # 別名の元を書き換えたときなど
                pass
    raise cc.Hold("WBS の書き方が違うので、この行だけを書き換えられない")


def same_case(c: dict, folder: Path) -> None:
    """選んだ案件と、いまそのフォルダにある案件が同じか"""
    if not cases.same(c, (yaml.safe_load(cc.read_raw(folder / "intent.yaml")) or {}).get("scope_id")):
        raise cc.Hold("選んだ後に、このフォルダが別の案件に替わりました。画面を開き直して、もう一度決めてください。")


def review(env, c: dict, folder: Path, yes: bool) -> tuple[str, dict]:
    path = next((folder / rel for rel in cases.WBS if (folder / rel).is_file()), None)
    if not path or not (folder / "backlog.yaml").is_file():
        raise cc.Hold("案件の WBS かタスクの一覧が無い")
    with env.lifecycle.layer_write_lock(folder):
        cc.no_recovery_pending(folder)
        same_case(c, folder)
        wbs, backlog = cc.read_raw(path), cc.read_raw(folder / "backlog.yaml")
        row = next((r for r in (yaml.safe_load(wbs) or {}).get("wbs") or [] if isinstance(r, dict) and str(r.get("id")) == c["row"]), None)
        tasks = (yaml.safe_load(backlog) or {}).get("tasks") or []
        now = (yaml.safe_load(cc.read_raw(folder / "intent.yaml")) or {}).get("status")
        if now not in ("active", "blocked"):
            raise cc.Hold("この案件は、選んだ後に閉じたか止まりました。")
        if not row or row.get("status") != "pending_acceptance":
            raise cc.Hold("この成果は、もう確認待ちではありません。")
        if cases.fingerprint(env.root, folder, row) != c["digest"]:
            raise cc.Hold("選んだ後に、成果の中身が変わりました。新しい中身を見て、もう一度決めてください。")
        if not cases.finished(tasks, c["row"]):
            raise cc.Hold("この成果に関わる作業が、まだ終わっていません。")
        refs = row.get("evidence_refs") or []
        if c["choice"] == "accept" and (not refs or any(not cases.inside(env.root, folder, x, hidden=True) for x in refs)):
            raise cc.Hold("成果物のファイルが書かれていないか、見つかりません。")
        day, more = env.today.isoformat(), {}
        if c["choice"] == "accept":
            text = f"本人が「決めること」の画面で「受け取る」を選択（{c['at'][:16]}）。WBS の {c['row']}（{c['title']}）を accepted にした"
            new, message = backlog, "受け取りを記録しました。"
        else:
            nums = [re.fullmatch(r"T(\d+)", str(t.get("id"))) for t in tasks if isinstance(t, dict)]
            tid = "T%03d" % (max([int(m[1]) for m in nums if m] or [0]) + 1)
            mine = [t for t in tasks if isinstance(t, dict) and str(t.get("wbs_id")) == c["row"]]
            want = cc.one_line(row.get("exit_criteria"))
            task = {"id": tid, "wbs_id": row["id"], "name": f"差し戻された「{c['title']}」を直す",
                    "description": f"本人が「決めること」の画面で差し戻した（{c['at'][:16]}）。理由（原文）: {c['reason']}",
                    "type": mine[-1].get("type") or "document", "priority": "P0", "status": "pending", "owner": "ai", "estimated_hours": 1.0,
                    "command": "/04-operation", "origin": "ad-hoc", "dependencies": [t["id"] for t in mine if t.get("status") == "completed"],
                    "acceptance_criteria": ["差し戻しの理由に、直した箇所を示して答えている", *([want] if want else [])],
                    "output": refs}
            new, more = cc.append_log(backlog, "tasks", task), {"task": tid}
            text = f"本人が「決めること」の画面で「差し戻す」を選択（{c['at'][:16]}）。WBS の {c['row']}（{c['title']}）を planned に戻し、{tid} を足した。理由: {cc.one_line(c['reason'])}"
            message = f"差し戻しました。やり直しの作業（{tid}）を案件に足しました。"
        new = cc.append_log(new, "refactoring_log", {"date": day, "entry": text})
        new_wbs = set_status(wbs, c["row"], "accepted" if c["choice"] == "accept" else "planned")
        if yes:
            files = {p.relative_to(env.root).as_posix(): pair for p, pair in ((folder / "backlog.yaml", [backlog, new]), (path, [wbs, new_wbs]))}
            put(side(c["key"], "j"), {"files": files, "message": message, "more": more})
            wrote = []
            try:
                for p, (old, text) in files.items():
                    cc.write(env.root / p, old, text)
                    wrote.append(p)
            except Exception:
                for p in wrote:  # 片方だけ書いた状態を残さない
                    try:
                        cc.write(env.root / p, files[p][1], files[p][0])
                    except Exception as exc:
                        raise cc.Partial(f"{p} を元に戻せない: {exc}") from None
                raise
    return message, more


def resume(env, c: dict, j: dict) -> tuple[str, dict]:
    """前の回が途中で落ちた分の続き。控えにある前か後の中身のときだけ書く"""
    if "done" in j:  # 書き終えた後、結果を残す前に落ちた
        return j["done"], j["more"]
    if "files" not in j:  # 続ける・中止・完了
        if all(sha(disk(env.root / p)) == h for p, h in j["before"].items()):
            return project(env, c, env.root / c["layer"], True)  # まだ何も書いていない
        raise cc.Hold(f"前の反映が、途中で止まりました。会話で「{c['case']}」の続きを頼んでください。")
    with env.lifecycle.layer_write_lock(env.root / c["layer"]):
        now = {p: cc.read_raw(env.root / p) for p in j["files"]}
        if any(now[p] not in pair for p, pair in j["files"].items()):
            raise cc.Hold(f"前の反映が途中で止まり、その後にファイルが変わりました。会話で「{c['case']}」の続きを頼んでください。")
        for p, (old, text) in j["files"].items():
            if now[p] == old:
                cc.write(env.root / p, old, text)
    return j["message"], j["more"]


def evidence(folder: Path, record: dict) -> str:
    """成功条件の確認で示した成果物の中身の値"""
    return sha(json.dumps([[x["text"], x["evidence"], sha(disk((folder / x["evidence"].split("#")[0].strip()).resolve()))]
                           for x in record["criteria"]], ensure_ascii=False).encode())[:16]


def project(env, c: dict, folder: Path, yes: bool) -> tuple[str, dict]:
    base = dict(layer=c["layer"], quote=quote(c), yes=yes, where="「決めること」の画面", approved_by="本人", state_dir=None)
    if c["choice"] == "keep":
        cc.keep(env, argparse.Namespace(**base))
        return f"続けると記録しました。{cc.KEEP_DAYS}日のあいだ、この一覧に出ません。", {}
    if c["choice"] == "cancel":
        cc.cancel(env, argparse.Namespace(reason=c["reason"], **base))
        return "中止にしました。タスクと成果物は残っています。", {}
    record, path = yaml.safe_dump(c["check"], allow_unicode=True, sort_keys=False), folder / CHECK
    before = cc.read_raw(path) if path.exists() else None
    if before not in (None, record):
        raise cc.Hold("成功条件の確認の記録が、案件にもう1つあります。会話で中身を確認してください。")
    if not path.parent.resolve().is_relative_to(folder.resolve()):
        raise cc.Hold("案件の Documents が、案件のフォルダの外を指している")
    cc.check_items(folder, cc.success_criteria(env.layer(c["layer"]).intent), c["check"])
    if evidence(folder, c["check"]) != c["digest"]:
        raise cc.Hold("確認した後に、証拠の成果物が変わりました。もう一度「完了にする」を選ぶと、確認し直します。")
    if not yes:
        return "成功条件は全部達成", {}
    path.parent.mkdir(exist_ok=True)
    if before is None:
        cc.write(path, None, record)
    try:
        cc.complete(env, argparse.Namespace(check=str(path), **base))
    except cc.Hold:
        if before is None and cc.read_raw(path) == record:
            path.unlink()  # 完了にしていないので、いま作った記録を戻す
        raise
    return "完了にしました。", {}


def note(c: dict, message: str) -> None:
    """次の回へ回した理由・やり直しを始められない理由。画面に出す（何度でも書き換える）"""
    put(side(c["key"], "n" if c["result"] else "w"), {"message": message, "at": inbox.now()})


def apply(env, c: dict, yes: bool) -> int:
    if c["choice"] == "complete":
        print("[HOLD] 成功条件を1つずつ確認してから、checked か fail を呼ぶ", file=sys.stderr)
        return 2
    folder = env.root / c["layer"]
    names = [f"{c['layer']}/{x}" for x in ("intent.yaml", "backlog.yaml", *cases.WBS, CHECK, CANCEL)]
    before = {p: sha(disk(env.root / p)) for p in names}
    j = inbox.load(side(c["key"], "j"))
    if j and not yes:
        print(f"予定: {c['case']}「{c['title']}」→ 前の回に途中で止まった反映の続き")
        return 0
    try:
        if not folder.resolve().is_relative_to(env.root) or not (folder / "intent.yaml").is_file():
            raise cc.Hold("案件のフォルダが見つかりません。")
        if "done" not in (j or {}):  # 書き終えた分は、結果を残すだけ
            same_case(c, folder)
        if yes and c["kind"] != "review":
            env.check_write()
        if j:
            message, more = resume(env, c, j)
        elif c["kind"] == "review":
            message, more = review(env, c, folder, yes)
        else:
            if yes:
                put(side(c["key"], "j"), {"before": before})
            message, more = project(env, c, folder, yes)
    except cc.Partial as exc:
        if yes:
            cases.finish(c["key"], "failed", f"途中まで書いて止まりました。会話で「{c['case']}」の続きを頼んでください。（{exc}）")
            side(c["key"], "j").unlink(missing_ok=True)
        print(f"[途中で停止] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # 理由を画面に残す。黙って止まらない
        if yes:
            text = f"{exc}" if isinstance(exc, cc.Hold) else f"予想していない理由で止まりました（{type(exc).__name__}: {cc.one_line(exc)[:200]}）"
            if any(sha(disk(env.root / p)) != h for p, h in before.items()):
                text += f" 案件のファイルに書きかけが残っているかもしれません。会話で「{c['case']}」の確認を頼んでください。"
            cases.finish(c["key"], "failed", text)
            side(c["key"], "j").unlink(missing_ok=True)
        print(f"[HOLD] {exc}", file=sys.stderr)
        return 2
    if not yes:
        print(f"予定: {c['case']}「{c['title']}」→ {quote(c)}")
        return 0
    put(side(c["key"], "j"), {"done": message, "more": more})  # ここで落ちても、二重に書かない
    settle(c)
    print(f"反映した: {c['case']}「{c['title']}」→ {message}")
    wrote = [p for p, h in before.items() if sha(disk(env.root / p)) != h]
    if wrote:
        print("書いたファイル:\n" + "\n".join(f"  {p}" for p in wrote))
    return 0


def settle(c: dict) -> None:
    """案件に書き終えた選択の結果を残す"""
    j = inbox.load(side(c["key"], "j")) or {}
    if "done" in j:
        cases.finish(c["key"], "applied", j["done"], **j["more"])
        side(c["key"], "j").unlink(missing_ok=True)


def checked(env, c: dict, path: Path) -> int:
    if c["choice"] != "complete":
        print("[HOLD] 「完了にする」の選択ではない", file=sys.stderr)
        return 2
    try:
        same_case(c, env.root / c["layer"])
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
        cc.check_items(env.root / c["layer"], cc.success_criteria(env.layer(c["layer"]).intent), record)
    except (cc.Hold, OSError, ValueError, yaml.YAMLError) as exc:
        print(f"[HOLD] {exc}。達成していない条件があるなら fail で理由を残す", file=sys.stderr)
        return 2
    record = {"criteria": [{k: cc.one_line(x.get(k)) for k in ("text", "result", "evidence")} for x in record["criteria"]]}
    if not record["criteria"]:
        print("[HOLD] 案件に成功条件が書かれていない。fail で理由を残す", file=sys.stderr)
        return 2
    cases.finish(c["key"], "confirm", "成功条件を全部確認しました。内容を見て、完了にするかを決めてください。", check=record, digest=evidence(env.root / c["layer"], record),
                 criteria=[{"text": x["text"], "evidence": x["evidence"]} for x in record["criteria"]])
    print("画面に確認の結果を出した。本人がもう一度決めると、次の反映で完了になる")
    return 0


def redo(root: Path) -> list[dict]:
    """差し戻しで足したやり直しのうち、まだ終わっていないもの"""
    left = {k for k, v in cases.rework(root).items() if v in ("pending", "in_progress")}
    return [c for c in cases.records() if c["key"] in left]


def show(items: list[dict], again: list[dict]) -> None:
    if again:
        print(f"終わっていないやり直し {len(again)}件\n")
        for c in again:
            print(f"- key: {c['key']}\n  案件: {c['case']}（{c['scope']}）\n  場所: {c['layer']} の {c['result']['task']}\n  直す内容（原文）: {c['reason']}")
        print()
    if not items:
        return print("待っている選択は無い")
    print(f"待っている選択 {len(items)}件\n")
    for c in items:
        print(f"- key: {c['key']}\n  案件: {c['case']}（{c['scope']}）\n  場所: {c['layer']}\n  対象: {c['title']}\n  選択: {quote(c)}（{c['at'][:16]}）")
        if c["choice"] == "complete":
            print("  手順: 成功条件を1つずつ成果物で確認し、checked か fail を呼ぶ")


def environment(root: Path, c: dict, args):
    """成果の受け取り・差し戻しは案件のファイルだけを書くので、Registry とステータス点検の道具が無くても動く"""
    today = date.fromisoformat(args.today) if args.today else date.today()
    if c["kind"] == "review":
        return SimpleNamespace(root=root, today=today, lifecycle=cc.load("project_lifecycle", cc.DB_DIR / "project_lifecycle.py"))
    return cc.Env(root, Path(args.db) if args.db else None, today)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Apply the owner's choices from the decision screen, one at a time.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=None, help="リポジトリのルート（既定は導入先のリポジトリか今のフォルダ）")
    common.add_argument("--db", default=None, help="Registry の DB（既定は共通の関数で決める）")
    common.add_argument("--today", default=None, help="YYYY-MM-DD（試験用）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("start", "list", "apply", "checked", "fail", "rework-note"):
        p = sub.add_parser(name, parents=[common])
        if name not in ("start", "list"):
            p.add_argument("--key", required=True)
        if name == "apply":
            p.add_argument("--yes", action="store_true", help="書く（無ければ予定だけ）")
        if name == "checked":
            p.add_argument("--check", required=True)
        if name in ("fail", "rework-note"):
            p.add_argument("--reason", required=True)
    a = ap.parse_args(argv)
    root = cc.load("ppm_files", HERE.parent / "ppm" / "ppm_files.py").find_root(a.root).resolve()
    if not connect(root):
        print("「決めること」の画面を入れていないので、反映するものは無い（入れ方は AI-PLC の experimental/decision-inbox/README.md）")
        return 0
    if a.cmd == "list":
        show(pending(), redo(root))
        return 0
    with cases.lock(wait=20) as got:
        if not got:
            print("[次の回へ] 別の反映が動いている", file=sys.stderr)
            return 3
        if a.cmd == "start":
            put(inbox.state_dir() / "reflect.json", {"at": inbox.now()})
            for c in pending():
                settle(c)
            show(pending(), redo(root))
            return 0
        c = next((c for c in cases.records() if c["key"] == a.key), None)
        if not c:
            print(f"[HOLD] {a.key} という選択は無い", file=sys.stderr)
            return 2
        if a.cmd in ("fail", "rework-note") and not cc.one_line(a.reason):
            print("[HOLD] 理由が空", file=sys.stderr)
            return 2
        if a.cmd == "rework-note":
            if a.key not in {x["key"] for x in redo(root)}:
                print("[HOLD] 残っているやり直しではない", file=sys.stderr)
                return 2
            note(c, cc.one_line(a.reason))
            print("理由を画面に出した")
            return 0
        if c["result"]:
            print(f"[HOLD] {a.key} はもう終わっている（{c['result']['state']}）", file=sys.stderr)
            return 2
        if a.cmd == "fail":
            if side(a.key, "j").exists():
                print("[HOLD] 反映の途中で止まっている。先に apply で続きをする", file=sys.stderr)
                return 2
            cases.finish(a.key, "failed", cc.one_line(a.reason))
            print("反映できない理由を画面に出した")
            return 0
        try:
            env = environment(root, c, a)
        except Exception as exc:
            note(c, f"反映の準備ができませんでした（{cc.one_line(exc)[:200]}）。次の回にもう一度試します。")
            print(f"[次の回へ] {exc}", file=sys.stderr)
            return 3
        return checked(env, c, Path(a.check)) if a.cmd == "checked" else apply(env, c, a.yes)


if __name__ == "__main__":
    raise SystemExit(main())
