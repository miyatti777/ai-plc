#!/usr/bin/env python3
"""quick（Layer を作らない軽い頼みごとの置き場）の一覧の表と記録。使い方は README_quick.md。

- 1 件 1 ファイル: <flow_root>/<YYYYMM>/<YYYY-MM-DD>/quick/<Q-ID>.md（frontmatter ＋ 3 つの見出し）
- 一覧: ai_plc.db の quick_items（projects とは別の表。Notion には同期しない）
- ID: Q-<MMDD>[-<N>][-<tag>]。番号は DB のロックの中で決めるので、同時に受けても重ならない
- 状態: open・doing・done・dropped（promoted は予約。今の命令では付かない）

既定では切ってある（.ai-plc/config.yaml の quick.enabled: true で使う）。切ってあるときは、何も読み書きせずに
案内を 1 行出して 0 で終わる。入口は plc_query.py の `quick <サブコマンド>`。ここは DB の接続を受け取って
処理するだけで、DB の場所（aiplc_paths）と DB_NOT_MAIN の確かめは plc_query.py が行う。git には書かない。
表は `plc_query.py quick init --yes` で作る（init_db.py は作らない）。表が無いときの書き込みは
QUICK_TABLE_MISSING で止まり、ファイルも作らない。

書き込みの順番:
- add はファイルを作ってから INSERT と COMMIT をする。その間に強制終了するとファイルだけが残る。
  `quick check` の NOT_IN_DB で見つけられる。
- done・drop・update はファイルを書いてから COMMIT する。その間に強制終了するとファイルと DB が
  食い違うことがある。`quick check` の MISMATCH で見つけられる。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

STATUSES = ("open", "doing", "done", "promoted", "dropped")
ACTIVE = ("open", "doing")
CLOSED = ("done", "promoted", "dropped")
HEADINGS = ("## 頼まれたこと", "## 文脈", "## 結果 / 次にやること")
CONTEXT_BLANK = "- （3〜5 行まで。調べた場所・前提・関わる人）"  # 受けたときのひな形
CONTEXT_NONE = "- （記入なし）"  # ひな形のまま終えたとき
CONFIG_REL = Path(".ai-plc") / "config.yaml"
DEFAULTS = {"enabled": False, "flow_root": "Flow", "dir": "quick", "default_status": "doing",
            "commit": False}  # commit は quick_catch.py だけが見る
PREFIX = "Q"
WRITE_SUBCOMMANDS = ("add", "done", "drop", "update")

QUICK_DDL = """
CREATE TABLE IF NOT EXISTS quick_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    quick_id      TEXT NOT NULL UNIQUE,          -- Q-MMDD[-N][-tag]
    title         TEXT NOT NULL,
    agent         TEXT NOT NULL,                 -- 受けたエージェント（表示名）
    agent_id      TEXT,
    requested_by  TEXT,
    via           TEXT,                          -- 伝えたエージェント
    status        TEXT NOT NULL DEFAULT 'open'
                  CHECK(status IN ('open','doing','done','promoted','dropped')),
    due           TEXT CHECK(due IS NULL OR due GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    file_path     TEXT NOT NULL,                 -- 本文の今の場所（リポジトリ相対: Flow/...）
    branch        TEXT,                          -- ファイルを書いたときのブランチ
    related_scope TEXT,                          -- 関わる Layer（soft reference）
    result        TEXT,                          -- 終えたときの 1 行
    promoted_to   TEXT,                          -- 予約（上げた先の scope_id）
    origin_path   TEXT,                          -- 受けたときの file_path（変えない）
    moved_at      TEXT,                          -- 予約（Layer に移した時刻）
    requested_at  TEXT NOT NULL,                 -- 頼まれた時刻（ISO 8601・時刻帯つき）
    closed_at     TEXT,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_quick_status_due ON quick_items(status, due);
CREATE INDEX IF NOT EXISTS idx_quick_agent_status ON quick_items(agent, status);
"""

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_FM_LINE = re.compile(r"^([A-Za-z_]+):\s?(.*)$")


class QuickError(Exception):
    """止まるとき（何も書かない）。code・message・exit_code を持つ"""

    def __init__(self, code, message, exit_code=2):
        super().__init__(message)
        self.code, self.message, self.exit_code = code, message, exit_code


# ---------------------------------------------------------------- 設定

def load_config(root):
    """<root>/.ai-plc/config.yaml のトップレベル quick。無ければ既定（enabled: False）。
    書いてあるのに読めない・形が違うときは、理由を problem に入れて返す（黙って切ったことにしない）"""
    path = Path(root) / CONFIG_REL
    if not path.is_file():
        return normalize_config({})
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return dict(DEFAULTS, problem="%s を読めません（%s）" % (path, type(exc).__name__))
    if not re.search(r"^[\"']?quick[\"']?\s*:", text, re.M):  # 使っていない人には、ほかの所の誤りを知らせない
        return normalize_config({})
    try:
        import yaml
    except ImportError:
        return dict(DEFAULTS, problem="設定を読むのに PyYAML が要ります（pip install pyyaml）")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return dict(DEFAULTS, problem="%s が YAML として読めません（%s）" % (path, type(exc).__name__))
    return normalize_config(data.get("quick") if isinstance(data, dict) else None)


def normalize_config(raw):
    cfg = dict(DEFAULTS, problem=None)
    if raw is None:
        return cfg
    if not isinstance(raw, dict):
        cfg["problem"] = "quick は mapping で書いてください"
        return cfg
    cfg.update({k: v for k, v in raw.items() if k in DEFAULTS and v is not None})
    problems = ["quick.%s は true か false で書いてください（%r）" % (k, cfg[k])
                for k in ("enabled", "commit") if not isinstance(cfg[k], bool)]
    if cfg["default_status"] not in ACTIVE:
        problems.append("quick.default_status は open か doing（%r）" % (cfg["default_status"],))
    for key in ("flow_root", "dir"):
        parts = str(cfg[key]).strip("/").split("/")
        if str(cfg[key]).startswith(("/", "~")) or any(p in ("", ".", "..", ".git") for p in parts):
            problems.append("quick.%s はリポジトリの中の相対パスで書いてください（%r）" % (key, cfg[key]))
        cfg[key] = "/".join(parts)
    if problems:
        cfg.update(enabled=False, commit=False, problem="／".join(problems))
    return cfg


# ---------------------------------------------------------------- 表

def create_table(conn):
    conn.executescript(QUICK_DDL)


def table_exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='quick_items'"
                        ).fetchone() is not None


def existing_quick_ids(conn):
    """採番・tag の重なりの確かめに使う quick の ID（表が無ければ空）"""
    if not table_exists(conn):
        return []
    return [r[0] for r in conn.execute("SELECT quick_id FROM quick_items")]


# ---------------------------------------------------------------- ファイル

def _yaml_scalar(value):
    """JSON の書き方は YAML でもそのまま読める（null・"..."・[...]）"""
    return json.dumps(value, ensure_ascii=False)


def parse_frontmatter(text):
    """(dict, 本文)。--- で始まらなければ ({}, text)"""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    data = {}
    for line in text[4:end].splitlines():
        m = _FM_LINE.match(line)
        if not m:
            continue
        raw = m.group(2).strip()
        for candidate in (raw, raw.split("  #", 1)[0].strip()):  # 手で書いた行の後ろのコメントも許す
            try:
                data[m.group(1)] = json.loads(candidate) if candidate else None
                break
            except ValueError:
                data[m.group(1)] = candidate
    return data, text[end + 5:]


def set_frontmatter(text, updates):
    """frontmatter の key の行を書き換える（無ければ末尾に足す）。値は JSON の書き方"""
    if not text.startswith("---\n") or text.find("\n---\n", 4) < 0:
        raise QuickError("QUICK_FILE_INVALID", "frontmatter（--- で囲んだ先頭）がありません", 2)
    end = text.find("\n---\n", 4)
    lines = text[4:end].split("\n")
    for key, value in updates.items():
        new = "%s: %s" % (key, _yaml_scalar(value))
        for i, line in enumerate(lines):
            if line.startswith(key + ":"):
                lines[i] = new
                break
        else:
            lines.append(new)
    return "---\n" + "\n".join(lines) + text[end:]


def has_heading(text, heading):
    """見出しの行があるか（引用した頼みの言葉の中の同じ文は数えない）"""
    return re.search("^" + re.escape(heading) + r"[ \t]*$", text, re.M)


def append_result(text, line):
    """「結果 / 次にやること」の節の最後に 1 行足す（節が無ければ作る）"""
    heading = HEADINGS[2]
    found = has_heading(text, heading)
    if not found:
        return text.rstrip("\n") + "\n\n" + heading + "\n- " + line + "\n"
    start = found.end()
    nxt = text.find("\n## ", start)
    if nxt < 0:
        return text.rstrip("\n") + "\n- " + line + "\n"
    head, tail = text[:nxt].rstrip("\n"), text[nxt:]
    return head + "\n- " + line + "\n" + tail


def one_line(value):
    return " ".join(value.split())


def label_time(value, tz=None):
    """ISO の時刻を「2026-01-15 08:53 JST」の形にする（読めなければそのまま）"""
    try:
        dt = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return str(value)
    if tz is not None and dt.tzinfo is not None:
        dt = dt.astimezone(tz)
    zone = dt.strftime("%Z") if dt.tzinfo is not None else ""
    return dt.strftime("%Y-%m-%d %H:%M") + (" " + zone if zone else "")


def render(row, words, context=None, tz=None):
    fm = [("quick_id", row["quick_id"]), ("title", row["title"]), ("status", row["status"]),
          ("agent", row["agent"]), ("requested_by", row.get("requested_by")),
          ("requested_at", row["requested_at"]), ("via", row.get("via")),
          ("due", row.get("due")),
          ("related", [row["related_scope"]] if row.get("related_scope") else []),
          ("promoted_to", None)]
    quoted = "\n".join("> " + line if line else ">" for line in (words or "").splitlines()) or ">"
    via = "（%s 経由）" % row["via"] if row.get("via") else ""
    return ("---\n" + "\n".join("%s: %s" % (k, _yaml_scalar(v)) for k, v in fm) + "\n---\n\n"
            "%s\n%s\n— %s%s\n\n" % (HEADINGS[0], quoted, label_time(row["requested_at"], tz), via)
            + "%s\n%s\n\n" % (HEADINGS[1], "- " + context if context else CONTEXT_BLANK)
            + "%s\n- %s 受けた（%s・%s）\n" % (HEADINGS[2], label_time(row["created_label"], tz),
                                           row["status"], row["agent"]))


def flow_rel(cfg, file_path):
    """DB の file_path（Flow/...）から Flow のフォルダの中の相対パスを出す"""
    root = cfg["flow_root"] + "/"
    if not file_path.startswith(root):
        raise QuickError("QUICK_FILE_INVALID", "%s は %s の下ではありません" % (file_path, root), 2)
    return file_path[len(root):]


def inside(flow, rel):
    """Flow の中の場所。途中のリンクで Flow の外に出るなら止まる"""
    path = flow / rel
    if flow not in path.resolve().parents:
        raise QuickError("QUICK_FILE_INVALID", "%s は %s の外を指しています" % (path, flow), 2)
    return path


def git_branch(flow):
    try:
        p = subprocess.run(["git", "-C", str(flow), "rev-parse", "--abbrev-ref", "HEAD"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    name = p.stdout.strip()
    return name if p.returncode == 0 and name and name != "HEAD" else None


# ---------------------------------------------------------------- 引数

def parse_args(args, value_opts, flag_opts=()):
    opts = {k: None for k in value_opts}
    opts.update({k: False for k in flag_opts})
    rest, items = [], iter(args)
    for arg in items:
        if arg.startswith("--") and len(arg) > 2:
            key, eq, value = arg[2:].partition("=")
            key = key.replace("-", "_")
            if key in flag_opts and not eq:
                opts[key] = True
            elif key in value_opts:
                value = value if eq else next(items, None)
                if value is None or not value.strip():
                    raise QuickError("QUICK_USAGE", "--%s needs a value" % key.replace("_", "-"), 2)
                opts[key] = value.strip() if key == "flow" else one_line(value)
            else:
                raise QuickError("QUICK_USAGE", "unknown option %s" % arg, 2)
            continue
        rest.append(arg)
    return opts, rest


def check_due(value):
    if value is None:
        return None
    if not _DATE_RE.fullmatch(value):
        raise QuickError("DUE_INVALID", "--due は YYYY-MM-DD で渡してください: %r" % value, 2)
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise QuickError("DUE_INVALID", "--due の日付がありません: %r" % value, 2)
    return value


def check_requested_at(value):
    try:
        text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value  # 3.9 は末尾 Z を読めない
        if "Z" in text.upper():  # 残った Z（ZZ など）は 3.9 が読めてしまうので、どちらでも止める
            raise ValueError(value)
        dt = datetime.datetime.fromisoformat(text)
    except (TypeError, ValueError, AttributeError):
        raise QuickError("REQUESTED_AT_INVALID",
                         "--requested-at は ISO 8601（例 2026-01-15T08:53:00+09:00）: %r" % value, 2)
    if dt.tzinfo is None:
        raise QuickError("REQUESTED_AT_INVALID", "--requested-at に時刻帯（+09:00 など）を付けてください", 2)
    return dt.isoformat()


def resolve_flow(ctx, value, create=False):
    """--flow（無ければ <リポジトリ>/<flow_root>）を確かめる。既定の場所は、受けるとき（create）だけ作ってよい"""
    default = Path(ctx.root) / ctx.cfg["flow_root"]
    flow = (Path(os.path.expanduser(value)) if value else default).resolve()
    if not flow.is_dir() and (value or not create or flow.exists()):
        raise QuickError("QUICK_FLOW_INVALID", "%s はフォルダではありません" % (value or default), 2)
    return flow


# ---------------------------------------------------------------- コマンド

USAGE = """Usage: plc_query.py quick <subcommand>
  init [--yes]                                   表と index を作る（--yes 無しは DDL を出すだけ）
  add --agent <名> [--tag <短い名前>] [--context "<文脈の 1 行>"] [--requested-by <人>]
      [--requested-at <ISO>] [--via <名>] [--due YYYY-MM-DD] [--related <scope_id>]
      [--status open|doing] [--date YYYY-MM-DD] [--json] --words-stdin "<題名>" <<'QUICK_END'
  <頼まれた言葉をそのまま。何行でもよい>
  QUICK_END                                      受けたときの 1 回（最後の QUICK_END は行の頭に書く）
      --words-stdin の代わりに、言葉を "<題名>" の次の引数で渡すこともできる（言葉の中の記号をシェルが動かすので、手では使わない）
  done <ID> --as <名> --result "<1 行>"           終えたときの 1 回
  drop <ID> --as <名> --reason "<1 行>"           やめたとき
  update <ID> --as <名> [--status open|doing] [--due <日付> | --no-due] [--agent <新しい持ち主>]
  list [--status open,doing|all] [--agent <名>] [--due-by <日付>] [--date <受けた日>] [--json]
  show <ID | tag>
  check [--rebuild-plan]                          DB とファイルの食い違い（読むだけ。あれば exit 10）
ファイルの場所は quick.flow_root（既定 Flow）。別の作業フォルダの Flow を使うときは、add・done・drop・update・show・check に --flow <フォルダ> を付ける"""


class Context:
    """plc_query.py から渡すもの（DB の接続・設定・時刻・表示）"""

    def __init__(self, conn, scope_ids, cfg, root, now, print_table=None, db_path=None, out=print,
                 err=print):
        self.conn, self.scope_ids, self.cfg, self.root, self.now = conn, scope_ids, cfg, root, now
        self.print_table, self.db_path, self.out, self.err = print_table, db_path, out, err

    def today(self):
        return self.now().date()

    @property
    def tz(self):
        return self.now().tzinfo

    def now_iso(self):
        return self.now().replace(microsecond=0).isoformat()


def is_write(args):
    """plc_query.py の DB_NOT_MAIN の確かめに使う（書くサブコマンドか）"""
    if not args:
        return False
    return args[0] in WRITE_SUBCOMMANDS or (args[0] == "init" and "--yes" in args[1:])


def unavailable(args, cfg, out=print):
    """DB を開く前に終えられるもの（使い方・切ってある・設定の誤り）。続けてよければ None"""
    if not args or args[0] in ("-h", "--help", "help"):
        out(USAGE)
        return 0
    if cfg.get("problem"):
        raise QuickError("QUICK_CONFIG_INVALID", cfg["problem"], 2)
    if not cfg.get("enabled"):
        out("[SKIP] quick は切ってあります（何も読み書きしていません）。使うときは .ai-plc/config.yaml に "
            "quick: {enabled: true} を書き、`plc_query.py quick init --yes` を 1 回実行します")
        return 0
    return None


def run(ctx, args):
    """quick のサブコマンド。止まるときは QuickError を投げる（plc_query.py が [BLOCKED] で出す）"""
    code = unavailable(args, ctx.cfg, ctx.out)
    if code is not None:
        return code
    sub, rest = args[0], args[1:]
    handler = {"init": cmd_init, "add": cmd_add, "done": cmd_done, "drop": cmd_drop,
               "update": cmd_update, "list": cmd_list, "show": cmd_show,
               "check": cmd_check}.get(sub)
    if handler is None:
        raise QuickError("QUICK_USAGE", "unknown subcommand %r\n%s" % (sub, USAGE), 2)
    return handler(ctx, rest)


def _require_table(conn):
    if not table_exists(conn):
        raise QuickError("QUICK_TABLE_MISSING",
                         "quick_items の表がありません。`plc_query.py quick init --yes` で作ります", 2)


def cmd_init(ctx, args):
    if table_exists(ctx.conn):
        ctx.out("[OK] quick_items は既にあります（何も変えていません）")
        return 0
    if "--yes" not in args:
        ctx.out(QUICK_DDL.strip())
        ctx.out("[DRY-RUN] 上の表と index を作ります。作るなら --yes を付けて実行してください")
        return 0
    create_table(ctx.conn)
    ctx.conn.commit()
    ctx.out("[OK] quick_items を作りました（%s）" % ctx.db_path)
    return 0


def _all_ids(conn):
    """tag が案件の ID と重ならないよう、projects の ID も合わせて見る"""
    return [r[0] for r in conn.execute("SELECT scope_id FROM projects")] + existing_quick_ids(conn)


def _missing_parents(path):
    missing, cur = [], path.parent
    while not cur.exists():
        missing.append(cur)
        cur = cur.parent
    return missing


def cmd_add(ctx, args):
    sid = ctx.scope_ids
    opts, rest = parse_args(args, ("flow", "agent", "agent_id", "tag", "context", "requested_by",
                                   "requested_at", "via", "due", "related", "status",
                                   "date"), ("json", "words_stdin"))
    if opts["words_stdin"]:
        if len(rest) != 1:
            raise QuickError("QUICK_USAGE", "--words-stdin のときは、引数は題名だけにします（言葉は標準入力で渡す）\n" + USAGE, 2)
        try:
            rest.append(sys.stdin.read())
        except UnicodeDecodeError:
            raise QuickError("QUICK_USAGE", "標準入力の言葉を UTF-8 として読めません", 2)
    if len(rest) < 2 or not rest[0].strip() or not rest[1].strip() or not opts["agent"]:
        raise QuickError("QUICK_USAGE", "add には --agent と「題名」「頼まれた言葉」が要ります\n" + USAGE, 2)
    title, words = one_line(rest[0]), rest[1].strip()
    status = opts["status"] or ctx.cfg["default_status"]
    if status not in ACTIVE:
        raise QuickError("QUICK_BAD_STATUS", "add の --status は open か doing: %r" % status, 2)
    due = check_due(opts["due"])
    requested_at = (check_requested_at(opts["requested_at"]) if opts["requested_at"]
                    else ctx.now_iso())
    try:
        day = datetime.date.fromisoformat(opts["date"]) if opts["date"] else ctx.today()
    except ValueError:
        raise QuickError("DATE_INVALID", "--date %r is not YYYY-MM-DD" % opts["date"], 2)
    flow = resolve_flow(ctx, opts["flow"], create=True)
    try:
        tag = sid.validate_tag(opts["tag"]) if opts["tag"] else None
    except sid.TagError as exc:
        raise QuickError("TAG_INVALID", str(exc), 2)
    branch = git_branch(flow)
    conn = ctx.conn
    created_file, created_dirs = None, []
    conn.execute("BEGIN IMMEDIATE")  # ここから COMMIT までが番号を決めるロック
    try:
        _require_table(conn)
        existing = _all_ids(conn)
        mmdd = "%02d%02d" % (day.month, day.day)
        if tag:
            tag = sid.dedupe_tag(tag, sid.used_tags(existing, mmdd))
        quick_id, number = sid.allocate(existing, PREFIX, mmdd, tag)
        rel = "%04d%02d/%s/%s/%s.md" % (day.year, day.month, day.isoformat(), ctx.cfg["dir"],
                                        quick_id)
        file_path = "%s/%s" % (ctx.cfg["flow_root"], rel)
        path = inside(flow, rel)
        row = {"quick_id": quick_id, "title": title, "agent": opts["agent"],
               "agent_id": opts["agent_id"], "requested_by": opts["requested_by"],
               "via": opts["via"], "status": status, "due": due, "file_path": file_path,
               "branch": branch, "related_scope": opts["related"], "origin_path": file_path,
               "requested_at": requested_at, "created_label": ctx.now_iso()}
        text = render(row, words, opts["context"], ctx.tz)
        created_dirs = _missing_parents(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(text)
        except FileExistsError:
            raise QuickError("QUICK_FILE_EXISTS", "%s が既にあります（上書きしません）" % path, 2)
        created_file = path
        conn.execute("""
            INSERT INTO quick_items (quick_id, title, agent, agent_id, requested_by, via, status,
                                     due, file_path, branch, related_scope, origin_path,
                                     requested_at)
            VALUES (:quick_id, :title, :agent, :agent_id, :requested_by, :via, :status, :due,
                    :file_path, :branch, :related_scope, :origin_path, :requested_at)
        """, row)
        conn.commit()
    except BaseException as exc:
        if conn.in_transaction:
            conn.rollback()
        if created_file is not None and created_file.exists():
            created_file.unlink()
        for folder in created_dirs:  # 作ったフォルダも、空なら消す（何も残さない）
            try:
                folder.rmdir()
            except OSError:
                pass
        if isinstance(exc, sid.TagExhausted):
            raise QuickError("TAG_EXHAUSTED", str(exc), 2)
        if isinstance(exc, sqlite3.IntegrityError):
            raise QuickError("LOCAL_CONSTRAINT_VIOLATION", str(exc), 2)
        if isinstance(exc, sqlite3.Error):
            raise QuickError("LOCAL_SCHEMA_ERROR", str(exc), 3)
        raise
    announce = ctx.err if opts["json"] else ctx.out
    announce("[ID] %s で受けます" % quick_id)
    announce("[OK] Quick added: %s - %s（%s・%s）" % (quick_id, title, status, opts["agent"]))
    announce("  file: %s" % path)
    if not opts["context"]:
        announce("  次: ファイルの「文脈」に、調べた場所・前提・関わる人を 3〜5 行までで書く")
    if opts["json"]:
        ctx.out(json.dumps({"quick_id": quick_id, "tag": tag, "n": number,
                            "status": status, "file": str(path), "file_path": file_path,
                            "branch": branch, "db": ctx.db_path}, ensure_ascii=False))
    return 0


def _find(ctx, ident):
    sid, conn = ctx.scope_ids, ctx.conn
    ident = (ident or "").strip()
    parsed = sid.parse(ident)
    if parsed and (parsed["prefix"] != PREFIX or parsed["subs"]):
        raise QuickError("QUICK_ID_INVALID", "%s は quick の ID ではありません（Q-MMDD[-N][-tag]）" % ident, 2)
    rows = conn.execute("SELECT * FROM quick_items WHERE quick_id=?", (ident,)).fetchall()
    if not rows:
        rows = [r for r in conn.execute("SELECT * FROM quick_items").fetchall()
                if sid.matches_short(r["quick_id"], ident)]
        active = [r for r in rows if r["status"] in ACTIVE]
        rows = active or rows
    if not rows:
        raise QuickError("QUICK_NOT_FOUND", "%s: 当たる quick がありません" % ident, 2)
    if len(rows) > 1:
        raise QuickError("QUICK_AMBIGUOUS", "%s: 候補が %d 件（%s）。正式な ID を使ってください"
                         % (ident, len(rows), ", ".join(r["quick_id"] for r in rows)), 2)
    return dict(rows[0])


def _file_in(ctx, flow, row):
    path = inside(flow, flow_rel(ctx.cfg, row["file_path"]))
    if not path.is_file():
        hint = (" ファイルはブランチ %s で書かれました（取り込むか、書いた作業フォルダの Flow を --flow で渡す）"
                % row["branch"] if row.get("branch") else "")
        raise QuickError("QUICK_FILE_NOT_FOUND", "%s が %s にありません。%s"
                         % (row["file_path"], flow, hint), 2)
    return path


def _change(ctx, args, value_opts, flag_opts, build):
    """done・drop・update の共通: 確かめる → ファイル → DB を 1 つのロックの中で（失敗したら戻す）"""
    opts, rest = parse_args(args, ("flow", "as") + value_opts, flag_opts)
    if len(rest) != 1 or not opts["as"]:
        raise QuickError("QUICK_USAGE", "<ID> と --as <自分の名前> が要ります\n" + USAGE, 2)
    flow = resolve_flow(ctx, opts["flow"])
    conn = ctx.conn
    written = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        _require_table(conn)
        row = _find(ctx, rest[0])
        if row["agent"].strip() != opts["as"].strip():
            raise QuickError("QUICK_NOT_OWNER", "%s の持ち主は %s です（%s の行は書き換えません。渡すときは"
                             "持ち主が update --agent をする）" % (row["quick_id"], row["agent"], opts["as"]), 2)
        db_updates, fm_updates, line = build(row, opts)
        path = _file_in(ctx, flow, row)
        original = path.read_text(encoding="utf-8")
        text = append_result(set_frontmatter(original, fm_updates), line)
        if db_updates.get("status") in CLOSED:  # ひな形のまま終えたら、書かれなかったと分かる形にする
            text = re.sub("^" + re.escape(CONTEXT_BLANK) + "$", CONTEXT_NONE, text, count=1, flags=re.M)
        sets = ", ".join("%s=:%s" % (k, k) for k in db_updates)
        params = dict(db_updates, id=row["id"])
        conn.execute("UPDATE quick_items SET %s, updated_at=strftime('%%Y-%%m-%%dT%%H:%%M:%%SZ','now') "
                     "WHERE id=:id" % sets, params)
        written = (path, original)
        path.write_text(text, encoding="utf-8")
        conn.commit()
    except BaseException as exc:
        if conn.in_transaction:
            conn.rollback()
        if written is not None:
            written[0].write_text(written[1], encoding="utf-8")
        if isinstance(exc, sqlite3.Error):
            raise QuickError("LOCAL_SCHEMA_ERROR", str(exc), 3)
        raise
    return row, db_updates, path


def cmd_done(ctx, args):
    def build(row, opts):
        if row["status"] not in ACTIVE:
            raise QuickError("QUICK_BAD_STATUS", "%s は %s です（done にできるのは open・doing だけ）"
                             % (row["quick_id"], row["status"]), 2)
        if not opts["result"]:
            raise QuickError("QUICK_USAGE", "--result \"<1 行の結果>\" が要ります", 2)
        now, note = ctx.now_iso(), opts["result"]
        return ({"status": "done", "closed_at": now, "result": note}, {"status": "done"},
                "%s done: %s" % (label_time(now, ctx.tz), note))
    row, _u, path = _change(ctx, args, ("result",), (), build)
    ctx.out("[OK] Quick done: %s（%s → done）\n  file: %s" % (row["quick_id"], row["status"], path))
    return 0


def cmd_drop(ctx, args):
    def build(row, opts):
        if row["status"] not in ACTIVE:
            raise QuickError("QUICK_BAD_STATUS", "%s は %s です（drop できるのは open・doing だけ）"
                             % (row["quick_id"], row["status"]), 2)
        if not opts["reason"]:
            raise QuickError("QUICK_USAGE", "--reason \"<やめる理由>\" が要ります", 2)
        now, note = ctx.now_iso(), opts["reason"]
        return ({"status": "dropped", "closed_at": now, "result": note},
                {"status": "dropped"}, "%s dropped: %s" % (label_time(now, ctx.tz), note))
    row, _u, path = _change(ctx, args, ("reason",), (), build)
    ctx.out("[OK] Quick dropped: %s（%s → dropped）\n  file: %s" % (row["quick_id"], row["status"], path))
    return 0


def cmd_update(ctx, args):
    def build(row, opts):
        if row["status"] not in ACTIVE:
            raise QuickError("QUICK_BAD_STATUS", "%s は %s で終わっています（新しい quick を作り、--related に"
                             "元の ID を書く）" % (row["quick_id"], row["status"]), 2)
        if opts["due"] and opts["no_due"]:
            raise QuickError("QUICK_USAGE", "--due と --no-due は一緒に使えません", 2)
        db, fm, notes = {}, {}, []
        if opts["status"]:
            if opts["status"] not in ACTIVE:
                raise QuickError("QUICK_BAD_STATUS", "update の --status は open か doing（終えるのは done・drop）", 2)
            if opts["status"] != row["status"]:
                db["status"] = fm["status"] = opts["status"]
                notes.append("status %s→%s" % (row["status"], opts["status"]))
        if opts["due"] or opts["no_due"]:
            due = None if opts["no_due"] else check_due(opts["due"])
            if due != row["due"]:
                db["due"] = fm["due"] = due
                notes.append("due %s→%s" % (row["due"] or "-", due or "-"))
        if opts["agent"] and opts["agent"] != row["agent"]:
            db["agent"] = fm["agent"] = opts["agent"]
            notes.append("agent %s→%s" % (row["agent"], opts["agent"]))
        if not db:
            raise QuickError("QUICK_USAGE", "変えるもの（--status・--due・--no-due・--agent）がありません", 2)
        return db, fm, "%s update: %s" % (label_time(ctx.now_iso(), ctx.tz), "、".join(notes))
    row, updates, path = _change(ctx, args, ("status", "due", "agent"), ("no_due",), build)
    ctx.out("[OK] Quick updated: %s（%s）\n  file: %s" % (
        row["quick_id"], ", ".join("%s=%s" % kv for kv in updates.items()), path))
    return 0


def _overdue(row, today):
    return row["status"] in ACTIVE and bool(row["due"]) and row["due"] < today


def cmd_list(ctx, args):
    opts, rest = parse_args(args, ("status", "agent", "due_by", "date"), ("json",))
    if rest:
        raise QuickError("QUICK_USAGE", "list は位置引数を取りません\n" + USAGE, 2)
    _require_table(ctx.conn)
    raw = opts["status"] or "open,doing"
    statuses = STATUSES if raw == "all" else tuple(s.strip() for s in raw.split(",") if s.strip())
    bad = [s for s in statuses if s not in STATUSES]
    if bad or not statuses:
        raise QuickError("QUICK_BAD_STATUS", "知らない状態: %s（%s か all）" % (bad, "・".join(STATUSES)), 2)
    due_by = check_due(opts["due_by"])
    if opts["date"]:
        try:
            datetime.date.fromisoformat(opts["date"])
        except ValueError:
            raise QuickError("DATE_INVALID", "--date %r is not YYYY-MM-DD" % opts["date"], 2)
    sql = "SELECT * FROM quick_items WHERE status IN (%s)" % ",".join("?" * len(statuses))
    params = list(statuses)
    if opts["agent"]:
        sql += " AND agent=?"
        params.append(opts["agent"])
    if due_by:
        sql += " AND due IS NOT NULL AND due<=?"
        params.append(due_by)
    if opts["date"]:
        sql += " AND COALESCE(origin_path, file_path) LIKE ?"
        params.append("%/" + opts["date"] + "/%")
    rows = [dict(r) for r in ctx.conn.execute(sql, params).fetchall()]
    rows.sort(key=lambda r: (r["due"] is None, r["due"] or "", ctx.scope_ids.sort_key(r["quick_id"])))
    today = ctx.today().isoformat()
    for r in rows:
        r["overdue"] = _overdue(r, today)
    if opts["json"]:
        ctx.out(json.dumps(rows, ensure_ascii=False))
        return 0
    shown = [{"quick_id": r["quick_id"], "status": r["status"], "agent": r["agent"],
              "due": (r["due"] or "") + ("（期限切れ）" if r["overdue"] else ""),
              "title": r["title"], "file_path": r["file_path"]} for r in rows]
    ctx.print_table(shown, ("quick_id", "status", "agent", "due", "title", "file_path"))
    return 0


def cmd_show(ctx, args):
    opts, rest = parse_args(args, ("flow",))
    if len(rest) != 1:
        raise QuickError("QUICK_USAGE", "show <ID | tag> [--flow <フォルダ>]", 2)
    _require_table(ctx.conn)
    row = _find(ctx, rest[0])
    for key in ("quick_id", "title", "status", "agent", "requested_by", "via", "requested_at",
                "due", "related_scope", "file_path", "origin_path", "branch", "result",
                "promoted_to", "closed_at"):
        ctx.out("%-13s %s" % (key + ":", "" if row.get(key) is None else row[key]))
    rel = flow_rel(ctx.cfg, row["file_path"])
    base = Path(os.path.expanduser(opts["flow"])) if opts["flow"] else Path(ctx.root) / ctx.cfg["flow_root"]
    path = inside(base.resolve(), rel)
    if path.is_file():
        ctx.out("--- %s ---" % path)
        ctx.out("\n".join(path.read_text(encoding="utf-8").splitlines()[:60]))
        return 0
    ctx.out("[INFO] %s はありません" % path)
    if row.get("branch"):
        ctx.out("書かれたブランチから読むには: git -C <Flow> show %s:./%s" % (row["branch"], rel))
    return 0


def cmd_check(ctx, args):
    opts, rest = parse_args(args, ("flow",), ("rebuild_plan",))
    if rest:
        raise QuickError("QUICK_USAGE", "check [--flow <フォルダ>] [--rebuild-plan]", 2)
    _require_table(ctx.conn)
    flow = resolve_flow(ctx, opts["flow"], create=True)
    rows = [dict(r) for r in ctx.conn.execute("SELECT * FROM quick_items ORDER BY id")]
    today = ctx.today().isoformat()
    findings = []
    for r in rows:
        if _overdue(r, today):
            findings.append((r["quick_id"], "OVERDUE", "期限 %s を過ぎた %s" % (r["due"], r["status"])))
        try:
            path = inside(flow, flow_rel(ctx.cfg, r["file_path"]))
        except QuickError as exc:
            findings.append((r["quick_id"], exc.code, exc.message))
            continue
        if not path.is_file():
            findings.append((r["quick_id"], "FILE_MISSING", "%s がこの Flow にありません（branch=%s）"
                             % (r["file_path"], r["branch"] or "-")))
            continue
        text = path.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(text)
        for key in ("quick_id", "status", "due", "agent"):
            if fm.get(key) != r[key]:
                findings.append((r["quick_id"], "MISMATCH", "%s: ファイル %r / DB %r" % (key, fm.get(key), r[key])))
        missing = [h for h in HEADINGS if not has_heading(body, h)]
        if missing:
            findings.append((r["quick_id"], "HEADING_MISSING", "見出しが無い: %s" % "・".join(missing)))
    plans = []
    known = {r["quick_id"] for r in rows}
    for path in sorted(flow.glob("[0-9]" * 6 + "/????-??-??/" + ctx.cfg["dir"] + "/*.md")):
        if path.stem in known:
            continue
        fm, _body = parse_frontmatter(path.read_text(encoding="utf-8"))
        findings.append((path.stem, "NOT_IN_DB", "%s に DB の行がありません" % path))
        plans.append(dict(fm, file_path="%s/%s" % (ctx.cfg["flow_root"], path.relative_to(flow).as_posix())))
    for qid, code, message in findings:
        ctx.out("[%s] %s: %s" % (code, qid, message))
    if opts["rebuild_plan"]:
        for plan in plans:
            ctx.out("[PLAN] " + json.dumps(plan, ensure_ascii=False))
        if plans:
            ctx.out("[PLAN] 上の行は案です。DB には書いていません")
    if not findings:
        ctx.out("[OK] 食い違いはありません（%d 件）" % len(rows))
        return 0
    return 10


def dashboard_line(conn, cfg, today):
    if not cfg.get("enabled"):
        return None
    if not table_exists(conn):
        return "Quick: 表がありません（quick init）"
    counts = {s: 0 for s in STATUSES}
    for status, n in conn.execute("SELECT status, COUNT(*) FROM quick_items GROUP BY status"):
        counts[status] = n
    overdue = conn.execute("SELECT COUNT(*) FROM quick_items WHERE status IN ('open','doing') "
                           "AND due IS NOT NULL AND due < ?", (today.isoformat(),)).fetchone()[0]
    return "Quick: %d open / %d doing（期限切れ %d）（一覧: quick list）" % (
        counts["open"], counts["doing"], overdue)
