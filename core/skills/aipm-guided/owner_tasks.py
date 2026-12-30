"""自分（持ち主）が関わる未完了 Task の判定。読むだけで何も書かない。

- 「自分が関わる」= Task の owner 欄に、設定 `.ai-plc/config.yaml` の `ppm.owner_words`（既定: 本人・user・human）のどれかを
  含む（大文字小文字は問わない）。「user・AI」のような共同の書き方も含める。日次の入口（ppm-status の owner_open_count.py）と同じ決まり
- 未完了 = status が completed・done・cancelled・dropped・完了・deferred のどれでもない（blocked は数える）
- 運用タスク（recurrence のある Task）は completed にならないので数えない
"""
from __future__ import annotations

from pathlib import Path

DEFAULT_WORDS = ("本人", "user", "human")
NOT_OPEN = frozenset({"completed", "done", "cancelled", "dropped", "完了", "deferred"})


def owner_words(root=None):
    """設定の owner_words。設定が無い・読めない・形が違うときは既定。"""
    import yaml
    root = Path(root) if root else Path(__file__).resolve().parents[3]
    try:
        words = yaml.safe_load((root / ".ai-plc" / "config.yaml").read_text(encoding="utf-8"))["ppm"]["owner_words"]
    except (OSError, UnicodeError, yaml.YAMLError, KeyError, TypeError):
        return DEFAULT_WORDS
    words = tuple(w for w in words if isinstance(w, str) and w.strip()) if isinstance(words, list) else ()
    return words or DEFAULT_WORDS


def takes_part(task, words=None) -> bool:
    """Task 1件（backlog.yaml の tasks の dict）の owner 欄に、自分の語があるか。"""
    owner = str(task.get("owner") or "").lower() if isinstance(task, dict) else ""
    return any(w.lower() in owner for w in (words or owner_words()))


def is_owner_open_task(task, words=None) -> bool:
    """自分が関わる未完了 Task か。"""
    if not isinstance(task, dict) or task.get("recurrence"):
        return False
    if str(task.get("status") or "").strip().lower() in NOT_OPEN:
        return False
    return takes_part(task, words)
