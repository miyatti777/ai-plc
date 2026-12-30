"""pm-question: the six question ops of package.py op / ops.py. Synthetic fixtures only (a made-up
bakery app; the owner's words here are synthetic)."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
from datetime import date, timedelta
import hashlib, json, subprocess, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_registers as reg
import test_aipm_light as lt
import test_registers_edit as tre
import test_registers_v7_questions as v7
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, light, questions, backfill_light

HYP=v7.HYP;sample=v7.sample
CONF='Context/question_confirmations.yaml'
QUOTE='Q3 は残します。入力に何分かかるかは、初回の面談で必ず聞きたい。'

def inventory(layer):
    return {str(p.relative_to(layer)):(hashlib.sha256(p.read_bytes()).hexdigest(),p.stat().st_mtime_ns) for p in sorted(Path(layer).rglob('*')) if p.is_file()}

class Base(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def box(self,name='L',data=None,hyp=HYP):
        layer=self.base/name;root,c=reg.registers_fixture(layer,rows=hyp)
        if data is not None:base.write_yaml(base.reg(root,'questions'),data)
        return layer,root
    def inp(self,layer,name,data):base.write_yaml(layer/'Context'/name,data);return 'Context/'+name
    def sheet(self,root):return package.load(base.reg(root,'questions'))
    def row(self,root,rid):return [r for r in self.sheet(root)['questions'] if r['id']==rid][0]
    def scope(self,layer):return package.load(layer/'intent.yaml')['scope_id']
    def receipt(self,layer,row,quote=QUOTE,decision='decide_question_row',**over):
        r={'kind':'user_reported','actor':'actual_user','decision':decision,'quote':quote,'received_at':'2026-11-28T10:00:00+09:00','scope_ids':[self.scope(layer)],'rows':[row]};r.update(over)
        return r
    def decide(self,layer,name='d.yaml',apply=True,**over):
        d={'id':'Q3','keep':'keep','owner_reason':'入力に何分かかるかは、初回の面談で必ず聞きたい','receipt':self.receipt(layer,over.get('id','Q3'))};d.update(over)
        return ops.run(layer,'question.decide',self.inp(layer,name,d),apply=apply)
    def errors(self,layer,root):return [e for e in validate_package.validate(root,layer=layer)['errors'] if e['code']=='E_REGISTERS']
    def warnings(self,layer,root):return [w['message'] for w in validate_package.validate(root,layer=layer)['warnings'] if 'questions.yaml' in w['path']]

class Drafts(Base):
    def test_a_add_is_tried_first_and_written_with_apply(self):
        layer,root=self.box()
        ref=self.inp(layer,'a.yaml',{'rows':[{'text':'取り置きの電話は何時ごろに多いですか','hypothesis_ids':['H1'],'where':'店主への面談','why':'作業の山と重なるかを知る','changes':'重なるなら受付を前日の夜に寄せる','sources':['11/20 の打ち合わせ']},
                                             {'text':'前日の夜に頼めるなら使いますか','keep':'keep','hypothesis_ids':['H2','H2']},{'text':'  ほかに困っていることはありますか  '}]})
        before=inventory(layer);r=ops.run(layer,'question.add',ref)
        self.assertEqual(before,inventory(layer));self.assertEqual((r['applied'],r['tried'],r['changed_ids'],r['new_problems']),(False,True,['Q1','Q2','Q3'],[]))
        r=ops.run(layer,'question.add',ref,apply=True);self.assertTrue(r['applied']);rows=self.sheet(root)['questions']
        self.assertEqual([(x['id'],x['keep']) for x in rows],[('Q1','undecided'),('Q2','keep'),('Q3','undecided')])   # keep given by the AI is a proposal
        self.assertEqual(rows[1]['hypothesis_ids'],['H2']);self.assertEqual(rows[2]['text'],'ほかに困っていることはありますか')
        self.assertTrue(all(not questions.decided(x) and not (set(x)&set(ops.Q_OWNER)) for x in rows))   # drafts: no owner field
        self.assertEqual(self.errors(layer,root),[]);self.assertFalse((layer/CONF).exists())
        r=ops.run(layer,'question.add',self.inp(layer,'b.yaml',{'rows':[{'text':'続きの質問'}]}),apply=True);self.assertEqual(r['changed_ids'],['Q4'])

    def test_b_the_owner_fields_cannot_be_written_by_add_or_update(self):
        layer,root=self.box(data=sample());before=inventory(root)
        for name,data in (('question.add',{'rows':[{'text':'架空の質問','owner_reason':'残す'}]}),('question.add',{'rows':[{'text':'架空の質問','decided_on':'2026-11-28'}]}),
                          ('question.add',{'rows':[{'text':'架空の質問'}],'owner_decision':'残す'}),('question.update',{'id':'Q3','owner_reason':'残す'}),
                          ('question.update',{'id':'Q4','why':'理由','decided_on':'2026-11-28'})):
            with self.assertRaisesRegex(ValueError,'question.decide でしか書けない'):ops.run(layer,name,self.inp(layer,'x.yaml',data),apply=True)
        with self.assertRaisesRegex(ValueError,'unknown input key'):ops.run(layer,'question.add',self.inp(layer,'x.yaml',{'rows':[{'text':'t'}],'receipt':{}}),apply=True)
        self.assertEqual(before,inventory(root))

    def test_c_add_refuses_bad_rows_and_unknown_hypotheses(self):
        layer,root=self.box();before=inventory(root)
        for rows,msg in (([],'input rows is required'),('Q',"rows must be a list"),([{'why':'理由だけ'}],'text is required'),([{'text':'t','keep':'later'}],'keep must be one of'),
                         ([{'text':'t','hypothesis_ids':'H1'}],'must be a list of strings'),([{'text':'t','answer':'a'}],'each row takes'),([{'text':'   '}],'not blank'),(['t'],'must be a map')):
            with self.assertRaisesRegex(ValueError,msg):ops.run(layer,'question.add',self.inp(layer,'x.yaml',{'rows':rows}),apply=True)
        r=ops.run(layer,'question.add',self.inp(layer,'x.yaml',{'rows':[{'text':'架空の質問','hypothesis_ids':['H9']}]}),apply=True)
        self.assertFalse(r['applied']);self.assertIn('unknown hypothesis H9',r['new_problems'][0]['message']);self.assertEqual(before,inventory(root))

    def test_d_update_changes_drafts_only(self):
        layer,root=self.box(data=sample())
        ref=self.inp(layer,'u.yaml',{'id':'Q4','text':'直した質問','hypothesis_ids':['H1'],'why':'理由を足した','keep':'drop'})
        before=inventory(layer);r=ops.run(layer,'question.update',ref);self.assertEqual(before,inventory(layer));self.assertFalse(r['applied'])
        self.assertTrue(ops.run(layer,'question.update',ref,apply=True)['applied'])
        self.assertEqual(self.row(root,'Q4'),{'id':'Q4','text':'直した質問','keep':'drop','hypothesis_ids':['H1'],'why':'理由を足した'})
        self.assertFalse(questions.decided(self.row(root,'Q4')))   # a drop without the owner's reason is still a proposal
        self.assertTrue(ops.run(layer,'question.update',self.inp(layer,'e.yaml',{'id':'Q4','why':'','hypothesis_ids':[]}),apply=True)['applied'])   # an empty value removes the field
        self.assertEqual(self.row(root,'Q4'),{'id':'Q4','text':'直した質問','keep':'drop'})
        for data,msg in (({'id':'Q1','text':'確定済みを直す'},'確定済み'),({'id':'Q6','note':'メモ'},'確定済み'),({'id':'Q4','text':''},'cannot be emptied'),({'id':'Q4','keep':None},'cannot be emptied'),
                         ({'id':'Q4'},'nothing to change'),({'id':'Q4','text':'直した質問'},'already has these values'),({'id':'Q9','text':'t'},'question not found')):
            with self.assertRaisesRegex(ValueError,msg):ops.run(layer,'question.update',self.inp(layer,'x.yaml',data),apply=True)
        d=sample();d['questions'][4]['owner_reason']='理由だけ先に書いてある';layer2,root2=self.box('L2',data=d)   # hand-written: reason without a decision
        with self.assertRaisesRegex(ValueError,'keep は question.decide'):ops.run(layer2,'question.update',self.inp(layer2,'x.yaml',{'id':'Q5','keep':'keep'}),apply=True)
        self.assertTrue(ops.run(layer2,'question.update',self.inp(layer2,'y.yaml',{'id':'Q5','why':'理由'}),apply=True)['applied']);self.assertEqual(self.row(root2,'Q5')['owner_reason'],'理由だけ先に書いてある')

class Decide(Base):
    def test_e_decide_writes_the_owner_fields_from_the_owners_words(self):
        layer,root=self.box(data=sample());before=inventory(layer)
        r=self.decide(layer,apply=False);self.assertEqual((r['applied'],r['changed_ids'],r['new_problems']),(False,['Q3'],[]))
        self.assertEqual({k:v for k,v in before.items() if not k.endswith('d.yaml')},{k:v for k,v in inventory(layer).items() if not k.endswith('d.yaml')})   # the trial writes neither the sheet nor the record
        r=self.decide(layer,owner_decision='Q3 は残します',text='入力には1日に何分かかっていますか',note='');self.assertTrue(r['applied'])
        row=self.row(root,'Q3')
        self.assertEqual((row['keep'],row['owner_reason'],row['owner_decision'],row['decided_on'],row['text']),('keep','入力に何分かかるかは、初回の面談で必ず聞きたい','Q3 は残します','2026-11-28','入力には1日に何分かかっていますか'))
        self.assertTrue(questions.decided(row));self.assertEqual(self.errors(layer,root),[])
        c=package.load(layer/CONF)['confirmations'];self.assertEqual(len(c),1)
        self.assertEqual((c[0]['row'],c[0]['decision'],c[0]['kind'],c[0]['actor'],c[0]['quote'],c[0]['keep'],c[0]['decided_on']),('Q3','decide_question_row','user_reported','actual_user',QUOTE,'keep','2026-11-28'))
        self.assertEqual((c[0]['text'],c[0]['fixed_with_decision']),('入力には1日に何分かかっていますか',['note','text']))   # the question as the owner decided it, and what was corrected with the decision
        self.assertFalse(any('Q3' in w and 'confirmation' in w for w in self.warnings(layer,root)))
        self.assertTrue(any('Q1' in w or 'confirmation' in w for w in self.warnings(layer,root)))   # the hand-written sample rows still warn

    def test_f_decide_needs_the_owners_answer(self):
        layer,root=self.box(data=sample());before=inventory(root);rc=lambda **kw:self.receipt(layer,'Q3',**kw)
        future=(date.today()+timedelta(days=2)).isoformat()+'T10:00:00+09:00'
        cases=(({'receipt':None},'input receipt is required'),({'receipt':rc(kind='ai_proxy')},'user_reported'),({'receipt':rc(actor='assistant')},'actual_user'),
               ({'receipt':rc(decision='confirm_todo_row')},'decide_question_row'),({'receipt':rc(quote='  ')},'quote'),({'receipt':rc(scope_ids=['L-OTHER'])},'exactly this Layer'),
               ({'receipt':rc(rows=['Q4'])},'rows must be exactly Q3'),({'receipt':rc(rows=['Q3','Q4'])},'rows must be exactly Q3'),({'receipt':rc(received_at='2026-13-40T10:00:00+09:00')},'real date'),
               ({'receipt':rc(received_at='yesterday')},'real date'),({'receipt':rc(received_at=future)},'future'),
               ({'owner_reason':'最初の面談で入力の時間を確認したいので残す'},"owner's own words"),   # reworded by the AI
               ({'owner_decision':'残す方針'},"owner's own words"),({'owner_reason':'   '},'required|not blank'),({'keep':'undecided'},'keep or drop'),({'keep':None},'input keep is required'),
               ({'id':'Q9','receipt':self.receipt(layer,'Q9')},'question not found'),({'hypothesis_ids':'H1'},'list of strings'),({'decided_on':'2026-11-28'},'unknown input key'))
        for over,msg in cases:
            with self.assertRaisesRegex(ValueError,msg,msg=str(over)):self.decide(layer,**over)
        self.assertEqual(before,inventory(root));self.assertFalse((layer/CONF).exists())
        self.assertTrue(self.decide(layer,owner_reason='入力に何分かかるかは、\n  初回の面談で 必ず聞きたい')['applied'])   # differences of blanks are ignored
        base.write_yaml(layer/CONF,{'confirmations':'broken'})
        with self.assertRaisesRegex(ValueError,'形が違う'):self.decide(layer,id='Q4',receipt=self.receipt(layer,'Q4'))

    def test_g_deciding_again_replaces_the_row_and_keeps_the_earlier_answer(self):
        layer,root=self.box(data=sample());self.decide(layer,owner_decision='Q3 は残します')
        quote='やはり Q3 は外します。初回は時間が足りないので。'
        r=self.decide(layer,name='d2.yaml',keep='drop',owner_reason='初回は時間が足りないので',receipt=self.receipt(layer,'Q3',quote=quote,received_at='2026-11-29T09:00:00+09:00'))
        self.assertTrue(r['applied']);row=self.row(root,'Q3')
        self.assertEqual((row['keep'],row['owner_reason'],row['decided_on']),('drop','初回は時間が足りないので','2026-11-29'));self.assertNotIn('owner_decision',row)
        c=package.load(layer/CONF)['confirmations'];self.assertEqual([(x['row'],x['keep']) for x in c],[('Q3','keep'),('Q3','drop')])
        with self.assertRaisesRegex(ValueError,'確定済み'):ops.run(layer,'question.update',self.inp(layer,'u.yaml',{'id':'Q3','text':'直す'}),apply=True)

    def test_h_a_new_problem_refuses_the_decision_and_leaves_no_record(self):
        layer,root=self.box(data=sample());before=inventory(root)
        r=self.decide(layer,hypothesis_ids=['H9']);self.assertFalse(r['applied']);self.assertIn('unknown hypothesis H9',r['new_problems'][0]['message'])
        self.assertEqual(before,inventory(root));self.assertFalse((layer/CONF).exists())

class Skip(Base):
    def skip(self,layer,h='H5',apply=True,quote='H5 は聞きません。廃棄の記録を店で見せてもらえるので。',**over):
        d={'hypothesis_id':h,'note':'廃棄の記録を店で見せてもらえるので','receipt':self.receipt(layer,h,quote=quote,decision='skip_hypothesis_question')};d.update(over)
        return ops.run(layer,'question.skip',self.inp(layer,'s.yaml',d),apply=apply)
    def test_i_skip_records_a_hypothesis_the_owner_will_not_ask(self):
        layer,root=self.box(data=sample());before=inventory(root)
        r=self.skip(layer,apply=False);self.assertEqual((r['applied'],r['changed_ids']),(False,['H5']));self.assertEqual(before,inventory(root));self.assertFalse((layer/CONF).exists())
        self.assertTrue(self.skip(layer)['applied'])
        self.assertEqual(self.sheet(root)['uncovered_hypotheses'],[{'hypothesis_id':'H4','note':'名簿で数えられるので聞かない'},{'hypothesis_id':'H5','note':'廃棄の記録を店で見せてもらえるので'}])
        self.assertEqual(ops.run(layer,'question.coverage')['hypotheses_without_question'],[]);self.assertEqual(self.errors(layer,root),[])
        c=package.load(layer/CONF)['confirmations'];self.assertEqual((c[0]['row'],c[0]['decision'],c[0]['note']),('H5','skip_hypothesis_question','廃棄の記録を店で見せてもらえるので'))
        self.assertTrue(self.skip(layer,note='店で見せてもらえる',quote='H5 は店で見せてもらえるので聞かない')['applied'])   # again: the note is replaced
        self.assertEqual([u['note'] for u in self.sheet(root)['uncovered_hypotheses'] if u['hypothesis_id']=='H5'],['店で見せてもらえる'])
        self.assertTrue(self.skip(layer,note=None,remove=True,quote='H5 はやはり聞きます')['applied'])
        self.assertEqual([u['hypothesis_id'] for u in self.sheet(root)['uncovered_hypotheses']],['H4'])
        self.assertEqual(package.load(layer/CONF)['confirmations'][-1]['removed'],True)
        self.assertTrue(self.skip(layer,h='H4',note=None,remove=True,quote='H4 も聞きます')['applied']);self.assertNotIn('uncovered_hypotheses',self.sheet(root))   # an empty list is not left behind

    def test_j_skip_needs_the_owners_answer_and_a_known_hypothesis(self):
        layer,root=self.box(data=sample());before=inventory(root)
        for over,msg in (({'note':'記録を見れば分かるため'},"owner's own words"),({'note':None},'note is required'),({'receipt':self.receipt(layer,'H5')},'skip_hypothesis_question'),
                         ({'receipt':self.receipt(layer,'H4',decision='skip_hypothesis_question')},'rows must be exactly H5'),({'receipt':None},'input receipt is required'),
                         ({'remove':True,'note':None},'not in uncovered_hypotheses'),({'remove':True},'remove takes no note'),({'remove':'yes'},'true or false')):
            with self.assertRaisesRegex(ValueError,msg,msg=str(over)):self.skip(layer,**over)
        r=self.skip(layer,h='H9',quote='H9 は廃棄の記録を店で見せてもらえるので聞かない');self.assertFalse(r['applied']);self.assertIn('unknown hypothesis H9',r['new_problems'][0]['message'])
        self.assertEqual(before,inventory(root));self.assertFalse((layer/CONF).exists())

class Reads(Base):
    def test_k_coverage_with_both_kinds_of_gaps(self):
        layer,root=self.box(data=sample());before=inventory(layer);cov=ops.run(layer,'question.coverage')
        self.assertEqual((cov['route'],cov['unlinked_questions'],cov['hypotheses_without_question'],cov['hypotheses_skipped'],cov['conflicts'],cov['undecided_questions']),
                         ('pm',['Q5'],['H5'],['H4'],[],['Q3','Q4','Q5']))
        self.assertEqual(cov['counts'],{'questions':6,'decided':3,'undecided':3});self.assertEqual(before,inventory(layer))
        direct=questions.coverage(HYP,sample());self.assertEqual({k:cov[k] for k in direct},direct)   # the same function as validate

    def test_l_coverage_with_no_gap_and_with_an_empty_sheet(self):
        d={'questions':[v7.q(1,keep='keep',hypothesis_ids=['H1','H2'],owner_reason='残す',decided_on='2026-11-28'),v7.q(2,hypothesis_ids=['H3','H5'])],'uncovered_hypotheses':[{'hypothesis_id':'H4','note':'名簿で数えられる'}]}
        layer,root=self.box(data=d);cov=ops.run(layer,'question.coverage')
        self.assertEqual((cov['unlinked_questions'],cov['hypotheses_without_question'],cov['conflicts'],cov['undecided_questions']),([],[],[],['Q2']))
        layer2,root2=self.box('E');cov=ops.run(layer2,'question.coverage')
        self.assertEqual((cov['unlinked_questions'],cov['hypotheses_without_question'],cov['counts']),([],['H1','H2','H3','H4','H5'],{'questions':0,'decided':0,'undecided':0}))
        judged=[dict(h,status='supported') if h['id']=='H5' else h for h in HYP];d2=sample();d2['uncovered_hypotheses'].append({'hypothesis_id':'H1','note':'聞かない'})
        layer3,root3=self.box('J',data=d2);base.write_yaml(base.reg(root3,'hypotheses'),{'hypotheses':judged});cov=ops.run(layer3,'question.coverage')   # the judgement record itself is not needed for the cross-check
        self.assertEqual((cov['hypotheses_without_question'],cov['conflicts']),([],[{'hypothesis_id':'H1','questions':['Q1','Q4']}]))   # a judged hypothesis is not reported; a skipped one that is asked is

    def test_m_material_lists_hypotheses_with_their_questions_and_the_drafts(self):
        layer,root=self.box(data=sample());before=inventory(layer);m=ops.run(layer,'question.material')
        self.assertEqual([(h['id'],h['questions']) for h in m['hypotheses']],[('H1',['Q1','Q4']),('H2',['Q2']),('H3',['Q3','Q4']),('H4',[]),('H5',[])])
        self.assertEqual(m['hypotheses'][0]['claim'],HYP[0]['claim']);self.assertEqual(m['hypotheses'][3]['skipped_note'],'名簿で数えられるので聞かない')
        self.assertEqual(([r['id'] for r in m['undecided']],m['decided'],m['next_id']),(['Q3','Q4','Q5'],['Q1','Q2','Q6'],'Q7'));self.assertEqual(before,inventory(layer))
        with self.assertRaisesRegex(ValueError,'unknown input key'):ops.run(layer,'question.material',self.inp(layer,'x.yaml',{'rows':[]}))
        d=sample();d['uncovered_hypotheses']=5;base.write_yaml(base.reg(root,'questions'),d);base.write_yaml(base.reg(root,'hypotheses'),{'hypotheses':HYP+[{'id':['H9'],'claim':'broken'}]})
        self.assertEqual([h['id'] for h in ops.run(layer,'question.material')['hypotheses']],['H1','H2','H3','H4','H5'])   # broken entries are for validate to report; the read does not fall over

    def test_n_reads_are_held_in_a_private_layer(self):
        layer,root=self.box(data=sample());real=backfill_light.describe
        backfill_light.describe=lambda l:{'privacy':'sensitive','privacy_reason':'synthetic'}
        try:
            for name in ('question.material','question.coverage'):
                held=ops.run(layer,name);self.assertEqual((held['route'],held['pass']),('held',False));self.assertEqual(set(held),{'route','pass','op','reason'})
                self.assertEqual(ops.run(layer,name,self.inp(layer,'s.yaml',{'allow_sensitive':True}))['route'],'pm')
        finally:backfill_light.describe=real

class Stops(Base):
    WRITES={'question.add':{'rows':[{'text':'架空の質問'}]},'question.update':{'id':'Q1','text':'t'},'question.decide':{'id':'Q1','keep':'keep','owner_reason':'r','receipt':{}},
            'question.skip':{'hypothesis_id':'H1','note':'n','receipt':{}}}
    def held_everywhere(self,layer,why):
        base.write_yaml(layer/'Context/placeholder.yaml',{});before=inventory(layer)
        for name in ('question.material','question.coverage'):
            r=ops.run(layer,name);self.assertEqual((r['route'],r['pass']),('held',False),name);self.assertRegex(r['reason'],why)
        for name,data in self.WRITES.items():
            base.write_yaml(layer/'Context/placeholder.yaml',data);before=inventory(layer)
            r=ops.run(layer,name,'Context/placeholder.yaml',apply=True);self.assertEqual((r['route'],r['pass']),('held',False),name);self.assertRegex(r['reason'],why)
            self.assertEqual(before,inventory(layer),name)

    def test_o_a_v6_box_has_no_question_sheet(self):
        real=package.registers_contract_path;stand=lambda v=None:real(6 if v is None else v)
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:layer,root=self.box('L6')
        finally:package.registers_contract_path=real;light.registers_contract_path=real
        self.held_everywhere(layer,'質問票のシートがありません')

    def test_p_a_missing_sheet_file_is_held(self):
        layer,root=self.box('LM');base.reg(root,'questions').unlink()
        self.held_everywhere(layer,'registers files missing')

    def test_q_a_light_box_is_held(self):
        layer=lt.Light.layer(self,'LQ');package.init(layer)
        self.held_everywhere(layer,'AIPM ライトモード')
        self.assertFalse((layer/'Sheets/questions.yaml').exists())

    def test_r_a_layer_without_aipm_is_unselected(self):
        layer,root=self.box('LU');d=package.load(layer/'intent.yaml');d.pop('aipm',None);d.pop('addons',None);d.pop('work_style',None);base.write_yaml(layer/'intent.yaml',d)
        r=ops.run(layer,'question.add',self.inp(layer,'a.yaml',self.WRITES['question.add']),apply=True)
        self.assertIn(r['route'],('unselected','held'));self.assertNotEqual(r.get('applied'),True);self.assertEqual(self.sheet(root),{'questions':[]})

    def test_s_cli_two_steps(self):
        layer,root=self.box('LC');ref=self.inp(layer,'a.yaml',{'rows':[{'text':'架空の質問','hypothesis_ids':['H1']}]})
        cmd=[sys.executable,str(METHOD/'package.py'),'op','--layer',str(layer),'--name','question.add','--input',ref]
        out=json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True).stdout);self.assertFalse(out['applied']);self.assertEqual(self.sheet(root),{'questions':[]})
        out=json.loads(subprocess.run(cmd+['--apply'],capture_output=True,text=True,check=True).stdout);self.assertTrue(out['applied']);self.assertEqual(out['changed_ids'],['Q1'])
        out=json.loads(subprocess.run(cmd[:6]+['question.coverage'],capture_output=True,text=True,check=True).stdout);self.assertEqual(out['undecided_questions'],['Q1'])
        bad=subprocess.run(cmd[:6]+['question.remove'],capture_output=True,text=True);self.assertEqual(bad.returncode,1);self.assertIn('unknown op',bad.stdout)

    def test_t_ops_are_registered(self):
        self.assertTrue({'question.material','question.coverage'}<=ops.READS);self.assertTrue({'question.add','question.update','question.decide','question.skip'}<=ops.WRITES)
        self.assertEqual({n for n in ops.STOP_IN_SAVED if n.startswith('question.')},{'question.add','question.update'})
        self.assertFalse({n for n in ops.LIGHT_OPS if n.startswith('question.')})
        cat=package.load(METHOD.parent/'ai-plc/references/addon-catalog.yaml');by={a['addon_id']:a for a in cat['addons']}
        entry=[o for o in by['aipm']['operations'] if o['name']=='pm-question'];self.assertEqual(len(entry),1);self.assertTrue(entry[0]['writes'])
        self.assertTrue((METHOD.parent/entry[0]['entry'].split('.claude/skills/',1)[1]).is_file())
        self.assertTrue(any(q.is_file() for q in (METHOD.parents[1]/'commands/pm-question.md',METHOD.parents[2]/'claude/commands/pm-question.md')))   # installed, or the repository of ai-plc
        self.assertFalse([o for o in by['aipm-light']['operations'] if o['name']=='pm-question'])

class Saved(tre.Base):
    """A saved box that carries versions: add / update stop, decide writes the decision fields only, skip and the reads stay."""
    def saved(self,name):
        layer,root=self.box(name,saved=False)
        tre.write_yaml(root/'questions.yaml',{'questions':[v7.q(1,hypothesis_ids=['H1']),v7.q(2,hypothesis_ids=['H2'])]})
        res=package.archive_course(layer);self.assertTrue(res['pass'],res['errors']);return layer,root
    def receipt(self,layer,row,quote,decision='decide_question_row'):
        return {'kind':'user_reported','actor':'actual_user','decision':decision,'quote':quote,'received_at':'2026-11-28T10:00:00+09:00','scope_ids':[package.load(layer/'intent.yaml')['scope_id']],'rows':[row]}
    def test_u_saved_box(self):
        layer,root=self.saved('sq');raw=(root/'questions.yaml').read_bytes()
        for name,data in (('question.add',{'rows':[{'text':'架空の質問'}]}),('question.update',{'id':'Q1','why':'理由'})):
            tre.write_yaml(layer/'Context/x.yaml',data);r=ops.run(layer,name,'Context/x.yaml',apply=True)
            self.assertEqual((r['route'],r['pass']),('held',False));self.assertIn('question.decide',r['reason']);self.assertEqual((root/'questions.yaml').read_bytes(),raw)
        self.assertEqual(ops.run(layer,'question.coverage')['undecided_questions'],['Q1','Q2']);self.assertEqual(len(ops.run(layer,'question.material')['undecided']),2)
        d={'id':'Q1','keep':'keep','owner_reason':'最初に聞きたい','receipt':self.receipt(layer,'Q1','Q1 は最初に聞きたいので残す')}
        tre.write_yaml(layer/'Context/d.yaml',dict(d,text='直した質問'));r=ops.run(layer,'question.decide','Context/d.yaml',apply=True)
        self.assertEqual((r['route'],r['pass']),('held',False));self.assertIn('判断の欄',r['reason']);self.assertIn('text',r['reason']);self.assertEqual((root/'questions.yaml').read_bytes(),raw)
        tre.write_yaml(layer/'Context/d.yaml',d);r=ops.run(layer,'question.decide','Context/d.yaml',apply=True);self.assertTrue(r['applied'],r)
        row=package.load(root/'questions.yaml')['questions'][0];self.assertEqual((row['keep'],row['owner_reason'],row['decided_on'],row['text']),('keep','最初に聞きたい','2026-11-28','架空の質問 1'))
        tre.write_yaml(layer/'Context/s.yaml',{'hypothesis_id':'H1','note':'聞かなくても分かる','receipt':self.receipt(layer,'H1','H1 は聞かなくても分かるので置かない','skip_hypothesis_question')})
        self.assertTrue(ops.run(layer,'question.skip','Context/s.yaml',apply=True)['applied'])
        r=validate_package.validate(root,phase='final',layer=layer);self.assertEqual([e for e in r['errors'] if e['code'] in ('E_REGISTERS','E_REDIT')],[])
        layer2,root2=self.box('sq2',saved=False);tre.write_yaml(layer2/'Context/x.yaml',{'rows':[{'text':'架空の質問'}]})
        self.assertTrue(ops.run(layer2,'question.add','Context/x.yaml',apply=True)['applied'])   # an unsaved box: as before

if __name__=='__main__':unittest.main()
