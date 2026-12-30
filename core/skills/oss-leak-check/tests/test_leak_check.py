"""Tests use invented names only. The fake token is built at run time so that no
secret-looking string is stored in this file."""
import importlib.util
import json
import os
import random
import sqlite3
import string
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import build_names  # noqa: E402


def load_init_db():
    """The installer builds the registry with this script (core/db here, .claude/db once installed)."""
    for path in (HERE.parents[1] / "db" / "init_db.py",):
        if path.is_file():
            spec = importlib.util.spec_from_file_location("init_db_for_leak_check_test", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


ENV = dict(os.environ, GIT_AUTHOR_NAME="Hanako Tester", GIT_AUTHOR_EMAIL="hanako@" "zzcorp-mail.test.jp",
           GIT_COMMITTER_NAME="ci", GIT_COMMITTER_EMAIL="ci@example.com", GIT_CONFIG_GLOBAL=os.devnull)


def g(repo, *a):
    subprocess.run(["git", "-C", str(repo)] + list(a), check=True, capture_output=True, env=ENV)


def scan(repo, ndir, *extra):
    r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "scan", str(repo), "--names-dir", str(ndir)] + list(extra),
                       capture_output=True, text=True, env=ENV)
    return r.returncode, json.loads(r.stdout)


class LeakCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        cls.ndir = t / "names"
        cls.ndir.mkdir()
        (cls.ndir / "names_auto.txt").write_text(
            "slug\tzebra-ledger-pilot\nname\t星見商会の棚卸し計画\nscope\tl-0412-3-zebra\n"
            "id\tprj_0a1b2c3d-1111-2222-3333-444455556666\ndatefolder\t209901/2099-01-02/zebra-ledger-pilot\n", encoding="utf-8")
        (cls.ndir / "names_manual.txt").write_text("# people\n!quokkatech\n山吹さん\n", encoding="utf-8")
        cls.repo = t / "repo"
        cls.repo.mkdir()
        g(cls.repo, "init", "-q", "-b", "main")
        rnd, al = random.Random(11), string.ascii_letters + string.digits
        token = "ghp_" + "".join(rnd.choice(al) for _ in range(36))
        key = "-----BEGIN RSA PRIV" "ATE KEY-----\n" + "\n".join("".join(rnd.choice(al) for _ in range(64)) for _ in range(6)) + "\n-----END RSA PRIV" "ATE KEY-----"
        w = lambda rel, text: ((cls.repo / rel).parent.mkdir(parents=True, exist_ok=True), (cls.repo / rel).write_text(text, encoding="utf-8"))
        w("old/zebra_ledger_pilot/notes.md", "removed later: 星見商会の棚卸し計画\nGITHUB_TOKEN=" + token + "\n" + key + "\n")
        token2 = "ghp_" + "".join(rnd.choice(al) for _ in range(36))
        w("old/gone.dat", "attr@" "zzcorp-mail.test.jp\n++ b/fake\nGITHUB_TOKEN=" + token2 + "\nafter@" "zzcorp-mail.test.jp\n")
        g(cls.repo, "add", "-A")
        g(cls.repo, "commit", "-q", "-m", "first draft for quokkatech")
        g(cls.repo, "rm", "-q", "-r", "old")
        w("README.md", "\n".join([
            "contact: taro@" "zzcorp-mail.test.jp or 03-12" "34-5678",
            "see L-0412-3-zebra and l0412 and L-9999 for details",
            "path /Users" "/hanako/work/x and ~/ok and /Users" "/you/ok",
            "id prj_0a1b2c3d and 0123456789abcdef0123456789abcdef",
            "folder 209901/2099-01-02/zebra-ledger-pilot/Documents/a.md",
            "Internal" " use only, asked 山吹さん, host 100.101." "102.103",
            "module zebraledgerpilot, see https://www.notion" ".so/Page-0123456789abcdef0123456789abcdef and https://notion.so/x and user@example.com",
            "sample folder 209901/2099-01-02/not-a-real-folder/a.md",
            "see 209901/2099-01-02/zebra-ledger-pilot。and https://acme.slack" ".com/archives/C0ABCDEFGH1 here",
            "Internal" " use only, as agreed in" " our weekly meeting",
            "plain words: zebra, ledger, pilot, ai-plc",
            "not mail: shot@2x.png, left-pad@1.3.0, pkg@4.2.js",
            "mobile 0901" "2345678, 〒123" "-4567, wide ＺＥＢＲＡ－ＬＥＤＧＥＲ－ＰＩＬＯＴ, double zebra--ledger__pilot",
            "remote https://deploy:" + token + "@git.example.com/x.git and channel C0ABCDEFGH1",
        ]) + "\n")
        w(".gitattributes", "*.dat -diff\n")
        w("hidden.dat", "attr-hidden: 星見商会の棚卸し計画\n")
        w("資料/メモ.md", "quokkatech in a file with a Japanese path\n")
        (cls.repo / "sjis.txt").write_bytes("担当は山吹さん\n".encode("cp932"))
        w("x" * 5 + ".min.js", "a" * 5000 + " zebra-ledger-pilot " + "b" * 5000 + "\n")
        (cls.repo / "pic.bin").write_bytes(b"\x00\x01\x02\x03" * 10)
        (cls.repo / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
        g(cls.repo, "add", "-A")
        g(cls.repo, "commit", "-q", "-m", "cleanup")
        g(cls.repo, "tag", "-a", "v0.1", "-m", "release for zebra ledger pilot")
        g(cls.repo, "checkout", "-q", "-b", "side")
        w("side.txt", "side\n")
        g(cls.repo, "add", "-A")
        g(cls.repo, "commit", "-q", "-m", "side")
        g(cls.repo, "checkout", "-q", "main")
        g(cls.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        w("merge_only.txt", "added inside the merge: evil@" "zzcorp-mail.test.jp\n")
        g(cls.repo, "add", "-A")
        g(cls.repo, "commit", "-q", "-m", "merge side")
        g(cls.repo, "rm", "-q", "merge_only.txt")
        g(cls.repo, "commit", "-q", "-m", "drop")
        g(cls.repo, "update-ref", "refs/remotes/pull/1", "HEAD~1")
        cls.code, cls.res = scan(cls.repo, cls.ndir)
        cls.kinds = {}
        for f in cls.res["findings"]:
            cls.kinds.setdefault(f["kind"], []).append(f)
        cls.token = token

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def has(self, kind, match=None, where=None, **kw):
        for f in self.kinds.get(kind, []):
            if (match is None or f["match"] == match) and (where is None or f["where"] == where) and all(f[k] == v for k, v in kw.items()):
                return f
        self.fail("missing %s %s %s in %s" % (kind, match, where, [(f["match"], f["where"]) for f in self.kinds.get(kind, [])]))

    def test_exit_code_reports_incomplete_then_findings(self):
        self.assertEqual(self.code, 2)  # GitHub texts were not requested
        self.assertEqual(self.res["not_run_blocking"], ["github"])
        code, _ = scan(self.repo, self.ndir, "--skip", "github,pulls")
        self.assertEqual(code, 10)
        r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "scan", str(self.repo), "--skip", "secrets"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 3)

    def test_secret_found_in_history_and_never_printed(self):
        s = [x for x in self.res["secrets"] if x["file"].endswith("notes.md")]
        self.assertTrue(s, self.res["secrets"])
        self.assertIn("private-key", [x["rule"] for x in s])
        self.assertIn("github-pat", [x["rule"] for x in s])
        self.assertTrue([x for x in self.res["secrets"] if x["file"].endswith("gone.dat")], "secret in a -diff file")
        self.has("url_credentials", "", "main")
        self.assertEqual(self.has("id_shape")["match"], "")
        self.assertFalse(s[0]["in_main_file"])
        self.assertNotIn(self.token, json.dumps(self.res))
        self.assertNotIn(self.token[4:14], json.dumps(self.res))

    def test_personal_data(self):
        self.has("email", "t***@" "zzcorp-mail.test.jp", "main")
        self.assertEqual(self.has("email", "h***@" "zzcorp-mail.test.jp", "author")["severity"], "S2")
        self.has("email", "e***@" "zzcorp-mail.test.jp", "history", history_only=True, file="merge_only.txt")
        self.has("phone_like", "03-12" "34-5678")
        self.has("phone_like", "0901" "2345678")
        self.has("postal_code", "〒123" "-4567")
        self.assertNotIn("hanako@", json.dumps(self.res["authors"]))
        self.has("home_path", "/Users" "/hanako")
        self.assertFalse([f for f in self.kinds.get("email", []) if "example.com" in f["match"]])
        self.assertEqual(sorted(f["match"] for f in self.kinds["email"] if f["where"] == "main"), ["t***@" "zzcorp-mail.test.jp"])
        self.assertFalse([f for f in self.kinds.get("home_path", []) if "you" in f["match"]])

    def test_private_names_in_every_place(self):
        self.has("private_name", "zebra-ledger-pilot", "main")
        self.has("private_name", "zebra-ledger-pilot", "path(history)")
        self.has("private_name", "zebra-ledger-pilot", "tag_message")
        self.has("private_name", "zebraledgerpilot", "main", note="zebra-ledger-pilot written without separators")
        self.has("private_name", "星見商会の棚卸し計画", "main", file="hidden.dat")
        self.has("email", "a***@" "zzcorp-mail.test.jp", "history", history_only=True, file="old/gone.dat")  # hidden by -diff
        self.has("email", "a***@" "zzcorp-mail.test.jp", "history", file="old/gone.dat")
        self.assertFalse([f for f in self.res["findings"] if f["file"] == "fake"])
        self.has("private_name", "quokkatech", "main", file="資料/メモ.md")
        self.has("private_name", "山吹さん", "main", file="sjis.txt")
        self.has("private_name", "zebra-ledger-pilot", "main", file="xxxxx.min.js")
        self.assertGreaterEqual(self.has("private_name", "zebra-ledger-pilot", "main", file="README.md")["count"], 3)  # plain, wide, doubled
        self.assertEqual(self.res["scanned"]["pull_refs"], 1)
        self.has("private_name", "山吹さん", "main")
        self.assertEqual(self.has("private_name", "quokkatech", "commit_message")["severity"], "S1")
        words = [f["match"] for f in self.kinds["private_name"]]
        for plain in ("zebra", "ledger", "pilot", "ai-plc"):
            self.assertNotIn(plain, words)

    def test_ids_scopes_folders_phrases(self):
        self.has("scope_id", "L-0412-3-zebra")
        self.has("scope_id", "l0412")
        self.has("scope_id_shape", "L-9999")
        self.has("internal_id", "prj_0a1b2c3d…")
        self.has("slack_id_shape", "C0ABCDEFGH1")
        self.assertEqual(self.kinds["id_shape"][0]["severity"], "ref")
        self.assertEqual(self.has("date_folder")["note"], "exists in the workspace")
        self.has("internal_phrase")
        self.has("internal_ip", "100.101." "102.103")
        self.has("internal_url")
        self.assertEqual(len(self.kinds["internal_url"]), 2)  # the notion page and the slack channel
        self.assertEqual(sorted(f["match"].lower() for f in self.kinds["internal_phrase"] if f["where"] == "main"), ["as agreed in" " our weekly meeting", "internal" " use only"])
        self.assertEqual(len([f for f in self.kinds["date_folder"] if f["note"]]), 2)  # also the one followed by punctuation
        self.assertEqual(self.has("internal_url_shape")["severity"], "ref")
        self.assertEqual(self.has("date_folder_shape")["severity"], "ref")
        self.has("ds_store")
        self.assertEqual([b["file"] for b in self.res["binary_files"]], [".DS_Store", "pic.bin"])

    def test_missing_name_list_is_reported_not_silent(self):
        empty = Path(self.tmp.name) / "none"
        code, res = scan(self.repo, empty, "--skip", "github,pulls")
        self.assertEqual(code, 2)  # the name check can never be skipped
        self.assertIn("names", res["not_run_blocking"])
        self.assertFalse([f for f in res["findings"] if f["kind"] == "private_name"])

    def test_private_ignore_file_drops_a_name(self):
        nd = Path(self.tmp.name) / "names2"
        nd.mkdir()
        for f in ("names_auto.txt", "names_manual.txt"):
            (nd / f).write_text((self.ndir / f).read_text(encoding="utf-8"), encoding="utf-8")
        (nd / "names_ignore.txt").write_text("zebra-ledger-pilot\n", encoding="utf-8")
        _, res = scan(self.repo, nd, "--skip", "github")
        names = [f["match"] for f in res["findings"] if f["kind"] == "private_name"]
        self.assertNotIn("zebra-ledger-pilot", names)
        self.assertIn("山吹さん", names)

    def test_refuses_to_write_into_the_repo_and_clone_takes_pull_refs(self):
        r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "scan", str(self.repo), "--names-dir", str(self.ndir),
                            "--out", str(self.repo / "result.json")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 3)
        src = Path(self.tmp.name) / "origin.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(self.repo), str(src)], check=True, capture_output=True)
        g(src, "update-ref", "refs/pull/7/head", "HEAD~1")
        dest = Path(self.tmp.name) / "audit"
        r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "clone", str(src), str(dest)], capture_output=True, text=True, env=ENV)
        self.assertEqual(json.loads(r.stdout)["pull_refs"], 1, r.stdout + r.stderr)

    def run_tool(self, *a):
        r = subprocess.run([sys.executable, str(HERE / "leak_check.py")] + [str(x) for x in a], capture_output=True, text=True, env=ENV)
        self.assertNotIn("Traceback", r.stderr)
        return r.returncode, json.loads(r.stdout)

    def test_empty_automatic_list_is_enough_with_names_written_by_hand(self):
        t = Path(self.tmp.name)
        nd = t / "names_new_workspace"
        nd.mkdir()
        (nd / "names_auto.txt").write_text("# generated\n", encoding="utf-8")
        (nd / "names_manual.txt").write_text("# one name per line\n", encoding="utf-8")
        code, res = self.run_tool("scan", self.repo, "--names-dir", nd, "--skip", "github,pulls")
        self.assertEqual((code, res["not_run_blocking"]), (2, ["names"]))  # no name at all: never a pass
        self.assertIn("names_manual.txt", res["not_run"]["names"])
        extra = t / "extra_names.txt"
        extra.write_text("山吹さん\n", encoding="utf-8")
        code, res = self.run_tool("scan", self.repo, "--names-dir", nd, "--skip", "github,pulls", "--extra-names", extra)
        self.assertEqual((code, res["not_run_blocking"]), (10, []))
        self.assertIn("empty", res["names_warning"])
        (nd / "names_manual.txt").write_text("山吹さん\n", encoding="utf-8")
        code, res = self.run_tool("scan", self.repo, "--names-dir", nd, "--skip", "github,pulls")
        self.assertEqual((code, res["not_run_blocking"]), (10, []))
        self.assertIn("山吹さん", [f["match"] for f in res["findings"] if f["kind"] == "private_name"])
        repo = t / "smallrepo"
        repo.mkdir()
        g(repo, "init", "-q", "-b", "main")
        (repo / "README.md").write_text("hello\n", encoding="utf-8")
        g(repo, "add", "-A")
        g(repo, "-c", "user.name=ci", "commit", "-q", "-m", "first", "--author", "ci <ci@example.com>")
        g(repo, "tag", "pub")
        code, res = self.run_tool("gate", repo, "--names-dir", nd, "--base", "pub")
        self.assertEqual((code, res["pass"]), (0, True))
        self.assertIn("empty", res["names_warning"])

    def test_result_file_is_private(self):
        for name, before in (("new.json", False), ("old.json", True)):
            out = Path(self.tmp.name) / name
            if before:
                out.write_text("{}", encoding="utf-8")
                out.chmod(0o644)
            self.run_tool("scan", self.repo, "--names-dir", self.ndir, "--skip", "github,pulls", "--out", out)
            self.assertEqual(oct(out.stat().st_mode & 0o777), "0o600", name)
            self.assertTrue(json.loads(out.read_text(encoding="utf-8"))["ok"])

    def test_clone_failure_is_reported_not_crashed(self):
        t = Path(self.tmp.name)
        code, res = self.run_tool("clone", "file://" + str(t / "no-such.git"), t / "audit_missing")
        self.assertEqual((code, res["ok"], res["error"]), (2, False, "CLONE_FAILED"))
        self.assertFalse((t / "audit_missing").exists())
        empty = t / "empty_origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(empty)], check=True, capture_output=True, env=ENV)
        code, res = self.run_tool("clone", "file://" + str(empty), t / "audit_empty")
        self.assertEqual((code, res["ok"], res["head"]), (0, True, ""))

    def test_names_folder_inside_any_git_repository_is_refused(self):
        other = Path(self.tmp.name) / "other_repo"
        other.mkdir()
        g(other, "init", "-q")
        nd = other / "sub" / "names"
        for cmd in (("scan", self.repo), ("gate", self.repo, "--base", "HEAD~1")):
            code, res = self.run_tool(*cmd, "--names-dir", nd)
            self.assertEqual((code, res["error"]), (3, "NAMES_DIR_IN_GIT"), cmd[0])
        self.assertFalse(nd.exists())

    def test_empty_repository_is_reported_not_crashed(self):
        e = Path(self.tmp.name) / "empty"
        e.mkdir()
        g(e, "init", "-q")
        code, res = scan(e, self.ndir)
        self.assertEqual((code, res.get("empty")), (0, True))

    def test_gate_checks_what_a_push_would_publish(self):
        t = Path(self.tmp.name)
        nd = t / "names3"
        nd.mkdir()
        for f in ("names_auto.txt", "names_manual.txt"):
            (nd / f).write_text((self.ndir / f).read_text(encoding="utf-8"), encoding="utf-8")
        repo = t / "pushrepo"
        repo.mkdir()
        clean_env = dict(ENV, GIT_AUTHOR_NAME="ci", GIT_AUTHOR_EMAIL="ci@example.com")

        def commit(msg, env=ENV):
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, capture_output=True, env=env)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", msg], check=True, capture_output=True, env=env)

        def gate(*x):
            r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "gate", str(repo), "--names-dir", str(nd), "--base", "pub"] + list(x),
                               capture_output=True, text=True, env=ENV)
            return r.returncode, json.loads(r.stdout), r.stdout

        g(repo, "init", "-q", "-b", "main")
        (repo / "README.md").write_text("hello\n", encoding="utf-8")
        commit("first", clean_env)
        g(repo, "tag", "pub")
        self.assertEqual(gate()[:2][0], 0)
        r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "gate", str(repo), "--names-dir", str(nd)], capture_output=True, text=True, env=ENV)
        self.assertEqual((r.returncode, json.loads(r.stdout)["error"]), (3, "BASE_REQUIRED"))  # no origin/main and no --base
        # anything not committed stops the gate
        (repo / "draft.md").write_text("zebra-ledger-pilot\n", encoding="utf-8")
        code, res, _ = gate()
        self.assertEqual((code, res["error"]), (2, "WORKTREE_NOT_CLEAN"))
        (repo / "draft.md").unlink()
        # a name that was added and removed again, a commit message and the author are all published by a push
        (repo / "leak.md").write_text("zebra-ledger-pilot\n", encoding="utf-8")
        commit("work for quokkatech")
        (repo / "leak.md").unlink()
        commit("clean up", clean_env)
        code, res, _ = gate()
        self.assertEqual(code, 10)
        wheres = sorted(set(f["where"] for f in res["new"]))
        self.assertEqual(wheres, ["new_author", "new_commit", "new_commit_message"])
        self.assertEqual(res["new_commits"], 2)
        r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "gate", str(repo), "--names-dir", str(nd), "--base", "HEAD"], capture_output=True, text=True, env=ENV)
        self.assertEqual((r.returncode, json.loads(r.stdout)["error"]), (3, "BASE_NOT_PUBLISHED"))  # HEAD itself is not public yet
        g(repo, "tag", "-a", "zebra-ledger-pilot-v1", "-m", "release for quokkatech")
        code, res, _ = gate()
        self.assertIn("new_tag", [f["where"] for f in res["new"]])
        g(repo, "tag", "-d", "zebra-ledger-pilot-v1")
        # accepting needs an explicit scope, and only records a decision
        code, res, _ = gate("--accept", "note")
        self.assertEqual((code, res["error"]), (3, "SAY_WHAT_TO_ACCEPT"))
        code, res, _ = gate("--accept", "owner decided 2099-01-02", "--all")
        self.assertEqual(code, 0)
        self.assertNotIn("pass", res)
        self.assertEqual(gate()[0], 0)
        # a different address with the same masked form is still new
        (repo / "mail.md").write_text("amy@" "zzcorp-mail.test.jp\n", encoding="utf-8")
        commit("mail", clean_env)
        self.assertEqual(gate()[0], 10)
        gate("--accept", "owner decided", "--only", "email")
        self.assertEqual(gate()[0], 0)
        (repo / "mail.md").write_text("amy@" "zzcorp-mail.test.jp\nann@" "zzcorp-mail.test.jp\n", encoding="utf-8")
        commit("mail 2", clean_env)
        code, res, _ = gate()
        self.assertEqual((code, sorted(set((f["kind"], f["where"]) for f in res["new"]))), (10, [("email", "main"), ("email", "new_commit")]))
        gate("--accept", "owner decided", "--only", "email")
        # a second secret in a file whose first secret was accepted is still new
        rnd, al = random.Random(23), string.ascii_letters + string.digits
        mk = lambda: "-----BEGIN RSA PRIV" "ATE KEY-----\n" + "\n".join("".join(rnd.choice(al) for _ in range(64)) for _ in range(6)) + "\n-----END RSA PRIV" "ATE KEY-----\n"  # noqa: E731
        k1, k2 = mk(), mk()
        (repo / "keys.txt").write_text(k1, encoding="utf-8")
        commit("k1", clean_env)
        code, res, out = gate()
        self.assertEqual((code, [f["kind"] for f in res["new"]]), (10, ["secret"]))
        self.assertNotIn(k1.split("\n")[1], out)
        gate("--accept", "test key", "--only", "secret")
        self.assertEqual(gate()[0], 0)
        (repo / "keys.txt").write_text(k1 + "\n" + k2, encoding="utf-8")
        commit("k2", clean_env)
        code, res, _ = gate()
        self.assertEqual((code, [f["kind"] for f in res["new"]]), (10, ["secret"]))
        # no name list: never a pass
        r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "gate", str(repo), "--names-dir", str(t / "names_none"), "--base", "pub"],
                           capture_output=True, text=True, env=ENV)
        self.assertEqual(r.returncode, 2)

    def test_scan_does_not_write_into_repo(self):
        out = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "--ignored"], capture_output=True, text=True).stdout
        self.assertEqual(out, "")


