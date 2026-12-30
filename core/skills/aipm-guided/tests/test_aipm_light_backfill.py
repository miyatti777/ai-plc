"""Backfill of the AIPM ライトモード sheets. Synthetic folders only; the real Flow is never written."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import contextlib, hashlib, io, json, tempfile, unittest, unittest.mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
import backfill_light as bf, light

LIGHT={'addon_id':'aipm-light','source':'bundled','addon_version':'0.1'}
F='Flow/202601/2026-01-05'

def inventory(root):
    return {str(p.relative_to(root)):(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else 'dir') for p in sorted(Path(root).rglob('*'))}

class Base(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name).resolve()
        self.home=self.root/F/'home';(self.home/'Context').mkdir(parents=True)
        self.L={};done=[]
        def layer(name,status='active',tasks=None,docs=0,extra=None,goal='synthetic'):
            d=self.root/F/name;(d/'Context').mkdir(parents=True);(d/'Documents').mkdir()
            base.write_yaml(d/'intent.yaml',{'scope_id':'L-'+name.upper(),'scope_name':name,'status':status,'goal':{'description':goal},'addons':[dict(LIGHT)],**(extra or {})})
            base.write_yaml(d/'backlog.yaml',{'tasks':tasks or []})
            for i in range(docs):(d/'Documents'/('d%d.md'%i)).write_text('# synthetic\n')
            light.init_light(d);self.L[name]=d;done.append({'layer':str(d),'state':'done'});return d
        layer('act','active',[{'id':'T1','name':'仕様をまとめる','owner':'AI','status':'completed','output':['Documents/d0.md']},{'id':'T2','name':'先方に送る','owner':'本人','status':'pending'}],docs=1)
        layer('fin','completed',[{'id':'T1','name':'x','owner':'AI','status':'completed','output':['Documents/d0.md']}],docs=1,goal='個人情報の一覧を整える')
        layer('priv','completed',[{'id':'T1','name':'x','owner':'AI','status':'completed','output':['Documents/d0.md']}],docs=1,extra={'classification':{'affiliation':'private'}})
        layer('members-list','active',[{'id':'T1','name':'x','owner':'AI','status':'completed','output':['Documents/d0.md']}],docs=1,goal='個人情報の写しを数える')
        layer('tech','active',[{'id':'T1','name':'x','owner':'AI','status':'completed','output':['Documents/d0.md']}],docs=1,goal='agenda と standard の評価・資産を整理する')
        layer('rest','deferred',[{'id':'T1','name':'x','owner':'AI','status':'pending'}])
        sub=layer('members-list/sublayers/SG1','completed',[{'id':'T1','name':'x','owner':'AI','status':'completed','output':['Documents/d0.md']}],docs=1)
        layer('empty','active')
        layer('filled','active',[{'id':'T1','name':'x','status':'pending'}])
        base.write_yaml(self.L['filled']/'Sheets/todo.yaml',{'todo':[{'id':'D1','title':'既にある','status':'todo','owner':'本人'}]})
        (self.home/'Context'/'aipm_light_bulk_run_1.json').write_text(json.dumps({'layers':done}))
    def tearDown(self):self.temp.cleanup()

class Targets(Base):
    def test_targets_classify_and_write_nothing(self):
        before=inventory(self.root);rows={Path(r['layer']).name:r for r in bf.targets(self.home)};self.assertEqual(before,inventory(self.root))
        self.assertEqual({k:r['action'] for k,r in rows.items()},{'act':'fill','fin':'fill','priv':'fill','members-list':'fill','SG1':'fill','tech':'fill','rest':'fill','empty':'skip','filled':'skip'})
        self.assertEqual((rows['members-list']['privacy'],rows['tech']['privacy']),('sensitive','unknown'))   # money words hit, generic words do not
        self.assertEqual(rows['SG1']['privacy'],'sensitive')   # a SubLayer of a sensitive Layer
        self.assertEqual(rows['rest']['group'],'paused')   # not in the bulk acceptance
        self.assertEqual((rows['act']['group'],rows['fin']['group']),('active','completed'))
        self.assertEqual((rows['fin']['privacy'],rows['priv']['privacy'],rows['act']['privacy']),('sensitive','private','unknown'))
        self.assertEqual((rows['act']['tasks_with_output'],rows['act']['human_tasks']),(1,1))
    def test_pilot_never_picks_sensitive_and_digest_is_stable(self):
        rows=bf.targets(self.home);pilot=bf.pick_pilot(rows)
        self.assertNotIn('fin',[Path(r['layer']).name for r in pilot])
        self.assertEqual(bf.targets_digest(rows),bf.targets_digest(bf.targets(self.home)))
        md=bf.targets_report(rows,pilot,self.root);self.assertIn('L-FIN',md);self.assertIn('targets digest',md)
        self.assertNotIn('/fin',md);self.assertNotIn('/members-list',md)   # sensitive paths are not shown
        self.assertFalse({'members-list','SG1'}&{Path(r['layer']).name for r in pilot})
        self.assertEqual(len(pilot),min(10,sum(1 for r in rows if r['action']=='fill' and r['privacy']!='sensitive')))

class Drafts(Base):
    def good(self,pkt):
        return {'scope_id':pkt['scope_id'],'layer':pkt['layer'],'packet_sha256':pkt['packet_sha256'],'model':'claude-sonnet',
                'wbs':[{'deliverable':'仕様','exit_criteria':'まとまっている','owner':'[unknown]','status':'pending_acceptance','evidence_refs':['Documents/d0.md'],'from_tasks':['T1']}],
                'todo':[{'title':'先方に送る','status':'todo','owner':'本人','from_task':'T2','source':'backlog T2'}],'notes':''}
    def test_packet_is_bounded_reads_only_and_refuses_sensitive(self):
        before=inventory(self.root);pkt=bf.packet(self.L['act']);self.assertEqual(before,inventory(self.root))
        self.assertEqual([t['id'] for t in pkt['tasks']],['T1','T2']);self.assertEqual(pkt['excerpts'][0]['path'],'Documents/d0.md')
        self.assertTrue(all(e['chars']<=bf.PACKET_LIMITS['doc_chars'] for e in pkt['excerpts']))
        with self.assertRaises(ValueError):bf.packet(self.L['fin'])   # sensitive: not read without the owner's choice
        self.assertEqual(bf.packet(self.L['fin'],allow_sensitive=True)['privacy'],'sensitive')
        q=bf.write_packet(self.L['act']);self.assertTrue(str(q).startswith(str(self.L['act'])))   # the packet stays in its Layer
    def test_good_draft_passes_and_converts(self):
        pkt=bf.packet(self.L['act']);d=self.good(pkt)
        self.assertEqual(bf.check_draft(d,pkt),[])
        todo,wbs,task_wbs=bf.to_rows(d)
        self.assertEqual((wbs[0]['id'],wbs[0]['status'],todo[0]['id'],task_wbs),('W1','pending_acceptance','D1',{'T1':'W1'}))
    def test_rule_violations(self):
        pkt=bf.packet(self.L['act'])
        cases={'accepted':lambda d:d['wbs'][0].update(status='accepted'),
               'guessed_owner':lambda d:d['todo'][0].update(owner='架空 一郎'),
               'substring_owner':lambda d:d['todo'][0].update(owner='a'),
               'owner_without_task':lambda d:(d['todo'][0].pop('from_task'),d['todo'][0].update(owner='本人')),
               'guessed_due':lambda d:d['todo'][0].update(due='2026-12-31'),
               'issue_id_source':lambda d:d['todo'][0].update(source='I1'),
               'issue_id_inside':lambda d:d['todo'][0].update(source='会議（I-2 に関連）'),
               'ai_work_as_todo':lambda d:d['todo'][0].update(from_task='T1'),
               'no_evidence':lambda d:d['wbs'][0].update(evidence_refs=[]),
               'evidence_not_output':lambda d:d['wbs'][0].update(evidence_refs=['intent.yaml']),
               'candidate_not_completed':lambda d:d['wbs'][0].update(from_tasks=['T2']),
               'unknown_task':lambda d:d['wbs'][0].update(from_tasks=['T9']),
               'stale_packet':lambda d:d.update(packet_sha256='0'*64),
               'expensive_model':lambda d:d.update(model='opus'),
               'extra_key':lambda d:d['wbs'][0].update(issue_ids=['I1'])}
        for name,change in cases.items():
            d=self.good(pkt);change(d)
            self.assertTrue(bf.check_draft(d,pkt),name)
    def test_old_output_forms_match(self):
        """'@Documents/x' and a folder output are the same evidence."""
        base.write_yaml(self.L['act']/'backlog.yaml',{'tasks':[{'id':'T1','name':'x','owner':'AI','status':'completed','output':['@Documents/d0.md','Documents/']}]})
        pkt=bf.packet(self.L['act']);d=self.good(pkt);d['todo']=[];d['wbs'][0]['evidence_refs']=['Documents/d0.md','Documents']
        self.assertEqual(bf.check_draft(d,pkt),[])
    def test_sanitize_only_lowers(self):
        pkt=bf.packet(self.L['act']);d=self.good(pkt)
        d['wbs'][0]['evidence_refs']=['Flow/x/'+'Documents/nope.md'];d['todo'][0].pop('from_task');d['todo'][0]['due']='2026-12-31'
        s,fx=bf.sanitize(d,pkt)
        self.assertEqual((s['wbs'][0]['status'],s['todo'][0]['owner']),('planned','[unknown]'));self.assertNotIn('due',s['todo'][0])
        self.assertNotIn('evidence_refs',s['wbs'][0]);self.assertTrue(fx);self.assertEqual(bf.check_draft(s,pkt),[])
        self.assertEqual(d['wbs'][0]['status'],'pending_acceptance')   # the draft itself is not changed
    def test_prompt_template_names_the_rules(self):
        t=(METHOD/'references/backfill-prompt.md').read_text()
        for word in ('model: sonnet','accepted','AI が成果物を作る作業は入れない','推測しない'):self.assertIn(word,t)
    def test_cost_record(self):
        q=self.root/'costs.jsonl'
        bf.record_cost('L-ACT','sonnet',1200,3000,path=q);bf.record_cost('L-PRIV','sonnet',800,2000,path=q)
        self.assertEqual(bf.cost_summary(q),{'runs':2,'tokens':2000,'duration_ms':5000,'tokens_per_layer':1000,'models':['sonnet']})
        for bad in ((-1,0,'sonnet'),(1,1,'opus')):
            with self.assertRaises(ValueError):bf.record_cost('L-X',bad[2],bad[0],bad[1],path=q)

class Writes(Drafts):
    def test_cli_allow_sensitive_reads_only_the_named_layers(self):
        pkt=bf.packet(self.L['fin'],allow_sensitive=True);d=self.good(pkt);d['todo']=[]
        bf.draft_path(self.L['fin']).parent.mkdir(parents=True,exist_ok=True);base.write_yaml(bf.draft_path(self.L['fin']),d)
        rep=self.root/'r.md'
        def actions(*args):
            with contextlib.redirect_stdout(io.StringIO()) as out:bf.main(['plan','--home',str(self.home),'--report',str(rep),*args])
            return json.loads(out.getvalue())['counts']
        self.assertEqual(actions('--only','L-FIN'),{'stop':1})   # named but not allowed
        self.assertEqual(actions('--only','L-FIN','--allow-sensitive'),{'write':1})
        self.assertEqual(actions('--allow-sensitive').get('write',0),0)   # no blanket allow: stays stopped without --only
    def drafts(self):
        for name in ('act','priv'):
            pkt=bf.packet(self.L[name]);d=self.good(pkt)
            if name=='priv':d['todo']=[{'title':'公開を確かめる','status':'done','owner':'[unknown]'}]
            bf.draft_path(self.L[name]).parent.mkdir(parents=True,exist_ok=True);base.write_yaml(bf.draft_path(self.L[name]),d)
        return bf.plan(self.home,only={'L-ACT','L-PRIV'})
    def test_apply_writes_only_approved_plan_and_rolls_back(self):
        rows=self.drafts();self.assertEqual([r['action'] for r in rows],['write','write'])
        before=inventory(self.root);rec=self.root/'rec.json'
        with self.assertRaises(ValueError):bf.apply(rec,'0'*64,rows)
        self.assertEqual(before,inventory(self.root))
        r=bf.apply(rec,bf.plan_digest(rows),rows);self.assertNotIn('stopped',r);self.assertEqual(len(r['layers']),2)
        self.assertEqual(package.load(self.L['act']/'Sheets/wbs.yaml')['wbs'][0]['status'],'pending_acceptance')
        self.assertTrue(light.validate(self.L['act'])['pass'])
        self.assertNotIn('before_b64',rec.read_text())   # no Layer content in the run record
        self.assertEqual(bf.plan(self.home,only={'L-ACT'}),[])   # filled now: not a target any more (never overwritten)
        self.assertTrue(bf.rollback(rec,True)['rolled_back'])
        after={k:v for k,v in inventory(self.root).items() if not k.startswith('rec.json') and 'aipm_light_backfill/before' not in k}
        self.assertEqual(after,{k:v for k,v in before.items()})
    def test_exclusions_and_only(self):
        self.drafts();ex=self.root/'ex.txt';ex.write_text('L-PRIV  # 本人が外した\n')
        self.assertEqual([r['scope_id'] for r in bf.plan(self.home,only={'L-ACT','L-PRIV'},exclude=bf.read_exclusions(ex))],['L-ACT'])
    def test_accept_needs_the_owner_receipt_and_completed_layers_only(self):
        rows=self.drafts();ap=self.root/'r1.json';bf.apply(ap,bf.plan_digest(rows),rows);rq=self.root/'receipt.yaml'
        base.write_yaml(rq,{'kind':'user_reported','actor':'actual_user','decision':'accept_completed_layers','quote':'完了済みは受け入れる','received_at':'2026-10-30T10:00:00+09:00','scope_ids':['L-OTHER']})
        with self.assertRaises(ValueError):bf.accept(self.root/'r2.json',rq,ap,True)
        base.write_yaml(rq,{'kind':'user_reported','actor':'actual_user','decision':'accept_completed_layers','quote':'完了済みは受け入れる','received_at':'2026-10-30T10:00:00+09:00','scope_ids':['L-PRIV']})
        self.assertEqual(bf.accept(self.root/'r3.json',rq,ap)['planned'],['L-PRIV'])   # act is active: not accepted
        bf.accept(self.root/'r4.json',rq,ap,True)
        self.assertEqual(package.load(self.L['priv']/'Sheets/wbs.yaml')['wbs'][0]['status'],'accepted')
        self.assertEqual(package.load(self.L['act']/'Sheets/wbs.yaml')['wbs'][0]['status'],'pending_acceptance')
    def put_wbs(self,rows):
        (self.L['act']/'Sheets/wbs.yaml').write_bytes(bf.yaml.safe_dump({'wbs':rows},allow_unicode=True,sort_keys=False).encode())
    def named(self):
        """act: W1 and W2 are candidates, W3 is planned; act has status active."""
        (self.L['act']/'Documents/d0.md').write_text('# synthetic\n')
        rows=[{'id':'W1','deliverable':'一','exit_criteria':'x','owner':'[unknown]','status':'pending_acceptance','evidence_refs':['Documents/d0.md']},
              {'id':'W2','deliverable':'二','exit_criteria':'x','owner':'[unknown]','status':'pending_acceptance','evidence_refs':['Documents/d0.md']},
              {'id':'W3','deliverable':'三','exit_criteria':'x','owner':'[unknown]','status':'planned'}]
        self.put_wbs(rows)
        rq=self.root/'named.yaml'
        self.receipt={'kind':'user_reported','actor':'actual_user','decision':'accept_named_rows','quote':'W1 だけ受け入れる','received_at':'2026-11-04T12:45:00+09:00','scope_ids':['L-ACT'],'rows':['W1']}
        base.write_yaml(rq,self.receipt);return rq
    def status(self,name='act'):
        return {r['id']:r['status'] for r in package.load(self.L[name]/'Sheets/wbs.yaml')['wbs']}
    def test_accept_rows_changes_only_the_named_rows_of_the_layer(self):
        rq=self.named();before=inventory(self.root)
        p=bf.accept_rows(None,rq,self.L['act'],['W1'])
        self.assertEqual(([x['id'] for x in p['planned']],p['stay_pending'],p['writes']),(['W1'],['W2'],False))
        self.assertEqual(before,inventory(self.root))   # plan writes nothing
        old=package.load(self.L['act']/'Sheets/wbs.yaml')['wbs']
        rec=self.root/'n.json';r=bf.accept_rows(rec,rq,self.L['act'],['W1'],True);self.assertNotIn('stopped',r)
        self.assertEqual(self.status(),{'W1':'accepted','W2':'pending_acceptance','W3':'planned'})
        self.assertEqual(package.load(self.L['act']/'Sheets/wbs.yaml')['wbs'],[dict(old[0],status='accepted'),old[1],old[2]])   # only that status
        self.assertTrue(light.validate(self.L['act'])['pass'])
        changed={k for k,v in inventory(self.root).items() if before.get(k)!=v}
        self.assertEqual({k for k in changed if '/aipm_light_backfill' not in k and k!='n.json'},{F+'/act/Sheets/wbs.yaml'})
    def test_accept_rows_stops_on_a_row_it_cannot_accept(self):
        rq=self.named();before=inventory(self.root)
        def refuses(rows,**rc):
            base.write_yaml(rq,dict(self.receipt,rows=rows,**rc));snap=inventory(self.root)
            with self.assertRaises(ValueError):bf.accept_rows(self.root/'x.json',rq,self.L['act'],rows,True)
            self.assertEqual(snap,inventory(self.root))
        refuses(['W3'])      # planned
        refuses(['W9'])      # no such row
        wbs=package.load(self.L['act']/'Sheets/wbs.yaml')['wbs']
        for ev in (None,[],['Documents/none.md'],['../outside.md']):
            row=dict(wbs[0],evidence_refs=ev) if ev is not None else {k:v for k,v in wbs[0].items() if k!='evidence_refs'}
            self.put_wbs([row]+wbs[1:]);refuses(['W1'])   # no, empty, or missing evidence
        self.named();(self.L['act']/'Sheets/wbs.yaml').write_bytes(b'# a note by hand\n'+(self.L['act']/'Sheets/wbs.yaml').read_bytes())
        refuses(['W1'])      # a rewrite would drop the comment
        self.named();base.write_yaml(rq,self.receipt)
        with self.assertRaises(ValueError):bf.accept_rows(self.root/'x.json',rq,self.L['act'],[])
        self.assertEqual(self.status(),{'W1':'pending_acceptance','W2':'pending_acceptance','W3':'planned'})
    def test_accept_rows_needs_a_whole_receipt_for_exactly_those_rows(self):
        rq=self.named()
        for bad in ({'kind':'ai'},{'actor':'ai'},{'decision':'accept_completed_layers'},{'quote':' '},{'received_at':None},
                    {'scope_ids':['L-OTHER']},{'scope_ids':['L-ACT','L-OTHER']},{'rows':['W1','W2']},{'rows':['W2']},{'rows':None},{'rows':['W1','W1']}):
            base.write_yaml(rq,dict(self.receipt,**bad))
            with self.assertRaises(ValueError,msg=str(bad)):bf.accept_rows(self.root/'x.json',rq,self.L['act'],['W1'],True)
        for key in ('kind','actor','decision','quote','received_at','scope_ids','rows'):
            base.write_yaml(rq,{k:v for k,v in self.receipt.items() if k!=key})
            with self.assertRaises(ValueError,msg=key):bf.accept_rows(self.root/'x.json',rq,self.L['act'],['W1'],True)
        self.assertEqual(self.status()['W1'],'pending_acceptance');self.assertFalse((self.root/'x.json').exists())
    def test_a_named_receipt_does_not_open_the_whole_layer_accept(self):
        rows=self.drafts();ap=self.root/'r1.json';bf.apply(ap,bf.plan_digest(rows),rows);rq=self.root/'rc.yaml'
        base.write_yaml(rq,{'kind':'user_reported','actor':'actual_user','decision':'accept_named_rows','quote':'x','received_at':'2026-11-04','scope_ids':['L-PRIV'],'rows':['W1']})
        with self.assertRaises(ValueError):bf.accept(self.root/'r2.json',rq,ap,True)
    def test_accept_rows_rolls_back_and_undoes_a_failed_validate(self):
        rq=self.named();orig=(self.L['act']/'Sheets/wbs.yaml').read_bytes();rec=self.root/'n.json'
        bf.accept_rows(rec,rq,self.L['act'],['W1'],True);self.assertEqual(self.status()['W1'],'accepted')
        self.assertTrue(bf.rollback(rec,True)['rolled_back']);self.assertEqual((self.L['act']/'Sheets/wbs.yaml').read_bytes(),orig)
        with unittest.mock.patch.object(bf.light,'validate',return_value={'pass':False,'errors':[{'code':'E'}]}):
            r=bf.accept_rows(self.root/'n2.json',rq,self.L['act'],['W1'],True)
        self.assertIn('stopped',r);self.assertEqual((self.L['act']/'Sheets/wbs.yaml').read_bytes(),orig)
        with unittest.mock.patch.object(bf.light,'validate',side_effect=TypeError('boom')):
            r=bf.accept_rows(self.root/'n3.json',rq,self.L['act'],['W1'],True)
        self.assertIn('boom',r['stopped']['error']);self.assertEqual((self.L['act']/'Sheets/wbs.yaml').read_bytes(),orig)
    def test_two_runs_in_one_second_keep_their_own_before_copy(self):
        rq=self.named();orig=(self.L['act']/'Sheets/wbs.yaml').read_bytes();a,b=self.root/'a.json',self.root/'b.json'
        with unittest.mock.patch.object(bf,'datetime') as dt:
            dt.now.return_value=__import__('datetime').datetime(2026,11,4,3,0,0)
            bf.accept_rows(a,rq,self.L['act'],['W1'],True)
            base.write_yaml(rq,dict(self.receipt,rows=['W2']));bf.accept_rows(b,rq,self.L['act'],['W2'],True)
        self.assertTrue(bf.rollback(b,True)['rolled_back']);self.assertTrue(bf.rollback(a,True)['rolled_back'])
        self.assertEqual((self.L['act']/'Sheets/wbs.yaml').read_bytes(),orig)
    def test_rollback_refuses_a_before_copy_that_is_not_its_own(self):
        rq=self.named();rec=self.root/'a.json';bf.accept_rows(rec,rq,self.L['act'],['W1'],True)
        Path(json.loads(rec.read_text())['files'][0]['before_copy']).write_text('wbs: []\n')
        self.assertFalse(bf.rollback(rec,True)['rolled_back']);self.assertEqual(self.status()['W1'],'accepted')
    def test_accept_rows_needs_a_scope_id(self):
        rq=self.named();base.write_yaml(self.L['act']/'intent.yaml',{'status':'active'})
        base.write_yaml(rq,dict(self.receipt,scope_ids=[None]))
        with self.assertRaises(ValueError):bf.accept_rows(self.root/'x.json',rq,self.L['act'],['W1'],True)
    def test_accept_rows_cli(self):
        rq=self.named()
        def run(*args):
            with contextlib.redirect_stdout(io.StringIO()) as out:code=bf.main(['accept',*args])
            return code,json.loads(out.getvalue())
        code,out=run('--layer',str(self.L['act']),'--rows','W1','--receipt',str(rq))
        self.assertEqual((code,out['writes'],out['stay_pending']),(0,False,['W2']));self.assertEqual(self.status()['W1'],'pending_acceptance')
        for args in (['--rows','W1','--receipt',str(rq)],['--layer',str(self.L['act']),'--receipt',str(rq)],['--layer',str(self.L['act']),'--rows','W1'],
                     ['--layer',str(self.L['act']),'--rows','W1','--receipt',str(rq),'--applied','a.json'],
                     ['--layer',str(self.L['act']),'--rows','W1','--receipt',str(rq),'--apply'],
                     ['--rows','','--receipt',str(rq)],   # an empty variable never falls through to the whole-Layer accept
                     ['--layer',str(self.L['act']),'--rows','W3','--receipt',str(rq)]):
            self.assertEqual(run(*args)[0],2,args)
        self.assertEqual(self.status()['W1'],'pending_acceptance')
        code,out=run('--layer',str(self.L['act']),'--rows','W1','--receipt',str(rq),'--record',str(self.root/'c.json'),'--apply')
        self.assertEqual((code,out),(0,{'layers':1,'rows':1,'stopped':None}));self.assertEqual(self.status()['W1'],'accepted')
    def test_writeback_text_only_in_top_level_tasks(self):
        text="tasks:\n- id: T1\n  name: x  # keep\n  status: completed\n- id: T2\n  name: y\ninception_proposal:\n  tasks:\n  - id: T1\n    name: proposal\nrefactoring_log:\n- id: T1\n"
        txt,added=bf.writeback_text(text,{'T1':'W1'})
        self.assertEqual(added,['T1']);self.assertEqual(txt.count('wbs_id'),1);self.assertIn('  wbs_id: W1\n  name: x  # keep',txt)
        self.assertTrue(bf._only_wbs_added(text,txt,added,{'T1':'W1'}))
        self.assertEqual(bf.writeback_text(txt,{'T1':'W1'})[1],[])
    def test_packet_same_for_relative_and_absolute_path(self):
        import os
        cwd=os.getcwd();os.chdir(self.L['act'].parent)
        try:rel=bf.packet(Path(self.L['act'].name))
        finally:os.chdir(cwd)
        self.assertEqual(rel['packet_sha256'],bf.packet(self.L['act'])['packet_sha256'])
    def test_writeback_text_other_task_shapes(self):
        cases={'flow':"tasks:\n  - {id: B001, name: x}\n  - {id: B002}\nother:\n  - {id: B001}\n",
               'json':'{\n  "scope_id": "x",\n  "tasks": [\n    {\n      "id": "B001",\n      "name": "a"\n    },\n    {\n      "name": "b",\n      "id": "B002"\n    }\n  ],\n  "x": [{"id": "B001"}]\n}',
               'later_id':"tasks:\n- name: a\n  id: B001\n  status: x\n- name: b\n  id: B002\nproposal:\n  tasks:\n  - name: a\n    id: B001\n"}
        tw={'B001':'W1','B002':'W2'}
        for k,t in cases.items():
            n,a=bf.writeback_text(t,tw)
            self.assertEqual(sorted(a),['B001','B002'],k);self.assertTrue(bf._only_wbs_added(t,n,a,tw),k)
            self.assertEqual(bf.writeback_text(n,tw)[1],[],k)   # a re-run adds nothing
    def test_writeback_text_leaves_an_ambiguous_id(self):
        t="tasks:\n  - {id: B001}\n  - {id: B001, name: dup}\n"
        self.assertEqual(bf.writeback_text(t,{'B001':'W1'}),(t,[]))
    def test_unreadable_sheet_is_not_empty(self):
        (self.L['act']/'Sheets/todo.yaml').write_text('todo: [unclosed\n')
        row=bf.describe(self.L['act']);self.assertEqual(row['action'],'stop')
    def test_writeback_refuses_a_rolled_back_apply(self):
        rows=self.drafts();ap=self.root/'r1.json';bf.apply(ap,bf.plan_digest(rows),rows);bf.rollback(ap,True)
        with self.assertRaises(ValueError):bf.writeback(self.root/'wb.json',ap)
    def test_only_wbs_added_with_odd_items_and_comment(self):
        text="tasks:\n- id: T1\n  name: x\n# a note at column 0\n- id: T2\n  name: y\n- just a string\n"
        txt,added=bf.writeback_text(text,{'T2':'W1'});self.assertEqual(added,['T2'])
        self.assertTrue(bf._only_wbs_added(text,txt,added,{'T2':'W1'}))
    def test_writeback_from_the_apply_record_active_only(self):
        rows=self.drafts();ap=self.root/'r1.json';bf.apply(ap,bf.plan_digest(rows),rows)
        r=bf.writeback(self.root/'wb.json',ap,True,bf.writeback(None,ap)['digest'])   # the temp folder is no git checkout: git fails -> skipped (safe side)
        self.assertEqual(r['layers'],[]);self.assertNotIn('wbs_id',package.load(self.L['act']/'backlog.yaml')['tasks'][0])
        self.assertEqual([x['reason'] for x in r['skipped']],['git が失敗した'])

class Guards(Drafts):
    def cli(self,*args):
        with contextlib.redirect_stdout(io.StringIO()) as out:code=bf.main(list(args))
        return code,json.loads(out.getvalue())
    def mark(self,name,text='content_handling: local-only\n'):
        q=self.L[name]/'intent.yaml';q.write_text(q.read_text()+text)
    def test_a_local_only_layer_gives_no_packet_whatever_is_allowed(self):
        self.mark('act');(self.L['act']/'Documents/d0.md').write_text('中の文\n');before=inventory(self.root)
        for args in ((),('--allow-sensitive',)):
            for action in ('packet','check-draft'):
                code,out=self.cli(action,'--layer',str(self.L['act']),*args)
                self.assertEqual((code,out['route'],out['pass']),(2,'held',False));self.assertIn('local-only',out['error']);self.assertNotIn('中の文',json.dumps(out,ensure_ascii=False))
        self.assertEqual(before,inventory(self.root))
        row=bf.describe(self.L['act']);self.assertEqual(row['action'],'stop')   # never a target of the backfill
        self.assertEqual([r for r in bf.plan(self.home,only={'L-ACT'},allow_sensitive={'L-ACT'}) if r['action']=='write'],[])
    def test_the_mark_is_read_as_yaml_and_from_the_parents(self):
        import local_only
        for text in ('content_handling: local-only\n','content_handling: "LOCAL_ONLY"\n','classification: {content_handling: local-only}\n','classification:\n  content_handling:\n    local-only\n'):
            q=self.L['tech']/'intent.yaml';keep=q.read_text();q.write_text(keep+text)
            with self.subTest(text=text):self.assertIsNotNone(local_only.reason(self.L['tech']))
            q.write_text(keep)
        self.assertIsNone(local_only.reason(self.L['tech']))
        self.mark('members-list')   # the parent folder
        with self.assertRaises(ValueError):bf.packet(self.L['members-list/sublayers/SG1'],allow_sensitive=True)
        self.mark('tech','parent_scope: '+F+'/members-list\n');self.assertIn('親の案件',local_only.reason(self.L['tech']))   # a parent named by its path
        self.mark('rest','parent_scope: L-NOT-HERE\n');self.assertIn('確かめられない',local_only.reason(self.L['rest']))   # a parent nobody can find
    def test_a_parent_marked_in_the_registry(self):
        import local_only,sqlite3
        (self.root/'.claude/db').mkdir(parents=True);con=sqlite3.connect(self.root/'.claude/db/ai_plc.db')
        con.executescript("create table projects(scope_id,top_page_url);create table project_classification(scope_id,content_handling);insert into projects values('L-UP',null),('L-FILLED',null);insert into project_classification values('L-UP','local-only');");con.commit()
        self.addCleanup(con.close)
        self.mark('tech','parent_scope: L-UP\n');self.assertIn('親の案件に印がある',local_only.reason(self.L['tech']))
        def place(top):con.execute("update projects set top_page_url=? where scope_id='L-FILLED'",(top,));con.commit()
        self.mark('act','parent_scope: L-FILLED\n');(self.L['act']/'Documents/d0.md').write_text('中の文\n')
        for top in (None,'','https://example.com/x',F+'/moved-away',F+'/rest'):   # no place, a URL, moved, another Layer's place: the copy in the Registry is no proof
            place(top)
            with self.subTest(top=top):
                self.assertIn('確かめられない',local_only.reason(self.L['act']) or '')
                code,out=self.cli('packet','--layer',str(self.L['act']));self.assertEqual((code,out['route']),(2,'held'));self.assertNotIn('中の文',json.dumps(out,ensure_ascii=False))
        for top in (F+'/filled',str(self.L['filled'])):   # the parent's intent.yaml can be read: its own mark decides
            place(top)
            with self.subTest(top=top):self.assertIsNone(local_only.reason(self.L['act']))
        self.mark('filled');self.assertIn('親の案件に印がある',local_only.reason(self.L['act']))
    def test_a_parent_written_as_none_is_no_parent(self):
        import local_only
        q=self.L['act']/'intent.yaml';keep=q.read_text()
        for v in ('','""','"  "','null','"null"','none','None','" none "'):
            q.write_text(keep+'parent_scope: '+v+'\n')
            with self.subTest(value=v):self.assertIsNone(local_only.reason(self.L['act']))
    def test_nothing_is_written_through_a_link(self):
        import shutil
        out=self.root/'outside';out.mkdir();ctx=self.L['act']/'Context';shutil.rmtree(ctx);ctx.symlink_to(out)
        with self.assertRaisesRegex(ValueError,'symlink'):bf.write_packet(self.L['act'])
        rec={'run_id':'r','files':[]}
        with self.assertRaisesRegex(ValueError,'symlink'):bf._journal_write(self.root/'j.json',rec,self.L['act'],self.L['act']/'backlog.yaml',b'x')
        self.assertEqual(list(out.iterdir()),[]);self.assertNotEqual((self.L['act']/'backlog.yaml').read_bytes(),b'x')
        self.assertEqual([r['action'] for r in bf.plan(self.home,only={'L-ACT'})],['stop'])
    def test_documents_that_are_a_link_are_not_read(self):
        import shutil
        out=self.root/'outside';out.mkdir();(out/'x.md').write_text('外の文');docs=self.L['act']/'Documents';shutil.rmtree(docs);docs.symlink_to(out)
        self.assertNotIn('外の文',json.dumps(bf.packet(self.L['act']),ensure_ascii=False))
    def test_missing_arguments_are_one_line_not_a_traceback(self):
        for args in (['packet'],['check-draft'],['check-draft','--layer',str(self.L['act'])],['rollback'],['rollback','--record',str(self.root/'no.json')],['accept'],['writeback'],
                     ['writeback','--applied',str(self.root/'no.json'),'--apply'],['actual'],['write-actual'],['cost','--home',str(self.home)],['plan'],['apply','--home',str(self.home)],['packet','--layer',str(self.root/'none')]):
            with self.subTest(args=args):
                code,out=self.cli(*args);self.assertEqual(code,2);self.assertTrue(out['error'])
    def test_write_actual_with_another_digest_is_one_line(self):
        ap=self.root/'ap.json';ap.write_text(json.dumps({'kind':'aipm_light_backfill_apply','layers':[]}))
        code,out=self.cli('write-actual','--record',str(self.root/'w.json'),'--applied',str(ap),'--digest','0'*64)
        self.assertEqual(code,2);self.assertIn('changed',out['error']);self.assertFalse((self.root/'w.json').exists())

class Actual(Writes):
    def test_actual_candidates_and_write(self):
        base.write_yaml(self.L['priv']/'backlog.yaml',{'tasks':[{'id':'T1','name':'x','owner':'AI','status':'completed','output':['Documents/d0.md'],'started_at':'2026-05-01T10:00:00+09:00','completed_at':'2026-05-03'}]})
        rows=self.drafts();ap=self.root/'r1.json';bf.apply(ap,bf.plan_digest(rows),rows)
        c={x['scope_id']:x for x in bf.actual_candidates(ap)}
        self.assertEqual(c['L-PRIV']['actual'],{'start':'2026-05-01','end':'2026-05-03'})
        self.assertIsNone(c['L-ACT']['actual'])   # T1 has no completed_at
        before=package.load(self.L['act']/'Sheets/wbs.yaml')
        with self.assertRaises(ValueError):bf.write_actual(self.root/'a0.json',ap,'0'*64)
        bf.write_actual(self.root/'a1.json',ap,bf.actual_digest(bf.actual_candidates(ap)))
        self.assertEqual(package.load(self.L['priv']/'Sheets/wbs.yaml')['wbs'][0]['schedule'],{'actual':{'start':'2026-05-01','end':'2026-05-03'}})
        self.assertEqual(package.load(self.L['act']/'Sheets/wbs.yaml'),before)
        self.assertTrue(light.validate(self.L['priv'])['pass'])
        self.assertEqual(bf.actual_candidates(ap)[-1]['reason'] if False else [x['reason'] for x in bf.actual_candidates(ap) if x['scope_id']=='L-PRIV'],['既に実績がある（上書きしない）'])
        self.assertTrue(bf.rollback(self.root/'a1.json',True)['rolled_back'])

class WritebackGit(Writes):
    def test_writeback_in_a_git_checkout(self):
        import subprocess
        rows=self.drafts();ap=self.root/'r1.json';bf.apply(ap,bf.plan_digest(rows),rows)
        g=lambda *a:subprocess.run(['git','-C',str(self.root),*a],capture_output=True,text=True,check=True)
        g('init','-q');g('-c','user.email=synthetic','-c','user.name=t','add','-A');g('-c','user.email=synthetic','-c','user.name=t','commit','-qm','x')
        plan=bf.writeback(None,ap);self.assertEqual(plan['planned'],[('L-ACT',['T1'])])
        before=(self.L['act']/'backlog.yaml').read_bytes()
        for bad in (None,'0'*64):   # the list the owner saw, or nothing is written
            with self.assertRaisesRegex(ValueError,'digest'):bf.writeback(self.root/'wb.json',ap,True,bad)
        self.assertEqual((before,(self.root/'wb.json').exists()),((self.L['act']/'backlog.yaml').read_bytes(),False))
        r=bf.writeback(self.root/'wb.json',ap,True,plan['digest'])
        self.assertEqual([x['scope_id'] for x in r['layers']],['L-ACT'])
        self.assertEqual(package.load(self.L['act']/'backlog.yaml')['tasks'][0]['wbs_id'],'W1')
        self.assertNotIn('wbs_id',package.load(self.L['priv']/'backlog.yaml')['tasks'][0])   # completed Layer untouched
        (self.L['act']/'backlog.yaml').write_text((self.L['act']/'backlog.yaml').read_text())   # unchanged content
        self.assertTrue(bf.rollback(self.root/'wb.json',True)['rolled_back'])
        self.assertNotIn('wbs_id',package.load(self.L['act']/'backlog.yaml')['tasks'][0])
    def test_writeback_reports_a_backlog_it_cannot_write(self):
        import subprocess
        rows=self.drafts();ap=self.root/'r1.json';bf.apply(ap,bf.plan_digest(rows),rows)
        flow=(self.L['act']/'backlog.yaml').read_text()
        (self.L['act']/'backlog.yaml').write_text(json.dumps(package.load(self.L['act']/'backlog.yaml'),ensure_ascii=False))   # JSON-shaped backlog
        g=lambda *a:subprocess.run(['git','-C',str(self.root),*a],capture_output=True,text=True,check=True)
        g('init','-q');g('-c','user.email=synthetic','-c','user.name=t','add','-A');g('-c','user.email=synthetic','-c','user.name=t','commit','-qm','x')
        r=bf.writeback(self.root/'wb.json',ap)
        self.assertEqual(r['planned'],[]);self.assertEqual([x['scope_id'] for x in r['skipped']],['L-ACT'])
        self.assertIn('書き足せない',r['skipped'][0]['reason']);self.assertTrue(flow)

if __name__=='__main__':unittest.main()
