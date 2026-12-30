"""「状態ごとの列」の表示の回帰テスト。画面のコード（static/index.html）を Node で動かす。合成データだけを使う。"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parents[1] / "static" / "index.html"

HARNESS = r"""
const fs = require("node:fs"), vm = require("node:vm");
const html = fs.readFileSync(process.argv[1], "utf8");
const source = html.match(/<script>\n([\s\S]*?)<\/script>/)[1];
const make = () => ({ innerHTML: "", textContent: "", value: "", dataset: {}, style: {}, scrollLeft: 0, className: "",
  querySelector: () => make(), querySelectorAll: () => [], addEventListener() {}, setAttribute() {}, replaceChildren() {}, focus() {} });
const els = {};
const el = (id) => els[id] ||= make();
const calls = [], store = {};
const ctx = { console, URL, Intl, Date, setTimeout, clearTimeout, setInterval() {}, navigator: {}, location: { hash: "" },
  localStorage: { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } },
  matchMedia: () => ({ matches: false }), window: { addEventListener() {} },
  document: { getElementById: el, addEventListener: (type, fn) => { if (type === "keydown") ctx.keydown = fn; }, querySelectorAll: () => [], activeElement: null, hidden: false },
  fetch: async (path, opts) => { calls.push([path, opts?.method || "GET"]); return new Promise(() => {}); } };
vm.createContext(ctx);
const input = JSON.parse(fs.readFileSync(0, "utf8"));
ctx.input = input; ctx.out = {};
vm.runInContext(source + `
;st.data = input.data; st.group = "board"; Object.assign(st, input.state || {});
renderList();
out.rows = $("rows").innerHTML; out.board = $("registryMain").className === "board";
out.doubts = Object.fromEntries(st.data.projects.map((p) => [p.scope_id, doubts(p)]));
savePrefs();`, ctx);
Promise.resolve(input.script && vm.runInContext(`(async () => { ${input.script} })()`, ctx)).then(() =>
  process.stdout.write(JSON.stringify({ ...ctx.out, calls, prefs: JSON.parse(store["rv-prefs"]) })));
