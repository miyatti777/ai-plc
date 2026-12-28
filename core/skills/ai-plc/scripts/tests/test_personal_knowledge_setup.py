"""The first setup end to end, through the command lines. HOME points to a temporary folder in every process here, so the
real store of the machine is never named. Every value is made up."""
import json
import os
from pathlib import Path
import site
import stat
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]   # .claude/skills/ai-plc/scripts
sys.path.insert(0, str(SCRIPTS))
import personal_knowledge as core
import personal_knowledge_sheet as sheets


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aiplc-synthetic-setup-')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve() / 'home'
        self.home.mkdir()
        # PYTHONUSERBASE: a pyyaml installed for the user only is still found with another HOME
        self.env = {**os.environ, 'HOME': str(self.home), 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUSERBASE': site.getuserbase()}
        self.root = Path(self.run_tool('status')['store'])
        self.assertIn(self.home, self.root.parents)   # nothing below runs unless the store is under the temporary HOME

    def run_tool(self, *args, words='', script='personal_knowledge_setup.py', ok=True):
        out = subprocess.run([sys.executable, '-B', str(SCRIPTS / script), *args], input=words, text=True,
                             capture_output=True, env=self.env, timeout=30)
        self.assertEqual('', out.stderr)
        result = json.loads(out.stdout)
        self.assertEqual((ok, 0 if ok else 2), (result['ok'], out.returncode), result)
        return result

    def init(self, *more):
        return self.run_tool('init', '--destination', 'claude-code', '--yes', *more, words='この内容で始めてください')

    def entry(self, action, entry='plc-backfill', ok=True, private=False, **request):
        context = {'entry': entry, 'boundary': 'owner_private', 'purpose': 'planning',
                   'processing_destination': 'claude-code', 'data_kind': 'real', 'context_provenance': 'synthetic-talk/1',
                   'bootstrap_allowed': True, 'real_profile_allowed': True, 'layer_path': None,
                   **request.pop('context', {})}
        return self.run_tool(*(['--private-output'] if private else []), script='personal_knowledge_entry.py', ok=ok,
                             words=json.dumps({'action': action, 'current_context': context, **request}))

    def private_layer(self):
        layer = Path(self.temp.name).resolve() / 'layer'
        layer.mkdir()
        (layer / 'intent.yaml').write_text('scope_id: synthetic\nclassification:\n  affiliation: private\n')
        return {'layer_path': str(layer)}

    def files(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in sorted(self.home.rglob('*')) if p.is_file()}

    def test_nothing_is_written_without_yes_and_without_words(self):
        self.assertEqual('not_configured', self.run_tool('status')['state'])
        plan = self.run_tool('init', '--destination', 'claude-code')
        self.assertEqual((plan['entry_code'], plan['encrypted']), ('plan', False))
        for word in ('試験的', '平文', '権限だけ', '完全ではありません'):
            self.assertIn(word, plan['notice'])
        self.assertEqual('approval_words_required', self.run_tool('init', '--destination', 'claude-code', '--yes', ok=False)['entry_code'])
        self.assertEqual('approval_words_invalid', self.run_tool('init', '--destination', 'claude-code', '--yes',
                                                                  words='ok\n### other', ok=False)['entry_code'])
        self.assertEqual('binding_period_invalid', self.run_tool('init', '--destination', 'claude-code', '--days', '400', ok=False)['entry_code'])
        self.assertEqual([], list(self.home.iterdir()))
        self.assertEqual('metadata_unavailable_or_link' if self.root.exists() else 'root_unavailable_or_link',
                         self.entry('select', ok=False)['entry_code'])   # an unset store holds, it is not created
        self.assertEqual([], list(self.home.iterdir()))

    def test_init_then_save_read_and_forget(self):
        ready = self.init()
        self.assertEqual((ready['entry_code'], ready['state'], ready['scopes']),
                         ('store_ready', 'ready', {'health': False, 'stakeholder_sheet': False}))
        self.assertEqual(0o700, stat.S_IMODE(self.root.stat().st_mode))
        self.assertEqual({0o600}, {stat.S_IMODE(p.stat().st_mode) for p in self.root.iterdir()})
        layer = self.private_layer()
        owner = self.entry('resolve', private=True)['caller']['owner_id']
        event = {'action': 'upsert', 'key': 'pref.meeting_time', 'value': '午前', 'kind': 'preference', 'risk': 'low',
                 'confirmation': 'explicit', 'interpretation': '打ち合わせの時間の好み', 'purposes': ['planning'],
                 'source': {'id': 'talk-1', 'author_id': owner, 'subject': 'owner', 'nature': 'assertion',
                            'original': '打ち合わせは午前がいい', 'location': 'synthetic-talk/1', 'date_precision': 'unknown',
                            'observed_at': None}}
        self.assertEqual('accepted', self.entry('upsert', event=event, context=layer)['status'])
        shown = self.entry('select', entry='plc-consult', context=layer)
        self.assertEqual(1, shown['count'])
        self.assertNotIn('午前', json.dumps(shown, ensure_ascii=False))   # no body unless it is asked for
        self.assertEqual('午前', self.entry('select', entry='plc-consult', context=layer, private=True)['records'][0]['value'])
        self.assertEqual('context_company_or_shared', self.entry('select', ok=False, context={'boundary': 'company'})['entry_code'])
        self.entry('forget', event={'action': 'forget', 'key': 'pref.meeting_time', 'instruction_source_id': 'talk-2'}, context=layer)
        self.assertEqual(0, self.entry('select', entry='plc-consult', context=layer)['count'])
        self.assertNotIn('午前', b''.join(self.files().values()).decode())

    def test_an_existing_store_is_never_overwritten(self):
        self.init()
        before = self.files()
        self.assertEqual('already_configured_or_incomplete',
                         self.run_tool('init', '--destination', 'claude-code', '--yes', words='もう一度', ok=False)['entry_code'])
        self.assertEqual(before, self.files())

    def test_a_folder_with_other_files_is_refused(self):
        self.root.mkdir(parents=True, mode=0o700)
        self.root.chmod(0o700)
        (self.root / 'note.txt').write_text('x')
        self.assertEqual('incomplete_setup', self.run_tool('status')['state'])
        before = self.files()
        self.run_tool('init', '--destination', 'claude-code', '--yes', words='始める', ok=False)
        self.assertEqual(before, self.files())

    def test_a_store_inside_a_git_working_tree_is_refused(self):
        self.init()
        (self.home / '.git').mkdir()
        self.assertEqual('store_inside_repository', self.run_tool('status', ok=False)['entry_code'])
        self.assertEqual('store_inside_repository', self.entry('select', ok=False)['entry_code'])

    def test_a_link_on_the_way_is_refused_and_nothing_is_made_behind_it(self):
        repo = Path(self.temp.name).resolve() / 'repo'
        (repo / 'sub').mkdir(parents=True)
        (repo / '.git').mkdir()
        top = self.root.relative_to(self.home).parts[0]
        (self.home / top).symlink_to(repo / 'sub', target_is_directory=True)
        for more in ([], ['--yes']):
            out = self.run_tool('init', '--destination', 'claude-code', *more, words='始める', ok=False)
            self.assertEqual('root_unavailable_or_link', out['entry_code'])
        self.assertEqual([], list((repo / 'sub').iterdir()))

    def test_a_synthetic_store_in_a_repository_is_refused_too(self):
        repo = Path(self.temp.name).resolve() / 'repo'
        (repo / '.git').mkdir(parents=True)
        where = ('--synthetic-instance', str(repo / 'store'))
        self.assertEqual('store_inside_repository', self.run_tool('init', '--destination', 'claude-code', '--yes', *where,
                                                                   words='始める', ok=False)['entry_code'])
        self.assertEqual(['.git'], [p.name for p in repo.iterdir()])

    def test_approval_words_may_name_a_secret_but_not_carry_one(self):
        self.init()
        before = self.files()
        for words in ('はい。パスワードはabc123です', 'はい。password: abc123', 'はい。鍵は sk-' + 'a1B2' * 6, 'はい ' + '1234 ' + '5678 ' + '9012 ' + '3456'):
            self.assertEqual('approval_words_hold_a_secret',
                             self.run_tool('approve', '--about', '確かめ', '--yes', words=words, ok=False)['entry_code'], words)
        self.assertEqual(before, self.files())
        for words in ('はい。パスワードは保存しないで', 'はい、L-SYN-A を集めてよいです。期限は 180 日で', 'password は入れない'):
            self.assertEqual('approval_recorded', self.run_tool('approve', '--about', '確かめ', '--yes', words=words)['entry_code'], words)

    def test_a_cut_off_write_is_finished_before_the_range_can_change(self):
        """The journal holds a health record. A renew without --health would leave it impossible to finish."""
        self.init('--health')
        owner = self.entry('resolve', private=True)['caller']['owner_id']
        said = {'action': 'upsert', 'key': 'owner.health.sleep', 'value': '寝不足', 'kind': 'situation', 'risk': 'sensitive',
                'confirmation': 'explicit', 'interpretation': '', 'purposes': ['planning'],
                'source': {'id': 'talk-1', 'author_id': owner, 'subject': 'owner', 'nature': 'assertion', 'original': '寝不足が続く',
                           'location': 'synthetic-talk/1', 'date_precision': 'unknown', 'observed_at': None}}
        before = {n: (self.root / n).read_text() for n in core.FILES}
        self.entry('upsert', event=said)
        after = {n: (self.root / n).read_text() for n in core.FILES}
        for n, text in before.items():   # as it is when the write stopped right after its journal
            (self.root / n).write_text(text)
        journal = self.root / core.JOURNAL
        journal.write_text(json.dumps({'schema_version': core.SCHEMA, 'owner_id': owner, 'after': after,
                                       'before': {n: core.digest(t.encode()) for n, t in before.items()}}))
        journal.chmod(0o600)
        kept = self.files()
        for more in ([], ['--yes']):
            self.assertEqual('recovery_required', self.run_tool('renew', '--destination', 'claude-code', *more, words='延ばす', ok=False)['entry_code'])
        self.assertEqual(kept, self.files())
        self.assertEqual('recovered_forward', self.run_tool('recover', '--yes')['status'])
        self.assertEqual('scope_records_remain', self.run_tool('renew', '--destination', 'claude-code', '--yes', words='延ばす', ok=False)['entry_code'])
        self.assertEqual('operator_rebound', self.run_tool('renew', '--destination', 'claude-code', '--health', '--yes', words='延ばす')['entry_code'])

    def test_renew_changes_the_range_and_keeps_the_records(self):
        self.init('--days', '10')
        first = self.run_tool('status')['expires_at']
        plan = self.run_tool('renew', '--destination', 'claude-code')
        self.assertEqual('plan', plan['entry_code'])
        self.assertIn('試験的', plan['notice'])
        out = self.run_tool('renew', '--destination', 'claude-code', '--destination', 'cursor', '--health', '--yes', words='延ばす。体調も入れる')
        self.assertEqual((out['store_files_unchanged'], out['destinations'], out['scopes']['health']),
                         (True, ['claude-code', 'cursor'], True))
        self.assertGreater(out['expires_at'], first)
        self.assertEqual('resolved', self.entry('resolve', context={'processing_destination': 'cursor'})['entry_code'])

    def test_approve_gives_a_reference_that_a_grant_accepts(self):
        self.init('--stakeholder-sheet')
        sheet = {'entry': 'sheet-collect', 'context': {'owner_present': True}}
        ref = self.run_tool('approve', '--about', '案件 L-SYN-A の関係者のシート', '--yes', words='はい、集めてよいです')['authorization_ref']
        self.assertEqual('grant_source_scope_missing',   # the Layer stands only in the question, not in the answer
                         self.entry('grant', ok=False, scope_id='L-SYN-A', authorization_ref=ref, **sheet)['entry_code'])
        ref = self.run_tool('approve', '--about', '関係者のシートを集める', '--yes', words='L-SYN-A は集めてよいです')['authorization_ref']
        self.assertEqual('scope_granted', self.entry('grant', scope_id='L-SYN-A', authorization_ref=ref, **sheet)['entry_code'])
        self.assertEqual(['L-SYN-A'], self.run_tool('status')['granted_layers'])

    def test_recover_finishes_a_cut_off_write(self):
        self.init()
        after = {n: (self.root / n).read_text() for n in core.FILES}
        journal = {'schema_version': core.SCHEMA, 'owner_id': json.loads((self.root / 'runtime.json').read_text())['operator_binding']['owner_id'],
                   'before': {n: core.digest(t.encode()) for n, t in after.items()}, 'after': after}
        path = self.root / core.JOURNAL
        path.write_text(json.dumps(journal))
        path.chmod(0o600)
        self.assertEqual('recovery_required', self.entry('select', ok=False)['entry_code'])
        self.assertTrue(self.run_tool('recover')['recovery_required'])
        self.assertEqual('recovered_forward', self.run_tool('recover', '--yes')['status'])
        self.assertEqual(0, self.entry('select')['count'])


class WithoutThePmAddOn(unittest.TestCase):
    def test_categories_work_and_a_sheet_is_answered_with_a_reason(self):
        with tempfile.TemporaryDirectory(prefix='aiplc-synthetic-nopm-') as tmp:
            layer = Path(tmp) / 'plain'
            layer.mkdir()
            cases = (('scope_id: a\nscope_name: 社内アンケート\n', 'undecided', None),
                     ('scope_id: a\nscope_name: 家族の予定\n', 'private', 'private'),
                     ('scope_id: a\nclassification:\n  affiliation: company\n', 'work', 'work'),
                     ('scope_id: a\nscope_name: 家族の予定\nclassification:\n  affiliation: company\n', 'work', 'private'))
            for text, consult, rows in cases:
                (layer / 'intent.yaml').write_text(text)
                self.assertEqual((consult, rows), (sheets.consult_category(layer), sheets.layer_category(layer)[0]), text)
            keep, path = sheets.METHOD, list(sys.path)
            sheets.METHOD = Path(tmp) / 'absent'
            sys.modules['ops'] = None   # the import fails as it does without the add-on
            try:
                self.assertEqual((None, None, 'the PM add-on (aipm-guided) is not installed'), sheets.rows_of(layer))
            finally:
                sheets.METHOD = keep
                sys.path[:] = path
                del sys.modules['ops']


if __name__ == '__main__':
    unittest.main()
