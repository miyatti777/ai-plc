"""The question sheet of an AIPM box (registers contract v7).

questions.yaml holds the questions to ask in a survey or a request, one row each: the question text, the hypotheses it
checks (hypothesis_ids), why it is asked, what its answer changes, whether it is kept (keep), and the owner's own words
(owner_reason / owner_decision / decided_on, written only when the owner decided the row). The top-level
uncovered_hypotheses lists the hypotheses the owner chose not to ask about.

coverage(...)  -> the cross-check of questions and hypotheses (never stored; one place for validate and the ops)
check(...)     -> the row checks of validate (errors) and the cross-check as warnings
"""
import re
from datetime import date, datetime
from pathlib import Path
import yaml

CONFIRMATIONS = 'Context/question_confirmations.yaml'   # the owner's answers behind the owner fields (and import records)
JUDGED = ('supported', 'not_supported')                 # hypotheses that are settled: a missing question is not reported
DECIDED = ('keep', 'drop')


def _rows(data, key):
    rows = data.get(key) if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _hyp_ids(row):
    v = row.get('hypothesis_ids')
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def _filled(v):
    return isinstance(v, str) and bool(v.strip())


def decided(row):
    """A row the owner decided: owner_reason is filled and keep is keep or drop. Anything else is still a draft."""
    return _filled(row.get('owner_reason')) and row.get('keep') in DECIDED


def coverage(hypotheses, data):
    """The cross-check. hypotheses: the rows of hypotheses.yaml; data: the loaded questions.yaml.
    A dropped question does not count as asking. Settled hypotheses (supported / not_supported) are not reported as
    lacking a question."""
    rows = [r for r in _rows(data, 'questions') if isinstance(r.get('id'), str)]
    live = [r for r in rows if r.get('keep') != 'drop']
    asked = {}
    for r in live:
        for h in _hyp_ids(r):
            asked.setdefault(h, []).append(r['id'])
    skipped = [u.get('hypothesis_id') for u in _rows(data, 'uncovered_hypotheses') if isinstance(u.get('hypothesis_id'), str)]
    hyps = [h for h in hypotheses or [] if isinstance(h, dict) and isinstance(h.get('id'), str)]
    return {
        'unlinked_questions': [r['id'] for r in live if not _hyp_ids(r)],
        'hypotheses_without_question': [h['id'] for h in hyps if h['id'] not in asked and h['id'] not in skipped and h.get('status') not in JUDGED],
        'hypotheses_skipped': [h for h in skipped],
        'conflicts': [{'hypothesis_id': h, 'questions': asked[h]} for h in skipped if h in asked],
        'undecided_questions': [r['id'] for r in rows if not decided(r)],
        'questions_by_hypothesis': {h['id']: asked.get(h['id'], []) for h in hyps},
    }


def _day(v):
    """YYYY-MM-DD from a string or an unquoted YAML date; None when it is not a real day."""
    s = None if isinstance(v, datetime) else v.isoformat() if isinstance(v, date) else v   # a date and time is not a day
    if not isinstance(s, str):
        return None
    try:
        return s if date.fromisoformat(s).isoformat() == s else None
    except ValueError:
        return None


def confirmed_rows(layer):
    """Row ids (and hypothesis ids of skip) that have a record in the Layer's confirmations file; None without a Layer."""
    if layer is None:
        return None
    q = Path(layer) / CONFIRMATIONS
    if not q.is_file() or q.is_symlink():
        return set()
    try:
        data = yaml.safe_load(q.read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError):
        return set()
    out = set()
    for c in _rows(data, 'confirmations'):   # one record names its row as row: Q1 or rows: [Q1]
        for v in [c.get('row')] + (c['rows'] if isinstance(c.get('rows'), list) else []):
            if isinstance(v, str):
                out.add(v)
    return out


