#!/usr/bin/env python3
"""YamlViewer — AI-PLC が出す YAML を読みやすく見る閲覧専用のローカルサーバ。

対象: AIPM の箱の registers（hypotheses・issues・wbs・roadmap・todo と、契約 v5 からの stakeholders、
v7 からの questions、v8 からの mvps。古い箱の横に添えたものも読む。新しい形は Sheets/ 直下、
古い形は Documents/aipm_project/registers/）と、Layer の intent・context・backlog。
127.0.0.1 だけで listen し、GET 以外は受けない。何も書かない。
画面から任意のパスは受け取らず、サーバが見つけた（または --path で渡された）一覧の番号だけを受ける。
Layer を指定して開くとき（/?layer=<scope_id>）も、受けるのは scope_id の文字だけで、置き場はサーバが Flow から探す。
Flow は全部の月を走査する（全体は FULL_SCAN_TTL ごと、その間は新しい日付フォルダと見つけ済みの sublayers/ だけ）。
同じ scope_id の Layer が複数あるときは候補を返し、at（見つけ済みの Layer のパスとの照合だけ）で1つに決める。
YAML が壊れていても最後の正常な状態を返す。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

import yaml

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
DEFAULT_PORT = 8772
REPO_ROOT = HERE.parents[1]
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
REGISTER_FILES = ("hypotheses", "questions", "mvps", "issues", "wbs", "roadmap", "todo", "stakeholders")   # stakeholders: 契約 v5 から、questions: 契約 v7 からと横に添えた質問票、mvps: 契約 v8 からと横に添えた試作のシート（どれも同じ場所・同じ名前）
LIST_KEYS = {"hypotheses": "hypotheses", "questions": "questions", "mvps": "mvps", "issues": "issues", "wbs": "wbs", "roadmap": "roadmap", "todo": "todo", "stakeholders": "stakeholders"}
LAYER_FILES = ("intent", "context", "backlog")
PRUNE_DIRS = frozenset({"documents", "context", "agents", "node_modules", "__pycache__", "sheets", "sublayers_bak"})
MONTH_DIR = re.compile(r"^\d{6}$")
DAY_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SCAN_TTL = 5.0        # 新しい日付フォルダと sublayers/ を見直す間隔（秒）
FULL_SCAN_TTL = 30.0  # Flow の全部の月を走査し直す間隔（秒）
RESCAN_ON_MISS = 5.0  # 見つからない scope_id で全体を走査し直す最短の間隔（秒）
RECENT_MONTHS = 2     # 間の走査で見る月の数と、
RECENT_DAYS = 2       # その月ごとの新しい日付フォルダの数
MAX_AT = 512          # /api/find の at の長さの上限
MAX_Q = 200           # /api/list の q の長さの上限
GOAL_CHARS = 200      # 一覧に載せる Goal の長さ
RELOAD_TTL = 1.5
MAX_BYTES = 8 * 1024 * 1024
SCOPE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")  # /api/find が受ける scope_id の形（パスの文字は通さない）


MAX_NODES = 200_000


def _jsonable(value: Any, _stack: Optional[set] = None, _count: Optional[list] = None) -> Any:
    """YAML の値を JSON にできる形に直す（日付キー・日付・nan・循環）。循環と alias の爆発は例外。"""
    stack = _stack if _stack is not None else set()
    count = _count if _count is not None else [0]
    count[0] += 1
    if count[0] > MAX_NODES:
        raise ValueError(f"要素が多すぎます（{MAX_NODES} 超。大きすぎるか alias の展開）")
    if isinstance(value, (str, bool, int)) or value is None:
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    if isinstance(value, (dict, list, tuple, set)):
        if id(value) in stack:
            raise ValueError("循環した参照（alias）があります")
        stack.add(id(value))
        try:
            if isinstance(value, dict):
                return {_key_name(k): _jsonable(v, stack, count) for k, v in value.items()}
            return [_jsonable(v, stack, count) for v in value]
        finally:
            stack.discard(id(value))
    return str(value)  # date・datetime など


def _key_name(k: Any) -> str:
    """mapping のキーの表示名（YAML の語で。True/None を Python 風にしない）。"""
    if k is True:
        return "true"
    if k is False:
        return "false"
    if k is None:
        return "null"
    return str(k)


HARD_ERROR_PREFIXES = ("ファイルが大きすぎます", "要素が多すぎます")


def _read_yaml(path: Path, base: Optional[Path] = None) -> Any:
    if base is not None and not path.resolve().is_relative_to(base.resolve()):
        raise ValueError("置き場の外のファイル（symlink）は読みません")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("ファイルが大きすぎます（8MB 超）")
    docs = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
    data = docs[0] if len(docs) == 1 else (None if not docs else docs)  # `---` で区切った複数のドキュメントは一覧にする
    return _jsonable(data)


def _err_text(exc: Exception) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None)
    if mark is not None and problem:
        return f"{type(exc).__name__}: {problem}（{mark.line + 1} 行目 {mark.column + 1} 文字目）"
    return f"{type(exc).__name__}: {str(exc)[:120]}"


def _stat_ns(path: Path) -> Optional[int]:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _file_key(path: Path) -> Optional[tuple[int, int, int]]:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _iso(ns: Optional[int]) -> Optional[str]:
    if ns is None:
        return None
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ns / 1e9))


# --- 置き場の探索 -----------------------------------------------------------

def registers_dir_of(path: Path) -> Optional[Path]:
    """渡されたパス（箱・Layer・registers フォルダのどれでも）から registers の置き場を決める。"""
    cands = [path, path / "Sheets", path / "Documents" / "aipm_project" / "registers", path / "registers"]
    for c in cands:
        if c.is_dir() and any((c / f"{f}.yaml").is_file() for f in REGISTER_FILES):
            return c
    return None


def layer_dir_of(path: Path) -> Optional[Path]:
    """渡されたパスから Layer（intent.yaml のあるフォルダ）を決める。registers から上へ辿る。"""
    p = path
    for _ in range(6):
        if (p / "intent.yaml").is_file():
            return p
        if p.parent == p:
            break
        p = p.parent
    return None


def _is_date_tree(flow_root: Path, folder: Path) -> bool:
    try:
        rel = folder.relative_to(flow_root).parts
    except ValueError:
        return False
    return len(rel) >= 2 and bool(MONTH_DIR.match(rel[0])) and bool(DAY_DIR.match(rel[1]))


def scan_tops(tops: list[Path]) -> list[Path]:
    """tops の下の Layer（intent.yaml のあるフォルダ）を集める。隠しフォルダ・PRUNE_DIRS・symlink には降りない。"""
    found: list[Path] = []
    for top in tops:
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in PRUNE_DIRS]
            if "intent.yaml" in filenames:
                found.append(Path(dirpath))
    return found


def _dirs_desc(folder: Path, pattern: re.Pattern) -> list[Path]:
    try:
        return sorted((d for d in folder.iterdir() if d.is_dir() and not d.is_symlink() and pattern.match(d.name)), reverse=True)
    except OSError:
        return []


def scan_flow(flow_root: Path, months: Optional[int] = None) -> list[Path]:
    """Flow の Layer を集める。months を渡すと新しい月からその数だけ、渡さなければ全部の月。"""
    month_dirs = _dirs_desc(flow_root, MONTH_DIR)
    return scan_tops(month_dirs if months is None else month_dirs[:months])


def recent_day_dirs(flow_root: Path) -> list[Path]:
    """新しい月 RECENT_MONTHS 個の、それぞれ新しい日付フォルダ RECENT_DAYS 個（新しい Layer ができる所）。"""
    days: list[Path] = []
    for month in _dirs_desc(flow_root, MONTH_DIR)[:RECENT_MONTHS]:
        days.extend(_dirs_desc(month, DAY_DIR)[:RECENT_DAYS])
    return days


# --- 読み込み ---------------------------------------------------------------

class YamlFile:
    """1つの YAML を、壊れていても最後の正常な状態を保って読む。"""

    def __init__(self, path: Path, base: Optional[Path] = None):
        self.path = path
        self.base = base
        self._key: Optional[tuple[int, int, int]] = None
        self._good: Any = None
        self._error: Optional[str] = None
        self._retry = True   # エラー中に同じ mtime でも読み直すか（大きすぎる・要素が多すぎる・深すぎるは読み直さない）
        self._checked = 0.0
        self._lock = threading.Lock()

    def read(self) -> dict:
        with self._lock:
            now = time.monotonic()
            key = _file_key(self.path)
            if now - self._checked >= RELOAD_TTL or key != self._key:
                self._checked = now
                if key is None:
                    self._key = None
                    self._error = "ファイルがありません" if self._good is None else "ファイルが見つかりません（最後の正常な状態を表示）"
                elif key != self._key or (self._error and self._retry):
                    try:
                        self._good = _read_yaml(self.path, self.base)
                        self._error, self._retry = None, True
                    except Exception as exc:  # 保存途中・不正 YAML・JSON にできない値
                        self._error = f"読めませんでした（{_err_text(exc)}）"
                        self._retry = not (isinstance(exc, RecursionError) or str(exc).startswith(HARD_ERROR_PREFIXES))
                    self._key = key
            return {"exists": key is not None, "data": self._good, "error": self._error, "mtime": _iso(key[0] if key else None)}


def _rows(data: Any, key: str) -> tuple[list[dict], Optional[str]]:
    """一覧の行と、形が契約と違うときの説明。空ファイル（None）は行なし・警告なし。"""
    if data is None:
        return [], None
    if not isinstance(data, dict):
        return [], f"形が契約と違います（最上位が {type(data).__name__} で、{key}: の mapping ではありません）"
    rows = data.get(key)
    if rows is None:
        return [], f"形が契約と違います（{key}: の欄がありません）"
    if not isinstance(rows, list):
        return [], f"形が契約と違います（{key} が一覧（list）ではありません）"
    bad = sum(1 for r in rows if not isinstance(r, dict))
    return [r for r in rows if isinstance(r, dict)], (f"{bad} 行が mapping ではないので飛ばしました" if bad else None)


MAX_CONTRACT_BYTES = 65536   # 契約の記録（format_contract.yaml）を読む大きさの上限


def _filled(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def question_decided(row: dict) -> bool:
    """本人が確定した行: owner_reason があり、keep が keep か drop（aipm-guided の questions.decided と同じ決まり）。"""
    return _filled(row.get("owner_reason")) and row.get("keep") in ("keep", "drop")


def question_coverage(hyp_rows: list, q_rows: list, uncovered: Any) -> dict:
    """質問票と仮説の照合（aipm-guided の questions.coverage と同じ決まりを、
    このプログラムの中で別に持つ。食い違いは、両方のテストに置いた同じ見本と期待値で見つける）。
    外した質問（keep: drop）は聞く質問に数えない。判定が済んだ仮説（supported・not_supported）は質問が無くても挙げない。
    hypotheses_skipped だけ形が違う: あちらは番号の一覧、こちらは画面に理由を出すので {hypothesis_id, note} の一覧。"""
    rows = [r for r in q_rows if isinstance(r, dict) and isinstance(r.get("id"), str)]
    live = [r for r in rows if r.get("keep") != "drop"]
    ids = lambda r: [h for h in r["hypothesis_ids"] if isinstance(h, str)] if isinstance(r.get("hypothesis_ids"), list) else []
    asked: dict[str, list[str]] = {}
    for r in live:
        for h in ids(r):
            asked.setdefault(h, []).append(r["id"])
    skipped = [u for u in (uncovered if isinstance(uncovered, list) else []) if isinstance(u, dict) and isinstance(u.get("hypothesis_id"), str)]
    skipped_ids = [u["hypothesis_id"] for u in skipped]
    hyps = [h for h in hyp_rows if isinstance(h, dict) and isinstance(h.get("id"), str)]
    return {
        "unlinked_questions": [r["id"] for r in live if not ids(r)],
        "hypotheses_without_question": [h["id"] for h in hyps if h["id"] not in asked and h["id"] not in skipped_ids
                                        and h.get("status") not in ("supported", "not_supported")],
        "hypotheses_skipped": [{"hypothesis_id": u["hypothesis_id"], "note": u.get("note") if isinstance(u.get("note"), str) else None} for u in skipped],
        "conflicts": [{"hypothesis_id": h, "questions": asked[h]} for h in skipped_ids if h in asked],
        "undecided_questions": [r["id"] for r in rows if not question_decided(r)],
        "questions_by_hypothesis": {h["id"]: asked.get(h["id"], []) for h in hyps},
    }


def mvp_coverage(hyp_rows: list, m_rows: list, untested: Any, notes: Any, question: Optional[dict], question_state: str) -> dict:
    """試作・仮説・質問票の照合（aipm-guided の mvps.coverage と同じ決まりを、
    このプログラムの中で別に持つ。食い違いは、両方のテストに置いた同じ見本と期待値で見つける）。
    やめた試作（status: dropped）は試す試作に数えない。判定が済んだ仮説（supported・not_supported）は、試作が無くても挙げない
    （食い違いと仮説ごとの対応には入れる）。question: 質問票の照合（question_coverage の結果）。
    question_state: ok（読めた）・none（質問票が無い。質問は0件）・unreadable（あるのに読めない。質問も「質問を置かない」も0件）。
    あちらと形が違うのは untested（画面に理由を出すので {hypothesis_id, note} の一覧）と、画面用に添える notes。"""
    rows = [r for r in m_rows if isinstance(r, dict) and isinstance(r.get("id"), str)]
    live = [r for r in rows if r.get("status") != "dropped"]
    ids = lambda r: list(dict.fromkeys(h for h in r["hypothesis_ids"] if isinstance(h, str))) if isinstance(r.get("hypothesis_ids"), list) else []
    tested: dict[str, list[str]] = {}
    for r in live:
        for h in ids(r):
            tested.setdefault(h, []).append(r["id"])
    unt = [u for u in (untested if isinstance(untested, list) else []) if isinstance(u, dict) and isinstance(u.get("hypothesis_id"), str)]
    unt_ids = list(dict.fromkeys(u["hypothesis_id"] for u in unt))
    hyps = [h for h in hyp_rows if isinstance(h, dict) and isinstance(h.get("id"), str)]
    q = question if question_state == "ok" and isinstance(question, dict) else {}
    asked = q.get("questions_by_hypothesis") or {}
    not_asked = {u["hypothesis_id"] for u in q.get("hypotheses_skipped") or []}
    open_ = [h["id"] for h in hyps if h.get("status") not in ("supported", "not_supported")]
    bare = [h for h in open_ if h not in tested and not asked.get(h)]
    decided = [h for h in bare if h in unt_ids and (question_state == "none" or (question_state == "ok" and h in not_asked))]
    text = lambda v: v if isinstance(v, str) else None
    return {
        "unlinked_mvps": [r["id"] for r in live if not ids(r)],
        "hypotheses_without_mvp": [h for h in open_ if h not in tested and h not in unt_ids],
        "hypotheses_unchecked": [h for h in bare if h not in decided],
        "hypotheses_decided_unchecked": decided,
        "conflicts": [{"hypothesis_id": h, "mvps": tested[h]} for h in unt_ids if h in tested],
        "by_hypothesis": {h["id"]: {"mvps": tested.get(h["id"], []), "questions": asked.get(h["id"], []), "untested": h["id"] in unt_ids} for h in hyps},
        "hypotheses_per_mvp": {r["id"]: len(ids(r)) for r in live},
        "question_sheet": question_state,
        "untested": [{"hypothesis_id": u["hypothesis_id"], "note": text(u.get("note"))} for u in unt],
        "notes": {u["hypothesis_id"]: {k: text(u.get(k)) for k in ("shows", "not_shows", "note") if text(u.get(k))}
                  for u in (notes if isinstance(notes, list) else []) if isinstance(u, dict) and isinstance(u.get("hypothesis_id"), str)},
    }


class Source:
    """1つの置き場（箱と、あればその Layer。どちらでもないファイルは「一般の YAML」として1ファイルだけ）。"""

    def __init__(self, index: int, path: Path, repo_root: Path, origin: str):
        self.index = index
        self.origin = origin  # "path"（--path）/ "flow"
        self.plain: Optional[Path] = None
        self.opened: Optional[str] = None  # --path にファイルを渡したとき、そのファイル名（拡張子なし）
        if path.is_file():
            self.opened = path.stem
            parent = path.parent
            # 親が registers の置き場そのもの（5ファイルのどれかがある）か Layer の直下（intent.yaml がある）なら箱・Layer として扱い、
            # それ以外（Documents の中の YAML・設定ファイルなど）は一般の YAML
            # 「registers の5ファイルの1つで、隣に別の registers のファイルもある」か「intent/context/backlog の1つで、隣に intent.yaml がある」
            # ときだけ箱・Layer として開く。それ以外（variables.yaml・Sheets/meta.yaml・無関係な todo.yaml など）は一般の YAML
            others = [f for f in REGISTER_FILES if f != path.stem and (parent / f"{f}.yaml").is_file()]
            in_box_folder = parent.name in ("Sheets", "registers") and layer_dir_of(parent) is not None  # 1ファイルだけの箱
            as_register = path.stem in REGISTER_FILES and (bool(others) or in_box_folder)
            as_layer = path.stem in LAYER_FILES and (parent / "intent.yaml").is_file()
            if not as_register and not as_layer:
                self.plain = path
            path = parent
        self.registers = registers_dir_of(path)
        if self.registers is not None and not self.registers.resolve().is_relative_to(path.resolve()):
            self.registers = None  # 置き場の外を指すフォルダの symlink は箱なしと見る
        self.layer = layer_dir_of(path) if (path / "intent.yaml").is_file() or self.registers is None else layer_dir_of(self.registers)
        if self.layer is None and (path / "intent.yaml").is_file():
            self.layer = path
        self.repo_root = repo_root
        self._files: dict[str, YamlFile] = {}
        if self.plain is not None:
            self.registers = None; self.layer = None
            self._files["plain"] = YamlFile(self.plain, self.plain.parent)
        if self.registers is not None:
            for f in REGISTER_FILES:
                self._files[f] = YamlFile(self.registers / f"{f}.yaml", self.registers)
        if self.layer is not None:
            for f in LAYER_FILES:
                self._files[f] = YamlFile(self.layer / f"{f}.yaml", self.layer)

    def _question_for_mvps(self, q: Optional[dict], q_raw: Any, hyp_rows: list) -> tuple[str, Optional[dict]]:
        """試作の照合に使う、質問票の状態と照合（aipm-guided の mvps.question_sheet・box_question_sheet と同じ決まり）。
        ok: ファイルを読めて、最上位が mapping で questions が一覧（mapping でない行が混じっていても読めたと数える。質問票のタブの
        エラーの有無では決めない）。unreadable: あるのに読めない・形が違う・空、または、あるはずなのにファイルが無い
        （横に添えた記録 questions_sheet.yaml がある・箱の契約が v7 以降）。none: この箱に質問票が無い。
        限界: 契約の記録も横に添えた記録も読めない置き場では、消えた質問票を「無い」と数える。"""
        if q is not None and q["exists"]:
            if isinstance(q_raw, dict) and isinstance(q_raw.get("questions"), list):
                return "ok", question_coverage(hyp_rows, [r for r in q_raw["questions"] if isinstance(r, dict)], q_raw.get("uncovered_hypotheses"))
            return "unreadable", None
        if self._question_sheet_expected():
            return "unreadable", None
        return "none", None

    def _question_sheet_expected(self) -> bool:
        """質問票のファイルが無い箱で、本当は質問票を持つはずかどうか（分かる範囲で）。"""
        reg = self.registers
        if reg is None:
            return False
        try:
            if (reg / "questions_sheet.yaml").is_file():   # 横に添えたときの記録
                return True
            for fc in (reg / "format_contract.yaml", reg.parent / "format_contract.yaml"):   # sheets_v1 は Sheets/ の中、それより前の形は一覧のフォルダの親
                if fc.is_file() and fc.stat().st_size <= MAX_CONTRACT_BYTES:
                    d = yaml.safe_load(fc.read_text(encoding="utf-8"))
                    v = d.get("registers_contract_version") if isinstance(d, dict) else None
                    return type(v) is int and v >= 7   # 質問票は契約 v7 から
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            return False
        return False

    def _rel(self, p: Optional[Path]) -> Optional[str]:
        if p is None:
            return None
        try:
            return str(p.relative_to(self.repo_root))
        except ValueError:
            return str(p)

    def saved_ns(self) -> int:
        """この置き場のファイル（箱のシート・intent・context・backlog）のうち、最後に保存された時刻。無ければ 0。"""
        return max((_stat_ns(yf.path) or 0 for yf in self._files.values()), default=0)

    def head(self) -> dict:
        intent = self._files.get("intent")
        scope_id = display = goal = status = None
        if intent is not None:
            d = intent.read()["data"]
            if isinstance(d, dict):
                scope_id = d.get("scope_id")
                display = d.get("display_name") or d.get("scope_name")
                g = d.get("goal")
                g = g.get("description") if isinstance(g, dict) else g
                if isinstance(g, str) and g.strip():
                    goal = " ".join(g.split())
                    goal = goal if len(goal) <= GOAL_CHARS else goal[:GOAL_CHARS] + "…"
                status = d.get("status") if isinstance(d.get("status"), str) else None
        form = None
        if self.registers is not None:
            form = "sheets" if self.registers.name == "Sheets" else "registers"
        elif self.plain is not None:
            form = "plain"
        return {
            "index": self.index, "origin": self.origin,
            "scope_id": scope_id, "display_name": display, "goal": goal, "status": status,
            "saved_at": _iso(self.saved_ns() or None),
            "layer": self._rel(self.layer), "registers": self._rel(self.registers), "form": form,
            "plain": self._rel(self.plain), "opened": self.opened,
            "has_registers": self.registers is not None, "has_layer": self.layer is not None,
            "name": display or (self.layer.name if self.layer else (self.registers.parent.name if self.registers else (self.plain.name if self.plain else "?"))),
        }

    def state(self) -> dict:
        out = self.head()
        files: dict[str, dict] = {}
        q_raw: Any = None
        for name, yf in self._files.items():
            r = yf.read()
            entry = {"exists": r["exists"], "error": r["error"], "mtime": r["mtime"]}
            if name in REGISTER_FILES:
                entry["rows"], shape = _rows(r["data"], LIST_KEYS[name])
                if shape and not entry["error"]:
                    entry["error"] = shape
                if name == "issues" and isinstance(r["data"], dict):
                    entry["charter"] = r["data"].get("charter")
                if name == "questions":
                    q_raw = r["data"]   # 試作の照合が、質問票を aipm-guided と同じ決まりで読むために使う
                if name == "questions" and isinstance(r["data"], dict):
                    entry["uncovered"] = r["data"].get("uncovered_hypotheses")   # 本人が「質問を置かない」と決めた仮説（照合で使う）
                if name == "mvps" and isinstance(r["data"], dict):
                    entry["untested"] = r["data"].get("untested_hypotheses")   # 本人が「試作では試さない」と決めた仮説（照合で使う）
                    entry["hypothesis_notes"] = r["data"].get("hypothesis_notes")   # 仮説の側から見た、試作で分かること・分からないこと
            elif name == "plain":
                entry["data"] = r["data"]  # スカラーもそのまま
            else:
                entry["data"] = r["data"] if isinstance(r["data"], (dict, list)) else None
            files[name] = entry
        q = files.get("questions")
        if q is not None and q["exists"] and not q["error"]:   # 質問票のある箱だけ、照合の結果を添える（無い箱の返却は今までと同じ）。読めない・形の違う質問票では添えない（行が空に見えて、全部の仮説が「質問なし」と出るのを防ぐ）
            hyp = files.get("hypotheses") or {}
            q["coverage"] = question_coverage(hyp.get("rows") or [], q.get("rows") or [], q.get("uncovered"))
        m = files.get("mvps")
        if m is not None and m["exists"] and not m["error"]:   # 試作のシートのある箱だけ、照合の結果を添える（無い箱の返却は今までと同じ）。読めない・形の違うシートでは添えない
            hyp = files.get("hypotheses") or {}
            q_state, q_cov = self._question_for_mvps(q, q_raw, hyp.get("rows") or [])
            m["coverage"] = mvp_coverage(hyp.get("rows") or [], m.get("rows") or [], m.get("untested"), m.get("hypothesis_notes"), q_cov, q_state)
        out["files"] = files
        out["generated_at"] = _iso(time.time_ns())
        return out


class Catalog:
    """--path で渡された置き場と、Flow から見つけた Layer（箱のあるものも無いものも）の一覧。"""

    def __init__(self, paths: list[Path], flow_root: Optional[Path], repo_root: Path):
        self.repo_root = repo_root
        self.flow_root = flow_root
        self._lock = threading.Lock()
        self._fixed = [p.resolve() for p in paths]
        self._sources: dict[int, Source] = {}
        self._order: list[int] = []
        self._scanned = float("-inf")   # 最後に走査した時刻（間の走査を含む）
        self._full_at = float("-inf")   # 最後に Flow の全部の月を走査した時刻
        self._next = 0
        self._by_path: dict[str, int] = {}
        self._was: dict[str, int] = {}  # 一覧から外した Layer のパス → 前の番号（同じ場所に戻ったら同じ番号で載せ直す）
        self._refresh(force=True)

    def _add(self, path: Path, origin: str) -> None:
        key = str(path)
        if key in self._by_path:
            return
        idx = self._was.get(key, self._next)  # 保存の途中などで一時的に外れた Layer は、前と同じ番号に戻す
        src = Source(idx, path, self.repo_root, origin)
        if src.registers is None and src.layer is None and src.plain is None:
            return
        same = str(src.registers or src.layer or src.plain)  # Sheets を渡したときと Flow の走査で Layer を拾ったときを1つにする
        if same in self._by_path:
            self._by_path[key] = self._by_path[same]
            return
        self._was.pop(key, None)
        self._by_path[same] = idx
        self._by_path[key] = idx
        self._sources[idx] = src
        self._order.append(idx)
        if idx == self._next:
            self._next += 1

    def _upgrade(self, only: Optional[int] = None) -> None:
        """Layer だけで載せた置き場に後から箱ができていたら、箱つきで読み直す（番号は変えない）。lock の中で呼ぶ。"""
        for idx, src in list(self._sources.items()):
            if only is not None and idx != only:
                continue
            if src.plain is None and src.registers is None and src.layer is not None and registers_dir_of(src.layer) is not None:
                fresh = Source(idx, src.layer, self.repo_root, src.origin)
                if fresh.registers is not None:
                    fresh.opened = src.opened
                    self._sources[idx] = fresh
                    self._by_path[str(fresh.registers)] = idx

    def _scan(self, full: bool) -> None:
        """lock の中で呼ぶ。full なら Flow の全部の月、そうでなければ新しい日付フォルダと見つけ済みの sublayers/ だけ。"""
        now = time.monotonic()
        self._scanned = now
        for p in self._fixed:
            self._add(p, "path")
        if self.flow_root is not None:
            if full:
                self._full_at = now
                layers = scan_flow(self.flow_root)
            else:
                subs = [s.layer / "sublayers" for s in self._sources.values() if s.origin == "flow" and s.layer is not None]
                layers = scan_tops(recent_day_dirs(self.flow_root) + [d for d in subs if d.is_dir()])
            for layer in layers:
                self._add(layer, "flow")
            self._drop_gone()
        self._upgrade()

    def _drop_gone(self) -> None:
        """Flow から見つけた Layer のうち、動かした・消したもの（intent.yaml が無い）を一覧から外す。lock の中で呼ぶ。

        残すと、名前を替えた Layer が同じ scope_id の候補として出続ける。外した番号を別の Layer には使わない
        （外した番号を開くと「見つかりません」。同じ場所に戻った Layer だけ、前の番号で載せ直す）。
        """
        gone = [i for i, s in self._sources.items()
                if s.origin == "flow" and s.layer is not None and not (s.layer / "intent.yaml").is_file()]
        if not gone:
            return
        for i in gone:
            self._was[str(self._sources[i].layer)] = i
            del self._sources[i]
        self._order = [i for i in self._order if i not in gone]  # 置き換える（lock の外で読んでいる側の反復を壊さない）
        self._by_path = {k: v for k, v in self._by_path.items() if v not in gone}

    def _refresh(self, force: bool = False) -> None:
        with self._lock:
            now = time.monotonic()
            if force or now - self._full_at >= FULL_SCAN_TTL:
                self._scan(True)
            elif now - self._scanned >= SCAN_TTL:
                self._scan(False)

    def _matches(self, scope_id: str) -> list[int]:
        """scope_id が合う置き場の番号（--path で渡したものが先）。"""
        out = []
        for i in list(self._order):
            src = self._sources.get(i)  # lock の外で読むので、走査が外した直後の番号は飛ばす
            if src is None:
                continue
            sid = src.head()["scope_id"]
            if sid is not None and str(sid) == scope_id:
                out.append(i)
        return out

    def find(self, scope_id: str, at: Optional[str] = None) -> dict:
        """scope_id から置き場の番号を引く（/?layer=<scope_id>）。

        一覧に無ければ走査し直す（起動した後にできた Layer を、次の走査を待たずに拾う。全体の走査は RESCAN_ON_MISS より詰めない）。
        --path で渡した置き場が合えば、それを返す（渡した順が先）。Flow に同じ scope_id の Layer が複数あれば候補を返し、
        at（候補の at の値）が付いていればその1つに決める。at は見つけ済みの Layer のパスと照らすだけで、パスとしては開かない。
        """
        self._refresh()
        found = self._matches(scope_id)
        if not found and self.flow_root is not None:
            with self._lock:
                self._scan(time.monotonic() - self._full_at >= RESCAN_ON_MISS)
            found = self._matches(scope_id)
        if not found:
            where = "Flow の下に無い" if self.flow_root is not None else "--path で渡した置き場に無い"
            return {"ok": False, "error": f"Layer {scope_id} が見つかりません（{where}）"}
        heads = {i: s.head() for i in found if (s := self._sources.get(i)) is not None}
        found = [i for i in found if i in heads]
        if not found:
            return {"ok": False, "error": f"Layer {scope_id} が見つかりません（一覧から外れました）"}
        fixed = [i for i in found if heads[i]["origin"] == "path"]
        exact = [i for i in found if at is not None and heads[i]["layer"] == at]
        if exact:
            idx = exact[0]
        elif at is None and fixed:
            idx = fixed[0]
        elif at is None and len(found) == 1:
            idx = found[0]
        else:
            cands = [{"scope_id": scope_id, "index": i, "at": heads[i]["layer"], "name": heads[i]["name"],
                      "saved_at": heads[i]["saved_at"], "has_registers": heads[i]["has_registers"]} for i in found]
            why = f"Layer {scope_id} が {len(found)} 件あります。表示するものを選んでください" if at is None \
                else f"Layer {scope_id} の中に、指定の場所（at）のものがありません。表示するものを選んでください"
            return {"ok": False, "error": why, "candidates": cands}
        with self._lock:
            self._upgrade(idx)  # 開く Layer は、次の走査を待たずに箱の有無を見直す
        return {"ok": True, "index": idx, "scope_id": scope_id, "layer": heads[idx]["layer"]}

    def list(self, q: Optional[str] = None) -> dict:
        """置き場の一覧。--path は渡した順で先、Flow のものは保存の新しい順。q があれば scope_id・表示名・Goal・パスで絞る（空白区切りは全部を含むもの）。"""
        self._refresh()
        rows = []
        for i in list(self._order):
            src = self._sources.get(i)  # lock の外で読むので、走査が外した直後の番号は飛ばす
            if src is not None:
                h = src.head()
                rows.append((h["saved_at"] or "", h))  # 保存時刻（秒まで）の文字で並べる
        total = len(rows)
        words = (q or "").casefold().split()
        if words:
            def hit(h: dict) -> bool:
                hay = " ".join(str(h.get(k) or "") for k in ("scope_id", "display_name", "name", "goal", "layer", "plain")).casefold()
                return all(w in hay for w in words)
            rows = [r for r in rows if hit(r[1])]
        fixed = sorted((h for _, h in rows if h["origin"] == "path"), key=lambda h: h["index"])
        flow = [h for _, h in sorted((r for r in rows if r[1]["origin"] != "path"),
                                     key=lambda r: (r[0], str(r[1]["layer"] or "")), reverse=True)]
        return {"ok": True, "items": fixed + flow, "total": total, "matched": len(rows), "q": q or None,
                "flow_root": str(self.flow_root) if self.flow_root else None}

    def state(self, index: Optional[int]) -> dict:
        self._refresh()
        if index is None:
            order = self._order  # 一度だけ読む（走査が置き換える）
            index = order[0] if order else None
        src = self._sources.get(index) if index is not None else None
        if src is None:
            return {"ok": False, "error": "見つかりません。一覧から選んでください", "items": self.list()["items"]}
        out = src.state()
        out["ok"] = True
        return out


# --- HTTP ------------------------------------------------------------------

def make_handler(catalog: Catalog):
    class Handler(BaseHTTPRequestHandler):
        server_version = "YamlViewer/0.1"

        def log_message(self, *_args):
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; connect-src 'self'; img-src 'self' data:; "
                             "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False, allow_nan=False, default=str).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ALLOWED_HOSTS

        def do_GET(self):
            try:
                self._get()
            except Exception as exc:  # 想定外でも接続を切らない
                try:
                    self._json(500, {"ok": False, "error": f"サーバの中で失敗しました（{type(exc).__name__}）"})
                except Exception:
                    pass

        def _get(self):
            if not self._host_ok():
                return self._json(403, {"ok": False, "error": "Host が許可されていません"})
            parts = urlsplit(self.path)
            path = parts.path
            if path == "/api/list":
                try:
                    qs = parse_qs(parts.query, keep_blank_values=False, max_num_fields=4)
                except ValueError:
                    return self._json(400, {"ok": False, "error": "クエリが多すぎます"})
                q = (qs.get("q") or [None])[0]
                if q is not None and len(q) > MAX_Q:
                    return self._json(400, {"ok": False, "error": "検索の言葉が長すぎます"})
                return self._json(200, catalog.list(q))
            if path == "/api/find":
                try:
                    qs = parse_qs(parts.query, keep_blank_values=False, max_num_fields=4)
                except ValueError:
                    return self._json(400, {"ok": False, "error": "クエリが多すぎます"})
                layer = (qs.get("layer") or [""])[0]
                if not SCOPE_ID.match(layer):
                    return self._json(400, {"ok": False, "error": "Layer の ID が読めません"})
                at = (qs.get("at") or [None])[0]
                if at is not None and len(at) > MAX_AT:
                    return self._json(400, {"ok": False, "error": "at が長すぎます"})
                return self._json(200, {**catalog.find(layer, at), "root": str(catalog.repo_root.resolve())})
            if path == "/api/state":
                try:
                    qs = parse_qs(parts.query, keep_blank_values=False, max_num_fields=4)
                except ValueError:
                    return self._json(400, {"ok": False, "error": "クエリが多すぎます"})
                raw = (qs.get("i") or [None])[0]
                index: Optional[int] = None
                if raw is not None:
                    if not (raw.isascii() and raw.isdigit()) or len(raw) > 6:
                        return self._json(400, {"ok": False, "error": "番号が読めません"})
                    index = int(raw)
                return self._json(200, catalog.state(index))
            if path in STATIC_FILES:
                name, ctype = STATIC_FILES[path]
                return self._send(200, (STATIC / name).read_bytes(), ctype)
            return self._json(404, {"ok": False, "error": "not found"})

        do_HEAD = do_GET

        def _reject(self):
            self._json(405, {"ok": False, "error": "閲覧専用です"})

        do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _reject

    return Handler


def build_server(paths: list[Path], port: int, root: Path = REPO_ROOT, flow: bool = True) -> ThreadingHTTPServer:
    catalog = Catalog(paths, (root / "Flow") if flow else None, root)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(catalog))
    server.daemon_threads = True
    return server


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="AI-PLC の YAML を読みやすく見る（閲覧専用・127.0.0.1）")
    ap.add_argument("--path", action="append", default=[], help="箱・Layer・registers フォルダ、または YAML ファイル（複数可。箱・Layer でないファイルは一般の YAML として表示）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"既定 {DEFAULT_PORT}。0 で空いている番号")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--no-flow", action="store_true", help="プロジェクトの Flow を走査しない（--path だけ）")
    ap.add_argument("--root", default=str(REPO_ROOT), help="リポジトリの場所（Flow の親）")
    a = ap.parse_args(argv)
    paths = [Path(p).expanduser() for p in a.path]
    for p in paths:
        if not p.is_dir() and not p.is_file():
            print(f"フォルダもファイルもありません: {p}", file=sys.stderr)
            return 2
    try:
        server = build_server(paths, a.port, Path(a.root).resolve(), flow=not a.no_flow)
    except OSError as exc:
        print(f"起動できません（port {a.port}）: {exc}", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"YamlViewer: {url}  （閲覧専用。止めるときは Ctrl-C）", flush=True)  # パイプ越しでもすぐ届くように
    if not a.no_browser:
        threading.Timer(0.3, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
