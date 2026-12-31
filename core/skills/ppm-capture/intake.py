#!/usr/bin/env python3
"""intake — ppm-capture の「文脈の取り込み」。

任意の文脈（会議の文字起こし・メモ）を受け取り、
  classify   入力の形を判定（task=1行のやること → 今までの振り分け / context=長い文脈 → ここ）
  candidates Registry（読むだけ）と TODO の一覧から当て先の案件の候補を最大3件＋「どれでもない」
  draft      下書きを .ai-plc/inbound_drafts/ に置く（Layer・Stock・TODO の一覧には書かない）
  apply      利用者の OK の後、下書きを当てた Layer の Documents/meetings（または intake）へ書く
Registry は読み取り専用で開く。候補を推測で1件に決めない。
会議の置き方・公開範囲・LocalLLM 限定の守りは plc-meeting の meetings_store、案件の当て方は ppm-collection の project_match と共通。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
for _d in ("ppm", "ppm-collection", "plc-meeting"):
    sys.path.insert(0, str(HERE.parent / _d))
sys.path.insert(0, str(HERE))
import collect as pc  # noqa: E402  Registry の開き方（読み取り専用）
import meetings_store as ms  # noqa: E402
import ppm_files  # noqa: E402
import project_match as pm  # noqa: E402
from drive_inbox import default_root  # noqa: E402

DRAFTS_REL = Path(".ai-plc/inbound_drafts")
TASK_MAX_CHARS = 120


def _norm_layer(root: Path, url) -> str | None:
    """Registry や TODO の一覧の Layer のパスを、リポジトリ相対の Flow/… に直す。Flow の下でなければ None。"""
    if not url or "://" in str(url):
        return None
    try:
        rel = ms.repo_rel(root, root / str(url).strip())   # 絶対パスならそのまま使われる
    except (OSError, ValueError):
        return None
    return rel if rel and rel.startswith("Flow/") else None


def read_input(args) -> tuple[str, str | None]:
    if getattr(args, "file", None):
        p = Path(args.file)
        return p.read_text(encoding="utf-8"), p.name
    if getattr(args, "text", None):
        return args.text, None
    data = sys.stdin.read()
    return data, None


TACTIQ_META = re.compile(r"^(Created by|Participants|Attendees|Date|Duration)\s*:", re.I)


def first_content_line(body: str) -> str:
    """案内行（Date:・Created by: など）を飛ばした最初の行。題名の代わりに使う。"""
    return next((s for s in (ln.strip() for ln in body.splitlines()) if s and not TACTIQ_META.match(s)), "")


# --- classify ------------------------------------------------------------

def classify(text: str, from_file: bool) -> dict:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    n = len(text.strip())
    looks_meeting = bool(re.search(r"^Date:|tactiq|^[^\n]{1,30}:\s", text, re.M | re.I))
    if not from_file and len(lines) >= 3 and not looks_meeting and all(len(ln.strip()) <= 40 for ln in lines):
        kind, reason = "unsure", "短い行だけが3行以上 → やることの一覧なら1件ずつ振り分ける。メモなら文脈"
    elif from_file or len(lines) >= 3 or n > TASK_MAX_CHARS:
        kind, reason = "context", "ファイル／3行以上／120字超 → 文脈"
    elif looks_meeting or n > 80:
        kind, reason = "unsure", "短いが議事録の断片に見える／80字超 → 利用者に1問（やることか文脈か）"
    else:
        kind, reason = "task", "1〜2行の短い文 → やること（今までの振り分け）"
    return {"kind": kind, "lines": len(lines), "chars": n, "reason": reason}


# --- candidates ----------------------------------------------------------

STOP = pm.STOP
TOKEN = pm.TOKEN


def tokens(text: str) -> list[str]:
    return pm.tokens(text)


def todo_layers(root: Path, notes: list[str] | None = None) -> set[str]:
    """TODO の一覧の進行中の節にある案件の Layer のパス。一覧が無い・読めないときは空（候補は出せる）。"""
    try:
        r, c = ppm_files.context(root, warn=lambda _m: None)
        todo = ppm_files.read_todo(r, c)
        return {x for x in (_norm_layer(root, la) for la in ppm_files.inflight_layers(todo)) if x} if todo else set()
    except (OSError, ValueError) as e:
        if notes is not None:
            notes.append(f"TODO の一覧を読めない（{type(e).__name__}）。進行中の加点は使わない")
        return set()


def source_problem(cfg: dict, source: str) -> dict | None:
    """公開範囲を設定で確かめられない情報源なら、止める理由を返す。company とみなして進めない。"""
    if cfg.get("unreadable"):
        why = "／".join(n.replace("。読まずに続ける", "") for n in cfg["notes"])
        return {"ok": False, "error": "CONFIG_UNREADABLE",
                "reason": f"公開範囲が分からないので進めない: {why}。{ms.CONFIG_REL} を直す（version: 1 が要る）か、使わないならファイルを外す"}
    if source != "manual" and source not in cfg["sources"]:
        return {"ok": False, "error": "SOURCE_UNKNOWN", "reason": f"情報源 {source} が {ms.CONFIG_REL} に無い。公開範囲が分からないので進めない（id を確かめる。手で渡した文脈なら --source を付けない）"}
    return None


def _source_visibility(cfg: dict, source: str) -> str | None:
    s = cfg["sources"].get(source)
    return (s.get("visibility") or cfg["defaults"]["visibility"]) if s else None


GENERIC_TITLES = {"untitled", "meetingtranscription", "meeting", "mtg", "会議", "打ち合わせ", "定例", "定例会", "週次定例",
                  "ミーティング", "weekly", "weeklysync", "sync", "standup"}
_DATE_WORDS = re.compile(r"(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+[a-z]{3}\s+\d{1,2},\s+\d{2,4}")
_ISO_DATE = re.compile(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}")
HISTORY_DAYS = 120   # これより前の取り込みは履歴に使わない（担当の案件が替わった後に古い案件を出し続けない）


def title_key(title: str | None) -> str | None:
    """同じ会議の題名かを比べるための形。日付（Tactiq の「Friday, Sep 11, 26」・YYYY-MM-DD）、括弧の中（会議室の名前・
    「週次」など）、片方だけ残った括弧とその手前、空白・記号、末尾の番号を除く。
    短すぎる題名・どの会議にも付く題名（Meeting Transcription など）・1on1 は None（履歴に使わない）。"""
    t = unicodedata.normalize("NFKC", str(title or "")).lower()
    t = _DATE_WORDS.sub(" ", t)
    t = _ISO_DATE.sub(" ", t)
    t = re.sub(r"[(\[【〔][^)\]】〕]*[)\]】〕]", "", t)
    t = re.sub(r"^[^(\[【〔)\]】〕]{0,8}[)\]】〕]", "", t.strip())   # clean_title が先頭の [ を落とした「週次] …」の形
    t = re.sub(r"[\s\-_/・:：,.、。#*|()\[\]【】〔〕]+", "", t)
    t = re.sub(r"\d+$", "", t)
    if len(t) < 3 or t in GENERIC_TITLES or "1on" in t or "oneonone" in t:
        return None
    return t


def history_layers(root: Path, title: str | None, today: str | None = None) -> list[dict]:
    """台帳から、同じ題名の会議を前に入れた案件（scope_id）を、最後に入れた日の新しい順に返す。
    数えるのは Layer に入った行（ppm-capture で利用者が選んだもの・plc-meeting が Layer の設定で取り込んだもの）。"""
    key = title_key(title)
    if not key:
        return []
    rows, _bad = ms.ledger_rows(root)
    today = today or datetime.now().strftime("%Y-%m-%d")
    try:
        floor = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    except ValueError:
        floor = ""
    agg: dict[str, dict] = {}
    seen = set()
    for r in rows:
        if not isinstance(r, dict) or r.get("state") not in ("imported", "header_only"):
            continue
        if title_key(r.get("title")) != key:
            continue
        date = r.get("meeting_date") if isinstance(r.get("meeting_date"), str) else ""
        if date and date < floor:
            continue
        for t in r.get("targets") or []:
            scope = t.get("layer") if isinstance(t, dict) else None
            if not scope or not isinstance(scope, str):
                continue
            ident = (scope, r.get("item_id"))
            if ident in seen:
                continue
            seen.add(ident)
            a = agg.setdefault(scope, {"scope_id": scope, "count": 0, "last": ""})
            a["count"] += 1
            a["last"] = max(a["last"], date)
    return sorted(agg.values(), key=lambda a: (a["last"], a["count"]), reverse=True)   # 最後に入れた日の新しい順


def layer_gate(root: Path, layer: str | None, source_vis: str, db_path: Path | None, cfg: dict) -> dict:
    """この Layer に当ててよいか。candidates と apply で同じ判定を使う。{"body": full|header_only|None, "domain", "error", "reason"}"""
    def no(error, reason, domain=None):
        return {"body": None, "domain": domain, "error": error, "reason": reason}
    if not layer:
        return no("LAYER_OUTSIDE", "Layer はリポジトリの Flow の下だけ")
    ldir = (root / layer).resolve()
    if not (ldir / "intent.yaml").is_file():
        return no("LAYER_NOT_FOUND", "intent.yaml が無い")
    closed = ms.local_only_reason(root, ldir, db_path)
    if closed:
        return no("LOCAL_ONLY", f"{closed}。会議は取り込まない")
    domain, why = ms.layer_read_domain(root, ldir, db_path)
    if why.startswith("MISMATCH"):
        return no("MEMBERSHIP_MISMATCH", why, domain)
    body, reason = ms.decide_body(source_vis, domain, cfg["defaults"]["private_body_allowed"] is True)
    if body is None:
        return no("VISIBILITY", reason, domain)
    return {"body": body, "domain": domain, "error": None, "reason": reason}


def candidates(root: Path, text: str, db_path: Path | None, max_n: int = 3, source_vis: str = "company", cfg: dict | None = None,
               source: str | None = None, title: str | None = None, add: list[tuple[str, str]] | None = None, shortlist: int = 0) -> dict:
    """案件の候補（最大 max_n）＋「どれでもない」＋「新規立ち上げ」。
    候補の順: ①前に同じ題名の会議を入れた案件（台帳。利用者が選んだ結果）②AI が本文を読んで足した案件（add。理由つき）
    ③語の一致の点数の上位。どれも layer_gate（公開範囲・LocalLLM 限定）を通ったものだけ。推測で1件に決めない（選ぶのは利用者）。
    shortlist>0 なら、AI が本文と見比べるための点数の上位（shortlist 件）も返す。
    当て方: 本文の出現回数ではなく、案件側の語（名前・目的・業務プロジェクトの表示名と目的）が本文にいくつ当たったかで数える（project_match）。
    題名（明示された --title かファイル名）の語に当たった案件は重く数え、上位に無ければ別枠で1件足す。題名が無ければ重みも別枠も使わない。"""
    root = root.resolve()
    cfg = cfg or ms.load_config(root)
    body_toks = set(tokens(text))
    title_toks = (set(tokens(title)) - STOP) if title else set()
    con = pc.open_ro(db_path, root)
    notes: list[str] = []
    if con is None:
        return {"candidates": [], "notes": ["Registry を開けないので候補を出せない（当て先は利用者が指定する）"],
                "none_option": True, "new_project_option": source_vis == "company"}
    try:
        # 案件側の語を先に集め、語ごとに「何件の案件に出るか」を数える（一般語は軽く）
        loaded = pm.load_side(con, root, ("active", "planned", "paused"), _norm_layer)
    except sqlite3.Error as e:
        return {"candidates": [], "notes": [f"Registry を読めないので候補を出せない（{type(e).__name__}）"],
                "none_option": True, "new_project_option": source_vis == "company"}
    finally:
        con.close()
    projects = [r for r in loaded["projects"] if r["layer"]]
    side, df, progs = loaded["side"], loaded["df"], loaded["progs"]
    todo = todo_layers(root, notes)

    def weight(t: str) -> float:
        return pm.weight(t, df)

    scored = []
    allowed: dict[str, dict] = {}     # 守りを通った案件（点数が付かないものも含む。履歴・AI の足した案件の照合に使う）
    history = history_layers(root, title)
    wanted = {a["scope_id"] for a in history} | {sid for sid, _ in (add or [])}
    hints = ms.as_dict(ms.as_dict(cfg["sources"].get(source)).get("routing_hints")) if source else {}
    for r in projects:
        sd = side[r["id"]]
        prog = progs.get(sd["prog_uid"]) if sd["prog_uid"] else None
        score, hits, title_hits = pm.score(sd["toks"], body_toks, title_toks, df)
        if score is None and r["scope_id"] not in wanted:
            continue
        gate = layer_gate(root, r["layer"], source_vis, db_path, cfg)
        if gate["body"] is None:
            continue
        base = {"scope_id": r["scope_id"], "name": r["name"], "layer": r["layer"], "status": r["status"],
                "program": prog["display_name"] if prog else None, "read_domain": gate["domain"], "body": gate["body"]}
        if score is None:
            if gate["domain"] is None:
                continue   # 語の一致も無く公開範囲も分からない案件は、履歴・AI の追加だけでは候補にしない
            allowed[r["scope_id"]] = {**base, "score": 0.0, "title_hit": False, "reasons": []}
            continue
        reasons = []
        if title_hits:
            reasons.append("題名の語に一致: " + "・".join(sorted(title_hits)[:3]))
        if hits - title_hits:
            reasons.append("名前・目的の語が本文に: " + "・".join(sorted(hits - title_hits, key=lambda t: -weight(t))[:4]))
        if r["layer"] in todo:
            score = round(score + 0.5, 2)
            reasons.append("TODO の一覧の進行中にある")
        if (prog and prog["display_name"] in ms.as_list(hints.get("programs"))) or sd["linked_biz"] & {str(x) for x in ms.as_list(hints.get("business_projects"))}:
            score = round(score + 0.5, 2)
            reasons.append(f"情報源 {source} の routing_hints")
        entry = {**base, "score": score, "title_hit": bool(title_hits), "reasons": reasons}
        scored.append(entry)
        allowed[r["scope_id"]] = entry
    scored.sort(key=lambda x: (-x["score"], x["scope_id"]))

    # ①履歴 ②AI の足した案件（どちらも守りを通ったものだけ。通らないものは理由を notes に残して出さない）
    first: list[dict] = []
    hidden = 0
    for h in history:
        c = allowed.get(h["scope_id"])
        if not c:
            hidden += 1   # 守りで外れた案件の名前を出さないよう、件数だけ残す
            continue
        first.append({**c, "via": "history",
                      "reasons": [f"前に同じ題名の会議をこの案件に入れた（{h['count']} 回・最後 {h['last'] or '日付なし'}）"] + c["reasons"]})
    for sid, why in (add or []):
        if any(c["scope_id"] == sid for c in first):
            continue
        c = allowed.get(sid)
        if not c:
            hidden += 1
            continue
        if not (why or "").strip():
            notes.append(f"AI の足した {sid} は理由が無いので出さない")
            continue
        first.append({**c, "via": "ai", "reasons": [f"AI が本文から: {why.strip()}"] + c["reasons"]})
    if hidden:
        notes.append(f"履歴・AI の追加のうち {hidden} 件は候補にできない（進行中の案件に無い・公開範囲が合わない・LocalLLM 限定・Layer が無い）")
    first = first[:max_n]
    rest = [{**c, "via": "match"} for c in scored if all(c["scope_id"] != f["scope_id"] for f in first)]
    top = first + rest[:max(max_n - len(first), 0)]
    if title_toks and len(first) < max_n and not any(c["title_hit"] for c in top):
        best_title = next((c for c in rest if c["title_hit"]), None)
        if best_title:
            if len(top) >= max_n:
                top = top[:max_n - 1]
            top.append({**best_title, "reasons": best_title["reasons"] + ["題名に当たった案件の別枠"]})
    if not scored:
        notes.append("名前・目的に当たる案件が無い")
    if not title_toks:
        notes.append("題名が無いので題名の重みと別枠は使っていない（--title かファイル名で題名を渡せる）")
    out = {"candidates": top, "none_option": True, "new_project_option": source_vis == "company",
           "tokens_used": len(body_toks), "title_tokens": sorted(title_toks), "projects_seen": len(projects), "notes": notes}
    if shortlist > 0:
        # AI が本文と見比べるための一覧（点数の上位）。ここから足すときは理由を付けて --add で渡す
        out["shortlist"] = [{k: c[k] for k in ("scope_id", "name", "program", "score", "reasons")} for c in rest[:shortlist]]
    return out


def _is_date(s: str) -> bool:
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _save(path: Path, text: str) -> None:
    """下書きは会議の本文が入るので、自分だけが読める権限（0600）で置く。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    ms._atomic_write(path, text)   # 前のファイルの権限を引き継ぐ


