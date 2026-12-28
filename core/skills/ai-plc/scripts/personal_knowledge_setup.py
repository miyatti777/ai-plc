"""First setup, renewal and approvals of the private knowledge store (references/personal-knowledge.md).

An experimental feature: plain text guarded only by file permissions, with a check for secrets that is not complete.

  status    where the store is, whether it is set up, the approved range and its period (no record is read)
  init      make the store: one 0700 folder in the user's home, two empty record files, the approval, the binding
  renew     a new period, and the range (destinations, health, stakeholders sheets), by a new approval
  approve   write down one approval of the user (for grant / revoke / purge-scope) and print its reference
  recover   finish a write that was cut off (after `recovery_required`)

Without --yes, init / renew / approve / recover only show what would be done. The user's own words are read from stdin
and kept in approvals.md inside the store, never in a project. This tool cannot check that the words are the user's:
run it with --yes only after the user said so in this conversation. The records are plain text protected by file
permissions; there is no key or password here, and none may be stored: words that carry one are refused, by a check of
listed words and shapes that cannot find every one.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sys
import uuid

sys.dont_write_bytecode = True

try:
    import personal_knowledge as pk
    import personal_knowledge_entry as entry
except ModuleNotFoundError as exc:   # yaml (pip install pyyaml) or fcntl (Windows is not supported)
    print(json.dumps({'ok': False, 'entry_code': 'module_missing', 'module': exc.name}))
    raise SystemExit(2)
from personal_knowledge import KnowledgeError, encode, require

PURPOSE = 'planning'
APPROVALS = 'approvals.md'
RUNTIME = 'runtime.json'
DEFAULT_DAYS = 180        # how long an approval lasts
DEFAULT_KEEP_DAYS = 90    # how long a record is read when the user states no period
MAX_WORDS = 4000
# Shown with every plan of init / renew, before the user says yes.
NOTICE = ('試験的な機能です。記録は暗号化せず平文で保存し、フォルダとファイルの権限だけで守ります。'
          '入れてはいけない情報の検査は、決まった語と形を見るだけで、完全ではありません。漏れて困る情報は入れないでください。')


def context(destination, instance=None):
    return entry.CurrentContext(
        entry='01-collection', boundary='owner_private', purpose=PURPOSE, processing_destination=destination,
        data_kind='real' if instance is None else 'synthetic', context_provenance='user-asked-for-setup-in-this-dialogue',
        bootstrap_allowed=True, real_profile_allowed=instance is None, owner_present=True)


def store_root(instance=None):
    """A synthetic instance (tests) is a folder given by name; the real store has one fixed place."""
    return entry.real_root() if instance is None else pk.outside_repository(os.path.realpath(instance))


def _missing(root):
    """(the folders of the store that are not there yet, deepest first; the deepest one that is)."""
    missing, p = [], root
    while not os.path.lexists(p):
        missing.append(p)
        p = p.parent
    return missing, p


def _make_root(root):
    """The missing folders of the store, each 0700. An existing folder is never chmod'ed; links are not followed."""
    for q in reversed(_missing(root)[0]):
        with entry.safe_directory(q.parent) as fd:   # opened first, so nothing is made behind a link
            os.mkdir(q.name, 0o700, dir_fd=fd)
        with entry.safe_directory(q) as fd:
            os.fchmod(fd, 0o700)
    with entry.safe_directory(root, private=True) as fd:
        require(not os.listdir(fd), 'store_folder_not_empty')


def _write_new(fd, name, body):
    out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(out, 'wb') as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())


def _words(raw):
    try:
        text = raw.decode('utf-8').replace('\r\n', '\n').strip()
    except UnicodeError:
        raise KnowledgeError('approval_words_invalid') from None
    require(bool(text), 'approval_words_required')
    require(not pk.holds_secret_value(text), 'approval_words_hold_a_secret')
    require(len(text) <= MAX_WORDS and '<!--' not in text and '-->' not in text and '<a id=' not in text and
            not re.search(r'^### ', text, re.M), 'approval_words_invalid')
    return [line.strip() for line in text.split('\n') if line.strip()]


def _approval(kind, about, words, now):
    """(anchor, section). Only the lines of the user's answer start with 利用者の回答:, so a grant can tell what the user
    said from what the tool wrote beside it."""
    anchor = kind + '-' + now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8]
    lines = ['対象: ' + about] + ['利用者の回答: ' + w for w in words]
    return anchor, ('<a id="' + anchor + '"></a>\n### ' + anchor + '\n\n' + entry.APPROVAL_BEGIN + '\n' +
                    '\n'.join(lines) + '\n' + entry.APPROVAL_END + '\n\n')


