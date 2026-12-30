"""Registers contract v7: the question sheet. Synthetic fixtures only (a made-up bakery app)."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_registers as reg
import test_aipm_light as lt
import test_box_root_compat as bc
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import light, questions

V6_SHA256='689d86bd0a892e08ba7bef9b9932d5ee8fd1de3593b92f6fb8371436ab1a333f'   # registers_contract.v6.yaml as frozen (the bytes of the latest contract before v7)

HYP=[{'id':'H1','kind':'validation','claim':'取り置きの電話が仕込みの時間に集中している','status':'unknown'},
     {'id':'H2','kind':'opportunity','claim':'常連客は前日の夜にスマートフォンで頼めるなら使う','status':'unknown'},
     {'id':'H3','kind':'solution','claim':'入力が1日5分以内なら店主は続けて使う','status':'unknown'},
     {'id':'H4','kind':'opportunity','claim':'個人経営のパン屋は市内に50店以上ある','status':'unknown'},
     {'id':'H5','kind':'problem','claim':'廃棄が取り置きの少ない曜日に偏っている','status':'unknown'}]
def q(i,**kw):return dict({'id':'Q'+str(i),'text':'架空の質問 '+str(i),'keep':'undecided'},**kw)
def sample():
    """The same shape as the sample: Q1/Q2/Q6 decided, Q3/Q4 drafts, Q5 unlinked, Q6 dropped; H5 has no question, H4 is skipped."""
    return {'questions':[q(1,keep='keep',hypothesis_ids=['H1'],owner_reason='最初に何を作るか決めるために残す',decided_on='2026-11-28'),
                         q(2,keep='keep',hypothesis_ids=['H2'],owner_reason='聞いてみないと分からない',owner_decision='残す',decided_on='2026-11-28'),
                         q(3,keep='keep',hypothesis_ids=['H3']),q(4,hypothesis_ids=['H1','H3']),q(5),
                         q(6,keep='drop',hypothesis_ids=['H3'],owner_reason='初回の面談では早い',decided_on='2026-11-28')],
            'uncovered_hypotheses':[{'hypothesis_id':'H4','note':'名簿で数えられるので聞かない'}]}

class Questions(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def box(self,name='L',data=None,hyp=HYP):
        layer=self.base/name;root,c=reg.registers_fixture(layer,rows=hyp)
        if data is not None:base.write_yaml(base.reg(root,'questions'),data)
        return layer,root,c
    def run_check(self,layer,root):
        r=validate_package.validate(root,layer=layer)
        mine=lambda rows:[x['message'] for x in rows if 'questions.yaml' in x['path']]
        return r,mine(r['errors']),mine(r['warnings'])
    def pinned(self,version,name):
        real=package.registers_contract_path
        stand=lambda v=None:real(version if v is None else v)
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:return self.box(name)
        finally:package.registers_contract_path=real;light.registers_contract_path=real

    def test_a_latest_has_the_sheet_and_v6_is_frozen(self):
        latest=package.load(METHOD/'registers_contract.yaml')
        self.assertEqual((latest['version'],latest['contract_suffix']),(8,'+registers.8'))
        spec=latest['files']['questions']
        self.assertEqual((spec['list_key'],spec['required'],spec['keep']),('questions',['id','text','keep'],['undecided','keep','drop']))
        v6=package.registers_contract_path(6);self.assertEqual(hashlib.sha256(v6.read_bytes()).hexdigest(),V6_SHA256)
        self.assertEqual(package.load(v6)['version'],6);self.assertNotIn('questions',package.load(v6)['files'])

    def test_b_a_new_box_gets_an_empty_sheet_and_passes(self):
        layer,root,c=self.box()
        self.assertEqual(c['registers_contract_version'],8)
        self.assertEqual(package.load(base.reg(root,'questions')),{'questions':[]})
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors']);self.assertEqual((errs,warns),([],[]))   # an empty sheet reports nothing

    def test_c_a_v6_box_has_no_sheet_and_keeps_passing(self):
        layer,root,c=self.pinned(6,'L6')
        self.assertEqual((c['registers_contract_version'],c['registers_contract_sha256']),(6,V6_SHA256))
        self.assertNotIn('questions',package.registers_contract(c)['files']);self.assertEqual(list(root.rglob('questions.yaml')),[])
        self.assertTrue(validate_package.validate(root,layer=layer)['pass'])

    def test_d_a_light_box_has_no_question_sheet(self):
        layer=lt.Light.layer(self,'LQ');package.init(layer);saved=package.load(layer/'Sheets/format_contract.yaml')
        self.assertEqual(saved['registers_contract_version'],8);self.assertNotIn('questions',saved['files'])
        self.assertFalse((layer/'Sheets/questions.yaml').exists());self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])

    def test_e_the_sample_passes_and_the_cross_check_matches_the_spec(self):
        layer,root,c=self.box(data=sample())
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors']);self.assertEqual(errs,[])
        cov=questions.coverage(HYP,sample())
        self.assertEqual((cov['unlinked_questions'],cov['hypotheses_without_question'],cov['hypotheses_skipped'],cov['conflicts'],cov['undecided_questions']),
                         (['Q5'],['H5'],['H4'],[],['Q3','Q4','Q5']))
        self.assertEqual(cov['questions_by_hypothesis'],{'H1':['Q1','Q4'],'H2':['Q2'],'H3':['Q3','Q4'],'H4':[],'H5':[]})   # the dropped Q6 does not ask H3
        joined=' / '.join(warns)
        self.assertIn('question is linked to no hypothesis',joined);self.assertIn('hypothesis H5 has no question',joined)
        self.assertEqual(sum('no confirmation record' in w for w in warns),3)   # Q1, Q2, Q6: no record in the Layer yet

    def test_f_confirmation_records_silence_the_warning_and_stock_side_never_warns(self):
        layer,root,c=self.box(data=sample())
        base.write_yaml(layer/questions.CONFIRMATIONS,{'confirmations':[{'rows':['Q1']},{'row':'Q2'},{'row':'Q6','kind':'imported'}]})   # rows: a receipt, row: an import record
        r,errs,warns=self.run_check(layer,root);self.assertEqual(sum('no confirmation record' in w for w in warns),0)
        seen=[];spec=package.registers_contract(c)['files']['questions']
        questions.check(spec,lambda rel:root/rel,lambda *a:seen.append(('E',)+a),lambda *a:seen.append(('W',)+a),HYP,None)   # no Layer (a box read from Stock)
        self.assertFalse([s for s in seen if 'no confirmation record' in s[-1]]);self.assertFalse([s for s in seen if s[0]=='E'])

    def test_g_row_errors(self):
        cases={'missing required key: text':{'questions':[{'id':'Q1','keep':'keep'}]},
               'missing required key: keep':{'questions':[{'id':'Q1','text':'x'}]},
               'keep must be one of':{'questions':[q(1,keep='later')]},
               'id must look like Q1':{'questions':[q(1,id='K1')]},
               'duplicate id':{'questions':[q(1),q(1)]},
               'unknown key: answer':{'questions':[q(1,answer='x')]},
               'hypothesis_ids points to unknown hypothesis H9':{'questions':[q(1,hypothesis_ids=['H9'])]},
               'hypothesis_ids must be a list of strings':{'questions':[q(1,hypothesis_ids='H1')]},
               'why must be a string':{'questions':[q(1,why=['x'])]},
               'decided_on must be a real date':{'questions':[q(1,keep='keep',owner_reason='x',decided_on='2026-02-30')]},
               'decided_on needs owner_reason':{'questions':[q(1,keep='keep',decided_on='2026-11-28')]},
               'decided_on needs keep to be keep or drop':{'questions':[q(1,owner_reason='x',decided_on='2026-11-28')]},
               'unknown top-level key: items':{'questions':[],'items':[]},
               'top-level questions must be a list':{'items':[]},
               'each entry takes exactly hypothesis_id and note':{'questions':[],'uncovered_hypotheses':[{'id':'H1','note':'x'}]},
               'hypothesis_id points to unknown hypothesis H9':{'questions':[],'uncovered_hypotheses':[{'hypothesis_id':'H9','note':'x'}]},
               'duplicate hypothesis_id H4':{'questions':[],'uncovered_hypotheses':[{'hypothesis_id':'H4','note':'x'},{'hypothesis_id':'H4','note':'y'}]}}
        layer,root,c=self.box()
        for want,data in cases.items():
            with self.subTest(want=want):
                base.write_yaml(base.reg(root,'questions'),data)
                r,errs,warns=self.run_check(layer,root);self.assertFalse(r['pass']);self.assertTrue(any(want in e for e in errs),errs)
        base.reg(root,'questions').unlink()
        r,errs,warns=self.run_check(layer,root);self.assertFalse(r['pass']);self.assertTrue(any('registers file missing' in e for e in errs),errs)

    def test_h_warnings_do_not_change_pass(self):
        layer,root,c=self.box(data={'questions':[q(1,owner_reason='決めかねている'),q(2,keep='keep',hypothesis_ids=['H4'])],'uncovered_hypotheses':[{'hypothesis_id':'H4','note':'聞かない'}]})
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors']);joined=' / '.join(warns)
        self.assertIn('owner_reason is filled but keep is undecided',joined);self.assertIn('hypothesis H4 is in uncovered_hypotheses but is asked by Q2',joined)
        self.assertEqual(questions.coverage(HYP,package.load(base.reg(root,'questions')))['undecided_questions'],['Q1','Q2'])   # a reason with keep undecided is not a decision

    def test_i_settled_hypotheses_are_not_reported_and_unquoted_dates_pass(self):
        hyp=[dict(HYP[0],status='supported'),dict(HYP[1],status='not_supported'),dict(HYP[2],status='structurally_supported'),HYP[3],HYP[4]]
        cov=questions.coverage(hyp,{'questions':[q(1)]});self.assertEqual(cov['hypotheses_without_question'],['H3','H4','H5'])
        layer,root,c=self.box()
        base.reg(root,'questions').write_text('questions:\n- id: Q1\n  text: 架空の質問\n  keep: drop\n  owner_reason: 外す\n  decided_on: 2026-11-28\n')
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors'])
        base.reg(root,'questions').write_text('questions:\n- id: Q1\n  text: 架空の質問\n  keep: drop\n  owner_reason: 外す\n  decided_on: 2026-11-28T10:00:00\n')
        r,errs,warns=self.run_check(layer,root);self.assertTrue(any('decided_on must be a real date' in e for e in errs),errs)   # a date and time is refused

class QuestionsInFlatLayouts(unittest.TestCase):
    """The sheet in the layouts whose box sits in a repository: sheets_v1 (Sheets/questions.yaml) and box_root_v1."""
    setUp=bc.in_repository
    def tearDown(self):self.temp.cleanup()
    def test_j_sheets_v1_and_box_root_v1_get_the_sheet_and_check_it(self):
        for layout,rel in (('sheets_v1','Sheets/questions.yaml'),('box_root_v1','Documents/aipm_project/registers/questions.yaml')):
            with self.subTest(layout=layout):
                layer=self.base/('L_'+layout);root,c=reg.registers_fixture(layer,rows=HYP,layout=layout)
                self.assertEqual((c['layout'],c['registers_contract_version']),(layout,8))
                self.assertEqual(base.reg(root,'questions'),layer/rel);self.assertEqual(package.load(layer/rel),{'questions':[]})
                self.assertTrue(validate_package.validate(root,layer=layer)['pass'])
                base.write_yaml(layer/rel,sample());self.assertTrue(validate_package.validate(root,layer=layer)['pass'])
                base.write_yaml(layer/rel,{'questions':[q(1,hypothesis_ids=['H9'])]})
                r=validate_package.validate(root,layer=layer);self.assertFalse(r['pass']);self.assertTrue(any('unknown hypothesis H9' in e['message'] for e in r['errors']))

if __name__=='__main__':unittest.main()
