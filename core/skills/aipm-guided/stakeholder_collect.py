"""Collect the stakeholders sheets across Layers into the owner's private knowledge store.

Rule:   .claude/skills/ai-plc/references/personal-knowledge.md 22.5 (the sheet-collect entry)

  init   make an isolated synthetic instance (a 0700 folder: an empty store, a binding with the sheet scope, layers/)
  plan   read the sheets under --root and the keys the store holds, and print what would be done, row by row (reads only)
  apply  do the plan through the ordinary entry (personal_knowledge_entry.py), one field of one row at a time
  nudge  say whether to ask the owner to collect again: reads only the run log and the sheets, never the store

This tool never opens the store and never hands a sentence to it. For each row it tells the entry the Layer, the row id,
the field and the operation; the entry reads the sheet itself, checks the owner's grant for that Layer, builds the
sentence and decides. What this tool adds is the comparison with what the store holds (keys, versions and hashes only):

  save     a row the store does not hold                 -> upsert (adopted)
  change   the sentence changed                          -> change (a new version)
  refresh  unchanged                                     -> refresh (90 more days)
  remove   the store holds a row that is no longer collected (gone from the sheet, another category now, caught by the
           word check, or the owner answered exclude)    -> remove (body deleted, key not blocked: it returns with the row)

The owner's answers for the asked rows are kept in one file per environment (stakeholder_answers.yaml: scope_id, row id and
place only; entry.answers_path says where: beside the real store, or in the synthetic instance); the entry reads the same file.

A row carries name, role, organization, involvement (one `relation` sentence) and contact (its own record) — nothing
else of the row. Rows of a Layer the owner has not granted are only counted. A row whose category is unsettled (the row
and the Layer disagree, neither says, or the row is marked mixed) waits for the owner's answer.

The real store is reached only with --real, and then the output holds no sentence, name, hash or path: scope_id, row,
field, verdict, reason and counts only (apply adds the store's answer: status, record id, version, revision — the id
is a random uuid, not made from the text), printed and never written to a file — except one line of the run log after a
real apply: its date, the scope_ids it read and the counts (RUN_LOG; no sentence, name, key or hash).
"""
import argparse, json, os, pwd, re, stat, sys, unicodedata
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / 'ai-plc' / 'scripts'))   # .claude/skills/ai-plc/scripts

MISSING = ('本人専用の保存先の道具（.claude/skills/ai-plc/scripts/ の personal_knowledge.py・personal_knowledge_entry.py・'
           'personal_knowledge_sheet.py）か PyYAML が無いので、関係者のシートは集められません（何も読まず、何も書いていません）。'
           '1つの案件のシートを足す・直す・見るのは /pm-stakeholder でできます')
try:
    import yaml
    import personal_knowledge as pk
    import personal_knowledge_entry as entry
    import personal_knowledge_sheet as sheets
    import local_only
except ImportError:
    if __name__ != '__main__':
        raise
    print(json.dumps({'pass': False, 'available': False, 'nudge': False, 'message': MISSING}, ensure_ascii=False))
    raise SystemExit(0 if sys.argv[1:2] == ['nudge'] else 2)

NOT_SET_UP = ('本人専用の保存先がまだ設定されていないので、集められません（何も書いていません）。使うなら '
              '.claude/skills/ai-plc/references/personal-knowledge.md の「始め方」で、関係者のシートを範囲に入れて（--stakeholder-sheet）設定します。'
              '1つの案件のシートを足す・直す・見るのは /pm-stakeholder でできます')
NOT_SET_UP_CODES = ('root_unavailable_or_link', 'bootstrap_not_configured')
SHARED_SECRET = re.compile('合い?言葉|あいことば')   # a secret the store's own word list does not name
MARKER = 'stakeholder_collect_synthetic.json'
PURPOSE = 'planning'
OWNER = 'synthetic-owner'
OPS = {'save': 'upsert', 'change': 'change', 'refresh': 'refresh', 'remove': 'remove'}
VERDICTS = ('save', 'change', 'refresh', 'remove', 'ask_owner', 'excluded', 'not_handed', 'forgotten_person', 'kept', 'not_read')
try:
    REAL_ROOT = entry.real_root()   # where the real store is
    RUN_LOG = Path(entry.answers_path(None)).parent / 'stakeholder_collect_runs.jsonl'   # beside the owner's answers, outside the repository
