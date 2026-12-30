"""sheets.batch in a saved box that carries versions. A real sheets_v1 box archived with version 1 (no
mock of saved_versionable): the refresh step is turned into redit edits from the same diff refresh computes, a row whose
deliverable already has a row is joined and never added again, what redit cannot write is named in not_converted with
its ids, an input redit refuses or holds is never written, and a pair whose WBS side is already set gets the
roadmap side only. Synthetic boxes only."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, tempfile, unittest
from unittest import mock
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent));sys.path.insert(0,str(HERE))
import package, ops, register_edits as rex
import test_registers_edit as tre
write_yaml=tre.write_yaml

BACKLOG='''scope_id: "{scope}"
tasks:
  - id: T001
    name: "research"
    type: research
    status: completed
    owner: ai
    output: "Documents/T001.md"
  - id: T002
    name: "build"
    type: implementation
    status: completed
    owner: ai
    wbs_id: W2
    output: "Documents/T002.md"
  - id: T003
    name: "verify"
    type: verification
    status: pending
    owner: ai
    output: "Documents/T003.md"
'''

def inventory(layer):
    return {str(p.relative_to(layer)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(layer).rglob('*')) if p.is_file()}

class SavedBatch(tre.Base):
    def saved(self,name,versions=True,drift=True):
        """A sheets_v1 box with registers, the Layer's backlog and sheets set up, then archived (version 1). drift: the pair
        W3<->MS1 is broken after the archive, so final fails; without it final passes."""
        layer,root=self.box(name,saved=False)
        scope=package.load(layer/'intent.yaml')['scope_id']
        (layer/'backlog.yaml').write_text(BACKLOG.format(scope=scope))
        for n in ('T001','T002'):(layer/'Documents'/(n+'.md')).parent.mkdir(exist_ok=True);(layer/'Documents'/(n+'.md')).write_text('x')
        w=package.load(root/'wbs.yaml')
        for r in w['wbs']:
            if r['id']=='W3':r['milestone_id']='MS1'
        write_yaml(root/'wbs.yaml',w)
        m=package.load(root/'roadmap.yaml');m['roadmap'][0]['wbs_ids']=['W3'];write_yaml(root/'roadmap.yaml',m)
        write_yaml(root/'todo.yaml',{'todo':[{'id':'D1','title':'build を済ませる','status':'todo','owner':'[unknown]','source':'T002','done_when':'task_completed'}]})
        res=package.archive_course(layer);self.assertTrue(res['pass'],res['errors'])
        if drift:m=package.load(root/'roadmap.yaml');m['roadmap'][0]['wbs_ids']=[];write_yaml(root/'roadmap.yaml',m)   # the drift: W3 says MS1, MS1 does not list W3
        if not versions:
            mf=package.load(root/'manifest.yaml');mf.pop('applies');write_yaml(root/'manifest.yaml',mf)
        self.assertTrue(rex.saved_versionable(layer) or not versions)
        return layer,root
    def refresh_draft(self):
        return {'wbs':[{'deliverable':'調査結果','exit_criteria':'必要な問いに対する証拠と不足が整理されている','from_tasks':['T001']},   # W1 has this deliverable
                       {'deliverable':'動く操作','exit_criteria':'テストが通る','from_tasks':['T003']}],
                'milestones':[{'wbs_id':'W3','milestone_id':'MS1'},{'wbs_id':'W4','milestone_id':'MS1'}]}
    def call(self,layer,data,apply=False):
        write_yaml(layer/'Context/batch.yaml',data);return ops.run(layer,'sheets.batch','Context/batch.yaml',apply=apply)
    def trial(self,layer,data):
        write_yaml(layer/'Context/batch.yaml',data);before=inventory(layer)
        r=ops.run(layer,'sheets.batch','Context/batch.yaml')
        self.assertEqual(before,inventory(layer),'a trial must not change any file of the Layer')
        return r
    def parts(self,r):return {x.get('part'):x for x in r['not_converted']}

    def test_the_refresh_step_becomes_redit_edits_and_names_the_rest(self):
        layer,root=self.saved('sv');r=self.trial(layer,{'steps':[{'op':'sheets.refresh','input':self.refresh_draft()}]})
        self.assertEqual((r['route'],r['saved'],r['applied']),('held',True,False))
        self.assertNotIn('error',r['redit_check']);self.assertEqual(r['redit_check']['held'],[])
        self.assertFalse(r['ready']);self.assertEqual([e['path'] for e in r['final']['errors']],['wbs.yaml#W3'])   # the drift breaks final
        edits=r['redit_input']['edits'];self.assertEqual(r['redit_check']['proposals'],len(edits))
        adds=[e['row_data']['deliverable'] for e in edits if (e['register'],e['op'])==('wbs','add_row')]
        self.assertEqual(adds,['動く操作'])   # 調査結果 is W1 already; it is joined, not added again
        p=self.parts(r)
        self.assertEqual((p['wbs_attach']['wbs_id'],p['wbs_attach']['tasks']),('W1',['T001']))
        self.assertEqual(p['from_tasks']['tasks'],['T003'])
        self.assertEqual(p['todo_close']['ids'],['D1']);self.assertIn('/pm-todo',p['todo_close']['reason'])   # not dropped
        ev=[e for e in edits if e.get('field')=='evidence_refs'];self.assertEqual([(e['row'],e['values']) for e in ev],[('W2',['Documents/T002.md'])])
        self.assertEqual(p['candidate']['wbs_ids'],['W2'])
        self.assertEqual(p['evidence']['tasks'],['T001'])   # T001 is joined to W1 by this draft, its wbs_id is not written yet: its evidence waits
        ms=sorted((e['register'],e['row'],e.get('value',e.get('values'))) for e in edits if e.get('field') in ('milestone_id','wbs_ids'))
        self.assertEqual(ms,[('roadmap','MS1',['W3']),('roadmap','MS1',['W4']),('wbs','W4','MS1')])   # W3 already says MS1, the roadmap side only

    def test_confirmed_input_is_written_and_redit_takes_it(self):
        layer,root=self.saved('sw',drift=False);data={'steps':[{'op':'sheets.refresh','input':self.refresh_draft()}]}
        r=self.trial(layer,data);self.assertTrue(r['ready'])
        before=inventory(layer);w=self.call(layer,{**data,'digest':r['digest']},apply=True)
        new=sorted(set(inventory(layer))-set(before));self.assertEqual(new,[w['redit_input_path']])
        for k in ('wbs','todo','roadmap'):self.assertEqual(before['Sheets/'+k+'.yaml'],inventory(layer)['Sheets/'+k+'.yaml'])
        out=rex.redit(layer,w['redit_input_path']);self.assertEqual(len(out['proposals']),len(r['redit_input']['edits']));self.assertEqual(out['held'],[])

    def test_a_state_only_step_is_named_and_its_evidence_kept(self):
        layer,root=self.saved('ss',drift=False);r=self.trial(layer,{'steps':[{'op':'sheets.refresh','input':{'state_only':True}}]})
        self.assertTrue(r['ready'],r)
        self.assertEqual([(e['register'],e['op'],e['row']) for e in r['redit_input']['edits']],[('wbs','append','W2')])
        self.assertEqual(self.parts(r)['todo_close']['ids'],['D1'])

    def test_a_box_without_versions_is_not_ready_and_nothing_is_written(self):
        layer,root=self.saved('nv',versions=False,drift=False);data={'steps':[{'op':'issue.add','input':{'question':'q'}}]}
        with tre.mock.patch.object(rex,'saved_versionable',return_value=True):   # as an archived box whose versions were never registered
            r=self.trial(layer,data)
            self.assertFalse(r['ready']);self.assertIn('no versions',r['redit_check']['error']);self.assertIn('package.py register',r['note'])
            before=inventory(layer);w=self.call(layer,{**data,'digest':r['digest']},apply=True)
        self.assertNotIn('redit_input_path',w);before['Context/batch.yaml']=inventory(layer)['Context/batch.yaml'];self.assertEqual(before,inventory(layer))

    def test_a_held_row_is_not_ready_and_nothing_is_written(self):
        layer,root=self.saved('sh',drift=False);data={'steps':[{'op':'hypothesis.add','input':{'kind':'problem','claim':'[hypothesis] 合成'}}]}
        r=self.trial(layer,data);self.assertTrue(r['redit_check']['held'],r);self.assertFalse(r['ready']);self.assertIn('held',r['note'])
        before=inventory(layer);w=self.call(layer,{**data,'digest':r['digest']},apply=True)
        self.assertNotIn('redit_input_path',w);before['Context/batch.yaml']=inventory(layer)['Context/batch.yaml'];self.assertEqual(before,inventory(layer))

    def test_a_task_joined_by_the_draft_keeps_its_row_from_being_a_candidate(self):
        layer,root=self.saved('sj');d={'wbs':[{'deliverable':'課題と仮説','exit_criteria':'x','from_tasks':['T003']}]}   # W2's deliverable; T003 is pending
        r=self.trial(layer,{'steps':[{'op':'sheets.refresh','input':d}]})
        p=self.parts(r);self.assertEqual(p['wbs_attach']['wbs_id'],'W2');self.assertNotIn('candidate',p)

    def test_a_todo_status_is_named(self):
        layer,root=self.saved('st');d={'todo':[{'title':'research の結果を読む','from_task':'T001','status':'done'}]}
        r=self.trial(layer,{'steps':[{'op':'sheets.refresh','input':d}]})
        self.assertEqual([e['row_data']['title'] for e in r['redit_input']['edits'] if e['register']=='todo'],['research の結果を読む'])
        p=self.parts(r);self.assertEqual(p['todo_status']['status'],'done');self.assertIn('todo.move',p['todo_status']['reason'])

    # ---- a saved box whose final fails stops before the owner judges -------------------------------------------
    def test_a_box_whose_final_fails_is_not_ready_and_nothing_is_written(self):
        layer,root=self.saved('ff');data={'steps':[{'op':'sheets.refresh','input':self.refresh_draft()}]}
        r=self.trial(layer,data)
        self.assertFalse(r['ready']);self.assertIs(r['final']['pass'],False)
        self.assertEqual([(e['code'],e['path']) for e in r['final']['errors']],[('E_REGISTERS','wbs.yaml#W3')])
        self.assertIn('final',r['note']);self.assertIn('redit では直せない',r['note']);self.assertIn('本人が決める',r['note']);self.assertIn('wbs.yaml#W3',r['note'])
        before=inventory(layer);w=self.call(layer,{**data,'digest':r['digest']},apply=True)
        self.assertNotIn('redit_input_path',w);self.assertFalse(w['ready']);self.assertEqual(rex.proposals(layer),[])   # no redit proposal either
        before['Context/batch.yaml']=inventory(layer)['Context/batch.yaml'];self.assertEqual(before,inventory(layer))

    def test_a_box_whose_final_passes_carries_no_final(self):
        layer,root=self.saved('fp',drift=False);r=self.trial(layer,{'steps':[{'op':'sheets.refresh','input':self.refresh_draft()}]})
        self.assertTrue(r['ready'],r);self.assertNotIn('final',r);self.assertNotIn('note',r['redit_check'])

    def overview(self,layer):
        write_yaml(layer/'Context/ov.yaml',{'today':'2026-12-08'});before=inventory(layer)
        r=ops.run(layer,'sheets.overview','Context/ov.yaml');self.assertEqual(before,inventory(layer),'overview only reads');return r

    def test_overview_names_the_sheet_redit_cannot_fix(self):
        layer,root=self.saved('fo');r=self.overview(layer)
        self.assertIs(r['final']['pass'],False);self.assertIn('wbs.yaml#W3',r['final']['note']);self.assertIn(ops.SAVED_FINAL_FIX,r['final']['note'])
        w=r['sheets']['wbs'];self.assertEqual(w['next'],ops.SAVED_FINAL_FIX);self.assertEqual([e['path'] for e in w['final_errors']],['wbs.yaml#W3'])
        rm=r['sheets']['roadmap'];self.assertEqual(rm['state'],'drift');self.assertTrue(rm['next'].endswith(ops.SAVED_FINAL_BLOCKS))
        self.assertNotIn('final_errors',rm)

    def test_overview_of_a_box_whose_final_passes_is_as_before(self):
        layer,root=self.saved('fq',drift=False);r=self.overview(layer)
        self.assertNotIn('final',r)
        for k,v in r['sheets'].items():
            self.assertNotIn('final_errors',v)
            if v.get('next'):self.assertEqual(v['next'],ops.OVERVIEW_NEXT[k])

    def test_an_unsaved_box_is_not_checked_for_final(self):
        layer,root=self.box('us',saved=False);self.assertIsNone(ops._saved_final(layer));self.assertNotIn('final',self.overview(layer))

    def test_the_sheets_redit_does_not_write_get_no_proviso(self):
        layer,root=self.saved('fb');r=self.overview(layer)
        for k in ('questions','mvps','stakeholders'):
            v=r['sheets'][k];self.assertNotIn('final_errors',v)
            if v.get('next'):self.assertEqual(v['next'],ops.OVERVIEW_NEXT[k])

    def test_a_final_that_cannot_run_is_not_ready(self):
        layer,root=self.saved('fx',drift=False)
        import validate_package
        with tre.mock.patch.object(validate_package,'validate',side_effect=RuntimeError('boom')):
            r=self.trial(layer,{'steps':[{'op':'sheets.refresh','input':self.refresh_draft()}]});o=self.overview(layer)
        self.assertFalse(r['ready']);self.assertIsNone(r['final']['pass']);self.assertIn('実行できない',r['note']);self.assertIn('boom',r['note'])
        self.assertIsNone(o['final']['pass']);self.assertIn('実行できない',o['final']['note'])

    def test_no_versions_and_a_failing_final_name_both(self):
        layer,root=self.saved('nf',versions=False,drift=True);data={'steps':[{'op':'issue.add','input':{'question':'q'}}]}
        with tre.mock.patch.object(rex,'saved_versionable',return_value=True):r=self.trial(layer,data)
        self.assertFalse(r['ready']);self.assertIn('wbs.yaml#W3',r['note']);self.assertIn('package.py register',r['note'])

    def test_the_sweep_says_final_fails(self):
        layer,root=self.saved('fs');write_yaml(layer/'Context/sw.yaml',{'today':'2026-12-08'})
        r=ops.run(layer,'sheets.sweep','Context/sw.yaml')
        self.assertIn('final の検証が落ちている',r['line'])
        rm=[p for p in r['proposals'] if p['sheet']=='roadmap']
        self.assertTrue(rm and rm[0]['next'].endswith(ops.SAVED_FINAL_BLOCKS),r['proposals'])

class LightUnchanged(unittest.TestCase):
    """The light sheets have no registers and are never saved with versions, so _saved_final is None
    and batch, overview and sweep give the same result as as before. To show the branches for saved boxes are not entered, final is
    made to fail (validate is patched) and every result is compared with a run where _saved_final is forced to None (the
    behaviour before that check). Synthetic light boxes only (the fixture of test_sheets_refresh)."""
    def setUp(self):
        import test_sheets_refresh as tsf
        self.tsf=tsf;self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def layer(self,name='L'):return self.tsf.Refresh.layer(self,name)
    def failing(self):   # a final that fails: if that check looked at a light box, its result would change
        return mock.patch('validate_package.validate',return_value={'pass':False,'errors':[{'code':'X','path':'wbs.yaml#W1','message':'synthetic final failure'}]})
    def without_final_check(self):return mock.patch.object(ops,'_saved_final',return_value=None)
    def steps(self):
        d=self.tsf.Refresh.draft(self);d['todo']=[d['todo'][1]]
        return {'steps':[{'op':'sheets.refresh','input':d},{'op':'todo.add','input':{'title':'先方に電話する'}}]}
    def call(self,layer,data,apply=False,name='batch.yaml'):
        write_yaml(layer/'Context'/name,data);return ops.run(layer,'sheets.batch','Context/'+name,apply=apply)
    def sheets(self,layer):return {p.name:p.read_bytes() for p in sorted((layer/'Sheets').glob('*.yaml'))}

    def test_saved_final_is_none_and_final_is_not_run(self):
        layer=self.layer()
        with mock.patch('validate_package.validate',side_effect=AssertionError('final must not run on a light box')) as v:
            self.assertIsNone(ops._saved_final(layer));ops.run(layer,'sheets.overview')
            write_yaml(layer/'Context/b.yaml',self.steps());ops.run(layer,'sheets.batch','Context/b.yaml')
        v.assert_not_called()
        self.assertFalse(rex.saved_versionable(layer))

    def test_batch_trial_is_the_same(self):
        layer=self.layer();data=self.steps()
        with self.failing():now=self.call(layer,data)
        with self.without_final_check():old=self.call(layer,data)
        self.assertEqual(now,old);self.assertTrue(now['ready'],now);self.assertNotIn('final',now);self.assertNotIn('saved',now)
        self.assertEqual(now['route'],'pm');self.assertNotIn('redit_input',now)

    def test_batch_apply_writes_the_same(self):
        a=self.layer('A');b=self.layer('B');data=self.steps()
        self.assertEqual(self.sheets(a),self.sheets(b))
        with self.failing():
            t=self.call(a,data);ra=self.call(a,{**data,'digest':t['digest']},apply=True)
        with self.without_final_check():
            u=self.call(b,data);rb=self.call(b,{**data,'digest':u['digest']},apply=True)
        self.assertEqual(t['digest'],u['digest'])
        self.assertTrue(ra['applied'],ra);self.assertTrue(rb['applied'],rb);self.assertNotIn('final',ra)
        self.assertEqual([w['op'] for w in ra['written']],[w['op'] for w in rb['written']])
        self.assertEqual(ra['remaining'],rb['remaining'])
        self.assertEqual(self.sheets(a),self.sheets(b))   # the same rows are written
        self.assertIn('先方に電話する',[x['title'] for x in package.load(a/'Sheets/todo.yaml')['todo']])

    def test_overview_is_the_same(self):
        layer=self.layer();before=inventory(layer)
        with self.failing():now=ops.run(layer,'sheets.overview')
        with self.without_final_check():old=ops.run(layer,'sheets.overview')
        self.assertEqual(before,inventory(layer));self.assertEqual(now,old)
        self.assertNotIn('final',now)
        for k,v in now['sheets'].items():
            self.assertNotIn('final_errors',v,k);self.assertNotIn(ops.SAVED_FINAL_BLOCKS,str(v.get('next')),k);self.assertNotEqual(v.get('next'),ops.SAVED_FINAL_FIX,k)

    def test_sweep_is_the_same(self):
        a=self.layer('A');b=self.layer('B')
        for l in (a,b):write_yaml(l/'Context/sw.yaml',{'today':'2026-12-08'})
        with self.failing():ra=ops.run(a,'sheets.sweep','Context/sw.yaml')
        with self.without_final_check():rb=ops.run(b,'sheets.sweep','Context/sw.yaml')
        self.assertEqual(ra['line'],rb['line']);self.assertNotIn('final の検証',ra['line'])
        self.assertEqual(ra['proposals'],rb['proposals']);self.assertNotIn('final',ra['overview'])
        self.assertEqual(self.sheets(a),self.sheets(b))

if __name__=='__main__':unittest.main()
