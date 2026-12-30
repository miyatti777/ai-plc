"use strict";
// FlowViewer: .claude/flows の定義を図で表示する。--allow-run で起動したときは、実行と gate の回答もできる。
// 実行はサーバ側で tools/plc-flow/runner.py にそのまま渡る。定義の検査・台帳・予算は runner の仕組み。
// 定義の保存を再読込なしで反映するため、/api/flows を定期取得し、変化したときだけ描き直す。

const TYPE_COLORS = { script: "#2563eb", llm: "#7c3aed", gate: "#d97706", call: "#059669" };
const NODE_W = 480, NODE_H = 56, GAP = 34, PAD = 18, START_H = 30;
const TOKEN = readToken();

// 実行に要るトークンは、起動した端末に出た URL の # の後ろから読む。このタブの中にだけ覚え、アドレス欄からは消す。
function readToken() {
  const m = typeof location === "undefined" ? null : /^#token=([0-9A-Za-z]+)$/.exec(location.hash || "");
  if (m) history.replaceState(null, "", location.pathname);
  try {
    if (m) sessionStorage.setItem("flowviewer-token", m[1]);
    else return sessionStorage.getItem("flowviewer-token") || "";
  } catch (e) { /* 保存できない環境では、再読込のときに URL を開き直す */ }
  return m ? m[1] : "";
}
if (typeof window !== "undefined") {
  window.addEventListener("hashchange", () => { if (location.hash.startsWith("#token=")) location.reload(); });
}

let state = {
  flows: [], selected: null, step: null, hash: "",
  config: { can_run: false, reason: "" }, results: [], resultsHash: "",
  form: {}, jobId: null, job: null, gate: null, gateKey: "",
};

function el(tag, attrs, text) {
  const n = document.createElement(tag);
  if (attrs) for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (text != null) n.textContent = text;
  return n;
}
function svgEl(tag, attrs) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  if (attrs) for (const k in attrs) n.setAttribute(k, attrs[k]);
  return n;
}
function svgText(x, y, text, attrs) {
  const t = svgEl("text", Object.assign({ x: x, y: y }, attrs || {}));
  t.textContent = text;
  return t;
}
function truncate(s, n) {
  s = String(s == null ? "" : s);
  return s.length > n ? s.slice(0, n - 1) + "…" : s;
}
function asList(v) {
  if (Array.isArray(v)) return v;
  if (v == null) return [];
  return [v];
}

async function fetchFlows() {
  const r = await fetch("/api/flows", { cache: "no-store" });
  if (!r.ok) return;
  const data = await r.json();
  const hash = JSON.stringify(data);
  document.getElementById("meta").textContent =
    data.flows.length + " フロー · " + new Date().toLocaleTimeString("ja-JP");
  if (hash === state.hash) return;
  state.hash = hash;
  state.flows = data.flows;
  if (!state.flows.some(f => f.name === state.selected)) {
    state.selected = state.flows.length ? state.flows[0].name : null;
    state.step = null;
  }
  render();
}

async function fetchConfig() {
  const r = await fetch("/api/config", { cache: "no-store" });
  if (!r.ok) return;
  const conf = await r.json();
  if (JSON.stringify(conf) === JSON.stringify(state.config)) return;
  state.config = conf;
  renderRunPanel();
}

async function fetchResults() {
  const r = await fetch("/api/results", { cache: "no-store" });
  if (!r.ok) return;
  const data = await r.json();
  const hash = JSON.stringify(data);
  if (hash === state.resultsHash) return;
  state.resultsHash = hash;
  state.results = data.results || [];
  renderResults();
  maybeShowGateFromResults();
}

function currentFlow() {
  return state.flows.find(f => f.name === state.selected) || null;
}

function render() {
  renderList();
  renderStage();
}

function renderList() {
  const nav = document.getElementById("flow-list");
  nav.replaceChildren();
  for (const f of state.flows) {
    const b = el("button", { class: "flow-item" + (f.name === state.selected ? " selected" : "") });
    b.appendChild(el("div", { class: "fname" }, f.name));
    if (f.error) b.appendChild(el("div", { class: "ferr" }, "⚠ " + f.error));
    else {
      if (f.description) b.appendChild(el("div", { class: "fdesc" }, f.description));
      b.appendChild(el("div", { class: "fmeta" },
        (f.steps ? f.steps.length : 0) + " steps · " + f.file));
    }
    b.addEventListener("click", () => { state.selected = f.name; state.step = null; state.gate = null; state.gateKey = ""; render(); });
    nav.appendChild(b);
  }
  if (!state.flows.length) nav.appendChild(el("div", { class: "empty" }, "フロー定義がありません"));
}

