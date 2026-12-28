"""Registers contract v5: the stakeholders sheet. Synthetic fixtures only (no real names)."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_aipm_light as lt
import test_init_and_reset as ir
package=base.package;validate_package=base.validate_package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import light

V4_SHA256=hashlib.sha256((METHOD/'registers_contract.v4.yaml').read_bytes()).hexdigest()

def person(**kw):return dict({'id':'S1','name':'架空 太郎','role':'決裁者','status':'active'},**kw)

class Stakeholders(unittest.TestCase):
    setUp=lt.Light.setUp;tearDown=lt.Light.tearDown;layer=lt.Light.layer
    def pinned(self,version,name):
        real=package.registers_contract_path
        stand=lambda v=None:real(version if v is None else v)
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:
            layer=self.layer(name);package.init(layer)
        finally:
            package.registers_contract_path=real;light.registers_contract_path=real
        return layer
    def check(self,layer,rows):
        base.write_yaml(layer/'Sheets/stakeholders.yaml',{'stakeholders':rows})
        r=validate_package.validate(layer/'Sheets',layer=layer)
        return r,[e['message'] for e in r['errors']]

    def test_a_latest_has_the_sheet_and_v4_v5_are_frozen(self):
        latest=package.load(METHOD/'registers_contract.yaml')
        self.assertEqual((latest['version'],latest['contract_suffix']),(8,'+registers.8'));self.assertIn('stakeholders',latest['files'])
        v5=package.load(package.registers_contract_path(5));self.assertEqual((v5['version'],v5['files']['stakeholders']['category'],latest['files']['stakeholders']['category']),(5,['work','private'],['work','private','mixed']))   # v6 adds mixed, v5 stays as it was
        v4=package.load(package.registers_contract_path(4));self.assertEqual(v4['version'],4);self.assertNotIn('stakeholders',v4['files'])

    def test_b_light_init_places_an_empty_sheet(self):
        layer=self.layer('L5');r=package.init(layer)
        self.assertEqual(package.load(layer/'Sheets/stakeholders.yaml'),{'stakeholders':[]})
        saved=package.load(layer/'Sheets/format_contract.yaml')
        self.assertEqual(saved['registers_contract_version'],8);self.assertEqual(saved['files']['stakeholders'],'stakeholders.yaml')
        v=validate_package.validate(layer/'Sheets',layer=layer);self.assertTrue(v['pass'],v)

    def test_c_a_v4_light_box_keeps_passing_without_the_sheet(self):
        layer=self.pinned(4,'L4');saved=package.load(layer/'Sheets/format_contract.yaml')
        self.assertEqual((saved['registers_contract_version'],saved['registers_contract_sha256']),(4,V4_SHA256))
        self.assertEqual(sorted(saved['files']),['todo','wbs']);self.assertFalse((layer/'Sheets/stakeholders.yaml').exists())
        v=validate_package.validate(layer/'Sheets',layer=layer);self.assertTrue(v['pass'],v)
        again=package.init(layer);self.assertFalse(again['created']);self.assertFalse((layer/'Sheets/stakeholders.yaml').exists())

    def test_c2_mixed_is_a_category_from_v6_only(self):
        """a row that holds work and private together is marked mixed (asked when the sheets are collected)."""
        import ops
        layer=self.layer('L6m');package.init(layer)
        r,e=self.check(layer,[person(category='mixed')]);self.assertTrue(r['pass'],e)
        i=layer/'Context/m.yaml';base.write_yaml(i,{'id':'S1','category':'mixed'});base.write_yaml(layer/'Sheets/stakeholders.yaml',{'stakeholders':[person(category='work')]})
        self.assertTrue(ops.run(layer,'stakeholder.update','Context/m.yaml',apply=True)['applied']);self.assertEqual(package.load(layer/'Sheets/stakeholders.yaml')['stakeholders'][0]['category'],'mixed')
        old=self.pinned(5,'L5m');self.assertEqual(package.load(old/'Sheets/format_contract.yaml')['registers_contract_version'],5)   # a box made under v5 keeps v5
        r,e=self.check(old,[person(category='mixed')]);self.assertFalse(r['pass']);self.assertTrue(any('category must be one of work, private' in x for x in e),e)
        r,e=self.check(old,[person(category='work')]);self.assertTrue(r['pass'],e)
    def test_d_row_values(self):
        layer=self.layer('L5v');package.init(layer)
        r,e=self.check(layer,[person(organization='架空商事',category='work',involvement='月次の定例で判断する',interest='費用を抑えたい',influence='high',contact='定例で会う',note='試験用',updated_on='2026-11-29',sources=['Context/a.md'])]);self.assertTrue(r['pass'],e)
        r,e=self.check(layer,[person(),person(id='S2',name='架空 花子',role='窓口',status='inactive')]);self.assertTrue(r['pass'],e)
        for bad,word in ((person(id='P1'),'id must match'),(person(status='gone'),'unknown status'),(person(category='family'),'category must be one of'),
                         (person(influence='max'),'influence must be one of'),(person(updated_on='2026-13-40'),'updated_on'),(person(phone='x'),'unknown key: phone'),
                         (person(sources='Context/a.md'),'sources must be a list'),(person(note=['a']),'note must be a string'),({'id':'S1','name':'架空 太郎','status':'active'},'required key missing: role')):
            r,e=self.check(layer,[bad]);self.assertFalse(r['pass'],bad);self.assertTrue(any(word in x for x in e),(word,e))
        r,e=self.check(layer,[person(),person()]);self.assertFalse(r['pass']);self.assertTrue(any('duplicate id' in x for x in e),e)

    def test_e_missing_sheet_is_an_error_in_a_v5_box(self):
        layer=self.layer('L5m');package.init(layer);(layer/'Sheets/stakeholders.yaml').unlink()
        v=validate_package.validate(layer/'Sheets',layer=layer);self.assertFalse(v['pass'])

    def test_f_aipm_registers_init_writes_the_sheet_and_checks_it(self):
        layer=ir.new_layer(self.base,'full');out=package.init(layer);root=Path(out['package'])
        rc=package.registers_contract(out['contract']);q=root/rc['files']['stakeholders']['path']
        self.assertEqual(package.load(q),{'stakeholders':[]});self.assertIn(rc['files']['stakeholders']['path'],out['registers'])
        base.write_yaml(q,{'stakeholders':[person(category='nowhere')]})
        errs=[e['message'] for e in validate_package.validate(root,phase='prearchive',layer=layer)['errors'] if e['code']=='E_REGISTERS']
        self.assertTrue(any('category must be one of' in x for x in errs),errs)
        base.write_yaml(q,{'stakeholders':[person(category='work')]})
        errs=[e for e in validate_package.validate(root,phase='prearchive',layer=layer)['errors'] if e['code']=='E_REGISTERS'];self.assertEqual(errs,[])

class AddToExisting(Stakeholders):
    """add-stakeholders: an existing light box moves to the latest contract and gets the empty sheet."""
    def old_box(self,version,name,todo=None):
        layer=self.pinned(version,name)
        if todo is not None:base.write_yaml(layer/'Sheets/todo.yaml',{'todo':todo})
        return layer
    def test_g_dry_run_writes_nothing_then_apply_upgrades(self):
        for version in (2,4):
            with self.subTest(version=version):
                layer=self.old_box(version,'A'+str(version),[{'id':'D1','title':'架空の作業','status':'todo','owner':'[unknown]'}])
                before=lt.inventory(layer);times={p:p.stat().st_mtime_ns for p in [layer/'Sheets',*(layer/'Sheets').iterdir()]}
                plan=light.add_stakeholders(layer)
                self.assertEqual((plan['changed'],plan['from_version'],plan['to_version']),(False,version,8))
                self.assertEqual(plan['planned'],['Sheets/format_contract.yaml','Sheets/stakeholders.yaml'])
                self.assertEqual(before,lt.inventory(layer));self.assertEqual(times,{p:p.stat().st_mtime_ns for p in [layer/'Sheets',*(layer/'Sheets').iterdir()]})   # nothing written: the folder time too
                self.assertEqual((plan['pass_before'],plan['pass_after']),(True,True))
                kept={n:(layer/'Sheets'/n).read_bytes() for n in ('todo.yaml','wbs.yaml')}
                out=light.add_stakeholders(layer,apply=True);self.assertTrue(out['changed'])
                self.assertEqual({n:(layer/'Sheets'/n).read_bytes() for n in kept},kept)   # todo and wbs are not touched
                self.assertEqual(package.load(layer/'Sheets/stakeholders.yaml'),{'stakeholders':[]})
                saved=package.load(layer/'Sheets/format_contract.yaml');self.assertEqual(saved['registers_contract_version'],8)
                self.assertEqual(saved,light.expected_record(layer,light.LIGHT_KIND))
                v=validate_package.validate(layer/'Sheets',layer=layer);self.assertTrue(v['pass'],v)
                again=light.add_stakeholders(layer,apply=True);self.assertFalse(again['changed'])
    def test_h_stops_when_a_file_is_in_the_way_or_the_record_differs(self):
        layer=self.old_box(4,'B1');base.write_yaml(layer/'Sheets/stakeholders.yaml',{'stakeholders':[person()]});before=lt.inventory(layer)
        with self.assertRaisesRegex(ValueError,'already there outside the box record'):light.add_stakeholders(layer,apply=True)
        self.assertEqual(before,lt.inventory(layer))
        layer=self.old_box(4,'B2');rec=package.load(layer/'Sheets/format_contract.yaml');rec['scope_id']='L-OTHER';base.write_yaml(layer/'Sheets/format_contract.yaml',rec);before=lt.inventory(layer)
        with self.assertRaisesRegex(ValueError,'record differs'):light.add_stakeholders(layer,apply=True)
        self.assertEqual(before,lt.inventory(layer))
        plain=self.base/'P';plain.mkdir();base.write_yaml(plain/'intent.yaml',{'scope_id':'L-P','goal':{'description':'x'}})
        with self.assertRaisesRegex(ValueError,'no AIPM light sheets'):light.add_stakeholders(plain,apply=True)
    def test_i_stops_and_puts_back_when_the_latest_contract_finds_new_errors(self):
        real=light.check
        def fake(layer_,err,warn=None,**kw):
            r=real(layer_,err,warn,**kw)
            if kw.get('saved') is not None:err('E_REGISTERS','todo.yaml#D1','synthetic new error')
            return r
        layer=self.old_box(4,'C1');before=lt.inventory(layer)
        light.check=fake
        try:
            with self.assertRaisesRegex(ValueError,'new errors under registers contract 8'):light.add_stakeholders(layer,apply=True)
        finally:light.check=real
        self.assertEqual(before,lt.inventory(layer))
    def test_i2_a_real_error_of_the_newer_contract_stops(self):
        """v2 has no knot columns (done_when is an unknown key there); v5 checks its value."""
        row={'id':'D1','title':'架空の作業','status':'todo','owner':'[unknown]'}
        layer=self.old_box(2,'C2',[dict(row,done_when='bogus')]);before=lt.inventory(layer)
        with self.assertRaisesRegex(ValueError,'done_when must be one of'):light.add_stakeholders(layer,apply=True)
        self.assertEqual(before,lt.inventory(layer))
        layer=self.old_box(2,'C3',[dict(row,done_when='owner_action')])   # fails in v2 (unknown key), passes in v5
        out=light.add_stakeholders(layer,apply=True)
        self.assertEqual((out['changed'],out['pass_before'],out['pass_after'],out['errors_resolved']),(True,False,True,1))
    def test_i3_a_box_that_already_fails_is_moved_and_says_so(self):
        layer=self.old_box(4,'C4',[{'id':'D1','title':'架空の作業','status':'nowhere','owner':'[unknown]'}])
        out=light.add_stakeholders(layer,apply=True)
        self.assertEqual((out['changed'],out['pass_before'],out['pass_after'],out['errors_kept']),(True,False,False,1))
    def test_i4_an_empty_sheet_left_by_a_stopped_apply_is_taken_over(self):
        layer=self.old_box(4,'C5');(layer/'Sheets/stakeholders.yaml').write_text('stakeholders: []\n')
        out=light.add_stakeholders(layer,apply=True);self.assertTrue(out['changed'])
        self.assertEqual(package.load(layer/'Sheets/format_contract.yaml')['registers_contract_version'],8)
        self.assertEqual(sorted(p.name for p in (layer/'Sheets').iterdir()),['format_contract.yaml','stakeholders.yaml','todo.yaml','wbs.yaml'])
    def test_i5_stopped_runs_and_a_record_changed_meanwhile(self):
        """A 0-byte sheet is taken over; a left temporary file stops with nothing
        written; a record changed while the box was being checked is never replaced."""
        layer=self.old_box(4,'C6');(layer/'Sheets/stakeholders.yaml').write_bytes(b'')
        self.assertTrue(light.add_stakeholders(layer,apply=True)['changed']);self.assertEqual(package.load(layer/'Sheets/stakeholders.yaml'),{'stakeholders':[]})
        layer=self.old_box(4,'C7');(layer/'Sheets/format_contract.yaml.tmp-add-stakeholders').write_text('x');before=lt.inventory(layer)
        with self.assertRaisesRegex(ValueError,'left from another run'):light.add_stakeholders(layer,apply=True)
        self.assertEqual(before,lt.inventory(layer))
        layer=self.old_box(4,'C8');q=layer/'Sheets/format_contract.yaml';real=light.check
        def meanwhile(layer_,err,warn=None,**kw):
            r=real(layer_,err,warn,**kw)
            if kw.get('saved') is not None:q.write_text(q.read_text()+'# another writer\n')
            return r
        light.check=meanwhile
        try:
            with self.assertRaisesRegex(ValueError,'record changed while this ran'):light.add_stakeholders(layer,apply=True)
        finally:light.check=real
        self.assertTrue(q.read_text().endswith('# another writer\n'));self.assertFalse((layer/'Sheets/stakeholders.yaml').exists())
    def test_i6_a_box_made_under_a_provisional_scope_id(self):
        """The Layer was registered after the box was made: the record still says pending:..., the intent has the number."""
        def box(name,scope):
            layer=self.old_box(4,name);rec=package.load(layer/'Sheets/format_contract.yaml');rec['scope_id']=scope
            base.write_yaml(layer/'Sheets/format_contract.yaml',rec);return layer
        layer=box('P1','pending:2026-01-05-synthetic')
        self.assertFalse(validate_package.validate(layer/'Sheets',layer=layer)['pass'])   # E_LIGHT today
        before=lt.inventory(layer);plan=light.add_stakeholders(layer)
        self.assertEqual(plan['scope_id_updated'],{'from':'pending:2026-01-05-synthetic','to':'L-SYN-LIGHT'});self.assertEqual(before,lt.inventory(layer))
        self.assertEqual((plan['pass_before'],plan['pass_after']),(False,True))
        out=light.add_stakeholders(layer,apply=True);self.assertTrue(out['changed'])
        self.assertEqual(package.load(layer/'Sheets/format_contract.yaml')['scope_id'],'L-SYN-LIGHT')
        self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])
        layer=box('P2','L-SOMETHING-ELSE');before=lt.inventory(layer)   # not provisional: still a stop
        with self.assertRaisesRegex(ValueError,'record differs'):light.add_stakeholders(layer,apply=True)
        self.assertEqual(before,lt.inventory(layer))
        layer=box('P3','pending:x');rec=package.load(layer/'Sheets/format_contract.yaml');rec['light_version']=9;base.write_yaml(layer/'Sheets/format_contract.yaml',rec)
        with self.assertRaisesRegex(ValueError,'record differs'):light.add_stakeholders(layer,apply=True)   # more than the scope_id differs
    def test_j_repairs_a_missing_sheet_of_a_v5_box(self):
        layer=self.layer('R');package.init(layer);(layer/'Sheets/stakeholders.yaml').unlink()
        plan=light.add_stakeholders(layer);self.assertTrue(plan['repair']);self.assertFalse((layer/'Sheets/stakeholders.yaml').exists())
        out=light.add_stakeholders(layer,apply=True);self.assertTrue(out['changed'])
        self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])
    def test_l_sheets_added_to_an_aipm_layer(self):
        """kind aipm_sheets (add-sheets on an aipm Layer without registers): the same upgrade; the aipm package is unchanged."""
        real=package.registers_contract_path;stand=lambda v=None:real(4 if v is None else v)
        layer=self.base/'S';root,c=base.fixture(layer)
        package.registers_contract_path=stand;light.registers_contract_path=stand
        try:light.add_sheets(layer,apply=True)
        finally:package.registers_contract_path=real;light.registers_contract_path=real
        self.assertFalse((layer/'Sheets/stakeholders.yaml').exists());before=lt.inventory(layer)
        plan=light.add_stakeholders(layer);self.assertFalse(plan['changed']);self.assertEqual(before,lt.inventory(layer))
        out=light.add_stakeholders(layer,apply=True);self.assertEqual((out['changed'],out['kind'],out['from_version']),(True,'aipm_sheets',4))
        after=lt.inventory(layer);self.assertEqual(sorted(set(after)-set(before)),['Sheets/stakeholders.yaml'])
        self.assertEqual([k for k in before if before[k]!=after[k]],['Sheets/light_sheets.yaml'])
        v=validate_package.validate(root,layer=layer);self.assertTrue(v['pass'],v['errors'])
    def test_k_cli(self):
        import json,subprocess
        layer=self.old_box(4,'K')
        run=lambda *x:subprocess.run([sys.executable,str(METHOD/'package.py'),'add-stakeholders','--layer',str(layer),*x],capture_output=True,text=True)
        r=run();self.assertEqual(r.returncode,0,r.stderr+r.stdout);self.assertFalse((layer/'Sheets/stakeholders.yaml').exists())
        r=run('--apply');self.assertEqual(r.returncode,0,r.stderr+r.stdout);self.assertTrue((layer/'Sheets/stakeholders.yaml').is_file())
        bad=self.old_box(4,'K2');base.write_yaml(bad/'Sheets/stakeholders.yaml',{'stakeholders':[person()]})
        r=subprocess.run([sys.executable,str(METHOD/'package.py'),'add-stakeholders','--layer',str(bad),'--apply'],capture_output=True,text=True)
        self.assertNotEqual(r.returncode,0);self.assertIn('already there outside the box record',r.stdout+r.stderr)

def hold_today(case,ops):
    """Take today once and make ops.py see the same day for the rest of the test; returns a date class whose today() is that day."""
    from datetime import date as real
    from unittest import mock
    day=real.today()
    class Same(type):   # isinstance(x, ops.date) still takes a real date (a YAML date), as without the patch
        def __instancecheck__(cls,o):return isinstance(o,real)
    class Day(real,metaclass=Same):
        @classmethod
        def today(cls):return day
    p=mock.patch.object(ops,'date',Day);p.start();case.addCleanup(p.stop)
    return Day

class StakeholderOps(unittest.TestCase):
    """stakeholder.list / add / update: rows of the stakeholders sheet through package.py op."""
    setUp=lt.Light.setUp;tearDown=lt.Light.tearDown;layer=lt.Light.layer;inp=lt.Light.inp;pinned=Stakeholders.pinned
    def box(self,name='S'):
        layer=self.layer(name);package.init(layer);return layer
    def rows(self,layer):return package.load(layer/'Sheets/stakeholders.yaml')['stakeholders']

    def test_m_add_tries_first_and_writes_with_apply(self):
        import ops
        date=hold_today(self,ops)   # the day written and the day compared are one day, even over midnight
        layer=self.box();before=lt.inventory(layer)
        i=self.inp(layer,'s.yaml',{'name':' 架空 太郎 ','role':'決裁者','organization':'架空商事','category':'work','influence':'high','sources':['定例会議']})
        mid=lt.inventory(layer)
        t=ops.run(layer,'stakeholder.add',i);self.assertEqual((t['applied'],t['tried'],t['changed_ids'],t['new_problems']),(False,True,['S1'],[]))
        self.assertEqual(mid,lt.inventory(layer));self.assertEqual(self.rows(layer),[])   # the trial leaves the Layer as it was
        r=ops.run(layer,'stakeholder.add',i,apply=True);self.assertEqual((r['applied'],r['changed_ids'],r['file']),(True,['S1'],'Sheets/stakeholders.yaml'))
        self.assertEqual(self.rows(layer),[{'id':'S1','name':'架空 太郎','role':'決裁者','status':'active','organization':'架空商事','category':'work','influence':'high','updated_on':date.today().isoformat(),'sources':['定例会議']}])
        r=ops.run(layer,'stakeholder.add',self.inp(layer,'s2.yaml',{'name':'架空 花子','updated_on':'2026-11-01'}),apply=True)
        self.assertEqual(self.rows(layer)[1],{'id':'S2','name':'架空 花子','role':'[unknown]','status':'active','updated_on':'2026-11-01'})   # nothing is guessed
        v=validate_package.validate(layer/'Sheets',layer=layer);self.assertTrue(v['pass'],v)
        self.assertEqual({k:v for k,v in lt.inventory(layer).items() if k in before and k!='Sheets/stakeholders.yaml'},{k:v for k,v in before.items() if k!='Sheets/stakeholders.yaml'})   # todo / wbs / record untouched

    def test_n_add_refuses_bad_values_and_the_same_person(self):
        import ops
        layer=self.box();ops.run(layer,'stakeholder.add',self.inp(layer,'a.yaml',{'name':'架空 太郎','organization':'架空商事'}),apply=True);kept=lt.inventory(layer)
        for n,(bad,word) in enumerate((({'role':'窓口'},'name is required'),({'name':'x','category':'family'},'category must be one of'),({'name':'x','influence':'max'},'influence must be one of'),
                         ({'name':'x','updated_on':'2026-13-40'},'real date'),({'name':'x','updated_on':'2999-01-01'},'future'),({'name':'x','sources':'会議'},'sources must be a list'),
                         ({'name':'x','note':'a\nb'},'one line'),({'name':'x','phone':'000'},'unknown input key'),({'name':'x','status':'inactive'},'unknown input key'),
                         ({'name':'架空太郎'},'同じ名前'),({'name':'架空 太郎','organization':'架空商事'},'同じ名前'))):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as cm:ops.run(layer,'stakeholder.add',self.inp(layer,'b'+str(n)+'.yaml',bad),apply=True)
                self.assertIn(word,str(cm.exception))
        self.assertEqual(len(self.rows(layer)),1)
        self.assertEqual({k:v for k,v in lt.inventory(layer).items() if k in kept},kept)
        other=ops.run(layer,'stakeholder.add',self.inp(layer,'o.yaml',{'name':'架空 太郎','organization':'別の会社'}),apply=True);self.assertEqual(other['changed_ids'],['S2'])   # another organization: another person
        same=ops.run(layer,'stakeholder.add',self.inp(layer,'p.yaml',{'name':'架空 太郎','organization':'架空商事','allow_same_name':True}),apply=True);self.assertEqual(same['changed_ids'],['S3'])
        self.assertNotIn('allow_same_name',self.rows(layer)[2])

    def test_o_update_sets_clears_and_stamps_the_day(self):
        import ops
        date=hold_today(self,ops)   # the day written and the day compared are one day, even over midnight
        layer=self.box();ops.run(layer,'stakeholder.add',self.inp(layer,'a.yaml',{'name':'架空 太郎','note':'試験用','updated_on':'2026-11-01'}),apply=True)
        t=ops.run(layer,'stakeholder.update',self.inp(layer,'u.yaml',{'id':'S1','role':'窓口','status':'inactive','clear':['note']}));self.assertFalse(t['applied']);self.assertEqual(self.rows(layer)[0]['role'],'[unknown]')
        r=ops.run(layer,'stakeholder.update',self.inp(layer,'u.yaml',{'id':'S1','role':'窓口','status':'inactive','clear':['note']}),apply=True);self.assertTrue(r['applied'])
        self.assertEqual(self.rows(layer),[{'id':'S1','name':'架空 太郎','role':'窓口','status':'inactive','updated_on':date.today().isoformat()}])
        ops.run(layer,'stakeholder.update',self.inp(layer,'d.yaml',{'id':'S1','interest':'費用を抑えたい','updated_on':'2026-11-02'}),apply=True);self.assertEqual(self.rows(layer)[0]['updated_on'],'2026-11-02')
        kept=self.rows(layer)
        for n,(bad,word) in enumerate((({'id':'S9','role':'x'},'not found'),({'id':'S1'},'nothing to change'),({'id':'S1','interest':'費用を抑えたい','updated_on':'2026-11-02'},'already has'),
                         ({'id':'S1','clear':['role']},'clear must be'),({'id':'S1','role':'x','clear':['interest'],'interest':'y'},'both set and cleared'),({'id':'S1','status':'gone'},'status must be one of'))):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as cm:ops.run(layer,'stakeholder.update',self.inp(layer,'x'+str(n)+'.yaml',bad),apply=True)
                self.assertIn(word,str(cm.exception))
        self.assertEqual(self.rows(layer),kept)

    def test_p_list_reads_and_a_box_without_the_sheet_is_held(self):
        import ops
        layer=self.box();self.assertEqual(ops.run(layer,'stakeholder.list')['count'],0)
        ops.run(layer,'stakeholder.add',self.inp(layer,'a.yaml',{'name':'架空 太郎'}),apply=True);ops.run(layer,'stakeholder.add',self.inp(layer,'b.yaml',{'name':'架空 花子'}),apply=True)
        ops.run(layer,'stakeholder.update',self.inp(layer,'u.yaml',{'id':'S2','status':'inactive'}),apply=True);before=lt.inventory(layer)
        out=ops.run(layer,'stakeholder.list');self.assertEqual((out['count'],out['active'],[r['id'] for r in out['rows']]),(2,1,['S1','S2']));self.assertEqual(before,lt.inventory(layer))
        old=self.pinned(4,'OLD');before=lt.inventory(old)
        for name,i in (('stakeholder.list',None),('stakeholder.add',self.inp(old,'a.yaml',{'name':'架空 太郎'}))):
            held=ops.run(old,name,i,apply=True);self.assertEqual((held['route'],held['pass']),('held',False));self.assertIn('add-stakeholders',held['reason'])
        self.assertFalse((old/'Sheets/stakeholders.yaml').exists())
        light.add_stakeholders(old,apply=True);self.assertTrue(ops.run(old,'stakeholder.add',self.inp(old,'a.yaml',{'name':'架空 太郎'}),apply=True)['applied'])   # after the sheet is added the op works

    def test_q_cli(self):
        import json,subprocess
        layer=self.box();i=self.inp(layer,'a.yaml',{'name':'架空 太郎','role':'決裁者'})
        run=lambda *a:subprocess.run([sys.executable,str(METHOD/'package.py'),'op','--layer',str(layer),*a],capture_output=True,text=True)
        t=run('--name','stakeholder.add','--input',i);self.assertEqual(t.returncode,0,t.stderr);self.assertFalse(json.loads(t.stdout)['applied']);self.assertEqual(self.rows(layer),[])
        r=run('--name','stakeholder.add','--input',i,'--apply');self.assertTrue(json.loads(r.stdout)['applied']);self.assertEqual(self.rows(layer)[0]['name'],'架空 太郎')
        l=run('--name','stakeholder.list');self.assertEqual(json.loads(l.stdout)['count'],1)

    def test_s_broken_sheets_and_unchanged_values(self):
        """A broken sheet stops, update keeps the same-person stop, an equal day is no change, a broken row gets no fresh day."""
        import ops
        layer=self.box();q=layer/'Sheets/stakeholders.yaml'
        for text in ('stakeholders:\n','- a\n',''):
            q.write_text(text)
            for name,d in (('stakeholder.add',{'name':'架空 太郎'}),('stakeholder.list',None)):
                with self.subTest(text=text,name=name):
                    with self.assertRaises(ValueError) as cm:ops.run(layer,name,self.inp(layer,'a.yaml',d) if d else None,apply=True)
                    self.assertIn('形が契約と違います',str(cm.exception))
            self.assertEqual(q.read_text(),text)
        q.write_text('stakeholders:\n- {id: S1, name: 架空 太郎, role: 決裁者, status: active, updated_on: 2026-11-01}\n- {id: S2, name: 架空 花子, role: 窓口, status: active, category: family}\n');raw=q.read_bytes()
        for n,(bad,word) in enumerate((({'id':'S2','name':'架空太郎','category':'work'},'同じ名前'),({'id':'S1','updated_on':'2026-11-01'},'already has'),({'id':'S2','role':'担当'},'検査に通っていません'),({'name':'　'},'not blank'))):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as cm:ops.run(layer,'stakeholder.update' if 'id' in bad else 'stakeholder.add',self.inp(layer,'r'+str(n)+'.yaml',bad),apply=True)
                self.assertIn(word,str(cm.exception))
        self.assertEqual(q.read_bytes(),raw)
        self.assertTrue(ops.run(layer,'stakeholder.update',self.inp(layer,'f.yaml',{'id':'S2','role':'担当','category':'work','sources':['会議','会議']}),apply=True)['applied'])   # the broken field fixed in the same input
        self.assertEqual(self.rows(layer)[1]['sources'],['会議'])
        self.assertTrue(ops.run(layer,'stakeholder.update',self.inp(layer,'g.yaml',{'id':'S2','name':'架空 太郎','allow_same_name':True}),apply=True)['applied']);self.assertNotIn('allow_same_name',self.rows(layer)[1])
        v=validate_package.validate(layer/'Sheets',layer=layer);self.assertTrue(v['pass'],v)

    def test_t_list_is_held_in_a_private_layer(self):
        import ops, backfill_light
        layer=self.box();ops.run(layer,'stakeholder.add',self.inp(layer,'a.yaml',{'name':'架空 太郎'}),apply=True);real=backfill_light.describe
        backfill_light.describe=lambda l:{'privacy':'sensitive','privacy_reason':'synthetic'}
        try:
            held=ops.run(layer,'stakeholder.list');self.assertEqual((held['route'],held['pass']),('held',False));self.assertNotIn('rows',held)
            self.assertEqual(ops.run(layer,'stakeholder.list',self.inp(layer,'s.yaml',{'allow_sensitive':True}))['count'],1)
        finally:backfill_light.describe=real

class BesideRegisters(unittest.TestCase):
    """the stakeholders sheet placed beside the registers of an AIPM box bound to an older contract."""
    setUp=lt.Light.setUp;tearDown=lt.Light.tearDown;layer=lt.Light.layer;inp=lt.Light.inp
    def old(self,name,version=4):
        import side_sheet
        real=package.registers_contract_path;stand=lambda v=None:real(version if v is None else v)
        package.registers_contract_path=stand
        try:
            layer=ir.new_layer(self.base,name);out=package.init(layer)
        finally:package.registers_contract_path=real
        return layer,Path(out['package']),side_sheet
    def reg_errors(self,layer,root):return [e['message'] for e in validate_package.validate(root,phase='prearchive',layer=layer)['errors'] if e['code']=='E_REGISTERS']

    def test_u_add_places_two_files_and_changes_nothing_else(self):
        import ops
        layer,root,side=self.old('b4');rel=str(root.relative_to(layer));before=lt.inventory(layer)
        self.assertEqual(package.build_contract(layer)['registers_contract_version'],4);self.assertTrue(side.is_registers_box(layer));self.assertIsNone(side.read(layer))
        held=ops.run(layer,'stakeholder.list');self.assertEqual(held['route'],'held');self.assertIn('add-stakeholders',held['reason'])
        plan=side.add(layer);self.assertEqual((plan['changed'],plan['beside']),(False,True));self.assertEqual(before,lt.inventory(layer))
        self.assertEqual(plan['planned'],[rel+'/registers/stakeholders.yaml',rel+'/registers/stakeholders_sheet.yaml'])
        out=side.add(layer,apply=True);self.assertTrue(out['changed']);after=lt.inventory(layer)
        self.assertEqual({k:v for k,v in after.items() if k in before},before);self.assertEqual(sorted(set(after)-set(before)),plan['planned'])   # contract, manifest, the other registers: untouched
        self.assertEqual(package.load(root/'registers/stakeholders.yaml'),{'stakeholders':[]});self.assertEqual(package.build_contract(layer)['registers_contract_version'],4)
        rec=package.load(root/'registers/stakeholders_sheet.yaml');self.assertEqual((rec['kind'],rec['registers_contract_version'],rec['file']),('aipm_stakeholders_sheet',8,'registers/stakeholders.yaml'))
        self.assertFalse(side.add(layer,apply=True)['changed']);self.assertEqual(self.reg_errors(layer,root),[])
        self.assertTrue(ops.run(layer,'stakeholder.add',self.inp(layer,'a.yaml',{'name':'架空 太郎','role':'決裁者'}),apply=True)['applied'])
        self.assertEqual(ops.run(layer,'stakeholder.list')['count'],1);self.assertEqual(self.reg_errors(layer,root),[])
        self.assertTrue(ops.run(layer,'todo.add',self.inp(layer,'t.yaml',{'title':'架空の作業'}),apply=True)['applied'])   # the other ops go on as before
        base.write_yaml(root/'registers/stakeholders.yaml',{'stakeholders':[person(category='nowhere')]})
        self.assertTrue(any('category must be one of' in x for x in self.reg_errors(layer,root)))   # validate reads the sheet through the record

    def test_v_stops_and_repairs(self):
        import ops
        layer,root,side=self.old('b1',version=1);q=root/'registers/stakeholders.yaml';r=root/'registers/stakeholders_sheet.yaml'
        base.write_yaml(q,{'stakeholders':[person()]});before=lt.inventory(layer)
        with self.assertRaises(ValueError) as cm:side.add(layer,apply=True)
        self.assertIn('no record',str(cm.exception));self.assertEqual(before,lt.inventory(layer))
        q.write_text('stakeholders: []\n');out=side.add(layer,apply=True);self.assertEqual(out['written'],[str(r.relative_to(layer))])   # an empty sheet left behind is taken over
        q.unlink();out=side.add(layer,apply=True);self.assertEqual(out['written'],[str(q.relative_to(layer))])   # the record without its sheet
        rec=package.load(r);rec['registers_contract_sha256']='0'*64;base.write_yaml(r,rec)
        self.assertTrue(any('hash mismatch' in x for x in self.reg_errors(layer,root)))
        with self.assertRaises(ValueError):side.add(layer,apply=True)
        held=ops.run(layer,'stakeholder.list');self.assertEqual((held['route'],held['pass']),('held',False));self.assertIn('記録が壊れています',held['reason'])
        self.assertIn('overdue',ops.run(layer,'todo.overdue'))   # the other ops go on with a broken record
        rec.pop('registers_contract_version');base.write_yaml(r,rec);self.assertTrue(any('must be a number' in x for x in self.reg_errors(layer,root)));rec['registers_contract_version']=6
        z=self.old('b0')[0];zq=Path(package.build_contract(z)['package_root']);(z/zq/'registers/stakeholders.yaml').write_text('');zb=lt.inventory(z)
        for ap in (False,True):
            with self.assertRaises(ValueError) as cm:side.add(z,apply=ap)
            self.assertIn('0 bytes',str(cm.exception))
        self.assertEqual(zb,lt.inventory(z))
        rec['registers_contract_sha256']=package.sha(package.registers_contract_path(6));rec['scope_id']='L-OTHER';base.write_yaml(r,rec)
        self.assertTrue(any('scope_id' in x for x in self.reg_errors(layer,root)))

    def test_w_not_for_a_v5_box_or_a_light_box(self):
        import side_sheet
        layer=ir.new_layer(self.base,'b5');package.init(layer);before=lt.inventory(layer)
        out=side_sheet.add(layer,apply=True);self.assertEqual((out['changed'],out['beside']),(False,False));self.assertEqual(before,lt.inventory(layer));self.assertIsNone(side_sheet.read(layer))
        light_layer=self.layer('LL');package.init(light_layer);self.assertFalse(side_sheet.is_registers_box(light_layer));self.assertIsNone(side_sheet.read(light_layer))
        with self.assertRaises(ValueError):side_sheet.add(light_layer,apply=True)

    def test_x_cli_routes_by_the_kind_of_box(self):
        import json,subprocess
        layer,root,side=self.old('bc')
        run=lambda l,*a:json.loads(subprocess.run([sys.executable,str(METHOD/'package.py'),'add-stakeholders','--layer',str(l),*a],capture_output=True,text=True).stdout)
        self.assertTrue(run(layer)['beside']);self.assertTrue(run(layer,'--apply')['changed']);self.assertTrue((root/'registers/stakeholders_sheet.yaml').is_file())
        light_layer=self.layer('LC');package.init(light_layer);self.assertEqual(run(light_layer,'--apply')['changed'],False)   # a v5 light box: nothing to do, through light.add_stakeholders

if __name__=='__main__':unittest.main()
