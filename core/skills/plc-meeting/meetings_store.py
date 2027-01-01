"""meetings_store — Layer の Documents/meetings に会議の記録を置く部品（plc_meeting.py と、ppm-capture の intake.py・drive_inbox.py が使う）。

- 1会議＝1ファイル。先頭の見出し（frontmatter）に情報源 id・item_id・hash など。元 URL・絶対パス・アカウントは書かない
- 「もう書いたか」は書き先の Layer にあるファイルの見出しで決める。台帳 .ai-plc/inbound_ledger.jsonl は記録で、消しても判定は変わらない
- 重複の判定は (情報源 id, account_binding, item_id, body) の組と content_sha256
- 公開範囲の守り: private の情報源は read_domain が private の Layer だけ。公開範囲を決められない Layer は見出しだけ。親の案件と公開範囲が食い違う Layer には書かない
- Registry は読むだけ
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

try:
    import fcntl
except ImportError:  # Windows には無い。lock なしで動く
    fcntl = None

HERE = Path(__file__).resolve().parent
CONFIG_REL = Path(".ai-plc/inbound_sources.yaml")
LEDGER_REL = Path(".ai-plc/inbound_ledger.jsonl")
LOCK_REL = Path(".ai-plc/inbound.lock")


class Locked(Exception):
    """ほかの実行が書いている。"""


@contextlib.contextmanager
def workspace_lock(root: Path, wait: bool = False):
    """ワークスペース共通の lock。取れなければ Locked（wait=True なら空くまで待つ）。"""
    if fcntl is None:
        yield
        return
    path = root / LOCK_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError as e:
            raise Locked(str(path)) from e
        os.write(fd, f"{os.getpid()} {now_iso()}\n".encode()) if os.lseek(fd, 0, os.SEEK_END) == 0 else None
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


DEFAULTS = {
    "target_subdir": "Documents/meetings",
    "max_items_per_run": 10,
    "lookback_days": 14,
    "visibility": "company",
    "private_body_allowed": False,
}
FORBIDDEN_IN_HEADER = re.compile(r"(https?://|^/|(?:^|[\s(])/(?:Users|home)/|[A-Za-z]:\\|GoogleDrive-|OneDrive-|@[\w.-]+\.[a-z]{2,})")


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean_title(t: str, limit: int = 60) -> str:
    t = re.sub(r"https?://\S+", "", t or "")
    t = re.sub(r"\s+", " ", t).strip(" #-*[]()") or "untitled"
    # 見出しに書けないものがあれば切らない（途中で切れると check_header_safe が見つけられず、一部が残る）
    return t if FORBIDDEN_IN_HEADER.search(t) else t[:limit]


def slugify(title: str, limit: int = 40) -> str:
    s = re.sub(r"[\s　/\\:;,.|'\"()\[\]{}<>?!*#%&=+~`^$]+", "-", title.strip())
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return (s[:limit] or "untitled").lower()


def id8(item_id: str, is_path: bool) -> str:
    if is_path:
        return hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:8]
    return re.sub(r"[^A-Za-z0-9_-]", "", item_id)[:8] or hashlib.sha256(item_id.encode()).hexdigest()[:8]


# --- 設定 ---------------------------------------------------------------

def as_dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def as_list(v) -> list:
    """YAML で1つだけ書かれた値（keywords: 案内 など）も一覧として扱う。"""
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def load_config(root: Path) -> dict:
    """設定が無い・読めない・版が違うときは {} を返し、notes に理由を1行入れる（止めない）。"""
    path = root / CONFIG_REL
    out = {"defaults": dict(DEFAULTS), "sources": {}, "notes": [], "unreadable": True}   # 最後まで読めたときだけ False
    if not path.exists():
        out["unreadable"] = False
        out["notes"].append("取り込み元の設定なし（.ai-plc/inbound_sources.yaml が無い）")
        return out
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        out["notes"].append(f"設定を読めない（{type(e).__name__}）。読まずに続ける")
        return out
    if not isinstance(data, dict):
        out["notes"].append("設定の形が違う（mapping ではない）。読まずに続ける")
        return out
    if data.get("version") != 1:
        out["notes"].append(f"設定の version が 1 ではない（{data.get('version')!r}）。読まずに続ける")
        return out
    d = dict(DEFAULTS)
    d.update({k: v for k, v in as_dict(data.get("defaults")).items() if k in DEFAULTS and v is not None})
    out["defaults"] = d
    out["unreadable"] = False
    twice = set()
    for s in as_list(data.get("sources")):
        if not isinstance(s, dict) or not s.get("id"):
            continue
        if not isinstance(s["id"], (str, int)):
            out["notes"].append("設定の sources に、id の形が違うものがある（文字で書く）。読まずに続ける")
            continue
        sid = str(s["id"])   # 数字の id も文字にそろえる（コマンドの引数・intent の sources と同じ形で引けるように）
        if sid in out["sources"]:
            twice.add(sid)
        out["sources"][sid] = {**s, "id": sid}
    for sid in sorted(twice):   # どちらの visibility が正しいか決められないので、どちらも使わない
        del out["sources"][sid]
        out["notes"].append(f"設定の sources に同じ id が2つある（{sid}）。どちらも使わない")
    return out


# --- Layer と Registry ---------------------------------------------------

def _paths_module(root: Path):
    """aiplc_paths.py（DB の場所を決める共通の関数）を読み込む。無ければ None。"""
    for d in (HERE.parents[1] / "db", root / ".claude" / "db", root / ".cursor" / "db"):
        f = d / "aiplc_paths.py"
        if f.is_file():
            spec = importlib.util.spec_from_file_location("aiplc_paths", f)
            mod = importlib.util.module_from_spec(spec)
            try:
                spec.loader.exec_module(mod)
            except Exception:  # noqa: BLE001
                continue
            return mod
    return None


def default_db(root: Path) -> Path | None:
    mod = _paths_module(root)
    if mod is not None:
        try:
            return Path(mod.resolve_db(root).path)
        except Exception:  # noqa: BLE001
            pass
    for d in (".claude", ".cursor"):
        p = root / d / "db" / "ai_plc.db"
        if p.is_file():
            return p
    return None


def _open_ro(db_path: Path, root: Path):
    mod = _paths_module(root)
    if mod is not None and hasattr(mod, "open_ro"):
        con = mod.open_ro(str(db_path))
    else:
        con = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
        con.execute("PRAGMA query_only=1")
    con.row_factory = sqlite3.Row
    return con


def repo_rel(root: Path, path: Path) -> str | None:
    """リポジトリからの相対パス。Flow がリンクの環境でも Flow/... で返す。外なら None。"""
    path = path.resolve()
    flow = (root / "Flow").resolve()
    if path.is_relative_to(flow):
        return (Path("Flow") / path.relative_to(flow)).as_posix()
    base = root.resolve()
    return path.relative_to(base).as_posix() if path.is_relative_to(base) else None


# --- LocalLLM 限定の印 -----------------------------------------------------

def _has_mark(v, seen=()) -> bool:
    if isinstance(v, str):
        return v.strip().lower().replace("_", "-") == "local-only"
    if not isinstance(v, (dict, list)) or id(v) in seen:
        return False
    return any(_has_mark(x, (*seen, id(v))) for x in (v.values() if isinstance(v, dict) else v))


def _marked(layer_dir: Path) -> bool:
    """YAML として読んだ値で見て、文字の形でも念のため見る（同じ項目が2回書かれているときなど）。"""
    text = (layer_dir / "intent.yaml").read_text(encoding="utf-8")
    return _has_mark(yaml.safe_load(text)) or bool(re.search(r"""^[^#\n]*:[ \t]*["']?local-only\b""", text, re.M))


def _scope_id(layer_dir: Path) -> str:
    return str(as_dict(yaml.safe_load((layer_dir / "intent.yaml").read_text(encoding="utf-8"))).get("scope_id") or "")


def _registry_parent(root: Path, db_path: Path | None, scope: str) -> tuple[bool, bool, str | None]:
    """台帳にある親の案件の (有無, LocalLLM 限定の印, Layer のパス)。列や表の無い台帳では、その分を空にする。"""
    if not db_path or not Path(db_path).is_file():
        return False, False, None
    con = _open_ro(Path(db_path), root)
    try:
        def cols(t):
            return {r[1] for r in con.execute(f"PRAGMA table_info({t})")}
        have = cols("projects")
        if "scope_id" not in have:
            return False, False, None
        row = con.execute(f"SELECT {'top_page_url' if 'top_page_url' in have else 'NULL'} FROM projects WHERE scope_id=?", (scope,)).fetchone()
        mark = {"scope_id", "content_handling"} <= cols("project_classification") and con.execute(
            "SELECT 1 FROM project_classification WHERE scope_id=? AND content_handling='local-only'", (scope,)).fetchone()
        return bool(row), bool(mark), row[0] if row else None
    finally:
        con.close()


def _places(path: Path) -> list[Path]:
    """リンクを解く前と解いた後の場所。リンクが無ければ1つ。`..` のせいで解く前の場所が別の所になるときは、解いた後だけ。"""
    real, seen = path.resolve(), Path(os.path.abspath(path))
    return list(dict.fromkeys([seen, real] if seen.resolve() == real else [real]))


class ParentUnknown(Exception):
    """親の案件を確かめられない。理由を文で持つ。"""


class ParentLocalOnly(Exception):
    """親の案件に、台帳で LocalLLM 限定の印がある（Layer は開けない）。"""


def _written_parent(value) -> str:
    """parent_scope の値。文字で書いた none・null も「親なし」（空の文字を返す）。"""
    parent = str(value or "").strip()
    return "" if parent in ("null", "None", "none") else parent


def _parent_in_registry(root: Path, db_path: Path | None, scope: str) -> str:
    """台帳だけに書かれた親の ID。台帳を読めない・列が無いときは空。"""
    if not scope or not db_path or not Path(db_path).is_file():
        return ""
    try:
        with contextlib.closing(_open_ro(Path(db_path), root)) as con:
            if "parent_scope" not in {r[1] for r in con.execute("PRAGMA table_info(projects)")}:
                return ""
            row = con.execute("SELECT parent_scope FROM projects WHERE scope_id=?", (scope,)).fetchone()
            return _written_parent(row[0]) if row else ""
    except sqlite3.Error:
        return ""


def _direct_parents(root: Path, layer_dir: Path, db_path: Path | None) -> list[Path]:
    """この Layer の上のフォルダにある案件と、parent_scope（intent。無ければ台帳）の案件。"""
    # Flow がリポジトリの外へのリンクなら、リポジトリから見た場所と、解いた後の場所の両方の上のフォルダを見る
    rel = repo_rel(root, layer_dir)
    here = list(dict.fromkeys(p for d in ([root / rel] if rel else []) + [layer_dir] for p in _places(d)))
    above = list(dict.fromkeys(p for d in here for p in d.parents))
    ups = [d for d in above if (d / "intent.yaml").is_file()]
    intent = as_dict(yaml.safe_load((layer_dir / "intent.yaml").read_text(encoding="utf-8")))
    parent = _written_parent(intent.get("parent_scope")) or _parent_in_registry(root, db_path, str(intent.get("scope_id") or ""))
    if parent:
        starts = [d for b in (*here, *above, root) for d in _places(b / parent) if (d / "intent.yaml").is_file()]
        starts += [d for d in ups if _scope_id(d) == parent]
        if not starts:
            found, mark, top = _registry_parent(root, db_path, parent)
            if mark:
                raise ParentLocalOnly
            if not found:
                raise ParentUnknown("親の案件（parent_scope）が見つからず、LocalLLM 限定の印があるか確かめられない")
            up = (root / str(top)).resolve() if top and "://" not in str(top) else None
            if up is None or not (up / "intent.yaml").is_file() or _scope_id(up) != parent:   # 場所が空・移動済み・別の案件
                raise ParentUnknown("親の案件（parent_scope）の intent.yaml を開けず、LocalLLM 限定の印があるか確かめられない"
                                    "（parent_scope に親の Layer のパスを書くと確かめられる）")
            starts = _places(root / str(top))
        ups += [d for s in starts for d in (s, *s.parents) if (d / "intent.yaml").is_file()]   # リンクで書かれた親は、リンクのある場所の上も見る
    return ups


def parent_layers(root: Path, layer_dir: Path, db_path: Path | None) -> list[Path]:
    """この Layer の親の案件を、親の親までたどった一覧（近い順。この Layer は含まない）。"""
    seen, out, todo = {layer_dir.resolve()}, [], [layer_dir]
    while todo:
        for d in _direct_parents(root, todo.pop(0), db_path):
            if d.resolve() not in seen:
                seen.add(d.resolve())
                out.append(d)
                todo.append(d)
    return out


def local_only_reason(root: Path, layer_dir: Path, db_path: Path | None) -> str | None:
    """この Layer か親が、中身を LocalLLM 限定にした案件なら、その理由。違えば None。親を確かめられないときも理由を返す（取り込まない側）。"""
    try:
        if _marked(layer_dir):
            return "この案件は中身が LocalLLM 限定"
        if any(_marked(d) for d in parent_layers(root, layer_dir, db_path)):
            return "親の案件の中身が LocalLLM 限定"
    except ParentLocalOnly:
        return "親の案件の中身が LocalLLM 限定"
    except ParentUnknown as e:
        return str(e)
    except (OSError, ValueError, TypeError, RuntimeError, yaml.YAMLError, sqlite3.Error) as e:
        return f"親の案件に LocalLLM 限定の印があるか確かめられない（{type(e).__name__}）"
    return None


UNDIVIDED = "undivided"  # Program で公開範囲を分けていない導入先（業務Project の表が無い）


def _registry_domains(con, scope_id, program_uid) -> set[str]:
    """Registry でこの案件が属する Program の read_domain の集まり（直接の所属 → 業務Project 経由 → intent の program_uid の順）。"""
    queries = (
        ("SELECT p.read_domain FROM projects j JOIN program_memberships m ON m.project_id=j.id AND m.target_kind='aiplc_project' AND m.state='confirmed' "
         "JOIN programs p ON p.program_uid=m.program_uid WHERE j.scope_id=?", scope_id),
        ("SELECT p.read_domain FROM projects j JOIN business_project_links l ON l.project_id=j.id AND l.state='confirmed' "
         "JOIN program_memberships m ON m.business_uid=l.business_uid AND m.target_kind='business_project' AND m.state='confirmed' "
         "JOIN programs p ON p.program_uid=m.program_uid WHERE j.scope_id=?", scope_id),
        ("SELECT read_domain FROM programs WHERE program_uid=?", program_uid),
    )
    for sql, key in queries:
        if key:
            found = {r[0] for r in con.execute(sql, (str(key),)).fetchall()}
            if found:
                return found
    return set()


BOTH = "Registry の所属が work と private の両方にある"


def _one_layer_domain(layer_dir: Path, con) -> tuple[str | None, str]:
    """1つの Layer だけを見る。con は業務Project の表のある Registry（無ければ None）。"""
    try:
        data = as_dict(yaml.safe_load((layer_dir / "intent.yaml").read_text(encoding="utf-8")))
    except Exception as e:  # noqa: BLE001
        return None, f"intent を読めない（{type(e).__name__}）"
    m = as_dict(data.get("membership"))
    intent_dom = m.get("read_domain") or None
    if intent_dom not in (None, "work", "private"):   # 書き間違いを「書いていない」とみなすと、私的な Layer に本文が入りうる
        return None, "MISMATCH: intent の membership.read_domain は work か private で書く"
    reg = _registry_domains(con, data.get("scope_id"), m.get("program_uid")) if con is not None else set()
    if len(reg) > 1:
        return None, BOTH
    if reg:
        reg_dom = reg.pop()
        if intent_dom and intent_dom != reg_dom:
            return reg_dom, f"MISMATCH: intent の read_domain={intent_dom} と Registry={reg_dom} が違う"
        return reg_dom, "Registry の Program"
    if intent_dom:
        return intent_dom, "intent の membership.read_domain"
    return None, "公開範囲が Registry にも intent にも無い"


def layer_read_domain(root: Path, layer_dir: Path, db_path: Path | None) -> tuple[str | None, str]:
    """(work | private | UNDIVIDED | None, 理由)。Registry の Program を正にし、無ければ intent の membership.read_domain を使う。
    親の案件も parent_layers でたどり、この Layer に無ければ親の値を使う。推測はしない。
    Registry と intent・親と子の食い違いは、理由を 'MISMATCH' で始めて返す（呼ぶ側が止める）。
    業務Project の表が無い（DB が無い場合を含む）導入先では UNDIVIDED、表があるのに決められなければ None。"""
    con, unreadable = None, False
    try:
        if db_path and Path(db_path).is_file():
            try:
                con = _open_ro(Path(db_path), root)
                if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='programs'").fetchone():
                    con.close()
                    con = None
            except sqlite3.Error:
                unreadable = True
                if con is not None:
                    con.close()
                con = None
        divided = con is not None
        try:
            parents = parent_layers(root, layer_dir, db_path)
        except (ParentLocalOnly, ParentUnknown, OSError, ValueError, TypeError, RuntimeError, yaml.YAMLError, sqlite3.Error) as e:
            return None, f"MISMATCH: 親の案件を確かめられず、公開範囲を比べられない（{type(e).__name__}）"
        found, both, why, broken = [], False, "", ""   # found: (公開範囲, 理由)。この Layer、近い親の順
        for d in (layer_dir, *parents):
            try:
                dom, w = _one_layer_domain(d, con)
            except sqlite3.Error as e:   # intent どうしの食い違いだけは確かめる
                broken = f"Registry の所属を読めない（{type(e).__name__}）"
                dom, w = _one_layer_domain(d, None)
            if w.startswith("MISMATCH"):
                return dom, w if d == layer_dir else f"{w}（親の案件）"
            if dom:
                found.append((dom, w))
            both = both or w == BOTH
            why = why or w
        if len({dom for dom, _ in found}) > 1 or (found and both):
            return None, "MISMATCH: この案件と親の案件で公開範囲（read_domain）が食い違う"
        if broken:
            return None, broken
        if found:
            return found[0]
    finally:
        if con is not None:
            con.close()
    if unreadable:
        return None, "Registry を開けない"
    return (None, why) if divided else (UNDIVIDED, "Program で公開範囲を分けていない")


def decide_body(source_vis: str, layer_domain: str | None, private_body_allowed: bool) -> tuple[str | None, str]:
    """(body: full|header_only|None=書かない, 理由)。"""
    if source_vis == "private":
        if layer_domain != "private":
            return None, "private の情報源は read_domain が private の Layer にだけ当てる"
        return ("full" if private_body_allowed else "header_only"), ("private_body_allowed" if private_body_allowed else "private_body_allowed が false")
    if source_vis != "company":
        return None, "visibility は company か private で書く"
    if layer_domain == "private":
        return None, "company の情報源は read_domain が private の Layer に当てない"
    if layer_domain is None:
        return "header_only", "公開範囲を決められない Layer は見出しだけ"
    return "full", "company → 仕事の Layer"


# --- 見出しと本文 --------------------------------------------------------

@dataclass
class MeetingRecord:
    source: str
    item_id: str
    account_binding: str
    meeting_date: str            # YYYY-MM-DD か ""（不明）
    title: str
    visibility: str
    content_sha256: str
    imported_by: str
    item_id_is_path: bool = False
    version: int = 1
    body: str = "full"
    imported_at: str = field(default_factory=now_iso)

    def header(self) -> dict:
        d = {
            "source": self.source, "item_id": self.item_id, "account_binding": self.account_binding,
            "meeting_date": self.meeting_date or None, "title": self.title, "visibility": self.visibility,
            "imported_at": self.imported_at, "imported_by": self.imported_by,
            "content_sha256": self.content_sha256, "version": self.version, "body": self.body,
        }
        return d

    def filename(self) -> str:
        date = self.meeting_date or "undated"
        name = f"{date}_{slugify(self.title)}_{id8(self.item_id, self.item_id_is_path)}"
        if self.version > 1:
            name += f"_v{self.version}"
        return name + ".md"


def check_header_safe(header: dict) -> list[str]:
    bad = []
    for k, v in header.items():
        if isinstance(v, str) and FORBIDDEN_IN_HEADER.search(v):
            bad.append(k)
    return bad


def render(record: MeetingRecord, body_text: str) -> str:
    header = record.header()
    bad = check_header_safe(header)
    if bad:
        raise ValueError(f"見出しに書けない値（URL・絶対パス・アカウント）: {bad}")
    fm = yaml.safe_dump(header, allow_unicode=True, sort_keys=False).strip()
    if record.body == "header_only":
        body = "本文は元の情報源にあります（この Layer には見出しだけを置いています）。\n"
    else:
        body = body_text.rstrip() + "\n"
    return f"---\n{fm}\n---\n\n# {record.title}\n\n{body}"


def read_headers(dir_: Path) -> list[dict]:
    out = []
    if not dir_.exists():
        return out
    for p in sorted(dir_.glob("*.md")):
        if p.name == "index.md":
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        if not text.startswith("---\n"):
            continue
        end = text.find("\n---\n", 4)
        if end < 0:
            continue
        try:
            h = yaml.safe_load(text[4:end]) or {}
        except Exception:  # noqa: BLE001
            continue
        if isinstance(h, dict) and h.get("item_id"):
            h["_path"] = p.name
            out.append(h)
    return out


# --- 重複の判定 -------------------------------------------------

def plan_write(existing: list[dict], rec: MeetingRecord) -> tuple[str, str, dict | None]:
    """returns (action, reason, existing_row). action: write | replace_body | skip."""
    same_key = [h for h in existing if h.get("source") == rec.source and h.get("account_binding") == rec.account_binding and str(h.get("item_id")) == rec.item_id]
    for h in same_key:
        if h.get("content_sha256") == rec.content_sha256:
            if h.get("body") == "header_only" and rec.body == "full":
                return "replace_body", "見出しだけで置いた会議に本文を足す", h
            return "skip", "同じキー・同じ hash がこの Layer にある", h
    same_hash_other = [h for h in existing if h.get("content_sha256") == rec.content_sha256]
    if same_hash_other:
        return "skip", f"違うキー・同じ hash がこの Layer にある（{same_hash_other[0].get('source')}）", same_hash_other[0]
    if same_key:
        rec.version = max(int(h.get("version") or 1) for h in same_key) + 1
        return "write", f"同じキー・違う hash → v{rec.version} を足す", None
    return "write", "新しい会議", None


# --- index と台帳 --------------------------------------------------------

def safe_subdir(layer_dir: Path, value, default) -> tuple[str, str | None, bool]:
    """会議の置き場（Layer の中の相対パス）を決める。(使う相対パス, 既定に代えたときの案内, Layer の外を指すか)。
    plc-meeting と ppm-capture が同じ場所に書くよう、両方ともこれを使う。"""
    note = None
    sub = str(value or default or "").strip().rstrip("/")
    if sub in ("", ".") or sub.startswith("/") or ".." in Path(sub).parts or (layer_dir / sub).resolve() == layer_dir.resolve():
        note = "target_subdir は Layer の中の相対パスだけ。既定を使う"
        sub = DEFAULTS["target_subdir"]
    return sub, note, not (layer_dir / sub).resolve().is_relative_to(layer_dir.resolve())


def is_our_copy(text: str) -> bool:
    """取り込みで書いたファイル（plc-meeting・ppm-capture の会議と、その一覧の index.md）か。情報源としては読まない。"""
    if text.startswith(INDEX_HEAD.split("\n", 1)[0]):
        return True
    if not text.startswith("---\n"):
        return False
    end = text.find("\n---\n", 4)
    return end > 0 and re.search(r"^imported_by: (?:plc-meeting|ppm-capture)\s*$", text[:end], re.M) is not None


INDEX_HEAD = "# 会議の一覧（Documents/meetings）\n\n| 日付 | 題名 | 情報源 | 版 | 本文 | ファイル |\n| --- | --- | --- | --- | --- | --- |\n"


def rebuild_index(dir_: Path) -> None:
    headers = read_headers(dir_)
    latest: dict[tuple, dict] = {}
    for h in headers:
        k = (h.get("source"), h.get("account_binding"), str(h.get("item_id")))
        if k not in latest or int(h.get("version") or 1) > int(latest[k].get("version") or 1):
            latest[k] = h
    rows = sorted(latest.values(), key=lambda h: (str(h.get("meeting_date") or ""), h.get("title") or ""), reverse=True)
    lines = [INDEX_HEAD]
    for h in rows:
        lines.append(f"| {h.get('meeting_date') or '不明'} | {_cell(h.get('title'))} | {_cell(h.get('source'))} | v{h.get('version') or 1} | {h.get('body')} | [{h['_path']}]({h['_path']}) |\n")
    hist = [h for h in headers if h not in rows]
    if hist:
        lines.append("\n## 履歴（古い版）\n\n")
        for h in sorted(hist, key=lambda h: h["_path"]):
            lines.append(f"- {h.get('meeting_date') or '不明'} {h.get('title')} v{h.get('version') or 1} — [{h['_path']}]({h['_path']})\n")
    _atomic_write(dir_ / "index.md", "".join(lines))


def _cell(v) -> str:
    return str(v or "").replace("|", "\\|").replace("\n", " ")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = stat.S_IMODE(path.stat().st_mode)   # 前のファイルの権限を引き継ぐ
    except OSError:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask                      # 新しいファイルは、ふつうに作ったときと同じ権限
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".md")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        os.chmod(tmp, mode)
        f.write(text)
    os.replace(tmp, path)


