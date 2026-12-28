"""sheets.sweep (pm-sheets): what 04-operation Phase 7 and the end of Inception run on their own. It
writes the state-only update and lists the drift of every sheet; the rest is only a proposal for /pm-sheets
(sheets.batch) after the owner's confirmation. Synthetic fixtures only; each test makes its own temporary Layer."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import json, tempfile, unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_sheets_state_only as tso
import test_sheets_overview as tov
import test_sheets_registers as tsr
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, register_edits

inventory=tov.inventory
STATE_SHEETS=('Sheets/wbs.yaml','Sheets/todo.yaml')

def changed(before,after):return sorted(k for k in set(before)|set(after) if before.get(k)!=after.get(k))

class SweepLight(unittest.TestCase):
    """AIPM ライトモード: the Layer of the state-only tests (T003 done after a confirmed refresh; the owner did D1, not said)."""
    setUp=tso.StateOnly.setUp;tearDown=tso.StateOnly.tearDown;layer=tso.StateOnly.layer;inp=tso.StateOnly.inp;draft=tso.StateOnly.draft
    files=tso.StateOnly.files;apply=tso.StateOnly.apply;filled=tso.StateOnly.filled;todo=tso.StateOnly.todo

    def test_apply_writes_only_the_state_and_lists_the_rest(self):
        layer=self.filled();before=inventory(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(r['route'],'pm',r);s=r['state_update']
        self.assertEqual((s['state'],s['todo_close'],s['evidence_tasks']),('written',['D3'],['T003']))
        t=self.todo(layer)
        self.assertEqual(t['D3']['status'],'done')
        self.assertEqual((t['D1']['status'],t['D2']['status'],t['D2']['owner']),('todo','todo','[unknown]'))   # owner_action / no words: untouched
        ch=changed(before,inventory(layer))
        self.assertTrue(set(STATE_SHEETS)<=set(ch),ch)
        self.assertEqual([c for c in ch if not (c in STATE_SHEETS or c.startswith('Context/pm_sheets/'))],[],ch)   # nothing but the two sheets and the record
        self.assertEqual(package.load(layer/s['record']/'applied.yaml')['mode'],'state_only')
        self.assertEqual(r['overview']['sheets']['todo']['drift'].get('todo_closable',[]),[])   # the list is made after the write
        self.assertIn('状態だけ更新した',r['line']);self.assertIn('D3',r['line'])
        self.assertIn('note',r)

    def test_trial_writes_nothing_and_leaves_the_settled_drift_out_of_the_proposals(self):
        layer=self.filled();before=inventory(layer)
        r=ops.run(layer,'sheets.sweep')
        self.assertEqual(before,inventory(layer))
        s=r['state_update'];self.assertEqual((s['state'],s['todo_close'],s['evidence_tasks']),('trial',['D3'],['T003']))
        self.assertEqual([x['id'] for x in r['overview']['sheets']['todo']['drift']['todo_closable']],['D3'])   # still there before the write
        todo=[p for p in r['proposals'] if p['sheet']=='todo']
        self.assertTrue(not todo or 'todo_closable' not in todo[0]['counts'],todo)
        self.assertIn('状態だけの更新を書ける',r['line'])

    def test_a_second_sweep_has_nothing_to_write(self):
        layer=self.filled()
        ops.run(layer,'sheets.sweep',apply=True);before=inventory(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(r['state_update']['state'],'nothing');self.assertEqual(before,inventory(layer))

    def test_new_rows_owner_and_due_are_never_written(self):
        layer=self.layer();before=inventory(layer)   # empty sheets: every deliverable task wants a row
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(before,inventory(layer))
        wbs=[p for p in r['proposals'] if p['sheet']=='wbs'][0]
        self.assertEqual(wbs['counts']['tasks_without_wbs'],3);self.assertIn('/pm-sheets',r['entry'])
        self.assertTrue(r['hold_log'].startswith('保留: シートの案（WBS'),r['hold_log'])
        self.assertIn('本人の確定の後',r['line'])

    def test_a_sheets_rule_of_the_case_stops_the_write_but_not_the_list(self):
        layer=self.filled()
        (layer/'backlog.yaml').write_text((layer/'backlog.yaml').read_text().replace('tasks:\n','decisions:\n  - "Sheets は redit の手順以外で書かない"\ntasks:\n',1))
        before=inventory(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(before,inventory(layer))
        self.assertEqual(r['state_update']['state'],'held');self.assertEqual([x['where'] for x in r['sheets_rules']],['backlog.decisions'])
        self.assertIn('決まり',r['entry']);self.assertIn('止まった',r['line'])
        self.assertNotIn('/pm-sheets',r['line']);self.assertNotIn('/pm-sheets',r['hold_log']);self.assertIn('決まりの手順',r['hold_log'])
        self.assertIn('todo_closable',[p for p in r['proposals'] if p['sheet']=='todo'][0]['counts'])   # not settled: still shown

    def test_sensitive_layer_stops_without_reading(self):
        layer=self.layer(goal='個人情報の一覧を整える');before=inventory(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(r['route'],'held');self.assertNotIn('overview',r);self.assertEqual(before,inventory(layer))
        self.assertIn('私的・機密',r['line'])
        with mock.patch.object(ops.backfill_light,'describe',return_value={'privacy':'sensitive','privacy_reason':'synthetic'}):
            ok=ops.run(layer,'sheets.sweep',self.inp(layer,'s.yaml',{'allow_sensitive':True}))
        self.assertEqual(ok['route'],'pm',ok)

    def test_a_source_that_says_more_than_task_ids_is_not_closed(self):   # Phase 7 step 3 goes by todo_close
        layer=self.filled();t=package.load(layer/'Sheets/todo.yaml')
        for r in t['todo']:
            if r['id']=='D3':r['source']='T003 と 見直し'
        base.write_yaml(layer/'Sheets/todo.yaml',t)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertNotIn('D3',r['state_update'].get('todo_close',[]));self.assertEqual(self.todo(layer)['D3']['status'],'todo')

    def test_skipped_todo_is_named_in_the_line(self):
        layer=self.filled();(layer/'Documents/T003.md').unlink()
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertTrue(r['state_update'].get('skipped'),r['state_update']);self.assertIn('飛ばした',r['line'])
        self.assertNotIn('None',r['line']);self.assertIn('検証の結果を読む',r['line'])   # the todo is named by its title

    def test_the_line_is_one_line_and_problems_still_say_not_written(self):
        st={'state':'problems','todo_close':['D3'],'evidence_tasks':[],'skipped':[{'todo':'x','reason':'r'}]}
        self.assertIn('書いていない',ops._sweep_line(st,[],[]))
        e=ops._sweep_line({'state':'error','reason':'ParserError: a\n  b'},[],[])
        self.assertNotIn('\n',e);self.assertIn('a b',e)

    def test_unknown_input_key_is_refused(self):
        layer=self.layer()
        for bad in ({'owner_done':[{'id':'D1','quote':'済んだ'}]},{'state_only':False},{'apply':True}):   # the owner's words go to sheets.refresh, not here
            with self.assertRaises(ValueError):ops.run(layer,'sheets.sweep',self.inp(layer,'b.yaml',bad))

    def test_sweep_is_not_a_batch_step(self):
        self.assertNotIn('sheets.sweep',ops.BATCH_OPS);self.assertIn('sheets.sweep',ops.LIGHT_OPS)

class SweepNoSheets(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def test_a_layer_without_sheets_ends_in_one_line(self):
        layer=self.base/'plain';(layer/'Documents').mkdir(parents=True)
        base.write_yaml(layer/'intent.yaml',{'scope_id':'L-SYN-PLAIN','scope_name':'plain','goal':{'description':'synthetic'}})
        (layer/'backlog.yaml').write_text('scope_id: "L-SYN-PLAIN"\ntasks: []\n');before=inventory(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual((r['route'],r['line']),('none','シートの見回り: シートなし→スキップ'));self.assertEqual(before,inventory(layer))

class SweepRegisters(unittest.TestCase):
    """A box with registers (nested_v1): the drift of the other sheets is a proposal; those sheets are not written."""
    LAYOUT='nested_v1'
    setUp=tov.Overview.setUp;tearDown=tov.Overview.tearDown;layer=tov.Overview.layer;todo_row=tov.Overview.todo_row
    files=tov.Overview.files;drift=tov.Overview.drift
    def others(self,layer):
        f=self.files(layer);return {k:tsr.sha(f[k]) for k in ('roadmap','hypotheses','issues','questions','mvps','stakeholders') if k in f}

    def test_state_is_written_and_the_other_sheets_are_proposals(self):
        layer=self.layer();self.drift(layer);others=self.others(layer);tsr.not_saved(self)
        r=ops.run(layer,'sheets.sweep',tsr.RegistersSheets.inp(self,layer,{'today':'2026-12-07'}),apply=True)
        self.assertEqual(r['route'],'pm',r)
        self.assertEqual((r['state_update']['state'],r['state_update']['todo_close']),('written',['D1']))
        self.assertEqual(package.load(self.files(layer)['todo'])['todo'][0]['status'],'done')
        self.assertEqual(others,self.others(layer))   # roadmap, hypotheses, issues, questions, MVPs, stakeholders: not written
        sheets=[p['sheet'] for p in r['proposals']]
        self.assertTrue({'wbs','roadmap','issues','questions','mvps'}<=set(sheets),sheets)
        self.assertNotIn('todo',sheets)
        self.assertIn('論点',r['hold_log']);self.assertIn('sheets.batch',r['entry'])

    def test_a_saved_box_lists_but_does_not_write(self):
        layer=self.layer();before=inventory(layer)
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(before,inventory(layer))
        self.assertEqual(r['state_update']['state'],'held');self.assertIn('redit',r['state_update']['reason'])
        self.assertEqual(list(r['overview']['sheets']),tov.SHEETS)

    def test_a_trial_copy_left_behind_stops(self):
        layer=self.layer();(layer/'Context/pm_sheets/_trial_20261208T000000').mkdir(parents=True);before=inventory(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(r['route'],'held');self.assertEqual(before,inventory(layer));self.assertIn('控え',r['line'])

    def test_a_failing_refresh_does_not_stop_the_list(self):
        layer=self.layer();real=ops.run
        def fake(l,name,inp=None,apply=False):
            if name=='sheets.refresh':raise ValueError('synthetic failure')
            return real(l,name,inp,apply)
        with mock.patch.object(ops,'run',side_effect=fake):r=ops.sheets_sweep(layer,self.files(layer),{},True)
        self.assertEqual(r['state_update']['state'],'error');self.assertEqual(list(r['overview']['sheets']),tov.SHEETS)
        self.assertIn('途中で止まった',r['line']);self.assertNotIn('書いていない',r['line'])

class SweepRegistersFlat(SweepRegisters):
    LAYOUT='sheets_v1'
    def setUp(self):
        import test_box_root_ops as tb
        tb.ops_setup(self)

class SweepProcedures(unittest.TestCase):
    """The Stage procedures call the sweep."""
    def text(self,rel):return (METHOD.parents[1]/rel).read_text(encoding='utf-8')
    def test_phase7_and_inception_call_the_sweep(self):
        op=self.text('skills/ai-plc/04-operation/SKILL.md');inc=self.text('skills/ai-plc/02-inception/SKILL.md')
        if not any('sheets.sweep' in t for t in (op,inc)):self.skipTest('the Stage skills here do not call the sweep')
        for t in (op,inc):self.assertIn('--name sheets.sweep --apply',t);self.assertIn('シートの見回り: シートなし→スキップ',t);self.assertIn('`error`',t)
        self.assertIn('hold_log',op.split('### Phase 7:',1)[1].split('### Phase 8',1)[0])
    def test_the_ops_procedure_says_the_same_scope(self):
        sh=self.text('skills/aipm-guided/ops/sheets.md')
        sw=sh.split('### タスクの完了と Inception の終わりの見回り',1)[1].split('### ',1)[0]
        for w in ('状態だけの更新','質問を足さない','hold_log','route: none','sheets_rules'):self.assertIn(w,sw)
        self.assertIn('それだけを書く sweep',sh)

if __name__=='__main__':unittest.main()
