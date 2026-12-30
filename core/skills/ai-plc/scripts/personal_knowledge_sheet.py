"""Shared pieces of the stakeholders-sheet path into the owner's private knowledge store.

Used by the ordinary entry (personal_knowledge_entry.py) and by the collecting tool
of the PM add-on (.claude/skills/aipm-guided/stakeholder_collect.py), so the two never disagree on:

  - the category of a consult (work / private / undecided), from the selected Layer's classification
  - the category of a sheet row, and the rows the owner must be asked about (conflict, none, mixed)
  - the sentence a row becomes (relation, contact), the word check on it, the key and the source of the event
  - which Layers there are under a root and which scope_id each has

Nothing here opens the store, and nothing here takes a sentence from a caller: every sentence is built from the sheet.
Collecting works only where the PM add-on is installed: the sheet, the module that finds it and the collecting tool
come with it. Without it only the category of a consult is used, and asking for a sheet answers that there is none,
whatever range was approved at the setup.
Rule: references/personal-knowledge.md 22.2 and 22.5
"""
from __future__ import annotations

from datetime import date, datetime
import hashlib
import os
from pathlib import Path
import re
import sys
import time

import yaml

import personal_knowledge as pk
from personal_knowledge import require

SCRIPTS = Path(__file__).resolve().parent      # .claude/skills/ai-plc/scripts
REPO = SCRIPTS.parents[3]
METHOD = SCRIPTS.parents[1] / 'aipm-guided'     # the PM add-on, beside this skill

FIELDS = ('relation', 'contact')
ROW_ID = re.compile(r'^S\d+$')
SCOPE_ID = re.compile(r'^[a-zA-Z0-9_:-]{1,80}$')   # no dot: a key prefix of one scope never matches another scope
DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')
UNKNOWN = {'', '[unknown]', '未定', '未確定', 'tbd'}
ROW_CATEGORIES = ('work', 'private')
MIXED = 'mixed'   # registers contract v6: one row holds work and private together; the owner is asked
NOT_LAYERS = {'Documents', 'Context', 'Sheets', 'Workspace', 'Runtime', 'Agents', 'archive', 'Archived', 'backup', 'node_modules'}
# What is never collected (personal-knowledge.md 22.5, items 3 and 4): on top of
# the store's own check (pk.sensitive_content). A word list cannot close this (a paraphrase passes).
EXCLUDED = re.compile(r'評価|人事|査定|報酬|給与|給料|年収|賞与|ボーナス|昇格|降格|異動|解雇|契約金額|金額|守秘|秘密保持|機密保持|'
                      r'(?<![a-z])NDAs?(?![a-z])|トークン|(?<![a-z])tokens?(?![a-z])|鍵|パスコード|パスワード|'
                      r'病|入院|通院|診断|治療|療養|妊娠|障害|メンタル|'
                      r'[0-9一二三四五六七八九十百千][0-9,一二三四五六七八九十百千]*(?:万|億|千)|[0-9][0-9,]*円|[¥$￥][0-9]|'
                      r'salary|bonus|payroll|health|medical|pregnan|performancereview|(?<![a-z])hr(?![a-z])|'
                      r'password|passwd|account|address|secret|[0-9]{2,4}-[0-9]{3,4}', re.I)
SEPARATORS = re.compile(r'[・･·•‧∙‐-―ー_/／|｜,，、.．-]')


# A Layer without a classification is read as private when its name, Goal or folder holds one of these words. Only ever
# towards private; a word list cannot find every private Layer, so the classification is what should be written.
PRIVATE_WORDS = re.compile(
    r'家計|保険|確定申告|納税|税金|税務|転職|人事|査定|給与|給料|年収|報酬|健康|病院|医療|通院|子ども|子供|受験|パスワード|'
    r'貯金|資産運用|資産管理|口座|個人情報|家族|離婚|借金|ローン|年金|相続|投資|株式|退職|お金|家賃|銀行|本人専用|'
    r'(?<![A-Za-z])(?:finance|tax|salary|insurance|payroll|career|personal|household|bank)(?![A-Za-z])|'
    r'(?<![A-Za-z])(?-i:NDA)(?![A-Za-z])', re.I)


