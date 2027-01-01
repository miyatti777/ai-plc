#!/usr/bin/env python3
"""業務Project の表（Program・業務Project・所属・AI-PLC 案件とのつながり）を作り、行を足し・直す道具。

AIPM の箱（aipm-guided）の archive は、保存先が Stock のとき（`.ai-plc/config.yaml` の `aipm_archive.where` が
stock、または既定の auto でリポジトリに `Stock/programs/` があるとき）で、`business` が registry（既定）なら、
Layer の主な（primary）業務Project を Registry から読んで、写しの行き先
`Stock/programs/<Program>/projects/<業務Project>/<project>/` を決める。この道具はその表を作る。
`Stock/programs/` が無いリポジトリでは箱は Layer の中に保存され、この表は読まれない。Stock があっても
読ませないときは `aipm_archive: {business: none}` を書く。

業務Project の visibility には、その Program の read_domain（work／private）と同じ値を書く。共有 Stock
（shared_stock.py）はこの一致を求める。
前提: Registry が Identity v2.0 であること（`sync.py adopt-existing` の後。projects に workspace_id・sync_uid がある）。
表を作ったあとは、init_db.py の初期化・作り直しが止まる（業務Project の関係を守るため。init_db の
INIT_DB_BUSINESS_TABLES_PRESENT）。

Usage:
    python3 .claude/db/business_registry.py list [--json]
    python3 .claude/db/business_registry.py init [--yes]
    python3 .claude/db/business_registry.py add-program <Program> [--key stock:<Program>] [--private] [--yes]
    python3 .claude/db/business_registry.py add-business <Program> <業務Project名> --purpose <目的> [--yes]
    python3 .claude/db/business_registry.py link <scope_id> <業務Project名|bpr_…> [--related] [--yes]
    python3 .claude/db/business_registry.py unlink <scope_id> <業務Project名|bpr_…> [--yes]
    python3 .claude/db/business_registry.py where <scope_id>
  作った後の整理:
    python3 .claude/db/business_registry.py rename-program <Program> <新しい表示名> [--yes]
    python3 .claude/db/business_registry.py rename-business <業務Project名|bpr_…> <新しい名前> [--yes]
    python3 .claude/db/business_registry.py move-business <業務Project名|bpr_…> <移す先のProgram> [--yes]
    python3 .claude/db/business_registry.py relink <scope_id> <業務Project名|bpr_…> [--yes]
    python3 .claude/db/business_registry.py retire-business <業務Project名|bpr_…> [--yes]
    python3 .claude/db/business_registry.py retire-program <Program> [--yes]
  案件を作るときの所属（intent.yaml に書いてから、まとめて反映する）:
    python3 .claude/db/business_registry.py suggest --layer <Layer> [--private] [--json]
    python3 .claude/db/business_registry.py choose --layer <Layer> --business <業務Project名|bpr_…> [--private] [--yes]
    python3 .claude/db/business_registry.py reflect [--layer <Layer> ...] [--private] [--expect <番号>] [--yes]
    （どれも --db PATH で DB を、--root DIR で Flow/ と Stock/ のあるリポジトリを指定できる〔コマンドの前に書く〕。
    --yes が無い書き込みは、何をするかを出すだけで書かない）

終了コード: 0 = できた（または書かずに案内した）/ 2 = 入力や今の行と合わない（何も書かない）/
3 = 表や Identity v2.0 が無いなど DB の状態のせいで進めない（何も書かない）/ 64 = 使い方の誤り。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import sqlite3
import sys
import tempfile
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLES = ("programs", "business_projects", "program_memberships", "business_project_links")
# Project の Identity のうち、つながりの写し（identity_snapshot）に入れる項目
IDENTITY_KEYS = ("id", "scope_id", "workspace_id", "sync_uid", "ownership_epoch",
                 "identity_version", "parent_scope", "status")

DDL = (
'''CREATE TABLE programs (
 program_uid TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, definition_key TEXT NOT NULL,
 display_name TEXT NOT NULL, display_group TEXT NOT NULL CHECK(display_group IN ('work','private')),
 read_domain TEXT NOT NULL CHECK(read_domain IN ('work','private')),
 owner_ref TEXT, steward_ref TEXT, source_ref TEXT NOT NULL,
 ownership_epoch INTEGER NOT NULL CHECK(ownership_epoch>=1), identity_version INTEGER NOT NULL CHECK(identity_version=2),
 row_revision INTEGER NOT NULL CHECK(row_revision>=1), state TEXT NOT NULL CHECK(state IN ('active','retired')),
 UNIQUE(workspace_id,program_uid), UNIQUE(workspace_id,definition_key))''',
'''CREATE TABLE business_projects (
 id INTEGER PRIMARY KEY AUTOINCREMENT, business_uid TEXT NOT NULL UNIQUE, workspace_id TEXT NOT NULL,
 display_name TEXT NOT NULL, purpose TEXT NOT NULL, included_json TEXT NOT NULL, excluded_json TEXT NOT NULL,
 owner_ref TEXT, steward_ref TEXT, period_start TEXT, period_end TEXT, visibility TEXT NOT NULL,
 source_ref TEXT NOT NULL, source_hash TEXT NOT NULL, source_as_of TEXT NOT NULL,
 ownership_epoch INTEGER NOT NULL CHECK(ownership_epoch>=1), identity_version INTEGER NOT NULL CHECK(identity_version=2),
 row_revision INTEGER NOT NULL CHECK(row_revision>=1), state TEXT NOT NULL CHECK(state IN ('active','archived')),
 UNIQUE(workspace_id,business_uid))''',
'''CREATE TABLE program_memberships (
 membership_uid TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, program_uid TEXT NOT NULL,
 target_kind TEXT NOT NULL CHECK(target_kind IN ('business_project','aiplc_project')),
 business_uid TEXT, project_id INTEGER REFERENCES projects(id), aiplc_uid TEXT,
 project_epoch INTEGER, project_version INTEGER, identity_snapshot TEXT,
 period_start TEXT, period_end TEXT, source_ref TEXT NOT NULL,
 row_revision INTEGER NOT NULL CHECK(row_revision>=1), state TEXT NOT NULL CHECK(state IN ('confirmed','retired')),
 FOREIGN KEY(workspace_id,program_uid) REFERENCES programs(workspace_id,program_uid),
 FOREIGN KEY(workspace_id,business_uid) REFERENCES business_projects(workspace_id,business_uid),
 CHECK((target_kind='business_project' AND business_uid IS NOT NULL AND project_id IS NULL AND aiplc_uid IS NULL AND identity_snapshot IS NULL)
 OR (target_kind='aiplc_project' AND business_uid IS NULL AND project_id IS NOT NULL AND aiplc_uid IS NOT NULL AND project_epoch IS NOT NULL AND project_version IS NOT NULL AND project_epoch>=1 AND project_version=2 AND identity_snapshot IS NOT NULL)))''',
'''CREATE TABLE business_project_links (
 link_uid TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, business_uid TEXT NOT NULL,
 project_id INTEGER NOT NULL REFERENCES projects(id), aiplc_uid TEXT NOT NULL,
 project_epoch INTEGER NOT NULL CHECK(project_epoch>=1), project_version INTEGER NOT NULL CHECK(project_version=2),
 identity_snapshot TEXT NOT NULL, relation_type TEXT NOT NULL CHECK(relation_type IN ('primary','related')),
 period_start TEXT, period_end TEXT, source_ref TEXT NOT NULL,
 row_revision INTEGER NOT NULL CHECK(row_revision>=1), state TEXT NOT NULL CHECK(state IN ('confirmed','retired')),
 FOREIGN KEY(workspace_id,business_uid) REFERENCES business_projects(workspace_id,business_uid))''',
'''CREATE UNIQUE INDEX business_membership_direct ON program_memberships(workspace_id,business_uid) WHERE state='confirmed' AND target_kind='business_project' ''',
'''CREATE UNIQUE INDEX aiplc_membership_direct ON program_memberships(workspace_id,project_id) WHERE state='confirmed' AND target_kind='aiplc_project' ''',
'''CREATE UNIQUE INDEX business_link_pair ON business_project_links(workspace_id,business_uid,project_id) WHERE state='confirmed' ''',
'''CREATE UNIQUE INDEX business_link_primary ON business_project_links(workspace_id,project_id) WHERE state='confirmed' AND relation_type='primary' ''',
)
SOURCE_REF = "business_registry.py"
USAGE_EXIT, REFUSED_EXIT, STATE_EXIT = 64, 2, 3


class Refused(RuntimeError):
    def __init__(self, code, message, exit_code=REFUSED_EXIT):
        super().__init__(message)
        self.code, self.exit_code, self.partial = code, exit_code, False


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def _load_sibling(name, filename):
    path = HERE / filename
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def default_db():
    paths = _load_sibling("_business_registry_paths", "aiplc_paths.py")
    return Path(paths.db_path()) if paths else HERE / "ai_plc.db"


def _sync():
    sync = _load_sibling("_business_registry_sync", "sync.py")
    if sync is None:
        raise Refused("SYNC_MISSING", "sync.py is needed next to this script (Identity resolver)", STATE_EXIT)
    return sync


def _name(value, what):
    text = unicodedata.normalize("NFC", (value or "").strip())
    if not text:
        raise Refused("NAME_INVALID", "%s is empty" % what)
    return text


def business_folder(name):
    """箱（aipm-guided の package.py の business_folder）と同じ規則で、業務Project の名前を Stock のフォルダ名にする:
    NFC にそろえ、':' は全角の '：'、'/' は全角の '／' に置き換える。'\\'・制御文字や見えない文字・先頭の '.'・
    前後の空白・末尾の '.'・255 バイトを超える名前はフォルダにできないので断る"""
    n = unicodedata.normalize("NFC", name).replace(":", "\uff1a").replace("/", "\uff0f")
    bad = (not n.strip() or n in (".", "..") or n.startswith(".") or n != n.strip() or n.endswith(".")
           or len(n.encode()) > 255
           or any(ch in "/\\" or unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in n))
    if bad:
        raise Refused("NAME_INVALID", "%r cannot be a folder name under Stock/programs/" % name)
    return n


def folder_key(name):
    """大文字小文字を区別しないファイルシステムで、2つのフォルダ名が同じになるかを比べる値（フォルダにできなければ None）"""
    try:
        return business_folder(name).casefold()
    except Refused:
        return None


def _tables_present(conn):
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?,?,?)", TABLES)}


def _require_tables(conn):
    present = _tables_present(conn)
    if present != set(TABLES):
        raise Refused("BUSINESS_TABLES_MISSING",
                      "run `business_registry.py init --yes` first (missing: %s)"
                      % ",".join(sorted(set(TABLES) - present)), STATE_EXIT)


def _workspace(conn, manifest_path):
    sync = _sync()
    selection = sync.resolve_identity_selection(conn, manifest_path=manifest_path)
    if selection["exit_code"] or selection["mode"] != "v2":
        finding = selection.get("finding") or {}
        raise Refused(finding.get("code") or "IDENTITY_V2_REQUIRED",
                      (finding.get("message") or "the Registry is not Identity v2.0")
                      + " (run `sync.py adopt-existing` first)", STATE_EXIT)
    return selection["context"]["workspace_id"]


def _begin(conn):
    """書き込みの取引を始める（Python の sqlite3 の暗黙の取引を閉じてから BEGIN IMMEDIATE）"""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def _project(conn, scope_id, manifest_path):
    sync = _sync()
    selection = sync.resolve_identity_selection(conn, scope_id=scope_id, manifest_path=manifest_path)
    if selection["exit_code"] or selection["mode"] != "v2":
        finding = selection.get("finding") or {}
        raise Refused(finding.get("code") or "PROJECT_NOT_FOUND",
                      (finding.get("message") or "no Project with an Identity for this scope_id")
                      + " (add it with plc_query.py add-project)", selection.get("exit_code") or REFUSED_EXIT)
    workspace_id = selection["context"]["workspace_id"]
    row = conn.execute("SELECT " + ",".join(IDENTITY_KEYS) + " FROM projects WHERE workspace_id=? AND sync_uid=?",
                       (workspace_id, selection["project"]["sync_uid"])).fetchone()
    return workspace_id, dict(zip(IDENTITY_KEYS, row))


def _program(conn, workspace_id, name_or_key):
    key = name_or_key if name_or_key.startswith("stock:") else "stock:" + name_or_key
    name = unicodedata.normalize("NFC", name_or_key)
    rows = conn.execute("SELECT * FROM programs WHERE workspace_id=? AND state='active' "
                        "AND (definition_key=? OR display_name=?)",
                        (workspace_id, unicodedata.normalize("NFC", key), name)).fetchall()
    if len(rows) != 1:
        raise Refused("PROGRAM_NOT_UNIQUE", "%d active Programs match %r (%s)" % (
            len(rows), name_or_key, "use its key, stock:<folder name>" if rows else "add-program first"))
    return rows[0]


def _business(conn, workspace_id, name_or_uid):
    rows = conn.execute("SELECT * FROM business_projects WHERE workspace_id=? AND state='active' "
                        "AND (business_uid=? OR display_name=?)",
                        (workspace_id, name_or_uid, unicodedata.normalize("NFC", name_or_uid))).fetchall()
    if len(rows) != 1:
        raise Refused("BUSINESS_NOT_UNIQUE", "%d active business projects match %r (use its bpr_ uid)"
                      % (len(rows), name_or_uid))
    return rows[0]


# ---- commands -------------------------------------------------------------------------------------

def cmd_init(conn, args, manifest_path):
    _workspace(conn, manifest_path)
    present = _tables_present(conn)
    if present == set(TABLES):
        print("[OK] business tables already exist (no change)")
        return 0
    if present:
        raise Refused("BUSINESS_TABLES_PARTIAL", "only some business tables exist: %s"
                      % ",".join(sorted(present)), STATE_EXIT)
    if not args.yes:
        print("[PLAN] create tables: %s (re-run with --yes). Afterwards init_db.py refuses to rebuild "
              "this DB (INIT_DB_BUSINESS_TABLES_PRESENT)." % ", ".join(TABLES))
        return 0
    _begin(conn)
    try:
        for statement in DDL:
            conn.execute(statement)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    print("[OK] business tables created: %s" % ", ".join(TABLES))
    return 0


def cmd_add_program(conn, args, manifest_path):
    _require_tables(conn)
    workspace_id = _workspace(conn, manifest_path)
    name = _name(args.name, "Program name")
    if business_folder(name) != name:  # 箱は Program 名をそのまま Stock/programs/<Program> のフォルダにする
        raise Refused("NAME_INVALID", "a Program name is a folder under Stock/programs/ "
                      "(no ':' or '/'): %r" % name)
    key = unicodedata.normalize("NFC", args.key) if args.key else "stock:" + name
    if args.key and key[len("stock:"):] and business_folder(key[len("stock:"):]) != key[len("stock:"):]:
        raise Refused("KEY_INVALID", "--key stock:<Program> must also be a folder name: %r" % args.key)
    if not key.startswith("stock:") or key == "stock:":
        raise Refused("KEY_INVALID", "--key must be stock:<Program>")
    if conn.execute("SELECT 1 FROM programs WHERE workspace_id=? AND definition_key=?",
                    (workspace_id, key)).fetchone():
        raise Refused("PROGRAM_EXISTS", "%s already exists (a retired Program keeps its key)" % key)
    if conn.execute("SELECT 1 FROM programs WHERE workspace_id=? AND state='active' AND display_name IN (?,?)",
                    (workspace_id, name, key[len("stock:"):])).fetchone():
        raise Refused("PROGRAM_EXISTS", "another active Program is already called %r" % name)
    folder = folder_key(key[len("stock:"):])
    if any(folder_key(row[0][len("stock:"):]) == folder for row in conn.execute(
            "SELECT definition_key FROM programs WHERE workspace_id=? AND state='active'", (workspace_id,))):
        raise Refused("PROGRAM_EXISTS", "another active Program has the same folder as %s "
                      "(names differing only in case share one folder)" % key)
    group = "private" if args.private else "work"
    if not args.yes:
        print("[PLAN] add Program %s (%s, %s) (re-run with --yes)" % (name, key, group))
        return 0
    uid = "prg_" + str(uuid.uuid4())
    conn.execute("INSERT INTO programs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (uid, workspace_id, key, name, group, group, None, None, SOURCE_REF, 1, 2, 1, "active"))
    conn.commit()
    print("[OK] Program added: %s (%s) %s" % (name, key, uid))
    return 0


def cmd_add_business(conn, args, manifest_path):
    _require_tables(conn)
    workspace_id = _workspace(conn, manifest_path)
    program = _program(conn, workspace_id, args.program)
    name = _name(args.name, "business project name")
    purpose = _name(args.purpose, "--purpose")
    business_folder(name)  # 箱の archive がフォルダにできない名前はここで断る
    _check_same_folder(conn, workspace_id, program, name)
    if not args.yes:
        print("[PLAN] add business project %r under %s (re-run with --yes)" % (name, program["definition_key"]))
        return 0
    business_uid = "bpr_" + str(uuid.uuid4())
    source = {"name": name, "purpose": purpose, "program": program["definition_key"]}
    _begin(conn)
    try:
        _check_same_folder(conn, workspace_id, program, name)  # 書く取引の中でもう一度
        cursor = conn.execute(
            "INSERT INTO business_projects(business_uid,workspace_id,display_name,purpose,included_json,"
            "excluded_json,owner_ref,steward_ref,period_start,period_end,visibility,source_ref,source_hash,"
            "source_as_of,ownership_epoch,identity_version,row_revision,state) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (business_uid, workspace_id, name, purpose, "[]", "[]", None, None, None, None,
             program["read_domain"], SOURCE_REF, digest(source), now(), 1, 2, 1, "active"))
        _insert_membership(conn, workspace_id, program["program_uid"], business_uid)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    print("[OK] business project added: BIZ-%04d %s under %s %s"
          % (cursor.lastrowid, name, program["definition_key"], business_uid))
    return 0


def _insert_membership(conn, workspace_id, program_uid, business_uid):
    conn.execute("INSERT INTO program_memberships VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("pmb_" + str(uuid.uuid4()), workspace_id, program_uid, "business_project",
                  business_uid, None, None, None, None, None, None, None, SOURCE_REF, 1, "confirmed"))


def _insert_link(conn, workspace_id, project, business_uid, relation):
    conn.execute("INSERT INTO business_project_links VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("bpl_" + str(uuid.uuid4()), workspace_id, business_uid, project["id"],
                  project["sync_uid"], project["ownership_epoch"], project["identity_version"],
                  digest(project), relation, None, None, SOURCE_REF, 1, "confirmed"))


def _check_same_folder(conn, workspace_id, program, name, except_uid=None):
    """同じ Program の有効な業務Project（except_uid を除く）に、同じフォルダになる名前（NFC・'：'・大文字小文字をそろえて）があれば断る"""
    same = conn.execute(
        "SELECT b.display_name FROM program_memberships m JOIN business_projects b "
        "ON b.workspace_id=m.workspace_id AND b.business_uid=m.business_uid "
        "WHERE m.workspace_id=? AND m.program_uid=? AND m.target_kind='business_project' "
        "AND m.state='confirmed' AND b.state='active' AND b.business_uid IS NOT ?",
        (workspace_id, program["program_uid"], except_uid)).fetchall()
    if any(folder_key(row[0]) == folder_key(name) for row in same):
        raise Refused("BUSINESS_EXISTS", "%s already has an active business project whose folder is %r"
                      % (program["display_name"], business_folder(name)))


def cmd_link(conn, args, manifest_path):
    _require_tables(conn)
    workspace_id, project = _project(conn, args.scope_id, manifest_path)
    business = _business(conn, workspace_id, args.business)
    relation = "related" if args.related else "primary"
    links = conn.execute("SELECT * FROM business_project_links WHERE workspace_id=? AND project_id=? "
                         "AND state='confirmed'", (workspace_id, project["id"])).fetchall()
    if any(row["business_uid"] == business["business_uid"] for row in links):
        raise Refused("LINK_EXISTS", "%s is already linked to %s" % (project["scope_id"], business["display_name"]))
    if relation == "primary" and any(row["relation_type"] == "primary" for row in links):
        raise Refused("PRIMARY_EXISTS", "%s already has a primary business project (change it with "
                      "relink, or link this one with --related)" % project["scope_id"])
    if not args.yes:
        print("[PLAN] link %s to %s as %s (re-run with --yes)"
              % (project["scope_id"], business["display_name"], relation))
        return 0
    _begin(conn)
    try:
        current = conn.execute("SELECT " + ",".join(IDENTITY_KEYS) + " FROM projects WHERE id=?",
                               (project["id"],)).fetchone()
        if current is None or dict(zip(IDENTITY_KEYS, current)) != project:
            raise Refused("IDENTITY_CHANGED", "the Project changed while linking; run again")
        _insert_link(conn, workspace_id, project, business["business_uid"], relation)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    print("[OK] %s linked to %s (%s)" % (project["scope_id"], business["display_name"], relation))
    return 0


def cmd_unlink(conn, args, manifest_path):
    _require_tables(conn)
    workspace_id, project = _project(conn, args.scope_id, manifest_path)
    business = _business(conn, workspace_id, args.business)
    row = conn.execute("SELECT link_uid, row_revision FROM business_project_links WHERE workspace_id=? "
                       "AND business_uid=? AND project_id=? AND state='confirmed'",
                       (workspace_id, business["business_uid"], project["id"])).fetchone()
    if row is None:
        raise Refused("LINK_NOT_FOUND", "%s is not linked to %s" % (project["scope_id"], business["display_name"]))
    if not args.yes:
        print("[PLAN] retire the link %s -> %s (re-run with --yes)" % (project["scope_id"], business["display_name"]))
        return 0
    _begin(conn)
    cursor = conn.execute("UPDATE business_project_links SET state='retired', row_revision=row_revision+1 "
                          "WHERE link_uid=? AND row_revision=? AND state='confirmed'",
                          (row["link_uid"], row["row_revision"]))
    if cursor.rowcount != 1:
        conn.rollback()
        raise Refused("LINK_CHANGED", "the link changed while retiring it; run again")
    conn.commit()
    print("[OK] link retired: %s -> %s" % (project["scope_id"], business["display_name"]))
    return 0


# ---- 作った後の整理（改名・移動・付け替え・終了）と、Layer の intent.yaml の membership -------------------------
#
# DB の列は変えない。--yes のときは取引を始めてから読んで確かめ、同じ取引で書く。intent.yaml は、DB を commit する直前に
# 書き、途中で失敗したら DB も intent.yaml も元に戻す。intent.yaml は YAML の位置情報で値だけを書き換え（コメントや
# 並びはそのまま）、読み直した結果が狙いどおりでなければ書かない。

FINISHED = ("completed", "cancelled")
PENDING_LINE = re.compile(r'registry_state["\']?[ \t]*:[ \t]*["\']?pending\b')
LAYER_BASES = ("Flow", ".ai-plc/projects")
# Layer の中の成果物・控え。ここにある intent.yaml は案件の本体ではない（ppm-business と同じ）
SKIP_DIRS = {"Documents", "Context", "Agents", "Runtime", "Production", "Sheets", "node_modules", "__pycache__"}
SCOPE_LINE = re.compile(r'^\ufeff?scope_id:[ \t]*["\']?([^"\'\r\n#]+?)["\']?[ \t]*(?:#.*)?\r?$', re.M)
BOX_CONTRACTS = ("Sheets/format_contract.yaml", "Documents/aipm_project/format_contract.yaml")


def _yaml():
    try:
        import yaml
    except ImportError:
        raise Refused("YAML_MISSING", "PyYAML is needed to read intent.yaml (pip install pyyaml)", STATE_EXIT)
    return yaml


def _configured_here(here, db):
    """db が、この作業ツリーの設定（id_allocation.db_path）で決めた DB か。git の linked worktree は、設定の写しなので含めない"""
    paths = _load_sibling("_business_registry_paths", "aiplc_paths.py")
    if paths is None:
        return False
    found = paths.resolve_db(here, env={})
    return found.source == "config" and found.path.resolve() == db and paths.main_root(here) in (None, here)


def _root(args, writes_layers=False):
    """Flow/ と Stock/ のあるリポジトリ。writes_layers のコマンドは、開いた DB が別の作業ツリーのものなら（worktree から
    本体の DB を使うときや、--db だけで別の DB を指したとき）、違う側の intent.yaml をそろえないように --root を求める"""
    if args.root:
        return Path(args.root).expanduser().resolve()
    here = HERE.parents[1]
    if writes_layers:
        db = Path(args.db_file).resolve()
        owner = db.parents[2] if db.parent.name == "db" and db.parent.parent.name in (".claude", ".cursor") else None
        if owner != here and (owner or not _configured_here(here, db)):  # 設定で許すのは、持ち主の分からない DB だけ
            raise Refused("ROOT_NEEDED", "%s; say whose Layers to align with --root DIR before the command%s" % (
                "this Registry (%s) belongs to %s, not to %s" % (db, owner, here) if owner else
                "cannot tell which repository this Registry (%s) belongs to" % db,
                " (for example --root %s)" % owner if owner else ""))
    return here


def _start(conn, args):
    """--yes なら書き込みの取引を先に始め、確かめる読み取りと書き込みを同じ取引で行う"""
    _require_tables(conn)
    if args.yes:
        _begin(conn)


def _label(value, what):
    name = _name(value, what)
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in name):
        raise Refused("NAME_INVALID", "%s has a control or invisible character: %r" % (what, name))
    return name


def _program_of(conn, business):
    """業務Project が今属している有効な Program の行"""
    rows = conn.execute(
        "SELECT p.* FROM program_memberships m JOIN programs p ON p.workspace_id=m.workspace_id "
        "AND p.program_uid=m.program_uid WHERE m.workspace_id=? AND m.business_uid=? "
        "AND m.target_kind='business_project' AND m.state='confirmed' AND p.state='active'",
        (business["workspace_id"], business["business_uid"])).fetchall()
    if len(rows) != 1:
        raise Refused("BUSINESS_WITHOUT_PROGRAM", "%s is not in one active Program" % business["display_name"])
    return rows[0]


def _refuse_shared_stock(conn, column, uid, what):
    """共有 Stock（shared_stock.py）は結び付けたときの Program・業務Project の行をそのまま照らすので、変えると読めなくなる"""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_bindings'").fetchone() and \
            conn.execute("SELECT 1 FROM stock_bindings WHERE %s=?" % column, (uid,)).fetchone():
        raise Refused("SHARED_STOCK_BOUND", "%s is bound to a shared Stock, which only accepts the rows it was bound "
                      "to; it cannot be renamed, moved or retired here" % what)


class _Intent:
    """1つの Layer の intent.yaml。YAML として読めなければ error に理由を入れる"""

    def __init__(self, path):
        self.path = Path(path)
        self.error, self.data, self.raw, self.text = None, {}, b"", ""
        try:
            self.raw = self.path.read_bytes()
            self.text = self.raw.decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            self.error = "cannot be read (%s)" % type(exc).__name__
        found = SCOPE_LINE.search(self.text)
        self.scope_id = found.group(1).strip() if found else None

    def parse(self):
        yaml = _yaml()
        try:
            data = yaml.safe_load(self.text)
        except (yaml.YAMLError, ValueError, RecursionError):
            data = None
        if self.error is None and not isinstance(data, dict):
            self.error = "is not valid YAML"
        if self.error is None and not isinstance(data.get("membership"), (dict, type(None))):
            self.error = "has a membership that is not a map"
        self.data = data if self.error is None else {}
        return self

    @property
    def membership(self):
        return self.data.get("membership") or {}

    @property
    def layer(self):
        return self.path.parent


def _intents(root):
    """案件の intent.yaml（Layer の中の成果物や控えの写しは除く）"""
    for base in LAYER_BASES:
        for dirpath, dirnames, filenames in os.walk(root / base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
            if "intent.yaml" in filenames:
                yield _Intent(Path(dirpath) / "intent.yaml")


def _rel(root, path):
    try:
        return str(Path(path).resolve().relative_to(root))
    except ValueError:
        return str(path)


def _membership_text(text, values):
    """intent.yaml の本文の membership に values を書いた本文を返す（ほかの行は1字も変えない）。安全に書けなければ ValueError"""
    yaml = _yaml()

    def scalar(value):
        return "null" if value is None else json.dumps(value, ensure_ascii=False)

    newline = "\r\n" if "\r\n" in text else "\n"
    try:
        top = yaml.compose(text, Loader=yaml.SafeLoader)
        want = yaml.safe_load(text)
        nodes = [v for k, v in top.value if k.value == "membership"]
        keys = [k.value for k, _ in top.value]
        if len(nodes) > 1 or len(keys) != len(set(map(str, keys))):
            raise ValueError("duplicate keys")
        want["membership"] = {**(want.get("membership") or {}), **values}
        edits = []  # (start, end, 置き換える文字)
        block = "".join("  %s: %s%s" % (k, scalar(v), newline) for k, v in values.items())
        flow = ", ".join("%s: %s" % (k, scalar(v)) for k, v in values.items())
        if not nodes:
            gap = "" if text.endswith("\n") or not text else newline
            edits.append((len(text), len(text), gap + "membership:" + newline + block))
        elif not isinstance(nodes[0], yaml.MappingNode) or not nodes[0].value:
            start, end = nodes[0].start_mark.index, nodes[0].end_mark.index
            edits.append((start, end, (" " if start == end else "") + "{" + flow + "}"))
        else:
            node = nodes[0]
            old = {}
            for key, value in node.value:
                if key.value in old:
                    raise ValueError("duplicate keys in membership")
                old[key.value] = value
            missing = []
            for key, value in values.items():
                if key not in old:
                    missing.append("%s: %s" % (key, scalar(value)))
                    continue
                start, end = old[key].start_mark.index, old[key].end_mark.index
                if not isinstance(old[key], yaml.ScalarNode):
                    raise ValueError("membership.%s is not a plain value" % key)
                edits.append((start, end, (" " if start == end else "") + scalar(value)))
            if missing:
                first = node.value[0][0].start_mark
                sep = ", " if node.flow_style else newline + " " * first.column
                edits.append((first.index, first.index, sep.join(missing) + sep))
        for start, end, new in sorted(edits, reverse=True):
            text = text[:start] + new + text[end:]
        if yaml.safe_load(text) != want:
            raise ValueError("the result would differ from the intended values")
    except (yaml.YAMLError, AttributeError, TypeError) as exc:
        raise ValueError(type(exc).__name__)
    return text


def _atomic_write(path, raw):
    path = Path(path).resolve()
    fd, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".intent-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        shutil.copymode(str(path), temp)
        os.replace(temp, str(path))
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


class _Changes:
    """intent.yaml の書き換えの予定。plan() で本文を作り、commit() で DB と一緒に確定する"""

    def __init__(self, root):
        self.root, self.files, self.notices = root, [], []

    def plan(self, intent, values):
        """values に合わせる。変える所が無ければ何もしない。書けないときは notices に理由を足して False"""
        if intent.error is None and all(k in intent.membership and intent.membership[k] == v for k, v in values.items()):
            return True
        reason = intent.error
        if reason is None:
            try:
                self.files.append((intent.path, intent.raw, _membership_text(intent.text, values).encode("utf-8")))
                return True
            except ValueError as exc:
                reason = "cannot be edited safely (%s)" % exc
        self.notices.append("%s %s; write these under membership by hand: %s" % (
            _rel(self.root, intent.path), reason, ", ".join("%s: %s" % kv for kv in values.items())))
        return False

    def show(self):
        for path, _, _ in self.files:
            print("  intent.yaml: %s" % _rel(self.root, path))
        for text in self.notices:
            print("  [NOTICE] %s" % text)

    def commit(self, conn):
        touched = []
        try:
            for path, old, new in self.files:
                if path.read_bytes() != old:  # 読んでから書くまでに、ほかの人が直していないか
                    raise Refused("INTENT_CHANGED", "%s changed meanwhile; run again" % _rel(self.root, path))
                touched.append((path, old))
                _atomic_write(path, new)
            conn.commit()
        except BaseException as exc:
            if conn.in_transaction:
                conn.rollback()
            stuck = []
            for path, old in reversed(touched):
                try:
                    if path.read_bytes() != old:
                        _atomic_write(path, old)
                except OSError:
                    stuck.append(_rel(self.root, path))
            if stuck:
                failed = Refused("INTENT_NOT_RESTORED", "the Registry is unchanged, but these intent.yaml files could "
                                 "not be put back: %s" % ", ".join(stuck), STATE_EXIT)
                failed.partial = True
                raise failed from exc
            if isinstance(exc, OSError):
                raise Refused("FILE_ERROR", "%s; everything was put back" % exc, STATE_EXIT) from exc
            raise


def _box_program(intent):
    """AIPM の箱の契約に書かれた Program（Stock/programs/<Program>）。箱が無い・決まっていなければ None"""
    yaml = _yaml()
    for rel in BOX_CONTRACTS:
        path = intent.layer / rel
        if not path.is_file():
            continue
        try:
            bindings = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("bindings") or {}
            value = bindings.get("program_id")
        except (OSError, ValueError, AttributeError, yaml.YAMLError):
            return None
        return value if isinstance(value, str) and value != "[unknown]" else None
    return None


def _box_reads_registry(root):
    """箱の保存先を業務Project から決める設定か（aipm-guided の archive_settings と同じ読み方）"""
    yaml = _yaml()
    path = root / ".ai-plc" / "config.yaml"
    try:
        section = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("aipm_archive") or {} if path.is_file() else {}
        where, business = section.get("where", "auto"), section.get("business", "registry")
    except (OSError, ValueError, AttributeError, yaml.YAMLError):
        return True  # 読めなければ、止める側に倒す
    if where == "auto":
        where = "stock" if path.is_file() or (root / "Stock" / "programs").is_dir() else "layer"
    return where != "layer" and business != "none"


def _check_box(root, changes, intent, status, program):
    """箱の Program は後から変えられないので、違う Program へ動かすと箱の保存が止まる。終わっていない案件なら断る"""
    box = _box_program(intent) if _box_reads_registry(root) else None
    if box is None or "stock:" + unicodedata.normalize("NFC", box) == program["definition_key"]:
        return
    where = "%s has an AIPM box for Stock/programs/%s" % (_rel(root, intent.layer), box)
    if status in FINISHED:
        changes.notices.append(where + "; its saved copies stay there (move-archive does not cross Programs)")
        return
    raise Refused("BOX_IN_OTHER_PROGRAM", "%s, and a box cannot change its Program, so it could no longer be saved. "
                  "Finish that project first, or keep it in a business project of %s" % (where, box))


def _registered(conn, root, project):
    """Registry の top_page_url が指す Layer の intent（Layer を探す場所の中のパスでなければ None）"""
    url = (conn.execute("SELECT top_page_url FROM projects WHERE id=?", (project["id"],)).fetchone()[0] or "").strip()
    if not url or "://" in url:
        return None
    path = root / url
    path = path.parent if path.name == "intent.yaml" else path
    return _Intent(path / "intent.yaml") if _is_layer_place(root, path) else None


def _is_layer_place(root, layer):
    """_intents が探す場所か（リポジトリの外や、Layer の中の写しではないか）"""
    try:
        place = layer.resolve()
        for base in LAYER_BASES:
            top = (root / base).resolve()
            if place != top and top in place.parents:
                return not any(p.startswith(".") or p in SKIP_DIRS for p in place.relative_to(top).parts)
    except (OSError, ValueError, RuntimeError):
        pass
    return False


def _layer_of(conn, root, project, intents):
    """案件（projects の1行）の Layer の intent。Flow の scope_id で探し、無ければ top_page_url を見る。
    (intent, None) か (None, 見つからない理由)"""
    found = [x for x in intents if x.scope_id == project["scope_id"]]
    if len(found) != 1:  # 見つからない・写しがほかにもあるときは、Registry に書かれた場所を使う
        place = _registered(conn, root, project)
        if place is not None and place.error is None and place.scope_id == project["scope_id"]:
            found = [place]
    if len(found) == 1:
        return found[0].parse(), None
    if not found:
        return None, "no Layer with scope_id %s was found" % project["scope_id"]
    return None, "%d Layers have scope_id %s: %s" % (len(found), project["scope_id"],
                                                     ", ".join(_rel(root, x.layer) for x in found))


def _folder_rel(program, name):
    return "Stock/programs/%s/projects/%s" % (program["definition_key"][len("stock:"):], business_folder(name))


def _show_folders(root, old, new, same_program):
    """保存先が変わったことと、前の場所に残っているものを案内する（ここでは動かさない）"""
    print("  folder before: %s/" % old)
    print("  folder after:  %s/" % new)
    before, after = root / old, root / new
    if old == new:
        return
    same = before.is_dir() and after.is_dir() and before.samefile(after)
    if after.is_dir() and not same and any(after.iterdir()):
        print("  [NOTICE] the folder after already exists and is not empty; look at it before saving there")
    if not before.is_dir():
        print("  nothing is saved in the folder before")
        return
    if same:
        print("  both names are the same folder on this disk; nothing to move")
        return
    count = sum(1 for p in before.rglob("*") if p.is_file() and p.name != ".DS_Store")
    print("  %d saved file(s) stay in the folder before (this command does not move files)" % count)
    if count and same_program:
        print("  to move the copies of an AIPM box: python3 %s move-archive --layer <Layer> (dry run first; "
              "one box at a time), and move anything else by hand" % _rel(root, HERE.parent / "skills/aipm-guided/package.py"))
    elif count:
        print("  move them by hand if you want them in the new place (move-archive does not cross Programs)")


def _update(conn, table, key, row, **values):
    cursor = conn.execute("UPDATE %s SET %s, row_revision=row_revision+1 WHERE %s=? AND row_revision=?"
                          % (table, ", ".join(c + "=?" for c in values), key),
                          (*values.values(), row[key], row["row_revision"]))
    if cursor.rowcount != 1:
        raise Refused("ROW_CHANGED", "the row changed meanwhile; run again")


def cmd_rename_program(conn, args, manifest_path):
    _start(conn, args)
    workspace_id = _workspace(conn, manifest_path)
    program = _program(conn, workspace_id, args.program)
    name = _label(args.name, "Program name")
    if name.startswith("stock:"):
        raise Refused("NAME_INVALID", "a Program name cannot start with stock: (that is how its key is written)")
    if name == program["display_name"]:
        print("[OK] the Program already has this name (no change)")
        return 0
    _refuse_shared_stock(conn, "program_uid", program["program_uid"], program["display_name"])
    if conn.execute("SELECT 1 FROM programs WHERE workspace_id=? AND program_uid<>? AND state='active' "
                    "AND (display_name=? OR definition_key=?)",
                    (workspace_id, program["program_uid"], name, "stock:" + name)).fetchone():
        raise Refused("PROGRAM_EXISTS", "another active Program is already called %r" % name)
    folder = "Stock/programs/%s/" % program["definition_key"][len("stock:"):]
    if not args.yes:
        print("[PLAN] rename Program %s -> %s (re-run with --yes)\n  only the name shown changes; the folder stays %s"
              % (program["display_name"], name, folder))
        return 0
    _update(conn, "programs", "program_uid", program, display_name=name)
    conn.commit()
    print("[OK] Program renamed: %s -> %s\n  the folder stays %s" % (program["display_name"], name, folder))
    return 0


def cmd_rename_business(conn, args, manifest_path):
    _start(conn, args)
    root = _root(args)
    workspace_id = _workspace(conn, manifest_path)
    business = _business(conn, workspace_id, args.business)
    program = _program_of(conn, business)
    name = _label(args.name, "business project name")
    if name == business["display_name"]:
        print("[OK] the business project already has this name (no change)")
        return 0
    business_folder(name)
    _refuse_shared_stock(conn, "business_uid", business["business_uid"], business["display_name"])
    _check_same_folder(conn, workspace_id, program, name, except_uid=business["business_uid"])
    old, new = _folder_rel(program, business["display_name"]), _folder_rel(program, name)
    if not args.yes:
        print("[PLAN] rename business project %s -> %s (re-run with --yes)" % (business["display_name"], name))
        _show_folders(root, old, new, True)
        return 0
    source = {"name": name, "purpose": business["purpose"], "program": program["definition_key"]}
    _update(conn, "business_projects", "business_uid", business, display_name=name,
            source_hash=digest(source), source_as_of=now())
    conn.commit()
    print("[OK] business project renamed: %s -> %s" % (business["display_name"], name))
    _show_folders(root, old, new, True)
    return 0


def cmd_move_business(conn, args, manifest_path):
    _start(conn, args)
    root = _root(args, writes_layers=True)
    workspace_id = _workspace(conn, manifest_path)
    business = _business(conn, workspace_id, args.business)
    target = _program(conn, workspace_id, args.program)
    current = _program_of(conn, business)
    same = current["program_uid"] == target["program_uid"]
    if not same:
        _refuse_domain(args.business, business["visibility"], args.program, target["read_domain"])
        _refuse_shared_stock(conn, "business_uid", business["business_uid"], business["display_name"])
        _check_same_folder(conn, workspace_id, target, business["display_name"])
    linked = {r["scope_id"]: r["status"] for r in conn.execute(
        "SELECT p.scope_id, p.status FROM business_project_links l JOIN projects p ON p.id=l.project_id "
        "WHERE l.workspace_id=? AND l.business_uid=? AND l.relation_type='primary' AND l.state='confirmed'",
        (workspace_id, business["business_uid"]))}
    changes, seen = _Changes(root), set()
    for intent in _intents(root):
        if intent.scope_id not in linked and business["business_uid"] not in intent.text:
            continue
        intent.parse()
        seen.add(intent.scope_id)
        own = intent.membership.get("business_uid")
        if own not in (None, business["business_uid"]):
            if intent.scope_id in linked:
                changes.notices.append("%s names another business project; run relink %s %s to align it"
                                       % (_rel(root, intent.path), intent.scope_id, business["business_uid"]))
            continue
        if intent.scope_id not in linked and own is None:
            if intent.error:
                changes.plan(intent, {"program_uid": target["program_uid"]})
            continue
        if not same:
            _check_box(root, changes, intent, linked.get(intent.scope_id), target)
        if intent.error or intent.membership.get("program_uid") is not None:
            changes.plan(intent, {"program_uid": target["program_uid"]})
    for scope in sorted(set(linked) - seen):
        changes.notices.append("no Layer with scope_id %s was found; if its intent.yaml has "
                               "membership.program_uid, set it to %s" % (scope, target["program_uid"]))
    if same and not changes.files:
        print("[OK] %s is already in %s (no change)" % (business["display_name"], target["display_name"]))
        changes.show()
        return 0
    old, new = (_folder_rel(p, business["display_name"]) for p in (current, target))
    title = "%s: %s -> %s" % (business["display_name"], current["display_name"], target["display_name"])
    if not args.yes:
        print("[PLAN] move business project %s (re-run with --yes)" % title)
        changes.show()
        _show_folders(root, old, new, False)
        return 0
    if not same:
        membership = conn.execute("SELECT * FROM program_memberships WHERE workspace_id=? AND business_uid=? AND "
                                  "program_uid=? AND target_kind='business_project' AND state='confirmed'",
                                  (workspace_id, business["business_uid"], current["program_uid"])).fetchone()
        _update(conn, "program_memberships", "membership_uid", membership, state="retired")
        _insert_membership(conn, workspace_id, target["program_uid"], business["business_uid"])
        source = {"name": business["display_name"], "purpose": business["purpose"], "program": target["definition_key"]}
        _update(conn, "business_projects", "business_uid", business, source_hash=digest(source), source_as_of=now())
    changes.commit(conn)
    print("[OK] business project moved: %s" % title)
    changes.show()
    _show_folders(root, old, new, False)
    return 0


def _refuse_domain(what, domain, other, other_domain):
    if domain != other_domain:
        raise Refused("DOMAIN_MISMATCH", "%s is %s but %s is %s; work and private are not mixed"
                      % (what, domain, other, other_domain))


def _primary(conn, workspace_id, project_id):
    return conn.execute("SELECT * FROM business_project_links WHERE workspace_id=? AND project_id=? "
                        "AND relation_type='primary' AND state='confirmed'", (workspace_id, project_id)).fetchone()


def _business_by_uid(conn, workspace_id, uid):
    return conn.execute("SELECT * FROM business_projects WHERE workspace_id=? AND business_uid=?",
                        (workspace_id, uid)).fetchone()


def cmd_relink(conn, args, manifest_path):
    _start(conn, args)
    root = _root(args, writes_layers=True)
    workspace_id, project = _project(conn, args.scope_id, manifest_path)
    business = _business(conn, workspace_id, args.business)
    program = _program_of(conn, business)
    link = _primary(conn, workspace_id, project["id"])
    if link is None:
        raise Refused("NO_PRIMARY", "%s has no primary business project; use link" % project["scope_id"])
    before = _business_by_uid(conn, workspace_id, link["business_uid"])
    same = before["business_uid"] == business["business_uid"]
    _refuse_domain("the business project it is in now", before["visibility"], args.business, business["visibility"])
    changes = _Changes(root)
    intent, missing = _layer_of(conn, root, project, _intents(root))
    wanted = {"workspace_id": workspace_id, "program_uid": program["program_uid"],
              "business_uid": business["business_uid"]}
    if intent is None:
        changes.notices.append("%s; if its intent.yaml has a membership, write: %s"
                               % (missing, ", ".join("%s: %s" % kv for kv in wanted.items())))
    else:
        aipm = intent.data.get("aipm")
        if not same and isinstance(aipm, dict) and aipm.get("stock_selector"):
            raise Refused("SHARED_STOCK_BOUND", "%s is bound to a shared Stock (aipm.stock_selector) and cannot be "
                          "relinked here" % project["scope_id"])
        if intent.error is None:
            _refuse_domain(project["scope_id"], _written_domain(intent) or business["visibility"],
                           args.business, business["visibility"])
            if intent.membership.get("workspace_id") not in (None, workspace_id):
                raise Refused("WORKSPACE_MISMATCH", "membership.workspace_id of %s is another Registry" % project["scope_id"])
        _check_box(root, changes, intent, project["status"], program)
        member = intent.membership
        if intent.error or member.get("business_uid") is not None or member.get("program_uid") is not None:
            if "registry_state" in member:
                wanted["registry_state"] = "reflected"
            changes.plan(intent, wanted)
    if same and not changes.files:
        print("[OK] %s is already linked to %s (no change)" % (project["scope_id"], business["display_name"]))
        changes.show()
        return 0
    title = "%s: %s -> %s" % (project["scope_id"], before["display_name"], business["display_name"])
    folders = None
    if not same:
        rows = conn.execute(
            "SELECT p.* FROM program_memberships m JOIN programs p ON p.workspace_id=m.workspace_id "
            "AND p.program_uid=m.program_uid WHERE m.workspace_id=? AND m.business_uid=? "
            "AND m.target_kind='business_project' AND m.state='confirmed'", (workspace_id, before["business_uid"])).fetchall()
        if len(rows) == 1:
            folders = (_folder_rel(rows[0], before["display_name"]), _folder_rel(program, business["display_name"]),
                       rows[0]["program_uid"] == program["program_uid"])

    def tell():
        changes.show()
        if folders:
            print("  its files are now saved under %s/ (before: %s/); files already saved are not moved"
                  % (folders[1], folders[0]))
            if folders[2]:
                print("  if it has an AIPM box already saved there: python3 %s move-archive --layer %s (dry run first)"
                      % (_rel(root, HERE.parent / "skills/aipm-guided/package.py"),
                         _rel(root, intent.layer) if intent else "<Layer>"))
    if not args.yes:
        print("[PLAN] relink %s (re-run with --yes)" % title)
        tell()
        return 0
    if not same:
        _update(conn, "business_project_links", "link_uid", link, state="retired")
        related = conn.execute("SELECT * FROM business_project_links WHERE workspace_id=? AND project_id=? AND "
                               "business_uid=? AND state='confirmed'",
                               (workspace_id, project["id"], business["business_uid"])).fetchone()
        if related is not None:  # related でつながっていた先なら、主なつながりに替える
            _update(conn, "business_project_links", "link_uid", related, state="retired")
        _insert_link(conn, workspace_id, project, business["business_uid"], "primary")
    changes.commit(conn)
    print("[OK] relinked %s" % title)
    tell()
    return 0


def cmd_retire_business(conn, args, manifest_path):
    _start(conn, args)
    root = _root(args, writes_layers=True)
    workspace_id = _workspace(conn, manifest_path)
    business = _business(conn, workspace_id, args.business)
    name, uid = business["display_name"], business["business_uid"]
    rows = conn.execute(
        "SELECT p.scope_id, p.name, p.status, l.relation_type FROM business_project_links l "
        "JOIN projects p ON p.id=l.project_id WHERE l.workspace_id=? AND l.business_uid=? AND l.state='confirmed' "
        "ORDER BY p.scope_id", (workspace_id, uid)).fetchall()
    open_rows = [r for r in rows if r["status"] not in FINISHED]
    script = "python3 %s%s" % (_rel(root, Path(__file__)), " --root %s" % shlex.quote(str(root)) if args.root else "")
    lines = ["  %s %s (%s, %s): %s %s %s %s--yes" % (
        r["scope_id"], r["name"], r["status"], r["relation_type"], script,
        "relink" if r["relation_type"] == "primary" else "unlink", r["scope_id"],
        "<other business project> " if r["relation_type"] == "primary" else uid + " ") for r in open_rows]
    linked = {r["scope_id"] for r in rows}
    for intent in _intents(root):
        if uid in intent.text and intent.scope_id not in linked:
            member = intent.parse().membership
            if intent.error:  # 選んでいるかを確かめられないまま、戻せない終了をしない
                lines.append("  %s %s, so it is not known whether it still uses this business project; fix it first"
                             % (_rel(root, intent.path), intent.error))
            if member.get("business_uid") == uid and member.get("registry_state") == "pending":
                lines.append("  %s (chosen in intent.yaml, not reflected yet): %s choose --layer %s --business "
                             "<other business project> --yes" % (intent.scope_id, script, _rel(root, intent.layer)))
    if lines:
        raise Refused("OPEN_PROJECTS", "%s still has %d project(s) that are not finished or not clear. Close them, or "
                      "use the command beside each:\n%s\n" % (name, len(lines), "\n".join(lines)))
    _refuse_shared_stock(conn, "business_uid", uid, name)
    if not args.yes:
        print("[PLAN] retire business project %s (re-run with --yes)\n  %d finished project(s) stay linked as a record; "
              "saved files are not touched; there is no command to undo this" % (name, len(rows)))
        return 0
    _update(conn, "business_projects", "business_uid", business, state="archived")
    conn.commit()
    print("[OK] business project retired: %s (%d finished project(s) stay linked)" % (name, len(rows)))
    return 0


def cmd_retire_program(conn, args, manifest_path):
    _start(conn, args)
    root = _root(args)
    workspace_id = _workspace(conn, manifest_path)
    program = _program(conn, workspace_id, args.program)
    name, uid = program["display_name"], program["program_uid"]
    script = "python3 %s%s" % (_rel(root, Path(__file__)), " --root %s" % shlex.quote(str(root)) if args.root else "")
    lines = ["  %s: %s move-business %s <other Program> --yes, or %s retire-business %s --yes"
             % (r["display_name"], script, r["business_uid"], script, r["business_uid"]) for r in conn.execute(
                 "SELECT b.display_name, b.business_uid FROM program_memberships m JOIN business_projects b "
                 "ON b.workspace_id=m.workspace_id AND b.business_uid=m.business_uid WHERE m.workspace_id=? AND "
                 "m.program_uid=? AND m.target_kind='business_project' AND m.state='confirmed' AND b.state='active' "
                 "ORDER BY b.display_name", (workspace_id, uid))]
    if lines:
        raise Refused("ACTIVE_BUSINESS", "%s still has %d active business project(s). Move or retire them first:\n%s\n"
                      % (name, len(lines), "\n".join(lines)))
    direct = [r[0] for r in conn.execute(
        "SELECT p.scope_id FROM program_memberships m JOIN projects p ON p.id=m.project_id WHERE m.workspace_id=? AND "
        "m.program_uid=? AND m.target_kind='aiplc_project' AND m.state='confirmed' "
        "AND p.status NOT IN ('completed','cancelled') ORDER BY p.scope_id", (workspace_id, uid))]
    if direct:
        raise Refused("OPEN_PROJECTS", "%s still has unfinished project(s) placed directly in it: %s"
                      % (name, ", ".join(direct)))
    _refuse_shared_stock(conn, "program_uid", uid, name)
    if not args.yes:
        print("[PLAN] retire Program %s (re-run with --yes)\n  saved files are not touched; there is no command to undo "
              "this, and %s cannot be used for a new Program" % (name, program["definition_key"]))
        return 0
    _update(conn, "programs", "program_uid", program, state="retired")
    conn.commit()
    print("[OK] Program retired: %s" % name)
    return 0


# ---- 案件を作るときの所属の選択（suggest・choose）と、まとめての反映（reflect） ---------------------------------

def _written_domain(intent):
    """intent.yaml に書かれた公開範囲（work／private）。書かれていなければ None。書き間違い・食い違いは断る"""
    written = intent.membership.get("read_domain")
    if written not in (None, "work", "private"):
        raise Refused("DOMAIN_INVALID", "membership.read_domain must be work or private (%s)" % intent.scope_id)
    kind = intent.data.get("classification")
    private = isinstance(kind, dict) and kind.get("affiliation") == "private"
    if private and written == "work":
        raise Refused("DOMAIN_CONFLICT", "%s says classification.affiliation: private but membership.read_domain: "
                      "work; fix intent.yaml first" % intent.scope_id)
    return written or ("private" if private else None)


def _choice_layer(conn, args, manifest_path):
    """--layer の案件と、候補を出す公開範囲。(workspace_id, project, intent, domain, 親の業務Project か None)"""
    path = Path(args.layer).expanduser()
    if not path.is_absolute():
        path = path if (path / "intent.yaml").is_file() else _root(args) / path
    if not (path / "intent.yaml").is_file():
        raise Refused("INTENT_NOT_FOUND", "no intent.yaml in %s" % args.layer)
    intent = _Intent(path / "intent.yaml").parse()
    if intent.error or not intent.scope_id:
        raise Refused("INTENT_INVALID", "%s %s" % (intent.path, intent.error or "has no scope_id"))
    workspace_id, project = _project(conn, intent.scope_id, manifest_path)
    parent = None
    if isinstance(intent.data.get("parent_scope"), str):
        row = conn.execute(
            "SELECT b.* FROM projects p JOIN business_project_links l ON l.project_id=p.id AND l.workspace_id=p.workspace_id "
            "AND l.relation_type='primary' AND l.state='confirmed' JOIN business_projects b "
            "ON b.workspace_id=l.workspace_id AND b.business_uid=l.business_uid WHERE p.workspace_id=? AND p.scope_id=?",
            (workspace_id, intent.data["parent_scope"].strip())).fetchone()
        parent = row
    written = _written_domain(intent)
    if args.private and written == "work":
        raise Refused("DOMAIN_CONFLICT", "%s says read_domain: work; --private does not fit" % intent.scope_id)
    link = _primary(conn, workspace_id, project["id"])
    linked = _business_by_uid(conn, workspace_id, link["business_uid"]) if link is not None else None
    domain = written or ("private" if args.private else  # 書かれていなければ、つなぎ済みの先、親の案件の順に合わせる
                         next((b["visibility"] for b in (linked, parent) if b is not None), "work"))
    return workspace_id, project, intent, domain, parent


def _skip(args, reason):
    print(json.dumps({"skip": reason, "candidates": []}, ensure_ascii=False) if args.json else "[SKIP] " + reason)
    return 0


def cmd_suggest(conn, args, manifest_path):
    """案件の所属の候補を出す（読むだけ）。業務Project の表を使っていなければ、何も聞かずに終わる"""
    if _tables_present(conn) != set(TABLES):
        return _skip(args, "this Registry has no business project tables; nothing to choose")
    workspace_id, project, intent, domain, parent = _choice_layer(conn, args, manifest_path)
    rows = conn.execute(
        "SELECT p.display_name AS program, p.definition_key, b.display_name AS business, b.business_uid, b.purpose "
        "FROM program_memberships m JOIN programs p ON p.workspace_id=m.workspace_id AND p.program_uid=m.program_uid "
        "JOIN business_projects b ON b.workspace_id=m.workspace_id AND b.business_uid=m.business_uid "
        "WHERE m.workspace_id=? AND m.target_kind='business_project' AND m.state='confirmed' AND p.state='active' "
        "AND b.state='active' AND b.visibility=? ORDER BY p.display_name, b.display_name",
        (workspace_id, domain)).fetchall()
    other = conn.execute("SELECT COUNT(*) FROM business_projects WHERE workspace_id=? AND state='active' "
                         "AND visibility<>?", (workspace_id, domain)).fetchone()[0]
    link = _primary(conn, workspace_id, project["id"])
    current = _business_by_uid(conn, workspace_id, link["business_uid"]) if link else None
    if current is not None and current["visibility"] != domain:
        raise Refused("DOMAIN_CONFLICT", "%s is written as %s but is linked to a business project of the other side; "
                      "fix intent.yaml, or unlink it and choose again" % (project["scope_id"], domain))
    if parent is not None and parent["visibility"] != domain:
        parent = None  # 別の公開範囲の親の所属は、手がかりにも出さない
    if args.json:
        print(json.dumps({"scope_id": project["scope_id"], "domain": domain, "candidates": [dict(r) for r in rows],
                          "parent_business_uid": parent["business_uid"] if parent is not None else None,
                          "linked_business_uid": link["business_uid"] if link else None,
                          "chosen_business_uid": intent.membership.get("business_uid"),
                          "registry_state": intent.membership.get("registry_state"),
                          "hidden_other_domain": other}, ensure_ascii=False, indent=2))
        return 0
    if current is not None:
        print("[OK] %s is already linked to %s (use relink to change it)" % (project["scope_id"], current["display_name"]))
        return 0
    if not rows:
        return _skip(args, "no active %s business project to choose from (add one with add-business)" % domain)
    for row in rows:
        marks = []
        if parent is not None and row["business_uid"] == parent["business_uid"]:
            marks.append("same as the parent project")
        if row["business_uid"] == intent.membership.get("business_uid"):
            marks.append("chosen now")
        print("%s / %s  %s  %s%s" % (row["program"], row["business"], row["business_uid"],
                                     " ".join(row["purpose"].split()), "  [%s]" % ", ".join(marks) if marks else ""))
    if other:
        print("(%d %s business project(s) are not shown for this %s project)"
              % (other, "private" if domain == "work" else "work", domain))
    return 0


def cmd_choose(conn, args, manifest_path):
    """選んだ業務Project を intent.yaml の membership に書く。Registry には書かない（reflect でまとめて反映する）"""
    _start(conn, args)
    root = _root(args)
    workspace_id, project, intent, domain, _ = _choice_layer(conn, args, manifest_path)
    business = _business(conn, workspace_id, args.business)
    program = _program_of(conn, business)
    _refuse_domain(project["scope_id"], domain, args.business, business["visibility"])
    link = _primary(conn, workspace_id, project["id"])
    if link is not None and link["business_uid"] != business["business_uid"]:
        raise Refused("PRIMARY_EXISTS", "%s is already linked to another business project; use relink %s %s"
                      % (project["scope_id"], project["scope_id"], business["business_uid"]))
    changes = _Changes(root)
    _check_box(root, changes, intent, project["status"], program)
    state = "pending" if link is None else "reflected"
    if not changes.plan(intent, {"workspace_id": workspace_id, "read_domain": domain,
                                 "program_uid": program["program_uid"], "business_uid": business["business_uid"],
                                 "registry_state": state}):
        raise Refused("INTENT_NOT_EDITABLE", changes.notices[-1])
    title = "%s: %s / %s (%s)" % (project["scope_id"], program["display_name"], business["display_name"], state)
    if not args.yes:
        print("[PLAN] write to intent.yaml %s (re-run with --yes)" % title)
        changes.show()
        return 0
    changes.commit(conn)
    print("[OK] chosen %s" % title)
    changes.show()
    if link is None and _is_layer_place(root, intent.layer):
        print("  not in the Registry yet; reflect puts all pending choices in together")
    elif link is None:
        print("  not in the Registry yet; this Layer is outside the places reflect searches, so name it: "
              "reflect --layer %s" % shlex.quote(str(args.layer)))
    return 0


def cmd_reflect(conn, args, manifest_path):
    """intent.yaml で pending の所属を、まとめて Registry に反映する。1件でも合わなければ全部書かない"""
    _start(conn, args)
    root = _root(args, writes_layers=True)
    workspace_id = _workspace(conn, manifest_path)
    only = {Path(p).expanduser().resolve() if Path(p).expanduser().is_absolute() or Path(p).is_dir()
            else (root / p).resolve() for p in args.layer or ()}
    for path in sorted(only):
        if not (path / "intent.yaml").is_file():
            raise Refused("INTENT_NOT_FOUND", "no intent.yaml in %s" % path)
    everything = list(_intents(root))
    known = {x.path.resolve() for x in everything}
    everything += [_Intent(p / "intent.yaml") for p in sorted(only) if (p / "intent.yaml").resolve() not in known]
    pending, problems, waiting = [], [], 0
    for intent in everything:
        named = intent.layer.resolve() in only
        if (only and not named) or (not named and "registry_state" not in intent.text):
            continue
        intent.parse()
        if intent.error:
            if named or PENDING_LINE.search(intent.text):
                problems.append("%s %s" % (_rel(root, intent.path), intent.error))
        elif intent.membership.get("registry_state") == "pending":
            uid = intent.membership.get("business_uid")
            chosen = _business_by_uid(conn, workspace_id, uid) if isinstance(uid, str) else None
            domain = intent.membership.get("read_domain") or (chosen["visibility"] if chosen is not None else "work")
            if named or (domain == "private") == args.private:  # 仕事と私生活の名前を1つの一覧に混ぜない
                pending.append(intent)
            else:
                waiting += 1
    changes, links, lines, facts, scopes = _Changes(root), [], [], [], {}
    for intent in everything:
        scopes.setdefault(intent.scope_id, []).append(intent)
    for intent in pending:
        try:
            _, project = _project(conn, intent.scope_id, manifest_path)
            place = _registered(conn, root, project) if len(scopes[intent.scope_id]) > 1 else intent
            if place is None or place.path.resolve() != intent.path.resolve():
                raise Refused("SCOPE_DUPLICATED", "%d Layers have this scope_id, and the Registry does not name this one"
                              % len(scopes[intent.scope_id]))
            member = intent.membership
            if member.get("workspace_id") not in (None, workspace_id):
                raise Refused("WORKSPACE_MISMATCH", "membership.workspace_id is another Registry")
            if not isinstance(member.get("business_uid"), str):
                raise Refused("CHOICE_MISSING", "membership.business_uid is empty; run choose")
            business = _business(conn, workspace_id, member["business_uid"])
            program = _program_of(conn, business)
            if member.get("program_uid") not in (None, program["program_uid"]):
                raise Refused("PROGRAM_MISMATCH", "%s is now in %s; run choose again"
                              % (business["display_name"], program["display_name"]))
            _refuse_domain(intent.scope_id, _written_domain(intent) or business["visibility"],
                           member["business_uid"], business["visibility"])
            _check_box(root, changes, intent, project["status"], program)
            confirmed = conn.execute("SELECT * FROM business_project_links WHERE workspace_id=? AND project_id=? "
                                     "AND state='confirmed'", (workspace_id, project["id"])).fetchall()
            done = any(r["relation_type"] == "primary" and r["business_uid"] == business["business_uid"] for r in confirmed)
            if not done and any(r["relation_type"] == "primary" for r in confirmed):
                raise Refused("PRIMARY_EXISTS", "already linked to another business project; use relink")
            if not done and any(r["business_uid"] == business["business_uid"] for r in confirmed):
                raise Refused("LINK_EXISTS", "already linked to %s as related; unlink that first" % business["display_name"])
            if not changes.plan(intent, {"workspace_id": workspace_id, "program_uid": program["program_uid"],
                                         "registry_state": "reflected"}):
                raise Refused("INTENT_NOT_EDITABLE", changes.notices[-1])
        except Refused as exc:
            problems.append("%s: %s: %s" % (intent.scope_id, exc.code, exc))
            continue
        lines.append("  %s -> %s / %s%s" % (project["scope_id"], program["display_name"], business["display_name"],
                                           " (already linked)" if done else ""))
        facts.append([project["scope_id"], project["sync_uid"], program["program_uid"], business["business_uid"],
                      program["display_name"], business["display_name"], done])
        if not done:
            links.append((project, business["business_uid"]))
    if problems:
        raise Refused("REFLECT_MISMATCH", "fix these, or choose the Layers to reflect with --layer:\n  %s\n"
                      % "\n  ".join(problems))
    note = "(%d %s choice(s) also wait; reflect them %s)" % (
        waiting, "work" if args.private else "private", "without --private" if args.private else "with --private")
    if not pending:
        print("[OK] nothing to reflect%s" % (" " + note if waiting else ""))
        return 0
    code = digest(sorted(facts, key=lambda f: f[0]))[:12]
    if args.expect and args.expect != code:
        raise Refused("PLAN_CHANGED", "the choices changed since the plan (%s, now %s); look at the plan again"
                      % (args.expect, code))
    if not args.yes:
        print("[PLAN] reflect %d choice(s) (re-run with --expect %s --yes)\n%s" % (len(lines), code, "\n".join(lines)))
        for text in [*changes.notices, *([note] if waiting else [])]:
            print("  %s" % text)
        return 0
    for project, uid in links:
        _insert_link(conn, workspace_id, project, uid, "primary")
    changes.commit(conn)
    print("[OK] reflected %d choice(s)\n%s" % (len(lines), "\n".join(lines)))
    for text in changes.notices:
        print("  %s" % text)
    return 0


def cmd_list(conn, args, manifest_path):
    _require_tables(conn)
    rows = [dict(r) for r in conn.execute(
        "SELECT p.definition_key AS program, b.display_name AS business, b.business_uid, b.state, "
        "(SELECT group_concat(pr.scope_id || ':' || l.relation_type, ' ') FROM business_project_links l "
        " JOIN projects pr ON pr.id=l.project_id WHERE l.workspace_id=b.workspace_id "
        " AND l.business_uid=b.business_uid AND l.state='confirmed') AS links "
        "FROM business_projects b LEFT JOIN program_memberships m ON m.workspace_id=b.workspace_id "
        "AND m.business_uid=b.business_uid AND m.target_kind='business_project' AND m.state='confirmed' "
        "LEFT JOIN programs p ON p.workspace_id=m.workspace_id AND p.program_uid=m.program_uid "
        "ORDER BY program, business")]
    programs = [dict(r) for r in conn.execute(
        "SELECT definition_key, display_name, display_group, state FROM programs ORDER BY definition_key")]
    if args.json:
        print(json.dumps({"programs": programs, "business_projects": rows}, ensure_ascii=False, indent=2))
        return 0
    for program in programs:
        print("%s  %s  (%s, %s)" % (program["definition_key"], program["display_name"],
                                    program["display_group"], program["state"]))
    for row in rows:
        print("  %s / %s  [%s]  %s" % (row["program"], row["business"], row["state"], row["links"] or "-"))
    if not programs and not rows:
        print("(no Programs or business projects)")
    return 0


def cmd_where(conn, args, manifest_path):
    """Where the box archive would put a Layer's copies (same reading as aipm-guided archive_business)."""
    _require_tables(conn)
    workspace_id, project = _project(conn, args.scope_id, manifest_path)
    links = conn.execute("SELECT business_uid FROM business_project_links WHERE workspace_id=? AND project_id=? "
                         "AND relation_type='primary' AND state='confirmed'",
                         (workspace_id, project["id"])).fetchall()
    if len(links) != 1:
        raise Refused("NO_PRIMARY", "%s has no primary business project (link it first)" % project["scope_id"])
    business = conn.execute("SELECT display_name, state FROM business_projects WHERE workspace_id=? "
                            "AND business_uid=?", (workspace_id, links[0][0])).fetchone()
    programs = conn.execute(
        "SELECT p.definition_key FROM program_memberships m JOIN programs p ON p.workspace_id=m.workspace_id "
        "AND p.program_uid=m.program_uid WHERE m.workspace_id=? AND m.business_uid=? "
        "AND m.target_kind='business_project' AND m.state='confirmed' AND p.state='active'",
        (workspace_id, links[0][0])).fetchall()
    if business is None or business[1] != "active" or len(programs) != 1:
        raise Refused("NO_ACTIVE_BUSINESS", "the primary business project is not active in one Program")
    folder = business_folder(business[0])
    siblings = conn.execute(
        "SELECT b.display_name FROM program_memberships m JOIN business_projects b ON b.workspace_id=m.workspace_id "
        "AND b.business_uid=m.business_uid JOIN programs p ON p.workspace_id=m.workspace_id "
        "AND p.program_uid=m.program_uid WHERE m.workspace_id=? AND p.definition_key=? "
        "AND m.target_kind='business_project' AND m.state='confirmed' AND b.state='active' AND b.business_uid<>?",
        (workspace_id, programs[0][0], links[0][0])).fetchall()
    if any(folder_key(row[0]) == folder.casefold() for row in siblings):
        raise Refused("FOLDER_OVERLAP", "another active business project of %s has the folder name %r"
                      % (programs[0][0], folder))
    print("Stock/programs/%s/projects/%s/<project>/" % (programs[0][0][len("stock:"):], folder))
    return 0


