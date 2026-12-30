"""The MVP sheet of an AIPM box (registers contract v8).

mvps.yaml holds the prototypes (MVPs) built to check the hypotheses, one row each: its name, what it is (summary), its
status, the build order, the hypotheses it tests (hypothesis_ids), and what it shows and does not show. Two top-level
lists sit beside the rows: hypothesis_notes (what the MVPs together show about one hypothesis) and untested_hypotheses
(the hypotheses the owner chose not to test with an MVP).

coverage(...)  -> the cross-check of MVPs, hypotheses and the question sheet (never stored; one place for validate and the ops)
check(...)     -> the row checks of validate (errors) and the cross-check as warnings
"""
import re
from pathlib import Path
import yaml
import questions as _questions

CONFIRMATIONS = 'Context/mvp_confirmations.yaml'   # the owner's answers behind untested_hypotheses (and import records)
JUDGED = _questions.JUDGED                         # settled hypotheses are not reported as lacking an MVP or a check
DROPPED = 'dropped'                                # a dropped MVP does not count as testing
QUESTION_STATES = ('ok', 'none', 'unreadable')     # the question sheet: read / the box has none / there but not readable


def _rows(data, key):
    rows = data.get(key) if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _hyp_ids(row):
    v = row.get('hypothesis_ids')
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _filled(v):
    return isinstance(v, str) and bool(v.strip())


def question_sheet(q):
    """(state, data) of the question sheet at path q, for coverage. q None: the box has no question sheet.
    A file that is missing, not YAML, or without a questions list is 'unreadable' (its own check reports the error)."""
    if q is None:
        return 'none', None
    try:
        data = yaml.safe_load(Path(q).read_text(encoding='utf-8')) if Path(q).is_file() else None
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get('questions'), list):
        return 'unreadable', None
    return 'ok', data


def coverage(hypotheses, data, question_data=None, question_state='ok'):
    """The cross-check. hypotheses: the rows of hypotheses.yaml; data: the loaded mvps.yaml;
    question_data: the loaded questions.yaml (used when question_state is 'ok').
    question_state 'none': the box has no question sheet (no question counts; untested_hypotheses alone decides).
    question_state 'unreadable': counted as a sheet with no question and no uncovered hypothesis (nothing is 'decided').
    The question side is counted by questions.coverage (one rule for what a live question is)."""
    if question_state not in QUESTION_STATES:
        raise ValueError('question_state must be one of ' + ', '.join(QUESTION_STATES))
    rows = [r for r in _rows(data, 'mvps') if isinstance(r.get('id'), str)]
    live = [r for r in rows if r.get('status') != DROPPED]
    tested = {}
    for r in live:
        for h in dict.fromkeys(_hyp_ids(r)):
            tested.setdefault(h, []).append(r['id'])
    untested = list(dict.fromkeys(u['hypothesis_id'] for u in _rows(data, 'untested_hypotheses') if isinstance(u.get('hypothesis_id'), str)))
    hyps = [h for h in hypotheses or [] if isinstance(h, dict) and isinstance(h.get('id'), str)]
    qcov = _questions.coverage(hyps, question_data if question_state == 'ok' else {'questions': []})
    asked, not_asked = qcov['questions_by_hypothesis'], set(qcov['hypotheses_skipped'])
    open_ = [h['id'] for h in hyps if h.get('status') not in JUDGED]
    bare = [h for h in open_ if h not in tested and not asked.get(h)]   # neither a live MVP nor a live question
    decided = [h for h in bare if h in untested and (question_state == 'none' or (question_state == 'ok' and h in not_asked))]
    return {
        'unlinked_mvps': [r['id'] for r in live if not _hyp_ids(r)],
        'hypotheses_without_mvp': [h for h in open_ if h not in tested and h not in untested],
        'hypotheses_unchecked': [h for h in bare if h not in decided],
        'hypotheses_decided_unchecked': decided,
        'conflicts': [{'hypothesis_id': h, 'mvps': tested[h]} for h in untested if h in tested],
        'by_hypothesis': {h['id']: {'mvps': tested.get(h['id'], []), 'questions': asked.get(h['id'], []), 'untested': h['id'] in untested} for h in hyps},
        'hypotheses_per_mvp': {r['id']: len(dict.fromkeys(_hyp_ids(r))) for r in live},
        'question_sheet': question_state,
    }


