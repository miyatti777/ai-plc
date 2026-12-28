#!/usr/bin/env python3
"""X API v2 の取得結果（1つのアカウントの投稿の一覧）を、月ごとの JSONL に取り込む。

出力: <out>/posts_YYYY-MM.jsonl（1行1件、月は created_at の UTC 月）と <out>/state.json。
post_id を一意キーにし、既にある投稿は metrics だけ上書きする。

ネットワークには接続しない。入力はローカルの JSON ファイルだけ（取得は利用者が自分の認証で行う）。

実行例:
    python3 tools/XIngest/ingest.py --input <取得した JSON> --out <保存先フォルダ> --report <実行結果.json>
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

FIELDS = (
    "post_id",
    "kind",
    "created_at",
    "fetched_at",
    "text",
    "url",
    "source_post_id",
    "source_author",
    "source_text",
    "in_reply_to_id",
    "metrics",
)
KINDS = ("original", "reply", "quote", "retweet")
MONTH_PREFIX = "posts_"
EMPTY_STATE = {"newest_id": None, "last_run_at": None, "last_error": None}


class IngestError(Exception):
    pass


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_pages(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    pages = raw if isinstance(raw, list) else [raw]
    for i, page in enumerate(pages):
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            raise IngestError(f"{path.name}: page {i} に data 配列が無い")
    return pages


def full_text(tweet: dict) -> str | None:
    note = tweet.get("note_tweet") or {}
    return note.get("text") or tweet.get("text")


def classify_kind(tweet: dict) -> str:
    types = {r.get("type") for r in tweet.get("referenced_tweets") or []}
    if "retweeted" in types:
        return "retweet"
    if "quoted" in types:
        return "quote"
    if "replied_to" in types:
        return "reply"
    return "original"


def _ref_id(tweet: dict, ref_type: str) -> str | None:
    for r in tweet.get("referenced_tweets") or []:
        if r.get("type") == ref_type:
            return str(r["id"])
    return None


def month_of(created_at: str | None, post_id: str = "?") -> str:
    """created_at（ISO8601）の UTC 月。X API v2 は投稿に必ず created_at を返すので、欠けたら入力異常として止める。"""
    if not created_at:
        raise IngestError(f"post_id {post_id}: created_at が無く月ファイルを決められない")
    try:
        parsed = dt.datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise IngestError(f"post_id {post_id}: created_at の形式が不正: {created_at!r}") from exc
    if parsed.tzinfo is None:
        raise IngestError(f"post_id {post_id}: created_at に時差が無い: {created_at!r}")
    return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m")


def normalize(tweet: dict, tweets_by_id: dict, users_by_id: dict, fetched_at: str | None) -> dict:
    post_id = str(tweet["id"])
    month_of(tweet.get("created_at"), post_id)
    kind = classify_kind(tweet)
    source_id = _ref_id(tweet, "retweeted") if kind == "retweet" else _ref_id(tweet, "quoted")
    source = tweets_by_id.get(source_id) if source_id else None
    source_user = users_by_id.get(str(source.get("author_id"))) if source else None
    author = users_by_id.get(str(tweet.get("author_id"))) or {}
    url = tweet.get("url")
    if not url and author.get("username"):
        url = f"https://x.com/{author['username']}/status/{post_id}"
    return {
        "post_id": post_id,
        "kind": kind,
        "created_at": tweet.get("created_at"),
        "fetched_at": fetched_at,
        # RT の text は「RT @x: …」の省略形で書いた人の言葉ではないため持たない（元投稿は source_text）
        "text": None if kind == "retweet" else full_text(tweet),
        "url": url,
        "source_post_id": source_id,
        "source_author": source_user.get("username") if source_user else None,
        "source_text": full_text(source) if source else None,
        "in_reply_to_id": _ref_id(tweet, "replied_to"),
        "metrics": tweet.get("public_metrics") or {},
    }


def read_store(out: Path) -> dict[str, dict]:
    store: dict[str, dict] = {}
    for path in sorted(out.glob(f"{MONTH_PREFIX}*.jsonl")):
        with open(path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec["post_id"] in store:
                    raise IngestError(f"{path.name}:{n} post_id {rec['post_id']} が保存先で重複している")
                store[rec["post_id"]] = rec
    return store


def store_hashes(out: Path) -> dict[str, str]:
    return {p.name: sha256_file(p) for p in sorted(out.glob(f"{MONTH_PREFIX}*.jsonl"))}


def read_state(out: Path) -> dict:
    path = out / "state.json"
    if not path.exists():
        return dict(EMPTY_STATE)
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError) as exc:
        raise IngestError(f"state.json を読めない（newest_id が分からないため上書きしない）: {exc}") from exc
    newest = state.get("newest_id") if isinstance(state, dict) else None
    if not isinstance(state, dict) or (newest is not None and not str(newest).isdigit()):
        raise IngestError("state.json の形式が不正（newest_id が分からないため上書きしない）")
    return {**EMPTY_STATE, **state}


def atomic_write(path: Path, text: str) -> None:
    """一時ファイルに書いてから置き換える。ほかの人の投稿の本文も入るので、本人だけが読める 0600（mkstemp の既定）のまま。"""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_report(path: Path, text: str) -> None:
    """--report の書き先。新しく作るときは 0600（/dev/stdout のような書き先も使えるように、置き換えはしない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)


