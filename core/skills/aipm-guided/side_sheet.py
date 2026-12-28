"""A sheet beside an AIPM box whose registers contract has none: stakeholders, questions and mvps. SHEETS holds what differs per kind of sheet; a new kind is one more
entry there.

The text below describes the stakeholders sheet; the question sheet works the same way with `questions.yaml` and its
record `questions_sheet.yaml` (bound to the registers contract version whose `files.questions` it follows, v7 on), and
the MVP sheet with `mvps.yaml` and `mvps_sheet.yaml` (v8 on).

A box with the registers (aipm.registers: true) is bound to the registers contract version it was made with. Versions 1-4
have no stakeholders sheet, and a saved box cannot move to a newer version without a new saved version of every file. So
the sheet is placed BESIDE the registers instead: `stakeholders.yaml` next to todo.yaml, and a small record
`stakeholders_sheet.yaml` that binds just this one sheet to the registers contract version whose `files.stakeholders` it
follows. The box's own contract, manifest, records and saved versions are not touched; the sheet is not one of the box's
registers (redit, register / apply and archive never read or copy it — it stays in the Layer).

read(layer, sheet=...)  -> None, or {'record','spec','path','rel','record_rel'} (raises ValueError when the record is broken)
add(layer, sheet=...)   -> dry run unless apply=True: the empty sheet (or content), then the record (the record is written last)
check(..., sheet=...)   -> called by validate for a registers box whose contract has no such file
"""
import copy, os
from pathlib import Path
import yaml
from package import build_contract, load, registers_contract, registers_contract_path, registers_layout, safe_path, select, sha

RECORD = 'stakeholders_sheet.yaml'
KIND = 'aipm_stakeholders_sheet'
EMPTY = 'stakeholders: []\n'
# One entry per kind of sheet that can sit beside the registers. name: the key in the contract's files and the list key
# of the sheet; record / kind: the record file and its kind; label: the name used in messages and in the record's note.
SHEETS = {
    'stakeholders': {'record': RECORD, 'kind': KIND, 'label': 'ステークホルダーのシート', 'word': 'stakeholders sheet'},
    'questions': {'record': 'questions_sheet.yaml', 'kind': 'aipm_questions_sheet', 'label': '質問票のシート', 'word': 'question sheet'},
    'mvps': {'record': 'mvps_sheet.yaml', 'kind': 'aipm_mvps_sheet', 'label': '試作のシート', 'word': 'MVP sheet'},
}


def _kind(sheet):
    if sheet not in SHEETS:
        raise ValueError('unknown sheet: ' + str(sheet) + ' (one of ' + ', '.join(SHEETS) + ')')
    return SHEETS[sheet]


def _empty(sheet, spec=None):
    return {(spec or {}).get('list_key', sheet): []}


def _box(layer):
    """(layer, contract, package root, the box's own registers contract) or None when the Layer is not a registers box."""
    layer = Path(layer).absolute()
    if not select(layer):
        return None
    c = build_contract(layer)
    if 'registers_contract_version' not in c:
        return None
    return layer, c, safe_path(layer, c['package_root']), registers_contract(c)


def is_registers_box(layer):
    try:
        return _box(layer) is not None
    except (ValueError, OSError, yaml.YAMLError):
        return False


def _bound(c, version, sheet='stakeholders'):
    """(contract file, the sheet's spec with its path as it is in the package of c) for one contract version."""
    q = registers_contract_path(version)
    rc = registers_layout(c, load(q))
    if sheet not in rc['files']:
        raise ValueError('registers contract version ' + str(version) + ' has no ' + _kind(sheet)['word'])
    return q, copy.deepcopy(rc['files'][sheet])


def _record_rel(spec, sheet='stakeholders'):
    d = Path(spec['path']).parent.as_posix()
    name = _kind(sheet)['record']
    return name if d == '.' else d + '/' + name


def read(layer, box=None, sheet='stakeholders'):
    """The sheet placed beside the registers of this Layer's box, or None (no registers box, the box's contract already has
    the sheet, or nothing was placed). A record that is there but broken raises ValueError."""
    box = _box(layer) if box is None else box
    if box is None:
        return None
    layer, c, root, own = box
    kind = _kind(sheet)
    if sheet in own['files']:
        return None
    _, latest = _bound(c, None, sheet)
    rel = _record_rel(latest, sheet)
    q = safe_path(root, rel)
    if not q.is_file():
        return None
    rec = load(q)
    if not isinstance(rec, dict) or rec.get('kind') != kind['kind']:
        raise ValueError(rel + ': not a ' + kind['word'] + ' record (kind ' + kind['kind'] + ')')
    if type(rec.get('registers_contract_version')) is not int:
        raise ValueError(rel + ': registers_contract_version must be a number')
    cq, spec = _bound(c, rec.get('registers_contract_version'), sheet)
    if sha(cq) != rec.get('registers_contract_sha256'):
        raise ValueError(rel + ': registers contract changed or hash mismatch')
    if rec.get('file') != spec['path']:
        raise ValueError(rel + ': file must be ' + spec['path'])
    if rec.get('scope_id') != c.get('scope_id'):
        raise ValueError(rel + ': scope_id does not match this Layer')
    return {'record': rec, 'spec': spec, 'path': safe_path(root, spec['path']), 'rel': spec['path'], 'record_rel': rel}