except pk.KnowledgeError as ex:   # e.g. the home folder lies in a git working tree: no place for a private store
    if __name__ != '__main__':
        raise
    print(json.dumps({'pass': False, 'available': False, 'nudge': False, 'error': 'KnowledgeError: ' + str(ex)}, ensure_ascii=False))
    raise SystemExit(0 if sys.argv[1:2] == ['nudge'] else 2)
NUDGE_DAYS = 60   # ask again 30 days before a record stops being read (pk.SHEET_TTL_DAYS = 90)
REAL_FIELDS = ('scope_id', 'row', 'field', 'category', 'verdict', 'reason', 'store')   # all a real run may print of an item


class Usage(ValueError):
    """A wrong way to call this tool: the message names no content and is always shown."""


def context(*, real, destination, owner_present):
    """The current context of this run. The runtime (destination) and whether the owner is at the keyboard are declared
    by the caller as facts; the entry refuses a run without the owner."""
    return entry.CurrentContext(entry=entry.SHEET_ENTRY, boundary='owner_private', purpose=PURPOSE,
                                processing_destination=destination, data_kind='real' if real else 'synthetic',
                                context_provenance='owner-named-stakeholder-sheet-collection', bootstrap_allowed=True,
                                real_profile_allowed=bool(real), owner_present=bool(owner_present))


