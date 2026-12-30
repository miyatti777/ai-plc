"""pm- operations on single items inside the AIPM boxes.

The AI-PLC Stages are the outer commands (they build the boxes); pm-issue / pm-hypothesis / pm-todo act on one item
inside the registers (registers/ of box_root_v1 / nested_v1, directly in Sheets/ for sheets_v1). Every write is tried in place: the target file's bytes and times are kept, the registers check of
validate (E_REGISTERS) is taken before and after as a set of (code, path, message), and the file is put back when a new
item appears or apply is not given (so the trial sees the same repo root and sources as the real Layer). Human decisions (resolved, owner/decider judgements, acceptance) are never made here:
resolve/close need a receipt or decision record given by the caller, and owner/decider judgements stay with judge.
"""
import copy, os, re
from datetime import date, datetime
from pathlib import Path
import yaml
from package import build_contract, load, registers_contract, rewrite_loss, safe_path, select
from package import addon_selector as _addon_selector, LEGACY_COURSE, FLAT_LAYOUTS
import light   # imported at load time (another tool may load ops with this folder on sys.path only while loading)
import local_only   # the mark that keeps a Layer's content to a local LLM (same load-time rule as light)
import backfill_light   # writeback_text / _only_wbs_added for wbs.add (it does not import ops; same load-time rule as light)

READS={'init.status','issue.map','hypothesis.impact','todo.overdue','capture.context','capture.check','persona.revise','story.revise','today.pick','sheets.status','sheets.overview','stakeholder.list','question.material','question.coverage','mvp.material','mvp.coverage'}   # capture/persona/story/today never write
STOP_IN_SAVED={'issue.add','issue.split','issue.propose','hypothesis.add','hypothesis.propose','todo.add','todo.link','wbs.add','wbs.move','sheets.refresh','stakeholder.add','stakeholder.update','question.add','question.update','mvp.add','mvp.update','mvp.link'}   # (resolve, close, todo.move, question.decide, question.skip, mvp.move, mvp.skip stay)
WRITES={'sheets.batch','sheets.sweep','issue.add','issue.split','issue.propose','issue.close','issue.resolve','hypothesis.add','hypothesis.propose','todo.add','todo.move','todo.link','wbs.add','wbs.move','sheets.refresh','stakeholder.add','stakeholder.update','question.add','question.update','question.decide','question.skip','mvp.add','mvp.update','mvp.move','mvp.link','mvp.skip'}
UNKNOWN='[unknown]'

def check(layer):
    """Whether pm- may act on this Layer. selected / unselected (no write, reason) / held (selection held or broken)."""
    layer=Path(layer).absolute()
    try:chosen=select(layer);kind=_light_kind(layer)
    except ValueError as ex:return {'route':'held','pass':False,'reason':str(ex)}
    if kind is not None and (not chosen or 'registers_contract_version' not in build_contract(layer)):
        return _light_check(layer,kind)   # AIPM ライトモード, or the two sheets added to an aipm Layer
    if not chosen:return {'route':'unselected','reason':'AIPM is not selected in this Layer (pm- acts only on Layers that selected AIPM; to switch midway see pm-init)'}
    c=build_contract(layer)
    if 'registers_contract_version' not in c:return {'route':'unselected','reason':'aipm.registers is not selected'}
    root=safe_path(layer,c['package_root']);rc=registers_contract(c)
    missing=[s['path'] for s in rc['files'].values() if not safe_path(root,s['path']).is_file()]
    if missing:return {'route':'held','pass':False,'reason':'registers files missing (run package.py init first): '+', '.join(missing)}
    return {'route':'selected','scope_id':c.get('scope_id')}

LIGHT_OPS={'check','todo.add','todo.move','todo.link','todo.overdue','wbs.add','wbs.move','sheets.status','sheets.overview','sheets.refresh','sheets.batch','sheets.sweep','stakeholder.list','stakeholder.add','stakeholder.update'}   # the light sheets hold todo, wbs and (registers contract v5) stakeholders

def _light_kind(layer):
    """kind of the light sheets in the Layer (light.LIGHT_KIND / light.SHEETS_KIND) or None. A held selection raises."""
    try:kind=light.record(layer)[0]
    except (OSError,yaml.YAMLError) as ex:raise ValueError('light box record unreadable: '+str(ex)) from ex   # held, not a traceback
    m=light.method(layer)[0]
    if kind is None:return light.LIGHT_KIND+'_missing' if m==light.LIGHT else None
    if kind==light.LIGHT_KIND and m!=light.LIGHT:return None   # a leftover record does not make a Layer light
    if kind==light.SHEETS_KIND and m!='aipm':return None
    return kind

def _light_check(layer,kind):
    if kind.endswith('_missing'):return {'route':'held','pass':False,'reason':'AIPM ライトモード is selected but its box is missing (run package.py init --light)'}
    try:_,rc,files=light.contract(layer)
    except ValueError as ex:return {'route':'held','pass':False,'reason':str(ex)}
    missing=[str(q.relative_to(layer)) for q in files.values() if not q.is_file()]
    if missing:return {'route':'held','pass':False,'reason':'light sheets missing: '+', '.join(missing)}
    return {'route':'selected','scope_id':load(safe_path(layer,'intent.yaml')).get('scope_id'),'light':kind}

def _text(v):
    if isinstance(v,(date,datetime)):return v.isoformat()
    return v

def _input(layer,path,allowed,required=()):
    if path is None:
        if required:raise ValueError('--input is required')
        return {}
    d=dict(path) if isinstance(path,dict) else load(safe_path(layer,path))   # a map: sheets.overview and sheets.batch pass one, to the ops they call (the CLI always gives a path)
    if d is None:d={}
    if not isinstance(d,dict):raise ValueError('input must be a map')
    extra=[k for k in d if k not in allowed]
    if extra:raise ValueError('unknown input key: '+', '.join(map(str,extra)))
    for k in required:
        if d.get(k) in (None,'',[]):raise ValueError('input '+k+' is required')
    return {k:_text(v) for k,v in d.items()}

def _next_id(rows,prefix):
    n=[int(m.group(1)) for r in rows if isinstance(r,dict) for m in [re.fullmatch(prefix+r'(\d+)',str(r.get('id','')))] if m]
    return prefix+str(max(n,default=0)+1)

def _row(rows,rid,kind):
    hit=[r for r in rows if isinstance(r,dict) and r.get('id')==rid]
    if len(hit)!=1:raise ValueError(kind+' not found: '+str(rid))
    return hit[0]

def _registers_problems(layer):
    from validate_package import validate
    if _light_kind(layer)==light.LIGHT_KIND and not select(layer):r=light.validate(layer)
    else:
        c=build_contract(layer);r=validate(safe_path(layer,c['package_root']),phase='prearchive',layer=layer)
        if _light_kind(layer)==light.SHEETS_KIND and 'registers_contract_version' not in c:
            return {(e['code'],e['path'],e['message']) for e in r['errors'] if e['code'] in ('E_REGISTERS','E_LIGHT')}
    return {(e['code'],e['path'],e['message']) for e in r['errors'] if e['code'] in ('E_REGISTERS','E_LIGHT')}

def _files(layer,beside=True):
    """beside=False: the box's own registers only (register_edits: the sheet placed beside is not one of the saved registers)."""
    kind=_light_kind(layer)
    if kind in (light.LIGHT_KIND,light.SHEETS_KIND) and (not select(layer) or 'registers_contract_version' not in build_contract(layer)):
        return light.contract(layer)
    c=build_contract(layer);root=safe_path(layer,c['package_root']);rc=registers_contract(c)
    files={k:safe_path(root,s['path']) for k,s in rc['files'].items()}
    if beside:   # the stakeholders sheet placed beside the registers of an older contract
        try:side=_beside(layer)
        except (ValueError,OSError,yaml.YAMLError):side=None   # a broken record stops the stakeholder ops only (run); the other ops go on
        if side is not None:rc=copy.deepcopy(rc);rc['files']['stakeholders']=side['spec'];files['stakeholders']=side['path']
        try:qside=_beside(layer,'questions')   # the question sheet placed beside the registers (contract v6 and older)
        except (ValueError,OSError,yaml.YAMLError):qside=None   # a broken record stops the question ops only (run)
        if qside is not None:rc=copy.deepcopy(rc);rc['files']['questions']=qside['spec'];files['questions']=qside['path']
        try:mside=_beside(layer,'mvps')   # the MVP sheet placed beside the registers (contract v7 and older)
        except (ValueError,OSError,yaml.YAMLError):mside=None   # a broken record stops the mvp ops only (run)
        if mside is not None:rc=copy.deepcopy(rc);rc['files']['mvps']=mside['spec'];files['mvps']=mside['path']
    return c,rc,files

def _beside(layer,sheet='stakeholders'):
    import side_sheet
    return side_sheet.read(layer,sheet=sheet)

def _dump(path,data):path.write_text(yaml.safe_dump(data,allow_unicode=True,sort_keys=False))

# ---- issue -------------------------------------------------------------------------------------------------------------
ISSUE_NEW=('question','priority','owner','due','parent','sources')

def _new_issue(rows,inp,parent=None):
    q=inp.get('question')
    if not isinstance(q,str) or not q.strip():raise ValueError('question is required (one question per row)')
    row={'id':_next_id(rows,'I'),'question':q.strip(),'status':'open','priority':inp.get('priority') or UNKNOWN,
         'owner':inp.get('owner') or UNKNOWN,'due':inp.get('due') or 'undecided'}
    p=parent or inp.get('parent')
    if p:row['parent']=p
    if inp.get('sources'):row['sources']=inp['sources']
    rows.append(row);return row

def _confirmed(layer,c,ref,issue_id,decided_by=None):
    """A receipt or decision record that a person confirmed, and that is about this issue: a decision record names it
    in issue_id; a receipt mentions it in its question or answer. Records about another issue are not reused."""
    from validate_package import decision_problem
    problem=decision_problem(ref,layer,c,decided_by)
    if problem:raise ValueError('a person must confirm this: give a receipt or decision record path ('+str(problem)+')')
    r=load(safe_path(layer,ref))
    if r.get('kind')=='decision_record':
        ids=r.get('issue_id');ids=ids if isinstance(ids,list) else [ids]
        if issue_id not in ids:raise ValueError('the decision record is not about '+issue_id+' (write issue_id: '+issue_id+' in the record made from what the person said)')
    elif not any(re.search(r'(?<![A-Za-z0-9])'+re.escape(issue_id)+r'(?![0-9])',str(r.get(k) or '')) for k in ('question','answer')):
        raise ValueError('the receipt does not mention '+issue_id+' in its question or answer')

OPEN_STATES=('open','on_hold')   # close and resolve act only on an issue that is still undecided

def issue_write(verb,layer,data,inp,c,rc,hyps):
    rows=data['issues'];changes=[]
    if verb=='add':changes.append(_new_issue(rows,inp)['id'])
    elif verb=='split':
        _row(rows,inp['parent'],'issue')
        kids=inp.get('children')
        if not isinstance(kids,list) or not kids:raise ValueError('children list is required')
        for k in kids:
            if not isinstance(k,dict) or set(k)-set(ISSUE_NEW):raise ValueError('each child takes '+', '.join(ISSUE_NEW))
            changes.append(_new_issue(rows,{kk:_text(v) for kk,v in k.items()},inp['parent'])['id'])
    elif verb=='propose':
        r=_row(rows,inp['id'],'issue')
        if r.get('status')!='open':raise ValueError('propose only on an open issue (status stays open)')
        for k in ('answer','validation_plan'):
            if k in inp:r[k]=inp[k]
        if not ({'answer','validation_plan'}&set(inp)):raise ValueError('answer or validation_plan is required')
        changes.append(r['id'])
    elif verb=='close':
        r=_row(rows,inp['id'],'issue');res=rc['files']['issues']['resolution']
        if inp['status'] not in res['reason_required']:raise ValueError('close takes '+'/'.join(res['reason_required'])+' (resolved is resolve)')
        if r.get('status') not in OPEN_STATES:raise ValueError(r['id']+' is '+str(r.get('status'))+'; close acts only on '+'/'.join(OPEN_STATES))
        _confirmed(layer,c,inp['confirmed_ref'],r['id'])
        r['status']=inp['status'];r['reason']=inp['reason']
        if inp.get('review_at'):r['review_at']=inp['review_at']
        changes.append(r['id'])
    elif verb=='resolve':
        r=_row(rows,inp['id'],'issue');res=rc['files']['issues']['resolution']
        if r.get('status') not in OPEN_STATES:raise ValueError(r['id']+' is '+str(r.get('status'))+'; resolve acts only on '+'/'.join(OPEN_STATES))
        if inp['decided_by'] not in res['decided_by']:raise ValueError('decided_by must be owner or decider')
        refs=inp['evidence_refs'];refs=refs if isinstance(refs,list) else [refs]
        from validate_package import human_judged
        root=safe_path(layer,c['package_root']);judged=human_judged(rc['files']['hypotheses'],lambda rel:safe_path(root,rel),layer,c)
        for ref in refs:
            if isinstance(ref,str) and re.fullmatch(r'H\d+',ref):
                if ref not in judged:raise ValueError('evidence '+ref+' has no owner/decider judgement backed by a receipt (use package.py judge first)')
            else:_confirmed(layer,c,ref,r['id'],inp['decided_by'])
        r.update({'status':'resolved','answer':inp['answer'],'evidence_refs':refs,'decided_by':inp['decided_by']})
        changes.append(r['id'])
    return changes

ISSUE_INPUT={'add':(ISSUE_NEW,('question',)),'split':(('parent','children'),('parent','children')),
             'propose':(('id','answer','validation_plan'),('id',)),'close':(('id','status','reason','review_at','confirmed_ref'),('id','status','reason','confirmed_ref')),
             'resolve':(('id','answer','evidence_refs','decided_by'),('id','answer','evidence_refs','decided_by'))}

def issue_map(data,rc):
    rows=[r for r in data.get('issues') or [] if isinstance(r,dict)]
    res=rc['files']['issues']['resolution'];counted=[r for r in rows if r.get('status') not in res['not_counted']]
    kids={}
    for r in rows:kids.setdefault(r.get('parent'),[]).append(r.get('id'))
    out=[{k:r.get(k) for k in ('id','question','status','priority','owner','due','parent','answer') if r.get(k) is not None}|{'children':kids.get(r.get('id'),[])} for r in rows]
    return {'issues':out,'roots':kids.get(None,[]),'resolved_ratio':(round(sum(r.get('status')=='resolved' for r in counted)/len(counted),3) if counted else None),
            'open':[r.get('id') for r in rows if r.get('status')=='open']}

# ---- hypothesis --------------------------------------------------------------------------------------------------------
HYP_NEW=('kind','claim','issue_id','priority','method','success','falsification','sources')

def hypothesis_write(verb,layer,data,inp,c,rc,hyps):
    rows=data['hypotheses'];spec=rc['files']['hypotheses']
    if verb=='add':
        if inp['kind'] not in spec['kind']:raise ValueError('kind must be one of '+'/'.join(spec['kind'])+' ('+'; '.join(k+'='+v for k,v in spec['kind_rule'].items())+')')
        row={'id':_next_id(rows,'H'),'kind':inp['kind'],'claim':str(inp['claim']).strip(),'status':'unknown'}
        for k in HYP_NEW[2:]:
            if inp.get(k) not in (None,''):row[k]=inp[k]
        rows.append(row);return [row['id']]
    if verb=='propose':
        items=inp['judgements']
        if not isinstance(items,list) or not items:raise ValueError('judgements list is required')
        changed=[]
        for it in items:
            if not isinstance(it,dict) or set(it)-{'hypothesis_id','verdict','note'}:raise ValueError('each judgement takes hypothesis_id, verdict and optional note (owner/decider judgements go to package.py judge)')
            if it.get('verdict') not in spec['judgement']['verdict']:raise ValueError('unknown verdict: '+str(it.get('verdict')))
            h=_row(rows,it['hypothesis_id'],'hypothesis')
            g={'date':inp['date'],'event':inp['event'],'verdict':it['verdict'],'judged_by':'ai_proxy'}
            if it.get('note'):g['note']=it['note']
            js=h.get('judgements') if isinstance(h.get('judgements'),list) else [];js.append(g);h['judgements']=js   # status is not changed by a proposal
            changed.append(h['id'])
        return changed
    raise ValueError('unknown verb')

HYP_INPUT={'add':(HYP_NEW,('kind','claim')),'propose':(('date','event','judgements'),('date','event','judgements'))}

def _latest(h,human_only=False):
    js=[g for g in h.get('judgements') or [] if isinstance(g,dict) and (not human_only or g.get('judged_by') in ('owner','decider'))]
    return js[-1] if js else {}

def hypothesis_impact(layer,files,data,inp):
    rows=[h for h in data.get('hypotheses') or [] if isinstance(h,dict)]
    want=inp.get('hypothesis_ids')
    targets=[h['id'] for h in rows if (h.get('id') in want if want else (h.get('status')=='not_supported' or _latest(h).get('verdict')=='not_supported'))]
    by={h['id']:h for h in rows if h.get('id') in targets}
    issues=load(files['issues']).get('issues') or [];todo=load(files['todo']).get('todo') or []
    root=safe_path(layer,build_contract(layer)['package_root']);docs={}   # the package (not the Layer): Sheets/ or Documents/aipm_project/
    lists={Path(q).absolute() for q in files.values()}   # the registers themselves are not documents (sheets_v1 has no registers/ folder)
    for p in sorted(root.rglob('*')):
        if p.is_file() and p.suffix in ('.md','.yaml','.yml','.mmd') and p.absolute() not in lists and 'registers' not in p.relative_to(root).parts:
            text=p.read_text(errors='ignore')
            for t in targets:
                if re.search(r'(?<![A-Za-z0-9])'+re.escape(t)+r'(?![0-9])',text):docs.setdefault(t,[]).append(str(p.relative_to(root)))
    def refs(r,keys):
        vals=[]
        for k in keys:
            v=r.get(k);vals+=v if isinstance(v,list) else [v]
        return vals
    return {'targets':targets,'impact':[{'hypothesis':t,'status':by[t].get('status'),'latest_judgement':{k:_latest(by[t]).get(k) for k in ('verdict','judged_by','date')},'human_confirmed':_latest(by[t]).get('judged_by') in ('owner','decider'),'issues':[r.get('id') for r in issues if isinstance(r,dict) and t in refs(r,('answer','validation_plan','evidence_refs'))],
            'todo':[r.get('id') for r in todo if isinstance(r,dict) and r.get('source')==t],'documents':docs.get(t,[])} for t in targets],
            'note':'見直す候補の一覧。直すかは人が決める（文書の改訂は pm-persona・pm-story）。human_confirmed が false の行は AI の判定の案だけに基づく'}

# ---- todo --------------------------------------------------------------------------------------------------------------
TODO_NEW=('title','owner','source','wbs_id','due','priority','note')
TODO_KNOT=('done_when','updated_on','blocked_by')   # contract v3 only (optional)

def _knot_check(spec,vals):
    if not vals:return
    if 'done_when' not in spec.get('optional',[]):raise ValueError('この箱の一覧は結び目の列（'+', '.join(TODO_KNOT)+'）に対応しない古い版です。列を除いて頼んでください（何も書いていません）')
    from validate_package import knot_problems
    bad=knot_problems(spec,vals)[0]
    if bad:raise ValueError('; '.join(bad)+'（何も書いていません）')

CONFIRMATIONS='Context/todo_confirmations.yaml'   # the owner's answers behind confirmed_on (contract v4). A reader should trust confirmed_on only with a record here

def _confirm_check(layer,spec,row_id,inp):
    """confirmed_on needs the owner's answer for this Layer, this row and this day. An AI never fills it in by itself."""
    if 'confirmed_on' not in spec.get('optional',[]):raise ValueError('この箱の一覧は確認日の列（confirmed_on）に対応しない古い版です（何も書いていません）')
    _knot_check(spec,{'confirmed_on':inp['confirmed_on']})
    rec=inp.get('receipt')
    if not isinstance(rec,dict) or rec.get('kind')!='user_reported' or rec.get('actor')!='actual_user':raise ValueError('receipt must be kind user_reported / actor actual_user（何も書いていません）')
    if rec.get('decision')!='confirm_todo_row' or not str(rec.get('quote') or '').strip() or not rec.get('received_at'):raise ValueError('receipt needs decision confirm_todo_row, quote and received_at（何も書いていません）')
    if rec.get('scope_ids')!=[(load(safe_path(layer,'intent.yaml')) or {}).get('scope_id')]:raise ValueError('receipt scope_ids must be exactly this Layer（何も書いていません）')
    if rec.get('rows')!=[row_id]:raise ValueError('receipt rows must be exactly this row（何も書いていません）')
    if str(rec['received_at'])[:10]!=str(inp['confirmed_on']):raise ValueError('confirmed_on must be the day of received_at（何も書いていません）')
    if str(inp['confirmed_on'])>date.today().isoformat():raise ValueError('confirmed_on must not be in the future（何も書いていません）')
    q=safe_path(layer,CONFIRMATIONS)
    old=load(q) if q.is_file() else {'confirmations':[]}
    if not isinstance(old,dict) or not isinstance(old.get('confirmations'),list):raise ValueError(CONFIRMATIONS+' の形が違うので書きません（何も書いていません）')

def _record_confirmation(layer,row_id,inp):
    q=safe_path(layer,CONFIRMATIONS)
    data=load(q) if q.is_file() else {'confirmations':[]}
    rec=inp['receipt']
    data['confirmations'].append({'row':row_id,'confirmed_on':str(inp['confirmed_on']),'kind':rec['kind'],'actor':rec['actor'],'decision':rec['decision'],'quote':rec['quote'],'received_at':str(rec['received_at'])})
    q.parent.mkdir(parents=True,exist_ok=True);_dump(q,data)

NOTE_ADD_LIMIT=300

def _note_add(v):
    """todo.move note_add: one line appended to the row's note. Empty means nothing."""
    if v in (None,''):return ''
    if not isinstance(v,str):raise ValueError('note_add must be one line of text（何も書いていません）')
    v=v.strip()
    if not v or '\n' in v or '\r' in v:raise ValueError('note_add must be one line of text（何も書いていません）')
    if len(v)>NOTE_ADD_LIMIT:raise ValueError('note_add must be at most '+str(NOTE_ADD_LIMIT)+' characters（何も書いていません）')
    return v

def todo_write(verb,layer,data,inp,c,rc,hyps):
    rows=data['todo'];spec=rc['files']['todo']
    if verb=='add':
        row={'id':_next_id(rows,'D'),'title':str(inp['title']).strip(),'status':'todo','owner':inp.get('owner') or UNKNOWN}
        for k in TODO_NEW[2:]:
            if inp.get(k) not in (None,''):row[k]=inp[k]
        knot={k:inp[k] for k in TODO_KNOT if inp.get(k) not in (None,'')};_knot_check(spec,knot);row.update(knot)
        rows.append(row);return [row['id']]
    r=_row(rows,inp['id'],'todo')
    if verb=='move':
        if inp['status'] not in spec['status']:raise ValueError('status must be one of '+'/'.join(spec['status']))
        add=_note_add(inp.get('note_add'))
        if inp.get('updated_on') not in (None,''):   # the day the row was closed, written with the status
            _knot_check(spec,{'updated_on':inp['updated_on']})
            if str(inp['updated_on'])>date.today().isoformat():raise ValueError('updated_on must not be in the future（何も書いていません）')
            r['updated_on']=inp['updated_on']
        if add and add not in str(r.get('note') or ''):   # one sentence of where the decision came from; the old note is kept, a repeat is not added twice
            r['note']=(str(r['note']).rstrip()+' '+add) if str(r.get('note') or '').strip() else add
        r['status']=inp['status']
    elif verb=='link':
        knot={k:inp[k] for k in TODO_KNOT if inp.get(k) not in (None,'')}
        confirmed=inp.get('confirmed_on') not in (None,'')
        if not knot and not confirmed and not ({'wbs_id','source'}&set(inp)):raise ValueError('wbs_id, source or a knot column is required')
        _knot_check(spec,knot)
        if confirmed:_confirm_check(layer,spec,r['id'],inp)
        elif 'receipt' in inp:raise ValueError('receipt is only for confirmed_on（何も書いていません）')
        for k in ('wbs_id','source'):
            if k in inp:r[k]=inp[k]
        r.update(knot)
        if confirmed:r['confirmed_on']=inp['confirmed_on']
    return [r['id']]

