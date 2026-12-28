"""stakeholder_collect through the ordinary entry: synthetic Layers and a
synthetic instance only. No real names, no real Layers, never the real store."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import inspect, json, os, subprocess, tempfile, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_integration as base
import test_aipm_light as lt
package=base.package;METHOD=base.METHOD
sys.path.insert(0,str(METHOD))
PK=METHOD.parent/'ai-plc/scripts/personal_knowledge_sheet.py'   # the private store's tools: another part of ai-plc
HAVE=PK.is_file()
def home_place():
    """Where the pretended home goes. sc.temp_roots() drops the temporary folder that holds the repository and the one that
    holds the home, so with the repository in one of them the home goes there too and the other is left for the instances."""
    names=['/private/tmp','/var/tmp']
    try:names.append(os.confstr(65537))   # macOS: /var/folders/…/T/
    except (ValueError,OSError):pass
    return next((r for r in map(os.path.realpath,filter(None,names)) if METHOD.resolve().is_relative_to(r) and os.access(r,os.W_OK)),None)
FAKE_HOME=tempfile.TemporaryDirectory(dir=home_place())   # the real store and its run log are found through HOME: these tests never see the user's
if HAVE:
    with patch.dict(os.environ,{'HOME':FAKE_HOME.name}):
        import stakeholder_collect as sc
        import personal_knowledge as pk
        import personal_knowledge_entry as entry
        import personal_knowledge_sheet as sheets
ADDRESS='a'+'@'+'example.com';PHONE='-'.join(('090','1234','5678'))   # made here, not written out

def person(i,name,**kw):return dict({'id':'S'+str(i),'name':name,'role':'窓口','status':'active'},**kw)

class WithoutTheStoreTools(unittest.TestCase):
    """A copy of this skill with no ai-plc/scripts beside it: collecting stops with a message and writes nothing."""
    def test_the_command_says_what_is_missing(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'skills/aipm-guided';root.mkdir(parents=True);(root/'stakeholder_collect.py').write_bytes((METHOD/'stakeholder_collect.py').read_bytes())
            before=lt.inventory(Path(d))
            for args,code in ((['plan','--root','.'],2),(['nudge','--root','.'],0)):
                r=subprocess.run([sys.executable,'-B',str(root/'stakeholder_collect.py'),*args],cwd=d,capture_output=True,text=True,env={**os.environ,'PYTHONPATH':''})
                out=json.loads(r.stdout);self.assertEqual((r.returncode,out['available'],out['nudge']),(code,False,False),r.stderr);self.assertIn('/pm-stakeholder',out['message'])
            self.assertEqual(before,lt.inventory(Path(d)))

@unittest.skipUnless(HAVE,'the private store tools (ai-plc/scripts/personal_knowledge*.py) are not here')
class Collect(unittest.TestCase):
    def setUp(self):
        home=Path(FAKE_HOME.name)
        for p in (patch.dict(os.environ,{'HOME':str(home)}),patch.object(sc,'REAL_ROOT',home/Path(sc.REAL_ROOT).relative_to(home)),patch.object(sc,'RUN_LOG',home/'AI-PLC/stakeholder_collect_runs.jsonl')):
            p.start();self.addCleanup(p.stop)
        roots=sc.temp_roots()
        if not roots:self.skipTest('no temporary folder is left for a synthetic instance: each holds the repository or the pretended home')
        self.temp=tempfile.TemporaryDirectory(dir=str(roots[0]));self.base=Path(os.path.realpath(self.temp.name))   # never $TMPDIR
        self.inst=self.base/'inst';made=sc.init(self.inst);self.assertEqual(made['status'],'initialized');self.root=self.inst/'layers'
        self.ctx=sc.context(real=False,destination='claude-code',owner_present=True);self.n=0
    def tearDown(self):self.temp.cleanup()
    def layer(self,name,scope,rows,affiliation='company',goal='synthetic'):
        layer=self.root/name;(layer/'Context/aipm_recommendation').mkdir(parents=True);(layer/'Documents').mkdir()
        (layer/'Context/aipm_recommendation/default_method.json').write_text(json.dumps({'kind':'default_on_no_answer','choice':'aipm-light'}))
        intent={'scope_id':scope,'scope_name':name,'owner':'Synthetic fixture','goal':{'description':goal},'addons':[dict(lt.LIGHT_ENTRY)]}
        if affiliation:intent['classification']={'affiliation':affiliation}
        base.write_yaml(layer/'intent.yaml',intent);base.write_yaml(layer/'backlog.yaml',{'tasks':[]})
        package.init(layer);base.write_yaml(layer/'Sheets/stakeholders.yaml',{'stakeholders':rows});sheets.clear_cache();return layer
    def three(self):
        self.layer('work-a','L-SYN-A',[person(1,'架空 太郎',organization='架空商事',role='決裁者',involvement='月次の定例で判断する',category='work',contact='定例で会う',interest='費用',influence='high',note='試験用',updated_on='2026-11-01'),
                                      person(2,'架空 花子',category='work')])
        self.layer('work-b','L-SYN-B',[person(1,'架空 太郎',role='レビューする人')])   # the same person in another Layer; no category on the row
        self.layer('home-c','L-SYN-C',[person(1,'架空 次郎',role='近所の世話役',category='private')],affiliation='private')
    def rows(self,name,rows):base.write_yaml(self.root/name/'Sheets/stakeholders.yaml',{'stakeholders':rows})
    def grant(self,*scopes):
        self.n+=1;ref=sc.grant_source(self.inst,scopes,anchor='grant-'+str(self.n))
        for s in scopes:entry.grant_scope(self.ctx,s,ref,synthetic_instance=str(self.inst))
        return ref
    def answers(self,*answers):
        base.write_yaml(entry.answers_path(str(self.inst)),{'answers':[{'scope_id':a,'row':b,'place':c} for a,b,c in answers]})   # the one file the entry and the tool both read
    def plan(self,**kw):return sc.plan(self.root,self.ctx,instance=self.inst,**kw)
    def apply(self,**kw):return sc.apply(self.root,self.ctx,instance=self.inst,**kw)
    def by(self,p):return {(x['scope_id'],x['row'],x.get('field')):x for x in p['items']}
    def consult(self,layer=None,entry_name='plc-consult',clock=None,**kw):
        c=entry.CurrentContext(entry_name,'owner_private','planning','claude-code','synthetic','synthetic consult',True,layer_path=None if layer is None else str(self.root/layer),**kw)
        return entry.select_for_consult(c,synthetic_instance=str(self.inst),clock=clock)['records']
    def values(self,*a,**kw):return sorted(r['value'] for r in self.consult(*a,**kw))
    def as_plan(self,clock=None):
        """The planning consult (ppm-consult / ppm-plan): the store called with the category `plan`."""
        r=entry.resolve_entry(entry.CurrentContext('plc-consult','owner_private','planning','claude-code','synthetic','synthetic plan',True),'select',synthetic_instance=str(self.inst),clock=clock)
        return sorted(v['value'] for v in pk.Store(r.policy,replace(r.caller,consult_category='plan'),clock=clock).select()['records'])
    def files(self):return ''.join((self.inst/n).read_text(encoding='utf-8') for n in pk.FILES)
    def expect(self,code,call):
        with self.assertRaises(pk.KnowledgeError) as cm:call()
        self.assertEqual(str(cm.exception),code)
    def sheet(self,layer,row,field='relation',op='upsert',ctx=None,**kw):
        return entry.apply_for_sheet_collect(ctx or self.ctx,str(self.root/layer),row,field,op,synthetic_instance=str(self.inst),**kw)
    A1='架空 太郎（架空商事）：決裁者。月次の定例で判断する'

    def test_a_plan_reads_only_and_counts_ungranted_layers(self):
        self.three();before=lt.inventory(self.root);store=self.files()
        p=self.plan();self.assertEqual((p['summary']['layers_not_granted'],p['summary']['rows_not_granted'],p['items']),(3,4,[]))   # no grant: rows are only counted
        self.assertNotIn('架空',json.dumps(p,ensure_ascii=False))
        self.grant('L-SYN-A','L-SYN-B','L-SYN-C');p=self.plan();it=self.by(p)
        self.assertEqual((before,store),(lt.inventory(self.root),self.files()))   # a plan writes nothing
        self.assertEqual((p['summary']['layers_read'],p['summary']['rows'],p['summary']['save']),(3,4,5))   # 4 relations and 1 contact
        a1=it[('L-SYN-A','S1','relation')];self.assertEqual((a1['category'],a1['category_from'],a1['key'],a1['sentence']),('work','row','stakeholder.work.L-SYN-A.S1.relation',self.A1))
        c1=it[('L-SYN-A','S1','contact')];self.assertEqual((c1['key'],c1['sentence']),('stakeholder.work.L-SYN-A.S1.contact','定例で会う'))
        text=json.dumps(p,ensure_ascii=False)
        for gone in ('費用','high','試験用'):self.assertNotIn(gone,text)   # interest, influence and note never leave the sheet
        b1=it[('L-SYN-B','S1','relation')];self.assertEqual((b1['category'],b1['category_from']),('work','layer'))
        self.assertEqual(b1['person_ref'],a1['person_ref']);self.assertNotIn('架空',a1['key']+a1['person_ref'])
        self.assertEqual(it[('L-SYN-C','S1','relation')]['key'],'stakeholder.private.L-SYN-C.S1.relation')

    def test_b_granted_rows_are_adopted_once_and_read_by_category(self):
        self.three();self.grant('L-SYN-A','L-SYN-C')   # L-SYN-B is not granted
        p=self.apply();self.assertEqual((p['summary']['store'],p['summary']['rows_not_granted']),({'accepted':4},1))
        accepted=(self.inst/'accepted.md').read_text(encoding='utf-8');self.assertEqual((accepted.count('"status":"accepted"'),accepted.count('"origin":"sheet_collect"')),(4,4))
        self.assertNotIn('"key"',(self.inst/'candidates.md').read_text(encoding='utf-8'));self.assertNotIn('レビューする人',self.files())   # nothing of the ungranted Layer, not even a candidate
        work=self.consult('work-a');self.assertEqual(sorted(r['value'] for r in work),sorted([self.A1,'定例で会う','架空 花子：窓口']))
        a1=next(r for r in work if r['value']==self.A1)
        self.assertEqual((a1['status'],a1['current'],a1['version'],a1['readable_in'],a1['source']['subject'],a1['source']['location'],a1['source']['observed_at']),
                         ('accepted',True,1,['work','plan'],'other','L-SYN-A/stakeholders.yaml#S1','2026-11-01T00:00:00+00:00'))
        self.assertTrue(a1['source']['id'].startswith('sheet:L-SYN-A:S1:relation:2026-11-01:'))
        self.assertEqual(self.values('home-c'),['架空 次郎：近所の世話役']);self.assertEqual(len(self.as_plan()),4)
        again=self.apply();self.assertEqual((again['summary']['refresh'],again['summary']['store']),(4,{'refreshed':4}))   # the same rows again: no second record
        self.assertEqual(self.files().count('"id":'),8);self.assertEqual({r['version'] for r in self.consult('work-a')},{1})   # 4 records, each with its source id
        self.grant('L-SYN-B');self.assertEqual(self.apply()['summary']['store'],{'accepted':1,'refreshed':4})   # a grant given later takes the rows in

    def test_c_word_check_and_unsettled_rows_are_not_handed_over(self):
        words=['家族の健康の相談に乗る','人事評価で報酬を決める','NDA の契約金額500万円','健​康の話','通 院の付き添い','入院中のため代理を立てる','ｍｙ ｐａｓｓｗｏｒｄ を預かる','健・康','電話 ０３１'+'－'+'２３４５','五百万円の案件','給料の相談','メンタルの相談','performance review','HR の担当','守秘義務の説明']
        rows=[person(i+1,'架空 '+str(i),involvement=w) for i,w in enumerate(words)]
        rows+=[person(40,'架空 花子',role='[unknown]'),person(41,'[unknown]'),person(42,'架空 十郎',role='家\n族'),person(43,'架空 三郎',involvement='x'*1100),{'id':'P9','name':'x','role':'y','status':'active'},
               person(44,'架空 四郎',organization=ADDRESS),person(45,'架空 連絡',contact=ADDRESS),person(46,'架空 電話',contact=PHONE),person(90,'架空 同一'),person(90,'架空 別人')]
        self.layer('w','L-SYN-W',rows);self.grant('L-SYN-W');p=self.apply()
        v=lambda i,f='relation':[x['verdict'] for x in p['items'] if x['row']=='S'+str(i) and x.get('field') in (f,None)]
        self.assertEqual([i+1 for i in range(len(words)) if v(i+1)!=['not_handed']],[])   # none of these reaches the store
        self.assertEqual([v(i) for i in (40,41,42,43,44)],[['ask_owner'],['ask_owner'],['ask_owner'],['not_handed'],['not_handed']])
        self.assertEqual((v(45),v(45,'contact'),v(46,'contact')),(['save'],['not_handed'],['not_handed']))   # an address or a number as contact is not stored; the relation is
        self.assertEqual([x['verdict'] for x in p['items'] if x['row']=='S90'],['ask_owner']*2);self.assertEqual(sum(1 for x in p['items'] if x['row'] is None),1)
        text=json.dumps(p,ensure_ascii=False)+self.files()
        for gone in ('健康','報酬','500万円','example','通 院','090'):self.assertNotIn(gone,text)   # the text of a refused row is copied nowhere
        self.assertEqual(p['summary']['store'],{'accepted':2});self.assertEqual(self.values('w'),['架空 連絡：窓口','架空 電話：窓口'])

    def test_d_conflict_none_and_mixed_rows_wait_for_the_owner(self):
        self.layer('w','L-SYN-W',[person(1,'架空 太郎',category='private'),person(2,'架空 花子',category='private'),person(3,'架空 三郎',category='private'),person(4,'架空 混在',category='mixed'),person(5,'架空 決定',category='work')])
        self.layer('n','L-SYN-N',[person(1,'架空 四郎')],affiliation=None)   # neither the row nor the Layer says
        self.layer('secret','L-SYN-S',[person(1,'架空 五郎',category='work')],goal='個人情報の整理')   # a confidential word makes the rows private
        self.grant('L-SYN-W','L-SYN-N','L-SYN-S');p=self.apply()
        self.assertEqual((p['summary']['ask_owner'],p['summary']['store']),(6,{'accepted':1}));self.assertEqual(self.values('w'),['架空 決定：窓口'])   # nothing of an asked row is stored
        self.assertNotIn('個人情報',json.dumps(p['layers'],ensure_ascii=False).replace('"layer": "secret"',''))   # the reason names no word of the Goal
        for row in ('S1','S4'):self.expect('category_owner_answer_required',lambda:self.sheet('w',row))   # the entry itself waits too: a caller has no way to hand an answer in
        self.answers(('L-SYN-W','S1','private'),('L-SYN-W','S2','work'),('L-SYN-W','S3','exclude'),('L-SYN-W','S4','private'),('L-SYN-W','S5','private'),('L-SYN-N','S1','work'))
        p=self.apply();it=self.by(p)
        self.expect('row_excluded_by_owner',lambda:self.sheet('w','S3'))
        self.assertEqual([(it[k]['verdict'],it[k].get('category'),it[k]['category_from']) for k in (('L-SYN-W','S1','relation'),('L-SYN-W','S2','relation'),('L-SYN-W','S4','relation'),('L-SYN-N','S1','relation'))],
                         [('save','private','owner'),('save','work','owner'),('save','private','owner'),('save','work','owner')])
        self.assertEqual((it[('L-SYN-W','S3',None)]['verdict'],it[('L-SYN-W','S5','relation')]['category']),('excluded','work'))   # the answer for the settled row S5 changes nothing
        self.assertEqual(self.values('w'),['架空 四郎：窓口','架空 決定：窓口','架空 花子：窓口']);self.assertEqual(len(self.as_plan()),5)   # the private rows of a work Layer are not read in its own consult
        for bad in ({'answers':[{'scope_id':'L-SYN-W','row':'S1','place':'somewhere'}]},{'withdraw':['anything']},{'other':1},{'answers':[{'scope_id':'L-SYN-W','row':'S1','place':'work'},{'scope_id':'L-SYN-W','row':'S1','place':'exclude'}]}):
            base.write_yaml(entry.answers_path(str(self.inst)),bad);self.expect('answers_invalid',self.plan);self.expect('answers_invalid',lambda:self.sheet('w','S5',op='refresh'))

    def test_e_layers_that_cannot_be_read_are_skipped_with_a_reason(self):
        self.three();bare=self.root/'bare';bare.mkdir();base.write_yaml(bare/'intent.yaml',{'scope_id':'L-SYN-BARE','scope_name':'bare','goal':{'description':'x'}})
        (self.root/'work-a/Documents/copy').mkdir();base.write_yaml(self.root/'work-a/Documents/copy/intent.yaml',{'scope_id':'L-COPY'})
        (self.root/'_to_delete/x').mkdir(parents=True);base.write_yaml(self.root/'_to_delete/x/intent.yaml',{'scope_id':'L-GONE'})
        self.layer('odd','全角',[person(1,'架空 五郎')]);self.layer('dot','L.SYN',[person(1,'架空 点')]);self.layer('twin1','L-SYN-T',[person(1,'架空 六郎')]);self.layer('twin2','L-SYN-T',[person(1,'架空 七郎')])
        self.grant('L-SYN-A','L-SYN-B','L-SYN-C','L-SYN-T');p=self.apply();skipped={x['layer']:x['skipped'] for x in p['layers'] if 'skipped' in x}
        self.assertEqual(sorted(skipped),['bare','dot','odd','twin1','twin2']);self.assertIn('scope_id',skipped['odd']);self.assertIn('share',skipped['twin1'])
        self.assertEqual((p['summary']['layers_read'],p['summary']['store']),(3,{'accepted':5}))
        late=self.layer('late-copy','L-SYN-A',[person(1,'架空 後')]);self.expect('scope_id_not_unique',lambda:self.sheet('work-a','S2',op='refresh'))   # a second Layer made a moment ago is seen
        self.assertEqual(sorted(x['layer'] for x in sc.plan(self.root/'work-a',self.ctx,instance=self.inst)['layers'] if 'skipped' in x),['.'])   # a narrow --root still counts the whole place
        (late/'intent.yaml').unlink();sheets.clear_cache()
        self.expect('scope_id_not_unique',lambda:self.sheet('twin1','S1'));self.expect('invalid_scope_id',lambda:self.sheet('odd','S1'))   # the entry refuses them on its own
        self.expect('invalid_scope_id',lambda:entry.grant_scope(self.ctx,'L.SYN',sc.grant_source(self.inst,['L.SYN'],anchor='dot'),synthetic_instance=str(self.inst)))
        self.assertNotIn('六郎',self.files())

    def test_f_the_entry_takes_no_sentence_and_checks_the_grant_itself(self):
        self.three();ref=self.grant('L-SYN-A')
        self.assertEqual(list(inspect.signature(entry.apply_for_sheet_collect).parameters),['current_context','layer_path','row_id','field','operation','synthetic_instance','clock'])   # no event, no value, no category
        self.expect('row_not_found',lambda:self.sheet('work-a','S9'));self.expect('scope_not_granted',lambda:self.sheet('work-b','S1'))
        outside=self.base/'outside';outside.mkdir();(outside/'intent.yaml').write_text('scope_id: L-SYN-A\n')
        link=self.root/'link';link.symlink_to(self.base/'outside')
        for bad in (str(outside),str(link),str(self.inst),'relative/path'):
            self.expect('layer_outside_root',lambda:entry.apply_for_sheet_collect(self.ctx,bad,'S1','relation','upsert',synthetic_instance=str(self.inst)))
        for n,copy in enumerate((self.root/'work-a/archive/copy',self.root/'_hidden',self.root/'work-a/Documents/copy',self.root/'.kept')):   # a copy of a granted Layer is not that Layer
            copy.mkdir(parents=True);base.write_yaml(copy/'intent.yaml',package.load(self.root/'work-a/intent.yaml'));(copy/'Context').symlink_to(self.root/'work-a/Context');(copy/'Sheets').mkdir()
            for f in ('format_contract.yaml','todo.yaml','wbs.yaml'):(copy/'Sheets'/f).write_bytes((self.root/'work-a/Sheets'/f).read_bytes())
            base.write_yaml(copy/'Sheets/stakeholders.yaml',{'stakeholders':[person(1,'偽物 '+str(n))]});sheets.clear_cache()
            self.expect('layer_not_a_layer',lambda:entry.apply_for_sheet_collect(self.ctx,str(copy),'S1','relation','upsert',synthetic_instance=str(self.inst)))
        self.assertNotIn('偽物',self.files())
        self.expect('invalid_field',lambda:self.sheet('work-a','S1',field='note'));self.expect('invalid_row',lambda:self.sheet('work-a','S1 or 1=1'));self.expect('action_not_permitted',lambda:self.sheet('work-a','S1',op='forget'))
        self.expect('owner_presence_required',lambda:self.sheet('work-a','S1',ctx=replace(self.ctx,owner_present=False)))
        self.expect('processing_destination_mismatch',lambda:self.sheet('work-a','S1',ctx=replace(self.ctx,processing_destination='other-ai')))
        with patch.object(entry,'runtime_path') as routing:   # company / shared / unknown: no metadata is touched
            for boundary,code in (('company','context_company_or_shared'),('shared','context_company_or_shared'),('unknown','context_unclassified')):
                self.expect(code,lambda:self.sheet('work-a','S1',ctx=replace(self.ctx,boundary=boundary)))
            routing.assert_not_called()
        self.expect('entry_action_not_permitted',lambda:entry.select_for_consult(self.ctx,synthetic_instance=str(self.inst)))   # the sheet entry never reads a body
        listed=entry.list_for_sheet_collect(self.ctx,synthetic_instance=str(self.inst));self.assertEqual((listed['records'],listed['grants']),([],[{'scope_id':'L-SYN-A','status':'active'}]))
        self.assertEqual(self.files().count('"key"'),0)   # every refusal above wrote nothing
        doc=self.inst/'grants.md';doc.write_text(doc.read_text().replace('may be collected','may be collected, and L-SYN-B too'))   # the owner's words were edited after the grant
        self.expect('grant_source_mismatch',lambda:self.sheet('work-a','S1'));self.assertEqual(self.files().count('"key"'),0)
        self.expect('grant_source_scope_missing',lambda:entry.grant_scope(self.ctx,'L-SYN-C',ref,synthetic_instance=str(self.inst)))   # a grant needs the Layer named in the owner's words
        self.expect('grant_source_scope_missing',lambda:entry.grant_scope(self.ctx,'L-SYN',ref,synthetic_instance=str(self.inst)))   # a part of another id is not a name

    def test_f2_only_the_owners_answer_names_a_layer(self):   # the question may list Layers the owner did not choose
        self.three()
        def source(anchor,body):
            q=self.inst/'grants_f2.md';fd=os.open(q,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
            with os.fdopen(fd,'a',encoding='utf-8') as fh:fh.write('<a id="'+anchor+'"></a>\n### '+anchor+'\n\n'+entry.APPROVAL_BEGIN+'\n'+body+'\n'+entry.APPROVAL_END+'\n\n')
            return str(q)+'#'+anchor
        grant=lambda s,ref:entry.grant_scope(self.ctx,s,ref,synthetic_instance=str(self.inst))
        state=lambda:{g['scope_id']:g['status'] for g in json.loads((self.inst/'runtime.json').read_text()).get('stakeholder_grants',[])}
        # every Layer in the question, the choice (and its description) on the answer line
        ref=source('real-shape','質問 4/4: 次の 3 案件を許可しますか？ L-SYN-A・L-SYN-B・L-SYN-C。\n'
                   '本人の回答: 近所の案件以外の2案件 (Recommended)（選択肢の説明: L-SYN-C を除いた2案件を許可します。）')
        self.expect('grant_source_scope_missing',lambda:grant('L-SYN-B',ref))   # named only in the question
        self.expect('grant_source_scope_missing',lambda:grant('L-SYN-C',ref))   # named in the answer's description, not in the answer
        for half in ('(選択肢の説明: L-SYN-A を許可)','選択肢の説明: L-SYN-A を許可'):   # half-width parenthesis or none
            self.expect('grant_source_scope_missing',lambda:grant('L-SYN-A',source('note-'+str(len(half)),'本人の回答: はい '+half)))
        self.expect('grant_source_scope_missing',lambda:grant('L-SYN-A',source('no-answer','本人: L-SYN-A を許可します。')))   # no answer line at all
        self.expect('grant_source_scope_missing',lambda:grant('L-SYN-A',source('mid-line','質問の続き 本人の回答: L-SYN-A')))   # the label must start the line
        self.assertEqual(state(),{})   # nothing above made a grant
        ok=source('named','質問: どれを許可しますか？ L-SYN-A・L-SYN-B・L-SYN-C\n本人の回答: L-SYN-A と L-SYN-B を許可 (Recommended)（選択肢の説明: L-SYN-C は外す）')
        grant('L-SYN-A',ok);grant('L-SYN-B',source('full-width','本人の回答：L-SYN-B'))   # a full-width colon is the same label
        self.expect('grant_source_scope_missing',lambda:grant('L-SYN-C',ok));self.assertEqual(state(),{'L-SYN-A':'active','L-SYN-B':'active'})
        self.expect('grant_source_scope_missing',lambda:entry.revoke_scope(self.ctx,'L-SYN-B',source('revoke-question','質問: L-SYN-B を外しますか？\n本人の回答: はい'),synthetic_instance=str(self.inst)))
        self.assertEqual(state()['L-SYN-B'],'active')   # a revoke needs the Layer in the answer too
        entry.revoke_scope(self.ctx,'L-SYN-B',source('revoke','本人の回答: L-SYN-B を外す'),synthetic_instance=str(self.inst));self.assertEqual(state()['L-SYN-B'],'revoked')
        self.apply();self.assertTrue(self.values('work-a'))   # the grant made from the answer collects as before
        # a grant made earlier from a source whose answer line names no Layer still collects: only its hash is checked later
        old=source('earlier','質問: L-SYN-C を許可しますか？\n本人の回答: はい (Recommended)（選択肢の説明: L-SYN-C を許可します。）')
        with patch.object(entry,'_answer_words',lambda text:[text]):grant('L-SYN-C',old)   # a looser check
        self.expect('grant_source_scope_missing',lambda:grant('L-SYN-C',old));self.apply();self.assertEqual(self.values('home-c'),['架空 次郎：近所の世話役'])

    def test_g_nothing_but_a_sheet_row_is_adopted_for_a_third_person(self):
        self.three();self.grant('L-SYN-A');self.apply()
        talk=replace(self.ctx,entry='plc-backfill',layer_path=str(self.root/'work-a'));say=lambda ev:entry.apply_for_record(talk,ev,synthetic_instance=str(self.inst))
        src=lambda subject='other',text='架空 太郎：窓口':{'id':'talk-1','author_id':sc.OWNER,'subject':subject,'nature':'assertion','original':text,'location':'L-SYN-A/stakeholders.yaml#S1','date_precision':'unknown','observed_at':None}
        ev=lambda key,**kw:dict({'action':'upsert','key':key,'value':'架空 太郎：窓口','kind':'situation','risk':'third_party','interpretation':'','confirmation':'explicit','purposes':['planning'],'source':src()},**kw)
        # A conversation never writes stakeholder keys, with a sheet-like source or not. The owner's health is
        # refused too while this binding has the health scope off.
        for key,code in (('stakeholder.work.L-SYN-A.S1.relation','reserved_key_namespace'),('stakeholder.work.L-SYN-A.S7.relation','reserved_key_namespace'),
                         ('stakeholder.private.L-SYN-Z.S1.contact','reserved_key_namespace'),('stakeholder.anything','reserved_key_namespace'),('owner.health.sleep','scope_not_enabled')):
            self.expect(code,lambda:say(ev(key)))
            for action in ('change','correct'):self.expect(code,lambda:say(ev(key,action=action,replaces_version=1)))
            for action in ('withdraw','forget'):self.expect(code,lambda:say({'action':action,'key':key,'instruction_source_id':'talk-2'}))
        self.expect('sensitive_content_not_permitted',lambda:say(ev('acquaintance.relation')))   # a third person under an ordinary key: not even a candidate
        self.expect('sensitive_content_not_permitted',lambda:say(ev('acquaintance.relation',risk='low',source=src('owner','架空 太郎：窓口。住所を知っている'),value='住所を知っている')))   # another sensitive matter
        self.expect('sensitive_content_not_permitted',lambda:say(ev('owner.note',risk='sensitive',source=src('owner'))))
        r=entry.resolve_entry(self.ctx,'sheet-apply',synthetic_instance=str(self.inst));store=pk.Store(r.policy,r.caller);good=sheets.build_event('upsert','stakeholder.work.L-SYN-A.S9.relation','架空 九郎：窓口','L-SYN-A','S9','relation',None,'stakeholders.yaml',sc.OWNER,'planning',1)
        for bad,code in ((dict(good,key='acquaintance.relation'),'sheet_key_required'),(dict(good,key='stakeholder.work.L-SYN-B.S1.relation'),'sensitive_content_not_permitted'),(dict(good,confirmation='candidate'),'sheet_row_not_adoptable'),
                         (dict(good,source=dict(good['source'],nature='inference')),'sheet_row_not_adoptable'),(dict(good,value='窓口ではない人'),'sheet_row_not_adoptable'),(dict(good,valid_until='2099-01-01T00:00:00+00:00'),'sheet_row_not_adoptable'),
                         (dict(good,value='住所',source=dict(good['source'],original='住所')),'sheet_row_not_adoptable')):
            self.expect(code,lambda:store.apply(bad,person_ref='abc'))   # the store's own conditions, under the sheet writer too: adopted or nothing
        self.expect('person_ref_mismatch',lambda:store.apply(good));self.expect('invalid_action',lambda:store.apply({'action':'forget','key':good['key'],'instruction_source_id':'x'}))
        body=self.files();self.assertEqual((body.count('"status":"accepted"'),body.count('"status":"candidate"'),self.values('work-a')),(3,0,sorted([self.A1,'定例で会う','架空 花子：窓口'])))
        tampered=(self.inst/'accepted.md');text=tampered.read_text(encoding='utf-8');tampered.write_text(text.replace('"origin":"sheet_collect"','"origin":"conversation"',1),encoding='utf-8')
        self.expect('record_schema_mismatch',lambda:self.consult('work-a'))   # checked again every time the store is loaded
        tampered.write_text(text.replace('"nature":"assertion"','"nature":"inference"',1),encoding='utf-8');self.expect('adopted_provenance_mismatch',lambda:self.consult('work-a'))
        tampered.write_text(text.replace('stakeholder.work.L-SYN-A.S2.relation','stakeholder.work.L-SYN-Q.S2.relation'),encoding='utf-8');self.expect('sensitive_content_not_permitted',lambda:self.consult('work-a'))

    def test_h_change_removal_and_return_follow_the_sheet(self):
        self.three();self.grant('L-SYN-A','L-SYN-B','L-SYN-C');self.apply()
        a=self.root/'work-a/Sheets/stakeholders.yaml';d=package.load(a);d['stakeholders'][0]['role']='相談役';d['stakeholders'][1]['status']='inactive';base.write_yaml(a,d)
        home=package.load(self.root/'home-c/Sheets/stakeholders.yaml');self.rows('home-c',[])
        p=self.apply();s=p['summary'];self.assertEqual((s['change'],s['refresh'],s['remove'],s['store']),(2,2,1,{'accepted':2,'refreshed':2,'removed':1}))
        new=self.A1.replace('決裁者','相談役');self.assertEqual(self.values('work-a'),sorted([new,'定例で会う','架空 花子：窓口（外れた）','架空 太郎：レビューする人']))   # only the current versions
        self.assertEqual({r['value']:r['version'] for r in self.consult('work-a')}[new],2);self.assertIn('"status":"superseded"',self.files())
        self.assertEqual(self.consult('home-c'),[]);self.assertNotIn('次郎',self.files())   # the removed row is gone with its body, from both files
        self.rows('home-c',home['stakeholders']);p=self.apply();self.assertEqual((p['summary']['save'],self.values('home-c')),(1,['架空 次郎：近所の世話役']))   # the row is back: stored again (the key was not blocked)
        d=package.load(a);d['stakeholders'][0]['role']='決裁者';base.write_yaml(a,d);p=self.apply()   # back to an earlier wording: a third version, no conflict
        self.assertEqual((p['summary']['store'],{r['value']:r['version'] for r in self.consult('work-a')}[self.A1]),({'accepted':1,'refreshed':4},3))
        d['stakeholders'][0]['category']='private';base.write_yaml(a,d)   # the row and the Layer now disagree: asked, what is stored is kept
        p=self.apply();self.assertEqual((p['summary']['ask_owner'],p['summary']['kept'],p['summary']['store']),(1,2,{'refreshed':3}))
        for op in ('remove','refresh'):self.expect('row_waits_for_owner' if op=='remove' else 'category_owner_answer_required',lambda:self.sheet('work-a','S1',op=op))   # the entry keeps a row that waits for the owner
        self.assertIn('架空商事',self.files());self.expect('target_not_found',lambda:self.sheet('work-a','S2',op='remove'))   # and a settled, valid row cannot be removed
        self.answers(('L-SYN-A','S1','private'));p=self.apply();self.assertEqual((p['summary']['save'],p['summary']['remove'],p['summary']['store']),(2,2,{'accepted':2,'refreshed':3,'removed':2}))   # moved: the old keys go, the new ones come
        self.assertEqual(self.values('work-a'),['架空 太郎：レビューする人','架空 花子：窓口（外れた）']);self.assertEqual(len(self.values('home-c')),3)
        d['stakeholders'][0].update(category='work',involvement='人事評価に関わる');base.write_yaml(a,d);p=self.apply()   # settled again (the answer no longer counts), and now caught by the word check
        self.assertNotIn('架空商事',self.files());self.assertEqual(sorted(x['verdict'] for x in p['items'] if x['scope_id']=='L-SYN-A' and x['row']=='S1'),['not_handed','remove','remove','save'])
        base.write_yaml(a,{'stakeholders':'broken'});p=self.apply();self.assertEqual((p['summary']['not_read'],p['summary']['remove']),(2,0))   # an unreadable sheet removes nothing
        self.expect('sheet_unavailable',lambda:self.sheet('work-a','S2',op='remove'));self.assertIn('花子',self.files())   # not through the entry either

    def test_i_a_revoked_grant_deletes_the_rows_and_a_new_grant_brings_them_back(self):
        self.three();ref=self.grant('L-SYN-A','L-SYN-C');self.apply();revoke=lambda:entry.revoke_scope(self.ctx,'L-SYN-C',ref,synthetic_instance=str(self.inst))
        with patch.object(pk.Store,'remove_prefixes',side_effect=pk.KnowledgeError('writer_busy')):self.expect('writer_busy',revoke)   # the run stops between the two steps
        state=lambda:{g['scope_id']:g['status'] for g in json.loads((self.inst/'runtime.json').read_text())['stakeholder_grants']}
        self.assertEqual(state()['L-SYN-C'],'revoking');self.assertIn('次郎',self.files())
        self.assertEqual((self.consult('home-c'),len(self.values('work-a')),len(self.as_plan())),([],3,3))   # no longer selected, and the store still loads
        self.expect('grant_revoking',lambda:self.sheet('home-c','S1',op='refresh'));self.expect('grant_revoking',lambda:entry.grant_scope(self.ctx,'L-SYN-C',ref,synthetic_instance=str(self.inst)))
        out=revoke();self.assertEqual((out['affected_count'],state()['L-SYN-C']),(1,'revoked'));self.assertNotIn('次郎',self.files())   # called again: finished
        self.expect('grant_not_found',revoke);self.expect('scope_not_granted',lambda:self.sheet('home-c','S1'));self.expect('scope_not_granted',lambda:self.sheet('home-c','S1',op='remove'))
        p=self.apply();self.assertEqual((p['summary']['rows_not_granted'],p['summary']['store'],self.consult('home-c')),(2,{'refreshed':3},[]))
        self.grant('L-SYN-C');self.assertEqual((self.apply()['summary']['save'],self.values('home-c')),(1,['架空 次郎：近所の世話役']))
        history=json.loads((self.inst/'runtime.json').read_text())['stakeholder_grant_history'];self.assertEqual([(g['scope_id'],g['status']) for g in history],[('L-SYN-C','revoked')])
        real=entry._grants   # a grant taken back between the entry's check and the store's lock is seen under the lock
        with patch.object(entry,'_grants',side_effect=lambda data:[dict(g,status='revoking') if g['scope_id']=='L-SYN-A' and entry._grants.call_count>1 else g for g in real(data)]):
            self.expect('grant_revoking',lambda:self.sheet('work-a','S2',op='refresh'))

    def test_j_forget_works_by_person_across_layers_and_rows(self):
        self.three();self.grant('L-SYN-A','L-SYN-B','L-SYN-C');self.apply();self.assertIn('太郎',self.files())
        out=entry.forget_person(self.ctx,' 架空　太郎 ','owner-forget-1',synthetic_instance=str(self.inst));self.assertEqual((out['affected_count'],out['status']),(3,'forgotten'))   # A: relation and contact, B: relation
        self.assertNotIn('太郎',json.dumps(out,ensure_ascii=False)+self.files());self.assertEqual((self.values('work-a'),self.values('home-c')),(['架空 花子：窓口'],['架空 次郎：近所の世話役']))
        self.rows('home-c',package.load(self.root/'home-c/Sheets/stakeholders.yaml')['stakeholders']+[person(7,'架空太郎',role='別の立場',category='private')])   # the same person in another Layer under another row id
        p=self.apply();self.assertEqual((p['summary']['forgotten_person'],p['summary']['save'],p['summary']['store']),(3,0,{'refreshed':2}));self.assertNotIn('太郎',self.files())
        for layer,row in (('work-a','S1'),('work-b','S1'),('home-c','S7')):self.expect('person_forgotten',lambda:self.sheet(layer,row))   # the store refuses on its own
        listed=entry.list_for_sheet_collect(self.ctx,synthetic_instance=str(self.inst));self.assertEqual(listed['blocked_persons'],[sheets.person_ref('架空太郎')]);self.assertNotIn('太郎',json.dumps(listed,ensure_ascii=False))
        self.assertEqual(entry.forget_person(self.ctx,'架空 太郎','owner-forget-2',synthetic_instance=str(self.inst))['affected_count'],0)
        self.expect('entry_action_not_permitted',lambda:entry.forget_person(replace(self.ctx,entry='plc-backfill'),'架空 花子','x',synthetic_instance=str(self.inst)))

    def test_k_each_consult_reads_only_its_category(self):
        self.three();self.layer('biz-secret','L-SYN-S',[person(1,'架空 五郎')],goal='個人情報の整理')   # classification: business, with a confidential word in its Goal
        self.layer('n','L-SYN-N',[person(1,'架空 四郎',category='work')],affiliation=None);self.layer('secret-n','L-SYN-M',[person(1,'架空 八郎')],affiliation=None,goal='個人情報の整理')
        self.grant('L-SYN-A','L-SYN-B','L-SYN-C','L-SYN-S','L-SYN-N','L-SYN-M');self.apply()
        self.assertEqual([sheets.consult_category(self.root/n) for n in ('work-a','home-c','biz-secret','n','secret-n')]+[sheets.consult_category(None)],['work','private','work','undecided','private','undecided'])
        say=lambda layer,value,key:entry.apply_for_record(entry.CurrentContext('04-operation','owner_private','planning','claude-code','synthetic','synthetic record',True,layer_path=None if layer is None else str(self.root/layer)),
            {'action':'upsert','key':key,'value':value,'kind':'preference','risk':'low','confirmation':'explicit','interpretation':'','purposes':['planning'],
             'source':{'id':'talk-'+key,'author_id':sc.OWNER,'subject':'owner','nature':'assertion','original':'I prefer '+value,'location':'synthetic','date_precision':'unknown','observed_at':None}},synthetic_instance=str(self.inst))
        say('work-a','mornings','pref.work');say('home-c','evenings','pref.home');say(None,'quiet','pref.none')
        r=entry.resolve_entry(replace(self.ctx,entry='plc-backfill',owner_present=False),'upsert',synthetic_instance=str(self.inst))   # an earlier record: no readable_in
        pk.Store(r.policy,replace(r.caller,consult_category=None)).apply({'key':'pref.old','value':'tea','kind':'preference','risk':'low','confirmation':'explicit','interpretation':'','purposes':['planning'],
             'source':{'id':'talk-old','author_id':sc.OWNER,'subject':'owner','nature':'assertion','original':'I prefer tea','location':'synthetic','date_precision':'unknown','observed_at':None}})
        work=['mornings','tea',self.A1,'定例で会う','架空 花子：窓口','架空 太郎：レビューする人','架空 四郎：窓口'];private=['evenings','quiet','tea','架空 次郎：近所の世話役','架空 五郎：窓口','架空 八郎：窓口']
        self.assertEqual(self.values('work-a'),sorted(work));self.assertEqual(self.values('home-c'),sorted(private))
        self.assertEqual(self.values('biz-secret'),sorted(work))   # a business Layer with a confidential word is a work consult: its own (private) rows and the home rows are not read
        self.assertEqual((self.values('n'),self.values(None)),(['tea'],['tea']));self.assertEqual(self.values('secret-n'),sorted(private))
        self.assertEqual(self.as_plan(),sorted(set(work+private)))   # the planning consult reads both
        manage=lambda layer:entry.list_for_manage(entry.CurrentContext('plc-consult','owner_private','planning','claude-code','synthetic','synthetic manage',True,layer_path=None if layer is None else str(self.root/layer)),synthetic_instance=str(self.inst))
        m=manage('work-a');self.assertEqual((sorted(v['value'] for v in m['records']),m['unreadable_count']),(['mornings','tea'],10));self.assertNotIn('架空',json.dumps(m,ensure_ascii=False))   # a sheet row (its old versions and expired ones too) is only counted
        m=manage(None);self.assertEqual(([v['value'] for v in m['records']],m['unreadable_count']),(['tea'],11))
        self.expect('entry_action_not_permitted',lambda:entry.list_for_manage(self.ctx,synthetic_instance=str(self.inst)))
        with patch.object(entry,'runtime_path') as routing:
            for change in ({'boundary':'company'},{'boundary':'shared'},{'boundary':'unknown'},{'explicit_ban':True},{'entry':'plc-next'}):
                with self.assertRaises(pk.KnowledgeError):entry.select_for_consult(entry.CurrentContext(**{'entry':'plc-consult','boundary':'owner_private','purpose':'planning','processing_destination':'claude-code','data_kind':'synthetic','context_provenance':'x','bootstrap_allowed':True,'layer_path':str(self.root/'work-a'),**change}),synthetic_instance=str(self.inst))
            routing.assert_not_called()   # company / shared / unknown / banned / plc-next: the settings are not read either

    def test_l_a_row_is_read_for_90_days_from_its_last_collection(self):
        self.inst=self.base/'long';sc.init(self.inst,days=300);self.root=self.inst/'layers'   # a binding that outlives the rows
        self.three();self.grant('L-SYN-A');now=datetime.now(timezone.utc);at=lambda d:(lambda:now+timedelta(days=d));self.apply()
        self.assertEqual((len(self.values('work-a',clock=at(89))),self.values('work-a',clock=at(91))),(3,[]))
        p=sc.apply(self.root,self.ctx,instance=self.inst,clock=at(60));self.assertEqual(p['summary']['store'],{'refreshed':3})   # collected again on day 60
        self.assertEqual((len(self.values('work-a',clock=at(149))),self.values('work-a',clock=at(151))),(3,[]));self.assertEqual({r['version'] for r in self.consult('work-a',clock=at(100))},{1})

    def test_m_rebind_scopes_period_and_destinations(self):
        self.three();self.grant('L-SYN-A');self.apply();runtime=self.inst/'runtime.json';now=datetime.now(timezone.utc);source=str(self.inst/sc.SOURCES)+'#bootstrap'
        talk=entry.CurrentContext('plc-consult','owner_private','planning','claude-code','synthetic','synthetic rebind',True,layer_path=str(self.root/'work-a'))
        rebind=lambda scope,clock=None:entry.rebind_operator(talk,source,entry.sha(runtime.read_bytes()),scope,synthetic_instance=str(self.inst),clock=clock)
        until=lambda d:(now+timedelta(days=d)).isoformat();files=self.files()
        self.expect('scope_records_remain',lambda:rebind({'stakeholder_sheet':False,'processing_destinations':['claude-code'],'expires_at':until(30)}))   # rows are still there
        self.expect('binding_period_invalid',lambda:rebind({'stakeholder_sheet':True,'processing_destinations':['claude-code'],'expires_at':until(400)}));self.expect('binding_period_invalid',lambda:rebind({'stakeholder_sheet':True}))
        self.expect('source_scope_mismatch',lambda:rebind({'stakeholder_sheet':True,'processing_destinations':['other-ai'],'expires_at':until(30)}))
        out=rebind({'stakeholder_sheet':True,'processing_destinations':['claude-code'],'expires_at':until(100)});self.assertTrue(out['store_files_unchanged']);self.assertEqual(files,self.files())
        self.assertEqual(len(self.values('work-a')),3);self.expect('processing_destination_mismatch',lambda:self.consult('work-a',**{}) if False else entry.select_for_consult(replace(talk,processing_destination='current-codex'),synthetic_instance=str(self.inst)))
        self.assertEqual(len(self.values('work-a',clock=lambda:now+timedelta(days=80))),3);self.expect('permission_expired',lambda:self.consult('work-a',clock=lambda:now+timedelta(days=101)))   # the new period, and held after it
        data=json.loads(runtime.read_text());self.assertEqual((len(data['binding_history']),data['binding_history'][0]['operator_binding']['schema_version'],[g['status'] for g in data['stakeholder_grants']]),(1,3,['active']))
        ref=sc.grant_source(self.inst,['stakeholder_sheet'],anchor='purge');out=entry.purge_scope(self.ctx,'stakeholder_sheet',ref,synthetic_instance=str(self.inst));self.assertEqual(out['affected_count'],3);self.assertNotIn('架空',self.files())
        rebind({'stakeholder_sheet':False,'processing_destinations':['claude-code'],'expires_at':until(30)});self.expect('entry_not_in_scope',lambda:self.plan());self.assertEqual(self.consult('work-a'),[])   # the sheet scope is off: the sheet entry is closed
        data=json.loads(runtime.read_text());old=data['operator_binding'];old['schema_version']=2;runtime.write_text(json.dumps(data));runtime.chmod(0o600)   # an earlier binding
        self.expect('rebind_required',lambda:self.consult('work-a'));rebind({'stakeholder_sheet':True,'processing_destinations':['claude-code','current-codex'],'expires_at':until(30)})
        self.assertEqual([g['status'] for g in json.loads(runtime.read_text())['stakeholder_grants']],['revoked']);self.assertEqual(self.apply()['summary']['rows_not_granted'],4)   # the grants ended with the scope: the owner grants anew
        self.grant('L-SYN-A');self.assertEqual((self.apply()['summary']['store'],len(self.values('work-a'))),({'accepted':3},3))
        real=sheets.read_row
        def between(*a):   # a rebind lands after the entry's own checks and before the store's lock
            rebind({'stakeholder_sheet':True,'processing_destinations':['claude-code'],'expires_at':until(20)});return real(*a)
        with patch.object(sheets,'read_row',side_effect=between):self.expect('runtime_concurrent_change',lambda:self.sheet('work-a','S2',op='refresh'))
        with (self.inst/pk.LOCK).open('rb') as lock:   # and while a store write holds the lock, a rebind does not start
            __import__('fcntl').flock(lock,__import__('fcntl').LOCK_EX|__import__('fcntl').LOCK_NB);self.expect('concurrent_writer',lambda:rebind({'stakeholder_sheet':True,'processing_destinations':['claude-code'],'expires_at':until(20)}))

    def test_n_no_path_to_the_real_store(self):
        self.three();self.assertEqual(Path(sc.REAL_ROOT),Path(entry.real_root()));self.assertTrue(Path(sc.REAL_ROOT).is_relative_to(Path.home()))
        fake=self.base/'Real'/'AI-PLC';keep=sc.REAL_ROOT;sc.REAL_ROOT=fake   # the real value is never used from here on
        try:
            firm=Path('/System/Volumes/Data'+str(fake))
            for exists in (False,True):
                if exists:fake.mkdir(parents=True)
                for bad in (fake,fake/'personal-knowledge',fake/'personal-knowledge'/'x',fake.parent,self.base/'real'/'ai-plc'/'y',self.base/'REAL'/'AI-PLC'/'z',fake/'..'/'AI-PLC'/'q',firm/'x',firm):
                    with self.subTest(bad=str(bad),exists=exists):
                        with self.assertRaises(ValueError):sc.init(bad)
                        with self.assertRaises(ValueError):sc.apply(self.root,self.ctx,instance=bad)
                        self.assertTrue(sc.near_real_store(bad))
            link=self.base/'link';link.symlink_to(fake)
            with self.assertRaises(ValueError):sc.init(link/'x')
            self.assertEqual(list(fake.iterdir()),[])
            out=fake/'personal-knowledge-plan.json'
            self.assertEqual(sc.main(['plan','--root',str(self.root),'--synthetic-instance',str(self.inst),'--owner-present','--out',str(out)]),1);self.assertFalse(out.exists())
        finally:sc.REAL_ROOT=keep
        for outside in (Path.home()/'stakeholder_collect_never_made',sc.REPO/'never_made',Path('/')):   # only under the temporary folder
            with self.assertRaises(ValueError):sc.init(outside)
        self.assertFalse((Path.home()/'stakeholder_collect_never_made').exists() or (sc.REPO/'never_made').exists())
        plain=self.base/'plain';plain.mkdir()
        with self.assertRaises(ValueError) as cm:sc.apply(self.root,self.ctx,instance=plain)
        self.assertIn('marker',str(cm.exception));self.assertEqual(list(plain.iterdir()),[])
        with self.assertRaises(ValueError):sc.plan(self.base,self.ctx,instance=self.inst)   # Layers outside <instance>/layers are not read
        fake_home=self.base/'home';fake_home.mkdir();keep_tmp=tempfile.tempdir;keep_env=os.environ.get('TMPDIR');roots=sc.temp_roots()   # $TMPDIR is not the allow-list
        try:
            tempfile.tempdir=str(fake_home);os.environ['TMPDIR']=str(sc.REPO)
            for bad in (sc.REPO/'never_made',Path.home()/'stakeholder_collect_never_made'):
                with self.assertRaises(ValueError):sc.init(bad)
                self.assertFalse(bad.exists())
            self.assertTrue(roots);self.assertEqual(sc.temp_roots(),roots);self.only_fixed_places(roots)
        finally:
            tempfile.tempdir=keep_tmp
            if keep_env is None:os.environ.pop('TMPDIR',None)
            else:os.environ['TMPDIR']=keep_env
        src=(METHOD/'stakeholder_collect.py').read_text(encoding='utf-8')
        self.assertEqual([m for m in ('.claude/wiki','accepted.md','pk.Store(policy','store.apply(','._load(') if m in src.replace('pk.Store(policy, pk.Caller(OWNER','')],[])   # the store is reached only through the entry (init makes the empty synthetic one)

    def only_fixed_places(self,roots):   # the places temp_roots() names, as real paths (/var/folders is macOS, /var/tmp the others)
        fixed=[sc._canon(p) for p in ('/private/tmp','/tmp','/var/tmp')];folders=sc._canon('/var/folders')
        self.assertEqual([r for r in roots if r not in fixed and not r.is_relative_to(folders)],[])
    def test_n_temporary_folders_where_macos_has_no_say(self):   # other systems do not know the macOS name: /var/tmp is used instead
        var=sc._canon('/var/tmp')
        for error in (OSError,ValueError):
            with self.subTest(error=error.__name__),patch.object(sc.os,'confstr',side_effect=error):
                roots=sc.temp_roots();self.only_fixed_places(roots);self.assertFalse([r for r in roots if r.is_relative_to(sc._canon('/var/folders'))])
                if var.is_dir() and not any(Path(k).is_relative_to(var) for k in (sc._canon(sc.REPO),sc._canon(sc.REAL_ROOT))):
                    self.assertIn(var,roots);self.assertEqual(sc._instance(var/'never_made'),var/'never_made')   # the path is only checked: nothing is made

    def test_o_a_real_run_prints_no_body_and_is_never_written(self):
        self.three();self.grant('L-SYN-A','L-SYN-B');p=self.apply();shown=sc.without_bodies(p);text=json.dumps(shown,ensure_ascii=False)
        for gone in ('架空','定例','sentence','sha256','person_ref','work-a','stakeholder.','"key"','"layer"','"root"'):self.assertNotIn(gone,text)
        self.assertEqual(sorted({k for x in shown['items'] for k in x}),['category','field','reason','row','scope_id','store','verdict']);self.assertEqual(shown['summary'],p['summary'])
        with patch.object(entry,'runtime_path') as routing:   # the argument checks stop before anything of the real store is looked at
            for bad in (['plan','--root',str(self.root),'--real'],['apply','--root',str(self.root),'--real','--destination','claude-code','--out',str(self.base/'o.json')],
                        ['plan','--root',str(self.root),'--real','--destination','claude-code','--synthetic-instance',str(self.inst)],['plan','--root',str(self.root)],['init','--real','--synthetic-instance',str(self.base/'x')]):
                self.assertEqual(sc.main(bad),1)
            routing.assert_not_called()
        self.assertFalse((self.base/'o.json').exists())
        flow=self.base/'Flow';flow.mkdir()   # stands in for the project's Flow/ (this repository has none); the answers file is a stand-in too
        with patch.object(entry,'REAL_LAYER_ROOT',flow),patch.object(entry,'answers_path',return_value=self.base/'no-answers.yaml'),\
             patch.object(entry,'runtime_path',side_effect=pk.KnowledgeError('synthetic_stand_in_for_real')) as routing:   # a real run asks the entry with a real context; here it is stopped at the door
            self.assertEqual(sc.main(['plan','--root',str(entry.REAL_LAYER_ROOT),'--real','--destination','claude-code','--owner-present']),1)
            self.assertEqual(sc.main(['plan','--root',str(entry.REAL_LAYER_ROOT),'--real','--destination','claude-code']),1)   # without the owner: refused before the settings
            self.assertEqual(routing.call_count,1);self.assertEqual((routing.call_args[0][0].data_kind,routing.call_args[0][0].real_profile_allowed,routing.call_args[0][1]),('real',True,None))

    def test_p_cli(self):
        self.three();self.grant('L-SYN-A','L-SYN-B','L-SYN-C');run=lambda *a:subprocess.run([sys.executable,'-B',str(METHOD/'stakeholder_collect.py'),*a],capture_output=True,text=True)
        on=('--root',str(self.root),'--synthetic-instance',str(self.inst),'--owner-present')
        r=run('plan',*on);self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)['summary']['save'],5)
        for a in (('plan',),('apply','--root',str(self.root)),('init',),('plan','--root',str(self.root),'--synthetic-instance',str(self.inst))):   # the last: the owner is not there
            r=run(*a);self.assertEqual(r.returncode,1);self.assertFalse(json.loads(r.stdout)['pass'])
        self.assertIn('owner_presence_required',r.stdout)
        out=self.base/'plan.json';r=run('apply',*on,'--out',str(out));self.assertEqual(json.loads(r.stdout)['summary']['store'],{'accepted':5})
        r=run('plan',*on);self.assertEqual(json.loads(r.stdout)['summary']['refresh'],5)
        other=self.base/'ci';self.assertEqual(run('init','--synthetic-instance',str(other)).returncode,0);self.assertEqual(run('init','--synthetic-instance',str(other)).returncode,1)
        req={'current_context':{'entry':'sheet-collect','boundary':'owner_private','purpose':'planning','processing_destination':'claude-code','data_kind':'synthetic','context_provenance':'cli','bootstrap_allowed':True,'owner_present':True},'action':'sheet-list'}
        r=subprocess.run([sys.executable,'-B',str(PK.parent/'personal_knowledge_entry.py'),'--synthetic-instance',str(self.inst)],input=json.dumps(req),capture_output=True,text=True)
        listed=json.loads(r.stdout);self.assertEqual((listed['ok'],len(listed['records']),listed['blocked_persons'],sorted(listed['records'][0])),(True,5,0,['current','key','status','version']));self.assertNotIn('架空',r.stdout)   # the entry's own CLI: keys and versions only

    def test_q_apply_keeps_the_record_id_a_consult_reads(self):   # trace a row from collect to consult by id
        self.three();self.grant('L-SYN-A','L-SYN-C')
        p=self.apply();row=next(x for x in p['items'] if (x['scope_id'],x['row'],x['field'])==('L-SYN-A','S1','relation'))
        a1=next(r for r in self.consult('work-a') if r['value']==self.A1)
        self.assertEqual((row['store']['status'],row['store']['id'],row['store']['version'],type(row['store']['revision'])),('accepted',a1['id'],1,int))
        again=self.apply();row2=next(x for x in again['items'] if (x['scope_id'],x['row'],x['field'])==('L-SYN-A','S1','relation'))
        self.assertEqual((row2['store']['status'],row2['store']['id'],row2['store']['version']),('refreshed',a1['id'],1))   # refresh: the same record
        self.assertGreater(row2['store']['revision'],row['store']['revision'])
        self.assertTrue(all('key' not in x['store'] for x in again['items'] if 'store' in x))   # the store's key is not kept in the plan

    def test_r_nudge_reads_the_run_log_and_sheets_only(self):   # ask the owner again, never by touching the store
        self.three();self.grant('L-SYN-A','L-SYN-C');p=self.apply();line=sc.run_line(p)
        self.assertEqual((sorted(line),line['scopes'],line['store']),(['at','date','rows_not_granted','scopes','store'],['L-SYN-A','L-SYN-C'],{'accepted':4}))
        log=self.base/'runs.jsonl';sc.log_run(p,log=log);text=log.read_text(encoding='utf-8')
        for gone in ('架空','定例','stakeholder.','sha256','"key"'):self.assertNotIn(gone,text)
        day=line['date'];later=lambda n:(sc.datetime.fromisoformat(day)+sc.timedelta(days=n)).date().isoformat()
        with patch.object(entry,'list_for_sheet_collect',side_effect=AssertionError('store')),patch.object(entry,'runtime_path',side_effect=AssertionError('store')):
            quiet=sc.nudge(self.root,log=log,today=later(10))
            self.assertEqual((quiet['nudge'],quiet['days'],quiet['expires_in_days'],quiet['changed_rows'],quiet['reason']),(False,10,80,0,'none'));self.assertNotIn('message',quiet)
            old=sc.nudge(self.root,log=log,today=later(60));self.assertEqual((old['nudge'],old['reason']),(True,'days'));self.assertIn('集めますか',old['message'])
            sheet=next(sh for lay in sc.sheets.layers_under(self.root) if sc.sheets.scope_of(lay)=='L-SYN-A' for sh in [sc.sheets.rows_of(lay)[0]])
            sheet.write_text(sheet.read_text(encoding='utf-8').replace('2026-11-01','2099-01-01',1),encoding='utf-8');sc.sheets.clear_cache()
            moved=sc.nudge(self.root,log=log,today=later(10));self.assertEqual((moved['nudge'],moved['changed_rows'],moved['reason']),(True,1,'changed_rows'))
            self.assertNotIn('架空',json.dumps(moved,ensure_ascii=False))
            never=sc.nudge(self.root,log=self.base/'none.jsonl');self.assertEqual((never['nudge'],never['reason']),(True,'never_collected'))
        with patch.object(sc,'RUN_LOG',self.base/'not-set-up'/'runs.jsonl'):self.assertEqual((lambda r:(r['nudge'],r['reason']))(sc.nudge(self.root)),(False,'not_set_up'))   # never set up here: nothing is asked
        self.assertEqual(sc.main(['nudge','--root',str(self.root),'--real']),1)   # nudge never takes the store's arguments

    def test_t_a_layer_kept_to_a_local_llm_is_never_collected(self):
        self.three();self.grant('L-SYN-A','L-SYN-B');q=self.root/'work-a/intent.yaml';q.write_text(q.read_text()+'content_handling: local-only\n');sheets.clear_cache()
        p=self.apply();self.assertEqual({x['scope_id'] for x in p['items']},{'L-SYN-B'});self.assertNotIn('架空商事',self.files())
        self.assertIn('local-only',next(x['skipped'] for x in p['layers'] if x['scope_id']=='L-SYN-A'))
    def test_u_a_shared_secret_is_not_handed_over(self):
        self.layer('work-a','L-SYN-A',[person(1,'架空 太郎',category='work',contact='受付で合言葉は「さくら」と言う'),person(2,'架空 花子',category='work',involvement='合い 言葉を決める')]);self.grant('L-SYN-A')
        v={(x['row'],x['field']):x['verdict'] for x in self.apply()['items']};self.assertEqual((v[('S1','contact')],v[('S2','relation')],v[('S1','relation')]),('not_handed','not_handed','save'));self.assertNotIn('さくら',self.files())
    def test_v_a_store_never_set_up_is_answered_with_what_to_do(self):
        import io
        flow=self.base/'Flow';flow.mkdir();home=self.base/'home';home.mkdir()
        with patch.dict(os.environ,{'HOME':str(home)}),patch.object(entry,'REAL_LAYER_ROOT',flow):
            for action in ('plan','apply'):
                out=io.StringIO()
                with patch('sys.stdout',out):code=sc.main([action,'--root',str(flow),'--real','--destination','claude-code','--owner-present'])
                r=json.loads(out.getvalue());self.assertEqual(code,1);self.assertIn('--stakeholder-sheet',r['message']);self.assertIn('/pm-stakeholder',r['message'])
        self.assertEqual(list(home.rglob('*')),[])   # nothing is made

    def test_s_a_real_apply_leaves_one_line_or_says_why_not(self):   # the main path of a real apply
        stand_in=Path(sc.RUN_LOG);self.assertTrue(stand_in.is_relative_to(FAKE_HOME.name))   # never the user's own log
        self.addCleanup(lambda:self.assertFalse(stand_in.exists()))   # each run below names its own log
        self.three();self.grant('L-SYN-A','L-SYN-C');p=self.apply();log=self.base/'runs.jsonl'
        argv=['apply','--root',str(entry.REAL_LAYER_ROOT),'--real','--destination','claude-code','--owner-present']
        def run(result,where):
            out=__import__('io').StringIO()
            with patch.object(sc,'apply',return_value=result),patch.object(sc,'RUN_LOG',where),patch('sys.stdout',out):
                code=sc.main(argv)
            return code,json.loads(out.getvalue())
        code,shown=run(p,log);self.assertEqual((code,shown['run_log'],shown['summary']['store']),(0,'written',{'accepted':4}))
        self.assertEqual(len(log.read_text(encoding='utf-8').splitlines()),1);self.assertNotIn('架空',log.read_text(encoding='utf-8'))
        none=json.loads(json.dumps(p));none['summary']['store']={'refused':4}
        code,shown=run(none,log);self.assertEqual((code,shown['run_log']),(0,'skipped: nothing was adopted or refreshed'));self.assertEqual(len(log.read_text(encoding='utf-8').splitlines()),1)
        code,shown=run(p,self.base/'missing'/'runs.jsonl');self.assertEqual((code,shown['run_log'],shown['summary']['store']),(0,'failed: ValueError',{'accepted':4}))   # the answer stays
        with open(log,'a',encoding='utf-8') as fh:fh.write(json.dumps({'date':'2099-01-01','scopes':['L-SYN-A'],'store':{'refused':1}})+'\n')
        self.assertEqual(sc.last_run(log)['store'],{'accepted':4})   # a line that kept nothing alive is not the last run

if __name__=='__main__':unittest.main()
