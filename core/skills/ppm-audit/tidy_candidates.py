"""片づける候補（止まっている案件・閉じ忘れの案件）の判定。close_candidates.py と Registry ビューア（実験版）が使う。読むだけ。

ステータス点検（aiplc_status_audit.py）の候補のうち、次の2つだけを出す。
- 30日以上更新が無い案件（stale）。運用タスク（週次など）の遅れだけで出たものは、動いている案件なので出さない
- タスクが全部終わって7日たっても閉じていない案件（all_tasks_done_unclosed）
- どちらも、終えていない運用タスクがあるときは、30日以上なにも記録されていない場合だけ出す（1回分の記録も更新に数える）
「続ける」と決めた案件は、記録の tidy_keep_until の日まで出さない。中止した案件は出さない。

点検の道具の版によって、運用タスクと中止した案件の扱いが違う。ここで backlog.yaml を直接見て数えるので、どの版でも同じ結果になる。
"""
from __future__ import annotations

from datetime import date, datetime

STALE, ALL_DONE = "stale", "all_tasks_done_unclosed"
JUST_DONE_DAYS, STALE_DAYS = 7, 30
KEEP_FIELD = "tidy_keep_until"
TERMINAL = {"completed", "done", "cancelled", "dropped", "完了"}


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def log_entries(layer) -> list[dict]:
    """案件の記録（backlog の refactoring_log と、backlog の無い案件の intent の review_log）"""
    out = []
    for data, key in ((layer.backlog, "refactoring_log"), (layer.intent, "review_log")):
        rows = data.get(key) if isinstance(data, dict) else None
        out += [x for x in rows if isinstance(x, dict)] if isinstance(rows, list) else []
    return out


def kept_until(layer) -> date | None:
    return max(filter(None, (_date(x.get(KEEP_FIELD)) for x in log_entries(layer))), default=None)


def running(layer) -> list[str]:
    """終えていない運用タスク（recurrence があり retired_at の無いもの）の ID"""
    return [str(t.get("id", t.get("task_id"))) for t in layer.raw_tasks if t.get("recurrence") and not t.get("retired_at")]


def normal_statuses(layer) -> list:
    """運用タスクを除いたタスクの status"""
    if len(layer.raw_tasks) == len(layer.tasks):
        return [s for (_, s, _), t in zip(layer.tasks, layer.raw_tasks) if not t.get("recurrence")]
    return [s for _, s, _ in layer.tasks]  # 点検の道具が、もう運用タスクを除いている版


def last_run(layer) -> date | None:
    days = []
    for t in layer.raw_tasks:
        runs = t.get("runs")
        days += [_date(r.get("date") if isinstance(r, dict) else r) for r in runs] if isinstance(runs, list) else []
    return max(filter(None, days), default=None)


def judge(candidates, layer, today: date, ignore_keep: bool = False) -> dict | None:
    """1つの案件の点検の候補の一覧から、片づける候補なら理由の材料を返す。候補でなければ None"""
    if layer is None or layer.status == "cancelled":
        return None
    keep = kept_until(layer)
    if keep and keep >= today and not ignore_keep:
        return None
    statuses, looping, run = normal_statuses(layer), bool(running(layer)), last_run(layer)
    left = sum(1 for s in statuses if s not in TERMINAL)
    for c in candidates or []:
        if not c.get("primary") or not c.get("layer_path") or c["kind"] not in (ALL_DONE, STALE):
            continue
        if str((c.get("registry") or {}).get("status")) == "cancelled":
            continue
        days = c.get("days_since_touch") or 0
        if run and run <= today:
            days = min(days, (today - run).days)
        done = bool(statuses) and not left
        if days >= (JUST_DONE_DAYS if done and not looping else STALE_DAYS):
            return {"days": days, "all_done": done and not looping, "recurring": looping, "total": len(statuses), "open": left}
    return None