def ledger_append(root: Path, row: dict) -> None:
    path = root / LEDGER_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def ledger_rows(root: Path) -> tuple[list[dict], int]:
    path = root / LEDGER_REL
    rows, bad = [], 0
    if not path.exists():
        return rows, bad
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            bad += 1
    return rows, bad


# --- 書く（本体） ----------------------------------------------------------

def write_meeting(root: Path, target_dir: Path, layer_scope: str | None, rec: MeetingRecord, body_text: str, run_id: str) -> dict:
    """target_dir（Layer の <target_subdir>）へ書く。戻り値は結果の表。"""
    existing = read_headers(target_dir)
    action, reason, old = plan_write(existing, rec)
    result = {"action": action, "reason": reason, "path": None}
    if action == "skip":
        ledger_append(root, {"provider": rec.source, "account_binding": rec.account_binding, "item_id": rec.item_id,
                             "content_sha256": rec.content_sha256, "state": "skipped_duplicate", "reason": reason,
                             "targets": [{"layer": layer_scope, "path": None}], "last_checked_at": now_iso(), "run_id": run_id})
        return result
    if action == "replace_body":
        rec.version = int(old.get("version") or 1)
        path = target_dir / old["_path"]
    else:
        path = target_dir / rec.filename()
        n = 1
        while path.exists():
            # 同じ名前だが別の会議（違う情報源・違う item_id）→ 後ろに番号を付けて区別し、台帳に残す
            n += 1
            path = target_dir / (rec.filename()[:-3] + f"-{n}.md")
        if n > 1:
            result["name_collision"] = n
    rel = repo_rel(root, path)
    if rel is None:
        result.update(action="skip", reason="書き先がリポジトリの外。書かない")
        return result
    _atomic_write(path, render(rec, body_text))
    rebuild_index(target_dir)
    ledger_append(root, {"provider": rec.source, "account_binding": rec.account_binding, "item_id": rec.item_id,
                         "content_sha256": rec.content_sha256, "meeting_date": rec.meeting_date, "title": rec.title,
                         "targets": [{"layer": layer_scope, "path": rel, "version": rec.version}],
                         "visibility": rec.visibility, "body": rec.body,
                         "state": "imported" if rec.body == "full" else "header_only",
                         "first_seen_at": rec.imported_at, "last_checked_at": rec.imported_at, "last_imported_at": rec.imported_at,
                         "run_id": run_id, **({"error_code": "name_collision", "note": f"同じ名前の別の会議があり -{result['name_collision']} を付けた"} if result.get("name_collision") else {})})
    result["path"] = rel
    return result


# --- Tactiq の形 ------------------------------------------------

TACTIQ_URL = re.compile(r"https?://app\.tactiq\.io/\S*?/r/([A-Za-z0-9_-]+)")
TACTIQ_DATE = re.compile(r"^[*_ \t]*Date[*_]*[ \t]*:[*_ \t]*(.+?)[*_ \t]*$", re.M)   # 「**Date:** …」の形も読む


def parse_tactiq(text: str) -> tuple[str | None, str | None, str]:
    """(item_id, meeting_date, 案内行と URL を外した本文)。"""
    m = TACTIQ_URL.search(text)
    item_id = m.group(1) if m else None
    d = TACTIQ_DATE.search(text)
    date = None
    if d:
        for fmt in ("%A, %b %d, %y", "%A, %B %d, %Y", "%Y-%m-%d", "%b %d, %Y"):
            try:
                date = datetime.strptime(d.group(1).strip(), fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue
    lines = [ln for ln in text.splitlines() if "tactiq.io" not in ln.lower()]
    return item_id, date, "\n".join(lines).strip() + "\n"
