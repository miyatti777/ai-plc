"""sheets.status / sheets.refresh on an aipm box with registers (pm-sheets): the WBS and ToDo sheets
in the same row shape as the light sheets, and the milestones (roadmap.yaml) paired with the WBS rows. Synthetic fixtures
only; each test makes its own temporary Layer."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, tempfile, unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_registers as reg
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, register_edits

BACKLOG='''scope_id: "L-SYN-1"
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
    output:
      - "Documents/T002.md"
  - id: T003
    name: "verify"
    type: verification
    status: pending
    owner: ai
    output: "Documents/T003.md"
'''

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def not_saved(case):
    """registers_fixture makes an archived box, and the state-only update stops on a saved box (test_sheets_guards). Here the box
    stands in for one that is not saved yet."""
    p=mock.patch.object(register_edits,'saved',return_value=False);p.start();case.addCleanup(p.stop)

class RegistersSheets(unittest.TestCase):
    LAYOUT='nested_v1'
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def layer(self,name='L',backlog=BACKLOG,todo=None,wbs_ms=None,roadmap_ids=None):
        layer=self.base/name;root,c=reg.registers_fixture(layer,layout=self.LAYOUT)
        (layer/'backlog.yaml').write_text(backlog);(layer/'Documents').mkdir(exist_ok=True)
        for n in ('T001','T002'):(layer/'Documents'/(n+'.md')).write_text('x')
        f=ops._files(layer)[2]
        if todo is not None:base.write_yaml(f['todo'],{'todo':todo})
        if wbs_ms or roadmap_ids is not None:
            w=package.load(f['wbs'])
            for r in w['wbs']:
                if r['id'] in (wbs_ms or {}):r['milestone_id']=wbs_ms[r['id']]
            base.write_yaml(f['wbs'],w)
            if roadmap_ids is not None:
                m=package.load(f['roadmap']);m['roadmap'][0]['wbs_ids']=roadmap_ids;base.write_yaml(f['roadmap'],m)
        return layer
    def files(self,layer):return ops._files(layer)[2]
    def snap(self,layer):
        f=self.files(layer);return {k:sha(f[k]) for k in ('wbs','todo','roadmap')}|{'backlog':sha(layer/'backlog.yaml')}
    def inp(self,layer,data,name='draft.yaml'):base.write_yaml(layer/'Context'/name,data);return 'Context/'+name
    def todo_row(self,**over):
        r={'id':'D1','title':'research を済ませる','status':'todo','owner':'ai','source':'T001','done_when':'task_completed'};r.update(over);return r

    def test_status_is_not_held_and_lists_the_drift(self):
        layer=self.layer(todo=[self.todo_row()],wbs_ms={'W1':'MS1'},roadmap_ids=[])
        before=self.snap(layer)
        r=ops.run(layer,'sheets.status')
        self.assertEqual(r['route'],'pm',r)
        self.assertEqual([t['id'] for t in r['tasks_without_wbs']],['T001','T002','T003'])
        self.assertEqual([t['id'] for t in r['todo_closable']],['D1'])
        self.assertEqual(r['roadmap_rows'],1)
        self.assertEqual([(p['wbs_id'],p['milestone_id']) for p in r['milestone_pairs_out_of_sync']],[('W1','MS1')])
        self.assertFalse(r['in_sync'])
        self.assertEqual(before,self.snap(layer))   # reads only

    def test_status_finds_a_roadmap_side_drift(self):
        layer=self.layer(roadmap_ids=['W2'])   # W2 does not point back to MS1
        r=ops.run(layer,'sheets.status')
        self.assertEqual([(p['wbs_id'],p['milestone_id']) for p in r['milestone_pairs_out_of_sync']],[('W2','MS1')])

    def draft(self,**extra):
        d={'wbs':[{'deliverable':'調査の報告','exit_criteria':'報告が Documents にある','from_tasks':['T001']},
                  {'deliverable':'動く操作','exit_criteria':'テストが通る','from_tasks':['T002','T003']}],
           'milestones':[{'wbs_id':'W1','milestone_id':'MS1'}]}
        d.update(extra);return d

    def test_refresh_trial_confirm_apply(self):
        layer=self.layer(todo=[self.todo_row()],wbs_ms={'W1':'MS1'},roadmap_ids=[])
        before=self.snap(layer)
        t=ops.run(layer,'sheets.refresh',self.inp(layer,self.draft()))
        self.assertFalse(t['applied'],t);self.assertEqual(t['new_problems'],[],t)
        self.assertEqual(before,self.snap(layer))   # the trial in place puts every file back
        diff=t['diff'];n=len(package.load(self.files(layer)['wbs'])['wbs']);a,b='W'+str(n+1),'W'+str(n+2)
        self.assertEqual([r['id'] for r in diff['wbs_add']],[a,b])
        self.assertEqual(diff['task_wbs'],{'T001':a,'T002':b,'T003':b})
        self.assertEqual([c['id'] for c in diff['todo_close']],['D1'])
        self.assertEqual([(p['wbs_id'],p['milestone_id'],p['milestone_id_before']) for p in diff['milestone_pairs']],[('W1','MS1','MS1')])
        self.assertEqual(diff['evidence_tasks'],['T001','T002'])
        no=ops.run(layer,'sheets.refresh',self.inp(layer,self.draft()),apply=True)   # no digest: nothing is written
        self.assertFalse(no['applied']);self.assertEqual(before,self.snap(layer))
        r=ops.run(layer,'sheets.refresh',self.inp(layer,self.draft(digest=t['digest'])),apply=True)
        self.assertTrue(r['applied'],r)
        f=self.files(layer);wbs={x['id']:x for x in package.load(f['wbs'])['wbs']}
        self.assertEqual(wbs[a]['evidence_refs'],['Documents/T001.md']);self.assertEqual(wbs[a]['status'],'pending_acceptance')
        self.assertEqual(wbs[b]['status'],'planned')   # T003 is still open: evidence only
        self.assertEqual(wbs[a]['owner'],'[unknown]')   # nothing guessed
        self.assertEqual(package.load(f['roadmap'])['roadmap'][0]['wbs_ids'],['W1'])
        self.assertEqual(package.load(f['todo'])['todo'][0]['status'],'done')
        self.assertEqual({t['id']:t.get('wbs_id') for t in package.load(layer/'backlog.yaml')['tasks']},{'T001':a,'T002':b,'T003':b})
        self.assertEqual(ops._registers_problems(layer),set())
        self.assertTrue(ops.run(layer,'sheets.status')['milestone_pairs_out_of_sync']==[])
        self.assertNotIn('accepted',[x['status'] for x in wbs.values()])

    def test_milestone_pair_moves_a_row_between_milestones(self):
        layer=self.layer(roadmap_ids=['W2'])
        f=self.files(layer);m=package.load(f['roadmap']);m['roadmap'].append({'id':'MS2','milestone':'次の提示','period':'undecided','status':'draft'});base.write_yaml(f['roadmap'],m)
        t=ops.run(layer,'sheets.refresh',self.inp(layer,{'milestones':[{'wbs_id':'W2','milestone_id':'MS2'}]}))
        p=t['diff']['milestone_pairs'][0];self.assertEqual((p['milestone_id_before'],p['removed_from']),(None,['MS1']))
        r=ops.run(layer,'sheets.refresh',self.inp(layer,{'milestones':[{'wbs_id':'W2','milestone_id':'MS2'}],'digest':t['digest']}),apply=True)
        self.assertTrue(r['applied'],r)
        ms={x['id']:x for x in package.load(f['roadmap'])['roadmap']}
        self.assertEqual((ms['MS1']['wbs_ids'],ms['MS2']['wbs_ids']),([],['W2']))
        self.assertEqual([x for x in package.load(f['wbs'])['wbs'] if x['id']=='W2'][0]['milestone_id'],'MS2')

    def test_milestone_pair_checks(self):
        layer=self.layer();before=self.snap(layer)
        for bad,why in (([{'wbs_id':'W9','milestone_id':'MS1'}],'WBS row not found'),([{'wbs_id':'W1','milestone_id':'MS9'}],'milestone not found'),
                        ([{'wbs_id':'W1'}],'must be a map'),([{'wbs_id':'W1','milestone_id':'MS1'},{'wbs_id':'W1','milestone_id':'MS1'}],'twice'),('MS1','must be a list')):
            with self.subTest(why=why):
                with self.assertRaisesRegex(ValueError,why):ops.run(layer,'sheets.refresh',self.inp(layer,{'milestones':bad}))
        self.assertEqual(before,self.snap(layer))
        same=self.layer('same',wbs_ms={'W1':'MS1'},roadmap_ids=['W1'])
        r=ops.run(same,'sheets.refresh',self.inp(same,{'milestones':[{'wbs_id':'W1','milestone_id':'MS1'}]}))
        self.assertEqual(r['diff']['milestone_pairs'],[]);self.assertEqual(r['diff']['skipped'][0]['reason'],'既に組になっている')

    def test_a_new_problem_after_writing_puts_everything_back(self):
        layer=self.layer(todo=[self.todo_row()],wbs_ms={'W1':'MS1'},roadmap_ids=[]);before=self.snap(layer)   # the pair W1-MS1 writes roadmap.yaml too
        real=ops._registers_problems
        def worse(l):return real(l)|{('E_REGISTERS','x','synthetic problem')} if (self.files(l)['wbs'].read_bytes()!=orig) else real(l)
        orig=self.files(layer)['wbs'].read_bytes()
        t=ops.run(layer,'sheets.refresh',self.inp(layer,self.draft()))
        with mock.patch.object(ops,'_registers_problems',side_effect=worse):
            tr=ops.run(layer,'sheets.refresh',self.inp(layer,self.draft()))
            self.assertFalse(tr['applied']);self.assertEqual([p['message'] for p in tr['new_problems']],['synthetic problem'])
            self.assertEqual(before,self.snap(layer))
            with self.assertRaisesRegex(ValueError,'synthetic problem'),mock.patch.object(ops,'_trial_problems',return_value=[]):   # reach the write step, as when the trial did not see the problem
                ops.run(layer,'sheets.refresh',self.inp(layer,self.draft(digest=t['digest'])),apply=True)
        self.assertEqual(before,self.snap(layer))   # the written files are back
        self.assertTrue(list((layer/'Context/pm_sheets').glob('*/rolled_back.yaml')))

    def test_trial_keeps_no_copy_and_leaves_a_file_someone_else_changed(self):
        layer=self.layer(todo=[self.todo_row()]);ops.run(layer,'sheets.refresh',self.inp(layer,self.draft(milestones=[])))
        self.assertEqual([q.name for q in (layer/'Context/pm_sheets').glob('_trial_*')] if (layer/'Context/pm_sheets').exists() else [],[])   # removed after a normal trial
        f=self.files(layer);real=ops._registers_problems;n=[0]
        def other(l):
            n[0]+=1
            if n[0]==2:f['todo'].write_bytes(b'todo: []\n# edited elsewhere\n')
            return real(l)
        with mock.patch.object(ops,'_registers_problems',side_effect=other),self.assertRaisesRegex(ValueError,'他の人が変えた'):
            ops.run(layer,'sheets.refresh',self.inp(layer,self.draft(milestones=[])))
        self.assertTrue(f['todo'].read_text().endswith('# edited elsewhere\n'))   # their edit is kept
        kept=list((layer/'Context/pm_sheets').glob('_trial_*/todo.before'));self.assertEqual(len(kept),1)   # and the way back is kept
        for name,data in (('sheets.status',None),('sheets.refresh',{'state_only':True})):   # a trial copy left behind stops the next run
            r=ops.run(layer,name,self.inp(layer,data) if data else None,apply=True)
            self.assertEqual(r['route'],'held');self.assertIn('_trial_',r['reason'])

    def test_status_names_a_missing_milestone_and_reads_a_string_wbs_ids(self):
        layer=self.layer(wbs_ms={'W1':'MS9'})
        r=ops.run(layer,'sheets.status')
        self.assertIn(('W1','MS9'),[(p['wbs_id'],p['milestone_id']) for p in r['milestone_pairs_out_of_sync']])
        s=self.layer('str');f=self.files(s);m=package.load(f['roadmap']);m['roadmap'][0]['wbs_ids']='W2';base.write_yaml(f['roadmap'],m)
        self.assertEqual([(p['wbs_id'],p['milestone_id']) for p in ops.run(s,'sheets.status')['milestone_pairs_out_of_sync']],[('W2','MS1')])

    def test_state_only_on_a_registers_box(self):
        layer=self.layer(todo=[self.todo_row()]);not_saved(self);before=self.snap(layer)
        t=ops.run(layer,'sheets.refresh',self.inp(layer,{'state_only':True}))
        self.assertTrue(t['state_only']);self.assertEqual([c['id'] for c in t['diff']['todo_close']],['D1'])
        self.assertEqual(before,self.snap(layer))
        r=ops.run(layer,'sheets.refresh',self.inp(layer,{'state_only':True}),apply=True)   # no digest needed in the state-only range
        self.assertTrue(r['applied'],r);self.assertEqual(package.load(self.files(layer)['todo'])['todo'][0]['status'],'done')
        held=ops.run(layer,'sheets.refresh',self.inp(layer,{'state_only':True,'milestones':[{'wbs_id':'W1','milestone_id':'MS1'}]}),apply=True)
        self.assertEqual(held['route'],'held');self.assertIn('節目の組',held['reason'])
        held=ops.run(layer,'sheets.refresh',self.inp(layer,{'state_only':True,'wbs':self.draft()['wbs']}),apply=True)
        self.assertEqual(held['route'],'held')

    def test_a_sheets_rule_of_the_case_stops_state_only(self):
        layer=self.layer(backlog=BACKLOG.replace('tasks:','decisions:\n  - "Sheets は redit の手順以外で書かない"\ntasks:',1),todo=[self.todo_row()]);before=self.snap(layer)
        r=ops.run(layer,'sheets.refresh',self.inp(layer,{'state_only':True}),apply=True)
        self.assertEqual(r['route'],'held');self.assertTrue(r['sheets_rules']);self.assertEqual(before,self.snap(layer))
        t=ops.run(layer,'sheets.refresh',self.inp(layer,self.draft(milestones=[])))   # the confirmed refresh shows the rule with the diff
        self.assertTrue(t['sheets_rules'])

    def test_a_saved_box_that_can_carry_versions_stops(self):
        layer=self.layer(todo=[self.todo_row()]);before=self.snap(layer)
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            r=ops.run(layer,'sheets.refresh',self.inp(layer,self.draft()),apply=True)
            self.assertEqual(r['route'],'held');self.assertIn('redit',r['reason'])
            s=ops.run(layer,'sheets.status');self.assertEqual(s['route'],'pm')   # reading stays
        self.assertEqual(before,self.snap(layer))

    def test_wbs_ops_stay_with_the_light_sheets(self):
        layer=self.layer();before=self.snap(layer)
        for name,data in (('wbs.add',{'rows':[{'deliverable':'d','exit_criteria':'e','tasks':['T001']}]}),('wbs.move',{'id':'W1','status':'planned'})):
            r=ops.run(layer,name,self.inp(layer,data),apply=True)
            self.assertEqual(r['route'],'held');self.assertIn('sheets.refresh',r['reason'])
        self.assertEqual(before,self.snap(layer))

    def test_sensitive_layer_stops(self):
        layer=self.layer()
        it=package.load(layer/'intent.yaml');it['goal']={'description':'個人情報の一覧づくり（私的）'};base.write_yaml(layer/'intent.yaml',it)
        with mock.patch.object(ops.backfill_light,'describe',return_value={'privacy':'sensitive','privacy_reason':'synthetic'}):
            self.assertEqual(ops.run(layer,'sheets.status')['route'],'held')
            self.assertEqual(ops.run(layer,'sheets.refresh',self.inp(layer,self.draft()))['route'],'held')

class RegistersSheetsFlat(RegistersSheets):
    """sheets_v1: registers_fixture makes an archived box in a synthetic repository; the stop on a saved box is switched off
    as in test_box_root_ops (it is tested on its own in test_a_saved_box_that_can_carry_versions_stops)."""
    LAYOUT='sheets_v1'
    def setUp(self):
        import test_box_root_ops as tb
        tb.ops_setup(self)

if __name__=='__main__':unittest.main()