def check(layer, contract, safe, err, warn, check_stakeholders, sheet='stakeholders'):
    """validate: the sheet beside the registers, when its record is there. Errors are E_REGISTERS like the registers'.
    check_stakeholders: the row check of this kind of sheet, called as (spec, safe, err, warn)."""
    try:
        box = _box(layer)
        if box is None:
            return None
        s = read(layer, box, sheet)
    except (ValueError, OSError, yaml.YAMLError) as ex:
        err('E_REGISTERS', _kind(sheet)['record'], str(ex))
        return None
    if s is None:
        return None
    check_stakeholders(s['spec'], safe, err, warn)
    return {'file': s['rel'], 'registers_contract_version': s['record']['registers_contract_version']}


def _problems(layer):
    from validate_package import validate
    c = build_contract(layer)
    r = validate(safe_path(layer, c['package_root']), phase='prearchive', layer=layer)
    return {(e['code'], e['path'], e['message']) for e in r['errors']}


def add(layer, *, apply=False, sheet='stakeholders', content=None, record_extra=None):
    """Place the empty sheet beside the registers of an AIPM box whose contract has none. Dry run unless apply.
    Nothing of the box is changed (contract, manifest, records, the other registers). Stops when the Layer is not a
    registers box, when a sheet that is not an empty one is already there without a record, or when validate would find
    a new problem after the two files are placed (they are taken away again in that case).
    content: the loaded sheet to place instead of the empty one (an import; only when no sheet is there yet).
    record_extra: more keys for the record (where the content came from)."""
    kind = _kind(sheet)
    box = _box(layer)
    if box is None:
        raise ValueError('not an AIPM box with the registers (aipm.registers: true)' + ('; a light box uses light.add_stakeholders' if sheet == 'stakeholders' else '') + ' (nothing written)')
    layer, c, root, own = box
    out = {'route': 'aipm', 'pass': True, 'scope_id': c.get('scope_id'), 'box_registers_contract_version': c['registers_contract_version'], 'beside': True}
    if sheet in own['files']:
        return {**out, 'beside': False, 'changed': False, 'reason': 'the box\'s registers contract already has the ' + kind['word']}
    cq, spec = _bound(c, None, sheet)
    rel, rec_rel = spec['path'], _record_rel(spec, sheet)
    target, recq = safe_path(root, rel), safe_path(root, rec_rel)
    show = lambda r: str((root / r).relative_to(layer))
    for q in (target, recq):
        if q.is_symlink() or (q.exists() and not q.is_file()):
            raise ValueError(str(q.relative_to(layer)) + ' is not a regular file (nothing written)')
    if content is not None and (recq.exists() or target.exists()):
        raise ValueError(show(rel if target.exists() else rec_rel) + ' is already there; content is placed only where no sheet is yet (nothing written)')
    if recq.exists():
        s = read(layer, box, sheet)   # a broken record stops here
        if target.exists():
            return {**out, 'changed': False, 'reason': 'the ' + kind['word'] + ' is already beside the registers', 'files': [show(rel), show(rec_rel)]}
        new = [rel]   # the record without its sheet: put the empty sheet back
    else:
        if target.exists():
            if target.stat().st_size == 0:
                raise ValueError(show(rel) + ' is an empty file (0 bytes); write `' + spec.get('list_key', sheet) + ': []` in it first (nothing written)')
            if load(target) != _empty(sheet, spec):
                raise ValueError(show(rel) + ' is already there with rows and has no record; look at it by hand first (nothing written)')
            new = [rec_rel]   # an empty sheet left by an interrupted run is taken over
        else:
            new = [rel, rec_rel]
    record = {'kind': kind['kind'], 'scope_id': c.get('scope_id'), 'registers_contract_version': load(cq)['version'], 'registers_contract_sha256': sha(cq), 'file': rel,
              'note': 'この箱の一覧の契約（版 ' + str(c['registers_contract_version']) + '）には' + kind['label'] + 'が無いため、箱の記録を変えずに横に添えた。箱の一覧には含まれず、保存（archive）・版（register / apply）・redit の対象外',
              **(record_extra or {})}
    sheet_text = yaml.safe_dump(content if content is not None else _empty(sheet, spec), allow_unicode=True, sort_keys=False, default_flow_style=None if content is None else False)
    if not apply:
        return {**out, 'changed': False, 'planned': [show(r) for r in new], 'note': '試しただけ（Layer は元のまま）。書くなら --apply'}
    before = _problems(layer)
    made = []
    try:
        for r in new:   # the sheet first, the record last: a run that stops in between leaves an empty sheet, which the next run takes over
            q = safe_path(root, r)
            text = sheet_text if r == rel else yaml.safe_dump(record, allow_unicode=True, sort_keys=False)
            with open(q, 'x', encoding='utf-8') as fh:
                made.append((q, text.encode('utf-8')))   # before the write: a half-written file is taken away too
                fh.write(text)
        fresh = sorted(_problems(layer) - before)
        if fresh:
            raise ValueError('validate finds new problems with the sheet placed: ' + '; '.join(a + ' ' + b + ' ' + m for a, b, m in fresh[:5]))
    except BaseException:
        for q, wrote in reversed(made):   # only what this run made, and only while it still holds what this run wrote (or a part of it)
            try:
                if wrote.startswith(q.read_bytes()):
                    os.unlink(q)
            except OSError:
                pass
        raise
    return {**out, 'changed': True, 'written': [show(r) for r in new]}