"""


def project(sid, status="active", **kw):
    p = {"scope_id": sid, "name": f"{sid} の名前", "status": status, "parent_scope": None, "deadline": None, "start_date": "2026-12-01",
         "activity": {"kind": "local_save", "at": "2026-12-20T10:00:00+09:00", "epoch_ms": 1, "source": "backlog.yaml"},
         "layer_path": f"Flow/{sid}", "intent_status": status, "status_mismatch": False, "progress": {"done": 1, "total": 3},
         "issues": 0, "tidy": None, "confidential": False, "hash_id": "C-" + sid[-4:] + "hash",
         "classification": None, "membership": None}
    return {**p, **kw}


STALE = {"days": 40, "all_done": False, "recurring": False, "total": 5, "open": 2}


@unittest.skipUnless(shutil.which("node"), "Node is required for UI checks")
class BoardTests(unittest.TestCase):
    def render(self, projects, waiting=None, script=None, **state):
        data = {"projects": projects, "membership": None, "generated_at": "2026-12-22T10:00:00", "waiting": waiting or [], "waiting_error": False}
        r = subprocess.run(["node", "-e", HARNESS, str(HTML)], input=json.dumps({"data": data, "state": state, "script": script}), text=True, capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    @staticmethod
    def column(rows, status):
        return rows.split(f'data-status="{status}"', 1)[1].split("</section>", 1)[0]

    def test_every_status_has_its_column(self):
        sts = ["planned", "active", "paused", "completed", "cancelled"]
        out = self.render([project(f"L-{s}", s) for s in sts])
        self.assertTrue(out["board"])
        for s in sts:  # status の絞り込み（初期値 active）に関係なく全部並ぶ
            self.assertEqual([x for x in sts if f'data-sid="L-{x}"' in self.column(out["rows"], s)], [s])
        self.assertEqual(out["prefs"]["group"], "board")

    def test_doubtful_projects_are_separated_with_reason(self):
        out = self.render([
            project("L-ok"), project("L-stale", tidy=STALE), project("L-nofolder", layer_path=None),
            project("L-idea", "planned", layer_path=None),
            project("L-open", "completed", status_mismatch=True, intent_status="active")])
        self.assertEqual({k for k, v in out["doubts"].items() if v}, {"L-stale", "L-nofolder", "L-open"})
        plain, doubt = self.column(out["rows"], "active").split("<h3", 1)
        self.assertIn("L-ok", plain)
        self.assertNotIn('data-sid="L-stale"', plain)
        self.assertIn('data-sid="L-stale"', doubt)
        self.assertIn("40日前から更新なし", doubt)
        self.assertIn("案件の記録では「進行中」", self.column(out["rows"], "completed"))

    def test_sharing_hides_confidential_projects(self):
        ps = [project("L-secret", confidential=True, name="伏せる仕事", deadline="2026-12-31", tidy=STALE),
              project("L-child", parent_scope="L-secret"), project("L-open")]
        wait = [{"scope": "L-secret", "name": "伏せる仕事", "question": "伏せる質問", "since": "12/22 10:00"}]
        shown = self.render(ps, wait)["rows"]
        self.assertIn("伏せる仕事", shown)
        self.assertIn("親の案件: 伏せる仕事", shown)
        rows = self.render(ps, wait, share=True)["rows"]
        for leak in ("伏せる", ">L-secret", "12/31", "40日", "親の案件"):
            self.assertNotIn(leak, rows)
        self.assertIn("C-crethash", rows)
        self.assertIn("L-open の名前", rows)

    def test_long_columns_are_cut_and_countable(self):
        out = self.render([project(f"L-{i:03d}") for i in range(45)])
        col = self.column(out["rows"], "active")
        self.assertEqual(col.count('data-testid="board-card"'), 20)
        self.assertIn("あと25件。次の20件を表示", col)
        self.assertIn("45件", col)

    def test_names_are_escaped_and_nothing_can_be_moved(self):
        out = self.render([project("L-x", name="<img src=x onerror=alert(1)>")])
        self.assertNotIn("<img", out["rows"])
        for word in ("draggable", "ondrop", "<select", "<input"):
            self.assertNotIn(word, out["rows"])
        self.assertTrue(all(m == "GET" for _, m in out["calls"]))

    def test_detail_opens_closes_and_never_shows_another_project(self):
        out = self.render([project("L-a"), project("L-b")], script="""
          const wait = {}, paths = [];
          api = (path) => { paths.push(path); return new Promise((ok, ng) => { wait[path.split("/").pop()] = { ok, ng }; }); };
          renderDetail = () => { $("detail").innerHTML = "詳細:" + st.detail.scope_id; };
          const shown = () => $("detail").innerHTML, toggle = () => $("groupMode").onchange({ target: { value: "board" } });
          let job = openDetail("L-a"); wait["L-a"].ok({ scope_id: "L-a" }); await job;
          out.opened = shown(); out.open = $("registryMain").className;
          job = openDetail("L-b"); toggle(); out.loading = shown();
          wait["L-b"].ng(new Error("失敗")); await job; toggle(); out.failed = shown();
          const slow = openDetail("L-a"), late = wait["L-a"]; job = openDetail("L-b");
          wait["L-b"].ok({ scope_id: "L-b" }); await job; late.ok({ scope_id: "L-a" }); await slow; out.overtaken = shown();
          const esc_ = (extra) => keydown({ key: "Escape", target: { closest: () => null }, ...extra });
          esc_({ isComposing: true }); esc_({ target: { closest: () => ({}) } }); out.typing = st.sel;
          esc_({}); out.closed = [st.sel, $("registryMain").className]; out.paths = paths;""")
        self.assertEqual((out["opened"], out["open"]), ("詳細:L-a", "board open"))
        self.assertIn("読み込み中", out["loading"])
        self.assertIn("読み込みに失敗しました: 失敗", out["failed"])
        self.assertEqual(out["overtaken"], "詳細:L-b")
        self.assertEqual(out["typing"], "L-b")
        self.assertEqual(out["closed"], [None, "board"])
        self.assertEqual(out["paths"], ["/api/projects/L-a", "/api/projects/L-b"] * 2)


if __name__ == "__main__":
    unittest.main()
