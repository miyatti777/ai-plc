"""The MVP sheet beside the registers of an older box, and taking in a hand-made map of MVPs and hypotheses. Synthetic fixtures only (a made-up bakery app)."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_aipm_light as lt
import test_init_and_reset as ir
import test_registers_v7_questions as v7
import test_registers_v8_mvps as v8
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, mvps, questions, side_sheet

HYP={'hypotheses':v7.HYP}   # H1..H5 of the made-up bakery app
def hand():
    """A hand-made map: MVPs with a state in the maker's own words, a map from the hypothesis side, and the hypotheses not mapped."""
    return {'version':2,'updated':'2026-11-25','owner_memo':'x',
            'mvps':[{'id':'MV1','name':'紙の予約票で手動の受付','state':'できた'},{'id':'P-2 ','name':'前日の夜の受付フォーム','state':'これから','cost':'低い'},{'id':'MV3','name':'予約ページの絵','state':'idea'}],
            'map':[{'hypothesis':'H1','short':'電話の集中','tests':['MV1'],'shows':'電話の件数が減るかが分かる','not_shows':'ほかの店でも同じかは分からない'},
                   {'hypothesis':'H2','short':'前日の夜の依頼','tests':['MV1','P-2'],'shows':'前日の夜の依頼の数が分かる','level':'高'},
                   {'hypothesis':'H3','short':'入力の手間','tests':[]}],
            'not_mapped':[{'hypothesis':'H4','note':'名簿で数えられるので試作では試さない'},{'hypothesis':'H5','note':'まだ考えていない','why':'x'}]}
STATUS_MAP={'できた':'built','これから':'planned'}