# --- draft / apply -------------------------------------------------------

def draft(root: Path, text: str, filename: str | None, source: str, visibility: str | None, account_binding: str | None, title: str | None, db_path, cfg: dict, add: list[tuple[str, str]] | None = None, date_arg: str | None = None) -> dict:
    notes = []
    stop = source_problem(cfg, source)
    if stop:
        return stop
    if date_arg and not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_arg) and _is_date(date_arg)):
        return {"ok": False, "error": "DATE_INVALID", "reason": "--date は YYYY-MM-DD"}
    cfg_vis = _source_visibility(cfg, source)
    if cfg_vis:
        if visibility == "private" and cfg_vis == "company":
            notes.append(f"設定で {source} は company だが、引数の private（より厳しい側）を使う")
        else:
            if visibility and visibility != cfg_vis:
                notes.append(f"設定の {source} の visibility（{cfg_vis}）を使う")
            visibility = cfg_vis
        account_binding = cfg["sources"][source].get("account_binding") or account_binding or "unknown"   # 既定は plc-meeting と同じ
    account_binding = account_binding or "manual"
    visibility = visibility or cfg["defaults"]["visibility"]
    if visibility not in ("company", "private"):
        notes.append("visibility は company か private で書く。どの案件にも当てない")
    item_id, date, body = ms.parse_tactiq(text)
    date = date_arg or date
    if not item_id:   # ファイル名は別の会議と重なる（memo.md など）ので、会議の id には使わない
        item_id = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    explicit_title = None
    if title:
        explicit_title = ms.clean_title(title)
    elif filename:
        explicit_title = ms.clean_title(re.sub(r"\.md$", "", filename))   # Tactiq はファイル名が会議の題名
    title = explicit_title or ms.clean_title(first_content_line(body) or "untitled")
    if not date and filename:
        m = re.search(r"(20\d{2}-\d{2}-\d{2})", filename)
        date = m.group(1) if m and _is_date(m.group(1)) else None
    stamp, n = datetime.now().strftime("D-%Y%m%d-%H%M%S-"), 0
    while True:   # 同じ秒に同じ本文で作っても、前の下書きを上書きしない
        draft_id = stamp + hashlib.sha256(f"{n}\0{text}".encode("utf-8")).hexdigest()[:6]
        if not (root / DRAFTS_REL / f"{draft_id}.json").exists():
            break
        n += 1
    cand = candidates(root, body, db_path, source_vis=visibility, cfg=cfg, source=source, title=explicit_title, add=add)  # 題名の重みは明示の題名（引数かファイル名）だけ
    meta = {"draft_id": draft_id, "created_at": ms.now_iso(), "source": source, "visibility": visibility,
            "account_binding": account_binding, "item_id": item_id, "item_id_is_path": False,
            "meeting_date": date, "title": title, "content_sha256": ms.sha256_text(text),
            "candidates": cand["candidates"], "new_project_option": cand.get("new_project_option", False),
            "notes": notes + cand["notes"], "state": "pending", "applied": []}
    _save(root / DRAFTS_REL / f"{draft_id}.md", body)
    _save_meta(root, meta)
    return meta


