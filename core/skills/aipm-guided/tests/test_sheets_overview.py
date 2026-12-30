"""sheets.overview (pm-sheets): the drift of the eight sheets in one read-only call, on an aipm box with
registers (nested_v1 and sheets_v1), an older box without the MVP sheet, and the light sheets. Synthetic fixtures only;
each test makes its own temporary Layer."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, json, tempfile, unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_registers as reg
import test_sheets_registers as tsr
import test_sheets_refresh as tsf
import test_mvp_ops as tmo
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops, light

SHEETS=['wbs','todo','roadmap','hypotheses','issues','questions','mvps','stakeholders']
SECRET='架空の会議でだけ出た言葉'
real_files=ops._files

def inventory(layer):
    return {str(p.relative_to(layer)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(layer).rglob('*')) if p.is_file()}

class Overview(unittest.TestCase):
    LAYOUT='nested_v1'
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def layer(self,name='L'):return tsr.RegistersSheets.layer(self,name,todo=[self.todo_row()],wbs_ms={'W1':'MS1'},roadmap_ids=[])
    def todo_row(self,**over):return tsr.RegistersSheets.todo_row(self,**over)
    def files(self,layer):return ops._files(layer)[2]
    def drift(self,layer):
        """Put one known drift into the issues, questions and MVP sheets (written by the test, not by ops)."""
        f=self.files(layer)
        base.write_yaml(f['issues'],{'charter':{'change_conditions':['c'],'exit_conditions':['e']},
                                     'issues':[{'id':'I1','question':'架空の論点','status':'open','priority':'high','owner':'PM','due':'2026-10-25'}]})
        if 'questions' in f:base.write_yaml(f['questions'],{'questions':[{'id':'Q1','text':'架空の質問','keep':'keep'}]})   # no hypothesis: unlinked
        if 'mvps' in f:base.write_yaml(f['mvps'],{'mvps':[{'id':'MV1','name':'架空の試作','status':'idea'}]})   # no hypothesis: unlinked
    def run_overview(self,layer,data=None):
        ref=None
        if data is not None:base.write_yaml(layer/'Context/ov.yaml',data);ref='Context/ov.yaml'
        before=inventory(layer);r=ops.run(layer,'sheets.overview',ref)
        self.assertEqual(before,inventory(layer),'sheets.overview must not change any file of the Layer')
        return r

    def test_all_eight_sheets_in_one_call(self):
        layer=self.layer();self.drift(layer)
        r=self.run_overview(layer,{'today':'2026-12-07'})
        self.assertEqual(r['route'],'pm',r);self.assertEqual(list(r['sheets']),SHEETS)
        s=r['sheets']
        self.assertEqual([t['id'] for t in s['wbs']['drift']['tasks_without_wbs']],['T001','T002','T003'])
        self.assertEqual([t['id'] for t in s['todo']['drift']['todo_closable']],['D1'])
        self.assertEqual([(p['wbs_id'],p['milestone_id']) for p in s['roadmap']['drift']['milestone_pairs_out_of_sync']],[('W1','MS1')])
        self.assertEqual(s['issues']['drift']['overdue_open'],[{'id':'I1','due':'2026-10-25'}])
        self.assertEqual(s['questions']['drift']['unlinked_questions'],['Q1'])
        self.assertEqual(s['mvps']['drift']['unlinked_mvps'],['MV1'])
        self.assertIn(s['hypotheses']['state'],('drift','in_sync'));self.assertIn('by_status',s['hypotheses']['counts'])
        self.assertEqual(s['stakeholders']['state'],'in_sync');self.assertNotIn('rows',json.dumps(s['stakeholders']['drift']))
        for k in ('wbs','todo','roadmap','issues','questions','mvps'):self.assertEqual(s[k]['state'],'drift',k);self.assertIn('/pm-',s[k]['next'])
        self.assertFalse(r['in_sync']);self.assertEqual(r['held'],[]);self.assertEqual(r['none'],[])
        self.assertTrue({'wbs','todo','roadmap','issues','questions','mvps'}<=set(r['drifted']))

    def test_results_are_the_read_ops_put_side_by_side(self):
        layer=self.layer();self.drift(layer)
        r=self.run_overview(layer,{'today':'2026-12-07'})['sheets']
        st=ops.run(layer,'sheets.status');qc=ops.run(layer,'question.coverage');mc=ops.run(layer,'mvp.coverage')
        self.assertEqual(r['wbs']['drift']['completed_without_evidence'] if 'completed_without_evidence' in r['wbs']['drift'] else [],st['completed_without_evidence'])
        self.assertEqual(r['questions']['drift'].get('undecided_questions',[]),qc['undecided_questions'])
        self.assertEqual(r['mvps']['drift'].get('hypotheses_without_mvp',[]),mc['hypotheses_without_mvp'])
        self.assertEqual(r['hypotheses']['drift'].get('unchecked',[]),mc['hypotheses_unchecked'])

    def test_meetings_are_listed_by_path_and_date_only(self):
        layer=self.layer();(layer/'Documents/meetings').mkdir(parents=True)
        (layer/'Documents/meetings/2099-01-01_synthetic.md').write_text(SECRET)
        (layer/'Documents/meetings/2000-01-01_old.md').write_text(SECRET)
        r=self.run_overview(layer)
        m=r['meetings'];self.assertEqual(m['count'],2)
        self.assertEqual([x['path'] for x in m['after_last_sheet_change']],['Documents/meetings/2099-01-01_synthetic.md'])
        self.assertNotIn(SECRET,json.dumps(r,ensure_ascii=False,default=str))

    def test_a_meeting_on_the_day_of_the_last_sheet_change_counts(self):
        from datetime import date
        layer=self.layer();(layer/'Documents/meetings').mkdir(parents=True)
        (layer/'Documents/meetings'/(date.today().isoformat()+'_today.md')).write_text(SECRET)
        r=self.run_overview(layer)['meetings'];self.assertEqual(len(r['after_last_sheet_change']),1)

    def test_a_bad_today_is_refused(self):
        layer=self.layer()
        with self.assertRaises(ValueError):self.run_overview(layer,{'today':'12/07'})

    def test_no_meetings_folder(self):
        r=self.run_overview(self.layer())
        self.assertEqual(r['meetings']['count'],0)

    def test_sensitive_layer_stops_without_reading(self):
        layer=self.layer()
        with mock.patch.object(ops.backfill_light,'describe',return_value={'privacy':'sensitive','privacy_reason':'synthetic'}):
            r=self.run_overview(layer)
            self.assertEqual(r['route'],'held');self.assertNotIn('sheets',r)
            r=self.run_overview(layer,{'allow_sensitive':True})
            self.assertEqual(r['route'],'pm');self.assertEqual(r['held'],[])   # the read ops it calls get the same permission

    def test_a_failing_read_op_is_held_and_the_rest_go_on(self):
        layer=self.layer();self.drift(layer)
        real=ops.run
        def fake(l,name,inp=None,apply=False):
            if name=='issue.map':raise AttributeError('synthetic failure')   # any error of a read op is held
            return real(l,name,inp,apply)
        with mock.patch.object(ops,'run',side_effect=fake):r=ops.sheets_overview(layer,self.files(layer),{'today':'2026-12-07'})
        self.assertEqual(r['sheets']['issues']['state'],'held');self.assertEqual(r['sheets']['questions']['state'],'drift')

    def test_unknown_input_key_is_refused(self):
        layer=self.layer();base.write_yaml(layer/'Context/ov.yaml',{'write':True})
        with self.assertRaises(ValueError):ops.run(layer,'sheets.overview','Context/ov.yaml')

class OverviewFlat(Overview):
    LAYOUT='sheets_v1'
    def setUp(self):
        import test_box_root_ops as tb
        tb.ops_setup(self)

class OverviewOlder(tmo.Base):
    """A box made with registers contract v7 (no MVP sheet), as in test_mvp_ops.test_p_a_v7_box_has_no_mvp_sheet."""
    def older(self,name):
        real=package.registers_contract_path;stand=lambda v=None:real(7 if v is None else v)
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:layer,root=self.box(name)
        finally:package.registers_contract_path=real;light.registers_contract_path=real
        return layer
    def run_overview(self,layer):
        before=inventory(layer);r=ops.run(layer,'sheets.overview');self.assertEqual(before,inventory(layer));return r

    def test_an_older_box_says_none_for_the_missing_sheet(self):
        layer=self.older('L7');f=ops._files(layer)[2]
        self.assertNotIn('mvps',f)
        base.write_yaml(f['questions'],{'questions':[{'id':'Q1','text':'架空の質問','keep':'keep'}]})
        r=self.run_overview(layer)
        self.assertEqual(r['route'],'pm',r);self.assertEqual(list(r['sheets']),SHEETS)
        self.assertEqual(r['sheets']['mvps']['state'],'none');self.assertIn('mvps',r['none'])
        self.assertEqual(r['sheets']['questions']['drift']['unlinked_questions'],['Q1'])   # the other sheets go on
        self.assertTrue(r['sheets']['hypotheses']['notes'][0].startswith('質問でも試作でも確かめていない仮説は question.coverage から'))

    def test_hypotheses_without_question_or_mvp_sheet_are_not_checked(self):
        layer=self.older('L7n')
        with mock.patch.object(ops,'_files',side_effect=lambda l,beside=True:(lambda c,rc,f:(c,rc,{k:v for k,v in f.items() if k not in ('questions','mvps')}))(*real_files(l,beside))):
            r=ops.sheets_overview(layer,{k:v for k,v in real_files(layer)[2].items() if k not in ('questions','mvps')},{})
        self.assertEqual(r['sheets']['hypotheses']['state'],'not_checked');self.assertFalse(r['in_sync']);self.assertIn('hypotheses',r['not_checked'])

    def test_a_broken_record_beside_is_held_not_a_stop(self):
        layer=self.older('L7b');real=ops._beside
        def broken(l,sheet='stakeholders'):
            if sheet=='mvps':raise ValueError('synthetic broken')
            return real(l,sheet)
        with mock.patch.object(ops,'_beside',side_effect=broken):r=self.run_overview(layer)
        self.assertEqual(r['route'],'pm',r);self.assertEqual(r['sheets']['mvps']['state'],'held');self.assertIn('mvps',r['held'])

class OverviewLight(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def test_light_sheets(self):
        layer=tsf.Refresh.layer(self)
        before=inventory(layer);r=ops.run(layer,'sheets.overview');self.assertEqual(before,inventory(layer))
        self.assertEqual(r['route'],'pm',r);self.assertEqual(list(r['sheets']),SHEETS)
        self.assertEqual(set(r['none']),{'roadmap','hypotheses','issues','questions','mvps'})
        self.assertEqual(r['sheets']['wbs']['state'],'drift');self.assertIn(r['sheets']['todo']['state'],('drift','in_sync'))
        self.assertIn(r['sheets']['stakeholders']['state'],('in_sync','none'))

if __name__=='__main__':unittest.main()