TODO_INPUT={'add':(TODO_NEW+TODO_KNOT,('title',)),'move':(('id','status','updated_on','note_add'),('id','status')),'link':(('id','wbs_id','source','confirmed_on','receipt')+TODO_KNOT,('id',))}

def todo_overdue(data,inp):
    today=str(inp.get('today') or date.today().isoformat())
    rows=[r for r in data.get('todo') or [] if isinstance(r,dict) and r.get('status') not in ('done','cancelled')]
    late=[{'id':r['id'],'title':r.get('title'),'due':str(r['due']),'status':r.get('status')} for r in rows if r.get('due') and re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(r['due'])) and str(r['due'])<today]
    return {'today':today,'overdue':late,'no_wbs':[r['id'] for r in rows if not r.get('wbs_id')],'note':'WBS の番号なしは「番号なし」として扱う。番号の推測は候補として別に出す'}

# ---- capture / today / persona / story ---------------------------------------------------------------------
NOTES_LIMIT=20000

def capture_context(layer,files,inp):
    notes=None
    if inp.get('notes'):
        q=safe_path(layer,inp['notes'])
        if not q.is_file():raise ValueError('notes file missing: '+inp['notes'])
        text=q.read_text(errors='ignore');notes={'path':inp['notes'],'text':text[:NOTES_LIMIT],'truncated':len(text)>NOTES_LIMIT}
    iss=[r for r in load(files['issues']).get('issues') or [] if isinstance(r,dict)]
    hyp=[h for h in load(files['hypotheses']).get('hypotheses') or [] if isinstance(h,dict)]
    todo=[r for r in load(files['todo']).get('todo') or [] if isinstance(r,dict)]
    return {'notes':notes,
            'open_issues':[{k:r.get(k) for k in ('id','question','status','due')} for r in iss if r.get('status') in OPEN_STATES],
            'undecided_hypotheses':[{k:h.get(k) for k in ('id','kind','claim','status')} for h in hyp if h.get('status') in ('unknown','structurally_supported')],
            'open_todo':[{k:r.get(k) for k in ('id','title','status','due','source')} for r in todo if r.get('status') not in ('done','cancelled')],
            'shapes':{'judgements':{'date':'YYYY-MM-DD','event':'会議名','judgements':[{'hypothesis_id':'H<n>','verdict':'/'.join(['supported','not_supported','undetermined']),'note':'任意'}]},
                      'issues':[{k:'...' for k in ISSUE_NEW}],'todo':[{k:'...' for k in TODO_NEW}]},
            'note':'候補はメモに書かれたことだけから作る。capture.check で試し、本人が確定したものを pm-hypothesis（propose）・pm-issue（add）・pm-todo（add）の --apply で書く'}

def capture_check(layer,inp,c,rc,files):
    tries=[]
    if inp.get('judgements'):tries.append(('hypothesis.propose',inp['judgements']))
    for x in inp.get('issues') or []:tries.append(('issue.add',x))
    for x in inp.get('todo') or []:tries.append(('todo.add',x))
    if not tries:raise ValueError('give judgements, issues or todo candidates')
    out=[]
    for name,cand in tries:
        item,verb=name.split('.');allowed,required=KIND[item][2][verb]
        try:
            if not isinstance(cand,dict) or set(cand)-set(allowed):raise ValueError('candidate takes '+', '.join(allowed))
            for k in required:
                if cand.get(k) in (None,'',[]):raise ValueError('candidate '+k+' is required')
            r=_write(layer,name,{k:_text(v) for k,v in cand.items()},False,c,rc,files)
            out.append({'op':name,'ok':not r['new_problems'],'provisional_ids':r['changed_ids'],'new_problems':r['new_problems']})
        except ValueError as ex:out.append({'op':name,'ok':False,'error':str(ex)})
    return {'candidates':out,'note':'1件ずつ試しただけ（Layer は元のまま）。付く id は仮で、--apply した順に決まる'}

def _day(v):
    try:return date.fromisoformat(str(v)[:10])
    except ValueError:return None

def today_pick(files,inp):
    if inp.get('today') is not None and _day(inp['today']) is None:raise ValueError('today must be YYYY-MM-DD')
    today=_day(inp.get('today')) or date.today()
    rows=lambda f,k:[r for r in load(files[f]).get(k) or [] if isinstance(r,dict) and r.get('id')] if f in files else []   # rows without an id are left to validate; AIPM ライトモード has no issues/hypotheses
    iss=rows('issues','issues');hyp=rows('hypotheses','hypotheses');todo=rows('todo','todo');wbs=rows('wbs','wbs')
    live=[r for r in todo if r.get('status') not in ('done','cancelled')]
    buckets=[
        ('期限を過ぎた ToDo',[{'id':r['id'],'title':r.get('title'),'due':str(r.get('due'))} for r in live if _day(r.get('due')) and _day(r.get('due'))<today]),
        ('7日以内が期限の論点',[{'id':r['id'],'question':r.get('question'),'due':str(r.get('due'))} for r in iss if r.get('status') in OPEN_STATES and _day(r.get('due')) and (_day(r.get('due'))-today).days<=7]),
        ('受入の候補（受け入れるのは人）',[{'id':r['id'],'deliverable':r.get('deliverable')} for r in wbs if r.get('status')=='pending_acceptance']),
        ('優先度の高い未確定の仮説',[{'id':h['id'],'claim':h.get('claim'),'priority':h.get('priority')} for h in hyp if h.get('status')=='unknown' and h.get('priority') in ('critical','high')]),
        ('進行中の ToDo',[{'id':r['id'],'title':r.get('title')} for r in live if r.get('status')=='doing'])]
    first=next(((name,rows[0]) for name,rows in buckets if rows),None)
    return {'today':today.isoformat(),'pick':first[1] if first else None,'reason':first[0] if first else '候補なし（論点・仮説・ToDo・受入の候補に急ぐものが無い）',
            'candidates':[{'reason':name,'items':rows} for name,rows in buckets if rows],'note':'選ぶのは本人。1件を進めるのは Stage（/04-operation）か各 pm-'}

REVISE={'persona':(('persona','problem'),('validation','solution','story')),'story':(('solution','story'),())}

def check_docs(layer):
    """persona/story need AIPM and a 19-document manifest (registers are not required)."""
    layer=Path(layer).absolute()
    try:chosen=select(layer)
    except ValueError as ex:return {'route':'held','pass':False,'reason':str(ex)}
    if not chosen:return {'route':'unselected','reason':'AIPM is not selected in this Layer (to switch midway see pm-init)'}
    c=build_contract(layer)
    if not safe_path(safe_path(layer,c['package_root']),'manifest.yaml').is_file():return {'route':'held','pass':False,'reason':'no manifest of the 19 documents yet; make them through the Stages first'}
    return {'route':'selected','scope_id':c.get('scope_id')}

def revise(layer,kind,inp):
    c=build_contract(layer);root=safe_path(layer,c['package_root']);m=load(root/'manifest.yaml')
    own,down=REVISE[kind];recs=[r for r in m.get('records') or [] if isinstance(r,dict)]
    def doc(r):return {'path':r.get('path'),'stage':r.get('stage'),'status':r.get('status'),'saved':r.get('status')=='archived_local_final' or bool(r.get('archive_path'))}
    targets=[doc(r) for r in recs if r.get('stage') in own]
    saved=[t['path'] for t in targets if t['saved']]
    versioned=isinstance(m.get('applies'),list) and bool(m['applies'])   # a box with versions is revised by apply
    if saved and not versioned:return {'route':'held','pass':False,'reason':'保存済み（archived）の文書はその場で改訂しない。改訂は Stage で工程をやり直す（版の登録〔package.py register〕をした箱は、変更案〔package.py change〕から apply で改訂できる）','saved':saved}
    ids=inp.get('hypothesis_ids') or []
    mentions=[]
    for r in recs:
        try:q=safe_path(root,str(r.get('path')))
        except ValueError:continue
        if ids and q.is_file() and any(re.search(r'(?<![A-Za-z0-9])'+re.escape(h)+r'(?![0-9])',q.read_text(errors='ignore')) for h in ids):mentions.append(r.get('path'))
    # the person's confirmations bound to these stages: human_responses (stage -> receipt; batch courses may bind them to gaps)
    # and stage events checked by the actual user. Stage events carry their stage name in 'name'.
    hr=m.get('human_responses') if isinstance(m.get('human_responses'),dict) else {}
    scope=set(own+down)|({'gaps'} if hr.get('gaps') else set())
    checks=[{'stage':k,'source':(v or {}).get('source'),'target_path':(v or {}).get('target_path')} for k,v in hr.items() if k in scope and isinstance(v,dict)]
    seen={c['stage'] for c in checks}
    checks+=[{'stage':s.get('name'),'checkpoint_actor':s.get('checkpoint_actor'),'checkpoint_status':s.get('checkpoint_status')} for s in m.get('stages') or [] if isinstance(s,dict) and s.get('name') in scope and s.get('name') not in seen and s.get('checkpoint_actor')=='actual_user']
    return {'kind':kind,'targets':targets,'downstream':[doc(r) for r in recs if r.get('stage') in down],'mentions':mentions,'human_checks_to_redo':checks,
            'reason_given':inp.get('reason'),
            'how_to_revise':('19文書はその場で書き換えない。この箱は版を持つので、改訂は変更案から: package.py clone → change（候補の YAML。dry-run で影響の一覧を見てから --apply）→ change-list で番号つきの一覧を本人に見せる → 本人の返事を judge-change で記録 → apply（反映は本人が採用した変更案だけ）。この一覧は改訂の範囲の案で、直すかは本人が決める' if saved else
                             '19文書はその場で書き換えない（manifest の hash・工程の時刻・本人の確認の対象が壊れる）。改訂は Re-Inception で改訂の Task を足し、/04-operation でその工程をやり直す。この一覧は改訂の範囲の案で、直すかは本人が決める')}

# ---- init: switching a midway Layer to AIPM -----------------------------------------------------------------
# Only a guide: it reads where the Layer stands and returns the next command. Choosing (recommendation + receipt), building the
# boxes (Collection Phase 7.5 init) and adding the 19-document Tasks (Re-Inception) stay with the Stages.

def _recommendation():
    import importlib.util
    q=Path(__file__).resolve().parent.parent/'ai-plc'/'01-collection'/'recommendation.py'
    spec=importlib.util.spec_from_file_location('collection_recommendation',q);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    return m

def _shown(layer):
    for x in layer.parents:
        if x.name=='Flow':return str(layer.relative_to(x.parent))
    return str(layer)

def _under(path,root):
    """True when a Layer-relative output path lies inside root (normalised; never prefix-only)."""
    p=os.path.normpath(str(path));r=os.path.normpath(str(root))
    return p==r or p.startswith(r+os.sep)

def init_status(layer):
    layer=Path(layer).absolute();where=_shown(layer)
    recollect='/01-collection を実行してください / Layer: '+where+' / Re-Collection: 途中から AIPM にしたい（Phase 4.5 の方式の推薦と本人の選択 → Phase 7.5 の初期化）'
    fix='/01-collection を実行してください / Layer: '+where+' / Re-Collection: 方式の選択の食い違いを直したい'
    try:it=load(safe_path(layer,'intent.yaml'))
    except Exception as ex:return {'state':'held','reason':'intent.yaml unreadable: '+str(ex),'next':fix}
    if not isinstance(it,dict):return {'state':'held','reason':'intent must be a map','next':fix}
    try:sel=_addon_selector().selected_addons(layer,read_roots=[str(layer)])
    except Exception as ex:return {'state':'held','reason':'addon selection unreadable: '+str(ex),'next':fix}
    if sel['route']=='held':return {'state':'held','reason':', '.join(sel.get('hold_reasons') or [])+('; '+sel['detail'] if sel.get('detail') else ''),'next':fix}
    chosen=any(x.get('addon_id')=='aipm' for x in sel.get('selected') or [])
    # a case addon that is a work method, or that declares nothing, cannot sit with AIPM (catalog: undeclared_case_with_member: hold)
    blocking=[c for c in sel.get('case_addons') or [] if c.get('exclusive_group')!='none']
    if blocking and not chosen:
        return {'state':'other_addon','reason':'持ち込みのアドオン（'+', '.join(str(c.get('addon_id'))+'：'+str(c.get('exclusive_group') or '宣言なし') for c in blocking)+'）があり、AIPM と一緒には選べない（方式どうしは重ねない・宣言の無いものは方式と並べない）','next':'方式の組み合わせを確かめる：'+recollect}
    if not chosen and any(x.get('addon_id')=='aipm-light' for x in sel.get('selected') or []):
        return {'state':'light','next':'AIPM ライトモード（WBS と TODO のシートだけ）で動いている。AIPM に切り替えるなら '+recollect,'note':'方式は答えが無いと AIPM ライトモードが記録される（Collection Phase 7）。AIPM への切り替えでは2つのシートを registers の一部として引き継ぐ'}
    if not chosen:
        try:
            mod=_recommendation();rec=mod.status(layer)
            q=mod.Store(layer).state.get('question') if rec.get('status')=='pending' else None
        except Exception as ex:return {'state':'held','reason':'recommendation state unreadable: '+str(ex),'next':fix}
        if rec.get('route')=='stale':return {'state':'stale_recommendation','reason':'推薦の根拠が変わり、保存してある質問は古い','next':recollect+'（推薦を出し直す）'}
        if rec.get('route')=='legacy_selection_changed_externally':return {'state':'held','reason':'推薦の記録では AIPM を選んだが、intent では選ばれていない（外で変わった）','next':fix}
        if rec.get('status')=='pending' and isinstance(q,dict):
            return {'state':'question_pending','question':q.get('text'),'next':'保存してある推薦の質問に本人が答える（回答の受領記録で intent が変わる。Collection Phase 4.5 の手順）'}
        if rec.get('route')=='legacy_declined' or rec.get('status')=='declined':
            return {'state':'declined','next':'前に AIPM を選ばなかった。考えを変えるなら '+recollect}
        return {'state':'unselected','next':recollect,'note':'方式は本人の回答（受領記録）か、答えが無いときの既定（AIPM ライトモード）で intent に書かれる。pm-init は書かない'}
    c=build_contract(layer);root=safe_path(layer,c['package_root'])
    if not (root/'format_contract.yaml').is_file():
        return {'state':'selected_not_initialized','next':recollect+'（AIPM は選択済み。Phase 7.5 の初期化の段から）'}
    try:bl=load(safe_path(layer,'backlog.yaml'))
    except Exception as ex:return {'state':'held','reason':'backlog.yaml unreadable: '+str(ex),'next':'backlog を直してから pm-init を呼び直す'}
    if bl is None:bl={}
    if not isinstance(bl,dict) or not isinstance(bl.get('tasks',[]) or [],list):return {'state':'held','reason':'backlog must be a map with a tasks list','next':'backlog を直してから pm-init を呼び直す'}
    tasks=[t for t in bl.get('tasks') or [] if isinstance(t,dict)]
    outs=lambda t:[o for o in (t.get('output') if isinstance(t.get('output'),list) else [t.get('output')]) if isinstance(o,str) and o.strip()]
    pkg=c['package_root']
    aipm=[t.get('id') for t in tasks if (t.get('wbs_id') not in (None,'','none')) or any(_under(o,pkg) for o in outs(t))]
    if not aipm:
        cands=[]
        for t in tasks:
            if t.get('status')!='completed':continue
            for o in outs(t):
                if _under(o,pkg):continue
                try:
                    if safe_path(layer,o).is_file():cands.append(o)
                except ValueError:continue   # outputs outside the Layer are not import candidates
        course=c.get('course_id',LEGACY_COURSE)   # the legacy question-based course has no course_id in the contract
        return {'state':'initialized_no_tasks','course':course,'import_candidates':cands,
                'next':'/02-inception を実行してください / Layer: '+where+' / Re-Inception: AIPM の19文書（コース '+str(course)+'）を作る Task を足す'+('。今までの成果 '+', '.join(cands)+' を document_based の取り込みの候補にする' if cands else ''),
                'note':'取り込み（document_based）には persona・validation の本人の決定が要る（コースの決まり）。既存の Task・成果は変えない'}
    return {'state':'running','aipm_tasks':aipm,'next':'もう AIPM で動いている。箱の中の操作は pm-today・pm-issue など'}

# ---- entry -------------------------------------------------------------------------------------------------------------
# ---- wbs.add / wbs.move: WBS rows of the light sheets, made when the backlog is made -------------
WBS_ROW=('deliverable','exit_criteria','owner','status','tasks')
WBS_NEW_STATUS=('draft','planned')            # acceptance (pending_acceptance and later) is never set here
WBS_MOVE={'draft':('planned','cancelled'),'planned':('draft','cancelled')}   # a row past these is a person's (or wbs-candidate's)
TASK_ID_RE=re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')

def _task_list(v,loc):
    if v in (None,''):return []
    if not isinstance(v,list) or not all(isinstance(x,str) and TASK_ID_RE.fullmatch(x) for x in v):raise ValueError(loc+' must be a list of task ids')
    if len(v)!=len(set(v)):raise ValueError(loc+' names a task twice')
    return list(v)

def wbs_write(verb,layer,data,inp,c,rc,hyps):
    """add: new rows (ids continue from the sheet) and the task -> row map kept in inp['_task_wbs'] for the backlog step.
    move: draft / planned / cancelled only."""
    rows=data['wbs']
    if verb=='move':
        r=_row(rows,inp['id'],'wbs');cur=r.get('status')
        if inp['status'] not in WBS_MOVE.get(cur,()):raise ValueError('wbs.move は draft・planned の行を draft・planned・cancelled にするだけ（今は '+str(cur)+' → '+str(inp['status'])+'。受け入れに関わる状態は人と wbs-candidate が扱う。何も書いていません）')
        if inp['status']=='cancelled':   # a row some live task still points to is not cancelled: its evidence would never be added
            live=[t['id'] for t in _tasks(layer) if t.get('wbs_id')==r['id'] and t.get('status')!='cancelled']
            if live:raise ValueError('行 '+str(r['id'])+' を指す、取りやめていないタスクがある: '+'・'.join(live)+'（先に backlog でそのタスクを cancelled にするか、別の行で扱う。何も書いていません）')
        r['status']=inp['status'];return [r['id']]
    new=inp.get('rows') or [];attach=inp.get('attach') or {}
    if not isinstance(new,list) or not isinstance(attach,dict):raise ValueError('rows must be a list and attach a map (row id -> task ids)')
    if not new and not attach:raise ValueError('rows or attach is required（何も書いていません）')
    task_wbs,made={},[]
    def bind(tasks,wid):
        for t in tasks:
            if t in task_wbs:raise ValueError('task '+t+' is given to two rows（何も書いていません）')
            task_wbs[t]=wid
    for n,x in enumerate(new):
        loc='rows['+str(n)+']'
        if not isinstance(x,dict) or set(x)-set(WBS_ROW):raise ValueError(loc+' must be a map with only '+', '.join(WBS_ROW))
        for k in ('deliverable','exit_criteria'):
            if not isinstance(x.get(k),str) or not x[k].strip():raise ValueError(loc+'.'+k+' is required')
        if x.get('owner') is not None and (not isinstance(x['owner'],str) or not x['owner'].strip()):raise ValueError(loc+'.owner must be text (the owner of the tasks the row points to); leave it out when it is not known')
        status=x.get('status') or 'planned'
        if status not in WBS_NEW_STATUS:raise ValueError(loc+'.status must be draft or planned（受け入れの候補は wbs-candidate、受け入れは人）')
        row={'id':_next_id(rows,'W'),'deliverable':x['deliverable'].strip(),'exit_criteria':x['exit_criteria'].strip(),'owner':(x.get('owner') or '').strip() or UNKNOWN,'status':status}
        rows.append(row);made.append(row['id']);bind(_task_list(x.get('tasks'),loc+'.tasks'),row['id'])
    have={r.get('id') for r in rows if isinstance(r,dict)}
    for wid,tasks in attach.items():
        if wid not in have or wid in made:raise ValueError('attach: WBS row not found: '+str(wid))
        if _row(rows,wid,'wbs').get('status')=='cancelled':raise ValueError('attach: row '+str(wid)+' is cancelled')
        bind(_task_list(tasks,'attach.'+str(wid)),wid)
    inp['_task_wbs']=task_wbs
    return made

WBS_INPUT={'add':(('rows','attach'),()),'move':(('id','status'),('id','status'))}

def _write_backlog(path,text):path.write_text(text,encoding='utf-8')

def _backlog_plan(layer,task_wbs):
    """(path, before text, after text) for writing wbs_id to the named tasks, or None when no task is named.
    Every check runs here, before any file is written: the tasks exist, none carries a wbs_id yet (also `none`),
    and the parsed backlog would differ only by those wbs_id."""
    if not task_wbs:return None
    q=safe_path(layer,'backlog.yaml')
    if not q.is_file():raise ValueError('backlog.yaml is missing（何も書いていません）')
    before=q.read_bytes().decode('utf-8');bl=yaml.safe_load(before)
    if '\r' in before:raise ValueError('backlog.yaml の書き方では wbs_id を足せない（改行が CRLF。書くと全体が LF に変わるため。何も書いていません）')
    tasks={t.get('id'):t for t in (bl.get('tasks') if isinstance(bl,dict) and isinstance(bl.get('tasks'),list) else []) if isinstance(t,dict)}
    for t in task_wbs:
        if t not in tasks:raise ValueError('task not found in backlog: '+t+'（何も書いていません）')
        if tasks[t].get('wbs_id') not in (None,''):raise ValueError('task '+t+' already has wbs_id '+str(tasks[t]['wbs_id'])+'（付いている wbs_id は変えない。何も書いていません）')
    after,added=backfill_light.writeback_text(before,task_wbs)
    if set(added)!=set(task_wbs) or not backfill_light._only_wbs_added(before,after,added,task_wbs):
        raise ValueError('backlog.yaml の書き方では wbs_id を足せない（Task の書き方を確かめる。何も書いていません）')
    return q,before,after
# ---- sheets.status / sheets.refresh: bring the two light sheets up to date from the backlog -------
# status reads only. refresh takes a draft (rows an AI wrote from the packet of backfill_light, by
# references/sheets-refresh-prompt.md), turns it into a diff against the sheets and the backlog as they are now, and writes
# only when the same digest comes back with --apply (the owner saw that diff). Existing rows are never removed or rewritten:
# rows are added, tasks get a wbs_id, an open todo whose source tasks are all completed is closed, and completed tasks are
# handed to wbs-candidate. accepted is never set here.
SHEETS_INPUT=('wbs','todo','notes','digest','allow_sensitive','scope_id','layer','packet_sha256','model','state_only','owner_done','milestones')
# a box with registers: the same status / refresh on its wbs.yaml and todo.yaml (the same row shape as
# the light sheets), plus the milestones (roadmap.yaml): a WBS row's milestone_id and the roadmap's wbs_ids must agree in
# both directions. status lists the pairs that disagree; refresh writes the pairs the draft names (milestones:
# [{wbs_id, milestone_id}]) on both sides, only after the owner's confirmation (never in state_only). Milestones are never
# added, removed or re-dated here (that stays with the plan and redit). A saved box that can carry versions stops
# (STOP_IN_SAVED), as every other write of the registers.
MILESTONE_PAIR=('wbs_id','milestone_id')
OWNER_DONE=('id','quote','said_on')
# state-only updates (only the done mark and the day): with state_only: true, refresh
# writes without the owner's confirmation only (1) todo -> done with the day (source tasks completed and their outputs in the
# Layer, or the owner's own words in owner_done) and (2) evidence on WBS rows (wbs-candidate). New rows, wbs_ids, owners,
# dues, accepted and removals stay with the confirmed refresh. A Sheets rule of the case wins: the state-only path stops.
SHEET_WORD=r'(?:Sheets/?|(?<!スプレッド)シート|一覧（registers）|registers(?![/\w])|wbs\.yaml|todo\.yaml|WBS|ToDo)'   # 一覧 alone is too wide; スプレッドシート is not ours
RULE_VERB=r'(?:書(?:か|き込ま|き換え)ない|変えない|触らない|更新しない|編集しない|直さない)'
RULE_RE=re.compile(SHEET_WORD+r'[^。]{0,60}?以外[^。\s]{0,3}\s*'+RULE_VERB+'|'      # 「Sheets は決まった手順以外で書かない」
                   +SHEET_WORD+r'(?:（[^）]*）)?\s*(?:には|へは|に|へ|を|は)\s*(?:AI\s*が|直接|勝手に|手で)?\s*'+RULE_VERB+'|'   # 「Sheets に書かない」
                   +SHEET_WORD+r'(?:（[^）]*）)?\s*(?:への|の)書き込みは[^。]{0,80}?(?:だけ|のみ)|'   # 「Sheets への書き込みは redit の記録だけ」
                   +SHEET_WORD+r'(?:（[^）]*）)?\s*(?:は|を)[^。]{0,60}?(?:だけ|のみ)[^。]{0,8}?(?:更新|書|変え|編集)')   # 「Sheets は redit でのみ更新する」
