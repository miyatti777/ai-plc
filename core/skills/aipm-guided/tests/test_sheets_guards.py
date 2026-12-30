"""Where the sheet operations stop on their own: the content of a Layer kept to a local LLM, outputs outside the Layer, saved
boxes, boxes that cannot be read, private Layers, and sheets a rewrite would take comments from. Synthetic fixtures only; each
test makes its own temporary Layer."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import json, os, subprocess, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_sheets_state_only as tso
import test_sheets_registers as tsr
import test_sheets_overview as tov
import test_question_ops as tq
package=tso.package;ops=tso.ops;METHOD=tso.base.METHOD;base=tso.base;inventory=tov.inventory
import register_edits

def mark(layer,text='content_handling: local-only\n'):
    q=layer/'intent.yaml';q.write_text(q.read_text()+text)

class Light(unittest.TestCase):
    setUp=tso.StateOnly.setUp;tearDown=tso.StateOnly.tearDown;layer=tso.StateOnly.layer;inp=tso.StateOnly.inp;draft=tso.StateOnly.draft
    files=tso.StateOnly.files;apply=tso.StateOnly.apply;filled=tso.StateOnly.filled;todo=tso.StateOnly.todo
    def cli(self,*args,stdin=None):
        r=subprocess.run([sys.executable,'-B',str(METHOD/'package.py'),*args],capture_output=True,text=True,input=stdin);return json.loads(r.stdout)

    # ---- content kept to a local LLM ----------------------------------------------------------------------------
    def test_local_only_stops_what_takes_or_shows_content(self):
        layer=self.layer();base.write_yaml(layer/'Sheets/stakeholders.yaml',{'stakeholders':[{'id':'S1','name':'架空 太郎','role':'窓口','status':'active'}]});mark(layer)
        i=self.inp(layer,'r.yaml',self.draft(allow_sensitive=True));b=self.inp(layer,'b.yaml',{'allow_sensitive':True,'steps':[{'op':'sheets.refresh','input':self.draft()}]})
        s=self.inp(layer,'s.yaml',{'allow_sensitive':True});before=inventory(layer)
        for name,path in (('sheets.refresh',i),('sheets.batch',b),('stakeholder.list',s)):
            for apply in (False,True):
                with self.subTest(name=name,apply=apply):
                    r=ops.run(layer,name,path,apply=apply);self.assertEqual((r['route'],r['pass']),('held',False),r)
                    self.assertIn('local-only',r['reason']);self.assertNotIn('架空',json.dumps(r,ensure_ascii=False))
        self.assertEqual(before,inventory(layer))
    def test_local_only_still_gets_the_state_and_no_draft(self):
        layer=self.filled();mark(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual((r['state_update']['state'],r['state_update']['todo_close'],r['local_only']),('written',['D3'],True))
        layer2=self.layer('L2');mark(layer2);r=ops.run(layer2,'sheets.sweep',apply=True)   # drift that would need a draft
        self.assertTrue(r['proposals']);text=json.dumps({k:r[k] for k in ('proposals','entry','line','hold_log','note')},ensure_ascii=False)
        self.assertNotIn('/pm-sheets',text);self.assertIn('手元',r['line']);self.assertEqual(r['overview']['sheets']['stakeholders']['state'],'in_sync')
    def test_a_parent_marks_its_sublayer(self):
        parent=self.base/'P';parent.mkdir();(parent/'intent.yaml').write_text('scope_id: L-SYN-P\ncontent_handling: local-only\n')
        layer=self.layer('P/sublayers/S')
        self.assertEqual(ops.run(layer,'sheets.refresh',self.inp(layer,'r.yaml',self.draft()))['route'],'held')

    # ---- outputs outside the Layer --------------------------------------------------------------------------------
    def test_an_output_outside_the_layer_is_skipped_and_the_rest_goes_on(self):
        (self.base/'out.md').write_text('x')
        for n,out in enumerate((str(self.base/'out.md'),'../out.md','Documents/link.md','x'*5000)):
            with self.subTest(out=out[:40]):
                layer=self.filled_as('L'+str(n))
                (layer/'Documents/link.md').symlink_to(self.base/'out.md')
                b=(layer/'backlog.yaml').read_text();self.assertIn('Documents/T001.md',b)
                (layer/'backlog.yaml').write_text(b.replace('"Documents/T001.md"',json.dumps(out)))
                w=package.load(layer/'Sheets/wbs.yaml');w['wbs'][0]['status']='planned';w['wbs'][0].pop('evidence_refs');base.write_yaml(layer/'Sheets/wbs.yaml',w)
                s=ops.run(layer,'sheets.status');self.assertEqual([x['id'] for x in s['evidence_skipped']],['T001'])
                r=ops.run(layer,'sheets.sweep',apply=True)
                self.assertEqual((r['state_update']['state'],r['state_update']['evidence_tasks']),('written',['T003']),r['state_update'])
                self.assertIn('T001',r['line']);self.assertNotIn(str(self.base),r['line'])
                d=self.draft(todo=[{'title':'後から足す','source':'定例の会話'}]);self.assertTrue(self.apply(layer,d)['applied'])
    def filled_as(self,name):
        keep=type(self).layer
        try:
            type(self).layer=lambda s,n=name,**k:keep(s,n,**k);return self.filled()
        finally:type(self).layer=keep
    def test_a_missing_output_is_not_called_in_step(self):
        layer=self.filled();ops.run(layer,'sheets.sweep',apply=True);(layer/'Documents/T002.md').unlink()
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertNotIn('ずれなし',r['line']);self.assertIn('T002（output が Layer に無い）',r['line'])

    # ---- comments and hand formatting --------------------------------------------------------------------------------
    def test_state_only_leaves_a_sheet_with_comments(self):
        for name,change,word in (('todo',lambda t:'# 手で書いた覚え\n'+t,'コメント'),('wbs',lambda t:t.replace("deliverable: 動く操作","deliverable: 動く操作  # ここは迷い中"),'コメント'),
                                 ('todo',lambda t:t.replace('title: 見積を送る','title: "見積を送る"'),'書式')):
            with self.subTest(name=name,word=word):
                layer=self.filled_as('C'+name+word);q=layer/'Sheets'/(name+'.yaml');t=change(q.read_text());self.assertNotEqual(t,q.read_text());q.write_text(t)
                before=inventory(layer);r=ops.run(layer,'sheets.sweep',apply=True)
                self.assertEqual(before,inventory(layer));self.assertEqual(r['state_update']['state'],'held')
                self.assertIn(name+'.yaml に手で書いた'+word,r['line'])
                c={'wbs':[],'todo':[]};self.inp(layer,'c.yaml',c);t=ops.run(layer,'sheets.refresh','Context/c.yaml')   # with a confirmation it is written, and the loss is shown first
                self.assertEqual([(x['file'],x['lost']) for x in t['format_lost']],[(name+'.yaml',word)])
                self.inp(layer,'c.yaml',{**c,'digest':t['digest']});self.assertTrue(ops.run(layer,'sheets.refresh','Context/c.yaml',apply=True)['applied'])
    def test_wbs_candidate_without_a_confirmation_leaves_comments(self):
        layer=self.filled();q=layer/'Sheets/wbs.yaml';q.write_text('# 覚え\n'+q.read_text());before=q.read_bytes()
        r=self.cli('wbs-candidate','--layer',str(layer),'--task','T003');self.assertFalse(r['changed']);self.assertIn('コメント',r['reason']);self.assertEqual(before,q.read_bytes())
        q.write_bytes(before.split(b'\n',1)[1].replace(b'status: planned',b'status: "planned"'));self.assertTrue(self.cli('wbs-candidate','--layer',str(layer),'--task','T003')['changed'])   # formatting alone: as before
    def test_wbs_candidate_without_a_confirmation_follows_the_sheets_rule(self):
        layer=self.filled();b=layer/'backlog.yaml';keep=b.read_text();q=layer/'Sheets/wbs.yaml';before=q.read_bytes();args=('wbs-candidate','--layer',str(layer),'--task','T003')
        for put,where in (('sheets_rules:\n  - "シートは週次の定例の後に書く"\n','backlog.sheets_rules'),('decisions:\n  - "Sheets への書き込みは redit の記録だけ"\n','backlog.decisions'),('sheets_rules: null\n',None)):
            with self.subTest(put=put):
                b.write_text(keep.replace('tasks:\n',put+'tasks:\n',1));r=self.cli(*args)
                self.assertFalse(r.get('changed',True),r);self.assertIn('書いていない',r['reason']);self.assertEqual(before,q.read_bytes())
                self.assertEqual([x['where'] for x in r.get('sheets_rules',[])],[where] if where else [])
        b.write_text(keep.replace('tasks:\n','sheets_rules:\n  - "シートは週次の定例の後に書く"\ntasks:\n',1))   # a confirmed refresh still adds the evidence
        self.inp(layer,'c.yaml',{'wbs':[],'todo':[]});t=ops.run(layer,'sheets.refresh','Context/c.yaml');self.assertTrue(t['diff']['evidence_tasks'])
        self.inp(layer,'c.yaml',{'wbs':[],'todo':[],'digest':t['digest']});self.assertTrue(ops.run(layer,'sheets.refresh','Context/c.yaml',apply=True)['applied']);self.assertNotEqual(before,q.read_bytes())
        q.write_bytes(before);b.write_text(keep.replace('tasks:\n','sheets_rules: []\ntasks:\n',1));self.assertTrue(self.cli(*args)['changed'])   # checked: no rule
    def test_one_row_operations_say_what_the_rewrite_drops(self):
        layer=self.layer();q=layer/'Sheets/todo.yaml';q.write_text('# 覚え\ntodo: []\n')
        r=ops.run(layer,'todo.add',self.inp(layer,'t.yaml',{'title':'x'}));self.assertEqual(r['format_lost'],[{'file':'todo.yaml','lost':'コメント'}])
    def test_what_counts_as_a_comment(self):
        for text,yes in (('a: 1 # x\n',True),('# x\na: 1\n',True),('a: "x # y"\n',False),('a: x#y\n',False),("a: 'v # w'  # z\n",True),('a: |\n  # in the text\n  b\n',False)):
            with self.subTest(text=text):self.assertEqual(package.has_comment(text),yes)

    # ---- private Layers ----------------------------------------------------------------------------------------------
    def test_a_private_layer_shows_no_names_unless_named(self):
        layer=self.filled();base.write_yaml(layer/'Sheets/stakeholders.yaml',{'stakeholders':[{'id':'S1','name':'架空 太郎','role':'窓口','status':'active'}]})
        mark(layer,'classification: {affiliation: private}\n')
        r=ops.run(layer,'stakeholder.list');self.assertEqual(r['route'],'held');self.assertIn('private',r['reason']);self.assertNotIn('架空',json.dumps(r,ensure_ascii=False))
        self.assertEqual(ops.run(layer,'stakeholder.list',self.inp(layer,'a.yaml',{'allow_sensitive':True}))['count'],1)
        s=ops.run(layer,'sheets.sweep',apply=True);self.assertEqual(s['state_update']['state'],'written')   # the state-only update goes on
        o=s['overview']['sheets']['stakeholders'];self.assertEqual((o['state'],o['counts']['rows']),('in_sync',1));self.assertNotIn('架空',json.dumps(s,ensure_ascii=False))
    def test_a_private_parent_counts(self):
        p=self.base/'P';p.mkdir();(p/'intent.yaml').write_text('scope_id: L-SYN-P\nclassification: {affiliation: private}\n')
        self.assertEqual(ops.run(self.layer('P/sublayers/S'),'stakeholder.list')['route'],'held')
    def test_the_words_named_in_the_document_do_stop(self):
        text=(METHOD/'ops/sheets.md').read_text();line=next(x for x in text.split('\n') if '止まる主な語' in x)
        words=[w for w in line.split('「')[1:]];words=[w.split('」')[0] for w in words];self.assertGreater(len(words),8)
        for n,w in enumerate(words):
            with self.subTest(word=w):self.assertEqual(ops.run(self.layer('W'+str(n),goal='名札づくりの'+w),'sheets.status')['route'],'held')

class Registers(unittest.TestCase):
    """nested_v1, archived by the fixture: a saved box that cannot carry versions."""
    setUp=tsr.RegistersSheets.setUp;tearDown=tsr.RegistersSheets.tearDown;LAYOUT='nested_v1'
    layer=tsr.RegistersSheets.layer;files=tsr.RegistersSheets.files;inp=tsr.RegistersSheets.inp;todo_row=tsr.RegistersSheets.todo_row;snap=tsr.RegistersSheets.snap
    def test_a_saved_box_of_any_form_is_not_written_without_a_confirmation(self):
        layer=self.layer(todo=[self.todo_row()]);self.assertTrue(register_edits.saved(layer));self.assertFalse(register_edits.saved_versionable(layer));before=inventory(layer)
        r=ops.run(layer,'sheets.sweep',apply=True)
        self.assertEqual(before,inventory(layer));self.assertEqual(r['state_update']['state'],'held')
        self.assertIn('保存済みの箱',r['line']);self.assertIn('migrate-sheets',r['line'])
        self.assertIn('todo_closable',[p for p in r['proposals'] if p['sheet']=='todo'][0]['counts'])
    def test_a_box_whose_manifest_cannot_be_read_is_not_written(self):
        for text in ('records: [unclosed\n','- a list\n',''):
            with self.subTest(text=text):
                layer=self.layer('M'+str(len(text)),todo=[self.todo_row()]);root=package.safe_path(layer,package.build_contract(layer)['package_root']);(root/'manifest.yaml').write_text(text)
                i=self.inp(layer,{'question':'合成の問い'},'q.yaml');d=self.inp(layer,{'todo':[{'title':'x'}]},'d.yaml');m=self.inp(layer,{'id':'D1','status':'doing'},'m.yaml');before=inventory(layer)
                r=ops.run(layer,'sheets.sweep',apply=True);self.assertEqual(r['state_update']['state'],'held');self.assertIn('保存の記録',r['line'])
                for name,path in (('issue.add',i),('sheets.refresh',d),('todo.move',m)):
                    x=ops.run(layer,name,path,apply=True);self.assertEqual(x['route'],'held',name);self.assertIn('保存の記録',x['reason'])
                self.assertEqual(before,inventory(layer))
    def test_local_only_stops_the_material_and_the_notes(self):
        layer=self.layer();(layer/'Context/n.md').write_text('会議の中の文\n');mark(layer);notes=self.inp(layer,{'notes':'Context/n.md'},'n.yaml')
        a=self.inp(layer,{'allow_sensitive':True},'a.yaml')
        for name,path in (('capture.context',notes),('question.material',a),('mvp.material',a)):
            r=ops.run(layer,name,path);self.assertEqual(r['route'],'held',name);self.assertNotIn('会議の中の文',json.dumps(r,ensure_ascii=False))
        for name in ('question.coverage','mvp.coverage','sheets.status','issue.map'):self.assertEqual(ops.run(layer,name)['route'],'pm',name)
    def test_the_document_commands_stop_on_a_local_only_layer(self):
        layer=self.layer();mark(layer)
        for action in ('plan','draft','change','change-list','redit','redit-list','redit-extract'):
            r=subprocess.run([sys.executable,'-B',str(METHOD/'package.py'),action,'--layer',str(layer),'--input','Context/none.yaml'],capture_output=True,text=True)
            self.assertEqual((r.returncode,json.loads(r.stdout)['route']),(1,'held'),action)

if __name__=='__main__':unittest.main()
