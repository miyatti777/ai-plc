"""AIPLC ordinary entry resolver for a once-approved private local operator.

The formal AI skill supplies CURRENT context separately from extracted events.
This is a cooperative same-OS-user operational boundary, not human authentication.
No watcher/model service, profile discovery, migration, or background collection.
"""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid

from personal_knowledge import (BEGIN, Caller, END, FILES, HEALTH_PREFIX, JOURNAL, KnowledgeError, LOCK, MAX_BYTES,
                                Policy, STAKE_PREFIX, Store, encode, outside_repository, require, stamp, token)
import personal_knowledge_sheet as sheets

SCHEMA = 3   # an earlier binding is held as rebind_required: scopes, destinations and a new period need a new approval
ENTRY_SCOPE = ('01-collection', '04-operation', 'plc-consult', 'plc-brief', 'plc-backfill')   # the conversation entries
WRITE_ENTRIES = ('01-collection', '04-operation', 'plc-backfill')
SHEET_ENTRY = 'sheet-collect'   # personal-knowledge.md 22.5: the stakeholders sheets, never a conversation
# The planning consults (personal-knowledge.md 22.1): no Layer, always the `plan` category, the owner at the keyboard,
# and the only thing they may write is the owner's own health said in that conversation.
PLAN_ENTRIES = ('ppm-consult', 'ppm-plan')
KNOWN_ENTRIES = ENTRY_SCOPE + PLAN_ENTRIES + (SHEET_ENTRY,)
PROFILE_ACTIONS = ('select', 'upsert', 'change', 'correct', 'withdraw', 'forget')
MANAGE_ACTION = 'manage'
SHEET_ACTIONS = ('sheet-list', 'sheet-apply', 'grant', 'revoke', 'forget-person', 'purge-scope')
SHEET_CORE_ACTIONS = ('upsert', 'change', 'refresh', 'remove', 'remove_prefix', 'forget_person', 'list_keys')
ENTRY_ACTIONS = {**{e: ('resolve',) + PROFILE_ACTIONS + (MANAGE_ACTION,) for e in ENTRY_SCOPE},
                 # purge-scope here is for the health scope only (a binding may have the sheet entry switched off)
                 **{e: ('resolve',) + PROFILE_ACTIONS + ('purge-scope',) for e in PLAN_ENTRIES},
                 SHEET_ENTRY: ('resolve',) + SHEET_ACTIONS}
DESTINATIONS = ('current-codex', 'claude-code', 'cursor')   # the actual runtime is declared; never a value that is not the fact
SCOPES = ('health', 'stakeholder_sheet')
SCOPE_PREFIX = {'health': HEALTH_PREFIX, 'stakeholder_sheet': STAKE_PREFIX}
ACTIVE_MODE = 'owner_private_planning'
MAX_BINDING_DAYS = 366
GRANT_STATES = ('active', 'revoking', 'revoked')
# This file is <project>/.claude/skills/ai-plc/scripts/ (or .cursor/skills/...): the project's own Flow/.
REAL_LAYER_ROOT = Path(__file__).resolve().parents[4] / 'Flow'
# The owner's answers for the asked rows (conflict, none, mixed): scope_id, row id and place only. One fixed file per
# environment (beside the store), read by this entry itself — a caller cannot hand an answer in.
ANSWERS_NAME = 'stakeholder_answers.yaml'
APPROVAL_BEGIN = '<!-- AI-PLC-PK-APPROVAL-BEGIN -->'
APPROVAL_END = '<!-- AI-PLC-PK-APPROVAL-END -->'


def real_root():
    """The one folder of the real store: in the user's home, never in a project. It cannot be set by a caller, and a
    folder that lies in a git working tree is refused (a commit there would publish the records)."""
    base = ('Library/Application Support/AI-PLC' if sys.platform == 'darwin' else '.local/share/ai-plc')
    return outside_repository(Path.home() / base / 'personal-knowledge')


def answers_path(synthetic_instance=None):
    return (real_root() if synthetic_instance is None else Path(os.path.realpath(synthetic_instance))) / ANSWERS_NAME


@dataclass(frozen=True)
class CurrentContext:
    # From the actual current request/selected Layer/operator mode, NOT event text.
    entry: str
    boundary: str
    purpose: str
    processing_destination: str
    data_kind: str
    context_provenance: str
    bootstrap_allowed: bool
    read_allowed: bool = True
    write_allowed: bool = True
    real_profile_allowed: bool = False
    explicit_ban: bool = False
    # The Layer actually selected in this consult (None: no Layer). The entry reads its classification itself.
    layer_path: str | None = None
    # A dialogue with the owner at the keyboard. Required for the sheet-collect entry and the planning entries.
    owner_present: bool = False


@dataclass(frozen=True)
class Resolved:
    policy: Policy
    caller: Caller
    runtime_path: Path
    runtime_sha256: str
    binding_id: str
    provenance: dict
    scopes: dict
    grants: tuple


def sha(value):
    return hashlib.sha256(value).hexdigest()


@contextlib.contextmanager
def safe_directory(path, *, private=False):
    path = Path(path)
    require(path.is_absolute() and '..' not in path.parts, 'absolute_root_required')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            for component in path.parts[1:]:
                nxt = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = nxt
        except OSError:
            raise KnowledgeError('root_unavailable_or_link') from None
        if private:
            st = os.fstat(fd)
            require(st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700,
                    'root_owner_or_permissions')
        yield fd
    finally:
        os.close(fd)


def read_regular(fd, name, *, private=False):
    try:
        f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except OSError:
        raise KnowledgeError('metadata_unavailable_or_link') from None
    try:
        st = os.fstat(f)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1,
                'metadata_owner_or_link')
        require(not (stat.S_IMODE(st.st_mode) & 0o022), 'metadata_writable_by_others')
        if private:
            require(stat.S_IMODE(st.st_mode) == 0o600, 'metadata_permissions')
        require(st.st_size <= MAX_BYTES, 'metadata_too_large')
        with os.fdopen(f, 'rb', closefd=False) as stream:
            result = stream.read(MAX_BYTES + 1)
        require(len(result) <= MAX_BYTES, 'metadata_too_large')
        return result
    finally:
        os.close(f)


