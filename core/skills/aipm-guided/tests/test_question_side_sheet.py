"""The question sheet beside the registers of an older box, and taking in a hand-made sheet.
Synthetic fixtures only (a made-up bakery app)."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_aipm_light as lt
import test_init_and_reset as ir
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, questions, side_sheet

HYP={'hypotheses':[{'id':'H1','kind':'opportunity','claim':'取り置きの電話が仕込みの時間に集中している','status':'unknown'},
                   {'id':'H2','kind':'opportunity','claim':'常連客は前日の夜に頼めるなら使う','status':'unknown'},
                   {'id':'H3','kind':'solution','claim':'入力が1日5分以内なら続けて使う','status':'unknown'}]}
def hand():
    """A hand-made sheet: top-level items, ids of another form, hypotheses, keep in the maker's own words."""
    return {'version':1,'updated':'2026-11-20','source':'架空の面談の準備メモ',
            'items':[{'id':'K-1','where':'店主への面談','text':'取り置きの電話は何時ごろ何件来ますか','hypotheses':['H1'],'problems':['P1'],'candidate':['面談A'],
                      'why':'時間帯を確かめる','changes':'集中していれば電話を減らす価値から始める','keep':'残す','owner_reason':'最初に何を作るか決めるために要る','owner_decision':'残す'},
                     {'id':'Q7','where':'店主への面談','text':'入力に1日何分まで使えますか','hypotheses':['H3'],'why':'手間の上限を知る','changes':'短ければ入力を減らす','keep':'検討中','owner_reason':'','memo':'あとで見る'},
                     {'id':'K-2','text':'月いくらまで払えますか','hypotheses':['H3'],'keep':'外す','owner_reason':'初回の面談では早い'}],
            'uncovered_hypotheses':[{'id':'H2','note':'利用の記録で確かめるので聞かない'}],'extra_top':'x'}
KEEP_MAP={'残す':'keep','外す':'drop','検討中':'undecided'}

