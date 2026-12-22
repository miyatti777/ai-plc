#!/usr/bin/env python3
"""ppm_state.py の既定の範囲を、MCP（AI の道具どうしをつなぐ接続）で返す口。読むだけ。

    python3 .claude/skills/ppm/ppm_state_mcp.py      # つなぐ道具が起動する（標準入力と標準出力でやり取りし、入力が閉じると終わる）

道具は ppm_state の1つだけで、引数は受け取らない。私生活の案件や計画の行の題名（--full の範囲）は、この口からは返さない。
MCP の版は、始まりのやり取り（initialize）のある 2025-11-25 以前と、無くなった 2026-07-28 の両方に応える。
設定の書き方は README_ppm_state.md。
"""
from __future__ import annotations

import contextlib
import json
import sys
from datetime import date
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ppm_state  # noqa: E402

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2024-11-05")  # 2025-03-26 は、まとめ送りを受ける決まりがあるので名乗らない
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_KEY = "io.modelcontextprotocol/clientCapabilities"
NO_YAML = "この Python に PyYAML が無いので読めない。設定の command に、PyYAML の入った Python を指定する"
INFO = {"name": "ppm-state", "version": "1"}
CAPABILITIES = {"tools": {}}
TOOL = {
    "name": "ppm_state",
    "title": "進行中の案件・答え待ち・今日の計画",
    "description": "進行中の案件（題名・状態・期限）、あなたの答えを待っている質問、今日の計画の件数を JSON で返す。読むだけ。"
                   "見せられない案件は hidden に件数だけ入る。",
    "inputSchema": {"type": "object", "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}


class RpcError(Exception):
    def __init__(self, code: int, message: str, data=None):
        super().__init__(message)
        self.body = {"code": code, "message": message, **({"data": data} if data is not None else {})}


def read_state() -> dict:
    with contextlib.redirect_stdout(sys.stderr):  # 標準出力には MCP の文だけを書く
        return ppm_state.read(date.today())


def call(params: dict) -> dict:
    if params.get("name") != TOOL["name"]:
        raise RpcError(-32602, "Unknown tool")
    if params.get("arguments") not in (None, {}):
        return {"content": [{"type": "text", "text": "ppm_state は引数を受け取らない"}], "isError": True}
    if ppm_state.yaml is None:
        return {"content": [{"type": "text", "text": NO_YAML}], "isError": True}
    try:
        text = json.dumps(read_state(), ensure_ascii=False)
    except Exception as exc:  # 例外の文には場所や中身が入りうるので、種類だけを出す
        print(f"[ppm_state_mcp] {type(exc).__name__}", file=sys.stderr)
        return {"content": [{"type": "text", "text": f"状態を読めなかった（{type(exc).__name__}）"}], "isError": True}
    return {"content": [{"type": "text", "text": text}], "isError": False}


def answer(method: str, params: dict) -> dict:
    meta = params.get("_meta")
    version = meta.get(VERSION_KEY) if isinstance(meta, dict) else None
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": CAPABILITIES, "serverInfo": INFO}
    if version is not None and version != MODERN and version not in LEGACY:
        raise RpcError(-32022, "Unsupported protocol version", {"supported": [MODERN, *LEGACY], "requested": str(version)})
    modern = version == MODERN
    if (modern or method == "server/discover") and not (modern and isinstance(meta.get(CLIENT_KEY), dict)):
        raise RpcError(-32602, f"Invalid params: _meta needs {VERSION_KEY} and {CLIENT_KEY}")
    if method == "server/discover":
        result = {"supportedVersions": [MODERN, *LEGACY], "capabilities": CAPABILITIES}
    elif method == "tools/list":
        result = {"tools": [TOOL]}
    elif method == "tools/call":
        result = call(params)
    elif method == "ping" and not modern:  # 2026-07-28 で無くなった
        result = {}
    else:
        raise RpcError(-32601, "Method not found")
    if modern:
        result["resultType"] = "complete"
        result["_meta"] = {"io.modelcontextprotocol/serverInfo": INFO}
        if method != "tools/call":
            result.update(ttlMs=0, cacheScope="private")
    return result


def handle(line: str) -> dict | None:
    """1行の JSON-RPC への返事。返事の要らない知らせなら None"""
    try:
        msg = json.loads(line)
    except (ValueError, RecursionError):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
    ok = isinstance(msg, dict) and msg.get("jsonrpc") == "2.0"
    rid = msg.get("id") if isinstance(msg, dict) else None
    if ok and ("result" in msg or "error" in msg) and "method" not in msg:
        return None
    good_id = isinstance(rid, (str, int)) and not isinstance(rid, bool)
    if not ok or not isinstance(msg.get("method"), str) or ("id" in msg and not good_id):
        return {"jsonrpc": "2.0", "id": rid if good_id else None, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in msg:
        return None
    params = msg.get("params", {})
    try:
        if not isinstance(params, dict):
            raise RpcError(-32602, "Invalid params")
        return {"jsonrpc": "2.0", "id": rid, "result": answer(msg["method"], params)}
    except RpcError as exc:
        return {"jsonrpc": "2.0", "id": rid, "error": exc.body}


def main() -> int:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8")
    for line in sys.stdin:
        if line.strip():
            reply = handle(line)
            if reply is not None:
                sys.stdout.write(json.dumps(reply) + "\n")  # ASCII だけにする（壊れた文字を含む id でも落ちない）
                sys.stdout.flush()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, BrokenPipeError):
        raise SystemExit(0) from None
