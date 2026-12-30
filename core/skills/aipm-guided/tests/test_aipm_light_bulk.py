"""Bulk apply of AIPM ライトモード. Synthetic Flow in a temporary folder only; the real Flow is never touched."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib, json, subprocess, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import bulk_light, light

def inventory(root):
    """files with their hash and folders (an emptied folder left behind is a difference too)"""
    return {str(p.relative_to(root)):(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else 'dir') for p in sorted(Path(root).rglob('*'))}

F='Flow/202601/2026-01-05'

class Bulk(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        out=tempfile.TemporaryDirectory();self.addCleanup(out.cleanup);self.out=Path(out.name).resolve()   # run records and reports: outside the Flow, and gone with the test
        (self.root/'Stock/programs/Sample').mkdir(parents=True)
        self.L={}
        def plain(name,status,tasks=None,**extra):
            d=self.root/F/name;(d/'Context').mkdir(parents=True)
            text='scope_id: L-'+name.upper()+'\nstatus: '+status+'\ngoal:\n  description: synthetic  # a comment that must survive\n'
            for k,v in extra.items():text+=k+': '+v+'\n'
            (d/'intent.yaml').write_text(text)
            base.write_yaml(d/'backlog.yaml',{'tasks':tasks or []});self.L[name]=d;return d
        plain('active','active',[{'id':'T1','name':'見積を送る','owner':'本人','status':'pending','due':'2026-11-01'},{'id':'T2','name':'AI の作業','owner':'AI','status':'pending'}])
        plain('done','completed',[{'id':'T1','name':'請求書を出す','owner':'user','status':'in_progress'},{'id':'T2','name':'済み','owner':'本人','status':'completed'}])
        plain('paused','paused')
        plain('cancel','cancelled')
        plain('collide','active');(self.L['collide']/'Documents/aipm_project').mkdir(parents=True)
        plain('used','active');(self.L['used']/'Sheets').mkdir();(self.L['used']/'Sheets/x.md').write_text('x')
        plain('sub','active');sub=self.L['sub']/'sublayers/SG1';(sub/'Context').mkdir(parents=True);(sub/'intent.yaml').write_text('scope_id: L-SUB-SG1\nstatus: active\n');self.L['sg1']=sub
        copy=self.L['active']/'Documents';copy.mkdir();(copy/'intent.yaml').write_text('scope_id: L-COPY\n')   # a copy, not a Layer
        low=self.L['sub']/'documents/sample';low.mkdir(parents=True);(low/'intent.yaml').write_text('scope_id: L-LOWCOPY\n')   # lower-case documents/
        (self.L['paused']/'Context').rmdir()   # a Layer without Context/ (apply makes it; rollback removes it)
        old=self.root/'.ai-plc/projects/L-ACTIVE';old.mkdir(parents=True);(old/'intent.yaml').write_text('scope_id: L-ACTIVE\nstatus: active\n')   # an older .ai-plc copy of a Flow Layer
        j=self.root/F/'json';j.mkdir();(j/'intent.yaml').write_text('{\n  "scope_id": "L-JSON",\n  "status": "active"\n}\n')   # a JSON-style intent cannot take an appended block
        for n in ('dup1','dup2'):
            d=self.root/F/n;d.mkdir();(d/'intent.yaml').write_text('scope_id: L-DUP\nstatus: active\n')   # the same scope_id twice
        aipm=self.root/F/'aipm';aipm.parent.mkdir(parents=True,exist_ok=True);base.fixture(aipm);self.L['aipm']=aipm   # aipm, no registers (nested_v1)
        self.todo=self.root/'todo.md';self.todo.write_text('## 進行中の仕事\n\n- [ ] 案件\n  <!-- layer: '+F+'/active scope: L-ACTIVE -->\n\n## いつでもいい雑務\n\n- [ ] 請求の写しを送る（元: L-DONE）\n')
    def tearDown(self):self.temp.cleanup()
    def rows(self):return {Path(r['layer']).name:r for r in bulk_light.dry_run(self.root,self.todo)}

    def test_dry_run_classifies_and_writes_nothing(self):
        before=inventory(self.root);rows=self.rows();self.assertEqual(before,inventory(self.root))
        got={k:r['action'] for k,r in rows.items()}
        self.assertEqual(got,{'active':'add_light','done':'add_light','paused':'add_light','cancel':'excluded','collide':'stop','used':'stop',
                              'sub':'add_light','SG1':'add_light','aipm':'add_sheets','dup1':'stop','dup2':'stop','json':'stop','L-ACTIVE':'excluded'})
        self.assertNotIn('sample',got)
        old=[r for r in bulk_light.dry_run(self.root,self.todo) if '/.ai-plc/projects/' in r['layer']]
        self.assertEqual([(r['scope_id'],r['action']) for r in old],[('L-ACTIVE','excluded')])   # the Flow Layer goes on, the copy is left
        self.assertNotIn('Documents',got)   # the copy under Documents/ is not a Layer
        self.assertEqual((rows['active']['migrate_when'],rows['done']['migrate_when'],rows['paused']['migrate_when']),('next_inception','at_apply','at_apply'))
        self.assertEqual([t['task'] for t in rows['active']['human_todos']],['T1'])   # AI tasks are not human TODOs
        self.assertEqual([t['task'] for t in rows['done']['human_todos']],['T1'])     # completed ones are not moved
        self.assertEqual(len(rows['done']['todo_md_lines']),1)
        md=bulk_light.report(list(rows.values()),self.root)
        self.assertIn('| 方式なし → AIPM ライトモードを記録して箱を作る | 5 |',md);self.assertIn('L-DONE',md)

    def test_apply_then_rollback(self):
        rec_path=self.out/'record.json'
        before=inventory(self.root)
        with self.assertRaises(ValueError):bulk_light.apply(self.root,rec_path,approved_digest='0'*64,todo_md=self.todo)   # not the approved plan
        self.assertEqual(before,inventory(self.root));self.assertFalse(rec_path.exists())
        digest=bulk_light.plan_digest(bulk_light.dry_run(self.root,self.todo))
        rec=bulk_light.apply(self.root,rec_path,approved_digest=digest,todo_md=self.todo)
        self.assertNotIn('stopped',rec);self.assertEqual(len(rec['layers']),6)
        d=self.L['done']
        self.assertEqual(light.method(d)[0],'aipm-light')
        self.assertIn('# a comment that must survive',(d/'intent.yaml').read_text())   # the intent text is appended, not rewritten
        it=package.intent(d);self.assertEqual(it['mode_init']['state'],'done')
        todo=package.load(d/'Sheets/todo.yaml')['todo'];self.assertEqual([(t['title'],t['owner'],t['status']) for t in todo],[('請求書を出す','user','doing')])
        self.assertEqual(package.load(self.L['active']/'Sheets/todo.yaml'),{'todo':[]})   # active: moved at the next inception
        self.assertEqual(sorted(p.name for p in (self.L['aipm']/'Sheets').iterdir()),['light_sheets.yaml','stakeholders.yaml','todo.yaml','wbs.yaml'])
        for name in ('cancel','collide','used'):self.assertFalse((self.L[name]/'Sheets/format_contract.yaml').exists(),name)
        import validate_package
        self.assertTrue(validate_package.validate(d/'Sheets',layer=d)['pass'])
        self.assertEqual(self.todo.read_text().count('元: L-DONE'),1)   # todo.md is never written
        with self.assertRaises(ValueError):bulk_light.apply(self.root,rec_path,approved_digest=digest)   # one record per run
        plan=bulk_light.rollback(rec_path);self.assertEqual(len(plan['planned']),6)
        done=bulk_light.rollback(rec_path,apply=True);self.assertTrue(done['rolled_back'])
        self.assertEqual(before,inventory(self.root))

    def test_rollback_refuses_after_a_later_change(self):
        rec_path=self.out/'record2.json'
        bulk_light.apply(self.root,rec_path,approved_digest=bulk_light.plan_digest(bulk_light.dry_run(self.root,self.todo)),todo_md=self.todo)
        (self.L['paused']/'Sheets/todo.yaml').write_text('todo:\n- {id: D1, title: 後から足した, status: todo, owner: 本人}\n')
        snap=inventory(self.root)
        r=bulk_light.rollback(rec_path,apply=True)
        self.assertFalse(r['rolled_back']);self.assertTrue(r['problems']);self.assertEqual(snap,inventory(self.root))

    def test_interrupted_run_rolls_back(self):
        """the journal is written before each Layer; a run cut after the first Layer is still rolled back."""
        before=inventory(self.root);rec_path=self.out/'record3.json'
        rows=bulk_light.dry_run(self.root,self.todo);calls=[]
        real=light.init_light
        def cut(layer,**kw):
            calls.append(layer)
            if len(calls)==2:raise KeyboardInterrupt('synthetic interruption')
            return real(layer,**kw)
        light.init_light=cut
        try:
            with self.assertRaises(KeyboardInterrupt):bulk_light.apply(self.root,rec_path,approved_digest=bulk_light.plan_digest(rows),rows=rows)
        finally:light.init_light=real
        rec=json.loads(rec_path.read_text());st=[e['state'] for e in rec['layers']];self.assertEqual(st[-1],'prepared');self.assertTrue(len(st)>=2 and set(st[:-1])=={'done'})
        self.assertTrue(bulk_light.rollback(rec_path,apply=True)['rolled_back'])
        self.assertEqual(before,inventory(self.root))

    def test_failed_layer_leaves_no_partial_files(self):
        """a failure inside init_light removes the planned files it made."""
        before=inventory(self.root);rec_path=self.out/'record4.json'
        rows=[r for r in bulk_light.dry_run(self.root,self.todo) if Path(r['layer']).name=='paused']
        real=light._write_new;n=[]
        def half(path,data):
            n.append(path)
            if len(n)==2:raise OSError('synthetic disk error')
            return real(path,data)
        light._write_new=half
        try:rec=bulk_light.apply(self.root,rec_path,approved_digest=bulk_light.plan_digest(rows),rows=rows)
        finally:light._write_new=real
        self.assertIn('stopped',rec);self.assertEqual(rec['layers'][0]['state'],'undone')
        self.assertEqual(before,inventory(self.root))

    def test_second_run_does_not_overwrite(self):
        """after one apply the aipm Layer is unchanged in the next dry-run; a sheet with rows is never overwritten."""
        rec_path=self.out/'record5.json'
        bulk_light.apply(self.root,rec_path,approved_digest=bulk_light.plan_digest(bulk_light.dry_run(self.root,self.todo)),todo_md=self.todo)
        rows={Path(r['layer']).name:r for r in bulk_light.dry_run(self.root,self.todo)}
        self.assertEqual(rows['aipm']['action'],'unchanged');self.assertEqual(rows['done']['action'],'unchanged')
        self.assertEqual(bulk_light.rollback(rec_path,apply=True)['rolled_back'],True)
        self.assertEqual(bulk_light.rollback(rec_path)['planned'],[])   # the record says it was rolled back

    def test_interrupted_rollback_refuses_later_edits(self):
        """an interrupted entry is undone only when the Layer holds nothing but this run's writes."""
        rec_path=self.out/'record6.json'
        rows=bulk_light.dry_run(self.root,self.todo);real=light.init_light
        def cut(layer,**kw):raise KeyboardInterrupt('synthetic')
        light.init_light=cut
        try:
            with self.assertRaises(KeyboardInterrupt):bulk_light.apply(self.root,rec_path,approved_digest=bulk_light.plan_digest(rows),rows=rows)
        finally:light.init_light=real
        rec=json.loads(rec_path.read_text());e=rec['layers'][-1];layer=Path(e['layer'])
        with open(layer/'intent.yaml','a') as f:f.write('note: 本人が後から足した\n')
        snap=inventory(self.root);r=bulk_light.rollback(rec_path,apply=True)
        self.assertFalse(r['rolled_back']);self.assertEqual(snap,inventory(self.root))

    def test_the_record_holds_no_intent_text_and_only_this_user_reads_it(self):
        rec_path=self.out/'record7.json'
        rec=bulk_light.apply(self.root,rec_path,approved_digest=bulk_light.plan_digest(bulk_light.dry_run(self.root,self.todo)),todo_md=self.todo)
        text=rec_path.read_text();self.assertEqual(rec_path.stat().st_mode&0o777,0o600)
        import base64
        raw=(self.L['done']/'intent.yaml').read_bytes()
        self.assertNotIn(base64.b64encode(raw[:60]).decode()[:60],text);self.assertNotIn('a comment that must survive',text)
        self.assertEqual({k for e in rec['layers'] for k in e['intent']},{'before_size','before_sha256','after_sha256'})

    def test_rollback_cli_answers_without_a_traceback(self):
        out=subprocess.run([sys.executable,str(METHOD/'bulk_light.py'),'rollback','--record',str(self.out/'none.json')],capture_output=True,text=True)
        self.assertEqual((out.returncode,out.stderr),(2,''));self.assertIn('FileNotFoundError',json.loads(out.stdout)['error'])

    def test_cli_needs_apply_flag(self):
        before=inventory(self.root)
        out=subprocess.run([sys.executable,str(METHOD/'bulk_light.py'),'apply','--root',str(self.root)],capture_output=True,text=True)
        self.assertEqual(out.returncode,2);self.assertEqual(before,inventory(self.root))
        rep=self.out/'report.md'
        out=subprocess.run([sys.executable,str(METHOD/'bulk_light.py'),'dry-run','--root',str(self.root),'--todo',str(self.todo),'--report',str(rep)],capture_output=True,text=True)
        self.assertEqual(out.returncode,0,out.stderr);self.assertFalse(json.loads(out.stdout)['writes']);self.assertTrue(rep.is_file())
        self.assertEqual(before,inventory(self.root))

if __name__=='__main__':unittest.main()