class Beside(unittest.TestCase):
    setUp=lt.Light.setUp;tearDown=lt.Light.tearDown;inp=lt.Light.inp
    def old(self,name,version=6):
        real=package.registers_contract_path;stand=lambda v=None:real(version if v is None else v)
        package.registers_contract_path=stand
        try:layer=ir.new_layer(self.base,name);out=package.init(layer)
        finally:package.registers_contract_path=real
        root=Path(out['package']);base.write_yaml(base.reg(root,'hypotheses'),HYP)
        return layer,root
    def errors(self,layer,root):return [e['message'] for e in validate_package.validate(root,phase='prearchive',layer=layer)['errors']]
    def spec(self,layer,**kw):return self.inp(layer,'q_import.yaml',kw)

    def test_a_add_places_two_files_and_changes_nothing_else(self):
        for version in (4,6):
            with self.subTest(version=version):
                layer,root=self.old('v'+str(version),version);rel=str(root.relative_to(layer));before=lt.inventory(layer);errs=self.errors(layer,root)
                self.assertEqual(package.build_contract(layer)['registers_contract_version'],version);self.assertIsNone(side_sheet.read(layer,sheet='questions'))
                held=ops.run(layer,'question.coverage');self.assertEqual(held['route'],'held');self.assertIn('add-questions',held['reason'])
                plan=questions.add(layer);self.assertEqual((plan['changed'],plan['beside']),(False,True));self.assertEqual(before,lt.inventory(layer))
                self.assertEqual(plan['planned'],[rel+'/registers/questions.yaml',rel+'/registers/questions_sheet.yaml'])
                out=questions.add(layer,apply=True);self.assertTrue(out['changed']);after=lt.inventory(layer)
                self.assertEqual({k:v for k,v in after.items() if k in before},before);self.assertEqual(sorted(set(after)-set(before)),plan['planned'])   # contract, manifest, the other registers: untouched
                self.assertEqual(package.load(root/'registers/questions.yaml'),{'questions':[]});self.assertEqual(package.build_contract(layer)['registers_contract_version'],version)
                rec=package.load(root/'registers/questions_sheet.yaml');self.assertEqual((rec['kind'],rec['registers_contract_version'],rec['file']),('aipm_questions_sheet',package.load(METHOD/'registers_contract.yaml')['version'],'registers/questions.yaml'))
                self.assertEqual(self.errors(layer,root),errs)   # the checks the box had before give the same result
                again=questions.add(layer,apply=True);self.assertFalse(again['changed']);self.assertIn('already beside',again['reason'])
                self.assertIsNone(side_sheet.read(layer))   # the stakeholders sheet is another kind: not placed by this

    def test_b_the_six_ops_and_validate_work_on_the_sheet_beside(self):
        layer,root=self.old('ops');questions.add(layer,apply=True)
        add=self.inp(layer,'add.yaml',{'rows':[{'text':'取り置きの電話は何時ごろ来ますか','hypothesis_ids':['H1'],'why':'時間帯を確かめる'},{'text':'お店を始めたきっかけは'}]})
        self.assertTrue(ops.run(layer,'question.add',add)['tried']);r=ops.run(layer,'question.add',add,apply=True);self.assertTrue(r['applied'],r)
        upd=self.inp(layer,'upd.yaml',{'id':'Q2','hypothesis_ids':['H2']});self.assertTrue(ops.run(layer,'question.update',upd,apply=True)['applied'])
        scope=package.load(layer/'intent.yaml')['scope_id']
        receipt=lambda decision,rows,quote:{'kind':'user_reported','actor':'actual_user','decision':decision,'quote':quote,'received_at':'2026-11-28T10:00:00+09:00','scope_ids':[scope],'rows':rows}
        dec=self.inp(layer,'dec.yaml',{'id':'Q1','keep':'keep','owner_reason':'最初に決めたいので残す','receipt':receipt('decide_question_row',['Q1'],'Q1 は最初に決めたいので残す')})
        r=ops.run(layer,'question.decide',dec,apply=True);self.assertTrue(r['applied'],r)
        skip=self.inp(layer,'skip.yaml',{'hypothesis_id':'H3','note':'記録で分かるので聞かない','receipt':receipt('skip_hypothesis_question',['H3'],'H3 は記録で分かるので聞かない')})
        r=ops.run(layer,'question.skip',skip,apply=True);self.assertTrue(r['applied'],r)
        cov=ops.run(layer,'question.coverage');self.assertEqual((cov['unlinked_questions'],cov['hypotheses_without_question'],cov['hypotheses_skipped'],cov['undecided_questions']),([],[],['H3'],['Q2']))
        self.assertEqual(ops.run(layer,'question.material')['route'],'pm')
        sheet=package.load(root/'registers/questions.yaml');self.assertEqual(sheet['questions'][0]['owner_reason'],'最初に決めたいので残す')
        v=validate_package.validate(root,phase='prearchive',layer=layer);self.assertEqual(v['questions_beside']['file'],'registers/questions.yaml')
        base.write_yaml(root/'registers/questions.yaml',{'questions':[{'id':'Q1','text':'x','keep':'keep','hypothesis_ids':['H9']}]})
        self.assertTrue(any('unknown hypothesis H9' in e for e in self.errors(layer,root)))   # validate checks the sheet beside

    def test_c_import_dry_run_writes_nothing_and_apply_converts(self):
        layer,root=self.old('imp');src=layer/'Context/question_map.yaml';base.write_yaml(src,hand());raw=src.read_bytes();before=lt.inventory(layer)
        with self.assertRaisesRegex(ValueError,'no entry in keep_map: 外す, 検討中, 残す'):questions.add(layer,input_rel=self.spec(layer,source='Context/question_map.yaml'))
        i=self.spec(layer,source='Context/question_map.yaml',keep_map=KEEP_MAP);before=lt.inventory(layer)
        plan=questions.add(layer,input_rel=i);self.assertFalse(plan['changed']);self.assertEqual(before,lt.inventory(layer))
        imp=plan['import'];self.assertEqual((imp['form'],imp['questions'],imp['decided']),('hand_made',3,2))
        self.assertEqual(imp['renumbered'],[{'from':'K-1','to':'Q8'},{'from':'K-2','to':'Q9'}]);self.assertEqual(imp['source_top'],{'version':1,'updated':'2026-11-20','source':'架空の面談の準備メモ'});self.assertEqual((imp['unmapped_row_keys'],imp['unmapped_top_keys']),(['memo'],['extra_top']))
        self.assertEqual(imp['confirmation_records'],['Q8','Q9'])
        out=questions.add(layer,input_rel=i,apply=True);self.assertTrue(out['changed']);self.assertEqual(src.read_bytes(),raw)   # the source stays
        sheet=package.load(root/'registers/questions.yaml');rows={r['id']:r for r in sheet['questions']}
        self.assertEqual(rows['Q8'],{'id':'Q8','where':'店主への面談','text':'取り置きの電話は何時ごろ何件来ますか','hypothesis_ids':['H1'],'problems':['P1'],'candidate':['面談A'],'why':'時間帯を確かめる',
                                     'changes':'集中していれば電話を減らす価値から始める','keep':'keep','owner_reason':'最初に何を作るか決めるために要る','owner_decision':'残す','note':'元の番号: K-1'})
        self.assertEqual((rows['Q7']['keep'],'owner_reason' in rows['Q7'],'memo' in rows['Q7']),('undecided',False,False));self.assertEqual(rows['Q9']['keep'],'drop')
        self.assertEqual(sheet['uncovered_hypotheses'],[{'hypothesis_id':'H2','note':'利用の記録で確かめるので聞かない'}])
        rec=package.load(root/'registers/questions_sheet.yaml')['imported_from'];self.assertEqual((rec['path'],rec['form'],rec['version'],rec['updated'],rec['source']),('Context/question_map.yaml','hand_made',1,'2026-11-20','架空の面談の準備メモ'))
        conf=package.load(layer/questions.CONFIRMATIONS)['confirmations'];self.assertEqual([(c['row'],c['kind'],c['source']) for c in conf],[('Q8','imported','Context/question_map.yaml'),('Q9','imported','Context/question_map.yaml')])
        v=validate_package.validate(root,phase='prearchive',layer=layer);self.assertFalse([w for w in v['warnings'] if 'no confirmation record' in w['message']])
        self.assertEqual(ops.run(layer,'question.coverage')['undecided_questions'],['Q7'])
        with self.assertRaisesRegex(ValueError,'already there'):questions.add(layer,input_rel=i,apply=True)   # a second import does not overwrite

    def test_d_a_standard_sheet_is_taken_in_as_it_is_and_keeps_its_receipts(self):
        """Putting a sheet back after the box was rebuilt: every key is copied, and rows with a receipt get no import record."""
        layer,root=self.old('std')
        std={'questions':[{'id':'Q1','text':'架空の質問','keep':'keep','hypothesis_ids':['H1'],'owner_reason':'残す','decided_on':'2026-11-28','note':'補足','sources':['Context/memo.md']},
                          {'id':'Q2','text':'架空の質問2','keep':'drop','owner_reason':'外す','decided_on':'2026-11-28'}],'uncovered_hypotheses':[{'hypothesis_id':'H2','note':'聞かない'}]}
        base.write_yaml(layer/'Context/kept_questions.yaml',std);(layer/'Context/memo.md').write_text('架空のメモ\n')
        base.write_yaml(layer/questions.CONFIRMATIONS,{'confirmations':[{'row':'Q1','decision':'decide_question_row','quote':'残す'}]})
        out=questions.add(layer,input_rel=self.spec(layer,source='Context/kept_questions.yaml'),apply=True);self.assertTrue(out['changed'])
        self.assertEqual((out['import']['form'],out['import']['confirmation_records']),('standard',['Q2']))
        self.assertEqual(package.load(root/'registers/questions.yaml'),std)
        self.assertEqual([c['row'] for c in package.load(layer/questions.CONFIRMATIONS)['confirmations']],['Q1','Q2'])

    def test_e_refusals_write_nothing(self):
        layer,root=self.old('no');before=lt.inventory(layer)
        bad=hand();bad['items'][0]['hypotheses']=['H9'];base.write_yaml(layer/'Context/bad.yaml',bad)
        cases={'unknown hypothesis H9':{'source':'Context/bad.yaml','keep_map':KEEP_MAP},'source is not a file':{'source':'Context/none.yaml'},'keep_map must map to':{'source':'Context/bad.yaml','keep_map':{'残す':'yes','外す':'drop','検討中':'undecided'}}}
        for want,spec in cases.items():
            with self.subTest(want=want):
                i=self.spec(layer,**spec);snap=lt.inventory(layer)
                with self.assertRaisesRegex(ValueError,want):questions.add(layer,input_rel=i,apply=True)
                self.assertEqual(snap,lt.inventory(layer))
        with self.assertRaisesRegex(ValueError,'unsafe|outside|relative'):questions.add(layer,input_rel=self.spec(layer,source='../x.yaml'),apply=True)
        good=hand();base.write_yaml(layer/'Context/good.yaml',good);i=self.spec(layer,source='Context/good.yaml',keep_map=KEEP_MAP)
        for broken,want in (('confirmations: [\n','を読めません'),('confirmations: x\n','の形が違います')):   # the confirmations file is read before anything is written
            with self.subTest(broken=broken):
                (layer/questions.CONFIRMATIONS).write_text(broken);snap=lt.inventory(layer)
                with self.assertRaisesRegex(ValueError,want):questions.add(layer,input_rel=i,apply=True)
                self.assertEqual(snap,lt.inventory(layer));self.assertFalse(list(root.rglob('questions*.yaml')))
        (layer/questions.CONFIRMATIONS).unlink()
        for mutate,want in ((lambda d:d['items'][0].update(keep=['残す']),'keep must be one value'),(lambda d:d['uncovered_hypotheses'][0].update(hypothesis_id='H2'),'both id and hypothesis_id')):
            d=hand();mutate(d);base.write_yaml(layer/'Context/good.yaml',d)
            with self.assertRaisesRegex(ValueError,want):questions.add(layer,input_rel=i,apply=True)
        d=hand();d['items'][0]['keep']='残す ';d['items'].append({'id':'Q7','text':'番号が重なる質問','keep':'外す'});base.write_yaml(layer/'Context/good.yaml',d)
        plan=questions.add(layer,input_rel=self.spec(layer,source='Context/good.yaml',keep_map={'残す ':'keep','外す':'drop','検討中':'undecided'}))   # blanks at the ends do not matter; a repeated id gets the next number
        self.assertEqual(plan['import']['renumbered'],[{'from':'K-1','to':'Q8'},{'from':'K-2','to':'Q9'},{'from':'Q7','to':'Q10'}])
        light_layer=lt.Light.layer(self,'light');package.init(light_layer)
        with self.assertRaisesRegex(ValueError,'not an AIPM box with the registers'):questions.add(light_layer,apply=True)
        self.assertFalse((light_layer/'Sheets/questions.yaml').exists())

    def test_f_a_v7_box_keeps_its_own_sheet_and_takes_content_only_while_empty(self):
        layer=ir.new_layer(self.base,'v7');root=Path(package.init(layer)['package']);base.write_yaml(base.reg(root,'hypotheses'),HYP)
        out=questions.add(layer,apply=True);self.assertEqual((out['beside'],out['changed']),(False,False));self.assertFalse(list(root.rglob('questions_sheet.yaml')))
        base.write_yaml(layer/'Context/question_map.yaml',hand());i=self.spec(layer,source='Context/question_map.yaml',keep_map=KEEP_MAP);errs=self.errors(layer,root)
        out=questions.add(layer,input_rel=i,apply=True);self.assertTrue(out['changed']);self.assertEqual(len(package.load(base.reg(root,'questions'))['questions']),3)
        self.assertEqual(self.errors(layer,root),errs)   # a box just initialised lacks its documents; the import adds no error to that
        with self.assertRaisesRegex(ValueError,'already has rows'):questions.add(layer,input_rel=i,apply=True)

    def test_f2_a_saved_box_still_takes_writes_on_the_sheet_beside_and_a_broken_record_stops_only_its_own_ops(self):
        import register_edits
        layer,root=self.old('saved');questions.add(layer,apply=True);side_sheet.add(layer,apply=True)
        real=register_edits.saved_versionable;register_edits.saved_versionable=lambda l:True   # as if archived with versions (the sheet beside is not one of the saved registers)
        try:
            add=self.inp(layer,'add.yaml',{'rows':[{'text':'取り置きの電話は何時ごろ来ますか','hypothesis_ids':['H1']}]})
            self.assertTrue(ops.run(layer,'question.add',add,apply=True)['applied'])
            self.assertTrue(ops.run(layer,'question.update',self.inp(layer,'upd.yaml',{'id':'Q1','why':'時間帯を確かめる'}),apply=True)['applied'])
            scope=package.load(layer/'intent.yaml')['scope_id']
            dec=self.inp(layer,'dec.yaml',{'id':'Q1','keep':'keep','owner_reason':'残す','text':'取り置きの電話は何時ごろ何件来ますか','receipt':{'kind':'user_reported','actor':'actual_user','decision':'decide_question_row','quote':'Q1 は残す','received_at':'2026-11-28T10:00:00+09:00','scope_ids':[scope],'rows':['Q1']}})
            r=ops.run(layer,'question.decide',dec,apply=True);self.assertTrue(r['applied'],r)   # the text is corrected together with the decision
            self.assertEqual(package.load(root/'registers/questions.yaml')['questions'][0]['text'],'取り置きの電話は何時ごろ何件来ますか')
        finally:register_edits.saved_versionable=real
        (root/'registers/questions_sheet.yaml').write_text('kind: [\n')   # a record that is not YAML any more
        held=ops.run(layer,'question.coverage');self.assertEqual(held['route'],'held');self.assertIn('記録が壊れています',held['reason'])
        self.assertEqual(ops.run(layer,'stakeholder.list')['route'],'pm')   # the other sheet's ops go on

    def test_g_the_stakeholders_sheet_beside_is_unchanged_by_the_generalisation(self):
        layer,root=self.old('both',4)
        out=side_sheet.add(layer,apply=True);self.assertTrue(out['changed']);self.assertEqual((root/'registers/stakeholders.yaml').read_text(),'stakeholders: []\n')
        self.assertEqual(package.load(root/'registers/stakeholders_sheet.yaml')['kind'],'aipm_stakeholders_sheet')
        questions.add(layer,apply=True)   # both kinds can sit beside the same box
        self.assertIsNotNone(side_sheet.read(layer));self.assertIsNotNone(side_sheet.read(layer,sheet='questions'))
        v=validate_package.validate(root,phase='prearchive',layer=layer);self.assertIn('stakeholders_beside',v);self.assertIn('questions_beside',v)
        with self.assertRaisesRegex(ValueError,'unknown sheet'):side_sheet.read(layer,sheet='personas')   # mvps became a kind of its own

if __name__=='__main__':unittest.main()
