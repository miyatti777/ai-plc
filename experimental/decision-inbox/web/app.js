'use strict';
const $ = (s, r = document) => r.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const nf = new Intl.NumberFormat('ja-JP');
const df = new Intl.DateTimeFormat('ja-JP', { month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit' });
const token = $('meta[name="inbox-token"]').content;
const narrow = () => matchMedia('(max-width: 820px)').matches;
const time = (v) => { const d = new Date(v); return v && !isNaN(d) ? df.format(d) : ''; };

let data = { waiting: [], history: [], total: 0, board: null }, seen = '', loaded = false, more = 5;
const ui = { item: new URLSearchParams(location.search).get('item'), open: new URLSearchParams(location.search).has('item') };
const pick = {}, text = {}, errors = {}, busy = {}, saw = {}; // 書きかけの答え。一覧を読み直しても残す

const REC = /\s*[（(](?:recommended|おすすめ|推奨)[)）]\s*|\s*⭐\s*/i;
const byId = (id) => data.waiting.find((i) => i.id === id);
// 補足が無い質問は、背景も書かれた長い質問文から、最後の一文を見出しにする
const lastLine = (s) => (String(s).trim().match(/[^。\n]+[。]?$/) || [s])[0].trim();
const titleOf = (i) => i.title || lastLine(i.questions[0].question) + (i.questions.length > 1 ? `（ほか${nf.format(i.questions.length - 1)}問）` : '');
const key = (i, n) => `${i.id}:${n}`;
const NOTE = { conversation_only: '会話で答える', todo: '会話で答える', unreachable: 'この画面からは届きません', sent: '受け取りを待っています' };

const sample = (o) => (o.preview ? `<pre class="preview">${esc(o.preview)}</pre>` : '');

function choices(i, q, n) {
  const k = key(i, n), type = q.multiSelect ? 'checkbox' : 'radio', chosen = pick[k] || [], other = q.options.length;
  const opts = [...q.options.map((o) => ({ label: o.label.replace(REC, ' ').trim(), result: o.description, preview: o.preview, rec: REC.test(o.label) })), { label: '別の答えを書く', result: '書いた内容がそのまま AI に届きます。' }];
  const id = `w-${esc(k)}`, err = errors[k];
  return `<fieldset class="choices ask"><legend>${esc(i.questions.length > 1 || i.summary ? q.question : '')}<span class="choice-head">${q.multiSelect ? '当てはまるものを全部選ぶ' : '1つ選ぶ'}</span></legend><div class="ask-body">
    ${opts.map((o, x) => `<label class="choice"><input type="${type}" name="o-${esc(k)}" value="${x}" data-id="${esc(i.id)}" data-n="${n}" ${chosen.includes(x) ? 'checked' : ''}><span class="label">${esc(o.label)}${o.rec ? '<span class="rec">おすすめ</span>' : ''}</span><span class="result">${esc(o.result)}</span>${sample(o)}</label>`).join('')}</div>
    ${chosen.includes(other) ? `<div class="write"><label for="${id}">答え</label><textarea id="${id}" name="answer" maxlength="4000" autocomplete="off" data-k="${esc(k)}" ${err ? `aria-invalid="true" aria-describedby="${id}-e"` : ''}>${esc(text[k])}</textarea></div>` : ''}
    ${err ? `<p class="write error" id="${id}-e" role="alert"><span class="error">${esc(err)}</span></p>` : ''}</fieldset>`;
}
function readOnly(i) {
  return i.questions.map((q) => `<div>${i.questions.length > 1 || i.summary ? `<p class="ask-title">${esc(q.question)}</p>` : ''}<div class="ask-body">${q.options.map((o) => `<div class="choice"><span class="label">${esc(o.label.replace(REC, ' ').trim())}${REC.test(o.label) ? '<span class="rec">おすすめ</span>' : ''}</span><span class="result">${esc(o.description)}</span>${sample(o)}</div>`).join('')}</div></div>`).join('');
}
function action(i) {
  const off = `<button type="button" class="btn" data-act="hide" data-id="${esc(i.id)}">一覧から外す</button>`;
  if (i.state === 'open') return `${i.questions.map((q, n) => choices(i, q, n)).join('')}<div class="go"><button type="button" class="btn primary" data-act="commit" data-id="${esc(i.id)}" ${busy[i.id] ? 'disabled' : ''}>この答えに決める</button></div>`;
  if (i.state === 'sent') {
    const late = Date.now() - new Date(i.decision.at) > 15000;
    return `<div class="state ${late ? 'bad' : ''}" role="status"><p>${late ? '答えを送りましたが、会話が受け取ったことを確認できません。会話を開いて確認してください。' : '答えを送りました。会話が受け取るのを待っています。'}</p><p class="meta">${esc(Object.values(i.decision.answers).join('、'))}</p>${late ? off : ''}</div>`;
  }
  if (i.state === 'unreachable') return `${readOnly(i)}<div class="state"><p>会話が止まっているため、この画面の答えは届きません。会話を開いて答えてください。</p>${off}</div>`;
  if (i.state === 'conversation_only') return `${readOnly(i)}<div class="state"><p>「${esc(i.blocked_by)}」という言葉がある質問です。公開・送信・削除・お金などの承認かもしれないため、会話の中で答えてください。</p>${off}</div>`;
  return '<div class="state"><p>会話の中で聞いている質問です。会話を開いて答えてください。答えが届くと、この一覧から消えます。</p></div>';
}
function facts(i) {
  return (i.cautions?.length ? `<div class="block cautions"><h3>注意点</h3><ul>${i.cautions.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div>` : '')
    + (i.docs?.length ? `<div class="block"><h3>参考</h3><div class="docs">${i.docs.map((d, n) => `<button type="button" class="btn" data-act="doc" data-id="${esc(i.id)}" data-n="${n}">${esc(d)}を開く</button>`).join('')}</div></div>` : '');
}
// ---- 成果の確認と、止まった案件 ----
const reviews = () => data.board?.reviews || [];
// left・children・done は調べ直した後に付く。それまでは名前だけを出す
const stalled = () => (data.board?.stalled || []).map((i) => ({ left: i.open.map((name) => ({ name, state: '', why: '' })), children: i.open_children.map((name) => ({ name, goal: '', left: null, done: 0 })), done: [], ...i }));
const caseById = (id) => reviews().find((i) => i.id === id) || stalled().find((i) => i.id === id);
const undecided = (i) => i.rows.filter((r) => r.last?.state !== 'waiting');
const day = (v) => { const [, m, d] = String(v || '').split('-'); return d ? `${+m}月${+d}日` : ''; };
const reflected = () => (data.board?.reflected_at ? `最後に反映したのは${time(data.board.reflected_at)}です。` : 'まだ一度も反映していません。');
const WHEN = '案件への反映は、会話で「画面で決めたことを反映して」と頼んだときに行います。';

function radios(id, opts) {
  const chosen = pick[id], err = errors[id], need = opts.find((o) => o.v === chosen)?.reason;
  return `<fieldset class="choices ask"><legend><span class="choice-head">1つ選ぶ</span></legend><div class="ask-body">
    ${opts.map((o) => `<label class="choice"><input type="radio" name="c-${esc(id)}" value="${o.v}" data-case="${esc(id)}" ${chosen === o.v ? 'checked' : ''}><span class="label">${esc(o.label)}</span><span class="result">${esc(o.result)}</span></label>`).join('')}</div>
    ${need ? `<div class="write"><label for="w-${esc(id)}">${esc(need)}</label><textarea id="w-${esc(id)}" name="answer" maxlength="2000" autocomplete="off" data-k="${esc(id)}" ${err ? `aria-invalid="true" aria-describedby="w-${esc(id)}-e"` : ''}>${esc(text[id])}</textarea></div>` : ''}
    ${err ? `<p class="write" id="w-${esc(id)}-e" role="alert"><span class="error">${esc(err)}</span></p>` : ''}</fieldset>`;
}
function before(l) { // 前に選んだ結果
  if (!l) return '';
  if (l.state === 'waiting') return `<div class="state" role="status"><p>「${esc(l.label)}」に決めました。${l.message ? esc(l.message) : '反映を待っています。'}</p>${l.reason ? `<p class="meta">理由: ${esc(l.reason)}</p>` : ''}<button type="button" class="btn" data-act="undo" data-id="${esc(l.key)}">取り消す</button></div>`;
  if (l.state === 'failed') return `<div class="state bad" role="status"><p>「${esc(l.label)}」を反映できませんでした。</p><p>${esc(l.message)}</p></div>`;
  return '';
}
const docs = (id, list) => (list.length ? `<div class="docs">${list.map((d, n) => (d.open ? `<button type="button" class="btn" data-act="file" data-id="${esc(id)}" data-n="${n}">${esc(d.name)}</button>` : `<p class="meta">${esc(d.name)}（この画面では開けません）</p>`)).join('')}</div>` : '');
const go = (i, label) => `<div class="go"><button type="button" class="btn primary" data-act="choose" data-id="${esc(i.id)}" ${busy[i.id] ? 'disabled' : ''}>${label}</button></div><p class="meta">${WHEN}${reflected()}</p>`;

function reviewView(i) {
  for (const r of i.rows) saw[r.id] ??= r.digest; // 最初に見せた時の中身。後で変わったら、決める前に知らせる
  const left = undecided(i);
  return [`<p class="kind k-review">成果の確認</p><h2>${esc(i.case)}</h2><p class="meta">${nf.format(i.rows.length)}件の成果が、確認を待っています</p>`, '',
    i.rows.map((r) => `<section class="piece"><h3>${esc(r.title)}</h3>${r.criteria ? `<p class="want"><b>受け取る条件</b>${esc(r.criteria)}</p>` : ''}<p class="meta">${esc(day(r.done))}に終わりました</p>${docs(r.id, r.docs)}${before(r.last)}${r.last?.state === 'waiting' ? '' : radios(r.id, [
      { v: 'accept', label: '受け取る', result: 'この成果を確認済みにします。' },
      { v: 'return', label: '差し戻す', result: '理由を AI に渡し、やり直しの作業を案件に足します。', reason: '直してほしいこと' }])}</section>`).join('')
    + (left.length ? go(i, '選んだものを決める') : '')];
}
const DOING = { pending: 'まだ始めていません', in_progress: '途中です', blocked: '止まっています', deferred: '後回しにしています', waiting_human: '人の作業を待っています' };
const tasks = (list) => `<ul class="left">${list.map((t) => `<li><b>${esc(t.name)}</b><span class="meta">${esc(DOING[t.state] || '終わっていません')}${t.why ? `。${esc(t.why)}` : ''}</span></li>`).join('')}</ul>`;
function leftView(i) { // 続けるか中止するかを決めるための、残っているものと終わったもの
  const kids = i.children.map((c) => `<div class="kid"><h4>${esc(c.name)}</h4><p class="meta">${c.unread ? '残っている作業を読めませんでした。' : c.left === null ? `まだ始めていません。${esc(c.goal)}` : c.left.length ? `残り${nf.format(c.left.length)}件、終わった作業${nf.format(c.done)}件` : c.done ? `作業${nf.format(c.done)}件は終わっていますが、閉じていません。` : 'まだ作業が決まっていません。'}</p>${c.left?.length ? tasks(c.left) : ''}</div>`).join('');
  return `<section class="remain" aria-label="残っているもの">${i.left.length ? `<h3>残っている作業 ${nf.format(i.left.length)}件</h3>${tasks(i.left)}` : ''}
    ${kids ? `<h3>この案件の下に残っている案件 ${nf.format(i.children.length)}件</h3>${kids}<p class="meta">この案件を中止にしても、下の案件は残ります。</p>` : ''}
    ${i.done.length ? `<details data-keep="done" ${$('[data-keep=done]')?.open ? 'open' : ''}><summary>終わった作業 ${nf.format(i.done.length)}件</summary><ul>${i.done.map((x) => `<li>${esc(x)}</li>`).join('')}</ul></details>` : ''}</section>`;
}
const leftLine = (i) => [i.left.length ? `残りの作業${nf.format(i.left.length)}件` : '', i.children.length ? `下の案件が残り${nf.format(i.children.length)}件` : ''].filter(Boolean).join('、') || (i.all_done ? '作業は全部終了' : '作業がまだありません');
function stalledView(i) {
  const l = i.last, confirm = l?.state === 'confirm';
  const cannot = !i.all_done ? (i.tasks ? `残りの作業が${nf.format(i.open.length)}件あります。` : '作業がまだ1つもありません。') : i.open_children.length ? 'この案件の下に、終わっていない案件があります。' : '';
  const opts = [{ v: 'keep', label: '続ける', result: '30日のあいだ、この一覧に出しません。' }, { v: 'cancel', label: '中止する', result: `${i.left.length ? `残っている作業${nf.format(i.left.length)}件は行わずに、` : ''}案件を中止にします。作業の記録と成果物は残ります。`, reason: '中止する理由' }];
  if (confirm) opts.unshift({ v: 'close', label: 'この内容で完了にする', result: '次の反映で、案件を閉じます。' });
  else if (!cannot) opts.push({ v: 'complete', label: '完了にする', result: 'AI が成功条件を1つずつ確認し、結果をこの画面に出します。それを見て、もう一度決めると閉じます。' });
  const since = `${nf.format(i.days)}日前から更新がありません`;
  return [`<p class="kind k-stalled">止まった案件</p><h2>${esc(i.case)}</h2><p class="meta">${i.all_done ? `作業${nf.format(i.tasks)}件は全部終わっていますが、閉じていません。` : ''}${since}</p>${i.goal ? `<p class="summary">${esc(i.goal)}</p>` : ''}`,
    `<div class="block"><h3>場所</h3><p class="meta">${esc(i.layer)}</p></div>`,
    leftView(i) + (confirm ? `<div class="state"><p>${esc(l.message)}</p><ul class="checked">${l.criteria.map((c) => `<li>${esc(c.text)}<span class="meta">確認した成果物: ${esc(c.evidence)}</span></li>`).join('')}</ul></div>` : before(l))
    + (l?.state === 'waiting' ? `<p class="meta">${WHEN}${reflected()}</p>` : radios(i.id, opts) + (cannot && !confirm ? `<p class="meta">${esc(cannot)}そのため、完了は選べません。</p>` : '') + go(i, 'この内容に決める'))];
}
function questionView(i) {
  const body = i.summary || (i.questions.length === 1 ? i.questions[0].question : '');
  return [`<p class="kind k-question">答え待ちの質問</p><h2>${esc(titleOf(i))}</h2><p class="meta">${[i.case, `${time(i.asked_at)}から待っています`].filter(Boolean).map(esc).join('<br>')}</p>${body && body !== titleOf(i) ? `<p class="summary">${esc(body)}</p>` : ''}`, facts(i), action(i)];
}
function stage() {
  const qs = data.waiting, rs = reviews(), ss = stalled(), b = data.board;
  const wait = b ? '' : `<p class="rest">${esc(data.problem || '成果と止まった案件を調べています。')}</p>`;
  if (!qs.length && !rs.length && !ss.length) return `<div class="empty"><h2>${b ? '決めることはありません' : '答え待ちの質問はありません'}</h2><p>${b ? 'AI が質問を出すと、ここに並びます。' : esc(data.problem || '成果と止まった案件を調べています。')}</p></div>`;
  let cur = byId(ui.item) || caseById(ui.item);
  if (!cur && ui.item && !b && !data.problem) cur = qs[0]; // 調べ終わるまで、開いていたものを忘れない
  else if (!cur) { cur = qs[0] || rs[0] || ss[0]; ui.item = cur.id; if (narrow()) ui.open = false; }
  const at = ss.indexOf(cur), shown = Math.max(more, at + 1);
  const row = (i, t, meta, flag) => `<button type="button" class="row" data-act="select" data-id="${esc(i.id)}" aria-current="${i === cur}"><span class="t">${esc(t)}</span><span class="meta">${esc(meta)}</span>${flag ? `<span class="flag">${esc(flag)}</span>` : ''}</button>`;
  const section = (k, name, n, rows, tail = '') => (n || tail ? `<section class="k-${k}"><h2><span>${name}</span><span>${nf.format(n)}件</span></h2>${rows}${tail}</section>` : '');
  const STATE = { waiting: '反映を待っています', failed: '反映できませんでした', confirm: '確認が終わりました' };
  const rest = b?.rest || [], old = rest.reduce((s, r) => s + r.count, 0);
  const olds = old ? `<details class="olds" ${$('.olds')?.open ? 'open' : ''}><summary>並べていない成果が、ほかに${nf.format(old)}件あります</summary><p class="rest">終わって7日を過ぎたものと、終わった案件・中止した案件のものなどです。件数と、書かれているファイルの場所です。</p><ul>${rest.map((r) => `<li>${esc(r.case)}（${nf.format(r.count)}件）<span class="meta">${esc(r.path)}</span></li>`).join('')}</ul></details>` : '';
  const [head, side, body] = !cur ? ['', '', ''] : cur.kind === 'review' ? reviewView(cur) : cur.kind === 'stalled' ? stalledView(cur) : questionView(cur);
  return `<div class="split" ${ui.open ? 'data-open' : ''}><div class="rail">
    ${section('question', '答え待ちの質問', qs.length, qs.map((i) => row(i, titleOf(i), `${time(i.asked_at)}から待っています`, NOTE[i.state])).join(''))}
    ${section('review', '成果の確認', rs.length, rs.map((i) => { const n = undecided(i).length, bad = i.rows.some((r) => r.last?.state === 'failed'); return row(i, i.case, `${nf.format(i.rows.length)}件の成果`, bad ? '反映できなかったものがあります' : n === 0 ? STATE.waiting : n < i.rows.length ? `残り${nf.format(n)}件` : ''); }).join(''), olds)}
    ${section('stalled', '止まった案件', ss.length, ss.slice(0, shown).map((i) => row(i, i.case, `${leftLine(i)}（${nf.format(i.days)}日更新なし）`, STATE[i.last?.state])).join(''), ss.length > shown ? '<button type="button" class="btn quiet" data-act="more">次の20件を表示</button>' : '')}
    ${wait}${b?.problem ? `<p class="rest">${esc(b.problem)}</p>` : ''}${b && data.problem ? `<p class="rest">${esc(data.problem)}前に調べた結果を出しています。</p>` : ''}${b?.broken ? `<p class="rest">読めなかった案件が${nf.format(b.broken)}件あります。</p>` : ''}</div>
    <article class="sheet"><button type="button" class="btn quiet back" data-act="back">一覧に戻る</button><div class="desk">
    <div class="desk-head">${head}</div><aside class="desk-side" aria-label="判断の材料">${side}</aside><div class="desk-pick">${body}</div></div></article></div>`;
}
function past() {
  if (!data.history.length) return '';
  const open = $('#history details')?.open;
  return `<details ${open ? 'open' : ''}><summary>決めたこと ${nf.format(data.total)}件</summary><ul>${data.history.map((i) => {
    if (i.kind) return `<li><div><p class="q">${esc(i.kind === 'review' ? i.title : i.case)}</p><p><b>${esc(i.label)}</b></p>${i.reason ? `<p>理由: ${esc(i.reason)}</p>` : ''}
      <p class="meta">${[time(i.at), 'この画面で決定', i.kind === 'review' ? i.case : ''].filter(Boolean).map(esc).join('　')}</p><p class="meta">${esc({ waiting: `反映を待っています。${i.message || ''}`, failed: `反映できませんでした。${i.message}`, applied: i.message, confirm: 'AI が成功条件を確認しました。' }[i.state])}</p></div></li>`;
    const got = (i.received || i.decision).answers;
    return `<li><div>${i.questions.map((q) => `<p class="q">${esc(q.question)}</p><p><b>${esc(got[q.question] ?? '（記録なし）')}</b></p>`).join('')}
      <p class="meta">${[time(i.decision.at), i.state !== 'overridden' && i.decision.via === 'screen' ? 'この画面で回答' : '会話で回答', i.case].filter(Boolean).map(esc).join('　')}</p>${i.state === 'overridden' ? '<p class="meta">この画面の答えより、会話での答えが先に届きました。</p>' : ''}${i.state === 'undelivered' ? '<p class="meta">会話が受け取ったことは、確認できていません。</p>' : ''}</div></li>`;
  }).join('')}</ul>${data.total > data.history.length ? `<p class="rest">新しい順に${nf.format(data.history.length)}件を表示しています。</p>` : ''}</details>`;
}

function keyOf(el) {
  if (!el || !el.dataset) return null;
  if (el.id) return '#' + CSS.escape(el.id);
  if (el.name) return `input[name="${CSS.escape(el.name)}"][value="${el.value}"]`;
  return el.dataset.act ? Object.entries(el.dataset).map(([k, v]) => `[data-${k}="${CSS.escape(v)}"]`).join('') : null;
}
function render(focus) {
  const el = document.activeElement, at = el?.tagName === 'TEXTAREA' ? [el.selectionStart, el.selectionEnd] : null;
  const k = focus || keyOf(el), rail = $('.rail')?.scrollTop;
  $('#stage').innerHTML = stage();
  $('#history').innerHTML = past();
  if (rail && $('.rail')) $('.rail').scrollTop = rail;
  if (k) { const f = $(k); f?.focus({ preventScroll: true }); if (at && f?.tagName === 'TEXTAREA') f.setSelectionRange(...at); }
  const u = new URL(location);
  if (ui.open && ui.item) u.searchParams.set('item', ui.item); else u.searchParams.delete('item');
  history.replaceState(null, '', u);
}
let timer;
function toast(msg) {
  $('#toast').textContent = msg; $('#toast').setAttribute('data-show', '');
  clearTimeout(timer); timer = setTimeout(() => $('#toast').removeAttribute('data-show'), 5000);
}
let composing = false;
async function refresh(force) {
  try {
    const r = await fetch('api/state');
    if (!r.ok) throw new Error(r.status);
    const raw = await r.text();
    $('#notice').textContent = ''; $('#notice').className = 'notice';
    const late = JSON.stringify(data.waiting.filter((i) => i.state === 'sent').map((i) => Date.now() - new Date(i.decision.at) > 15000));
    if (composing || (!force && raw + late === seen)) return; // 変換の途中で作り直さない
    seen = raw + late; data = JSON.parse(raw);
    const n = data.waiting.length + reviews().filter((i) => undecided(i).length).length;
    document.title = n ? `決めること（${n}）` : '決めること';
    loaded = true; render();
  } catch {
    $('#notice').textContent = '一覧を読めません。画面のプログラムが止まっている可能性があります。'; $('#notice').className = 'notice offline';
    if (!loaded) $('#stage').innerHTML = '';
  }
}
async function post(path, body) {
  try {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Inbox-Token': token }, body: JSON.stringify(body) });
    return await r.json();
  } catch { return { ok: false, message: '送れませんでした。画面のプログラムが動いているか確認してください。' }; }
}

let docTurn = 0;
const acts = {
  select(d) { ui.item = d.id; ui.open = true; render(); if (narrow()) scrollTo(0, 0); },
  back() { ui.open = false; const k = `[data-act="select"][data-id="${CSS.escape(ui.item)}"]`; render(k); $(k)?.scrollIntoView({ block: 'center' }); },
  async commit(d) {
    const i = byId(d.id), answers = {};
    let bad = null;
    i.questions.forEach((q, n) => {
      const k = key(i, n), chosen = pick[k] || [], other = q.options.length, t = (text[k] || '').trim();
      delete errors[k];
      if (!chosen.length) errors[k] = '1つ以上選んでください。';
      else if (chosen.includes(other) && !t) errors[k] = '答えを書いてください。';
      if (errors[k]) bad ??= chosen.length ? `#${CSS.escape('w-' + k)}` : `input[name="o-${CSS.escape(k)}"]`;
      answers[q.question] = [...chosen].sort((a, b) => a - b).map((x) => (x === other ? t : q.options[x].label)).join(', ');
    });
    if (bad) return render(bad);
    busy[i.id] = true; render();
    const r = await post('api/answer', { id: i.id, answers });
    delete busy[i.id];
    toast(r.message); await refresh(true);
  },
  async hide(d) { const r = await post('api/hide', { id: d.id }); toast(r.message); await refresh(true); },
  more() { more = Math.max(more, 5) + 20; render(); },
  async choose(d) {
    const i = caseById(d.id), ids = i.kind === 'review' ? undecided(i).map((r) => r.id) : [i.id], picks = [];
    let bad = null;
    for (const id of ids) {
      delete errors[id];
      if (!pick[id]) continue;
      const reason = (text[id] || '').trim(), need = ['return', 'cancel'].includes(pick[id]);
      if (need && !reason) { errors[id] = '理由を書いてください。'; bad ??= `#${CSS.escape('w-' + id)}`; }
      picks.push({ id, choice: pick[id], reason: need ? reason : '', seen: saw[id] });
    }
    if (!picks.length) { errors[ids[0]] = i.kind === 'review' ? '1件以上選んでください。' : '1つ選んでください。'; bad = `input[name="c-${CSS.escape(ids[0])}"]`; }
    if (bad) return render(bad);
    busy[i.id] = true; render();
    const r = await post('api/choose', { picks });
    delete busy[i.id];
    if (r.ok) for (const p of picks) { delete pick[p.id]; delete text[p.id]; }
    for (const p of picks) delete saw[p.id];
    toast(r.message); await refresh(true);
  },
  async undo(d) { const r = await post('api/undo', { id: d.id }); toast(r.message); await refresh(true); },
  file(d) { const r = reviews().flatMap((i) => i.rows).find((x) => x.id === d.id); openDoc(d, r.docs[+d.n].name); },
  doc(d) { openDoc(d, byId(d.id).docs[+d.n]); },
  'close-doc'() { $('#doc').close(); },
};
async function openDoc(d, title) {
    const box = $('#doc'), body = $('#doc-body'), mine = ++docTurn; // 遅れて届いた前の文書で上書きしない
    $('#doc-title').textContent = title;
    body.innerHTML = '<p>読み込んでいます…</p>'; box.showModal();
    let html = '<p>開けませんでした。ファイルが移動したか、削除された可能性があります。</p>';
    try { const r = await fetch(`doc?q=${encodeURIComponent(d.id)}&n=${d.n}`); if (r.ok) html = md(await r.text()); } catch { /* 上の文を出す */ }
    if (mine === docTurn) { body.innerHTML = html; body.scrollTop = 0; }
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-act]');
  if (b && !b.disabled) return acts[b.dataset.act]?.(b.dataset);
  if (e.target.id === 'doc') $('#doc').close();
});
document.addEventListener('change', (e) => {
  const t = e.target;
  if (t.type !== 'radio' && t.type !== 'checkbox') return;
  if (t.dataset.case) { pick[t.dataset.case] = t.value; delete errors[t.dataset.case]; ui.open = true; return render(); }
  const k = `${t.dataset.id}:${t.dataset.n}`, v = +t.value;
  pick[k] = t.type === 'radio' ? [v] : t.checked ? [...(pick[k] || []), v] : (pick[k] || []).filter((x) => x !== v);
  delete errors[k]; ui.open = true; render();
});
document.addEventListener('input', (e) => { if (e.target.name === 'answer') text[e.target.dataset.k] = e.target.value; });
document.addEventListener('compositionstart', () => { composing = true; });
document.addEventListener('compositionend', () => { composing = false; });