def plan(root, ctx, *, instance=None):
    """The plan for every stakeholders row under root, against what the store holds now. Reads only."""
    root = Path(os.path.realpath(root))
    if not root.is_dir():
        raise ValueError('--root is not a folder: ' + str(root))
    real = instance is None
    if not real:
        instance = str(_synthetic(instance))
    home = Path(os.path.realpath(entry.REAL_LAYER_ROOT)) if real else Path(instance) / 'layers'
    if root != home and home not in root.parents:
        raise ValueError('--root must be under the place this store keeps its Layers (' + ('the repository Flow/' if real else '<instance>/layers') + ')')
    ans = sheets.read_answers(entry.answers_path(instance))
    sheets.clear_cache()
    held = entry.list_for_sheet_collect(ctx, synthetic_instance=instance)
    current = {r['key']: r for r in held['records'] if r['status'] == 'accepted' and r['current']}
    held_keys = sorted({r['key'] for r in held['records']})
    granted = {g['scope_id'] for g in held['grants'] if g['status'] == 'active'}
    blocked = set(held['blocked_persons'])
    found = sheets.layers_under(root)
    scopes = {layer: sheets.scope_of(layer) for layer in found}
    everywhere = [sheets.scope_of(layer) for layer in sheets.layers_under(home)]   # as the entry counts: the whole place, not only --root
    twice = {s for s in scopes.values() if s is not None and everywhere.count(s) > 1}
    layers, items, read_scopes, layer_of = [], [], set(), {}

    for layer in found:
        rel = layer.relative_to(root).as_posix() or '.'
        scope_id = scopes[layer]
        if scope_id in twice:
            layers.append({'layer': rel, 'scope_id': scope_id, 'skipped': 'two Layers share this scope_id (keys would collide)'})
            continue
        sheet, rows, why = sheets.rows_of(layer)
        if sheet is None:
            layers.append({'layer': rel, 'scope_id': scope_id, 'skipped': why})
            continue
        if not isinstance(scope_id, str) or not sheets.SCOPE_ID.fullmatch(scope_id):
            layers.append({'layer': rel, 'scope_id': scope_id, 'skipped': 'scope_id cannot be used in a key'})
            continue
        if local_only.why(layer) is not None:   # what is collected is read by a cloud AI in a later consult
            layers.append({'layer': rel, 'scope_id': scope_id, 'skipped': 'the content of this Layer is kept to a local LLM (content_handling: local-only)'})
            continue
        if scope_id not in granted:   # only the number of rows: the owner sees what a grant would take in
            layers.append({'layer': rel, 'scope_id': scope_id, 'rows': len(rows), 'not_granted': True})
            continue
        lcat, lwhy = sheets.layer_category(layer)
        read_scopes.add(scope_id)
        layer_of[scope_id] = layer
        layers.append({'layer': rel, 'scope_id': scope_id, 'sheet': sheet.relative_to(root).as_posix(), 'rows': len(rows),
                       'layer_category': lcat, 'layer_category_reason': lwhy})
        for r in rows:
            row_id = r.get('id') if isinstance(r, dict) and isinstance(r.get('id'), str) and sheets.ROW_ID.fullmatch(r['id']) else None
            base = {'layer': rel, 'scope_id': scope_id, 'row': row_id}
            problem = sheets.row_problem(rows, r)
            if problem is not None:
                items.append({**base, 'verdict': 'ask_owner', 'reason': problem})
                continue
            asked = ans.get((scope_id, row_id))
            if asked == 'exclude':
                items.append({**base, 'verdict': 'excluded', 'reason': 'the owner chose not to put this row in the private store', 'category_from': 'owner'})
                continue
            cat, src, ask = sheets.row_category(r, lcat, asked)
            if ask is not None:
                items.append({**base, 'verdict': 'ask_owner', 'reason': ask, 'category_row': r.get('category'), 'category_layer': lcat})
                continue
            ref = sheets.person_ref(r['name'].strip())
            if ref in blocked:
                items.append({**base, 'verdict': 'forgotten_person', 'reason': 'the owner said to forget this person: not stored from any Layer or row'})
                continue
            day = sheets.row_day(r)
            for field in sheets.FIELDS:
                sentence = sheets.field_sentence(r, field)
                if sentence is None:
                    continue
                key = sheets.key_of(cat, scope_id, row_id, field)
                item = {**base, 'field': field, 'category': cat, 'category_from': src, 'key': key, 'person_ref': ref}
                items.append(item)
                ev = sheets.build_event('upsert', key, sentence, scope_id, row_id, field, day, sheet.name, OWNER, PURPOSE, 0)
                bad = sheets.blocked_word(sentence, ev['source']['location'], ev['source']['id'], key)
                if len(sentence) > 1024:
                    item.update(verdict='not_handed', reason='the text is longer than the store takes (1024)')
                elif bad == 'sensitive' or SHARED_SECRET.search(re.sub(r'\s', '', unicodedata.normalize('NFKC', sentence))):
                    item.update(verdict='not_handed', reason='the text holds a sensitive word or form (not handed over even under a granted Layer)')
                elif bad == 'excluded':
                    item.update(verdict='not_handed', reason='the text names what the owner excluded: evaluation, personnel, pay, amounts, NDA, health')
                else:
                    item.update(sentence=sentence, sentence_sha256=sheets.sha(sentence))
                    now = current.get(key)
                    if now is None:
                        item.update(verdict='save', reason='a row of a granted Layer the store does not hold: adopted')
                    elif now['value_sha256'] != item['sentence_sha256']:
                        item.update(verdict='change', reason='the text changed since it was collected: a new version')
                    else:
                        item.update(verdict='refresh', reason='unchanged: read for 90 more days from now')
    waiting = {(x['scope_id'], x['row']) for x in items if x['verdict'] == 'ask_owner'}
    wanted = {x['key'] for x in items if x['verdict'] in ('save', 'change', 'refresh')}
    for key in held_keys:
        m = pk.STAKE_KEY.fullmatch(key)
        if key in wanted or m is None:
            continue
        cat, scope_id, row_id, field = m.groups()
        base = {'layer': None, 'scope_id': scope_id, 'row': row_id, 'field': field, 'category': cat, 'key': key}
        if scope_id not in read_scopes:
            items.append({**base, 'verdict': 'not_read', 'reason': 'the Layer was not read this time (outside --root, skipped or not granted): kept as it is'})
        elif (scope_id, row_id) in waiting:
            items.append({**base, 'verdict': 'kept', 'reason': 'the row waits for the owner or a fix of the sheet: what the store holds is kept (its period is not extended)'})
        else:
            items.append({**base, 'layer': layer_of[scope_id].relative_to(root).as_posix() or '.', 'verdict': 'remove',
                          'reason': 'the store holds this row but it is no longer collected (gone, moved to another category, caught by the word check or excluded): deleted with its body; it returns with the row'})
    summary = {'layers': len(layers), 'layers_read': sum(1 for x in layers if 'sheet' in x),
               'layers_not_granted': sum(1 for x in layers if x.get('not_granted')),
               'rows': sum(x.get('rows', 0) for x in layers if 'sheet' in x),
               'rows_not_granted': sum(x.get('rows', 0) for x in layers if x.get('not_granted'))}
    summary.update({v: sum(1 for x in items if x['verdict'] == v) for v in VERDICTS})
    return {'generated_at': datetime.now(timezone.utc).isoformat(), 'root': str(root), 'real': real,
            'layers': layers, 'items': items, 'summary': summary}


