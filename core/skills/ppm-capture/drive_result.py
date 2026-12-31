#!/usr/bin/env python3
"""Drive のコネクタの結果（検索の応答・読んだ本文）を、会話の記録からファイルへ取り出す。

セッションの AI が検索の応答や長い文字起こしを書き写さずに済むようにする道具。Claude Code でだけ使える。
- 探すのは Claude Code の会話の記録（~/.claude/projects/*/*.jsonl。CLAUDE_CONFIG_DIR があればその下）の、直近に更新されたものだけ。
  別のリポジトリの会話の記録も開くが、取り出すのは下の条件に合う結果だけ
- 検索条件が一致する search_files、文書の ID が一致する read_file_content の呼び出しと、その結果だけを使う
- 本文は標準出力に出さない。書く先はリポジトリの外（スクラッチ）だけ。権限は自分だけ（0600）
- 見つからないときは NOT_FOUND を返す（そのときは AI が Write で保存する）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from drive_inbox import default_root  # noqa: E402

BODY_TOOL = "read_file_content"
FILES_TOOL = "search_files"
DEFAULT_WITHIN_HOURS = 6.0


def _fail(code: str, message: str, exit_code: int = 1) -> int:
    print(json.dumps({"ok": False, "error": code, "message": message}, ensure_ascii=False, indent=1))
    return exit_code


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def recent_transcripts(projects_dir: Path, within_hours: float, now: float | None = None) -> list[Path]:
    now = time.time() if now is None else now
    found = []
    if not projects_dir.is_dir():
        return found
    for p in projects_dir.glob("*/*.jsonl"):
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if now - mtime <= within_hours * 3600:
            found.append((mtime, p))
    return [p for _, p in sorted(found, reverse=True)]


def _result_text(content) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        return "".join(parts) if parts else None
    return None


def _scan(transcript: Path, tool_suffix: str, want) -> tuple[str, str] | None:
    """記録の中で、条件に合う呼び出しの最後の結果を（結果の行の時刻, 文字列）で返す。"""
    use_ids: set[str] = set()
    last = None
    try:
        f = open(transcript, encoding="utf-8")
    except OSError:
        return None
    with f:
        for line in f:
            if tool_suffix not in line and not use_ids:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            content = (row.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and str(block.get("name", "")).endswith(tool_suffix):
                    if want(block.get("input") or {}):
                        use_ids.add(block.get("id"))
                elif block.get("type") == "tool_result" and block.get("tool_use_id") in use_ids:
                    if block.get("is_error"):
                        continue
                    text = _result_text(block.get("content"))
                    if text:
                        last = (str(row.get("timestamp") or ""), text)
    return last


# 別ファイルに保存されたときの案内文。前の形「Output has been saved to <パス>.」と、
# 今の形「<persisted-output> Output too large (…). Full output saved to: <パス>」の両方を受ける
SAVED_RE = re.compile(r"(?:Output has been saved to|Full output saved to:)\s+(\S+?\.(?:txt|json))(?:[.\s]|$)")


def _load_result(text: str, transcript: Path):
    """結果の JSON を返す。長すぎて別ファイルに保存された結果は、その会話の tool-results の下からだけ読む。"""
    try:
        return json.loads(text)
    except ValueError:
        pass
    m = SAVED_RE.search(text)
    if not m:
        return None
    saved = Path(m.group(1))
    allowed = transcript.with_suffix("") / "tool-results"
    if not _inside(saved, allowed):
        return None
    try:
        return json.loads(saved.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_body(transcript: Path, file_id: str) -> dict | None:
    """その文書を最後に読んだ結果を返す（{"body":…, "title":…, "at":…}）。"""
    hit = _scan(transcript, BODY_TOOL, lambda i: i.get("fileId") == file_id)
    if not hit:
        return None
    data = _load_result(hit[1], transcript)
    body = data.get("fileContent") if isinstance(data, dict) else None
    if isinstance(body, str) and body.strip():
        return {"body": body, "title": data.get("title") or "", "at": hit[0]}
    return None


def find_files(transcript: Path, query: str, page_token: str | None = None) -> dict | None:
    """その検索条件（完全一致）とページで最後に検索した応答を返す（{"text":…, "at":…}）。"""
    hit = _scan(transcript, FILES_TOOL,
                lambda i: i.get("query") == query and (i.get("pageToken") or None) == (page_token or None))
    if not hit:
        return None
    data = _load_result(hit[1], transcript)
    if not isinstance(data, dict):
        return None
    return {"text": json.dumps(data, ensure_ascii=False), "at": hit[0]}


def _newest(hits: list[dict]) -> dict | None:
    """複数の会話の記録に結果があるときは、呼び出しの時刻が最も新しいものを使う（別の会話の古い結果を拾わない）。"""
    return max(hits, key=lambda h: h["at"]) if hits else None


def _write(out: Path, text: str) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(out), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(str(out), 0o600)


def save_body(file_id: str, out: Path, transcripts: list[Path]) -> dict | None:
    hit = _newest([h for h in (find_body(t, file_id) for t in transcripts) if h])
    if not hit:
        return None
    _write(out, hit["body"])
    return {"ok": True, "out": str(out), "chars": len(hit["body"]), "title": hit["title"], "read_at": hit["at"]}


def save_files(query: str, out: Path, transcripts: list[Path], page_token: str | None = None) -> dict | None:
    hit = _newest([h for h in (find_files(t, query, page_token) for t in transcripts) if h])
    if not hit:
        return None
    _write(out, hit["text"])
    data = json.loads(hit["text"])
    return {"ok": True, "out": str(out), "files": len(data.get("files") or []),
            "has_next_page": bool(data.get("nextPageToken")), "searched_at": hit["at"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("body", help="読んだ文書の本文を保存する")
    b.add_argument("--file-id", required=True, help="読んだ文書の ID（drive_inbox の一覧の file_id）")
    f = sub.add_parser("files", help="検索の応答の JSON を保存する")
    f.add_argument("--query", required=True, help="drive_inbox.py query が返した検索条件（そのまま）")
    f.add_argument("--page-token", help="続きのページを取ったときの pageToken（1ページ目は省く）")
    for p in (b, f):
        p.add_argument("--out", required=True, help="保存先（リポジトリの外。スクラッチ）")
        p.add_argument("--transcript", help="会話の記録の jsonl（省くと直近に更新されたものから探す）")
        p.add_argument("--within-hours", type=float, default=DEFAULT_WITHIN_HOURS)
        p.add_argument("--projects-dir", default=str(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"), help=argparse.SUPPRESS)
        p.add_argument("--repo-root", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    out = Path(a.out).expanduser()
    if not out.is_absolute():
        return _fail("OUT_NOT_ABSOLUTE", "保存先は絶対パスで渡す")
    repo = Path(a.repo_root) if a.repo_root else default_root()
    if _inside(out, repo) or _inside(out.parent, repo):
        return _fail("OUT_IN_REPO", "保存先はリポジトリの外（スクラッチ）にする")
    if a.transcript:
        transcripts = [Path(a.transcript).expanduser()]
    else:
        transcripts = recent_transcripts(Path(a.projects_dir), a.within_hours)
    res = save_body(a.file_id, out, transcripts) if a.cmd == "body" else save_files(a.query, out, transcripts, a.page_token)
    if not res:
        return _fail("NOT_FOUND", "会話の記録にその呼び出しの結果が無い。呼び直すか、Write で保存する", 3)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