OTHER_CASE_RE=re.compile(r'ほかの案件|他の案件|別の案件')
SCOPE_RE=re.compile(r'(?<![A-Za-z0-9])[LQ]-\d{4}(?:-[0-9A-Za-z]+)*')

def sheets_rules(layer,reference=None):
    """The Sheets rules of this case: [{'where': ..., 'text': ...}]. backlog sheets_rules wins (a list; [] = the owner checked
    there is none); else sentences of backlog decisions, intent constraints and task guardrails that name the sheets and
    restrict how they are written. A sentence that names another case (its scope_id, 「ほかの案件」) is not this case's rule."""
    q=safe_path(layer,'backlog.yaml');bl=load(q) if q.is_file() else {}
    bl=bl if isinstance(bl,dict) else {};intent=load(safe_path(layer,'intent.yaml')) or {}
    intent=intent if isinstance(intent,dict) else {}
    if 'sheets_rules' in bl:
        v=bl['sheets_rules']
        if not isinstance(v,list):raise ValueError('backlog の sheets_rules は文の一覧（[] は「Sheets の決まりは無い」）')
        return [{'where':'backlog.sheets_rules','text':str(x)} for x in v]
    own=str(intent.get('scope_id') or '');found=[]
    def scan(where,items,into=None):
        for x in items if isinstance(items,list) else ([items] if items else []):
            for s in re.split(r'[。\n]',x if isinstance(x,str) else yaml.safe_dump(x,allow_unicode=True)):
                s=s.strip()
                if not s or not RULE_RE.search(s):continue
                if OTHER_CASE_RE.search(s) or any(m!=own and not own.startswith(m+'-') for m in SCOPE_RE.findall(s)):continue
                (found if into is None else into).append({'where':where,'text':s})
    scan('backlog.decisions',bl.get('decisions'));scan('intent.constraints',intent.get('constraints'))
    for t in bl.get('tasks') if isinstance(bl.get('tasks'),list) else []:
        if not isinstance(t,dict):continue
        closed=t.get('status') in ('completed','cancelled') or t.get('retired_at')   # a guardrail of a finished task was a limit of that task: shown, not a stop
        scan(str(t.get('id'))+'.guardrails',t.get('guardrails'),[] if reference is None and closed else (reference if closed else None))
    def merge(rows):
        out=[]
        for f in rows:   # one line per rule text (the same guardrail is often copied to many tasks)
            hit=next((o for o in out if o['text']==f['text']),None)
            if hit:hit['where']+=', '+f['where']
            else:out.append(f)
        return out
    if reference is not None:reference[:]=merge(reference)
    return merge(found)

def _owner_done(inp,todo_rows):
    """The checked owner_done items: [{'id','quote','said_on'}]. Raises ValueError; reads only."""
    v=inp.get('owner_done')
    if v in (None,[]):return []
    if not isinstance(v,list):raise ValueError('owner_done must be a list')
    rows={r.get('id'):r for r in todo_rows if isinstance(r,dict)};out=[];seen=set();today=date.today().isoformat()
    for n,x in enumerate(v):
        loc='owner_done['+str(n)+']'
        if not isinstance(x,dict) or set(x)-set(OWNER_DONE):raise ValueError(loc+' must be a map with only '+', '.join(OWNER_DONE))
        rid=x.get('id');q=x.get('quote');said=str(_text(x.get('said_on')) or today)
        if rid not in rows:raise ValueError(loc+'.id: ToDo not found: '+str(rid))
        if rid in seen:raise ValueError(loc+'.id: twice: '+str(rid))
        if rows[rid].get('status') not in OPEN_TODO:raise ValueError(loc+'.id: '+str(rid)+' is not open（status '+str(rows[rid].get('status'))+'）')
        if not isinstance(q,str) or not q.strip():raise ValueError(loc+'.quote is required（本人の言葉の原文。AI の要約は書かない）')
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',said):raise ValueError(loc+'.said_on must be YYYY-MM-DD')
        try:date.fromisoformat(said)
        except ValueError:raise ValueError(loc+'.said_on is not a date: '+said)
        if said>today:raise ValueError(loc+'.said_on is after today: '+said)
        seen.add(rid);out.append({'id':rid,'title':rows[rid].get('title'),'quote':q.strip(),'said_on':said})
    return out
DRAFT_WBS=('deliverable','exit_criteria','owner','status','from_tasks')
DRAFT_TODO=('title','status','owner','due','source','note','from_task')+TODO_KNOT
NO_ROW_TYPES=('management','coordination')
DONE_TASK=('completed',)
OPEN_TODO=('todo','doing')
SOURCE_TASKS_RE=re.compile(r'(?:backlog\s+)?(T\d+(?:\s*[・,、]\s*T\d+)*)')   # used with fullmatch: a source that says more than task ids (「T001 と T005」「T003-review」) is not closed by the AI
REFRESH_NOTE='pm-sheets refresh（AI の案を本人が確定）'
REFRESH_DIR='Context/pm_sheets'

# A Layer whose content is kept to a local LLM (content_handling: local-only, a parent's mark included): these ops return the
# text of notes and sheets, or take a draft written from the deliverables, so they stop, with allow_sensitive too. What only
# looks at states goes on: status, overview, sweep, the state-only refresh, coverage, and the ops on one row.
LOCAL_HOLD={'sheets.refresh','sheets.batch','capture.context','stakeholder.list','question.material','mvp.material'}

def _local_hold(layer,inp,name):
    if name not in LOCAL_HOLD or (name=='sheets.refresh' and inp.get('state_only') is True):return None
    why=local_only.reason(layer)
    return {'route':'held','pass':False,'op':name,'reason':why} if why else None

def _private_hold(layer,inp,name):
    """stakeholder.list: names and contacts. A private Layer (classification.affiliation: private, or a parent's) stops as well."""
    h=_sensitive_hold(layer,inp,name)
    if h or inp.get('allow_sensitive') is True or not backfill_light.describe(layer).get('private'):return h
    return {'route':'held','pass':False,'op':name,'reason':'私的な Layer（classification.affiliation: private。親の Layer を含む）。本人がこの Layer を名指しで選んだときだけ、入力に allow_sensitive: true を書いて呼ぶ（シートの中身は読み出していません・何も書いていません）'}

def _sensitive_hold(layer,inp,name):
    h=_local_hold(layer,inp,name)
    if h:return h
    row=backfill_light.describe(layer)
    if row.get('privacy')=='sensitive' and inp.get('allow_sensitive') is not True:
        return {'route':'held','pass':False,'op':name,'reason':'私的・機密に当たる Layer（'+str(row.get('privacy_reason'))+'）。本人がこの Layer を名指しで選んだときだけ、入力に allow_sensitive: true を書いて呼ぶ（シートと backlog の中身は読み出していません・何も書いていません）'}
    return None

def _tasks(layer):
    q=safe_path(layer,'backlog.yaml')
    bl=load(q) if q.is_file() else {}
    return [t for t in (bl.get('tasks') if isinstance(bl,dict) and isinstance(bl.get('tasks'),list) else []) if isinstance(t,dict) and isinstance(t.get('id'),str)]

def _outs(t):
    o=t.get('output');return [x for x in (o if isinstance(o,list) else ([o] if o else [])) if isinstance(x,str)]

def _out_state(layer,o):
    """'there' / 'missing' / 'outside' (an absolute path, .., a link: no evidence of this Layer, and never a stop for the other tasks)."""
    try:return 'there' if safe_path(layer,o).exists() else 'missing'
    except (ValueError,OSError):return 'outside'

def _row_task(t):
    """A task that makes a deliverable (management / coordination / recurring / cancelled / no output never get a row)."""
    return bool(_outs(t)) and t.get('type') not in NO_ROW_TYPES and not t.get('recurrence') and t.get('status')!='cancelled'

def _wants_row(t):
    """A row task that has no wbs_id yet."""
    return t.get('wbs_id') in (None,'') and _row_task(t)

def _source_tasks(row):
    m=SOURCE_TASKS_RE.fullmatch(str(row.get('source') or '').strip())
    return TASK_ID_RE.findall(m.group(1)) if m else []

def _evidence_todo(layer,tasks,wbs_rows,task_wbs=None):
    """Completed tasks whose outputs are not yet on their row: {'ready': [ids to hand to wbs-candidate], 'skipped': [{id, reason}]}."""
    rows={r.get('id'):r for r in wbs_rows if isinstance(r,dict)};ready,skipped,bump,rows_ready=[],[],{},set()
    for t in tasks:
        w=(task_wbs or {}).get(t['id'],t.get('wbs_id'))
        if w in (None,'','none') or t.get('status') not in DONE_TASK:continue
        r=rows.get(w)
        if r is None:skipped.append({'id':t['id'],'reason':'wbs_id '+str(w)+' の行が無い'});continue
        if r.get('status') in ('accepted','cancelled'):continue
        outs=_outs(t);ev=r.get('evidence_refs') if isinstance(r.get('evidence_refs'),list) else []
        if not outs:skipped.append({'id':t['id'],'reason':'output が無い'});continue
        outside=[o for o in outs if _out_state(layer,o)=='outside']
        if outside:skipped.append({'id':t['id'],'reason':'output が Layer の外（絶対パス・..・リンク）: '+', '.join(outside)});continue
        missing=[o for o in outs if _out_state(layer,o)=='missing']
        if missing:skipped.append({'id':t['id'],'reason':'output が Layer に無い: '+', '.join(missing)});continue
        if all(o in ev for o in outs):   # the evidence is there; the row may still need to become a candidate (its last task was completed since)
            if r.get('status') in ('pending_acceptance','partially_accepted'):continue
            if any((task_wbs or {}).get(x['id'],x.get('wbs_id'))==w and x.get('status') not in ('completed','cancelled') and not x.get('retired_at') for x in tasks):continue
            bump.setdefault(w,t['id']);continue
        ready.append(t['id']);rows_ready.add(w)
    ready+=[t for w,t in bump.items() if w not in rows_ready]   # one call per row is enough to make it a candidate
    order={t['id']:n for n,t in enumerate(tasks)};ready.sort(key=order.get)
    return {'ready':ready,'skipped':skipped}

def _todo_closable(tasks,todo_rows):
    """Open todo rows that say they end when their source tasks are completed, and those tasks are all completed."""
    by={t['id']:t for t in tasks};out=[]
    for r in todo_rows:
        if not isinstance(r,dict) or r.get('status') not in OPEN_TODO or r.get('done_when')!='task_completed':continue
        src=_source_tasks(r)
        if src and all(by.get(s,{}).get('status') in DONE_TASK for s in src):out.append({'id':r.get('id'),'title':r.get('title'),'source_tasks':src})
    return out

def sheets_status(layer,files):
    tasks=_tasks(layer);wbs=load(files['wbs']).get('wbs') or [];todo=load(files['todo']).get('todo') or []
    ids={r.get('id') for r in wbs if isinstance(r,dict)}
    ev=_evidence_todo(layer,tasks,wbs)
    out={'wbs_rows':len(wbs),'todo_rows':len(todo),'tasks':len(tasks),
         'tasks_without_wbs':[{'id':t['id'],'name':t.get('name'),'status':t.get('status')} for t in tasks if _wants_row(t)],
         'wbs_id_without_row':[{'id':t['id'],'wbs_id':t.get('wbs_id')} for t in tasks if t.get('wbs_id') not in (None,'','none') and t.get('wbs_id') not in ids],
         'completed_without_evidence':ev['ready'],'evidence_skipped':ev['skipped'],
         'todo_closable':_todo_closable(tasks,todo)}
    if 'roadmap' in files:   # a box with registers: the milestones and the WBS rows
        ms=load(files['roadmap']).get('roadmap') or []
        out['roadmap_rows']=len(ms);out['milestone_pairs_out_of_sync']=_milestone_drift(wbs,ms)
    out['in_sync']=not (out['tasks_without_wbs'] or out['wbs_id_without_row'] or out['completed_without_evidence'] or out['todo_closable'] or out.get('milestone_pairs_out_of_sync'))
    out['note']='期限を過ぎた ToDo は sheets.overview か todo.overdue で見る。後から増えた人の ToDo は backlog からは分からないので、refresh の案で足す'
    return out

# ---- sheets.overview: the drift of every sheet in one call, read only ---------------------------------
OVERVIEW_SHEETS=('wbs','todo','roadmap','hypotheses','issues','questions','mvps','stakeholders')
OVERVIEW_NEXT={'wbs':'/pm-sheets（sheets.refresh）','todo':'/pm-sheets（sheets.refresh）か /pm-todo','roadmap':'/pm-sheets（sheets.refresh の milestones）',
               'hypotheses':'/pm-hypothesis（会議の記録からの判定の候補は /pm-suggest）','issues':'/pm-issue','questions':'/pm-question','mvps':'/pm-mvp',
               'stakeholders':'/pm-stakeholder（会議の記録に出た新しい人は、候補を本人に見せて足す）'}
MEETINGS_DIR='Documents/meetings'
DAY_RE=re.compile(r'(\d{4})-?(\d{2})-?(\d{2})')
BESIDE_SHEETS=('questions','mvps','stakeholders')   # the sheets an older box may hold beside its registers

def _overview_call(layer,name,inp):
    """One read op through run() (its own checks and holds), as a map. A failure is a held entry, not a stop."""
    try:return run(layer,name,inp)
    except Exception as ex:return {'route':'held','pass':False,'reason':'読めない（'+type(ex).__name__+': '+str(ex)+'）'}

def _meetings(layer,files):
    """Meeting records in Documents/meetings (paths and dates only; their contents are not read) and those dated after the
    last change of the sheets (file times of the sheet files)."""
    try:d=safe_path(layer,MEETINGS_DIR)
    except ValueError as ex:return {'state':'held','count':0,'after_last_sheet_change':[],'reason':'読めない（'+str(ex)+'）'}
    if not d.is_dir():return {'count':0,'after_last_sheet_change':[],'note':MEETINGS_DIR+' が無い'}
    rows=[]
    try:found=sorted(x for x in d.rglob('*') if x.is_file() and not x.is_symlink() and not x.name.startswith('.'))
    except OSError as ex:return {'state':'held','count':0,'after_last_sheet_change':[],'reason':'読めない（'+str(ex)+'）'}
    for p in found:
        m=DAY_RE.search(p.name)
        try:day=date(int(m.group(1)),int(m.group(2)),int(m.group(3))) if m else None
        except ValueError:day=None
        try:when=day or datetime.fromtimestamp(p.stat().st_mtime).date()
        except OSError:continue   # gone since it was listed
        rows.append({'path':str(p.relative_to(layer)),'date':when.isoformat(),'date_from':'name' if day else 'file_time'})
    last=max((datetime.fromtimestamp(q.stat().st_mtime).date().isoformat() for q in files.values() if q.is_file()),default=None)
    return {'count':len(rows),'last_sheet_change':last,'after_last_sheet_change':[r for r in rows if last is None or r['date']>=last],   # same day counts
            'note':'日付は名前の日付、無ければファイルの日時。シートの最後の変更もファイルの日時なので、戻したり写したりすると変わる。同じ日の記録も入れている'}

def _overview_entry(items,counts,next_op,notes=()):
    drift={k:v for k,v in items.items() if v}
    out={'state':'drift' if drift else 'in_sync','counts':counts,'drift':drift}
    if drift:out['next']=next_op
    notes=[n for n in notes if n]
    if notes:out['notes']=notes
    return out

SAVED_FINAL_FIX=('redit は書く前に final の合格を求めるので、redit では直せない。扱いは本人が決める'
                 '（シートを手で直すなら、直したことを Layer の記録に残し、final が通るのを確かめてから試し直す）')
SAVED_FINAL_BLOCKS='（ただし保存済みの箱で final の検証が落ちているので、それを先に直すまで redit では書けない）'

def _saved_final(layer):
    """for a saved box that carries versions, the final check redit_apply runs before it writes, so batch and overview see it first. None for any other box; pass None when it cannot run."""
    import register_edits
    if not register_edits.saved_versionable(layer):return None
    try:
        from validate_package import validate
        root=register_edits.state(layer)[2];r=validate(root,phase='final',layer=layer)
    except Exception as ex:return {'pass':None,'errors':[],'reason':type(ex).__name__+': '+str(ex)[:300]}
    return {'pass':bool(r.get('pass')),'errors':[{'code':e.get('code'),'path':e.get('path'),'message':e.get('message')} for e in r.get('errors') or []]}

def _final_note(fin):
    """One line on a failing (or not run) final for the owner: what failed first, then why redit cannot help."""
    if fin.get('pass') is None:return 'final の検証を実行できない（'+str(fin.get('reason'))+'）。redit_apply も同じ所で止まるので、原因を直すまで redit では書けない'
    e=fin['errors'];head=(str(e[0].get('path'))+' '+str(e[0].get('message'))+('（ほか '+str(len(e)-1)+'件）' if len(e)>1 else '')) if e else '理由なし'
    return '保存済みの箱で final の検証が落ちている（'+head+'。全部は final.errors）。'+SAVED_FINAL_FIX

def _final_sheet(path,files):
    """The sheet key of a final error's path (wbs.yaml#W3 -> wbs), or None."""
    name=str(path or '').split('#')[0].rsplit('/',1)[-1]
    import register_edits
    return next((k for k in register_edits.REGISTERS if k in files and Path(files[k]).name==name),None)   # only the registers redit writes

def sheets_overview(layer,files,inp):
    """The drift of the eight sheets in one call. It calls the read ops that exist (sheets.status, todo.overdue, issue.map,
    question.coverage, mvp.coverage, stakeholder.list) and puts their results side by side; it does not
    work them out again. A sheet the box does not have is 'none' (not a stop); a sheet that cannot be read is 'held'.
    Nothing is written; the meeting records are listed by path and date only."""
    sub={'allow_sensitive':True} if inp.get('allow_sensitive') is True else {}   # the caller has checked the Layer already
    today=str(inp.get('today') or date.today().isoformat());out={}
    try:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',today):raise ValueError
        date.fromisoformat(today)
    except ValueError:raise ValueError('today must be YYYY-MM-DD: '+today) from None
    def held(r):return {'state':'held','reason':r.get('reason')}
    def absent(key):
        if key in BESIDE_SHEETS:
            try:_beside(layer,key)
            except Exception as ex:return {'state':'held','reason':'横に添えたシートの記録が壊れている（'+str(ex)+'）。validate の結果を見て直す'}
        return {'state':'none','reason':'この箱にはこのシートが無い'}
    st=_overview_call(layer,'sheets.status',sub)
    if st.get('route')!='pm':out['wbs']=out['todo']=held(st)
    else:
        out['wbs']=_overview_entry({'tasks_without_wbs':st['tasks_without_wbs'],'wbs_id_without_row':st['wbs_id_without_row'],'completed_without_evidence':st['completed_without_evidence']},
                                   {'rows':st['wbs_rows'],'tasks':st['tasks']},OVERVIEW_NEXT['wbs'],
                                   ['証拠を付けられなかったタスク: '+', '.join(x['id']+'（'+x['reason']+'）' for x in st['evidence_skipped'])] if st['evidence_skipped'] else ())
        if st['evidence_skipped']:out['wbs']['evidence_skipped']=st['evidence_skipped']   # not a drift the sheets can settle (the output is not in the Layer), shown in the line of the sweep
    if 'todo' not in files:out['todo']=absent('todo')
    elif st.get('route')=='pm':
        od=_overview_call(layer,'todo.overdue',{'today':today})
        if od.get('route')!='pm':out['todo']=held(od)
        else:out['todo']=_overview_entry({'todo_closable':st['todo_closable'],'overdue':od['overdue']},
                                         {'rows':st['todo_rows'],'open_without_wbs':len(od['no_wbs'])},OVERVIEW_NEXT['todo'])
    if 'roadmap' not in files:out['roadmap']=absent('roadmap')
    elif st.get('route')!='pm':out['roadmap']=held(st)
    else:out['roadmap']=_overview_entry({'milestone_pairs_out_of_sync':st.get('milestone_pairs_out_of_sync') or []},{'rows':st.get('roadmap_rows',0)},OVERVIEW_NEXT['roadmap'])
    qc=_overview_call(layer,'question.coverage',sub) if 'questions' in files else None
    mc=_overview_call(layer,'mvp.coverage',sub) if 'mvps' in files else None
    if 'hypotheses' not in files:out['hypotheses']=absent('hypotheses')
    else:
        try:hyps=[h for h in (load(files['hypotheses']) or {}).get('hypotheses') or [] if isinstance(h,dict)]
        except (OSError,yaml.YAMLError,AttributeError) as ex:out['hypotheses']={'state':'held','reason':'読めない（'+str(ex)+'）'}
        else:
            by={}
            for h in hyps:by[str(h.get('status'))]=by.get(str(h.get('status')),0)+1
            if mc and mc.get('route')=='pm':unchecked,src=mc['hypotheses_unchecked'],'mvp.coverage'
            elif qc and qc.get('route')=='pm':unchecked,src=qc['hypotheses_without_question'],'question.coverage'
            else:unchecked,src=[],None
            if src is None:out['hypotheses']={'state':'not_checked','counts':{'rows':len(hyps),'by_status':by},'reason':'質問票も試作のシートも無いか読めないので、確かめていない仮説を数えられない','next':OVERVIEW_NEXT['hypotheses']}
            else:out['hypotheses']=_overview_entry({'unchecked':unchecked},{'rows':len(hyps),'by_status':by},OVERVIEW_NEXT['hypotheses'],
                                              ['質問でも試作でも確かめていない仮説は '+src+' から（試作のシートの hypotheses_unchecked と同じもの）',
                                               '会議の記録からの判定の候補は /pm-suggest で拾う（この一覧は判定しない）'])
    if 'issues' not in files:out['issues']=absent('issues')
    else:
        im=_overview_call(layer,'issue.map',None)
        if im.get('route')!='pm':out['issues']=held(im)
        else:
            late=[{'id':i['id'],'due':str(i['due'])} for i in im['issues'] if i.get('status')=='open' and i.get('due') and re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(i['due'])) and str(i['due'])<today]
            out['issues']=_overview_entry({'overdue_open':late},{'rows':len(im['issues']),'open':len(im['open']),'resolved_ratio':im['resolved_ratio']},OVERVIEW_NEXT['issues'])
    for key,res,pick in (('questions',qc,('unlinked_questions','hypotheses_without_question','conflicts','undecided_questions')),
                         ('mvps',mc,('unlinked_mvps','hypotheses_without_mvp','hypotheses_unchecked','conflicts'))):
        if res is None:out[key]=absent(key)
        elif res.get('route')!='pm':out[key]=held(res)
        else:out[key]=_overview_entry({k:res[k] for k in pick},res['counts'],OVERVIEW_NEXT[key],[res.get('question_sheet_note')])
    if 'stakeholders' not in files:out['stakeholders']=absent('stakeholders')
    else:
        if local_only.why(layer) is None:sl=_overview_call(layer,'stakeholder.list',{'allow_sensitive':True})   # only the counts go on from here, and the caller has checked the Layer already
        else:
            try:sl={'route':'pm',**stakeholder_list(load(files['stakeholders']),{'required':[],'optional':[]})}
            except (OSError,ValueError,yaml.YAMLError) as ex:sl={'route':'held','reason':'読めない（'+type(ex).__name__+'）'}
        out['stakeholders']=held(sl) if sl.get('route')!='pm' else _overview_entry({},{'rows':sl['count'],'active':sl['active']},OVERVIEW_NEXT['stakeholders'],
                                                                                   ['名前・連絡先はここには出さない（stakeholder.list で見る）。会議の記録に出た新しい人は、候補を本人に見せて /pm-stakeholder で足す'])
    sheets={k:out[k] for k in OVERVIEW_SHEETS}
    fin=_saved_final(layer);extra={}
    if fin and fin['pass'] is not True:   # redit cannot write while final fails; the sheets say so, overview still writes nothing
        hit={}
        for e in fin['errors']:
            k=_final_sheet(e.get('path'),files)
            if k:hit.setdefault(k,[]).append(e)
        import register_edits
        for k,v in sheets.items():
            if k not in register_edits.REGISTERS:continue   # questions, MVPs and stakeholders are not written through redit
            if k in hit:v['final_errors']=hit[k];v['next']=SAVED_FINAL_FIX
            elif v.get('next'):v['next']=v['next']+SAVED_FINAL_BLOCKS
        extra['final']={**fin,'note':_final_note(fin)}
    return {**extra,'today':today,'sheets':sheets,'drifted':[k for k,v in sheets.items() if v['state']=='drift'],'held':[k for k,v in sheets.items() if v['state']=='held'],
            'none':[k for k,v in sheets.items() if v['state']=='none'],'not_checked':[k for k,v in sheets.items() if v['state']=='not_checked'],
            'in_sync':all(v['state'] in ('in_sync','none') for v in sheets.values()),
            'meetings':_meetings(layer,{k:files[k] for k in OVERVIEW_SHEETS if k in files}),
            'note':'読むだけ（何も書いていない）。ずれの直し方は各シートの next。会議の記録は場所と日付だけを出し、中身は読んでいない（差分の案にするのは sheets.batch）'}

