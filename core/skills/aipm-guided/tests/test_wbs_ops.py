"""wbs.add / wbs.move on the light sheets: WBS rows made when the backlog is made, the wbs_id written
to the tasks by the same op, and the existing wbs-candidate picking them up at completion.
Synthetic fixtures only. Each test makes its own temporary Layer."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, json, subprocess, tempfile, unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import light, ops

LIGHT_ENTRY={'addon_id':'aipm-light','source':'bundled','addon_version':'0.1','selection_ref':'Context/aipm_recommendation/default_method.json'}
BACKLOG='''scope_id: "L-SYN-LIGHT"
decisions:
  - "keep this line as it is"
tasks:
  - id: T001
    name: "design"   # a comment that must survive
    status: pending
    owner: ai
    output: "Documents/T001.md"
  - id: T002
    name: "build"
    status: pending
    owner: ai
    output:
      - "Documents/T002.md"
  - id: T003
    name: "verify"
    status: pending
    owner: ai
    output: "Documents/T003.md"
  - id: T004
    name: "coordinate"
    type: management
    status: pending
    wbs_id: none
summary:
  task_count: 4
'''

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

class WbsOps(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def layer(self,name='L'):
        layer=self.base/name;(layer/'Context/aipm_recommendation').mkdir(parents=True);(layer/'Documents').mkdir()
        (layer/'Context/aipm_recommendation/default_method.json').write_text(json.dumps({'kind':'default_on_no_answer','choice':'aipm-light'}))
        base.write_yaml(layer/'intent.yaml',{'scope_id':'L-SYN-LIGHT','scope_name':'light','owner':'Synthetic fixture','goal':{'description':'synthetic'},'addons':[dict(LIGHT_ENTRY)]})
        (layer/'backlog.yaml').write_text(BACKLOG)
        package.init(layer)
        return layer
    def inp(self,layer,name,data):base.write_yaml(layer/'Context'/name,data);return 'Context/'+name
    def rows(self):
        return {'rows':[{'deliverable':'設計の文書','exit_criteria':'比較と決定がある','owner':'ai','tasks':['T001']},
                        {'deliverable':'動く操作','exit_criteria':'テストが通る','status':'draft','tasks':['T002','T003']}]}
    def tasks(self,layer):return {t['id']:t for t in package.load(layer/'backlog.yaml')['tasks']}

    def test_trial_changes_nothing_and_apply_writes_rows_and_wbs_ids(self):
        layer=self.layer();i=self.inp(layer,'w.yaml',self.rows())
        before=(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml'))
        t=ops.run(layer,'wbs.add',i)
        self.assertFalse(t['applied']);self.assertEqual(t['new_problems'],[]);self.assertEqual(t['changed_ids'],['W1','W2'])
        self.assertEqual(t['task_wbs'],{'T001':'W1','T002':'W2','T003':'W2'})
        self.assertEqual(before,(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml')))   # the trial writes neither file
        r=ops.run(layer,'wbs.add',i,apply=True)
        self.assertTrue(r['applied'],r)
        rows=package.load(layer/'Sheets/wbs.yaml')['wbs']
        self.assertEqual([(x['id'],x['owner'],x['status']) for x in rows],[('W1','ai','planned'),('W2','[unknown]','draft')])   # owner is not guessed
        self.assertNotIn('tasks',rows[0])   # the row keeps the contract shape
        ts=self.tasks(layer)
        self.assertEqual([ts[k].get('wbs_id') for k in ('T001','T002','T003','T004')],['W1','W2','W2','none'])
        text=(layer/'backlog.yaml').read_text()
        self.assertIn('# a comment that must survive',text);self.assertIn('keep this line as it is',text)   # only wbs_id lines were added
        self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])

    def test_input_path_written_from_the_working_folder(self):
        """a path seen from the current folder failed twice (Layer path doubled). Absolute paths stay refused."""
        layer=self.layer();self.inp(layer,'in.yaml',{});rel='Context/in.yaml'
        base_dir=self.base.resolve();layer=base_dir/layer.name   # the real path: a symlinked TMPDIR would hide a lost refusal
        def given(path):
            return subprocess.run([sys.executable,'-B',str(METHOD/'package.py'),'op','--name','wbs.add','--layer',layer.name,'--input',path],
                                  cwd=base_dir,capture_output=True,text=True).stdout
        expected=given(rel)
        self.assertNotIn('No such file',expected)
        self.assertEqual(expected,given(layer.name+'/'+rel))
        self.assertIn('unsafe relative path',given(str(layer/rel)))
        self.assertIn('No such file',given(layer.name+'/Context/none.yaml'))
        (layer/'Context'/'link.yaml').symlink_to(layer/rel)
        self.assertIn('symlink path refused',given(layer.name+'/Context/link.yaml'))
        inner=layer/layer.name/'Context';inner.mkdir(parents=True);(inner/'in.yaml').write_text('- not a map\n')   # the same name in both: the Layer's own reading wins
        self.assertNotEqual(expected,given(layer.name+'/'+rel))

    def test_completion_adds_evidence_through_wbs_candidate(self):
        layer=self.layer();ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',self.rows()),apply=True)
        for n in ('T001','T002','T003'):(layer/'Documents'/(n+'.md')).write_text('x')
        text=(layer/'backlog.yaml').read_text()
        def complete(task):
            nonlocal text
            head,tail=text.split('- id: '+task,1);tail=tail.replace('status: pending','status: completed',1);text=head+'- id: '+task+tail
            (layer/'backlog.yaml').write_text(text)
        complete('T002');r=package.wbs_candidate(layer,'T002')
        self.assertEqual((r['route'],r['changed']),('aipm-light',True))
        row=[x for x in package.load(layer/'Sheets/wbs.yaml')['wbs'] if x['id']=='W2'][0]
        self.assertEqual((row['status'],row['evidence_refs']),('draft',['Documents/T002.md']))   # T003 is still open: evidence only
        complete('T003');package.wbs_candidate(layer,'T003')
        row=[x for x in package.load(layer/'Sheets/wbs.yaml')['wbs'] if x['id']=='W2'][0]
        self.assertEqual((row['status'],row['evidence_refs']),('pending_acceptance',['Documents/T002.md','Documents/T003.md']))
        self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])

    def test_refused_inputs_write_nothing(self):
        cases={'accepted_status':({'rows':[{'deliverable':'d','exit_criteria':'e','status':'accepted'}]},'status must be draft or planned'),
               'candidate_status':({'rows':[{'deliverable':'d','exit_criteria':'e','status':'pending_acceptance'}]},'status must be draft or planned'),
               'unknown_task':({'rows':[{'deliverable':'d','exit_criteria':'e','tasks':['T999']}]},'task not found in backlog'),
               'task_twice':({'rows':[{'deliverable':'d','exit_criteria':'e','tasks':['T001']},{'deliverable':'d2','exit_criteria':'e2','tasks':['T001']}]},'given to two rows'),
               'task_in_rows_and_attach':({'rows':[{'deliverable':'d','exit_criteria':'e','tasks':['T001']}],'attach':{'W1':['T001']}},'attach: WBS row not found'),
               'task_marked_none':({'rows':[{'deliverable':'d','exit_criteria':'e','tasks':['T004']}]},'already has wbs_id'),
               'missing_exit':({'rows':[{'deliverable':'d'}]},'exit_criteria is required'),
               'unknown_key':({'rows':[{'deliverable':'d','exit_criteria':'e','issue_ids':['I1']}]},'must be a map with only'),
               'owner_not_text':({'rows':[{'deliverable':'d','exit_criteria':'e','owner':5}]},'owner must be text'),
               'tasks_not_a_list':({'rows':[{'deliverable':'d','exit_criteria':'e','tasks':'T001'}]},'must be a list of task ids'),
               'attach_missing_row':({'attach':{'W9':['T001']}},'attach: WBS row not found'),
               'empty':({'rows':[]},'rows or attach is required')}
        for name,(data,why) in cases.items():
            with self.subTest(case=name):
                layer=self.layer(name);before=(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml'))
                with self.assertRaisesRegex(ValueError,why):ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',data),apply=True)
                self.assertEqual(before,(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml')))

    def test_a_task_that_already_has_a_row_is_not_changed(self):
        layer=self.layer();ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',self.rows()),apply=True)
        before=(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml'))
        with self.assertRaises(ValueError):ops.run(layer,'wbs.add',self.inp(layer,'x.yaml',{'rows':[{'deliverable':'別の成果','exit_criteria':'e','tasks':['T001']}]}),apply=True)
        self.assertEqual(before,(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml')))

    def test_attach_a_new_task_to_an_existing_row_and_number_continues(self):
        layer=self.layer();ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',{'rows':[{'deliverable':'設計の文書','exit_criteria':'e','tasks':['T001']}]}),apply=True)
        r=ops.run(layer,'wbs.add',self.inp(layer,'x.yaml',{'rows':[{'deliverable':'動く操作','exit_criteria':'e','tasks':['T002']}],'attach':{'W1':['T003']}}),apply=True)
        self.assertTrue(r['applied'],r);self.assertEqual(r['changed_ids'],['W2'])
        ts=self.tasks(layer);self.assertEqual((ts['T002']['wbs_id'],ts['T003']['wbs_id']),('W2','W1'))
        self.assertEqual([x['id'] for x in package.load(layer/'Sheets/wbs.yaml')['wbs']],['W1','W2'])

    def test_backlog_failure_puts_the_sheet_back(self):
        layer=self.layer();i=self.inp(layer,'w.yaml',self.rows())
        before=(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml'))
        with mock.patch.object(ops,'_write_backlog',side_effect=OSError('disk')):
            with self.assertRaises(OSError):ops.run(layer,'wbs.add',i,apply=True)
        self.assertEqual(before,(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml')))

    def test_backlog_shape_that_cannot_take_wbs_id_stops_before_writing(self):
        shapes={'comment_on_tasks_line':'tasks:  # list\n  - id: T001\n    status: pending\n    output: Documents/T001.md\n',
                'comment_on_id_line':'tasks:\n  - id: T001  # c\n    status: pending\n    output: Documents/T001.md\n',
                'crlf':'tasks:\r\n  - id: T001\r\n    status: pending\r\n    output: Documents/T001.md\r\n'}
        for name,text in shapes.items():
            with self.subTest(shape=name):
                layer=self.layer(name);(layer/'backlog.yaml').write_bytes(text.encode())
                i=self.inp(layer,'w.yaml',{'rows':[{'deliverable':'d','exit_criteria':'e','tasks':['T001']}]})
                before=(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml'))
                with self.assertRaisesRegex(ValueError,'wbs_id を足せない'):ops.run(layer,'wbs.add',i,apply=True)
                self.assertEqual(before,(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml')))

    def test_backlog_written_another_way_still_differs_only_by_wbs_id(self):
        layer=self.layer();(layer/'backlog.yaml').write_text('tasks:\n  - name: no id first\n    id: T001\n    status: pending\n    output: Documents/T001.md\nnotes: |\n  - id: T001\n')
        r=ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',{'rows':[{'deliverable':'d','exit_criteria':'e','tasks':['T001']}]}),apply=True)
        self.assertTrue(r['applied'],r)
        d=package.load(layer/'backlog.yaml');self.assertEqual(d['tasks'][0]['wbs_id'],'W1');self.assertEqual(d['notes'],'- id: T001\n')   # the same text outside tasks is not touched

    def test_backlog_changed_between_check_and_write_stops_and_puts_the_sheet_back(self):
        layer=self.layer();i=self.inp(layer,'w.yaml',self.rows());sheet=sha(layer/'Sheets/wbs.yaml')
        real=ops._registers_problems;calls=[]
        def other_thread(l):   # another thread edits the backlog after the checks, before the second file is written
            calls.append(1)
            if len(calls)==2:(layer/'backlog.yaml').write_text(BACKLOG+'# edited elsewhere\n')
            return real(l)
        with mock.patch.object(ops,'_registers_problems',side_effect=other_thread):
            with self.assertRaisesRegex(ValueError,'backlog.yaml changed while checking'):ops.run(layer,'wbs.add',i,apply=True)
        self.assertEqual(sheet,sha(layer/'Sheets/wbs.yaml'));self.assertTrue((layer/'backlog.yaml').read_text().endswith('# edited elsewhere\n'))   # their edit is kept

    def test_saved_box_is_held(self):
        import register_edits
        layer=self.layer();before=(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml'))
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            for name,data in (('wbs.add',self.rows()),('wbs.move',{'id':'W1','status':'cancelled'})):
                r=ops.run(layer,name,self.inp(layer,'s.yaml',data),apply=True)
                self.assertEqual(r['route'],'held',r)
        self.assertEqual(before,(sha(layer/'Sheets/wbs.yaml'),sha(layer/'backlog.yaml')))

    def test_move_only_between_draft_planned_cancelled(self):
        layer=self.layer();ops.run(layer,'wbs.add',self.inp(layer,'w.yaml',self.rows()),apply=True)
        r=ops.run(layer,'wbs.move',self.inp(layer,'m.yaml',{'id':'W2','status':'planned'}),apply=True);self.assertTrue(r['applied'],r)
        with self.assertRaisesRegex(ValueError,'取りやめていないタスク'):ops.run(layer,'wbs.move',self.inp(layer,'live.yaml',{'id':'W2','status':'cancelled'}),apply=True)   # T002・T003 still point to W2
        (layer/'backlog.yaml').write_text((layer/'backlog.yaml').read_text().replace('name: "build"\n    status: pending','name: "build"\n    status: cancelled').replace('name: "verify"\n    status: pending','name: "verify"\n    status: cancelled'))
        r=ops.run(layer,'wbs.move',self.inp(layer,'m2.yaml',{'id':'W2','status':'cancelled'}),apply=True);self.assertTrue(r['applied'],r)
        self.assertEqual(package.load(layer/'Sheets/wbs.yaml')['wbs'][1]['status'],'cancelled')
        for bad in ({'id':'W1','status':'accepted'},{'id':'W1','status':'pending_acceptance'},{'id':'W2','status':'planned'}):   # acceptance is a person's; a cancelled row stays
            with self.subTest(bad=bad):
                before=sha(layer/'Sheets/wbs.yaml')
                with self.assertRaises(ValueError):ops.run(layer,'wbs.move',self.inp(layer,'b.yaml',bad),apply=True)
                self.assertEqual(before,sha(layer/'Sheets/wbs.yaml'))
        rows=package.load(layer/'Sheets/wbs.yaml');rows['wbs'][0]['status']='pending_acceptance';rows['wbs'][0]['evidence_refs']=['backlog.yaml'];base.write_yaml(layer/'Sheets/wbs.yaml',rows)
        with self.assertRaises(ValueError):ops.run(layer,'wbs.move',self.inp(layer,'c.yaml',{'id':'W1','status':'cancelled'}),apply=True)

    def test_registers_aipm_is_held_and_sheets_added_to_aipm_work(self):
        import test_registers
        reg=self.base/'reg';test_registers.registers_fixture(reg)
        held=ops.run(reg,'wbs.add',self.inp(reg,'w.yaml',{'rows':[{'deliverable':'d','exit_criteria':'e'}]}),apply=True)
        self.assertEqual(held['route'],'held')
        plain=self.base/'plain';base.fixture(plain);light.add_sheets(plain,apply=True)
        r=ops.run(plain,'wbs.add',self.inp(plain,'w.yaml',{'rows':[{'deliverable':'d','exit_criteria':'e'}]}),apply=True)
        self.assertTrue(r['applied'],r)

    def test_cli(self):
        layer=self.layer();i=self.inp(layer,'w.yaml',self.rows())
        out=subprocess.run([sys.executable,str(METHOD/'package.py'),'op','--name','wbs.add','--layer',str(layer),'--input',i,'--apply'],capture_output=True,text=True)
        self.assertEqual(out.returncode,0,out.stdout+out.stderr);self.assertTrue(json.loads(out.stdout)['applied'])

if __name__=='__main__':unittest.main()