def _method():
    """The aipm-guided module that knows where a box keeps its sheet (imported on first use)."""
    if str(METHOD) not in sys.path:
        sys.path.insert(0, str(METHOD))
    import ops
    return ops


def _parents(layer):
    """Parent Layers of a SubLayer (.../X/sublayers/Y -> .../X), nearest first."""
    out, p = [], Path(layer)
    while p.parent.name == 'sublayers':
        p = p.parent.parent
        out.append(p)
    return out


def _private_by_words(layer, intent):
    """Whether the name, the Goal or the folder of this Layer, or of a Layer above it, holds a private word."""
    layer = Path(layer).absolute()
    try:
        folder = str(layer.relative_to(REPO))
    except ValueError:
        folder = layer.name
    texts = [folder]
    for it in [intent] + [intent_of(p) for p in _parents(layer)]:
        goal = (it or {}).get('goal')
        texts += [str(x) for x in ((it or {}).get('scope_name'), (it or {}).get('display_name'),
                                   goal.get('description') if isinstance(goal, dict) else goal) if x]
    return any(PRIVATE_WORDS.search(t) for t in texts)


def _affiliation(intent):
    cl = intent.get('classification')
    aff = cl.get('affiliation') if isinstance(cl, dict) else None
    return aff.strip() if isinstance(aff, str) and aff.strip() else None


def _text(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()[:10]
    return v.strip() if isinstance(v, str) else None


def _unknown(v):
    return v is None or v.strip().lower() in UNKNOWN


def load_yaml(path):
    with open(path, encoding='utf-8') as fh:
        return yaml.safe_load(fh)


def intent_of(layer):
    try:
        it = load_yaml(Path(layer) / 'intent.yaml')
    except (OSError, yaml.YAMLError, UnicodeError):
        return None
    return it if isinstance(it, dict) else None


# ---- the word check -------------------------------------------------------------------------------------------------

def _forms(s):
    """The shapes a text is checked in: as written, marks removed with spaces kept as one, with no spaces, and with the
    separators taken out too (so a word split by a dot or a space is still seen)."""
    base = pk.strip_marks(s.replace('\n', ' ').replace('\r', ' ').replace('\t', ' '))
    one = re.sub(r'\s+', ' ', base).strip()
    none = re.sub(r'\s+', '', base)
    return (s, one, none, SEPARATORS.sub('', none))


def blocked_word(sentence, *made):
    """'sensitive' / 'excluded' when the sentence holds what must not be handed over, else None. The word itself is not
    returned. The store's own check is run over the sentence and over `made`, the strings built for the store (location,
    source id, key); then every shape of the sentence against both word lists."""
    if pk.sensitive_content([sentence, *made]) or any(pk.SENSITIVE.search(f) for f in _forms(sentence)):
        return 'sensitive'
    return 'excluded' if any(EXCLUDED.search(f) for f in _forms(sentence)[1:]) else None


# ---- Layers ---------------------------------------------------------------------------------------------------------

_LAYERS = {}   # {root: (time, [layer])}: one walk serves the rows of one run


def clear_cache():
    _LAYERS.clear()


def layers_under(root):
    """Layers (folders with an intent.yaml) under root, the root itself included; copies kept inside a Layer are skipped
    (Documents, Context, …, and folders that start with _ or .). Links are not followed."""
    root = Path(root).absolute()
    if not root.is_dir():
        raise ValueError('not a folder: ' + str(root))
    hit = _LAYERS.get(str(root))
    if hit is not None and time.monotonic() - hit[0] < 30:
        return list(hit[1])
    out = []
    for here, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in NOT_LAYERS and not d.startswith(('_', '.')))
        q = Path(here) / 'intent.yaml'
        if 'intent.yaml' in files and q.is_file() and not q.is_symlink():
            out.append(Path(here))
    out.sort()
    _LAYERS[str(root)] = (time.monotonic(), out)
    return list(out)


def scope_of(layer):
    it = intent_of(layer)
    return it.get('scope_id') if it is not None else None


def layers_with_scope(root, scope_id):
    return [q for q in layers_under(root) if scope_of(q) == scope_id]


