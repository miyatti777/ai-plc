#!/usr/bin/env python3
"""Backfill of the AIPM ライトモード sheets.

The bulk apply (bulk_light.py) gave existing Layers empty WBS and TODO sheets. This module fills them from each Layer's
backlog and Documents, in stages:
- targets (reads only): the Layers to fill, their group (active / completed), privacy marks, the pilot 10, a digest
- packet / check-draft: the bounded input for one Layer, and the checks a draft must pass (the draft itself is
  written by a Subagent on a cheap model, from references/backfill-prompt.md)
- plan / apply / rollback / accept / writeback: writes only after the owner approves the plan digest

packet.json and draft.yaml live inside each target Layer (Context/aipm_light_backfill/). The run records and costs.jsonl live in
the Layer that keeps the bulk-apply records (--home). packet and check-draft work on one Layer and need no --home.
"""
from pathlib import Path
from datetime import datetime, timezone
import argparse, hashlib, json, os, re, sys
import yaml

METHOD = Path(__file__).resolve().parent
sys.path.insert(0, str(METHOD))
import package          # noqa: E402
import light            # noqa: E402
import bulk_light       # noqa: E402
import local_only       # noqa: E402

REPO = METHOD.parents[2]
RUN_RECORDS = 'aipm_light_bulk_run*.json'          # in <home>/Context/: the run records of bulk_light.py apply (--record)
DONE_STATUSES = {'completed', 'done'}               # the owner's one-time acceptance covers these only
PAUSED_STATUSES = {'paused', 'deferred'}            # may resume; not in the bulk acceptance
SENSITIVE = re.compile(
    r'家計|保険|確定申告|納税|税金|税務|キャリア|転職|転身|人事|人事評価|評価面談|査定|給与|給料|年収|報酬|経費|明細|立替|精算|'
    r'健康|病院|医療|通院|子ども|子供|受験|パスワード|貯金|資産運用|資産管理|口座|請求書|個人情報|経営|採用面接|採用候補|面談|'
    r'家族|離婚|借金|ローン|年金|相続|投資|株式|退職|契約書|お金|収支|支払|家賃|買い物|レシート|銀行|本人専用|'
    r'(?<![A-Za-z])(?:finance|tax|salary|insurance|payroll|invoice|job-change|career|personal|household|bank)(?![A-Za-z])|(?<![A-Za-z])NDA(?![A-Za-z])',
    re.IGNORECASE)   # fewer generic words (評価・採用・資産・税), more money/HR words, English on word boundaries
NDA_CASE = re.compile(r'(?<![A-Za-z])NDA(?![A-Za-z])')


def _sha(raw): return hashlib.sha256(raw).hexdigest()


def _load_yaml(path):
    try:
        return package.load(path)
    except Exception:
        return None


def sheet_rows(path, name):
    """The rows of one sheet. Raises ValueError unless the file is exactly {name: [..]} (so it is never taken as empty)."""
    data = package.load(path)
    if not isinstance(data, dict) or set(data) != {name} or not isinstance(data[name], list):
        raise ValueError(Path(path).name + ' is not of the form {' + name + ': [...]}')
    return data[name]


def applied_layers(home):
    """Layers the bulk apply wrote (done entries of the run records in <home>/Context/), in path order."""
    out = []
    for q in sorted((Path(home) / 'Context').glob(RUN_RECORDS)):
        if q.is_file():
            out += [e['layer'] for e in json.loads(q.read_text())['layers'] if e.get('state') == 'done']
    return sorted(set(out))


def _privacy(intent, folder=None):
    """('sensitive' | 'private' | 'business' | 'unknown', reason). From intent fields only (no Documents)."""
    cl = intent.get('classification') if isinstance(intent.get('classification'), dict) else {}
    goal = intent.get('goal') if isinstance(intent.get('goal'), dict) else {}
    text = ' '.join(str(x) for x in (intent.get('scope_name'), goal.get('description'), folder) if x)
    hit = next((m for m in SENSITIVE.finditer(text) if m.group(0).upper() != 'NDA' or NDA_CASE.fullmatch(m.group(0))), None)
    if hit:
        return 'sensitive', '名前か Goal に「' + hit.group(0) + '」'
    aff = cl.get('affiliation')
    if aff == 'private':
        return 'private', 'classification.affiliation: private'
    if aff:
        return 'business', 'classification.affiliation: ' + str(aff)
    return 'unknown', 'classification なし'


def _parents(layer):
    """Parent Layers of a SubLayer (…/X/sublayers/Y -> …/X), nearest first."""
    out, p = [], Path(layer)
    while p.parent.name == 'sublayers':
        p = p.parent.parent
        out.append(p)
    return out


def _rel(p):
    root = str(REPO) + '/'
    return p[len(root):] if str(p).startswith(root) else str(p)


def describe(layer, owner_tasks=None):
    """One target row (reads intent, backlog and the Sheets only)."""
    layer = Path(layer)
    row = {'layer': str(layer), 'scope_id': None, 'status': None, 'group': None, 'action': None, 'reason': None,
           'privacy': None, 'privacy_reason': None, 'sublayer': '/sublayers/' in str(layer),
           'tasks': 0, 'tasks_with_output': 0, 'human_tasks': 0, 'documents': 0}
    it = _load_yaml(layer / 'intent.yaml')
    if not isinstance(it, dict):
        row.update(action='stop', reason='intent を読めない')
        return row
    row['scope_id'] = it.get('scope_id')
    row['status'] = str(it.get('status') or '').strip().lower() or None
    row['group'] = 'completed' if row['status'] in DONE_STATUSES else 'paused' if row['status'] in PAUSED_STATUSES else 'active'
    row['privacy'], row['privacy_reason'] = _privacy(it, _rel(str(layer)))   # the whole path: parent folders of a SubLayer too
    for parent in _parents(layer):   # a SubLayer inherits a sensitive parent (its Goal, not only its folder name)
        pv, why = _privacy(_load_yaml(parent / 'intent.yaml') or {}, None)
        if pv == 'sensitive' and row['privacy'] != 'sensitive':
            row['privacy'], row['privacy_reason'] = 'sensitive', '親の Layer（' + why + '）'
        if pv == 'private':
            row['private'] = True
    row['private'] = row.get('private', False) or row['privacy'] == 'private'   # the Layer or a parent is private (the words may say sensitive as well)
    if local_only.why(layer) is not None:
        row.update(action='stop', reason='中身が手元の LLM 限定（content_handling: local-only）。材料を読み出さない')
        return row
    kind = light.record(layer)[0]
    if kind is None:
        row.update(action='stop', reason='箱（AIPM ライトモードの記録）が無い')
        return row
    try:
        _, _, files = light.contract(layer)
        rows = {n: sheet_rows(files[n], n) for n in light.SHEETS}   # an unreadable sheet stops, it is never 'empty'
    except Exception as ex:
        row.update(action='stop', reason='シートを読めない: ' + str(ex)[:80])
        return row
    if rows.get('todo') or rows.get('wbs'):
        row.update(action='skip', reason='シートに既に行がある（上書きしない）')
        return row
    bl = _load_yaml(layer / 'backlog.yaml')
    tasks = [t for t in (bl.get('tasks') if isinstance(bl, dict) and isinstance(bl.get('tasks'), list) else []) if isinstance(t, dict)]
    row['tasks'] = len(tasks)
    row['tasks_with_output'] = sum(1 for t in tasks if t.get('output') and t.get('type') not in ('management', 'coordination'))
    if owner_tasks is not None:
        row['human_tasks'] = sum(1 for t in tasks if owner_tasks.takes_part(t))
    docs = layer / 'Documents'
    row['documents'] = sum(1 for p in docs.rglob('*') if p.is_file()) if docs.is_dir() else 0
    if not tasks and not row['documents']:
        row.update(action='skip', reason='backlog の Task も Documents も無い（埋める材料が無い）')
        return row
    row.update(action='fill', reason='空のシート。backlog と Documents から埋める')
    return row