function renderStage() {
  const inputsBox = document.getElementById("inputs");
  const graph = document.getElementById("graph");
  const detail = document.getElementById("detail");
  inputsBox.replaceChildren(); graph.replaceChildren(); detail.replaceChildren();
  const f = currentFlow();
  if (!f) { graph.appendChild(el("div", { class: "empty" }, "フローを選んでください")); renderRunPanel(); return; }
  if (f.error) { graph.appendChild(el("div", { class: "empty" }, "⚠ " + f.error)); renderRunPanel(); return; }

  if (f.inputs && f.inputs.length) {
    inputsBox.appendChild(el("span", { class: "chip" }, "inputs"));
    for (const i of f.inputs) {
      const c = el("span", { class: "chip" });
      c.appendChild(el("b", null, i.key));
      c.append(" : " + (i.type || "?") + (i.required ? " · 必須" : ""));
      if (i.secret) { const s = el("span", { class: "badge" }, " · secret"); c.appendChild(s); }
      inputsBox.appendChild(c);
    }
  }
  if (f.ledger_layer) inputsBox.appendChild(el("span", { class: "chip" }, "台帳: " + f.ledger_layer));

  graph.appendChild(buildGraph(f));
  renderDetail(f);
  renderRunPanel();
}

function buildGraph(f) {
  const steps = f.steps || [];
  const height = PAD * 2 + START_H + steps.length * (NODE_H + GAP) + START_H;
  const indexById = {};
  steps.forEach((s, i) => { if (s.id) indexById[s.id] = i; });
  let maxRef = 0;
  steps.forEach((s, i) => {
    for (const r of (s.refs || [])) {
      if (r.kind !== "steps") continue;
      const j = indexById[r.name];
      if (j == null || j >= i) continue;
      maxRef = Math.max(maxRef, 46 + (i - j) * 9);
    }
  });
  const width = NODE_W + PAD * 2 + Math.max(130, maxRef + 190);
  const svg = svgEl("svg", { width: width, height: height, viewBox: "0 0 " + width + " " + height });
  const cx = PAD + NODE_W / 2;
  const defs = svgEl("defs", null);
  const marker = svgEl("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" });
  marker.appendChild(svgEl("path", { d: "M0,0 L10,5 L0,10 z", fill: "#667085" }));
  defs.appendChild(marker);
  const marker2 = svgEl("marker", { id: "arrow-ref", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" });
  marker2.appendChild(svgEl("path", { d: "M0,0 L10,5 L0,10 z", fill: "#b54708" }));
  defs.appendChild(marker2);
  svg.appendChild(defs);

  const yOf = i => PAD + START_H + GAP / 2 + i * (NODE_H + GAP);
  const start = svgEl("g", null);
  start.appendChild(svgEl("rect", { x: cx - 44, y: PAD, width: 88, height: START_H, rx: 15, fill: "#1f2430" }));
  start.appendChild(svgText(cx, PAD + 20, "開始", { fill: "#fff", "text-anchor": "middle", "font-size": 13 }));
  svg.appendChild(start);

  let prevBottom = PAD + START_H;
  steps.forEach((s, i) => {
    const y = yOf(i);
    svg.appendChild(svgEl("line", { x1: cx, y1: prevBottom, x2: cx, y2: y, stroke: "#667085", "stroke-width": 1.6, "marker-end": "url(#arrow)" }));
    prevBottom = y + NODE_H;
  });
  const endY = prevBottom + GAP / 2;
  svg.appendChild(svgEl("line", { x1: cx, y1: prevBottom, x2: cx, y2: endY, stroke: "#667085", "stroke-width": 1.6, "marker-end": "url(#arrow)" }));
  const end = svgEl("g", null);
  end.appendChild(svgEl("rect", { x: cx - 44, y: endY, width: 88, height: START_H, rx: 15, fill: "#1f2430" }));
  end.appendChild(svgText(cx, endY + 20, "終了", { fill: "#fff", "text-anchor": "middle", "font-size": 13 }));
  svg.appendChild(end);

  steps.forEach((s, i) => {
    for (const r of (s.refs || [])) {
      if (r.kind !== "steps") continue;
      const j = indexById[r.name];
      if (j == null || j >= i) continue;
      const y1 = yOf(i) + NODE_H / 2, y2 = yOf(j) + NODE_H / 2;
      const x1 = PAD + NODE_W, x2 = PAD + NODE_W + 46 + (i - j) * 9;
      const p = svgEl("path", {
        d: "M" + x1 + "," + y1 + " C " + x2 + "," + y1 + " " + x2 + "," + y2 + " " + x1 + "," + y2,
        fill: "none", stroke: "#b54708", "stroke-width": 1.3, "stroke-dasharray": "5 4", "marker-end": "url(#arrow-ref)"
      });
      svg.appendChild(p);
      svg.appendChild(svgText(x1 + 6, y1 - 5, r.expr || ("${steps." + r.name + ".output}"), { fill: "#b54708", "font-size": 10 }));
    }
  });

  steps.forEach((s, i) => {
    const y = yOf(i);
    const color = TYPE_COLORS[s.type] || "#667085";
    const g = svgEl("g", { class: "node" });
    g.appendChild(svgEl("rect", { class: "node-box", x: PAD, y: y, width: NODE_W, height: NODE_H, rx: 9, fill: "#fff", stroke: color, "stroke-width": 1.6 }));
    g.appendChild(svgEl("rect", { x: PAD, y: y, width: 6, height: NODE_H, fill: color }));
    g.appendChild(svgText(PAD + 16, y + 21, (s.type || "?") + " · " + (s.id || "?"), { fill: color, "font-size": 11.5, "font-weight": 600 }));
    g.appendChild(svgText(PAD + 16, y + 42, truncate(s.name || "", 44), { fill: "#1f2430", "font-size": 13.5 }));
    if (s.type === "call" && s.flow) g.appendChild(svgText(PAD + NODE_W - 10, y + 21, "→ " + s.flow, { fill: "#059669", "font-size": 11.5, "text-anchor": "end" }));
    if (s.when) g.appendChild(svgText(PAD + NODE_W - 10, y + 42, "条件あり", { fill: "#b54708", "font-size": 11, "text-anchor": "end" }));
    g.addEventListener("click", () => { state.step = s.id; renderDetail(f); });
    svg.appendChild(g);
  });
  return svg;
}

function addRow(table, key, valueNode) {
  const tr = el("tr", null);
  tr.appendChild(el("th", null, key));
  const td = el("td", null);
  if (typeof valueNode === "string") td.textContent = valueNode;
  else if (valueNode) td.appendChild(valueNode);
  tr.appendChild(td);
  table.appendChild(tr);
}

function renderDetail(f) {
  const detail = document.getElementById("detail");
  detail.replaceChildren();
  const s = (f.steps || []).find(x => x.id === state.step);
  if (!s) {
    detail.appendChild(el("div", { class: "empty" }, "ノードをクリックすると詳細（型・入出力・条件）が表示されます"));
    return;
  }
  detail.appendChild(el("h2", null, (s.type || "?") + " · " + (s.id || "") + (s.name ? " — " + s.name : "")));
  const table = el("table", null);
  addRow(table, "型", s.type || "");
  if (s.when) addRow(table, "条件 (when)", String(s.when));
  if (s.on_error) addRow(table, "on_error", String(s.on_error));
  if (s.run) addRow(table, "コマンド", el("pre", null, asList(s.run).map(a => String(a)).join("\n")));
  if (s.stdin != null) addRow(table, "stdin", el("pre", null, JSON.stringify(s.stdin, null, 2)));
  if (s.cwd) addRow(table, "cwd", String(s.cwd));
  if (s.timeout_sec != null) addRow(table, "timeout_sec", String(s.timeout_sec));
  if (s.prompt != null) addRow(table, "prompt", el("pre", null, String(s.prompt)));
  if (s.output_schema) addRow(table, "output_schema", el("pre", null, JSON.stringify(s.output_schema, null, 2)));
  if (s.tools) addRow(table, "tools", String(s.tools));
  if (s.retries != null) addRow(table, "retries", String(s.retries));
  if (s.provider) addRow(table, "provider", String(s.provider));
  if (s.model) addRow(table, "model", String(s.model));
  if (s.options) addRow(table, "options", asList(s.options).map(a => typeof a === "object" ? JSON.stringify(a) : String(a)).join(" / "));
  if (s.reject) { const rj = asList(s.reject); addRow(table, "reject", rj.length ? rj.map(a => String(a)).join(" / ") : "（なし）"); }
  if (s.flow) {
    const btn = el("button", null, s.flow + " を開く");
    btn.addEventListener("click", () => {
      if (state.flows.some(x => x.name === s.flow)) { state.selected = s.flow; state.step = null; render(); }
    });
    addRow(table, "呼ぶフロー", btn);
  }
  if (s.with) addRow(table, "with", el("pre", null, JSON.stringify(s.with, null, 2)));
  if (s.refs && s.refs.length) {
    addRow(table, "参照", s.refs.map(r => r.expr || ("${" + r.kind + "." + r.name + "}")).join("  "));
    const idx = {};
    (f.steps || []).forEach((x, i) => { if (x.id) idx[x.id] = i; });
    const myIdx = idx[s.id];
    const undrawn = s.refs.filter(r => r.kind === "steps" && (idx[r.name] == null || idx[r.name] >= myIdx));
    if (undrawn.length) addRow(table, "未描画の参照", undrawn.map(r => r.expr).join("  ") + "（前方・自己・不在のため線にしていません）");
  }
  if (s.error) addRow(table, "エラー", s.error);
  detail.appendChild(table);
}

// ---- 実行パネル ----

function formOf(flowName) {
  if (!state.form[flowName]) state.form[flowName] = {};
  return state.form[flowName];
}

function renderRunPanel() {
  const panel = document.getElementById("run-panel");
  if (!panel) return;
  panel.replaceChildren();
  const f = currentFlow();
  if (!f || f.error) return;
  panel.appendChild(el("h2", null, "実行"));
  const blocked = f.terminal_only
    ? "local / no_trace のフローは画面から実行できません。端末で実行してください。"
    : (!state.config.can_run ? (state.config.reason || "画面からは実行できません。")
      : (TOKEN ? "" : "画面から実行するには、起動した端末に出た URL（#token= の付いたもの）を開いてください。"));
  if (blocked) {
    panel.appendChild(el("div", { class: "note" }, blocked));
    renderGatePanel();
    return;
  }
  const form = formOf(f.name);
  for (const i of (f.inputs || [])) {
    panel.appendChild(el("label", null, i.key + (i.required ? "（必須）" : "") + (i.secret ? "（secret）" : "")));
    const input = el("input", { type: i.secret ? "password" : "text", "data-key": i.key });
    input.value = form[i.key] || "";
    input.addEventListener("input", () => { form[i.key] = input.value; });
    panel.appendChild(input);
  }
  panel.appendChild(el("label", null, "台帳 Layer（--layer、空なら定義の指定か設定の既定）"));
  const layerInput = el("input", { type: "text", "data-key": "__layer" });
  if (form.__layer == null) form.__layer = f.ledger_layer || "";
  layerInput.value = form.__layer;
  layerInput.addEventListener("input", () => { form.__layer = layerInput.value; });
  panel.appendChild(layerInput);
  const btn = el("button", { class: "btn" }, "実行する");
  btn.disabled = !!(state.job && state.job.state === "running");
  btn.addEventListener("click", () => runFlow(f));
  panel.appendChild(btn);
  panel.appendChild(el("div", { class: "note" },
    "runner をこのPCで実行します。script の工程は定義のとおりに動き、llm の工程は使用量がかかります。"));
  if (state.job) {
    const j = state.job;
    const line = el("div", { class: "jobline" });
    if (j.state === "running") line.textContent = "実行中…（" + (j.request.flow || "") + "）";
    else if (j.result) {
      line.textContent = "結果: " + j.result.status +
        (j.result.run_id ? " · run " + j.result.run_id : "") +
        (j.result.reason ? " · " + j.result.reason : "");
    }
    panel.appendChild(line);
  }
  renderGatePanel();
}

async function postJson(path, body) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-FlowViewer-Token": TOKEN },
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
  return data;
}

