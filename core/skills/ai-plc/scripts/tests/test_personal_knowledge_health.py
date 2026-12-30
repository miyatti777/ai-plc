"""Synthetic checks: the owner's own health and the planning entries (ppm-consult /
ppm-plan), and that the sheet rows and the owner's health are the only two exceptions that can be adopted.

Every sentence here is made up. No real runtime/profile input; every fixture is removed by TemporaryDirectory.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import personal_knowledge as core
import personal_knowledge_entry as entry
import test_personal_knowledge_entry as base

NOW = datetime.now(timezone.utc)
A = 'stakeholder.work.L-SYN-A.'
ACTIONS = ('initialize', 'select', 'manage', 'list_keys', 'remove_prefix') + entry.PROFILE_ACTIONS


def said(key='owner.health.sleep', value='寝不足', source_id='h1', original=None, **overrides):
    """A made-up health statement by the owner, as the recording AI would hand it in."""
    e = {'action': 'upsert', 'key': key, 'value': value, 'kind': 'situation', 'risk': 'sensitive',
         'confirmation': 'explicit', 'interpretation': '', 'purposes': ['planning'],
         'source': {'id': source_id, 'author_id': 'synthetic-owner', 'subject': 'owner', 'nature': 'assertion',
                    'original': original or ('今週は' + value + 'で疲れている'), 'location': 'synthetic-talk/' + source_id,
                    'date_precision': 'unknown', 'observed_at': None}}
    for k, v in overrides.items():
        if k in e['source']:
            e['source'][k] = v
        else:
            e[k] = v
    return e


class HealthStoreTests(unittest.TestCase):
    """The store called directly, with the Policy an entry builds when the health scope is on."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aiplc-synthetic-health-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.policy = core.Policy(str(self.root), 'synthetic-owner', 'planning', (NOW - timedelta(days=1)).isoformat(),
                                  (NOW + timedelta(days=300)).isoformat(), 'synthetic', ACTIONS, 'synthetic-ai', 7,
                                  permitted_sensitive_prefixes=(core.HEALTH_PREFIX,), adoption_scopes=('health',))
        self.caller = core.Caller('synthetic-owner', 'owner_private', 'planning', 'synthetic-ai')
        core.Store(self.policy, self.caller).initialize()

    def store(self, category='private', days=0, **changes):
        return core.Store(replace(self.policy, **changes), replace(self.caller, consult_category=category),
                          clock=lambda: NOW + timedelta(days=days))

    def values(self, category, days=0, **changes):
        return sorted(r['value'] for r in self.store(category, days, **changes).select()['records'])

    def files(self):
        return ''.join((self.root / n).read_text() for n in core.FILES)

    def expect(self, code, call):
        with self.assertRaises(core.KnowledgeError) as caught:
            call()
        self.assertEqual(code, str(caught.exception))

    def test_adopted_without_a_question_and_read_in_private_and_plan_only(self):
        out = self.store('work').apply(said())   # said in a work consult: kept, but not read there
        self.assertEqual((out['status'], out['version']), ('accepted', 1))
        record = json.loads(self.files().split('```json\n')[1].split('\n```')[0])['records'][0]
        self.assertEqual((record['risk'], record['readable_in'], record['origin'], record['period_origin']),
                         ('sensitive', ['private', 'plan'], 'conversation', 'policy'))
        self.assertEqual(core.stamp(record['valid_until']) - core.stamp(record['valid_from']), timedelta(days=30))
        self.assertEqual((self.values('private'), self.values('plan')), (['寝不足'], ['寝不足']))
        self.assertEqual((self.values('work'), self.values('undecided'), self.values(None)), ([], [], []))
        managed = self.store('work').manage()
        self.assertEqual((managed['records'], managed['unreadable_count']), ([], 1))   # counted, no key

    def test_stated_period_and_the_thirty_days(self):
        self.store().apply(said(valid_until=(NOW + timedelta(days=3)).isoformat()))
        self.store().apply(said('owner.health.back', '腰痛', 'h2'))
        self.assertEqual(self.values('private', days=2), ['寝不足', '腰痛'])
        self.assertEqual(self.values('private', days=4), ['腰痛'])        # the period the owner stated
        self.assertEqual(self.values('private', days=29), ['腰痛'])
        self.assertEqual(self.values('private', days=31), [])            # 30 days when no period is stated

    def test_not_adoptable_is_not_stored_at_all(self):
        before = self.files()
        cases = (('health_subject_not_owner', said(subject='other', value='けが', original='友人のけがが心配')),
                 ('health_subject_not_owner', said(subject='unknown')),
                 ('health_not_adoptable', said(nature='inference')),
                 ('health_not_adoptable', said(nature='quotation')),
                 ('health_not_adoptable', said(confirmation='candidate')),
                 ('health_not_adoptable', said(value='発熱', original='今週は寝不足')),              # not in the original
                 ('health_not_adoptable', said(risk='third_party')),
                 ('health_not_adoptable', said(original='家族の集まりが続いて寝不足')),        # not only about the owner
                 ('health_not_adoptable', said(original='子ども会の当番で寝不足')),
                 ('health_not_adoptable', said(original='寝不足で住所録の整理が進まない')),
                 ('health_not_adoptable', said(original='寝不足の連絡は ' + 'a' + '@' + 'example.com')),
                 ('health_key_invalid', said(key='owner.health.' + 'Sleep-1')),
                 ('health_key_invalid', said(key='owner.health.')))
        for code, event in cases:
            with self.subTest(code=code, event=event['source']['original']):
                self.expect(code, lambda: self.store().apply(event))
        self.assertEqual(self.files(), before)   # not even a candidate

    def test_said_again_is_a_new_version_and_counts_the_period_again(self):
        first = self.store().apply(said())
        self.assertEqual(self.store(days=1).apply(said())['status'], 'duplicate')      # the same source: nothing new
        again = self.store(days=20).apply(said(source_id='h2'))                         # the same value, a new source
        self.assertEqual((first['version'], again['status'], again['version']), (1, 'accepted', 2))
        self.assertEqual(self.values('private', days=45), ['寝不足'])                     # 20 + 30 > 45
        changed = self.store(days=21).apply(said(value='睡眠不足', source_id='h3', original='睡眠不足が続く'))
        self.assertEqual((changed['status'], changed['version']), ('accepted', 3))     # a changed value: not a candidate
        self.assertEqual(self.values('private', days=21), ['睡眠不足'])
        self.assertEqual(self.values('private', days=52), [])
        late = self.store(days=60).apply(said(source_id='h4'))                          # after the period ran out
        self.assertEqual((late['status'], self.values('private', days=60)), ('accepted', ['寝不足']))

    def test_forget_and_withdraw_leave_the_topic_open_but_never_bring_a_source_back(self):
        self.store().apply(said())
        self.store().apply(said(source_id='h2'))
        out = self.store().apply({'action': 'forget', 'key': 'owner.health.sleep', 'instruction_source_id': 'owner-forget-1'})
        self.assertEqual(out['affected_count'], 2)
        self.assertNotIn('寝不足', self.files())
        doc = json.loads(self.files().split('```json\n')[1].split('\n```')[0])
        self.assertEqual((doc['blocked_keys'], doc['blocked_sources']), ([], ['h1', 'h2']))   # IDs only, no value
        self.assertEqual((self.values('private'), self.values('plan')), ([], []))
        for old in ('h1', 'h2'):   # the recording step run again on the same message
            self.expect('source_forgotten', lambda: self.store().apply(said(source_id=old)))
        self.assertEqual(self.store().apply(said(source_id='h3'))['status'], 'accepted')   # said again later
        self.assertEqual(self.values('private'), ['寝不足'])
        self.store().apply({'action': 'withdraw', 'key': 'owner.health.sleep', 'instruction_source_id': 'owner-withdraw-1'})
        self.assertEqual(self.values('plan'), [])
        self.expect('source_forgotten', lambda: self.store().apply(said(source_id='h3')))
        self.assertEqual(self.store().apply(said(source_id='h4'))['version'], 2)
        accepted = self.root / 'accepted.md'
        accepted.write_text(accepted.read_text().replace('"blocked_sources":["h1","h2","h3"]', '"blocked_sources":[]'))
        self.expect('split_store_revision', lambda: self.values('private'))   # both files must agree

    def test_the_health_exception_needs_its_scope_and_its_shape(self):
        self.expect('health_scope_required', lambda: self.store(adoption_scopes=()).apply(said()))
        self.expect('health_scope_required', lambda: self.store(permitted_sensitive_prefixes=()).apply(said()))
        self.expect('sensitive_content_not_permitted',   # a health word under another key: not stored
                    lambda: self.store().apply(said(key='note.today', original='健康のために歩く', value='歩く')))
        self.expect('reserved_key_namespace', lambda: self.store().apply(said(key=A + 'S1.relation')))
        sheet = self.store(writer_origin='sheet_collect', adoption_scopes=('health', 'stakeholder_sheet'))
        self.expect('sheet_key_required', lambda: sheet.apply(said()))   # the sheet writer cannot write health
        self.store().apply(said())
        self.expect('health_record_mismatch', lambda: self.values('private', adoption_scopes=()))   # scope switched off
        self.expect('event_fields_mismatch', lambda: self.store().apply(dict(said(source_id='h9'), readable_in=['work'])))

    def test_a_stored_record_is_checked_again_when_it_is_loaded(self):
        self.store().apply(said())
        accepted = self.root / 'accepted.md'
        keep = accepted.read_text()
        for old, new, code in (('"readable_in":["private","plan"]', '"readable_in":["work","plan"]', 'health_record_mismatch'),
                               ('"subject":"owner"', '"subject":"other"', 'adopted_provenance_mismatch'),
                               ('"status":"accepted"', '"status":"candidate"', 'record_in_wrong_file')):
            with self.subTest(code=code, old=old):
                accepted.write_text(keep.replace(old, new))
                self.expect(code, lambda: self.values('private'))
        accepted.write_text(keep)
        self.assertEqual(self.values('private'), ['寝不足'])

    def test_a_health_record_with_another_sensitive_word_is_withheld_and_can_be_forgotten(self):
        """A word listed after the save, or a changed file: that record is withheld, the rest goes on."""
        rid = self.store().apply(said())['id']
        self.store().apply(said('owner.health.back', '腰痛', 'h2', '腰痛が続く'))
        accepted = self.root / 'accepted.md'
        accepted.write_text(accepted.read_text().replace('今週は寝不足で', '家族の集まりで今週は寝不足で'))
        out = self.store('plan').select()
        self.assertEqual(([r['value'] for r in out['records']], out['withheld']), (['腰痛'], [rid]))
        self.assertEqual(self.store('work').select()['withheld'], [])   # not even told where it could not be read
        self.assertEqual(self.store().apply(said('owner.health.eye', '目の疲れ', 'h3', '目の疲れがある'))['status'], 'accepted')
        self.store().apply({'action': 'forget', 'record_id': rid, 'instruction_source_id': 'f1'})
        self.assertNotIn('寝不足', self.files())
        self.assertEqual(self.values('private'), ['目の疲れ', '腰痛'])
        self.expect('source_forgotten', lambda: self.store().apply(said()))

    def test_a_forget_by_id_keeps_the_health_version_in_use(self):
        rid = self.store().apply(said())['id']
        self.store().apply(said('owner.health.sleep', '眠れている', 'h2', 'もう眠れている'))
        accepted = self.root / 'accepted.md'
        accepted.write_text(accepted.read_text().replace('今週は寝不足で', '家族の集まりで今週は寝不足で'))
        out = self.store().apply({'action': 'forget', 'record_id': rid, 'instruction_source_id': 'f1'})
        self.assertEqual((out['affected_count'], out['kept_count']), (1, 1))
        self.assertNotIn('寝不足', self.files())
        self.assertEqual(self.values('private'), ['眠れている'])
        self.expect('source_forgotten', lambda: self.store().apply(said()))
        self.assertEqual(self.store().apply(said('owner.health.sleep', '眠れている', 'h2', 'もう眠れている'))['status'], 'duplicate')