def pick_pilot(rows, n=10):
    """The pilot: active / completed / SubLayer / private / thin backlog mixed, deterministic (path order).
    Sensitive Layers are never picked automatically (the owner decides on them first)."""
    cand = [r for r in rows if r['action'] == 'fill' and r['privacy'] != 'sensitive']
    rules = [('進行中', lambda r: r['group'] == 'active' and not r['sublayer'], 3),
             ('完了済み', lambda r: r['group'] == 'completed' and not r['sublayer'], 3),
             ('休止中・先送り', lambda r: r['group'] == 'paused', 0),
             ('SubLayer', lambda r: r['sublayer'], 2),
             ('私用（private）', lambda r: r['privacy'] == 'private', 1),
             ('backlog が薄い（output の無い Task だけ）', lambda r: r['tasks_with_output'] == 0, 1)]
    picked, why = [], {}
    for label, ok, k in rules:
        for r in sorted(cand, key=lambda r: r['layer']):
            if k == 0:
                break
            if r['layer'] not in why and ok(r):
                picked.append(r)
                why[r['layer']] = label
                k -= 1
    for r in sorted(cand, key=lambda r: r['layer']):   # fill up to n when a rule had no candidate
        if len(picked) >= n:
            break
        if r['layer'] not in why:
            picked.append(r)
            why[r['layer']] = '補充'
    return [dict(r, pilot_reason=why[r['layer']]) for r in picked[:n]]


def targets(home):
    owner = bulk_light._owner_tasks()
    rows = [describe(L, owner) for L in applied_layers(home)]
    return rows


def targets_digest(rows):
    root = str(REPO) + '/'   # repository-relative paths, so another clone gets the same digest
    keep = [dict({k: r[k] for k in ('scope_id', 'group', 'action', 'privacy')}, layer=r['layer'][len(root):] if r['layer'].startswith(root) else r['layer'])
            for r in sorted(rows, key=lambda r: r['layer'])]
    return _sha(json.dumps(keep, ensure_ascii=False, sort_keys=True).encode())


def targets_report(rows, pilot, root=REPO):
    root = str(Path(root)) + '/'
    rel = lambda p: p[len(root):] if p.startswith(root) else p
    shown = lambda r: '（非表示: 私的・機密の候補）' if r.get('privacy') == 'sensitive' else rel(r['layer'])   # no topic names in the list
    count = lambda pred: sum(1 for r in rows if pred(r))
    out = ['| 区分 | 件数 |', '|---|---|',
           '| 埋める（進行中） | ' + str(count(lambda r: r['action'] == 'fill' and r['group'] == 'active')) + ' |',
           '| 埋める（完了済み。一括の受け入れの対象） | ' + str(count(lambda r: r['action'] == 'fill' and r['group'] == 'completed')) + ' |',
           '| 埋める（休止中・先送り。受け入れは個別） | ' + str(count(lambda r: r['action'] == 'fill' and r['group'] == 'paused')) + ' |',
           '| うち私的・機密の候補（sensitive。自動では選ばない） | ' + str(count(lambda r: r['action'] == 'fill' and r['privacy'] == 'sensitive')) + ' |',
           '| うち私用（private） | ' + str(count(lambda r: r['action'] == 'fill' and r['privacy'] == 'private')) + ' |',
           '| うち SubLayer | ' + str(count(lambda r: r['action'] == 'fill' and r['sublayer'])) + ' |',
           '| うち output のある Task が無い | ' + str(count(lambda r: r['action'] == 'fill' and r['tasks_with_output'] == 0)) + ' |',
           '| 飛ばす（材料が無い・既に行がある） | ' + str(count(lambda r: r['action'] == 'skip')) + ' |',
           '| 止まる | ' + str(count(lambda r: r['action'] == 'stop')) + ' |', '',
           '## 試行の10件', '', '| scope_id | 区分 | 状態 | 私的機密 | Task（output あり／本人） | Documents | Layer |', '|---|---|---|---|---|---|---|']
    for r in pilot:
        out.append('| ' + ' | '.join([str(r['scope_id']), r['pilot_reason'], str(r['status']), str(r['privacy']),
                                     '%d（%d／%d）' % (r['tasks'], r['tasks_with_output'], r['human_tasks']), str(r['documents']), rel(r['layer'])]) + ' |')
    out += ['', '## 私的・機密の候補（本人が外すかを決める。名前と理由だけ）', '', '| scope_id | 状態 | 理由 | Layer |', '|---|---|---|---|']
    for r in sorted((r for r in rows if r['action'] == 'fill' and r['privacy'] == 'sensitive'), key=lambda r: r['layer']):
        out.append('| ' + ' | '.join([str(r['scope_id']), str(r['status']), r['privacy_reason'], shown(r)]) + ' |')
    out += ['', '## 飛ばす・止まる', '', '| scope_id | 区分 | 理由 | Layer |', '|---|---|---|---|']
    for r in sorted((r for r in rows if r['action'] in ('skip', 'stop')), key=lambda r: r['layer']):
        out.append('| ' + ' | '.join([str(r['scope_id']), r['action'], r['reason'] or '', shown(r)]) + ' |')
    out += ['', '## 埋める Layer（全件）', '', '| scope_id | 状態 | 私的機密 | Task（output あり） | Layer |', '|---|---|---|---|---|']
    for r in sorted((r for r in rows if r['action'] == 'fill'), key=lambda r: r['layer']):
        out.append('| ' + ' | '.join([str(r['scope_id']), str(r['status']), str(r['privacy']), '%d（%d）' % (r['tasks'], r['tasks_with_output']), shown(r)]) + ' |')
    return '\n'.join(out) + '\n\n- targets digest: `' + targets_digest(rows) + '`\n'


def _doc_rank(p):
    """Documents most likely to say what was made and decided come first (results, reports, decisions)."""
    n = p.name.lower()
    return (0 if re.search(r'result|report|報告|結果|decision|決定|summary|まとめ', n) else 1, -p.stat().st_mtime, str(p))


# ---- where the per-Layer files live (a Layer's content stays inside that Layer) ----------------------
LAYER_DIR = 'Context/aipm_light_backfill'          # in each target Layer: packet.json, draft.yaml, before/ (journal copies)


def layer_dir(layer):
    """Never through a link: a Context/ that is a symlink would lead out of the Layer (ValueError)."""
    return package.safe_path(Path(layer).absolute(), LAYER_DIR)


def packet_path(layer):
    return package.safe_path(Path(layer).absolute(), LAYER_DIR + '/packet.json')


def draft_path(layer):
    return package.safe_path(Path(layer).absolute(), LAYER_DIR + '/draft.yaml')


# ---- the input packet for one Layer and the checks of a draft -------------------------------------------------
PACKET_LIMITS = {'doc_chars': 2500, 'total_doc_chars': 24000, 'docs': 12, 'tasks': 150, 'field_chars': 300}
DRAFT_KEYS = {'scope_id', 'layer', 'packet_sha256', 'model', 'todo', 'wbs', 'notes'}
KNOT_KEYS = ('done_when', 'updated_on', 'blocked_by')   # contract v3 knot columns (optional; a draft without them works as before)
TODO_KEYS = {'title', 'status', 'owner', 'due', 'source', 'note', 'from_task'} | set(KNOT_KEYS)
WBS_KEYS = {'deliverable', 'exit_criteria', 'owner', 'status', 'evidence_refs', 'from_tasks'}
WBS_AI_STATUS = ('draft', 'planned', 'pending_acceptance', 'cancelled')   # accepted is set by a person
TODO_STATUS = ('todo', 'doing', 'done', 'cancelled')
UNKNOWN = '[unknown]'
CHEAP_MODELS = re.compile(r'sonnet|haiku', re.IGNORECASE)   # Subagent on a cheap model
ID_LIKE = re.compile(r'(?<![A-Za-z])[IH]-?\d+(?!\d)')


