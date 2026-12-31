"""Adaptive configuration, allocation, and collective provenance regressions."""
import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from aia.agents.engine import Baseline
from aia.config import Settings, configuration_notes
from aia.errors import BudgetExceeded, EvidenceError
from aia.jobs import Journal
from aia.limits import HARD_LIMITS
from aia.models import Citation, CollectiveAssessment, CollectiveFinding, Signal
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.quota import DailyQuota
from aia.resources import Resources
from aia.scan_benchmark import VIDEO, TARGET_KEY, handler, run_scan_benchmark, comment, TARGET
from aia.state import EvidenceStore
from aia.validation import validate_collective


def cfg(**kw): return Settings.model_validate({'video_url':'demo','instructions':'Examine fictional discussion participation','automatic_target':5,'maximum_candidates':10,'ranking':'score','analysis_time_reserve':0,'analysis_input_reserve':0,'analysis_output_reserve':0,'analysis_reserve':0,'max_output_tokens':12000,'web_verification':False,**kw})










def test_hard_limits_hold_even_for_model_copy_and_extreme_objectives():
    with pytest.raises(ValueError): Resources(cfg().model_copy(update={'collection_limit':HARD_LIMITS.collection_limit+1}))
    s=cfg(automatic_target=30,maximum_candidates=100)
    for key,value in HARD_LIMITS.as_dict().items(): assert getattr(s,key)<=value
    assert s.maximum_candidates==100


def test_daily_quota_shared_across_preview_and_workers(tmp_path):
    path=tmp_path/'quota.sqlite3'
    one=DailyQuota(path,search_limit=1,collection_limit=2)
    two=DailyQuota(path,search_limit=1,collection_limit=2)
    r1=Resources(cfg(),daily_quota=one);r2=Resources(cfg(),daily_quota=two)
    r1.reserve_api(False,'videos');r2.reserve_api(False,'comments');r1.reserve_api(True,'search')
    with pytest.raises(BudgetExceeded,match='daily'):r2.reserve_api(False,'commentThreads')
    with pytest.raises(BudgetExceeded,match='daily'):r2.reserve_api(True,'search')
    assert r2.daily_collection_blocked and r2.daily_search_blocked and r2.collection_requests==1
    assert two.snapshot()['used']=={'search':1,'collection':2}
    assert not r2.provider_search_blocked
    two.day=lambda:'2099-01-01'
    two.reserve(False)
    assert two.snapshot()['used']['collection']==1


def test_analysis_input_output_and_collective_tail_protection():
    s=cfg(model_requests=10,analysis_reserve=4,input_tokens=10000,output_tokens=10000,max_output_tokens=1000,
          analysis_input_reserve=4000,analysis_output_reserve=3000,analysis_time_reserve=300)
    r=Resources(s)
    with pytest.raises(BudgetExceeded):r.reserve_model('discovery',6001)
    r.reserve_model('discovery',6000);r.settle_model(6000,1000)
    with pytest.raises(BudgetExceeded):r.reserve_model('planning',1)
    r.collective_expected=True
    with pytest.raises(BudgetExceeded):r.reserve_model('individual',3000)
    r.reserve_model('collective',3000);r.settle_model(3000,1000)
    assert r.snapshot()['collective_protection']['seconds']==100
    r2=Resources(s);r2.output_tokens=6501
    with pytest.raises(BudgetExceeded):r2.reserve_model('discovery',100)
    r2.reserve_model('individual',100);r2.settle_model(100,100)


@pytest.mark.asyncio
async def test_discovery_deadline_preserves_evidence_for_analysis(monkeypatch):
    s=cfg(automatic_target=1,maximum_candidates=1,analysis_time_reserve=60)
    source=Demo();r=Resources(s);e=Investigation(s,source,Baseline(),r)
    monkeypatch.setattr(r,'discovery_time_left',lambda:.03)
    async def slow_scan(vid):
        e.store.add(source.bundles['demo-celebrity'])
        await asyncio.sleep(.2)
        raise AssertionError('Discovery should have timed out')
    monkeypatch.setattr(e.shared,'scan',slow_scan)
    report=await e.execute(source.original)
    assert report['outcomes'][0]['analysis_status']=='complete'
    assert report['usage']['discovery_stop']=='Protected analysis time reached'
    assert report['usage']['phase']=='finished'


