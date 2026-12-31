#!/usr/bin/env python3
"""drive_inbox — Drive のコネクタで読む情報源（kind: drive_connector）の新着の会議を一覧にする（/ppm-capture inbox が使う）。

Drive を読むのはセッションの AI（Drive のコネクタ）で、このスクリプトは Drive に触らない。
  query  設定からフォルダと「いつ以降を探すか」を返す。AI はこれでコネクタの検索を呼ぶ。
  scan   コネクタの検索結果（応答の JSON そのまま）を受け取り、重複をまとめ、題名から人事・経営の会議を分け、
         前に見た会議を外して一覧にする。--write で見た会議を state に残す。
  mark   1件を「取り込んだ」「扱わない」にする（次回の一覧から外れる）。
         --reveal は、利用者が指定した「題名だけ」の会議の file_id を返す（利用者の言葉が要る）。
  status state の件数だけを出す（題名は出さない）。

state は .ai-plc/drive_inbox_state.json（git に入れない・0600）。題名とファイルの ID は state と標準出力にだけ出る。
検索結果の JSON はリポジトリの外（スクラッチ）に置くか標準入力で渡す（リポジトリの中のパスは断る）。
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "plc-meeting"))
import meetings_store as ms  # noqa: E402  会議の置き方・設定・lock は plc-meeting と共通

STATE_REL = Path(".ai-plc/drive_inbox_state.json")
KIND = "drive_connector"
DOC_MIME = "application/vnd.google-apps.document"
DUP_WINDOW_SEC = 120          # 同じ題名でこの秒数以内に作られた文書は同じ会議の重複とみなす
OVERLAP_HOURS = 24            # 前回の確認時刻からこの時間だけ戻して探す（取りこぼしを防ぐ。重複は state で外す）
# 初回にさかのぼる日数は設定の defaults.lookback_days（無ければ meetings_store の既定）

# 題名に含まれたら本文を自動で読まない語（設定の exclude.sensitive_title_patterns で置き換え、exclude.title_patterns で足せる）。
# 照合は NFKC でそろえて小文字にし、空白・ハイフン・下線を除いた形でも行う（「１ｏｎ１」「1-on-1」も当たる）
DEFAULT_SENSITIVE_PATTERNS = [
    "1on1", "1:1", "1対1", "one on one", "ワンオンワン", "報酬", "評価", "査定", "人事", "面談", "面接",
    "採用", "選考", "候補者", "オファー", "offer", "interview", "hiring", "recruit", "給与", "賞与", "ボーナス", "昇給", "昇格",
    "降格", "年収", "異動", "休職", "懲戒", "解雇", "退職", "個人",
    "salary", "compensation", "performance", "evaluation",
    "経営", "役員", "取締役", "board", "株主", "資金調達", "m&a",
]
# 語の境目でだけ当てる短い語（「hr」が「three」に当たらないように）
DEFAULT_SENSITIVE_WORDS = ["hr"]
# 題名の形で本文を自動で読まないもの（設定の exclude.sensitive_title_regex で置き換えられる）。
# 既定は2人の名前だけの題名（「A / B」「A×B」「A・B」「A * B」「A <> B」「A x B」「A _ B」「A - B」「A vs B」「A and B」「AとB」）。
# 当たり過ぎてもよい（読まない側に倒す）
_SEP = r"(?:\s*[/／×✕＊*|｜・]\s*|\s*<>\s*|\s+(?:[xX_&＆\-–—]|vs\.?|and)\s+)"
_WORK_WORDS = ("follow|up|check|in|kick|off|design|review|weekly|daily|monthly|sync|planning|plan|sprint|re|co|pre|post|"
               "org|team|meeting|mtg|demo|qa|dev|biz|ops|all|hands|on|boarding|stand|standup|retro|pmo|ai|pm|po|"
               "sales|marketing|product|project|roadmap|strategy|interview|workshop|training|release|launch|update|report")
DEFAULT_SENSITIVE_REGEX = [rf"(?i)^[^/／×✕＊*|｜・<>\s]{{1,20}}(?:\s[^/／×✕＊*|｜・<>\s]{{1,20}})?{_SEP}[^/／×✕＊*|｜・<>\s]{{1,20}}(?:\s[^/／×✕＊*|｜・<>\s]{{1,20}})?$",
                           r"^(?:[^\x00-\x7f\s]{1,4}|[A-Za-z.]{2,15})と(?:[^\x00-\x7f\s]{1,4}|[A-Za-z.]{2,15})$",   # 「山田と鈴木」「TaroとJiro」
                           # 「山田 と 鈴木」「Taro と Jiro 定例」。「企画 と 制作 の定例」も当たる（人の名前と形で区別できない）。「ちょっと 相談」のような語は除く
                           r"^(?!(?:.*\s)?(?:ちょっと|ざっと|もっと|ずっと|やっと|きちんと|ちゃんと)\s)\S{1,20}(?:\s\S{1,20})?(?:\s+と\s*|\s*と\s+)\S{1,20}(?:\s\S{1,20})?$",
                           # 「taro-jiro」のような英字2語をハイフンでつないだ題名。よくある業務の語が入る題名（kick-off・design-review など）は除く
                           rf"(?i)^(?!(?:.*[-‐‑−–—])?(?:{_WORK_WORDS})(?:[-‐‑−–—].*)?$)[a-z][a-z0-9_.]{{1,15}}[-‐‑−–—][a-z][a-z0-9_.]{{1,15}}$",
                           r"^[^\x00-\x7f\s]{1,4}[-‐‑−–—][^\x00-\x7f\s]{1,4}$"]   # 「山田-鈴木」
DATE_TAIL = re.compile(r"\s+(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,\s+[A-Z][a-z]{2}\s+\d{1,2},\s+\d{2}$")

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
TACTIQ_TITLE = re.compile(
    r"^(?:\d+\s+)?(?P<name>.*?)\s+(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,\s+"
    r"(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2}),\s+(?P<yy>\d{2})$")


class Hold(Exception):
    """入力か state がおかしい。書かずに止める。"""


def default_root() -> Path:
    """導入先（<repo>/.claude/skills/ppm-capture/ か .cursor/...）ならそのリポジトリ、そうでなければ今のフォルダ。"""
    if HERE.parents[0].name == "skills" and HERE.parents[1].name in (".claude", ".cursor"):
        return HERE.parents[2]
    return Path.cwd().resolve()


def now() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def local_iso(t: datetime) -> str:
    return t.astimezone().isoformat()


def parse_time(s) -> datetime:
    """ISO 8601 を読む。時刻帯が無ければ UTC とみなす。読めなければ ValueError。"""
    if not isinstance(s, str) or not s.strip():
        raise ValueError("時刻が無い")
    t = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def parse_title(raw: str) -> tuple[str, str | None]:
    """Tactiq の題名（'3 <会議名> Thursday, Nov 26, 26'）から (会議名, YYYY-MM-DD) を返す。形が違えば (raw, None)。"""
    raw = (raw or "").strip()
    m = TACTIQ_TITLE.match(raw)
    if not m or m.group("mon") not in MONTHS:
        return raw, None
    try:
        d = datetime(2000 + int(m.group("yy")), MONTHS[m.group("mon")], int(m.group("day")))
    except ValueError:
        return raw, None
    return m.group("name").strip() or raw, d.strftime("%Y-%m-%d")


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").lower()


def _compact(s: str) -> str:
    return re.sub(r"[\s\-_‐‑–—・]+", "", s)


def sensitive_reason(name: str, src: dict, tactiq_form: bool = True, raw_title: str | None = None) -> str | None:
    """本文を自動で読まない理由。当たらなければ None。迷うもの（題名なし・形が違う・設定の誤り）は読まない側に倒す。
    raw_title があれば、先頭の番号を外す前の題名（日付だけ除いたもの）でも判定する（「1 on 1 …」の 1 を番号として落とさない）。"""
    if not (name or "").strip():
        return "題名が無い"
    if not tactiq_form:
        return "題名が「会議名＋日付」（Tactiq の形）ではない"
    if raw_title:
        alt = DATE_TAIL.sub("", raw_title.strip())
        if alt and alt != name:
            r = sensitive_reason(alt, src)
            if r:
                return r
    ex = ms.as_dict(src.get("exclude"))
    pats = ex.get("sensitive_title_patterns")
    if pats is None:
        pats = DEFAULT_SENSITIVE_PATTERNS
    pats = [str(p) for p in ms.as_list(pats) + ms.as_list(ex.get("title_patterns")) if p]
    regs = ex.get("sensitive_title_regex")
    if regs is None:
        regs = DEFAULT_SENSITIVE_REGEX
    n = _norm(name)
    nc = _compact(n)
    for p in pats:
        pn = _norm(p)
        if pn in n or (_compact(pn) and _compact(pn) in nc):
            return f"題名に「{p}」"
    if ex.get("sensitive_title_patterns") is None:
        for w in DEFAULT_SENSITIVE_WORDS:
            if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", n):
                return f"題名に「{w}」"
    for r in ms.as_list(regs):
        try:
            if re.search(str(r), unicodedata.normalize("NFKC", name).strip()):
                return "題名の形（2人の名前など）"
        except re.error:
            return "設定の sensitive_title_regex が正規表現として読めない"
    return None


def lookback_days(cfg: dict) -> int:
    try:
        return max(int(cfg["defaults"]["lookback_days"]), 0)
    except (TypeError, ValueError):
        return ms.DEFAULTS["lookback_days"]


# --- 設定と state ---------------------------------------------------------

def pick_source(cfg: dict, source_id: str | None) -> tuple[str | None, dict | None, str]:
    cands = {k: v for k, v in cfg["sources"].items() if v.get("kind") == KIND}
    if source_id:
        s = cands.get(source_id)
        if not s:
            return None, None, f"情報源 {source_id} は kind: {KIND} として設定に無い"
    else:
        on = {k: v for k, v in cands.items() if v.get("enabled") is True}
        if len(on) != 1:
            return None, None, f"有効な kind: {KIND} の情報源が {len(on)} 件（1件にするか --source で指定）"
        source_id, s = next(iter(on.items()))
    if s.get("enabled") is not True:   # 既定は切。true と書いたときだけ動く
        return source_id, None, f"情報源 {source_id} は enabled: true になっていない"
    fid = str(ms.as_dict(s.get("location")).get("folder_id") or "").strip()
    if not fid or fid.startswith("<"):
        return source_id, None, f"情報源 {source_id} の location.folder_id が未設定"
    return source_id, s, ""


def load_state(root: Path) -> dict:
    p = root / STATE_REL
    if not p.exists():
        return {"version": 1, "sources": {}}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise Hold(f"state を読めない（{type(e).__name__}）。{STATE_REL} を確かめる") from e
    if not isinstance(d, dict) or d.get("version") != 1 or not isinstance(d.get("sources", {}), dict):
        raise Hold(f"state の形か version が違う。{STATE_REL} を確かめる")
    d.setdefault("sources", {})
    need = ("status", "created_at", "title", "sensitive", "meeting_date")
    for sid, st in d["sources"].items():
        if not isinstance(st, dict) or not isinstance(st.get("meetings", {}), dict):
            raise Hold(f"state の情報源 {sid} の形が違う。{STATE_REL} を確かめる")
        for k, m in st.get("meetings", {}).items():
            if (not isinstance(m, dict) or not isinstance(m.get("file_ids"), list) or not m["file_ids"]
                    or any(x not in m for x in need)):
                raise Hold(f"state の会議 {k} の形が違う。{STATE_REL} を確かめる")
            try:
                parse_time(m["created_at"]), parse_time(m.get("last_created_at") or m["created_at"])
            except (ValueError, TypeError, AttributeError) as e:
                raise Hold(f"state の会議 {k} の時刻を読めない。{STATE_REL} を確かめる") from e
    return d


def save_state(root: Path, state: dict) -> None:
    p = root / STATE_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", suffix=".tmp", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(state, ensure_ascii=False, indent=1))
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def src_state(state: dict, sid: str) -> dict:
    st = state["sources"].setdefault(sid, {"last_checked_at": None, "meetings": {}})
    st.setdefault("meetings", {})
    return st


# --- 検索結果の読み取りと重複のまとめ --------------------------------------

def read_response(path: str, root: Path) -> dict:
    """コネクタの応答（{"files": [...], "nextPageToken"?}）を読む。配列だけの JSON も受ける。"""
    if path == "-":
        text = sys.stdin.read()
    else:
        p = Path(path).resolve()
        if p == root.resolve() or root.resolve() in p.parents:
            raise Hold("--files はリポジトリの外（スクラッチ）のパスか - にする（題名と文書の ID が入るため）")
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise Hold(f"--files を読めない（{type(e).__name__}）") from e
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise Hold("--files が JSON として読めない") from e
    if isinstance(data, list):
        return {"files": data, "more": False}
    if not isinstance(data, dict) or "error" in data or not isinstance(data.get("files", []), list):
        raise Hold("--files は検索の応答（files の配列を持つ JSON）ではない。エラーの応答では確認時刻を進めない")
    # files の無い応答（{}）は「結果なし」（コネクタは結果が無いと空の応答を返す）
    return {"files": data.get("files", []), "more": bool(data.get("nextPageToken"))}


def group_files(files: list, folder_id: str | None = None) -> tuple[list[dict], int]:
    """同じ題名で DUP_WINDOW_SEC 以内に作られた文書を1つの会議にまとめる。代表は一番早く作られた文書。
    題名が無い文書はまとめない。返り値は (会議の一覧, 読み飛ばした件数)。"""
    rows, skipped, seen_ids = [], 0, set()
    for f in files:
        if not isinstance(f, dict) or not f.get("id") or f.get("trashed") or f["id"] in seen_ids:
            skipped += 1
            continue
        mt = f.get("mimeType") or ""
        if mt and mt != DOC_MIME:
            skipped += 1
            continue
        if folder_id and f.get("parentId") and f["parentId"] != folder_id:
            skipped += 1          # 設定のフォルダの外の文書（検索の条件が違う）
            continue
        try:
            ct = parse_time(f.get("createdTime"))
        except (ValueError, TypeError, AttributeError):
            skipped += 1
            continue
        seen_ids.add(f["id"])
        title = f.get("title") if isinstance(f.get("title"), str) else f.get("name")
        rows.append(((title or "").strip() if isinstance(title, str) else "", ct, str(f["id"])))
    rows.sort(key=lambda r: (r[0], r[1]))
    groups: list[dict] = []
    for title, ct, fid in rows:
        g = groups[-1] if groups else None
        if (title and g and g["raw_title"] == title
                and (ct - g["last_created"]).total_seconds() <= DUP_WINDOW_SEC):
            g["file_ids"].append(fid)
            g["last_created"] = ct
            continue
        groups.append({"raw_title": title, "created": ct, "last_created": ct, "file_ids": [fid]})
    groups.sort(key=lambda g: g["created"])
    return groups, skipped


def find_known(st: dict, g: dict) -> str | None:
    """state にある同じ会議の key。文書の ID が重なるか、同じ題名で作成時刻が DUP_WINDOW_SEC 以内。"""
    for k, m in st["meetings"].items():
        if set(m["file_ids"]) & set(g["file_ids"]):
            return k
    if not g["raw_title"]:
        return None
    for k, m in st["meetings"].items():
        if m.get("raw_title") == g["raw_title"]:
            try:
                lo = parse_time(m["created_at"])
                hi = parse_time(m.get("last_created_at") or m["created_at"])
                if (lo - g["last_created"]).total_seconds() <= DUP_WINDOW_SEC and \
                        (g["created"] - hi).total_seconds() <= DUP_WINDOW_SEC:
                    return k
            except ValueError:
                continue
    return None


def group_key(g: dict) -> str:
    return "m-" + hashlib.sha256(g["file_ids"][0].encode("utf-8")).hexdigest()[:10]


# --- コマンド -------------------------------------------------------------

def cmd_query(root: Path, a) -> int:
    cfg = ms.load_config(root)
    sid, src, why = pick_source(cfg, a.source)
    if not src:
        print(json.dumps({"ok": False, "reason": why, "config_notes": cfg["notes"]}, ensure_ascii=False, indent=1))
        return 0   # 未設定は止めない（1行の案内だけ）
    st = src_state(load_state(root), sid)
    if a.since:
        try:
            raw = a.since if "T" in a.since else a.since + "T00:00:00"
            since = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if not since.tzinfo:
                since = since.astimezone()   # 時刻帯の無い指定は、このパソコンの時刻帯とみなす
        except ValueError as e:
            raise Hold("--since は YYYY-MM-DD か ISO 8601") from e
        basis = "--since"
    elif st.get("last_checked_at"):
        try:
            since = parse_time(st["last_checked_at"]) - timedelta(hours=OVERLAP_HOURS)
        except ValueError as e:
            raise Hold(f"state の last_checked_at を読めない。{STATE_REL} を確かめる") from e
        basis = f"前回の確認から {OVERLAP_HOURS} 時間戻す"
    else:
        days = lookback_days(cfg)
        since = now() - timedelta(days=days)
        basis = f"初回（{days} 日さかのぼる）"
    since_utc = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fid = str(src["location"]["folder_id"]).strip()
    q_fid = fid.replace("\\", "\\\\").replace("'", "\\'")
    out = {
        "ok": True, "source": sid, "folder_id": fid,
        "query": f"parentId = '{q_fid}' and createdTime > '{since_utc}'",
        "order_by": "modifiedTime desc", "page_size": 100, "exclude_content_snippets": True,
        "since": local_iso(since), "since_basis": basis,
        "note": "題名と日時だけを取る（本文は読まない）。応答の JSON はそのままリポジトリの外（スクラッチ）に置いて "
                "scan --files に渡す。nextPageToken があれば続きを取り、ページごとに scan --write する"
                "（会議はページごとに残り、確認時刻は続きの無い最後のページで進む）",
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def cmd_scan(root: Path, a) -> int:
    cfg = ms.load_config(root)
    sid, src, why = pick_source(cfg, a.source)
    if not src:
        print(json.dumps({"ok": False, "reason": why}, ensure_ascii=False, indent=1))
        return 0
    resp = read_response(a.files, root)
    warnings: list[str] = []
    advance = bool(a.write) and (not resp["more"] or a.more_pages_done)
    if a.write and not advance:
        warnings.append("続きのページがある（nextPageToken）。会議は残したが確認時刻は進めていない。続きを取って scan --write する")
    with ms.workspace_lock(root, wait=True):
        state = load_state(root)
        st = src_state(state, sid)
        ts = now().isoformat()
        groups, skipped = group_files(resp["files"], str(src["location"]["folder_id"]).strip())
        if skipped:
            warnings.append(f"会議の文書として読めない項目を {skipped} 件読み飛ばした")
        if not resp["files"]:
            warnings.append("検索結果が 0 件（会議が無かったのか、検索が違うのかを確かめる）")
        new_keys: list[str] = []
        for g in groups:
            known = find_known(st, g)
            if known:
                m = st["meetings"][known]
                for f in g["file_ids"]:
                    if f not in m["file_ids"]:
                        m["file_ids"].append(f)
                last = local_iso(g["last_created"])
                if g["last_created"] > parse_time(m.get("last_created_at") or m["created_at"]):
                    m["last_created_at"] = last
                if g["raw_title"] != m.get("raw_title"):   # 題名が変わった。新しい題名でも判定する（読まない側にだけ動かす）
                    name, date = parse_title(g["raw_title"])
                    reason = sensitive_reason(name, src, tactiq_form=date is not None, raw_title=g["raw_title"])
                    if reason:
                        m["sensitive"], m["sensitive_reason"] = True, reason
                    m.update(title=name, raw_title=g["raw_title"], tactiq_form=date is not None, updated_at=ts)
                    if date:
                        m["meeting_date"] = date
                continue
            name, date = parse_title(g["raw_title"])
            key = group_key(g)
            if key in st["meetings"]:
                raise Hold(f"会議の key がぶつかった（{key}）。state を確かめる")
            reason = sensitive_reason(name, src, tactiq_form=date is not None, raw_title=g["raw_title"])
            st["meetings"][key] = {
                "title": name, "raw_title": g["raw_title"],
                "meeting_date": date or g["created"].astimezone().strftime("%Y-%m-%d"),
                "tactiq_form": date is not None,
                "created_at": local_iso(g["created"]),
                "last_created_at": local_iso(g["last_created"]),
                "file_ids": list(g["file_ids"]), "sensitive": bool(reason), "sensitive_reason": reason,
                "status": "pending", "first_seen_at": ts, "updated_at": ts,
            }
            new_keys.append(key)
        items = []
        for key, m in sorted(st["meetings"].items(), key=lambda kv: parse_time(kv[1]["created_at"])):
            if m["status"] != "pending":
                continue
            # 設定を変えた後も効くよう、一覧のたびに判定し直す。前に「読まない」とした会議は読まないまま
            reason = sensitive_reason(m["title"], src, tactiq_form=m.get("tactiq_form", True),
                                      raw_title=m.get("raw_title"))
            if reason and not m["sensitive"]:
                m["sensitive"], m["sensitive_reason"] = True, reason
            sens = bool(m["sensitive"] or reason)
            items.append({
                "key": key, "title": m["title"] or "（題名なし）", "meeting_date": m["meeting_date"],
                "state": "new" if key in new_keys else "pending",
                "sensitive": sens, "sensitive_reason": m.get("sensitive_reason") or reason,
                "duplicates": len(m["file_ids"]),
                # 題名だけの会議は、利用者が指定する（mark --reveal）まで file_id を出さない
                "file_id": None if sens else m["file_ids"][0],
            })
        if a.write:
            if advance:
                st["last_checked_at"] = ts
            save_state(root, state)
    out = {
        "ok": True, "source": sid, "written": bool(a.write), "more_pages": resp["more"],
        "new": len(new_keys), "pending_before": len(items) - len(new_keys),
        "readable": sum(1 for i in items if not i["sensitive"]),
        "title_only": sum(1 for i in items if i["sensitive"]),
        "warnings": warnings, "items": items,
    }
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    print(f"新着 {out['new']} 件・前から未処理 {out['pending_before']} 件"
          f"（本文を読める {out['readable']}・題名だけ {out['title_only']}）"
          + ("" if a.write else "  ※ --write なし（state に残していない）"))
    for w in warnings:
        print(f"  注意: {w}")
    if resp["more"] and not a.write:
        print("  注意: 続きのページがある（nextPageToken）")
    for i in items:
        tag = "題名だけ" if i["sensitive"] else "読める"
        mark = "新" if i["state"] == "new" else "前"
        why_s = f"（{i['sensitive_reason']}）" if i["sensitive"] else ""
        print(f"- [{mark}] {i['meeting_date']} {i['title']} — {tag}{why_s}・文書 {i['duplicates']} 件 [{i['key']}]")
    return 0


def cmd_mark(root: Path, a) -> int:
    with ms.workspace_lock(root, wait=True):
        state = load_state(root)
        hit = [(sid, st) for sid, st in state["sources"].items() if a.key in st.get("meetings", {})]
        if len(hit) != 1:
            why = f"key {a.key} が state に無い" if not hit else f"key {a.key} が複数の情報源にある"
            print(json.dumps({"ok": False, "reason": why}, ensure_ascii=False))
            return 2
        m = hit[0][1]["meetings"][a.key]
        ts = now().isoformat()
        if a.reveal:
            quote = (a.approved_quote or "").strip()
            if not quote:
                print(json.dumps({"ok": False, "reason": "--reveal には利用者の言葉（--approved-quote）が要る"}, ensure_ascii=False))
                return 2
            m.setdefault("reveals", []).append({"at": ts, "approved_quote": quote})
            save_state(root, state)
            print(json.dumps({"ok": True, "key": a.key, "file_id": m["file_ids"][0], "title": m["title"]}, ensure_ascii=False))
            return 0
        if a.expect_status and m.get("status") != a.expect_status:
            print(json.dumps({"ok": False, "reason": f"今の状態は {m.get('status')}（{a.expect_status} を想定）。別の回で処理済みかもしれないので書き換えない",
                              "status": m.get("status")}, ensure_ascii=False))
            return 2
        m["status"] = a.status
        m["updated_at"] = ts
        if a.item_id:
            m["item_id"] = a.item_id
        if a.note:
            m["note"] = a.note
        save_state(root, state)
    print(json.dumps({"ok": True, "key": a.key, "status": a.status}, ensure_ascii=False))
    return 0


def cmd_status(root: Path, a) -> int:
    state = load_state(root)
    if getattr(a, "key", None):
        for st in state["sources"].values():
            m = st.get("meetings", {}).get(a.key)
            if m:
                print(json.dumps({"ok": True, "key": a.key, "status": m["status"]}, ensure_ascii=False))
                return 0
        print(json.dumps({"ok": False, "reason": f"key {a.key} が state に無い"}, ensure_ascii=False))
        return 2
    out = {}
    for sid, st in state["sources"].items():
        c: dict[str, int] = {}
        for m in st.get("meetings", {}).values():
            c[m["status"]] = c.get(m["status"], 0) + 1
        out[sid] = {"last_checked_at": st.get("last_checked_at"), "counts": c}
    print(json.dumps({"ok": True, "sources": out}, ensure_ascii=False, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=None, help="リポジトリのルート（既定は、このスキルを入れたリポジトリ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("query")
    q.add_argument("--source")
    q.add_argument("--since", help="YYYY-MM-DD か ISO 8601。指定が無ければ前回の確認から")
    s = sub.add_parser("scan")
    s.add_argument("--source")
    s.add_argument("--files", required=True, help="コネクタの応答の JSON のパス（リポジトリの外。- は標準入力）")
    s.add_argument("--write", action="store_true", help="見た会議と確認時刻を state に残す")
    s.add_argument("--more-pages-done", action="store_true", help="続きのページをすべて scan 済み（nextPageToken があっても確認時刻を進める）")
    s.add_argument("--json", action="store_true")
    m = sub.add_parser("mark")
    m.add_argument("--key", required=True)
    g = m.add_mutually_exclusive_group(required=True)
    g.add_argument("--status", choices=["imported", "dismissed", "pending"])
    g.add_argument("--reveal", action="store_true", help="利用者が指定した題名だけの会議の file_id を返す")
    m.add_argument("--approved-quote", help="--reveal のとき必須。利用者がその会議を指定した言葉の原文")
    m.add_argument("--item-id", help="取り込んだ会議の Tactiq の id（台帳と突き合わせるため）")
    m.add_argument("--note")
    m.add_argument("--expect-status", choices=["imported", "dismissed", "pending"],
                   help="今の状態がこれでなければ書き換えずに止まる（別の回で処理済みの会議を上書きしない）")
    stp = sub.add_parser("status")
    stp.add_argument("--key", help="この会議の今の状態だけを返す")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else default_root()
    try:
        return {"query": cmd_query, "scan": cmd_scan, "mark": cmd_mark, "status": cmd_status}[a.cmd](root, a)
    except Hold as e:
        print(f"[HOLD] {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