def apply(root, ctx, *, instance=None, clock=None):
    """Do the plan through the entry. Each item gets what the entry (and the store behind it) answered."""
    p = plan(root, ctx, instance=instance)
    if instance is not None:
        instance = str(_synthetic(instance))
    root, results = Path(p['root']), []
    for x in p['items']:
        op = OPS.get(x['verdict'])
        if op is None:
            continue
        try:
            out = entry.apply_for_sheet_collect(ctx, str(root / x['layer']), x['row'], x['field'], op,
                                                synthetic_instance=instance, clock=clock)
            out = {k: out[k] for k in ('status', 'id', 'version', 'revision', 'affected_count') if k in out}   # id・revision: to trace a row to the record a consult reads (no receipt on this path)
        except pk.KnowledgeError as ex:   # a fixed code without content
            out = {'status': 'refused', 'code': str(ex)}
        x['store'] = out
        results.append(out['status'])
    p['summary']['store'] = {s: results.count(s) for s in sorted(set(results))}
    if instance is not None:
        p['instance'] = str(instance)
    return p


def run_line(p):
    """The one line a real apply leaves in the run log: date, scope_ids read and counts. No sentence, name, key or hash."""
    at = datetime.fromisoformat(p['generated_at'])
    return {'date': at.astimezone().date().isoformat(), 'at': p['generated_at'],
            'scopes': sorted({x['scope_id'] for x in p['layers'] if 'layer_category' in x}),
            'store': p['summary'].get('store', {}), 'rows_not_granted': p['summary'].get('rows_not_granted', 0)}


KEPT_ALIVE = ('accepted', 'refreshed')   # a run that adopted or refreshed nothing does not restart the nudge's clock


def log_run(p, log=None):
    """Add the run's line, only when the store adopted or refreshed a row. Returns whether a line was written."""
    if not any(p['summary'].get('store', {}).get(s, 0) for s in KEPT_ALIVE):
        return False
    log = Path(log or RUN_LOG)   # looked up at call time: a test that swaps RUN_LOG never reaches the real log
    if not log.parent.is_dir():
        raise ValueError('the run log folder is missing: ' + str(log.parent))
    with open(log, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(run_line(p), ensure_ascii=False, sort_keys=True) + '\n')
    return True


def last_run(log=None):
    try:
        lines = Path(log or RUN_LOG).read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return None
    for line in reversed(lines):
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if (isinstance(x, dict) and isinstance(x.get('date'), str) and isinstance(x.get('scopes'), list)
                and any((x.get('store') or {}).get(k, 0) for k in KEPT_ALIVE)):
            return x
    return None