def source_excerpt(reference):
    """Read only a registered local management source, hash its bounded grant.

    The grant is what stands between the approval delimiters after an HTML
    anchor. No URL fetch or execution.
    """
    return sha(source_text(reference).encode('utf-8'))


def source_text(reference):
    """The bounded grant itself (the owner's words between the approval delimiters)."""
    require(isinstance(reference, str) and reference.count('#') == 1,
            'authorization_source_invalid')
    filename, anchor = reference.split('#')
    require(bool(re.fullmatch(r'[A-Za-z0-9_.:-]+', anchor)), 'authorization_source_invalid')
    path = Path(filename)
    with safe_directory(path.parent) as fd:
        raw = read_regular(fd, path.name)
    try:
        text = raw.decode('utf-8')
    except UnicodeError:
        raise KnowledgeError('authorization_source_invalid') from None
    marker = '<a id="' + anchor + '"></a>'
    require(text.count(marker) == 1, 'authorization_source_missing')
    tail = text.split(marker, 1)[1]
    # Stop at the next section/anchor so a later unrelated grant cannot match.
    # The section's own heading is at offset zero; split only after its first line.
    tail = tail.lstrip('\n')
    first, _, rest = tail.partition('\n')
    scoped = first + '\n' + re.split(r'\n(?:### |<a id=)', rest, maxsplit=1)[0]
    require(scoped.count(APPROVAL_BEGIN) == scoped.count(APPROVAL_END) == 1,
            'authorization_source_invalid')
    excerpt = scoped.split(APPROVAL_BEGIN, 1)[1].split(APPROVAL_END, 1)[0].strip()
    require(bool(excerpt), 'authorization_source_invalid')
    return excerpt


def runtime_path(context, synthetic_instance=None):
    # An isolated instance is selected ONCE by the test environment, never from
    # ordinary user speech or extracted profile values. Real routing is fixed.
    if synthetic_instance is not None:
        require(context.data_kind == 'synthetic', 'synthetic_instance_for_real_forbidden')
        return outside_repository(synthetic_instance) / 'runtime.json'
    require(context.data_kind == 'real', 'synthetic_instance_required')
    return real_root() / 'runtime.json'


def preflight(context, action):
    require(isinstance(context, CurrentContext), 'context_unclassified')
    require(context.boundary != 'unknown', 'context_unclassified')
    require(context.boundary == 'owner_private', 'context_company_or_shared')
    require(context.explicit_ban is False and context.read_allowed is True and context.write_allowed is True,
            'current_request_prohibits_private_operations')
    require(context.entry != 'plc-next', 'next_has_no_private_operations')
    require(context.entry in KNOWN_ENTRIES, 'entry_not_in_scope')
    require(context.bootstrap_allowed is True and bool(context.context_provenance.strip()),
            'bootstrap_not_authorized')
    require(context.data_kind in ('real', 'synthetic'), 'context_unclassified')
    require(action in ('resolve', MANAGE_ACTION) + PROFILE_ACTIONS + SHEET_ACTIONS, 'action_not_permitted')
    # Each entry has its own operations: a conversation never runs a sheet operation, the sheet entry never selects.
    require(action in ENTRY_ACTIONS[context.entry], 'entry_action_not_permitted')
    if context.entry == SHEET_ENTRY or context.entry in PLAN_ENTRIES:
        require(context.owner_present is True, 'owner_presence_required')
    if context.entry in PLAN_ENTRIES:   # the category of a planning consult is `plan`; no Layer decides it
        require(context.layer_path is None, 'layer_not_for_plan_entry')
    if action != 'resolve' and context.data_kind == 'real':
        require(context.real_profile_allowed is True, 'current_real_profile_operations_prohibited')
    if context.entry != SHEET_ENTRY and action not in ('resolve', 'select', MANAGE_ACTION):
        require(context.entry in WRITE_ENTRIES + PLAN_ENTRIES, 'readonly_consult_body')


def load_runtime(path):
    with safe_directory(path.parent, private=True) as fd:
        body = read_regular(fd, path.name, private=True)
    data = Store._json(body)
    require(isinstance(data, dict), 'runtime_schema_mismatch')
    return data, sha(body)


def scope_hash(data, binding):
    # A saved caller is never used. Any substantive Policy/source/scope change fails. The per-Layer grants
    # (stakeholder_grants) and the history are outside: each grant is fixed by the hash of its own source.
    return sha(encode({**{k: data.get(k) for k in ('data_kind', 'authorization_source_ref', 'policies_by_purpose')},
                       **{k: binding.get(k) for k in ('active_mode', 'entry_scope', 'processing_destinations', 'scopes')}}
                      ).encode())


def _scope_shape(binding):
    entries, dests, scopes = binding.get('entry_scope'), binding.get('processing_destinations'), binding.get('scopes')
    require(binding.get('active_mode') == ACTIVE_MODE and
            isinstance(entries, list) and bool(entries) and len(set(entries)) == len(entries) and
            all(e in KNOWN_ENTRIES for e in entries) and
            isinstance(dests, list) and bool(dests) and len(set(dests)) == len(dests) and
            all(d in DESTINATIONS for d in dests) and
            isinstance(scopes, dict) and set(scopes) == set(SCOPES) and all(type(v) is bool for v in scopes.values()),
            'source_scope_mismatch')
    # The sheet entry is in scope exactly when the sheet scope is on.
    require((SHEET_ENTRY in entries) == scopes['stakeholder_sheet'], 'source_scope_mismatch')
    return entries, dests, scopes