def load_draft(root: Path, draft_id: str) -> tuple[dict, str]:
    if not re.fullmatch(r"D-[0-9]{8}-[0-9]{6}-[0-9a-f]{6}", draft_id):
        raise FileNotFoundError(draft_id)
    ddir = root / DRAFTS_REL
    meta = json.loads((ddir / f"{draft_id}.json").read_text(encoding="utf-8"))
    need = ("draft_id", "source", "visibility", "account_binding", "item_id", "title", "content_sha256")
    if not isinstance(meta, dict) or any(not isinstance(meta.get(k), str) for k in need) or meta["draft_id"] != draft_id:
        raise ValueError("下書きの形が違う")
    body = (ddir / f"{draft_id}.md").read_text(encoding="utf-8")
    return meta, body


def _save_meta(root: Path, meta: dict) -> None:
    _save(root / DRAFTS_REL / f"{meta['draft_id']}.json", json.dumps(meta, ensure_ascii=False, indent=1))


def start_prompt(goal: str, material: str) -> str:
    """新規立ち上げの開始文（利用者が貼って始める。ここでは案件を作らない）。区切りの「 / 」は Goal の中では全角にする。"""
    goal = re.sub(r"\s*/\s*", "／", goal)
    return f"/01-collection を実行してください / Goal: {goal} / 材料: {material}"