# ---- sheets.sweep: after a task (04-operation Phase 7) and at the end of Inception -------------------
# Every time, only what needs no confirmation is done on its own: the state-only update
# (a todo done on its deliverables, a deliverable as evidence on its WBS row) and the list of drift of every sheet.
# Everything else (new rows, owner, due, hypotheses, issues, questions, MVPs, stakeholders) is only shown as a
# proposal; it is written after the owner's confirmation through /pm-sheets (sheets.batch / the confirmed refresh).
SWEEP_ENTRY='/pm-sheets（ずれから差分の案を1つにまとめ、本人の確定の後に sheets.batch で書く）'
SWEEP_NAMES={'wbs':'WBS','todo':'ToDo','roadmap':'節目','hypotheses':'仮説','issues':'論点','questions':'質問票','mvps':'試作','stakeholders':'ステークホルダー'}
SWEEP_STATE_KEYS={'todo':('todo_closable','id'),'wbs':('completed_without_evidence',None)}   # the drift the state-only update settles

def _sweep_state(layer,sub,apply):
    """The state-only refresh through run(): its own checks (the case's Sheets rule, a saved box, the trial copy left)."""
    try:r=run(layer,'sheets.refresh',{'state_only':True,**sub},apply)
    except Exception as ex:return {'state':'error','reason':type(ex).__name__+': '+str(ex)[:400]}
    if r.get('route')!='pm':
        out={'state':'held','reason':r.get('reason')}
        if r.get('sheets_rules'):out['sheets_rules']=r['sheets_rules']
        return out
    d=r.get('diff') or {}
    s={'todo_close':[x.get('id') for x in d.get('todo_close') or []],'evidence_tasks':list(d.get('evidence_tasks') or []),'skipped':d.get('skipped') or []}
    if r.get('applied'):return {'state':'written',**s,'acceptance_candidates':r.get('acceptance_candidates') or [],'record':r.get('record')}
    if r.get('new_problems'):return {'state':'problems',**s,'new_problems':r['new_problems']}
    if not (s['todo_close'] or s['evidence_tasks']):return {'state':'nothing',**({'skipped':s['skipped']} if s['skipped'] else {})}
    return {'state':'trial',**s}

def _sweep_proposals(ov,st):
    """The drift that is left for the owner: every drifted sheet, less what the state-only update writes (or wrote)."""
    settled={'todo_closable':set(st.get('todo_close') or ()),'completed_without_evidence':set(st.get('evidence_tasks') or ())}
    out=[]
    for k in OVERVIEW_SHEETS:
        v=ov['sheets'][k]
        if v['state'] not in ('drift','not_checked'):continue
        left={}
        for key,items in (v.get('drift') or {}).items():
            if key in settled and st.get('state') in ('written','trial'):
                items=[x for x in items if (x.get('id') if isinstance(x,dict) else x) not in settled[key]]
            if items:left[key]=len(items)
        if v['state']=='not_checked':left['not_checked']=1
        if left:out.append({'sheet':k,'name':SWEEP_NAMES[k],'counts':left,'next':v.get('next')})
    return out

LOCAL_ENTRY='本人が手元で直す（中身が手元の LLM 限定の案件なので、AI は案を作らない）'
SWEEP_RULE_ENTRY='この案件の Sheets の決まりの手順（sheets_rules）'

def _one(v):return ' '.join(str(v).split())   # one line for the completion report

def _sweep_line(st,props,held,entry=SWEEP_ENTRY,final=None,no_evidence=()):
    parts=[]
    if st['state'] in ('written','trial'):
        what=[]
        if st['todo_close']:what.append('ToDo '+'・'.join(map(str,st['todo_close']))+' を済み')
        if st['evidence_tasks']:what.append('WBS に証拠（'+'・'.join(st['evidence_tasks'])+'）')
        parts.append(('状態だけ更新した: ' if st['state']=='written' else '状態だけの更新を書ける: ')+'、'.join(what))
    if st.get('skipped'):parts.append('状態だけの更新で飛ばした: '+'・'.join(_one(x.get('id') or x.get('todo') or x.get('task') or x.get('deliverable') or '?')[:30]+'（'+_one(x.get('reason'))[:40]+'）' for x in st['skipped'][:3])+('ほか' if len(st['skipped'])>3 else ''))   # a todo item names its title, not an id
    if st['state']=='held':parts.append('状態だけの更新は止まった（'+_one(st.get('reason') or '')[:80]+'）')
    elif st['state']=='problems':parts.append('状態だけの更新は書いていない（シートの検査に新しい問題）')
    elif st['state']=='error':parts.append('状態だけの更新は途中で止まった（'+_one(st.get('reason'))[:80]+'。書いた分が残っていないかを sheets.status と Context/pm_sheets の記録で確かめる）')
    if props:parts.append('ずれ: '+'・'.join(p['name']+' '+str(sum(p['counts'].values()))+'件' for p in props)+('（'+entry.replace('（','。').replace('）','')+'）' if entry==LOCAL_ENTRY else '（案は '+entry.split('（')[0]+' で、本人の確定の後に書く）'))
    if no_evidence:parts.append('証拠を付けられなかったタスク: '+'・'.join(_one(x.get('id'))[:30]+'（'+_one(x.get('reason')).split(':')[0][:40]+'）' for x in no_evidence[:3])+(' ほか'+str(len(no_evidence)-3)+'件' if len(no_evidence)>3 else ''))
    if held:parts.append('読めないシート: '+'・'.join(SWEEP_NAMES[k] for k in held))
    if final:parts.append('保存済みの箱で final の検証が'+('実行できない' if final.get('pass') is None else '落ちている')+'（redit では書けない。overview の final）')
    return 'シートの見回り: '+('ずれなし' if not parts else '／'.join(parts))

def sheets_sweep(layer,files,inp,apply):
    sub={'allow_sensitive':True} if inp.get('allow_sensitive') is True else {}   # the caller has checked the Layer already
    st=_sweep_state(layer,sub,apply)
    ov=sheets_overview(layer,files,{**sub,**({'today':inp['today']} if inp.get('today') else {})})   # after the write: the drift as it is now
    props=_sweep_proposals(ov,st)
    entry=SWEEP_RULE_ENTRY if st.get('sheets_rules') else SWEEP_ENTRY   # a case with a Sheets rule is written by its own procedure
    closed=local_only.why(layer) is not None   # the drift is counted, but no draft is made from the content
    if closed:
        entry=LOCAL_ENTRY
        for p in props:p['next']=LOCAL_ENTRY
    ids={x['id'] for x in ov['sheets']['wbs'].get('drift',{}).get('wbs_id_without_row',[])}   # already counted as drift
    skip=[x for x in ov['sheets']['wbs'].get('evidence_skipped',[]) if x['id'] not in ids]
    out={'state_update':st,'overview':ov,'proposals':props,'line':_sweep_line(st,props,ov['held'],entry,ov.get('final'),skip),
         'note':'書いたのは状態だけの更新だけ。proposals は案を出すだけで、書くのは本人の確定の後（'+(LOCAL_ENTRY if closed else SWEEP_ENTRY)+'）。質問を足さない'}
    if props:
        out['entry']=entry
        out['hold_log']='保留: シートの案（'+'・'.join(p['name'] for p in props)+'）。'+entry
    if st.get('sheets_rules'):out['sheets_rules']=st['sheets_rules'];out['entry']=entry
    if closed:out['local_only']=True
    return out

def _wbs_ids(m):
    """The wbs_ids of a milestone as validate reads them: a list, one string as a list of one, anything else empty."""
    v=m.get('wbs_ids') if isinstance(m,dict) else None
    return list(v) if isinstance(v,list) else ([v] if isinstance(v,str) and v else [])

def _milestone_drift(wbs_rows,ms_rows):
    """Pairs where a WBS row's milestone_id and the roadmap's wbs_ids disagree (either side). Reads only."""
    rows={r.get('id'):r for r in wbs_rows if isinstance(r,dict)};ms={m.get('id'):m for m in ms_rows if isinstance(m,dict)};out=[]
    for w,r in rows.items():
        m=r.get('milestone_id')
        if m in (None,''):continue
        if m not in ms:out.append({'wbs_id':w,'milestone_id':m,'problem':'WBS の行の milestone_id の節目が roadmap に無い'})
        elif w not in _wbs_ids(ms[m]):out.append({'wbs_id':w,'milestone_id':m,'problem':'WBS の行は節目 '+str(m)+' を指すが、その節目の wbs_ids にこの行が無い'})
    for m,x in ms.items():
        for w in _wbs_ids(x):
            if w not in rows:out.append({'wbs_id':w,'milestone_id':m,'problem':'節目の wbs_ids にある行が WBS に無い'})
            elif rows[w].get('milestone_id')!=m:out.append({'wbs_id':w,'milestone_id':m,'problem':'節目の wbs_ids にあるが、WBS の行の milestone_id は '+str(rows[w].get('milestone_id'))})
    return out

def _milestone_plan(inp,wbs_rows,files):
    """The checked pairs of the draft and what writing them changes: (pairs, skipped). Raises ValueError; reads only."""
    v=inp.get('milestones')
    if v in (None,[]):return [],[]
    if 'roadmap' not in files:raise ValueError('milestones: この箱には節目のシート（roadmap.yaml）が無い（AIPM ライトモードのシートは WBS と ToDo だけ。何も書いていません）')
    if not isinstance(v,list):raise ValueError('milestones must be a list of {wbs_id, milestone_id}')
    rows={r.get('id'):r for r in wbs_rows if isinstance(r,dict)};ms={m.get('id'):m for m in load(files['roadmap']).get('roadmap') or [] if isinstance(m,dict)}
    pairs,skipped,seen=[],[],set()
    for n,x in enumerate(v):
        loc='milestones['+str(n)+']'
        if not isinstance(x,dict) or set(x)!=set(MILESTONE_PAIR):raise ValueError(loc+' must be a map with '+', '.join(MILESTONE_PAIR))
        w,m=x['wbs_id'],x['milestone_id']
        if w not in rows:raise ValueError(loc+'.wbs_id: WBS row not found: '+str(w)+'（今ある行だけを組にする。この案で足す行は、書いた後にもう一度 refresh で組にする）')
        if m not in ms:raise ValueError(loc+'.milestone_id: milestone not found: '+str(m)+'（節目を足すのは計画と redit。何も書いていません）')
        if w in seen:raise ValueError(loc+'.wbs_id: twice: '+str(w))
        seen.add(w)
        if rows[w].get('status')=='cancelled':raise ValueError(loc+': WBS row '+str(w)+' is cancelled')
        if ms[m].get('status')=='cancelled':raise ValueError(loc+': milestone '+str(m)+' is cancelled')
        others=[k for k,y in ms.items() if k!=m and w in _wbs_ids(y)]
        before=rows[w].get('milestone_id')
        if before==m and w in _wbs_ids(ms[m]) and not others:
            skipped.append({'wbs_id':w,'milestone_id':m,'reason':'既に組になっている'});continue
        pairs.append({'wbs_id':w,'milestone_id':m,'milestone_id_before':before if before not in ('',) else None,'removed_from':others})
    return pairs,skipped

def _draft_rows(inp,tasks):
    """The checked draft: (wbs items, todo items). Raises ValueError with the reason; nothing is written by this function."""
    by={t['id']:t for t in tasks};wbs,todo=[],[]
    for name in ('wbs','todo'):
        if inp.get(name) is not None and not isinstance(inp[name],list):raise ValueError(name+' must be a list')
    for n,x in enumerate(inp.get('wbs') or []):
        loc='wbs['+str(n)+']'
        if not isinstance(x,dict) or set(x)-set(DRAFT_WBS):raise ValueError(loc+' must be a map with only '+', '.join(DRAFT_WBS))
        for k in ('deliverable','exit_criteria'):
            if not isinstance(x.get(k),str) or not x[k].strip():raise ValueError(loc+'.'+k+' is required')
        st=x.get('status') or 'planned'
        if st not in WBS_NEW_STATUS:raise ValueError(loc+'.status must be draft or planned（完了した分の証拠と受け入れの候補は、書く段で wbs-candidate が付ける）')
        ft=_task_list(x.get('from_tasks'),loc+'.from_tasks')
        if not ft:raise ValueError(loc+'.from_tasks is required（どのタスクの成果かを書く。指すタスクの無い行には証拠が付かない）')
        for t in ft:
            if t not in by:raise ValueError(loc+'.from_tasks: task not found in backlog: '+t)
            if not _row_task(by[t]):raise ValueError(loc+'.from_tasks: '+t+' は行にしないタスク（management・coordination、output なし、運用タスク、cancelled）')
        owners={str(by[t].get('owner')) if by[t].get('owner') not in (None,'') else None for t in ft}
        allowed={UNKNOWN}|(owners if len(owners)==1 and None not in owners else set())   # every task of the row has that same owner
        ow=x.get('owner') if x.get('owner') not in (None,'') else UNKNOWN
        if ow not in allowed:raise ValueError(loc+'.owner must be '+UNKNOWN+' or the owner of its from_tasks（推測で埋めない）')
        wbs.append({'deliverable':x['deliverable'].strip(),'exit_criteria':x['exit_criteria'].strip(),'owner':ow,'status':st,'from_tasks':ft})
    for n,x in enumerate(inp.get('todo') or []):
        loc='todo['+str(n)+']'
        if not isinstance(x,dict) or set(x)-set(DRAFT_TODO):raise ValueError(loc+' must be a map with only '+', '.join(DRAFT_TODO))
        if not isinstance(x.get('title'),str) or not x['title'].strip():raise ValueError(loc+'.title is required')
        ft=x.get('from_task')
        if ft not in (None,'') and ft not in by:raise ValueError(loc+'.from_task: task not found in backlog: '+str(ft))
        src=by.get(ft) if ft not in (None,'') else None
        if src is not None and x.get('source') not in (None,''):raise ValueError(loc+': source と from_task は片方だけ（タスクに由来するなら from_task、会議などに由来するなら source）')
        st=x.get('status') or 'todo'
        if st not in ('todo','doing','done'):raise ValueError(loc+'.status must be todo / doing / done')
        if st=='done' and not (src and src.get('status') in DONE_TASK):raise ValueError(loc+'.status done は、from_task が completed のときだけ（人が済ませたかを AI は決めない）')
        allowed={UNKNOWN}|({str(src['owner'])} if src and src.get('owner') not in (None,'') else set())
        ow=x.get('owner') if x.get('owner') not in (None,'') else UNKNOWN
        if ow not in allowed:raise ValueError(loc+'.owner must be '+UNKNOWN+' or the owner of its from_task（推測で埋めない。本人に確かめた owner は pm-todo で入れる）')
        if x.get('due') not in (None,'') and not (src and str(src.get('due') or '')==str(_text(x['due']))):raise ValueError(loc+'.due は from_task に同じ期限が書いてあるときだけ（推測で埋めない）')
        row={'title':x['title'].strip(),'status':st,'owner':ow}
        for k in ('due','note'):
            if x.get(k) not in (None,''):row[k]=_text(x[k])
        row['source']=str(x['source']).strip() if x.get('source') not in (None,'') else (ft if ft not in (None,'') else None)
        if row['source'] is None:del row['source']
        if ft not in (None,''):row['_from_task']=ft
        for k in TODO_KNOT:
            if x.get(k) not in (None,''):row[k]=_text(x[k])
        todo.append(row)
    return wbs,todo

def _refresh_diff(layer,inp,files,rc):
    """What a refresh would write, from the draft and the Layer as it is now. Pure: reads only."""
    intent=load(safe_path(layer,'intent.yaml')) or {}
    tasks=_tasks(layer);by={t['id']:t for t in tasks}
    wbs_data=load(files['wbs']);todo_data=load(files['todo'])
    wbs_rows=wbs_data.get('wbs') or [];todo_rows=todo_data.get('todo') or []
    if inp.get('scope_id') not in (None,'') and inp['scope_id']!=intent.get('scope_id'):raise ValueError('案の scope_id（'+str(inp['scope_id'])+'）がこの Layer（'+str(intent.get('scope_id'))+'）と違う（別の Layer の案。何も書いていません）')
    dw,dt=_draft_rows(inp,tasks)
    add_rows,attach,skipped=[],{},[]
    row_by={r.get('id'):r for r in wbs_rows if isinstance(r,dict)};by_deliv={}
    for r in wbs_rows:
        if isinstance(r,dict):by_deliv.setdefault(str(r.get('deliverable')).strip(),r.get('id'))
    new_deliv=set();taken=set();CLOSED=('cancelled','accepted','partially_accepted','pending_acceptance')   # such a row takes no more tasks here: its acceptance is with a person (or it is gone)
    for x in dw:
        ft=[t for t in x['from_tasks'] if t not in taken]
        free=[t for t in ft if by[t].get('wbs_id') in (None,'')]
        linked=[by[t]['wbs_id'] for t in ft if by[t].get('wbs_id') not in (None,'','none') and by[t]['wbs_id'] in row_by]
        if x['from_tasks'] and not free:skipped.append({'deliverable':x['deliverable'],'reason':'指しているタスクには既に wbs_id がある（またはこの案の別の行が指している）'});continue
        if len(set(linked))>1 or (linked and str(row_by[linked[0]].get('deliverable')).strip()!=x['deliverable']):   # never join a task to a row that is another deliverable: a written wbs_id cannot be changed
            skipped.append({'deliverable':x['deliverable'],'reason':'指しているタスクの一部は別の成果の行（'+'・'.join(sorted(set(linked)))+'）に付いている。タスク '+'・'.join(free)+' はつながない（その行につなぐなら、行と同じ deliverable で書く）'});continue
        target=linked[0] if linked else by_deliv.get(x['deliverable'])   # the deliverable already has a row (a task of it has one, or the same deliverable text)
        if target is not None:
            if not free:skipped.append({'deliverable':x['deliverable'],'reason':'同じ deliverable の行（'+str(target)+'）が既にある'});continue
            if row_by[target].get('status') in CLOSED:skipped.append({'deliverable':x['deliverable'],'reason':'行 '+str(target)+' は '+str(row_by[target].get('status'))+'。タスク '+'・'.join(free)+' はつながない（新しい成果なら deliverable を変えて書く）'});continue
            attach.setdefault(target,[]).extend(free);taken.update(free);continue
        if x['deliverable'] in new_deliv:skipped.append({'deliverable':x['deliverable'],'reason':'この案の中に同じ deliverable の行がある'});continue
        add_rows.append({'deliverable':x['deliverable'],'exit_criteria':x['exit_criteria'],'owner':x['owner'],'status':x['status'],'tasks':free});taken.update(free);new_deliv.add(x['deliverable'])
    titles={str(r.get('title')).strip() for r in todo_rows if isinstance(r,dict)};add_todo=[]
    open_sources={t for r in todo_rows if isinstance(r,dict) and r.get('status') in OPEN_TODO for t in _source_tasks(r)}
    for r in dt:
        if r['title'] in titles:skipped.append({'todo':r['title'],'reason':'同じ題名の行が既にある'});continue
        if r.get('_from_task') in open_sources:skipped.append({'todo':r['title'],'reason':'同じタスク（'+r['_from_task']+'）に由来する開いた行が既にある（もう1件足すなら pm-todo）'});continue
        if r.get('_from_task'):open_sources.add(r['_from_task'])
        r={k:v for k,v in r.items() if k!='_from_task'};r['note']=REFRESH_NOTE+('。'+str(r['note']) if r.get('note') else '');add_todo.append(r);titles.add(r['title'])
    close=_todo_closable(tasks,todo_rows)
    if inp.get('state_only') is True:   # without the owner's confirmation a todo closes only on deliverables that are in the Layer
        keep=[]
        for c in close:
            miss=[s for s in c['source_tasks'] if not _outs(by[s]) or not all(_out_state(layer,o)=='there' for o in _outs(by[s]))]   # an output outside the Layer is no evidence here
            if miss:skipped.append({'todo':c['title'],'reason':'source の Task（'+'・'.join(miss)+'）の成果物が Layer に無い（証拠が無いので状態だけの更新では閉じない。本人の言葉があれば owner_done で）'})
            else:keep.append(c)
        close=keep
    owner_done=_owner_done(inp,todo_rows)
    closing={c['id'] for c in close}
    for o in [o for o in owner_done if o['id'] in closing]:skipped.append({'todo':o['title'],'reason':'source の Task の完了で閉じる（本人の言葉は note に足さない）'})
    owner_done=[o for o in owner_done if o['id'] not in closing]
    # the sheets after the row changes, in memory (ids, checks of the existing writers); evidence comes after
    new_wbs={'wbs':[dict(r) if isinstance(r,dict) else r for r in wbs_rows]};w_inp={'rows':[dict(r) for r in add_rows],'attach':{k:list(v) for k,v in attach.items()}}
    made=wbs_write('add',layer,new_wbs,w_inp,None,rc,None) if (add_rows or attach) else []
    task_wbs=w_inp.get('_task_wbs') or {}
    plan=_backlog_plan(layer,task_wbs)
    new_todo={'todo':[dict(r) if isinstance(r,dict) else r for r in todo_rows]};spec=rc['files']['todo'];todo_ids=[]
    for r in add_todo:
        row={'id':_next_id(new_todo['todo'],'D'),'title':r['title'],'status':r['status'],'owner':r['owner']}
        row.update({k:r[k] for k in ('source','due','note') if k in r})
        knot={k:r[k] for k in TODO_KNOT if k in r};_knot_check(spec,knot);row.update(knot)
        new_todo['todo'].append(row);todo_ids.append(row['id'])
    today=date.today().isoformat()
    for c in close:
        r=_row(new_todo['todo'],c['id'],'todo');r['status']='done';r['updated_on']=today
        add='source の Task（'+'・'.join(c['source_tasks'])+'）が完了（pm-sheets refresh）'
        if add not in str(r.get('note') or ''):r['note']=(str(r['note']).rstrip()+' '+add) if str(r.get('note') or '').strip() else add
    for o in owner_done:
        r=_row(new_todo['todo'],o['id'],'todo');r['status']='done';r['updated_on']=o['said_on']
        add='本人の言葉で済み（'+o['said_on']+'）「'+o['quote']+'」（pm-sheets refresh）'
        if add not in str(r.get('note') or ''):r['note']=(str(r['note']).rstrip()+' '+add) if str(r.get('note') or '').strip() else add
    pairs,ms_skipped=_milestone_plan(inp,wbs_rows,files);skipped+=ms_skipped;new_ms=None
    if pairs:   # both sides of each pair, in memory
        new_ms={'roadmap':[dict(m) if isinstance(m,dict) else m for m in load(files['roadmap']).get('roadmap') or []]}
        ms_by={m.get('id'):m for m in new_ms['roadmap'] if isinstance(m,dict)}
        for p in pairs:
            _row(new_wbs['wbs'],p['wbs_id'],'wbs')['milestone_id']=p['milestone_id']
            for k in p['removed_from']:ms_by[k]['wbs_ids']=[w for w in _wbs_ids(ms_by[k]) if w!=p['wbs_id']]
            wl=_wbs_ids(ms_by[p['milestone_id']])
            if p['wbs_id'] not in wl:wl.append(p['wbs_id'])
            ms_by[p['milestone_id']]['wbs_ids']=wl
    ev=_evidence_todo(layer,tasks,new_wbs['wbs'],task_wbs)
    diff={'wbs_add':[{'id':i,**{k:r[k] for k in ('deliverable','exit_criteria','owner','status','tasks')}} for i,r in zip(made,add_rows)],
          'wbs_attach':attach,'task_wbs':task_wbs,
          'todo_add':[{'id':i,**r} for i,r in zip(todo_ids,add_todo)],
          'todo_close':close,'todo_done_by_owner':owner_done,'evidence_tasks':ev['ready'],'evidence_skipped':ev['skipped'],'skipped':skipped}
    if 'roadmap' in files:diff['milestone_pairs']=pairs   # a box with registers only: the light diff (and its digest) stays as it was
    base={n:_sha_file(files[n]) for n in ('wbs','todo','roadmap') if n in files};bq=safe_path(layer,'backlog.yaml');base['backlog']=_sha_file(bq) if bq.is_file() else None
    digest=_sha_text(yaml.safe_dump({'diff':diff,'base':base,'packet_sha256':inp.get('packet_sha256')},allow_unicode=True,sort_keys=True))
    empty=not (add_rows or attach or add_todo or close or owner_done or ev['ready'] or pairs)
    return {'diff':diff,'digest':digest,'empty':empty,'base':base,'new_wbs':new_wbs,'new_todo':new_todo,'new_roadmap':new_ms,'plan':plan,'wbs_changed':bool(add_rows or attach or pairs),'todo_changed':bool(add_todo or close or owner_done)}