# ---- categories -----------------------------------------------------------------------------------------------------

def consult_category(layer_path):
    """'work' / 'private' / 'undecided' for a consult inside this Layer. The Layer's own classification
    decides: a business Layer is work even when its name or Goal holds a confidential word. Only a Layer without a
    classification falls back to the word estimate, and only towards private. Never 'plan' (that is the entry's)."""
    if layer_path is None:
        return 'undecided'
    layer = Path(layer_path)
    it = intent_of(layer)
    if it is None:
        return 'undecided'
    aff = _affiliation(it)
    if aff is not None:
        return 'private' if aff == 'private' else 'work'
    return 'private' if _private_by_words(layer, it) else 'undecided'


def layer_category(layer):
    """('private' | 'work' | None, reason) for the ROWS of this Layer's sheet: a confidential word
    in the name or Goal makes the rows private before the classification is looked at. The reason names no word."""
    it = intent_of(layer)
    if it is None:
        return None, 'the intent cannot be read'
    if _private_by_words(layer, it):
        return 'private', 'the Layer (or a parent) is private or confidential by its name or Goal'
    aff = _affiliation(it)
    if aff is not None:
        return ('private', 'classification.affiliation: private') if aff == 'private' else ('work', 'classification.affiliation is a business')
    return None, 'the Layer has no classification'


def row_category(row, lcat, place=None):
    """(category, where it came from, None) or (None, None, why the owner must be asked). `place` is the owner's answer
    ('work' / 'private'); it counts only for a row the owner is asked about — a row whose category is settled by the
    sheet and the Layer cannot be moved by a caller."""
    raw = row.get('category')
    rcat = raw if raw in ROW_CATEGORIES else None
    if raw == MIXED:
        ask = 'the row is marked mixed: work and private in one row (the owner chooses: private, work or exclude, or splits the row)'
    elif rcat is not None and lcat is not None and rcat != lcat:
        ask = 'the row and the Layer disagree on work / private (the owner chooses: private, work or exclude)'
    elif rcat is None and lcat is None:
        ask = 'neither the row nor the Layer says work or private (the owner chooses)'
    else:
        ask = None
    if ask is None:
        return (rcat, 'row', None) if rcat is not None else (lcat, 'layer', None)
    if place in ROW_CATEGORIES:
        return place, 'owner', None
    return None, None, ask


PLACES = ('private', 'work', 'exclude')


def read_answers(path):
    """{(scope_id, row id): 'private' | 'work' | 'exclude'}: the owner's answers for the rows that were asked, from the
    one file this environment keeps them in (scope_id, row id and place only). No file: no answers."""
    path = Path(path)
    if not path.exists():
        return {}
    require(path.is_file() and not path.is_symlink(), 'answers_invalid')
    try:
        d = load_yaml(path)
    except (OSError, yaml.YAMLError, UnicodeError):
        raise pk.KnowledgeError('answers_invalid') from None
    rows = d.get('answers') if isinstance(d, dict) and set(d) <= {'answers'} else None
    require(isinstance(rows, list) and all(
        isinstance(r, dict) and set(r) == {'scope_id', 'row', 'place'} and isinstance(r['scope_id'], str) and
        isinstance(r['row'], str) and r['place'] in PLACES for r in rows), 'answers_invalid')
    require(len({(r['scope_id'], r['row']) for r in rows}) == len(rows), 'answers_invalid')   # one answer per row
    return {(r['scope_id'], r['row']): r['place'] for r in rows}


# ---- the sheet ------------------------------------------------------------------------------------------------------

def sheet_of(layer):
    """(path of the stakeholders sheet, None) or (None, why there is none)."""
    try:
        ops = _method()
    except ImportError:
        return None, 'the PM add-on (aipm-guided) is not installed'
    try:
        files = ops._files(layer)[2]
    except Exception as ex:   # a Layer without a box, a held selection, a broken record: skipped with the reason
        return None, 'no box to read: ' + type(ex).__name__
    q = files.get('stakeholders')
    if q is None:
        return None, 'the box has no stakeholders sheet'
    if not q.is_file():
        return None, 'the stakeholders sheet is missing'
    return q, None