def _grants(data):
    grants = data.get('stakeholder_grants', [])
    require(isinstance(grants, list) and all(
        isinstance(g, dict) and isinstance(g.get('scope_id'), str) and bool(sheets.SCOPE_ID.fullmatch(g['scope_id'])) and
        g.get('status') in GRANT_STATES and isinstance(g.get('authorization_ref'), str) and
        isinstance(g.get('authorization_sha256'), str) for g in grants) and
        len({g['scope_id'] for g in grants}) == len(grants), 'grant_schema_mismatch')
    return grants


def _grant_prefixes(scope_id):
    return tuple(STAKE_PREFIX + c + '.' + scope_id + '.' for c in sheets.ROW_CATEGORIES)


def resolve_entry(current_context, action='resolve', *, synthetic_instance=None, clock=None):
    preflight(current_context, action)  # MUST precede metadata/path access.
    path = runtime_path(current_context, synthetic_instance)
    data, fingerprint = load_runtime(path)
    binding = data.get('operator_binding')
    require(isinstance(binding, dict) and binding.get('schema_version') in (2, SCHEMA),
            'bootstrap_not_configured')
    require(type(binding.get('operator_os_uid')) is int and
            os.getuid() == binding['operator_os_uid'], 'operator_mismatch')
    require(data.get('data_kind') == current_context.data_kind, 'runtime_data_kind_mismatch')
    # An earlier binding has no scopes, destinations or renewed period: held until the owner approves a rebind.
    require(binding['schema_version'] == SCHEMA, 'rebind_required')
    entries, dests, scopes = _scope_shape(binding)
    require(scope_hash(data, binding) == binding.get('approval_scope_sha256'), 'source_scope_mismatch')
    require(data.get('authorization_source_ref') == binding.get('authorization_source_ref'),
            'source_scope_mismatch')
    require(source_excerpt(binding.get('bootstrap_permission_ref')) ==
            binding.get('bootstrap_permission_sha256'), 'source_scope_mismatch')
    require(source_excerpt(binding.get('authorization_source_ref')) ==
            binding.get('authorization_source_sha256'), 'source_scope_mismatch')
    policies = data.get('policies_by_purpose')
    require(isinstance(policies, dict) and current_context.purpose in policies, 'purpose_mismatch')
    try:
        policy = Policy(**policies[current_context.purpose])
    except (TypeError, KeyError):
        raise KnowledgeError('runtime_schema_mismatch') from None
    require(Path(policy.root) == path.parent, 'source_scope_mismatch')
    require(token(binding.get('owner_id')) and policy.owner_id == binding['owner_id'],
            'owner_mismatch')
    require(policy.purpose == current_context.purpose, 'purpose_mismatch')
    # The declared runtime must be one the owner approved; the stored policy's own value is not what is compared.
    require(current_context.processing_destination in dests, 'processing_destination_mismatch')
    require(current_context.entry in entries, 'entry_not_in_scope')
    require(policy.valid_from == binding.get('valid_from') and
            policy.expires_at == binding.get('expires_at'), 'source_scope_mismatch')
    now = (clock or (lambda: datetime.now(timezone.utc)))()
    require(stamp(policy.valid_from) <= now < stamp(policy.expires_at), 'permission_expired')
    sheet = current_context.entry == SHEET_ENTRY
    if sheet:
        actions = SHEET_CORE_ACTIONS
    else:
        actions = tuple(a for a in policy.actions if a in PROFILE_ACTIONS)
        actions += (MANAGE_ACTION,) if 'select' in actions else ()
        require(action == 'resolve' or action in actions, 'action_not_permitted')
    # The stored policy carries no sensitive grant of its own: what passes is only what this entry builds below from
    # the approved scopes and the per-Layer grants.
    require(not policy.permitted_sensitive_keys and not policy.permitted_sensitive_prefixes and
            not policy.adoption_scopes and not policy.unreadable_prefixes and
            policy.writer_origin == 'conversation', 'low_risk_scope_required')
    grants = _grants(data)
    on = scopes['stakeholder_sheet']
    live = [g for g in grants if on and g['status'] in ('active', 'revoking')]
    # Both exceptions are granted to every entry while their scope is on: a store holding them is loaded (and checked)
    # by any entry. Who may WRITE them is narrower: the sheet writer writes stakeholder.* only, a conversation never.
    health = (HEALTH_PREFIX,) if scopes['health'] else ()
    policy = replace(policy, actions=actions, processing_destination=current_context.processing_destination,
                     permitted_sensitive_prefixes=tuple(p for g in live for p in _grant_prefixes(g['scope_id'])) + health,
                     unreadable_prefixes=tuple(p for g in live if g['status'] == 'revoking'
                                               for p in _grant_prefixes(g['scope_id'])),
                     adoption_scopes=(('stakeholder_sheet',) if on else ()) + (('health',) if health else ()),
                     writer_origin='sheet_collect' if sheet else 'conversation')
    # The principal is obtained now; saved runtime.caller is deliberately ignored. The category of the consult is read
    # from the selected Layer's own classification, not declared by the caller; a planning entry is always `plan`.
    category = (None if sheet else 'plan' if current_context.entry in PLAN_ENTRIES else
                sheets.consult_category(current_context.layer_path))
    caller = Caller(owner_id=binding['owner_id'], boundary=current_context.boundary,
                    purpose=current_context.purpose,
                    processing_destination=current_context.processing_destination,
                    consult_category=category)
    return Resolved(policy, caller, path, fingerprint, binding['binding_id'], {
        'operator': 'current_os_uid_matches_once_approved_binding',
        'context': current_context.context_provenance,
        'grant': 'scoped_source_and_policy_hash_match',
    }, dict(scopes), tuple(dict(g) for g in grants))


def _unchanged(resolved):
    require(load_runtime(resolved.runtime_path)[1] == resolved.runtime_sha256,
            'runtime_concurrent_change')