def write_state(out: Path, state: dict) -> None:
    atomic_write(out / "state.json", json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def write_store(out: Path, store: dict[str, dict]) -> dict[str, int]:
    """月ファイルを1つずつ置き換える。複数月の途中で失敗すると一部の月だけ新しくなるが、各ファイルは壊れず再実行でそろう。"""
    by_month: dict[str, list[dict]] = {}
    for rec in store.values():
        by_month.setdefault(month_of(rec["created_at"], rec["post_id"]), []).append(rec)
    counts = {}
    for month, recs in sorted(by_month.items()):
        recs.sort(key=lambda r: int(r["post_id"]))
        body = "".join(json.dumps({k: r[k] for k in FIELDS}, ensure_ascii=False) + "\n" for r in recs)
        atomic_write(out / f"{MONTH_PREFIX}{month}.jsonl", body)
        counts[f"{MONTH_PREFIX}{month}.jsonl"] = len(recs)
    return counts


def _non_metric(rec: dict) -> str:
    return json.dumps({k: rec[k] for k in FIELDS if k != "metrics"}, sort_keys=True, ensure_ascii=False)


def source_coverage(records: Iterable[dict], tweets_by_id: dict) -> dict:
    """RT・引用の元投稿が includes に入っているか、全文（note_tweet）かを数える。"""
    total = found = with_note = text_only = ellipsis_text_only = 0
    missing: list[str] = []
    for rec in records:
        if rec["kind"] not in ("retweet", "quote"):
            continue
        total += 1
        src = tweets_by_id.get(rec["source_post_id"])
        if not src:
            missing.append(rec["post_id"])
            continue
        found += 1
        if (src.get("note_tweet") or {}).get("text"):
            with_note += 1
        else:
            text_only += 1
            if (src.get("text") or "").rstrip().endswith("…"):
                ellipsis_text_only += 1
    return {
        "rt_quote_total": total,
        "source_in_includes": found,
        "source_missing": len(missing),
        "source_missing_post_ids": missing,
        "source_with_note_tweet": with_note,
        "source_text_only": text_only,
        "source_text_only_ending_with_ellipsis": ellipsis_text_only,
    }


def legacy_ids(path: Path) -> set[str]:
    with open(path, encoding="utf-8") as f:
        items = json.load(f)
    ids = set()
    for t in items:
        inner = t.get("tweet") if isinstance(t.get("tweet"), dict) else {}
        for v in (t.get("id"), t.get("id_str"), inner.get("id"), inner.get("id_str")):
            if v is not None:
                ids.add(str(v))
    return ids


def ingest(
    inputs: list[Path],
    out: Path,
    fetched_at: str | None = None,
    legacy: Path | None = None,
    update_state: bool = True,
) -> dict:
    """取り込んで実行結果を返す。

    update_state=False のときは state.json に触れない（後の処理で分類まで成功してから
    呼び出し側が newest_id を進めるため。結果の newest_id_candidate を使う）。
    """
    out.mkdir(parents=True, exist_ok=True)
    run_at = _now()
    state = read_state(out)
    try:
        report: dict[str, Any] = {
            "run_at": run_at,
            "out": str(out),
            "fetched_at_arg": fetched_at,
            "update_state": update_state,
            "inputs": [{"path": str(p), "sha256": sha256_file(p)} for p in inputs],
        }
        tweets_by_id: dict[str, dict] = {}
        users_by_id: dict[str, dict] = {}
        timeline: list[dict] = []
        pages = 0
        for p in inputs:
            for page in load_pages(p):
                pages += 1
                inc = page.get("includes") or {}
                for t in inc.get("tweets") or []:
                    tweets_by_id[str(t["id"])] = t
                for u in inc.get("users") or []:
                    users_by_id[str(u["id"])] = u
                timeline.extend(page["data"])
        for t in timeline:
            tweets_by_id.setdefault(str(t["id"]), t)

        input_ids = [str(t["id"]) for t in timeline]
        records: dict[str, dict] = {}
        for t in timeline:
            rec = normalize(t, tweets_by_id, users_by_id, fetched_at)
            records[rec["post_id"]] = rec  # 同じ ID が複数入力にあれば後に渡した入力（新しい metrics）を採る

        legacy_info = None
        legacy_set: set[str] = set()
        if legacy:
            legacy_info = {"path": str(legacy), "sha256_before": sha256_file(legacy)}
            legacy_set = legacy_ids(legacy)
            legacy_info["legacy_unique_ids"] = len(legacy_set)

        before = read_store(out)
        hashes_before = store_hashes(out)
        store = dict(before)
        added = metrics_updated = unchanged = 0
        for pid, rec in records.items():
            old = store.get(pid)
            if old is None:
                store[pid] = rec
                added += 1
            elif old["metrics"] != rec["metrics"]:
                store[pid] = {**old, "metrics": rec["metrics"]}
                metrics_updated += 1
            else:
                unchanged += 1

        files = write_store(out, store)
        after = read_store(out)
        hashes_after = store_hashes(out)
        changed_non_metric_fields = sum(
            1 for pid in before if pid not in after or _non_metric(before[pid]) != _non_metric(after[pid])
        )

        candidates = [int(i) for i in records]
        if state.get("newest_id"):
            candidates.append(int(state["newest_id"]))
        newest = str(max(candidates)) if candidates else None
        if update_state:
            state = {"newest_id": newest, "last_run_at": run_at, "last_error": None}
            write_state(out, state)

        bundles = Counter(r["source_post_id"] for r in after.values() if r["source_post_id"])
        report.update(
            {
                "status": "ok",
                "pages": pages,
                "input_count": len(input_ids),
                "input_unique": len(set(input_ids)),
                "input_kinds": dict(Counter(r["kind"] for r in records.values())),
                "store_before": len(before),
                "added": added,
                "metrics_updated": metrics_updated,
                "unchanged": unchanged,
                "changed_non_metric_fields": changed_non_metric_fields,
                "store_after": len(after),
                "store_duplicate_post_ids": len(after) - len({r["post_id"] for r in after.values()}),
                "files": files,
                "file_sha256_before": hashes_before,
                "file_sha256_after": hashes_after,
                "newest_id_candidate": newest,
                "state": state,
                "source_coverage": source_coverage(records.values(), tweets_by_id),
                "bundles": {
                    "source_ids_with_records": len(bundles),
                    "source_ids_with_2plus_records": sum(1 for c in bundles.values() if c > 1),
                },
            }
        )
        if legacy_info is not None:
            legacy_info.update(
                {
                    "post_id_overlap": len(legacy_set & set(after)),
                    "source_post_id_overlap": len(legacy_set & set(bundles)),
                    "sha256_after": sha256_file(legacy),
                }
            )
            report["legacy"] = legacy_info
        return report
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        if update_state:
            write_state(out, {**state, "last_run_at": run_at, "last_error": message})
        raise IngestError(message) from exc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", action="append", required=True, type=Path, help="X API v2 のページ配列 JSON（複数可。後の入力が優先）")
    ap.add_argument("--out", required=True, type=Path, help="保存先フォルダ（posts_YYYY-MM.jsonl と state.json を置く。無ければ作る）")
    ap.add_argument("--fetched-at", default=None, help="取得日時（ISO8601）。不明なら省略し null で残す")
    ap.add_argument("--legacy", type=Path, default=None, help="別の形で持っている投稿の一覧（id か id_str を持つ JSON 配列。ID の突き合わせだけで、変更しない）")
    ap.add_argument("--report", type=Path, default=None, help="実行結果 JSON の保存先")
    ap.add_argument("--no-state", action="store_true", help="state.json を更新しない（カーソルは呼び出し側が進める）")
    args = ap.parse_args(argv)
    try:
        report = ingest(args.input, args.out, args.fetched_at, args.legacy, update_state=not args.no_state)
        code = 0
    except IngestError as exc:
        report = {"status": "error", "error": str(exc)}
        try:
            report["state"] = read_state(args.out)
        except IngestError as state_exc:
            report["state_error"] = str(state_exc)
        code = 1
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report:
        write_report(args.report, text)
    sys.stdout.write(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
