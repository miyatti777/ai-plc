#!/usr/bin/env python3
"""plc-meeting — 案件（Layer）に関連する会議の記録を、手元のフォルダから取り込む。

Layer の intent.yaml の `inbound`（使う情報源の id と絞り込み）と、ワークスペース共通の設定
`.ai-plc/inbound_sources.yaml`（見本はこのフォルダの inbound_sources.example.yaml）を読み、設定した情報源から
関連する会議を探して Layer の Documents/meetings に置く（書き手は同じフォルダの meetings_store.py）。

使い方（導入先のリポジトリのルートで）:
  python3 .claude/skills/plc-meeting/plc_meeting.py --layer <Layer> [--write] [--max N] [--since YYYY-MM-DD] [--source <id> ...] [--json]

--write が無ければ一覧だけ（書かない）。設定が無い・場所に届かない・公開範囲が合わないときは1行の案内だけ出して続ける。
中身を LocalLLM 限定にした案件（intent.yaml の content_handling: local-only。親を含む）には、一覧も出さず取り込まない。
Registry は読むだけ。探すのは手元のフォルダ（kind: local_folder・tactiq_drive）だけで、外のサービスには接続しない。
終了コード: 0 = できた（案内だけのときも） / 2 = Layer が違う・intent を読めない・公開範囲が食い違う・書き先が Layer の外 / 3 = ほかの取り込みが書いている
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from datetime import date as _date, datetime, timedelta
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import meetings_store as ms  # noqa: E402

DATE_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")
READ_CAP = 200_000  # 1ファイルの上限（バイト）。超えるものは読まずに案内だけ（切れた本文を書かない）
SPEAKER_RE = re.compile(r"^([^\n:：]{1,40})[:：]\s", re.M)
NOT_SPEAKER = {"date", "日付", "time", "参加者", "participants"}


def norm_date(v) -> str | None:
    """YYYY-MM-DD にそろえる。合わないものは None（日付不明）。"""
    if v is None:
        return None
    if isinstance(v, datetime):
        v = v.date()
    if isinstance(v, _date):
        return v.isoformat()
    sv = str(v).strip()[:10]
    return sv if DATE_RE.fullmatch(sv) else None


def inside_layer(path_r: Path, root: Path) -> bool:
    """Flow の下で intent.yaml を持つフォルダ（Layer）の中にあるか。Layer の中（Documents/meetings など）は情報源として読まない。"""
    flow = (root / "Flow").resolve()
    cur = path_r.parent
    while cur != flow and cur.is_relative_to(flow):
        if (cur / "intent.yaml").exists():
            return True
        cur = cur.parent
    return False


def default_root() -> Path:
    """導入先（<repo>/.claude/skills/plc-meeting/ または .cursor/...）ならそのリポジトリ、そうでなければ今のフォルダ。"""
    if HERE.parents[0].name == "skills" and HERE.parents[1].name in (".claude", ".cursor"):
        return HERE.parents[2]
    return Path.cwd().resolve()


def to_int(v, fallback: int) -> tuple[int, bool]:
    try:
        return int(v), True
    except (TypeError, ValueError):
        return fallback, False


def was_imported(text: str) -> bool:
    """plc-meeting が書いたファイル（見出しに imported_by: plc-meeting）か。"""
    if not text.startswith("---\n"):
        return False
    end = text.find("\n---\n", 4)
    return end > 0 and "\nimported_by: plc-meeting" in text[:end]


def date_from_path(path: Path) -> str | None:
    for part in reversed(path.parts):
        if DATE_RE.fullmatch(part):
            return part
    m = re.search(r"(20\d{2}-\d{2}-\d{2})", path.name)
    return m.group(1) if m else None


def date_of(path: Path, text: str | None, mode: str) -> str | None:
    """tactiq_header → Date: の行、無ければフォルダ名。frontmatter → 見出し、無ければフォルダ名。path → フォルダ名。
    mtime へ落ちるのは `date_from: mtime` と明示したときだけ。取れなければ None（日付不明）。"""
    if mode == "tactiq_header" and text is not None:
        _, d, _ = ms.parse_tactiq(text)
        if d:
            return norm_date(d)
        return date_from_path(path)
    if mode == "frontmatter" and text is not None:
        if text.startswith("---\n"):
            end = text.find("\n---\n", 4)
            try:
                fm = yaml.safe_load(text[4:end]) or {}
                d = norm_date(fm.get("date") or fm.get("meeting_date"))
                if d:
                    return d
            except Exception:  # noqa: BLE001
                pass
        return date_from_path(path)
    if mode == "mtime":
        try:
            return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
        except OSError:
            return None
    return date_from_path(path)


def read_whole(p: Path) -> tuple[str | None, str | None]:
    """(本文, 読まない理由)。READ_CAP バイトを超えるものは読まない（切れた本文を全文として書かないため）。"""
    try:
        if p.stat().st_size > READ_CAP:
            return None, "too_large"
        return p.read_text(encoding="utf-8"), None
    except (OSError, UnicodeDecodeError):
        return None, "unreadable"


def scan_source(root: Path, src: dict, since: str, keywords: list[str], participants: list[str], exclude: dict) -> tuple[list[dict], list[str], str]:
    """情報源から候補を集める（読むだけ。上限は呼ぶ側が全情報源をまとめて掛ける）。返り値: (候補, 案内, source_status)。
    source_status: ok | unreachable | bad_pattern | unsupported（--json で成否を機械的に見るための値）"""
    notes = []
    sid = src["id"]
    kind = src.get("kind")
    if kind not in ("local_folder", "tactiq_drive"):
        return [], [f"{sid}: kind={kind} はこの版では探さない（手元のフォルダの local_folder・tactiq_drive だけ）"], "unsupported"
    loc = ms.as_dict(src.get("location"))
    if not loc.get("path"):
        return [], [f"{sid}: location.path が無い"], "unreachable"
    base = Path(str(loc["path"])).expanduser()
    if not base.is_absolute():
        base = root / base
    base = base.resolve()
    if not base.is_dir():
        return [], [f"{sid}: 場所に届かない"], "unreachable"
    pattern = loc.get("pattern") or "**/*.md"
    date_mode = loc.get("date_from") or ("tactiq_header" if kind == "tactiq_drive" else "path")
    kws = [str(k).lower() for k in keywords if k]
    parts = [str(p).lower() for p in participants if p]
    ex_titles = [str(t).lower() for t in ms.as_list(exclude.get("title_patterns")) if t]
    ex_parts = [str(t).lower() for t in ms.as_list(exclude.get("participant_patterns")) if t]
    found = []
    try:
        paths = sorted(base.glob(str(pattern)))
    except (ValueError, NotImplementedError, OSError):
        return [], [f"{sid}: location.pattern を使えない（path からの相対の形で書く）"], "bad_pattern"
    for p in paths:
        if not p.is_file():
            continue
        p_r = p.resolve()
        if inside_layer(p_r, root):
            continue
        rel = str(p_r.relative_to(base)) if p_r.is_relative_to(base) else p.name
        # 読む前に日付で落とせるときは落とす（path・mtime。tactiq_header／frontmatter でもフォルダ名に日付があればそれで先に落とす＝古い巨大ファイルを読まない）
        if date_mode in ("path", "mtime"):
            d = date_of(p_r, None, date_mode)
            if d and d < since:
                continue
        else:
            d0 = date_from_path(p_r)
            if d0 and d0 < since:
                continue
        text, why = read_whole(p_r)
        if text is None:
            if why == "too_large":
                notes.append(f"{sid}: 大きすぎて読まない（{READ_CAP // 1000}KB 超）: {ms.clean_title(p.name)}")
            continue
        if was_imported(text):
            continue  # 取り込んだ写しは情報源として読まない
        d = date_of(p_r, text, date_mode)
        if d and d < since:
            continue
        item_id, _, body = ms.parse_tactiq(text)
        is_path = False
        if not item_id:
            item_id, is_path = rel, True
        title = ms.clean_title(re.sub(r"\.md$", "", p.name))
        low = (title + "\n" + body).lower()
        speakers = {m.group(1).strip().lower() for m in SPEAKER_RE.finditer(body)} - NOT_SPEAKER
        if kws and not any(k in low for k in kws):
            continue
        if parts and not any(any(pp in sp for sp in speakers) for pp in parts):
            continue
        excluded = None
        if any(t in title.lower() for t in ex_titles):
            excluded = "title_patterns"
        elif any(any(t in sp for sp in speakers) for t in ex_parts):
            excluded = "participant_patterns"
        found.append({"source": sid, "account_binding": src.get("account_binding") or "unknown", "visibility": src.get("visibility"),
                      "item_id": item_id, "item_id_is_path": is_path, "meeting_date": d, "title": title,
                      "content_sha256": ms.sha256_text(text), "excluded": excluded, "_body": body, "_rel": rel})
    return found, notes, "ok"


def run(root: Path, layer: str, db_path: Path | None, write: bool, max_n: int | None, since_arg: str | None, only_sources: list[str] | None = None) -> dict:
    root = root.resolve()
    cfg = ms.load_config(root)
    out = {"layer": layer, "config_notes": list(cfg["notes"]), "notes": [], "candidates": [], "written": [], "skipped": [], "source_status": {}, "exit_code": 0}
    ldir = (root / layer).resolve()
    if not ldir.is_relative_to((root / "Flow").resolve()):
        out["notes"].append("Layer はリポジトリの Flow の下だけ"); out["exit_code"] = 2; return out
    if not (ldir / "intent.yaml").exists():
        out["notes"].append("intent.yaml が無い"); out["exit_code"] = 2; return out
    layer = ms.repo_rel(root, ldir)  # 絶対パスで渡されても、台帳と報告には相対パスだけを書く
    out["layer"] = layer
    try:
        intent = ms.as_dict(yaml.safe_load((ldir / "intent.yaml").read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        out["notes"].append(f"intent.yaml を読めない（{type(e).__name__}）"); out["exit_code"] = 2; return out
    inbound = ms.as_dict(intent.get("inbound"))
    if not inbound:
        out["notes"].append("intent に inbound が無い。取り込みはしない"); return out
    closed = ms.local_only_reason(root, ldir, db_path)
    if closed:  # 会議の題名と本文を、クラウドの AI に見える所へ出さない（一覧も出さない）
        out["notes"].append(f"{closed}。会議は取り込まない（一覧も出さない）"); return out
    if not cfg["sources"]:
        if not cfg["notes"]:
            out["notes"].append("設定に情報源（sources）が無い")
        return out
    defaults = cfg["defaults"]
    raw_limit = max_n if max_n is not None else inbound.get("max_items_per_run")
    limit, ok = to_int(raw_limit if raw_limit is not None else defaults["max_items_per_run"], ms.DEFAULTS["max_items_per_run"])
    if not ok:
        out["notes"].append(f"max_items_per_run を読めない。{limit} にする")
    days, ok = to_int(defaults["lookback_days"], ms.DEFAULTS["lookback_days"])
    if not ok:
        out["notes"].append(f"lookback_days を読めない。{days} にする")
    if limit < 0:
        out["notes"].append("max は 0 以上。0 にする"); limit = 0
    filters = ms.as_dict(inbound.get("filters"))
    since = norm_date(since_arg) or norm_date(filters.get("since")) or (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    if (since_arg or filters.get("since")) and not (norm_date(since_arg) or norm_date(filters.get("since"))):
        out["notes"].append("since を読めない（YYYY-MM-DD で書く）。lookback_days で代える")
    target_subdir = str(inbound.get("target_subdir") or defaults["target_subdir"]).rstrip("/")
    if not target_subdir or target_subdir in (".", "./") or target_subdir.startswith("/") or ".." in Path(target_subdir).parts:
        out["notes"].append("target_subdir は Layer の中の相対パスだけ。既定を使う"); target_subdir = ms.DEFAULTS["target_subdir"]
    if not (ldir / target_subdir).resolve().is_relative_to(ldir):
        out["notes"].append(f"書き先（{target_subdir}）がリンクで、この Layer の外を指している。取り込まない"); out["exit_code"] = 2; return out
    domain, why = ms.layer_read_domain(root, ldir, db_path)
    if why.startswith("MISMATCH"):
        out["notes"].append(f"止める: {why}"); out["exit_code"] = 2; return out
    out["layer_read_domain"] = domain
    scope = intent.get("scope_id")
    if not scope:
        out["notes"].append("intent に scope_id が無い。台帳の layer には Layer のパスを使う"); scope = layer
    run_id = f"plc-meeting-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    existing = ms.read_headers(ldir / target_subdir)
    all_cands = []
    layer_sources = [s for s in ms.as_list(inbound.get("sources")) if isinstance(s, (str, int))]
    if len(layer_sources) != len(ms.as_list(inbound.get("sources"))):
        out["notes"].append("inbound の sources は id の文字だけを並べる。形の違うものは無視")
    wanted = [sid for sid in layer_sources if not only_sources or sid in only_sources]
    for sid in (only_sources or []):
        if sid not in layer_sources:
            out["source_status"][sid] = "not_in_layer"
    for sid in wanted:
        src = cfg["sources"].get(sid)
        if not src:
            out["notes"].append(f"{sid}: 設定に無い id。無視"); out["source_status"][sid] = "unknown_id"; continue
        if src.get("enabled") is False:
            out["notes"].append(f"{sid}: enabled: false"); out["source_status"][sid] = "disabled"; continue
        vis = src.get("visibility") or defaults["visibility"]
        body_mode, reason = ms.decide_body(vis, domain, defaults["private_body_allowed"] is True)
        if body_mode is None:
            out["notes"].append(f"{sid}: visibility が合わない（{reason}）"); out["source_status"][sid] = "visibility_mismatch"; continue
        if body_mode == "header_only":
            out["notes"].append(f"{sid}: 見出しだけを置く（{reason}）")
        cands, notes, status = scan_source(root, src, since, ms.as_list(filters.get("keywords")), ms.as_list(filters.get("participants")), ms.as_dict(src.get("exclude")))
        out["notes"] += notes
        out["source_status"][sid] = status
        for c in cands:
            c["_vis"] = vis; c["body"] = body_mode
        all_cands += cands
    # 日付不明は書かない（一覧には出す）。除外を引いた後に、全情報源をまとめて新しい順に N 件
    undated = [c for c in all_cands if not c["meeting_date"]]
    excluded = [c for c in all_cands if c["meeting_date"] and c["excluded"]]
    dated = [c for c in all_cands if c["meeting_date"] and not c["excluded"]]
    dated.sort(key=lambda x: (x["meeting_date"], x["title"]), reverse=True)
    if len(dated) > limit:
        out["notes"].append(f"候補 {len(dated)} 件のうち新しい {limit} 件だけ（max_items_per_run。残りも見るなら --max を増やす）")
        dated = dated[:limit]
    for c in undated:
        c["excluded"] = c["excluded"] or "日付不明"
    args = (root, ldir, target_subdir, scope, run_id)
    lists = (undated, excluded, dated, existing, out)
    try:
        with ms.workspace_lock(root) if write else contextlib.nullcontext():
            _write_all(*args, write, *lists)
    except ms.Locked:
        out["notes"].append("ほかの取り込みが書いている（lock）。今回は書かない"); out["exit_code"] = 3; write = False
        for sid in list(out["source_status"]):
            if out["source_status"][sid] == "ok":
                out["source_status"][sid] = "locked"  # 走査はできたが書けていないので ok にしない
        _write_all(*args, False, *lists)
    if write and out["written"]:
        out["index"] = ms.repo_rel(root, ldir / target_subdir / "index.md")
    return out


def _write_all(root, ldir, target_subdir, scope, run_id, write, undated, excluded, dated, existing, out):
    for c in undated + excluded + dated:
        row = {k: v for k, v in c.items() if not k.startswith("_")}
        rec = ms.MeetingRecord(source=c["source"], item_id=c["item_id"], account_binding=c["account_binding"], meeting_date=c["meeting_date"] or "",
                               title=c["title"], visibility=c["_vis"], content_sha256=c["content_sha256"], imported_by="plc-meeting",
                               item_id_is_path=c["item_id_is_path"], body=c["body"])
        action, reason, _ = ms.plan_write(existing, rec)
        row["already"] = (action == "skip")
        out["candidates"].append(row)
        if not write:
            continue
        if c["excluded"]:
            prior, _ = ms.ledger_rows(root)
            if not any(r.get("state") == "skipped_excluded" and r.get("provider") == c["source"] and r.get("item_id") == c["item_id"] and (r.get("targets") or [{}])[0].get("layer") == scope for r in prior):
                ms.ledger_append(root, {"provider": c["source"], "account_binding": c["account_binding"], "item_id": c["item_id"], "content_sha256": c["content_sha256"],
                                        "state": "skipped_excluded", "reason": c["excluded"], "targets": [{"layer": scope, "path": None}], "last_checked_at": ms.now_iso(), "run_id": run_id})
            out["skipped"].append({"item_id": c["item_id"], "reason": f"除外（{c['excluded']}）"}); continue
        try:
            res = ms.write_meeting(root, ldir / target_subdir, scope, rec, c["_body"], run_id)
        except ValueError as e:
            out["skipped"].append({"item_id": c["item_id"], "reason": str(e)}); continue
        (out["written"] if res["action"] != "skip" else out["skipped"]).append({"item_id": c["item_id"], "title": c["title"], **res})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root"); ap.add_argument("--db")
    ap.add_argument("--layer", required=True, help="リポジトリ相対の Layer のパス")
    ap.add_argument("--write", action="store_true", help="Documents/meetings に書く（無ければ一覧だけ）")
    ap.add_argument("--max", type=int); ap.add_argument("--since")
    ap.add_argument("--source", action="append", help="この情報源の id だけ回す（複数可）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root).resolve() if a.root else default_root()
    db = Path(a.db) if a.db else ms.default_db(root)
    out = run(root, a.layer, db, a.write, a.max, a.since, a.source)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        for n in out["config_notes"] + out["notes"]:
            print("・", n)
        if out.get("source_status"):
            print("情報源: " + "・".join(f"{k}={v}" for k, v in out["source_status"].items()))
        print(f"候補 {len(out['candidates'])} 件（{'書き込みあり' if out['written'] else '一覧だけ' if not a.write else '書いたものは無い'}）")
        for c in out["candidates"]:
            flag = f"  除外（{c['excluded']}）" if c["excluded"] else ("  既にある" if c.get("already") else "")
            print(f"  {c['meeting_date'] or '不明'}  {c['title']}  [{c['source']}] {c['body']}{flag}")
        for w in out["written"]:
            print(f"  書いた: {w['path']}（{w['reason']}）")
        for s in out["skipped"]:
            print(f"  書かない: {s.get('item_id')} — {s['reason']}")
    return int(out.get("exit_code") or 0)


if __name__ == "__main__":
    sys.exit(main())