def _sha_text(s):
    import hashlib
    return hashlib.sha256(s.encode('utf-8')).hexdigest()

def _sha_file(p):
    import hashlib
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def _trial_problems(layer,d,files,sensitive=False):
    """New problems the sheets would get, checked on a copy (the Layer is not touched). None when the copy cannot stand in
    for the Layer (the two sheets added to an aipm Layer: their check needs the whole aipm box)."""
    import shutil,tempfile
    if _registers_box(layer):return _trial_in_place(layer,d,files)   # as every write of the registers, tried in place and put back
    if _light_kind(layer)!=light.LIGHT_KIND or select(layer) or sensitive:return None   # a sensitive Layer is not copied out of the Layer, not even for a moment
    with tempfile.TemporaryDirectory() as tmp:
        copy=Path(tmp)/'L';copy.mkdir()
        for name in ('intent.yaml','backlog.yaml'):
            if safe_path(layer,name).is_file():shutil.copy2(safe_path(layer,name),copy/name)
        shutil.copytree(files['wbs'].parent,copy/files['wbs'].parent.name)
        rec=safe_path(layer,'Context/aipm_recommendation')
        if rec.is_dir():shutil.copytree(rec,copy/'Context/aipm_recommendation')
        before=_registers_problems(copy)   # evidence files are missing in the copy before and after alike, so they cancel out
        box=copy/files['wbs'].parent.name
        _dump(box/files['wbs'].name,d['new_wbs']);_dump(box/files['todo'].name,d['new_todo'])
        if d['plan'] is not None:(copy/'backlog.yaml').write_text(d['plan'][2],encoding='utf-8')
        return [{'code':a,'path':b,'message':m} for a,b,m in sorted(_registers_problems(copy)-before)]

def _registers_box(layer):
    """An aipm box with registers (not the light sheets, not the two sheets added to an aipm Layer)."""
    return bool(select(layer)) and 'registers_contract_version' in build_contract(layer)

def _refresh_targets(layer,d,files):
    """{name: (path, new bytes)} of the files a refresh writes before the evidence step."""
    out={}
    if d['wbs_changed']:out['wbs']=(files['wbs'],yaml.safe_dump(d['new_wbs'],allow_unicode=True,sort_keys=False).encode('utf-8'))
    if d['todo_changed']:out['todo']=(files['todo'],yaml.safe_dump(d['new_todo'],allow_unicode=True,sort_keys=False).encode('utf-8'))
    if d.get('new_roadmap') is not None:out['roadmap']=(files['roadmap'],yaml.safe_dump(d['new_roadmap'],allow_unicode=True,sort_keys=False).encode('utf-8'))
    if d['plan'] is not None:out['backlog']=(d['plan'][0],d['plan'][2].encode('utf-8'))
    return out

def _trial_left(layer):
    """A trial copy left behind (a trial that was killed): the sheets may hold rows nobody confirmed."""
    d=safe_path(layer,REFRESH_DIR)
    left=sorted(q.name for q in d.glob('_trial_*')) if d.is_dir() else []
    if not left:return None
    return {'route':'held','pass':False,'reason':'前の pm-sheets refresh の試しが途中で止まった控えが残っている（'+', '.join(REFRESH_DIR+'/'+x for x in left)+'）。シート・backlog に確定していない中身が残っているかもしれないので、控え（<名前>.before）と今のファイルを比べ、戻すかを本人が決める。戻した（または今のままでよいと決めた）後に控えのフォルダを片づけてから呼び直す（何も読み出していません・何も書いていません）'}

def _trial_in_place(layer,d,files):
    """New problems of the registers check if the refresh (without the evidence step) were written; every file is put back
    (bytes and times) also when the check is interrupted. A file someone else changed during the trial is left and named."""
    t=_refresh_targets(layer,d,files)
    raw={k:p.read_bytes() for k,(p,_) in t.items()};st={k:p.stat() for k,(p,_) in t.items()}
    import hashlib
    for k,(p,_) in t.items():
        if k in d['base'] and hashlib.sha256(raw[k]).hexdigest()!=d['base'][k]:raise ValueError(str(p.relative_to(layer))+' が差分を作った後に変わった（何も書いていません。試すところからやり直す）')
    before=_registers_problems(layer);put=[];new=None;left=[]
    # the bytes before the trial are kept inside the Layer (never outside: a sensitive Layer stays in place) until
    # every file is back, so a killed trial leaves a way back; the folder is removed when the trial ends normally
    stamp=datetime.now().strftime('%Y%m%dT%H%M%S%f');keep=safe_path(layer,REFRESH_DIR+'/_trial_'+stamp);keep.mkdir(parents=True)
    (keep/'README.txt').write_text('pm-sheets refresh の試しの途中の控え（書く前の中身）。このフォルダが残っていたら試しが途中で止まった。中のファイルを元の場所へ戻してから消す\n'+''.join(k+': '+str(p.relative_to(layer))+'\n' for k,(p,_) in t.items()))
    for k in t:(keep/(k+'.before')).write_bytes(raw[k])
    try:
        for k,(p,data) in t.items():put.append(k);p.write_bytes(data)
        try:new=sorted(_registers_problems(layer)-before)
        except Exception:new=[('E_OPS','','check failed after writing')]
    finally:
        for k in put:
            p,data=t[k];now=p.read_bytes()
            if now==raw[k]:continue   # the write never started
            if now!=data and not data.startswith(now):left.append(str(p.relative_to(layer)));continue   # a half-written file of this trial goes back too
            p.write_bytes(raw[k]);os.utime(p,ns=(st[k].st_atime_ns,st[k].st_mtime_ns))
        if not left:
            for q in keep.iterdir():q.unlink()
            keep.rmdir()
    if left:raise ValueError('試している間に他の人が変えたので、戻さずに今のままにした: '+', '.join(left)+'（試す前の中身は '+REFRESH_DIR+'/_trial_'+stamp+'/ にある）')
    return [{'code':a,'path':b,'message':m} for a,b,m in new]

def _format_lost(files,names):
    """[{file, lost}] of the sheets a rewrite would take comments or hand formatting from (a sheet the tools wrote loses nothing)."""
    return [{'file':files[n].name,'lost':k} for n in names for k in [rewrite_loss(files[n])] if k]

def sheets_refresh(layer,inp,apply,files,rc):
    import package   # wbs_candidate is looked up at call time
    state=inp.get('state_only')
    if state not in (None,True,False):raise ValueError('state_only must be true or false')
    state=state is True
    ref=[]
    try:rules=sheets_rules(layer,ref);rules_error=None
    except ValueError as ex:rules,rules_error=None,str(ex)
    if state:
        if rules_error:return {'route':'held','pass':False,'op':'sheets.refresh','state_only':True,'reason':rules_error+'（読めないので、状態だけの更新は書かずに止まる。何も書いていません）'}
        if rules:return {'route':'held','pass':False,'op':'sheets.refresh','state_only':True,'sheets_rules':rules,'reason':'この案件には Sheets の書き方の決まりがある（sheets_rules）。状態だけの更新でも書かずに止まる。その決まりの手順で書く（何も書いていません）。決まりではない文を拾ったときは、本人が確かめた後に backlog の一番上へ sheets_rules: [] を書けば解ける'}
        if inp.get('wbs') or inp.get('todo'):return {'route':'held','pass':False,'op':'sheets.refresh','state_only':True,'reason':'状態だけの更新（state_only）に新しい行の案（wbs・todo）がある。新しい行・wbs_id・owner・期限は本人の確定が要る範囲なので、state_only を外して普段の refresh で確定を取る（何も書いていません）'}
        if inp.get('milestones'):return {'route':'held','pass':False,'op':'sheets.refresh','state_only':True,'reason':'状態だけの更新（state_only）に節目の組の案（milestones）がある。節目と WBS の組は本人の確定が要る範囲なので、state_only を外して普段の refresh で確定を取る（何も書いていません）'}
        if _registers_box(layer):   # a saved box that cannot carry versions (run stopped the others): no write without a confirmation
            import register_edits
            if register_edits.saved(layer):return {'route':'held','pass':False,'op':'sheets.refresh','state_only':True,'reason':'保存済みの箱（版を持てない形）なので、確定なしでは書かない。先に migrate-sheets で sheets_v1 へ移す。確定を取った普段の refresh なら書ける（何も書いていません）'}
    d=_refresh_diff(layer,inp,files,rc)
    head={'route':'pm','op':'sheets.refresh','diff':d['diff'],'digest':d['digest']}
    if state:head['state_only']=True
    if rules_error:head['sheets_rules_error']=rules_error   # the confirmed refresh goes on as before
    if ref:head['sheets_rules_reference']=ref   # guardrails of finished tasks: not a stop, shown for the owner
    if rules:head['sheets_rules']=rules   # shown with the confirmation question: the owner weighs the diff against the case's rule
    if d['empty']:return {**head,'applied':False,'tried':True,'note':'足す行も、付ける wbs_id も、閉じる ToDo も、足す証拠も'+('、合わせる節目の組も' if 'roadmap' in files else '')+'無い（何も書いていません）'}
    lost=_format_lost(files,[n for n in ('wbs','todo','roadmap') if n in files and (d[n+'_changed'] if n!='roadmap' else d.get('new_roadmap') is not None) or (n=='wbs' and d['diff']['evidence_tasks'])])
    if lost and state:   # nobody confirmed this write, so it takes nothing away that a person put there
        return {**head,'route':'held','pass':False,'format_lost':lost,'reason':'、'.join(x['file']+' に手で書いた'+x['lost'] for x in lost)+'があり、書き直すと失われるので書いていない。普段の refresh で確定を取って書く（何も書いていません）'}
    if lost:head['format_lost']=lost   # shown with the confirmation question
    probs=_trial_problems(layer,d,files,sensitive=inp.get('allow_sensitive') is True or local_only.why(layer) is not None)
    if probs is not None:head['new_problems']=probs
    if probs:return {**head,'applied':False,'tried':True,'note':'書くとシートの検査に新しい問題が出るので書かない（案を直す。Layer は元のまま）'}
    if not apply:return {**head,'applied':False,'tried':True,'note':'試しただけ（Layer は元のまま）。'+('状態だけの更新なので、同じ入力に --apply を付ければ確定なしで書く' if state else 'この差分を本人が確定したら、入力に digest: <この digest> を足して --apply')}
    if not state and inp.get('digest')!=d['digest']:
        return {**head,'applied':False,'tried':True,'note':'digest が合わないので書いていない（入力に digest が無い、案が変わった、または試した後に Layer のシート・backlog が変わった）。この差分を本人に見せ直し、確定の後に新しい digest で --apply'}
    bq=safe_path(layer,'backlog.yaml');targets={'wbs':files['wbs'],'todo':files['todo']}
    if 'roadmap' in files:targets['roadmap']=files['roadmap']
    if bq.is_file():targets['backlog']=bq
    raw={k:p.read_bytes() for k,p in targets.items()};times={k:p.stat() for k,p in targets.items()}
    import hashlib
    for k in targets:   # the files are still the ones the diff (and the digest the owner saw) was made from
        if hashlib.sha256(raw[k]).hexdigest()!=d['base'][k]:raise ValueError(str(targets[k].relative_to(layer))+' が差分を作った後に変わった（何も書いていません。試すところからやり直す）')
    mine=dict(raw)   # per file: the bytes this run last put (or is putting) there
    stamp=datetime.now().strftime('%Y%m%dT%H%M%S');n=1
    while safe_path(layer,REFRESH_DIR+'/'+stamp+('' if n==1 else '-'+str(n))).exists():n+=1   # two runs in the same second
    stamp+=('' if n==1 else '-'+str(n));keep_dir=safe_path(layer,REFRESH_DIR+'/'+stamp)
    (keep_dir/'before').mkdir(parents=True)
    for k,p in targets.items():(keep_dir/'before'/p.name).write_bytes(raw[k])
    def put(k,data):
        """Write one file only when it is still as this run left it; remember what is being written before writing."""
        if targets[k].read_bytes()!=mine[k]:raise ValueError(str(targets[k].relative_to(layer))+' を他の人が変えたので、上書きせずに止める')
        mine[k]=data;targets[k].write_bytes(data)
    before=_registers_problems(layer);done=False;left=[];why=None;results=[]
    try:
        if d['wbs_changed']:put('wbs',yaml.safe_dump(d['new_wbs'],allow_unicode=True,sort_keys=False).encode('utf-8'))
        if d['todo_changed']:put('todo',yaml.safe_dump(d['new_todo'],allow_unicode=True,sort_keys=False).encode('utf-8'))
        if d.get('new_roadmap') is not None:put('roadmap',yaml.safe_dump(d['new_roadmap'],allow_unicode=True,sort_keys=False).encode('utf-8'))
        if d['plan'] is not None:
            if targets['backlog'].read_bytes()!=mine['backlog']:raise ValueError('backlog.yaml を他の人が変えたので、上書きせずに止める')
            mine['backlog']=d['plan'][2].encode('utf-8');_write_backlog(d['plan'][0],d['plan'][2])
        for t in d['diff']['evidence_tasks']:
            if targets['wbs'].read_bytes()!=mine['wbs']:raise ValueError('wbs.yaml を他の人が変えたので、上書きせずに止める')
            r=package.wbs_candidate(layer,t);mine['wbs']=targets['wbs'].read_bytes()
            results.append({'task':t,**{k:r.get(k) for k in ('wbs_id','status_before','status','pending_tasks','reason') if r.get(k) is not None}})
        new=sorted(_registers_problems(layer)-before)
        if new:raise ValueError('書いた後の検査に新しい問題が出た（書いた分は戻します）: '+'; '.join(m for _,_,m in new)[:400])
        done=True
    except BaseException as ex:
        why=ex;raise
    finally:
        if not done:   # put back what is still as this run wrote it (also a half-written file); a file someone else touched is left and named
            for k,p in targets.items():
                now=p.read_bytes()
                if now==raw[k]:continue
                if now==mine[k] or mine[k].startswith(now):p.write_bytes(raw[k]);os.utime(p,ns=(times[k].st_atime_ns,times[k].st_mtime_ns))
                else:left.append(str(p.relative_to(layer)))
            (keep_dir/'rolled_back.yaml').write_text(yaml.safe_dump({'digest':d['digest'],'reason':str(why)[:400],'left_as_is':left},allow_unicode=True,sort_keys=False))
            if left:raise ValueError('書き込みの途中で失敗した（'+str(why)[:300]+'）。他の人が変えたファイルは戻していない: '+', '.join(left)+'（書く前の中身は '+REFRESH_DIR+'/'+stamp+'/before/ にある）')
    (keep_dir/'applied.yaml').write_text(yaml.safe_dump({'mode':'state_only' if state else 'confirmed','digest':d['digest'],'diff':d['diff'],'evidence':results,
        'approved_note':'状態だけの更新（済みと日付・証拠だけ。1件ずつの確定なし）' if state else '本人が差分を確定した後に --apply（確定の言葉は呼んだ側が Layer に残す）'},allow_unicode=True,sort_keys=False))
    cand=[r for r in results if r.get('status')=='pending_acceptance' and r.get('status_before')!='pending_acceptance']
    return {**head,'applied':True,'evidence':results,'acceptance_candidates':sorted({r['wbs_id'] for r in cand}),'record':REFRESH_DIR+'/'+stamp,
            'note':'受け入れの候補（pending_acceptance）を accepted にするのは人'}

# ---- stakeholder.list / stakeholder.add / stakeholder.update: rows of the stakeholders sheet (contract v5) ----
STAKE_TEXT=('name','role','organization','involvement','interest','contact','note')
STAKE_NEW=STAKE_TEXT+('category','influence','updated_on','sources','allow_same_name')
STAKE_INPUT={'add':(STAKE_NEW,('name',)),'update':(('id','status','clear')+STAKE_NEW,('id',))}

def _stake_rows(data):
    """The row list of the sheet, or a stop when the file is not the map the contract asks for."""
    rows=data.get('stakeholders') if isinstance(data,dict) else None
    if not isinstance(rows,list):raise ValueError('ステークホルダーのシートの形が契約と違います（stakeholders: の下に行のリストが要る）。validate の結果を見て直してから呼ぶ（何も書いていません）')
    return rows

def _stake_values(spec,inp):
    """The row values named in the input, checked: one-line text, the value lists of the contract, a real day that is not
    in the future, sources as a list of strings. Empty values are left out (nothing is guessed)."""
    out={}
    for k in STAKE_TEXT:
        v=inp.get(k)
        if v in (None,''):continue
        if not isinstance(v,str) or not v.strip() or len(v.strip().splitlines())!=1:raise ValueError(k+' must be one line of text that is not blank（何も書いていません）')
        out[k]=v.strip()
    for k in ('category','influence','status'):
        v=inp.get(k)
        if v in (None,''):continue
        if v not in spec[k]:raise ValueError(k+' must be one of '+'/'.join(spec[k])+'（何も書いていません）')
        out[k]=v
    u=inp.get('updated_on')
    if u not in (None,''):
        try:ok=isinstance(u,str) and date.fromisoformat(u).isoformat()==u
        except ValueError:ok=False
        if not ok:raise ValueError('updated_on must be a real date YYYY-MM-DD（何も書いていません）')
        if u>date.today().isoformat():raise ValueError('updated_on must not be in the future（何も書いていません）')
        out['updated_on']=u
    src=inp.get('sources')
    if src not in (None,'',[]):
        if not isinstance(src,list) or any(not isinstance(v,str) or not v.strip() for v in src):raise ValueError('sources must be a list of strings（何も書いていません）')
        out['sources']=list(dict.fromkeys(v.strip() for v in src))
    return out

def _same_person(r,name,org):
    squash=lambda v:re.sub(r'\s+','',str(v or ''))
    return squash(r.get('name'))==squash(name) and (not squash(org) or not squash(r.get('organization')) or squash(org)==squash(r.get('organization')))

def stakeholder_write(verb,layer,data,inp,c,rc,hyps):
    rows=_stake_rows(data);spec=rc['files']['stakeholders'];vals=_stake_values(spec,inp)
    twin='同じ名前の行がもうあります（{}）。その人なら stakeholder.update で直す。別の人なら入力に allow_same_name: true を書く（何も書いていません）'
    if verb=='add':
        if 'name' not in vals:raise ValueError('input name is required')
        same=[r['id'] for r in rows if isinstance(r,dict) and _same_person(r,vals['name'],vals.get('organization'))]
        if same and inp.get('allow_same_name') is not True:
            raise ValueError(twin.format(', '.join(same)))
        row={'id':_next_id(rows,'S'),'name':vals['name'],'role':vals.get('role') or UNKNOWN,'status':'active'}
        for k in spec['optional']:
            if k in vals:row[k]=vals[k]
        row.setdefault('updated_on',date.today().isoformat())   # the day the row was written, unless the person named the day
        rows.append(row);return [row['id']]
    r=_row(rows,inp['id'],'stakeholder')
    clear=inp.get('clear') or []
    if not isinstance(clear,list) or any(k not in spec['optional'] for k in clear):raise ValueError('clear must be a list of '+'/'.join(spec['optional'])+'（何も書いていません）')
    if set(clear)&set(vals):raise ValueError('a field is both set and cleared: '+', '.join(sorted(set(clear)&set(vals)))+'（何も書いていません）')
    if not vals and not clear:raise ValueError('nothing to change: give a field to set or clear（何も書いていません）')
    before={k:_text(v) for k,v in r.items()}   # an unquoted YAML day equals the same day as text
    for k in clear:r.pop(k,None)
    r.update(vals)
    if {k:_text(v) for k,v in r.items()}==before:raise ValueError('nothing to change: the row already has these values（何も書いていません）')
    if {'name','organization'}&(set(vals)|set(clear)) and inp.get('allow_same_name') is not True:   # the same stop as add
        same=[x['id'] for x in rows if isinstance(x,dict) and x is not r and _same_person(x,r.get('name'),r.get('organization'))]
        if same:raise ValueError(twin.format(', '.join(map(str,same))))
    bad=[k for k in r if k not in spec['required'] and k not in spec['optional']]+[k for k in spec['required'] if r.get(k) in (None,'')]+[k for k in ('category','influence','status') if r.get(k) is not None and r[k] not in spec[k]]
    if bad:raise ValueError('この行は今の契約の検査に通っていません（'+', '.join(map(str,bad))+'）。先にその欄を直す入力にする（何も書いていません）')   # no fresh day on a broken row
    if 'updated_on' not in vals and 'updated_on' not in clear:r['updated_on']=date.today().isoformat()
    return [r['id']]

def stakeholder_list(data,spec):
    rows=[r for r in _stake_rows(data) if isinstance(r,dict)]
    return {'count':len(rows),'active':sum(1 for r in rows if r.get('status')=='active'),
            'rows':[{k:_text(r[k]) for k in ['id']+[k for k in spec['required']+spec['optional'] if k!='id'] if k in r} for r in rows]}

# ---- question (registers contract v7) -------------------------
Q_DRAFT=('text','keep','where','hypothesis_ids','problems','candidate','why','changes','note','sources')   # what the AI may draft
Q_OWNER=('owner_reason','owner_decision','decided_on')   # written by decide only, from the owner's own words
Q_FIX=('text','where','hypothesis_ids','why','changes','note')   # what decide may correct together with the decision
Q_DECISION={'decide':'decide_question_row','skip':'skip_hypothesis_question'}
Q_NOTHING='（何も書いていません）'
QUESTION_INPUT={'add':(('rows',)+Q_OWNER,('rows',)),'update':(('id',)+Q_DRAFT+Q_OWNER,('id',)),
                'decide':(('id','keep','owner_reason','owner_decision','receipt')+Q_FIX,('id','keep','owner_reason','receipt')),
                'skip':(('hypothesis_id','note','remove','receipt'),('hypothesis_id','receipt'))}

def _question_rows(data):
    rows=data.get('questions') if isinstance(data,dict) else None
    if not isinstance(rows,list):raise ValueError('質問票のシートの形が契約と違います（questions: の下に行のリストが要る）。validate の結果を見て直してから呼ぶ'+Q_NOTHING)
    return rows

def _question_values(spec,src,clear=False):
    """The draft fields named in src, checked against the contract. clear: an empty value means 'remove this field'
    (update / decide); otherwise empty values are left out. Returns (values, fields to remove)."""
    out={};gone=[]
    for k in src:
        v=src[k]
        if v in (None,'',[]):
            if clear:
                if k in spec['required']:raise ValueError(k+' is required and cannot be emptied'+Q_NOTHING)
                gone.append(k)
            continue
        if k=='keep':
            if v not in spec['keep']:raise ValueError('keep must be one of '+'/'.join(spec['keep'])+Q_NOTHING)
            out[k]=v
        elif k in spec.get('list_fields',[]):
            if not isinstance(v,list) or any(not isinstance(x,str) or not x.strip() for x in v):raise ValueError(k+' must be a list of strings'+Q_NOTHING)
            out[k]=list(dict.fromkeys(x.strip() for x in v))
        else:
            if not isinstance(v,str) or not v.strip():raise ValueError(k+' must be text that is not blank'+Q_NOTHING)
            out[k]=v.strip()
    return out,gone

def _squash(v):return re.sub(r'\s+','',v) if isinstance(v,str) else ''