def rows_of(layer):
    """(sheet path, rows, None) or (None, None, why the sheet cannot be read)."""
    sheet, why = sheet_of(layer)
    if sheet is None:
        return None, None, why
    try:
        data = load_yaml(sheet)
    except (OSError, yaml.YAMLError, UnicodeError):
        return None, None, 'the stakeholders sheet is unreadable'
    rows = data.get('stakeholders') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None, None, 'the stakeholders sheet has no row list'
    return sheet, rows, None


def row_problem(rows, row):
    """Why this row cannot be collected until the sheet is fixed, or None."""
    if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not ROW_ID.fullmatch(row['id']):
        return 'a row without a usable id (fix the sheet)'
    if sum(1 for r in rows if isinstance(r, dict) and r.get('id') == row['id']) > 1:
        return 'two rows of the sheet share this id (fix the sheet: one id, one person)'
    name, role = _text(row.get('name')), _text(row.get('role'))
    if _unknown(name) or _unknown(role):
        return 'name or role is not settled (fix the sheet, then collect again)'
    used = [v for v in (name, role, _text(row.get('organization')), _text(row.get('involvement')), _text(row.get('contact'))) if v]
    if any('\n' in v or '\r' in v for v in used):
        return 'a field of the row runs over lines (fix the sheet: one line each)'
    return None


def relation(row):
    """The one sentence a row becomes: name（organization）：role。involvement, and （外れた） for an inactive row."""
    name, role = _text(row.get('name')), _text(row.get('role'))
    org, how = _text(row.get('organization')), _text(row.get('involvement'))
    s = name + ('（' + org + '）' if org else '') + '：' + role
    if how:
        s += '。' + how
    if row.get('status') == 'inactive':
        s += '（外れた）'
    return s


def field_sentence(row, field):
    """The text of one field of a row, or None when the row has nothing for it. interest, influence and note are never
    read into a sentence."""
    if field == 'relation':
        return relation(row)
    if field == 'contact':
        v = _text(row.get('contact'))
        return None if _unknown(v) else v
    raise ValueError('unknown field')


def key_of(category, scope_id, row_id, field='relation'):
    return 'stakeholder.' + category + '.' + scope_id + '.' + row_id + '.' + field


def person_ref(name):
    """The value a person is matched by across Layers and rows (and blocked by, after a forget): made from the name
    without spaces. A different spelling of the same person gives a different value."""
    return hashlib.sha256(re.sub(r'\s+', '', name).encode('utf-8')).hexdigest()[:12]


def sha(sentence):
    return hashlib.sha256(sentence.encode('utf-8')).hexdigest()


def row_day(row):
    day = _text(row.get('updated_on'))
    return day if isinstance(day, str) and DAY.fullmatch(day) else None


def build_event(action, key, sentence, scope_id, row_id, field, day, sheet_name, owner_id, purpose, version):
    """The event of one field of one row. `version` is the version this write makes, so a sentence that returns to an
    earlier wording is a new source, not a conflict with the old one."""
    stamp = None if day is None else day + 'T00:00:00+00:00'
    return {'action': action, 'key': key, 'value': sentence, 'kind': 'situation', 'risk': 'third_party',
            'interpretation': '', 'confirmation': 'explicit', 'purposes': [purpose],
            'source': {'id': ':'.join(('sheet', scope_id, row_id, field, day or 'nodate', sha(sentence)[:8], 'v' + str(version))),
                       'author_id': owner_id, 'subject': 'other', 'nature': 'assertion', 'original': sentence,
                       # the Layer by its scope_id, not its path: a folder name can hold a private word
                       'location': scope_id + '/' + sheet_name + '#' + row_id,
                       'date_precision': 'unknown' if day is None else 'day', 'observed_at': stamp}}


def read_row(layer, row_id):
    """(sheet path, row) of one collectable row. Fixed error codes, no content."""
    sheet, rows, why = rows_of(layer)
    require(sheet is not None, 'sheet_unavailable')
    found = [r for r in rows if isinstance(r, dict) and r.get('id') == row_id]
    require(bool(found), 'row_not_found')
    require(row_problem(rows, found[0]) is None, 'row_not_collectable')
    return sheet, found[0]