def nudge(root, *, log=None, today=None):
    """Whether to ask the owner to collect again. Reads the run log and the sheets under root only: never the store or
    the entry, so it can be called where the store must not be touched. Counts rows of the Layers read last time whose
    updated_on is later than that day (a row changed without a new updated_on is not seen; rows waiting for the owner
    or kept are not refreshed by a run and are not counted here either)."""
    today = today or datetime.now().date().isoformat()
    if log is None and not Path(RUN_LOG).parent.is_dir():
        return {'last_collected': None, 'nudge': False, 'reason': 'not_set_up'}   # the private store was never set up here
    last = last_run(log)
    if last is None:
        return {'last_collected': None, 'nudge': True, 'reason': 'never_collected',
                'message': '関係者のシートを本人専用の保存先へ集めた記録がありません。集めますか？'}
    days = max(0, (datetime.fromisoformat(today).date() - datetime.fromisoformat(last['date']).date()).days)
    scopes, changed = set(last['scopes']), 0
    for layer in sheets.layers_under(Path(os.path.realpath(root))):
        if sheets.scope_of(layer) not in scopes:
            continue
        sheet, rows, _ = sheets.rows_of(layer)
        if sheet is None:
            continue
        changed += sum(1 for r in rows if isinstance(r, dict) and (sheets.row_day(r) or '') > last['date'])
    left = pk.SHEET_TTL_DAYS - days
    reasons = [w for w, hit in (('days', days >= NUDGE_DAYS), ('changed_rows', changed > 0)) if hit]
    out = {'last_collected': last['date'], 'days': days, 'expires_in_days': left, 'changed_rows': changed,
           'scopes': len(scopes), 'nudge': bool(reasons), 'reason': '+'.join(reasons) or 'none'}
    if reasons:
        parts = ['前回 %s に集めてから %d 日（あと %d 日で相談に使われなくなる）' % (last['date'], days, max(left, 0))]
        if changed:
            parts.append('許可した案件のシートで前回より後に更新された行が %d 行' % changed)
        out['message'] = '関係者のシート: ' + '。'.join(parts) + '。集めますか？'
    return out


def without_bodies(p):
    """What a run on the real store may show: no sentence, name, hash, key or path."""
    return {'generated_at': p['generated_at'], 'real': True,
            'layers': [{k: x[k] for k in ('scope_id', 'rows', 'not_granted', 'skipped', 'layer_category') if k in x} for x in p['layers']],
            'items': [{k: x[k] for k in REAL_FIELDS if k in x} for x in p['items']], 'summary': p['summary']}


# ---- the synthetic instance (tests only) ---------------------------------------------------------------------------------

def _same_file(a, b):
    try:
        x, y = os.stat(a), os.stat(b)
    except OSError:
        return False
    return (x.st_dev, x.st_ino) == (y.st_dev, y.st_ino)


def _canon(path):
    """The real path with the macOS data-volume prefix taken off (/System/Volumes/Data/Users is /Users)."""
    q = os.path.realpath(Path(path).absolute())
    pre = '/System/Volumes/Data'
    if q == pre or q.startswith(pre + '/'):
        q = q[len(pre):] or '/'
    return Path(q)


def _fold(p):
    return [unicodedata.normalize('NFC', x).casefold() for x in p.parts]


def near_real_store(path):
    """True when the path is the real store, inside it, or a folder that holds it — by case-folded names and by the files
    themselves (device and inode): a path spelled differently can be the same folder."""
    q, real = _canon(path), _canon(REAL_ROOT)
    a, b = _fold(q), _fold(real)
    return a[:len(b)] == b or b[:len(a)] == a or any(_same_file(p, real) for p in [q, *q.parents])


def temp_roots():
    """The only places a synthetic instance may be made: the machine's own temporary folders, by fixed names — never
    $TMPDIR, which a caller can point anywhere. A root that is the home folder, the repository or the real store (or
    holds one of them, or lies inside one) is dropped."""
    names = ['/private/tmp', '/tmp']
    try:
        names.append(os.confstr(65537))   # macOS _CS_DARWIN_USER_TEMP_DIR: /var/folders/…/T/ (the name is not in Python's table)
    except (ValueError, OSError, AttributeError):
        names.append('/var/tmp')
    keep_out = [_canon(pwd.getpwuid(os.getuid()).pw_dir), _canon(REPO), _canon(REAL_ROOT)]
    roots = []
    for n in names:
        if not n:
            continue
        r = _canon(n)
        a = _fold(r)
        if len(r.parts) < 2 or not r.is_dir() or any(a[:len(_fold(k))] == _fold(k) or _fold(k)[:len(a)] == a for k in keep_out):
            continue
        if r not in roots:
            roots.append(r)
    return roots