def apply(root: Path, draft_id: str, layer: str | None, approved_by: str, approved_quote: str, db_path, cfg: dict, intake_date: str | None = None, new_project: str | None = None) -> dict:
    root = root.resolve()
    if new_project is not None:
        new_project = re.sub(r"\s+", " ", new_project).strip()
        if layer:
            return {"ok": False, "error": "NEW_PROJECT_WITH_LAYER", "reason": "新規立ち上げ（--new-project）と Layer の指定は同時に使えない"}
        if not new_project:
            return {"ok": False, "error": "NEW_PROJECT_EMPTY", "reason": "新規立ち上げには案件の目的のひとこと（利用者の言葉）が要る"}
    try:
        meta, body = load_draft(root, draft_id)
    except (OSError, ValueError):
        return {"ok": False, "error": "DRAFT_NOT_FOUND", "reason": "下書きが無いか、読めない"}
    stop = source_problem(cfg, meta["source"])
    if stop:
        return stop
    if meta["visibility"] == "company" and _source_visibility(cfg, meta["source"]) not in (None, "company"):
        return {"ok": False, "error": "VISIBILITY_CHANGED", "reason": f"下書きの後に、設定の情報源 {meta['source']} の公開範囲が company でなくなった。下書きを作り直す"}
    applied = meta.get("applied") or []
    if new_project is not None:
        if meta["visibility"] != "company":
            return {"ok": False, "error": "NEW_PROJECT_PRIVATE", "reason": "company でない文脈は新規立ち上げ（intake に置く）を使えない。利用者が /01-collection で案件を作ってから Layer を選ぶ"}
        if any(a.get("result", {}).get("action") != "skip" for a in applied):
            return {"ok": False, "error": "ALREADY_APPLIED", "reason": "この下書きは反映済み。新規立ち上げには使えない", "applied": [a.get("layer_key") for a in applied]}
    ldir = None
    if layer:
        rel = _norm_layer(root, layer)
        if not rel:
            return {"ok": False, "error": "LAYER_OUTSIDE", "reason": "Layer はリポジトリの Flow の下だけ"}
        layer, ldir = rel, (root / rel).resolve()
    key = layer or "<intake>"
    if any(a.get("layer_key") == key and a.get("result", {}).get("action") != "skip" for a in applied):
        return {"ok": False, "error": "ALREADY_APPLIED", "layer": layer, "applied": [a.get("layer_key") for a in applied]}
    defaults = cfg["defaults"]
    run_id = f"intake-{draft_id}"
    if layer:
        gate = layer_gate(root, layer, meta["visibility"], db_path, cfg)
        if gate["body"] is None:
            return {"ok": False, "error": gate["error"], "reason": gate["reason"], "layer": layer}
        body_mode, reason = gate["body"], gate["reason"]
        intent = ms.as_dict(yaml.safe_load((ldir / "intent.yaml").read_text(encoding="utf-8")))
        subdir, _, outside = ms.safe_subdir(ldir, ms.as_dict(intent.get("inbound")).get("target_subdir"), defaults["target_subdir"])
        if outside:
            return {"ok": False, "error": "TARGET_OUTSIDE", "reason": f"書き先（{subdir}）がリンクで、Layer の外を指している", "layer": layer}
        target = (ldir / subdir).resolve()
        scope = intent.get("scope_id") or layer
    else:
        if meta["visibility"] != "company":
            ms.ledger_append(root, {"provider": meta["source"], "account_binding": meta["account_binding"], "item_id": meta["item_id"],
                                    "content_sha256": meta["content_sha256"], "state": "held_private", "targets": [],
                                    "last_checked_at": ms.now_iso(), "run_id": run_id})
            return {"ok": False, "error": "HELD_PRIVATE", "reason": "company でない情報源は intake に置かない。当て先の Layer を利用者が選ぶ"}
        d = intake_date or meta.get("meeting_date") or datetime.now().strftime("%Y-%m-%d")
        target = root / "Flow" / (d[:4] + d[5:7]) / d / "intake"
        scope = None
        body_mode, reason = "full", "当たらないので intake へ（company）"
    rec = ms.MeetingRecord(source=meta["source"], item_id=meta["item_id"], account_binding=meta["account_binding"],
                           meeting_date=meta.get("meeting_date") or "", title=meta["title"], visibility=meta["visibility"],
                           content_sha256=meta["content_sha256"], imported_by="ppm-capture",
                           item_id_is_path=bool(meta.get("item_id_is_path")), body=body_mode)
    try:
        with ms.workspace_lock(root):
            res = ms.write_meeting(root, target, scope, rec, body, run_id)
    except ValueError as e:
        return {"ok": False, "error": "HEADER_UNSAFE", "reason": str(e)}
    except ms.Locked:
        return {"ok": False, "error": "LOCKED", "reason": "ほかの取り込みが書いている。少し待ってやり直す"}
    entry = {"layer_key": key, "layer": layer, "at": ms.now_iso(), "approved_by": approved_by,
             "approved_quote": approved_quote, "result": res, "body": body_mode, "body_reason": reason}
    out = {"ok": res["action"] != "skip", **res, "body": body_mode, "body_reason": reason, "draft": draft_id}
    if new_project and res["action"] == "skip":
        same = "同じ" in (res.get("reason") or "")
        out["reason"] = ("同じ会議がもう intake にある。開始文は出していない（前の取り込みの開始文を使う）" if same
                         else f"intake に書いていない（{res.get('reason')}）。開始文は出していない")
    elif new_project and res.get("path"):
        # 新規立ち上げ: 会議は intake に置き、開始文だけ返す（案件は作らない。作るのは利用者が開始文を貼ったとき）
        entry["new_project"] = new_project
        out["new_project"] = new_project
        out["start_prompt"] = start_prompt(new_project, res["path"])
    applied.append(entry)
    meta["applied"] = applied
    meta["state"] = "applied" if any(a["result"]["action"] != "skip" for a in applied) else "skipped"
    _save_meta(root, meta)
    return out


