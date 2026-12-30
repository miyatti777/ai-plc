"""Whether the content of a Layer is kept to a local LLM (content_handling: local-only in intent.yaml), its parents included.

The same reading as plc-local and plc-meeting: the value parsed from the YAML decides (however it is written), the text is
looked at as well, and what cannot be made sure of counts as marked. Reads intent.yaml files and, for a parent named only by
its id, the Registry (read only) for where that parent is: the mark in the Registry is a copy, so its absence proves nothing.
Writes nothing."""
from pathlib import Path
import importlib.util, re, sqlite3
import yaml

TEXT_MARK = re.compile(r"""^[^#\n]*:[ \t]*["']?local-only\b""", re.M)
REASON = ('この案件は中身が手元の LLM 限定（content_handling: local-only。{}）なので、成果物・シート・メモの中身を読む・出す操作はしない'
          '（allow_sensitive でも通さない。何も読み出していません・何も書いていません）')


class Held(ValueError):
    """An entry that must not read or show this Layer's content (the CLI answers route: held)."""


def _has_mark(v, seen=()):
    if isinstance(v, str):
        return v.strip().lower().replace('_', '-') == 'local-only'
    if not isinstance(v, (dict, list)) or id(v) in seen:
        return False
    return any(_has_mark(x, (*seen, id(v))) for x in (v.values() if isinstance(v, dict) else v))


def _intent(layer):
    d = yaml.safe_load((layer / 'intent.yaml').read_text(encoding='utf-8'))
    return d if isinstance(d, dict) else {}


def _scope_id(layer):
    return str(_intent(layer).get('scope_id') or '')


def _marked(layer):
    text = (layer / 'intent.yaml').read_text(encoding='utf-8')
    return _has_mark(yaml.safe_load(text)) or bool(TEXT_MARK.search(text))


def _registry(folders):
    """(project root, Registry file) of the nearest folder that has one, or (None, None)."""
    for root in folders:
        for d in (root / '.claude/db', root / '.cursor/db'):
            q = d / 'ai_plc.db'
            if (d / 'aiplc_paths.py').is_file():
                spec = importlib.util.spec_from_file_location('aiplc_paths', d / 'aiplc_paths.py')
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                q = Path(mod.db_path())
            if q.is_file():
                return root, q
    return None, None


def _registry_parent(db, scope):
    """(in the Registry, marked there, the Layer path it names). Missing tables and columns count as nothing."""
    con = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        cols = lambda t: {r[1] for r in con.execute('PRAGMA table_info(' + t + ')')}
        have = cols('projects')
        if 'scope_id' not in have:
            return False, False, None
        row = con.execute('SELECT ' + ('top_page_url' if 'top_page_url' in have else 'NULL') + ' FROM projects WHERE scope_id=?', (scope,)).fetchone()
        mark = {'scope_id', 'content_handling'} <= cols('project_classification') and con.execute(
            "SELECT 1 FROM project_classification WHERE scope_id=? AND content_handling='local-only'", (scope,)).fetchone()
        return bool(row), bool(mark), row[0] if row else None
    finally:
        con.close()


def why(layer):
    """The short reason when this Layer or a parent is marked, or when that cannot be made sure of; None when it is not."""
    try:
        layer = Path(layer).resolve()
        if _marked(layer):
            return 'この案件に印がある'
        ups = [d for d in layer.parents if (d / 'intent.yaml').is_file()]
        parent = str(_intent(layer).get('parent_scope') or '').strip()
        if parent not in ('', 'null', 'None', 'none'):   # none / null written as text is no parent either
            starts = [d for d in ((b / parent).resolve() for b in (layer, *layer.parents)) if (d / 'intent.yaml').is_file()]
            starts += [d for d in ups if _scope_id(d) == parent]
            if not starts:
                root, db = _registry(layer.parents)
                found, mark, top = _registry_parent(db, parent) if db else (False, False, None)
                if mark:
                    return '親の案件に印がある'
                if not found:
                    return '親の案件〔parent_scope〕が見つからず、印があるか確かめられない'
                up = (root / str(top)).resolve() if top and '://' not in str(top) else None
                if up is None or not (up / 'intent.yaml').is_file() or _scope_id(up) != parent:   # no place, moved, or another Layer there
                    return '親の案件〔parent_scope〕の intent.yaml を開けず、印があるか確かめられない。parent_scope に親の Layer のパスを書くと確かめられる'
                starts = [up]
            ups += [d for s in starts for d in (s, *s.parents) if (d / 'intent.yaml').is_file()]
        if any(_marked(d) for d in dict.fromkeys(ups)):
            return '親の案件に印がある'
    except Exception as ex:   # an intent or a Registry that cannot be read: not made sure of
        return '印があるか確かめられない〔' + type(ex).__name__ + '〕'
    return None


def reason(layer):
    """The full reason to answer with, or None."""
    w = why(layer)
    return None if w is None else REASON.format(w)