// 成果物（Markdown）を読める形にする。先に全部エスケープするので、文書の中の HTML は動かない
function md(src) {
  const inline = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1');
  const out = []; let ul = [], tb = [], code = null, p = [];
  const flush = () => {
    if (p.length) out.push(`<p>${p.join('<br>')}</p>`);
    if (ul.length) out.push(`<ul>${ul.map((x) => `<li>${x}</li>`).join('')}</ul>`);
    if (tb.length) {
      const rows = tb.filter((r) => !/^\|[\s:|-]+\|?$/.test(r)).map((r) => r.replace(/^\||\|$/g, '').split('|').map((c) => inline(c.trim())));
      out.push(`<div class="table"><table>${rows.map((r, n) => `<tr>${r.map((c) => (n ? `<td>${c}</td>` : `<th>${c}</th>`)).join('')}</tr>`).join('')}</table></div>`);
    }
    p = []; ul = []; tb = [];
  };
  for (const l of src.split('\n')) {
    if (/^\s*```/.test(l)) { if (code === null) { flush(); code = []; } else { out.push(`<pre>${esc(code.join('\n'))}</pre>`); code = null; } continue; }
    if (code !== null) { code.push(l); continue; }
    let m;
    if ((m = l.match(/^(#{1,4})\s+(.*)/))) { flush(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); }
    else if (/^\|/.test(l)) { if (!tb.length) flush(); tb.push(l); }
    else if ((m = l.match(/^\s*(?:[-*]|(\d+\.))\s+(.*)/))) { if (!ul.length) flush(); ul.push((m[1] ? `<b>${m[1]}</b> ` : '') + inline(m[2])); }
    else if (/^\s*-{3,}\s*$/.test(l)) { flush(); out.push('<hr>'); }
    else if ((m = l.match(/^>\s?(.*)/))) { flush(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); }
    else if (!l.trim()) flush();
    else { if (ul.length || tb.length) flush(); p.push(inline(l)); }
  }
  if (code) out.push(`<pre>${esc(code.join('\n'))}</pre>`);
  flush();
  return out.join('');
}

refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 2000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
