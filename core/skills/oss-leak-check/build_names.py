#!/usr/bin/env python3
"""Build the private name list used by leak_check.py.

Reads the local project registry and the working folders (read-only) and writes
a list of names that must not appear in a public repository. The list is written
OUTSIDE any git repository (see names_dir()). Nothing in this file may contain a
real name: every real name comes from the machine it runs on.
"""
import argparse
import importlib.util
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

ENV_DIR = "OSS_LEAK_CHECK_NAMES_DIR"
DEFAULT_DIR = "~/.local/share/aiplc/oss-leak-check"
REGISTRY_ERROR = "# registry_error: "  # a line of names_auto.txt; leak_check.py refuses to pass while it is there
MIN_LEN = 4
KINDS = ("name", "slug", "scope", "id", "datefolder", "notion_id")


def names_dir(arg=None):
    return Path(os.path.expanduser(arg or os.environ.get(ENV_DIR) or DEFAULT_DIR))


def in_git(path):
    """True when the path is inside a git repository or worktree (the path itself may not exist yet)."""
    path = Path(path).resolve()
    return any((parent / ".git").exists() for parent in [path] + list(path.parents))


def norm_slug(s):
    """lower-case, separators (_ space) -> '-'. Returns '' when not an ASCII slug."""
    s = re.sub(r"[_\s]+", "-", s.strip().lower())
    return s if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", s) else ""


def classify(value, allow, origin):
    """-> (kind, normalized) or (None, reason)"""
    v = value.strip()
    if not v:
        return None, "empty"
    slug = norm_slug(v)
    if slug:
        if slug in allow:
            return None, "allowlisted"
        if len(slug) < MIN_LEN:
            return None, "shorter than %d" % MIN_LEN
        if "-" not in slug and origin != "manual":
            return None, "single word (add it to names_manual.txt if it matters)"
        return "slug", slug
    low = v.lower()
    if low in allow:
        return None, "allowlisted"
    if len(low) < MIN_LEN:
        return None, "shorter than %d" % MIN_LEN
    return "name", low


def read_allow(path):
    out = set()
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                out.add(line.lower())
                s = norm_slug(line)
                if s:
                    out.add(s)
    return out


def find_db(root):
    """-> (path, True when the user named it). The place follows aiplc_paths.py (AIPLC_DB, .ai-plc/config.yaml) when it is there."""
    skills = Path(__file__).resolve().parents[1]
    for d in (skills.parent / "db", root / ".claude" / "db", root / ".cursor" / "db"):
        if (d / "aiplc_paths.py").is_file():
            spec = importlib.util.spec_from_file_location("aiplc_paths_for_leak_check", d / "aiplc_paths.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            r = mod.resolve_db(root)
            if r.source in ("env", "config") or Path(r.path).is_file():
                return Path(r.path), r.source in ("env", "config")
            break
    places = [root / d / "db" / "ai_plc.db" for d in (".claude", ".cursor")]
    # no database: name the place of the environment that is installed
    return next((p for p in places if p.is_file()), None) or next((p for p in places if p.parent.is_dir()), places[0]), False


def registry_rows(db):
    """-> (names, scopes, ids, notion ids, number of projects, problems).

    Reads the columns that exist: a new registry has no identity columns, and the program tables are optional.
    Anything that keeps the names from being read is a problem, never an empty result."""
    names, scopes, ids, notion, problems = [], [], [], [], []
    n_projects = 0

    def table(con, name, needed, optional, required):
        """-> [{column: value}]"""
        have = {r[1] for r in con.execute("PRAGMA table_info(%s)" % name)}
        if not have:
            if required:
                problems.append("no %s table" % name)
            return []
        missing = [c for c in needed if c not in have]
        if missing:
            problems.append("%s has no column %s" % (name, ", ".join(missing)))
        cols = [c for c in needed + optional if c in have]
        return [dict(zip(cols, r)) for r in con.execute("select %s from %s" % (", ".join(cols), name))] if cols else []

    con = None
    try:
        con = sqlite3.connect(str(db))
        rows = table(con, "projects", ("scope_id", "name"), ("sync_uid", "workspace_id", "notion_page_id"), True)
        n_projects = len(rows)
        for r in rows:
            names.append(r.get("name"))
            scopes.append(r.get("scope_id"))
            ids += [r.get("sync_uid"), r.get("workspace_id")]
            notion.append(r.get("notion_page_id"))
        for r in table(con, "business_projects", ("display_name",), ("business_uid",), False):
            names.append(r.get("display_name"))
            ids.append(r.get("business_uid"))
        for r in table(con, "programs", ("display_name",), ("program_uid", "definition_key"), False):
            names.append(r.get("display_name"))
            ids.append(r.get("program_uid"))
            if ":" in (r.get("definition_key") or ""):
                names.append(r["definition_key"].split(":", 1)[1])
    except sqlite3.Error as e:
        problems.append(str(e))
    finally:
        if con is not None:
            con.close()
    keep = lambda xs: [str(x) for x in xs if x]  # noqa: E731
    return keep(names), keep(scopes), keep(ids), keep(notion), n_projects, problems


def flow_folders(flow):
    """-> [(month/date, layer folder name)]"""
    out = []
    if not flow.is_dir():
        return out
    for month in sorted(flow.iterdir()):
        if not (month.is_dir() and re.fullmatch(r"\d{6}", month.name)):
            continue
        for day in sorted(month.iterdir()):
            if not (day.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day.name)):
                continue
            for layer in sorted(day.iterdir()):
                if layer.is_dir() and not layer.name.startswith((".", "_")):
                    out.append((month.name + "/" + day.name, layer.name))
    return out


