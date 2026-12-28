"""sheets.status / sheets.refresh (pm-sheets): bring the two light sheets up to date from the backlog
and the deliverables of a Layer that already ran. Synthetic fixtures only. Each test makes its own temporary Layer."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, json, subprocess, tempfile, unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops

LIGHT_ENTRY={'addon_id':'aipm-light','source':'bundled','addon_version':'0.1','selection_ref':'Context/aipm_recommendation/default_method.json'}
BACKLOG='''scope_id: "L-SYN-LIGHT"
tasks:
  - id: T001
    name: "design"
    type: design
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
  - id: T004
    name: "coordinate"
    type: management
    status: completed
  - id: T005
    name: "send the estimate"
    type: coordination
    status: pending
    owner: user
    due: "2026-12-20"
'''

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

class Refresh(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def layer(self,name='L',goal='synthetic'):
        layer=self.base/name;(layer/'Context/aipm_recommendation').mkdir(parents=True);(layer/'Documents').mkdir()
        (layer/'Context/aipm_recommendation/default_method.json').write_text(json.dumps({'kind':'default_on_no_answer','choice':'aipm-light'}))
        base.write_yaml(layer/'intent.yaml',{'scope_id':'L-SYN-LIGHT','scope_name':'light','owner':'Synthetic fixture','goal':{'description':goal},'addons':[dict(LIGHT_ENTRY)]})
        (layer/'backlog.yaml').write_text(BACKLOG)
        for n in ('T001','T002'):(layer/'Documents'/(n+'.md')).write_text('x')
        package.init(layer)
        return layer
    def inp(self,layer,name,data):base.write_yaml(layer/'Context'/name,data);return 'Context/'+name
    def draft(self,**over):
        d={'wbs':[{'deliverable':'設計の文書','exit_criteria':'比較と決定がある','owner':'ai','from_tasks':['T001']},
                  {'deliverable':'動く操作','exit_criteria':'テストが通る','from_tasks':['T002','T003']}],
           'todo':[{'title':'見積を送る','owner':'user','due':'2026-12-20','from_task':'T005','done_when':'owner_action'},
                   {'title':'設計を読んで確かめる','from_task':'T001'}]}
        d.update(over);return d
    def files(self,layer):return (sha(layer/'Sheets/wbs.yaml'),sha(layer/'Sheets/todo.yaml'),sha(layer/'backlog.yaml'))
    def apply(self,layer,data,name='d.yaml'):
        t=ops.run(layer,'sheets.refresh',self.inp(layer,name,data))
        return ops.run(layer,'sheets.refresh',self.inp(layer,name,{**data,'digest':t['digest']}),apply=True)

    def test_status_on_a_layer_that_ran_with_empty_sheets(self):
        layer=self.layer();before=self.files(layer)
        s=ops.run(layer,'sheets.status')
        self.assertEqual((s['wbs_rows'],s['todo_rows'],s['in_sync']),(0,0,False))
        self.assertEqual([t['id'] for t in s['tasks_without_wbs']],['T001','T002','T003'])   # management / coordination tasks get no row
        self.assertEqual(before,self.files(layer))

    def test_trial_writes_nothing_and_apply_needs_the_same_digest(self):
        layer=self.layer();before=self.files(layer);d=self.draft()
        t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',d))
        self.assertFalse(t['applied']);self.assertEqual(before,self.files(layer))
        self.assertEqual([r['id'] for r in t['diff']['wbs_add']],['W1','W2']);self.assertEqual(t['diff']['task_wbs'],{'T001':'W1','T002':'W2','T003':'W2'})
        self.assertEqual(t['diff']['evidence_tasks'],['T001','T002'])
        for bad in (d,{**d,'digest':'0'*64}):   # no digest, a wrong digest
            r=ops.run(layer,'sheets.refresh',self.inp(layer,'b.yaml',bad),apply=True)
            self.assertFalse(r['applied']);self.assertEqual(before,self.files(layer))
        self.assertFalse((layer/'Context/pm_sheets').exists())   # nothing kept for a run that wrote nothing
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'ok.yaml',{**d,'digest':t['digest']}),apply=True)
        self.assertTrue(r['applied'],r)

    def test_apply_fills_the_sheets_and_hands_completed_tasks_to_wbs_candidate(self):
        layer=self.layer();r=self.apply(layer,self.draft())
        self.assertTrue(r['applied'],r)
        wbs=package.load(layer/'Sheets/wbs.yaml')['wbs']
        self.assertEqual([(x['id'],x['owner'],x['status']) for x in wbs],[('W1','ai','pending_acceptance'),('W2','[unknown]','planned')])   # W2: T003 is still open -> evidence only
        self.assertEqual((wbs[0]['evidence_refs'],wbs[1]['evidence_refs']),(['Documents/T001.md'],['Documents/T002.md']))
        self.assertEqual(r['acceptance_candidates'],['W1']);self.assertNotIn('accepted',[x['status'] for x in wbs])
        todo=package.load(layer/'Sheets/todo.yaml')['todo']
        self.assertEqual([(x['id'],x['title'],x['owner'],x.get('due'),x['source']) for x in todo],
                         [('D1','見積を送る','user','2026-12-20','T005'),('D2','設計を読んで確かめる','[unknown]',None,'T001')])   # no owner, no due unless the task has them
        self.assertTrue(all(x['status']=='todo' and 'pm-sheets refresh' in x['note'] for x in todo))
        ts={t['id']:t for t in package.load(layer/'backlog.yaml')['tasks']}
        self.assertEqual([ts[k].get('wbs_id') for k in ('T001','T002','T003','T004','T005')],['W1','W2','W2',None,None])
        self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])
        rec=layer/r['record'];self.assertTrue((rec/'applied.yaml').is_file())
        self.assertEqual(sorted(p.name for p in (rec/'before').iterdir()),['backlog.yaml','todo.yaml','wbs.yaml'])
        self.assertEqual(package.load(rec/'before/wbs.yaml'),{'wbs':[]})   # what the sheets were before
        self.assertTrue(ops.run(layer,'sheets.status')['tasks_without_wbs']==[])

    def test_second_run_adds_nothing_and_removes_nothing(self):
        layer=self.layer();self.apply(layer,self.draft());after=self.files(layer)
        t=ops.run(layer,'sheets.refresh',self.inp(layer,'again.yaml',self.draft()))
        self.assertEqual((t['diff']['wbs_add'],t['diff']['todo_add'],t['diff']['evidence_tasks']),([],[],[]))
        self.assertEqual(len(t['diff']['skipped']),4);self.assertIn('何も書いていません',t['note'])
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'again2.yaml',{**self.draft(),'digest':t['digest']}),apply=True)
        self.assertFalse(r['applied']);self.assertEqual(after,self.files(layer))

    def test_later_progress_is_picked_up_without_touching_existing_rows(self):
        layer=self.layer();self.apply(layer,self.draft())
        todo=package.load(layer/'Sheets/todo.yaml');todo['todo'][1]['done_when']='task_completed';base.write_yaml(layer/'Sheets/todo.yaml',todo)   # D2 ends when T001 is completed (it is)
        (layer/'Documents/T003.md').write_text('x');(layer/'backlog.yaml').write_text((layer/'backlog.yaml').read_text().replace('status: pending\n    owner: ai\n    output: "Documents/T003.md"','status: completed\n    owner: ai\n    output: "Documents/T003.md"'))
        (layer/'backlog.yaml').write_text((layer/'backlog.yaml').read_text()+'  - id: T006\n    name: "report"\n    type: content\n    status: pending\n    owner: ai\n    output: "Documents/T006.md"\n')
        s=ops.run(layer,'sheets.status')
        self.assertEqual(([t['id'] for t in s['tasks_without_wbs']],s['completed_without_evidence'],[c['id'] for c in s['todo_closable']]),(['T006'],['T003'],['D2']))
        r=self.apply(layer,{'wbs':[{'deliverable':'報告','exit_criteria':'読める','from_tasks':['T006']}],'todo':[{'title':'報告を読む'}]},'later.yaml')
        self.assertTrue(r['applied'],r)
        wbs=package.load(layer/'Sheets/wbs.yaml')['wbs']
        self.assertEqual([(x['id'],x['status']) for x in wbs],[('W1','pending_acceptance'),('W2','pending_acceptance'),('W3','planned')])
        self.assertEqual(wbs[1]['evidence_refs'],['Documents/T002.md','Documents/T003.md'])
        todo=package.load(layer/'Sheets/todo.yaml')['todo']
        self.assertEqual([(x['id'],x['status']) for x in todo],[('D1','todo'),('D2','done'),('D3','todo')])   # D1 (owner_action) is never closed by the AI
        self.assertIn('T001',todo[1]['note']);self.assertTrue(todo[1]['updated_on'])
        self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])

    def test_a_task_joins_the_row_its_deliverable_already_has(self):
        for name,ft in (('by_a_task_of_the_row',['T002','T003']),('by_the_same_deliverable_text',['T003'])):
            with self.subTest(case=name):
                layer=self.layer(name);ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',{'rows':[{'deliverable':'動く操作','exit_criteria':'e','tasks':['T002']}]}),apply=True)
                t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',{'wbs':[{'deliverable':'動く操作','exit_criteria':'e','from_tasks':ft}]}))
                self.assertEqual((t['diff']['wbs_add'],t['diff']['wbs_attach'],t['diff']['task_wbs']),([],{'W1':['T003']},{'T003':'W1'}))   # no second row for the same deliverable

    def test_a_closed_row_takes_no_more_tasks_and_the_rest_of_the_diff_still_comes(self):
        layer=self.layer();ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',{'rows':[{'deliverable':'動く操作','exit_criteria':'e','tasks':['T002']}]}),apply=True)
        w=package.load(layer/'Sheets/wbs.yaml');w['wbs'][0]['status']='cancelled';base.write_yaml(layer/'Sheets/wbs.yaml',w)   # a row cancelled earlier whose task was not (wbs.move itself refuses that now)
        t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',{'wbs':[{'deliverable':'動く操作','exit_criteria':'e','from_tasks':['T002','T003']},{'deliverable':'設計の文書','exit_criteria':'e','from_tasks':['T001']}]}))
        self.assertEqual(([r['deliverable'] for r in t['diff']['wbs_add']],t['diff']['wbs_attach']),(['設計の文書'],{}))
        self.assertIn('cancelled',t['diff']['skipped'][0]['reason'])

    def test_a_task_is_never_joined_to_a_row_of_another_deliverable(self):
        layer=self.layer();ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',{'rows':[{'deliverable':'設計の文書','exit_criteria':'e','tasks':['T001']},{'deliverable':'動く操作','exit_criteria':'e','tasks':['T002']}]}),apply=True)
        for name,row in (('other_row',{'deliverable':'動く操作','exit_criteria':'e','from_tasks':['T001','T003']}),('two_rows',{'deliverable':'動く操作','exit_criteria':'e','from_tasks':['T001','T002','T003']})):
            with self.subTest(case=name):
                t=ops.run(layer,'sheets.refresh',self.inp(layer,name+'.yaml',{'wbs':[row]}))
                self.assertEqual((t['diff']['wbs_attach'],t['diff']['task_wbs']),({},{}));self.assertIn('別の成果の行',t['diff']['skipped'][0]['reason'])

    def test_row_owner_needs_every_task_to_have_that_owner(self):
        layer=self.layer();(layer/'backlog.yaml').write_text(BACKLOG.replace('status: pending\n    owner: ai\n    output: "Documents/T003.md"','status: pending\n    output: "Documents/T003.md"'))   # T003 has no owner
        with self.assertRaisesRegex(ValueError,'owner must be'):ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',{'wbs':[{'deliverable':'d','exit_criteria':'e','owner':'ai','from_tasks':['T002','T003']}]}))
        t=ops.run(layer,'sheets.refresh',self.inp(layer,'e.yaml',{'wbs':[{'deliverable':'d','exit_criteria':'e','from_tasks':['T002','T003']}]}))
        self.assertEqual(t['diff']['wbs_add'][0]['owner'],'[unknown]')

    def test_two_todos_of_one_task_in_one_draft_are_added_once(self):
        layer=self.layer()
        t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',{'todo':[{'title':'見積を送る','from_task':'T005'},{'title':'見積を先方に送付する','from_task':'T005'}]}))
        self.assertEqual([r['title'] for r in t['diff']['todo_add']],['見積を送る'])

    def test_todo_of_a_task_that_already_has_an_open_row_is_not_added_again(self):
        layer=self.layer();self.apply(layer,self.draft())
        t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',{'todo':[{'title':'見積を先方に送付する','from_task':'T005'},{'title':'会議で出た別件','source':'11/28 の定例'}]}))
        self.assertEqual([r['title'] for r in t['diff']['todo_add']],['会議で出た別件'])   # the reworded one is the same todo; the one from a meeting is new
        self.assertIn('T005',t['diff']['skipped'][0]['reason'])

    def test_a_source_that_says_more_than_task_ids_is_not_closed(self):
        layer=self.layer();self.apply(layer,self.draft())
        todo=package.load(layer/'Sheets/todo.yaml')
        todo['todo'][1].update(done_when='task_completed',source='T001 と T003');base.write_yaml(layer/'Sheets/todo.yaml',todo)   # T001 is completed, T003 is not
        self.assertEqual(ops.run(layer,'sheets.status')['todo_closable'],[])
        todo['todo'][1]['source']='T001・T002';base.write_yaml(layer/'Sheets/todo.yaml',todo)   # both completed
        self.assertEqual([c['id'] for c in ops.run(layer,'sheets.status')['todo_closable']],['D2'])

    def test_guesses_are_refused(self):
        cases={'owner_not_from_task':({'wbs':[{'deliverable':'d','exit_criteria':'e','owner':'Alice','from_tasks':['T001']}]},'owner must be'),
               'todo_owner_guessed':({'todo':[{'title':'t','owner':'Alice'}]},'owner must be'),
               'due_not_on_task':({'todo':[{'title':'t','due':'2026-12-01','from_task':'T001'}]},'due は from_task'),
               'due_without_task':({'todo':[{'title':'t','due':'2026-12-01'}]},'due は from_task'),
               'accepted':({'wbs':[{'deliverable':'d','exit_criteria':'e','status':'accepted','from_tasks':['T001']}]},'status must be draft or planned'),
               'candidate':({'wbs':[{'deliverable':'d','exit_criteria':'e','status':'pending_acceptance','from_tasks':['T001']}]},'status must be draft or planned'),
               'done_by_ai':({'todo':[{'title':'t','status':'done','from_task':'T005'}]},'status done は'),
               'unknown_task':({'wbs':[{'deliverable':'d','exit_criteria':'e','from_tasks':['T999']}]},'task not found in backlog'),
               'evidence_key':({'wbs':[{'deliverable':'d','exit_criteria':'e','evidence_refs':['x'],'from_tasks':['T001']}]},'must be a map with only'),
               'row_without_tasks':({'wbs':[{'deliverable':'d','exit_criteria':'e'}]},'from_tasks is required'),
               'source_and_from_task':({'todo':[{'title':'t','source':'定例','from_task':'T005'}]},'片方だけ'),
               'layer_owner_is_a_guess':({'todo':[{'title':'t','owner':'Synthetic fixture'}]},'owner must be'),
               'task_that_gets_no_row':({'wbs':[{'deliverable':'d','exit_criteria':'e','from_tasks':['T004']}]},'行にしないタスク'),
               'draft_of_another_layer':({'scope_id':'L-OTHER','wbs':[{'deliverable':'d','exit_criteria':'e','from_tasks':['T001']}]},'scope_id'),
               'id_like_source':({'todo':[{'title':'t','source':'I1'}]},None)}
        for name,(data,why) in cases.items():
            with self.subTest(case=name):
                layer=self.layer(name);before=self.files(layer)
                if why is None:   # checked by the sheet's own rules on a copy: the trial already shows the problem, and apply writes nothing
                    t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',data))
                    self.assertTrue(t['new_problems'],t)
                    r=ops.run(layer,'sheets.refresh',self.inp(layer,'e.yaml',{**data,'digest':t['digest']}),apply=True)
                    self.assertFalse(r['applied']);self.assertFalse((layer/'Context/pm_sheets').exists())
                else:
                    with self.assertRaisesRegex(ValueError,why):ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',data),apply=True)
                self.assertEqual(before,self.files(layer))

    def test_layer_changed_after_the_trial_stops(self):
        layer=self.layer();d=self.draft();t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',d))
        ops.run(layer,'todo.add',self.inp(layer,'t.yaml',{'title':'別の人が足した'}),apply=True);before=self.files(layer)
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'e.yaml',{**d,'digest':t['digest']}),apply=True)
        self.assertFalse(r['applied']);self.assertIn('digest が合わない',r['note']);self.assertEqual(before,self.files(layer))

    def test_failure_midway_puts_every_file_back(self):
        layer=self.layer();d=self.draft();t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',d));before=self.files(layer)
        with mock.patch('package.wbs_candidate',side_effect=ValueError('boom')):
            with self.assertRaisesRegex(ValueError,'boom'):ops.run(layer,'sheets.refresh',self.inp(layer,'e.yaml',{**d,'digest':t['digest']}),apply=True)
        self.assertEqual(before,self.files(layer))
        rec=[p for p in (layer/'Context/pm_sheets').iterdir()][0];self.assertTrue((rec/'rolled_back.yaml').is_file());self.assertFalse((rec/'applied.yaml').exists())

    def test_backlog_write_failure_puts_every_file_back(self):
        layer=self.layer();d=self.draft();t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',d));before=self.files(layer)
        with mock.patch.object(ops,'_write_backlog',side_effect=OSError('disk')):
            with self.assertRaises(OSError):ops.run(layer,'sheets.refresh',self.inp(layer,'e.yaml',{**d,'digest':t['digest']}),apply=True)
        self.assertEqual(before,self.files(layer))

    def test_a_file_someone_else_changed_midway_is_left_and_named_with_the_cause(self):
        layer=self.layer();d=self.draft();t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',d));wbs_before=sha(layer/'Sheets/wbs.yaml');bl_before=sha(layer/'backlog.yaml')
        def boom(l,task):   # another thread edits todo.yaml after this run wrote it, then the run fails
            (layer/'Sheets/todo.yaml').write_text((layer/'Sheets/todo.yaml').read_text()+'# edited elsewhere\n');raise ValueError('ORIGINAL CAUSE')
        with mock.patch('package.wbs_candidate',side_effect=boom):
            with self.assertRaisesRegex(ValueError,'ORIGINAL CAUSE.*Sheets/todo.yaml'):ops.run(layer,'sheets.refresh',self.inp(layer,'e.yaml',{**d,'digest':t['digest']}),apply=True)
        self.assertEqual((wbs_before,bl_before),(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml')))   # this run's own files are put back
        self.assertTrue((layer/'Sheets/todo.yaml').read_text().endswith('# edited elsewhere\n'))   # their edit is not overwritten

    def test_a_file_changed_between_the_diff_and_the_write_stops_before_writing(self):
        layer=self.layer();d=self.draft();t=ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',d));real=ops._trial_problems
        def late(l,dd,files,**kw):   # someone adds a todo after the diff was made, before the first write
            out=real(l,dd,files,**kw);(layer/'Sheets/todo.yaml').write_text('todo:\n- id: D9\n  title: late\n  status: todo\n  owner: \'[unknown]\'\n');return out
        with mock.patch.object(ops,'_trial_problems',side_effect=late):
            with self.assertRaisesRegex(ValueError,'差分を作った後に変わった'):ops.run(layer,'sheets.refresh',self.inp(layer,'e.yaml',{**d,'digest':t['digest']}),apply=True)
        self.assertEqual(package.load(layer/'Sheets/todo.yaml')['todo'][0]['id'],'D9');self.assertEqual(package.load(layer/'Sheets/wbs.yaml'),{'wbs':[]})
        self.assertFalse((layer/'Context/pm_sheets').exists())

    def test_sensitive_layer_is_read_only_when_the_owner_chose_it(self):
        layer=self.layer(goal='個人情報の一覧を整える');before=self.files(layer)
        for name,data in (('sheets.status',None),('sheets.refresh',self.draft())):
            r=ops.run(layer,name,self.inp(layer,'s.yaml',data) if data else None,apply=True)
            self.assertEqual(r['route'],'held',r);self.assertIn('allow_sensitive',r['reason'])
        self.assertEqual(before,self.files(layer))
        s=ops.run(layer,'sheets.status',self.inp(layer,'ok.yaml',{'allow_sensitive':True}))
        self.assertEqual(s['route'],'pm');self.assertEqual(len(s['tasks_without_wbs']),3)

    def test_saved_boxes_are_held(self):   # a box with registers is no longer held (test_sheets_registers)
        import register_edits
        layer=self.layer();before=self.files(layer)
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            self.assertEqual(ops.run(layer,'sheets.refresh',self.inp(layer,'d.yaml',self.draft()),apply=True)['route'],'held')
        self.assertEqual(before,self.files(layer))

    def test_cli(self):
        layer=self.layer();i=self.inp(layer,'d.yaml',self.draft())
        out=subprocess.run([sys.executable,str(METHOD/'package.py'),'op','--name','sheets.status','--layer',str(layer)],capture_output=True,text=True)
        self.assertEqual(out.returncode,0,out.stdout+out.stderr);self.assertFalse(json.loads(out.stdout)['in_sync'])
        out=subprocess.run([sys.executable,str(METHOD/'package.py'),'op','--name','sheets.refresh','--layer',str(layer),'--input',i],capture_output=True,text=True)
        self.assertEqual(out.returncode,0,out.stdout+out.stderr);self.assertEqual(len(json.loads(out.stdout)['digest']),64)

if __name__=='__main__':unittest.main()
