"""sheets.refresh with state_only (pm-sheets): the state-only updates (done and the day, evidence) are written
without a confirmation; anything else stays with the confirmed refresh, and a Sheets rule of
the case stops the state-only path. Synthetic fixtures only."""
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import datetime, unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_sheets_refresh as tsr
base=tsr.base;package=tsr.package;validate_package=tsr.validate_package;ops=tsr.ops;sha=tsr.sha

def hold_today(case):
    """Take today once and make ops.py see the same day for the rest of the test (a run over midnight stays one day)."""
    day=datetime.date.today()
    class Same(type):   # isinstance(x, ops.date) still takes a real date (a YAML date), as without the patch
        def __instancecheck__(cls,o):return isinstance(o,datetime.date)
    class Day(datetime.date,metaclass=Same):
        @classmethod
        def today(cls):return day
    p=mock.patch.object(ops,'date',Day);p.start();case.addCleanup(p.stop)
    return day.isoformat()

class StateOnly(unittest.TestCase):
    setUp=tsr.Refresh.setUp;tearDown=tsr.Refresh.tearDown;layer=tsr.Refresh.layer;inp=tsr.Refresh.inp;draft=tsr.Refresh.draft
    files=tsr.Refresh.files;apply=tsr.Refresh.apply
    def filled(self):
        """A Layer whose sheets were filled by a confirmed refresh while T003 was open; then T003 is done and the owner did D1."""
        layer=self.layer()
        d=self.draft();d['todo'].append({'title':'検証の結果を読む','from_task':'T003','done_when':'task_completed'})
        self.assertTrue(self.apply(layer,d)['applied'])
        b=(layer/'backlog.yaml').read_text().replace('    status: pending\n    owner: ai\n    output: "Documents/T003.md"','    status: completed\n    owner: ai\n    output: "Documents/T003.md"')
        (layer/'backlog.yaml').write_text(b);(layer/'Documents/T003.md').write_text('x')
        return layer
    def todo(self,layer):return {r['id']:r for r in package.load(layer/'Sheets/todo.yaml')['todo']}

    def test_in_scope_updates_are_written_without_a_digest(self):
        TODAY=hold_today(self);layer=self.filled()
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True,'owner_done':[{'id':'D1','quote':'見積はもう送りました','said_on':TODAY}]}),apply=True)
        self.assertTrue(r['applied'],r);self.assertTrue(r['state_only'])
        self.assertEqual([c['id'] for c in r['diff']['todo_close']],['D3'])
        self.assertEqual([o['id'] for o in r['diff']['todo_done_by_owner']],['D1'])
        self.assertEqual(r['diff']['evidence_tasks'],['T003'])
        self.assertEqual((r['diff']['wbs_add'],r['diff']['todo_add'],r['diff']['task_wbs']),([],[],{}))
        t=self.todo(layer)
        self.assertEqual((t['D1']['status'],t['D1']['updated_on']),('done',TODAY));self.assertIn('「見積はもう送りました」',t['D1']['note'])
        self.assertEqual((t['D3']['status'],t['D3']['updated_on']),('done',TODAY))
        self.assertEqual((t['D2']['status'],t['D2']['owner']),('todo','[unknown]'))   # not in scope: untouched
        w={x['id']:x for x in package.load(layer/'Sheets/wbs.yaml')['wbs']}
        self.assertEqual((w['W2']['status'],w['W2']['evidence_refs']),('pending_acceptance',['Documents/T002.md','Documents/T003.md']))
        self.assertEqual(r['acceptance_candidates'],['W2']);self.assertNotIn('accepted',[x['status'] for x in w.values()])
        self.assertTrue(validate_package.validate(layer/'Sheets',layer=layer)['pass'])
        rec=package.load(layer/r['record']/'applied.yaml');self.assertEqual(rec['mode'],'state_only')

    def test_trial_writes_nothing(self):
        layer=self.filled();before=self.files(layer)
        t=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}))
        self.assertFalse(t['applied']);self.assertEqual(before,self.files(layer));self.assertIn('--apply',t['note'])

    def test_out_of_scope_drafts_stop_without_writing(self):
        layer=self.filled();before=self.files(layer)
        for extra in ({'wbs':[{'deliverable':'新しい成果','exit_criteria':'x','from_tasks':['T003']}]},{'todo':[{'title':'新しい ToDo','source':'定例'}]}):
            r=ops.run(layer,'sheets.refresh',self.inp(layer,'x.yaml',{'state_only':True,**extra}),apply=True)
            self.assertEqual(r['route'],'held');self.assertIn('確定',r['reason'])
        for bad in ({'owner':'user'},{'due':'2026-12-31'},{'accepted':['W1']}):   # owner / due / accepted are not inputs at all
            with self.assertRaises(ValueError):ops.run(layer,'sheets.refresh',self.inp(layer,'b.yaml',{'state_only':True,**bad}),apply=True)
        with self.assertRaises(ValueError):   # owner_done carries only id, quote, said_on
            ops.run(layer,'sheets.refresh',self.inp(layer,'b.yaml',{'state_only':True,'owner_done':[{'id':'D1','quote':'済んだ','owner':'user'}]}),apply=True)
        self.assertEqual(before,self.files(layer))

    def test_owner_done_needs_the_words_and_an_open_row(self):
        layer=self.filled();before=self.files(layer)
        for od in ([{'id':'D1'}],[{'id':'D1','quote':'  '}],[{'id':'D9','quote':'済んだ'}],[{'id':'D1','quote':'済んだ','said_on':'2999-01-01'}],
                   [{'id':'D1','quote':'済んだ','said_on':'12/7'}],[{'id':'D1','quote':'a'},{'id':'D1','quote':'b'}]):
            with self.assertRaises(ValueError):ops.run(layer,'sheets.refresh',self.inp(layer,'o.yaml',{'state_only':True,'owner_done':od}),apply=True)
        self.assertEqual(before,self.files(layer))
        self.assertTrue(ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)['applied'])
        with self.assertRaises(ValueError):   # D3 is done now
            ops.run(layer,'sheets.refresh',self.inp(layer,'o.yaml',{'state_only':True,'owner_done':[{'id':'D3','quote':'済んだ'}]}),apply=True)

    def test_a_todo_whose_task_has_no_deliverable_in_the_layer_is_not_closed(self):
        layer=self.filled();(layer/'Documents/T003.md').unlink()
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)
        self.assertEqual(r['diff']['todo_close'],[]);self.assertTrue(any('成果物が Layer に無い' in s['reason'] for s in r['diff']['skipped']))
        self.assertEqual(self.todo(layer)['D3']['status'],'todo')
        c=ops.run(layer,'sheets.refresh',self.inp(layer,'c.yaml',{}))   # the confirmed refresh still offers it (unchanged behaviour)
        self.assertEqual([x['id'] for x in c['diff']['todo_close']],['D3'])

    def test_owner_action_todo_is_not_closed_by_a_completed_task(self):
        layer=self.filled()
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)
        self.assertEqual(self.todo(layer)['D1']['status'],'todo')   # owner_action: only the owner's words close it

    def test_a_sheets_rule_of_the_case_stops_even_in_scope_updates(self):
        for where,put in (('T005.guardrails',lambda b:b.replace('    name: "send the estimate"\n','    name: "send the estimate"\n    guardrails:\n      - "人の承認を代わりに記録しない。Sheets（registers）は redit の手順以外で書かない"\n')),
                          ('backlog.decisions',lambda b:b.replace('tasks:\n','decisions:\n  - "Sheets への書き込みは redit の記録だけ"\ntasks:\n',1)),
                          ('backlog.sheets_rules',lambda b:b.replace('tasks:\n','sheets_rules:\n  - "シートは週次の定例の後に本人が書く"\ntasks:\n',1))):
            with self.subTest(where=where):
                layer=self.filled();(layer/'backlog.yaml').write_text(put((layer/'backlog.yaml').read_text()));before=self.files(layer)
                r=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)
                self.assertEqual(r['route'],'held');self.assertEqual(before,self.files(layer))
                self.assertEqual([x['where'] for x in r['sheets_rules']],[where])
                c=ops.run(layer,'sheets.refresh',self.inp(layer,'c.yaml',{}))   # the confirmed refresh shows the rule with its diff
                self.assertEqual([x['where'] for x in c['sheets_rules']],[where])
                self.temp.cleanup();self.setUp()

    def test_other_cases_and_plain_prohibitions_are_not_this_cases_rule(self):
        layer=self.filled()
        b=(layer/'backlog.yaml').read_text().replace('tasks:\n','decisions:\n  - "案件ごとの Sheets の決まり（例: '+'L-'+'1234-5'+' の「redit の手順以外で書かない」）が先"\n'
            '  - "ほかの案件の Layer・Sheets に書かない"\n  - "owner・期限・accepted を推測で書かない"\n  - "元のスプレッドシート（x）に書き込まない"\ntasks:\n',1)
        (layer/'backlog.yaml').write_text(b)
        self.assertEqual(ops.sheets_rules(layer),[])
        self.assertTrue(ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)['applied'])

    def test_rule_wordings(self):   # the wordings of this repository, with a half-width space before the particle
        for t in ("Sheets に書かない","Sheets には書かない","Sheets を触らない","todo.yaml は変えない","Sheets を書き換えない","Sheets を直接編集しない",
                  "Sheets は redit でのみ更新する","シートは本人だけが更新する","Sheets は AI が書かない","Sheets/ は触らない","wbs.yaml と todo.yaml は手で触らない","WBS と ToDo は redit 以外で変えない","Sheets（registers）は redit の手順以外で書かない"):
            self.assertTrue(ops.RULE_RE.search(t),t)
        for t in ("元のスプレッドシート（x）に書き込まない","Notion への書き込みは一覧の節だけ","仮説の一覧（registers/hypotheses.yaml）には書かない",
                  "書き込みは Layer の Documents と Sheets だけ","シートの owner・期限は、元のタスクか本人の言葉にあるものだけを書く","intent・backlog・todo を書かない"):
            self.assertFalse(ops.RULE_RE.search(t),t)

    def test_unreadable_sheets_rules_stop_only_the_state_only_path(self):
        layer=self.filled();(layer/'backlog.yaml').write_text((layer/'backlog.yaml').read_text().replace('tasks:\n','sheets_rules: null\ntasks:\n',1))
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)
        self.assertEqual(r['route'],'held')
        c=ops.run(layer,'sheets.refresh',self.inp(layer,'c.yaml',{}))
        self.assertIn('sheets_rules_error',c);self.assertFalse(c['applied'])

    def test_a_guardrail_of_a_finished_task_is_only_a_reference(self):
        layer=self.filled()
        b=(layer/'backlog.yaml').read_text().replace('    name: "design"\n','    name: "design"\n    guardrails:\n      - "Sheets/todo.yaml を書き換えない"\n')
        (layer/'backlog.yaml').write_text(b)   # T001 is completed
        ref=[];self.assertEqual(ops.sheets_rules(layer,ref),[]);self.assertEqual([x['where'] for x in ref],['T001.guardrails'])
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)
        self.assertTrue(r['applied']);self.assertEqual([x['where'] for x in r['sheets_rules_reference']],['T001.guardrails'])

    def test_sheets_rules_empty_list_means_checked_none(self):
        layer=self.filled()
        b=(layer/'backlog.yaml').read_text().replace('tasks:\n','sheets_rules: []\ndecisions:\n  - "Sheets は redit の手順以外で書かない"\ntasks:\n',1)
        (layer/'backlog.yaml').write_text(b)
        self.assertEqual(ops.sheets_rules(layer),[])
        (layer/'backlog.yaml').write_text(b.replace('sheets_rules: []','sheets_rules: "x"'))
        with self.assertRaises(ValueError):ops.sheets_rules(layer)

    def test_confirmed_refresh_is_unchanged_without_state_only(self):
        layer=self.filled();before=self.files(layer)
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'c.yaml',{}),apply=True)   # no digest: not written
        self.assertFalse(r['applied']);self.assertEqual(before,self.files(layer))
        with self.assertRaises(ValueError):ops.run(layer,'sheets.refresh',self.inp(layer,'c.yaml',{'state_only':'yes'}))

    def test_sensitive_layer_still_needs_allow_sensitive(self):
        layer=self.layer(goal='個人情報の一覧を整える');before=self.files(layer)
        r=ops.run(layer,'sheets.refresh',self.inp(layer,'s.yaml',{'state_only':True}),apply=True)
        self.assertEqual(r['route'],'held');self.assertEqual(before,self.files(layer))

if __name__=='__main__':unittest.main()
