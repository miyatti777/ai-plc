"""YamlViewer のテスト（合成の箱を一時フォルダに作って検証する。本物の箱には触らない）。

実行: python3 -m unittest discover -s tools/YamlViewer/tests
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402

HYP = "hypotheses:\n- {id: H1, kind: validation, claim: 合成の主張, status: unknown, sources: [Context/x.md]}\n"
ISS = "charter: {change_conditions: ['[unknown]'], exit_conditions: ['[unknown]']}\nissues:\n- {id: I1, question: 合成の問い, status: open, priority: '[unknown]', owner: '[unknown]', due: undecided, sources: [H1]}\n"
WBS = "wbs:\n- {id: W1, deliverable: 成果, exit_criteria: 条件, owner: x, status: draft, milestone_id: MS1, schedule: {forecast: {start: '2026-01-01', end: '2026-01-02'}}}\n- {id: W1.1, deliverable: 子, exit_criteria: 条件, owner: x, status: draft, milestone_id: MS1}\n"
RM = "roadmap:\n- {id: MS1, milestone: 節目, period: 2026-01-01〜2026-01-31, status: planned, wbs_ids: [W1]}\n"
TODO = "todo:\n- {id: D1, title: やること, status: todo, owner: x, wbs_id: W1, due: '2026-01-05', source: I1}\n"
INTENT = "scope_id: L-TEST\ndisplay_name: 合成の Layer\ngoal: {description: 仮}\n"


def make_box(root: Path, form: str) -> Path:
    layer = root / "202610" / "2026-10-28" / f"box-{form}"
    reg = layer / ("Sheets" if form == "sheets" else "Documents/aipm_project/registers")
    reg.mkdir(parents=True)
    (layer / "intent.yaml").write_text(INTENT.replace("L-TEST", f"L-{form}"), encoding="utf-8")
    for name, body in (("hypotheses", HYP), ("issues", ISS), ("wbs", WBS), ("roadmap", RM), ("todo", TODO)):
        (reg / f"{name}.yaml").write_text(body, encoding="utf-8")
    return layer


# 質問票の見本（aipm-guided のテスト test_registers_v7_questions.py の sample() と同じ形・同じ期待値。架空のパン屋の例）
Q_HYP = """hypotheses:
- {id: H1, kind: problem, claim: 取り置きの電話が仕込みの時間に集中している, status: unknown}
- {id: H2, kind: opportunity, claim: 常連客は前日の夜に頼めるなら使う, status: unknown}
- {id: H3, kind: solution, claim: 入力が1日5分以内なら続けて使う, status: unknown}
- {id: H4, kind: opportunity, claim: 個人経営のパン屋は市内に50店以上ある, status: unknown}
- {id: H5, kind: problem, claim: 廃棄が取り置きの少ない曜日に偏っている, status: unknown}
"""
Q_SHEET = """questions:
- {id: Q1, text: 架空の質問1, keep: keep, hypothesis_ids: [H1], owner_reason: 最初に決めたいので残す, decided_on: 2026-11-28}
- {id: Q2, text: 架空の質問2, keep: keep, hypothesis_ids: [H2], owner_reason: 聞いてみないと分からない, decided_on: 2026-11-28}
- {id: Q3, text: 架空の質問3, keep: keep, hypothesis_ids: [H3]}
- {id: Q4, text: 架空の質問4, keep: undecided, hypothesis_ids: [H1, H3]}
- {id: Q5, text: 架空の質問5, keep: undecided}
- {id: Q6, text: 架空の質問6, keep: drop, hypothesis_ids: [H3], owner_reason: 初回の面談では早い, decided_on: 2026-11-28}
uncovered_hypotheses:
- {hypothesis_id: H4, note: 名簿で数えられるので聞かない}
"""
# 試作のシートの見本（aipm-guided のテスト test_registers_v8_mvps.py の sample() と同じ形・同じ期待値）
M_SHEET = """mvps:
- {id: MV1, name: 紙の予約票で手動の受付, status: built, order: 1, hypothesis_ids: [H1, H2], summary: 1店で2週間, shows: 電話が減るか, not_shows: 店側の入力の手間}
- {id: MV2, name: 前日の夜に頼める受付フォーム, status: planned, order: 2, hypothesis_ids: [H2]}
- {id: MV3, name: 予約ページの見た目だけの試作, status: idea, order: 3}
- {id: MV4, name: 売れ残りの通知, status: dropped, hypothesis_ids: [H5], note: 初回の範囲から外した}
hypothesis_notes:
- {hypothesis_id: H1, shows: 電話の件数が減るかが分かる, not_shows: ほかの店でも同じかは分からない}
- {hypothesis_id: H2, shows: 前日の夜の依頼の数が分かる}
untested_hypotheses:
- {hypothesis_id: H4, note: 名簿で数えられるので試作では試さない}
"""


def touch_later(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        flow = cls.root / "Flow"
        cls.sheets = make_box(flow, "sheets")
        cls.old = make_box(flow, "registers")
        # Flow の外（worktree を模す）の箱を --path で渡す
        cls.outside = make_box(cls.root / "elsewhere", "sheets")
        server.RELOAD_TTL = 0.0
        cls.srv = server.build_server([cls.outside], 0, cls.root, flow=True)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close(); cls.tmp.cleanup()

    def get(self, path, host="127.0.0.1", method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest(method, path, skip_host=True); c.putheader("Host", f"{host}:{self.port}"); c.endheaders()
        r = c.getresponse(); body = r.read(); c.close()
        return r.status, body

    def test_list_has_both_forms_and_fixed_path(self):
        st, body = self.get("/api/list"); self.assertEqual(st, 200)
        items = json.loads(body)["items"]
        forms = {(i["origin"], i["form"]) for i in items}
        self.assertIn(("path", "sheets"), forms)
        self.assertIn(("flow", "sheets"), forms)
        self.assertIn(("flow", "registers"), forms)
        self.assertEqual(items[0]["origin"], "path")  # --path が先頭

    def test_state_rows_and_charter(self):
        st, body = self.get("/api/state?i=0"); self.assertEqual(st, 200)
        j = json.loads(body); self.assertTrue(j["ok"])
        self.assertEqual([r["id"] for r in j["files"]["wbs"]["rows"]], ["W1", "W1.1"])
        self.assertEqual(j["files"]["issues"]["charter"]["exit_conditions"], ["[unknown]"])
        self.assertTrue(j["files"]["intent"]["exists"])
        self.assertEqual(j["files"]["intent"]["data"]["scope_id"], "L-sheets")

    def test_broken_yaml_keeps_last_good(self):
        st, body = self.get("/api/list"); items = json.loads(body)["items"]
        idx = next(i["index"] for i in items if i["origin"] == "flow" and i["form"] == "registers")
        _, body = self.get(f"/api/state?i={idx}")
        self.assertEqual(json.loads(body)["files"]["todo"]["rows"][0]["id"], "D1")
        p = self.old / "Documents/aipm_project/registers/todo.yaml"
        touch_later(p, "todo:\n- {id: D1, title: [壊れ\n")
        _, body = self.get(f"/api/state?i={idx}")
        f = json.loads(body)["files"]["todo"]
        self.assertTrue(f["error"]); self.assertEqual(f["rows"][0]["id"], "D1")
        touch_later(p, TODO)
        _, body = self.get(f"/api/state?i={idx}")
        self.assertIsNone(json.loads(body)["files"]["todo"]["error"])

    def test_read_only_and_local_only(self):
        st, body = self.get("/api/state?i=0", method="POST"); self.assertEqual(st, 405)
        st, _ = self.get("/api/list", host="evil.example"); self.assertEqual(st, 403)
        st, _ = self.get("/api/state?i=abc"); self.assertEqual(st, 400)
        st, body = self.get("/api/state?i=999"); self.assertFalse(json.loads(body)["ok"])
        st, _ = self.get("/../server.py"); self.assertEqual(st, 404)

    def test_static_served(self):
        for p in ("/", "/app.js", "/style.css"):
            st, body = self.get(p); self.assertEqual(st, 200); self.assertTrue(body)


    def test_unjsonable_yaml_does_not_break_response(self):
        st, body = self.get("/api/list"); items = json.loads(body)["items"]
        idx = next(i["index"] for i in items if i["origin"] == "flow" and i["form"] == "sheets")
        ctx = self.sheets / "context.yaml"
        touch_later(ctx, "generated_at: 2026-10-28\nhistory: {2026-10-28: x, 1.5: y}\nn: .nan\n")
        st, body = self.get(f"/api/state?i={idx}"); self.assertEqual(st, 200)
        f = json.loads(body)["files"]["context"]
        self.assertIsNone(f["error"]); self.assertEqual(f["data"]["history"]["2026-10-28"], "x")
        self.assertEqual(f["data"]["generated_at"], "2026-10-28"); self.assertEqual(f["data"]["n"], "nan")
        touch_later(ctx, "a: &a\n  self: *a\n")
        st, body = self.get(f"/api/state?i={idx}"); self.assertEqual(st, 200)
        f = json.loads(body)["files"]["context"]
        self.assertTrue(f["error"]); self.assertEqual(f["data"]["history"]["2026-10-28"], "x")  # 最後の正常な状態

    def test_stakeholders_sheet_is_read_when_the_box_has_one(self):
        """registers 契約 v5: stakeholders.yaml がある箱では行を返し、無い箱では exists が False のまま（タブが出ない）。"""
        st, body = self.get("/api/list"); items = json.loads(body)["items"]
        idx = next(i["index"] for i in items if i["origin"] == "flow" and i["form"] == "sheets")
        _, body = self.get(f"/api/state?i={idx}"); f = json.loads(body)["files"]["stakeholders"]
        self.assertFalse(f["exists"]); self.assertEqual(f["rows"], [])   # 無い箱では、画面がこのタブを出さない
        touch_later(self.sheets / "Sheets" / "stakeholders.yaml",
                    "stakeholders:\n- {id: S1, name: 架空 太郎, role: 決裁者, status: active, organization: 架空商事, influence: high, updated_on: '2026-11-29'}\n")
        _, body = self.get(f"/api/state?i={idx}"); f = json.loads(body)["files"]["stakeholders"]
        self.assertTrue(f["exists"]); self.assertIsNone(f["error"])
        self.assertEqual([(r["id"], r["name"], r["role"]) for r in f["rows"]], [("S1", "架空 太郎", "決裁者")])

    def test_question_sheet_tab_and_cross_check(self):
        """質問票（契約にあるもの・横に添えたもの。同じ場所・同じ名前）を箱のタブとして読み、照合の結果を添える。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); layer = make_box(root, "sheets"); reg = layer / "Sheets"
            st = server.Source(0, layer, root, "path").state()
            self.assertFalse(st["files"]["questions"]["exists"]); self.assertNotIn("coverage", st["files"]["questions"])   # 質問票の無い箱: 照合は添えない
            (reg / "hypotheses.yaml").write_text(Q_HYP, encoding="utf-8"); (reg / "questions.yaml").write_text(Q_SHEET, encoding="utf-8")
            (reg / "questions_sheet.yaml").write_text("kind: aipm_questions_sheet\n", encoding="utf-8")   # 横に添えたときの記録。タブにはしない
            st = server.Source(0, layer, root, "path").state(); q = st["files"]["questions"]
            self.assertTrue(q["exists"]); self.assertEqual([r["id"] for r in q["rows"]], ["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"])
            self.assertEqual(q["rows"][0]["decided_on"], "2026-11-28"); self.assertNotIn("questions_sheet", st["files"])
            cov = q["coverage"]
            self.assertEqual((cov["unlinked_questions"], cov["hypotheses_without_question"], [u["hypothesis_id"] for u in cov["hypotheses_skipped"]], cov["conflicts"], cov["undecided_questions"]),
                             (["Q5"], ["H5"], ["H4"], [], ["Q3", "Q4", "Q5"]))   # 見本の期待値（aipm-guided のテストと同じ）
            self.assertEqual(cov["questions_by_hypothesis"], {"H1": ["Q1", "Q4"], "H2": ["Q2"], "H3": ["Q3", "Q4"], "H4": [], "H5": []})   # 外した Q6 は H3 を聞く質問に数えない
            self.assertEqual(cov["hypotheses_skipped"][0]["note"], "名簿で数えられるので聞かない")
            json.dumps(st)   # 返却は JSON にできる（引用符なしの日付も文字になっている）
            touch_later(reg / "questions.yaml", "questions: {Q1: x}\n")   # 形の違う質問票: エラーを出し、照合は添えない（全部の仮説が「質問なし」に見えないように）
            q = server.Source(0, layer, root, "path").state()["files"]["questions"]
            self.assertTrue(q["error"]); self.assertNotIn("coverage", q)

    def test_mvp_sheet_tab_and_cross_check(self):
        """試作のシート（契約にあるもの・横に添えたもの。同じ場所・同じ名前）を箱のタブとして読み、照合の結果を添える。"""
        pick = lambda c: (c["unlinked_mvps"], c["hypotheses_without_mvp"], c["hypotheses_unchecked"], c["hypotheses_decided_unchecked"], c["conflicts"], c["question_sheet"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); layer = make_box(root, "sheets"); reg = layer / "Sheets"
            st = server.Source(0, layer, root, "path").state()
            self.assertFalse(st["files"]["mvps"]["exists"]); self.assertNotIn("coverage", st["files"]["mvps"])   # 試作のシートの無い箱: 照合は添えない
            (reg / "hypotheses.yaml").write_text(Q_HYP, encoding="utf-8"); (reg / "mvps.yaml").write_text(M_SHEET, encoding="utf-8")
            (reg / "mvps_sheet.yaml").write_text("kind: aipm_mvps_sheet\n", encoding="utf-8")   # 横に添えたときの記録。タブにはしない
            st = server.Source(0, layer, root, "path").state(); m = st["files"]["mvps"]
            self.assertTrue(m["exists"]); self.assertEqual([r["id"] for r in m["rows"]], ["MV1", "MV2", "MV3", "MV4"]); self.assertNotIn("mvps_sheet", st["files"])
            self.assertEqual(pick(m["coverage"]), (["MV3"], ["H3", "H5"], ["H3", "H5"], ["H4"], [], "none"))   # 質問票の無い箱
            self.assertNotIn("coverage", st["files"]["questions"])   # 質問票の側の返却は今までと同じ
            (reg / "questions.yaml").write_text(Q_SHEET, encoding="utf-8")
            st = server.Source(0, layer, root, "path").state(); cov = st["files"]["mvps"]["coverage"]
            self.assertEqual(pick(cov), (["MV3"], ["H3", "H5"], ["H5"], ["H4"], [], "ok"))   # 見本の期待値（aipm-guided のテストと同じ）
            self.assertEqual(cov["by_hypothesis"], {"H1": {"mvps": ["MV1"], "questions": ["Q1", "Q4"], "untested": False}, "H2": {"mvps": ["MV1", "MV2"], "questions": ["Q2"], "untested": False},
                                                    "H3": {"mvps": [], "questions": ["Q3", "Q4"], "untested": False}, "H4": {"mvps": [], "questions": [], "untested": True},
                                                    "H5": {"mvps": [], "questions": [], "untested": False}})   # やめた MV4 は H5 を試す試作に数えない
            self.assertEqual(cov["hypotheses_per_mvp"], {"MV1": 2, "MV2": 1, "MV3": 0})
            self.assertEqual(cov["untested"], [{"hypothesis_id": "H4", "note": "名簿で数えられるので試作では試さない"}])
            self.assertEqual(cov["notes"], {"H1": {"shows": "電話の件数が減るかが分かる", "not_shows": "ほかの店でも同じかは分からない"}, "H2": {"shows": "前日の夜の依頼の数が分かる"}})
            self.assertEqual(st["files"]["questions"]["coverage"]["hypotheses_without_question"], ["H5"])   # 質問票の照合は変わらない
            json.dumps(st)
            touch_later(reg / "questions.yaml", "questions: {Q1: x}\n")   # 読めない質問票: 質問も「質問を置かない」も0件として数え、確かめないと決めた仮説は出さない
            cov = server.Source(0, layer, root, "path").state()["files"]["mvps"]["coverage"]
            self.assertEqual(pick(cov), (["MV3"], ["H3", "H5"], ["H3", "H4", "H5"], [], [], "unreadable"))
            touch_later(reg / "questions.yaml", Q_SHEET + "x: 1\n")   # 知らない欄があっても、questions が一覧なら読めたと数える
            self.assertEqual(pick(server.Source(0, layer, root, "path").state()["files"]["mvps"]["coverage"])[2:], (["H5"], ["H4"], [], "ok"))
            touch_later(reg / "questions.yaml", Q_SHEET.replace("uncovered_hypotheses:", "- x\nuncovered_hypotheses:"))   # mapping でない行が混じる: タブには注意が出るが、試作の照合は読めたと数える（aipm-guided と同じ）
            st = server.Source(0, layer, root, "path").state()
            self.assertTrue(st["files"]["questions"]["error"]); self.assertEqual(pick(st["files"]["mvps"]["coverage"])[2:], (["H5"], ["H4"], [], "ok"))
            touch_later(reg / "questions.yaml", "")   # 空の質問票は読めない側
            self.assertEqual(pick(server.Source(0, layer, root, "path").state()["files"]["mvps"]["coverage"])[2:], (["H3", "H4", "H5"], [], [], "unreadable"))
            (reg / "questions.yaml").unlink()   # 質問票の無い箱に戻す
            self.assertEqual(pick(server.Source(0, layer, root, "path").state()["files"]["mvps"]["coverage"])[2:], (["H3", "H5"], ["H4"], [], "none"))
            (reg / "questions_sheet.yaml").write_text("kind: aipm_questions_sheet\n", encoding="utf-8")   # 横に添えた記録があるのにファイルが無い: あるはずの質問票を読めない
            self.assertEqual(pick(server.Source(0, layer, root, "path").state()["files"]["mvps"]["coverage"])[2:], (["H3", "H4", "H5"], [], [], "unreadable"))
            (reg / "questions_sheet.yaml").unlink()
            fc = reg / "format_contract.yaml"; kept = fc.read_text(encoding="utf-8") if fc.is_file() else None
            for version, want in ((6, "none"), (7, "unreadable"), (8, "unreadable")):   # 箱の契約が v7 以降なら、質問票はあるはず
                fc.write_text(f"registers_contract_version: {version}\n", encoding="utf-8")
                self.assertEqual(server.Source(0, layer, root, "path").state()["files"]["mvps"]["coverage"]["question_sheet"], want, version)
            fc.unlink() if kept is None else fc.write_text(kept, encoding="utf-8")
            touch_later(reg / "mvps.yaml", "mvps: {MV1: x}\n")   # 形の違う試作のシート: エラーを出し、照合は添えない
            m = server.Source(0, layer, root, "path").state()["files"]["mvps"]
            self.assertTrue(m["error"]); self.assertNotIn("coverage", m)

    def test_mvp_cross_check_edges(self):
        hyps = [{"id": "H1", "status": "supported"}, {"id": "H2", "status": "not_supported"}, {"id": "H3", "status": "structurally_supported"}, {"id": "H4"}, {"id": "H5"}, "x", {"claim": "番号なし"}]
        rows = [{"id": "MV1", "status": "idea", "hypothesis_ids": ["H1", "H1"]}, {"id": "MV2", "status": "dropped", "hypothesis_ids": ["H4"]}, {"id": "MV3", "status": "built", "hypothesis_ids": "H3"}, "x", {"name": "番号なし"}]
        cov = server.mvp_coverage(hyps, rows, [{"hypothesis_id": "H2", "note": "x"}, {"hypothesis_id": "H1", "note": 5}, {"id": "H4"}, "x"], [{"hypothesis_id": "H4", "shows": "s", "note": ["x"]}, "x"], None, "none")
        self.assertEqual(cov["hypotheses_without_mvp"], ["H3", "H4", "H5"])   # 判定が済んだ仮説は挙げない。構造上の支持は挙げる
        self.assertEqual((cov["hypotheses_unchecked"], cov["hypotheses_decided_unchecked"]), (["H3", "H4", "H5"], []))
        self.assertEqual(cov["conflicts"], [{"hypothesis_id": "H1", "mvps": ["MV1"]}])   # 食い違いには判定が済んだ仮説も入れる。やめた MV2 は数えない
        self.assertEqual((cov["unlinked_mvps"], cov["hypotheses_per_mvp"]), (["MV3"], {"MV1": 1, "MV3": 0}))   # 一覧でない hypothesis_ids は「仮説なし」。同じ番号の重複は1つに数える
        self.assertEqual(cov["untested"], [{"hypothesis_id": "H2", "note": "x"}, {"hypothesis_id": "H1", "note": None}]); self.assertEqual(cov["notes"], {"H4": {"shows": "s"}})
        q = {"questions_by_hypothesis": {"H5": ["Q1"]}, "hypotheses_skipped": [{"hypothesis_id": "H4", "note": "聞かない"}]}
        unt = [{"hypothesis_id": "H4", "note": "試さない"}, {"hypothesis_id": "H3", "note": "試さない"}]
        ok = server.mvp_coverage(hyps, [], unt, None, q, "ok")
        self.assertEqual((ok["hypotheses_unchecked"], ok["hypotheses_decided_unchecked"], ok["by_hypothesis"]["H5"]["questions"]), (["H3"], ["H4"], ["Q1"]))   # H3 は質問票の側で「質問を置かない」と決めていない
        bad = server.mvp_coverage(hyps, [], unt, None, q, "unreadable")
        self.assertEqual((bad["hypotheses_unchecked"], bad["hypotheses_decided_unchecked"], bad["by_hypothesis"]["H5"]["questions"]), (["H3", "H4", "H5"], [], []))

    def test_question_cross_check_edges(self):
        cov = server.question_coverage([{"id": "H1", "status": "supported"}, {"id": "H2", "status": "not_supported"}, {"id": "H3", "status": "structurally_supported"}, {"id": "H4"}],
                                       [{"id": "Q1", "keep": "keep", "hypothesis_ids": ["H4"], "owner_reason": " "}, {"id": "Q2", "keep": "undecided", "hypothesis_ids": "H3", "owner_reason": "決めかねる"}, "x", {"text": "番号なし"}],
                                       [{"hypothesis_id": "H4", "note": "聞かない"}, {"id": "H1"}, "x"])
        self.assertEqual(cov["hypotheses_without_question"], ["H3"])   # 判定が済んだ仮説は挙げない。構造上の支持は挙げる
        self.assertEqual(cov["conflicts"], [{"hypothesis_id": "H4", "questions": ["Q1"]}]); self.assertEqual(cov["unlinked_questions"], ["Q2"])   # 一覧でない hypothesis_ids はつながりなし
        self.assertEqual(cov["undecided_questions"], ["Q1", "Q2"])   # 空白だけの理由・未定のままの理由は確定に数えない
        self.assertEqual(server.question_coverage([], [], None)["questions_by_hypothesis"], {})

    def test_same_mtime_fix_is_reread_while_in_error(self):
        st, body = self.get("/api/list"); items = json.loads(body)["items"]
        idx = next(i["index"] for i in items if i["origin"] == "flow" and i["form"] == "sheets")
        p = self.sheets / "Sheets" / "roadmap.yaml"
        st0 = p.stat()
        p.write_text("roadmap: [\n", encoding="utf-8"); os.utime(p, ns=(st0.st_atime_ns, st0.st_mtime_ns))
        _, body = self.get(f"/api/state?i={idx}")
        # サイズが変わったので読み直され、エラーになる
        self.assertTrue(json.loads(body)["files"]["roadmap"]["error"])
        p.write_text(RM, encoding="utf-8"); os.utime(p, ns=(st0.st_atime_ns, st0.st_mtime_ns))  # 元の mtime・サイズに戻す
        _, body = self.get(f"/api/state?i={idx}")
        self.assertIsNone(json.loads(body)["files"]["roadmap"]["error"])

    def test_shape_warning_and_unicode_digit(self):
        st, body = self.get("/api/list"); items = json.loads(body)["items"]
        idx = next(i["index"] for i in items if i["origin"] == "flow" and i["form"] == "sheets")
        p = self.sheets / "Sheets" / "hypotheses.yaml"
        touch_later(p, "- H1\n")
        _, body = self.get(f"/api/state?i={idx}")
        f = json.loads(body)["files"]["hypotheses"]
        self.assertIn("形が契約と違います", f["error"]); self.assertEqual(f["rows"], [])
        touch_later(p, HYP)
        st, _ = self.get("/api/state?i=%C2%B2"); self.assertEqual(st, 400)

    def test_symlink_outside_is_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            outside = Path(d) / "secret.yaml"; outside.write_text("todo: [{id: D9, title: 外, status: todo, owner: x}]", encoding="utf-8")
            reg = Path(d) / "box" / "Sheets"; reg.mkdir(parents=True)
            (reg / "todo.yaml").symlink_to(outside)
            yf = server.YamlFile(reg / "todo.yaml", reg)
            r = yf.read(); self.assertTrue(r["error"]); self.assertIsNone(r["data"])


    def test_layer_only_path_has_layer_files_but_no_box(self):
        with tempfile.TemporaryDirectory() as d:
            layer = Path(d) / "layer-only"; layer.mkdir()
            (layer / "intent.yaml").write_text(INTENT, encoding="utf-8")
            (layer / "backlog.yaml").write_text("tasks:\n- {id: T001, name: 作る, status: pending, priority: P0, dependencies: []}\n", encoding="utf-8")
            (layer / "context.yaml").write_text("context_documents:\n- {name: 資料, url: '@Context/01.md', summary: 要約}\n", encoding="utf-8")
            src = server.Source(0, layer, Path(d), "path")
            h = src.head(); self.assertFalse(h["has_registers"]); self.assertTrue(h["has_layer"]); self.assertIsNone(h["form"])
            st = src.state()
            self.assertEqual(set(st["files"]), {"intent", "context", "backlog"})
            self.assertEqual(st["files"]["backlog"]["data"]["tasks"][0]["id"], "T001")
            self.assertEqual(st["files"]["context"]["data"]["context_documents"][0]["name"], "資料")


    def test_plain_yaml_file_and_file_inside_box(self):
        with tempfile.TemporaryDirectory() as d:
            plain = Path(d) / "conf" / "settings.yaml"; plain.parent.mkdir()
            plain.write_text("name: x\nitems:\n- {id: 1, title: a}\n- {id: 2, title: b}\n", encoding="utf-8")
            src = server.Source(0, plain, Path(d), "path")
            h = src.head(); self.assertEqual(h["form"], "plain"); self.assertEqual(h["opened"], "settings"); self.assertFalse(h["has_layer"])
            st = src.state(); self.assertEqual(list(st["files"]), ["plain"]); self.assertEqual(st["files"]["plain"]["data"]["name"], "x")
            layer = make_box(Path(d) / "F", "sheets")
            inbox = server.Source(1, layer / "Sheets" / "wbs.yaml", Path(d), "path")
            self.assertEqual(inbox.head()["form"], "sheets"); self.assertEqual(inbox.head()["opened"], "wbs"); self.assertIsNone(inbox.plain)
            atroot = server.Source(2, layer / "intent.yaml", Path(d), "path")
            self.assertTrue(atroot.head()["has_layer"]); self.assertIsNone(atroot.plain)
            docs = layer / "Documents"; docs.mkdir(); memo = docs / "memo.yaml"; memo.write_text("k: v\n", encoding="utf-8")
            indocs = server.Source(3, memo, Path(d), "path")
            self.assertEqual(indocs.head()["form"], "plain")


    def test_plain_rule_scalar_and_hard_error(self):
        with tempfile.TemporaryDirectory() as d:
            layer = make_box(Path(d) / "F", "sheets")
            # Layer 直下・Sheets の中の契約外ファイルは一般の YAML
            (layer / "variables.yaml").write_text("x: 1\n", encoding="utf-8")
            (layer / "Sheets" / "meta.yaml").write_text("y: 2\n", encoding="utf-8")
            self.assertEqual(server.Source(0, layer / "variables.yaml", Path(d), "path").head()["form"], "plain")
            self.assertEqual(server.Source(1, layer / "Sheets" / "meta.yaml", Path(d), "path").head()["form"], "plain")
            # 無関係なフォルダの todo.yaml（隣に registers の別ファイルが無い）も一般の YAML
            lone = Path(d) / "lone"; lone.mkdir(); (lone / "todo.yaml").write_text("todo: 5\n", encoding="utf-8")
            self.assertEqual(server.Source(2, lone / "todo.yaml", Path(d), "path").head()["form"], "plain")
            # 最上位がスカラー
            sc = lone / "hello.yaml"; sc.write_text("hello world\n", encoding="utf-8")
            self.assertEqual(server.Source(3, sc, Path(d), "path").state()["files"]["plain"]["data"], "hello world")
            # 複数ドキュメント
            md = lone / "multi.yaml"; md.write_text("a: 1\n---\nb: 2\n", encoding="utf-8")
            self.assertEqual(server.Source(4, md, Path(d), "path").state()["files"]["plain"]["data"], [{"a": 1}, {"b": 2}])
            # 大きすぎる: 同じ mtime では読み直さない
            big = lone / "big.yaml"; big.write_text("k: v\n", encoding="utf-8")
            old = server.MAX_BYTES; server.MAX_BYTES = 2
            try:
                yf = server.YamlFile(big, lone); r1 = yf.read(); self.assertIn("大きすぎます", r1["error"])
                calls = []
                orig = server._read_yaml
                server._read_yaml = lambda *a, **k: (calls.append(1), orig(*a, **k))[1]
                yf._checked = 0.0; yf.read()
                self.assertEqual(calls, [])  # 読み直していない
            finally:
                server.MAX_BYTES = old; server._read_yaml = orig
            self.assertEqual(server._key_name(True), "true"); self.assertEqual(server._key_name(None), "null")

    def test_find_by_scope_id(self):
        st, body = self.get("/api/find?layer=L-registers"); self.assertEqual(st, 200)
        j = json.loads(body); self.assertTrue(j["ok"])
        st, body = self.get(f"/api/state?i={j['index']}")
        d = json.loads(body); self.assertEqual(d["scope_id"], "L-registers"); self.assertEqual(d["form"], "registers")
        # --path で渡した置き場と Flow の箱が同じ scope_id のときは、--path の方（渡した順が先）
        st, body = self.get("/api/find?layer=L-sheets"); j = json.loads(body)
        self.assertEqual(json.loads(self.get(f"/api/state?i={j['index']}")[1])["origin"], "path")

    def test_find_rejects_bad_and_unknown(self):
        st, body = self.get("/api/find?layer=L-does-not-exist"); j = json.loads(body)
        self.assertTrue(Path(j["root"]).is_absolute())
        self.assertEqual(st, 200); self.assertFalse(j["ok"]); self.assertIn("見つかりません", j["error"])
        for bad in ("", "..%2F..%2Fetc", "%2FUsers%2Fx", "a%20b", "L-" + "x" * 90):
            st, _ = self.get(f"/api/find?layer={bad}"); self.assertEqual(st, 400, bad)
        st, _ = self.get("/api/find"); self.assertEqual(st, 400)
        st, _ = self.get("/api/find?layer=L-sheets", method="POST"); self.assertEqual(st, 405)
        st, _ = self.get("/api/find?layer=L-sheets", host="evil.example"); self.assertEqual(st, 403)


class FindTest(unittest.TestCase):
    """起動した後に Flow が変わる場合（ServerTest の箱の並びを変えないよう、別の一時フォルダと別のサーバで確かめる）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.flow = cls.root / "Flow"
        make_box(cls.flow, "sheets")
        server.RELOAD_TTL = 0.0
        cls.srv = server.build_server([], 0, cls.root, flow=True)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close(); cls.tmp.cleanup()

    get = ServerTest.get

    def test_find_new_box_without_restart(self):
        # 起動した後にできた箱は、SCAN_TTL を待たずに /api/find で拾う（一覧にはまだ無い）
        new = self.flow / "202610" / "2026-10-28" / "box-late"
        (new / "Sheets").mkdir(parents=True)
        (new / "intent.yaml").write_text(INTENT.replace("L-TEST", "L-late"), encoding="utf-8")
        (new / "Sheets" / "todo.yaml").write_text(TODO, encoding="utf-8")
        (new / "Sheets" / "wbs.yaml").write_text(WBS, encoding="utf-8")
        before = [it["scope_id"] for it in json.loads(self.get("/api/list")[1])["items"]]
        self.assertNotIn("L-late", before)
        st, body = self.get("/api/find?layer=L-late"); j = json.loads(body)
        self.assertEqual(st, 200); self.assertTrue(j["ok"])
        d = json.loads(self.get(f"/api/state?i={j['index']}")[1])
        self.assertEqual(d["scope_id"], "L-late"); self.assertTrue(d["has_registers"])
        self.assertEqual(d["files"]["todo"]["rows"][0]["id"], "D1")

    def test_find_layer_then_box_created(self):
        # 箱の無い Layer も scope_id で開ける。後から箱ができたら、次の /api/find で箱つきになる
        layer = self.flow / "202610" / "2026-10-28" / "no-box-yet"
        layer.mkdir(parents=True)
        (layer / "intent.yaml").write_text(INTENT.replace("L-TEST", "L-nobox"), encoding="utf-8")
        j = json.loads(self.get("/api/find?layer=L-nobox")[1]); self.assertTrue(j["ok"])
        d = json.loads(self.get(f"/api/state?i={j['index']}")[1])
        self.assertFalse(d["has_registers"]); self.assertTrue(d["has_layer"])
        (layer / "Sheets").mkdir()
        (layer / "Sheets" / "todo.yaml").write_text(TODO, encoding="utf-8")
        j2 = json.loads(self.get("/api/find?layer=L-nobox")[1])
        self.assertEqual(j2["index"], j["index"])
        d = json.loads(self.get(f"/api/state?i={j['index']}")[1])
        self.assertTrue(d["has_registers"]); self.assertEqual(d["files"]["todo"]["rows"][0]["id"], "D1")
        # 消えたファイルは、最後の正常な行を残したままエラーを返す（画面はこれを「読めません」に数える）。一度も無いファイルは行なし
        (layer / "Sheets" / "todo.yaml").unlink()
        f = json.loads(self.get(f"/api/state?i={j['index']}")[1])["files"]
        self.assertFalse(f["todo"]["exists"]); self.assertTrue(f["todo"]["error"]); self.assertEqual(f["todo"]["rows"][0]["id"], "D1")
        self.assertFalse(f["hypotheses"]["exists"]); self.assertEqual(f["hypotheses"]["rows"], [])


def make_layer(flow: Path, month: str, day: str, name: str, sid: str, box: bool = True, display: str = "", goal: str = "") -> Path:
    layer = flow / month / day / name
    layer.mkdir(parents=True)
    text = f"scope_id: {sid}\n"
    if display:
        text += f"display_name: {display}\n"
    if goal:
        text += f"goal: {{description: {goal}}}\n"
    (layer / "intent.yaml").write_text(text, encoding="utf-8")
    if box:
        (layer / "Sheets").mkdir()
        (layer / "Sheets" / "todo.yaml").write_text(TODO, encoding="utf-8")
    return layer


def set_saved(layer: Path, seconds: int) -> None:
    """Layer のファイルの保存時刻をそろえる（並びのテスト用）。"""
    for f in [layer / "intent.yaml", *(layer / "Sheets").glob("*.yaml")]:
        os.utime(f, (seconds, seconds))


class WideScanTest(unittest.TestCase):
    """Flow の全部の月・箱の無い Layer・検索・同じ scope_id の候補（HTTP 越し）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.flow = cls.root / "Flow"
        cls.old = make_layer(cls.flow, "202501", "2025-01-05", "old-box", "L-old", display="古い案件", goal="一年前のアンケートを集計する")
        cls.oldnb = make_layer(cls.flow, "202502", "2025-02-01", "old-nobox", "L-oldnb", box=False, display="箱の無い古い案件")
        cls.mid = make_layer(cls.flow, "202606", "2026-06-10", "mid", "L-mid", display="真ん中", goal="手順書の目次を直す")
        cls.new = make_layer(cls.flow, "202611", "2026-11-20", "new", "L-new", display="新しい案件", goal="アンケートの様式を決める")
        cls.dup1 = make_layer(cls.flow, "202610", "2026-10-01", "dup-a", "L-dup", display="重複A")
        cls.dup2 = make_layer(cls.flow, "202611", "2026-11-02", "dup-b", "L-dup", display="重複B")
        # 走査しない場所: Documents の中の写し・隠しフォルダ・日付の形でない月
        make_layer(cls.flow, "202611", "2026-11-20", "new/Documents/copy", "L-copy")
        make_layer(cls.flow, "202611", "2026-11-20", ".hidden", "L-hidden")
        make_layer(cls.flow, "templates", "2026-11-20", "tpl", "L-tpl")
        for i, layer in enumerate([cls.old, cls.mid, cls.dup1, cls.dup2, cls.new]):
            set_saved(layer, 1_700_000_000 + i * 100)
        set_saved(cls.old, 1_700_009_999)  # 古い月でも、最後に保存したものが先頭
        os.utime(cls.oldnb / "intent.yaml", (1_600_000_000, 1_600_000_000))
        server.RELOAD_TTL = 0.0
        cls.srv = server.build_server([], 0, cls.root, flow=True)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close(); cls.tmp.cleanup()

    get = ServerTest.get

    def items(self, query=""):
        st, body = self.get("/api/list" + query); self.assertEqual(st, 200)
        return json.loads(body)

    def test_old_months_and_boxless_are_listed_and_found(self):
        j = self.items()
        ids = [i["scope_id"] for i in j["items"]]
        self.assertEqual(ids, ["L-old", "L-new", "L-dup", "L-dup", "L-mid", "L-oldnb"])  # 保存の新しい順
        self.assertEqual(j["total"], 6); self.assertEqual(j["matched"], 6)
        by = {i["scope_id"]: i for i in j["items"] if i["scope_id"] != "L-dup"}
        self.assertTrue(by["L-old"]["has_registers"]); self.assertFalse(by["L-oldnb"]["has_registers"])
        self.assertEqual(by["L-old"]["goal"], "一年前のアンケートを集計する")
        self.assertRegex(by["L-old"]["saved_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        for sid in ("L-old", "L-oldnb"):
            f = json.loads(self.get(f"/api/find?layer={sid}")[1]); self.assertTrue(f["ok"], sid)
            d = json.loads(self.get(f"/api/state?i={f['index']}")[1]); self.assertEqual(d["scope_id"], sid)
        for sid in ("L-copy", "L-hidden", "L-tpl"):
            self.assertFalse(json.loads(self.get(f"/api/find?layer={sid}")[1])["ok"], sid)

    def test_search(self):
        from urllib.parse import quote
        def ids(q):
            return [i["scope_id"] for i in self.items("?q=" + quote(q))["items"]]
        self.assertEqual(ids("アンケート"), ["L-old", "L-new"])          # Goal
        self.assertEqual(ids("真ん中"), ["L-mid"])                    # 表示名
        self.assertEqual(ids("l-OLDNB"), ["L-oldnb"])                # scope_id（大文字小文字を区別しない）
        self.assertEqual(ids("アンケート 様式"), ["L-new"])               # 空白区切りは全部を含むもの
        self.assertEqual(ids("2025-02-01"), ["L-oldnb"])             # パス
        j = self.items("?q=" + quote("どこにも無い言葉")); self.assertEqual(j["items"], []); self.assertEqual(j["total"], 6); self.assertEqual(j["matched"], 0)
        st, _ = self.get("/api/list?q=" + "x" * 201); self.assertEqual(st, 400)

    def test_duplicate_scope_id_candidates_and_at(self):
        from urllib.parse import quote
        st, body = self.get("/api/find?layer=L-dup"); j = json.loads(body)
        self.assertEqual(st, 200); self.assertFalse(j["ok"]); self.assertEqual(len(j["candidates"]), 2)
        ats = sorted(c["at"] for c in j["candidates"])
        self.assertEqual(ats, ["Flow/202610/2026-10-01/dup-a", "Flow/202611/2026-11-02/dup-b"])
        for c in j["candidates"]:
            f = json.loads(self.get("/api/find?layer=L-dup&at=" + quote(c["at"]))[1])
            self.assertTrue(f["ok"]); self.assertEqual(f["index"], c["index"]); self.assertEqual(f["layer"], c["at"])
            self.assertEqual(json.loads(self.get(f"/api/state?i={f['index']}")[1])["display_name"], c["name"])
        # at は見つけ済みの Layer との照合だけ。合わない値・絶対パス・別の Layer のパスでは開かず、候補を返す
        for bad in ("/etc", "../../etc/passwd", str(self.new), "Flow/202611/2026-11-20/new"):
            f = json.loads(self.get("/api/find?layer=L-dup&at=" + quote(bad))[1])
            self.assertFalse(f["ok"], bad); self.assertEqual(len(f["candidates"]), 2)
        # 1件しか無い scope_id に合わない at を付けても、別の場所は開かない
        f = json.loads(self.get("/api/find?layer=L-new&at=" + quote("Flow/202610/2026-10-01/dup-a"))[1])
        self.assertFalse(f["ok"]); self.assertEqual([c["at"] for c in f["candidates"]], ["Flow/202611/2026-11-20/new"])
        st, _ = self.get("/api/find?layer=L-dup&at=" + "x" * 513); self.assertEqual(st, 400)


class ScanIntervalTest(unittest.TestCase):
    """全体の走査の間隔と、その間の走査（Catalog を直接動かす）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.flow = self.root / "Flow"
        self.parent = make_layer(self.flow, "202503", "2025-03-03", "parent", "L-parent")
        make_layer(self.flow, "202611", "2026-11-20", "seed", "L-seed")
        make_layer(self.flow, "202611", "2026-11-19", "seed2", "L-seed2")
        make_layer(self.flow, "202610", "2026-10-30", "seed3", "L-seed3")
        self.cat = server.Catalog([], self.flow, self.root)
        self.just_scanned()

    def tearDown(self):
        self.tmp.cleanup()

    def just_scanned(self):
        """全体の走査が今済んだことにする（実際の経過時間に頼らない）。"""
        self.cat._scanned = self.cat._full_at = time.monotonic() + 3600

    def ids(self):
        return {i["scope_id"] for i in self.cat.list()["items"]}

    def test_between_full_scans_only_recent_days_and_sublayers(self):
        make_layer(self.flow, "202611", "2026-11-20", "today", "L-today")          # 新しい日付フォルダ
        make_layer(self.flow, "202610", "2026-10-30", "lastmonth", "L-lastmonth")  # 1つ前の月の新しい日付フォルダ
        make_layer(self.flow, "202611", "2026-11-01", "olderday", "L-olderday")    # 同じ月の古い日付フォルダ
        make_layer(self.flow, "202503", "2025-03-03", "oldmonth", "L-oldmonth")    # 古い月
        make_layer(self.flow, "202503", "2025-03-03", "parent/sublayers/SG1", "L-parent-SG1")  # 見つけ済みの Layer の sublayers
        self.assertEqual(self.ids(), {"L-parent", "L-seed", "L-seed2", "L-seed3"})  # SCAN_TTL の内は走査しない
        self.cat._scanned = float("-inf")  # SCAN_TTL が過ぎたことにする（全体の走査はまだ）
        self.assertEqual(self.ids(), {"L-parent", "L-seed", "L-seed2", "L-seed3", "L-today", "L-lastmonth", "L-parent-SG1"})
        self.cat._full_at = float("-inf")  # FULL_SCAN_TTL が過ぎたことにする
        self.assertEqual(self.ids() - {"L-parent", "L-seed", "L-seed2", "L-seed3", "L-today", "L-lastmonth", "L-parent-SG1"},
                         {"L-olderday", "L-oldmonth"})

    def test_miss_rescans_everything_but_not_too_often(self):
        make_layer(self.flow, "202503", "2025-03-03", "late", "L-late-old")
        self.assertFalse(self.cat.find("L-late-old")["ok"])   # 全体の走査の直後（RESCAN_ON_MISS の内）は、新しい日付フォルダだけ
        self.cat._full_at = time.monotonic() - server.RESCAN_ON_MISS  # RESCAN_ON_MISS が過ぎたことにする（FULL_SCAN_TTL はまだ）
        self.cat._scanned = time.monotonic() + 3600
        self.assertTrue(self.cat.find("L-late-old")["ok"])    # 見つからなければ、次の全体の走査を待たずに走査し直す

    def test_moved_or_deleted_layer_leaves_the_list(self):
        import shutil
        a = make_layer(self.flow, "202611", "2026-11-20", "a", "L-a")
        gone = make_layer(self.flow, "202611", "2026-11-20", "gone", "L-gone")
        self.cat._scanned = float("-inf")
        self.assertTrue({"L-a", "L-gone"} <= self.ids())
        idx_a = self.cat.find("L-a")["index"]; idx_gone = self.cat.find("L-gone")["index"]
        a.rename(a.with_name("a2")); shutil.rmtree(gone)
        self.cat._scanned = float("-inf")  # 間の走査でも外す
        self.assertNotIn("L-gone", self.ids())
        f = self.cat.find("L-a")           # 名前を替えた Layer は1件だけ（前の場所は候補に残らない）
        self.assertTrue(f["ok"]); self.assertEqual(f["layer"], "Flow/202611/2026-11-20/a2"); self.assertNotEqual(f["index"], idx_a)
        self.assertFalse(self.cat.state(idx_a)["ok"]); self.assertFalse(self.cat.state(idx_gone)["ok"])
        self.assertFalse(self.cat.find("L-gone")["ok"])

    def test_layer_back_at_same_place_keeps_its_number_and_path_source_stays(self):
        b = make_layer(self.flow, "202611", "2026-11-20", "b", "L-b")
        outside = make_layer(self.root / "elsewhere", "202611", "2026-11-20", "o", "L-o")
        cat = server.Catalog([outside], self.flow, self.root)
        ib = cat.find("L-b")["index"]; io = cat.find("L-o")["index"]
        (b / "intent.yaml").rename(b / "intent.tmp"); (outside / "intent.yaml").unlink()
        cat._scanned = float("-inf"); cat.list()
        self.assertFalse(cat.state(ib)["ok"])  # Flow の Layer は外れる
        self.assertTrue(cat.state(io)["ok"])   # --path で渡した置き場は外さない
        (b / "intent.tmp").rename(b / "intent.yaml")
        cat._scanned = float("-inf"); cat.list()
        self.assertEqual(cat.find("L-b")["index"], ib)  # 同じ場所に戻ったら同じ番号
        self.assertTrue(cat.state(ib)["ok"])

    def test_path_source_wins_only_without_at(self):
        outside = make_layer(self.root / "elsewhere", "202611", "2026-11-20", "seed", "L-seed")
        cat = server.Catalog([outside], self.flow, self.root)
        f = cat.find("L-seed"); self.assertTrue(f["ok"]); self.assertEqual(cat.state(f["index"])["origin"], "path")
        g = cat.find("L-seed", "Flow/202611/2026-11-20/seed"); self.assertTrue(g["ok"]); self.assertEqual(cat.state(g["index"])["origin"], "flow")
        h = cat.find("L-seed", "nowhere"); self.assertFalse(h["ok"]); self.assertEqual(len(h["candidates"]), 2)

    def test_boxless_layer_gets_box_on_next_scan(self):
        layer = make_layer(self.flow, "202611", "2026-11-20", "nobox", "L-nb", box=False)
        self.cat._scanned = float("-inf")
        it = [i for i in self.cat.list()["items"] if i["scope_id"] == "L-nb"][0]
        self.assertFalse(it["has_registers"])
        (layer / "Sheets").mkdir(); (layer / "Sheets" / "wbs.yaml").write_text(WBS, encoding="utf-8")
        self.cat._scanned = float("-inf")
        it2 = [i for i in self.cat.list()["items"] if i["scope_id"] == "L-nb"][0]
        self.assertTrue(it2["has_registers"]); self.assertEqual(it2["index"], it["index"])


class HelperTest(unittest.TestCase):
    def test_jsonable(self):
        import datetime
        v = {datetime.date(2026, 1, 1): [float("nan"), datetime.datetime(2026, 1, 1, 9, 0)], 1: None}
        self.assertEqual(server._jsonable(v), {"2026-01-01": ["nan", "2026-01-01 09:00:00"], "1": None})
        a = {}; a["self"] = a
        with self.assertRaises(ValueError):
            server._jsonable(a)

    def test_registers_dir_of(self):
        with tempfile.TemporaryDirectory() as d:
            layer = make_box(Path(d), "registers")
            reg = layer / "Documents/aipm_project/registers"
            self.assertEqual(server.registers_dir_of(layer), reg)
            self.assertEqual(server.registers_dir_of(reg), reg)
            self.assertEqual(server.layer_dir_of(reg), layer)
            self.assertIsNone(server.registers_dir_of(Path(d)))


if __name__ == "__main__":
    unittest.main()