class Fixture(unittest.TestCase):
    """The entry test fixture (a private Layer, a default binding) without re-running the entry suite's own tests."""
    setUp, bind, write_data, mutate, resolve, expect_error, event, apply, select = (
        base.EntryTests.setUp, base.EntryTests.bind, base.EntryTests.write_data, base.EntryTests.mutate, base.EntryTests.resolve,
        base.EntryTests.expect_error, base.EntryTests.event, base.EntryTests.apply, base.EntryTests.select)


class HealthEntryTests(Fixture):
    """The entry with a binding that has the health scope on (and a work Layer beside the fixture's private one)."""

    def setUp(self):
        super().setUp()
        entry.rebind_operator(self.context, str(self.source) + '#bootstrap', entry.sha(self.runtime.read_bytes()),
                              {'expires_at': (self.now + timedelta(days=200)).isoformat(), 'health': True},
                              synthetic_instance=self.root)
        self.work = self.root / 'layers' / 'work'
        self.work.mkdir()
        (self.work / 'intent.yaml').write_text('scope_id: L-SYN-WORK\nclassification:\n  affiliation: business\n')
        self.plan = replace(self.context, entry='ppm-plan', layer_path=None, owner_present=True)

    def health(self, context, event, **kw):
        return entry.apply_for_record(context, event, synthetic_instance=self.root, **kw)

    def read(self, context, days=0):
        clock = lambda: datetime.now(timezone.utc) + timedelta(days=days)   # the rebind starts its period now
        return sorted(r['value'] for r in entry.select_for_consult(context, synthetic_instance=self.root, clock=clock)['records'])

    def test_planning_entries_are_plan_and_need_the_owner(self):
        for name in entry.PLAN_ENTRIES:
            with self.subTest(entry=name):
                plan = replace(self.plan, entry=name)
                self.assertEqual(entry.resolve_entry(plan, synthetic_instance=self.root).caller.consult_category, 'plan')
                with patch.object(entry, 'runtime_path') as routing:   # refused before any metadata is read
                    self.expect_error('owner_presence_required', lambda: self.read(replace(plan, owner_present=False)))
                    self.expect_error('layer_not_for_plan_entry', lambda: self.read(replace(plan, layer_path=str(self.work))))
                    self.expect_error('entry_key_not_permitted', lambda: self.health(plan, self.event()))
                    self.expect_error('reserved_key_namespace', lambda: self.health(plan, self.event(key=A + 'S1.relation')))
                    self.expect_error('entry_action_not_permitted', lambda: entry.list_for_manage(plan, synthetic_instance=self.root))
                    for boundary in ('company', 'shared', 'unknown'):
                        self.expect_error('context_company_or_shared' if boundary != 'unknown' else 'context_unclassified',
                                          lambda: self.read(replace(plan, boundary=boundary)))
                    routing.assert_not_called()
        for name in entry.ENTRY_SCOPE:   # no other entry is ever `plan`
            for layer in (None, self.layer, self.work):
                self.assertNotEqual(self.resolve(entry=name, layer_path=layer and str(layer)).caller.consult_category, 'plan')

    def test_health_from_a_planning_consult_and_from_a_record_step(self):
        self.assertEqual(self.health(self.plan, said())['status'], 'accepted')
        recording = replace(self.context, entry='04-operation', layer_path=str(self.work))
        self.assertEqual(self.health(recording, said('owner.health.back', '腰痛', 'h2'))['status'], 'accepted')
        work = replace(self.context, layer_path=str(self.work))
        nowhere = replace(self.context, layer_path=None)
        self.assertEqual((self.read(self.plan), self.read(self.context)), (['寝不足', '腰痛'], ['寝不足', '腰痛']))
        self.assertEqual((self.read(work), self.read(nowhere)), ([], []))   # a work consult and an undecided one
        self.assertEqual(entry.list_for_manage(work, synthetic_instance=self.root)['unreadable_count'], 2)
        self.expect_error('readonly_consult_body', lambda: self.health(self.context, said(source_id='h3')))   # plc-consult
        out = self.health(self.plan, {'action': 'forget', 'key': 'owner.health.sleep', 'instruction_source_id': 'i1'})
        self.assertEqual(out['affected_count'], 1)
        self.assertEqual(self.read(self.plan), ['腰痛'])
        self.expect_error('source_forgotten', lambda: self.health(self.plan, said()))
        self.assertEqual(self.read(self.plan, days=31), [])

    def test_health_is_closed_when_the_scope_is_off(self):
        self.health(self.plan, said())
        self.health(self.plan, said('owner.health.cold', '風邪気味', 'h2', '風邪気味です'))
        self.health(self.plan, {'action': 'withdraw', 'key': 'owner.health.cold', 'instruction_source_id': 'w1'})
        off = lambda: entry.rebind_operator(
            self.context, str(self.source) + '#bootstrap', entry.sha(self.runtime.read_bytes()),
            {'expires_at': (self.now + timedelta(days=100)).isoformat()}, synthetic_instance=self.root)
        self.expect_error('scope_records_remain', off)
        # This binding has the sheet entry switched off: the planning entry purges the health scope, and only that one.
        ref = str(self.source) + '#bootstrap'
        self.expect_error('entry_action_not_permitted', lambda: entry.purge_scope(self.plan, 'stakeholder_sheet', ref, synthetic_instance=self.root))
        self.expect_error('owner_presence_required', lambda: entry.purge_scope(replace(self.plan, owner_present=False), 'health', ref, synthetic_instance=self.root))
        self.expect_error('entry_action_not_permitted', lambda: entry.purge_scope(self.context, 'health', ref, synthetic_instance=self.root))
        self.expect_error('layer_not_for_plan_entry', lambda: entry.purge_scope(replace(self.plan, layer_path=str(self.work)), 'health', ref, synthetic_instance=self.root))
        self.expect_error('context_company_or_shared', lambda: entry.purge_scope(replace(self.plan, boundary='company'), 'health', ref, synthetic_instance=self.root))
        recording = replace(self.context, entry='04-operation', layer_path=str(self.layer))
        self.assertEqual(entry.apply_for_record(recording, self.event(), synthetic_instance=self.root)['status'], 'accepted')
        kept = self.read(self.context)
        purged = entry.purge_scope(replace(self.plan, entry='ppm-consult'), 'health', ref, synthetic_instance=self.root)
        self.assertEqual(purged['affected_count'], 2)
        self.assertEqual(self.read(self.context), [v for v in kept if v not in ('寝不足', '風邪気味')])   # the low-risk record stays
        self.assertTrue(self.read(self.context))
        body = ''.join((self.root / n).read_text() for n in core.FILES)
        self.assertNotIn('寝不足', body)
        self.assertNotIn('風邪気味', body)   # the withdrawn body too
        self.assertEqual(off()['entry_code'], 'operator_rebound')
        self.expect_error('scope_not_enabled', lambda: self.health(self.plan, said(source_id='h3')))

    # Beyond the owner's low-risk statements, what is adopted is only (1) a sheet row written by the sheet-collect
    # entry (test_personal_knowledge_sheet.py) and (2) the owner's own health. Every other sensitive or
    # third-person event is refused from every entry that may write.
    def test_every_other_sensitive_or_third_person_event_is_not_adopted(self):
        writers = [replace(self.context, entry=e, layer_path=str(self.work)) for e in entry.WRITE_ENTRIES]
        writers += [replace(self.plan, entry=e) for e in entry.PLAN_ENTRIES]
        third = lambda **o: self.event(source_id='t-' + str(len(o)), **o)
        events = [
            third(key='colleague.note', risk='third_party'),
            dict(third(key='colleague.note'), source={**self.event()['source'], 'subject': 'other'}),
            third(key='family.note', value='家族の予定', risk='low'),
            third(key='home.address', value='住所', risk='low'),
            third(key='owner.money', value='口座', risk='sensitive'),
            said(subject='other', value='けが', original='友人のけがが心配'),
            said(value='肩こり', original='子ども会の当番で肩こり'),
            said(key=A + 'S1.relation'),
            said(key='stakeholder.private.L-SYN-C.S1.contact'),
        ]
        refused = 0
        for context in writers:
            for event in events:
                try:
                    out = self.health(context, event)
                except core.KnowledgeError:
                    refused += 1
                    continue
                self.assertNotEqual(out['status'], 'accepted', (context.entry, event['key']))
        self.assertEqual(refused, len(writers) * len(events))
        body = ''.join((self.root / n).read_text() for n in core.FILES)
        for word in ('家族の予定', '住所', '口座', 'けが', '肩こり', 'colleague'):
            self.assertNotIn(word, body)
        self.assertEqual(json.loads(body.split('```json\n')[1].split('\n```')[0])['records'], [])
        # And the owner's health itself does go in (the sheet rows: test_personal_knowledge_sheet.py).
        self.assertEqual(self.health(self.plan, said(source_id='ok-1'))['status'], 'accepted')
        body = ''.join((self.root / n).read_text() for n in core.FILES)
        records = json.loads(body.split('```json\n')[1].split('\n```')[0])['records']
        self.assertEqual([(r['key'], r['status'], r['source']['subject']) for r in records],
                         [('owner.health.sleep', 'accepted', 'owner')])


if __name__ == '__main__':
    unittest.main()
