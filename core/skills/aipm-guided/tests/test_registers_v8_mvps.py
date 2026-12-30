"""Registers contract v8: the MVP sheet. Synthetic fixtures only (a made-up bakery app)."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_registers as reg
import test_aipm_light as lt
import test_box_root_compat as bc
import test_registers_v7_questions as q7
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import light, mvps, questions

V7_SHA256='34bda7bf47f582b3a3e332213e48f8f76f300635763ed2a50fff0e5658545953'   # registers_contract.v7.yaml as frozen (the bytes of the latest contract before v8)
HYP=q7.HYP   # H1..H5 of the made-up bakery app

def m(i,**kw):return dict({'id':'MV'+str(i),'name':'架空の試作 '+str(i),'status':'idea'},**kw)
def sample():
    """The same shape as the sample: MV1/MV2 test hypotheses, MV3 tests none, MV4 is dropped; H4 is not tested by choice."""
    return {'mvps':[m(1,status='built',order=1,hypothesis_ids=['H1','H2'],summary='紙の予約票で手動の受付',shows='電話が減るか',not_shows='店側の入力の手間'),
                    m(2,status='planned',order=2,hypothesis_ids=['H2']),m(3,order=3),
                    m(4,status='dropped',hypothesis_ids=['H5'],note='初回の範囲から外した')],
            'hypothesis_notes':[{'hypothesis_id':'H1','shows':'電話の件数が減るかが分かる','not_shows':'ほかの店でも同じかは分からない'},{'hypothesis_id':'H2','shows':'前日の夜の依頼の数が分かる'}],
            'untested_hypotheses':[{'hypothesis_id':'H4','note':'名簿で数えられるので試作では試さない'}]}
def picked(cov):return (cov['unlinked_mvps'],cov['hypotheses_without_mvp'],cov['hypotheses_unchecked'],cov['hypotheses_decided_unchecked'],cov['conflicts'],cov['question_sheet'])

class Mvps(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def box(self,name='L',data=None,hyp=HYP,qdata=None):
        layer=self.base/name;root,c=reg.registers_fixture(layer,rows=hyp)
        if data is not None:base.write_yaml(base.reg(root,'mvps'),data)
        if qdata is not None:base.write_yaml(base.reg(root,'questions'),qdata)
        return layer,root,c
    def run_check(self,layer,root):
        r=validate_package.validate(root,layer=layer)
        mine=lambda rows:[x['message'] for x in rows if 'mvps.yaml' in x['path']]
        return r,mine(r['errors']),mine(r['warnings'])
    def pinned(self,version,name):
        real=package.registers_contract_path
        stand=lambda v=None:real(version if v is None else v)
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:return self.box(name)
        finally:package.registers_contract_path=real;light.registers_contract_path=real

    def test_a_latest_is_v8_and_v7_is_frozen(self):
        latest=package.load(METHOD/'registers_contract.yaml')
        self.assertEqual((latest['version'],latest['contract_suffix']),(8,'+registers.8'))
        spec=latest['files']['mvps']
        self.assertEqual((spec['list_key'],spec['required'],spec['status'],spec['id_pattern']),('mvps',['id','name','status'],['idea','planned','building','built','tested','dropped'],r'^MV\d+$'))
        v7=package.registers_contract_path(7);self.assertEqual(hashlib.sha256(v7.read_bytes()).hexdigest(),V7_SHA256)
        old=package.load(v7);self.assertEqual(old['version'],7);self.assertNotIn('mvps',old['files'])
        self.assertEqual({k:v for k,v in latest['files'].items() if k!='mvps'},old['files'])   # every other sheet, the question sheet too, is as it was in v7
        self.assertEqual(hashlib.sha256(package.registers_contract_path(6).read_bytes()).hexdigest(),q7.V6_SHA256)

    def test_b_a_new_box_gets_an_empty_sheet_and_passes(self):
        layer,root,c=self.box()
        self.assertEqual(c['registers_contract_version'],8)
        self.assertEqual(package.load(base.reg(root,'mvps')),{'mvps':[]})
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors']);self.assertEqual((errs,warns),([],[]))   # an empty sheet reports nothing

    def test_c_older_boxes_have_no_sheet_and_keep_passing(self):
        for version,digest in ((7,V7_SHA256),(6,q7.V6_SHA256)):
            with self.subTest(version=version):
                layer,root,c=self.pinned(version,'L'+str(version))
                self.assertEqual((c['registers_contract_version'],c['registers_contract_sha256']),(version,digest))
                self.assertNotIn('mvps',package.registers_contract(c)['files']);self.assertEqual(list(root.rglob('mvps.yaml')),[])
                r=validate_package.validate(root,layer=layer);self.assertTrue(r['pass'],r['errors'])
        layer,root,c=self.pinned(7,'L7q');base.write_yaml(base.reg(root,'questions'),q7.sample())   # the question check of a v7 box says what it said before
        r=validate_package.validate(root,layer=layer);self.assertTrue(r['pass'])
        self.assertEqual(sum('no confirmation record' in w['message'] for w in r['warnings']),3);self.assertFalse([w for w in r['warnings'] if 'mvps' in w['path'] or 'MVP' in w['message']])

    def test_d_a_light_box_has_no_mvp_sheet(self):
        layer=lt.Light.layer(self,'LM');package.init(layer);saved=package.load(layer/'Sheets/format_contract.yaml')
        self.assertEqual(saved['registers_contract_version'],8);self.assertNotIn('mvps',saved['files']);self.assertNotIn('questions',saved['files'])
        self.assertFalse((layer/'Sheets/mvps.yaml').exists());self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])

    def test_e_the_sample_passes_and_the_cross_check_matches_the_spec(self):
        layer,root,c=self.box(data=sample(),qdata=q7.sample())
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors']);self.assertEqual(errs,[])
        cov=mvps.coverage(HYP,sample(),q7.sample())
        self.assertEqual(picked(cov),(['MV3'],['H3','H5'],['H5'],['H4'],[],'ok'))   # the dropped MV4 does not test H5; Q3 and Q4 ask H3
        self.assertEqual(cov['by_hypothesis'],{'H1':{'mvps':['MV1'],'questions':['Q1','Q4'],'untested':False},'H2':{'mvps':['MV1','MV2'],'questions':['Q2'],'untested':False},
                                               'H3':{'mvps':[],'questions':['Q3','Q4'],'untested':False},'H4':{'mvps':[],'questions':[],'untested':True},'H5':{'mvps':[],'questions':[],'untested':False}})
        self.assertEqual(cov['hypotheses_per_mvp'],{'MV1':2,'MV2':1,'MV3':0})
        none=mvps.coverage(HYP,sample(),None,'none')   # a box without a question sheet
        self.assertEqual(picked(none),(['MV3'],['H3','H5'],['H3','H5'],['H4'],[],'none'));self.assertTrue(all(v['questions']==[] for v in none['by_hypothesis'].values()))
        broken=mvps.coverage(HYP,sample(),q7.sample(),'unreadable')   # the data is not used: nothing counts as asked or as decided
        self.assertEqual(picked(broken),(['MV3'],['H3','H5'],['H3','H4','H5'],[],[],'unreadable'))
        with self.assertRaises(ValueError):mvps.coverage(HYP,sample(),None,'maybe')
        self.assertEqual(sorted(warns),sorted(['MVP tests no hypothesis','hypothesis H5 is checked by no MVP and no question','untested_hypotheses H4 has no confirmation record in '+mvps.CONFIRMATIONS]))

    def test_f_confirmation_records_and_withdrawals(self):
        layer,root,c=self.box(data=sample(),qdata=q7.sample());count=lambda:sum('no confirmation record' in w for w in self.run_check(layer,root)[2])
        base.write_yaml(layer/mvps.CONFIRMATIONS,{'confirmations':[{'decision':'skip_hypothesis_mvp','rows':['H4']}]});self.assertEqual(count(),0)   # a receipt
        base.write_yaml(layer/mvps.CONFIRMATIONS,{'confirmations':[{'row':'H4','kind':'imported'}]});self.assertEqual(count(),0)   # an import record
        base.write_yaml(layer/mvps.CONFIRMATIONS,{'confirmations':[{'rows':['H4']},{'rows':['H4'],'remove':True}]});self.assertEqual(count(),1)   # the latest record is a withdrawal
        base.write_yaml(layer/mvps.CONFIRMATIONS,{'confirmations':[{'rows':['H4'],'remove':True},{'rows':['H4']}]});self.assertEqual(count(),0)
        (layer/mvps.CONFIRMATIONS).write_text('confirmations: [');self.assertEqual(count(),1)   # a file that cannot be read confirms nothing
        seen=[];spec=package.registers_contract(c)['files']['mvps']
        mvps.check(spec,lambda rel:root/rel,lambda *a:seen.append(('E',)+a),lambda *a:seen.append(('W',)+a),HYP,None,('ok',q7.sample()))   # no Layer (a box read from Stock)
        self.assertFalse([s for s in seen if 'no confirmation record' in s[-1]]);self.assertFalse([s for s in seen if s[0]=='E'])

    def test_g_row_errors(self):
        cases={'missing required key: name':{'mvps':[{'id':'MV1','status':'idea'}]},
               'missing required key: status':{'mvps':[{'id':'MV1','name':'x'}]},
               'status must be one of':{'mvps':[m(1,status='done')]},
               'status must be one of idea':{'mvps':[m(1,status=['idea'])]},
               'id must look like MV1':{'mvps':[m(1,id='M1')]},
               'duplicate id':{'mvps':[m(1),m(1)]},
               'unknown key: result':{'mvps':[m(1,result='x')]},
               'order must be a whole number of 1 or more':{'mvps':[m(1,order=0)]},
               'hypothesis_ids points to unknown hypothesis H9':{'mvps':[m(1,hypothesis_ids=['H9'])]},
               'hypothesis_ids must be a list of strings':{'mvps':[m(1,hypothesis_ids='H1')]},
               'shows must be a string':{'mvps':[m(1,shows=['x'])]},
               'sources must be a non-empty list of path strings':{'mvps':[m(1,sources=[])]},
               'unknown top-level key: map':{'mvps':[],'map':[]},
               'top-level mvps must be a list':{'items':[]},
               'each row must be a map':{'mvps':['MV1']},
               'hypothesis_notes must be a list':{'mvps':[],'hypothesis_notes':{'H1':'x'}},
               'each entry takes hypothesis_id (non-empty strings) and may take shows, not_shows, note':{'mvps':[],'hypothesis_notes':[{'hypothesis_id':'H1','tests':['MV1']}]},
               'each entry takes hypothesis_id and note (non-empty strings) and nothing else':{'mvps':[],'untested_hypotheses':[{'hypothesis_id':'H1'}]},
               'hypothesis_id points to unknown hypothesis H9':{'mvps':[],'untested_hypotheses':[{'hypothesis_id':'H9','note':'x'}]},
               'hypothesis_id points to unknown hypothesis H8':{'mvps':[],'hypothesis_notes':[{'hypothesis_id':'H8'}]},
               'duplicate hypothesis_id H4':{'mvps':[],'untested_hypotheses':[{'hypothesis_id':'H4','note':'x'},{'hypothesis_id':'H4','note':'y'}]},
               'duplicate hypothesis_id H1':{'mvps':[],'hypothesis_notes':[{'hypothesis_id':'H1'},{'hypothesis_id':'H1','note':'y'}]}}
        layer,root,c=self.box()
        for want,data in cases.items():
            with self.subTest(want=want):
                base.write_yaml(base.reg(root,'mvps'),data)
                r,errs,warns=self.run_check(layer,root);self.assertFalse(r['pass']);self.assertTrue(any(want in e for e in errs),errs)
        for text in ('mvps:\n- {id: MV1, name: x, status: idea, order: true}\n','mvps:\n- {id: MV1, name: x, status: idea, order: 1.5}\n','mvps:\n- {id: MV1, name: x, status: idea, order: "2"}\n'):
            with self.subTest(text=text):
                base.reg(root,'mvps').write_text(text);self.assertTrue(any('order must be a whole number' in e for e in self.run_check(layer,root)[1]))   # true is not 1
        base.reg(root,'mvps').write_text('mvps: [');self.assertTrue(any('invalid YAML' in e for e in self.run_check(layer,root)[1]))
        base.reg(root,'mvps').unlink()
        r,errs,warns=self.run_check(layer,root);self.assertFalse(r['pass']);self.assertTrue(any('registers file missing' in e for e in errs),errs)

    def test_h_warnings_do_not_change_pass(self):
        layer,root,c=self.box(data={'mvps':[m(1,hypothesis_ids=['H4']),m(2,status='dropped',hypothesis_ids=['H1'])],'untested_hypotheses':[{'hypothesis_id':'H4','note':'試さない'},{'hypothesis_id':'H1','note':'試さない'}]})
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors']);joined=' / '.join(warns)
        self.assertIn('hypothesis H4 is in untested_hypotheses but is tested by MV1',joined);self.assertNotIn('H1 is in untested_hypotheses but',joined)   # a dropped MVP is no conflict
        self.assertEqual(mvps.coverage(HYP,package.load(base.reg(root,'mvps')),{'questions':[]})['conflicts'],[{'hypothesis_id':'H4','mvps':['MV1']}])

    def test_i_settled_hypotheses_and_a_sheet_without_rows(self):
        hyp=[dict(HYP[0],status='supported'),dict(HYP[1],status='not_supported'),dict(HYP[2],status='structurally_supported'),HYP[3],HYP[4]]
        data={'mvps':[m(1,hypothesis_ids=['H1'])],'untested_hypotheses':[{'hypothesis_id':'H2','note':'x'},{'hypothesis_id':'H1','note':'y'}]}
        cov=mvps.coverage(hyp,data,None,'none')
        self.assertEqual(picked(cov),([],['H3','H4','H5'],['H3','H4','H5'],[],[{'hypothesis_id':'H1','mvps':['MV1']}],'none'))   # H1 / H2 are settled: only the conflict and the table name them
        self.assertEqual((cov['by_hypothesis']['H1'],cov['by_hypothesis']['H2']),({'mvps':['MV1'],'questions':[],'untested':True},{'mvps':[],'questions':[],'untested':True}))
        layer,root,c=self.box(data={'mvps':[],'untested_hypotheses':[{'hypothesis_id':'H4','note':'試さない'}]})   # no row yet: only the missing record is reported
        r,errs,warns=self.run_check(layer,root);self.assertTrue(r['pass'],r['errors']);self.assertEqual(warns,['untested_hypotheses H4 has no confirmation record in '+mvps.CONFIRMATIONS])
        base.write_yaml(base.reg(root,'mvps'),{'mvps':[m(1,status='dropped')]})   # a dropped row alone starts the cross-check
        r,errs,warns=self.run_check(layer,root);self.assertEqual(sum('is checked by no MVP and no question' in w for w in warns),5);self.assertFalse([w for w in warns if 'tests no hypothesis' in w])

    def test_j_the_question_sheet_as_the_check_reads_it(self):
        layer,root,c=self.box(data=sample(),qdata=q7.sample())
        base.reg(root,'questions').write_text('questions: [')   # there but not readable: H4 falls back to "not checked"
        r,errs,warns=self.run_check(layer,root);tail=' (the question sheet could not be read)'
        self.assertEqual(sorted(w for w in warns if 'checked by no MVP' in w),['hypothesis '+h+' is checked by no MVP and no question'+tail for h in ('H3','H4','H5')])
        base.write_yaml(base.reg(root,'questions'),{'items':[]});self.assertEqual(sum(tail in w for w in self.run_check(layer,root)[2]),3)
        base.reg(root,'questions').unlink();self.assertEqual(sum(tail in w for w in self.run_check(layer,root)[2]),3)   # the contract has the sheet, the file is gone
        self.assertEqual(mvps.question_sheet(None),('none',None));self.assertEqual(mvps.question_sheet(base.reg(root,'mvps'))[0],'unreadable')
        base.write_yaml(base.reg(root,'questions'),{'questions':[]})   # an empty question sheet: H4 has no uncovered entry there, so it is not "decided"
        self.assertEqual(sorted(w for w in self.run_check(layer,root)[2] if 'checked by no MVP' in w),['hypothesis '+h+' is checked by no MVP and no question' for h in ('H3','H4','H5')])
        seen=[];spec=package.registers_contract(c)['files']['mvps']
        mvps.check(spec,lambda rel:root/rel,lambda *a:seen.append(a),lambda *a:seen.append(a),HYP,None)   # the default: a box with no question sheet
        self.assertEqual(sorted(s[-1] for s in seen if 'checked by no MVP' in s[-1]),['hypothesis '+h+' is checked by no MVP and no question (the box has no question sheet)' for h in ('H3','H5')])
        seen=[];mvps.check(spec,lambda rel:root/rel,lambda *a:seen.append(a),lambda *a:seen.append(a),None,None)   # hypotheses.yaml could not be read: no reference errors, no hypothesis warnings
        self.assertEqual([s[-1] for s in seen],['MVP tests no hypothesis'])

    def test_k_the_question_sheet_is_not_touched_and_reports_what_it_reported(self):
        layer,root,c=self.box(qdata=q7.sample());before=base.reg(root,'questions').read_bytes()
        was=sorted(w['message'] for w in validate_package.validate(root,layer=layer)['warnings'] if 'questions.yaml' in w['path'])
        base.write_yaml(base.reg(root,'mvps'),sample())
        now=sorted(w['message'] for w in validate_package.validate(root,layer=layer)['warnings'] if 'questions.yaml' in w['path'])
        self.assertEqual(now,was);self.assertEqual(base.reg(root,'questions').read_bytes(),before)
        self.assertEqual(questions.coverage(HYP,q7.sample())['hypotheses_without_question'],['H5'])

class MvpsInFlatLayouts(unittest.TestCase):
    """The sheet in the layouts whose box sits in a repository: sheets_v1 (Sheets/mvps.yaml) and box_root_v1."""
    setUp=bc.in_repository
    def tearDown(self):self.temp.cleanup()
    def test_l_sheets_v1_and_box_root_v1_get_the_sheet_and_check_it(self):
        for layout,rel in (('sheets_v1','Sheets/mvps.yaml'),('box_root_v1','Documents/aipm_project/registers/mvps.yaml')):
            with self.subTest(layout=layout):
                layer=self.base/('L_'+layout);root,c=reg.registers_fixture(layer,rows=HYP,layout=layout)
                self.assertEqual((c['layout'],c['registers_contract_version']),(layout,8))
                self.assertEqual(base.reg(root,'mvps'),layer/rel);self.assertEqual(package.load(layer/rel),{'mvps':[]})
                self.assertTrue(validate_package.validate(root,layer=layer)['pass'])
                base.write_yaml(layer/rel,sample());self.assertTrue(validate_package.validate(root,layer=layer)['pass'])
                base.write_yaml(layer/rel,{'mvps':[m(1,hypothesis_ids=['H9'])]})
                r=validate_package.validate(root,layer=layer);self.assertFalse(r['pass']);self.assertTrue(any('unknown hypothesis H9' in e['message'] for e in r['errors']))

if __name__=='__main__':unittest.main()