def build(root, db, out_dir, allow_file, db_named=False):
    """db_named: the user said where the registry is, so a missing file is an error."""
    allow = read_allow(allow_file)
    entries, skipped = {}, []

    def add(value, origin):
        kind, v = classify(value, allow, origin)
        if kind is None:
            skipped.append((origin, value.strip(), v))
        else:
            entries.setdefault((kind, v), origin)

    n_projects, reg_error, reg_note = 0, None, None
    reg_found = db.is_file()
    if not reg_found:
        reg_note = "registry not found: %s (give --db if it is somewhere else)" % db
        if db_named:
            reg_error = "registry not found at the given place"
    else:
        names, scopes, ids, notion, n_projects, problems = registry_rows(db)
        reg_error = "; ".join(problems).replace("\n", " ") or None
        for n in names:
            add(n, "registry")
        for s in scopes:
            if re.match(r"^[LS]-\d{4}", s):
                entries.setdefault(("scope", s.lower()), "registry")
        for i in ids:
            entries.setdefault(("id", i.lower()), "registry")
        for p in notion:
            h = re.sub(r"[^0-9a-f]", "", p.lower())
            if len(h) == 32:
                entries.setdefault(("notion_id", h), "registry")
    folders = flow_folders(root / "Flow")
    for date, name in folders:
        add(name, "flow")
        entries.setdefault(("datefolder", date + "/" + name.lower()), "flow")
    stock = root / "Stock" / "programs"
    n_stock = 0
    if stock.is_dir():
        for p in sorted(stock.iterdir()):
            if p.is_dir() and not p.name.startswith((".", "_")):
                n_stock += 1
                kind, v = classify(p.name, allow, "manual")  # program folders are often one word
                if kind:
                    entries.setdefault((kind, v), "stock")
    n_extra = 0
    redact = root / ".claude" / "db" / "jev_redact_extra.txt"  # an existing private word list kept outside git
    if redact.is_file():
        for line in redact.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                kind, v = classify(line, allow, "manual")
                if kind:
                    n_extra += 1
                    entries.setdefault((kind, v), "redact")
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    auto = out_dir / "names_auto.txt"
    lines = ["# generated by build_names.py - do not edit, do not copy into any repository"]
    if reg_error:
        lines.append(REGISTRY_ERROR + reg_error)
    lines += ["%s\t%s" % k for k in sorted(entries)]
    _write_private(auto, "\n".join(lines) + "\n")
    _write_private(
        out_dir / "names_skipped.txt",
        "".join("%s\t%s\t%s\n" % s for s in sorted(set(skipped))),
    )
    manual = out_dir / "names_manual.txt"
    if not manual.exists():
        _write_private(
            manual,
            "# one name per line (customers, people, internal product or organisation names,\n"
            "# single words that the automatic list skips). Lines starting with # are ignored.\n",
        )
    counts = {k: 0 for k in KINDS}
    for kind, _ in entries:
        counts[kind] += 1
    return {
        "dir": str(out_dir),
        "registry_read": reg_found and not reg_error,
        "registry_projects": n_projects,
        "registry_error": reg_error,
        "registry_note": reg_note,
        "flow_folders": len(folders),
        "stock_programs": n_stock,
        "redact_words": n_extra,
        "entries": counts,
        "skipped": len(set(skipped)),
    }


def _write_private(path, text):
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.chmod(path, 0o600)  # an existing file keeps its old mode, so tighten it before writing
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def main(argv=None):
    here = Path(__file__).resolve()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(here.parents[3]), help="workspace root (has Flow/ and Stock/)")
    ap.add_argument("--db", help="registry database (default: the place aiplc_paths.py decides, usually <root>/.claude/db/ai_plc.db)")
    ap.add_argument("--names-dir", help="output folder (default: $%s or %s)" % (ENV_DIR, DEFAULT_DIR))
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    db, db_named = (Path(os.path.expanduser(a.db)), True) if a.db else find_db(root)
    out = names_dir(a.names_dir)
    if in_git(out):
        print(json.dumps({"ok": False, "error": "NAMES_DIR_IN_GIT", "dir": str(out)}, ensure_ascii=False))
        return 3
    res = build(root, db, out, here.parent / "allowlist.txt", db_named)
    res["ok"] = not res["registry_error"]
    if not any(res["entries"].values()):
        res["note"] = "the automatic list is empty: write the names to look for (customers, people, internal products), one per line, in names_manual.txt"
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