def check(spec, safe, err, warn=None, hypotheses=None, layer=None):
    """validate: the question sheet of a contract that has one (v7 on). hypotheses: the rows of hypotheses.yaml, or None
    when that file could not be read (reference checks are then skipped; its own check reports it)."""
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
            err('E_REGISTERS', path + '#' + str(n), 'id must look like Q1')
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
        if r.get('keep') is not None and r['keep'] not in spec['keep']:
            err('E_REGISTERS', rl, 'keep must be one of ' + ', '.join(spec['keep']))
        for k in spec.get('text_fields', []):
            if r.get(k) is not None and not isinstance(r[k], str):
                err('E_REGISTERS', rl, k + ' must be a string')
        for k in spec.get('list_fields', []):
            v = r.get(k)
            if v is not None and (not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v)):
                err('E_REGISTERS', rl, k + ' must be a list of strings')
        if known is not None:
            for h in _hyp_ids(r):
                if h not in known:
                    err('E_REGISTERS', rl, 'hypothesis_ids points to unknown hypothesis ' + h)
        d = r.get('decided_on')
        if d is not None:
            if _day(d) is None:
                err('E_REGISTERS', rl, 'decided_on must be a real date YYYY-MM-DD')
            if not _filled(r.get('owner_reason')):
                err('E_REGISTERS', rl, 'decided_on needs owner_reason (the owner fields are written together by decide)')
            if r.get('keep') in spec['keep'] and r['keep'] not in DECIDED:
                err('E_REGISTERS', rl, 'decided_on needs keep to be keep or drop')
        if warn is not None and _filled(r.get('owner_reason')) and r.get('keep') == 'undecided':
            warn('W_REGISTERS', rl, 'owner_reason is filled but keep is undecided (the row still counts as not decided)')
    unc = data.get('uncovered_hypotheses')
    if unc is not None:
        if not isinstance(unc, list):
            err('E_REGISTERS', path, 'uncovered_hypotheses must be a list')
        else:
            dup = set()
            for n, u in enumerate(unc, 1):
                ul = path + '#uncovered_hypotheses[' + str(n) + ']'
                need = spec['uncovered']['required']
                if not isinstance(u, dict) or set(u) - set(need) or any(not _filled(u.get(k)) for k in need):
                    err('E_REGISTERS', ul, 'each entry takes exactly ' + ' and '.join(need) + ' (non-empty strings)')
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
    cov = coverage(hypotheses or [], data)
    for rid in cov['unlinked_questions']:
        warn('W_REGISTERS', path + '#' + rid, 'question is linked to no hypothesis')
    if any(isinstance(r.get('id'), str) for r in rows) and hypotheses is not None:
        for h in cov['hypotheses_without_question']:
            warn('W_REGISTERS', path, 'hypothesis ' + h + ' has no question (ask one, or record it in uncovered_hypotheses)')
    for c in cov['conflicts']:
        warn('W_REGISTERS', path, 'hypothesis ' + c['hypothesis_id'] + ' is in uncovered_hypotheses but is asked by ' + ', '.join(c['questions']))
    recorded = confirmed_rows(layer)
    if recorded is not None:   # only for the box in its Layer: the confirmations live in the Layer's Context/
        for r in rows:
            if isinstance(r.get('id'), str) and _filled(r.get('owner_reason')) and r['id'] not in recorded:
                warn('W_REGISTERS', path + '#' + r['id'], 'owner_reason has no confirmation record in ' + CONFIRMATIONS)


# ---- placing the sheet in an existing box, and taking in a hand-made question sheet ----
HAND_ROW = {'id': 'id', 'where': 'where', 'text': 'text', 'hypotheses': 'hypothesis_ids', 'problems': 'problems', 'candidate': 'candidate',
            'why': 'why', 'changes': 'changes', 'keep': 'keep', 'owner_reason': 'owner_reason', 'owner_decision': 'owner_decision'}
HAND_TOP = ('version', 'updated', 'source')   # kept in the record (imported_from), not in the sheet


def _clean(v):
    """A value as it goes into the sheet: None and blank strings are left out; an unquoted YAML date becomes its text."""
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, str):
        return v.strip() or None
    if isinstance(v, list):
        out = [x for x in (_clean(x) for x in v) if x is not None]
        return out or None
    return v