def packet(layer, allow_sensitive=False):
    """The bounded input for one Layer (reads only). A sensitive Layer is refused unless the owner allowed it; a
    Layer whose content is kept to a local LLM is refused always."""
    layer = Path(layer).absolute()   # same packet whether the caller passed a relative or an absolute path
    why = local_only.reason(layer)
    if why:   # allow_sensitive does not open this one
        raise local_only.Held(why)
    row = describe(layer)
    if row['privacy'] == 'sensitive' and not allow_sensitive:
        raise local_only.Held('sensitive Layer (' + str(row['privacy_reason']) + '): not read without the owner\'s choice')
    it = _load_yaml(layer / 'intent.yaml') or {}
    goal = it.get('goal') if isinstance(it.get('goal'), dict) else {}
    bl = _load_yaml(layer / 'backlog.yaml')
    tasks = [t for t in (bl.get('tasks') if isinstance(bl, dict) and isinstance(bl.get('tasks'), list) else []) if isinstance(t, dict)]
    cut = lambda v: None if v is None else str(v)[:PACKET_LIMITS['field_chars']]
    keep = []
    for t in tasks[:PACKET_LIMITS['tasks']]:
        ac = t.get('acceptance_criteria')
        outs = t.get('output') if isinstance(t.get('output'), list) else ([t['output']] if t.get('output') else [])
        keep.append({'id': cut(t.get('id')), 'name': cut(t.get('name')), 'type': cut(t.get('type')), 'status': cut(t.get('status')),
                     'owner': cut(t.get('owner')), 'due': cut(t['due']) if t.get('due') else None,
                     'output': [cut(o) for o in outs[:10]], 'acceptance_criteria': [cut(x) for x in ac[:4]] if isinstance(ac, list) else []})
    docs = layer / 'Documents'
    own = docs.is_dir() and not docs.is_symlink()   # what a link points to is not this Layer's
    files = sorted((p for p in docs.rglob('*') if p.is_file() and not p.is_symlink() and p.suffix.lower() in ('.md', '.yaml', '.yml', '.txt', '.json')), key=_doc_rank) if own else []
    excerpts, used = [], 0
    for p in files[:PACKET_LIMITS['docs']]:
        if used >= PACKET_LIMITS['total_doc_chars']:
            break
        try:
            text = p.read_text(encoding='utf-8', errors='replace')[:PACKET_LIMITS['doc_chars']]
        except OSError:
            continue
        used += len(text)
        excerpts.append({'path': str(p.relative_to(layer)), 'chars': len(text), 'text': text})
    out = {'scope_id': it.get('scope_id'), 'layer': str(layer), 'status': it.get('status'), 'group': row['group'],
           'privacy': row['privacy'], 'goal': str(goal.get('description') or '')[:1500],
           'success_criteria': [cut(x) for x in (goal.get('success_criteria') or [])[:10]],
           'tasks': keep, 'tasks_total': len(tasks),
           'documents': [str(p.relative_to(layer)) for p in (sorted(docs.rglob('*')) if own else []) if p.is_file()][:200],
           'excerpts': excerpts, 'limits': PACKET_LIMITS}
    out['packet_sha256'] = _sha(json.dumps(out, ensure_ascii=False, sort_keys=True).encode())
    return out


def write_packet(layer, allow_sensitive=False):
    """Save the packet inside the Layer (the Subagent reads it there). Returns its path."""
    pkt = packet(layer, allow_sensitive)
    q = packet_path(layer)
    q.parent.mkdir(parents=True, exist_ok=True)
    q.write_text(json.dumps(pkt, ensure_ascii=False, indent=2))
    return q


def _norm_out(path, layer):
    """An output as written in old backlogs -> Layer-relative ('@Documents/x.md', './x', the Layer's own
    Flow-relative prefix, a trailing '/')."""
    v = str(path).strip().lstrip('@')
    while v.startswith('./'):
        v = v[2:]
    rel = _rel(str(layer)).rstrip('/') + '/'
    for pre in (rel, rel[len('Flow/'):] if rel.startswith('Flow/') else None):
        if pre and v.startswith(pre):
            v = v[len(pre):]
    return v.rstrip('/')


def _owners(pkt, ids):
    return {t['owner'] for t in pkt['tasks'] if t['id'] in ids and t.get('owner')}


def check_draft(draft, pkt):
    """Problems of one draft against the rules. [] means it may be planned for writing."""
    probs = []
    err = lambda m: probs.append(m)
    if not isinstance(draft, dict) or set(draft) - DRAFT_KEYS:
        return ['draft must be a map with only ' + ', '.join(sorted(DRAFT_KEYS))]
    if draft.get('scope_id') != pkt['scope_id'] or draft.get('packet_sha256') != pkt['packet_sha256'] or draft.get('layer') != pkt['layer']:
        err('scope_id / layer / packet_sha256 do not match the packet (the Layer changed or another packet was used)')
    if not isinstance(draft.get('model'), str) or not CHEAP_MODELS.search(draft['model']):
        err('model must name the cheap Subagent model (sonnet / haiku)')
    tasks = {t['id']: t for t in pkt['tasks']}
    for i, r in enumerate(draft.get('todo') or []):
        loc = 'todo[%d]' % i
        if not isinstance(r, dict) or set(r) - TODO_KEYS:
            err(loc + ': unknown keys or not a map'); continue
        if not isinstance(r.get('title'), str) or not r['title'].strip():
            err(loc + ': title is required')
        if r.get('status') not in TODO_STATUS:
            err(loc + ': status must be one of ' + '/'.join(TODO_STATUS))
        ft = r.get('from_task')
        if ft is not None and ft not in tasks:
            err(loc + ': from_task ' + str(ft) + ' is not a task of the backlog'); continue
        if ft is not None and tasks[ft]['output']:
            err(loc + ': from_task ' + str(ft) + ' has an output (AI work stays in backlog; TODO is human only)')
        # owner and due only as written on the source task (no substring of the whole packet)
        if r.get('owner') != UNKNOWN and (ft is None or r.get('owner') != tasks[ft].get('owner')):
            err(loc + ': owner must be [unknown] or the owner written on its from_task')
        if r.get('due') is not None and (ft is None or str(r['due']) != str(tasks[ft].get('due'))):
            err(loc + ': due must be the due written on its from_task')
        if isinstance(r.get('source'), str) and ID_LIKE.search(r['source']):
            err(loc + ': source must not carry an issue/hypothesis id (AIPM ライトモード)')
        if any(k in r for k in KNOT_KEYS):
            import validate_package as vp
            from package import registers_contract_path
            for m in vp.knot_problems(package.load(registers_contract_path())['files']['todo'], r)[0]:
                err(loc + ': ' + m)
    for i, r in enumerate(draft.get('wbs') or []):
        loc = 'wbs[%d]' % i
        if not isinstance(r, dict) or set(r) - WBS_KEYS:
            err(loc + ': unknown keys or not a map'); continue
        for k in ('deliverable', 'exit_criteria'):
            if not isinstance(r.get(k), str) or not r[k].strip():
                err(loc + ': ' + k + ' is required')
        if r.get('status') not in WBS_AI_STATUS:
            err(loc + ': status must be one of ' + '/'.join(WBS_AI_STATUS) + ' (accepted is set by a person)')
        ft = r.get('from_tasks') or []
        if not isinstance(ft, list) or any(t not in tasks for t in ft):
            err(loc + ': from_tasks must be tasks of the backlog'); continue
        if r.get('owner') != UNKNOWN and r.get('owner') not in _owners(pkt, ft):
            err(loc + ': owner must be [unknown] or an owner written on its from_tasks')
        ev = r.get('evidence_refs') or []
        if r.get('status') == 'pending_acceptance':
            # the candidate needs every source task completed and evidence that is their output
            if not ft or any(str(tasks[t]['status']).lower() != 'completed' for t in ft):
                err(loc + ': pending_acceptance needs from_tasks that are all completed')
            outs = {_norm_out(o, pkt['layer']) for t in ft for o in tasks[t]['output']}
            if not ev or any(_norm_out(v, pkt['layer']) not in outs for v in ev):
                err(loc + ': evidence_refs must be outputs of its from_tasks')
        for v in ev:
            try:
                ok = isinstance(v, str) and package.safe_path(Path(pkt['layer']), v).exists()   # an output may be a folder
            except Exception:
                ok = False
            if not ok:
                err(loc + ': evidence missing: ' + str(v))
    return probs


