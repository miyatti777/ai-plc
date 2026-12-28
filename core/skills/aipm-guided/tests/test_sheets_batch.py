"""sheets.batch (pm-sheets): the diff of all sheets in one draft. The trial calls each existing write op
without --apply and returns one digest; after the confirmation the same ops are called with --apply in a fixed order, and the
first one that does not write stops the rest (written and remaining are returned). A saved box gets a redit input only.
Synthetic fixtures only; each test makes its own temporary Layer."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, json, tempfile, unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_sheets_registers as tsr
import test_sheets_refresh as tsf
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, register_edits

SECRET='架空の会議でだけ出た言葉'

def inventory(layer):
    return {str(p.relative_to(layer)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(layer).rglob('*')) if p.is_file()}

class Batch(unittest.TestCase):
    LAYOUT='nested_v1'
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def layer(self,name='L'):return tsr.RegistersSheets.layer(self,name,todo=[self.todo_row()],wbs_ms={'W1':'MS1'},roadmap_ids=[])
    def todo_row(self,**over):return tsr.RegistersSheets.todo_row(self,**over)
    def files(self,layer):return ops._files(layer)[2]
    def rows(self,layer,key):return package.load(self.files(layer)[key])[key]
    def steps(self):
        return [{'op':'todo.add','input':{'title':'見積を先方に送る','done_when':'owner_action'},'why':'12/5 の定例の記録'},   # given first: put last
                {'op':'sheets.refresh','input':tsr.RegistersSheets.draft(self)},
                {'op':'hypothesis.add','input':{'kind':'problem','claim':'[hypothesis] 合成の課題'}},
                {'op':'issue.add','input':{'question':'どの利用者から始めるか'}},
                {'op':'question.add','input':{'rows':[{'text':'架空の質問'}]}},
                {'op':'mvp.add','input':{'rows':[{'name':'架空の試作'}]}},
                {'op':'stakeholder.add','input':{'name':'架空 太郎'}}]
    def call(self,layer,data,apply=False,name='batch.yaml'):
        base.write_yaml(layer/'Context'/name,data);return ops.run(layer,'sheets.batch','Context/'+name,apply=apply)
    def trial(self,layer,data):
        base.write_yaml(layer/'Context/batch.yaml',data);before=inventory(layer)
        r=ops.run(layer,'sheets.batch','Context/batch.yaml')
        self.assertEqual(before,inventory(layer),'a trial must not change any file of the Layer')
        return r

    def test_trial_brings_every_step_together_and_writes_nothing(self):
        layer=self.layer();r=self.trial(layer,{'steps':self.steps()})
        self.assertEqual(r['route'],'pm',r);self.assertFalse(r['applied']);self.assertTrue(r['ready'],[(t['op'],t['state'],t['result'].get('reason')) for t in r['steps']])
        self.assertEqual([s['op'] for s in r['steps']],['sheets.refresh','hypothesis.add','issue.add','question.add','mvp.add','stakeholder.add','todo.add'])
        self.assertIn('reordered',r);self.assertEqual(len(r['digest']),64);self.assertEqual(r['stopped'],[])
        ref=r['steps'][0]['result'];self.assertEqual(len(ref['diff']['wbs_add']),2);self.assertEqual(len(ref['digest']),64)
        for t in r['steps'][1:]:self.assertEqual(t['state'],'ready');self.assertTrue(t['result']['changed_ids'])
        self.assertEqual(r['steps'][-1]['why'],'12/5 の定例の記録')

    def test_the_trial_is_the_ops_own_trial(self):
        layer=self.layer();r=self.trial(layer,{'steps':[{'op':'issue.add','input':{'question':'q'}}]})
        base.write_yaml(layer/'Context/i.yaml',{'question':'q'});one=ops.run(layer,'issue.add','Context/i.yaml')
        self.assertEqual(r['steps'][0]['result'],one)

    def test_the_trial_gives_the_same_digest_twice(self):
        layer=self.layer();a=self.trial(layer,{'steps':self.steps()});b=self.trial(layer,{'steps':self.steps()})
        self.assertEqual(a['digest'],b['digest'])

    def test_apply_needs_the_digest_and_writes_op_by_op(self):
        layer=self.layer();data={'steps':self.steps()};before=inventory(layer)
        r=self.call(layer,data,apply=True);self.assertFalse(r['applied']);self.assertIn('digest',r['note'])
        before.pop('Context/batch.yaml',None);now=inventory(layer);now.pop('Context/batch.yaml',None);self.assertEqual(before,now)
        t=self.trial(layer,data);probs=ops._registers_problems(layer)
        r=self.call(layer,{**data,'digest':t['digest']},apply=True)
        self.assertTrue(r['applied'],r);self.assertEqual(r['remaining'],[])
        self.assertEqual([w['op'] for w in r['written']],[s['op'] for s in t['steps']]);self.assertTrue(all(w['applied'] for w in r['written']))
        self.assertIn('どの利用者から始めるか',[x.get('question') for x in self.rows(layer,'issues')])
        self.assertIn('[hypothesis] 合成の課題',[x.get('claim') for x in self.rows(layer,'hypotheses')])
        self.assertIn('見積を先方に送る',[x.get('title') for x in self.rows(layer,'todo')])
        todo=[x for x in self.rows(layer,'todo') if x.get('title')=='見積を先方に送る'][0];self.assertEqual(todo['owner'],'[unknown]')   # not guessed
        self.assertNotIn('due',todo)
        self.assertEqual(len(self.rows(layer,'wbs')),len(package.load(layer/r['written'][0]['record']/'before'/self.files(layer)['wbs'].name)['wbs'])+2)
        self.assertLessEqual(ops._registers_problems(layer),probs)   # the registers check is not worse
        self.assertTrue(any(x.get('wbs_ids') for x in self.rows(layer,'roadmap')))
        self.assertTrue((layer/r['written'][0]['record']/'applied.yaml').is_file())

    def test_a_step_that_stops_in_the_trial_blocks_the_whole_apply(self):
        layer=self.layer();data={'steps':[{'op':'issue.add','input':{'question':'q'}},{'op':'hypothesis.add','input':{'kind':'idea','claim':'x'}}]}
        t=self.trial(layer,data)
        self.assertFalse(t['ready']);self.assertEqual(t['stopped'],[2]);self.assertEqual({s['op']:s['state'] for s in t['steps']},{'issue.add':'ready','hypothesis.add':'held'})
        self.assertIn('ValueError',t['steps'][0]['result']['reason'])   # hypothesis.add comes first in the order
        before=inventory(layer);r=self.call(layer,{**data,'digest':t['digest']},apply=True);before.pop('Context/batch.yaml');now=inventory(layer);now.pop('Context/batch.yaml')
        self.assertFalse(r['applied']);self.assertEqual(before,now)

    def test_a_stop_midway_returns_what_was_written_and_what_is_left(self):
        layer=self.layer();data={'steps':self.steps()};t=self.trial(layer,data)
        real=ops.run
        def fake(l,name,inp=None,apply=False):
            if name=='question.add' and apply:return {'route':'held','pass':False,'op':name,'reason':'synthetic stop'}
            return real(l,name,inp,apply)
        with mock.patch.object(ops,'run',side_effect=fake):r=ops.run(layer,'sheets.batch',self.write_input(layer,{**data,'digest':t['digest']}),apply=True)
        self.assertTrue(r['applied']);self.assertEqual([w['op'] for w in r['written']],['sheets.refresh','hypothesis.add','issue.add'])
        self.assertEqual([x['op'] for x in r['remaining']],['question.add','mvp.add','stakeholder.add','todo.add'])
        self.assertEqual(r['stopped_at']['reason'],'synthetic stop')
        self.assertNotIn('見積を先方に送る',[x.get('title') for x in self.rows(layer,'todo')])   # nothing after the stop
        self.assertNotIn('架空の質問',json.dumps(package.load(self.files(layer)['questions']),ensure_ascii=False))
    def write_input(self,layer,data):base.write_yaml(layer/'Context/batch.yaml',data);return 'Context/batch.yaml'

    def test_a_sheet_changed_after_the_trial_stops_the_apply(self):
        layer=self.layer();data={'steps':self.steps()};t=self.trial(layer,data)
        rows=self.rows(layer,'todo');rows.append(self.todo_row(id='D9',title='人が足した行'));base.write_yaml(self.files(layer)['todo'],{'todo':rows})
        before=inventory(layer);r=self.call(layer,{**data,'digest':t['digest']},apply=True)
        self.assertFalse(r['applied']);self.assertIn('digest',r['note'])
        now=inventory(layer);before.pop('Context/batch.yaml');now.pop('Context/batch.yaml');self.assertEqual(before,now)

    def test_the_rules_of_each_op_hold(self):
        layer=self.layer()
        t=self.trial(layer,{'steps':[{'op':'question.add','input':{'rows':[{'text':'架空の質問','owner_reason':'残す'}]}},   # the owner's field
                                     {'op':'issue.close','input':{'id':'I1','status':'cancelled','reason':'r','confirmed_ref':'Context/none.yaml'}},   # needs a receipt
                                     {'op':'sheets.refresh','input':{'wbs':[{'deliverable':'d','exit_criteria':'e','owner':'架空 四郎','from_tasks':['T001']}]}}]})   # an owner not in the task
        self.assertEqual(sorted(t['stopped']),[1,2,3]);self.assertFalse(t['ready'])
        self.assertEqual({s['op']:s['state'] for s in t['steps']},{'sheets.refresh':'held','question.add':'held','issue.close':'held'})

    def test_input_checks(self):
        layer=self.layer()
        for data in ({'steps':[]},{'steps':[{'op':'wbs.add','input':{'rows':[]}}]},{'steps':[{'op':'issue.add','input':{'question':'q','digest':'x'}}]},
                     {'steps':[{'op':'issue.add'}]},{'steps':[{'op':'issue.add','input':{'question':'q'},'extra':1}]},
                     {'steps':[{'op':'sheets.refresh','input':{'wbs':[]}},{'op':'sheets.refresh','input':{'todo':[]}}]},
                     {'steps':[{'op':'issue.add','input':{'question':'q'}}],'materials':['Documents/meetings/none.md']},
                     {'steps':[{'op':'issue.add','input':{'question':'q'}}],'write':True},
                     {'steps':[{'op':'sheets.batch','input':{'steps':[]}}]}):
            with self.assertRaises(ValueError,msg=str(data)):self.trial(layer,data)

    def test_materials_are_named_by_path_only(self):
        layer=self.layer();(layer/'Documents/meetings').mkdir(parents=True);(layer/'Documents/meetings/2026-12-05.md').write_text(SECRET)
        r=self.trial(layer,{'steps':[{'op':'issue.add','input':{'question':'q'},'why':'12/5 の定例'}],'materials':['Documents/meetings/2026-12-05.md']})
        self.assertEqual(r['materials'],['Documents/meetings/2026-12-05.md']);self.assertNotIn(SECRET,json.dumps(r,ensure_ascii=False,default=str))

    def test_sensitive_layer(self):
        layer=self.layer();data={'steps':[{'op':'sheets.refresh','input':tsr.RegistersSheets.draft(self)}]}
        with mock.patch.object(ops.backfill_light,'describe',return_value={'privacy':'sensitive','privacy_reason':'synthetic'}):
            r=self.trial(layer,data);self.assertEqual(r['route'],'held');self.assertNotIn('steps',r)
            r=self.trial(layer,{**data,'allow_sensitive':True});self.assertEqual(r['route'],'pm');self.assertTrue(r['ready'],r)   # passed to sheets.refresh

    def test_a_saved_box_gets_a_redit_input_only(self):
        layer=self.layer()
        steps=self.steps()+[{'op':'todo.move','input':{'id':'D1','status':'done'}},{'op':'todo.link','input':{'id':'D1','wbs_id':'W1'}}]
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            src={'kind':'meeting','ref':'Documents/meetings/2026-12-05.md'}
            r=self.trial(layer,{'steps':steps,'source':src})
            self.assertEqual((r['route'],r['saved'],r['applied']),('held',True,False))
            ri=r['redit_input'];self.assertEqual(ri['source'],{'kind':'meeting','ref':'Documents/meetings/2026-12-05.md'})
            kinds=[(e['register'],e['op']) for e in ri['edits']]
            for k in (('wbs','add_row'),('todo','add_row'),('issues','add_row'),('hypotheses','add_row'),('roadmap','append'),('todo','fill')):self.assertIn(k,kinds)
            self.assertNotIn(('wbs','milestone_id'),[(e['register'],e.get('field')) for e in ri['edits']])   # W1 already says MS1, the roadmap side only
            left={x['op']+('/'+x['part'] if x.get('part') else ''):x['reason'] for x in r['not_converted']}
            for k in ('sheets.refresh/from_tasks','question.add','mvp.add','stakeholder.add','todo.move'):self.assertIn(k,left)
            wbs_rows=[e['row_data'] for e in ri['edits'] if e['op']=='add_row' and e['register']=='wbs'];self.assertTrue(all('owner' not in w for w in wbs_rows))
            self.assertIn('/pm-todo',left['todo.move'])
            for e in ri['edits']:
                if e['op']=='add_row':self.assertNotIn('id',e['row_data'])
            self.assertIn('D1',left['sheets.refresh/todo_close'])   # named, not dropped
            self.assertIn('versions',r['redit_check']['error'])   # redit's own dry run ran: these fixtures carry no versions (the mock only stands in), so redit itself refuses
            self.assertFalse(r['ready']);self.assertIn('書かない',r['note'])   # (the advice to register: test_sheets_batch_saved; nested_v1 cannot carry versions at all)
            self.assertEqual(len(r['digest']),64)
            left_dig=r['digest']
            before=inventory(layer);r=self.call(layer,{'steps':steps,'source':src},apply=True)   # no digest: nothing but the input file
            self.assertNotIn('redit_input_path',r);before['Context/batch.yaml']=inventory(layer)['Context/batch.yaml'];self.assertEqual(before,inventory(layer))
            r=self.call(layer,{'steps':steps,'source':src,'digest':left_dig},apply=True)   # the digest is right, but redit refuses the input: still nothing
            self.assertNotIn('redit_input_path',r);before['Context/batch.yaml']=inventory(layer)['Context/batch.yaml'];self.assertEqual(before,inventory(layer))
            with mock.patch.object(ops,'_redit_check',return_value={'proposals':len(ri['edits']),'held':[]}),mock.patch.object(ops,'_saved_final',return_value=None):   # as a box with versions whose final passes (the real one: test_sheets_batch_saved)
                r=self.call(layer,{'steps':steps,'source':src,'digest':left_dig},apply=True)
            new=sorted(set(inventory(layer))-set(before))
            self.assertEqual(len(new),1,new);self.assertTrue(new[0].startswith('Context/pm_ops/redit_sheets_'));self.assertEqual(r['redit_input_path'],new[0])
            for k in ('wbs','todo','roadmap','issues','hypotheses'):self.assertEqual(before[str(self.files(layer)[k].relative_to(layer))],inventory(layer)[str(self.files(layer)[k].relative_to(layer))])

    def test_a_saved_box_with_nothing_for_redit(self):
        layer=self.layer()
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            r=self.trial(layer,{'steps':[{'op':'todo.move','input':{'id':'D1','status':'done'}}]})
            self.assertIsNone(r['redit_input']);r=self.call(layer,{'steps':[{'op':'todo.move','input':{'id':'D1','status':'done'}}]},apply=True)
            self.assertNotIn('redit_input_path',r)

class BatchFlat(Batch):
    LAYOUT='sheets_v1'
    def setUp(self):
        import test_box_root_ops as tb
        tb.ops_setup(self)

class BatchLight(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def layer(self):return tsf.Refresh.layer(self)
    def call(self,layer,data,apply=False):base.write_yaml(layer/'Context/batch.yaml',data);return ops.run(layer,'sheets.batch','Context/batch.yaml',apply=apply)

    def test_light_sheets_take_refresh_and_todo(self):
        layer=self.layer();d=tsf.Refresh.draft(self);d['todo']=[d['todo'][1]]
        data={'steps':[{'op':'sheets.refresh','input':d},{'op':'todo.add','input':{'title':'先方に電話する'}}]}
        before=inventory(layer);t=self.call(layer,data);before['Context/batch.yaml']=inventory(layer)['Context/batch.yaml']
        self.assertTrue(t['ready'],t);self.assertEqual(before,inventory(layer))
        r=self.call(layer,{**data,'digest':t['digest']},apply=True);self.assertTrue(r['applied'],r)
        titles=[x['title'] for x in package.load(layer/'Sheets/todo.yaml')['todo']];self.assertIn('先方に電話する',titles);self.assertIn('設計を読んで確かめる',titles)

    def test_other_sheets_are_held_on_light_sheets(self):
        layer=self.layer();t=self.call(layer,{'steps':[{'op':'issue.add','input':{'question':'q'}}]})
        self.assertEqual(t['steps'][0]['state'],'held');self.assertFalse(t['ready'])

    def test_state_only_refresh_needs_no_more_than_the_batch_digest(self):
        layer=self.layer();(layer/'Documents/T001.md').write_text('x')
        tsf.Refresh.apply(self,layer,{'todo':[{'title':'設計を読んで確かめる','from_task':'T001','done_when':'task_completed'}],'wbs':[]})
        data={'steps':[{'op':'sheets.refresh','input':{'state_only':True}}]}
        t=self.call(layer,data);self.assertIn(t['steps'][0]['state'],('ready','empty'))
    def inp(self,layer,name,data):base.write_yaml(layer/'Context'/name,data);return 'Context/'+name

class BatchMore(unittest.TestCase):
    """More cases (nested_v1 only; the helpers of Batch, not its tests)."""
    LAYOUT='nested_v1'
    setUp=Batch.setUp;tearDown=Batch.tearDown;layer=Batch.layer;todo_row=Batch.todo_row;files=Batch.files;rows=Batch.rows
    call=Batch.call;trial=Batch.trial;write_input=Batch.write_input
    def test_two_steps_on_one_row_are_a_conflict(self):
        layer=self.layer()
        t=self.trial(layer,{'steps':[{'op':'sheets.refresh','input':{'wbs':[],'todo':[]}},{'op':'todo.move','input':{'id':'D1','status':'doing'}}]})
        self.assertEqual([s['state'] for s in t['steps']],['conflict','conflict'],t['steps']);self.assertFalse(t['ready'])
        self.assertEqual(t['steps'][1]['conflict'][0]['id'],'D1')
        r=self.call(layer,{'steps':[{'op':'sheets.refresh','input':{'wbs':[],'todo':[]}},{'op':'todo.move','input':{'id':'D1','status':'doing'}}],'digest':t['digest']},apply=True)
        self.assertFalse(r['applied'])

    def test_an_exception_while_writing_is_reported_as_maybe_written(self):
        layer=self.layer();data={'steps':[{'op':'issue.add','input':{'question':'q1'}},{'op':'todo.add','input':{'title':'t1'}}]};t=self.trial(layer,data)
        real=ops.run
        def fake(l,name,inp=None,apply=False):
            if name=='issue.add' and apply:raise OSError('synthetic disk error')
            return real(l,name,inp,apply)
        with mock.patch.object(ops,'run',side_effect=fake):r=ops.run(layer,'sheets.batch',self.write_input(layer,{**data,'digest':t['digest']}),apply=True)
        self.assertTrue(r['stopped_at']['raised']);self.assertIn('途中まで書いた',r['note']);self.assertEqual([x['op'] for x in r['remaining']],['issue.add','todo.add'])

    def test_a_trial_that_leaves_a_file_changed_stops_the_rest(self):
        layer=self.layer();data={'steps':[{'op':'issue.add','input':{'question':'q1'}},{'op':'todo.add','input':{'title':'t1'}}]}
        real=ops.run;f=self.files(layer)['issues']
        def fake(l,name,inp=None,apply=False):
            r=real(l,name,inp,apply)
            if name=='issue.add' and not apply:f.write_text(f.read_text()+'\n# changed by someone else\n')
            return r
        base.write_yaml(layer/'Context/batch.yaml',data)
        with mock.patch.object(ops,'run',side_effect=fake):r=ops.sheets_batch(layer,data,False,self.files(layer),False)
        self.assertEqual(r['route'],'held');self.assertTrue(r['layer_changed']);self.assertEqual(len(r['steps']),1);self.assertNotIn('元のまま',r.get('note',''))

    def test_nothing_to_write_is_not_applied(self):
        backlog=tsr.BACKLOG.replace('status: completed','status: pending')+'''sheets_rules: []
'''
        layer=tsr.RegistersSheets.layer(self,'E',backlog=backlog,todo=[])
        b_=package.load(layer/'backlog.yaml')
        for t_ in b_['tasks']:t_['wbs_id']='none'   # every task already says it has no WBS row: nothing for refresh to write
        base.write_yaml(layer/'backlog.yaml',b_)
        data={'steps':[{'op':'sheets.refresh','input':{'wbs':[],'todo':[]}}]}
        t=self.trial(layer,data);self.assertEqual(t['steps'][0]['state'],'empty',t['steps'][0]['result'])
        r=self.call(layer,{**data,'digest':t['digest']},apply=True);self.assertFalse(r['applied']);self.assertEqual(r['written'][0]['applied'],False)

    def test_allow_sensitive_reaches_refresh_only_on_a_private_layer(self):
        layer=self.layer();seen=[];real=ops.run
        def fake(l,name,inp=None,apply=False):
            seen.append((name,dict(inp) if isinstance(inp,dict) else inp));return real(l,name,inp,apply)
        data={'steps':[{'op':'sheets.refresh','input':{'wbs':[],'todo':[]}},{'op':'issue.add','input':{'question':'q'}}],'allow_sensitive':True}
        with mock.patch.object(ops,'run',side_effect=fake):ops.sheets_batch(layer,data,False,self.files(layer),False)
        self.assertTrue(all('allow_sensitive' not in i for n,i in seen if isinstance(i,dict)))   # not a private Layer: nothing to allow
        seen.clear()
        with mock.patch.object(ops.backfill_light,'describe',return_value={'privacy':'sensitive','privacy_reason':'synthetic'}),mock.patch.object(ops,'run',side_effect=fake):
            ops.sheets_batch(layer,data,False,self.files(layer),False)
        self.assertEqual([n for n,i in seen if isinstance(i,dict) and i.get('allow_sensitive')],['sheets.refresh'])

    def test_a_saved_box_names_a_sheet_beside_the_registers(self):
        layer=self.layer()
        with mock.patch.object(register_edits,'saved_versionable',return_value=True),mock.patch.object(ops,'_beside_any',return_value=True):
            r=self.trial(layer,{'steps':[{'op':'stakeholder.add','input':{'name':'架空 太郎'}},{'op':'issue.add','input':{'question':'q'}}]})
        self.assertIn('直接書ける',r['not_converted'][0]['reason'])

    def test_the_redit_dry_run_result_is_returned(self):
        layer=self.layer()
        with mock.patch.object(register_edits,'saved_versionable',return_value=True),mock.patch.object(register_edits,'redit',return_value={'proposals':[{}],'held':[{'n':1,'reason':'unsettled: method'}]}) as rd:
            r=self.trial(layer,{'steps':[{'op':'issue.add','input':{'question':'q'}}]})
        self.assertEqual(r['redit_check'],{'proposals':1,'held':[{'n':1,'reason':'unsettled: method'}]});self.assertFalse(rd.call_args.kwargs['apply'])
        self.assertFalse(r['ready']);self.assertIn('held',r['note'])

    def test_a_hypothesis_and_its_mvp_are_not_a_conflict(self):
        layer=self.layer();f=self.files(layer)
        base.write_yaml(f['hypotheses'],{'hypotheses':[{'id':'H1','kind':'problem','claim':'[hypothesis] 合成','status':'unknown'}]})
        if 'mvps' in f:base.write_yaml(f['mvps'],{'mvps':[{'id':'MV1','name':'架空の試作','status':'idea'}]})
        t=self.trial(layer,{'steps':[{'op':'hypothesis.propose','input':{'date':'2026-12-08','event':'合成の会議','judgements':[{'hypothesis_id':'H1','verdict':'supported'}]}},
                                     {'op':'mvp.link','input':{'hypothesis_id':'H1','mvp_ids':['MV1']}}]})
        self.assertNotIn('conflict',[s['state'] for s in t['steps']],t['steps'])

    def test_a_question_and_a_skip_of_its_hypothesis_are_not_a_conflict(self):
        layer=self.layer();f=self.files(layer)
        base.write_yaml(f['questions'],{'questions':[{'id':'Q1','text':'架空の質問','keep':'keep','hypothesis_ids':['H1','H2']}]})
        t=self.trial(layer,{'steps':[{'op':'question.update','input':{'id':'Q1','text':'直した質問'}},
                                     {'op':'question.skip','input':{'hypothesis_id':'H2','receipt':{}}}]})
        self.assertNotIn('conflict',[s['state'] for s in t['steps']],t['steps'])

    def test_two_steps_on_the_mvp_links_are_a_conflict(self):
        layer=self.layer();f=self.files(layer)
        base.write_yaml(f['mvps'],{'mvps':[{'id':'MV1','name':'試作1','status':'idea'},{'id':'MV2','name':'試作2','status':'idea'}]})
        t=self.trial(layer,{'steps':[{'op':'mvp.update','input':{'id':'MV2','hypothesis_ids':['H1','H2']}},
                                     {'op':'mvp.link','input':{'hypothesis_id':'H1','mvp_ids':['MV1']}}]})
        self.assertEqual([s['state'] for s in t['steps']],['conflict','conflict'],t['steps'])

    def test_an_mvp_added_with_hypotheses_and_a_link_are_a_conflict(self):
        layer=self.layer();f=self.files(layer)
        base.write_yaml(f['mvps'],{'mvps':[{'id':'MV1','name':'試作1','status':'idea'}]})
        t=self.trial(layer,{'steps':[{'op':'mvp.add','input':{'rows':[{'name':'試作3','hypothesis_ids':['H1']}]}},
                                     {'op':'mvp.link','input':{'hypothesis_id':'H1','mvp_ids':['MV1']}}]})
        self.assertEqual([s['state'] for s in t['steps']],['conflict','conflict'],t['steps'])

    def test_a_saved_box_leaves_owner_and_due_out(self):
        layer=self.layer()
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            r=self.trial(layer,{'steps':[{'op':'todo.add','input':{'title':'t','owner':'架空 四郎','due':'2026-12-20'}},{'op':'issue.add','input':{'question':'q','owner':'架空 四郎'}}]})
        for e in r['redit_input']['edits']:self.assertFalse({'owner','due'}&set(e['row_data']))
        self.assertEqual([x.get('part') for x in r['not_converted']],['owner_due','owner_due'])

    def test_a_saved_box_names_a_missing_required_key(self):
        layer=self.layer()
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            r=self.trial(layer,{'steps':[{'op':'hypothesis.add','input':{'kind':'problem'}},{'op':'sheets.refresh','input':{'milestone':[]}}]})
        self.assertIsNone(r['redit_input']);self.assertEqual(len(r['not_converted']),2)
        left={x['op']:x['reason'] for x in r['not_converted']};self.assertIn('claim',left['hypothesis.add']);self.assertIn('milestone',left['sheets.refresh'])

    def test_the_redit_check_takes_away_the_folders_it_made(self):
        layer=self.layer();import shutil;shutil.rmtree(layer/'Context')
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            before=inventory(layer);r=ops.sheets_batch(layer,{'steps':[{'op':'issue.add','input':{'question':'q'}}]},False,self.files(layer),False)
        self.assertIn('redit_check',r);self.assertFalse((layer/'Context').exists());self.assertEqual(before,inventory(layer))

    # ---- mvp.move with the links, the same person twice, files behind the digest, the record
    def mvps2(self,layer):
        f=self.files(layer)
        base.write_yaml(f['hypotheses'],{'hypotheses':[{'id':'H1','kind':'problem','claim':'[hypothesis] 合成','status':'unknown'}]})
        base.write_yaml(f['mvps'],{'mvps':[{'id':'MV1','name':'試作1','status':'idea','hypothesis_ids':['H1']},{'id':'MV2','name':'試作2','status':'idea','hypothesis_ids':['H1']}]})

    def test_an_mvp_move_and_a_link_are_a_conflict(self):
        layer=self.layer();self.mvps2(layer)
        for move in ({'id':'MV2','status':'dropped'},{'id':'MV1','status':'building'}):   # the move need not touch the MVP the link names
            t=self.trial(layer,{'steps':[{'op':'mvp.move','input':move},{'op':'mvp.link','input':{'hypothesis_id':'H1','mvp_ids':['MV1']}}]})
            self.assertEqual([s['state'] for s in t['steps']],['conflict','conflict'],t['steps'])
            self.assertIn('mvps-links',[c['sheet'] for c in t['steps'][0]['conflict']])
            r=self.call(layer,{'steps':[{'op':'mvp.move','input':move},{'op':'mvp.link','input':{'hypothesis_id':'H1','mvp_ids':['MV1']}}],'digest':t['digest']},apply=True)
            self.assertFalse(r['applied'])
        self.assertEqual([x.get('status') for x in self.rows(layer,'mvps')],['idea','idea'])

    def test_two_moves_of_different_mvps_are_not_a_conflict(self):
        layer=self.layer();self.mvps2(layer)
        t=self.trial(layer,{'steps':[{'op':'mvp.move','input':{'id':'MV1','status':'building'}},{'op':'mvp.move','input':{'id':'MV2','status':'dropped'}}]})
        self.assertEqual([s['state'] for s in t['steps']],['ready','ready'],t['steps'])

    def test_the_same_person_twice_is_a_conflict(self):
        layer=self.layer()
        t=self.trial(layer,{'steps':[{'op':'stakeholder.add','input':{'name':'架空 太郎'}},{'op':'stakeholder.add','input':{'name':'架空太郎','organization':'架空社'}}]})
        self.assertEqual([s['state'] for s in t['steps']],['conflict','conflict'],t['steps'])
        self.assertEqual(t['steps'][0]['conflict'][0]['sheet'],'stakeholders-name')
        t=self.trial(layer,{'steps':[{'op':'stakeholder.add','input':{'name':'架空 太郎','allow_same_name':True}},{'op':'stakeholder.add','input':{'name':'架空 太郎','organization':'別の社','allow_same_name':True}}]})
        self.assertEqual([s['state'] for s in t['steps']],['ready','ready'],t['steps'])   # both say they are different people
        t=self.trial(layer,{'steps':[{'op':'stakeholder.add','input':{'name':'架空 次郎'}},{'op':'stakeholder.add','input':{'name':'架空 花子'}}]})
        self.assertEqual([s['state'] for s in t['steps']],['ready','ready'],t['steps'])

    def test_a_rename_to_the_name_of_a_new_person_is_a_conflict(self):
        layer=self.layer();base.write_yaml(self.files(layer)['stakeholders'],{'stakeholders':[{'id':'S1','name':'架空 一郎','role':'[unknown]','status':'active'}]})
        t=self.trial(layer,{'steps':[{'op':'stakeholder.add','input':{'name':'架空 太郎'}},{'op':'stakeholder.update','input':{'id':'S1','name':'架空 太郎'}}]})
        self.assertEqual([s['state'] for s in t['steps']],['conflict','conflict'],t['steps'])
        t=self.trial(layer,{'steps':[{'op':'stakeholder.add','input':{'name':'架空 一郎','allow_same_name':True}},{'op':'stakeholder.update','input':{'id':'S1','role':'承認者'}}]})
        self.assertEqual([s['state'] for s in t['steps']],['ready','ready'],t['steps'])   # the update does not touch the name

    def test_a_file_an_input_names_is_in_the_digest(self):
        layer=self.layer();(layer/'Documents').mkdir(exist_ok=True);(layer/'Documents/evidence.md').write_text('前の中身',encoding='utf-8')
        data={'steps':[{'op':'issue.resolve','input':{'id':'I1','answer':'a','evidence_refs':['Documents/evidence.md'],'decided_by':'x'}}]}
        a=self.trial(layer,data)['digest'];(layer/'Documents/evidence.md').write_text('後の中身',encoding='utf-8')
        self.assertNotEqual(a,self.trial(layer,data)['digest'])
        refs=ops._batch_refs(layer,[{'input':{'confirmed_ref':'Context/receipt.yaml','evidence_refs':['Documents/evidence.md'],'notes':'Documents/evidence.md'}}],[])
        self.assertIsNone(refs['Context/receipt.yaml']);self.assertIn('Documents/evidence.md',refs);self.assertIn(ops.CONFIRMATIONS,refs)
        self.assertEqual(ops._batch_refs(layer,[{'input':{'notes':'Documents/evidence.md'}}],[]).keys(),ops._batch_refs(layer,[],[]).keys())   # notes is text, not a file
        self.assertEqual(ops._batch_refs(layer,[{'input':{'confirmed_ref':'x'*300+'.yaml'}}],[])['x'*300+'.yaml'],'outside')   # a name too long for the file system

    def test_long_notes_of_refresh_do_not_stop_the_batch(self):
        layer=self.layer();notes='Ask the owner which milestone W2 belongs to; the roadmap does not say. '*5
        self.assertGreater(len(notes.encode('utf-8')),255)
        data={'steps':[{'op':'sheets.refresh','input':{**tsr.RegistersSheets.draft(self),'notes':notes}}]}
        t=self.trial(layer,data);self.assertTrue(t['ready'],t['steps'])
        r=self.call(layer,{**data,'digest':t['digest']},apply=True);self.assertTrue(r['applied'],r)

    def test_a_confirmation_record_changed_after_the_trial_stops_the_apply(self):
        layer=self.layer();data={'steps':[{'op':'issue.add','input':{'question':'どの利用者から始めるか'}}]};t=self.trial(layer,data)
        base.write_yaml(layer/'Context/question_confirmations.yaml',{'confirmations':[]})
        r=self.call(layer,{**data,'digest':t['digest']},apply=True)
        self.assertFalse(r['applied']);self.assertIn('digest',r['note'])

    def test_the_batch_leaves_a_record(self):
        layer=self.layer();data={'steps':[{'op':'issue.add','input':{'question':'どの利用者から始めるか'}},{'op':'todo.add','input':{'title':'見積を先方に送る'}}]}
        t=self.trial(layer,data);self.assertFalse((layer/'Context/pm_sheets').is_dir() and list((layer/'Context/pm_sheets').glob('batch_*')))
        r=self.call(layer,{**data,'digest':t['digest']},apply=True);self.assertTrue(r['applied'],r)
        rec=package.load(layer/r['batch_record']);self.assertEqual(rec['state'],'done');self.assertEqual(rec['digest'],t['digest'])
        self.assertEqual([w['op'] for w in rec['written']],['issue.add','todo.add']);self.assertEqual(rec['remaining'],[])
        layer2=self.layer('L2');t=self.trial(layer2,data);real=ops.run
        def fake(l,name,inp=None,apply=False):
            if name=='todo.add' and apply:return {'route':'held','pass':False,'op':name,'reason':'synthetic stop'}
            return real(l,name,inp,apply)
        with mock.patch.object(ops,'run',side_effect=fake):r=ops.run(layer2,'sheets.batch',self.write_input(layer2,{**data,'digest':t['digest']}),apply=True)
        rec=package.load(layer2/r['batch_record']);self.assertEqual(rec['state'],'stopped')
        self.assertEqual([w['op'] for w in rec['written']],['issue.add']);self.assertEqual(rec['remaining'],[{'n':2,'op':'todo.add'}])
        self.assertEqual(rec['stopped_at']['reason'],'synthetic stop')

    def test_a_saved_box_checks_each_input_first(self):
        layer=self.layer()
        with mock.patch.object(register_edits,'saved_versionable',return_value=True):
            r=self.trial(layer,{'steps':[{'op':'issue.add','input':{'question':'q','unknown':1}}]})
        self.assertIsNone(r['redit_input']);self.assertIn('unknown',r['not_converted'][0]['reason'])

if __name__=='__main__':unittest.main()
