"""Synthetic checks: categories, the sheet writer's operations and the binding (v3).

The path through real sheets (boxes) is tested beside the collecting tool of the PM add-on. No real runtime/profile input here either.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import personal_knowledge as core
import personal_knowledge_entry as entry
import personal_knowledge_sheet as sheets
from test_personal_knowledge import later_words
from test_personal_knowledge_entry import EntryTests

NOW = datetime.now(timezone.utc)
SHEET_ACTIONS = ('initialize', 'select', 'manage') + entry.SHEET_CORE_ACTIONS
A = 'stakeholder.work.L-SYN-A.'
C = 'stakeholder.private.L-SYN-C.'


class StoreTests(unittest.TestCase):
    """The store called directly, with the Policy an entry would build."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.temp = tempfile.TemporaryDirectory(prefix='aiplc-synthetic-sheet-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.policy = core.Policy(str(self.root), 'synthetic-owner', 'planning', (NOW - timedelta(days=1)).isoformat(),
                                  (NOW + timedelta(days=300)).isoformat(), 'synthetic', SHEET_ACTIONS + entry.PROFILE_ACTIONS,
                                  'synthetic-ai', 30)
        self.caller = core.Caller('synthetic-owner', 'owner_private', 'planning', 'synthetic-ai')
        core.Store(self.policy, self.caller).initialize()
        self.sheet_policy = replace(self.policy, permitted_sensitive_prefixes=(A, C), writer_origin='sheet_collect',
                                    adoption_scopes=('stakeholder_sheet',))

    def sheet(self, **changes):
        return core.Store(replace(self.sheet_policy, **changes), self.caller)

    def reader(self, category, **changes):
        policy = replace(self.policy, **{'permitted_sensitive_prefixes': (A, C), 'adoption_scopes': ('stakeholder_sheet',), **changes})
        return core.Store(policy, replace(self.caller, consult_category=category))

    def row(self, key, text='架空 太郎：窓口', action='upsert', version=1, **more):
        scope, row_id, field = key.split('.')[2:]
        return dict(sheets.build_event(action, key, text, scope, row_id, field, None, 'stakeholders.yaml',
                                       'synthetic-owner', 'planning', version), **more)

    def talk(self, key, value, source_id):
        return {'key': key, 'value': value, 'kind': 'preference', 'risk': 'low', 'confirmation': 'explicit',
                'interpretation': '', 'purposes': ['planning'],
                'source': {'id': source_id, 'author_id': 'synthetic-owner', 'subject': 'owner', 'nature': 'assertion',
                           'original': 'I prefer ' + value, 'location': 'synthetic', 'date_precision': 'unknown',
                           'observed_at': None}}

    def expect(self, code, call):
        with self.assertRaises(core.KnowledgeError) as caught:
            call()
        self.assertEqual(code, str(caught.exception))

    def values(self, category, **changes):
        return sorted(r['value'] for r in self.reader(category, **changes).select()['records'])

    def test_readable_in_table(self):
        self.sheet().apply(self.row(A + 'S1.relation'), person_ref='p1')
        self.sheet().apply(self.row(C + 'S1.relation', '架空 次郎：世話役'), person_ref='p2')
        self.reader('work').apply(self.talk('pref.work', 'mornings', 't1'))
        self.reader('private').apply(self.talk('pref.home', 'evenings', 't2'))
        self.reader('undecided').apply(self.talk('pref.none', 'quiet', 't3'))
        self.reader('plan').apply(self.talk('pref.plan', 'slow', 't4'))
        self.reader(None).apply(self.talk('pref.old', 'tea', 't5'))   # a direct call: no readable_in, as before
        self.assertEqual(self.values('work'), ['mornings', 'tea', '架空 太郎：窓口'])
        self.assertEqual(self.values('private'), ['evenings', 'quiet', 'slow', 'tea', '架空 次郎：世話役'])
        self.assertEqual(len(self.values('plan')), 7)
        self.assertEqual((self.values('undecided'), self.values(None)), (['tea'], ['tea']))
        body = (self.root / 'accepted.md').read_text()
        self.assertEqual((body.count('"readable_in"'), body.count('"origin":"conversation"')), (6, 4))
        managed = self.reader('work').manage()
        self.assertEqual((sorted(v['value'] for v in managed['records']), managed['unreadable_count']),
                         (['mornings', 'tea'], 5))   # a sheet row is only counted here, in any category
        self.assertEqual(self.values('private', unreadable_prefixes=(C,)), ['evenings', 'quiet', 'slow', 'tea'])   # a grant being revoked
        self.expect('invalid_consult_category', lambda: self.reader('everything').select())

    def test_event_cannot_set_the_new_fields(self):
        for extra in ({'readable_in': ['work']}, {'origin': 'sheet_collect'}, {'person_ref': 'p1'}):
            self.expect('event_fields_mismatch', lambda: self.reader('work').apply(dict(self.talk('pref.x', 'x', 't'), **extra)))
            self.expect('event_fields_mismatch', lambda: self.sheet().apply(self.row(A + 'S1.relation', **extra), person_ref='p1'))

    def test_sheet_writer_operations(self):
        store, key = self.sheet(), A + 'S1.relation'
        self.assertEqual(store.apply(self.row(key), person_ref='p1')['status'], 'accepted')
        self.assertEqual(store.apply(self.row(key, version=2), person_ref='p1')['status'], 'duplicate')
        self.expect('change_required', lambda: store.apply(self.row(key, '架空 太郎：相談役', version=2), person_ref='p1'))
        self.expect('version_conflict', lambda: store.apply(self.row(key, '架空 太郎：相談役', 'change', 2, replaces_version=7), person_ref='p1'))
        self.assertEqual(store.apply(self.row(key, '架空 太郎：相談役', 'change', 2, replaces_version=1), person_ref='p1')['version'], 2)
        self.expect('refresh_value_mismatch', lambda: store.apply({'action': 'refresh', 'key': key, 'value': '架空 太郎：窓口'}))
        before = store.list_keys()['records']
        later = core.Store(self.sheet_policy, self.caller, clock=lambda: NOW + timedelta(days=50))
        self.assertEqual(later.apply({'action': 'refresh', 'key': key, 'value': '架空 太郎：相談役'})['version'], 2)
        after = {r['version']: r for r in store.list_keys()['records']}
        self.assertEqual(len(after), 2)   # a refresh adds no version
        self.assertGreater(after[2]['valid_until'], next(r for r in before if r['version'] == 2)['valid_until'])
        self.assertNotIn('value', after[2])   # the list carries hashes, never a body
        managed = self.reader('work').manage()   # the old version and the current one of a sheet row: counted, not returned
        self.assertEqual((managed['records'], managed['unreadable_count']), ([], 2))
        self.assertEqual(after[2]['value_sha256'], core.digest('架空 太郎：相談役'.encode()))
        self.expect('target_not_found', lambda: store.apply({'action': 'refresh', 'key': A + 'S2.relation', 'value': 'x'}))
        self.expect('target_not_found', lambda: store.apply({'action': 'remove', 'key': A + 'S2.relation'}))
        self.expect('sheet_key_required', lambda: store.apply({'action': 'remove', 'key': 'pref.old'}))
        self.assertEqual(store.apply({'action': 'remove', 'key': key})['affected_count'], 2)
        self.assertNotIn('太郎', ''.join((self.root / n).read_text() for n in core.FILES))
        self.assertEqual(store.apply(self.row(key), person_ref='p1')['version'], 1)   # not blocked: it returns with the row
        for gone in ('withdraw', 'forget'):   # and a conversation cannot withdraw or forget a sheet row at the store either
            self.expect('reserved_key_namespace', lambda: self.reader('work').apply({'action': gone, 'key': key, 'instruction_source_id': 'i'}))
        for action in ('refresh', 'remove'):   # nobody but the sheet writer has these
            self.expect('invalid_action', lambda: self.reader('work').apply({'action': action, 'key': key}))
        for name, call in (('list_keys', lambda s: s.list_keys()), ('remove_prefix', lambda s: s.remove_prefixes((A,))),
                           ('forget_person', lambda s: s.forget_person('p1', 'i1')), ('manage', lambda s: s.manage())):
            limited = tuple(a for a in self.sheet_policy.actions if a != name)
            self.expect('action_not_permitted', lambda: call(self.sheet(actions=limited)))

    def test_prefix_removal_and_forget_person(self):
        store = self.sheet()
        store.apply(self.row(A + 'S1.relation'), person_ref='p1')
        store.apply(self.row(A + 'S1.contact', '定例で会う'), person_ref='p1')
        store.apply(self.row(C + 'S1.relation', '架空 太郎：隣人'), person_ref='p1')
        store.apply(self.row(C + 'S2.relation', '架空 次郎：世話役'), person_ref='p2')
        self.reader('work').apply(self.talk('pref.work', 'mornings', 't1'))
        for bad in ((), ('pref.',), ('stakeholder',), ('stakeholder.work.L-SYN-A.', 'pref.')):
            self.expect('prefix_not_reserved', lambda: store.remove_prefixes(bad))
        self.assertEqual(store.remove_prefixes(('stakeholder.work.L-SYN-A.',))['affected_count'], 2)
        self.assertEqual(store.remove_prefixes(('stakeholder.work.L-SYN-A.',))['affected_count'], 0)
        self.assertEqual(self.values('work'), ['mornings'])
        out = store.forget_person('p1', 'owner-forget-1')
        self.assertEqual((out['affected_count'], store.list_keys()['blocked_persons']), (1, ['p1']))
        self.assertEqual(store.forget_person('p1', 'owner-forget-2')['affected_count'], 0)
        self.expect('person_forgotten', lambda: store.apply(self.row(A + 'S9.relation'), person_ref='p1'))
        self.assertEqual(self.values('private'), ['架空 次郎：世話役'])
        accepted = self.root / 'accepted.md'
        accepted.write_text(accepted.read_text().replace('"blocked_persons":["p1"]', '"blocked_persons":[]'))
        self.expect('split_store_revision', lambda: self.values('private'))   # the two files must agree on who is blocked

    def test_the_word_check_sees_the_same_forms_as_the_store(self):
        made = ('L-SYN-A/stakeholders.yaml#S1', 'sheet:L-SYN-A:S1:relation:2026-01-05:0123abcd:v1', A + 'S1.relation')
        for text in ('架空 太郎：窓口', '架空 太郎（総務）：相談役。定例は月2回'):
            self.assertIsNone(sheets.blocked_word(text, *made))
        for text in ('架空 太郎：窓口。PINは1234', '架空 太郎：窓口。tokenはabc', '電話 ' + '090' + '1234' + '5678', '住 所の係', '1234 ' + '5678 ' + '9012 ' + '3456'):
            self.assertIsNotNone(sheets.blocked_word(text, *made), text)
            self.expect('sheet_row_not_adoptable', lambda: self.sheet().apply(self.row(A + 'S1.relation', text), person_ref='p1'))
        self.assertEqual('sensitive', sheets.blocked_word('架空 太郎：窓口', 'home_address/x'))

    def test_a_row_with_a_word_listed_later_is_withheld_and_can_be_removed(self):
        rid = self.sheet().apply(self.row(A + 'S1.relation', '架空 太郎：目次の係'), person_ref='p1')['id']
        self.sheet().apply(self.row(A + 'S2.relation'), person_ref='p2')
        with later_words('目次'):
            out = self.reader('work').select()
            self.assertEqual(([r['value'] for r in out['records']], out['withheld']), (['架空 太郎：窓口'], [rid]))
            self.assertEqual(self.reader('work').manage()['withheld'], [])   # a sheet row is only counted there
            self.expect('reserved_key_namespace', lambda: self.reader('work').apply(
                {'action': 'forget', 'record_id': rid, 'instruction_source_id': 'f1'}))   # corrected in the sheet, as ever
            self.assertEqual(self.sheet().apply(self.row(A + 'S3.relation'), person_ref='p3')['status'], 'accepted')
            self.assertEqual(self.sheet().apply({'action': 'remove', 'key': A + 'S1.relation'})['affected_count'], 1)
            self.assertEqual(self.reader('work').select()['withheld'], [])

    def test_loading_needs_the_scope_and_the_grant(self):
        self.sheet().apply(self.row(A + 'S1.relation'), person_ref='p1')
        self.assertEqual(self.values('work'), ['架空 太郎：窓口'])
        self.expect('sheet_record_mismatch', lambda: self.values('work', adoption_scopes=()))
        self.expect('sensitive_content_not_permitted', lambda: self.values('work', permitted_sensitive_prefixes=(C,)))
        self.expect('sensitive_content_not_permitted', lambda: self.sheet(permitted_sensitive_prefixes=()).apply(self.row(A + 'S2.relation'), person_ref='p1'))
        self.expect('sheet_record_mismatch', lambda: self.sheet(adoption_scopes=()).apply(self.row(C + 'S2.relation'), person_ref='p1'))
        self.expect('reserved_key_namespace', lambda: self.reader('work').apply(dict(self.row(A + 'S2.relation'))))
        self.expect('invalid_sensitive_policy', lambda: self.values('work', permitted_sensitive_prefixes=('stakeholder.work.L-SYN-A',)))