async function runFlow(f) {
  const form = formOf(f.name);
  const inputs = {};
  for (const i of (f.inputs || [])) {
    const v = form[i.key] || "";
    if (v === "") {
      if (i.required) { alert("必須の input が空です: " + i.key); return; }
      continue;
    }
    inputs[i.key] = v;
  }
  const layer = (form.__layer || "").trim();
  try {
    const data = await postJson("/api/run", { flow: f.name, layer: layer || null, inputs: inputs });
    state.jobId = data.job_id;
    state.job = { state: "running", request: { flow: f.name } };
    state.gate = null; state.gateKey = "";
    renderRunPanel();
    pollJob();
  } catch (e) {
    alert("実行を開始できませんでした: " + e.message);
  }
}

async function pollJob() {
  if (!state.jobId) return;
  const r = await fetch("/api/jobs/" + state.jobId, { cache: "no-store" });
  if (!r.ok) return;
  const job = await r.json();
  state.job = job;
  renderRunPanel();
  if (job.state === "running") { setTimeout(pollJob, 1200); return; }
  fetchResults();
  if (job.result && job.result.status === "gate_waiting" && job.result.run_id) {
    await showGate(job.request.flow, job.result.run_id, job.request.layer);
  }
}

async function showGate(flowName, runId, layer) {
  const qs = new URLSearchParams({ flow: flowName, run_id: runId });
  if (layer) qs.set("layer", layer);
  const r = await fetch("/api/gate?" + qs.toString(), { cache: "no-store" });
  if (!r.ok) return;
  const info = await r.json();
  if (info.status !== "gate_waiting") return;
  info.options = info.options || [];
  state.gate = { flow: flowName, run_id: runId, layer: layer || null, info: info };
  state.gateKey = flowName + "/" + runId;
  renderGatePanel();
}

