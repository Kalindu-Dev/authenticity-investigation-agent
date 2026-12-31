"""v0.6 invariants: no paid calls; real Python orchestration and mock HTTP."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import httpx
import pytest
from aia.agents.context import analysis_context, model_input, strategy_context, prepared_chars
from aia.agents.engine import Baseline, compact
from aia.cache import InvestigationCache
from aia.completion import build_contract, objective_defaults
from aia.config import Settings
from aia.errors import BudgetExceeded, CollectionError
from aia.jobs import Journal, Worker
from aia.models import Citation, FactualClaim, Finding, Signal
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.platforms.http import JsonClient
from aia.presentation import assessment_label, activity_state, activity_html
from aia.resources import Resources
from aia.selection import candidates
from aia.strategy import EvidenceReview
from test_v2 import cfg, run, FilteredDemo
from test_v5 import UploadPlan, run_uploads, settings, VIDEOS, AUTO, MANUAL, REPLACEMENT


def charge(e,role):
    # This is a scripted accounting event, not an actual model/API call.
    e.resources.reserve_model(role,100)
    e.resources.settle_model(80,20,0,0)


def test_expansion_is_deterministic_and_reserves_are_lazy():
    class Measured(UploadPlan):
        def __init__(self):self.calls=[]
        async def strategy(self,e):
            self.calls.append(('strategist',e.resources.phase));charge(e,'strategist')
            return (await super().strategy(e)).model_copy(update={'completion_mode':'evidence_or_coverage','discussion_target':1,'initial_upload_count':1,'included_coverage_target':1,'expansion_increment':1,'maximum_coverage':3,'minimum_additional_comments':3,'minimum_additional_videos':3,'reserve_candidates':1})
        async def manage(self,*a,**k):raise AssertionError('Manager must not execute')
        async def review(self,*a,**k):raise AssertionError('No periodic review')
        async def individual(self,e,a,repair=None):
            self.calls.append((a.native_id,e.resources.phase));charge(e,'individual')
            return await super().individual(e,a)
        async def collective(self,e,targets,repair=None):
            self.calls.append(('collective',e.resources.phase));charge(e,'collective')
            return await super().collective(e,targets)
    backend=Measured();r,calls=asyncio.run(run_uploads(backend))
    assert not r['errors'],r['errors']
    assert r['approved_completion_contract']['discussion_target']==1
    assert r['completion_progress']['discussion_target']==3
    assert r['completion_progress']['numerically_qualified_accounts']==2
    assert r['completion_reason']=='objectives_achieved'
    assert [p['videoId'] for ep,p in calls if ep=='commentThreads']==list(VIDEOS)
    assert [p['pageToken'] for ep,p in calls if ep=='playlistItems' and 'pageToken' in p]==['next']
    assert backend.calls==[('strategist','planning'),(MANUAL,'analysis'),(AUTO,'analysis'),('collective','analysis')]
    assert r['usage']['usage_by_phase']['discovery']['model_requests']==0
    assert r['usage']['model_requests']==4
    assert r['automatic_attempted']==1
    assert any(p['key']=='youtube:'+REPLACEMENT and p['numerically_qualified'] and not p['admitted'] for p in r['candidate_pool'])


def test_fixed_scope_never_expands():
    class Fixed(UploadPlan):
        async def strategy(self,e):
            return (await super().strategy(e)).model_copy(update={'completion_mode':'fixed_coverage','discussion_target':1,'initial_upload_count':1,'included_coverage_target':1,'maximum_coverage':3,'minimum_additional_comments':10,'minimum_additional_videos':1})
    r,calls=asyncio.run(run_uploads(Fixed()))
    assert not r['errors'] and r['completion_reason']=='coverage_completed'
    assert [p['videoId'] for ep,p in calls if ep=='commentThreads']==[VIDEOS[0]]
    assert r['automatic_attempted']==0
    assert r['outcomes'][0]['analysis_status']=='not eligible'


def test_discovery_resource_guard_rejects_model_call():
    r=Resources(cfg());r.set_phase('discovery')
    with pytest.raises(BudgetExceeded,match='prohibited'):r.reserve_model('individual',100)
    assert r.model_requests==0


def test_cache_keys_pagination_success_and_cleanup(tmp_path):
    async def check():
        cache=InvestigationCache(tmp_path/'cache.sqlite3');calls=[];r=Resources(cfg(retries=0))
        def transport(req):
            calls.append(str(req.url.path))
            if req.url.params.get('q')=='bad':return httpx.Response(500,json={'error':{'message':'failure'}})
            return httpx.Response(200,json={'items':[{'id':req.url.params.get('pageToken','first')}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as h:
            a=JsonClient(h,r,'not-a-real-key',cache)
            await a.get('search',{'q':'topic','maxResults':50})
            # A different client uses the same investigation-scoped SQLite response.
            b=JsonClient(h,r,'not-a-real-key',cache)
            assert await b.get('search',{'maxResults':50,'q':'topic'})=={'items':[{'id':'first'}]}
            assert await b.get('search',{'q':'topic','maxResults':50,'pageToken':'next'})=={'items':[{'id':'next'}]}
            for _ in range(2):
                with pytest.raises(CollectionError):await b.get('search',{'q':'bad'})
        assert len(calls)==r.search_requests==4
        assert r.cache_hits['http:search']==1
        assert b'not-a-real-key' not in cache.path.read_bytes()
        cache.remove();assert not cache.path.exists()
    asyncio.run(check())


def test_indexed_evidence_counts_match_python_and_deduplicate(tmp_path):
    from aia.state import EvidenceStore
    source=Demo();s=cfg();cache=InvestigationCache(tmp_path/'cache.sqlite3')
    store=EvidenceStore(s,True,cache)
    for b in source.bundles.values():store.add(b);store.add(b)
    for a in {r.comment.account_key for r in store.records() if r.comment.account_key}:
        rows=[r for r in store.records(accounts={a}) if r.comment.discussion_key!='youtube:demo-original']
        assert cache.counts(a,'youtube:demo-original')==store.counts(a,'youtube:demo-original')==(len(rows),len({r.comment.discussion_key for r in rows}))
    cache.remove()


def test_conditional_factual_only_for_cited_claims():
    class Claims(UploadPlan):
        calls=[]
        async def strategy(self,e):
            return (await super().strategy(e)).model_copy(update={'specialists':['content','patterns','factual']})
        async def individual(self,e,a,repair=None):
            out,visible=await super().individual(e,a)
            if a.native_id==AUTO:
                r=e.store.records(accounts={a.key})[-1]
                out=out.model_copy(update={'factual_claims':[FactualClaim(claim='Fictional test claim',citations=[Citation(evidence_id=r.evidence_id,quote=r.comment.text)])]})
            return out,visible
        async def review(self,e,a,role,records,previous,final=False,repair=None,claims=None):
            assert e.resources.phase=='analysis' and role=='factual' and claims
            self.calls.append(a.native_id)
            assert len(records)==1
            r=records[0]
            return EvidenceReview(status='sufficient',qualifying='undetermined',summary='Fictional verification',citations=[Citation(evidence_id=r.evidence_id,quote=r.comment.text)],source_urls=[],gaps=['No external research in test']),{r.evidence_id},set()
    backend=Claims();r,_=asyncio.run(run_uploads(backend))
    assert not r['errors'] and backend.calls==[AUTO]
    assert sum(len(o['specialist_reviews']) for o in r['outcomes'])==1


def test_targeted_repair_preserves_valid_findings():
    class Repair(Baseline):
        requests=0;repair_calls=0
        async def individual(self,e,a,repair=None):
            self.requests+=1
            out,visible=await super().individual(e,a)
            row=e.store.records(accounts={a.key})[0]
            self.good=Finding(signal=Signal.OTHER,observation='Fictional observation',interpretation='Fictional interpretation',citations=[Citation(evidence_id=row.evidence_id,quote=row.comment.text)],limitations=[])
            self.bad=self.good.model_copy(update={'observation':'Invalid item','citations':[Citation(evidence_id=row.evidence_id,quote='fabricated')]})
            return out.model_copy(update={'findings':[self.good,self.bad]}),visible
        async def repair_findings(self,e,role,targets,invalid,visible):
            self.repair_calls+=1
            assert role=='individual' and len(invalid)==1 and invalid[0][0]==self.bad
            return [self.good.model_copy(update={'observation':'Repaired item'})],visible
    backend=Repair();_,r=run(cfg(automatic_target=1,maximum_candidates=1),backend=backend)
    assert backend.requests==backend.repair_calls==1
    a=r['outcomes'][0]['assessment']
    assert a['findings'][0]==backend.good.model_dump(mode='json')
    assert a['findings'][1]['observation']=='Repaired item'
    assert r['outcomes'][0]['analysis_status']=='partial'


def test_context_prefix_stable_and_evidence_is_explicit():
    e,r=run(cfg(automatic_target=2,maximum_candidates=2))
    a,b=[o['key'] for o in r['outcomes']]
    sh1,p1,v1=analysis_context(e,'individual',{a});sh2,p2,v2=analysis_context(e,'individual',{b})
    m1=model_input('rules',sh1,p1,True,True);m2=model_input('rules',sh2,p2,True,True)
    assert m1[0]==m2[0] and m1[1]!=m2[1]
    assert m1[0]['content'][0]['prompt_cache_breakpoint']=={'mode':'explicit'}
    assert not v1&v2 and {row['kind'] for row in p1['evidence']}=={'original','follow-up'}
    assert all('description' not in v for v in p1['videos'])
    assert p1['evidence_counts']['additional_comments']==r['outcomes'][0]['additional_comments']
    assert sh1['approved_discovery_contract']==r['approved_completion_contract']
    shared,packet,visible=strategy_context(e)
    assert 'expansion' in shared['capabilities'] and 'analysis' in shared['capabilities']
    assert packet['settings']['defaults']['minimum_additional_comments']==50
    assert packet['evidence_scope']['included']==len(visible)
    assert 'prompt_cache_breakpoint' not in model_input('rules',shared,packet,True,False)[0]['content'][0]


def test_reported_cache_cost_distinct_from_unknown():
    s=cfg(input_price=1,cache_write_price=1.25,cached_input_price=.05,output_price=5)
    r=Resources(s);r.set_phase('analysis');r.reserve_model('individual',1000);r.settle_model(1000,100,200,300)
    assert r.cost()==pytest.approx((500+200*.05+300*1.25+100*5)/1e6)
    r.reserve_model('individual',500);r.settle_model(500,50,None,None)
    assert r.unknown_cache_input_tokens==500 and r.cache_detail_unknown_requests==1
    assert r.cost()==pytest.approx((500+200*.05+300*1.25+100*5+500*1.25+50*5)/1e6)


def test_trace_join_unresolved_and_secret_redaction(tmp_path):
    secret='secret-test-credential';j=Journal(tmp_path/'journal.sqlite3',(secret,))
    def event(kind,call,detail,usage,iid='i1'):
        j.event({'event':kind,'role':'individual','target':'account','time':'2026-12-30T01:00:00Z','message':'test','details':{'call_id':call,'invocation_id':iid,**detail},'usage':usage})
    event('model_start',1,{'request':secret},{'estimated_cost_usd':0});event('model_end',1,{'input_tokens':100,'output_tokens':20,'duration_seconds':.2},{'estimated_cost_usd':.001})
    event('validation_accepted',None,{},{});event('model_start',2,{}, {},'i2');event('model_unresolved',2,{}, {},'i2')
    t=j.model_trace();assert t['reported_tokens']==120 and len(t['calls'])==2
    assert t['calls'][0]['percent_of_reported_tokens']==100 and t['calls'][0]['estimated_cost_usd']==.001
    assert t['calls'][0]['invocation_events'][0]['event']=='validation_accepted'
    assert t['calls'][1]['tokens'] is None and t['calls'][1]['status']=='unresolved'
    assert secret not in json.dumps(t)


def test_ui_state_and_labels():
    assert activity_state('idle',None)==('', 'idle',0,-1)
    assert activity_state('running','planning')==('Planning','run',0,0)
    assert activity_state('awaiting_approval','planning')==('Awaiting approval','wait',1,-1)
    assert activity_state('running','discovery')==('Discovery','collect',2,2)
    assert activity_state('finished','finished')==('Completed','done',5,-1)
    h=activity_html(*activity_state('awaiting_approval','planning'))
    assert 'aia-ring wait' in h and '#16A34A' in h and 'Awaiting approval' in h and 'prefers-reduced-motion' in h
    sample={'evidence_floor_met':True,'analysis_status':'complete','assessment':{'review_level':'moderate grounds for review','findings':[{}]}}
    assert assessment_label(sample,{'source':'live YouTube API'})==('Suspicious activity detected','#A64B4B')
    assert assessment_label(sample,{'source':'synthetic'})[0]=='Inconclusive'
    assert assessment_label(dict(sample,analysis_status='partial'),{'source':'live YouTube API'})[0]=='Inconclusive'
    assert assessment_label(dict(sample,evidence_floor_met=False),{'source':'live YouTube API'})[0]=='Insufficient evidence'


def test_adaptive_floor_can_exceed_initial_window():
    s=Settings(video_url='demo',discussion_target=5,minimum_additional_videos=15,completion_mode='evidence_or_coverage',maximum_coverage=20)
    assert s.minimum_additional_videos==15
    with pytest.raises(ValueError):
        Settings(video_url='demo',discussion_target=5,minimum_additional_videos=15,completion_mode='fixed_coverage')

def test_prepared_context_bound_counts_real_message_text():
    text='"quoted"\\'*2000
    messages=model_input('rules',{'static':'rules'},{'evidence':text})
    assert prepared_chars(messages)==128+sum(len(b['text']) for m in messages for b in m['content'])
    assert prepared_chars(messages)<len(compact(messages))


def test_experimental_account_defaults():
    s=Settings(video_url='demo')
    assert (s.automatic_target,s.maximum_candidates,s.reserve_candidates)==(10,100,5)
    assert s.depth_profile=='balanced'
    assert objective_defaults(s)['reserve_candidates']==5


@pytest.mark.parametrize('profile,expected',[
    ('quick',(15,15,100,15,5,3,1)),
    ('balanced',(50,25,300,50,20,6,2)),
    ('thorough',(100,50,750,100,40,10,3)),
])
def test_experimental_depth_defaults(profile,expected):
    s=Settings(video_url='demo',depth_profile=profile)
    fields=('discussion_target','expansion_increment','maximum_coverage',
            'minimum_additional_comments','minimum_additional_videos',
            'search_topics','search_pages_per_topic')
    defaults=objective_defaults(s)
    assert tuple(defaults[k] for k in fields)==expected
    assert all(getattr(s,k) is None for k in fields)
    override=Settings(video_url='demo',depth_profile=profile,minimum_additional_comments=7)
    assert objective_defaults(override)['minimum_additional_comments']==7