def confirmed_hypotheses(layer):
    """Hypothesis ids whose latest record in the Layer's confirmations file is not a withdrawal (remove: true);
    None without a Layer. One record names its hypothesis as row: H4 or rows: [H4]; later records win."""
    if layer is None:
        return None
    q = Path(layer) / CONFIRMATIONS
    if not q.is_file() or q.is_symlink():
        return set()
    try:
        data = yaml.safe_load(q.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return set()
    out = set()
    for c in _rows(data, 'confirmations'):
        for v in [c.get('row')] + (c['rows'] if isinstance(c.get('rows'), list) else []):
            if isinstance(v, str):
                (out.discard if c.get('remove') is True else out.add)(v)
    return out


def check(spec, safe, err, warn=None, hypotheses=None, layer=None, question=('none', None)):
    """validate: the MVP sheet of a contract that has one (v8 on). hypotheses: the rows of hypotheses.yaml, or None when
    that file could not be read (reference checks and the hypothesis warnings are then skipped; its own check reports
    it). question: (state, data) of the box's question sheet, as question_sheet() returns it."""
    path = spec['path']
    q = safe(path)
    if q is None:
        return
    if not q.is_file():
        err('E_REGISTERS', path, 'registers file missing')
        return
    try:
        data = yaml.safe_load(q.read_text(encoding='utf-8'))
    except Exception as ex:
        err('E_REGISTERS', path, 'invalid YAML: ' + str(ex))
        return
    key = spec['list_key']
    if not isinstance(data, dict) or not isinstance(data.get(key), list):
        err('E_REGISTERS', path, 'top-level ' + key + ' must be a list')
        return
    extra_top = [k for k in data if k not in spec['top_required'] and k not in spec.get('top_optional', [])]
    if extra_top:
        err('E_REGISTERS', path, 'unknown top-level key: ' + ','.join(map(str, extra_top)))
    known = None if hypotheses is None else {h['id'] for h in hypotheses if isinstance(h, dict) and isinstance(h.get('id'), str)}
    allowed = set(spec['required']) | set(spec['optional'])
    seen = set()
    for n, r in enumerate(data[key], 1):
        if not isinstance(r, dict):
            err('E_REGISTERS', path + '#' + str(n), 'each row must be a map')
            continue
        rid = r.get('id')
        if not isinstance(rid, str) or not re.fullmatch(spec['id_pattern'], rid):
            err('E_REGISTERS', path + '#' + str(n), 'id must look like MV1')
            continue
        rl = path + '#' + rid
        if rid in seen:
            err('E_REGISTERS', rl, 'duplicate id')
        seen.add(rid)
        for k in spec['required']:
            if r.get(k) is None or (isinstance(r[k], str) and not r[k].strip()):
                err('E_REGISTERS', rl, 'missing required key: ' + k)
        extra = [k for k in r if k not in allowed]
        if extra:
            err('E_REGISTERS', rl, 'unknown key: ' + ','.join(map(str, extra)))
        if r.get('status') is not None and (not isinstance(r['status'], str) or r['status'] not in spec['status']):
            err('E_REGISTERS', rl, 'status must be one of ' + ', '.join(spec['status']))
        if r.get('order') is not None and (type(r['order']) is not int or r['order'] < 1):   # type(): YAML true / false are not numbers here
            err('E_REGISTERS', rl, 'order must be a whole number of 1 or more')
        for k in spec.get('text_fields', []):
            if r.get(k) is not None and not isinstance(r[k], str):
                err('E_REGISTERS', rl, k + ' must be a string')
        for k in spec.get('list_fields', []):
            v = r.get(k)
            if v is not None and (not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v)):
                err('E_REGISTERS', rl, k + ' must be a list of strings')
        if known is not None:
            for h in dict.fromkeys(_hyp_ids(r)):
                if h not in known:
                    err('E_REGISTERS', rl, 'hypothesis_ids points to unknown hypothesis ' + h)
    for top, sub in (('hypothesis_notes', spec['hypothesis_notes']), ('untested_hypotheses', spec['untested'])):
        items = data.get(top)
        if items is None:
            continue
        if not isinstance(items, list):
            err('E_REGISTERS', path, top + ' must be a list')
            continue
        need, may = sub['required'], sub.get('optional', [])
        dup = set()
        for n, u in enumerate(items, 1):
            ul = path + '#' + top + '[' + str(n) + ']'
            if not isinstance(u, dict) or set(u) - set(need) - set(may) or any(not _filled(u.get(k)) for k in need) or any(u.get(k) is not None and not isinstance(u[k], str) for k in may):
                err('E_REGISTERS', ul, 'each entry takes ' + ' and '.join(need) + ' (non-empty strings)' + (' and may take ' + ', '.join(may) + ' (strings)' if may else ' and nothing else'))
                continue
            h = u['hypothesis_id']
            if h in dup:
                err('E_REGISTERS', ul, 'duplicate hypothesis_id ' + h)
            dup.add(h)
            if known is not None and h not in known:
                err('E_REGISTERS', ul, 'hypothesis_id points to unknown hypothesis ' + h)
    if warn is None:
        return
    rows = _rows(data, key)
    state, qdata = question
    cov = coverage(hypotheses or [], data, qdata, state)
    if any(isinstance(r.get('id'), str) for r in rows):   # the cross-check speaks once the sheet has a row (a dropped one too)
        for rid in cov['unlinked_mvps']:
            warn('W_REGISTERS', path + '#' + rid, 'MVP tests no hypothesis')
        if hypotheses is not None:
            tail = {'ok': '', 'none': ' (the box has no question sheet)', 'unreadable': ' (the question sheet could not be read)'}[state]
            for h in cov['hypotheses_unchecked']:
                warn('W_REGISTERS', path, 'hypothesis ' + h + ' is checked by no MVP and no question' + tail)
        for c in cov['conflicts']:
            warn('W_REGISTERS', path, 'hypothesis ' + c['hypothesis_id'] + ' is in untested_hypotheses but is tested by ' + ', '.join(c['mvps']))
    recorded = confirmed_hypotheses(layer)
    if recorded is not None:   # only for the box in its Layer: the confirmations live in the Layer's Context/
        for u in _rows(data, 'untested_hypotheses'):
            h = u.get('hypothesis_id')
            if isinstance(h, str) and h not in recorded:
                warn('W_REGISTERS', path, 'untested_hypotheses ' + h + ' has no confirmation record in ' + CONFIRMATIONS)