def sanitize(draft, pkt):
    """Conservative corrections before the check: never add, only lower or remove.
    - evidence paths are normalised to Layer-relative; evidence that is not an output of its from_tasks, or does not
      exist, is removed; a pending_acceptance row that then has no valid evidence (or a source task not completed)
      becomes planned
    - an owner not written on its source task becomes [unknown]; a due not written on its source task is removed
    Returns (corrected copy, list of corrections). The draft file itself is not changed."""
    import copy
    d = copy.deepcopy(draft)
    fixes = []
    if not isinstance(d, dict):
        return d, fixes
    tasks = {t['id']: t for t in pkt['tasks']}
    layer = Path(pkt['layer'])

    def exists(v):
        try:
            return package.safe_path(layer, v).exists()
        except Exception:
            return False
    for i, r in enumerate(d.get('wbs') or []):
        if not isinstance(r, dict):
            continue
        ft = [t for t in (r.get('from_tasks') or []) if t in tasks]
        outs = {_norm_out(o, pkt['layer']) for t in ft for o in tasks[t]['output']}
        ev = [_norm_out(v, pkt['layer']) for v in (r.get('evidence_refs') or []) if isinstance(v, str)]
        keep = [v for v in ev if v in outs and exists(v)]
        if len(keep) != len(r.get('evidence_refs') or []):
            fixes.append('wbs[%d]: evidence not an existing output of its tasks removed' % i)
        if keep:
            r['evidence_refs'] = keep
        else:
            r.pop('evidence_refs', None)
        if r.get('status') == 'pending_acceptance' and (not keep or not ft or any(str(tasks[t]['status']).lower() != 'completed' for t in ft)):
            r['status'] = 'planned'
            fixes.append('wbs[%d]: pending_acceptance lowered to planned' % i)
        if r.get('owner') != UNKNOWN and r.get('owner') not in {tasks[t].get('owner') for t in ft}:
            r['owner'] = UNKNOWN
            fixes.append('wbs[%d]: owner set to [unknown]' % i)
    for i, r in enumerate(d.get('todo') or []):
        if not isinstance(r, dict):
            continue
        src = tasks.get(r.get('from_task')) if r.get('from_task') in tasks else None
        if r.get('owner') != UNKNOWN and (src is None or r.get('owner') != src.get('owner')):
            r['owner'] = UNKNOWN
            fixes.append('todo[%d]: owner set to [unknown]' % i)
        if r.get('due') is not None and (src is None or str(r['due']) != str(src.get('due'))):
            r.pop('due')
            fixes.append('todo[%d]: due removed' % i)
    return d, fixes


def to_rows(draft):
    """Sheet rows (registers contract shape) from a checked draft, and the WBS id of each source task (for write-back)."""
    todo, wbs, task_wbs = [], [], {}
    for n, r in enumerate(draft.get('wbs') or [], 1):
        wid = 'W%d' % n
        row = {'id': wid, 'deliverable': r['deliverable'], 'exit_criteria': r['exit_criteria'],
               'owner': r.get('owner') or UNKNOWN, 'status': r['status']}
        if r.get('evidence_refs'):
            row['evidence_refs'] = list(r['evidence_refs'])
        wbs.append(row)
        for t in r.get('from_tasks') or []:
            task_wbs.setdefault(t, wid)
    for n, r in enumerate(draft.get('todo') or [], 1):
        row = {'id': 'D%d' % n, 'title': r['title'], 'status': r['status'], 'owner': r.get('owner') or UNKNOWN}
        for k in ('source', 'due'):
            if r.get(k) is not None:
                row[k] = str(r[k])
        for k in KNOT_KEYS:
            if r.get(k) is not None:
                row[k] = list(r[k]) if isinstance(r[k], list) else str(r[k])
        row['note'] = ('Backfill（AI の案）' + ('。' + r['note'] if r.get('note') else ''))
        todo.append(row)
    return todo, wbs, task_wbs


# ---- plan / apply / rollback / accept / writeback (real writes only after the owner approves a digest) ------------
def read_exclusions(path):
    """scope_ids the owner excluded (one per line, # comments). None -> nothing excluded."""
    if not path:
        return set()
    return {x.split('#')[0].strip() for x in Path(path).read_text(encoding='utf-8').splitlines() if x.split('#')[0].strip()}


def plan(home, only=None, exclude=(), allow_sensitive=()):
    """What an apply would write: the fill targets of `targets` (optionally only some scope_ids), minus the excluded ones,
    each with its in-Layer draft checked. Reads only. A draft's own `layer` field is never trusted for the location."""
    out = []
    for t in targets(home):
        if t['action'] != 'fill' or (only is not None and t['scope_id'] not in only) or t['scope_id'] in exclude:
            continue
        layer = t['layer']
        row = {'layer': layer, 'scope_id': t['scope_id'], 'group': t['group'], 'privacy': t['privacy']}
        try:
            dq = draft_path(layer)
            if not dq.is_file():
                row.update(action='no_draft', problems=['no draft yet']); out.append(row); continue
            pkt = packet(layer, allow_sensitive=t['scope_id'] in allow_sensitive)
        except ValueError as ex:
            row.update(action='stop', problems=[str(ex)]); out.append(row); continue
        d, fixes = sanitize(_load_yaml(dq), pkt)
        row['corrections'] = fixes
        probs = check_draft(d, pkt)
        if probs:
            row.update(action='stop', problems=probs); out.append(row); continue
        todo, wbs, task_wbs = to_rows(d)
        if any(k in x for x in todo for k in KNOT_KEYS):
            try:
                spec = light.contract(layer)[1]['files']['todo']
            except ValueError as ex:
                row.update(action='stop', problems=[str(ex)]); out.append(row); continue
            if 'done_when' not in spec.get('optional', []):
                row.update(action='stop', problems=['この Layer のシートは結び目の列（done_when・updated_on・blocked_by）に対応しない古い版です。案から3列を除くか、先にシートの版を上げてください（何も書いていません）']); out.append(row); continue
        row.update(action='write', todo=todo, wbs=wbs, task_wbs=task_wbs, packet_sha256=pkt['packet_sha256'])
        out.append(row)
    return out


def plan_digest(rows):
    keep = [{'layer': _rel(r['layer']), 'todo': r.get('todo'), 'wbs': r.get('wbs'), 'task_wbs': r.get('task_wbs')}
            for r in sorted(rows, key=lambda r: str(r['layer'])) if r.get('action') == 'write']
    return _sha(json.dumps(keep, ensure_ascii=False, sort_keys=True).encode())


def _journal_start(record_path, kind, digest, extra=None):
    record_path = Path(record_path)
    if record_path.exists():
        raise ValueError('run record already exists: ' + str(record_path))
    record_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {'kind': kind, 'run_id': datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'), 'digest': digest, 'files': [], 'layers': [],
           **(extra or {})}
    bulk_light._save(record_path, rec)
    return rec


def _journal_write(record_path, rec, layer, path, data_bytes):
    """Copy the before bytes inside the Layer (no Layer content in the run record), journal, then write."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError('symlink: ' + str(path))
    before = path.read_bytes()
    copy = package.safe_path(Path(layer).absolute(), LAYER_DIR + '/before/' + rec['run_id'] + '_' + path.name)
    copy.parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:   # two runs in one second must not overwrite each other's before copy, even at once
        try:
            with open(copy, 'xb') as f:
                f.write(before)
            break
        except FileExistsError:
            n += 1
            copy = copy.parent / (rec['run_id'] + '_' + str(n) + '_' + path.name)
    rec['files'].append({'path': str(path), 'before_copy': str(copy), 'before_sha256': _sha(before), 'state': 'prepared'})
    bulk_light._save(record_path, rec)
    path.write_bytes(data_bytes)
    rec['files'][-1].update(state='done', after_sha256=_sha(data_bytes))
    bulk_light._save(record_path, rec)


def _undo_files(entries):
    for e in reversed(entries):
        Path(e['path']).write_bytes(Path(e['before_copy']).read_bytes())
        e['state'] = 'rolled_back'


def apply(record_path, approved_digest, rows):
    """Write the planned rows into the empty sheets. Stops (and puts the Layer back) on any problem."""
    digest = plan_digest(rows)
    if digest != approved_digest:
        raise ValueError('the plan changed since it was approved (digest ' + digest[:12] + ')')
    rec = _journal_start(record_path, 'aipm_light_backfill_apply', digest)
    for r in rows:
        if r.get('action') != 'write':
            continue
        layer = Path(r['layer'])
        _, _, files = light.contract(layer)
        mark = len(rec['files'])
        try:
            for name, data in (('todo', r['todo']), ('wbs', r['wbs'])):
                if sheet_rows(files[name], name):
                    raise ValueError(name + '.yaml already has rows (not overwritten)')
                _journal_write(record_path, rec, layer, files[name], yaml.safe_dump({name: data}, allow_unicode=True, sort_keys=False).encode())
            v = light.validate(layer)
            if not v['pass']:
                raise ValueError('validate failed: ' + json.dumps(v['errors'][:2], ensure_ascii=False))
            rec['layers'].append({'layer': str(layer), 'scope_id': r['scope_id'], 'group': r['group'], 'task_wbs': r['task_wbs']})
            bulk_light._save(record_path, rec)
        except Exception as ex:
            _undo_files(rec['files'][mark:])
            rec['stopped'] = {'layer': str(layer), 'error': str(ex)}
            bulk_light._save(record_path, rec)
            break
    return rec


def rollback(record_path, apply_=False):
    """Undo a run (apply / accept / writeback). Refuses everything when any file changed after the run or is gone."""
    rec = json.loads(Path(record_path).read_text())
    live = [e for e in rec['files'] if e['state'] in ('done', 'prepared')]
    probs = []
    for e in live:
        q = Path(e['path'])
        if not q.is_file() or not Path(e['before_copy']).is_file():
            probs.append(e['path'] + ' or its before copy is missing'); continue
        if _sha(Path(e['before_copy']).read_bytes()) != e['before_sha256']:   # never report a false rollback
            probs.append(e['before_copy'] + ' is not the before copy of this run'); continue
        now = _sha(q.read_bytes())
        if now != e.get('after_sha256', e['before_sha256']) and not (e['state'] == 'prepared' and now == e['before_sha256']):
            probs.append(e['path'] + ' changed after the run')
    if probs:
        return {'rolled_back': False, 'problems': probs}
    if not apply_:
        return {'rolled_back': False, 'planned': [e['path'] for e in live]}
    _undo_files(live)
    rec['rolled_back_at'] = datetime.now(timezone.utc).isoformat()
    bulk_light._save(record_path, rec)
    return {'rolled_back': True, 'files': len(live)}


def _receipt_ok(receipt, scope_ids):
    """The owner's one-time acceptance record: who, when, the words, and which Layers."""
    if not isinstance(receipt, dict) or receipt.get('kind') != 'user_reported' or receipt.get('actor') != 'actual_user':
        return 'receipt must be kind user_reported / actor actual_user'
    if receipt.get('decision') != 'accept_completed_layers' or not str(receipt.get('quote') or '').strip() or not receipt.get('received_at'):
        return 'receipt needs decision accept_completed_layers, quote and received_at'
    listed = receipt.get('scope_ids')
    if not isinstance(listed, list) or not set(scope_ids) <= set(listed):
        return 'receipt scope_ids must list every Layer to accept'
    return None