def _question_receipt(layer,verb,target,inp,quoted,decision=None,confirmations=None):
    """The owner's answer behind a decision (as confirmed_on of todo): about this Layer, this row (or hypothesis) and a
    real day that is not in the future. Every text in quoted must be found in the quote as it is (differences of blanks
    are ignored), so a sentence the AI reworded does not pass. Returns the day of the answer."""
    rec=inp.get('receipt')
    if not isinstance(rec,dict) or rec.get('kind')!='user_reported' or rec.get('actor')!='actual_user':raise ValueError('receipt must be kind user_reported / actor actual_user'+Q_NOTHING)
    decision=Q_DECISION[verb] if decision is None else decision   # mvp.skip passes its own decision name and file
    if rec.get('decision')!=decision or not _squash(rec.get('quote')) or not rec.get('received_at'):raise ValueError('receipt needs decision '+decision+', quote and received_at'+Q_NOTHING)
    if rec.get('scope_ids')!=[(load(safe_path(layer,'intent.yaml')) or {}).get('scope_id')]:raise ValueError('receipt scope_ids must be exactly this Layer'+Q_NOTHING)
    if rec.get('rows')!=[target]:raise ValueError('receipt rows must be exactly '+str(target)+Q_NOTHING)
    at=_text(rec['received_at']);day=str(at)[:10]
    try:real=isinstance(at,str) and date.fromisoformat(day).isoformat()==day and (len(at)==10 or datetime.fromisoformat(at) is not None)
    except ValueError:real=False
    if not real:raise ValueError('receipt received_at must be a real date and time (ISO 8601)'+Q_NOTHING)
    if day>date.today().isoformat():raise ValueError('receipt received_at must not be in the future'+Q_NOTHING)
    for k,v in quoted.items():
        if _squash(v) not in _squash(rec['quote']):raise ValueError(k+' must be the owner\'s own words: a string found in receipt.quote as it is（AI が言い換えた文は書けない）'+Q_NOTHING)
    import questions
    confirmations=questions.CONFIRMATIONS if confirmations is None else confirmations
    q=safe_path(layer,confirmations)
    old=load(q) if q.is_file() else {'confirmations':[]}
    if not isinstance(old,dict) or not isinstance(old.get('confirmations'),list):raise ValueError(confirmations+' の形が違うので書きません'+Q_NOTHING)
    return day

def _record_question(layer,verb,target,inp,written):
    import questions
    q=safe_path(layer,questions.CONFIRMATIONS)
    data=load(q) if q.is_file() else {'confirmations':[]}
    rec=inp['receipt']
    data['confirmations'].append({'row':target,**written,'kind':rec['kind'],'actor':rec['actor'],'decision':rec['decision'],'quote':rec['quote'],'received_at':str(_text(rec['received_at']))})
    q.parent.mkdir(parents=True,exist_ok=True);_dump(q,data)

def question_write(verb,layer,data,inp,c,rc,hyps):
    import questions
    rows=_question_rows(data);spec=rc['files']['questions']
    owner_only='owner_reason・owner_decision・decided_on は本人の欄で、question.decide でしか書けない'+Q_NOTHING
    if verb in ('add','update') and any(k in inp for k in Q_OWNER):raise ValueError(owner_only)
    if verb=='add':
        new=inp['rows']
        if not isinstance(new,list) or not new:raise ValueError('rows must be a list of one or more questions'+Q_NOTHING)
        ids=[]
        for n in new:
            if not isinstance(n,dict):raise ValueError('each row must be a map'+Q_NOTHING)
            if any(k in n for k in Q_OWNER):raise ValueError(owner_only)
            if set(n)-set(Q_DRAFT):raise ValueError('each row takes '+', '.join(Q_DRAFT)+Q_NOTHING)
            vals,_=_question_values(spec,{k:_text(v) for k,v in n.items()})
            if 'text' not in vals:raise ValueError('text is required in every row'+Q_NOTHING)
            row={'id':_next_id(rows,'Q'),'text':vals['text'],'keep':vals.get('keep','undecided')}   # a keep given here is the AI's proposal until the owner decides
            for k in spec['optional']:
                if k in vals:row[k]=vals[k]
            rows.append(row);ids.append(row['id'])
        return ids
    if verb=='update':
        r=_row(rows,inp['id'],'question')
        if questions.decided(r):raise ValueError(r['id']+' は本人が確定済みの行です。下書きの修正（update）では直せない。直すなら本人の言葉と受け取りを付けて question.decide'+Q_NOTHING)
        src={k:inp[k] for k in Q_DRAFT if k in inp}
        if not src:raise ValueError('nothing to change: give a field to set or empty'+Q_NOTHING)
        if 'keep' in src and str(r.get('owner_reason') or '').strip():raise ValueError(r['id']+' には本人の理由があるので、keep は question.decide で決める'+Q_NOTHING)
        vals,gone=_question_values(spec,src,clear=True)
        before=copy.deepcopy(r)
        for k in gone:r.pop(k,None)
        r.update(vals)
        if r==before:raise ValueError('nothing to change: the row already has these values'+Q_NOTHING)
        return [r['id']]
    if verb=='decide':
        r=_row(rows,inp['id'],'question')
        if inp['keep'] not in questions.DECIDED:raise ValueError('decide takes keep: keep or drop'+Q_NOTHING)
        quoted={'owner_reason':inp['owner_reason']}
        if inp.get('owner_decision') not in (None,''):quoted['owner_decision']=inp['owner_decision']
        for k,v in quoted.items():
            if not isinstance(v,str) or not v.strip():raise ValueError(k+' must be text that is not blank'+Q_NOTHING)
        day=_question_receipt(layer,verb,r['id'],inp,quoted)
        vals,gone=_question_values(spec,{k:inp[k] for k in Q_FIX if k in inp},clear=True)
        for k in gone:r.pop(k,None)
        r.update(vals)
        r['keep']=inp['keep'];r['owner_reason']=quoted['owner_reason'].strip()
        r.pop('owner_decision',None)   # deciding again replaces the whole decision; the earlier answer stays in the confirmations
        if 'owner_decision' in quoted:r['owner_decision']=quoted['owner_decision'].strip()
        r['decided_on']=day
        inp['_written']={**{k:r[k] for k in ('keep',)+Q_OWNER if k in r},'text':r.get('text'),**({'fixed_with_decision':sorted(set(vals)|set(gone))} if vals or gone else {})}   # the question as it stood when the owner decided
        return [r['id']]
    if verb=='skip':
        h=inp['hypothesis_id']
        if not isinstance(h,str) or not h.strip():raise ValueError('hypothesis_id must be a hypothesis id like H1'+Q_NOTHING)
        unc=data.get('uncovered_hypotheses')
        if unc is None:unc=[]
        if not isinstance(unc,list):raise ValueError('質問票のシートの uncovered_hypotheses の形が契約と違います。validate の結果を見て直してから呼ぶ'+Q_NOTHING)
        hit=[u for u in unc if isinstance(u,dict) and u.get('hypothesis_id')==h]
        if inp.get('remove') not in (None,False,True):raise ValueError('remove must be true or false'+Q_NOTHING)
        if inp.get('remove') is True:
            if inp.get('note') not in (None,''):raise ValueError('remove takes no note'+Q_NOTHING)
            if not hit:raise ValueError(h+' is not in uncovered_hypotheses'+Q_NOTHING)
            _question_receipt(layer,verb,h,inp,{})
            unc=[u for u in unc if u not in hit]
            inp['_written']={'removed':True}
        else:
            note=inp.get('note')
            if not isinstance(note,str) or not note.strip():raise ValueError('input note is required (the owner\'s reason for not asking)'+Q_NOTHING)
            _question_receipt(layer,verb,h,inp,{'note':note})
            if hit:hit[0]['note']=note.strip()
            else:unc.append({'hypothesis_id':h,'note':note.strip()})
            inp['_written']={'note':note.strip()}
        if unc:data['uncovered_hypotheses']=unc
        else:data.pop('uncovered_hypotheses',None)
        return [h]
    raise ValueError('unknown verb')

def _question_read(name,files):
    """material: what the AI drafts from (hypotheses with the questions that ask them, and the rows not decided yet).
    coverage: the cross-check (questions.coverage, the same function validate uses)."""
    import questions
    data=load(files['questions']);_question_rows(data)
    hd=load(files['hypotheses']);hyps=[h for h in (hd.get('hypotheses') if isinstance(hd,dict) else None) or [] if isinstance(h,dict)]
    cov=questions.coverage(hyps,data)
    rows=[r for r in data['questions'] if isinstance(r,dict)]
    if name=='question.coverage':
        return {**cov,'counts':{'questions':len(rows),'decided':sum(1 for r in rows if questions.decided(r)),'undecided':len(cov['undecided_questions'])},
                'note':'つながらない質問と質問の無い仮説は、直すか・質問を置かないと決めるか（question.skip）を本人が決める。外した質問（keep: drop）は聞く質問に数えない'}
    unc=data.get('uncovered_hypotheses');hyps=[h for h in hyps if isinstance(h.get('id'),str)]   # rows validate reports are left out, not raised on
    skipped={u['hypothesis_id']:u.get('note') for u in (unc if isinstance(unc,list) else []) if isinstance(u,dict) and isinstance(u.get('hypothesis_id'),str)}
    return {'hypotheses':[{**{k:_text(h[k]) for k in ('id','kind','claim','status') if k in h},'questions':cov['questions_by_hypothesis'].get(h.get('id'),[]),
                           **({'skipped_note':skipped[h.get('id')]} if h.get('id') in skipped else {})} for h in hyps],
            'undecided':[{k:_text(v) for k,v in r.items()} for r in rows if not questions.decided(r)],
            'decided':[r.get('id') for r in rows if questions.decided(r)],'next_id':_next_id(rows,'Q'),
            'note':'質問の下書きは会話で本人に見せてから question.add で足す。残す・外すと理由は本人が言ったときだけ question.decide で書く'}

# ---- mvp (registers contract v8) -------------------------------------
M_EDIT=('name','summary','order','hypothesis_ids','shows','not_shows','note','sources')   # what update may set or empty (status goes through move)
M_NEW=('name','status')+M_EDIT[1:]
M_NOTE=('shows','not_shows','note')   # the fields of one hypothesis_notes entry
M_DECISION='skip_hypothesis_mvp'
MVP_INPUT={'add':(('rows',),('rows',)),'update':(('id','status')+M_EDIT,('id',)),'move':(('id','status'),('id','status')),
           'link':(('hypothesis_id','mvp_ids')+M_NOTE,('hypothesis_id',)),'skip':(('hypothesis_id','note','remove','receipt'),('hypothesis_id','receipt'))}

def _mvp_rows(data):
    rows=data.get('mvps') if isinstance(data,dict) else None
    if not isinstance(rows,list):raise ValueError('試作のシートの形が契約と違います（mvps: の下に行のリストが要る）。validate の結果を見て直してから呼ぶ'+Q_NOTHING)
    return rows

def _mvp_top(data,key):
    v=data.get(key)
    if v is None:return []
    if not isinstance(v,list) or any(not isinstance(u,dict) for u in v):raise ValueError('試作のシートの '+key+' の形が契約と違います。validate の結果を見て直してから呼ぶ'+Q_NOTHING)
    return v

def _mvp_values(spec,src,clear=False):
    """The row fields named in src, checked against the contract. clear: an empty value means 'remove this field' (update);
    otherwise empty values are left out. Returns (values, fields to remove)."""
    out={};gone=[]
    for k in src:
        v=src[k]
        if v in (None,'',[]):
            if clear:
                if k in spec['required']:raise ValueError(k+' is required and cannot be emptied'+Q_NOTHING)
                gone.append(k)
            continue
        if k=='status':
            if not isinstance(v,str) or v not in spec['status']:raise ValueError('status must be one of '+'/'.join(spec['status'])+Q_NOTHING)
            out[k]=v
        elif k=='order':
            if type(v) is not int or v<1:raise ValueError('order must be a whole number of 1 or more'+Q_NOTHING)   # type(): true is not 1
            out[k]=v
        elif k in spec.get('list_fields',[]):
            if not isinstance(v,list) or any(not isinstance(x,str) or not x.strip() for x in v):raise ValueError(k+' must be a list of strings'+Q_NOTHING)
            out[k]=list(dict.fromkeys(x.strip() for x in v))
        else:
            if not isinstance(v,str) or not v.strip():raise ValueError(k+' must be text that is not blank'+Q_NOTHING)
            out[k]=v.strip()
    return out,gone

def _mvp_hypotheses(layer,c,rc):
    """The hypothesis ids of the box. A hypotheses.yaml that cannot be read stops the op: a link to a hypothesis is not
    written unchecked (validate skips the reference checks in that case)."""
    try:
        q=safe_path(safe_path(layer,c['package_root']),rc['files']['hypotheses']['path']);hd=load(q) if q.is_file() else None
    except Exception:hd=None
    rows=hd.get('hypotheses') if isinstance(hd,dict) else None
    if not isinstance(rows,list):raise ValueError('仮説のシートを読めません（hypotheses: の下に行のリストが要る）。validate の結果を見て直してから呼ぶ'+Q_NOTHING)
    return {h['id'] for h in rows if isinstance(h,dict) and isinstance(h.get('id'),str)}

def _mvp_known(known,h):
    if not isinstance(h,str) or not h.strip():raise ValueError('hypothesis_id must be a hypothesis id like H1'+Q_NOTHING)
    if h not in known:raise ValueError('hypothesis not found in this box: '+h+Q_NOTHING)

def _mvp_live_ids(r):
    v=r.get('hypothesis_ids')
    return [x for x in v if isinstance(x,str)] if isinstance(v,list) else []

def mvp_write(verb,layer,data,inp,c,rc,hyps):
    import mvps
    rows=_mvp_rows(data);spec=rc['files']['mvps'];known=_mvp_hypotheses(layer,c,rc)
    if verb=='add':
        new=inp['rows']
        if not isinstance(new,list) or not new:raise ValueError('rows must be a list of one or more MVPs'+Q_NOTHING)
        ids=[]
        for n in new:
            if not isinstance(n,dict):raise ValueError('each row must be a map'+Q_NOTHING)
            if set(n)-set(M_NEW):raise ValueError('each row takes '+', '.join(M_NEW)+Q_NOTHING)
            vals,_=_mvp_values(spec,{k:_text(v) for k,v in n.items()})
            if 'name' not in vals:raise ValueError('name is required in every row'+Q_NOTHING)
            for h in vals.get('hypothesis_ids',[]):_mvp_known(known,h)
            row={'id':_next_id(rows,'MV'),'name':vals['name'],'status':vals.get('status','idea')}
            for k in spec['optional']:
                if k in vals:row[k]=vals[k]
            rows.append(row);ids.append(row['id'])
        changed=ids
    elif verb=='update':
        r=_row(rows,inp['id'],'mvp')
        if 'status' in inp:raise ValueError('status is changed with mvp.move, not with update'+Q_NOTHING)
        src={k:inp[k] for k in M_EDIT if k in inp}
        if not src:raise ValueError('nothing to change: give a field to set or empty'+Q_NOTHING)
        vals,gone=_mvp_values(spec,src,clear=True)
        for h in vals.get('hypothesis_ids',[]):_mvp_known(known,h)
        before=copy.deepcopy(r)
        for k in gone:r.pop(k,None)
        r.update(vals)
        if r==before:raise ValueError('nothing to change: the row already has these values'+Q_NOTHING)
        changed=[r['id']]
    elif verb=='move':
        r=_row(rows,inp['id'],'mvp')
        vals,_=_mvp_values(spec,{'status':inp['status']})
        if r.get('status')==vals['status']:raise ValueError('nothing to change: '+r['id']+' is already '+vals['status']+Q_NOTHING)
        r['status']=vals['status'];changed=[r['id']]
    elif verb=='link':
        h=inp['hypothesis_id'];_mvp_known(known,h)
        if 'mvp_ids' not in inp and not any(k in inp for k in M_NOTE):raise ValueError('link takes mvp_ids and / or '+', '.join(M_NOTE)+Q_NOTHING)
        changed=[]
        if 'mvp_ids' in inp:
            want=inp['mvp_ids']
            if not isinstance(want,list) or any(not isinstance(x,str) or not x.strip() for x in want):raise ValueError('mvp_ids must be a list of MVP ids (an empty list takes the hypothesis off every live MVP)'+Q_NOTHING)
            want=list(dict.fromkeys(x.strip() for x in want))
            for x in want:
                r=_row(rows,x,'mvp')
                if r.get('status')==mvps.DROPPED:raise ValueError(x+' is dropped: bring it back with mvp.move before linking a hypothesis to it'+Q_NOTHING)
            for r in rows:   # only live MVPs: a dropped one keeps what it was meant to test
                if not isinstance(r,dict) or not isinstance(r.get('id'),str) or r.get('status')==mvps.DROPPED:continue
                if r.get('hypothesis_ids') is not None and not isinstance(r['hypothesis_ids'],list):raise ValueError(r['id']+' の hypothesis_ids の形が契約と違います。validate の結果を見て直してから呼ぶ'+Q_NOTHING)
                have=r.get('hypothesis_ids') or []
                if r['id'] in want and h not in have:r['hypothesis_ids']=have+[h];changed.append(r['id'])
                elif r['id'] not in want and h in have:
                    left=[x for x in have if x!=h]
                    if left:r['hypothesis_ids']=left
                    else:r.pop('hypothesis_ids',None)
                    changed.append(r['id'])
        if any(k in inp for k in M_NOTE):
            notes=_mvp_top(data,'hypothesis_notes');hit=[u for u in notes if u.get('hypothesis_id')==h]
            entry=copy.deepcopy(hit[0]) if hit else {'hypothesis_id':h}
            for k in M_NOTE:
                if k not in inp:continue
                v=inp[k]
                if v in (None,''):entry.pop(k,None)
                elif not isinstance(v,str) or not v.strip():raise ValueError(k+' must be text that is not blank'+Q_NOTHING)
                else:entry[k]=v.strip()
            if entry!=(hit[0] if hit else {'hypothesis_id':h}):
                changed.append(h)
                if len(entry)==1:notes=[u for u in notes if u not in hit]   # nothing left to say about this hypothesis
                elif hit:hit[0].clear();hit[0].update(entry)
                else:notes.append(entry)
                if notes:data['hypothesis_notes']=notes
                else:data.pop('hypothesis_notes',None)
        if not changed:raise ValueError('nothing to change: the sheet already has this'+Q_NOTHING)
    elif verb=='skip':
        h=inp['hypothesis_id'];_mvp_known(known,h)
        unt=_mvp_top(data,'untested_hypotheses');hit=[u for u in unt if u.get('hypothesis_id')==h]
        if inp.get('remove') not in (None,False,True):raise ValueError('remove must be true or false'+Q_NOTHING)
        if inp.get('remove') is True:
            if inp.get('note') not in (None,''):raise ValueError('remove takes no note'+Q_NOTHING)
            if not hit:raise ValueError(h+' is not in untested_hypotheses'+Q_NOTHING)
            _question_receipt(layer,verb,h,inp,{},M_DECISION,mvps.CONFIRMATIONS)
            unt=[u for u in unt if u not in hit]
            inp['_written']={'remove':True}   # mvps.confirmed_hypotheses: the latest record of a hypothesis being a withdrawal means "not confirmed"
        else:
            note=inp.get('note')
            if not isinstance(note,str) or not note.strip():raise ValueError('input note is required (the owner\'s reason for not testing with an MVP)'+Q_NOTHING)
            _question_receipt(layer,verb,h,inp,{'note':note},M_DECISION,mvps.CONFIRMATIONS)
            if hit:hit[0]['note']=note.strip()
            else:unt.append({'hypothesis_id':h,'note':note.strip()})
            inp['_written']={'note':note.strip()}
        if unt:data['untested_hypotheses']=unt
        else:data.pop('untested_hypotheses',None)
        changed=[h]
    else:raise ValueError('unknown verb')
    live={}
    for r in rows:
        if isinstance(r,dict) and isinstance(r.get('id'),str) and r.get('status')!=mvps.DROPPED:
            for x in _mvp_live_ids(r):live.setdefault(x,[]).append(r['id'])
    inp['_result']={'conflicts':[{'hypothesis_id':u['hypothesis_id'],'mvps':live[u['hypothesis_id']]} for u in _mvp_top(data,'untested_hypotheses') if u.get('hypothesis_id') in live]}
    return changed

def _record_mvp(layer,target,inp,written):
    import mvps
    q=safe_path(layer,mvps.CONFIRMATIONS)
    data=load(q) if q.is_file() else {'confirmations':[]}
    rec=inp['receipt']
    data['confirmations'].append({'row':target,**written,'kind':rec['kind'],'actor':rec['actor'],'decision':rec['decision'],'quote':rec['quote'],'received_at':str(_text(rec['received_at']))})
    q.parent.mkdir(parents=True,exist_ok=True);_dump(q,data)

def _mvp_read(name,files,layer,c):
    """material: what the AI drafts from (the hypotheses with the MVPs and questions that check them, and the MVP rows).
    coverage: the cross-check (mvps.coverage, the same function validate uses). The question sheet is read
    where the box has one (in the contract, or placed beside the registers)."""
    import mvps
    data=load(files['mvps']);rows=[r for r in _mvp_rows(data) if isinstance(r,dict)]
    hd=load(files['hypotheses']);hyps=[h for h in (hd.get('hypotheses') if isinstance(hd,dict) else None) or [] if isinstance(h,dict) and isinstance(h.get('id'),str)]
    root=safe_path(layer,c['package_root'])
    state,qdata=mvps.box_question_sheet(layer,registers_contract(c)['files'],lambda rel:safe_path(root,rel))   # as validate: the sheet of the contract, or the one beside; a broken record of that one is 'unreadable'
    cov=mvps.coverage(hyps,data,qdata,state)
    words={'ok':None,'none':'質問票なし（この箱には質問票のシートが無いので、質問は0件として数えた）','unreadable':'質問票を読めない（質問票のファイルを読めないので、質問も「質問を置かない」の記録も0件として数えた。質問票の誤りは validate が知らせる）'}[state]
    if name=='mvp.coverage':
        return {**cov,'counts':{'mvps':len(rows),'live':len(cov['hypotheses_per_mvp']),'dropped':sum(1 for r in rows if r.get('status')==mvps.DROPPED)},**({'question_sheet_note':words} if words else {}),
                'note':'どの仮説も試さない試作と、試作でも質問でも確かめられない仮説は、結ぶか（mvp.link）・質問を足すか（pm-question）・試作では試さないと決めるか（mvp.skip。本人の判断）を本人が決める。やめた試作（dropped）は数えない'}
    pick=lambda key:{u['hypothesis_id']:u for u in (data.get(key) if isinstance(data.get(key),list) else []) if isinstance(u,dict) and isinstance(u.get('hypothesis_id'),str)}
    notes,untested=pick('hypothesis_notes'),pick('untested_hypotheses')
    return {'hypotheses':[{**{k:_text(h[k]) for k in ('id','kind','claim','status') if k in h},'mvps':cov['by_hypothesis'][h['id']]['mvps'],'questions':cov['by_hypothesis'][h['id']]['questions'],
                           **({k:notes[h['id']][k] for k in M_NOTE if k in notes[h['id']]} if h['id'] in notes else {}),
                           **({'untested_note':untested[h['id']].get('note')} if h['id'] in untested else {})} for h in hyps],
            'mvps':[{k:_text(v) for k,v in r.items()} for r in rows],'next_id':_next_id(rows,'MV'),'question_sheet':state,**({'question_sheet_note':words} if words else {}),
            'note':'試作の案は会話で本人に見せてから mvp.add で足す。「試作では試さない」は本人が言ったときだけ mvp.skip で書く（受け取りが要る）'}

def _mvp_beside(layer):
    """The MVP sheet placed beside the registers of a contract without it (v7 and older), or None."""
    return _beside(layer,'mvps')

# ---- sheets.batch (pm-sheets): the diff of all sheets in one draft, one confirmation, op by op -------
# The draft is a list of steps, each one existing write op with the input that op takes. Nothing new writes a sheet here:
# the trial calls every op without --apply (each tries in place and puts the file back), and after the person confirms the
# one digest, the same ops are called with --apply in the same order; the first one that does not write stops the rest.
BATCH_INPUT=('steps','digest','allow_sensitive','materials','source','notes')
BATCH_STEP=('op','input','why')
BATCH_ORDER=('sheets','hypothesis','issue','question','mvp','stakeholder','todo')   # WBS・ToDo・節目 first (sheets.refresh), then the other pm- in this order
BATCH_OPS=frozenset(WRITES-{'wbs.add','wbs.move','sheets.batch','sheets.sweep'})   # wbs.add / wbs.move: light sheets only, their rows go through sheets.refresh
BATCH_KEEP={'issue.resolve','issue.close','todo.move','question.decide','question.skip','mvp.move','mvp.skip'}   # usable in a saved box as they are (not STOP_IN_SAVED)