# ---- placing the sheet in an existing box, and taking in a hand-made map of MVPs and hypotheses ----
HAND_TOP = ('version', 'updated')   # kept in the record (imported_from), not in the sheet
HAND_ROW = ('id', 'name', 'state')
HAND_MAP = ('hypothesis', 'short', 'tests', 'shows', 'not_shows')
HAND_NOT = ('hypothesis', 'note')
_clean = _questions._clean


def box_question_sheet(layer, own_files, safe):
    """(state, data) of the question sheet of the box of this Layer, for coverage: the one in the box's own registers
    contract (own_files: its files; safe: the path resolver of the box), or the one placed beside the registers.
    'none' when the box has neither; a record or a file that cannot be read is 'unreadable'."""
    if 'questions' in own_files:
        q = safe(own_files['questions']['path'])
        return ('unreadable', None) if q is None else question_sheet(q)
    if layer is None:
        return 'none', None
    import side_sheet
    try:
        side = side_sheet.read(layer, sheet='questions')
    except (ValueError, OSError, yaml.YAMLError):
        return 'unreadable', None
    return ('none', None) if side is None else question_sheet(side['path'])


def convert(data, status_map=None, spec=None):
    """A hand-made map (mvps with state, map, not_mapped) or a standard sheet (mvps with status) -> (sheet, report).
    Never guesses: a state outside the vocabulary must be named in status_map, or ValueError lists the values.
    report: form, renumbered [{from, to}], unmapped_row_keys, unmapped_top_keys, short [{hypothesis_id, short}],
    top (the hand-made version / updated)."""
    status_map = status_map or {}
    vocab = list(spec['status']) if spec else ['idea', 'planned', 'building', 'built', 'tested', DROPPED]
    if not isinstance(data, dict) or not isinstance(data.get('mvps'), list):
        raise ValueError('the source must be a YAML map with mvps: as a list at the top (nothing written)')
    rows_in = data['mvps']
    if any(not isinstance(r, dict) for r in rows_in):
        raise ValueError('each row of mvps must be a map (nothing written)')
    hand = any('state' in r for r in rows_in) or 'map' in data or 'not_mapped' in data
    if not hand:   # the standard form: every key is copied as it is (a box put back after it was rebuilt)
        return {k: v for k, v in data.items()}, {'form': 'standard', 'renumbered': [], 'unmapped_row_keys': [], 'unmapped_top_keys': [], 'short': [], 'top': {}}
    if any('status' in r for r in rows_in) or 'hypothesis_notes' in data or 'untested_hypotheses' in data:
        raise ValueError('the source mixes the hand-made form (state / map / not_mapped) and the standard form (status / hypothesis_notes / untested_hypotheses); keep one (nothing written)')
    by_text = {str(_clean(k)): v for k, v in status_map.items()}   # compared after blanks at the ends are dropped, on both sides
    wrong = sorted({str(v) for v in status_map.values() if v not in vocab})
    if wrong:
        raise ValueError('status_map must map to ' + ' / '.join(vocab) + ' (got ' + ', '.join(wrong) + ') (nothing written)')
    if any(isinstance(r.get('state'), (list, dict)) for r in rows_in):
        raise ValueError('state must be one value per row, not a list or a map (nothing written)')
    states = [None if _clean(r.get('state')) is None else str(_clean(r.get('state'))) for r in rows_in]
    bad = sorted({s for s in states if s is not None and s not in vocab and s not in by_text})
    if bad:
        raise ValueError('state has values outside ' + ' / '.join(vocab) + ' with no entry in status_map: ' + ', '.join(bad) + ' (nothing written)')
    if any(s is None for s in states):
        raise ValueError('state is empty in ' + str(sum(1 for s in states if s is None)) + ' row(s) of mvps; write the state in the source first (nothing written)')
    tidy = lambda i: i.strip() if isinstance(i, str) else i   # blanks at the ends of an id do not make it another id
    old_ids = [tidy(r.get('id')) for r in rows_in]
    named = [str(i) for i in old_ids if i is not None]
    if len(named) != len(set(named)):
        raise ValueError('mvps has the same id more than once; the tests of map could not be told apart (nothing written)')
    used = [int(str(i)[2:]) for i in old_ids if isinstance(i, str) and re.fullmatch(r'MV\d+', i)]
    nxt = max(used, default=0) + 1
    rows, renumbered, unmapped, new_id = [], [], set(), {}
    for r, state in zip(rows_in, states):
        rid = tidy(r.get('id'))
        out = {}
        if isinstance(rid, str) and re.fullmatch(r'MV\d+', rid):
            out['id'] = rid
        else:   # another form of id: the next free number, the old id kept in note
            out['id'] = 'MV' + str(nxt)
            nxt += 1
            if rid is not None:
                renumbered.append({'from': str(rid), 'to': out['id']})
        if rid is not None:
            new_id[str(rid)] = out['id']
        name = _clean(r.get('name'))
        if name is not None:
            out['name'] = name
        out['status'] = state if state in vocab else by_text[state]
        if rid is not None and str(rid) != out['id']:
            out['note'] = '元の番号: ' + str(rid)
        unmapped.update(str(k) for k in r if k not in HAND_ROW)
        rows.append(out)
    by_id = {r['id']: r for r in rows}
    sheet = {'mvps': rows}
    notes, short, seen = [], [], set()
    hmap = data.get('map')
    if hmap is not None:
        if not isinstance(hmap, list) or any(not isinstance(u, dict) for u in hmap):
            raise ValueError('map must be a list of maps (nothing written)')
        for u in hmap:
            h = _clean(u.get('hypothesis'))
            if not isinstance(h, str):
                raise ValueError('every entry of map needs hypothesis (a hypothesis id) (nothing written)')
            if h in seen:
                raise ValueError('map has ' + h + ' more than once (nothing written)')
            seen.add(h)
            tests = u.get('tests')
            if tests is not None and (not isinstance(tests, list) or any(not isinstance(t, (str, int)) or isinstance(t, bool) for t in tests)):
                raise ValueError('tests of ' + h + ' must be a list of MVP ids (nothing written)')
            for t in [tidy(t) for t in tests or []]:
                if str(t) not in new_id:
                    raise ValueError('tests of ' + h + ' names ' + str(t) + ', which is not in mvps (nothing written)')
                ids = by_id[new_id[str(t)]].setdefault('hypothesis_ids', [])
                if h not in ids:
                    ids.append(h)
            entry = {'hypothesis_id': h}
            for k in ('shows', 'not_shows'):
                v = _clean(u.get(k))
                if v is not None:
                    if not isinstance(v, str):
                        raise ValueError(k + ' of ' + h + ' must be text (nothing written)')
                    entry[k] = v
            if len(entry) > 1:
                notes.append(entry)
            if _clean(u.get('short')) is not None:
                short.append({'hypothesis_id': h, 'short': _clean(u.get('short'))})
            unmapped.update('map.' + str(k) for k in u if k not in HAND_MAP)
    if notes:
        sheet['hypothesis_notes'] = notes
    nm = data.get('not_mapped')
    if nm is not None:
        if not isinstance(nm, list) or any(not isinstance(u, dict) for u in nm):
            raise ValueError('not_mapped must be a list of maps (nothing written)')
        unmapped.update('not_mapped.' + str(k) for u in nm for k in u if k not in HAND_NOT)
        if nm:
            sheet['untested_hypotheses'] = [{'hypothesis_id': _clean(u.get('hypothesis')), 'note': _clean(u.get('note'))} for u in nm]
    for r in rows:   # the contract's order of the fields
        if 'hypothesis_ids' in r and 'note' in r:
            r['note'] = r.pop('note')
    top = {k: _clean(data[k]) for k in HAND_TOP if k in data}
    other_top = sorted(str(k) for k in data if k not in ('mvps', 'map', 'not_mapped') + HAND_TOP)
    return sheet, {'form': 'hand_made', 'renumbered': renumbered, 'unmapped_row_keys': sorted(unmapped), 'unmapped_top_keys': other_top, 'short': short, 'top': top, 'map_hypotheses': sorted(seen)}