def accept(record_path, receipt_path, applied_record, apply_=False):
    """Set pending_acceptance WBS rows to accepted in the completed Layers of one apply run, with the owner's receipt."""
    receipt = _load_yaml(receipt_path)
    applied = json.loads(Path(applied_record).read_text())
    todo = []
    for e in applied.get('layers') or []:
        if e['group'] != 'completed':
            continue
        L = Path(e['layer'])
        wq = light.contract(L)[2]['wbs']
        data = _load_yaml(wq) or {}
        if any(r.get('status') == 'pending_acceptance' and r.get('evidence_refs') for r in data.get('wbs') or []):
            todo.append((L, e['scope_id'], wq, data))
    why = _receipt_ok(receipt, [sid for _, sid, _, _ in todo])
    if why:
        raise ValueError(why)
    if not apply_:
        return {'planned': [sid for _, sid, _, _ in todo]}
    rec = _journal_start(record_path, 'aipm_light_backfill_accept', _sha(Path(receipt_path).read_bytes()), {'receipt': str(receipt_path)})
    for L, sid, wq, data in todo:
        mark = len(rec['files'])
        for r in data['wbs']:
            if r.get('status') == 'pending_acceptance' and r.get('evidence_refs'):
                r['status'] = 'accepted'
        _journal_write(record_path, rec, L, wq, yaml.safe_dump(data, allow_unicode=True, sort_keys=False).encode())
        if not light.validate(L)['pass']:
            _undo_files(rec['files'][mark:])
            rec['stopped'] = {'layer': str(L), 'error': 'validate failed after accept'}
            bulk_light._save(record_path, rec)
            break
        rec['layers'].append({'layer': str(L), 'scope_id': sid})
        bulk_light._save(record_path, rec)
    return rec


def _rows_receipt_ok(receipt, scope_id, rows):
    """The owner's record for named rows of one Layer: who, when, the words, that Layer and exactly those rows.
    Kept apart from _receipt_ok, so neither kind of receipt opens the other's door."""
    if not isinstance(receipt, dict) or receipt.get('kind') != 'user_reported' or receipt.get('actor') != 'actual_user':
        return 'receipt must be kind user_reported / actor actual_user'
    if receipt.get('decision') != 'accept_named_rows' or not str(receipt.get('quote') or '').strip() or not receipt.get('received_at'):
        return 'receipt needs decision accept_named_rows, quote and received_at'
    if receipt.get('scope_ids') != [scope_id]:
        return 'receipt scope_ids must be exactly this Layer: ' + str(scope_id)
    listed = receipt.get('rows')
    if not isinstance(listed, list) or len(listed) != len(set(map(str, listed))) or set(map(str, listed)) != set(rows):
        return 'receipt rows must be exactly the named rows'
    return None


def accept_rows(record_path, receipt_path, layer, rows, apply_=False):
    """Set only the named pending_acceptance WBS rows of one Layer to accepted, with the owner's receipt.
    Any Layer status: the owner named the rows. Stops, writing nothing, when a named row cannot be accepted."""
    layer = Path(layer).absolute()
    if not rows or len(rows) != len(set(rows)):
        raise ValueError('--rows must name each row once')
    it = _load_yaml(layer / 'intent.yaml')
    scope_id = it.get('scope_id') if isinstance(it, dict) else None
    if not scope_id:
        raise ValueError('the Layer has no readable scope_id in intent.yaml')
    why = _rows_receipt_ok(_load_yaml(receipt_path), scope_id, rows)
    if why:
        raise ValueError(why)
    wq = light.contract(layer)[2]['wbs']
    data = sheet_rows(wq, 'wbs')
    ids = [r.get('id') for r in data if isinstance(r, dict)]
    by_id = {r.get('id'): r for r in data if isinstance(r, dict)}
    for wid in rows:
        if wid not in by_id or ids.count(wid) != 1:
            raise ValueError(wid + ': not one row of wbs.yaml')
        if by_id[wid].get('status') != 'pending_acceptance':
            raise ValueError(wid + ': not pending_acceptance (' + str(by_id[wid].get('status')) + ')')
        ev = by_id[wid].get('evidence_refs')
        if not ev or not isinstance(ev, list):
            raise ValueError(wid + ': evidence_refs is empty')
        for v in ev:
            try:
                ok = isinstance(v, str) and package.safe_path(layer, v).exists()
            except Exception:
                ok = False
            if not ok:
                raise ValueError(wid + ': evidence missing: ' + str(v))
    dump = lambda: yaml.safe_dump({'wbs': data}, allow_unicode=True, sort_keys=False).encode()
    if dump() != wq.read_bytes():   # a rewrite would lose comments or hand formatting in an active Layer's sheet
        raise ValueError('wbs.yaml has comments or hand formatting that a rewrite would change; nothing written')
    if not apply_:
        return {'planned': [{'id': w, 'deliverable': by_id[w].get('deliverable'), 'evidence_refs': len(by_id[w]['evidence_refs'])} for w in rows],
                'stay_pending': [r.get('id') for r in data if isinstance(r, dict) and r.get('status') == 'pending_acceptance' and r.get('id') not in rows],
                'scope_id': scope_id, 'writes': False}
    rec = _journal_start(record_path, 'aipm_light_backfill_accept_rows', _sha(Path(receipt_path).read_bytes()),
                         {'receipt': str(receipt_path), 'layer': str(layer), 'rows': list(rows)})
    for wid in rows:
        by_id[wid]['status'] = 'accepted'
    try:
        _journal_write(record_path, rec, layer, wq, dump())
        v = light.validate(layer)
        if not v['pass']:
            raise ValueError('validate failed: ' + json.dumps(v['errors'][:2], ensure_ascii=False))
        rec['layers'].append({'layer': str(layer), 'scope_id': scope_id, 'rows': list(rows)})
    except Exception as ex:   # an exception from validate puts the sheet back too (same as apply)
        _undo_files(rec['files'])
        rec['stopped'] = {'layer': str(layer), 'error': str(ex)}
    bulk_light._save(record_path, rec)
    return rec


TASK_LINE = re.compile(r'^(?P<ind>[ ]*)- id: ["\']?(?P<id>[^"\'\s#]+)["\']?\s*$')