# --- CLI ------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="リポジトリのルート（既定は、このスキルを入れたリポジトリ）")
    ap.add_argument("--db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("classify", "candidates", "draft"):
        s = sub.add_parser(name)
        s.add_argument("--text")
        s.add_argument("--file")
        if name != "classify":
            s.add_argument("--title")
            s.add_argument("--source", default="manual")
            s.add_argument("--visibility", choices=["company", "private"], help="既定は設定の情報源の visibility、無ければ defaults.visibility（company）")
            s.add_argument("--account-binding", help="設定に無い情報源の区別（既定 manual）")
            if name == "draft":
                s.add_argument("--date", help="会議の日（YYYY-MM-DD）。本文の Date: より優先する")
            s.add_argument("--add", action="append", default=[], metavar="SCOPE_ID=理由",
                           help="AI が本文を読んで足す案件（理由つき。くり返し可）。公開範囲の守りを通ったものだけ候補に出る")
            if name == "candidates":
                s.add_argument("--shortlist", type=int, default=0, help="AI が見比べるための点数の上位を何件返すか（既定 0＝返さない）")
    s = sub.add_parser("apply")
    s.add_argument("--draft", required=True)
    s.add_argument("--layer", help="リポジトリ相対の Layer のパス。省略で intake（company だけ）")
    s.add_argument("--new-project", help="新規立ち上げ: 案件の目的のひとこと（利用者の言葉）。会議は intake に置き、/01-collection の開始文を返す")
    s.add_argument("--approved-by", required=True)
    s.add_argument("--approved-quote", required=True, help="利用者の OK の原文")
    s = sub.add_parser("show")
    s.add_argument("--draft", required=True)
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else default_root()
    db = Path(args.db) if args.db else ms.default_db(root)
    cfg = ms.load_config(root)
    adds = []
    for a in getattr(args, "add", None) or []:
        sid, _, why = a.partition("=")
        adds.append((sid.strip(), why.strip()))
    if args.cmd in ("classify", "candidates", "draft"):
        try:
            inp = read_input(args)
        except (OSError, UnicodeDecodeError) as e:
            print(json.dumps({"ok": False, "error": "INPUT_UNREADABLE", "reason": f"入力を読めない（{type(e).__name__}）"}, ensure_ascii=False, indent=1))
            return 2
    if args.cmd == "classify":
        text, fn = inp
        out = classify(text, bool(fn))
    elif args.cmd == "candidates":
        text, fn = inp
        title = args.title
        if not title and fn:
            if re.match(r"^D-\d{8}-", fn):  # 下書きの .md なら隣の .json の題名を使う（下書きの ID を題名にしない）
                try:
                    title = json.loads(Path(args.file).with_suffix(".json").read_text(encoding="utf-8")).get("title")
                except (OSError, json.JSONDecodeError):
                    title = None
            else:
                title = ms.clean_title(re.sub(r"\.md$", "", fn))
        vis = "private" if args.visibility == "private" else _source_visibility(cfg, args.source) or args.visibility or cfg["defaults"]["visibility"]
        out = source_problem(cfg, args.source) or candidates(root, text, db, source_vis=vis, cfg=cfg, source=args.source, title=title,
                                                             add=adds, shortlist=max(args.shortlist, 0))
    elif args.cmd == "draft":
        text, fn = inp
        out = draft(root, text, fn, args.source, args.visibility, args.account_binding, args.title, db, cfg, add=adds, date_arg=args.date)
    elif args.cmd == "apply":
        out = apply(root, args.draft, args.layer, args.approved_by, args.approved_quote, db, cfg, new_project=args.new_project)
    else:
        try:
            meta, body = load_draft(root, args.draft)
            out = {"ok": True, **meta, "body_preview": body[:400]}
        except (OSError, ValueError):
            out = {"ok": False, "error": "DRAFT_NOT_FOUND", "reason": "下書きが無いか、読めない"}
    out = {"config_notes": cfg["notes"], **out}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 2 if out.get("ok") is False else 0


if __name__ == "__main__":
    sys.exit(main())