def _batch_steps(inp):
    steps=inp.get('steps')
    if not isinstance(steps,list) or not steps:raise ValueError('steps must be a non-empty list of {op, input, why}（何も書いていません）')
    out=[]
    for n,s in enumerate(steps,1):
        if not isinstance(s,dict):raise ValueError('step '+str(n)+' must be a map（何も書いていません）')
        extra=[k for k in s if k not in BATCH_STEP]
        if extra:raise ValueError('step '+str(n)+': unknown key '+', '.join(map(str,extra))+' (op, input, why)（何も書いていません）')
        op=s.get('op')
        if op not in BATCH_OPS:raise ValueError('step '+str(n)+': op must be one of '+', '.join(sorted(BATCH_OPS))+'（wbs.add・wbs.move は sheets.refresh の wbs で書く。何も書いていません）')
        si=s.get('input')
        if not isinstance(si,dict) or not si:raise ValueError('step '+str(n)+' ('+op+'): input must be a non-empty map, the same input that op takes（何も書いていません）')
        bad=[k for k in ('digest','allow_sensitive') if k in si]
        if bad:raise ValueError('step '+str(n)+' ('+op+'): '+', '.join(bad)+' goes at the top of the draft, not in a step（何も書いていません）')
        why=s.get('why')
        if why is not None and (not isinstance(why,str) or not why.strip()):raise ValueError('step '+str(n)+': why must be a sentence（何も書いていません）')
        out.append({'n':n,'op':op,'input':copy.deepcopy(si),'why':why.strip() if why else None})
    if sum(1 for s in out if s['op']=='sheets.refresh')>1:raise ValueError('sheets.refresh may appear once (put all the WBS・ToDo・節目 rows in one step)（何も書いていません）')
    ordered=sorted(out,key=lambda s:BATCH_ORDER.index(s['op'].split('.')[0]))
    return ordered,[s['n'] for s in ordered]!=[s['n'] for s in out]

def _batch_materials(layer,inp):
    """Paths in the Layer the draft was written from (meeting records, documents). Only the paths are returned, never the text."""
    m=inp.get('materials')
    if m in (None,[]):return []
    if not isinstance(m,list) or any(not isinstance(v,str) or not v.strip() for v in m):raise ValueError('materials must be a list of paths in the Layer（何も書いていません）')
    out=[]
    for v in m:
        p=safe_path(layer,v.strip())
        if not p.is_file():raise ValueError('material not found in the Layer: '+v+'（何も書いていません）')
        out.append(str(p.relative_to(layer)))
    return out

def _batch_call(layer,op,si,apply):
    try:return run(layer,op,si,apply=apply)
    except Exception as ex:   # an op that refuses its input (ValueError) or fails: this step is held, the others are still tried
        return {'route':'held','pass':False,'op':op,'reason':type(ex).__name__+': '+str(ex)[:400],'raised':True}

def _batch_state(op,r):
    if r.get('route')!='pm':return 'held'
    if r.get('new_problems'):return 'problems'
    if op=='sheets.refresh' and not any(v for k,v in (r.get('diff') or {}).items() if k!='skipped'):return 'empty'
    if r.get('applied') is not False or r.get('tried') is not True:return 'held'   # every write op answers applied: false, tried: true to a trial
    return 'ready'

def _batch_input(s,allow):
    si=copy.deepcopy(s['input'])
    if allow and s['op']=='sheets.refresh':si['allow_sensitive']=True   # the only op among them that reads a private Layer by name (allow: a private Layer the person named)
    return si

ROW_VERBS={'move','link','update','resolve','close','propose','decide','skip'}

def _batch_targets(s,r,files=None):
    """The existing rows one step acts on: {(sheet, id)} (rows it only adds are not counted). Keys name what is written, not the
    hypothesis a step names: question.skip writes the question sheet's uncovered list, and the MVP-hypothesis links are one key."""
    item,verb=s['op'].split('.');i=s['input'];out=set()
    if item=='sheets':
        d=r.get('diff') or {}
        for x in (d.get('todo_close') or [])+(d.get('todo_done_by_owner') or []):
            if isinstance(x,dict):out.add(('todo',x.get('id')))
        for w in (d.get('wbs_attach') or {}):out.add(('wbs',w))
        for m in d.get('milestone_pairs') or []:
            if isinstance(m,dict):
                out.add(('wbs',m.get('wbs_id')));out.add(('roadmap',m.get('milestone_id')))
                for k in m.get('removed_from') or []:out.add(('roadmap',k))
        return out
    sheet=KIND[item][0]
    if verb in ROW_VERBS and 'id' in i:out.add((sheet,i['id']))
    if item=='issue' and verb=='split':out.add(('issues',i.get('parent')))
    if item=='hypothesis' and verb=='propose':
        for j in i.get('judgements') or []:
            if isinstance(j,dict):out.add(('hypotheses',j.get('hypothesis_id')))
    if item=='question' and verb=='skip':out.add(('questions-uncovered',i.get('hypothesis_id')))   # the top list of the question sheet; no question row changes
    if item=='mvp' and (verb in ('link','skip') or (verb=='update' and 'hypothesis_ids' in i) or (verb=='add' and any(isinstance(x,dict) and x.get('hypothesis_ids') for x in i.get('rows') or []))):
        out.add(('mvps-links','*'))   # link rewrites the hypotheses of every live MVP, and update / skip change the same links: one such step per batch
    for m in i.get('mvp_ids') or [] if item=='mvp' else []:out.add(('mvps',m))
    if item=='mvp' and verb=='move':out.add(('mvps-move',i.get('id')))   # a move changes which MVPs are live, and link reads that (see _batch_conflicts)
    if item=='stakeholder':
        name=_batch_person(s,files)
        if name:out.add(('stakeholders-name',name))
    return {x for x in out if x[1] not in (None,'')}

def _batch_person(s,files):
    """The name (blanks taken out) a stakeholder step adds or renames to: two such steps with the same name meet the same-person
    stop of the op when written one after the other. The name is the key, as an empty organization is the same person as any."""
    i=s['input'];verb=s['op'].split('.')[1];squash=lambda v:re.sub(r'\s+','',str(v or ''))
    if verb=='add':return squash(i.get('name'))
    clear=i.get('clear') if isinstance(i.get('clear'),list) else []
    if not ({'name','organization'}&(set(i)|set(clear))):return ''
    if i.get('name') not in (None,''):return squash(i['name'])
    try:rows=load(files['stakeholders']).get('stakeholders') or []
    except (KeyError,OSError,AttributeError,yaml.YAMLError):return ''
    return next((squash(r.get('name')) for r in rows if isinstance(r,dict) and r.get('id')==i.get('id')),'')

def _batch_conflicts(steps,trials,files):
    """Steps that act on the same existing row: written one after the other, the later step works on what the earlier one wrote,
    not on what was tried. Two more pairs: an mvp.move with a step that changes the MVP-hypothesis links (link only looks at
    live MVPs, and a move changes which are live), and two stakeholder steps with the same name (unless each says allow_same_name)."""
    seen={}
    for s,t in zip(steps,trials):
        for x in _batch_targets(s,t['result'],files):seen.setdefault(x,[]).append((s,t))
    moves=[v for x,v in seen.items() if x[0]=='mvps-move'];links=seen.get(('mvps-links','*'),[])
    groups=[(x,v) for x,v in seen.items() if x[0] not in ('mvps-move','stakeholders-name') and len(v)>1]
    if moves and links:groups.append((('mvps-links','*'),[p for v in moves for p in v]+links))
    for x,v in seen.items():
        if x[0]=='stakeholders-name' and len(v)>1 and not all(s['input'].get('allow_same_name') is True for s,_ in v):groups.append((x,v))
    for x,v in groups:
        ns=sorted({s['n'] for s,_ in v})
        for _,t in v:
            if any(c['sheet']==x[0] and c['id']==x[1] for c in t.get('conflict') or []):continue
            t['state']='conflict';t.setdefault('conflict',[]).append({'sheet':x[0],'id':x[1],'steps':ns})

def _batch_shas(layer,files):
    import hashlib
    fs={k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in sorted(files.items()) if p.is_file()}
    bq=safe_path(layer,'backlog.yaml')
    if bq.is_file():fs['backlog']=hashlib.sha256(bq.read_bytes()).hexdigest()
    return fs

BATCH_REF_KEYS=('confirmed_ref','evidence_refs')   # step input keys that name a file in the Layer the op reads (notes of refresh is text, not a path: it is in the digest as part of the input)
BATCH_CONFIRMATIONS=(CONFIRMATIONS,'Context/question_confirmations.yaml','Context/mvp_confirmations.yaml')   # the owner's answers the ops check and add to

def _batch_refs(layer,steps,mats):
    """sha256 of the files the steps read besides the sheets: the records an input names (confirmed_ref, evidence_refs), the
    materials, and the confirmation records. A file changed after the trial changes the digest."""
    import hashlib
    names=set(mats)|set(BATCH_CONFIRMATIONS)
    for s in steps:
        for k in BATCH_REF_KEYS:
            v=s['input'].get(k);vs=v if isinstance(v,list) else [v]
            names|={x.strip() for x in vs if isinstance(x,str) and x.strip()}
    out={}
    for n in sorted(names):
        try:p=safe_path(layer,n)
        except (ValueError,OSError):out[n]='outside';continue   # the op itself refuses it (also a name too long for the file system); the name is kept so the digest still covers it
        try:out[n]=hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
        except OSError as ex:out[n]='unreadable: '+type(ex).__name__
    return out

def _batch_record_open(layer):
    """A new record file of this batch in Context/pm_sheets (never an existing one): it is rewritten after each step, so a batch
    cut off midway still shows what was written and what was left."""
    stamp=datetime.now().strftime('%Y%m%dT%H%M%S');n=1
    while safe_path(layer,REFRESH_DIR+'/batch_'+stamp+('' if n==1 else '-'+str(n))+'.yaml').exists():n+=1
    rel=REFRESH_DIR+'/batch_'+stamp+('' if n==1 else '-'+str(n))+'.yaml';q=safe_path(layer,rel)
    q.parent.mkdir(parents=True,exist_ok=True)
    with open(q,'x',encoding='utf-8'):pass
    return rel

def _batch_record(layer,rel,rec):
    q=safe_path(layer,rel);tmp=q.with_name(q.name+'.tmp')
    tmp.write_text(yaml.safe_dump(rec,allow_unicode=True,sort_keys=False,default_flow_style=False),encoding='utf-8');os.replace(tmp,q)

def _batch_digest(layer,files,steps,trials,mats=()):
    import hashlib, json
    fs=_batch_shas(layer,files)
    body={'steps':[{'op':s['op'],'input':s['input'],'why':s['why']} for s in steps],'results':[{'state':t['state'],'result':t['result']} for t in trials],'files':fs,'refs':_batch_refs(layer,steps,mats)}
    return hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True,default=str).encode('utf-8')).hexdigest()

def _batch_redit(layer,steps,inp,files,info=None):
    """A saved box (one that carries versions): the steps that redit can take become one redit input; the rest are named.
    Each step's input is checked as its op would check it (allowed and required keys) before it is turned into an edit."""
    edits=[];left=[];info={} if info is None else info
    def add(reg,row,why):edits.append({'register':reg,'op':'add_row','row_data':row,'reason':why})
    for s in steps:
        op,i=s['op'],s['input'];item,verb=op.split('.');why=s['why'] or 'pm-sheets の差分の案（'+op+'）'
        allowed,required=(SHEETS_INPUT,()) if item=='sheets' else KIND[item][2][verb]
        try:_input(layer,i,allowed,required)
        except ValueError as ex:left.append({'n':s['n'],'op':op,'reason':'入力がこの操作の形に合わない（'+str(ex)+'）。直してから試し直す（書いていません）'});continue
        if op in ('issue.add','todo.add') and any(i.get(k) not in (None,'') for k in ('owner','due')):
            left.append({'n':s['n'],'op':op,'part':'owner_due','reason':'行の owner・期限は redit の入力に入れていない（[unknown]・空で足す）。本人に確かめた後に redit の fill で埋める'})
        if op=='issue.add':add('issues',{k:v for k,v in i.items() if k in ISSUE_NEW and k not in ('owner','due')},why)
        elif op=='issue.split':
            kids=[ch for ch in i['children'] if isinstance(ch,dict)] if isinstance(i.get('children'),list) else []
            if any(ch.get(k) not in (None,'') for ch in kids for k in ('owner','due')):left.append({'n':s['n'],'op':op,'part':'owner_due','reason':'行の owner・期限は redit の入力に入れていない（[unknown]・空で足す）。本人に確かめた後に redit の fill で埋める'})
            for ch in kids:add('issues',{**{k:v for k,v in ch.items() if k in ISSUE_NEW and k not in ('owner','due')},'parent':i.get('parent')},why)
        elif op=='hypothesis.add':add('hypotheses',{k:v for k,v in i.items() if k in HYP_NEW},why)
        elif op=='todo.add':add('todo',{k:v for k,v in i.items() if k in TODO_NEW+TODO_KNOT and k not in ('updated_on','owner','due')},why)
        elif op=='todo.link' and set(i)=={'id','wbs_id'}:edits.append({'register':'todo','op':'fill','row':i['id'],'field':'wbs_id','value':i['wbs_id'],'reason':why})
        elif op=='sheets.refresh':_batch_refresh_redit(layer,s,i,why,files,edits,left,info)
        elif op in BATCH_KEEP:left.append({'n':s['n'],'op':op,'reason':'保存済みの箱でもこの操作はそのまま使える。確定の後に /pm-'+item+' で1件ずつ呼ぶ（この束ねでは書かない）'})
        elif item in ('stakeholder','question','mvp') and _beside_any(layer,item):
            left.append({'n':s['n'],'op':op,'reason':'このシートは一覧の横に添えたもので、保存済みの箱でも /pm-'+item+' で直接書ける（この束ねでは書かない）'})
        else:
            r=_batch_call(layer,op,_batch_input(s,False),False)   # STOP_IN_SAVED: the op stops before writing and gives its reason
            left.append({'n':s['n'],'op':op,'reason':r.get('reason') or 'redit の入力にできない（書いていません）'})
    src=inp.get('source')
    if src is None:src={'kind':'conversation','ref':'pm-sheets sheets.batch（'+date.today().isoformat()+'）'}
    import changes as _changes
    if not isinstance(src,dict) or src.get('kind') not in _changes.SOURCE_KINDS or not isinstance(src.get('ref'),str) or not src['ref'].strip():
        raise ValueError('source must be {kind: '+'/'.join(_changes.SOURCE_KINDS)+', ref: <text>}（何も書いていません）')
    return ({'source':{'kind':src['kind'],'ref':src['ref'].strip()},'created_by':'ai','edits':edits} if edits else None),left

OWNER_DUE_LEFT='行の owner・期限は redit の入力に入れていない（[unknown]・空で足す）。本人に確かめた後に redit の fill で埋める'

def _batch_refresh_redit(layer,s,i,why,files,edits,left,info):
    """sheets.refresh in a saved box: the same diff refresh would write (_refresh_diff reads only), turned into redit
    edits. What redit cannot write is named in left, one entry per kind, with the ids (nothing is dropped without a word).
    A row whose deliverable already has a row is joined, never added again; a pair whose WBS side is already set gets
    the roadmap side only."""
    n,op=s['n'],s['op']
    def name(part,reason,**more):left.append({'n':n,'op':op,'part':part,'reason':reason,**more})
    state=i.get('state_only') is True
    ref=[]
    try:rules=sheets_rules(layer,ref);rules_error=None
    except ValueError as ex:rules,rules_error=None,str(ex)
    if rules:info.setdefault('sheets_rules',[]).extend(rules)   # shown with the confirmation question, as in the batch of an unsaved box
    if state:   # the same stops as refresh with state_only
        if rules_error:name('sheets_rules',rules_error+'（読めないので、状態だけの更新は redit の入力にしない。書いていません）');return
        if rules:name('sheets_rules','この案件には Sheets の書き方の決まりがある（sheets_rules）。状態だけの更新でも redit の入力にしない。その決まりの手順で書く（書いていません）');return
        if i.get('wbs') or i.get('todo') or i.get('milestones'):name('state_only','状態だけの更新（state_only）に新しい行・節目の組の案がある。state_only を外して普段の refresh の手順にする（書いていません）');return
    try:
        rc=_files(layer)[1];d=_refresh_diff(layer,i,files,rc)
    except (ValueError,KeyError,OSError,yaml.YAMLError) as ex:
        name('diff','refresh の差分を計算できない（'+type(ex).__name__+': '+str(ex)[:300]+'）。案を直してから試し直す（書いていません）');return
    dd=d['diff'];tasks=_tasks(layer);by={t['id']:t for t in tasks}
    draft_w={str(w.get('deliverable')).strip():w for w in i.get('wbs') or [] if isinstance(w,dict)}
    draft_t={str(t.get('title')).strip():t for t in i.get('todo') or [] if isinstance(t,dict)}
    new_ids={w['id'] for w in dd.get('wbs_add') or []}
    for w in dd.get('wbs_add') or []:   # owner is left out: redit writes [unknown] (the owner of the tasks is checked by refresh only)
        x=draft_w.get(w['deliverable'],w)
        edits.append({'register':'wbs','op':'add_row','row_data':{k:x[k] for k in ('deliverable','exit_criteria','status') if x.get(k) not in (None,'')},'reason':why})
    froms=[t for w in dd.get('wbs_add') or [] for t in w.get('tasks') or []]
    if froms:name('from_tasks','backlog のタスク（'+'・'.join(froms)+'）の wbs_id は redit では書けない。行を足した後に、どのタスクを指すかを本人に確かめる（書いていません）',tasks=froms)
    for wid,ts in sorted((dd.get('wbs_attach') or {}).items()):
        name('wbs_attach','既存の行 '+str(wid)+'（同じ成果）につなぐ案（タスク '+'・'.join(ts)+'）。行は足さない（足すと同じ成果の行が2本になる）。backlog のタスクの wbs_id は redit では書けないので、つなぐかを本人に確かめてから書く（書いていません）',wbs_id=wid,tasks=list(ts))
    for t in dd.get('todo_add') or []:   # owner and due are left out as well: fill them later with redit fill after the person says
        x=draft_t.get(t['title'],{})
        row={k:x[k] for k in ('title','done_when','blocked_by','note') if x.get(k) not in (None,'')}
        src=x.get('from_task') or x.get('source')
        if src not in (None,''):row['source']=src
        edits.append({'register':'todo','op':'add_row','row_data':row,'reason':why})
        if t.get('status') not in (None,'','todo'):name('todo_status','ToDo「'+str(t['title'])+'」は redit では todo で足す（新しい行の status は todo だけ）。案の status '+str(t['status'])+' は、足した後に /pm-todo の todo.move で書く（書いていません）',title=t['title'],status=t['status'])
    if any(isinstance(x,dict) and x.get(k) not in (None,'') for x in (i.get('wbs') or [])+(i.get('todo') or []) for k in ('owner','due')):name('owner_due',OWNER_DUE_LEFT)
    close=dd.get('todo_close') or []
    if close:name('todo_close','ToDo '+'・'.join(str(c.get('id'))+'（'+str(c.get('title'))+'。source の Task '+'・'.join(c.get('source_tasks') or [])+' が完了）' for c in close)+' は済みにできる。保存済みの箱では /pm-todo の todo.move（status: done だけ）で1件ずつ書く（この束ねでは書かない）',ids=[c.get('id') for c in close])
    owner=dd.get('todo_done_by_owner') or []
    if owner:name('owner_done','本人が済んだと言った ToDo '+'・'.join(str(o.get('id')) for o in owner)+' は、保存済みの箱でも /pm-todo の todo.move で書ける（この束ねでは書かない）',ids=[o.get('id') for o in owner])
    rows={r.get('id'):r for r in load(files['wbs']).get('wbs') or [] if isinstance(r,dict)};task_wbs=dd.get('task_wbs') or {}
    ev={};later=[];bump=[]
    for t in dd.get('evidence_tasks') or []:
        w=by.get(t,{}).get('wbs_id')
        if t in task_wbs or w not in rows:later.append(t);continue   # a task this draft joins to a row (new or existing): redit cannot write its wbs_id, so its evidence waits
        have=rows[w].get('evidence_refs') if isinstance(rows[w].get('evidence_refs'),list) else []
        miss=[o for o in _outs(by[t]) if o not in have and o not in ev.get(w,[])]
        if miss:ev.setdefault(w,[]).extend(miss)
        else:bump.append(w)
    for w,vs in ev.items():edits.append({'register':'wbs','op':'append','row':w,'field':'evidence_refs','values':vs,'reason':why})
    if later:name('evidence','タスク '+'・'.join(later)+' の成果物は、この案でつなぐ行（足す行・既存の行）の証拠になる。タスクの wbs_id を書いた後に、もう一度 batch で証拠を足す（書いていません）',tasks=later)
    done=sorted({w for w in list(ev)+bump if rows[w].get('status') not in ('pending_acceptance','partially_accepted','accepted','cancelled') and all(t.get('status') in DONE_TASK or t.get('status')=='cancelled' or t.get('retired_at') for t in tasks if task_wbs.get(t['id'],t.get('wbs_id'))==w)})
    if done:name('candidate','行 '+'・'.join(done)+' はタスクが全部完了している。受け入れの候補（pending_acceptance）にするのは redit では書けない（status は書かない）。証拠を足した後に、受け入れを本人が判断する（書いていません）',wbs_ids=done)
    for p in dd.get('milestone_pairs') or []:
        w,m,before,removed=p['wbs_id'],p['milestone_id'],p.get('milestone_id_before'),p.get('removed_from') or []
        if removed:name('milestone_move','行 '+w+' は節目 '+'・'.join(removed)+' の wbs_ids にも載っている。そこから外すのは redit ではできないので、節目 '+m+' との組は redit の入力にしない（本人に確かめる。書いていません）',wbs_id=w,milestone_id=m);continue
        if before not in (None,'') and before!=m:name('milestone_change','行 '+w+' の milestone_id は既に '+str(before)+'。redit は付いている milestone_id を変えないので、節目 '+m+' との組は redit の入力にしない（本人に確かめる。書いていません）',wbs_id=w,milestone_id=m);continue
        if before!=m:edits.append({'register':'wbs','op':'append','row':w,'field':'milestone_id','value':m,'reason':why})
        ms=next((x for x in load(files['roadmap']).get('roadmap') or [] if isinstance(x,dict) and x.get('id')==m),{})
        if w not in _wbs_ids(ms):edits.append({'register':'roadmap','op':'append','row':m,'field':'wbs_ids','values':[w],'reason':why})
    sk=list(dd.get('skipped') or [])+[{'task':x.get('id'),'reason':x.get('reason')} for x in dd.get('evidence_skipped') or []]
    if sk:name('skipped','refresh が書かない案がある（items に理由。書いていません）',items=sk)

def _beside_any(layer,item):
    try:return (_mvp_beside(layer) if item=='mvp' else _beside(layer,{'stakeholder':'stakeholders','question':'questions'}[item])) is not None
    except (ValueError,OSError,yaml.YAMLError):return False

def _redit_check(layer,ri):
    """redit's own dry run of the input (it reads a file in the Layer): a file of this run is put in Context/pm_ops and taken away."""
    import register_edits
    d=safe_path(layer,'Context/pm_ops');made=[q for q in (safe_path(layer,'Context'),d) if not q.exists()]   # the folders this check makes, taken away after
    stamp=datetime.now().strftime('%Y%m%dT%H%M%S%f');rel='Context/pm_ops/_batch_redit_check_'+stamp+'.yaml';p=safe_path(layer,rel)
    d.mkdir(parents=True,exist_ok=True)
    try:
        with open(p,'x',encoding='utf-8') as h:h.write(yaml.safe_dump(ri,allow_unicode=True,sort_keys=False))
        try:chk=register_edits.redit(layer,rel,apply=False);return {'proposals':len(chk.get('proposals') or []),'held':chk.get('held') or []}
        except Exception as ex:return {'error':type(ex).__name__+': '+str(ex)[:400]}
    finally:
        p.unlink(missing_ok=True)
        for q in reversed(made):
            try:q.rmdir()
            except OSError:pass