def writeback_text(text, task_wbs):
    """backlog.yaml text with `wbs_id: <W>` added to the listed tasks that have none. Only inside the top-level tasks
    (the same id in inception_proposal / construction etc. is never touched). `- id:` items first; tasks
    written another way (flow maps, a JSON backlog, `id:` not the first key) go through _writeback_other."""
    new, added = _writeback_block(text, task_wbs)
    try:
        data = yaml.safe_load(new) or {}
    except yaml.YAMLError:
        return new, added
    tasks = data.get('tasks') if isinstance(data, dict) else None
    have = {t.get('id') for t in tasks or [] if isinstance(t, dict) and t.get('wbs_id') not in (None, '')} if isinstance(tasks, list) else set()
    rest = {t: w for t, w in task_wbs.items() if t not in added and t not in have}
    if not rest:
        return new, added
    new, more = _writeback_other(new, rest)
    return new, added + more


def _tasks_region(lines):
    """(start, end, json) of the top-level tasks list in the lines, or None."""
    if lines and lines[0].lstrip().startswith('{'):
        start = next((k for k, l in enumerate(lines) if re.fullmatch(r'  "tasks":\s*\[\s*', l)), None)
        if start is None:
            return None
        end = next((k for k in range(start + 1, len(lines)) if re.fullmatch(r'  \],?\s*', lines[k])), None)
        return None if end is None else (start, end, True)
    start = next((k for k, l in enumerate(lines) if re.fullmatch(r'tasks:\s*', l)), None)
    if start is None:
        return None
    end = next((k for k in range(start + 1, len(lines)) if lines[k] and not lines[k][0].isspace() and not lines[k].startswith(('-', '#'))), len(lines))
    return start, end, False


def _writeback_other(text, rest):
    """Add wbs_id to tasks written as a flow map (`- {id: T1, ...}`), in a JSON backlog (`"id": "T1",`), or as a block
    map whose `id:` is not the first key. One match per id inside the top-level tasks, else that id is left alone."""
    lines = text.split('\n')
    region = _tasks_region(lines)
    if region is None:
        return text, []
    start, end, is_json = region
    added = []
    for tid, w in rest.items():
        q = re.escape(tid)
        if is_json:
            pat = re.compile(r'^(?P<ind>\s+)"id":\s*"' + q + r'",?\s*$')
        else:
            pat = re.compile(r'(?:^\s*-\s*\{\s*id:\s*["\']?' + q + r'["\']?\s*[,}])|(?:^(?P<ind>\s+)id:\s*["\']?' + q + r'["\']?\s*$)')
        hits = [k for k in range(start + 1, end) if pat.search(lines[k])]
        if len(hits) != 1:
            continue
        k = hits[0]
        m = pat.search(lines[k])
        if is_json:
            lines.insert(k, m.group('ind') + '"wbs_id": "' + w + '",')
            end += 1
        elif m.group('ind') is not None:
            lines.insert(k + 1, m.group('ind') + 'wbs_id: ' + w)
            end += 1
        else:
            lines[k] = re.sub(r'(\{\s*id:\s*["\']?' + q + r'["\']?)(\s*)([,}])', lambda mm: mm.group(1) + ', wbs_id: ' + w + mm.group(2) + mm.group(3), lines[k], count=1)
        added.append(tid)
    return '\n'.join(lines), added


def _writeback_block(text, task_wbs):
    lines = text.split('\n')
    start = next((k for k, l in enumerate(lines) if re.fullmatch(r'tasks:\s*', l)), None)
    if start is None:
        return text, []
    end = next((k for k in range(start + 1, len(lines)) if lines[k] and not lines[k][0].isspace() and not lines[k].startswith(('-', '#'))), len(lines))
    out, added = lines[:start + 1], []
    i = start + 1
    item_ind = None
    while i < end:
        line = lines[i]
        m = TASK_LINE.match(line)
        if m and item_ind is None:
            item_ind = m.group('ind')
        out.append(line)
        if m and m.group('ind') == item_ind and m.group('id') in task_wbs:
            ind = m.group('ind') + '  '
            j = i + 1
            block = []
            while j < end and (lines[j].startswith(ind) or not lines[j].strip()):
                block.append(lines[j]); j += 1
            if not any(re.match(re.escape(ind) + r'wbs_id:', b) for b in block):
                out.append(ind + 'wbs_id: ' + task_wbs[m.group('id')])
                added.append(m.group('id'))
        i += 1
    return '\n'.join(out + lines[end:]), added


def _only_wbs_added(before, after, added, task_wbs):
    """The parsed backlog differs only by the wbs_id of the added tasks."""
    try:
        b, a = yaml.safe_load(before), yaml.safe_load(after)
    except yaml.YAMLError:
        return False
    if not isinstance(b, dict) or not isinstance(a, dict) or set(a) != set(b):
        return False
    for k in b:
        if k != 'tasks' and a[k] != b[k]:
            return False
    bt, at = b.get('tasks') or [], a.get('tasks') or []
    if len(bt) != len(at):
        return False
    for x, y in zip(bt, at):
        if not isinstance(x, dict) or not isinstance(y, dict):   # a non-map item is compared as it is
            if x != y:
                return False
            continue
        y = dict(y)
        if isinstance(x, dict) and x.get('id') in added:
            if y.pop('wbs_id', None) != task_wbs[x['id']]:
                return False
        if x != y:
            return False
    return True


