#!/usr/bin/env python3
"""Bulk apply of AIPM ライトモード to existing Layers.

dry-run (default) reads only and lists, per Layer, what the apply would do:
- no method (any status but cancelled) -> record aipm-light in intent and make its box (init_light)
- aipm without aipm.registers           -> add the two sheets (add_sheets)
- aipm with registers / aipm-light / AIPMO or a case method -> unchanged
- a held selection, an undeclared case addon, a box location collision, an unreadable intent -> stop (nothing written)
and the human TODOs to move into the TODO sheet: owner-open backlog Tasks (owner_tasks.py of this folder) and the
todo.md lines that name the Layer (these stay in todo.md; listed only). Completed / paused Layers move their human TODOs
at apply time; active Layers move them at the next inception.

apply writes only inside each target Layer (intent.yaml text appended, Context/aipm_light_bulk/, Sheets/) and a run
record (outside the Layers, given by the caller). rollback restores from that record only when every file is still as
the apply left it. The apply on the real Flow needs the owner's approval of the dry-run list (not given by this module).
"""
from pathlib import Path
from datetime import datetime, timezone
import argparse, hashlib, json, os, re, sys
import yaml

METHOD = Path(__file__).resolve().parent
sys.path.insert(0, str(METHOD))
import package          # noqa: E402
import light            # noqa: E402

SKIP_DIRS = {'Documents', 'Workspace', 'node_modules', '__pycache__', 'Sheets', 'Context', 'Agents'}
SKIP_FOLDED = {d.casefold() for d in SKIP_DIRS}
AT_APPLY = {'completed', 'paused', 'deferred', 'done'}      # move human TODOs at apply
EXCLUDED = {'cancelled'}                                     # stopped on purpose: left out by default (reported)
BULK_DIR = 'Context/aipm_light_bulk'
SELECTION = BULK_DIR + '/selection.json'


def _sha(raw): return hashlib.sha256(raw).hexdigest()