def _append_approval(root, section):
    with entry.safe_directory(root, private=True) as fd:
        before = entry.read_regular(fd, APPROVALS, private=True)
        require(len(before) + len(section.encode()) <= pk.MAX_BYTES, 'metadata_too_large')
        out = os.open(APPROVALS, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW, dir_fd=fd)
        with os.fdopen(out, 'wb') as stream:
            stream.write(section.encode())
            stream.flush()
            os.fsync(stream.fileno())


def _scope(a, expires=None):
    scope = {'health': a.health, 'stakeholder_sheet': a.stakeholder_sheet,
             'processing_destinations': list(dict.fromkeys(a.destination))}
    return scope if expires is None else {**scope, 'expires_at': expires}


def _about(a, expires, keep_days):
    kinds = ['自分の発言のうち機微でない好み・考え・状況'] + (['自分の健康'] if a.health else []) + \
            (['許可した案件の関係者のシートの行'] if a.stakeholder_sheet else [])
    return ('本人専用の保存先を使う。保存するもの=' + '、'.join(kinds) + '。読み書きする実行環境=' +
            '、'.join(dict.fromkeys(a.destination)) + '。許可の期限=' + expires +
            '。期間を言わなかった記録を読む日数=' + str(keep_days))


def status(instance=None, now=None):
    root = store_root(instance)
    now = now or datetime.now(timezone.utc)
    out = {'store': str(root), 'encrypted': False}
    if not os.path.lexists(root / RUNTIME):
        return {**out, 'state': 'incomplete_setup' if os.path.isdir(root) and os.listdir(root) else 'not_configured'}
    data, _ = entry.load_runtime(root / RUNTIME)
    binding = data.get('operator_binding')
    if not isinstance(binding, dict):
        return {**out, 'state': 'incomplete_setup'}
    expires = binding.get('expires_at')
    return {**out, 'state': 'ready' if now < pk.stamp(expires) else 'expired', 'expires_at': expires,
            'destinations': binding.get('processing_destinations'), 'scopes': binding.get('scopes'),
            'granted_layers': [g['scope_id'] for g in entry._grants(data) if g['status'] == 'active'],
            'recovery_required': os.path.lexists(root / pk.JOURNAL)}


def init(a, words, instance=None):
    root = store_root(instance)
    require(status(instance)['state'] == 'not_configured', 'already_configured_or_incomplete')
    require(1 <= a.days <= entry.MAX_BINDING_DAYS, 'binding_period_invalid')
    require(1 <= a.keep_days <= 3660, 'invalid_storage_ttl')
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=a.days)).isoformat()
    about = _about(a, expires, a.keep_days)
    with entry.safe_directory(_missing(root)[1]):   # a link on the way is refused before the user is asked
        pass
    if not a.yes:
        return {'entry_code': 'plan', 'would': 'init', 'notice': NOTICE, 'store': str(root), 'about': about, 'encrypted': False}
    anchor, section = _approval('setup', about, _words(words), now)
    owner = 'owner-' + uuid.uuid4().hex[:16]
    ref = str(root / APPROVALS) + '#' + anchor
    policy = pk.Policy(root=str(root), owner_id=owner, purpose=PURPOSE, valid_from=now.isoformat(), expires_at=expires,
                       authorization_ref=ref, actions=('initialize',) + entry.PROFILE_ACTIONS,
                       processing_destination=a.destination[0], default_ttl_days=a.keep_days)
    _make_root(root)
    with entry.safe_directory(root, private=True) as fd:
        _write_new(fd, APPROVALS, ('# この保存先についての利用者の承認\n\n' + section).encode())
    pk.Store(policy, pk.Caller(owner, 'owner_private', PURPOSE, a.destination[0])).initialize()
    body = (json.dumps({'data_kind': 'real' if instance is None else 'synthetic', 'authorization_source_ref': ref,
                        'policies_by_purpose': {PURPOSE: asdict(policy)}}, ensure_ascii=False, indent=2) + '\n').encode()
    with entry.safe_directory(root, private=True) as fd:
        _write_new(fd, RUNTIME, body)
    entry.bind_operator(context(a.destination[0], instance), ref, entry.sha(body), synthetic_instance=instance, scope=_scope(a))
    return {'entry_code': 'store_ready', **status(instance)}


