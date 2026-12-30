/* YamlViewer — 表＋札で registers を読む（閲覧専用）。サーバの /api/list（?q= で検索）・/api/state・/api/find（Layer の指定）だけを使う。 */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const POLL_MS = 3000;
  const BACKLOG_LIVE = "http://127.0.0.1:8770/";  // BacklogLive（図はあちら）
  const FILES = [
    { key: "hypotheses", label: "仮説", group: "box" },
    { key: "questions", label: "質問票", group: "box" },
    { key: "mvps", label: "試作", group: "box" },
    { key: "issues", label: "論点", group: "box" },
    { key: "wbs", label: "WBS", group: "box" },
    { key: "roadmap", label: "節目", group: "box" },
    { key: "todo", label: "ToDo", group: "box" },
    { key: "stakeholders", label: "ステークホルダー", group: "box" },
    { key: "intent", label: "案件", group: "layer" },
    { key: "context", label: "Context", group: "layer" },
    { key: "backlog", label: "タスク", group: "layer" },
    { key: "plain", label: "YAML", group: "plain" },
  ];
  // 質問票・試作のシートの無い箱では「質問」「試作」の列を出さない
  function colsFor(key) {
    if (key === "hypotheses") return COLS.hypotheses.filter((c) => (c.k !== "_questions" || coverageOf()) && (c.k !== "_mvps" || mvpCoverageOf()));
    return COLS[key] || COLS.todo;
  }
  const ID_FILE = [[/^MV\d+$/, "mvps"], [/^H\d+$/, "hypotheses"], [/^I\d+$/, "issues"], [/^W\d+(\.\d+)*$/, "wbs"], [/^MS\d+$/, "roadmap"], [/^D\d+$/, "todo"], [/^T\d+$/, "backlog"]];
  const ID_TOKEN = /(?<![\w/.@:-])(MV\d+|MS\d+|H\d+|I\d+|W\d+(?:\.\d+)*|D\d+|T\d+)(?![\w/-])/g;
  const UNKNOWN = new Set(["[unknown]", "undecided", "unknown", "", "null", "none", "tbd", "-"]);
  const LABEL = {
    id: "ID", claim: "主張", kind: "種類", status: "状態", priority: "優先", due: "期限", owner: "担当", method: "確かめ方",
    success: "成立の条件", falsification: "反証の条件", evidence: "根拠", risk_note: "注意", sources: "出典", judgements: "判定の履歴",
    question: "問い", answer: "答え", parent: "親の論点", reason: "理由", validation_plan: "検証の仮説", evidence_refs: "証拠",
    decided_by: "決めた人", review_at: "見直し日", title: "題名", source: "出どころ", wbs_id: "WBS", note: "メモ", deliverable: "成果物",
    exit_criteria: "終わりの条件", gate: "関門", issue_ids: "論点", milestone_id: "節目", depends: "依存", schedule: "日程",
    baseline: "合意した日程", forecast: "見込み", actual: "実績", history: "変更の履歴", start: "始め", end: "終わり", agreed_at: "合意した日時",
    agreed_by: "合意した人", scope: "範囲", milestone: "節目", period: "時期", wbs_ids: "WBS", source_of_truth: "正本", expected_value: "期待する値",
    legacy_ref: "旧い参照", issue_id: "論点", date: "日付", event: "出来事", verdict: "判定", judged_by: "判定した人", evidence_ref: "証拠", from: "前", to: "後",
    change_conditions: "変える条件", exit_conditions: "終える条件",
    role: "立場", organization: "所属", category: "区分", involvement: "関わり方", interest: "関心", influence: "影響", contact: "連絡の取り方", updated_on: "確認した日",
    name: "名前", description: "やること", type: "種類", dependencies: "依存", estimated_hours: "見積（時間）", command: "指示", origin: "出どころ",
    acceptance_criteria: "受け入れ条件", guardrails: "してはいけないこと", output: "成果物", result: "結果", executed_by: "実行した環境",
    completed_at: "完了日", scheduled_for: "実行時期", recurrence: "繰り返し", runs: "実行の記録", delegable: "委譲できる", wbs_id: "WBS",
    summary: "要約", url: "場所", scope_id: "ID", scope_name: "フォルダ名", display_name: "表示名", workflow_depth: "深度", workflow_depth_reason: "深度の理由",
    goal: "ゴール", success_criteria: "成功条件", mode: "モード", deadline: "期限", classification: "分類", affiliation: "所属", executor: "実行環境",
    membership: "業務所属", request_provenance: "原要求", original_request: "原文", via: "窓口", explicit_changes: "明示の変更", text: "本文",
    where: "どこで・誰に", hypothesis_ids: "仮説", problems: "課題", candidate: "候補", why: "なぜ聞くか", changes: "答えで変わること", keep: "残すか",
    owner_reason: "本人の理由", owner_decision: "本人の決定", decided_on: "決めた日",
    order: "作る順番", shows: "分かること", not_shows: "分からないこと",
    generated_at: "作った日", context_documents: "Context 文書", inheritance_rules: "引き継ぎの決まり", sync_targets: "同期先", jev_monitor: "Jev 監視",
    decisions: "決めごと", construction: "Agent 定義", refactoring_log: "再計画の記録", focus_strategy: "分解の戦略", parent_scope: "親", sub_agent_scopes: "子",
  };
  const WORD = {
    kind: { opportunity: "機会", problem: "課題", solution: "解決策", validation: "検証" },
    status: {
      unknown: ["未判定", "muted"], not_supported: ["反証", "bad"], structurally_supported: ["構造上は支持", "warn"], supported: ["支持", "ok"],
      open: ["未解決", "warn"], resolved: ["解決", "ok"], not_needed: ["検討不要", "muted"], cancelled: ["中止", "muted"], on_hold: ["保留", ""],
      draft: ["下書き", ""], planned: ["計画", ""], pending_acceptance: ["受入待ち", "warn"], partially_accepted: ["一部受入", "warn"], accepted: ["受入", "ok"],
      reached: ["到達", "ok"], todo: ["未着手", ""], doing: ["進行中", "warn"], done: ["完了", "ok"],
      pending: ["未着手", ""], in_progress: ["進行中", "warn"], completed: ["完了", "ok"], blocked: ["止まっている", "bad"], deferred: ["先送り", "muted"],
      active: ["進行中", "warn"], paused: ["一時停止", "muted"],
    },
    priority: { critical: ["最重要", "bad"], high: ["高", "warn"], medium: ["中", ""], low: ["低", ""], P0: ["P0", "bad"], P1: ["P1", "warn"], P2: ["P2", ""], P3: ["P3", ""] },
    verdict: { supported: "支持", not_supported: "反証", undetermined: "判定不能" },
    judged_by: { owner: "本人", decider: "判断者", ai_proxy: "AI の代理" },
  };
  // タブごとの言い換え（表と下の詳細で同じ言葉にする）。ステークホルダーの status は「進行中」ではなく関わり
  const TAB_WORD = {
    stakeholders: {
      status: { active: ["関わっている", "ok"], inactive: ["外れた", "muted"] },
      category: { work: "仕事", private: "私生活" },
      influence: { high: "大", medium: "中", low: "小" },
    },
    mvps: { status: { idea: ["案", "dim"], planned: ["作ると決めた", ""], building: ["作成中", "warn"], built: ["できた", "ok"], tested: ["試し終えた", "ok"], dropped: ["やめた", "muted"] } },
  };
  const TAB_LABEL = { stakeholders: { status: "関わり" }, questions: { text: "質問" }, mvps: { summary: "中身", hypothesis_ids: "試す仮説" } };
  // --- 質問票。確定＝本人の理由があり、残すか外すかが決まっている行。それ以外は未確定（AI の案） ---
  const KEEP_WORD = { keep: ["残す", "ok"], drop: ["外す", "muted"], undecided: ["未定", "dim"] };
  const filled = (v) => typeof v === "string" && v.trim() !== "";
  const qDecided = (r) => filled(r.owner_reason) && (r.keep === "keep" || r.keep === "drop");
  function keepBadge(r) {
    const w = typeof r.keep === "string" && Object.hasOwn(KEEP_WORD, r.keep) ? KEEP_WORD[r.keep] : null;
    if (!w) return el("span", { class: "badge dim", text: r.keep == null ? "未記入" : String(r.keep) });
    const draft = !qDecided(r) && r.keep !== "undecided";   // 理由の無い「残す」「外す」は案
    return el("span", { class: "badge " + (draft ? "dim" : w[1]), text: w[0] + (draft ? "（案）" : "") });
  }
  // 番号のリンク（今その箱にある番号だけ。本文の中の Q4 などは四半期と区別できないので、番号の欄だけで使う）
  function idLink(id) {
    const s = String(id);
    if (!Object.hasOwn(known, s)) return el("span", { class: "dim", title: "この箱に無い番号", text: s });
    return el("a", { class: "ref", href: "#", onclick: (ev) => { ev.preventDefault(); ev.stopPropagation(); goTo(s); } }, s);
  }
  function hypClaim(id) {
    const info = state.data && state.data.files.hypotheses;
    const h = rowsOf("hypotheses", info).find((x) => String(x.id) === String(id));
    return h && typeof h.claim === "string" ? h.claim : "";
  }
  // 質問の行の「仮説」: 番号（リンク）と、その仮説の主張。full は右の詳細（切らない）
  function hypCell(r, full, none) {
    none = none || "つながりなし";
    const ids = Array.isArray(r.hypothesis_ids) ? r.hypothesis_ids.filter((x) => typeof x === "string") : [];
    if (!ids.length && r.hypothesis_ids != null && !(Array.isArray(r.hypothesis_ids) && !r.hypothesis_ids.length))   // 一覧でない書き方（書き間違い）は、元の値も見せる
      return el("span", {}, el("span", { class: "badge dim", text: none }), " ", el("span", { class: "dim", title: "番号の一覧（[H1, H2]）で書く", text: typeof r.hypothesis_ids === "string" ? r.hypothesis_ids : JSON.stringify(r.hypothesis_ids) }));
    if (!ids.length) return el("span", { class: "badge dim", text: none });
    const box = el("div", { class: "hyps" });
    for (const id of ids) {
      const c = hypClaim(id);
      box.append(el("div", { class: "hyp" }, idLink(id), c ? el("span", { class: full ? "claim full" : "claim", title: c, text: c }) : null));
    }
    return box;
  }
  function coverageOf() { const q = state.data && state.data.files.questions; return q && q.coverage && typeof q.coverage === "object" ? q.coverage : null; }
  // 仮説の行の「質問」: その仮説を聞く質問の番号。質問を置かないと決めた仮説は、その旨
  function questionsCell(r) {
    const cov = coverageOf(); if (!cov) return el("span", { class: "dim", text: "—" });
    const ids = (cov.questions_by_hypothesis || {})[String(r.id)] || [];
    const skip = (cov.hypotheses_skipped || []).find((u) => u.hypothesis_id === String(r.id));
    const f = document.createDocumentFragment();
    ids.forEach((id) => f.append(idLink(id), " "));
    if (skip) f.append(el("span", { class: "badge muted", title: skip.note || "", text: "質問を置かない" }));
    if (!ids.length && !skip) f.append(el("span", { class: "dim", text: "—" }));
    return f;
  }
  const Q_FILTERS = [
    { k: "all", h: "すべて", test: () => true },
    { k: "keep", h: "残す", test: (r) => r.keep === "keep" && qDecided(r) },
    { k: "keep_draft", h: "残す（案）", test: (r) => r.keep === "keep" && !qDecided(r) },
    { k: "drop", h: "外す", test: (r) => r.keep === "drop" && qDecided(r) },
    { k: "drop_draft", h: "外す（案）", test: (r) => r.keep === "drop" && !qDecided(r) },
    { k: "undecided", h: "未定", test: (r) => r.keep !== "keep" && r.keep !== "drop" },
    { k: "open", h: "未確定（本人がまだ決めていない）", test: (r) => !qDecided(r) },  // 本人の理由が空の行と、理由はあるが残すか外すかが未定の行
  ];
  // 質問票の表の上: 絞り込みのボタン（件数つき）と、照合の1行
  function renderQuestionBar(wrap, info) {
    const all = rowsOf("questions", info);
    const bar = el("div", { class: "qbar", role: "group", "aria-label": "質問の絞り込み" });
    for (const f of Q_FILTERS) {
      const n = all.filter(f.test).length;
      if (!n && f.k !== "all" && f.k !== "open" && state.qf !== f.k) continue;   // 件数の無い区分は出さない（未確定は 0 件でも出す）
      bar.append(el("button", { type: "button", class: "chip" + (f.k === "open" && n ? " warn" : ""), "aria-pressed": String(state.qf === f.k),
        onclick: () => { state.qf = f.k; state.sel = null; pushHash(); render(); } }, f.h, el("span", { class: "count", text: String(n) })));
    }
    wrap.append(bar);
    const cov = info.coverage; if (!cov || typeof cov !== "object") return;  // 質問票が読めないとき（上に赤い行が出る）は、サーバが照合を添えない
    const line = el("div", { class: "qcov" });
    const part = (label, ids, cls, title) => {
      const s = el("span", { class: "part" + (ids.length && cls ? " " + cls : "") }, label + " " + ids.length + "件");
      if (ids.length) { s.append("（"); ids.forEach((id, i) => { if (i) s.append("・"); const a = idLink(id); if (title && Object.hasOwn(title, id)) a.title = title[id]; s.append(a); }); s.append("）"); }
      return s;
    };
    const notes = {}; (cov.hypotheses_skipped || []).forEach((u) => { if (u.note) notes[u.hypothesis_id] = u.note; });
    line.append(part("つながらない質問", cov.unlinked_questions || [], "warn"), part("質問の無い仮説", cov.hypotheses_without_question || [], "warn"),
      part("質問を置かないと決めた仮説", (cov.hypotheses_skipped || []).map((u) => u.hypothesis_id), "", notes));
    for (const c of cov.conflicts || []) {
      const s = el("span", { class: "part bad" }, "食い違い: ", idLink(c.hypothesis_id), " は質問を置かないと決めたが、");
      (c.questions || []).forEach((id, i) => { if (i) s.append("・"); s.append(idLink(id)); });
      s.append(" が聞いている"); line.append(s);
    }
    wrap.append(line);
  }
  // 表の列（ファイルごと）。fn は行から表示値を作る
  // --- 試作のシート。やめた試作（dropped）は、仮説を試す試作に数えない ---
  function mvpCoverageOf() { const m = state.data && state.data.files.mvps; return m && m.coverage && typeof m.coverage === "object" ? m.coverage : null; }
  function mvpStatusBadge(r) {
    const w = typeof r.status === "string" && Object.hasOwn(TAB_WORD.mvps.status, r.status) ? TAB_WORD.mvps.status[r.status] : null;
    return w ? el("span", { class: "badge " + w[1], text: w[0] }) : el("span", { class: "badge dim", text: r.status == null ? "未記入" : String(r.status) });
  }
  // 試作の行の「試す仮説」: 番号（リンク）と主張。2つ以上なら件数も出す
  function mvpHypCell(r, full) {
    const n = Array.isArray(r.hypothesis_ids) ? r.hypothesis_ids.filter((x) => typeof x === "string").length : 0;
    const cell = hypCell(r, full, "仮説なし");
    if (n < 2) return cell;
    return el("div", {}, el("span", { class: "dim", text: n + "件" }), cell);
  }
  // 仮説の行の「試作」: その仮説を試す試作の番号。試作では試さないと決めた仮説は、その旨（両方あれば食い違い）
  function mvpsCell(r, withNote) {
    const cov = mvpCoverageOf(); if (!cov) return el("span", { class: "dim", text: "—" });
    const by = (cov.by_hypothesis || {})[String(r.id)] || {};
    const ids = by.mvps || [];
    const unt = (cov.untested || []).find((u) => u.hypothesis_id === String(r.id));
    const f = document.createDocumentFragment();
    ids.forEach((id) => f.append(idLink(id), " "));
    if (unt) f.append(el("span", { class: "badge muted", title: unt.note || "", text: "試作では試さない" }), withNote && unt.note ? el("span", { class: "why", text: " " + unt.note }) : "");
    if (unt && ids.length) f.append(" ", el("span", { class: "badge bad", text: "食い違い" }));
    if (!ids.length && !unt) f.append(el("span", { class: "dim", text: withNote ? "試作なし" : "—" }));
    return f;
  }
  const M_FILTERS = [
    { k: "all", h: "すべて", test: () => true },
    { k: "live", h: "生きている試作", test: (r) => r.status !== "dropped" },
    { k: "dropped", h: "やめた", test: (r) => r.status === "dropped" },
  ];
  // 試作の表の上: 表の切り替え（試作ごと・仮説ごと）、絞り込みのボタン、照合の1行
  function renderMvpBar(wrap, info) {
    const all = rowsOf("mvps", info);
    const cov = info.coverage && typeof info.coverage === "object" ? info.coverage : null;
    const view = el("div", { class: "qbar", role: "group", "aria-label": "表の切り替え" });
    for (const [k, h] of [["mvp", "試作ごと"], ["hyp", "仮説ごと"]]) {
      view.append(el("button", { type: "button", class: "chip", "aria-pressed": String(state.mv === k), onclick: () => { state.mv = k; state.sel = null; state.sort = null; pushHash(); render(); } }, h));
    }
    wrap.append(view);
    const bar = el("div", { class: "qbar", role: "group", "aria-label": state.mv === "hyp" ? "仮説の絞り込み" : "試作の絞り込み" });
    if (state.mv === "hyp") {
      const n = cov ? (cov.hypotheses_unchecked || []).length : 0;
      for (const [k, h, c] of [["all", "すべて", rowsOf("hypotheses", state.data.files.hypotheses).length], ["unchecked", "試作でも質問でも確かめられない仮説", n]]) {
        bar.append(el("button", { type: "button", class: "chip" + (k === "unchecked" && c ? " warn" : ""), "aria-pressed": String(state.mh === k), onclick: () => { state.mh = k; pushHash(); render(); } }, h, el("span", { class: "count", text: String(c) })));
      }
    } else {
      for (const f of M_FILTERS) {
        const n = all.filter(f.test).length;
        if (!n && f.k !== "all" && state.mf !== f.k) continue;   // 件数の無い区分は出さない
        bar.append(el("button", { type: "button", class: "chip", "aria-pressed": String(state.mf === f.k), onclick: () => { state.mf = f.k; state.sel = null; pushHash(); render(); } }, f.h, el("span", { class: "count", text: String(n) })));
      }
    }
    wrap.append(bar);
    if (!cov) return;   // 試作のシートが読めないとき（上に赤い行が出る）は、サーバが照合を添えない
    const line = el("div", { class: "qcov" });
    const part = (label, ids, cls, title) => {
      const s = el("span", { class: "part" + (ids.length && cls ? " " + cls : "") }, label + " " + ids.length + "件");
      if (ids.length) { s.append("（"); ids.forEach((id, i) => { if (i) s.append("・"); const a = idLink(id); if (title && Object.hasOwn(title, id)) a.title = title[id]; s.append(a); }); s.append("）"); }
      return s;
    };
    const notes = {}; (cov.untested || []).forEach((u) => { if (u.note) notes[u.hypothesis_id] = u.note; });
    line.append(part("どの仮説も試さない試作", cov.unlinked_mvps || [], "warn"), part("試作でも質問でも確かめられない仮説", cov.hypotheses_unchecked || [], "warn"),
      part("試作の無い仮説", cov.hypotheses_without_mvp || [], ""), part("確かめないと決めた仮説", cov.hypotheses_decided_unchecked || [], "", notes));
    for (const c of cov.conflicts || []) {
      const s = el("span", { class: "part bad" }, "食い違い: ", idLink(c.hypothesis_id), " は試作では試さないと決めたが、");
      (c.mvps || []).forEach((id, i) => { if (i) s.append("・"); s.append(idLink(id)); });
      s.append(" が試している"); line.append(s);
    }
    if (cov.question_sheet === "none") line.append(el("span", { class: "part", text: "（質問票なし）" }));
    if (cov.question_sheet === "unreadable") line.append(el("span", { class: "part bad", text: "（質問票を読めない）" }));
    wrap.append(line);
  }
  // 「仮説ごと」の表: 箱の仮説の全部を1行ずつ（手で作った対応表と同じ向き）。行は選べない（番号のリンクで仮説・試作・質問へ飛ぶ）
  function renderByHypothesis(wrap, info) {
    const cov = info.coverage && typeof info.coverage === "object" ? info.coverage : null;
    if (!cov) return;
    let hyps = rowsOf("hypotheses", state.data.files.hypotheses).slice();
    const q = state.filter.trim().toLowerCase();
    const unchecked = new Set(cov.hypotheses_unchecked || []);
    if (state.mh === "unchecked") hyps = hyps.filter((h) => unchecked.has(String(h.id)));
    const noteOf = (h) => (cov.notes || {})[String(h.id)] || {};
    if (q) hyps = hyps.filter((h) => (valuesText(h) + valuesText(noteOf(h)) + valuesText((cov.by_hypothesis || {})[String(h.id)])).includes(q));
    if (!hyps.length) { wrap.append(el("div", { class: "empty", text: "この絞り込みに当たる仮説はありません" })); return; }
    const withQ = cov.question_sheet === "ok";   // 質問票の無い箱・読めない箱では「質問」の列を出さない
    const heads = ["仮説", "試作"].concat(withQ ? ["質問"] : [], ["分かること", "分からないこと"]);
    const thead = el("thead"), tr = el("tr"); heads.forEach((h) => tr.append(el("th", { class: "plain", text: h }))); thead.append(tr);
    const tbody = el("tbody");
    for (const h of hyps) {
      const id = String(h.id), n = noteOf(h);
      const row = el("tr", { "data-id": id, class: unchecked.has(id) ? "plain gap" : "plain" });
      row.append(el("td", {}, el("div", { class: "hyp" }, idLink(id), badge("status", h.status), unchecked.has(id) ? el("span", { class: "badge warn", text: "確かめられない" }) : null),
        el("div", { class: "claim-line", text: typeof h.claim === "string" ? h.claim : "" })));
      row.append(el("td", {}, mvpsCell(h, true)));
      if (withQ) { const qs = ((cov.by_hypothesis || {})[id] || {}).questions || []; const f = document.createDocumentFragment(); qs.forEach((x) => f.append(idLink(x), " ")); row.append(el("td", {}, qs.length ? f : el("span", { class: "dim", text: "質問なし" }))); }
      for (const k of ["shows", "not_shows"]) row.append(el("td", { class: "text" }, n[k] ? el("div", { class: "full" }, linkify(n[k])) : el("span", { class: "dim", text: "—" })));
      tbody.append(row);
    }
    wrap.append(el("table", {}, thead, tbody));
  }
  const COLS = {
    hypotheses: [
      { k: "id", h: "ID", cls: "id" }, { k: "kind", h: "種類" }, { k: "claim", h: "主張", cls: "title" }, { k: "status", h: "状態" },
      { k: "priority", h: "優先" }, { k: "due", h: "期限", cls: "date" },
      { k: "_evidence", h: "根拠", cls: "num", fn: (r) => countOf(r.evidence) },
      { k: "_judge", h: "最新の判定", fn: (r) => lastJudgement(r) },
      { k: "_questions", h: "質問", node: (r) => questionsCell(r), fn: (r) => ((coverageOf() || {}).questions_by_hypothesis || {})[String(r.id)] || [] },
      { k: "_mvps", h: "試作", node: (r) => mvpsCell(r, false), fn: (r) => (((mvpCoverageOf() || {}).by_hypothesis || {})[String(r.id)] || {}).mvps || [] },
    ],
    mvps: [
      { k: "id", h: "ID", cls: "id" }, { k: "name", h: "名前", cls: "title" }, { k: "status", h: "状態", node: (r) => mvpStatusBadge(r) },
      { k: "order", h: "順番", cls: "num" }, { k: "hypothesis_ids", h: "試す仮説", node: (r) => mvpHypCell(r, false) },
      { k: "shows", h: "分かること", cls: "text" }, { k: "not_shows", h: "分からないこと", cls: "text" },
    ],
    questions: [
      { k: "id", h: "ID", cls: "id" }, { k: "text", h: "質問", cls: "title" },
      { k: "hypothesis_ids", h: "仮説", node: (r) => hypCell(r, false) }, { k: "where", h: "どこで", cls: "text" },
      { k: "keep", h: "残すか", node: (r) => keepBadge(r) },
      { k: "owner_reason", h: "本人の理由", cls: "text", node: (r) => (filled(r.owner_reason) ? null : el("span", { class: "badge dim", text: "未確定" })), fn: (r) => (filled(r.owner_reason) ? r.owner_reason : "") },
      { k: "decided_on", h: "決めた日", cls: "date" },
    ],
    issues: [
      { k: "id", h: "ID", cls: "id" }, { k: "question", h: "問い", cls: "title" }, { k: "status", h: "状態" }, { k: "priority", h: "優先" },
      { k: "owner", h: "担当" }, { k: "due", h: "期限", cls: "date" }, { k: "answer", h: "答え", cls: "text" },
    ],
    wbs: [
      { k: "id", h: "ID", cls: "id", indent: true }, { k: "deliverable", h: "成果物", cls: "title" }, { k: "status", h: "状態" },
      { k: "milestone_id", h: "節目" }, { k: "_fc", h: "見込み", cls: "date", fn: (r) => range(r.schedule && r.schedule.forecast) },
      { k: "_ac", h: "実績", cls: "date", fn: (r) => range(r.schedule && r.schedule.actual) }, { k: "owner", h: "担当" }, { k: "depends", h: "依存" },
    ],
    roadmap: [
      { k: "id", h: "ID", cls: "id" }, { k: "milestone", h: "節目", cls: "title" }, { k: "period", h: "時期", cls: "date" }, { k: "status", h: "状態" }, { k: "wbs_ids", h: "WBS" },
    ],
    todo: [
      { k: "id", h: "ID", cls: "id" }, { k: "title", h: "題名", cls: "title" }, { k: "status", h: "状態" }, { k: "owner", h: "担当" },
      { k: "wbs_id", h: "WBS" }, { k: "due", h: "期限", cls: "date" }, { k: "source", h: "出どころ", cls: "text" },
    ],
    stakeholders: [
      { k: "id", h: "ID", cls: "id" }, { k: "name", h: "名前", cls: "text" }, { k: "role", h: "立場", cls: "title" }, { k: "organization", h: "所属", cls: "text" },
      { k: "_influence", h: "影響", fn: (r) => TAB_WORD.stakeholders.influence[r.influence] || r.influence },
      { k: "_status", h: "関わり", fn: (r) => (TAB_WORD.stakeholders.status[r.status] || [r.status])[0] },
      { k: "updated_on", h: "確認した日", cls: "date" },
    ],
    context: [
      { k: "name", h: "名前" }, { k: "url", h: "場所", cls: "id" }, { k: "summary", h: "要約", cls: "text" },
    ],
    backlog: [
      { k: "id", h: "ID", cls: "id" }, { k: "name", h: "名前", cls: "title" }, { k: "status", h: "状態" }, { k: "priority", h: "優先" },
      { k: "dependencies", h: "依存" }, { k: "_ac", h: "受入条件", cls: "num", fn: (r) => countOf(r.acceptance_criteria) },
      { k: "scheduled_for", h: "実行時期", cls: "date" }, { k: "due", h: "期限", cls: "date" }, { k: "output", h: "成果物", cls: "text" },
    ],
  };
  // Layer の YAML から表の行を取り出す（registers は rows をサーバが返す）
  function rowsOf(key, info) {
    if (!info) return [];
    if (Array.isArray(info.rows)) return info.rows;
    const d = info.data;
    if (!d || typeof d !== "object") return [];
    if (key === "context") {
      const seen = new Set();
      return (Array.isArray(d.context_documents) ? d.context_documents : []).map((x, i) => {
        if (!x || typeof x !== "object") return { id: "c" + i, name: String(x == null ? "" : x) };
        let id = x.url ? String(x.url) : "c" + i;
        if (seen.has(id)) id += "#" + i;
        seen.add(id);
        return { id, ...x };
      });
    }
    if (key === "backlog") return Array.isArray(d.tasks) ? d.tasks.filter((t) => t && typeof t === "object").map((t, i) => (t.id == null || t.id === "" ? { id: "t" + i, ...t } : t)) : [];
    return [];
  }

  const state = { items: [], index: null, data: null, tab: "hypotheses", filter: "", sort: null, sel: null, sig: "", layer: null, at: null, notice: "", hold: false, qf: "all", mv: "mvp", mf: "all", mh: "all" };  // hold: URL で指定された Layer を開けていない（URL を書き換えない）
  const SCOPE_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$/;  // サーバの /api/find が受ける形と同じ
  const PICK_MAX = 200;   // 「案件を選ぶ」に一度に並べる数（超えたら言葉で絞る）
  const pick = { rows: [], total: 0, matched: 0, seq: 0, timer: null, cands: false, want: null };  // want: 候補を選んだ後に開くタブと行（?task= など）
  const known = {}; // id -> file（リンクにするのは今ある ID だけ）

  function valuesText(v) {
    if (v == null) return "";
    if (typeof v !== "object") return String(v).toLowerCase() + " ";
    return (Array.isArray(v) ? v : Object.values(v)).map(valuesText).join("");
  }
  function isUnknown(v) { return v == null || (typeof v === "string" && UNKNOWN.has(v.trim().toLowerCase())); }
  function countOf(v) { return Array.isArray(v) ? String(v.length) : (v ? "1" : ""); }
  function range(s) { if (!s || typeof s !== "object") return ""; const a = s.start || "", b = s.end || ""; return a || b ? `${a}〜${b}` : ""; }
  function lastJudgement(r) {
    const j = Array.isArray(r.judgements) ? r.judgements.filter((x) => x && typeof x === "object") : [];
    if (!j.length) return "";
    const l = j[j.length - 1];
    return `${WORD.verdict[l.verdict] || l.verdict || ""}（${WORD.judged_by[l.judged_by] || l.judged_by || ""}・${l.date || ""}）`;
  }
  function fileOf(id) { if (known[id]) return known[id]; for (const [re, f] of ID_FILE) if (re.test(id)) return f; return null; }
  function idTokens(text) {
    const out = []; let m; ID_TOKEN.lastIndex = 0;
    while ((m = ID_TOKEN.exec(text))) out.push([m.index, m[0]]);
    return out;
  }
  function el(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) e.append(k);
    return e;
  }
  // 文字列の中の ID をリンクにして返す（今ある ID だけ）
  function linkify(text) {
    const frag = document.createDocumentFragment();
    let last = 0;
    for (const [at, id] of idTokens(text)) {
      if (!known[id]) continue;
      if (at > last) frag.append(text.slice(last, at));
      frag.append(el("a", { class: "ref", href: "#", onclick: (ev) => { ev.preventDefault(); ev.stopPropagation(); goTo(id); } }, id));
      last = at + id.length;
    }
    if (last < text.length) frag.append(text.slice(last));
    return frag;
  }
  function badge(key, v) {
    const w = WORD[key] && typeof v === "string" ? WORD[key][v] : undefined;
    if (Array.isArray(w)) return el("span", { class: "badge " + w[1], text: w[0] });
    if (typeof w === "string") return el("span", { class: "badge", text: w });
    if (isUnknown(v)) return el("span", { class: "badge dim", text: v == null ? "未記入" : String(v) });
    return el("span", { class: "badge", text: String(v) });
  }
  function cellValue(col, row) {
    if (col.node) { const n = col.node(row); if (n) return n; }   // 列が自分で描く（質問票の仮説・残すか など）。null なら下のふつうの描き方
    const raw = col.fn ? col.fn(row) : row[col.k];
    if (col.k === "status" || col.k === "priority" || col.k === "kind") return badge(col.k, raw);
    if (Array.isArray(raw)) { const f = document.createDocumentFragment(); raw.forEach((x) => f.append(typeof x === "string" ? linkify(x) : el("span", { text: JSON.stringify(x) }), " ")); return raw.length ? f : el("span", { class: "dim", text: "—" }); }
    if (isUnknown(raw)) return el("span", { class: "dim", text: raw == null || raw === "" ? "—" : String(raw) });
    const s = String(raw);
    if (col.cls === "text") return el("div", { class: "clip", title: s }, linkify(s));
    if (col.cls === "title") return el("div", { class: "full" }, linkify(s));  // 題名の列は切らずに全文を折り返す
    return linkify(s);
  }

  // --- 描画 ---------------------------------------------------------------
  // --- 案件を選ぶ（検索つきの一覧。保存の新しい順。BacklogLive の「Layer を選ぶ」と同じ考え方） ---------
  const FORM_WORD = { sheets: "", registers: "旧 registers", plain: "一般の YAML" };
  const STATUS_WORD = { completed: ["完了", "ok"], cancelled: ["中止", "neutral"], paused: ["保留", "warn"], deferred: ["保留", "warn"], planned: ["予定", "neutral"] };
  function sameScope(it) { return it.scope_id != null && state.items.filter((x) => String(x.scope_id) === String(it.scope_id)).length > 1; }
  function shortTime(s) { const m = /^\d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2})/.exec(s || ""); return m ? `${Number(m[1])}/${Number(m[2])} ${m[3]}` : ""; }
  function pickButton(it, cand) {
    const b = el("button", { type: "button", class: it.index === state.index ? "active" : "" });
    const top = el("span", { class: "l-top" });
    if (it.scope_id != null) top.append(el("span", { class: "sid", text: String(it.scope_id) }));
    top.append(el("span", { class: "lname", text: it.name || "" }));
    if (it.origin === "path") top.append(el("span", { class: "badge neutral", text: "指定" }));
    if (it.has_registers === false && it.form !== "plain") top.append(el("span", { class: "badge dim", text: "箱なし" }));
    if (FORM_WORD[it.form]) top.append(el("span", { class: "badge dim", text: FORM_WORD[it.form] }));
    const sw = STATUS_WORD[it.status];
    if (sw) top.append(el("span", { class: "badge " + sw[1], text: sw[0] }));
    b.append(top);
    if (it.goal) b.append(el("span", { class: "lgoal", text: it.goal }));
    const where = it.layer || it.at || it.registers || it.plain || "";
    b.append(el("span", { class: "lrel", text: where + (shortTime(it.saved_at) ? `  ・保存 ${shortTime(it.saved_at)}` : "") }));
    b.addEventListener("click", () => openItem(it, cand ? it.at : (sameScope(it) ? it.layer : null)));
    return el("li", null, b);
  }
  function renderPicker(note) {
    const shown = pick.rows.slice(0, PICK_MAX);
    $("#layer-list").replaceChildren(...shown.map((it) => pickButton(it, pick.cands)));
    $("#picker-note").textContent = note != null ? note
      : (pick.matched > shown.length ? `${pick.matched} 件のうち、保存の新しい ${shown.length} 件（全 ${pick.total} 件）。言葉を足すと絞れます`
        : pick.matched === pick.total ? `保存の新しい順に ${pick.total} 件` : `${pick.matched} 件（全 ${pick.total} 件）`);
  }
  async function loadPicker() {
    const q = $("#picker-q").value.trim();
    const seq = ++pick.seq;
    try {
      const j = await getJSON("/api/list" + (q ? "?q=" + encodeURIComponent(q) : ""));
      if (seq !== pick.seq) return;  // 後から打った言葉の結果を、先の結果で上書きしない
      if (!j.ok) { $("#picker-note").textContent = j.error || "一覧を読めませんでした"; return; }
      pick.rows = j.items || []; pick.total = j.total || 0; pick.matched = j.matched != null ? j.matched : pick.rows.length; pick.cands = false;
      if (!q) state.items = pick.rows;
      renderPicker();
    } catch (e) { if (seq === pick.seq) $("#picker-note").textContent = "一覧を読めませんでした（サーバに届きません）"; }
  }
  function showCandidates(cands, note) {
    clearTimeout(pick.timer);  // 打ちかけの検索が、後から候補を上書きしないように
    pick.seq++; pick.cands = true; pick.rows = cands; pick.total = pick.matched = cands.length;
    $("#picker-q").value = "";
    renderPicker(note);
    $("#picker").dataset.keep = "1";  // 候補を出した直後は、開いたときの一覧の読み込みで上書きしない
    $("#picker").open = true;
  }
  function closePicker(focus) { $("#picker").open = false; if (focus) $("#picker-summary").focus(); }
  // 一覧・候補から1つ選ぶ。URL は ?layer=<scope_id>（同じ scope_id が複数あるときは &at=）にして履歴に積む
  function openItem(it, at) {
    state.index = it.index; state.layer = it.scope_id != null ? String(it.scope_id) : null; state.at = state.layer ? (at || null) : null;
    state.sel = null; state.sort = null; state.sig = ""; state.notice = ""; state.hold = false;
    if (pick.cands && pick.want) { state.tab = pick.want.tab; state.sel = pick.want.sel; }  // URL で指定されていた行を、選んだ Layer で開く
    pick.want = null;
    if (!state.items.some((x) => x.index === it.index)) state.items = state.items.concat([it]);
    closePicker(true); pushHash(true); poll();
  }
  function renderHead() {
    const d = state.data; if (!d) return;
    $("#head-name").textContent = d.display_name || d.name || "";
    const bits = [];
    if (d.scope_id) bits.push(d.scope_id);
    if (d.registers) bits.push(d.registers); else if (d.layer) bits.push(d.layer); else if (d.plain) bits.push(d.plain);
    $("#head-meta").textContent = bits.join(" · ");
  }
  function renderTabs() {
    const nav = $("#tabs"); nav.replaceChildren();
    const files = state.data ? state.data.files : {};
    let lastGroup = null;
    for (const f of FILES) {
      const info = files[f.key];
      if (!info) continue;  // 箱の無い Layer・Layer の無い箱では、その組のタブを出さない
      if ((f.key === "questions" || f.key === "mvps" || f.key === "stakeholders") && !info.exists && !rowsOf(f.key, info).length) continue;  // 質問票・試作・ステークホルダーのシートの無い箱では、そのタブを出さない
      if (lastGroup && lastGroup !== f.group) nav.append(el("span", { class: "tab-sep", text: "｜" }));
      lastGroup = f.group;
      const n = rowsOf(f.key, info).length;
      const count = (f.key === "intent" || f.key === "plain") ? "" : (info.exists ? String(n) : "なし");
      const b = el("button", { class: "tab", role: "tab", "aria-selected": String(state.tab === f.key), onclick: () => { state.tab = f.key; state.sel = null; state.sort = null; pushHash(); render(); } }, f.label, count ? el("span", { class: "n", text: count }) : null);
      if (!info.exists && !n) b.disabled = true;
      nav.append(b);
    }
  }
  function rowsFor(key) {
    const info = state.data && state.data.files[key];
    let rows = rowsOf(key, info).slice();
    const q = state.filter.trim().toLowerCase();
    if (q) rows = rows.filter((r) => valuesText(r).includes(q));
    if (key === "questions" && state.qf !== "all") { const f = Q_FILTERS.find((x) => x.k === state.qf); if (f) rows = rows.filter(f.test); }
    if (key === "mvps" && state.mf !== "all") { const f = M_FILTERS.find((x) => x.k === state.mf); if (f) rows = rows.filter(f.test); }
    if (key === "mvps" && !state.sort) {   // 並べ替えていないときは作る順番の順（順番の無い行は後ろ。同じ順番はシートの並びのまま）
      const ord = (r) => (Number.isInteger(r.order) && r.order >= 1 ? r.order : Infinity);
      rows = rows.map((r, i) => [r, i]).sort((a, b) => (ord(a[0]) - ord(b[0])) || (a[1] - b[1])).map((x) => x[0]);
    }
    if (state.sort) {
      const { k, dir } = state.sort; const col = COLS[key].find((c) => c.k === k);
      const val = (r) => { const v = col && col.fn ? col.fn(r) : r[k]; return isUnknown(v) ? "￿" : String(Array.isArray(v) ? v.join(",") : v); };
      rows.sort((a, b) => val(a).localeCompare(val(b), "ja", { numeric: true }) * dir);
    }
    return rows;
  }
  function renderTable() {
    const wrap = $("#table-wrap"); wrap.replaceChildren();
    const key = state.tab, info = state.data && state.data.files[key];
    if (!info) { wrap.append(el("div", { class: "empty", text: "置き場を選んでください" })); return; }
    if (info.error) wrap.append(el("div", { class: "errbox", text: `${key === "plain" && state.data.plain ? state.data.plain.split("/").pop() : key + ".yaml"}: ${info.error}` }));
    if (key === "intent") { renderIntent(wrap, info); return; }
    if (key === "plain") { renderPlain(wrap, info); return; }
    if (key === "backlog" && state.data.scope_id) {
      wrap.append(el("div", { class: "hint" }, "進み具合の図は ", el("a", { class: "ext", href: BACKLOG_LIVE + "?layer=" + encodeURIComponent(state.data.scope_id), target: "_blank", rel: "noopener" }, "BacklogLive で見る"), "（起動していないときは開けません）"));
    }
    if (key === "issues" && info.charter && typeof info.charter === "object") {
      const c = el("div", { class: "charter" });
      for (const k of ["change_conditions", "exit_conditions"]) {
        const v = info.charter[k];
        c.append(el("h3", { text: LABEL[k] || k }));
        const ul = el("ul");
        (Array.isArray(v) ? v : [v]).forEach((x) => ul.append(el("li", { class: isUnknown(x) ? "dim" : "" }, isUnknown(x) ? String(x == null ? "未記入" : x) : linkify(String(x)))));
        c.append(ul);
      }
      wrap.append(c);
    }
    if (key === "questions" && info.exists) renderQuestionBar(wrap, info);
    if (key === "mvps" && !(info.coverage && typeof info.coverage === "object")) state.mv = "mvp";   // 照合の無いとき（シートを読めない）は「仮説ごと」の表を出せないので、試作の表に戻す
    if (key === "mvps" && info.exists) { renderMvpBar(wrap, info); if (state.mv === "hyp" && info.coverage) { renderByHypothesis(wrap, info); return; } }
    const rows = rowsFor(key);
    if (!rows.length) { wrap.append(el("div", { class: "empty", text: info.exists ? ((key === "questions" || key === "mvps") && rowsOf(key, info).length ? "この絞り込みに当たる行はありません" : "行がありません") : `${key}.yaml はありません` })); return; }
    const cols = colsFor(key);
    const thead = el("thead"), tr = el("tr");
    for (const c of cols) {
      const arrow = state.sort && state.sort.k === c.k ? (state.sort.dir > 0 ? "▲" : "▼") : "";
      tr.append(el("th", { onclick: () => { state.sort = state.sort && state.sort.k === c.k ? (state.sort.dir > 0 ? { k: c.k, dir: -1 } : null) : { k: c.k, dir: 1 }; render(); } }, c.h, el("span", { class: "arrow", text: arrow })));
    }
    thead.append(tr);
    const tbody = el("tbody");
    for (const r of rows) {
      const id = String(r.id == null ? "" : r.id);
      const trr = el("tr", { "data-id": id, class: state.sel === id ? "sel" : "", onclick: () => { state.sel = id; pushHash(); render(); } });
      for (const c of cols) {
        const td = el("td", { class: c.cls || "" }, cellValue(c, r));
        if (c.indent) { const depth = Math.min(3, (id.match(/\./g) || []).length); if (depth) td.classList.add("indent-" + depth); }
        trr.append(td);
      }
      tbody.append(trr);
    }
    wrap.append(el("table", {}, thead, tbody));
    if (state.sel) { const t = tbody.querySelector(`tr[data-id="${CSS.escape(state.sel)}"]`); if (t && t.scrollIntoView) t.scrollIntoView({ block: "nearest" }); }
  }
  function renderValue(v, depth) {
    if (v == null || v === "") return el("span", { class: "dim", text: "—" });
    if (typeof v === "string") return isUnknown(v) ? el("span", { class: "dim", text: v }) : el("span", {}, linkify(v));
    if (typeof v !== "object") return el("span", { text: String(v) });
    if (Array.isArray(v)) {
      if (!v.length) return el("span", { class: "dim", text: "—" });
      const ul = el("ul");
      v.forEach((x) => ul.append(el("li", {}, renderValue(x, depth + 1))));
      return ul;
    }
    const box = el("div", { class: depth ? "sub" : "" });
    const dl = el("dl", { class: "kv" });
    for (const [k, x] of Object.entries(v)) { dl.append(el("dt", { text: LABEL[k] || k })); dl.append(el("dd", {}, renderValue(x, depth + 1))); }
    box.append(dl); return box;
  }
  // 一般の YAML: 最上位のキーを見出し、mapping は キー: 値、list は箇条書き、mapping の list は札、深い所は折りたたみ
  const CARD_PAGE = 200;   // 札はこの数ずつ出す（大きい YAML で固まらないように）
  const KEY_PAGE = 200;    // mapping のキーはこの数ずつ
  const LI_PAGE = 500;     // スカラーだけの list はこの数ずつ
  // 親に N 件ずつ足し、残りがあれば「さらに表示」を置く
  function paged(parent, total, page, addRange, unit) {
    const step = (from) => {
      const to = Math.min(total, from + page);
      addRange(from, to);
      if (to < total) {
        const more = el("button", { class: "tab y-more", onclick: () => { more.remove(); step(to); } }, `さらに ${Math.min(page, total - to)} ${unit}を表示（残り ${total - to}）`);
        parent.append(more);
      }
    };
    step(0);
  }
  const OPEN_CARDS = 50;   // 浅い所で最初から開く札の数
  function scalarNode(v) {
    if (v == null) return el("span", { class: "dim", text: "—" });
    if (v === "") return el("span", { class: "dim", text: "（空の文字列）" });
    if (typeof v === "boolean") return el("span", { class: "badge", text: v ? "はい" : "いいえ" });
    if (typeof v === "number") return el("span", { class: "num-val", text: String(v) });
    const t = String(v);
    return isUnknown(t) ? el("span", { class: "dim", text: t }) : el("span", { class: t.includes("\n") ? "pre" : "" }, linkify(t));
  }
  function cardTitle(m) {
    for (const k of ["title", "name", "id", "claim", "question", "summary", "label"]) {
      if ((typeof m[k] === "string" && m[k]) || typeof m[k] === "number") return String(m[k]);
    }
    const first = Object.values(m).find((x) => typeof x === "string" && x && x.length <= 40);  // 長文を題名にしない
    return first || "";
  }
  function clipTitle(t) { return t; }  // 札の題名も全文（折り返しは CSS の .y-title）
  // details の中身は初めて開いたときに作る（閉じたままの巨大な木を作らない）
  function lazyDetails(d, build) {
    if (d.open) { d.append(build()); return d; }
    d.addEventListener("toggle", () => { if (d.open && !d.dataset.built) { d.dataset.built = "1"; d.append(build()); } }, { once: false });
    return d;
  }
  function treeNode(v, depth) {
    if (v == null || typeof v !== "object") return scalarNode(v);
    if (Array.isArray(v)) {
      if (!v.length) return el("span", { class: "dim", text: "（空）" });
      const allScalar = v.every((x) => x == null || typeof x !== "object");
      if (allScalar) {
        const box = el("div"); const ul = el("ul", { class: "y-list" }); box.append(ul);
        paged(box, v.length, LI_PAGE, (from, to) => { for (let i = from; i < to; i++) ul.append(el("li", {}, scalarNode(v[i]))); }, "件");
        return box;
      }
      const wrap = el("div", { class: "y-cards" });
      paged(wrap, v.length, CARD_PAGE, (from, to) => {
        for (let i = from; i < to; i++) {
          const x = v[i];
          if (x && typeof x === "object" && !Array.isArray(x)) {
            const d = el("details", { class: "y-card" }); if (depth < 2 && i < OPEN_CARDS) d.open = true;
            d.append(el("summary", {}, el("span", { class: "y-idx", text: String(i + 1) }), " ", el("span", { class: "y-title" }, linkify(clipTitle(String(cardTitle(x)))))));
            wrap.append(lazyDetails(d, () => mapNode(x, depth + 1)));
          } else wrap.append(el("div", { class: "y-item" }, el("span", { class: "y-idx", text: String(i + 1) }), " ", treeNode(x, depth + 1)));
        }
      }, "件");
      return wrap;
    }
    return mapNode(v, depth);
  }
  function mapNode(m, depth) {
    const keys = Object.keys(m);
    if (!keys.length) return el("span", { class: "dim", text: "（空）" });
    const box = el("div"); const dl = el("dl", { class: "y-map" }); box.append(dl);
    paged(box, keys.length, KEY_PAGE, (from, to) => {
      for (let i = from; i < to; i++) {
        const k = keys[i], v = m[k];
        const big = v && typeof v === "object" && (Array.isArray(v) ? v.length > 0 : Object.keys(v).length > 0);
        dl.append(el("dt", { class: "y-key", text: k }));
        const small = big && !Array.isArray(v) && Object.keys(v).length === 1;  // 1項目だけの mapping は畳まない
        if (big && depth >= 3 && !small) { const d = el("details", { class: "y-fold" }); d.append(el("summary", { text: Array.isArray(v) ? `${v.length} 件` : `${Object.keys(v).length} 項目` })); dl.append(el("dd", {}, lazyDetails(d, () => treeNode(v, depth + 1)))); }
        else dl.append(el("dd", {}, treeNode(v, depth + 1)));
      }
    }, "項目");
    return box;
  }
  function renderPlain(wrap, info) {
    const d = info.data;
    if (info.error && (d === null || d === undefined)) return;  // 壊れているときは案内1行だけ
    if (d === null || d === undefined) { wrap.append(el("div", { class: "empty", text: info.exists ? "中身が空です" : "ファイルがありません" })); return; }
    if (typeof d !== "object") { wrap.append(section("値", scalarNode(d))); return; }
    if (Array.isArray(d)) { wrap.append(section("一覧（" + d.length + " 件）", treeNode(d, 0))); return; }
    const entries = Object.entries(d);
    paged(wrap, entries.length, KEY_PAGE, (from, to) => {
      for (let i = from; i < to; i++) {
        const [k, v] = entries[i];
        const sec = el("section", { class: "sec y-top" }, el("h3", { class: "y-h", text: k }));
        sec.append(treeNode(v, 1)); wrap.append(sec);
      }
    }, "項目");
  }
  function section(title, body) { return el("section", { class: "sec" }, el("h3", { text: title }), body); }
  function renderIntent(wrap, info) {
    const d = info.data;
    if (!d || typeof d !== "object") { wrap.append(el("div", { class: "empty", text: "intent.yaml を読めません" })); return; }
    const head = el("div", { class: "intent-head" });
    head.append(el("div", { class: "intent-title" }, el("span", { class: "id", text: String(d.scope_id || "") }), " ", String(d.display_name || d.scope_name || "")));
    const meta = el("div", { class: "intent-meta" });
    for (const [k, v] of [["status", d.status], ["workflow_depth", d.workflow_depth], ["mode", d.mode], ["deadline", d.deadline], ["owner", d.owner]]) {
      if (v == null) continue;
      meta.append(el("span", { class: "meta" }, el("span", { class: "k", text: (LABEL[k] || k) + " " }), k === "status" ? badge("status", v) : el("span", { text: String(v) })));
    }
    head.append(meta); wrap.append(head);
    const g = d.goal && typeof d.goal === "object" && !Array.isArray(d.goal) ? d.goal : {};
    const goalIsMap = d.goal && typeof d.goal === "object" && !Array.isArray(d.goal);
    const desc = goalIsMap ? (g.description == null ? "" : g.description) : d.goal;
    wrap.append(section("ゴール", typeof desc === "string" ? (desc ? el("p", { class: "goal" }, linkify(desc)) : el("span", { class: "dim", text: "—" })) : renderValue(desc, 0)));
    const sc = Array.isArray(g.success_criteria) ? g.success_criteria : [];
    const ol = el("ol"); sc.forEach((x) => ol.append(el("li", {}, renderValue(x, 1))));
    wrap.append(section("成功条件", sc.length ? ol : (g.success_criteria != null ? renderValue(g.success_criteria, 0) : el("span", { class: "dim", text: "—" }))));
    const gRest = Object.fromEntries(Object.entries(g).filter(([k]) => k !== "description" && k !== "success_criteria"));
    if (Object.keys(gRest).length) wrap.append(section("ゴールのそのほか（範囲外・候補・経緯など）", renderValue(gRest, 0)));
    if (d.classification) wrap.append(section("分類", renderValue(d.classification, 0)));
    if (d.membership) wrap.append(section("業務所属", renderValue(d.membership, 0)));
    const rp = d.request_provenance;
    if (rp && typeof rp === "object") {
      const o = rp.original_request && typeof rp.original_request === "object" && !Array.isArray(rp.original_request) ? rp.original_request : null;
      const box = el("div", {});
      if (o && typeof o.text === "string") box.append(el("blockquote", { class: "quote" }, o.text), el("div", { class: "muted-text", text: (o.source ? "出典: " + String(o.source) : "") + (rp.via ? "　窓口: " + String(rp.via) : "") }));
      else box.append(renderValue(rp.original_request, 0), rp.via ? el("div", { class: "muted-text", text: "窓口: " + String(rp.via) }) : null);
      const ch = Array.isArray(rp.explicit_changes) ? rp.explicit_changes : [];
      if (ch.length) { const ul = el("ul"); ch.forEach((x) => ul.append(el("li", {}, renderValue(x, 1)))); box.append(el("div", { class: "muted-text", text: "明示の変更:" }), ul); }
      wrap.append(section("原要求", box));
    }
    const shown = new Set(["scope_id", "display_name", "scope_name", "status", "workflow_depth", "mode", "deadline", "owner", "goal", "classification", "membership", "request_provenance"]);
    const rest = Object.fromEntries(Object.entries(d).filter(([k]) => !shown.has(k)));
    if (Object.keys(rest).length) wrap.append(section("そのほかの欄", renderValue(rest, 0)));
  }
  function renderDetail() {
    const aside = $("#detail");
    const rows = rowsOf(state.tab, state.data && state.data.files[state.tab]);
    const row = state.sel ? rows.find((r) => String(r.id) === state.sel) : null;
    if (!row) { aside.hidden = true; aside.replaceChildren(); return; }
    aside.hidden = false; aside.replaceChildren();
    const title = row.claim || row.question || row.deliverable || row.milestone || row.title || row.name || (state.tab === "questions" ? row.text : "") || "";
    aside.append(el("h2", {}, el("span", { class: "id", text: String(row.id) }), el("span", { class: "title", text: String(title) }), el("button", { class: "close", title: "閉じる", onclick: () => { state.sel = null; pushHash(); render(); } }, "×")));
    const order = Object.keys(row).filter((k) => k !== "id");
    const dl = el("dl", { class: "kv" });
    for (const k of order) {
      dl.append(el("dt", { text: (TAB_LABEL[state.tab] || {})[k] || LABEL[k] || k }));
      const v = row[k];
      const tw = typeof v === "string" ? ((TAB_WORD[state.tab] || {})[k] || {})[v] : undefined;
      if (state.tab === "questions" && k === "keep") dl.append(el("dd", {}, keepBadge(row)));
      else if (state.tab === "questions" && k === "owner_reason" && !filled(v)) dl.append(el("dd", {}, el("span", { class: "badge dim", text: "未確定（本人がまだ理由を言っていない）" })));
      else if (state.tab === "questions" && k === "hypothesis_ids") dl.append(el("dd", {}, hypCell(row, true)));
      else if (state.tab === "mvps" && k === "hypothesis_ids") dl.append(el("dd", {}, mvpHypCell(row, true)));
      else if (state.tab === "mvps" && k === "status") dl.append(el("dd", {}, mvpStatusBadge(row)));
      else if (Array.isArray(tw)) dl.append(el("dd", {}, el("span", { class: "badge " + tw[1], text: tw[0] })));
      else if (typeof tw === "string") dl.append(el("dd", { text: tw }));
      else dl.append(el("dd", {}, (k === "status" || k === "priority" || k === "kind") ? badge(k, v) : renderValue(v, 0)));
    }
    if (state.tab === "questions" && !("owner_reason" in row)) { dl.append(el("dt", { text: LABEL.owner_reason })); dl.append(el("dd", {}, el("span", { class: "badge dim", text: "未確定（本人がまだ理由を言っていない）" }))); }
    if (state.tab === "hypotheses" && coverageOf()) { dl.append(el("dt", { text: "質問" })); dl.append(el("dd", {}, questionsCell(row))); }
    if (state.tab === "hypotheses" && mvpCoverageOf()) { dl.append(el("dt", { text: "試作" })); dl.append(el("dd", {}, mvpsCell(row, true))); }
    if (state.tab === "mvps" && !("hypothesis_ids" in row)) { dl.append(el("dt", { text: TAB_LABEL.mvps.hypothesis_ids })); dl.append(el("dd", {}, mvpHypCell(row, true))); }
    aside.append(dl);
  }
  function ensureTab() {
    const files = state.data ? state.data.files : null;
    if (!files) return;
    const cur = files[state.tab];
    if (cur && (cur.exists || rowsOf(state.tab, cur).length || cur.data != null)) return;  // ファイルの無いタブ（AIPM ライトの箱の仮説・論点・節目など）には留まらない
    const first = FILES.find((f) => files[f.key] && (files[f.key].exists || rowsOf(f.key, files[f.key]).length));
    const prefer = files.plain ? "plain" : (files.intent && !files.hypotheses ? "intent" : null);
    const next = prefer || (first ? first.key : state.tab);
    if (next === state.tab) return;  // 移る先が無い（同じタブ）なら、選んでいる行や並びを消さない
    state.tab = next;
    state.sel = null; state.sort = null; pushHash();
  }
  function render() {
    ensureTab(); renderHead(); renderTabs();
    const f = $("#filter"); f.disabled = state.tab === "plain"; f.placeholder = state.tab === "plain" ? "（一般の YAML では絞り込みは使えません）" : "絞り込み（ID・言葉）";
    renderTable(); renderDetail();
  }

  function goTo(id) {
    const f = fileOf(id); if (!f) return;
    state.tab = f; state.sel = id; state.filter = ""; $("#filter").value = ""; if (f === "questions") state.qf = "all";  // 飛んだ先の行が、質問票の絞り込みで隠れないように
    if (f === "mvps") { state.mf = "all"; state.mv = "mvp"; state.sort = null; }   // 試作も同じ（「仮説ごと」の表には試作の行が無い）
    pushHash(); render();
  }
  function rebuildKnown() {
    for (const k of Object.keys(known)) delete known[k];
    const files = state.data ? state.data.files : {};
    for (const f of FILES) { if (f.key === "context" || f.key === "intent") continue; for (const r of rowsOf(f.key, files[f.key])) if (r.id != null) known[String(r.id)] = f.key; }
  }

  // --- URL（?layer=<scope_id> で Layer を指定。同じ scope_id が複数なら &at=<Layer のパス>。&task=<ID> でタスクの行。
  //          BacklogLive と同じ形。#i=0&tab=wbs&id=W2.1 は画面の位置で、今までどおり使える） ----
  function pushHash(push) {
    // URL で指定された Layer を開けていない間（候補を出している・見つからない）は、URL を書き換えない。
    // 書き換えると、再読込や「戻る」で元の指定（?layer=…&task=…）に戻れなくなる
    if (state.hold && !push) return;
    const p = new URLSearchParams();
    if (state.index != null) p.set("i", String(state.index));
    p.set("tab", state.tab);
    if (state.sel) p.set("id", state.sel);
    // ?layer= は、その Layer を見ている間だけ URL に残す
    const cur = state.items.find((x) => x.index === state.index);
    const q = new URLSearchParams();
    if (state.layer && SCOPE_ID.test(state.layer) && (!cur || String(cur.scope_id) === state.layer)) {  // サーバが受ける形の scope_id だけ URL に書く
      q.set("layer", state.layer);
      if (state.at) q.set("at", state.at);
      if (state.tab === "backlog" && state.sel) q.set("task", state.sel);
    }
    const qs = q.toString();
    history[push ? "pushState" : "replaceState"](null, "", location.pathname + (qs ? "?" + qs : "") + "#" + p.toString());
  }
  function readSearch() {
    const q = new URLSearchParams(location.search);
    state.layer = q.get("layer") || null;
    state.at = state.layer ? (q.get("at") || null) : null;
    const task = q.get("task");
    if (state.layer && task) { state.tab = "backlog"; state.sel = task; }  // BacklogLive と同じ形（?layer=…&task=T003）
  }
  // ?layer= の scope_id から置き場の番号を引く（#i= より優先。番号はサーバの起動ごとに変わりうるため）
  async function resolveLayer() {
    if (!state.layer) return;
    try {
      const j = await getJSON("/api/find?layer=" + encodeURIComponent(state.layer) + (state.at ? "&at=" + encodeURIComponent(state.at) : ""));
      if (j.ok) { state.index = j.index; state.notice = ""; return; }
      state.notice = j.error || `Layer ${state.layer} が見つかりません`;
      // 指定の Layer を開けなかったので、URL で指定されていた行は別の Layer には当てない（候補を選んだら、その Layer で開く）
      pick.want = state.sel ? { tab: state.tab, sel: state.sel } : null;
      if (pick.want) state.tab = "hypotheses";  // ?task= で選んだタブも、裏で開く別の Layer には当てない（ensureTab がファイルのあるタブへ移す）
      state.sel = null; state.hold = true;
      if (Array.isArray(j.candidates) && j.candidates.length) showCandidates(j.candidates, state.notice); else pick.want = null;
      state.layer = null; state.at = null;
    } catch (e) { state.notice = "Layer の指定を確かめられません（サーバに届きません）"; state.layer = null; state.at = null; state.sel = null; pick.want = null; state.hold = true; }
  }
  function readHash() {
    const p = new URLSearchParams(location.hash.slice(1));
    if (p.get("i") && /^\d+$/.test(p.get("i"))) state.index = Number(p.get("i"));
    if (p.get("tab") && FILES.some((f) => f.key === p.get("tab"))) state.tab = p.get("tab");
    if (p.get("id")) state.sel = p.get("id");
    else if (p.get("tab")) state.sel = null;  // # でタブだけを指定したら、?task= の行は当てない
  }

  // --- 取得 -----------------------------------------------------------------
  async function getJSON(url) { const r = await fetch(url, { cache: "no-store" }); return r.json(); }
  async function loadList() {
    const j = await getJSON("/api/list");
    state.items = j.items || [];
    if (state.index == null || !state.items.some((x) => x.index === state.index)) {
      // 指定が無いときに最初に出すもの: --path で渡した置き場 → 箱のある Layer で最後に保存したもの → 一覧の先頭
      const first = state.items.find((x) => x.origin === "path") || state.items.find((x) => x.has_registers) || state.items[0];
      state.index = first ? first.index : null;
    }
    // ?layer= の無い URL で開いたときも、見ている Layer を URL に残す（番号はサーバの起動ごとに変わるため）
    const cur = state.items.find((x) => x.index === state.index);
    if (!state.layer && !state.notice && cur && cur.scope_id != null) { state.layer = String(cur.scope_id); state.at = sameScope(cur) ? cur.layer : null; }
    $("#picker-summary").textContent = `案件を選ぶ（${state.items.length} 件）`;
  }
  let pollSeq = 0, ready = false;
  async function poll() {
    const st = $("#status");
    const seq = ++pollSeq;  // 後から始めた poll を正とする（遅れて返った前の置き場の返事で、画面を上書きしない）
    try {
      if (state.index == null) { await loadList(); if (seq !== pollSeq) return; }
      if (state.index == null) { st.textContent = "Layer が見つかりません（--path で渡すか Flow に Layer を置く）"; st.classList.add("err"); return; }
      let j = await getJSON("/api/state?i=" + state.index);
      if (seq !== pollSeq) return;
      // 番号が外れた・別の Layer を指すようになった（サーバを起動し直した後など）ときは、scope_id から引き直す
      if (state.layer && (!j.ok || String(j.scope_id) !== state.layer)) {
        const was = state.index;
        await resolveLayer();
        if (seq !== pollSeq) return;
        if (state.layer && state.index !== was) { j = await getJSON("/api/state?i=" + state.index); if (seq !== pollSeq) return; }
      }
      if (!j.ok) { st.textContent = j.error || "読めません"; st.classList.add("err"); return; }
      const sig = JSON.stringify(Object.fromEntries(Object.entries(j.files).map(([k, v]) => [k, [v.mtime, v.error]])));
      const changed = sig !== state.sig;
      state.data = j; state.sig = sig;
      if (changed) { rebuildKnown(); render(); pushHash(); }
      const errs = Object.values(j.files).filter((v) => v.error && (v.exists || (v.rows && v.rows.length) || v.data != null)).length;  // 一度も無かったファイル（AIPM ライトの箱の仮説など）はタブの「なし」で示し、ここでは数えない。消えたファイル（最後の正常な状態が残る）は数える
      st.classList.toggle("err", errs > 0);
      st.textContent = errs ? `${errs} ファイルが読めません（最後の正常な状態を表示）` : `更新 ${j.generated_at}`;
      if (state.notice) { st.textContent = state.notice + " ／ " + st.textContent; st.classList.add("err"); }
    } catch (e) {
      if (seq === pollSeq) { st.textContent = "サーバに届きません"; st.classList.add("err"); }
    }
  }

  // --- 起動 -----------------------------------------------------------------
  readSearch();
  readHash();  // # 以降にタブ・行があれば、?task= より優先する（画面が書く URL では両方が同じ行を指す）
  $("#filter").addEventListener("input", (ev) => { state.filter = ev.target.value; if (state.tab !== "plain") renderTable(); });
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if ($("#picker").open) { closePicker(true); return; }
    if (state.sel) { state.sel = null; pushHash(); render(); }
  });
  // 案件を選ぶ: 開いたら一覧を読んで検索欄へ。↓↑ で行を移り、Enter で開く。Esc と外側のクリックで閉じる
  $("#picker").addEventListener("toggle", () => {
    const pk = $("#picker");
    if (!pk.open) { delete pk.dataset.keep; if (pick.cands) { pick.cands = false; pick.want = null; pick.rows = []; $("#layer-list").replaceChildren(); } return; }
    if (!pk.dataset.keep) loadPicker();
    $("#picker-q").focus();
  });
  $("#picker-q").addEventListener("input", () => { clearTimeout(pick.timer); pick.timer = setTimeout(loadPicker, 150); });
  $("#picker").addEventListener("keydown", (ev) => {
    if (!$("#picker").open) return;
    const btns = Array.from($("#layer-list").querySelectorAll("button"));
    const at = btns.indexOf(document.activeElement);
    if (ev.key === "ArrowDown" && btns.length) { ev.preventDefault(); btns[Math.min(at + 1, btns.length - 1)].focus(); }
    else if (ev.key === "ArrowUp" && at >= 0) { ev.preventDefault(); if (at === 0) $("#picker-q").focus(); else btns[at - 1].focus(); }
    else if (ev.key === "Enter" && document.activeElement === $("#picker-q")) {
      ev.preventDefault();
      const first = () => { const b = $("#layer-list").querySelector("button"); if (b) b.click(); };
      // 候補を出している間は、出ている候補の先頭を開く（一覧を読み直さない）。検索のときは、打った言葉の結果を待ってから先頭を開く
      if (pick.cands && !$("#picker-q").value.trim()) first(); else { clearTimeout(pick.timer); loadPicker().then(first); }
    }
  });
  document.addEventListener("click", (ev) => { if ($("#picker").open && !$("#picker").contains(ev.target)) closePicker(false); });
  // 戻る・進む・URL の # 以降の書き換え: URL から読み直す（# だけの書き換えでも popstate が来る）。
  // ?layer= があればそれを優先するので、#i= で別の置き場へ移るときは ?layer= を外した URL にする
  window.addEventListener("popstate", () => { state.sel = null; state.hold = false; readSearch(); readHash(); state.sig = ""; state.notice = ""; resolveLayer().then(loadList).catch(() => {}).then(poll).then(render); });
  $("#status").textContent = "読み込み中…";
  // 起動のときは、Layer の指定を引き終えるまで定期の poll を始めない（引く前に一覧の先頭を開いてしまわないように）
  resolveLayer().then(loadList).catch(() => {}).then(() => { ready = true; return poll(); });
  setInterval(() => { if (!ready) return; poll(); if (Math.random() < 0.1) loadList().catch(() => {}); }, POLL_MS);
})();