def _owner_tasks():
    path = METHOD / 'owner_tasks.py'
    if not path.is_file():
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location('_bulk_owner_tasks', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def find_layers(root):
    """Layer folders (an intent.yaml with a top-level scope_id) under <root>/Flow and <root>/.ai-plc/projects."""
    out = []
    for base in (Path(root) / 'Flow', Path(root) / '.ai-plc' / 'projects'):
        if not base.is_dir():
            continue
        for dp, dns, fns in os.walk(base):
            dns[:] = sorted(d for d in dns if not d.startswith('.') and d.casefold() not in SKIP_FOLDED)   # documents/ too
            if 'intent.yaml' in fns:
                out.append(Path(dp))
    return out


def _todo_lines(todo_md):
    """todo.md lines that name a Layer as their origin (元: L-xxxx), by scope_id. 案件 rows (layer comments) are not TODOs."""
    found = {}
    if todo_md is None or not Path(todo_md).is_file():
        return found
    for line in Path(todo_md).read_text(encoding='utf-8').splitlines():
        if '<!-- layer:' in line or not line.lstrip().startswith('- ['):
            continue
        for m in re.finditer(r'元:\s*(L-[0-9A-Za-z-]+)', line):
            found.setdefault(m.group(1), []).append(line.strip()[:160])
    return found


def classify(layer, owner_tasks=None, todo_lines=None):
    """One dry-run row. Reads only."""
    layer = Path(layer)
    row = {'layer': str(layer), 'scope_id': None, 'status': None, 'action': None, 'reason': None,
           'human_todos': [], 'todo_md_lines': [], 'migrate_when': None}
    try:
        it = package.intent(layer)
    except Exception as ex:
        row.update(action='stop', reason='intent を読めない: ' + type(ex).__name__)
        return row
    row['scope_id'] = it.get('scope_id')
    status = str(it.get('status') or '').strip().lower()
    row['status'] = status or None
    if any((layer / x).is_symlink() for x in ('intent.yaml', 'Context', package.SHEETS_ROOT)):
        row.update(action='stop', reason='intent.yaml・Context/・Sheets/ のどれかが symlink（Layer の外に書きうる）')
        return row
    if not isinstance(it.get('scope_id'), str):
        row.update(action='skip', reason='scope_id が無い（Layer の写しや下書き）')
        return row
    try:
        m, sel = light.method(layer)
    except Exception as ex:
        row.update(action='stop', reason='方式の判定が Hold: ' + str(ex)[:160])
        return row
    sel = sel or {}
    undeclared = [c['addon_id'] for c in sel.get('case_addons') or [] if c.get('exclusive_group') is None]
    a = it.get('aipm') if isinstance(it.get('aipm'), dict) else {}
    if status in EXCLUDED and m in (None, 'aipm') and not (m == 'aipm' and a.get('registers') is True):
        row.update(action='excluded', reason='中止（cancelled）の Layer は対象外（途中でやめた案件には足さない）')
        return row
    if m == light.LIGHT:
        row.update(action='unchanged', reason='AIPM ライトモードを選択済み')
    elif m == 'aipm' and a.get('registers') is True:
        row.update(action='unchanged', reason='AIPM（一覧あり）。todo・wbs はもうある')
    elif m == 'aipm' and light.record(layer)[0] == light.SHEETS_KIND:   # applied once already
        row.update(action='unchanged', reason='一覧の無い AIPM。2つのシートは足し済み')
    elif m == 'aipm':
        try:
            light.add_sheets(layer)
            row.update(action='add_sheets', reason='一覧の無い AIPM。2つのシートを足す')
        except ValueError as ex:
            row.update(action='stop', reason='置き場の衝突など: ' + str(ex)[:160])
    elif m is not None:
        row.update(action='unchanged', reason='ほかの方式（' + str(m) + '）')
    elif status in EXCLUDED:
        row.update(action='excluded', reason='中止（cancelled）の Layer は対象外（途中でやめた案件には足さない）')
    elif undeclared:
        row.update(action='stop', reason='work_method を宣言していない持ち込みのアドオン（' + ', '.join(undeclared) + '）がある')
    elif 'addons' in it or 'mode_init' in it:
        row.update(action='stop', reason='intent に addons か mode_init の欄が既にある（自動で書き足さない）')
    else:
        why = light._collision(layer, light.LIGHT_KIND)
        root = layer / package.SHEETS_ROOT
        if why is None and root.is_dir() and any(x.name not in light.OS_METAFILES for x in root.iterdir()):
            why = package.SHEETS_ROOT + '/ が別用途で使われている'
        if why:
            row.update(action='stop', reason='置き場の衝突: ' + why)
        elif not _appendable(layer):
            row.update(action='stop', reason='intent.yaml の末尾に書き足せない形（JSON の形・文書の区切りなど）。手で直してから')
        else:
            row.update(action='add_light', reason='方式なし。AIPM ライトモードを記録し、箱を作る')
    if row['action'] in ('add_light', 'add_sheets'):
        row['migrate_when'] = 'at_apply' if status in AT_APPLY else 'next_inception'
        try:
            bl = package.load(layer / 'backlog.yaml') if (layer / 'backlog.yaml').is_file() else {}
        except Exception:
            bl = None
        tasks = bl.get('tasks') if isinstance(bl, dict) else None
        if owner_tasks is not None and isinstance(tasks, list):
            row['human_todos'] = [{'task': t.get('id'), 'title': str(t.get('name') or ''), 'owner': str(t.get('owner')),
                                   'status': t.get('status'), 'due': str(t['due']) if t.get('due') else None}
                                  for t in tasks if owner_tasks.is_owner_open_task(t)]
        row['todo_md_lines'] = (todo_lines or {}).get(row['scope_id'], [])
    return row


def _appendable(layer):
    """Whether the text apply appends to intent.yaml still reads as one mapping with the same keys plus addons and
    mode_init (a JSON-style root or a document marker would break it). Reads only."""
    raw = (layer / 'intent.yaml').read_bytes()
    sample = ('# aipm-light 一括適用（AIPM ライトモード。run 0T0Z）\naddons:\n- addon_id: aipm-light\n  source: bundled\n'
              "  addon_version: '0.1'\n  selection_ref: " + SELECTION + "\nmode_init:\n  state: done\n").encode()
    try:
        before = yaml.load(raw.decode('utf-8'), Loader=package.UniqueLoader)
        after = yaml.load((raw + (b'' if raw.endswith(b'\n') else b'\n') + sample).decode('utf-8'), Loader=package.UniqueLoader)
    except Exception:
        return False
    return isinstance(before, dict) and isinstance(after, dict) and set(after) == set(before) | {'addons', 'mode_init'}


def dry_run(root, todo_md=None):
    owner = _owner_tasks()
    lines = _todo_lines(todo_md)
    rows = [classify(L, owner, lines) for L in find_layers(root)]
    seen = {}
    for r in rows:
        if r['scope_id']:
            seen.setdefault(r['scope_id'], []).append(r)
    for sid, same in seen.items():   # the same scope_id in two places (a copy, or Flow and .ai-plc) stops both
        in_flow = [r for r in same if '/.ai-plc/projects/' not in r['layer']]
        if len(same) > 1 and len(in_flow) == 1:
            # the Flow Layer is the source of truth; the .ai-plc/projects copy is an older one, left as it is
            for r in same:
                if r is not in_flow[0]:
                    r.update(action='excluded', reason='.ai-plc/projects の古い写し（Flow 側が正本）',
                             migrate_when=None, human_todos=[], todo_md_lines=[])
            continue
        if len(same) > 1:
            for r in same:
                if r['action'] in ('add_light', 'add_sheets'):
                    r.update(action='stop', reason='同じ scope_id の Layer が ' + str(len(same)) + ' か所にある（写しか移管の残り）。どれが正か本人が決める',
                             migrate_when=None, human_todos=[], todo_md_lines=[])
    return rows


def _append(path, text):
    raw = path.read_bytes()
    sep = b'' if raw.endswith(b'\n') else b'\n'
    path.write_bytes(raw + sep + text.encode('utf-8'))


def _todo_rows(row):
    out = []
    for n, t in enumerate(row['human_todos'], 1):
        r = {'id': 'D' + str(n), 'title': t['title'] or str(t['task']), 'status': 'doing' if t['status'] == 'in_progress' else 'todo',
             'owner': t['owner'], 'source': 'backlog ' + str(t['task']),
             'note': 'aipm-light の一括適用で backlog から写した（backlog の Task は変えていない。元の状態 ' + str(t['status']) + '）'}
        if t['due']:
            r['due'] = t['due']
        out.append(r)
    return out


def plan_digest(rows):
    """digest of what an apply would do (Layer, action, when to move TODOs, the TODOs). The owner approves this digest."""
    keep = [{k: r[k] for k in ('layer', 'scope_id', 'action', 'migrate_when', 'human_todos')}
            for r in sorted(rows, key=lambda r: r['layer']) if r['action'] in ('add_light', 'add_sheets')]
    return _sha(json.dumps(keep, ensure_ascii=False, sort_keys=True).encode())


def _save(path, rec):
    tmp = Path(str(path) + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # the record names Layers and paths: this user only
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, indent=2))
    os.replace(tmp, path)