def _already_written(text, task_wbs):
    """True when every mapped top-level Task already carries its wbs_id (a re-run, nothing to add)."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return False
    tasks = {t.get('id'): t for t in (data.get('tasks') or []) if isinstance(t, dict)} if isinstance(data, dict) else {}
    return all(tid in tasks and tasks[tid].get('wbs_id') == w for tid, w in task_wbs.items())


def writeback_digest(planned):
    """digest of what a writeback would put in the backlogs. The owner approves this digest."""
    keep = [{'layer': _rel(e['layer']), 'added': {t: e['task_wbs'][t] for t in sorted(added)}, 'after_sha256': _sha(new.encode('utf-8'))} for e, _, new, added in planned]
    return _sha(json.dumps(sorted(keep, key=lambda x: x['layer']), ensure_ascii=False, sort_keys=True).encode())


def writeback(record_path, applied_record, apply_=False, approved_digest=None):
    """Active Layers of one apply run only: add wbs_id to backlog tasks. Skips a backlog with uncommitted changes
    (or when git cannot tell), and any backlog whose parsed content would change beyond the added wbs_id. Writing needs the
    digest of the planned list (approved_digest)."""
    import subprocess
    applied = json.loads(Path(applied_record).read_text())
    if applied.get('kind') != 'aipm_light_backfill_apply' or applied.get('rolled_back_at'):
        raise ValueError('not a live Backfill apply record (another kind, or rolled back)')
    planned, skipped = [], []
    for e in applied.get('layers') or []:
        if e['group'] != 'active' or not e.get('task_wbs'):
            continue
        try:
            ids = {r.get('id') for r in sheet_rows(light.contract(Path(e['layer']))[2]['wbs'], 'wbs') if isinstance(r, dict)}
        except Exception:
            ids = set()
        if not set(e['task_wbs'].values()) <= ids:   # never point at a WBS row that is not there now
            skipped.append({'scope_id': e['scope_id'], 'reason': 'wbs.yaml に書き戻す W の行が無い'}); continue
        bq = Path(e['layer']) / 'backlog.yaml'
        st = subprocess.run(['git', '-C', str(bq.parent), 'status', '--porcelain', '--', bq.name], capture_output=True, text=True)
        if st.returncode != 0 or st.stdout.strip():
            skipped.append({'scope_id': e['scope_id'], 'reason': 'git が失敗した' if st.returncode else '他の未 commit がある'}); continue
        before = bq.read_text(encoding='utf-8')
        new, added = writeback_text(before, e['task_wbs'])
        if not added:
            if e['task_wbs'] and not _already_written(before, e['task_wbs']):
                skipped.append({'scope_id': e['scope_id'], 'reason': 'backlog の Task の書き方（JSON・flow など）に書き足せない（手で確かめる）'})
            continue
        rest = {t: w for t, w in e['task_wbs'].items() if t not in added}
        if rest and not _already_written(before, rest):
            skipped.append({'scope_id': e['scope_id'], 'reason': '一部の Task に書き足せない（JSON・flow などの書き方。手で確かめる）'})
        if not _only_wbs_added(before, new, added, e['task_wbs']):
            skipped.append({'scope_id': e['scope_id'], 'reason': '書き足すと wbs_id 以外も変わる形（手で確かめる）'}); continue
        planned.append((e, bq, new, added))
    digest = writeback_digest(planned)
    if not apply_:
        return {'planned': [(e['scope_id'], added) for e, _, _, added in planned], 'skipped': skipped, 'digest': digest}
    if digest != approved_digest:
        raise ValueError('writeback --apply needs --digest of the planned list the owner approved (the digest now is ' + digest[:12] + '; run it without --apply first)')
    rec = _journal_start(record_path, 'aipm_light_backfill_writeback', digest, {'applied': str(applied_record), 'skipped': skipped})
    for e, bq, new, added in planned:
        _journal_write(record_path, rec, e['layer'], bq, new.encode('utf-8'))
        rec['layers'].append({'layer': e['layer'], 'scope_id': e['scope_id'], 'added': added})
        bulk_light._save(record_path, rec)
    return rec


# ---- schedule.actual from the backlog dates (computed, not guessed; written after approval) ----------
def _day(v):
    m = re.match(r'(\d{4}-\d{2}-\d{2})', str(v or '').strip().strip('\'"'))
    return m.group(1) if m else None


def actual_candidates(applied_record):
    """For each WBS row written by one apply run: the actual period from its source tasks in the backlog.
    start = the earliest started_at (or completed_at when a task has no start), end = the latest completed_at.
    A row gets no candidate when a source task is not completed or has no completed_at (reason given)."""
    applied = json.loads(Path(applied_record).read_text())
    if applied.get('kind') != 'aipm_light_backfill_apply' or applied.get('rolled_back_at'):
        raise ValueError('not a live Backfill apply record (another kind, or rolled back)')
    out = []
    for e in applied.get('layers') or []:
        L = Path(e['layer'])
        bl = _load_yaml(L / 'backlog.yaml') or {}
        tasks = {t.get('id'): t for t in (bl.get('tasks') or []) if isinstance(t, dict)}
        rows = sheet_rows(light.contract(L)[2]['wbs'], 'wbs')
        closed = local_only.why(L) is not None   # marked since the run: the row's text is not shown
        by_w = {}
        for tid, wid in (e.get('task_wbs') or {}).items():
            by_w.setdefault(wid, []).append(tid)
        for r in rows:
            src = by_w.get(r.get('id'), [])
            c = {'scope_id': e['scope_id'], 'layer': e['layer'], 'wbs_id': r.get('id'), 'deliverable': None if closed else r.get('deliverable'),
                 'tasks': src, 'actual': None, 'reason': None}
            if r.get('schedule', {}).get('actual') if isinstance(r.get('schedule'), dict) else False:
                c['reason'] = '既に実績がある（上書きしない）'
            elif not src:
                c['reason'] = '元の Task が無い'
            elif any(str(tasks.get(t, {}).get('status')).lower() != 'completed' for t in src):
                c['reason'] = '完了していない Task がある'
            else:
                ends = [_day(tasks[t].get('completed_at')) for t in src]
                starts = [_day(tasks[t].get('started_at')) or _day(tasks[t].get('completed_at')) for t in src]
                if not all(ends):
                    c['reason'] = 'completed_at の無い Task がある'
                else:
                    c['actual'] = {'start': min(starts), 'end': max(ends)}
            out.append(c)
    return out


def actual_digest(cands):
    keep = [{'layer': _rel(c['layer']), 'wbs_id': c['wbs_id'], 'actual': c['actual']} for c in cands if c['actual']]
    return _sha(json.dumps(sorted(keep, key=lambda x: (x['layer'], x['wbs_id'])), ensure_ascii=False, sort_keys=True).encode())


def write_actual(record_path, applied_record, approved_digest):
    """Write schedule.actual {start, end} into the WBS rows of the approved candidates. Journal + validate + rollback."""
    cands = actual_candidates(applied_record)
    digest = actual_digest(cands)
    if digest != approved_digest:
        raise ValueError('the candidates changed since they were approved (digest ' + digest[:12] + ')')
    rec = _journal_start(record_path, 'aipm_light_backfill_actual', digest, {'applied': str(applied_record)})
    by_layer = {}
    for c in cands:
        if c['actual']:
            by_layer.setdefault(c['layer'], {})[c['wbs_id']] = c['actual']
    for layer, acts in by_layer.items():
        L = Path(layer)
        wq = light.contract(L)[2]['wbs']
        rows = sheet_rows(wq, 'wbs')
        for r in rows:
            if r.get('id') in acts:
                sch = r.get('schedule') if isinstance(r.get('schedule'), dict) else {}
                sch['actual'] = dict(acts[r['id']])
                r['schedule'] = sch
        mark = len(rec['files'])
        _journal_write(record_path, rec, L, wq, yaml.safe_dump({'wbs': rows}, allow_unicode=True, sort_keys=False).encode())
        v = light.validate(L)
        if not v['pass']:
            _undo_files(rec['files'][mark:])
            rec['stopped'] = {'layer': layer, 'error': 'validate failed: ' + json.dumps(v['errors'][:2], ensure_ascii=False)}
            bulk_light._save(record_path, rec)
            break
        rec['layers'].append({'layer': layer, 'rows': sorted(acts)})
        bulk_light._save(record_path, rec)
    return rec


def costs_path(home):
    return package.safe_path(Path(home).absolute(), LAYER_DIR + '/costs.jsonl')


def record_cost(scope_id, model, tokens, duration_ms, tool_uses=None, *, path):
    """One Subagent run per line: which Layer, which model, tokens and time as reported by the harness.
    Holds no Layer content (scope_id and numbers only)."""
    if not isinstance(tokens, int) or tokens < 0 or not isinstance(duration_ms, int) or duration_ms < 0:
        raise ValueError('tokens and duration_ms must be non-negative integers')
    if not isinstance(model, str) or not CHEAP_MODELS.search(model):
        raise ValueError('model must be the cheap Subagent model (sonnet / haiku)')
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    line = {'at': datetime.now(timezone.utc).isoformat(), 'scope_id': scope_id, 'model': model, 'tokens': tokens,
            'duration_ms': duration_ms, 'tool_uses': tool_uses}
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(line, ensure_ascii=False) + '\n')
    return line


def cost_summary(path):
    rows = [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()] if Path(path).is_file() else []
    n = len(rows)
    return {'runs': n, 'tokens': sum(r['tokens'] for r in rows), 'duration_ms': sum(r['duration_ms'] for r in rows),
            'tokens_per_layer': (sum(r['tokens'] for r in rows) // n) if n else None,
            'models': sorted({r['model'] for r in rows})}


def plan_report(rows):
    out = ['| scope_id | 区分 | 私的機密 | WBS（受け入れの候補） | TODO（done） | 補正 | 問題 |', '|---|---|---|---|---|---|---|']
    for r in sorted(rows, key=lambda r: str(r['layer'])):
        if r['action'] == 'write':
            out.append('| %s | %s | %s | %d（%d） | %d（%d） | %d |  |' % (r['scope_id'], r['group'], r['privacy'], len(r['wbs']),
                       sum(w['status'] == 'pending_acceptance' for w in r['wbs']), len(r['todo']), sum(t['status'] == 'done' for t in r['todo']),
                       len(r.get('corrections') or [])))
        else:
            out.append('| %s | %s | %s | - | - | - | %s |' % (r['scope_id'], r['action'], r['privacy'], '; '.join(r['problems'])[:200]))
    return '\n'.join(out) + '\n\n- plan digest: `' + plan_digest(rows) + '`\n'


NEEDS = {   # action: the options it cannot run without (another tuple: what --apply adds)
    'targets': (('home',), ()), 'plan': (('home',), ()), 'apply': (('home', 'record', 'digest'), ()),
    'packet': (('layer',), ()), 'check-draft': (('layer',), ()), 'rollback': (('record',), ()),
    'accept': (('receipt', 'applied'), ('record',)), 'writeback': (('applied',), ('record', 'digest')),
    'actual': (('applied',), ()), 'write-actual': (('record', 'applied', 'digest'), ()),
    'cost': (('home', 'scope_id', 'model', 'tokens', 'duration_ms'), ()), 'cost-summary': (('home',), ())}


def main(argv=None):
    """Every wrong call and every refusal is one JSON line and exit code 2, not a traceback."""
    try:
        return _main(argv)
    except local_only.Held as ex:
        print(json.dumps({'route': 'held', 'pass': False, 'error': str(ex)}, ensure_ascii=False)); return 2
    except (ValueError, KeyError, TypeError, AttributeError, OSError, yaml.YAMLError) as ex:
        print(json.dumps({'pass': False, 'error': str(ex) if type(ex) is ValueError else type(ex).__name__ + ': ' + str(ex)}, ensure_ascii=False)); return 2


def _main(argv=None):
    p = argparse.ArgumentParser(description='AIPM ライトモードのシートの Backfill。書くのは --apply のときだけ')
    p.add_argument('action', choices=['targets', 'packet', 'check-draft', 'plan', 'apply', 'rollback', 'accept', 'writeback', 'cost', 'cost-summary', 'actual', 'write-actual'])
    p.add_argument('--home', help='一括適用の記録（Context/aipm_light_bulk_run*.json）を持つ Layer（targets・plan・apply・cost・cost-summary で要る）')
    p.add_argument('--report', help='targets / plan: Markdown の書き先')
    p.add_argument('--json', help='targets: 一覧の JSON の書き先（試行の10件を含む）')
    p.add_argument('--layer', help='packet / check-draft: 対象の Layer。accept: --rows の行がある Layer')
    p.add_argument('--rows', help='accept: 受け入れる WBS の行（カンマ区切り。例 W2,W7）。--layer と本人の記録（decision: accept_named_rows）が要る')
    p.add_argument('--allow-sensitive', action='store_true', help='packet・check-draft: 私的・機密の候補を読む。plan / apply: --only で名指しした分だけ読む（本人が選んだときだけ）')
    p.add_argument('--only', help='plan / apply: この scope_id だけ（カンマ区切り。試行の10件など）')
    p.add_argument('--exclude', help='plan / apply: 本人が外した scope_id の一覧のファイル')
    p.add_argument('--record', help='apply / rollback / accept / writeback: run の記録（journal）')
    p.add_argument('--digest', help='apply: 本人が承認した plan の digest。writeback --apply・write-actual: --apply なし・actual が返した digest')
    p.add_argument('--applied', help='accept / writeback: Backfill の apply の run の記録')
    p.add_argument('--receipt', help='accept: 本人の受け入れの記録（YAML。一括、または --rows の行の指名）')
    p.add_argument('--model'); p.add_argument('--tokens', type=int); p.add_argument('--duration-ms', type=int); p.add_argument('--scope-id')
    p.add_argument('--apply', action='store_true', help='rollback / accept / writeback で実際に書く（apply と writeback は --digest も要る）')
    a = p.parse_args(argv)
    always, writing = NEEDS[a.action]
    named = a.action == 'accept' and (a.rows is not None or a.layer is not None)   # accept of named rows checks its own set below
    lack = [] if named else ['--' + k.replace('_', '-') for k in always + (writing if a.apply else ()) if getattr(a, k) in (None, '')]
    if lack:
        print(json.dumps({'pass': False, 'error': a.action + ' needs ' + ', '.join(lack) + (' (--home: the Layer that keeps the bulk-apply records)' if '--home' in lack else '')}, ensure_ascii=False)); return 2
    only = set(a.only.split(',')) if a.only else None
    exclude = read_exclusions(a.exclude)
    allowed = only if a.allow_sensitive and only else ()   # only the named Layers: no blanket allow for a whole run
    if a.action == 'targets':
        rows = targets(a.home)
        pilot = pick_pilot(rows)
        if a.report:
            Path(a.report).write_text(targets_report(rows, pilot))
        if a.json:
            Path(a.json).write_text(json.dumps({'digest': targets_digest(rows), 'pilot': [r['scope_id'] for r in pilot]}, ensure_ascii=False, indent=2))
        counts = {}
        for r in rows:
            counts[r['action']] = counts.get(r['action'], 0) + 1
        print(json.dumps({'writes': False, 'counts': counts, 'pilot': [r['scope_id'] for r in pilot], 'digest': targets_digest(rows)}, ensure_ascii=False))
        return 0
    if a.action == 'packet':
        q = write_packet(a.layer, a.allow_sensitive)
        print(json.dumps({'packet': str(q), 'draft': str(draft_path(a.layer))}, ensure_ascii=False))
        return 0
    if a.action == 'check-draft':
        pkt = packet(a.layer, a.allow_sensitive)   # first: a held Layer stops here, before its draft is read
        probs = check_draft(package.load(draft_path(a.layer)), pkt)
        print(json.dumps({'pass': not probs, 'problems': probs}, ensure_ascii=False, indent=2))
        return 0 if not probs else 1
    if a.action == 'cost':
        print(json.dumps(record_cost(a.scope_id, a.model, a.tokens, a.duration_ms, path=costs_path(a.home)), ensure_ascii=False)); return 0
    if a.action == 'cost-summary':
        print(json.dumps(cost_summary(costs_path(a.home)), ensure_ascii=False)); return 0
    if a.action == 'actual':
        cands = actual_candidates(a.applied)
        if a.report:
            lines = ['| scope_id | WBS | 成果物 | 元の Task | 実績の期間（候補） | 候補にならない理由 |', '|---|---|---|---|---|---|']
            for c in cands:
                per = (c['actual']['start'] + ' 〜 ' + c['actual']['end']) if c['actual'] else '-'
                lines.append('| %s | %s | %s | %s | %s | %s |' % (c['scope_id'], c['wbs_id'], str(c['deliverable'])[:50], ','.join(c['tasks']), per, c['reason'] or ''))
            Path(a.report).write_text('\n'.join(lines) + '\n\n- actual digest: `' + actual_digest(cands) + '`\n')
        print(json.dumps({'writes': False, 'candidates': sum(1 for c in cands if c['actual']), 'no_candidate': sum(1 for c in cands if not c['actual']),
                          'digest': actual_digest(cands)}, ensure_ascii=False))
        return 0
    if a.action == 'write-actual':
        rec = write_actual(a.record, a.applied, a.digest)
        print(json.dumps({'layers': len(rec['layers']), 'stopped': rec.get('stopped')}, ensure_ascii=False)); return 0 if not rec.get('stopped') else 1
    if a.action == 'plan':
        rows = plan(a.home, only, exclude, allowed)
        if a.report:
            Path(a.report).write_text(plan_report(rows))
        counts = {}
        for r in rows:
            counts[r['action']] = counts.get(r['action'], 0) + 1
        print(json.dumps({'writes': False, 'counts': counts, 'digest': plan_digest(rows)}, ensure_ascii=False))
        return 0
    if a.action == 'apply':
        try:
            rec = apply(a.record, a.digest, plan(a.home, only, exclude, allowed))
        except ValueError as ex:
            print(json.dumps({'error': str(ex)}, ensure_ascii=False)); return 2
        print(json.dumps({'layers': len(rec['layers']), 'stopped': rec.get('stopped')}, ensure_ascii=False)); return 0 if not rec.get('stopped') else 1
    if a.action == 'rollback':
        print(json.dumps(rollback(a.record, a.apply), ensure_ascii=False)); return 0
    if a.action == 'accept' and (a.rows is not None or a.layer is not None):
        if not (a.rows and a.layer and a.receipt) or a.applied or (a.apply and not a.record):
            print(json.dumps({'error': 'accept with names needs --layer, --rows and --receipt (--record with --apply), and no --applied'}, ensure_ascii=False)); return 2
        try:
            out = accept_rows(a.record, a.receipt, a.layer, [x.strip() for x in a.rows.split(',') if x.strip()], a.apply)
        except (ValueError, OSError, yaml.YAMLError) as ex:
            print(json.dumps({'error': str(ex)}, ensure_ascii=False)); return 2
        print(json.dumps(out if 'planned' in out else {'layers': len(out['layers']), 'rows': 0 if out.get('stopped') else len(out['rows']), 'stopped': out.get('stopped')}, ensure_ascii=False))
        return 1 if out.get('stopped') else 0
    if a.action == 'accept':
        out = accept(a.record, a.receipt, a.applied, a.apply)
        print(json.dumps(out if 'planned' in out else {'layers': len(out['layers']), 'stopped': out.get('stopped')}, ensure_ascii=False)); return 0
    if a.action == 'writeback':
        out = writeback(a.record, a.applied, a.apply, a.digest)
        print(json.dumps(out if 'planned' in out else {'layers': len(out['layers'])}, ensure_ascii=False)); return 0


if __name__ == '__main__':
    raise SystemExit(main())