function maybeShowGateFromResults() {
  const f = currentFlow();
  if (!f || (state.job && state.job.state === "running")) return;
  const hit = state.results.find(x => x.flow === f.name && x.status === "gate_waiting" && x.run_id);
  if (hit && state.gateKey !== f.name + "/" + hit.run_id) {
    showGate(f.name, hit.run_id, hit.layer || null);
  }
}

function renderGatePanel() {
  const panel = document.getElementById("gate-panel");
  if (!panel) return;
  panel.replaceChildren();
  const gate = state.gate;
  if (!gate) { panel.style.display = "none"; return; }
  panel.style.display = "";
  panel.appendChild(el("h2", null, "gate 承認待ち（step: " + gate.info.gate_step + "）"));
  panel.appendChild(el("div", { class: "gate-prompt" }, gate.info.prompt || ""));
  const row = el("div", null);
  const canRun = !!state.config.can_run && !!TOKEN && !gate.info.error;
  for (const o of gate.info.options || []) {
    const b = el("button", { class: "btn gateopt" + (o.reject ? " reject" : "") }, o.value);
    if (!canRun || !o.answerable) { b.disabled = true; }
    else {
      b.addEventListener("click", () => answerGate(gate, o.value));
    }
    row.appendChild(b);
  }
  panel.appendChild(row);
  if (gate.info.error) panel.appendChild(el("div", { class: "warn" }, gate.info.error));
  if (!canRun) {
    panel.appendChild(el("div", { class: "warn" },
      "この画面からは答えられません。端末で --resume " + gate.run_id + " と --gate-answer を付けて再開してください。"));
  }
}