def _sheet_problems(spec, sheet, hypotheses):
    """The errors check() would report for this sheet, without writing it into the box."""
    import tempfile
    errs = []
    with tempfile.TemporaryDirectory() as tmp:
        q = Path(tmp) / 'mvps.yaml'
        q.write_text(yaml.safe_dump(sheet, allow_unicode=True, sort_keys=False), encoding='utf-8')
        check(dict(spec, path='mvps.yaml'), lambda rel: Path(tmp) / rel, lambda code, path, msg: errs.append(path + ' ' + msg), None, hypotheses, None)
    return errs


def add(layer, *, input_rel=None, apply=False):
    """package.py add-mvps: give an existing AIPM box the MVP sheet. Dry run unless apply.
    A box whose registers contract has no MVP sheet (v7 and older) gets it beside the registers (side_sheet: the box's
    contract, manifest and saved versions are not touched). input_rel: a YAML in the Layer
    ({source: <path in the Layer>, status_map: {...}, confirmed_untested: [H4]}) naming a hand-made map or a standard
    sheet to take in; the source file is left where it is. A box whose contract has the sheet takes content in only
    while its sheet is still empty. confirmed_untested: the untested hypotheses the owner said are the owner's own
    decision; only those get an import record in the Layer's confirmations."""
    import side_sheet
    from datetime import datetime
    from package import load, safe_path, sha
    box = side_sheet._box(layer)
    if box is None:
        raise ValueError('not an AIPM box with the registers (aipm.registers: true). AIPM ライトモードの箱には試作のシートを置かない（仮説のシートが無い）(nothing written)')
    layer, c, root, own = box
    content, report, extra, src_rel, confirmed = None, None, None, None, []
    try:
        hd = load(safe_path(root, own['files']['hypotheses']['path']))
    except Exception:
        hd = None
    hyps = hd.get('hypotheses') if isinstance(hd, dict) and isinstance(hd.get('hypotheses'), list) else None
    in_contract = 'mvps' in own['files']
    q_conf = safe_path(layer, CONFIRMATIONS)   # read before anything is written: a broken file stops the import, not half of it
    try:
        conf = load(q_conf) if q_conf.is_file() else {'confirmations': []}
    except Exception as ex:
        raise ValueError(CONFIRMATIONS + ' を読めません（' + type(ex).__name__ + '）。直してから呼ぶ (nothing written)')
    if not isinstance(conf, dict) or not isinstance(conf.get('confirmations'), list):
        raise ValueError(CONFIRMATIONS + ' の形が違います（confirmations: の下に記録のリストが要る）。直してから呼ぶ (nothing written)')
    spec = own['files']['mvps'] if in_contract else side_sheet._bound(c, None, 'mvps')[1]
    if input_rel is not None:
        inp = load(safe_path(layer, input_rel))
        if (not isinstance(inp, dict) or set(inp) - {'source', 'status_map', 'confirmed_untested'} or not isinstance(inp.get('source'), str)
                or not isinstance(inp.get('status_map') or {}, dict) or not isinstance(inp.get('confirmed_untested') or [], list)
                or any(not isinstance(h, str) for h in inp.get('confirmed_untested') or [])):
            raise ValueError('the input takes source (a path in the Layer), an optional status_map (a map) and an optional confirmed_untested (a list of hypothesis ids) only (nothing written)')
        src_rel = inp['source']
        src = safe_path(layer, src_rel)
        if not src.is_file() or src.is_symlink():
            raise ValueError('source is not a file in this Layer: ' + src_rel + ' (nothing written)')
        if src.resolve() == safe_path(root, spec['path']).resolve():
            raise ValueError('source is the MVP sheet of this box itself (nothing written)')
        content, report = convert(load(src), inp.get('status_map'), spec)
        if hyps is None:
            raise ValueError('仮説のシートを読めないので、取り込む対応を確かめられません。validate の結果を見て直してから呼ぶ (nothing written)')
        known = {h['id'] for h in hyps if isinstance(h, dict) and isinstance(h.get('id'), str)}
        strangers = [h for h in report.get('map_hypotheses', []) if h not in known]   # an entry of map with no tests and no notes puts nothing into the sheet: checked here
        if strangers:
            raise ValueError('map names ' + ', '.join(strangers) + ', which is not a hypothesis of this box (nothing written)')
        problems = _sheet_problems(spec, content, hyps)
        if problems:
            raise ValueError('the converted sheet does not pass the checks: ' + '; '.join(problems[:8]) + (' …' if len(problems) > 8 else '') + ' (nothing written)')
        confirmed = list(dict.fromkeys(inp.get('confirmed_untested') or []))
        untested_ids = [u['hypothesis_id'] for u in content.get('untested_hypotheses') or []]
        stray = [h for h in confirmed if h not in untested_ids]
        if stray:
            raise ValueError('confirmed_untested names ' + ', '.join(stray) + ', which the source does not list as untested (nothing written)')
        extra = {'imported_from': {'path': src_rel, 'sha256': sha(src), 'form': report['form'], **report['top']}}
    if in_contract:
        target = safe_path(root, spec['path'])
        out = {'route': 'aipm', 'pass': True, 'scope_id': c.get('scope_id'), 'box_registers_contract_version': c['registers_contract_version'], 'beside': False}
        if content is None:
            return {**out, 'changed': False, 'reason': 'the box\'s registers contract already has the MVP sheet'}
        import register_edits
        if register_edits.unreadable(layer):
            raise ValueError(register_edits.unreadable(layer) + '。直してから呼ぶ (nothing written)')
        if register_edits.saved_versionable(layer):
            raise ValueError('保存済みの箱の契約にある試作のシートには取り込めない（一覧の追記 redit は試作のシートにまだ対応していない）(nothing written)')
        if not target.is_file() or load(target) != {'mvps': []}:
            raise ValueError(str(target.relative_to(layer)) + ' already has rows (or is missing); content is taken in only into an empty sheet (nothing written)')
        rel_show = str(target.relative_to(layer))
        if apply:
            target.write_text(yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding='utf-8')
        res = {**out, 'changed': bool(apply), ('written' if apply else 'planned'): [rel_show]}
    else:
        res = side_sheet.add(layer, apply=apply, sheet='mvps', content=content, record_extra=extra)
    if content is not None:
        rows = [r for r in content.get('mvps', []) if isinstance(r, dict)]
        untested = [u for u in content.get('untested_hypotheses') or [] if isinstance(u, dict)]
        state, qdata = box_question_sheet(layer, own['files'], lambda rel: safe_path(root, rel))
        cov = coverage(hyps or [], content, qdata, state)
        have = confirmed_hypotheses(layer) or set()
        todo = [h for h in confirmed if h not in have]
        res['import'] = {'source': src_rel, 'form': report['form'], 'mvps': len(rows), 'hypothesis_notes': len(content.get('hypothesis_notes') or []),
                         'untested_hypotheses': untested, 'renumbered': report['renumbered'], 'source_top': report['top'], 'not_imported_short': report['short'],
                         'unmapped_row_keys': report['unmapped_row_keys'], 'unmapped_top_keys': report['unmapped_top_keys'],
                         'coverage': {k: v for k, v in cov.items() if k != 'by_hypothesis'},
                         'confirmation_records': todo, 'untested_without_record': [u['hypothesis_id'] for u in untested if u['hypothesis_id'] not in have and u['hypothesis_id'] not in todo]}
        if apply and res.get('changed') and todo:   # the owner said these are the owner's own decision: an import record stands in for a receipt
            now = datetime.now().astimezone().isoformat(timespec='seconds')
            for h in todo:
                conf['confirmations'].append({'row': h, 'kind': 'imported', 'source': src_rel, 'source_sha256': extra['imported_from']['sha256'], 'imported_at': now})
            q_conf.parent.mkdir(parents=True, exist_ok=True)
            q_conf.write_text(yaml.safe_dump(conf, allow_unicode=True, sort_keys=False), encoding='utf-8')
        if not apply:
            res['note'] = '試しただけ（Layer は元のまま）。変換の結果、取り込まなかったもの（unmapped_*・not_imported_short）、「試作では試さない」の行（untested_hypotheses。本人の判断だと確かめた行だけ confirmed_untested に書く）を本人が確かめてから --apply'
    return res