def _instance(path):
    """The folder of a synthetic instance. It may only be under one of temp_roots() (an allow-list: the real store, the
    home folder and the repository are never under them, so no spelling of a path can reach them), and never near the
    real store."""
    q = _canon(path)
    roots = temp_roots()
    under = any(_fold(q)[:len(r.parts)] == _fold(r) and len(q.parts) > len(r.parts) for r in roots)
    if not under or near_real_store(q):
        raise ValueError('a synthetic instance must be under a temporary folder of this machine (' + ', '.join(map(str, roots)) + '), never the real store (nothing written)')
    return q


def _plain_file(q):
    """The bytes of a regular file that is not a link (never followed), owned by this user."""
    fd = os.open(q, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
            raise ValueError('not a plain file of this user: ' + q.name)
        return os.read(fd, st.st_size + 1)
    finally:
        os.close(fd)


SOURCES = 'approval.md'


def init(instance, *, destinations=entry.DESTINATIONS, days=30):
    """A synthetic instance: <instance>/ (0700) with the marker, an empty store, runtime.json bound with the sheet scope,
    layers/ (the only place its Layers may be) and the synthetic approval the binding and the grants point to."""
    q = _instance(instance)
    if q.exists():
        raise ValueError('the synthetic instance already exists: ' + str(q) + ' (nothing written)')
    os.makedirs(q, mode=0o700)
    os.chmod(q, 0o700)
    os.makedirs(q / 'layers', mode=0o700)
    with open(q / MARKER, 'x', encoding='utf-8') as fh:
        json.dump({'data_kind': 'synthetic', 'made_by': 'stakeholder_collect.py init'}, fh)
    source = q / SOURCES
    with open(source, 'x', encoding='utf-8') as fh:
        fh.write('<a id="grant"></a>\n### Grant\n\n' + entry.APPROVAL_BEGIN + '\nSynthetic owner: planning, low-risk and the '
                 'stakeholders sheets of the Layers named below.\n' + entry.APPROVAL_END + '\n\n<a id="bootstrap"></a>\n### Bootstrap\n\n' +
                 entry.APPROVAL_BEGIN + '\nSynthetic operator approves this local binding.\n' + entry.APPROVAL_END + '\n')
    os.chmod(source, 0o600)
    now = datetime.now(timezone.utc)
    policy = pk.Policy(root=str(q), owner_id=OWNER, purpose=PURPOSE, valid_from=(now - timedelta(days=1)).isoformat(),
                       expires_at=(now + timedelta(days=days)).isoformat(), authorization_ref='synthetic',
                       actions=('initialize',) + entry.PROFILE_ACTIONS, processing_destination=destinations[0], default_ttl_days=30)
    made = pk.Store(policy, pk.Caller(OWNER, 'owner_private', PURPOSE, destinations[0])).initialize()
    runtime = q / 'runtime.json'
    fd = os.open(runtime, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
        json.dump({'data_kind': 'synthetic', 'authorization_source_ref': str(source) + '#grant',
                   'policies_by_purpose': {PURPOSE: asdict(policy)}}, fh, ensure_ascii=False)
    ctx = context(real=False, destination=destinations[0], owner_present=True)
    entry.bind_operator(ctx, str(source) + '#bootstrap', entry.sha(runtime.read_bytes()), synthetic_instance=str(q),
                        scope={'stakeholder_sheet': True, 'processing_destinations': list(destinations)})
    return {'instance': str(q), 'layers': str(q / 'layers'), **made}


def grant_source(instance, scope_ids, name='grants.md', anchor='grant-1'):
    """Tests only: a synthetic owner's statement naming the Layers, appended to <instance>/<name>; returns the reference."""
    q = _synthetic(instance) / name
    text = ('<a id="' + anchor + '"></a>\n### ' + anchor + '\n\n' + entry.APPROVAL_BEGIN + '\nSynthetic question: may these sheets be collected?\n'
            '本人の回答: the stakeholders sheets of ' + ', '.join(scope_ids) + ' may be collected.\n' + entry.APPROVAL_END + '\n\n')
    fd = os.open(q, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as fh:
        fh.write(text)
    return str(q) + '#' + anchor


def _synthetic(instance):
    q = _instance(instance)
    try:
        mark = json.loads(_plain_file(q / MARKER).decode('utf-8'))
    except (OSError, ValueError):
        mark = None
    if not isinstance(mark, dict) or mark.get('data_kind') != 'synthetic':
        raise ValueError('not a synthetic instance made by init (no marker; nothing written)')
    return q


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('action', choices=['plan', 'init', 'apply', 'nudge'])
    ap.add_argument('--root', help='plan / apply: the folder that holds the Layers to read (given every time; no default). '
                                   'Synthetic: under <instance>/layers. Real: under the repository Flow/')
    ap.add_argument('--synthetic-instance', help='init / plan / apply: the isolated test instance')
    ap.add_argument('--real', action='store_true', help='plan / apply: the owner\'s real store (output without any body; never with --synthetic-instance)')
    ap.add_argument('--destination', choices=entry.DESTINATIONS, help='the runtime this is really run in (required with --real)')
    ap.add_argument('--owner-present', action='store_true', help='the owner is in this dialogue and asked for this collection by name')
    ap.add_argument('--today', help='nudge: the day to count from (YYYY-MM-DD; default: today)')
    ap.add_argument('--log', help='nudge: the run log to read (default: RUN_LOG)')
    ap.add_argument('--out', help='synthetic plan / apply: write the plan JSON here instead of printing it')
    a = ap.parse_args(argv)
    try:
        if a.action == 'init':
            if not a.synthetic_instance or a.real:
                raise Usage('init needs --synthetic-instance (and never --real)')
            result = init(a.synthetic_instance)
        elif a.action == 'nudge':
            if not a.root or a.real or a.synthetic_instance or a.out:
                raise Usage('nudge needs --root and reads only the run log and the sheets (no --real, --synthetic-instance or --out)')
            result = nudge(a.root, log=a.log, today=a.today)
        else:
            if not a.root:
                raise Usage(a.action + ' needs --root')
            if bool(a.real) == bool(a.synthetic_instance):
                raise Usage(a.action + ' needs exactly one of --synthetic-instance and --real')
            if a.real and (not a.destination or a.out):
                raise Usage('--real needs --destination and prints its result (no --out: nothing of a real run is written to a file)')
            instance = None if a.real else str(_synthetic(a.synthetic_instance))
            ctx = context(real=a.real, destination=a.destination or entry.DESTINATIONS[1], owner_present=a.owner_present)
            run = apply if a.action == 'apply' else plan
            result = run(a.root, ctx, instance=instance)
            if a.real:
                shown = without_bodies(result)
                if a.action == 'apply':   # the store is already written: a failed log line must not hide its answer
                    try:
                        shown['run_log'] = 'written' if log_run(result) else 'skipped: nothing was adopted or refreshed'
                    except (OSError, ValueError) as ex:
                        shown['run_log'] = 'failed: ' + type(ex).__name__
                result = shown
    except (pk.KnowledgeError, Usage) as ex:   # a fixed code or a usage message: no content
        guide = {'message': NOT_SET_UP} if a.real and str(ex) in NOT_SET_UP_CODES else {}
        print(json.dumps({'pass': False, 'error': type(ex).__name__ + ': ' + str(ex), **guide}, ensure_ascii=False))
        return 1
    except (ValueError, OSError, KeyError, TypeError) as ex:
        print(json.dumps({'pass': False, 'error': type(ex).__name__ + ': ' + (type(ex).__name__ if a.real else str(ex))}, ensure_ascii=False))
        return 1
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if a.out:
        if near_real_store(a.out):
            print(json.dumps({'pass': False, 'error': '--out is never written in or around the real store (nothing written)'}, ensure_ascii=False))
            return 1
        with open(a.out, 'x', encoding='utf-8') as fh:
            fh.write(text + '\n')
        print(json.dumps({'pass': True, 'out': a.out, 'summary': result.get('summary')}, ensure_ascii=False))
    else:
        print(text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