def renew(a, words, instance=None):
    root = store_root(instance)
    before = status(instance)
    require(before['state'] in ('ready', 'expired'), 'bootstrap_not_configured')
    require(not before['recovery_required'], 'recovery_required')   # finish the cut-off write under its own range first
    require(1 <= a.days <= entry.MAX_BINDING_DAYS, 'binding_period_invalid')
    data, fingerprint = entry.load_runtime(root / RUNTIME)
    keep = data['policies_by_purpose'][PURPOSE].get('default_ttl_days')
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(days=a.days)).isoformat()
    about = _about(a, expires, keep)
    if not a.yes:
        return {'entry_code': 'plan', 'would': 'renew', 'notice': NOTICE, 'store': str(root), 'about': about}
    anchor, section = _approval('renew', about, _words(words), now)
    _append_approval(root, section)
    out = entry.rebind_operator(context(a.destination[0], instance), str(root / APPROVALS) + '#' + anchor, fingerprint,
                                _scope(a, expires), synthetic_instance=instance)
    return {'entry_code': out['entry_code'], 'store_files_unchanged': out['store_files_unchanged'], **status(instance)}


def approve(a, words, instance=None):
    root = store_root(instance)
    require(status(instance)['state'] == 'ready', 'bootstrap_not_configured')
    lines = _words(words)
    about = _words(a.about.encode())
    require(len(about) == 1, 'approval_words_invalid')
    if not a.yes:
        return {'entry_code': 'plan', 'would': 'approve', 'about': about[0], 'answer_lines': len(lines)}
    anchor, section = _approval('approval', about[0], lines, datetime.now(timezone.utc))
    _append_approval(root, section)
    return {'entry_code': 'approval_recorded', 'authorization_ref': str(root / APPROVALS) + '#' + anchor}


def recover(a, instance=None):
    """Allowed after the period has run out too: the write was permitted when it began, and renew waits for this."""
    state = status(instance)
    require(state['state'] in ('ready', 'expired'), 'bootstrap_not_configured')
    if not a.yes:
        return {'entry_code': 'plan', 'would': 'recover', 'recovery_required': state['recovery_required']}
    last = pk.stamp(state['expires_at']) - timedelta(seconds=1)
    clock = lambda: min(datetime.now(timezone.utc), last)
    resolved = entry.resolve_entry(context(state['destinations'][0], instance), synthetic_instance=instance, clock=clock)
    policy = replace(resolved.policy, actions=('recover',))
    return {'entry_code': 'recovered', **pk.Store(policy, resolved.caller, clock=clock).recover()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='action', required=True)
    for name in ('status', 'init', 'renew', 'approve', 'recover'):
        p = sub.add_parser(name)
        p.add_argument('--synthetic-instance', help='tests only: an isolated folder instead of the real store')
        if name != 'status':
            p.add_argument('--yes', action='store_true', help='do it (the user approved in this conversation)')
        if name in ('init', 'renew'):
            p.add_argument('--destination', action='append', required=True, choices=entry.DESTINATIONS,
                           help='a runtime that may read and write the store (repeat for more)')
            p.add_argument('--days', type=int, default=DEFAULT_DAYS, help='how long this approval lasts (1-366)')
            p.add_argument('--health', action='store_true', help="also keep the user's own health")
            p.add_argument('--stakeholder-sheet', action='store_true',
                           help='also collect stakeholders sheets. Works only with the PM add-on installed: without it this '
                                'only widens the approved range, and nothing can be collected')
        if name == 'init':
            p.add_argument('--keep-days', type=int, default=DEFAULT_KEEP_DAYS,
                           help='how long a record is read when the user states no period')
        if name == 'approve':
            p.add_argument('--about', required=True, help='one line: what is approved (e.g. collect the sheet of a Layer)')
    a = ap.parse_args(argv)
    try:
        instance = a.synthetic_instance
        words = b''
        if a.action == 'approve' or (a.action in ('init', 'renew') and a.yes):
            words = sys.stdin.buffer.read(MAX_WORDS * 4 + 1)
        result = (status(instance) if a.action == 'status' else recover(a, instance) if a.action == 'recover' else
                  {'init': init, 'renew': renew, 'approve': approve}[a.action](a, words, instance))
        print(encode({'ok': True, **result}))
        return 0
    except KnowledgeError as exc:
        print(encode({'ok': False, 'entry_code': str(exc)}))
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError):   # no exception text: it can name a path or a value
        print(encode({'ok': False, 'entry_code': 'setup_failed'}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
