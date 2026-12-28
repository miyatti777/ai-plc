"""The pm- operations (ops.py) and the ppm-plan reading of the box (ppm-plan/aipm_due_items.py) work on
both layouts. test_ops runs again on box_root_v1 packages (in a synthetic repository so that the archive copies have a
Stock); ppm reads a nested_v1 and a box_root_v1 Layer with the real ops. Synthetic fixtures only."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
from datetime import date
import importlib.util, tempfile, unittest
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import test_integration as base
import test_registers as reg
import test_ops as to
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import ops

def in_repository(case):
    case.temp=tempfile.TemporaryDirectory();case.repo=Path(case.temp.name)
    case.base=case.repo/'Flow/202601/2026-01-05';case.base.mkdir(parents=True);(case.repo/'Stock/programs/Sample').mkdir(parents=True)
def box_root_layer(self,name='L'):
    layer=self.base/name;root,c=reg.registers_fixture(layer,layout=package.BOX_ROOT_LAYOUT);return layer,root

def ops_setup(case):
    """in_repository, and the pm- write mechanics tested on registers_fixture's archived box as before: that box is saved, and
    pm- writes stop on a saved box that can carry versions (tested in test_registers_edit), so
    this stop is switched off here only."""
    in_repository(case)
    import register_edits
    from unittest import mock
    pt=mock.patch.object(register_edits,'saved_versionable',return_value=False);pt.start();case.addCleanup(pt.stop)
class BoxRootOps(to.Ops):
    setUp=ops_setup;layer=box_root_layer;LAYOUT=package.BOX_ROOT_LAYOUT
    def test_cli(self):
        """The CLI runs in another process, where registers_fixture's archived box is a saved box: pm- writes
        stop there, and issue.resolve still goes on to its own checks."""
        import json, subprocess, sys
        layer,root=self.layer();ref=self.inp(layer,'i.yaml',{'question':'CLI の問い'})
        run=lambda *a:json.loads(subprocess.run([sys.executable,'-B',str(package.METHOD/'package.py'),'op','--layer',str(layer),*a],capture_output=True,text=True).stdout)
        self.assertEqual(run('--name','check')['route'],'selected')
        out=run('--name','issue.add','--input',ref,'--apply');self.assertEqual(out['route'],'held');self.assertIn('redit',out['reason'])
        bad=run('--name','issue.resolve','--input',self.inp(layer,'r.yaml',{'id':'I1','answer':'x','evidence_refs':['H1'],'decided_by':'owner'}))
        self.assertFalse(bad['pass']);self.assertIn('judge',bad['error'])

class BoxRootOpsRest(to.OpsRest):
    setUp=in_repository;layer=box_root_layer;LAYOUT=package.BOX_ROOT_LAYOUT

def box_root_registers_setup(case):
    """A synthetic repository, and registers_fixture making box_root_v1 packages while the test runs (wbs-candidate and the
    registers checks on all three layouts: nested_v1 in test_registers, sheets_v1 in test_sheets_layout)."""
    in_repository(case);old=reg.DEFAULT_LAYOUT;reg.DEFAULT_LAYOUT=package.BOX_ROOT_LAYOUT
    case.addCleanup(setattr,reg,'DEFAULT_LAYOUT',old)
class BoxRootRegisters(reg.Registers):setUp=box_root_registers_setup

class FixtureIsBoxRoot(unittest.TestCase):
    setUp=in_repository
    def tearDown(self):self.temp.cleanup()
    def test_fixture_is_a_box_root_package_that_passes_final(self):
        layer,root=box_root_layer(self)
        self.assertEqual(package.load(root/'format_contract.yaml')['layout'],package.BOX_ROOT_LAYOUT)
        self.assertFalse((root/'Flow').exists());self.assertFalse((root/'Stock').exists())
        self.assertTrue(base.validate_package.validate(root,phase='final',layer=layer)['pass'])
        self.assertEqual(ops.check(layer)['route'],'selected')

def load_due_items():
    path=METHOD.parent/'ppm-plan/aipm_due_items.py';spec=importlib.util.spec_from_file_location('_synthetic_due_items',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module

class PpmPlanReadsBothLayouts(unittest.TestCase):
    """ppm-plan: an overdue ToDo and an issue due within 7 days come out of both boxes, read with the real ops."""
    setUp=in_repository
    def tearDown(self):self.temp.cleanup()
    def test_both_layouts_give_the_same_candidates(self):
        due=load_due_items();real=due.pm_ops();self.assertIsNotNone(real)
        layers={}
        for layout in (package.NESTED_LAYOUT,package.BOX_ROOT_LAYOUT,package.SHEETS_LAYOUT):
            layer=self.base/layout;reg.registers_fixture(layer,layout=layout);root=layer/base.pkg_of(layer)
            base.write_yaml(base.reg(root,'todo'),{'todo':[{'id':'D1','title':'遅れ','status':'todo','owner':'PM','due':'2026-10-01'}]})
            base.write_yaml(base.reg(root,'issues'),{'charter':{'change_conditions':['c'],'exit_conditions':['e']},'issues':[{'id':'I1','question':'q','status':'open','priority':'high','owner':'PM','due':'2026-10-27'}]})
            d=package.load(layer/'intent.yaml');d['aipm']['registers']=True;d['status']='active';base.write_yaml(layer/'intent.yaml',d)
            layers[layout]=layer
        before=to.inventory(self.repo)
        rows,unreadable=due.due_items(self.repo,{l.relative_to(self.repo).as_posix():'L-SYN-'+k for k,l in layers.items()},date(2026,10,24),real,lambda root,rel:root/rel)
        self.assertEqual(unreadable,[])
        got={r['layer'].split('/')[-1]:[(c['reason'],[i['id'] for i in c['items']]) for c in r['candidates']] for r in rows}
        want=[('期限を過ぎた ToDo',['D1']),('7日以内が期限の論点',['I1'])]
        self.assertEqual(got,{package.NESTED_LAYOUT:want,package.BOX_ROOT_LAYOUT:want,package.SHEETS_LAYOUT:want})
        self.assertEqual(to.inventory(self.repo),before)   # reading only

if __name__=='__main__':unittest.main()
