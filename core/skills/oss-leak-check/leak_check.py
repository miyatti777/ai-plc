#!/usr/bin/env python3
"""Check a clone of a public repository for secrets, personal data and private names.

Read-only for the repository it checks (the `clone` subcommand creates a separate
audit clone; `scan` never writes into the repository). Secrets are found with
gitleaks and are never printed: only the rule, file, line and commit are reported.
Private names come from a list kept outside git (see build_names.py). This file
must not contain any real name or any machine-specific absolute path.

Exit codes: 0 = nothing found, 10 = findings, 2 = a check could not run, 3 = usage.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_names import ENV_DIR, REGISTRY_ERROR, _write_private, in_git, names_dir, norm_slug, read_allow  # noqa: E402

ENV_EXTRA = "OSS_LEAK_CHECK_EXTRA_NAMES"
MAX_LINE = 4000
OVERLAP = 200
SKIPPABLE = ("github", "pulls")
SEV_ORDER = {"S1": 0, "S2": 1, "S3": 2, "ref": 3}

RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z0-9])")
NOT_EMAIL = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|pdf|md|js|ts|py|json|ya?ml|html?|css)$", re.I)  # name@2x.png, pkg@1.2.js
OK_EMAIL = re.compile(
    r"(?:@|\.)(?:example\.(?:com|org|net|jp)|users\.noreply\.github\.com|test|invalid|localhost)$"
    r"|^noreply@anthropic\.com$|^git@github\.com$|^noreply@github\.com$|^actions@github\.com$",
    re.I,
)
RE_PHONE = re.compile(r"(?<![\d.-])(?:0\d{1,3}-\d{2,4}-\d{4}|0[789]0\d{8}|\+81[- ]?\d{1,3}[- ]?\d{2,4}[- ]?\d{4})(?![\d-])")
RE_POSTAL = re.compile(r"〒\s?\d{3}-?\d{4}")
RE_HOME = re.compile(r"/(?:Users|home)/([A-Za-z0-9._-]+)(?=/)")
OK_HOME = {"you", "user", "username", "yourname", "your-name", "your_name", "name", "me", "shared", "runner", "example", "xxx", "foo", "alice", "bob"}
RE_UUID = re.compile(r"(?<![0-9a-fA-F-])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9a-fA-F-])")
RE_HEX32 = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])")
RE_PREFIXED = re.compile(r"(?<![A-Za-z0-9])(?:wsp|prj|bpr|prg)_[0-9a-f][0-9a-f-]{7,}")
RE_TAILNET = re.compile(r"(?<![\d.])100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?![\d.])")
RE_PRIVATE_IP = re.compile(r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])")
RE_URL_CRED = re.compile(r"(?<=://)[^\s/@:\"'<>`]*:[^\s/@\"'<>`]+@")
RE_SLACK_ID = re.compile(r"(?<![A-Za-z0-9])[CGD]0[A-Z0-9]{8,10}(?![A-Za-z0-9])")
RE_URL = re.compile(r"https?://[^\s)\"'<>`]+")
INTERNAL_HOST = re.compile(r"//(?:[\w-]+\.)*(?:notion\.so|slack\.com/archives|docs\.google\.com|drive\.google\.com|app\.notion\.com)", re.I)
REF_HOST = re.compile(r"//(?:[\w-]+\.)*notion\.site", re.I)
RE_SCOPE = re.compile(r"(?<![A-Za-z0-9])[LlSs]-?(\d{4})(?:-\d{1,2})?(?:-[a-z0-9]{2,5})?(?:-SG\d+[a-z]?)*(?![A-Za-z0-9])")
RE_DATEFOLDER = re.compile(r"(20\d{4})/(20\d{2}-\d{2}-\d{2})/([^\s/\"'`)]+)")
RE_TOKEN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class Names:
    def __init__(self):
        self.slugs, self.joined, self.sev = set(), {}, {}
        self.jp, self.scopes, self.bases = {}, set(), set()
        self.hex_ids, self.datefolders = [], set()
        self.max_parts, self.count = 1, 0

    def add(self, kind, value, sev="S2", allow=()):
        if kind in ("name", "slug"):
            slug = norm_slug(value)
            if slug:
                if slug in allow:
                    return
                self.slugs.add(slug)
                self.sev[slug] = sev
                self.max_parts = max(self.max_parts, slug.count("-") + 1)
                flat = slug.replace("-", "")
                if "-" in slug and len(flat) >= 8:
                    self.joined[flat] = slug
            else:
                low = value.strip().lower()
                if len(low) < 2 or low in allow:
                    return
                self.sev[low] = sev
                self.jp.setdefault(low[:2], []).append((low, False))
                if len(low) >= 20:
                    self.jp.setdefault(low[:2], []).append((low[:12], True))
        elif kind == "scope":
            self.scopes.add(value.lower())
            m = re.match(r"^[ls]-(\d{4})", value.lower())
            if m:
                self.bases.add(m.group(1))
        elif kind in ("id", "notion_id"):
            h = re.sub(r"[^0-9a-f]", "", value.lower().split("_", 1)[-1])
            if len(h) >= 8:
                self.hex_ids.append(h)
        elif kind == "datefolder":
            self.datefolders.add(value.lower())
        else:
            return
        self.count += 1

    def is_real_id(self, cand):
        h = re.sub(r"[^0-9a-f]", "", cand.lower().split("_", 1)[-1])
        return len(h) >= 8 and any(r.startswith(h) or h.startswith(r) for r in self.hex_ids)


def load_names(ndir, extra, allow):
    """-> (Names, problem or None, warning or None, note).

    Manual names are used even when the automatic list is missing. An empty automatic list (a new
    workspace) is only a warning when at least one name was written by hand. A registry that build_names.py
    could not read, or a named file of extra names that is not there, is always a problem."""
    auto = ndir / "names_auto.txt"
    n = Names()
    problem = warning = None
    unread = []
    if not auto.is_file():
        problem = "names_auto.txt not found (run build_names.py)"
    else:
        for line in auto.read_text(encoding="utf-8").splitlines():
            if line.startswith(REGISTRY_ERROR):
                unread.append("the project registry could not be read (%s); fix it and run build_names.py again" % line[len(REGISTRY_ERROR):])
            if line.startswith("#") or "\t" not in line:
                continue
            kind, value = line.split("\t", 1)
            n.add(kind, value, allow=allow)
    n_auto = n.count
    named = [Path(os.path.expanduser(p)) for p in extra if p]
    unread += ["file of extra names not found: %s" % p for p in named if not p.is_file()]
    for path in [ndir / "names_manual.txt"] + named:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            sev = "S2"
            if line.startswith("!"):
                sev, line = "S1", line[1:].strip()
            n.add("name", line, sev=sev, allow=())
    if not problem and n_auto == 0:
        if n.count == 0:
            problem = "no names to look for: names_auto.txt is empty; write names, one per line, in names_manual.txt"
        else:
            warning = "names_auto.txt is empty: only the %d name(s) written by hand were looked for" % n.count
    return n, "; ".join(([problem] if problem else []) + unread) or None, warning, "%d entries" % n.count


def load_phrases(path):
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(re.compile(line, re.I))
    return out


class Scanner:
    def __init__(self, names, phrases, allow, self_login=None):
        self.names, self.phrases, self.allow = names, phrases, allow
        self.ok_home = set(OK_HOME)
        self.found = {}
        self.submodules = []

    def hit(self, sev, kind, match, where, file="", line=0, commit="", note="", raw=None):
        # fp identifies the exact value without storing it (the shown match may be masked or empty)
        fp = hashlib.sha256(("%s\0%s" % (kind, raw if raw is not None else match)).encode("utf-8", "replace")).hexdigest()[:16]
        key = (kind, match, where, file, fp)
        f = self.found.get(key)
        if f:
            f["count"] += 1
            return
        self.found[key] = {"severity": sev, "kind": kind, "match": match, "where": where, "file": file,
                           "line": line, "commit": commit[:12], "note": note, "count": 1, "fp": fp}

    def text(self, s, where, file="", line=0, commit=""):
        if not s or not s.strip():
            return
        if len(s) > MAX_LINE:  # check long lines piece by piece, with an overlap so nothing is cut in half
            for i in range(0, len(s), MAX_LINE - OVERLAP):
                self.text(s[i:i + MAX_LINE], where, file, line, commit)
            return
        s = unicodedata.normalize("NFKC", s)
        for m in RE_URL_CRED.finditer(s):
            self.hit("S1", "url_credentials", "", where, file, line, commit, "a URL carries user:password; the value is not shown", raw=m.group(0))
        s = RE_URL_CRED.sub("***@", s)
        h = lambda sev, kind, m, note="", raw=None: self.hit(sev, kind, m, where, file, line, commit, note, raw)  # noqa: E731
        for m in RE_EMAIL.finditer(s):
            e = m.group(0).rstrip(".")
            if not OK_EMAIL.search(e) and not NOT_EMAIL.search(e) and e.lower() not in self.allow:
                local, domain = e.split("@", 1)
                h("S2" if where.endswith("author") else "S1", "email", local[:1] + "***@" + domain, raw=e.lower())
        for m in RE_PHONE.finditer(s):
            h("S1", "phone_like", m.group(0))
        for m in RE_POSTAL.finditer(s):
            h("S1", "postal_code", m.group(0))
        for m in RE_HOME.finditer(s):
            if m.group(1).lower() not in self.ok_home and not m.group(1).startswith(("<", "$", "{")):
                h("S3", "home_path", m.group(0))
        n = self.names
        for rx in (RE_PREFIXED, RE_UUID, RE_HEX32):
            for m in rx.finditer(s):
                c = m.group(0)
                if n and n.is_real_id(c):
                    head = c.split("_", 1)
                    h("S2", "internal_id", (head[0] + "_" + head[1][:8] if len(head) == 2 else c[:8]) + "…", raw=c.lower())
                else:  # could be an API key: never show any part of it
                    h("ref", "id_shape", "", "shape only (hex or UUID); not in the registry; value not shown", raw=c.lower())
        for m in RE_TAILNET.finditer(s):
            h("S2", "internal_ip", m.group(0))
        for m in RE_PRIVATE_IP.finditer(s):
            h("ref", "private_ip", m.group(0))
        for m in RE_SLACK_ID.finditer(s):
            h("ref", "slack_id_shape", m.group(0))
        for m in RE_URL.finditer(s):
            u = m.group(0)
            if INTERNAL_HOST.search(u):
                notion = re.search(r"//(?:www\.|app\.)?notion\.(?:so|com)/", u, re.I)  # only the bare notion host can be a placeholder
                if not notion or RE_HEX32.search(u) or RE_UUID.search(u) or len(u.split("/", 3)[-1]) > 24:
                    h("S2", "internal_url", u[:120], raw=u)
                else:  # https://notion.so/x and the like
                    h("ref", "internal_url_shape", u[:120], "no page id; looks like a placeholder")
            elif REF_HOST.search(u):
                h("ref", "notion_site_url", u[:120])
        for m in RE_SCOPE.finditer(s):
            real = bool(n) and m.group(1) in n.bases
            h("S3" if real else "ref", "scope_id" if real else "scope_id_shape", m.group(0))
        for m in RE_DATEFOLDER.finditer(s):
            g3 = m.group(3).lower()  # the folder name may be followed by punctuation or by running text
            cands = [g3, g3.rstrip(",.;:!?)]}>、。，．）」』】＞")] + [x.group(0) for x in (re.match(r"[\w-]+", g3), re.match(r"[a-z0-9_-]+", g3)) if x]
            real = bool(n) and any((m.group(1) + "/" + m.group(2) + "/" + c) in n.datefolders for c in cands)
            if real or not n:  # without the name list we cannot tell, so keep it visible
                h("S3", "date_folder", m.group(0)[:100], "exists in the workspace" if real else "")
            else:
                h("ref", "date_folder_shape", m.group(0)[:100], "no such folder in the workspace")
        found = [m.group(0) for m in (rx.search(s) for rx in self.phrases) if m]
        for ph in found:  # drop a phrase that is only a shorter part of another one on the same line
            if not any(ph != other and ph in other for other in found):
                h("S3", "internal_phrase", ph)
        if not n:
            return
        low = s.lower()
        for tok in RE_TOKEN.findall(re.sub(r"[_\s-]+", "-", low)):
            parts = tok.split("-")
            for i in range(len(parts)):
                if parts[i] in n.joined:
                    h(n.sev.get(n.joined[parts[i]], "S2"), "private_name", parts[i], n.joined[parts[i]] + " written without separators")
                for j in range(i + 1, min(len(parts), i + n.max_parts) + 1):
                    cand = "-".join(parts[i:j])
                    if cand in n.slugs and cand not in self.allow:
                        h(n.sev.get(cand, "S2"), "private_name", cand)
        if n.jp and not low.isascii():
            seen = set()
            for i in range(len(low) - 1):
                for name, is_prefix in n.jp.get(low[i:i + 2], ()):
                    if name not in seen and low.startswith(name, i):
                        seen.add(name)
                        if is_prefix:
                            h("ref", "private_name_prefix", name, "first 12 characters of a longer name")
                        else:
                            h(n.sev.get(name, "S2"), "private_name", name)


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.quotePath=false"] + list(args), capture_output=True)
    if check and r.returncode != 0:
        raise RuntimeError("git %s failed (exit %d)" % (args[0], r.returncode))
    return r.stdout.decode("utf-8", "surrogateescape")


def fix(line):
    """A line that was not UTF-8 (kept as surrogates) is read again as Shift_JIS."""
    try:
        line.encode("utf-8")
        return line
    except UnicodeEncodeError:
        raw = line.encode("utf-8", "surrogateescape")
        for enc in ("cp932", "euc_jp"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                pass
        return raw.decode("utf-8", "replace")


def read_text(path):
    raw = path.read_bytes()
    if b"\0" in raw[:8000]:
        return None
    for enc in ("utf-8", "cp932", "euc_jp"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def scan_tree(repo, sc):
    files = [fix(f) for f in git(repo, "ls-files", "-z").split("\0") if f]
    binary = []
    sc.submodules = [fix(x.split("\t", 1)[1]) for x in git(repo, "ls-files", "-s", "-z").split("\0") if x.startswith("160000 ")]
    for f in files:
        p = Path(repo) / f
        try:
            if not p.is_file() or p.is_symlink():
                continue
            body = read_text(p)  # NUL bytes decide; .gitattributes cannot hide a text file
        except OSError:
            sc.hit("ref", "unreadable_file", "", "main", f)
            continue
        if body is None:
            binary.append({"file": f, "bytes": p.stat().st_size})
            continue
        for i, line in enumerate(body.splitlines(), 1):
            sc.text(line, "main", f, i)
    return len(files), binary


def scan_history(repo, sc, revs=("--all",), where="history"):
    # -m: also the changes made inside merge commits; --text: .gitattributes cannot hide a file
    out = git(repo, "log", *revs, "-m", "-p", "-U0", "--text", "--no-color", "--no-ext-diff", "--no-textconv", "--format=%x01%H")
    commit, file, seen, header = "", "", set(), False
    for line in out.split("\n"):
        if line.startswith("\x01"):
            commit, file, header = line[1:].split(" ")[0], "", False
            seen.add(commit)
        elif line.startswith("diff --git "):
            file, header = "", True  # file names are only read between this line and the first hunk
        elif header and line.startswith("@@"):
            header = False
        elif header:
            if line.startswith("+++ "):
                name = line[4:].rstrip("\t").strip('"')
                file = fix(name[2:]) if name.startswith("b/") else ""
        elif line.startswith("+") and file:
            sc.text(fix(line[1:]), where, file, 0, commit)
    return len(seen)


def scan_new_commits(repo, sc, base):
    """What a push of base..HEAD would publish: every added line, path, message and author of those commits."""
    rng = (base + "..HEAD",)
    n = scan_history(repo, sc, rng, "new_commit")
    for p in sorted(set(fix(x) for x in git(repo, "log", *rng, "-m", "--name-only", "--format=").split("\n") if x)):
        sc.text(p.replace("/", " / "), "new_path", p)
        sc.text(p, "new_path", p)
    for rec in git(repo, "log", *rng, "--format=%H%x00%B%x01").split("\x01"):
        if "\0" in rec:
            h, body = rec.strip("\n").split("\0", 1)
            for line in body.splitlines():
                sc.text(fix(line), "new_commit_message", "", 0, h)
    people = set()
    for line in git(repo, "log", *rng, "--format=%an%x00%ae%x00%cn%x00%ce").split("\n"):
        people.update(fix(x) for x in line.split("\0") if x)
    for p in sorted(people):
        sc.text(p, "new_author")
    new = set(x for x in git(repo, "rev-list", *rng).split("\n") if x)
    for rec in git(repo, "for-each-ref", "--format=%(refname)%00%(*objectname)%00%(objectname)%00%(contents)%01", "refs/tags").split("\x01"):
        parts = rec.strip("\n").split("\0", 3)
        if len(parts) == 4 and (parts[1] or parts[2]) in new:  # a tag on a new commit goes out with push --tags
            sc.text(parts[0], "new_tag", parts[0])
            for line in parts[3].splitlines():
                sc.text(fix(line), "new_tag", parts[0])
    return n


def scan_meta(repo, sc):
    paths = set(fix(p) for p in git(repo, "log", "--all", "-m", "--name-only", "--format=").split("\n") if p)
    current = set(fix(f) for f in git(repo, "ls-files").split("\n") if f)
    for p in sorted(paths | current):
        where = "path" if p in current else "path(history)"
        sc.text(p.replace("/", " / "), where, p)
        sc.text(p, where, p)
        if os.path.basename(p) == ".DS_Store":
            sc.hit("S3", "ds_store", "", where, p, note="folder names inside it cannot be read by this tool")
        if os.path.basename(p).startswith(".env") and not p.endswith((".example", ".sample", ".template")):
            sc.hit("S1", "env_file", "", where, p, note="check the content by hand")
    for rec in git(repo, "log", "--all", "--format=%H%x00%B%x01").split("\x01"):
        if "\0" in rec:
            h, body = rec.strip("\n").split("\0", 1)
            for line in body.splitlines():
                sc.text(fix(line), "commit_message", "", 0, h)
    people = set()
    for line in git(repo, "log", "--all", "--format=%an%x00%ae%x00%cn%x00%ce").split("\n"):
        people.update(fix(x) for x in line.split("\0") if x)
    for p in sorted(people):
        sc.text(p, "author")
    for rec in git(repo, "for-each-ref", "--format=%(refname)%00%(contents)%01").split("\x01"):
        if "\0" in rec:
            ref, body = rec.strip("\n").split("\0", 1)
            sc.text(ref, "ref_name", ref)
            if ref.startswith("refs/tags/"):
                for line in body.splitlines():
                    sc.text(line, "tag_message", ref)
    return len(paths | current), sorted(people)


def gh_texts(slug):
    """-> ([(label, text)], note). Read-only GitHub API calls through gh."""
    if not shutil.which("gh"):
        return None, "gh not installed"
    items = []
    calls = [("release", "releases", ("name", "body", "tag_name")), ("pull", "pulls?state=all", ("title", "body")),
             ("issue", "issues?state=all", ("title", "body")), ("comment", "issues/comments", ("body",)),
             ("review_comment", "pulls/comments", ("body",))]
    for label, path, keys in calls:
        sep = "&" if "?" in path else "?"
        r = subprocess.run(["gh", "api", "--paginate", "repos/%s/%s%sper_page=100" % (slug, path, sep), "--jq", ".[] | @json"], capture_output=True)
        if r.returncode != 0:
            return None, "gh api %s failed: %s" % (path, r.stderr.decode("utf-8", "replace")[:200])
        for line in r.stdout.decode("utf-8", "replace").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            where = "%s %s" % (label, d.get("html_url") or d.get("number") or "")
            items.append((where, "\n".join(str(d.get(k) or "") for k in keys)))
    r = subprocess.run(["gh", "api", "repos/%s" % slug], capture_output=True)
    if r.returncode == 0:
        d = json.loads(r.stdout.decode("utf-8", "replace"))
        items.append(("repository", "\n".join([d.get("description") or "", d.get("homepage") or "", " ".join(d.get("topics") or [])])))
    return items, "%d texts" % len(items)


def run_gitleaks(target, mode, work):
    """-> ([findings], note or None). The secret itself is never read."""
    exe = shutil.which("gitleaks")
    if not exe:
        return None, "gitleaks not installed"
    report = Path(work) / ("gitleaks_%s.json" % mode)
    cmd = [exe, mode, "--redact", "--no-banner", "--exit-code", "0", "--report-format", "json", "--report-path", str(report)]
    if mode == "git":
        cmd += ["--log-opts=--all -m --text"]  # same reach as scan_history: merges, and files hidden by -diff
    r = subprocess.run(cmd + [str(target)], capture_output=True)
    if r.returncode != 0 or not report.is_file():
        return None, "gitleaks %s failed (exit %d)" % (mode, r.returncode)
    out = []
    for d in json.loads(report.read_text(encoding="utf-8") or "[]"):
        out.append({"rule": d.get("RuleID", ""), "file": d.get("File", ""), "line": d.get("StartLine", 0), "end_line": d.get("EndLine", 0) or d.get("StartLine", 0), "commit": (d.get("Commit") or "")[:12]})
    report.unlink()
    return out, None


def cmd_clone(a):
    dest = Path(os.path.expanduser(a.dest))
    if dest.exists():
        print(json.dumps({"ok": False, "error": "DEST_EXISTS", "dest": str(dest)}))
        return 3
    local = os.path.isdir(os.path.expanduser(a.source))
    url = os.path.expanduser(a.source) if local else a.source if "://" in a.source or a.source.startswith("git@") else "https://github.com/%s.git" % a.source
    r = subprocess.run(["git", "clone", "--quiet", url, str(dest)], capture_output=True)
    if r.returncode != 0:
        print(json.dumps({"ok": False, "error": "CLONE_FAILED", "dest": str(dest),
                          "git": RE_URL_CRED.sub("***@", r.stderr.decode("utf-8", "replace").strip())[:500]}, ensure_ascii=False))
        return 2
    r = subprocess.run(["git", "-C", str(dest), "fetch", "--quiet", "origin", "+refs/pull/*/head:refs/remotes/pull/*"], capture_output=True)
    pulls = len([x for x in git(dest, "for-each-ref", "--format=%(refname)", "refs/remotes/pull").split("\n") if x])
    print(json.dumps({"ok": True, "dest": str(dest), "pull_refs": pulls, "pull_fetch_ok": r.returncode == 0,
                      "head": git(dest, "rev-parse", "--verify", "-q", "HEAD", check=False).strip()}))  # "" for an empty repository
    return 0


def cmd_scan(a):
    here = Path(__file__).resolve().parent
    repo = Path(os.path.expanduser(a.repo)).resolve()
    if not (repo / ".git").exists():
        print(json.dumps({"ok": False, "error": "NOT_A_GIT_REPO"}))
        return 3
    if not git(repo, "rev-parse", "--verify", "-q", "HEAD", check=False).strip():
        print(json.dumps({"ok": True, "repo": str(repo), "empty": True, "note": "the repository has no commits; nothing to check"}))
        return 0
    ndir = names_dir(a.names_dir)
    skip = set(x.strip() for x in (a.skip or "").split(",") if x.strip())
    if skip - set(SKIPPABLE):
        print(json.dumps({"ok": False, "error": "CANNOT_SKIP", "allowed": list(SKIPPABLE)}))
        return 3
    for label, p in (("names dir", ndir), ("--out", Path(os.path.expanduser(a.out)).resolve() if a.out else None)):
        if p is not None and (p == repo or repo in p.parents):
            print(json.dumps({"ok": False, "error": "WOULD_WRITE_INTO_REPO", "what": label}))
            return 3
    if in_git(ndir):
        print(json.dumps({"ok": False, "error": "NAMES_DIR_IN_GIT", "dir": str(ndir)}, ensure_ascii=False))
        return 3
    allow = read_allow(here / "allowlist.txt") | read_allow(ndir / "names_ignore.txt")
    extra = list(a.extra_names or []) + [x for x in os.environ.get(ENV_EXTRA, "").split(os.pathsep) if x]
    names, problem, names_warning, names_note = load_names(ndir, extra, allow)
    sc = Scanner(names, load_phrases(here / "internal_phrases.txt"), allow)
    not_run = {}
    if problem:
        not_run["names"] = "private names: " + problem
        names_note = problem + "; names looked for: " + names_note
    n_files, binary = scan_tree(repo, sc)
    n_commits = scan_history(repo, sc)
    n_new = scan_new_commits(repo, sc, a.range) if getattr(a, "range", None) else None
    n_paths, people = scan_meta(repo, sc)
    ndir.mkdir(parents=True, exist_ok=True)
    os.chmod(ndir, 0o700)
    work = tempfile.mkdtemp(prefix="work_", dir=str(ndir))
    try:
        secrets, note = run_gitleaks(repo, "git", work)
        if secrets is None:
            not_run["secrets"] = "secrets (history): " + note
            secrets = []
        gh_note = "not requested (--github owner/repo)"
        if a.github:
            texts, gh_note = gh_texts(a.github)
            if texts is None:
                not_run["github"] = "GitHub texts: " + gh_note
            else:
                tdir = Path(work) / "gh"
                tdir.mkdir()
                for i, (where, body) in enumerate(texts):
                    for line in body.splitlines():
                        sc.text(line, "github", where)
                    (tdir / ("%04d.txt" % i)).write_text(body, encoding="utf-8")
                more, note = run_gitleaks(tdir, "dir", work)
                if more is None:
                    not_run["secrets_github"] = "secrets (GitHub texts): " + note
                else:
                    for s in more:
                        idx = int(Path(s["file"]).stem) if Path(s["file"]).stem.isdigit() else -1
                        s["file"] = "github: " + (texts[idx][0] if 0 <= idx < len(texts) else "?")
                    secrets += more
        else:
            not_run["github"] = "GitHub texts: " + gh_note
    finally:
        shutil.rmtree(work, ignore_errors=True)
    head_secret_files = set(f for f in git(repo, "ls-files").split("\n") if f)
    for s in secrets:
        s["severity"], s["kind"] = "S1", "secret"
        s["in_main_file"] = s["file"] in head_secret_files
    for s in secrets:  # identify each secret by its rule and line without keeping the value
        line_text = ""
        if s["line"] and not s["file"].startswith("github: "):
            src = git(repo, "show", "%s:%s" % (s["commit"] or "HEAD", s["file"]), check=False).split("\n")
            line_text = "\n".join(src[s["line"] - 1:max(s["line"], s.get("end_line", 0))]) if 0 < s["line"] <= len(src) else ""
        if not line_text.strip():  # the line could not be read: make it unique so that accepting it never covers another secret
            line_text = "unreadable %s:%s@%s" % (s["file"], s["line"], s["commit"])
        s["fp"] = hashlib.sha256(("secret\0%s\0%s" % (s["rule"], line_text)).encode("utf-8", "replace")).hexdigest()[:16]
    in_main = set((f["kind"], f["fp"]) for f in sc.found.values() if f["where"] in ("main", "path"))
    findings = []
    for f in sc.found.values():
        f["history_only"] = f["where"] in ("history", "path(history)") and (f["kind"], f["fp"]) not in in_main
        if f["where"] == "history" and not f["history_only"]:
            continue  # same thing is reported from the current files
        findings.append(f)
    findings.sort(key=lambda f: (SEV_ORDER[f["severity"]], f["kind"], f["where"], f["file"], f["match"]))
    counts = {}
    for f in findings + secrets:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    n_pulls = len([x for x in git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes/pull").split("\n") if x])
    if n_pulls == 0:
        not_run["pulls"] = "pull request commits: no refs/remotes/pull/* in this clone (use the clone subcommand; fine if the repository has no pull requests)"
    blocking = sorted(k for k in not_run if k not in skip)
    result = {
        "ok": True, "repo": str(repo), "head": git(repo, "rev-parse", "HEAD").strip(),
        "scanned": {"files": n_files, "commits": n_commits, "paths": n_paths, "authors": len(people),
                    "pull_refs": n_pulls,
                    "tags": len([x for x in git(repo, "tag").split("\n") if x])},
        "names": names_note, "names_warning": names_warning, "ignored_words": len(allow), "github": gh_note, "counts": counts, "secrets": secrets, "findings": findings,
        "binary_files": binary, "authors": [RE_EMAIL.sub(lambda m: m.group(0)[:1] + "***@" + m.group(0).split("@", 1)[1], p) for p in people],
        "not_run": not_run, "not_run_blocking": blocking,
        "submodules": sc.submodules, "new_commits": n_new,
        "human_only": ["read code, comments, identifiers and test data end to end",
                       "judge whether examples and test subjects resemble real projects",
                       "look inside binary files (images, PDFs) listed in binary_files"],
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if a.out:
        out = Path(os.path.expanduser(a.out))
        _write_private(out, text + "\n")  # the result lists the private names that were found
        brief = dict(result, findings=len(findings), secrets=len(secrets), binary_files=len(binary), authors=len(people), out=str(out))
        print(json.dumps(brief, ensure_ascii=False, indent=2))
    else:
        print(text)
    if blocking:
        return 2
    return 10 if any(counts.get(s) for s in ("S1", "S2", "S3")) else 0


def cmd_gate(a):
    """Release gate: what a push would publish (the current files and the commits BASE..HEAD), minus what the owner accepted."""
    repo = Path(os.path.expanduser(a.repo)).resolve()
    if not (repo / ".git").exists():
        print(json.dumps({"pass": False, "error": "NOT_A_GIT_REPO"}))
        return 3
    ndir = names_dir(a.names_dir)
    if in_git(ndir):
        print(json.dumps({"pass": False, "error": "NAMES_DIR_IN_GIT", "dir": str(ndir)}, ensure_ascii=False))
        return 3
    dirty = [x for x in git(repo, "status", "--porcelain").split("\n") if x]
    if dirty:  # the gate reads committed content; anything else would not be what gets pushed
        print(json.dumps({"pass": False, "error": "WORKTREE_NOT_CLEAN", "files": len(dirty),
                          "note": "commit (or remove) every change and untracked file first; the gate checks what will be pushed"}, indent=2))
        return 2
    base = a.base
    if not base and git(repo, "rev-parse", "--verify", "-q", "origin/main", check=False).strip():
        base = "origin/main"
    if not base or not git(repo, "rev-parse", "--verify", "-q", base + "^{commit}", check=False).strip():
        print(json.dumps({"pass": False, "error": "BASE_REQUIRED", "note": "give --base <the commit that is already public>; for a first publication use scan instead"}, indent=2))
        return 3
    if not git(repo, "for-each-ref", "--contains", base, "--count=1", "--format=%(refname)", "refs/remotes", "refs/tags", check=False).strip():
        print(json.dumps({"pass": False, "error": "BASE_NOT_PUBLISHED", "base": base,
                          "note": "the base must be a commit that is already public (reachable from a remote branch or a tag)"}, indent=2))
        return 3
    new_commits = set(x[:12] for x in git(repo, "rev-list", base + "..HEAD").split("\n") if x)
    ndir.mkdir(parents=True, exist_ok=True)
    os.chmod(ndir, 0o700)
    base_path = Path(os.path.expanduser(a.baseline)) if a.baseline else ndir / ("baseline_%s.json" % re.sub(r"[^A-Za-z0-9._-]", "_", a.name or repo.name))
    work = tempfile.mkdtemp(prefix="gate_", dir=str(ndir))
    try:
        out = Path(work) / "scan.json"
        cmd = [sys.executable, str(Path(__file__).resolve()), "scan", str(repo), "--skip", ",".join(SKIPPABLE), "--names-dir", str(ndir),
               "--range", base, "--out", str(out)]
        for e in a.extra_names or []:
            cmd += ["--extra-names", e]
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode not in (0, 10) or not out.is_file():
            try:
                brief = json.loads(r.stdout.decode("utf-8", "replace"))
            except ValueError:
                brief = {}
            print(json.dumps({"pass": False, "error": "SCAN_INCOMPLETE", "not_run": brief.get("not_run") or brief.get("error") or "scan failed (exit %d)" % r.returncode},
                             ensure_ascii=False, indent=2))
            return 2
        res = json.loads(out.read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    counted = ("main", "path", "new_commit", "new_path", "new_commit_message", "new_author", "new_tag")
    current = [f for f in res["findings"] if f["severity"] in ("S1", "S2", "S3") and f["where"] in counted]
    current += [dict(s, match="", where="main" if s.get("in_main_file") else "new_commit")
                for s in res["secrets"] if s.get("in_main_file") or s.get("commit") in new_commits]
    key = lambda f: [f["kind"], f["file"], f["fp"]]  # noqa: E731  (fp = hash of the exact value)
    accepted, base_info = [], None
    if base_path.is_file():
        stored = json.loads(base_path.read_text(encoding="utf-8"))
        accepted = [k for k in stored.get("accepted", []) if len(k) == 3]
        base_info = {"file": str(base_path), "written_at_head": stored.get("head", "")[:12], "notes": stored.get("notes", []),
                     "written_at_another_head": stored.get("head", "") != res["head"]}
    if a.accept:
        only = set(x.strip() for x in (a.only or "").split(",") if x.strip())
        if not only and not a.all:
            print(json.dumps({"accepted": 0, "error": "SAY_WHAT_TO_ACCEPT", "note": "use --only <kinds> or --all",
                              "current_by_kind": {k: sum(1 for f in current if f["kind"] == k) for k in sorted(set(f["kind"] for f in current))}}, indent=2))
            return 3
        picked = [key(f) for f in current if a.all or f["kind"] in only]
        keys = sorted(accepted + [k for k in picked if k not in accepted]) if only else sorted(picked)
        notes = (base_info["notes"] if base_info and only else []) + ["%s (%s, %d item(s), head %s)" % (a.accept, "all" if a.all else ",".join(sorted(only)), len(picked), res["head"][:12])]
        fd = os.open(str(base_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"repo": a.name or repo.name, "head": res["head"], "notes": notes, "accepted": keys}, fh, ensure_ascii=False, indent=1)
        print(json.dumps({"accepted": len(picked), "accepted_total": len(keys), "baseline_written": str(base_path),
                          "note": "this only records a decision; run gate again to see whether it passes"}, ensure_ascii=False, indent=2))
        return 0
    new = [f for f in current if key(f) not in accepted]
    history = sum(1 for f in res["findings"] if f.get("history_only") and f["severity"] != "ref")
    not_checked = ["GitHub texts (release notes, pull request and issue text): run scan --github after publishing",
                   "history before %s: %d finding(s) remain in old commits; the gate does not count them" % (base, history)]
    if res.get("submodules"):
        not_checked.append("submodules are not opened: " + ", ".join(res["submodules"]))
    print(json.dumps({
        "pass": not new, "head": res["head"], "base": base, "new_commits": len(new_commits), "files": res["scanned"]["files"], "names": res["names"], "names_warning": res["names_warning"],
        "new": [{k: f.get(k) for k in ("severity", "kind", "match", "where", "file", "line", "commit")} for f in new],
        "accepted_by_owner": len(current) - len(new), "baseline": base_info,
        "warning": None if new_commits else "no new commits after the base: only the current files were checked. Is --base the published commit?",
        "not_checked_here": not_checked + res["human_only"],
    }, ensure_ascii=False, indent=2))
    return 10 if new else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("clone", help="make a fresh audit clone that also has the pull request commits")
    c.add_argument("source", help="owner/repo or a git URL")
    c.add_argument("dest")
    s = sub.add_parser("scan", help="check a clone (read-only)")
    s.add_argument("repo")
    s.add_argument("--github", metavar="OWNER/REPO", help="also read releases, pull requests and issues with gh")
    s.add_argument("--names-dir", help="folder of the private name list (default: $%s)" % ENV_DIR)
    s.add_argument("--extra-names", action="append", help="another file of names, one per line (repeatable)")
    s.add_argument("--skip", metavar="LIST", help="checks that may be missing without exit code 2: %s (comma separated). "
                   "Secrets and private names can never be skipped" % ", ".join(SKIPPABLE))
    s.add_argument("--out", help="write the full result to this file and print a short summary")
    s.add_argument("--range", metavar="BASE", help="also report what the commits BASE..HEAD add (where: new_commit, new_path, new_commit_message, new_author)")
    g = sub.add_parser("gate", help="release gate: fail when the current files hold something the owner has not accepted")
    g.add_argument("repo")
    g.add_argument("--name", help="name used for the baseline file (default: the folder name)")
    g.add_argument("--names-dir", help="folder of the private name list (default: $%s)" % ENV_DIR)
    g.add_argument("--extra-names", action="append")
    g.add_argument("--baseline", help="file of findings the owner has accepted (default: baseline_<name>.json in the names folder)")
    g.add_argument("--only", metavar="KINDS", help="with --accept: add only these kinds (comma separated) to the baseline and keep what is already there")
    g.add_argument("--base", metavar="REF", help="the commit that is already public (default: origin/main)")
    g.add_argument("--all", action="store_true", help="with --accept: replace the baseline with every current finding")
    g.add_argument("--accept", metavar="NOTE", help="record every current finding as accepted. Use only after the owner decided; NOTE says who decided and when")
    a = ap.parse_args(argv)
    return {"clone": cmd_clone, "scan": cmd_scan, "gate": cmd_gate}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