def sheets_batch(layer,inp,apply,files,light_box):
    import hashlib, json
    steps,moved=_batch_steps(inp);mats=_batch_materials(layer,inp)
    allow=inp.get('allow_sensitive') is True and backfill_light.describe(layer).get('privacy')=='sensitive'
    head={'route':'pm','op':'sheets.batch','order':[{'n':s['n'],'op':s['op']} for s in steps],'materials':mats}
    if moved:head['reordered']='手順を決まった順（sheets.refresh → hypothesis → issue → question → mvp → stakeholder → todo）に並べ替えた'
    import register_edits
    if not light_box and register_edits.saved_versionable(layer):
        info={};ri,left=_batch_redit(layer,steps,inp,files,info)
        out={**head,'route':'held','pass':False,'saved':True,'redit_input':ri,'not_converted':left,'applied':False,
             'reason':'保存済み（archive 済み）の箱。シートは書かず、redit の入力を作るところで止まる（package.py redit → redit-list → 本人の返事を redit-judge → redit-apply）'}
        if info.get('sheets_rules'):out['sheets_rules']=info['sheets_rules']   # the case's own rule on its sheets, for the confirmation question
        fin=_saved_final(layer)
        if fin and fin['pass'] is not True:out['final']=fin   # redit_apply would stop at its final check after the owner judged
        if ri is None:
            out['ready']=False;out['note']='redit にできる手順が無い（何も書いていません）'+('。また '+_final_note(fin) if 'final' in out else '');return out
        chk=out['redit_check']=_redit_check(layer,ri)
        out['ready']=not (chk.get('error') or chk.get('held') or 'final' in out)   # an input redit refuses or holds is never written
        out['digest']=hashlib.sha256(json.dumps(ri,ensure_ascii=False,sort_keys=True,default=str).encode('utf-8')).hexdigest()
        if not out['ready']:   # every reason it is not ready, final first (redit_apply checks final before anything else is written)
            why=[]
            if 'final' in out:why.append(_final_note(fin))
            if chk.get('error'):why.append('redit の試し（redit_check）がエラー。'+('箱は保存済みだが版が無い。本人の承認の後に package.py register --layer <Layer> --apply で版を作ってから試し直す' if 'no versions' in str(chk['error']) else 'エラーの理由を直してから試し直す'))
            if chk.get('held'):why.append('redit が保留（held）にする手順がある（未定の欄が残る行）。held の行を直すか外して試し直す')
            out['note']='redit の入力は書かない（何も書いていません）。'+' / '.join(why)
            return out
        if not apply:
            out['note']='試しただけ。redit_check（redit の試し）を見て、本人の確定の後に入力へ digest: <この digest> を足して --apply すると、この redit の入力を Layer の Context/pm_ops/ に書く（シートは書かない）'
            return out
        if inp.get('digest')!=out['digest']:out['note']='digest が合わないので書いていない（入力に digest が無いか、案が変わった）。試し直して本人に見せ、確定の後に新しい digest で --apply';return out
        stamp=datetime.now().strftime('%Y%m%dT%H%M%S');n=1
        while safe_path(layer,'Context/pm_ops/redit_sheets_'+stamp+('' if n==1 else '-'+str(n))+'.yaml').exists():n+=1
        rel='Context/pm_ops/redit_sheets_'+stamp+('' if n==1 else '-'+str(n))+'.yaml';p=safe_path(layer,rel)
        p.parent.mkdir(parents=True,exist_ok=True)
        with open(p,'x',encoding='utf-8') as h:h.write(yaml.safe_dump(ri,allow_unicode=True,sort_keys=False))
        out['redit_input_path']=rel;out['note']='redit の入力を書いた（シートは書いていない）。次は package.py redit --layer <Layer> --input '+rel+' --apply で変更案にし、redit-list → 本人の返事を redit-judge → redit-apply'
        return out
    trials=[];base=_batch_shas(layer,files)
    for s in steps:
        r=_batch_call(layer,s['op'],_batch_input(s,allow),False)
        trials.append({'n':s['n'],'op':s['op'],'why':s['why'],'state':_batch_state(s['op'],r),'result':r})
        if _batch_shas(layer,files)!=base:   # an op could not put its file back: stop here, the Layer is not as it was
            return {**head,'route':'held','pass':False,'steps':trials,'applied':False,'layer_changed':True,
                    'reason':'手順 '+str(s['n'])+'（'+s['op']+'）を試した後に、シートか backlog が元に戻っていない（他の人が同時に変えたか、操作が戻せなかった）。残りの手順は試していない。sheets.status と各ファイルを確かめてから試し直す'}
    _batch_conflicts(steps,trials,files)
    digest=_batch_digest(layer,files,steps,trials,mats)
    stopped=[t['n'] for t in trials if t['state'] in ('held','problems','conflict')]
    out={**head,'steps':trials,'digest':digest,'ready':not stopped,'stopped':stopped}
    rules=[x for t in trials for x in (t['result'].get('sheets_rules') or [])]
    if rules:out['sheets_rules']=rules   # the case's own rule on its sheets, for the confirmation question
    if not apply:
        out.update(applied=False,tried=True,note=('止まった手順がある（stopped。conflict は2つ以上の手順が同じ行を触る組で、書くと後の手順が前の手順を上書きする）。その手順を直すか外してから試し直す（Layer は元のまま）' if stopped else 'この結果を本人が確定したら、入力に digest: <この digest> を足して --apply（Layer は元のまま）'))
        return out
    if stopped:
        out.update(applied=False,tried=True,note='止まった手順があるので書かない（何も書いていません）。直すか外してから試し直し、確定を取り直す');return out
    if inp.get('digest')!=digest:
        out.update(applied=False,tried=True,note='digest が合わないので書いていない（入力に digest が無い、案が変わった、または試した後に Layer のシート・backlog が変わった）。この結果を本人に見せ直し、確定の後に新しい digest で --apply');return out
    written=[];left=[]
    rel=_batch_record_open(layer);out['batch_record']=rel
    rec={'kind':'pm_sheets_batch','started_at':datetime.now().isoformat(timespec='seconds'),'digest':digest,'materials':mats,
         'steps':[{'n':s['n'],'op':s['op'],'why':s['why'],'input':s['input']} for s in steps],'state':'writing','written':[],'remaining':[{'n':s['n'],'op':s['op']} for s in steps]}
    _batch_record(layer,rel,rec)
    def note_step(k,state=None):
        rec.update(written=copy.deepcopy(written),remaining=[{'n':x['n'],'op':x['op']} for x in steps[k:]])
        if state:rec['state']=state;rec['finished_at']=datetime.now().isoformat(timespec='seconds')
        if out.get('stopped_at'):rec['stopped_at']={x:out['stopped_at'][x] for x in ('n','op','reason','raised') if x in out['stopped_at']}
        try:_batch_record(layer,rel,rec)
        except (OSError,yaml.YAMLError) as ex:out['batch_record_error']='記録ファイルを書き直せなかった（'+type(ex).__name__+'）。書いた分・残りはこの結果を見る'   # the sheets already written are not undone for this
    for k,(s,t) in enumerate(zip(steps,trials)):
        if t['state']=='empty':written.append({'n':s['n'],'op':s['op'],'applied':False,'note':'書くものが無い'});note_step(k+1);continue
        si=_batch_input(s,allow)
        if s['op']=='sheets.refresh':si['digest']=t['result']['digest']
        r=_batch_call(layer,s['op'],si,True)
        if r.get('route')=='pm' and r.get('applied') is True:
            written.append({'n':s['n'],'op':s['op'],'applied':True,**{x:r[x] for x in ('changed_ids','file','record','evidence','acceptance_candidates','task_wbs','hint') if r.get(x) not in (None,[],{})}})
            note_step(k+1);continue
        left=[{'n':x['n'],'op':x['op']} for x in steps[k:]]
        stop={'n':s['n'],'op':s['op'],'reason':r.get('reason') or r.get('note') or 'applied: false','result':r}
        note='途中で止まった。書いた分（written）はそのまま残り、止まった手順から後（remaining）は書いていない。止まった理由を直し、残りの手順だけで試し直して確定を取る'
        if r.get('raised'):
            stop['raised']=True
            note='途中で止まった（手順 '+str(s['n'])+' が書いている最中に例外を出した）。この手順は途中まで書いたかもしれない（シートのほかの記録が残らなかったなど）。sheets.status と各操作の記録で確かめてから、残りを試し直す。書いた分（written）はそのまま残る'
        out.update(applied=any(w['applied'] for w in written),written=written,remaining=left,stopped_at=stop,note=note)
        note_step(k,'stopped');return out
    done=any(w['applied'] for w in written)
    out.update(applied=done,written=written,remaining=[],note='全部の手順を書いた。受け入れの候補（acceptance_candidates）を accepted にするのは人' if done else '書くものが無かった（何も書いていません）')
    note_step(len(steps),'done');return out

KIND={'mvp':('mvps',mvp_write,MVP_INPUT),'question':('questions',question_write,QUESTION_INPUT),'stakeholder':('stakeholders',stakeholder_write,STAKE_INPUT),'issue':('issues',issue_write,ISSUE_INPUT),'hypothesis':('hypotheses',hypothesis_write,HYP_INPUT),'todo':('todo',todo_write,TODO_INPUT),'wbs':('wbs',wbs_write,WBS_INPUT)}

def run(layer,name,input_path=None,apply=False):
    layer=Path(layer).absolute()
    item=str(name).split('.')[0]
    if name=='init.status':return {'route':'pm','op':name,**init_status(layer)}   # works before AIPM is chosen; writes nothing
    st=check_docs(layer) if item in REVISE else check(layer)
    if name=='sheets.sweep' and st['route']=='unselected':   # a Layer without the sheets ends in one line
        return {'route':'none','op':name,'reason':st.get('reason'),'line':'シートの見回り: シートなし→スキップ'}
    if name=='sheets.sweep' and st['route']!='selected':return {**st,'op':name,'line':'シートの見回り: 箱を読めない→スキップ（'+str(st.get('reason'))[:120]+'）'}
    if name=='check' or st['route']!='selected':return st
    if st.get('light') and name not in LIGHT_OPS:return {'route':'held','pass':False,'op':name,'reason':'AIPM ライトモードのシートは todo・wbs・stakeholders だけ。使える操作: '+', '.join(sorted(LIGHT_OPS))}
    if item=='wbs' and not st.get('light'):return {'route':'held','pass':False,'op':name,'reason':'wbs.add・wbs.move は AIPM ライトモードのシート（と、aipm の Layer に足した2つのシート）だけ。一覧（registers）のある aipm の箱では、WBS の行は sheets.refresh（/pm-sheets。backlog に合わせて足す・節目と組にする）か、init の下書きと redit で扱う（何も書いていません）'}
    if name not in READS|WRITES:raise ValueError('unknown op: '+str(name)+' (reads: '+', '.join(sorted(READS))+'; writes: '+', '.join(sorted(WRITES))+')')
    verb=name.split('.')[1]
    if item in REVISE:
        r=revise(layer,item,_input(layer,input_path,('hypothesis_ids','reason')))
        return r if r.get('route')=='held' else {'route':'pm','op':name,**r}
    c,rc,files=_files(layer)
    if item=='stakeholder':
        try:_beside(layer) if not st.get('light') else None
        except (ValueError,OSError,yaml.YAMLError) as ex:return {'route':'held','pass':False,'op':name,'reason':'横に添えたステークホルダーのシートの記録が壊れています（'+str(ex)+'）。validate の結果を見て直してから呼ぶ（何も書いていません）'}
        if 'stakeholders' not in files:return {'route':'held','pass':False,'op':name,'reason':'この箱にはステークホルダーのシートがありません。package.py add-stakeholders --layer <Layer> --apply で足してから呼ぶ（AIPM ライトモードの箱は箱の記録を最新の契約に上げ、一覧〔registers〕を持つ古い版の箱はシートを横に添える）（何も書いていません）'}
        if name=='stakeholder.list':   # names and contacts: a private Layer is read only when the person named it (as sheets.status)
            inp=_input(layer,input_path,('allow_sensitive',))
            return _private_hold(layer,inp,name) or {'route':'pm','op':name,**stakeholder_list(load(files['stakeholders']),rc['files']['stakeholders'])}
    if item=='question':
        try:_beside(layer,'questions')
        except (ValueError,OSError,yaml.YAMLError) as ex:return {'route':'held','pass':False,'op':name,'reason':'横に添えた質問票のシートの記録が壊れています（'+str(ex)+'）。validate の結果を見て直してから呼ぶ（何も書いていません）'}
        if 'questions' not in files:return {'route':'held','pass':False,'op':name,'reason':'この箱には質問票のシートがありません（契約 v6 までの版で作った箱）。package.py add-questions --layer <Layer> --apply で質問票を横に添えてから呼ぶ（箱の契約・manifest は変えない。手で作った質問票があれば --input で取り込める）（何も書いていません）'}
        if name in ('question.material','question.coverage'):   # question texts and the owner's words: a private Layer is read only when the person named it
            inp=_input(layer,input_path,('allow_sensitive',))
            return _sensitive_hold(layer,inp,name) or {'route':'pm','op':name,**_question_read(name,files)}
    if item=='mvp':
        try:_mvp_beside(layer)
        except (ValueError,OSError,yaml.YAMLError) as ex:return {'route':'held','pass':False,'op':name,'reason':'横に添えた試作のシートの記録が壊れています（'+str(ex)+'）。validate の結果を見て直してから呼ぶ（何も書いていません）'}
        if 'mvps' not in files:return {'route':'held','pass':False,'op':name,'reason':'この箱には試作のシートがありません（契約 v7 までの版で作った箱）。package.py add-mvps --layer <Layer> --apply で試作のシートを横に添えてから呼ぶ（箱の契約・manifest は変えない。手で作った対応表があれば --input で取り込める）（何も書いていません）'}
        if name in ('mvp.material','mvp.coverage'):   # hypothesis claims and what the MVPs are: a private Layer is read only when the person named it
            inp=_input(layer,input_path,('allow_sensitive',))
            return _sensitive_hold(layer,inp,name) or {'route':'pm','op':name,**_mvp_read(name,files,layer,c)}
    if name=='issue.map':_input(layer,input_path,());return {'route':'pm','op':name,**issue_map(load(files['issues']),rc)}
    if name=='hypothesis.impact':return {'route':'pm','op':name,**hypothesis_impact(layer,files,load(files['hypotheses']),_input(layer,input_path,('hypothesis_ids',)))}
    if name in WRITES and name!='sheets.sweep' and not st.get('light'):   # saved or not cannot be told: no write (sweep goes on to its list; the refresh it calls stops here)
        import register_edits
        why=register_edits.unreadable(layer)
        if why:return {'route':'held','pass':False,'op':name,'reason':why+'。保存済みかどうかが分からないので書かずに止まる。validate の結果を見て直してから呼ぶ（何も書いていません）'}
    if item=='sheets':
        left=_trial_left(layer)
        if left:return {**left,'op':name,**({'line':'シートの見回り: 前の refresh の試しの控えが残っているので止まった（'+REFRESH_DIR+'/_trial_*）'} if name=='sheets.sweep' else {})}
    if name=='sheets.status':
        inp=_input(layer,input_path,('allow_sensitive',))
        return _sensitive_hold(layer,inp,name) or {'route':'pm','op':name,**sheets_status(layer,files)}
    if name=='sheets.overview':
        inp=_input(layer,input_path,('allow_sensitive','today'))
        return _sensitive_hold(layer,inp,name) or {'route':'pm','op':name,**sheets_overview(layer,files,inp)}
    if name=='sheets.sweep':
        inp=_input(layer,input_path,('allow_sensitive','today')) if input_path is not None else {}
        h=_sensitive_hold(layer,inp,name)
        if h:return {**h,'line':'シートの見回り: 私的・機密の Layer なので止まった（本人が名指しで頼むときだけ /pm-sheets）'}
        return {'route':'pm','op':name,**sheets_sweep(layer,files,inp,apply)}
    if name=='sheets.batch':
        if input_path is None:raise ValueError('--input is required (the draft: steps)')
        inp=_input(layer,input_path,BATCH_INPUT)
        return _sensitive_hold(layer,inp,name) or sheets_batch(layer,inp,apply,files,bool(st.get('light')))
    if name=='todo.overdue':return {'route':'pm','op':name,**todo_overdue(load(files['todo']),_input(layer,input_path,('today',)))}
    if name=='today.pick':return {'route':'pm','op':name,**today_pick(files,_input(layer,input_path,('today',)))}
    if name=='capture.context':
        inp=_input(layer,input_path,('notes',))
        return _local_hold(layer,inp,name) or {'route':'pm','op':name,**capture_context(layer,files,inp)}
    if name=='capture.check':return {'route':'pm','op':name,**capture_check(layer,_input(layer,input_path,('judgements','issues','todo')),c,rc,files)}
    if name in STOP_IN_SAVED:   # a saved box that can carry versions is edited through redit
        import register_edits
        if register_edits.saved_versionable(layer) and not (item=='stakeholder' and _beside(layer) is not None) and not (item=='question' and _beside(layer,'questions') is not None) and not (item=='mvp' and _mvp_beside(layer) is not None):   # a sheet beside the registers is not one of the saved registers
            head='保存済み（archive 済み）の箱の registers は、記録なしでは書かない。'
            tail='（判定・状態の操作 issue.resolve・issue.close・todo.move・package.py judge は今までどおり使える）'
            how={'issue.propose':'答えの案・検証の仮説の案は一覧に書かない。案は redit の変更案の reason か、redit-extract の判定の下書き（judge_draft）の備考に残し、本人の判定は pm-issue の resolve・close で行う',
                 'hypothesis.propose':'AI の判定の案は一覧に書かない。案は redit の変更案の reason か、redit-extract の判定の下書き（judge_draft）の備考に残し、本人・判断者の判定は package.py judge で行う',
                 'todo.link':'wbs_id が空の ToDo は redit の fill（op: fill・field: wbs_id）で WBS につなぐ。付いている wbs_id の直しと source の付け直し、確認日 confirmed_on は、今は redit で足せない（要るかは本人に確かめる）',
                 'stakeholder.add':'保存済みの箱のステークホルダーのシートは、今は redit でも足せない（要るかは本人に確かめる）',
                 'stakeholder.update':'保存済みの箱のステークホルダーのシートは、今は redit でも直せない（要るかは本人に確かめる）',
                 'question.add':'保存済みの箱の質問票は、今は redit でも足せない（要るかは本人に確かめる）。本人の確定（question.decide・question.skip）は保存済みの箱でも使える',
                 'question.update':'保存済みの箱の質問票の下書きは、今は redit でも直せない（要るかは本人に確かめる）。本人の確定（question.decide・question.skip）は保存済みの箱でも使える',
                 'mvp.add':'保存済みの箱の試作のシートは、今は redit でも足せない（要るかは本人に確かめる）。状態の変更（mvp.move）と本人の判断（mvp.skip）は保存済みの箱でも使える',
                 'mvp.update':'保存済みの箱の試作のシートの欄は、今は redit でも直せない（要るかは本人に確かめる）。状態の変更（mvp.move）と本人の判断（mvp.skip）は保存済みの箱でも使える',
                 'mvp.link':'保存済みの箱の試作と仮説の対応は、今は redit でも直せない（要るかは本人に確かめる）。状態の変更（mvp.move）と本人の判断（mvp.skip）は保存済みの箱でも使える',
                 'issue.split':'子の論点は redit の add_row（row_data に parent）で足す: package.py redit → redit-list → 本人の返事を redit-judge → redit-apply'
                 }.get(name,'変更案から書く: package.py redit → redit-list → 本人の返事を redit-judge → redit-apply')
            return {'route':'held','pass':False,'op':name,'reason':head+how+tail}
    if name=='sheets.refresh':
        if input_path is None:raise ValueError('--input is required (the draft: wbs / todo)')
        inp=_input(layer,input_path,SHEETS_INPUT)
        res=_sensitive_hold(layer,inp,name) or sheets_refresh(layer,inp,apply,files,rc)
        if res.get('applied') and not st.get('light'):_saved_hint(layer,c,res)
        return res
    allowed,required=KIND[item][2][verb]
    inp=_input(layer,input_path,allowed,required)
    if name=='todo.move' and ({'updated_on','note_add'}&{k for k,v in inp.items() if v not in (None,'')}):
        import register_edits
        if register_edits.saved_versionable(layer):return {'route':'held','pass':False,'op':name,'reason':'保存済み（archive 済み）の箱では todo.move は status だけを書く。updated_on・note_add を外して頼むか、redit の変更案から書く（何も書いていません）'}
    if name=='question.decide' and (set(Q_FIX)&set(inp)):
        import register_edits
        if register_edits.saved_versionable(layer) and _beside(layer,'questions') is None:return {'route':'held','pass':False,'op':name,'reason':'保存済み（archive 済み）の箱では question.decide は判断の欄（keep・owner_reason・owner_decision・decided_on）だけを書く。'+'・'.join(k for k in Q_FIX if k in inp)+' を外して頼む（何も書いていません）'}
    res=_write(layer,name,inp,apply,c,rc,files)
    if name in STOP_IN_SAVED:_saved_hint(layer,c,res)
    return res

def _saved_hint(layer,c,res):
    if c.get('layout') not in FLAT_LAYOUTS and c.get('storage')!='registry_stock_v1':
        import register_edits
        if register_edits.state(layer)[4]:res['hint']='保存済みの nested_v1 の箱は記録なしで書いた。版と承認の出典を残すなら、先に migrate-sheets で sheets_v1 に移し、register の後に redit を使う'

def _write(layer,name,inp,apply,c,rc,files):
    item,verb=name.split('.');key,writer,table=KIND[item]
    target=files[key];raw=target.read_bytes();st=target.stat()
    before=_registers_problems(layer);lost=_format_lost(files,[key]);extra_lost={'format_lost':lost} if lost else {}   # shown with the confirmation question
    data=load(target)
    changed=writer(verb,layer,data,inp,c,rc,None)   # every check runs before anything is written
    task_wbs=inp.pop('_task_wbs',None) if name=='wbs.add' else None
    decided=inp.pop('_written',None) if item in ('question','mvp') else None   # question.decide / skip, mvp.skip: what goes to the confirmations after the sheet
    extra=inp.pop('_result',None) if item=='mvp' else None   # mvp: the conflicts the sheet would hold (untested by choice, yet tested by a live MVP); written all the same
    plan=_backlog_plan(layer,task_wbs)   # the tasks' wbs_id: checked here, written after the sheet
    if target.read_bytes()!=raw:raise ValueError('the registers file changed while checking; run again')
    keep=False
    try:
        _dump(target,data);written=target.read_bytes()
        try:new=sorted(_registers_problems(layer)-before)
        except Exception:new=[('E_OPS',str(target.relative_to(layer)),'check failed after writing')]
        keep=apply and not new
        if keep and plan is not None:   # second file: the sheet is put back (finally) when this fails
            keep=False
            if plan[0].read_bytes().decode('utf-8')!=plan[1]:raise ValueError('backlog.yaml changed while checking; run again（何も書いていません）')
            try:_write_backlog(plan[0],plan[2])
            except BaseException:   # a half-written backlog (a prefix of what was being written) goes back to what it was; anything else is left
                try:
                    now=plan[0].read_text(encoding='utf-8')
                    if now!=plan[1] and plan[2].startswith(now):plan[0].write_text(plan[1],encoding='utf-8')
                except (OSError,UnicodeError):pass
                raise
            keep=True
    finally:
        if not keep:   # put the file back as it was, also when the check is interrupted
            if target.read_bytes()!=written:raise ValueError(str(target.relative_to(layer))+' was changed by someone else during the trial; it was left as it is now (not put back)')
            target.write_bytes(raw);os.utime(target,ns=(st.st_atime_ns,st.st_mtime_ns))
    if not keep:
        return {'route':'pm','op':name,'applied':False,'tried':True,'changed_ids':changed,
                'new_problems':[{'code':a,'path':b,'message':m} for a,b,m in new],**({'task_wbs':task_wbs} if task_wbs else {}),**(extra or {}),**extra_lost,
                'note':('新しい問題が出るので書いていない（Layer は元のまま）' if new else '試しただけ（Layer は元のまま）。書くなら同じ入力で --apply')}
    if decided is not None:(_record_mvp(layer,changed[0],inp,decided) if item=='mvp' else _record_question(layer,verb,changed[0],inp,decided))   # after the sheet, as todo.link: a failure here leaves owner fields that validate warns about
    if name=='todo.link' and inp.get('confirmed_on') not in (None,''):_record_confirmation(layer,changed[0],inp)   # after the row: a failure here leaves a confirmed_on without a record (not to be trusted)
    return {'route':'pm','op':name,'applied':True,'changed_ids':changed,'file':str(target.relative_to(layer)),'new_problems':[],**({'task_wbs':task_wbs,'backlog':'backlog.yaml'} if task_wbs else {}),**(extra or {}),**extra_lost}