APPENDED = re.compile(r"# aipm-light 一括適用（AIPM ライトモード。run [0-9TZ]+）\naddons:\n- addon_id: aipm-light\n  source: bundled\n"
                      r"  addon_version: '[^'\n]+'\n  selection_ref: " + re.escape(SELECTION) + r"\n(mode_init:\n(  [^\n]*\n)+)?")   # exactly what apply appends
PLANNED = (SELECTION, package.SHEETS_ROOT + '/' + light.LIGHT_RECORD, package.SHEETS_ROOT + '/' + light.SHEETS_RECORD,
           package.SHEETS_ROOT + '/todo.yaml', package.SHEETS_ROOT + '/wbs.yaml',
           package.SHEETS_ROOT + '/stakeholders.yaml')   # stakeholders: registers contract v5
DIRS = ('Context', BULK_DIR, package.SHEETS_ROOT)


def _intent_before(raw, entry):
    """The intent bytes before the run: apply only appends, so they are the head of the file (the record holds its length and
    hash, never the text). Raises when the head is not what it was."""
    head = raw[:entry['intent']['before_size']]
    if _sha(head) != entry['intent']['before_sha256']:
        raise ValueError(str(entry['scope_id']) + ': intent.yaml is not the text this run appended to (left as it is)')
    return head