async function answerGate(gate, answer) {
  const f = state.flows.find(x => x.name === gate.flow);
  const form = formOf(gate.flow);
  const inputs = {};
  if (f) {
    for (const i of (f.inputs || [])) {
      if (i.secret && form[i.key]) inputs[i.key] = form[i.key];
    }
  }
  try {
    const data = await postJson("/api/gate", {
      flow: gate.flow, run_id: gate.run_id, answer: answer,
      layer: gate.layer, inputs: inputs,
    });
    state.jobId = data.job_id;
    state.job = { state: "running", request: { flow: gate.flow } };
    state.gate = null; state.gateKey = "";
    renderRunPanel();
    pollJob();
  } catch (e) {
    alert("gate に答えられませんでした: " + e.message);
  }
}

function renderResults() {
  const box = document.getElementById("results");
  if (!box) return;
  box.replaceChildren();
  box.appendChild(el("h2", null, "最近の実行（各 Layer の台帳から）"));
  if (!state.results.length) {
    box.appendChild(el("div", { class: "empty" }, "まだ実行の記録がありません"));
    return;
  }
  const table = el("table", { class: "results" });
  const head = el("tr", null);
  for (const h of ["開始", "フロー", "状態", "run_id", "Layer", "理由"]) head.appendChild(el("th", null, h));
  table.appendChild(head);
  for (const x of state.results) {
    const tr = el("tr", null);
    tr.appendChild(el("td", null, x.started_at || ""));
    tr.appendChild(el("td", null, x.flow || ""));
    tr.appendChild(el("td", null, x.status || ""));
    tr.appendChild(el("td", null, x.run_id || ""));
    tr.appendChild(el("td", null, x.layer || ""));
    tr.appendChild(el("td", null, x.reason || ""));
    table.appendChild(tr);
  }
  box.appendChild(table);
}

fetchFlows();
fetchConfig();
fetchResults();
setInterval(fetchFlows, 2000);
setInterval(fetchResults, 5000);
setInterval(fetchConfig, 15000);