@pytest.mark.asyncio
async def test_reply_queue_prioritizes_late_target_thread_without_unbounded_context():
    def provider(req):
        ep=req.url.path.split('/')[-1]
        if ep=='videos':return handler(req)
        if ep=='commentThreads':
            items=[{'snippet':{'topLevelComment':comment('p'+str(i),TARGET if i==9 else 'UCother'),'totalReplyCount':2}} for i in range(10)]
            return httpx.Response(200,json={'items':items})
        if ep=='comments':
            assert req.url.params['parentId']=='p9'
            return httpx.Response(200,json={'items':[comment('late-reply',TARGET),comment('other-reply')]})
        raise AssertionError(ep)
    r=Resources(cfg())
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        yt=YouTube(JsonClient(http,r,'fake-key'))
        cov=await yt.scan(VIDEO,{TARGET_KEY},1,1,1,lambda *_:None)
        assert cov['top_level_matches']==1 and cov['extra_reply_matches']==1
        assert cov['reply_threads_deferred']>0 and cov['unexamined_replies_in_seen_threads']==18
        assert not cov['complete']


def collective_fixture():
    store=EvidenceStore(cfg(),True);d=Demo();b=d.bundles[d.original]
    a,beta=b.comments[:2]
    # A genuine reply to another selected account in one fictional discussion.
    beta=beta.model_copy(update={'parent_id':a.native_id})
    store.add(b.model_copy(update={'comments':(a,beta)}))
    second=d.bundles['demo-celebrity'];store.add(second)
    targets={a.account_key,beta.account_key}
    def finding(signal,rows,accounts=targets,discussions=None):
        return CollectiveFinding(signal=signal,account_keys=sorted(accounts),
            discussion_keys=sorted({c.discussion_key for c in rows} if discussions is None else discussions),
            observation='Observed statements',interpretation='Limited sample',
            citations=[Citation(evidence_id=c.key,quote=c.text) for c in rows],limitations=[])
    def assessment(f):return CollectiveAssessment(summary='Evidence-limited synthesis',findings=[f],limitations=[])
    return store,targets,a,beta,second,finding,assessment


def test_collective_single_discussion_observations_valid_but_not_recurring_group():
    store,t,a,b,second,f,wrap=collective_fixture()
    validate_collective(wrap(f(Signal.ALIGNMENT,[a,b])),t,store)
    validate_collective(wrap(f(Signal.INTERACTION,[a,b])),t,store)
    with pytest.raises(EvidenceError,match='at least two distinct discussions'):
        validate_collective(wrap(f(Signal.PARTICIPATION,[a,b])),t,store)
    with pytest.raises(EvidenceError,match='every claimed account'):
        validate_collective(wrap(f(Signal.PARTICIPATION,[a,b,second.comments[0]])),t,store)
    validate_collective(wrap(f(Signal.PARTICIPATION,[a,b,*second.comments[:2]])),t,store)
    with pytest.raises(EvidenceError,match='Direct interaction'):
        validate_collective(wrap(f(Signal.INTERACTION,list(second.comments[:2]))),t,store)
    with pytest.raises(EvidenceError,match='not supplied'):
        validate_collective(wrap(f(Signal.OTHER,[a,b])),t,store,{a.key})
    with pytest.raises(EvidenceError,match='every declared'):
        validate_collective(wrap(f(Signal.OTHER,[a,b],discussions={a.discussion_key,second.discussion.key})),t,store)
    validate_collective(CollectiveAssessment(summary='No supported collective finding in this sample.',findings=[],limitations=[]),t,store)


@pytest.mark.asyncio
async def test_collective_targeted_repair_is_bounded_and_disclosed():
    class InvalidThenSummary(Baseline):
        calls=0
        async def collective(self,e,targets,repair=None):
            self.calls+=1
            out,visible=await super().collective(e,targets)
            if repair and repair.startswith('SUMMARY ONLY'):
                return CollectiveAssessment(summary='No validated finding retained.',findings=[],limitations=['Sample only']),visible
            first=out.findings[0]
            bad=first.model_copy(update={'discussion_keys':first.discussion_keys[:1]})
            return out.model_copy(update={'findings':[bad]}),visible
    s=cfg();backend=InvalidThenSummary();report=await Investigation(s,Demo(),backend,Resources(s)).execute('demo-original')
    assert backend.calls==1 and report['collective_status']=='partial'
    assert report['collective']['findings']==[] and not report['errors']




def test_daily_safeguard_atomic_under_concurrent_reservations(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    quota=DailyQuota(tmp_path/'atomic.sqlite3',collection_limit=7)
    def attempt(_):
        try: quota.reserve(False);return True
        except BudgetExceeded:return False
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sum(pool.map(attempt,range(24)))==7
    assert quota.snapshot()['used']['collection']==7






def test_collective_prompt_matches_signal_specific_validator_and_summary_repair():
    from aia.agents.prompts import COLLECTIVE, STRATEGIST
    for instruction in ('discussion_key','at least two distinct discussions','observed direct interaction','targeted repair','empty findings list'):
        assert instruction in COLLECTIVE
    assert 'No AI calls during discovery' in STRATEGIST