def _undo(layer, entry):
    """Put one Layer back from its journal entry: the intent without what the run appended, the planned files that did not
    exist before, the folders that did not exist before (only when empty)."""
    (layer / 'intent.yaml').write_bytes(_intent_before((layer / 'intent.yaml').read_bytes(), entry))
    for p in entry['new_paths']:
        q = layer / p
        if q.is_file() and not q.is_symlink():
            q.unlink()
    for d in reversed(entry['new_dirs']):
        q = layer / d
        if q.is_dir() and not q.is_symlink() and not any(q.iterdir()):
            q.rmdir()


def apply(root, record_path, *, approved_digest, rows=None, todo_md=None, run_id=None):
    """Write the dry-run plan (add_light / add_sheets rows) after checking it is the plan the owner approved
    (approved_digest from dry-run). The run record is a journal: each Layer is written to it (state prepared, with the
    length and hash of the intent and the paths and folders that did not exist) before the Layer is touched, so an interrupted run can be
    rolled back."""
    rows = rows if rows is not None else dry_run(root, todo_md)
    digest = plan_digest(rows)
    if digest != approved_digest:
        raise ValueError('the plan changed since the approved dry-run (digest ' + digest[:12] + ' != ' + str(approved_digest)[:12] + '); run dry-run again and get it approved')
    run_id = run_id or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    record_path = Path(record_path)
    if record_path.exists():
        raise ValueError('run record already exists: ' + str(record_path))
    record_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {'kind': 'aipm_light_bulk_apply', 'run_id': run_id, 'root': str(Path(root).absolute()), 'plan_digest': digest, 'layers': []}
    _save(record_path, rec)
    for row in rows:
        if row['action'] not in ('add_light', 'add_sheets'):
            continue
        layer = Path(row['layer'])
        intent_path = layer / 'intent.yaml'
        before = intent_path.read_bytes()
        entry = {'layer': str(layer), 'scope_id': row['scope_id'], 'action': row['action'], 'state': 'prepared',
                 'intent': {'before_size': len(before), 'before_sha256': _sha(before)},
                 'new_paths': [p for p in PLANNED if not (layer / p).exists()],
                 'new_dirs': [d for d in DIRS if not (layer / d).exists()]}
        rec['layers'].append(entry)
        _save(record_path, rec)   # journal first, then write the Layer
        try:
            if any((layer / x).is_symlink() for x in ('intent.yaml', 'Context', BULK_DIR, package.SHEETS_ROOT)):
                raise ValueError('a symlink in the Layer (intent.yaml, Context/ or Sheets/)')
            if row['action'] == 'add_light':
                sel = layer / SELECTION
                if sel.exists():
                    raise ValueError(SELECTION + ' already exists')
                sel.parent.mkdir(parents=True, exist_ok=True)
                sel.write_text(json.dumps({'kind': 'bulk_default', 'choice': light.LIGHT, 'run_id': run_id,
                                           'note': 'aipm-light の一括適用: 方式の無い既存 Layer に一括で記録（本人の選択ではない）'},
                                          ensure_ascii=False, indent=2))
                version = package.addon_selector().load_catalog()['rows'][light.LIGHT]['addon_version']
                _append(intent_path, '# aipm-light 一括適用（AIPM ライトモード。run ' + run_id + '）\naddons:\n- addon_id: aipm-light\n'
                        '  source: bundled\n  addon_version: \'' + version + '\'\n  selection_ref: ' + SELECTION + '\n')
                light.init_light(layer)
            else:
                light.add_sheets(layer, apply=True)
            todo_rows = _todo_rows(row) if row['migrate_when'] == 'at_apply' else []
            if todo_rows:
                tq = light.contract(layer)[2]['todo']
                if package.load(tq) != {'todo': []}:   # never overwrite TODOs already in the sheet
                    raise ValueError('Sheets/todo.yaml already has rows; not overwritten')
                tq.write_text(yaml.safe_dump({'todo': todo_rows}, allow_unicode=True, sort_keys=False))
            if row['action'] == 'add_light':
                outs = light.outputs(layer)
                _append(intent_path, 'mode_init:\n  state: done\n  done_at: \'' + datetime.now(timezone.utc).isoformat() + '\'\n'
                        '  origin: bulk_apply\n  outputs:\n' + ''.join('  - path: ' + o['path'] + '\n    sha256: ' + o['sha256'] + '\n' for o in outs))
                if light.method(layer)[0] != light.LIGHT:
                    raise ValueError('after apply the method is not aipm-light')
            entry['migrated_todos'] = len(todo_rows)
            entry['intent']['after_sha256'] = _sha(intent_path.read_bytes())
            entry['files'] = {p: _sha((layer / p).read_bytes()) for p in entry['new_paths'] if (layer / p).is_file()}
            entry['state'] = 'done'
            _save(record_path, rec)
        except Exception as ex:   # put this Layer back as it was, then stop the run (nothing more is written)
            _undo(layer, entry)
            entry['state'] = 'undone'
            rec['stopped'] = {'layer': str(layer), 'error': str(ex)}
            _save(record_path, rec)
            break
    return rec


