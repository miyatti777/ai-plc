import contextlib, hashlib, io, json, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parents[1] / "Tools"
sys.path.insert(0, str(TOOLS))
import handoff, restricted, settings
import progress_form as form

GOOD = {"base_url": "https://llm.example.test:8089/v1", "model": "my-model"}


class Settings(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()

    def write(self, text):
        (self.root / ".ai-plc").mkdir(exist_ok=True)
        (self.root / ".ai-plc/config.yaml").write_text(text, encoding="utf-8")

    def run_main(self, *a):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            rc = settings.main(["--root", str(self.root), *a])
        return rc, out.getvalue()

    def test_missing_settings_only_guide(self):
        self.assertEqual(self.run_main(), (0, settings.GUIDE + "\n"))
        for text in ("", "ppm: {}\n", "local_llm:\n", "local_llm:\n  model: a\n"):
            self.write(text)
            self.assertEqual(self.run_main(), (0, settings.GUIDE + "\n"))
        self.assertEqual(self.run_main("--setup", "a", "b"), (0, "null\n"))

    def test_show_never_reads_the_key(self):
        key = self.root / "key"
        key.write_text("DUMMY-KEY", encoding="utf-8")
        self.write(f"local_llm:\n  base_url: http://127.0.0.1:11434/v1\n  model: my-model\n  api_key_file: {json.dumps(str(key))}\n  ca_file: {json.dumps(str(self.root / 'none.pem'))}\n")
        for a in ((), ("--setup", "a", "b")):
            rc, out = self.run_main(*a)
            self.assertEqual(rc, 0)
            self.assertNotIn("DUMMY-KEY", out)
        self.assertIn("ca_file のファイルが無い", self.run_main()[1])

    def test_bad_settings_stop(self):
        self.write("local_llm: [\n")
        self.assertEqual(self.run_main()[0], 1)
        for change in ({"base_url": "ftp://127.0.0.1/"}, {"base_url": "http://llm.example.test/v1"}, {"base_url": "https://u:p" "@llm.example.test/v1"},
                       {"base_url": "https://a;b/v1"}, {"base_url": "https://$(id)/v1"}, {"base_url": "https://llm.example.test:x/v1"}, {"base_url": "https://8.8.8.8/v1"},
                       *({"base_url": f"https://{h}/v1", "allow_http": True} for h in ("134744072", "8.8.2056", "8.525320", "0x8080808", "0x8.8.8.8", "8.8.8.0x8", "08.8.8.8", "a.1")),
                       {"base_url": 1}, {"model": ""}, {"model": "a\nb"}, {"context": "1"}, {"output": 0}, {"context": True}, {"reasoning_effort": "max"}, {"allow_http": "yes"},
                       {"api_key_file": "key"}, {"api_key_file": "~/a}b"}, {"work_dir": None}, {"colour": "blue"}):
            with self.subTest(change), self.assertRaises(settings.Bad):
                settings.check({**GOOD, **change})
        for change in ({"base_url": "http://localhost:1/v1"}, {"base_url": "http://127.0.0.1:1/v1"}, {"base_url": "http://llm.example.test/v1", "allow_http": True}):
            settings.check({**GOOD, **change})

    def test_unknown_place_is_noticed(self):
        for host, known in (("127.0.0.1", True), ("localhost", True), ("192.168." "0.2", True), ("mac-mini.local", True), ("mac-mini", True),
                            ("llm.example.test", False), ("api.example.com", False)):
            s = settings.check({**GOOD, "base_url": f"https://{host}/v1"})
            with self.subTest(host):
                self.assertEqual(settings.notice(s) is None, known)
        self.write("local_llm:\n  base_url: https://api.example.com/v1\n  model: m\n")
        self.assertIn("注意: このサーバーへ資料を送る: https://api.example.com/v1", self.run_main()[1])
        r = subprocess.run([sys.executable, str(TOOLS / "settings.py"), "--root", str(self.root), "--setup", "a", "b"], capture_output=True, text=True)
        self.assertIn("open", json.loads(r.stdout))
        self.assertIn("api.example.com", r.stderr)

    def test_opencode(self):
        s = settings.check(dict(GOOD))
        d = json.loads(settings.opencode(s, None))
        self.assertEqual((d["enabled_providers"], d["model"], d["permission"]["*"], d["permission"]["edit"]), (["local-llm"], "local-llm/my-model", "deny", "ask"))
        p = d["provider"]["local-llm"]
        self.assertEqual(p["options"], {"baseURL": GOOD["base_url"]})
        self.assertNotIn("reasoning", p["models"]["my-model"])
        d = json.loads(settings.opencode(settings.check({**GOOD, "reasoning_effort": "low"}), "~/k"))["provider"]["local-llm"]
        self.assertEqual((d["options"]["apiKey"], d["models"]["my-model"]["options"]), ("{file:~/k}", {"reasoningEffort": "low"}))

    def test_openers_are_valid_shell(self):
        if not Path("/bin/zsh").exists():
            self.skipTest("zsh が無い")
        for ca in (None, "~/with space/it's.pem"):
            s = settings.check({**GOOD, "ca_file": ca})
            for text in (settings.normal_opener(s), settings.for_setup(s, "Applications/OpenWork.app", ".config/local-llm/")["open"]):
                r = subprocess.run(["/bin/zsh", "-fn"], input=text, capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stderr), (0, ""), text)
                self.assertIn("--proxy-bypass-list=llm.example.test;127.0.0.1;localhost", text)
                self.assertEqual("NODE_EXTRA_CA_CERTS" in text, bool(ca))
        self.assertIn("N=127.0.0.1,localhost\n", settings.normal_opener(settings.check({**GOOD, "base_url": "http://127.0.0.1:1/v1"})))


