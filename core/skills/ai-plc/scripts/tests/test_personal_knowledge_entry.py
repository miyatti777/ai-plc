"""Synthetic resolver/dispatch checks. Fresh-AI ordinary trials are separate.
No real runtime/profile input. Every fixture is removed by TemporaryDirectory.
"""
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import copy
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # .claude/skills/ai-plc/scripts
import personal_knowledge as core
import personal_knowledge_entry as entry


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aiplc-synthetic-entry-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.now = datetime.now(timezone.utc)
        self.source = self.root / 'grant.md'
        self.source.write_text('<a id="grant"></a>\n### Grant\n\n' + entry.APPROVAL_BEGIN +
                               '\nDirect synthetic owner instruction: planning/current-codex/low-risk.\n' +
                               entry.APPROVAL_END + '\n\n'
                               '<a id="bootstrap"></a>\n### Bootstrap\n\n' + entry.APPROVAL_BEGIN +
                               '\nSynthetic operator explicitly approves this local binding.\n' +
                               entry.APPROVAL_END + '\n')
        self.source.chmod(0o600)
        self.policy = core.Policy(str(self.root), 'synthetic-owner', 'planning',
                                   (self.now-timedelta(days=1)).isoformat(),
                                   (self.now+timedelta(days=20)).isoformat(),
                                   'synthetic-actual-initial-grant',
                                   ('initialize',) + entry.PROFILE_ACTIONS, 'current-codex', 7)
        core.Store(self.policy, core.Caller('synthetic-owner', 'owner_private', 'planning', 'current-codex')).initialize()
        self.runtime = self.root / 'runtime.json'
        self.data = {'data_kind': 'synthetic', 'authorization_source_ref': str(self.source)+'#grant',
                     'policies_by_purpose': {'planning': asdict(self.policy)},
                     'caller': {'owner_id': 'WRONG-OLD-CALLER', 'boundary': 'company',
                                'purpose': 'wrong', 'processing_destination': 'wrong'}}
        self.write_data()
        # The consult names its Layer, and the entry reads the category (here: private) from it.
        self.layer = self.root / 'layers' / 'home'
        self.layer.mkdir(parents=True)
        (self.layer / 'intent.yaml').write_text('scope_id: L-SYN-HOME\nclassification:\n  affiliation: private\n')
        self.context = entry.CurrentContext('plc-consult', 'owner_private', 'planning',
                                            'current-codex', 'synthetic',
                                            'current-direct-owner-planning-request', True,
                                            layer_path=str(self.layer))
        self.bind()

    def bind(self):
        return entry.bind_operator(self.context, str(self.source)+'#bootstrap',
                                   entry.sha(self.runtime.read_bytes()), synthetic_instance=self.root)

    def write_data(self):
        self.runtime.write_text(json.dumps(self.data, ensure_ascii=False))
        self.runtime.chmod(0o600)

    def mutate(self, callback):
        self.data = json.loads(self.runtime.read_text())
        callback(self.data)
        self.write_data()

    def resolve(self, **changes):
        return entry.resolve_entry(replace(self.context, **changes), synthetic_instance=self.root)

    def expect_error(self, code, operation):
        with self.assertRaises(core.KnowledgeError) as caught:
            operation()
        self.assertEqual(code, str(caught.exception))

    def event(self, value='blue', source_id='synthetic-event-1', **overrides):
        e = {'action':'upsert', 'key':'synthetic.preference', 'value':value,
             'kind':'preference', 'risk':'low', 'confirmation':'explicit',
             'interpretation':'synthetic preference interpretation', 'purposes':['planning'],
             'source':{'id':source_id, 'author_id':'synthetic-owner', 'subject':'owner',
                       'nature':'assertion', 'original':'I prefer '+value,
                       'location':'synthetic-message/'+source_id, 'date_precision':'unknown', 'observed_at':None}}
        e.update(overrides)
        return e

    def apply(self, event, **kwargs):
        return entry.apply_for_record(replace(self.context, entry='plc-backfill'), event,
                                      synthetic_instance=self.root, **kwargs)

    def select(self):
        return entry.select_for_consult(self.context, synthetic_instance=self.root)

    def test_fresh_caller_ignores_saved_caller(self):
        r = self.resolve()
        self.assertEqual('synthetic-owner', r.caller.owner_id)
        self.assertEqual('owner_private', r.caller.boundary)
        self.assertNotIn('WRONG', json.dumps([asdict(r.caller), r.provenance]))

    def test_current_uid_is_obtained_independently(self):
        self.mutate(lambda d:d['operator_binding'].update(operator_os_uid=os.getuid()+1))
        self.expect_error('operator_mismatch', self.resolve)

    def test_boolean_uid_not_valid(self):
        self.mutate(lambda d:d['operator_binding'].update(operator_os_uid=True))
        self.expect_error('operator_mismatch', self.resolve)

    def test_unset_binding_is_not_auto_created(self):
        self.mutate(lambda d:d.pop('operator_binding'))
        before = self.runtime.read_bytes()
        self.expect_error('bootstrap_not_configured', self.resolve)
        self.assertEqual(before, self.runtime.read_bytes())

    def test_company_shared_unknown_ban_next_before_any_metadata(self):
        changes = [('context_company_or_shared',{'boundary':'company'}),
                   ('context_company_or_shared',{'boundary':'shared'}),
                   ('context_unclassified',{'boundary':'unknown'}),
                   ('current_request_prohibits_private_operations',{'explicit_ban':True}),
                   ('current_request_prohibits_private_operations',{'read_allowed':False}),
                   ('current_request_prohibits_private_operations',{'write_allowed':False}),
                   ('next_has_no_private_operations',{'entry':'plc-next'}),
                   ('bootstrap_not_authorized',{'bootstrap_allowed':False})]
        for code, update in changes:
            with self.subTest(update=update), patch.object(entry, 'runtime_path') as routing:
                self.expect_error(code, lambda:self.resolve(**update))
                routing.assert_not_called()

    def test_current_context_provenance_required(self):
        self.expect_error('bootstrap_not_authorized',lambda:self.resolve(context_provenance=''))

    def test_wrong_purpose(self):
        self.expect_error('purpose_mismatch',lambda:self.resolve(purpose='work'))

    def test_wrong_destination(self):
        self.expect_error('processing_destination_mismatch',lambda:self.resolve(processing_destination='other-ai'))

    def test_expired_permission(self):
        self.expect_error('permission_expired',lambda:entry.resolve_entry(self.context, synthetic_instance=self.root,
                                                                clock=lambda:self.now+timedelta(days=30)))

    def test_policy_change_cannot_extend_grant(self):
        self.mutate(lambda d:d['policies_by_purpose']['planning'].update(expires_at='2099-01-01T00:00:00Z'))
        self.expect_error('source_scope_mismatch', self.resolve)

    def test_bound_owner_must_match_policy(self):
        self.mutate(lambda d:d['operator_binding'].update(owner_id='different-owner'))
        self.expect_error('owner_mismatch', self.resolve)

    def test_scoped_grant_hash_survives_unrelated_admin_append(self):
        first = self.resolve()
        with self.source.open('a') as f:f.write('\n### Administrative result\nUnrelated text.\n')
        self.assertEqual(first.caller, self.resolve().caller)

    def test_original_grant_changed_is_rejected(self):
        self.source.write_text(self.source.read_text().replace('low-risk', 'all-kinds'))
        self.expect_error('source_scope_mismatch', self.resolve)

    def test_bootstrap_grant_changed_is_rejected(self):
        self.source.write_text(self.source.read_text().replace('explicitly approves', 'denies'))
        self.expect_error('source_scope_mismatch', self.resolve)

    def test_missing_anchor_and_external_source_never_fetch(self):
        self.expect_error('authorization_source_missing',lambda:entry.source_excerpt(str(self.source)+'#absent'))
        self.expect_error('absolute_root_required',lambda:entry.source_excerpt('https://example.invalid/#grant'))

    def test_readonly_body_cannot_apply(self):
        with patch.object(entry, 'load_runtime') as loader:
            self.expect_error('readonly_consult_body',lambda:entry.apply_for_record(self.context,self.event(),synthetic_instance=self.root))
            loader.assert_not_called()

    def test_real_profile_ban_before_metadata_and_core(self):
        c = replace(self.context, data_kind='real', real_profile_allowed=False)
        with patch.object(entry,'runtime_path') as routing,patch.object(entry,'Store') as store:
            self.expect_error('current_real_profile_operations_prohibited',lambda:entry.select_for_consult(c))
            self.expect_error('current_real_profile_operations_prohibited',lambda:entry.apply_for_record(replace(c,entry='plc-backfill'),self.event()))
            routing.assert_not_called(); store.assert_not_called()

    def test_real_context_cannot_use_synthetic_instance(self):
        self.expect_error('synthetic_instance_for_real_forbidden',lambda:self.resolve(data_kind='real'))

    def test_runtime_symlink_rejected(self):
        target=self.root/'other.json';self.runtime.rename(target);self.runtime.symlink_to(target)
        self.expect_error('metadata_unavailable_or_link', self.resolve)

    def test_runtime_hardlink_rejected(self):
        os.link(self.runtime,self.root/'hardlinked.json')
        self.expect_error('metadata_owner_or_link', self.resolve)

    def test_runtime_permissions_rejected_without_fixing(self):
        self.runtime.chmod(0o644)
        self.expect_error('metadata_permissions',self.resolve)
        self.assertEqual(0o644,self.runtime.stat().st_mode & 0o777)

    def test_root_permissions_rejected(self):
        self.root.chmod(0o755)
        self.expect_error('root_owner_or_permissions', self.resolve)

    def test_existing_binding_not_overwritten(self):
        before=self.runtime.read_bytes()
        self.expect_error('unexpected_existing_binding',self.bind)
        self.assertEqual(before,self.runtime.read_bytes())

    def test_binding_expected_version_and_conflict(self):
        self.mutate(lambda d:d.pop('operator_binding'))
        self.expect_error('runtime_concurrent_change',lambda:entry.bind_operator(self.context,str(self.source)+'#bootstrap','wrong',synthetic_instance=self.root))
        with (self.root/core.LOCK).open('rb') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.expect_error('concurrent_writer',self.bind)

    def test_binding_keeps_initial_period_and_all_other_metadata(self):
        saved=json.loads(self.runtime.read_text());saved.pop('operator_binding')
        self.assertEqual(json.loads(json.dumps(self.data)),saved)

    def test_dispatch_save_duplicate_change_forget(self):
        a=self.apply(self.event());self.assertEqual('accepted',a['status']);self.assertTrue(a['core_called'])
        self.assertEqual('blue',self.select()['records'][0]['value'])
        self.assertEqual('duplicate',self.apply(self.event(source_id='synthetic-event-2'))['status'])
        b=self.apply(self.event('green','synthetic-event-3',action='change',replaces_version=1))
        self.assertEqual(2,b['version']);self.assertEqual(['green'],[r['value'] for r in self.select()['records']])
        self.apply({'action':'forget','key':'synthetic.preference','instruction_source_id':'synthetic-forget-1'})
        self.assertEqual([],self.select()['records'])
        private_text=''.join((self.root/n).read_text() for n in core.FILES)
        self.assertNotIn('blue',private_text);self.assertNotIn('green',private_text)

    def test_candidate_expired_other_purpose_excluded(self):
        e=self.event();e['source']['nature']='repost';self.apply(e)
        self.apply(self.event('yellow','synthetic-event-2',key='synthetic.expired',
                              valid_from=(self.now-timedelta(days=3)).isoformat(),
                              valid_until=(self.now-timedelta(days=2)).isoformat()))
        self.expect_error('event_purpose_mismatch',lambda:self.apply(self.event('orange','synthetic-event-3',key='synthetic.other',purposes=['other'])))
        self.assertEqual([],self.select()['records'])

    def test_unpermitted_sensitive_never_saved_even_candidate(self):
        e=self.event('address','synthetic-sensitive');e['source']['nature']='inference'
        self.expect_error('sensitive_content_not_permitted',lambda:self.apply(e))
        self.assertEqual([],self.select()['records'])

    def test_cli_default_omits_profile_body(self):
        self.apply(self.event())
        req={'current_context':asdict(self.context),'action':'select'}
        out=subprocess.run([sys.executable,'-B',entry.__file__,'--synthetic-instance',str(self.root)],
                           input=json.dumps(req),text=True,capture_output=True,check=True)
        self.assertNotIn('blue',out.stdout);self.assertEqual(1,json.loads(out.stdout)['count'])

    def test_a_withheld_record_is_told_by_its_id_and_forgotten_from_a_writing_entry(self):
        rid=self.apply(self.event('blue'))['id'];self.apply(self.event('green','synthetic-event-2',key='synthetic.other'))
        p=self.root/'accepted.md';p.write_text(p.read_text().replace('I prefer blue','my password, blue'))   # as if listed later
        for private in ([],['--private-output']):
            for action in ('select','manage-list'):
                out=subprocess.run([sys.executable,'-B',entry.__file__,'--synthetic-instance',str(self.root),*private],
                                   input=json.dumps({'current_context':asdict(self.context),'action':action}),text=True,capture_output=True,check=True).stdout
                self.assertEqual([rid],json.loads(out)['withheld']);self.assertNotIn('blue',out);self.assertNotIn('password',out)
        forget={'action':'forget','record_id':rid,'instruction_source_id':'synthetic-forget-1'}
        self.expect_error('readonly_consult_body',lambda:entry.apply_for_record(self.context,forget,synthetic_instance=self.root))
        self.assertEqual(1,self.apply(forget)['affected_count'])
        self.assertEqual((['green'],[]),([r['value'] for r in self.select()['records']],self.select()['withheld']))

    def test_core_generic_failure_receipt_is_attempted_not_uncalled(self):
        for method in ['select','apply']:
            for failure in [OSError('unshareable filesystem details'),TypeError('unshareable input'),ValueError('unshareable input')]:
                with self.subTest(method=method,failure=type(failure).__name__), patch.object(entry.Store,method,side_effect=failure) as called:
                    operation=self.select if method=='select' else lambda:self.apply(self.event())
                    with self.assertRaises(core.KnowledgeError) as caught:operation()
                    self.assertEqual('entry_operation_failed',str(caught.exception))
                    self.assertTrue(caught.exception.core_called)
                    called.assert_called_once()

    def test_cli_dispatch_failure_true_and_predispatch_failure_false(self):
        for action in ['select','upsert']:
            ctx=self.context if action=='select' else replace(self.context,entry='plc-backfill')
            request={'current_context':asdict(ctx),'action':action,'event':self.event()}
            method='select' if action=='select' else 'apply'
            out=io.StringIO()
            with patch.object(sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps(request).encode()))),contextlib.redirect_stdout(out),patch.object(entry.Store,method,side_effect=OSError('private-path-or-value')) as called:
                self.assertEqual(2,entry.main(['--synthetic-instance',str(self.root)]))
            self.assertEqual({'ok':False,'entry_code':'entry_operation_failed','core_called':True},json.loads(out.getvalue()))
            self.assertNotIn('private-path-or-value',out.getvalue());called.assert_called_once()
        request['current_context']['boundary']='company';out=io.StringIO()
        with patch.object(sys,'stdin',SimpleNamespace(buffer=io.BytesIO(json.dumps(request).encode()))),contextlib.redirect_stdout(out),patch.object(entry.Store,'apply') as called:
            self.assertEqual(2,entry.main(['--synthetic-instance',str(self.root)]))
        self.assertFalse(json.loads(out.getvalue())['core_called']);called.assert_not_called()


if __name__=='__main__':
    unittest.main()