def rollback(record_path, *, apply=False):
    """Undo one apply run (also an interrupted one: entries still 'prepared'). Every Layer is checked first; any later
    change refuses the whole rollback and writes nothing."""
    rec = json.loads(Path(record_path).read_text())
    problems, todo = [], []
    for e in rec['layers']:
        if e['state'] in ('undone', 'rolled_back'):
            continue
        layer = Path(e['layer'])
        now = _sha((layer / 'intent.yaml').read_bytes())
        if e['state'] == 'done':
            if now != e['intent']['after_sha256']:
                problems.append(e['scope_id'] + ': intent.yaml changed after the apply')
            for p, h in e['files'].items():
                q = layer / p
                if not q.is_file() or _sha(q.read_bytes()) != h:
                    problems.append(e['scope_id'] + ': ' + p + ' changed after the apply')
        else:   # prepared (interrupted): only what this run could have written may be there
            raw = (layer / 'intent.yaml').read_bytes()
            try:
                extra = raw[len(_intent_before(raw, e)):].lstrip(b'\n')
            except ValueError:
                extra = None
            if extra is None or (extra and not APPENDED.fullmatch(extra.decode('utf-8', 'replace'))):
                problems.append(e['scope_id'] + ': intent.yaml has changes other than this run (interrupted entry)')
            for p in e['new_paths']:
                q = layer / p
                if q.is_file() and not _ours(q, rec):
                    problems.append(e['scope_id'] + ': ' + p + ' is not a file this run writes (interrupted entry)')
        todo.append(e)
    if problems:
        return {'rolled_back': False, 'problems': problems}
    if not apply:
        return {'rolled_back': False, 'planned': [e['scope_id'] for e in todo]}
    for e in todo:
        _undo(Path(e['layer']), e)
        e['state'] = 'rolled_back'
    rec['rolled_back_at'] = datetime.now(timezone.utc).isoformat()
    _save(record_path, rec)   # a second rollback sees nothing to do
    return {'rolled_back': True, 'layers': [e['scope_id'] for e in todo]}


def _ours(q, rec):
    """Whether a planned file holds only what this run writes (used for interrupted entries)."""
    try:
        if q.name == 'selection.json':
            return json.loads(q.read_text()).get('run_id') == rec['run_id']
        data = package.load(q)
    except Exception:
        return False
    if q.name in (light.LIGHT_RECORD, light.SHEETS_RECORD):
        return isinstance(data, dict) and data.get('kind') in (light.LIGHT_KIND, light.SHEETS_KIND)
    key = q.stem
    if not isinstance(data, dict) or set(data) != {key} or not isinstance(data[key], list):
        return False
    return all(isinstance(r, dict) and 'aipm-light の一括適用' in str(r.get('note', '')) for r in data[key])