def _core_call(callback):
    """A failed dispatch is still an attempted call, possibly a partial write.

    Never include filesystem/exception text in the shared receipt. Recovery is
    a separately authorized core operation, not an automatic failure fallback.
    """
    try:
        return callback()
    except KnowledgeError as exc:
        exc.core_called = True
        raise
    except Exception:
        exc = KnowledgeError('entry_operation_failed')
        exc.core_called = True
        raise exc from None


def select_for_consult(current_context, *, synthetic_instance=None, clock=None):
    resolved = resolve_entry(current_context, 'select', synthetic_instance=synthetic_instance, clock=clock)
    _unchanged(resolved)
    store = Store(resolved.policy, resolved.caller, clock=clock)
    result = _core_call(store.select)
    return {**result, 'entry_code': 'selected', 'core_called': True,
            'binding_id': resolved.binding_id, 'provenance': resolved.provenance}


def apply_for_record(current_context, event, expected_revision=None, *, synthetic_instance=None, clock=None):
    require(isinstance(event, dict), 'event_schema_mismatch')
    preflight(current_context, event.get('action', 'upsert'))
    # stakeholder.* belongs to the sheet-collect entry (a correction is made in the sheet, a forget by forget_person).
    key = event.get('key')
    require(not (isinstance(key, str) and key.startswith(STAKE_PREFIX)), 'reserved_key_namespace')
    health = isinstance(key, str) and key.startswith(HEALTH_PREFIX)
    # A planning consult writes the owner's own health said in that conversation, and nothing else.
    require(current_context.entry not in PLAN_ENTRIES or health, 'entry_key_not_permitted')
    resolved = resolve_entry(current_context, event.get('action', 'upsert'),
                             synthetic_instance=synthetic_instance, clock=clock)
    # owner.health.* only while the owner's approved binding has the health scope on.
    require(not health or resolved.scopes['health'], 'scope_not_enabled')
    _unchanged(resolved)
    store = Store(resolved.policy, resolved.caller, clock=clock)
    result = _core_call(lambda: store.apply(event, expected_revision=expected_revision))
    return {**result, 'entry_code': 'applied', 'core_called': True, 'binding_id': resolved.binding_id}


def list_for_manage(current_context, *, synthetic_instance=None, clock=None):
    """Candidates and old versions for corrections: only what this consult's category may read; the rest is a count."""
    resolved = resolve_entry(current_context, MANAGE_ACTION, synthetic_instance=synthetic_instance, clock=clock)
    _unchanged(resolved)
    result = _core_call(Store(resolved.policy, resolved.caller, clock=clock).manage)
    return {**result, 'entry_code': 'managed', 'core_called': True, 'binding_id': resolved.binding_id}


# ---- runtime.json: one writer at a time, under the store's own lock ---------------------------------------------------

