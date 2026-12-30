"""PPMBar のテスト。架空のプロジェクトを一時フォルダに作る。画面は開かない。

    python3 -m unittest discover -s experimental/ppm-bar/tests

Swift の部分は macOS と swiftc があるときだけ動く（無ければ skip）。
"""
import contextlib
import io
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
sys.path.insert(0, str(TOOL))
import build  # noqa: E402

HAS_SWIFT = sys.platform == "darwin" and shutil.which("xcrun") and not subprocess.run(
    ["xcrun", "--find", "swiftc"], capture_output=True).returncode
# checkout の core/skills か、コピーした先のプロジェクトの .claude/skills・.cursor/skills
SKILLS = next((b / s for b in list(TOOL.parents)[:3] for s in ("core/skills", ".claude/skills", ".cursor/skills")
               if (b / s / "ppm" / "ppm_state.py").is_file()), None)
TODO = """# TODO

## 進行中の仕事

### 主軸

- [ ] 受付の手順書
- [ ] 名札づくり

## 進行中の私生活

- [ ] 本棚の整理

## 待ち／要確認

- 受付の手順書：目次はこの順でよいか（1/20 08:50 から答え待ち）
"""
PLAN = """# WillDo
## 1. First Task
- [x] 目次を書く :30
## 4. TODOから
- [ ] 名札の紙を選ぶ :10
"""


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.repo = self.dir / "project"
        self.repo.mkdir()

    def fake_script(self):
        script = self.repo / ".claude/skills/ppm/ppm_state.py"
        script.parent.mkdir(parents=True)
        script.write_text("", encoding="utf-8")

    def run_build(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = build.main(list(args))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()


class BuildArgumentTest(Project):
    def test_repo_is_required(self):
        code, _, err = self.run_build()
        self.assertEqual(code, 2)
        self.assertIn("--repo", err)

    def test_project_without_ppm_state_stops(self):
        code, _, err = self.run_build("--repo", str(self.repo), "--out", str(self.dir / "out"))
        self.assertEqual(code, 2)
        self.assertIn("ppm_state.py が無い", err)
        self.assertFalse((self.dir / "out").exists())

    def test_python_without_yaml_or_missing_stops(self):
        self.fake_script()
        bad = self.dir / "python-without-yaml"
        bad.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        bad.chmod(0o755)
        for python, word in ((bad, "PyYAML"), (self.dir / "none", "起動できない")):
            with self.subTest(python=python.name):
                code, _, err = self.run_build("--repo", str(self.repo), "--out", str(self.dir / "out"), "--python", str(python))
                self.assertEqual(code, 2)
                self.assertIn(word, err)
                self.assertFalse((self.dir / "out").exists())

    def test_titles_need_permission_by_default(self):
        """--scope を書かなければ、設定で許した案件の題名だけを出す形で作る。full は選んだときだけ。"""
        self.fake_script()
        for args, want in (((), "work"), (("--scope", "work"), "work"), (("--scope", "full"), "full")):
            seen = []
            with self.subTest(args=args), mock.patch.object(build.sys, "platform", "darwin"), \
                    mock.patch.object(build, "python_path", return_value="/opt/python3"), \
                    mock.patch.object(build.subprocess, "run"), \
                    mock.patch.object(build, "info", side_effect=lambda repo, python, scope: seen.append(scope) or {}):
                code, _, err = self.run_build("--repo", str(self.repo), "--out", str(self.dir / "out"), *args)
                self.assertEqual((code, seen), (0, [want]), err)

    def test_info_holds_what_was_given(self):
        d = build.info(self.repo, "/opt/python3", "work")
        self.assertEqual((d["PPMRoot"], d["PPMPython"], d["PPMScope"]), (str(self.repo), "/opt/python3", "work"))
        self.assertEqual(d["PPMBarVersion"], (TOOL / "VERSION").read_text(encoding="utf-8").strip())


@unittest.skipUnless(HAS_SWIFT, "macOS の swiftc が無い")
class SwiftTest(Project):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.binary = Path(tmp.name) / "CoreTests"
        done = subprocess.run(["xcrun", "swiftc", str(TOOL / "Core.swift"), str(HERE / "CoreTests.swift"), "-o", str(cls.binary)],
                              capture_output=True, text=True)
        if done.returncode:
            raise AssertionError(done.stderr[-4000:])

    def test_core(self):
        done = subprocess.run([str(self.binary), sys.executable], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("PASS", done.stdout)

    @unittest.skipUnless(SKILLS, "ppm のスキルが無い")
    def test_reads_the_real_ppm_state(self):
        for name in SKILLS.iterdir():
            if name.name == "ppm" or name.name.startswith("ppm-"):
                shutil.copytree(name, self.repo / ".claude/skills" / name.name, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        day = date.today()
        plan = self.repo / "Flow" / day.strftime("%Y%m") / day.isoformat() / "will_do.md"
        plan.parent.mkdir(parents=True)
        plan.write_text(PLAN, encoding="utf-8")
        (self.repo / "todo").mkdir()
        (self.repo / "todo/todo.md").write_text(TODO, encoding="utf-8")
        before = sorted(p for p in self.repo.rglob("*"))
        env = {k: v for k, v in os.environ.items() if k != "AIPLC_DB"}
        for scope, tail in (("full", "題名 3 | 行 2"), ("work", "題名 0 | 行 -1")):
            with self.subTest(scope=scope):
                done = subprocess.run([str(self.binary), sys.executable, "--load", str(self.repo), scope],
                                      capture_output=True, text=True, env=env)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(done.stdout.strip(),
                                 f"{scope} | {day.isoformat()} | 進行中 3 · 答え待ち 1 · 今日の計画 1/2 | {tail}")
        self.assertEqual(sorted(p for p in self.repo.rglob("*")), before)

    def test_app_is_built_and_signed(self):
        self.fake_script()
        out = self.dir / "out"
        done = subprocess.run([sys.executable, str(TOOL / "build.py"), "--repo", str(self.repo), "--out", str(out)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        app = out / "PPM.app"
        self.assertEqual(done.stdout.strip(), str(app))
        with (app / "Contents/Info.plist").open("rb") as f:
            info = plistlib.load(f)
        self.assertEqual((info["PPMRoot"], info["PPMScope"]), (str(self.repo), "work"))
        self.assertTrue(os.access(app / "Contents/MacOS" / info["CFBundleExecutable"], os.X_OK))
        self.assertEqual(subprocess.run(["codesign", "--verify", "--strict", str(app)], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