COMMANDS = {"init": cmd_init, "add-program": cmd_add_program, "add-business": cmd_add_business,
            "link": cmd_link, "unlink": cmd_unlink, "list": cmd_list, "where": cmd_where,
            "rename-program": cmd_rename_program, "rename-business": cmd_rename_business,
            "move-business": cmd_move_business, "relink": cmd_relink,
            "retire-business": cmd_retire_business, "retire-program": cmd_retire_program,
            "suggest": cmd_suggest, "choose": cmd_choose, "reflect": cmd_reflect}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(USAGE_EXIT, "%s: error: %s\n" % (self.prog, message))


def build_parser():
    parser = _Parser(prog="python3 .claude/db/business_registry.py",
                     description="業務Project の表（箱の archive が読む形）を作り、行を足す。")
    parser.add_argument("--db", metavar="PATH", help="対象の DB（省略時は sync.py と同じ決め方の ai_plc.db。workspace manifest は DB の隣＝plc_query と同じ）")
    parser.add_argument("--root", metavar="DIR", help="Flow/ と Stock/ のあるリポジトリ（省略時はこの道具のあるリポジトリ）")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    p = sub.add_parser("init", help="4つの表を作る")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("add-program", help="Program（Stock/programs/<Program>）を足す")
    p.add_argument("name")
    p.add_argument("--key", help="definition_key（既定 stock:<Program>）")
    p.add_argument("--private", action="store_true", help="私生活の Program として分ける")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("add-business", help="Program の下に業務Project を足す")
    p.add_argument("program")
    p.add_argument("name")
    p.add_argument("--purpose", required=True)
    p.add_argument("--yes", action="store_true")
    for name in ("link", "unlink"):
        p = sub.add_parser(name, help="AI-PLC の案件（scope_id）と業務Project をつなぐ / つながりを外す")
        p.add_argument("scope_id")
        p.add_argument("business")
        if name == "link":
            p.add_argument("--related", action="store_true", help="主ではない関係としてつなぐ")
        p.add_argument("--yes", action="store_true")
    for name, first, second, text in (
            ("rename-program", "program", "name", "Program の表示名を変える（保存先のフォルダ名は変わらない）"),
            ("rename-business", "business", "name", "業務Project の名前を変える（保存済みのフォルダは動かさず、移し方を案内する）"),
            ("move-business", "business", "program", "業務Project を別の Program へ移す"),
            ("relink", "scope_id", "business", "案件の主な業務Project を付け替える（intent.yaml の membership もそろえる）"),
            ("retire-business", "business", None, "業務Project を終える（終わっていない案件が残っていれば止まる）"),
            ("retire-program", "program", None, "Program を終える（有効な業務Project が残っていれば止まる）")):
        p = sub.add_parser(name, help=text)
        p.add_argument(first)
        if second:
            p.add_argument(second)
        p.add_argument("--yes", action="store_true")
    p = sub.add_parser("suggest", help="案件（Layer）の所属の候補を出す（読むだけ）")
    p.add_argument("--layer", required=True)
    p.add_argument("--private", action="store_true", help="私生活の案件として候補を出す")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("choose", help="選んだ業務Project を案件の intent.yaml に書く（Registry には書かない）")
    p.add_argument("--layer", required=True)
    p.add_argument("--business", required=True)
    p.add_argument("--private", action="store_true", help="私生活の案件として選ぶ")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("reflect", help="intent.yaml で選んだ所属（pending）を、まとめて Registry に反映する")
    p.add_argument("--layer", action="append", help="反映する Layer を絞る（繰り返せる。省略時は全部の Layer）")
    p.add_argument("--private", action="store_true", help="私生活の案件の分を反映する（省略時は仕事の分だけ。--layer で指した Layer には要らない）")
    p.add_argument("--expect", metavar="CODE", help="予定の表示に出た番号。予定から変わっていたら書かずに止まる")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("list", help="Program・業務Project・つながりを一覧する")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("where", help="箱の archive の行き先を示す")
    p.add_argument("scope_id")
    return parser


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else USAGE_EXIT
    db = Path(args.db).expanduser() if args.db else default_db()
    if not db.is_file():
        if args.command == "suggest":
            return _skip(args, "no Registry; nothing to choose")
        print("[BLOCKED] DB_NOT_FOUND: %s (nothing was written)" % db)
        return STATE_EXIT
    args.db_file = db
    manifest_path = str(db.parent / "workspace_identity.json")
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        return COMMANDS[args.command](conn, args, manifest_path)
    except Refused as exc:
        if conn.in_transaction:
            conn.rollback()
        print("[BLOCKED] %s: %s%s" % (exc.code, exc, "" if exc.partial else " (nothing was written)"))
        return exc.exit_code
    except OSError as exc:
        # 書き込みの失敗は _Changes.commit が戻してから知らせる。ここへ来るのは、読めないファイルか、結果を表示できないとき
        written = conn.total_changes > 0 and not conn.in_transaction
        if conn.in_transaction:
            conn.rollback()
        print("[BLOCKED] FILE_ERROR: %s (%s)" % (exc, "the change was written; only showing the result failed; see list"
                                                 if written else "nothing was written"), file=sys.stderr)
        return STATE_EXIT
    except sqlite3.IntegrityError as exc:
        if conn.in_transaction:
            conn.rollback()
        print("[BLOCKED] LOCAL_CONSTRAINT_VIOLATION: %s (nothing was written)" % exc)
        return REFUSED_EXIT
    except sqlite3.OperationalError as exc:
        if conn.in_transaction:
            conn.rollback()
        code = "DB_BUSY" if "locked" in str(exc) or "busy" in str(exc) else "DB_ERROR"
        print("[BLOCKED] %s: %s (nothing was written)" % (code, exc))
        return STATE_EXIT
    except sqlite3.DatabaseError as exc:
        print("[BLOCKED] DB_ERROR: %s (nothing was written)" % exc)
        return STATE_EXIT
    finally:
        conn.close()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # 端末の文字コードで書けない名前があっても、書いた後の表示で落ちない
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