class BuildNamesTest(unittest.TestCase):
    def test_build_from_folders_and_refuse_git_dir(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "ws"
            (root / "Flow" / "209901" / "2099-01-02" / "zebra-ledger-pilot").mkdir(parents=True)
            (root / "Flow" / "209901" / "2099-01-02" / "notes").mkdir()
            (root / "Stock" / "programs" / "Quokka").mkdir(parents=True)
            out = Path(d) / "names"
            allow = Path(d) / "allow.txt"
            allow.write_text("notes\n")
            res = build_names.build(root, root / "missing.db", out, allow)
            auto = (out / "names_auto.txt").read_text()
            self.assertIn("slug\tzebra-ledger-pilot", auto)
            self.assertIn("slug\tquokka", auto)
            self.assertIn("datefolder\t209901/2099-01-02/zebra-ledger-pilot", auto)
            self.assertNotIn("slug\tnotes", auto)
            self.assertFalse(res["registry_read"])
            self.assertEqual(oct(out.stat().st_mode & 0o777), "0o700")
            self.assertEqual(oct((out / "names_auto.txt").stat().st_mode & 0o777), "0o600")
            (root / ".git").mkdir()
            self.assertEqual(build_names.main(["--root", str(root), "--names-dir", str(root / "x")]), 3)

    def workspace(self, d, sql=(), init=None):
        """-> (root, db, names folder). The registry is made by the given SQL, or by init(con)."""
        root = Path(d) / "ws"
        db = root / ".claude" / "db" / "ai_plc.db"
        db.parent.mkdir(parents=True)
        con = sqlite3.connect(str(db))
        if init:
            init(con)
        for q in sql:
            con.execute(q)
        con.commit()
        con.close()
        return root, db, Path(d) / "names"

    def repo_with(self, d, text):
        repo = Path(d) / "repo"
        repo.mkdir()
        g(repo, "init", "-q", "-b", "main")
        (repo / "README.md").write_text(text, encoding="utf-8")
        g(repo, "add", "-A")
        g(repo, "commit", "-q", "-m", "first", "--author", "ci <ci@example.com>")
        g(repo, "tag", "pub")
        return repo

    def test_registry_made_by_the_installer_is_read(self):
        init_db = load_init_db()
        if init_db is None:
            self.skipTest("init_db.py is not next to this skill")
        with tempfile.TemporaryDirectory() as d:
            root, db, out = self.workspace(d, ["insert into projects(scope_id, name) values ('L-" "0412', '星見手順書の目次づくり')"], init_db.create_schema)
            res = build_names.build(root, db, out, Path(d) / "allow.txt")
            auto = (out / "names_auto.txt").read_text(encoding="utf-8")
            self.assertIn("name\t星見手順書の目次づくり", auto)
            self.assertIn("scope\tl-" "0412", auto)
            self.assertTrue(res["registry_read"])
            code, found = scan(self.repo_with(d, "plan: 星見手順書の目次づくり\n"), out, "--skip", "github,pulls")
            self.assertEqual(code, 10)
            self.assertIn("星見手順書の目次づくり", [f["match"] for f in found["findings"]])

    def test_registry_with_only_some_columns_or_no_rows_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            root, db, out = self.workspace(d, [
                "create table projects(scope_id text, name text, sync_uid text)",
                "insert into projects values ('L-" "0412', '星見手順書の目次づくり', 'prj_0a1b2c3d-1111-2222-3333-444455556666')",
                "create table programs(program_uid text, display_name text)", "insert into programs values ('prg_0a1b2c3d', '名札づくりの会')"])
            res = build_names.build(root, db, out, Path(d) / "allow.txt")
            auto = (out / "names_auto.txt").read_text(encoding="utf-8")
            for line in ("name\t星見手順書の目次づくり", "id\tprj_0a1b2c3d-1111", "name\t名札づくりの会"):
                self.assertIn(line, auto)
            self.assertEqual((res["registry_read"], res["registry_error"]), (True, None))
        with tempfile.TemporaryDirectory() as d:
            root, db, out = self.workspace(d, ["create table projects(scope_id text, name text)"])
            res = build_names.build(root, db, out, Path(d) / "allow.txt")
            self.assertEqual((res["registry_read"], res["registry_projects"], res["registry_error"]), (True, 0, None))  # empty, not unreadable

    def test_registry_that_cannot_be_read_never_passes(self):
        ok = "create table projects(scope_id text, name text)"
        for sql, word in (([], "projects"), (["create table projects(scope_id text, title text)"], "name"),
                          ([ok, "create table programs(program_uid text, title text)"], "display_name"),
                          ([ok, "create table business_projects(business_uid text)"], "display_name"), (None, "file is not a database")):
            with self.subTest(sql=sql), tempfile.TemporaryDirectory() as d:
                root, db, out = self.workspace(d, sql or [])
                if sql is None:
                    db.write_bytes(b"not a database " * 100)
                r = subprocess.run([sys.executable, str(HERE / "build_names.py"), "--root", str(root), "--db", str(db), "--names-dir", str(out)],
                                   capture_output=True, text=True)
                res = json.loads(r.stdout)
                self.assertEqual((r.returncode, res["ok"], res["registry_read"]), (2, False, False), r.stderr)
                self.assertIn(word, res["registry_error"])
                (out / "names_manual.txt").write_text("山吹さん\n", encoding="utf-8")  # names written by hand do not hide it
                repo = self.repo_with(d, "hello\n")
                code, found = scan(repo, out, "--skip", "github,pulls")
                self.assertEqual((code, found["not_run_blocking"]), (2, ["names"]))
                self.assertIn(word, found["not_run"]["names"])
                r = subprocess.run([sys.executable, str(HERE / "leak_check.py"), "gate", str(repo), "--names-dir", str(out), "--base", "pub"],
                                   capture_output=True, text=True, env=ENV)
                self.assertEqual((r.returncode, json.loads(r.stdout)["pass"]), (2, False))

    def test_registry_that_is_not_there_is_said(self):
        with tempfile.TemporaryDirectory() as d:
            root, out = Path(d) / "ws", Path(d) / "names"
            root.mkdir()
            env = {k: v for k, v in os.environ.items() if k != "AIPLC_DB"}
            cmd = [sys.executable, str(HERE / "build_names.py"), "--root", str(root), "--names-dir", str(out)]
            r = subprocess.run(cmd, capture_output=True, text=True, env=env)
            res = json.loads(r.stdout)
            self.assertEqual((r.returncode, res["registry_read"], res["registry_error"]), (0, False, None))  # a workspace without a registry is fine
            self.assertIn("not found", res["registry_note"])
            r = subprocess.run(cmd + ["--db", str(root / "typo.db")], capture_output=True, text=True, env=env)
            self.assertEqual((r.returncode, "not found" in json.loads(r.stdout)["registry_error"]), (2, True))  # a file that was named must exist

    def test_the_place_looked_for_follows_the_installed_environment(self):
        for name in (".claude", ".cursor"):
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                (Path(d) / name / "db").mkdir(parents=True)
                self.assertEqual(build_names.find_db(Path(d)), (Path(d) / name / "db" / "ai_plc.db", False))

    def test_file_of_extra_names_that_is_not_there_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "names"
            out.mkdir()
            (out / "names_auto.txt").write_text("name\t星見手順書の目次づくり\n", encoding="utf-8")
            code, found = scan(self.repo_with(d, "hello\n"), out, "--skip", "github,pulls", "--extra-names", str(Path(d) / "typo.txt"))
            self.assertEqual((code, found["not_run_blocking"]), (2, ["names"]))
            self.assertIn("typo.txt", found["not_run"]["names"])

    def test_no_machine_specific_path_in_skill_files(self):
        home = str(Path.home())
        for p in HERE.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".md", ".txt"):
                self.assertNotIn(home, p.read_text(encoding="utf-8"), p.name)


if __name__ == "__main__":
    unittest.main()