class Beside(unittest.TestCase):
    setUp=lt.Light.setUp;tearDown=lt.Light.tearDown;inp=lt.Light.inp
    def old(self,name,version=7):
        real=package.registers_contract_path;stand=lambda v=None:real(version if v is None else v)
        package.registers_contract_path=stand
        try:layer=ir.new_layer(self.base,name);out=package.init(layer)
        finally:package.registers_contract_path=real
        root=Path(out['package']);base.write_yaml(base.reg(root,'hypotheses'),HYP)
        return layer,root
    def errors(self,layer,root):return [e['message'] for e in validate_package.validate(root,phase='prearchive',layer=layer)['errors']]
    def warnings(self,layer,root):return [w['message'] for w in validate_package.validate(root,phase='prearchive',layer=layer)['warnings'] if 'mvps.yaml' in w['path']]
    def spec(self,layer,**kw):return self.inp(layer,'m_import.yaml',kw)
    def receipt(self,layer,row,quote):return {'kind':'user_reported','actor':'actual_user','decision':'skip_hypothesis_mvp','quote':quote,'received_at':'2026-11-28T10:00:00+09:00','scope_ids':[package.load(layer/'intent.yaml')['scope_id']],'rows':[row]}

    def test_a_add_places_two_files_and_changes_nothing_else(self):
        for version in (4,6,7):
            with self.subTest(version=version):
                layer,root=self.old('v'+str(version),version);rel=str(root.relative_to(layer));before=lt.inventory(layer);errs=self.errors(layer,root)
                self.assertEqual(package.build_contract(layer)['registers_contract_version'],version);self.assertIsNone(side_sheet.read(layer,sheet='mvps'))
                held=ops.run(layer,'mvp.coverage');self.assertEqual(held['route'],'held');self.assertIn('add-mvps',held['reason'])
                plan=mvps.add(layer);self.assertEqual((plan['changed'],plan['beside']),(False,True));self.assertEqual(before,lt.inventory(layer))
                self.assertEqual(plan['planned'],[rel+'/registers/mvps.yaml',rel+'/registers/mvps_sheet.yaml'])
                out=mvps.add(layer,apply=True);self.assertTrue(out['changed']);after=lt.inventory(layer)
                self.assertEqual({k:v for k,v in after.items() if k in before},before);self.assertEqual(sorted(set(after)-set(before)),plan['planned'])   # contract, manifest, the other registers: untouched
                self.assertEqual(package.load(root/'registers/mvps.yaml'),{'mvps':[]});self.assertEqual(package.build_contract(layer)['registers_contract_version'],version)
                rec=package.load(root/'registers/mvps_sheet.yaml');self.assertEqual((rec['kind'],rec['registers_contract_version'],rec['file']),('aipm_mvps_sheet',package.load(METHOD/'registers_contract.yaml')['version'],'registers/mvps.yaml'))
                self.assertEqual(self.errors(layer,root),errs)   # the checks the box had before give the same result
                again=mvps.add(layer,apply=True);self.assertFalse(again['changed']);self.assertIn('already beside',again['reason'])
                self.assertIsNone(side_sheet.read(layer));self.assertEqual(side_sheet.read(layer,sheet='questions') is None,True)   # the other kinds are not placed by this

    def test_b_the_seven_ops_and_validate_work_on_the_sheet_beside(self):
        layer,root=self.old('ops');mvps.add(layer,apply=True)
        add=self.inp(layer,'add.yaml',{'rows':[{'name':'紙の予約票で手動の受付','hypothesis_ids':['H1']},{'name':'予約ページの絵'}]})
        self.assertTrue(ops.run(layer,'mvp.add',add)['tried']);r=ops.run(layer,'mvp.add',add,apply=True);self.assertTrue(r['applied'],r)
        self.assertTrue(ops.run(layer,'mvp.update',self.inp(layer,'upd.yaml',{'id':'MV2','summary':'絵だけを見せる'}),apply=True)['applied'])
        self.assertTrue(ops.run(layer,'mvp.move',self.inp(layer,'mov.yaml',{'id':'MV1','status':'built'}),apply=True)['applied'])
        self.assertTrue(ops.run(layer,'mvp.link',self.inp(layer,'lnk.yaml',{'hypothesis_id':'H2','mvp_ids':['MV1','MV2'],'shows':'前日の夜の依頼の数が分かる'}),apply=True)['applied'])
        skip=self.inp(layer,'skip.yaml',{'hypothesis_id':'H4','note':'名簿で数えられる','receipt':self.receipt(layer,'H4','H4 は名簿で数えられるので試作では試さない')})
        r=ops.run(layer,'mvp.skip',skip,apply=True);self.assertTrue(r['applied'],r)
        cov=ops.run(layer,'mvp.coverage')   # a v7 box: the question sheet of its contract is read (empty: H4 has no uncovered entry there)
        self.assertEqual(v8.picked(cov),([],['H3','H5'],['H3','H4','H5'],[],[],'ok'));self.assertEqual(ops.run(layer,'mvp.material')['next_id'],'MV3')
        sheet=package.load(root/'registers/mvps.yaml');self.assertEqual((sheet['mvps'][0]['status'],sheet['mvps'][1]['hypothesis_ids'],sheet['untested_hypotheses'][0]['hypothesis_id']),('built',['H2'],'H4'))
        v=validate_package.validate(root,phase='prearchive',layer=layer);self.assertEqual(v['mvps_beside'],{'file':'registers/mvps.yaml','registers_contract_version':8})
        self.assertFalse([w for w in self.warnings(layer,root) if 'no confirmation record' in w]);self.assertTrue(any('H3 is checked by no MVP and no question' in w for w in self.warnings(layer,root)))
        base.write_yaml(root/'registers/mvps.yaml',{'mvps':[{'id':'MV1','name':'x','status':'idea','hypothesis_ids':['H9']}]})
        self.assertTrue(any('unknown hypothesis H9' in e for e in self.errors(layer,root)))   # validate checks the sheet beside

    def test_c_the_cross_check_reads_a_question_sheet_placed_beside(self):
        layer,root=self.old('v6',6);mvps.add(layer,apply=True);base.write_yaml(root/'registers/mvps.yaml',v8.sample())
        cov=ops.run(layer,'mvp.coverage');self.assertEqual(v8.picked(cov),(['MV3'],['H3','H5'],['H3','H5'],['H4'],[],'none'))   # no question sheet at all
        self.assertTrue(any('H3 is checked by no MVP and no question (the box has no question sheet)' in w for w in self.warnings(layer,root)))
        questions.add(layer,apply=True);base.write_yaml(root/'registers/questions.yaml',v7.sample())
        cov=ops.run(layer,'mvp.coverage');self.assertEqual(v8.picked(cov),(['MV3'],['H3','H5'],['H5'],['H4'],[],'ok'));self.assertEqual(cov['by_hypothesis']['H3']['questions'],['Q3','Q4'])
        w=self.warnings(layer,root);self.assertEqual(sorted(x for x in w if 'checked by no MVP' in x),['hypothesis H5 is checked by no MVP and no question'])   # validate reads it too
        (root/'registers/questions_sheet.yaml').write_text('kind: [\n')   # the record of the question sheet is broken: counted as unreadable
        self.assertEqual(sum('(the question sheet could not be read)' in x for x in self.warnings(layer,root)),3)
        cov=ops.run(layer,'mvp.coverage');self.assertEqual(v8.picked(cov),(['MV3'],['H3','H5'],['H3','H4','H5'],[],[],'unreadable'))   # the ops count it as validate does
        self.assertEqual(ops.run(layer,'mvp.material')['question_sheet'],'unreadable')
        self.assertEqual(mvps.box_question_sheet(None,{},lambda rel:None),('none',None))

    def test_d_import_dry_run_writes_nothing_and_apply_converts(self):
        layer,root=self.old('imp');src=layer/'Context/test_map.yaml';base.write_yaml(src,hand());raw=src.read_bytes()
        with self.assertRaisesRegex(ValueError,'no entry in status_map: これから, できた'):mvps.add(layer,input_rel=self.spec(layer,source='Context/test_map.yaml'))
        i=self.spec(layer,source='Context/test_map.yaml',status_map=STATUS_MAP);before=lt.inventory(layer)
        plan=mvps.add(layer,input_rel=i);self.assertFalse(plan['changed']);self.assertEqual(before,lt.inventory(layer))
        imp=plan['import'];self.assertEqual((imp['form'],imp['mvps'],imp['hypothesis_notes']),('hand_made',3,2))
        self.assertEqual(imp['renumbered'],[{'from':'P-2','to':'MV4'}]);self.assertEqual(imp['source_top'],{'version':2,'updated':'2026-11-25'})
        self.assertEqual((imp['unmapped_row_keys'],imp['unmapped_top_keys']),(['cost','map.level','not_mapped.why'],['owner_memo']))
        self.assertEqual(imp['not_imported_short'],[{'hypothesis_id':'H1','short':'電話の集中'},{'hypothesis_id':'H2','short':'前日の夜の依頼'},{'hypothesis_id':'H3','short':'入力の手間'}])
        self.assertEqual([u['hypothesis_id'] for u in imp['untested_hypotheses']],['H4','H5']);self.assertEqual((imp['confirmation_records'],imp['untested_without_record']),([],['H4','H5']))
        self.assertEqual((imp['coverage']['unlinked_mvps'],imp['coverage']['hypotheses_without_mvp'],imp['coverage']['question_sheet']),(['MV3'],['H3'],'ok'))
        i=self.spec(layer,source='Context/test_map.yaml',status_map=STATUS_MAP,confirmed_untested=['H4'])
        out=mvps.add(layer,input_rel=i,apply=True);self.assertTrue(out['changed']);self.assertEqual(src.read_bytes(),raw)   # the source stays as it was
        sheet=package.load(root/'registers/mvps.yaml')
        self.assertEqual(sheet['mvps'],[{'id':'MV1','name':'紙の予約票で手動の受付','status':'built','hypothesis_ids':['H1','H2']},
                                        {'id':'MV4','name':'前日の夜の受付フォーム','status':'planned','hypothesis_ids':['H2'],'note':'元の番号: P-2'},{'id':'MV3','name':'予約ページの絵','status':'idea'}])
        self.assertEqual(sheet['hypothesis_notes'],[{'hypothesis_id':'H1','shows':'電話の件数が減るかが分かる','not_shows':'ほかの店でも同じかは分からない'},{'hypothesis_id':'H2','shows':'前日の夜の依頼の数が分かる'}])
        self.assertEqual(sheet['untested_hypotheses'],[{'hypothesis_id':'H4','note':'名簿で数えられるので試作では試さない'},{'hypothesis_id':'H5','note':'まだ考えていない'}])
        rec=package.load(root/'registers/mvps_sheet.yaml');self.assertEqual({k:rec['imported_from'][k] for k in ('path','form','version','updated')},{'path':'Context/test_map.yaml','form':'hand_made','version':2,'updated':'2026-11-25'})
        conf=package.load(layer/mvps.CONFIRMATIONS)['confirmations'];self.assertEqual([(x['row'],x['kind'],x['source'],x['source_sha256']) for x in conf],[('H4','imported','Context/test_map.yaml',rec['imported_from']['sha256'])])
        self.assertEqual([w for w in self.warnings(layer,root) if 'no confirmation record' in w],['untested_hypotheses H5 has no confirmation record in '+mvps.CONFIRMATIONS])   # only the one the owner did not confirm
        self.assertEqual([e for e in self.errors(layer,root) if 'mvps' in e],[])
        skip=self.inp(layer,'skip.yaml',{'hypothesis_id':'H5','note':'今回は試作では試さない','receipt':self.receipt(layer,'H5','H5 は今回は試作では試さない')})
        self.assertTrue(ops.run(layer,'mvp.skip',skip,apply=True)['applied']);self.assertFalse([w for w in self.warnings(layer,root) if 'no confirmation record' in w])   # decided later with a receipt
        with self.assertRaisesRegex(ValueError,'already there'):mvps.add(layer,input_rel=i,apply=True)

    def test_e_a_standard_sheet_is_taken_in_as_it_is_and_keeps_its_records(self):
        layer,root=self.old('std');base.write_yaml(layer/'Context/kept_mvps.yaml',v8.sample())
        base.write_yaml(layer/mvps.CONFIRMATIONS,{'confirmations':[{'row':'H4','note':'x','kind':'user_reported','decision':'skip_hypothesis_mvp'}]})   # the receipt survived the rebuild of the box
        i=self.spec(layer,source='Context/kept_mvps.yaml',confirmed_untested=['H4'])
        plan=mvps.add(layer,input_rel=i);self.assertEqual((plan['import']['form'],plan['import']['confirmation_records'],plan['import']['untested_without_record']),('standard',[],[]))
        out=mvps.add(layer,input_rel=i,apply=True);self.assertTrue(out['changed']);self.assertEqual(package.load(root/'registers/mvps.yaml'),v8.sample())
        self.assertEqual(len(package.load(layer/mvps.CONFIRMATIONS)['confirmations']),1)   # no second record for a hypothesis that has one
        self.assertEqual(v8.picked(ops.run(layer,'mvp.coverage'))[:3],(['MV3'],['H3','H5'],['H3','H4','H5']))

    def test_f_refusals_write_nothing(self):
        layer,root=self.old('no')
        def refused(want,mutate=None,**spec):
            d=hand()
            if mutate:mutate(d)
            base.write_yaml(layer/'Context/src.yaml',d);spec.setdefault('source','Context/src.yaml');spec.setdefault('status_map',STATUS_MAP)
            i=self.spec(layer,**spec);snap=lt.inventory(layer)
            with self.subTest(want=want):
                with self.assertRaisesRegex(ValueError,want):mvps.add(layer,input_rel=i,apply=True)
                self.assertEqual(snap,lt.inventory(layer));self.assertFalse(list(root.rglob('mvps*.yaml')))
        refused('map names H9, which is not a hypothesis of this box',lambda d:d['map'][0].update(hypothesis='H9'))
        refused('map names H99, which is not a hypothesis of this box',lambda d:d['map'].append({'hypothesis':'H99','short':'何も入らない行'}))
        refused('unknown hypothesis H8',lambda d:d['not_mapped'][0].update(hypothesis='H8'))
        refused('tests of H1 names MV9, which is not in mvps',lambda d:d['map'][0].update(tests=['MV9']))
        refused('tests of H1 must be a list of MVP ids',lambda d:d['map'][0].update(tests='MV1'))
        refused('map has H1 more than once',lambda d:d['map'].append({'hypothesis':'H1'}))
        refused('every entry of map needs hypothesis',lambda d:d['map'].append({'tests':['MV1']}))
        refused('same id more than once',lambda d:d['mvps'].append({'id':'MV1','name':'x','state':'idea'}))
        refused('state is empty in 1 row',lambda d:d['mvps'][0].pop('state'))
        refused('state must be one value per row',lambda d:d['mvps'][0].update(state=['できた']))
        refused('missing required key: name',lambda d:d['mvps'][0].pop('name'))
        refused('mixes the hand-made form',lambda d:d['mvps'][0].update(status='built'))
        refused('mvps: as a list at the top',lambda d:d.pop('mvps'))
        refused('map must be a list of maps',lambda d:d.update(map={'H1':['MV1']}))
        refused('each entry takes hypothesis_id and note',lambda d:d['not_mapped'][0].pop('note'))
        refused('status_map must map to',status_map={'できた':'done','これから':'planned'})
        refused('confirmed_untested names H1, which the source does not list as untested',confirmed_untested=['H1'])
        refused('the input takes source',confirmed_untested='H4')
        refused('source is not a file',source='Context/none.yaml')
        with self.assertRaisesRegex(ValueError,'unsafe|outside|relative'):mvps.add(layer,input_rel=self.spec(layer,source='../x.yaml'),apply=True)
        base.write_yaml(layer/'Context/src.yaml',hand());i=self.spec(layer,source='Context/src.yaml',status_map=STATUS_MAP)
        for broken,want in (('confirmations: [\n','を読めません'),('confirmations: x\n','の形が違います')):   # the confirmations file is read before anything is written
            with self.subTest(broken=broken):
                (layer/mvps.CONFIRMATIONS).write_text(broken);snap=lt.inventory(layer)
                with self.assertRaisesRegex(ValueError,want):mvps.add(layer,input_rel=i,apply=True)
                self.assertEqual(snap,lt.inventory(layer));self.assertFalse(list(root.rglob('mvps*.yaml')))
        (layer/mvps.CONFIRMATIONS).unlink()
        base.reg(root,'hypotheses').write_text('hypotheses: [');snap=lt.inventory(layer)   # the hypotheses cannot be read: the links are not taken in unchecked
        with self.assertRaisesRegex(ValueError,'仮説のシートを読めない'):mvps.add(layer,input_rel=i,apply=True)
        self.assertEqual(snap,lt.inventory(layer))
        light_layer=lt.Light.layer(self,'light');package.init(light_layer)
        with self.assertRaisesRegex(ValueError,'not an AIPM box with the registers'):mvps.add(light_layer,apply=True)
        self.assertFalse((light_layer/'Sheets/mvps.yaml').exists())
        plain=self.base/'plain';plain.mkdir();base.write_yaml(plain/'intent.yaml',{'scope_id':'L-PLAIN','scope_name':'plain','goal':{'description':'synthetic'}})   # a Layer without AIPM
        with self.assertRaisesRegex(ValueError,'not an AIPM box with the registers'):mvps.add(plain,apply=True)

    def test_g_a_sheet_with_rows_and_no_record_is_not_taken_over(self):
        layer,root=self.old('hand');base.write_yaml(root/'registers/mvps.yaml',v8.sample())   # a hand-made file under the sheet's own name
        i=self.spec(layer,source=str((root/'registers/mvps.yaml').relative_to(layer)));snap=lt.inventory(layer)
        with self.assertRaisesRegex(ValueError,'already there with rows and has no record'):mvps.add(layer,apply=True)
        with self.assertRaisesRegex(ValueError,'source is the MVP sheet of this box itself'):mvps.add(layer,input_rel=i,apply=True)
        self.assertEqual(snap,lt.inventory(layer))

    def test_h_a_v8_box_keeps_its_own_sheet_and_takes_content_only_while_empty(self):
        layer=ir.new_layer(self.base,'v8');root=Path(package.init(layer)['package']);base.write_yaml(base.reg(root,'hypotheses'),HYP)
        out=mvps.add(layer,apply=True);self.assertEqual((out['beside'],out['changed']),(False,False));self.assertIn('already has the MVP sheet',out['reason']);self.assertFalse(list(root.rglob('mvps_sheet.yaml')))
        base.write_yaml(layer/'Context/test_map.yaml',hand());i=self.spec(layer,source='Context/test_map.yaml',status_map=STATUS_MAP,confirmed_untested=['H4','H5']);errs=self.errors(layer,root)
        plan=mvps.add(layer,input_rel=i);self.assertEqual((plan['changed'],plan['import']['confirmation_records']),(False,['H4','H5']));self.assertEqual(package.load(base.reg(root,'mvps')),{'mvps':[]})
        out=mvps.add(layer,input_rel=i,apply=True);self.assertTrue(out['changed']);self.assertEqual(len(package.load(base.reg(root,'mvps'))['mvps']),3)
        self.assertEqual(self.errors(layer,root),errs);self.assertEqual(mvps.confirmed_hypotheses(layer),{'H4','H5'})
        with self.assertRaisesRegex(ValueError,'already has rows'):mvps.add(layer,input_rel=i,apply=True)
        import register_edits
        layer2=ir.new_layer(self.base,'v8s');root2=Path(package.init(layer2)['package']);base.write_yaml(base.reg(root2,'hypotheses'),HYP);base.write_yaml(layer2/'Context/test_map.yaml',hand())
        real=register_edits.saved_versionable;register_edits.saved_versionable=lambda l:True
        try:
            with self.assertRaisesRegex(ValueError,'保存済みの箱の契約にある試作のシートには取り込めない'):mvps.add(layer2,input_rel=self.inp(layer2,'i.yaml',{'source':'Context/test_map.yaml','status_map':STATUS_MAP}),apply=True)
        finally:register_edits.saved_versionable=real
        self.assertEqual(package.load(base.reg(root2,'mvps')),{'mvps':[]})

    def test_i_a_saved_box_takes_writes_on_the_sheet_beside_and_a_broken_record_stops_only_its_own_ops(self):
        import register_edits
        layer,root=self.old('saved');mvps.add(layer,apply=True)
        real=register_edits.saved_versionable;register_edits.saved_versionable=lambda l:True   # as if archived with versions (the sheet beside is not one of the saved registers)
        try:
            self.assertTrue(ops.run(layer,'mvp.add',self.inp(layer,'add.yaml',{'rows':[{'name':'紙の予約票','hypothesis_ids':['H1']}]}),apply=True)['applied'])
            self.assertTrue(ops.run(layer,'mvp.update',self.inp(layer,'upd.yaml',{'id':'MV1','summary':'2週間'}),apply=True)['applied'])
            self.assertTrue(ops.run(layer,'mvp.link',self.inp(layer,'lnk.yaml',{'hypothesis_id':'H2','mvp_ids':['MV1']}),apply=True)['applied'])
            held=ops.run(layer,'question.add',self.inp(layer,'q.yaml',{'rows':[{'text':'架空の質問'}]}),apply=True);self.assertEqual(held['route'],'held')   # the question sheet of the contract is a saved register
        finally:register_edits.saved_versionable=real
        self.assertEqual(package.load(root/'registers/mvps.yaml')['mvps'][0]['hypothesis_ids'],['H1','H2'])
        (root/'registers/mvps_sheet.yaml').write_text('kind: [\n')   # a record that is not YAML any more
        held=ops.run(layer,'mvp.coverage');self.assertEqual(held['route'],'held');self.assertIn('記録が壊れています',held['reason'])
        self.assertEqual(ops.run(layer,'question.coverage')['route'],'pm')   # the other sheet's ops go on
        self.assertTrue(any('mvps_sheet.yaml' in e['path'] for e in validate_package.validate(root,phase='prearchive',layer=layer)['errors']))

    def test_j_the_other_sheets_beside_are_unchanged(self):
        layer,root=self.old('all',4)
        side_sheet.add(layer,apply=True);questions.add(layer,apply=True);mvps.add(layer,apply=True)   # the three kinds can sit beside the same box
        self.assertEqual((root/'registers/stakeholders.yaml').read_text(),'stakeholders: []\n');self.assertEqual(package.load(root/'registers/questions_sheet.yaml')['kind'],'aipm_questions_sheet')
        v=validate_package.validate(root,phase='prearchive',layer=layer);self.assertTrue({'stakeholders_beside','questions_beside','mvps_beside'}<=set(v))
        with self.assertRaisesRegex(ValueError,'unknown sheet'):side_sheet.read(layer,sheet='personas')

    def test_k_cli(self):
        import json, subprocess
        layer,root=self.old('cli');base.write_yaml(layer/'Context/test_map.yaml',hand());i=self.spec(layer,source='Context/test_map.yaml',status_map=STATUS_MAP)
        cmd=[sys.executable,str(METHOD/'package.py'),'add-mvps','--layer',str(layer),'--input',i]
        out=json.loads(subprocess.run(cmd,capture_output=True,text=True,check=True).stdout);self.assertFalse(out['changed']);self.assertEqual(out['import']['mvps'],3);self.assertFalse(list(root.rglob('mvps*.yaml')))
        out=json.loads(subprocess.run(cmd+['--apply'],capture_output=True,text=True,check=True).stdout);self.assertTrue(out['changed']);self.assertTrue((root/'registers/mvps.yaml').is_file())

class Sample(unittest.TestCase):
    def test_the_samples_are_taken_in(self):
        import mvps, questions
        rc=package.load(package.registers_contract_path())['files']
        sheet,rep=mvps.convert(package.load(METHOD/'references/handmade-mvps.example.yaml'),{'できた':'built','これから':'planned'},rc['mvps'])
        self.assertEqual((rep['form'],rep['unmapped_row_keys'],rep['unmapped_top_keys'],[r['hypothesis_ids'] for r in sheet['mvps']]),('hand_made',[],[],[['H1'],['H1']]))
        hyps=[{'id':'H1'},{'id':'H2'}];self.assertEqual(mvps._sheet_problems(rc['mvps'],sheet,hyps),[])
        sheet,rep=questions.convert(package.load(METHOD/'references/handmade-questions.example.yaml'),{'残す':'keep'},rc['questions'])
        self.assertEqual((rep['form'],rep['unmapped_row_keys'],rep['unmapped_top_keys'],sheet['questions'][0]['keep']),('hand_made',[],[],'keep'))
        self.assertEqual(questions._sheet_problems(rc['questions'],sheet,hyps),[])

if __name__=='__main__':unittest.main()