def report(rows, root):
    """Markdown for the owner (the dry-run list). Layer names, status and classification only; no private content."""
    root = Path(root)
    rel = lambda p: str(Path(p).relative_to(root)) if str(p).startswith(str(root)) else str(p)
    order = [('add_light', '方式なし → AIPM ライトモードを記録して箱を作る'), ('add_sheets', '一覧の無い AIPM → 2つのシートを足す'),
             ('stop', '止まる（何も書かない）'), ('excluded', '対象外'), ('unchanged', '変えない'), ('skip', 'Layer として数えない')]
    out = ['| 分類 | 件数 |', '|---|---|'] + ['| ' + label + ' | ' + str(sum(1 for r in rows if r['action'] == k)) + ' |' for k, label in order]
    for k, label in order:
        part = [r for r in rows if r['action'] == k]
        if not part or k in ('skip',):
            continue
        out += ['', '## ' + label + '（' + str(len(part)) + '件）', '', '| scope_id | status | Layer | 理由 | 人間の TODO（移す時期） |', '|---|---|---|---|---|']
        for r in sorted(part, key=lambda r: rel(r['layer'])):
            todos = ''
            if k in ('add_light', 'add_sheets'):
                when = {'at_apply': '一括適用のとき', 'next_inception': '次の inception'}[r['migrate_when']]
                todos = str(len(r['human_todos'])) + '件（' + when + '）' + (' ・todo.md の行 ' + str(len(r['todo_md_lines'])) + '件（todo.md は書かない）' if r['todo_md_lines'] else '')
            out.append('| ' + ' | '.join([str(r['scope_id']), str(r['status']), rel(r['layer']), r['reason'] or '', todos]) + ' |')
    return '\n'.join(out) + '\n'


def main(argv=None):
    p = argparse.ArgumentParser(description='AIPM ライトモードの一括適用（既定は dry-run。書くのは --apply のときだけ）')
    p.add_argument('action', choices=['dry-run', 'apply', 'rollback'])
    p.add_argument('--root', default=str(METHOD.parents[2]), help='Flow と .ai-plc を持つリポジトリの root')
    p.add_argument('--todo', help='todo.md（todo.md の行は一覧に出すだけで書かない）')
    p.add_argument('--record', help='apply: 書く run の記録 / rollback: 読む run の記録')
    p.add_argument('--report', help='dry-run: Markdown の一覧の書き先（Layer の外の、呼び出し側が決めたパス）')
    p.add_argument('--digest', help='apply: dry-run の plan digest（本人が承認した一覧のもの。違えば止まる）')
    p.add_argument('--apply', action='store_true', help='apply・rollback で実際に書く（本人が一覧を確かめた後の別承認）')
    a = p.parse_args(argv)
    if a.action == 'dry-run':
        rows = dry_run(a.root, a.todo)
        if a.report:
            Path(a.report).write_text(report(rows, a.root) + '\n- plan digest（apply の --digest に渡す）: `' + plan_digest(rows) + '`\n')
        counts = {}
        for r in rows:
            counts[r['action']] = counts.get(r['action'], 0) + 1
        print(json.dumps({'writes': False, 'counts': counts, 'layers': len(rows), 'plan_digest': plan_digest(rows)}, ensure_ascii=False))
        return 0
    if a.action == 'apply':
        if not a.apply or not a.record or not a.digest:
            print(json.dumps({'error': 'apply needs --apply, --record and --digest (the plan digest of the dry-run list the owner approved)'}, ensure_ascii=False))
            return 2
        try:
            rec = apply(a.root, a.record, approved_digest=a.digest, todo_md=a.todo)
        except (ValueError, OSError) as ex:
            print(json.dumps({'error': str(ex)}, ensure_ascii=False))
            return 2
        print(json.dumps({'applied': len(rec['layers']), 'stopped': rec.get('stopped')}, ensure_ascii=False))
        return 0 if not rec.get('stopped') else 1
    if not a.record:
        print(json.dumps({'error': 'rollback needs --record'}, ensure_ascii=False))
        return 2
    try:
        out = rollback(a.record, apply=a.apply)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as ex:
        print(json.dumps({'error': type(ex).__name__ + ': ' + str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