class Bundle(unittest.TestCase):
    def test_hash_list_is_current(self):
        """setup.sha256 が、setup_localllm.py の使うファイル全部の今の中身と合っているか"""
        listed = dict(reversed(l.split("  ", 1)) for l in (TOOLS / "setup.sha256").read_text(encoding="utf-8").splitlines())
        names = ["../Kit/AGENTS.md", "check_case.py", "local_side.py", "progress_form.py", "settings.py", "setup_localllm.py", "selftest/frame.json", "selftest/memo.md"]
        names += [f"vendor/yaml/{p.name}" for p in (TOOLS / "vendor/yaml").iterdir() if p.suffix == ".py" or p.name == "LICENSE"]
        self.assertEqual(listed, {n: hashlib.sha256((TOOLS / n).read_bytes()).hexdigest() for n in names})

    def test_selftest_frame_matches_layer(self):
        y = restricted.layer(TOOLS / "selftest/layer")
        frame = form.read_json(TOOLS / "selftest/frame.json", "枠")
        self.assertEqual(restricted.frame(y, ["T001"], frame["given"]), frame)

    def test_setup_needs_isolated_and_root(self):
        run = lambda *a: subprocess.run([sys.executable, *a, str(TOOLS / "setup_localllm.py")], capture_output=True, text=True)
        self.assertIn("-I を付けて", run().stderr)
        self.assertIn("sudo を付けて", run("-I").stdout)

    def test_works_without_pyyaml(self):
        code = ("import sys\nclass No:\n    def find_spec(self, name, path=None, target=None):\n"
                "        if name == 'yaml' and not any(p.endswith('vendor') for p in sys.path): raise ImportError(name)\n"
                "sys.meta_path.insert(0, No())\nsys.path = [p for p in sys.path if 'site-packages' not in p]\n"
                f"sys.dont_write_bytecode = True\nsys.path.insert(0, {str(TOOLS)!r})\nimport check_case\nprint(check_case.yaml.__file__)")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertIn("vendor", r.stdout, r.stderr)


if __name__ == "__main__":
    unittest.main()