def convert(data, keep_map=None, spec=None):
    """A hand-made question sheet (top-level items) or a standard one (top-level questions) -> (sheet, report).
    Never guesses: a keep value outside the vocabulary must be named in keep_map, or ValueError lists the values.
    report: form, renumbered [{from, to}], unmapped_row_keys, unmapped_top_keys, top (the hand-made version/updated/source)."""
    keep_map = keep_map or {}
    vocab = list(spec['keep']) if spec else ['undecided', 'keep', 'drop']
    if not isinstance(data, dict):
        raise ValueError('the source must be a YAML map with questions: or items: at the top (nothing written)')
    if isinstance(data.get('questions'), list):   # the standard form: every key is copied as it is (a box put back after it was rebuilt)
        if 'items' in data:
            raise ValueError('the source has both questions: and items: at the top; keep one (nothing written)')
        return {k: v for k, v in data.items()}, {'form': 'standard', 'renumbered': [], 'unmapped_row_keys': [], 'unmapped_top_keys': [], 'top': {}}
    items = data.get('items')
    if not isinstance(items, list):
        raise ValueError('the source has neither questions: nor items: as a list at the top (nothing written)')
    if any(not isinstance(r, dict) for r in items):
        raise ValueError('each row of items must be a map (nothing written)')
    by_text = {str(_clean(k)): v for k, v in keep_map.items()}   # compared after blanks at the ends are dropped, on both sides
    if any(isinstance(r.get('keep'), (list, dict)) for r in items):
        raise ValueError('keep must be one value per row, not a list or a map (nothing written)')
    bad_keep = sorted({str(_clean(r.get('keep'))) for r in items if _clean(r.get('keep')) is not None and _clean(r.get('keep')) not in vocab and str(_clean(r.get('keep'))) not in by_text})
    if bad_keep:
        raise ValueError('keep has values outside ' + ' / '.join(vocab) + ' with no entry in keep_map: ' + ', '.join(bad_keep) + ' (nothing written)')
    wrong = sorted({str(v) for v in keep_map.values() if v not in vocab})
    if wrong:
        raise ValueError('keep_map must map to ' + ' / '.join(vocab) + ' (got ' + ', '.join(wrong) + ') (nothing written)')
    used = [int(r['id'][1:]) for r in items if isinstance(r.get('id'), str) and re.fullmatch(r'Q\d+', r['id'])]
    nxt = max(used, default=0) + 1
    rows, renumbered, unmapped, seen = [], [], set(), set()
    for r in items:
        out = {}
        rid = r.get('id')
        if isinstance(rid, str) and re.fullmatch(r'Q\d+', rid) and rid not in seen:
            out['id'] = rid
        else:   # another form of id (or a repeated one): the next free number, the old id kept in note
            out['id'] = 'Q' + str(nxt)
            nxt += 1
            if rid is not None:
                renumbered.append({'from': str(rid), 'to': out['id']})
        seen.add(out['id'])
        for k, v in r.items():
            if k == 'id':
                continue
            if k not in HAND_ROW:
                unmapped.add(str(k))
                continue
            v = _clean(v)
            if k == 'keep':
                v = 'undecided' if v is None else v if v in vocab else by_text[str(v)]
            if v is not None:
                out[HAND_ROW[k]] = v
        out.setdefault('keep', 'undecided')
        if rid is not None and str(rid) != out['id']:
            out['note'] = '元の番号: ' + str(rid)
        rows.append(out)
    sheet = {'questions': rows}
    unc = data.get('uncovered_hypotheses')
    if unc is not None:
        if not isinstance(unc, list) or any(not isinstance(u, dict) for u in unc):
            raise ValueError('uncovered_hypotheses must be a list of maps (nothing written)')
        extra = sorted({str(k) for u in unc for k in u if k not in ('id', 'hypothesis_id', 'note')})
        unmapped.update('uncovered_hypotheses.' + k for k in extra)
        if any('id' in u and 'hypothesis_id' in u for u in unc):
            raise ValueError('an uncovered_hypotheses entry has both id and hypothesis_id; keep one (nothing written)')
        sheet['uncovered_hypotheses'] = [{'hypothesis_id': _clean(u.get('hypothesis_id', u.get('id'))), 'note': _clean(u.get('note'))} for u in unc]
    top = {k: _clean(data[k]) for k in HAND_TOP if k in data}
    other_top = sorted(str(k) for k in data if k not in ('items', 'uncovered_hypotheses') + HAND_TOP)
    return sheet, {'form': 'hand_made', 'renumbered': renumbered, 'unmapped_row_keys': sorted(unmapped), 'unmapped_top_keys': other_top, 'top': top}


def _sheet_problems(spec, sheet, hypotheses):
    """The errors check() would report for this sheet, without writing it into the box."""
    import tempfile
    errs = []
    with tempfile.TemporaryDirectory() as tmp:
        q = Path(tmp) / 'questions.yaml'
        q.write_text(yaml.safe_dump(sheet, allow_unicode=True, sort_keys=False), encoding='utf-8')
        check(dict(spec, path='questions.yaml'), lambda rel: Path(tmp) / rel, lambda code, path, msg: errs.append(path + ' ' + msg), None, hypotheses, None)
    return errs


