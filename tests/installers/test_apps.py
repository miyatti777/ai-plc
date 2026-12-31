#!/usr/bin/env python3
"""The viewers and tools under experimental/ that every install adds unless --without-apps is given.

    python3 tests/installers/test_apps.py -v

Targets live under a temporary directory. Nothing in the apps is started.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))
import ai_plc_apps as apps  # noqa: E402

TOOLS = {"tools/BacklogLive", "tools/YamlViewer", "tools/FlowViewer", "tools/plc-flow", "tools/PPMBar", "tools/XIngest"}
EXPECTED = {
    "cc": TOOLS | {".claude/db/registry_viewer", ".claude/db/decision_inbox"},
    "codex": TOOLS | {".claude/db/registry_viewer"},
    "cursor": TOOLS | {".cursor/db/registry_viewer"},
    "both": TOOLS | {".claude/db/registry_viewer", ".claude/db/decision_inbox", ".cursor/db/registry_viewer"},
}
EXPECTED["all"] = EXPECTED["both"]
ALL_TARGETS = {target for _, _, target, _ in apps.PLACES}
SOURCE_OF = {target: folder for _, folder, target, _ in apps.PLACES}


def run(script: str, root: Path, mode: str, *extra: str, dist: Path = REPO) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(["bash", str(dist / script), mode, "--target", str(root), *extra], env=env, text=True,
                          capture_output=True, timeout=180, check=False)


@contextlib.contextmanager
def target():
    with tempfile.TemporaryDirectory(prefix="ai-plc-apps-") as name:
        root = Path(name).resolve()
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        yield root


def manifest(root: Path) -> dict:
    return json.loads((root / ".ai-plc-install-manifest").read_text())


def present(root: Path) -> set[str]:
    """Targets that hold files. The installer keeps `<path>.bak.<utc>.<n>` copies, as it does for core files."""
    return {t for t in ALL_TARGETS if any(p.is_file() and ".bak." not in p.name and p.name != "mine.txt" for p in (root / t).rglob("*"))}


def hand_copy(root: Path, folder: str, where: str) -> Path:
    """`cp -R experimental/<folder> <target>`, tests included, as the READMEs described before."""
    (root / where).parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO / "experimental" / folder, root / where, ignore=shutil.ignore_patterns("__pycache__"))
    return root / where


class AppsTest(unittest.TestCase):
    def ok(self, result: subprocess.CompletedProcess[str]) -> subprocess.CompletedProcess[str]:
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result

    def test_file_list_matches_repository(self) -> None:
        for folder, names in apps.FILES.items():
            base = REPO / "experimental" / folder
            found = {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}
            found = {n for n in found if not {"tests", "__pycache__", "build"} & set(n.split("/"))
                     and Path(n).name not in (".gitignore", ".DS_Store")}
            self.assertEqual(set(names), found, folder)

    def test_each_mode_installs_reinstalls_and_uninstalls(self) -> None:
        for mode, expected in EXPECTED.items():
            with self.subTest(mode=mode), target() as root:
                self.ok(run("install.sh", root, mode))
                self.assertEqual(present(root), expected)
                for where in expected:
                    for name in apps.FILES[SOURCE_OF[where]]:
                        self.assertEqual((root / where / name).read_bytes(),
                                         (REPO / "experimental" / SOURCE_OF[where] / name).read_bytes())
                self.assertIn("0 changed file", self.ok(run("install.sh", root, mode)).stdout)
                self.assertFalse((root / ".claude/settings.local.json").exists())   # no hook, nothing scheduled
                self.assertFalse((root / ".claude/flows").exists())
                self.ok(run("uninstall.sh", root, mode))
                self.assertEqual(present(root), set())

    def test_without_apps_leaves_out_and_takes_out(self) -> None:
        for mode in EXPECTED:
            with self.subTest(mode=mode), target() as root:
                self.ok(run("install.sh", root, mode, "--without-apps"))
                self.assertEqual(present(root), set())
                self.assertFalse(any(apps.is_app(c) for c in manifest(root)["components"]))
                self.ok(run("install.sh", root, mode))
                self.assertEqual(present(root), EXPECTED[mode])
                mine = [p for p in (root / t / "mine.txt" for t in EXPECTED[mode])]
                for p in mine:
                    p.write_text("user\n")
                self.ok(run("install.sh", root, mode, "--without-apps"))
                self.assertFalse(any(apps.is_app(i["component"]) for i in manifest(root)["managed_files"].values()))
                self.assertFalse(any(apps.is_app(c) for c in manifest(root)["components"]))
                self.assertTrue(all(p.is_file() for p in mine))

    def test_environments_share_the_tools(self) -> None:
        for first, second in (("cc", "codex"), ("codex", "cc"), ("cc", "cursor"), ("cursor", "codex")):
            with self.subTest(first=first, second=second), target() as root:
                self.ok(run("install.sh", root, first))
                self.ok(run("install.sh", root, second))
                self.assertEqual(present(root), EXPECTED[first] | EXPECTED[second])
                self.ok(run("install.sh", root, second, "--without-apps"))   # the other environment still uses them
                self.assertLessEqual(EXPECTED[first], present(root))
                for name, item in manifest(root)["components"].items():
                    if apps.is_app(name):
                        self.assertNotIn(second, item["owners"])
                self.ok(run("uninstall.sh", root, first))
                self.assertEqual(present(root), set())

    def test_hand_copies_are_taken_over(self) -> None:
        with target() as root:
            for folder, where in (("registry-viewer", ".claude/db/registry_viewer"), ("backlog-live", "tools/BacklogLive")):
                hand_copy(root, folder, where)
            vocab = root / ".claude/db/registry_viewer/classification_vocab.yaml"
            vocab.write_text("mine: true\n")
            result = self.ok(run("install.sh", root, "cc"))
            self.assertNotIn("[NOTE]", result.stdout)
            self.assertEqual(present(root), EXPECTED["cc"])
            self.assertEqual(vocab.read_text(), "mine: true\n")
            self.assertFalse((root / "tools/BacklogLive/backlog-live").exists())
            self.assertFalse((root / ".claude/db/registry_viewer/registry-viewer").exists())
            self.ok(run("uninstall.sh", root, "cc"))
            self.assertEqual(vocab.read_text(), "mine: true\n")
            self.assertFalse((root / ".claude/db/registry_viewer/server.py").exists())

    def test_hand_copy_of_an_older_release_is_updated(self) -> None:
        old = b"older released server\n"
        with tempfile.TemporaryDirectory(prefix="ai-plc-apps-dist-") as name:
            dist = Path(name) / "dist"
            shutil.copytree(REPO, dist, ignore=shutil.ignore_patterns(".git", "__pycache__", "results"))
            with (dist / apps.KNOWN_RELEASES).open("a") as f:
                f.write(f"{hashlib.sha256(old).hexdigest()}  experimental/registry-viewer/server.py\n")
            for mode, where in (("cc", ".claude/db/registry_viewer"), ("codex", ".claude/db/registry_viewer"),
                                ("cursor", ".cursor/db/registry_viewer")):
                with self.subTest(mode=mode), target() as root:
                    server = hand_copy(root, "registry-viewer", where) / "server.py"
                    server.write_bytes(old)
                    self.ok(run("install.sh", root, mode, dist=dist))
                    self.assertEqual(server.read_bytes(), (REPO / "experimental/registry-viewer/server.py").read_bytes())

    def test_known_releases_cover_every_current_file(self) -> None:
        with apps.safe.SafeRoot(REPO) as source:
            known = apps.known_releases(source)
        self.assertEqual(set(known), {f"experimental/{d}/{n}" for d, names in apps.FILES.items() for n in names})

    def test_edited_copy_or_link_skips_only_that_app(self) -> None:
        for mode in ("cc", "codex"):
            with self.subTest(mode=mode), target() as root, tempfile.TemporaryDirectory() as elsewhere:
                edited = hand_copy(root, "backlog-live", "tools/BacklogLive") / "server.py"
                edited.write_text("mine\n")
                (root / "tools/YamlViewer").symlink_to(elsewhere)
                (root / "tools/XIngest").write_text("a file\n")
                (root / "tools/PPMBar/VERSION").mkdir(parents=True)
                (root / "tools/plc-flow").mkdir()
                os.mkfifo(root / "tools/plc-flow/VERSION")
                dry = run("install.sh", root, mode, "--dry-run")
                self.assertEqual(dry.returncode, 0, dry.stderr)
                self.assertEqual(json.loads(dry.stdout)["conflicts"], [])
                self.assertEqual(dry.stderr.count("[NOTE] tools/"), 5)
                result = self.ok(run("install.sh", root, mode))
                notes = [line for line in result.stdout.splitlines() if line.startswith("[NOTE] tools/")]
                self.assertEqual(len(notes), 5, result.stdout)
                self.assertEqual(edited.read_text(), "mine\n")
                self.assertEqual(os.listdir(elsewhere), [])
                self.assertTrue((root / "tools/FlowViewer/server.py").is_file())
                self.assertTrue((root / ".claude/skills/ai-plc/01-collection/SKILL.md").is_file())
                self.assertIn("0 changed file", self.ok(run("install.sh", root, mode)).stdout)
                self.ok(run("uninstall.sh", root, mode))
                self.assertEqual(edited.read_text(), "mine\n")

    def test_backup_modified_replaces_an_edited_copy(self) -> None:
        with target() as root:
            edited = hand_copy(root, "backlog-live", "tools/BacklogLive") / "server.py"
            edited.write_text("mine\n")
            result = self.ok(run("install.sh", root, "cc", "--backup-modified"))
            self.assertIn("[BACKUP] tools/BacklogLive/server.py", result.stdout)
            self.assertNotIn("[BACKUP] tools/BacklogLive/README.md", result.stdout)
            self.assertNotEqual(edited.read_text(), "mine\n")
            self.assertEqual([p.read_text() for p in edited.parent.glob("server.py.bak.*")], ["mine\n"])

    def test_backup_modified_keeps_a_link(self) -> None:
        with target() as root, tempfile.TemporaryDirectory() as elsewhere:
            copy = hand_copy(root, "backlog-live", "tools/BacklogLive")
            (copy / "README.md").write_text("mine\n")
            linked = Path(elsewhere) / "server.py"
            linked.write_text("elsewhere\n")
            (copy / "server.py").unlink()
            (copy / "server.py").symlink_to(linked)
            self.assertIn("[NOTE] tools/BacklogLive", self.ok(run("install.sh", root, "cc", "--backup-modified")).stdout)
            self.assertEqual((linked.read_text(), (copy / "README.md").read_text()), ("elsewhere\n", "mine\n"))

    def test_edited_managed_app_stops_like_any_managed_file(self) -> None:
        with target() as root:
            self.ok(run("install.sh", root, "cc"))
            server = root / "tools/BacklogLive/server.py"
            server.write_text("mine\n")
            for extra in ((), ("--without-apps",)):
                result = run("install.sh", root, "cc", *extra)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("tools/BacklogLive/server.py", result.stderr)
                self.assertEqual(server.read_text(), "mine\n")

    def test_flag_is_install_only(self) -> None:
        with target() as root:
            result = subprocess.run([sys.executable, "-B", str(REPO / "lib/ai_plc_multi_env.py"), "uninstall", "cc",
                                     "--target", str(root), "--without-apps"], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
