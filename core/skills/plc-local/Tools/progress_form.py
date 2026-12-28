"""LocalLLM限定の案件で、いつもの AI の側へ戻す進捗の形。決まった選択肢・数・日付だけで、文を書ける項目は無い。
書く側（local_side.py）と読む側（restricted.py）の両方がこれを通す。断るときも、違っていた中身は表示しない"""
import datetime, hashlib, json, os, re, stat

STATUS = ("pending", "in_progress", "completed", "blocked")
WHOLE = ("none", "ok", "ng")
SHARED = os.path.join("/Users", "Shared", "localllm")  # Mac の利用者どうしの共有フォルダの中
ID = r"[A-Za-z0-9][A-Za-z0-9_-]*"


class Stop(Exception):
    pass


def fixed(case):
    """渡した枠のうち、LLM が変えてはいけない所"""
    return {**{k: case[k] for k in ("case_id", "name", "goal", "done_when")},
            "tasks": [{k: t[k] for k in ("id", "name", "depends_on", "output", "done_when")} for t in case["tasks"]]}


def mark(case):
    return hashlib.sha256(json.dumps(fixed(case), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def verify(p, frame, today=None):
    """進捗 p が、渡した枠 frame に対する決まった形かを調べる。1つでも違えば止める"""
    today = today or datetime.date.today()

    def need(ok, what):
        if not ok:
            raise Stop(f"進捗の{what}が決まった形ではない（中身は表示しない）")
    need(type(p) is dict and set(p) == {"case_id", "frame", "date", "whole", "tasks"}, "項目")
    need(p["case_id"] == frame["case_id"], "案件のID")
    need(p["frame"] == mark(frame), "枠の番号")
    try:
        d = datetime.date.fromisoformat(p["date"])
    except (TypeError, ValueError):
        d = None
    need(d and d.isoformat() == p["date"] and frame["given"] <= p["date"] <= today.isoformat(), "日付")
    need(type(p["whole"]) is str and p["whole"] in WHOLE, "全体の確認")
    ids = {t["id"]: len(t["done_when"]) for t in frame["tasks"]}
    need(type(p["tasks"]) is dict and set(p["tasks"]) == set(ids), "タスクのID")
    for i, t in p["tasks"].items():
        need(type(t) is dict and set(t) == {"status", "ok"}, "タスクの項目")
        need(type(t["status"]) is str and t["status"] in STATUS, "状態")
        need(type(t["ok"]) is int and 0 <= t["ok"] <= ids[i], "合格した数")
        need(t["status"] != "completed" or t["ok"] == ids[i], "状態と合格した数の組")
    need(p["whole"] == "none" or all(t["status"] == "completed" for t in p["tasks"].values()), "全体の確認")
    return p


def read_json(path, what):
    """リンクや大きすぎるもの、同じ項目が2回あるものは読まない"""
    def once(pairs):
        if len({k for k, _ in pairs}) != len(pairs):
            raise ValueError
        return dict(pairs)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > 200_000:
                raise ValueError
            return json.loads(f.read().decode("utf-8"), object_pairs_hook=once)
    except FileNotFoundError:
        raise Stop(f"{what}がまだ無い")
    except (OSError, ValueError, RecursionError):
        raise Stop(f"{what}を読めない（中身は表示しない）")


def write_json(path, data):
    tmp = f"{path}.tmp"
    if os.path.lexists(tmp):
        os.unlink(tmp)
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "w", encoding="utf-8") as f:
        os.fchmod(f.fileno(), 0o644)  # umask によらず、もう一方の利用者が読めるようにする
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def good_id(v):
    return isinstance(v, str) and re.fullmatch(ID, v) is not None