def add(layer, *, input_rel=None, apply=False):
    """package.py add-questions: give an existing AIPM box the question sheet. Dry run unless apply.
    A box whose registers contract has no question sheet (v6 and older) gets it beside the registers (side_sheet: the
    box's contract, manifest and saved versions are not touched). input_rel: a YAML in the Layer
    ({source: <path in the Layer>, keep_map: {...}}) naming a hand-made or standard question sheet to take in; the source
    file is left where it is. A box whose contract has the sheet takes content in only while its sheet is still empty."""
    import side_sheet
    from package import load, safe_path, sha
    box = side_sheet._box(layer)
    if box is None:
        raise ValueError('not an AIPM box with the registers (aipm.registers: true). AIPM ライトモードの箱には質問票を置かない（仮説のシートが無い）(nothing written)')
    layer, c, root, own = box
    content, report, extra, src_rel = None, None, None, None
    hyp_spec = own['files']['hypotheses']
    try:
        hd = load(safe_path(root, hyp_spec['path']))
    except Exception:
        hd = None
    hyps = hd.get('hypotheses') if isinstance(hd, dict) and isinstance(hd.get('hypotheses'), list) else None
    in_contract = 'questions' in own['files']
    q_conf = safe_path(layer, CONFIRMATIONS)   # read before anything is written: a broken file stops the import, not half of it
    try:
        conf = load(q_conf) if q_conf.is_file() else {'confirmations': []}
    except Exception as ex:
        raise ValueError(CONFIRMATIONS + ' を読めません（' + type(ex).__name__ + '）。直してから呼ぶ (nothing written)')
    if not isinstance(conf, dict) or not isinstance(conf.get('confirmations'), list):
        raise ValueError(CONFIRMATIONS + ' の形が違います（confirmations: の下に記録のリストが要る）。直してから呼ぶ (nothing written)')
    spec = own['files']['questions'] if in_contract else side_sheet._bound(c, None, 'questions')[1]
    if input_rel is not None:
        inp = load(safe_path(layer, input_rel))
        if not isinstance(inp, dict) or set(inp) - {'source', 'keep_map'} or not isinstance(inp.get('source'), str) or not isinstance(inp.get('keep_map', {}), dict):
            raise ValueError('the input takes source (a path in the Layer) and an optional keep_map (a map) only (nothing written)')
        src_rel = inp['source']
        src = safe_path(layer, src_rel)
        if not src.is_file() or src.is_symlink():
            raise ValueError('source is not a file in this Layer: ' + src_rel + ' (nothing written)')
        if src.resolve() == safe_path(root, spec['path']).resolve():
            raise ValueError('source is the question sheet of this box itself (nothing written)')
        content, report = convert(load(src), inp.get('keep_map'), spec)
        problems = _sheet_problems(spec, content, hyps)
        if problems:
            raise ValueError('the converted sheet does not pass the checks: ' + '; '.join(problems[:8]) + (' …' if len(problems) > 8 else '') + ' (nothing written)')
        extra = {'imported_from': {'path': src_rel, 'sha256': sha(src), 'form': report['form'], **report['top']}}
    if in_contract:
        target = safe_path(root, spec['path'])
        out = {'route': 'aipm', 'pass': True, 'scope_id': c.get('scope_id'), 'box_registers_contract_version': c['registers_contract_version'], 'beside': False}
        if content is None:
            return {**out, 'changed': False, 'reason': 'the box\'s registers contract already has the question sheet'}
        import register_edits
        if register_edits.unreadable(layer):
            raise ValueError(register_edits.unreadable(layer) + '。直してから呼ぶ (nothing written)')
        if register_edits.saved_versionable(layer):
            raise ValueError('保存済みの箱の契約にある質問票には取り込めない（一覧の追記 redit は質問票にまだ対応していない）(nothing written)')
        if not target.is_file() or load(target) != {'questions': []}:
            raise ValueError(str(target.relative_to(layer)) + ' already has rows (or is missing); content is taken in only into an empty sheet (nothing written)')
        rel_show = str(target.relative_to(layer))
        if apply:
            target.write_text(yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding='utf-8')
        res = {**out, 'changed': bool(apply), ('written' if apply else 'planned'): [rel_show]}
    else:
        res = side_sheet.add(layer, apply=apply, sheet='questions', content=content, record_extra=extra)
    if content is not None:
        rows = [r for r in content.get('questions', []) if isinstance(r, dict)]
        res['import'] = {'source': src_rel, 'form': report['form'], 'questions': len(rows), 'decided': sum(1 for r in rows if decided(r)),
                         'renumbered': report['renumbered'], 'source_top': report['top'], 'unmapped_row_keys': report['unmapped_row_keys'], 'unmapped_top_keys': report['unmapped_top_keys'],
                         'coverage': {k: v for k, v in coverage(hyps or [], content).items() if k != 'questions_by_hypothesis'}}
        want = [r['id'] for r in rows if _filled(r.get('owner_reason'))]
        have = confirmed_rows(layer) or set()
        todo = [i for i in want if i not in have]
        res['import']['confirmation_records'] = todo
        if apply and res.get('changed') and todo:   # the owner's hand-written words: an import record stands in for a receipt
            q, data = q_conf, conf
            now = datetime.now().astimezone().isoformat(timespec='seconds')
            for i in todo:
                data['confirmations'].append({'row': i, 'kind': 'imported', 'source': src_rel, 'source_sha256': extra['imported_from']['sha256'], 'imported_at': now})
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
        if not apply:
            res['note'] = '試しただけ（Layer は元のまま）。変換の結果と、取り込まなかったキー（unmapped_*）を本人が確かめてから --apply'
    return res