class BindingTests(EntryTests):
    """The entry: binding v3, rebind, the entries' own operations. The fixture binds with the defaults (low-risk only)."""

    def rebind(self, scope, **kw):
        return entry.rebind_operator(self.context, str(self.source) + '#bootstrap',
                                     entry.sha(self.runtime.read_bytes()), scope, synthetic_instance=self.root, **kw)

    def until(self, days):
        return (self.now + timedelta(days=days)).isoformat()

    def test_default_binding_is_v3_low_risk_only(self):
        binding = json.loads(self.runtime.read_text())['operator_binding']
        self.assertEqual((binding['schema_version'], binding['scopes'], binding['processing_destinations'], binding['entry_scope']),
                         (3, {'health': False, 'stakeholder_sheet': False}, ['current-codex'],
                          list(entry.ENTRY_SCOPE + entry.PLAN_ENTRIES)))
        resolved = self.resolve()
        self.assertEqual((resolved.policy.permitted_sensitive_prefixes, resolved.policy.adoption_scopes,
                          resolved.caller.consult_category), ((), (), 'private'))

    def test_v2_binding_is_held_until_a_rebind(self):
        before = ''.join((self.root / n).read_text() for n in core.FILES)

        def as_v2(data):
            for key in ('scopes', 'processing_destinations'):
                data['operator_binding'].pop(key)
            data['operator_binding'].update(schema_version=2, active_mode='owner_private_planning_current_codex')
        self.mutate(as_v2)
        self.expect_error('rebind_required', self.resolve)
        self.expect_error('rebind_required', self.select)
        self.expect_error('binding_scope_invalid', lambda: self.rebind({'expires_at': self.until(30), 'anything': True}))
        self.expect_error('binding_period_invalid', lambda: self.rebind({}))
        self.expect_error('binding_period_invalid', lambda: self.rebind({'expires_at': self.until(367)}))
        self.expect_error('binding_period_invalid', lambda: self.rebind({'expires_at': self.until(-1)}))
        self.expect_error('runtime_concurrent_change', lambda: entry.rebind_operator(
            self.context, str(self.source) + '#bootstrap', 'wrong', {'expires_at': self.until(30)}, synthetic_instance=self.root))
        out = self.rebind({'expires_at': self.until(200), 'processing_destinations': ['current-codex', 'claude-code']})
        self.assertEqual((out['entry_code'], out['store_files_unchanged'], out['profile_operations']), ('operator_rebound', True, 0))
        self.assertEqual(before, ''.join((self.root / n).read_text() for n in core.FILES))
        data = json.loads(self.runtime.read_text())
        self.assertEqual((data['operator_binding']['schema_version'], data['binding_history'][0]['operator_binding']['schema_version'],
                          data['policies_by_purpose']['planning']['expires_at']), (3, 2, self.until(200)))
        self.assertEqual(self.resolve(processing_destination='claude-code').caller.processing_destination, 'claude-code')
        self.expect_error('processing_destination_mismatch', lambda: self.resolve(processing_destination='other-ai'))
        late = lambda days: entry.resolve_entry(self.context, synthetic_instance=self.root, clock=lambda: self.now + timedelta(days=days))
        self.assertEqual(late(199).binding_id, data['operator_binding']['binding_id'])   # the renewed period
        self.expect_error('permission_expired', lambda: late(201))

    def test_an_expired_binding_is_renewed_only_by_rebind(self):
        self.mutate(lambda d: d['policies_by_purpose']['planning'].update(expires_at='2099-01-01T00:00:00+00:00'))
        self.expect_error('source_scope_mismatch', self.resolve)   # editing the date is not a renewal
        self.rebind({'expires_at': self.until(10)})
        self.assertEqual('synthetic-owner', self.resolve().caller.owner_id)
        self.expect_error('bootstrap_not_configured', lambda: (self.mutate(lambda d: d.pop('operator_binding')),
                                                                 self.rebind({'expires_at': self.until(10)})))

    def test_nothing_in_the_binding_changes_while_a_write_is_cut_off(self):
        self.rebind({'expires_at': self.until(30), 'stakeholder_sheet': True})
        journal = self.root / core.JOURNAL
        journal.write_text('{}')
        journal.chmod(0o600)
        before = self.runtime.read_bytes()
        sheet = replace(self.context, entry='sheet-collect', owner_present=True)
        self.source.write_text(self.source.read_text() + '\n<a id="ok"></a>\n### ok\n\n' + entry.APPROVAL_BEGIN +
                               '\n利用者の回答: L-SYN-A を集めてよい\n' + entry.APPROVAL_END + '\n')
        ref = str(self.source) + '#ok'
        for call in (lambda: self.rebind({'expires_at': self.until(60)}),
                     lambda: entry.grant_scope(sheet, 'L-SYN-A', ref, synthetic_instance=self.root)):
            self.expect_error('recovery_required', call)
        self.assertEqual(before, self.runtime.read_bytes())

    def test_a_late_recovery_after_the_period(self):
        import personal_knowledge_setup as setup
        from types import SimpleNamespace
        keep, late = setup.datetime, self.now + timedelta(days=40)

        class Later(datetime):
            @classmethod
            def now(cls, tz=None):
                return late
        journal = self.root / core.JOURNAL
        after = {n: (self.root / n).read_text() for n in core.FILES}
        journal.write_text(json.dumps({'schema_version': core.SCHEMA, 'owner_id': 'synthetic-owner', 'after': after,
                                       'before': {n: core.digest(t.encode()) for n, t in after.items()}}))
        journal.chmod(0o600)
        with patch.object(setup, 'datetime', Later):
            self.assertEqual('expired', setup.status(self.root)['state'])
            self.assertEqual('recovered_forward', setup.recover(SimpleNamespace(yes=True), self.root)['status'])
        self.assertFalse(journal.exists())

    def test_scopes_and_lists_are_inside_the_approval_hash(self):
        for change in (lambda b: b['scopes'].update(stakeholder_sheet=True), lambda b: b['scopes'].update(health=True),
                       lambda b: b['processing_destinations'].append('claude-code'),
                       lambda b: b['entry_scope'].remove('plc-brief')):
            with self.subTest():
                keep = self.runtime.read_text()
                self.mutate(lambda d: change(d['operator_binding']))
                self.expect_error('source_scope_mismatch', self.resolve)
                self.runtime.write_text(keep)
        self.mutate(lambda d: d['policies_by_purpose']['planning'].update(permitted_sensitive_prefixes=['stakeholder.work.L-SYN-A.']))
        self.expect_error('source_scope_mismatch', self.resolve)

    def test_stored_policy_cannot_carry_a_sensitive_grant(self):
        for field, value in (('permitted_sensitive_keys', ['family.name']), ('permitted_sensitive_prefixes', ['stakeholder.work.L-SYN-A.']),
                             ('adoption_scopes', ['stakeholder_sheet']), ('writer_origin', 'sheet_collect')):
            with self.subTest(field=field):
                keep = self.runtime.read_text()

                def with_grant(d):
                    d['policies_by_purpose']['planning'][field] = value
                    d['operator_binding']['approval_scope_sha256'] = entry.scope_hash(d, d['operator_binding'])
                self.mutate(with_grant)
                self.expect_error('low_risk_scope_required', self.resolve)
                self.runtime.write_text(keep)

    def test_sheet_entry_is_closed_without_the_scope_and_without_the_owner(self):
        sheet = replace(self.context, entry='sheet-collect', owner_present=True)
        listing = lambda c=sheet: entry.list_for_sheet_collect(c, synthetic_instance=self.root)
        self.expect_error('entry_not_in_scope', listing)   # the default binding has no sheet scope
        with patch.object(entry, 'runtime_path') as routing:
            self.expect_error('owner_presence_required', lambda: listing(replace(sheet, owner_present=False)))
            self.expect_error('entry_action_not_permitted', lambda: entry.select_for_consult(sheet, synthetic_instance=self.root))
            self.expect_error('entry_action_not_permitted', lambda: entry.list_for_sheet_collect(self.context, synthetic_instance=self.root))
            self.expect_error('entry_action_not_permitted', lambda: entry.grant_scope(self.context, 'L-SYN-A', 'x#y', synthetic_instance=self.root))
            self.expect_error('owner_presence_required', lambda: self.resolve(entry='ppm-plan'))   # planning: owner present
            self.expect_error('current_real_profile_operations_prohibited', lambda: entry.list_for_sheet_collect(replace(sheet, data_kind='real')))
            routing.assert_not_called()
        self.rebind({'expires_at': self.until(30), 'stakeholder_sheet': True})
        self.assertEqual((listing()['records'], listing()['grants'], listing()['blocked_persons']), ([], [], []))
        self.expect_error('scope_not_granted', lambda: entry.apply_for_sheet_collect(
            sheet, str(self.layer), 'S1', 'relation', 'upsert', synthetic_instance=self.root))
        self.expect_error('source_scope_mismatch', lambda: self.rebind({'expires_at': self.until(30), 'stakeholder_sheet': True,
                                                                         'entry_scope': list(entry.ENTRY_SCOPE)}))   # scope on, entry off

    def test_reserved_keys_and_the_category_of_a_new_record(self):
        with patch.object(entry, 'load_runtime') as loader:
            self.expect_error('reserved_key_namespace', lambda: self.apply(self.event(key='stakeholder.work.L-SYN-A.S1.relation')))
            loader.assert_not_called()
        # The owner's health opens only with the health scope of the binding; the default binding has it off.
        self.expect_error('scope_not_enabled', lambda: self.apply(self.event(key='owner.health.sleep')))
        self.apply(self.event())
        record = self.select()['records'][0]
        self.assertEqual((record['readable_in'], record['origin']), (['private', 'plan'], 'conversation'))
        nowhere = replace(self.context, layer_path=None)
        self.assertEqual(entry.select_for_consult(nowhere, synthetic_instance=self.root)['records'], [])   # undecided
        managed = entry.list_for_manage(nowhere, synthetic_instance=self.root)
        self.assertEqual((managed['records'], managed['unreadable_count']), ([], 1))
        self.assertEqual(len(entry.list_for_manage(self.context, synthetic_instance=self.root)['records']), 1)

    def test_consult_category_reads_the_classification_only(self):
        made = {}
        for name, text in (('biz', 'scope_id: L-1\nscope_name: 家族の予定\nclassification:\n  affiliation: company\n'),
                           ('home', 'scope_id: L-2\nclassification:\n  affiliation: private\n'),
                           ('none', 'scope_id: L-3\nscope_name: plain\ngoal:\n  description: synthetic\n'),
                           ('broken', ': : :\n')):
            made[name] = self.root / 'layers' / ('c-' + name)
            made[name].mkdir()
            (made[name] / 'intent.yaml').write_text(text)
        self.assertEqual([sheets.consult_category(made[n]) for n in ('biz', 'home', 'none', 'broken')] +
                         [sheets.consult_category(self.root / 'layers' / 'absent'), sheets.consult_category(None)],
                         ['work', 'private', 'undecided', 'undecided', 'undecided', 'undecided'])


del EntryTests   # run once, from its own module

if __name__ == '__main__':
    unittest.main()
