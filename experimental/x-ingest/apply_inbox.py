#!/usr/bin/env python3
"""受け口のフォルダに届いた X の取得結果を検証し、保存先に取り込む。

受け口は pending/・applied/・failed/ の3フォルダ。取得する側（利用者が用意する）が pending/ に
1回分として3つのファイルを平置きで置く。

    <取得日時>.json           X API v2 形式のページ配列
    <取得日時>.manifest.json  schema aiplc.x_inbox.v1
    <取得日時>.run.json       取得の実行ログ

1回分ずつ取得日時の順に、検証 → ingest.py（--no-state 相当、manifest の fetched_at）→
保存先の raw/YYYY-MM/ に保管 → 分類の呼び出し口 → applied/ へ移動、と進める。
failed/ にファイルが残っている間は何も処理しない。X には接続しない。

実行例:
    python3 tools/XIngest/apply_inbox.py --inbox <受け口> --stock <保存先> \\
        --user-id <対象のアカウントの数字の ID> --classify-cmd "<分類コマンド>"
    python3 tools/XIngest/apply_inbox.py --inbox <受け口> --requeue 2026-01-20T213000Z
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingest  # noqa: E402

SCHEMA = "aiplc.x_inbox.v1"
STEM_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2})(\d{2})(\d{2})Z$")
SUFFIXES = {"raw": ".json", "manifest": ".manifest.json", "run": ".run.json", "override": ".override.json"}
RESULT_SUFFIX = ".result.json"
MANIFEST_KEYS = (
    "fetched_at",
    "user_id",
    "posts",
    "truncated",
    "raw_file",
    "raw_sha256",
    "run_file",
)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PENDING_CLASSIFICATION = 2


class Rejected(Exception):
    pass


class LedgerError(Exception):
    pass


class LockError(Exception):
    pass


def _now() -> str:
    return ingest._now()


def stem_of(name: str) -> str | None:
    for suffix in sorted(SUFFIXES.values(), key=len, reverse=True):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    if name.endswith(RESULT_SUFFIX):
        return name[: -len(RESULT_SUFFIX)]
    return None


def stem_to_iso(stem: str) -> str | None:
    m = STEM_RE.match(stem)
    if not m:
        return None
    y, mo, d, h, mi, s = m.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}Z"


def inbox_dirs(inbox: Path) -> dict[str, Path]:
    return {name: inbox / name for name in ("pending", "applied", "failed")}


def files_in(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if (p.is_symlink() or p.is_file()) and not p.name.startswith("."))


def group_pending(pending: Path) -> dict[str, dict[str, Path]]:
    groups: dict[str, dict[str, Path]] = {}
    for p in files_in(pending):
        stem = stem_of(p.name)
        key = None
        if stem is not None:
            for k, suffix in sorted(SUFFIXES.items(), key=lambda kv: len(kv[1]), reverse=True):
                if p.name == stem + suffix:
                    key = k
                    break
        groups.setdefault(stem if stem is not None else p.name, {})[key or "unknown"] = p
    return dict(sorted(groups.items()))


def read_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


LEDGER = "applied.jsonl"


def ledger_path(stock: Path) -> Path:
    return stock / "raw" / LEDGER


def applied_index(applied: Path, stock: Path) -> dict[str, str]:
    """取り込み済み（applied）の raw_sha256 → stem。保存先の raw/applied.jsonl と applied/ の result の和。

    applied/ は保持期間で消すことがあるため、保存先の台帳も見る。
    """
    index: dict[str, str] = {}
    ledger = ledger_path(stock)
    if ledger.exists():
        for n, line in enumerate(ledger.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                index[rec["raw_sha256"]] = rec["stem"]
            except (ValueError, KeyError, TypeError) as exc:
                raise LedgerError(f"{ledger}:{n} を読めない（二重の受け取りを判定できないため止める）: {exc}") from exc
    for p in files_in(applied):
        if not p.name.endswith(RESULT_SUFFIX):
            continue
        try:
            res = read_json(p)
        except (OSError, ValueError):
            continue
        if res.get("status") == "applied" and res.get("raw_sha256"):
            index.setdefault(res["raw_sha256"], res.get("stem", p.name[: -len(RESULT_SUFFIX)]))
    return index


def append_ledger(stock: Path, entry: dict) -> None:
    path = ledger_path(stock)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = path.read_text(encoding="utf-8") if path.exists() else ""
    ingest.atomic_write(path, body + json.dumps(entry, ensure_ascii=False) + "\n")


def validate(stem: str, group: dict[str, Path], stock: Path, user_id: str) -> dict:
    """取り込んでよいかを確かめる。問題があれば Rejected。保存先・state.json には触れない。"""
    if "unknown" in group:
        raise Rejected(f"受け口の命名規則に合わないファイルがある: {group['unknown'].name}")
    links = [p.name for p in group.values() if p.is_symlink()]
    if links:
        raise Rejected(f"シンボリックリンクは受け取らない: {', '.join(links)}")
    fetched_iso = stem_to_iso(stem)
    if fetched_iso is None:
        raise Rejected(f"ファイル名の取得日時が YYYY-MM-DDTHHMMSSZ でない: {stem}")
    if "manifest" not in group:
        raise Rejected("manifest が無い")
    if "raw" not in group:
        raise Rejected("生データが無い")
    try:
        manifest = read_json(group["manifest"])
    except ValueError as exc:
        raise Rejected(f"manifest を JSON として読めない: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        raise Rejected(f"manifest の schema が {SCHEMA} でない")
    missing = [k for k in MANIFEST_KEYS if k not in manifest]
    if missing:
        raise Rejected(f"manifest に項目が無い: {', '.join(missing)}")
    if manifest["fetched_at"] != fetched_iso:
        raise Rejected(f"manifest の fetched_at {manifest['fetched_at']!r} がファイル名の取得日時 {fetched_iso} と合わない")
    if str(manifest["user_id"]) != user_id:
        raise Rejected(f"manifest の user_id {manifest['user_id']!r} が対象 {user_id} でない")
    if manifest["raw_file"] != group["raw"].name:
        raise Rejected(f"manifest の raw_file {manifest['raw_file']!r} が生データのファイル名と合わない")
    if manifest["run_file"] != stem + SUFFIXES["run"]:
        raise Rejected(f"manifest の run_file {manifest['run_file']!r} が実行ログのファイル名と合わない")
    if "run" not in group:
        raise Rejected("実行ログが無い")
    actual_sha = ingest.sha256_file(group["raw"])
    if manifest["raw_sha256"] != actual_sha:
        raise Rejected(f"生データの sha256 が manifest と合わない（manifest {manifest['raw_sha256']}、実際 {actual_sha}）")
    if type(manifest["posts"]) is not int or type(manifest["truncated"]) is not bool:
        raise Rejected("manifest の posts は整数、truncated は true/false でなければならない")
    override = read_override(group)
    if manifest["truncated"] and not override.get("accept_truncated"):
        raise Rejected("truncated（上限で打ち切った回）。gap を埋めるまで取り込まない")
    try:
        pages = read_json(group["raw"])
    except ValueError as exc:
        raise Rejected(f"生データを JSON として読めない（ツールのラッパー行が残っている可能性）: {exc}") from exc
    if not isinstance(pages, list) or not pages:
        raise Rejected("生データがページ配列（空でない JSON 配列）でない")
    data_count = 0
    max_id = None
    for i, page in enumerate(pages):
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            raise Rejected(f"page {i} に data 配列が無い")
        for t in page["data"]:
            if not isinstance(t, dict):
                raise Rejected(f"page {i} の data に投稿でない要素がある")
            if str(t.get("author_id")) != user_id:
                raise Rejected(f"page {i} の data に対象のアカウント以外の投稿がある（post_id {t.get('id')}、author_id {t.get('author_id')}）")
            data_count += 1
            if str(t.get("id", "")).isdigit():
                max_id = max(max_id or 0, int(t["id"]))
    if manifest["posts"] != data_count:
        raise Rejected(f"manifest の posts {manifest['posts']} が data の件数 {data_count} と合わない")
    stock_raw = stock / "raw" / stem[:7] / group["raw"].name
    if stock_raw.exists() and ingest.sha256_file(stock_raw) != actual_sha:
        raise Rejected(f"保存先の raw に同名で中身の違うファイルがある: {stock_raw}")
    return {
        "manifest": manifest,
        "raw_sha256": actual_sha,
        "data_count": data_count,
        "max_id": str(max_id) if max_id is not None else None,
        "stock_raw": stock_raw,
        "accepted_truncated": bool(manifest["truncated"] and override.get("accept_truncated")),
        "accept_out_of_order": bool(override.get("accept_out_of_order")),
    }


def read_override(group: dict[str, Path]) -> dict:
    if "override" not in group:
        return {}
    try:
        override = read_json(group["override"])
    except ValueError as exc:
        raise Rejected(f"override を JSON として読めない: {exc}") from exc
    if not isinstance(override, dict):
        raise Rejected("override が JSON オブジェクトでない")
    return override


def store_raw(src: Path, dest: Path, sha: str) -> str:
    if dest.exists():
        return "already_present"
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        if ingest.sha256_file(Path(tmp)) != sha:
            raise OSError(f"コピー後の sha256 が合わない: {dest}")
        os.replace(tmp, dest)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return "stored"


def run_classifier(cmd: str, env_extra: dict[str, str], timeout: int) -> dict:
    env = {**os.environ, **env_extra}
    try:
        proc = subprocess.run(shlex.split(cmd), env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"分類の呼び出し口が {timeout} 秒で終わらない"}
    except OSError as exc:
        return {"ok": False, "error": f"分類の呼び出し口を起動できない: {exc}"}
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout[-2000:],
        "stderr_tail": proc.stderr[-2000:],
        **({} if proc.returncode == 0 else {"error": f"分類の呼び出し口が終了コード {proc.returncode}"}),
    }


def move_group(group: dict[str, Path], dest_dir: Path) -> list[str]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    moved = []
    for p in group.values():
        target = dest_dir / p.name
        if target.exists():
            raise OSError(f"移動先に同名のファイルがある: {target}")
        os.replace(p, target)
        moved.append(target.name)
    return moved


def write_result(dest_dir: Path, name: str, result: dict) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    ingest.atomic_write(dest_dir / name, json.dumps(result, ensure_ascii=False, indent=2) + "\n")


def ingest_summary(report: dict) -> dict:
    keys = ("input_count", "input_unique", "store_before", "added", "metrics_updated", "unchanged",
            "changed_non_metric_fields", "store_after", "store_duplicate_post_ids", "files", "newest_id_candidate")
    return {k: report.get(k) for k in keys}


def _fail(stage: str, reason: str, stem: str, group: dict[str, Path], dirs: dict[str, Path], result: dict,
          stock: Path | None = None) -> dict:
    result.update({"status": "failed", "stage": stage, "reason": reason})
    if stock is not None:
        _record_error(stock, f"{stem}: {reason}")
    write_result(dirs["failed"], stem + RESULT_SUFFIX, result)
    move_group(group, dirs["failed"])
    return result


def _plan_state(stock: Path, newest: str | None, run_at: str) -> dict:
    state = ingest.read_state(stock)
    candidates = [int(x) for x in (state.get("newest_id"), newest) if x]
    return {"newest_id": str(max(candidates)) if candidates else None, "last_run_at": run_at, "last_error": None}


def _finish_interrupted_move(stem: str, group: dict[str, Path], dirs: dict[str, Path], stock: Path,
                             result: dict) -> dict | None:
    """applied/ に result があり、その回のファイルの一部だけが pending/ に残っているとき、残りを applied/ へ移して終える。

    pending に残った生データか manifest が result の raw_sha256 と一致し、applied/ に残りのファイルがある場合だけ。
    それ以外は None（通常の検証へ回す）。
    """
    res_path = dirs["applied"] / (stem + RESULT_SUFFIX)
    if not res_path.exists():
        return None
    try:
        prev = read_json(res_path)
    except (OSError, ValueError):
        return None
    sha = prev.get("raw_sha256") if prev.get("status") == "applied" else None
    if not sha:
        return None
    if "raw" in group:
        if ingest.sha256_file(group["raw"]) != sha:
            return None
    elif "manifest" in group:
        try:
            if read_json(group["manifest"]).get("raw_sha256") != sha:
                return None
        except (OSError, ValueError, AttributeError):
            return None
        if not (dirs["applied"] / (stem + SUFFIXES["raw"])).exists():
            return None
    else:
        return None
    present = [p for p in group.values() if (dirs["applied"] / p.name).exists()]
    if len(present) == len(group):
        return None
    for p in present:
        if ingest.sha256_file(dirs["applied"] / p.name) != ingest.sha256_file(p):
            return None
    for p in group.values():
        target = dirs["applied"] / p.name
        if target.exists():
            p.unlink()
        else:
            os.replace(p, target)
    planned = _plan_state(stock, (prev.get("state_after") or {}).get("newest_id"), result["run_at"])
    ingest.write_state(stock, planned)
    result.update({"status": "applied", "raw_sha256": sha, "resumed_after_interruption": True,
                   "reason": "前回の applied の移動の途中で止まった回の残りを applied/ へ移した", "state_after": planned})
    return result


def process_one(stem: str, group: dict[str, Path], dirs: dict[str, Path], stock: Path, user_id: str,
                classify_cmd: str | None, timeout: int, seen: dict[str, str]) -> dict:
    run_at = _now()
    result: dict[str, Any] = {"stem": stem, "run_at": run_at, "files": sorted(p.name for p in group.values())}
    finished = _finish_interrupted_move(stem, group, dirs, stock, result)
    if finished is not None:
        return finished
    try:
        checked = validate(stem, group, stock, user_id)
    except Exception as exc:  # 想定外の入力でも pending に残さず failed/ で止める
        return _fail("validate", str(exc) if isinstance(exc, Rejected) else f"{type(exc).__name__}: {exc}",
                     stem, group, dirs, result)

    manifest = checked["manifest"]
    result.update({"raw_sha256": checked["raw_sha256"], "fetched_at": manifest["fetched_at"],
                   "posts": checked["data_count"], "accepted_truncated": checked["accepted_truncated"]})
    if seen.get(checked["raw_sha256"]) == stem and not (dirs["applied"] / (stem + RESULT_SUFFIX)).exists():
        result.update({"status": "applied", "resumed_after_interruption": True,
                       "reason": "台帳に記録済みで applied/ に result が無い（台帳の記録後に止まったか、applied/ を消した後の同じ回の再送）。取り込み・分類はせず applied/ へ移して終える"})
        planned = _plan_state(stock, checked["max_id"], run_at)
        result["state_after"] = planned
        write_result(dirs["applied"], stem + RESULT_SUFFIX, result)
        move_group(group, dirs["applied"])
        ingest.write_state(stock, planned)
        return result
    clash = [p.name for p in group.values()
             if (dirs["applied"] / p.name).exists()
             and ingest.sha256_file(dirs["applied"] / p.name) != ingest.sha256_file(p)]
    if clash:
        return _fail("validate", f"applied/ に同名で中身の違うファイルがある: {', '.join(clash)}", stem, group, dirs, result)
    if checked["raw_sha256"] in seen:
        stamp = run_at.replace(":", "")
        result.update({"status": "duplicate", "duplicate_of": seen[checked["raw_sha256"]],
                       "reason": "同じ raw_sha256 の回を取り込み済み。取り込まず、届いたファイルは applied/duplicates/ に移す"})
        write_result(dirs["applied"], f"{stem}.duplicate-{stamp}{RESULT_SUFFIX}", result)
        move_group(group, dirs["applied"] / "duplicates" / f"{stem}.duplicate-{stamp}")
        return result

    latest = max(seen.values(), default=None)
    if latest and stem < latest and not checked["accept_out_of_order"]:
        return _fail("validate", f"取得日時が取り込み済みの最新の回 {latest} より古い（metrics が古い値に戻るため取り込まない）",
                     stem, group, dirs, result)

    try:
        report = ingest.ingest([group["raw"]], stock, fetched_at=manifest["fetched_at"], update_state=False)
        result["ingest"] = ingest_summary(report)
        result["stock_raw"] = {"path": str(checked["stock_raw"]),
                               "action": store_raw(group["raw"], checked["stock_raw"], checked["raw_sha256"])}
    except Exception as exc:
        return _fail("ingest", f"{type(exc).__name__}: {exc}", stem, group, dirs, result, stock)

    if not classify_cmd:
        result.update({"status": "pending_classification",
                       "reason": "分類の呼び出し口が指定されていない。取り込みまでで止め、ファイルは pending/ に残す"})
        return result

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)
        report_path = f.name
    try:
        cls = run_classifier(classify_cmd, {
            "X_INBOX_STEM": stem,
            "X_INBOX_RAW": str(group["raw"]),
            "X_INBOX_MANIFEST": str(group["manifest"]),
            "X_INGEST_REPORT": report_path,
            "X_STOCK_DIR": str(stock),
        }, timeout)
    finally:
        os.unlink(report_path)
    result["classify"] = cls
    if not cls["ok"]:
        return _fail("classify", cls["error"], stem, group, dirs, result, stock)

    # 台帳 → result → 移動 → state の順。どこで止まっても次の実行で二重に取り込まない
    append_ledger(stock, {"stem": stem, "raw_sha256": checked["raw_sha256"], "fetched_at": manifest["fetched_at"],
                          "applied_at": run_at})
    planned = _plan_state(stock, report.get("newest_id_candidate"), run_at)
    result.update({"status": "applied", "state_after": planned})
    write_result(dirs["applied"], stem + RESULT_SUFFIX, result)
    move_group(group, dirs["applied"])
    ingest.write_state(stock, planned)
    return result


def _record_error(stock: Path, message: str) -> None:
    try:
        state = ingest.read_state(stock)
    except ingest.IngestError:
        return
    ingest.write_state(stock, {**state, "last_run_at": _now(), "last_error": message})


@contextlib.contextmanager
def path_lock(path: Path, kind: str):
    """フォルダごとの排他。ロックファイルは受け口・保存先に置かない（commit されないように一時フォルダ）。

    一時フォルダの名前は予想できるので、リンクはたどらず、中身も切り詰めない。自分のふつうのファイルでなければ使わない。
    """
    key = hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:16]
    name = Path(tempfile.gettempdir()) / f"apply_inbox-{kind}-{key}.lock"
    try:
        fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as exc:
        raise LockError(f"ロックファイルを開けない（リンクか、ほかの人のファイル）: {name}") from exc
    with os.fdopen(fd, "rb", buffering=0) as lock:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise LockError(f"ロックファイルが自分のふつうのファイルでない: {name}")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def inbox_lock(inbox: Path):
    return path_lock(inbox, "inbox")


LOCKED = {"status": "locked", "reason": "別の apply_inbox が実行中"}


def apply(inbox: Path, stock: Path, user_id: str, classify_cmd: str | None = None,
          timeout: int = 3600) -> tuple[int, dict]:
    dirs = inbox_dirs(inbox)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"run_at": _now(), "inbox": str(inbox), "stock": str(stock), "results": []}
    with inbox_lock(inbox) as locked, path_lock(stock, "stock") as stock_locked:
        if not (locked and stock_locked):
            report.update(LOCKED)
            return EXIT_FAILED, report
        blocking = files_in(dirs["failed"])
        if blocking:
            report.update({"status": "blocked_by_failed", "failed_files": [p.name for p in blocking],
                           "reason": "failed/ にファイルが残っているため後続を処理しない。README の再処理手順で解消する"})
            return EXIT_FAILED, report
        try:
            seen = applied_index(dirs["applied"], stock)
        except LedgerError as exc:
            report.update({"status": "error", "reason": str(exc)})
            return EXIT_FAILED, report
        for stem, group in group_pending(dirs["pending"]).items():
            res = process_one(stem, group, dirs, stock, user_id, classify_cmd, timeout, seen)
            report["results"].append(res)
            if res["status"] == "applied" and res.get("raw_sha256"):
                seen[res["raw_sha256"]] = stem
            elif res["status"] == "failed":
                report.update({"status": "failed", "reason": f"{stem}: {res['reason']}。後続は処理しない"})
                return EXIT_FAILED, report
            elif res["status"] == "pending_classification":
                report.update({"status": "pending_classification", "reason": res["reason"]})
                return EXIT_PENDING_CLASSIFICATION, report
        report["status"] = "ok"
        return EXIT_OK, report


def requeue(inbox: Path, stem: str, accept_truncated: bool = False, accept_out_of_order: bool = False,
            note: str | None = None) -> tuple[int, dict]:
    """failed/ の1回分を pending/ に戻す。result は failed/resolved/ に移して残す。"""
    dirs = inbox_dirs(inbox)
    with inbox_lock(inbox) as locked:
        if not locked:
            return EXIT_FAILED, dict(LOCKED)
        files = [p for p in files_in(dirs["failed"]) if stem_of(p.name) == stem]
        result_file = dirs["failed"] / (stem + RESULT_SUFFIX)
        data_files = [p for p in files if p != result_file]
        if not data_files:
            return EXIT_FAILED, {"status": "error", "reason": f"failed/ に {stem} のファイルが無い"}
        for p in data_files:
            if (dirs["pending"] / p.name).exists():
                return EXIT_FAILED, {"status": "error", "reason": f"pending/ に同名のファイルがある: {p.name}"}
        dirs["pending"].mkdir(parents=True, exist_ok=True)
        moved = []
        for p in data_files:
            os.replace(p, dirs["pending"] / p.name)
            moved.append(p.name)
        if accept_truncated or accept_out_of_order:
            override_path = dirs["pending"] / (stem + SUFFIXES["override"])
            try:
                override = read_json(override_path) if override_path.exists() else {}
            except ValueError:
                override = {}
            if not isinstance(override, dict):
                override = {}
            if accept_truncated:
                override["accept_truncated"] = True
            if accept_out_of_order:
                override["accept_out_of_order"] = True
            override.update({"note": note, "recorded_at": _now()})
            ingest.atomic_write(override_path, json.dumps(override, ensure_ascii=False, indent=2) + "\n")
            if override_path.name not in moved:
                moved.append(override_path.name)
        archived = None
        if result_file.exists():
            resolved = dirs["failed"] / "resolved"
            resolved.mkdir(exist_ok=True)
            archived = resolved / f"{stem}.requeued-{_now().replace(':', '')}{RESULT_SUFFIX}"
            os.replace(result_file, archived)
        return EXIT_OK, {"status": "requeued", "stem": stem, "moved_to_pending": moved,
                         "archived_result": str(archived) if archived else None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--inbox", required=True, type=Path, help="受け口フォルダ（pending/・applied/・failed/ を持つ）")
    ap.add_argument("--stock", type=Path, help="保存先フォルダ（ingest.py の --out と同じ場所。--requeue のとき以外は必須）")
    ap.add_argument("--classify-cmd", default=None,
                    help="分類の呼び出し口。終了コード 0 で成功。省くと取り込みまでで止める（pending_classification）")
    ap.add_argument("--classify-timeout", type=int, default=3600)
    ap.add_argument("--user-id", default=None, help="対象のアカウントの数字の ID（--requeue のとき以外は必須）")
    ap.add_argument("--report", type=Path, default=None, help="実行結果 JSON の保存先")
    ap.add_argument("--requeue", metavar="STEM", default=None, help="failed/ の1回分を pending/ に戻す")
    ap.add_argument("--accept-truncated", action="store_true", help="--requeue と併用。gap を埋めた後に truncated の回を取り込む")
    ap.add_argument("--accept-out-of-order", action="store_true",
                    help="--requeue と併用。取り込み済みの最新より古い取得日時の回を、metrics が古くなると承知で取り込む")
    ap.add_argument("--note", default=None, help="--accept-truncated・--accept-out-of-order の理由")
    args = ap.parse_args(argv)
    if not args.requeue and (args.stock is None or not re.fullmatch(r"[0-9]+", args.user_id or "")):
        ap.error("--stock と、数字の --user-id が必要（--requeue のときを除く）")
    try:
        if args.requeue:
            code, report = requeue(args.inbox, args.requeue, args.accept_truncated, args.accept_out_of_order, args.note)
        else:
            code, report = apply(args.inbox, args.stock, args.user_id, args.classify_cmd, args.classify_timeout)
    except LockError as exc:
        code, report = EXIT_FAILED, {"status": "error", "reason": str(exc)}
    text = json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n"
    if args.report:
        ingest.write_report(args.report, text)
    sys.stdout.write(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