def _rewrite_runtime(path, mutate, *, expected_sha256=None):
    """Replace runtime.json atomically with what `mutate(data)` leaves in data. Holds the store lock, so no store write
    runs meanwhile (and a store write that re-reads the grants under its lock sees either the old or the new file).
    A store write that was cut off is finished first (recover): its records are checked against the approved range, so a
    range or a grant that changed in between could leave them impossible to finish."""
    with safe_directory(path.parent, private=True) as fd:
        lock = os.open(LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            Store._file_meta(os.fstat(lock))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise KnowledgeError('concurrent_writer') from None
            require(not os.path.lexists(path.parent / JOURNAL), 'recovery_required')
            before = read_regular(fd, path.name, private=True)
            if expected_sha256 is not None:
                require(sha(before) == expected_sha256, 'runtime_concurrent_change')
            data = Store._json(before)
            require(isinstance(data, dict), 'runtime_schema_mismatch')
            result = mutate(data)
            body = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode()
            require(len(body) <= MAX_BYTES, 'metadata_too_large')
            # Reject changes discovered after checks; existing metadata only.
            require(read_regular(fd, path.name, private=True) == before, 'runtime_concurrent_change')
            tmp = '.runtime-binding-' + uuid.uuid4().hex
            out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(out, 'wb') as stream:
                    stream.write(body); stream.flush(); os.fsync(stream.fileno())
                require(read_regular(fd, path.name, private=True) == before, 'runtime_concurrent_change')
                os.replace(tmp, path.name, src_dir_fd=fd, dst_dir_fd=fd)
                os.fsync(fd)
            finally:
                try: os.unlink(tmp, dir_fd=fd)
                except FileNotFoundError: pass
            return sha(before), sha(body), result
        finally:
            os.close(lock)


def _binding_scope(scope, policy, now, *, period_required):
    """The approved range of a binding, from the caller that holds the owner's approval: what is kept (health,
    stakeholder_sheet), which runtimes and entries may use it and, for a rebind, until when."""
    scope = {} if scope is None else scope
    require(isinstance(scope, dict) and
            set(scope) <= {'health', 'stakeholder_sheet', 'processing_destinations', 'entry_scope', 'expires_at'},
            'binding_scope_invalid')
    scopes = {k: scope.get(k, False) for k in SCOPES}
    require(all(type(v) is bool for v in scopes.values()), 'binding_scope_invalid')
    dests = scope.get('processing_destinations', [policy.processing_destination])
    entries = scope.get('entry_scope', list(ENTRY_SCOPE + PLAN_ENTRIES) +
                        ([SHEET_ENTRY] if scopes['stakeholder_sheet'] else []))
    expires = scope.get('expires_at')
    if period_required:
        require(isinstance(expires, str) and now < stamp(expires) <= now + timedelta(days=MAX_BINDING_DAYS),
                'binding_period_invalid')
    else:
        require(expires is None, 'binding_scope_invalid')
    binding = {'active_mode': ACTIVE_MODE, 'entry_scope': entries, 'processing_destinations': dests, 'scopes': scopes}
    _scope_shape(binding)
    return binding, expires


def _new_binding(data, policy, bootstrap_permission_ref, shape):
    source = data.get('authorization_source_ref')
    binding = {
        'schema_version': SCHEMA, 'binding_id': 'operator-' + uuid.uuid4().hex,
        'operator_os_uid': os.getuid(), 'owner_id': policy.owner_id,
        'bootstrap_permission_ref': bootstrap_permission_ref,
        'bootstrap_permission_sha256': source_excerpt(bootstrap_permission_ref),
        'authorization_source_ref': source,
        'authorization_source_sha256': source_excerpt(source),
        **shape,
        'valid_from': policy.valid_from, 'expires_at': policy.expires_at,
    }
    binding['approval_scope_sha256'] = scope_hash(data, binding)
    return binding


def _planning_policy(data, path, current_context):
    require(data.get('data_kind') == current_context.data_kind, 'runtime_data_kind_mismatch')
    policies = data.get('policies_by_purpose')
    require(isinstance(policies, dict) and list(policies) == ['planning'], 'source_scope_mismatch')
    try:
        policy = Policy(**policies['planning'])
    except (TypeError, KeyError):
        raise KnowledgeError('runtime_schema_mismatch') from None
    require(Path(policy.root) == path.parent and current_context.purpose == policy.purpose == 'planning'
            and not policy.permitted_sensitive_keys and not policy.permitted_sensitive_prefixes
            and not policy.adoption_scopes and not policy.unreadable_prefixes
            and policy.writer_origin == 'conversation', 'source_scope_mismatch')
    return policy


def bind_operator(current_context, bootstrap_permission_ref, expected_runtime_sha256, *,
                  synthetic_instance=None, scope=None):
    """Explicit one-time initializer. Its caller must hold CURRENT human approval.

    Does not create/change directories or profiles, initialize/import a store,
    refresh old grant dates, or infer permission from profile contents. `scope` is
    the range the owner approved (default: low-risk only, the policy's own runtime).
    """
    preflight(current_context, 'resolve')
    path = runtime_path(current_context, synthetic_instance)

    def mutate(data):
        require('operator_binding' not in data, 'unexpected_existing_binding')
        policy = _planning_policy(data, path, current_context)
        now = datetime.now(timezone.utc)
        shape, _ = _binding_scope(scope, policy, now, period_required=False)
        require(current_context.processing_destination in shape['processing_destinations'], 'source_scope_mismatch')
        require(stamp(policy.valid_from) <= now < stamp(policy.expires_at), 'permission_expired')
        data['operator_binding'] = _new_binding(data, policy, bootstrap_permission_ref, shape)

    before, after, _ = _rewrite_runtime(path, mutate, expected_sha256=expected_runtime_sha256)
    return {'entry_code': 'operator_bound', 'before_sha256': before, 'after_sha256': after,
            'profile_operations': 0, 'original_grant_period_preserved': True}


def _store_fingerprint(root):
    """(sha256 of the two record files, the keys they hold). Keys only: no body is decoded into a result."""
    hashes, keys = {}, set()
    with safe_directory(root, private=True) as fd:
        for name in FILES:
            body = read_regular(fd, name, private=True)
            hashes[name] = sha(body)
            try:
                text = body.decode('utf-8')
                a, b = text.index(BEGIN), text.rindex(END)
                keys.update(r['key'] for r in json.loads(text[a + len(BEGIN):b])['records'])
            except (ValueError, KeyError, TypeError, UnicodeError):
                raise KnowledgeError('store_schema_mismatch') from None
    return hashes, keys


def rebind_operator(current_context, bootstrap_permission_ref, expected_runtime_sha256, scope, *,
                    synthetic_instance=None, clock=None):
    """Replace the binding by the owner's NEW approval: scopes, runtimes, entries and a new period (the only way a
    period is renewed). The earlier binding moves to binding_history unchanged. No record body is read or changed.
    A scope that still has records cannot be switched off (purge_scope first), so nothing is left readable or
    unloadable. Called only by the one task that holds the owner's concrete approval, never from a consult."""
    preflight(current_context, 'resolve')
    path = runtime_path(current_context, synthetic_instance)
    now = (clock or (lambda: datetime.now(timezone.utc)))()
    seen = {}

    def mutate(data):
        # Under the store lock: no store write runs between this count and the new binding.
        seen['files'], keys = _store_fingerprint(path.parent)
        old = data.get('operator_binding')
        require(isinstance(old, dict) and old.get('schema_version') in (2, SCHEMA), 'bootstrap_not_configured')
        require(type(old.get('operator_os_uid')) is int and os.getuid() == old['operator_os_uid'], 'operator_mismatch')
        policy = _planning_policy(data, path, current_context)
        require(token(old.get('owner_id')) and policy.owner_id == old['owner_id'], 'owner_mismatch')
        shape, expires = _binding_scope(scope, policy, now, period_required=True)
        require(current_context.processing_destination in shape['processing_destinations'], 'source_scope_mismatch')
        for name, prefix in SCOPE_PREFIX.items():
            require(shape['scopes'][name] or not any(k.startswith(prefix) for k in keys), 'scope_records_remain')
        if not shape['scopes']['stakeholder_sheet']:   # no row is left (checked above): the grants end with the scope
            for grant in _grants(data):
                if grant['status'] != 'revoked':
                    grant.update(status='revoked', revoked_at=now.isoformat(), revoke_ref='rebind:stakeholder_sheet_off')
        data.setdefault('binding_history', []).append({
            'replaced_at': now.isoformat(), 'operator_binding': old,
            'authorization_source_ref': data.get('authorization_source_ref'),
            'policy_period': {'valid_from': policy.valid_from, 'expires_at': policy.expires_at}})
        data['policies_by_purpose']['planning'].update(valid_from=now.isoformat(), expires_at=expires)
        # The new approval is the source of both the range and the binding from now on.
        data['authorization_source_ref'] = bootstrap_permission_ref
        data['operator_binding'] = _new_binding(data, replace(policy, valid_from=now.isoformat(), expires_at=expires),
                                                bootstrap_permission_ref, shape)

    before, after, _ = _rewrite_runtime(path, mutate, expected_sha256=expected_runtime_sha256)
    return {'entry_code': 'operator_rebound', 'before_sha256': before, 'after_sha256': after,
            'profile_operations': 0, 'store_files_unchanged': _store_fingerprint(path.parent)[0] == seen['files']}


# ---- the sheet-collect entry (personal-knowledge.md 22.5) -------------------------------------------------------------

def _sheet_entry(current_context, action, synthetic_instance, clock):
    resolved = resolve_entry(current_context, action, synthetic_instance=synthetic_instance, clock=clock)
    require(action == 'purge-scope' or resolved.scopes['stakeholder_sheet'], 'scope_not_enabled')
    return resolved


def _names_scope(text, scope_id):
    return re.search(r'(?<![A-Za-z0-9_:.-])' + re.escape(scope_id) + r'(?![A-Za-z0-9_:-])', text) is not None


ANSWER_LINE = re.compile(r'^[ \t]*(?:利用者|本人)の回答[:：](.*)$', re.MULTILINE)
OPTION_NOTE = re.compile(r'[(（]?\s*選択肢の説明')


def _answer_words(text):
    """The owner's answers in an approval excerpt: each line that starts with 利用者の回答: (or 本人の回答:), without the
    option's description that the question UI may have copied after it. The question text and the description can
    list Layers the owner did not choose, so only these words name a Layer for a grant or a revoke."""
    return [OPTION_NOTE.split(m.group(1), maxsplit=1)[0] for m in ANSWER_LINE.finditer(text)]


def _grant_source(scope_id, authorization_ref):
    """The hash of the owner's own words that name this Layer (the bounded part of a local management document).
    The Layer must be named in the owner's answer itself, not only in the question put to the owner."""
    require(isinstance(scope_id, str) and bool(sheets.SCOPE_ID.fullmatch(scope_id)), 'invalid_scope_id')
    text = source_text(authorization_ref)
    require(any(_names_scope(words, scope_id) for words in _answer_words(text)), 'grant_source_scope_missing')
    return sha(text.encode('utf-8'))


def grant_scope(current_context, scope_id, authorization_ref, *, synthetic_instance=None, clock=None):
    """Let the rows of one Layer's stakeholders sheet be collected (once per Layer; rows added later are included).
    Only in a dialogue where the owner named the Layer; never made from a sheet or an input."""
    resolved = _sheet_entry(current_context, 'grant', synthetic_instance, clock)
    digest = _grant_source(scope_id, authorization_ref)
    now = (clock or (lambda: datetime.now(timezone.utc)))()

    def mutate(data):
        grants = _grants(data)
        current = next((g for g in grants if g['scope_id'] == scope_id), None)
        if current is not None:
            require(current['status'] != 'revoking', 'grant_revoking')   # finish the revoke first
            require(current['status'] != 'active', 'grant_already_active')
            grants.remove(current)
            data.setdefault('stakeholder_grant_history', []).append(current)
        grants.append({'scope_id': scope_id, 'status': 'active', 'granted_at': now.isoformat(),
                       'authorization_ref': authorization_ref, 'authorization_sha256': digest})
        data['stakeholder_grants'] = grants

    _rewrite_runtime(resolved.runtime_path, mutate, expected_sha256=resolved.runtime_sha256)
    return {'entry_code': 'scope_granted', 'scope_id': scope_id, 'core_called': False,
            'binding_id': resolved.binding_id}


def revoke_scope(current_context, scope_id, authorization_ref, *, synthetic_instance=None, clock=None):
    """Take a Layer's grant back: first `revoking` (writes are refused and its rows are no longer selected), then every
    row of the Layer is deleted with its body, then `revoked`. A run that stopped midway is continued by calling again;
    the store stays loadable throughout. A new grant brings the rows back at the next collection."""
    resolved = _sheet_entry(current_context, 'revoke', synthetic_instance, clock)
    digest = _grant_source(scope_id, authorization_ref)
    now = (clock or (lambda: datetime.now(timezone.utc)))()
    current = next((g for g in resolved.grants if g['scope_id'] == scope_id), None)
    require(current is not None and current['status'] in ('active', 'revoking'), 'grant_not_found')

    def step(status, **more):
        def mutate(data):
            grant = next((g for g in _grants(data) if g['scope_id'] == scope_id), None)
            require(grant is not None and grant['status'] in ('active', 'revoking'), 'grant_not_found')
            grant.update(status=status, **more)
        _rewrite_runtime(resolved.runtime_path, mutate)

    if current['status'] == 'active':
        step('revoking', revoking_at=now.isoformat(), revoke_ref=authorization_ref, revoke_sha256=digest)
    store = Store(resolved.policy, resolved.caller, clock=clock)
    result = _core_call(lambda: store.remove_prefixes(_grant_prefixes(scope_id)))
    step('revoked', revoked_at=now.isoformat())
    return {'entry_code': 'scope_revoked', 'scope_id': scope_id, 'affected_count': result['affected_count'],
            'core_called': True, 'binding_id': resolved.binding_id}


def purge_scope(current_context, scope, authorization_ref, *, synthetic_instance=None, clock=None):
    """Delete every record of one scope (stakeholder_sheet / health), bodies included, before that scope is switched off
    by a rebind. Only in a dialogue where the owner asked for it; the owner's words are recorded by their hash."""
    require(scope in SCOPES, 'binding_scope_invalid')
    if isinstance(current_context, CurrentContext) and current_context.entry in PLAN_ENTRIES:
        # A planning consult (the owner at the keyboard) may purge the owner's own health, nothing else.
        preflight(current_context, 'purge-scope')
        require(scope == 'health', 'entry_action_not_permitted')
        resolved = resolve_entry(current_context, synthetic_instance=synthetic_instance, clock=clock)
    else:
        resolved = _sheet_entry(current_context, 'purge-scope', synthetic_instance, clock)
    digest = source_excerpt(authorization_ref)
    now = (clock or (lambda: datetime.now(timezone.utc)))()
    policy = replace(resolved.policy, actions=('remove_prefix',))
    result = _core_call(lambda: Store(policy, resolved.caller, clock=clock).remove_prefixes((SCOPE_PREFIX[scope],)))

    def mutate(data):
        data.setdefault('scope_purges', []).append({'scope': scope, 'purged_at': now.isoformat(),
                                                    'authorization_ref': authorization_ref,
                                                    'authorization_sha256': digest,
                                                    'affected_count': result['affected_count']})
    _rewrite_runtime(resolved.runtime_path, mutate)
    return {'entry_code': 'scope_purged', 'scope': scope, 'affected_count': result['affected_count'],
            'core_called': True, 'binding_id': resolved.binding_id}


def list_for_sheet_collect(current_context, *, synthetic_instance=None, clock=None):
    """What the store holds under stakeholder.*: key, version, state and the hash of the value — never a body — with the
    blocked persons (values made from names) and the state of each Layer's grant."""
    resolved = _sheet_entry(current_context, 'sheet-list', synthetic_instance, clock)
    _unchanged(resolved)
    result = _core_call(Store(resolved.policy, resolved.caller, clock=clock).list_keys)
    return {**result, 'grants': [{'scope_id': g['scope_id'], 'status': g['status']} for g in resolved.grants],
            'entry_code': 'sheet_listed', 'core_called': True, 'binding_id': resolved.binding_id}


def forget_person(current_context, name, instruction_source_id, *, synthetic_instance=None, clock=None):
    """The owner named a person to forget: every row of that person (all Layers, both categories, relation and contact)
    is deleted with its body and the person is blocked from now on. The sheets themselves are not touched."""
    resolved = _sheet_entry(current_context, 'forget-person', synthetic_instance, clock)
    require(isinstance(name, str) and bool(name.strip()) and token(instruction_source_id), 'instruction_source_required')
    store = Store(resolved.policy, resolved.caller, clock=clock)
    result = _core_call(lambda: store.forget_person(sheets.person_ref(name), instruction_source_id))
    return {**result, 'entry_code': 'person_forgotten', 'core_called': True, 'binding_id': resolved.binding_id}


def _layer_within(layer_path, synthetic_instance):
    """The Layer, only under the place this environment keeps its Layers: the repository's Flow/ for the real store,
    <instance>/layers for a synthetic one. Links are resolved first, so a link cannot lead outside."""
    require(isinstance(layer_path, str) and bool(layer_path), 'layer_outside_root')
    root = (Path(os.path.realpath(synthetic_instance)) / 'layers' if synthetic_instance is not None
            else Path(os.path.realpath(REAL_LAYER_ROOT)))
    layer = Path(os.path.realpath(layer_path))
    require(root in layer.parents and (layer / 'intent.yaml').is_file(), 'layer_outside_root')
    return root, layer


def apply_for_sheet_collect(current_context, layer_path, row_id, field, operation, *,
                            synthetic_instance=None, clock=None):
    """Bring one field of one sheet row to the store. No sentence is taken from the caller: this reads the Layer's
    scope_id, checks the owner's grant for it (state and the hash of its source), reads that row of the sheet itself,
    builds the sentence, runs the word check and only then hands it to the store.

    operation: upsert (a new row) / change (the sentence changed) / refresh (unchanged: 90 more days) / remove
    (delete what the store holds for this row and field under a key the sheet no longer gives it).
    The category of a row the owner is asked about (conflict, none, mixed) comes from the owner's answers file, which
    this entry reads itself; a row answered `exclude` is not stored."""
    require(operation in ('upsert', 'change', 'refresh', 'remove'), 'action_not_permitted')
    require(field in sheets.FIELDS, 'invalid_field')
    require(isinstance(row_id, str) and bool(sheets.ROW_ID.fullmatch(row_id)), 'invalid_row')
    resolved = _sheet_entry(current_context, 'sheet-apply', synthetic_instance, clock)
    root, layer = _layer_within(layer_path, synthetic_instance)
    scope_id = sheets.scope_of(layer)
    require(isinstance(scope_id, str) and bool(sheets.SCOPE_ID.fullmatch(scope_id)), 'invalid_scope_id')
    # The Layer handed in must itself be the one Layer of this scope: a copy kept inside another Layer (archive/,
    # Documents/, a folder that starts with _ or .) is not a Layer, and two Layers of one scope are both refused.
    sheets.clear_cache()   # a Layer made a moment ago counts: this check never reads an earlier walk
    same = sheets.layers_with_scope(root, scope_id)
    require(layer in same, 'layer_not_a_layer')
    require(same == [layer], 'scope_id_not_unique')
    grant = next((g for g in resolved.grants if g['scope_id'] == scope_id), None)
    require(grant is not None and grant['status'] != 'revoked', 'scope_not_granted')
    require(grant['status'] == 'active', 'grant_revoking')
    require(source_excerpt(grant['authorization_ref']) == grant['authorization_sha256'], 'grant_source_mismatch')

    def guard():   # under the store lock: the binding and the grant as they are now, not as when this call began
        data = load_runtime(resolved.runtime_path)[0]
        binding = data.get('operator_binding')
        require(isinstance(binding, dict) and binding.get('binding_id') == resolved.binding_id,
                'runtime_concurrent_change')   # a rebind in between may have switched the sheet scope off
        now_grant = next((g for g in _grants(data) if g['scope_id'] == scope_id), None)
        require(now_grant is not None and now_grant['status'] == 'active' and
                now_grant['authorization_sha256'] == grant['authorization_sha256'], 'grant_revoking')

    store = Store(resolved.policy, resolved.caller, clock=clock)
    answer = sheets.read_answers(answers_path(synthetic_instance)).get((scope_id, row_id))

    def wanted():
        """(sheet, row, category, sentence) of what this row and field should be in the store now. Fixed codes."""
        sheet, row = sheets.read_row(layer, row_id)
        require(answer != 'exclude', 'row_excluded_by_owner')
        category, _, ask = sheets.row_category(row, sheets.layer_category(layer)[0], answer)
        require(ask is None, 'category_owner_answer_required')
        sentence = sheets.field_sentence(row, field)
        require(sentence is not None, 'field_empty')
        require(len(sentence) <= 1024, 'row_too_long')
        return sheet, row, category, sentence

    if operation == 'remove':
        # Which key goes is decided here from the sheet and the store: every key the store holds for this row and field
        # except the one the sheet gives it today (none, when the row is gone from a readable sheet, excluded by the
        # owner, empty for this field or caught by the word check). A row that waits for the owner or for a fix of the
        # sheet, and a sheet that cannot be read, are not touched: what the store holds is kept.
        try:
            sheet, row, category, sentence = wanted()
            keep = sheets.key_of(category, scope_id, row_id, field)
            if sheets.blocked_word(sentence, scope_id + '/' + sheet.name + '#' + row_id, keep) is not None:
                keep = None
        except KnowledgeError as ex:
            require(str(ex) != 'sheet_unavailable', 'sheet_unavailable')
            require(str(ex) in ('row_not_found', 'row_excluded_by_owner', 'field_empty', 'row_too_long'),
                    'row_waits_for_owner')
            keep = None
        held = {r['key'] for r in _core_call(store.list_keys)['records']}
        gone = [k for k in (sheets.key_of(c, scope_id, row_id, field) for c in sheets.ROW_CATEGORIES) if k in held and k != keep]
        require(bool(gone), 'target_not_found')
        count = 0
        for old in gone:
            out = _core_call(lambda: store.apply({'action': 'remove', 'key': old}, guard=guard))
            count += out['affected_count']
        result, key = {'status': 'removed', 'affected_count': count, 'revision': out['revision']}, gone[0]
    else:
        sheet, row, category, sentence = wanted()
        key = sheets.key_of(category, scope_id, row_id, field)
        held = [r for r in _core_call(store.list_keys)['records'] if r['key'] == key]
        version = max((r['version'] for r in held), default=0) + 1
        event = sheets.build_event(operation, key, sentence, scope_id, row_id, field, sheets.row_day(row),
                                   sheet.name, resolved.policy.owner_id, resolved.policy.purpose, version)
        # Every write, a refresh too: a row the word check catches today is not kept alive.
        require(sheets.blocked_word(sentence, event['source']['location'], event['source']['id'], key) is None,
                'row_blocked_by_word_check')
        if operation == 'refresh':
            result = _core_call(lambda: store.apply({'action': 'refresh', 'key': key, 'value': sentence}, guard=guard))
        else:
            if operation == 'change':
                current = next((r for r in held if r['status'] == 'accepted' and r['current']), None)
                require(current is not None, 'target_not_found')
                event['replaces_version'] = current['version']
            name = row['name'].strip()
            result = _core_call(lambda: store.apply(event, person_ref=sheets.person_ref(name), guard=guard))
    return {**result, 'key': key, 'entry_code': 'sheet_applied', 'core_called': True,
            'binding_id': resolved.binding_id}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-output', action='store_true')
    parser.add_argument('--synthetic-instance', help='Isolated test environment initialized once; never a real-root override')
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES, 'request_too_large')
        request = Store._json(raw)
        context = CurrentContext(**request['current_context'])
        options = {'synthetic_instance': args.synthetic_instance}
        action = request['action']
        if action == 'resolve':
            resolved = resolve_entry(context, **options)
            result = {'entry_code': 'resolved', 'core_called': False,
                      'binding_id': resolved.binding_id, 'provenance': resolved.provenance}
            if args.private_output:
                result['caller'] = asdict(resolved.caller)
        elif action == 'select':
            result = select_for_consult(context, **options)
            if not args.private_output:
                records = result.pop('records')
                result.update(count=len(records), used=[{'id': v['id'], 'version': v['version']} for v in records])
        elif action == 'bind':
            result = bind_operator(context, request['bootstrap_permission_ref'],
                                   request['expected_runtime_sha256'], scope=request.get('scope'), **options)
        elif action == 'rebind':
            result = rebind_operator(context, request['bootstrap_permission_ref'],
                                     request['expected_runtime_sha256'], request['scope'], **options)
        elif action == 'grant':
            result = grant_scope(context, request['scope_id'], request['authorization_ref'], **options)
        elif action == 'revoke':
            result = revoke_scope(context, request['scope_id'], request['authorization_ref'], **options)
        elif action == 'purge-scope':
            result = purge_scope(context, request['scope'], request['authorization_ref'], **options)
        elif action == 'sheet-list':
            result = list_for_sheet_collect(context, **options)   # keys, versions and hashes: no body
            if not args.private_output:   # hashes and the values made from names stay with the caller that asked for them
                result.update(records=[{k: r[k] for k in ('key', 'version', 'status', 'current')} for r in result['records']],
                              blocked_persons=len(result['blocked_persons']))
        elif action == 'sheet-apply':
            result = apply_for_sheet_collect(context, request['layer_path'], request['row_id'], request['field'],
                                             request['operation'], **options)
        elif action == 'forget-person':
            result = forget_person(context, request['name'], request['instruction_source_id'], **options)
        elif action == 'manage-list':
            result = list_for_manage(context, **options)
            if not args.private_output:
                records = result.pop('records')
                result.update(count=len(records), listed=[{'id': v['id'], 'version': v['version'], 'status': v['status']} for v in records])
        else:
            require(request['event'].get('action', 'upsert') == action, 'request_action_mismatch')
            result = apply_for_record(context, request['event'], request.get('expected_revision'), **options)
        print(encode({'ok': True, **result}))
        return 0
    except KnowledgeError as exc:
        print(encode({'ok': False, 'entry_code': str(exc), 'core_called': bool(getattr(exc, 'core_called', False))}))
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError, UnicodeError):
        print(encode({'ok': False, 'entry_code': 'entry_operation_failed', 'core_called': False}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
