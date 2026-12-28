"""pm-mvp: the seven MVP ops of package.py op / ops.py. Synthetic fixtures only (a made-up bakery
app; the owner's words here are synthetic)."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, json, subprocess, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_registers as reg
import test_aipm_light as lt
import test_registers_edit as tre
import test_registers_v7_questions as v7
import test_registers_v8_mvps as v8
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, light, mvps, backfill_light

HYP=v7.HYP;sample=v8.sample;m=v8.m
CONF=mvps.CONFIRMATIONS
QUOTE='H4 は試作では試さない。店の数は商店街の名簿で数えられる。'
NOTE='店の数は商店街の名簿で数えられる'

def inventory(layer):
    return {str(p.relative_to(layer)):(hashlib.sha256(p.read_bytes()).hexdigest(),p.stat().st_mtime_ns) for p in sorted(Path(layer).rglob('*')) if p.is_file()}

class Base(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def box(self,name='L',data=None,hyp=HYP,qdata=None):
        layer=self.base/name;root,c=reg.registers_fixture(layer,rows=hyp)
        if data is not None:base.write_yaml(base.reg(root,'mvps'),data)
        if qdata is not None:base.write_yaml(base.reg(root,'questions'),qdata)
        return layer,root
    def inp(self,layer,name,data):base.write_yaml(layer/'Context'/name,data);return 'Context/'+name
    def run_op(self,layer,name,data=None,apply=True,file='i.yaml'):return ops.run(layer,name,None if data is None else self.inp(layer,file,data),apply=apply)
    def sheet(self,root):return package.load(base.reg(root,'mvps'))
    def row(self,root,rid):return [r for r in self.sheet(root)['mvps'] if r['id']==rid][0]
    def scope(self,layer):return package.load(layer/'intent.yaml')['scope_id']
    def receipt(self,layer,row='H4',quote=QUOTE,**over):
        r={'kind':'user_reported','actor':'actual_user','decision':'skip_hypothesis_mvp','quote':quote,'received_at':'2026-11-28T10:00:00+09:00','scope_ids':[self.scope(layer)],'rows':[row]};r.update(over)
        return r
    def errors(self,layer,root):return [e for e in validate_package.validate(root,layer=layer)['errors'] if e['code']=='E_REGISTERS']
    def warnings(self,layer,root):return [w['message'] for w in validate_package.validate(root,layer=layer)['warnings'] if 'mvps.yaml' in w['path']]

class Rows(Base):
    def test_a_add_is_tried_first_and_written_with_apply(self):
        layer,root=self.box()
        ref=self.inp(layer,'a.yaml',{'rows':[{'name':'紙の予約票で手動の受付','status':'built','order':1,'hypothesis_ids':['H1','H2','H2'],'summary':'1店で2週間','shows':'電話が減るか','not_shows':'店側の手間','sources':['11/20 の打ち合わせ']},
                                             {'name':'  受付フォーム  '}]})
        before=inventory(layer);r=ops.run(layer,'mvp.add',ref)
        self.assertEqual(before,inventory(layer));self.assertEqual((r['applied'],r['tried'],r['changed_ids'],r['new_problems'],r['conflicts']),(False,True,['MV1','MV2'],[],[]))
        r=ops.run(layer,'mvp.add',ref,apply=True);self.assertTrue(r['applied']);rows=self.sheet(root)['mvps']
        self.assertEqual([(x['id'],x['status']) for x in rows],[('MV1','built'),('MV2','idea')])   # status left out is idea
        self.assertEqual((rows[0]['hypothesis_ids'],rows[0]['order'],rows[1]),(['H1','H2'],1,{'id':'MV2','name':'受付フォーム','status':'idea'}))
        self.assertEqual(self.errors(layer,root),[]);self.assertFalse((layer/CONF).exists());self.assertEqual(r['file'],str(base.reg(root,'mvps').relative_to(layer)))
        self.assertEqual(self.run_op(layer,'mvp.add',{'rows':[{'name':'続きの試作'}]})['changed_ids'],['MV3'])

    def test_b_add_refuses_bad_rows(self):
        layer,root=self.box(data=sample());before=inventory(root)
        cases={'name is required in every row':{'rows':[{'summary':'x'}]},'rows must be a list of one or more MVPs':{'rows':'x'},'each row must be a map':{'rows':['x']},
               'each row takes':{'rows':[{'name':'x','id':'MV9'}]},'status must be one of':{'rows':[{'name':'x','status':'done'}]},'order must be a whole number':{'rows':[{'name':'x','order':0}]},
               'order must be a whole number of 1':{'rows':[{'name':'x','order':True}]},'hypothesis_ids must be a list of strings':{'rows':[{'name':'x','hypothesis_ids':'H1'}]},
               'hypothesis not found in this box: H9':{'rows':[{'name':'x','hypothesis_ids':['H9']}]},'summary must be text':{'rows':[{'name':'x','summary':['a']}]}}
        for want,data in cases.items():
            with self.subTest(want=want):
                with self.assertRaisesRegex(ValueError,want):self.run_op(layer,'mvp.add',data)
        with self.assertRaisesRegex(ValueError,'unknown input key'):self.run_op(layer,'mvp.add',{'rows':[{'name':'x'}],'receipt':{}})
        with self.assertRaisesRegex(ValueError,'input rows is required'):self.run_op(layer,'mvp.add',{'rows':[]})
        self.assertEqual(before,inventory(root))

    def test_c_update_sets_and_empties_fields_but_not_the_status(self):
        layer,root=self.box(data=sample())
        r=self.run_op(layer,'mvp.update',{'id':'MV2','summary':'既製のフォームで受ける','order':'','hypothesis_ids':['H2','H3'],'shows':'フォームが使われる割合'},apply=False)
        self.assertEqual((r['applied'],r['changed_ids']),(False,['MV2']));self.assertNotIn('summary',self.row(root,'MV2'))
        self.assertTrue(self.run_op(layer,'mvp.update',{'id':'MV2','summary':'既製のフォームで受ける','order':'','hypothesis_ids':['H2','H3'],'shows':'フォームが使われる割合'})['applied'])
        self.assertEqual(self.row(root,'MV2'),{'id':'MV2','name':'架空の試作 2','status':'planned','hypothesis_ids':['H2','H3'],'summary':'既製のフォームで受ける','shows':'フォームが使われる割合'})
        self.assertTrue(self.run_op(layer,'mvp.update',{'id':'MV2','hypothesis_ids':[]})['applied']);self.assertNotIn('hypothesis_ids',self.row(root,'MV2'))
        before=inventory(root)
        for want,data in {'status is changed with mvp.move':{'id':'MV2','status':'built'},'name is required and cannot be emptied':{'id':'MV2','name':''},'nothing to change: give a field':{'id':'MV2'},
                          'nothing to change: the row already has':{'id':'MV1','order':1},'mvp not found: MV9':{'id':'MV9','note':'x'},'hypothesis not found in this box: H9':{'id':'MV1','hypothesis_ids':['H9']}}.items():
            with self.subTest(want=want):
                with self.assertRaisesRegex(ValueError,want):self.run_op(layer,'mvp.update',data)
        self.assertEqual(before,inventory(root))

    def test_d_move_changes_the_status_only(self):
        layer,root=self.box(data=sample());was=self.row(root,'MV2')
        r=self.run_op(layer,'mvp.move',{'id':'MV2','status':'building'},apply=False);self.assertFalse(r['applied']);self.assertEqual(self.row(root,'MV2'),was)
        self.assertTrue(self.run_op(layer,'mvp.move',{'id':'MV2','status':'building'})['applied']);self.assertEqual(self.row(root,'MV2'),dict(was,status='building'))
        for to in ('tested','dropped','idea'):self.assertTrue(self.run_op(layer,'mvp.move',{'id':'MV2','status':to})['applied'],to)   # any status to any status, back from dropped too
        for want,data in {'status must be one of':{'id':'MV2','status':'done'},'nothing to change: MV2 is already idea':{'id':'MV2','status':'idea'},'mvp not found':{'id':'MV8','status':'idea'}}.items():
            with self.assertRaisesRegex(ValueError,want):self.run_op(layer,'mvp.move',data)
        with self.assertRaisesRegex(ValueError,'unknown input key: note'):self.run_op(layer,'mvp.move',{'id':'MV2','status':'built','note':'x'})

class Link(Base):
    def test_e_link_sets_the_mvps_of_one_hypothesis(self):
        d=sample();d['mvps'][2]['hypothesis_ids']=None;layer,root=self.box(data=sample());base.write_yaml(base.reg(root,'mvps'),d)   # a null hypothesis_ids is a row without the field
        r=self.run_op(layer,'mvp.link',{'hypothesis_id':'H2','mvp_ids':['MV2','MV3']},apply=False);self.assertEqual((r['applied'],sorted(r['changed_ids'])),(False,['MV1','MV3']))
        self.assertEqual(self.sheet(root),d)
        r=self.run_op(layer,'mvp.link',{'hypothesis_id':'H2','mvp_ids':['MV2','MV3']});self.assertTrue(r['applied'])
        self.assertEqual([self.row(root,i).get('hypothesis_ids') for i in ('MV1','MV2','MV3','MV4')],[['H1'],['H2'],['H2'],['H5']])
        with self.assertRaisesRegex(ValueError,'nothing to change'):self.run_op(layer,'mvp.link',{'hypothesis_id':'H5','mvp_ids':[]})   # a dropped MVP keeps what it was meant to test
        self.assertEqual(self.row(root,'MV4')['hypothesis_ids'],['H5'])
        self.assertTrue(self.run_op(layer,'mvp.link',{'hypothesis_id':'H2','mvp_ids':[]})['applied'])   # an empty list takes the hypothesis off every live MVP
        self.assertEqual([self.row(root,i).get('hypothesis_ids') for i in ('MV1','MV2','MV3')],[['H1'],None,None]);self.assertEqual(self.errors(layer,root),[])

    def test_f_link_writes_the_notes_of_the_hypothesis(self):
        layer,root=self.box(data=sample())
        self.assertTrue(self.run_op(layer,'mvp.link',{'hypothesis_id':'H3','mvp_ids':['MV3'],'shows':' 入力の時間が分かる ','note':'店主に見せる'})['applied'])
        notes={u['hypothesis_id']:u for u in self.sheet(root)['hypothesis_notes']}
        self.assertEqual(notes['H3'],{'hypothesis_id':'H3','shows':'入力の時間が分かる','note':'店主に見せる'});self.assertEqual(self.row(root,'MV3')['hypothesis_ids'],['H3'])
        r=self.run_op(layer,'mvp.link',{'hypothesis_id':'H1','not_shows':''});self.assertEqual(r['changed_ids'],['H1'])   # notes only: the MVPs are not touched
        notes={u['hypothesis_id']:u for u in self.sheet(root)['hypothesis_notes']};self.assertEqual(notes['H1'],{'hypothesis_id':'H1','shows':'電話の件数が減るかが分かる'});self.assertEqual(self.row(root,'MV1')['hypothesis_ids'],['H1','H2'])
        self.assertTrue(self.run_op(layer,'mvp.link',{'hypothesis_id':'H1','shows':''})['applied']);self.assertEqual([u['hypothesis_id'] for u in self.sheet(root)['hypothesis_notes']],['H2','H3'])   # nothing left: the entry goes
        for h in ('H2','H3'):self.run_op(layer,'mvp.link',{'hypothesis_id':h,'shows':'','note':''})
        self.assertNotIn('hypothesis_notes',self.sheet(root));self.assertEqual(self.errors(layer,root),[])

    def test_g_link_refuses(self):
        layer,root=self.box(data=sample());before=inventory(root)
        for want,data in {'MV4 is dropped':{'hypothesis_id':'H2','mvp_ids':['MV4']},'mvp not found: MV9':{'hypothesis_id':'H2','mvp_ids':['MV9']},'hypothesis not found in this box: H9':{'hypothesis_id':'H9','mvp_ids':['MV1']},
                          'link takes mvp_ids and / or':{'hypothesis_id':'H2'},'mvp_ids must be a list of MVP ids':{'hypothesis_id':'H2','mvp_ids':'MV1'},'mvp_ids must be a list of MVP ids .an empty list':{'hypothesis_id':'H2','mvp_ids':None},'shows must be text':{'hypothesis_id':'H2','shows':['x']},
                          'nothing to change: the sheet already has this':{'hypothesis_id':'H2','mvp_ids':['MV1','MV2'],'shows':'前日の夜の依頼の数が分かる'}}.items():
            with self.subTest(want=want):
                with self.assertRaisesRegex(ValueError,want):self.run_op(layer,'mvp.link',data)
        self.assertEqual(before,inventory(root))

    def test_h_a_conflict_is_written_and_reported(self):
        layer,root=self.box(data=sample())
        r=self.run_op(layer,'mvp.link',{'hypothesis_id':'H4','mvp_ids':['MV3']});self.assertTrue(r['applied']);self.assertEqual(r['conflicts'],[{'hypothesis_id':'H4','mvps':['MV3']}])
        self.assertTrue(any('H4 is in untested_hypotheses but is tested by MV3' in w for w in self.warnings(layer,root)))
        self.assertEqual(self.run_op(layer,'mvp.coverage')['conflicts'],[{'hypothesis_id':'H4','mvps':['MV3']}])
        self.assertEqual(self.run_op(layer,'mvp.move',{'id':'MV3','status':'dropped'})['conflicts'],[])   # dropping the MVP ends the conflict
        self.assertEqual(self.run_op(layer,'mvp.move',{'id':'MV3','status':'idea'},apply=False)['conflicts'],[{'hypothesis_id':'H4','mvps':['MV3']}])   # the trial run says it too
        self.assertEqual(self.run_op(layer,'mvp.add',{'rows':[{'name':'名簿の確認','hypothesis_ids':['H4']}]})['conflicts'],[{'hypothesis_id':'H4','mvps':['MV5']}])
        self.assertEqual(self.run_op(layer,'mvp.update',{'id':'MV1','hypothesis_ids':['H1','H2','H4']})['conflicts'],[{'hypothesis_id':'H4','mvps':['MV1','MV5']}])
        r=self.run_op(layer,'mvp.skip',{'hypothesis_id':'H4','remove':True,'receipt':self.receipt(layer,quote='やはり H4 も試作で試す')});self.assertEqual((r['applied'],r['conflicts']),(True,[]))

class Skip(Base):
    def skip(self,layer,apply=True,**over):
        d={'hypothesis_id':'H4','note':NOTE,'receipt':self.receipt(layer,over.get('hypothesis_id','H4'))};d.update(over)
        return self.run_op(layer,'mvp.skip',d,apply=apply,file='s.yaml')

    def test_i_skip_records_a_hypothesis_the_owner_will_not_test(self):
        layer,root=self.box(data={'mvps':[m(1,hypothesis_ids=['H1'])]})
        r=self.skip(layer,apply=False);self.assertEqual((r['applied'],r['changed_ids']),(False,['H4']));self.assertFalse((layer/CONF).exists());self.assertNotIn('untested_hypotheses',self.sheet(root))
        self.assertTrue(self.skip(layer)['applied']);self.assertEqual(self.sheet(root)['untested_hypotheses'],[{'hypothesis_id':'H4','note':NOTE}])
        rec=package.load(layer/CONF)['confirmations'];self.assertEqual(len(rec),1)
        self.assertEqual((rec[0]['row'],rec[0]['note'],rec[0]['decision'],rec[0]['quote'],rec[0]['received_at']),('H4',NOTE,'skip_hypothesis_mvp',QUOTE,'2026-11-28T10:00:00+09:00'))
        self.assertFalse([w for w in self.warnings(layer,root) if 'no confirmation record' in w]);self.assertEqual(mvps.confirmed_hypotheses(layer),{'H4'})
        self.assertTrue(self.skip(layer,note='試作では試さない',receipt=self.receipt(layer,quote='H4 は試作では試さない。理由は前と同じ'))['applied'])   # again: the reason is replaced
        self.assertEqual(self.sheet(root)['untested_hypotheses'],[{'hypothesis_id':'H4','note':'試作では試さない'}]);self.assertEqual(len(package.load(layer/CONF)['confirmations']),2)
        r=self.skip(layer,note=None,remove=True);self.assertTrue(r['applied']);self.assertNotIn('untested_hypotheses',self.sheet(root))
        rec=package.load(layer/CONF)['confirmations'];self.assertEqual((len(rec),rec[2]['remove'],rec[2]['row']),(3,True,'H4'));self.assertEqual(mvps.confirmed_hypotheses(layer),set())
        self.assertEqual(self.errors(layer,root),[])

    def test_j_skip_needs_the_owners_answer_and_a_known_hypothesis(self):
        layer,root=self.box(data={'mvps':[m(1)]});before=inventory(root)
        cases={'receipt must be kind user_reported':{'receipt':{}},'receipt needs decision skip_hypothesis_mvp':{'receipt':self.receipt(layer,decision='skip_hypothesis_question')},
               'receipt scope_ids must be exactly this Layer':{'receipt':self.receipt(layer,scope_ids=['L-OTHER'])},'receipt rows must be exactly H4':{'receipt':self.receipt(layer,rows=['H3'])},
               'must not be in the future':{'receipt':self.receipt(layer,received_at='2999-01-01T00:00:00+09:00')},'received_at must be a real date':{'receipt':self.receipt(layer,received_at='2026-02-30')},
               "note must be the owner's own words":{'note':'名簿で数えられるので、試作は要らない'},'input note is required':{'note':None},
               'hypothesis not found in this box: H9':{'hypothesis_id':'H9'},'remove must be true or false':{'remove':'yes'},'remove takes no note':{'remove':True},
               'H4 is not in untested_hypotheses':{'remove':True,'note':None}}
        for want,over in cases.items():
            with self.subTest(want=want):
                with self.assertRaisesRegex(ValueError,want):self.skip(layer,**over)
        with self.assertRaisesRegex(ValueError,'input receipt is required'):self.run_op(layer,'mvp.skip',{'hypothesis_id':'H4','note':NOTE})
        self.assertEqual(before,inventory(root));self.assertFalse((layer/CONF).exists())
        base.write_yaml(layer/CONF,{'items':[]})   # a confirmations file of another shape: nothing is written
        with self.assertRaisesRegex(ValueError,'の形が違うので書きません'):self.skip(layer)
        self.assertEqual(before,inventory(root))

    def test_k_the_question_confirmations_are_a_different_file(self):
        layer,root=self.box(data={'mvps':[m(1)]},qdata=v7.sample());self.assertTrue(self.skip(layer)['applied'])
        self.assertFalse((layer/'Context/question_confirmations.yaml').exists());self.assertTrue((layer/CONF).is_file())
        q={'hypothesis_id':'H5','note':'聞かない','receipt':dict(self.receipt(layer,'H5',quote='H5 は聞かない'),decision='skip_hypothesis_question')}
        self.assertTrue(self.run_op(layer,'question.skip',q,file='q.yaml')['applied'])   # the question op still takes its own decision name and file
        self.assertEqual(len(package.load(layer/'Context/question_confirmations.yaml')['confirmations']),1);self.assertEqual(len(package.load(layer/CONF)['confirmations']),1)

class Reads(Base):
    def test_l_coverage_with_and_without_gaps_and_question_sheets(self):
        layer,root=self.box(data=sample(),qdata=v7.sample());before=inventory(layer)
        r=self.run_op(layer,'mvp.coverage');self.assertEqual(before,inventory(layer))
        self.assertEqual(v8.picked(r),(['MV3'],['H3','H5'],['H5'],['H4'],[],'ok'));self.assertEqual(r['counts'],{'mvps':4,'live':3,'dropped':1});self.assertNotIn('question_sheet_note',r)
        self.assertEqual((r['by_hypothesis']['H1'],r['hypotheses_per_mvp']),({'mvps':['MV1'],'questions':['Q1','Q4'],'untested':False},{'MV1':2,'MV2':1,'MV3':0}))
        base.reg(root,'questions').write_text('questions: [')   # there but unreadable
        r=self.run_op(layer,'mvp.coverage');self.assertEqual(v8.picked(r),(['MV3'],['H3','H5'],['H3','H4','H5'],[],[],'unreadable'));self.assertIn('質問票を読めない',r['question_sheet_note'])
        layer2,root2=self.box('L2',data={'mvps':[m(1,hypothesis_ids=['H1','H2','H3','H5'])],'untested_hypotheses':[{'hypothesis_id':'H4','note':'x'}]},qdata={'questions':[],'uncovered_hypotheses':[{'hypothesis_id':'H4','note':'y'}]})
        r=self.run_op(layer2,'mvp.coverage');self.assertEqual(v8.picked(r),([],[],[],['H4'],[],'ok'))   # no gap
        layer3,root3=self.box('L3');r=self.run_op(layer3,'mvp.coverage')   # an empty sheet, an empty question sheet
        self.assertEqual(v8.picked(r),([],['H1','H2','H3','H4','H5'],['H1','H2','H3','H4','H5'],[],[],'ok'));self.assertEqual(r['counts'],{'mvps':0,'live':0,'dropped':0})

    def test_m_coverage_of_a_box_without_a_question_sheet(self):
        import side_sheet
        real=package.registers_contract_path;stand=lambda v=None:real(6 if v is None else v)   # a v6 box: no question sheet in its contract, none placed beside
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:layer,root=self.box('L6')
        finally:package.registers_contract_path=real;light.registers_contract_path=real
        self.assertTrue(mvps.add(layer,apply=True)['changed']);base.write_yaml(side_sheet.read(layer,sheet='mvps')['path'],sample())
        r=self.run_op(layer,'mvp.coverage');mat=self.run_op(layer,'mvp.material')
        self.assertEqual(v8.picked(r),(['MV3'],['H3','H5'],['H3','H5'],['H4'],[],'none'));self.assertIn('質問票なし',r['question_sheet_note'])
        self.assertEqual((mat['question_sheet'],[h['questions'] for h in mat['hypotheses']]),('none',[[],[],[],[],[]]))

    def test_n_material_lists_hypotheses_with_their_mvps_and_questions(self):
        layer,root=self.box(data=sample(),qdata=v7.sample());before=inventory(layer)
        r=self.run_op(layer,'mvp.material');self.assertEqual(before,inventory(layer))
        by={h['id']:h for h in r['hypotheses']}
        self.assertEqual((by['H1']['mvps'],by['H1']['questions'],by['H1']['shows'],by['H1']['claim']),(['MV1'],['Q1','Q4'],'電話の件数が減るかが分かる',HYP[0]['claim']))
        self.assertEqual((by['H4']['untested_note'],by['H4']['mvps']),('名簿で数えられるので試作では試さない',[]));self.assertNotIn('untested_note',by['H1']);self.assertNotIn('shows',by['H3'])
        self.assertEqual(([x['id'] for x in r['mvps']],r['next_id'],r['question_sheet']),(['MV1','MV2','MV3','MV4'],'MV5','ok'))

    def test_o_reads_are_held_in_a_private_layer(self):
        layer,root=self.box(data=sample());real=backfill_light.describe
        backfill_light.describe=lambda l:{'privacy':'sensitive','privacy_reason':'synthetic'}
        try:
            for name in ('mvp.material','mvp.coverage'):
                held=ops.run(layer,name);self.assertEqual((held['route'],held['pass']),('held',False));self.assertEqual(set(held),{'route','pass','op','reason'})
                self.assertEqual(self.run_op(layer,name,{'allow_sensitive':True},file='s.yaml')['route'],'pm')
        finally:backfill_light.describe=real

class Stops(Base):
    WRITES={'mvp.add':{'rows':[{'name':'架空の試作'}]},'mvp.update':{'id':'MV1','note':'n'},'mvp.move':{'id':'MV1','status':'built'},'mvp.link':{'hypothesis_id':'H1','mvp_ids':[]},
            'mvp.skip':{'hypothesis_id':'H1','note':'n','receipt':{'kind':'x'}}}
    def held_everywhere(self,layer,why):
        for name in ('mvp.material','mvp.coverage'):
            r=ops.run(layer,name);self.assertEqual((r['route'],r['pass']),('held',False),name);self.assertRegex(r['reason'],why)
        for name,data in self.WRITES.items():
            base.write_yaml(layer/'Context/placeholder.yaml',data);before=inventory(layer)
            r=ops.run(layer,name,'Context/placeholder.yaml',apply=True);self.assertEqual((r['route'],r['pass']),('held',False),name);self.assertRegex(r['reason'],why)
            self.assertEqual(before,inventory(layer),name)

    def test_p_a_v7_box_has_no_mvp_sheet(self):
        real=package.registers_contract_path;stand=lambda v=None:real(7 if v is None else v)
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:layer,root=self.box('L7')
        finally:package.registers_contract_path=real;light.registers_contract_path=real
        self.held_everywhere(layer,'試作のシートがありません');self.assertEqual(list(layer.rglob('mvps.yaml')),[])
        self.assertTrue(self.run_op(layer,'question.add',{'rows':[{'text':'架空の質問'}]},file='q.yaml')['applied'])   # the question ops of that box go on as before

    def test_q_a_missing_sheet_file_is_held(self):
        layer,root=self.box('LM');base.reg(root,'mvps').unlink()
        self.held_everywhere(layer,'registers files missing')

    def test_r_a_light_box_is_held(self):
        layer=lt.Light.layer(self,'LQ');package.init(layer)
        self.held_everywhere(layer,'AIPM ライトモード')
        self.assertFalse((layer/'Sheets/mvps.yaml').exists())

    def test_s_a_layer_without_aipm_is_unselected(self):
        layer,root=self.box('LU');d=package.load(layer/'intent.yaml');d.pop('aipm',None);d.pop('addons',None);d.pop('work_style',None);base.write_yaml(layer/'intent.yaml',d)
        r=self.run_op(layer,'mvp.add',self.WRITES['mvp.add'])
        self.assertIn(r['route'],('unselected','held'));self.assertNotEqual(r.get('applied'),True);self.assertEqual(self.sheet(root),{'mvps':[]})

    def test_t_a_new_problem_refuses_the_write(self):
        layer,root=self.box(data=sample());d=self.sheet(root);d['mvps'][0]['order']=0;base.write_yaml(base.reg(root,'mvps'),d)   # an error that is already there is not a new one
        self.assertTrue(self.run_op(layer,'mvp.move',{'id':'MV2','status':'built'})['applied'])
        base.reg(root,'hypotheses').write_text('hypotheses: [');raw=base.reg(root,'mvps').read_bytes()   # the hypotheses cannot be read: nothing is written unchecked
        for name,data in (('mvp.add',{'rows':[{'name':'x','hypothesis_ids':['H9']}]}),('mvp.move',{'id':'MV3','status':'built'}),('mvp.link',{'hypothesis_id':'H1','mvp_ids':['MV3']})):
            with self.assertRaisesRegex(ValueError,'仮説のシートを読めません'):self.run_op(layer,name,data)
        self.assertEqual(base.reg(root,'mvps').read_bytes(),raw)

    def test_u_cli_two_steps(self):
        layer,root=self.box('LC');ref=self.inp(layer,'a.yaml',{'rows':[{'name':'架空の試作','hypothesis_ids':['H1']}]})
        cmd=[sys.executable,str(METHOD/'package.py'),'op','--layer',str(layer),'--name','mvp.add','--input',ref]
        out=json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True).stdout);self.assertFalse(out['applied']);self.assertEqual(self.sheet(root),{'mvps':[]})
        out=json.loads(subprocess.run(cmd+['--apply'],capture_output=True,text=True,check=True).stdout);self.assertTrue(out['applied']);self.assertEqual(out['changed_ids'],['MV1'])
        out=json.loads(subprocess.run(cmd[:6]+['mvp.coverage'],capture_output=True,text=True,check=True).stdout);self.assertEqual(out['hypotheses_per_mvp'],{'MV1':1})
        bad=subprocess.run(cmd[:6]+['mvp.remove'],capture_output=True,text=True);self.assertEqual(bad.returncode,1);self.assertIn('unknown op',bad.stdout)

    def test_v_ops_are_registered(self):
        self.assertTrue({'mvp.material','mvp.coverage'}<=ops.READS);self.assertTrue({'mvp.add','mvp.update','mvp.move','mvp.link','mvp.skip'}<=ops.WRITES)
        self.assertEqual({n for n in ops.READS|ops.WRITES if n.startswith('mvp.')},{'mvp.'+v for v in ('material','add','update','move','link','skip','coverage')})
        self.assertEqual({n for n in ops.STOP_IN_SAVED if n.startswith('mvp.')},{'mvp.add','mvp.update','mvp.link'})
        self.assertEqual({n for n in ops.STOP_IN_SAVED if n.startswith('question.')},{'question.add','question.update'})
        self.assertFalse({n for n in ops.LIGHT_OPS if n.startswith('mvp.')})
        cat=package.load(METHOD.parent/'ai-plc/references/addon-catalog.yaml');by={a['addon_id']:a for a in cat['addons']}
        entry=[o for o in by['aipm']['operations'] if o['name']=='pm-mvp'];self.assertEqual(len(entry),1);self.assertTrue(entry[0]['writes'])
        self.assertTrue((METHOD.parent/entry[0]['entry'].split('.claude/skills/',1)[1]).is_file())
        self.assertTrue(any(q.is_file() for q in (METHOD.parents[1]/'commands/pm-mvp.md',METHOD.parents[2]/'claude/commands/pm-mvp.md')))   # installed, or the repository of ai-plc
        self.assertFalse([o for o in by['aipm-light']['operations'] if o['name']=='pm-mvp'])

class Saved(tre.Base):
    """A saved box that carries versions: add / update / link stop; move, skip and the reads stay."""
    def test_w_saved_box(self):
        layer,root=self.box('sm',saved=False)
        tre.write_yaml(root/'mvps.yaml',{'mvps':[m(1,hypothesis_ids=['H1']),m(2)]})
        res=package.archive_course(layer);self.assertTrue(res['pass'],res['errors']);raw=(root/'mvps.yaml').read_bytes()
        for name,data in (('mvp.add',{'rows':[{'name':'架空の試作'}]}),('mvp.update',{'id':'MV1','note':'補足'}),('mvp.link',{'hypothesis_id':'H1','mvp_ids':['MV2']})):
            tre.write_yaml(layer/'Context/x.yaml',data);r=ops.run(layer,name,'Context/x.yaml',apply=True)
            self.assertEqual((r['route'],r['pass']),('held',False),name);self.assertIn('mvp.move',r['reason']);self.assertEqual((root/'mvps.yaml').read_bytes(),raw)
        self.assertEqual(ops.run(layer,'mvp.coverage')['unlinked_mvps'],['MV2']);self.assertEqual(len(ops.run(layer,'mvp.material')['mvps']),2)
        tre.write_yaml(layer/'Context/m.yaml',{'id':'MV1','status':'built'});self.assertTrue(ops.run(layer,'mvp.move','Context/m.yaml',apply=True)['applied'])
        self.assertEqual(package.load(root/'mvps.yaml')['mvps'][0],dict(m(1,hypothesis_ids=['H1']),status='built'))
        rec={'kind':'user_reported','actor':'actual_user','decision':'skip_hypothesis_mvp','quote':'H2 は試作では試さない','received_at':'2026-11-28T10:00:00+09:00','scope_ids':[package.load(layer/'intent.yaml')['scope_id']],'rows':['H2']}
        tre.write_yaml(layer/'Context/s.yaml',{'hypothesis_id':'H2','note':'試作では試さない','receipt':rec});self.assertTrue(ops.run(layer,'mvp.skip','Context/s.yaml',apply=True)['applied'])
        r=validate_package.validate(root,phase='final',layer=layer);self.assertEqual([e for e in r['errors'] if e['code'] in ('E_REGISTERS','E_REDIT')],[])
        layer2,root2=self.box('sm2',saved=False);tre.write_yaml(layer2/'Context/x.yaml',{'rows':[{'name':'架空の試作'}]})
        self.assertTrue(ops.run(layer2,'mvp.add','Context/x.yaml',apply=True)['applied'])   # an unsaved box: as before

if __name__=='__main__':unittest.main()
