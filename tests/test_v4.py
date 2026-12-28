"""Adaptive configuration, allocation, and collective provenance regressions."""
import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from aia.agents.engine import Baseline
from aia.calibration import Observation, recommend
from aia.config import Settings, configuration_notes
from aia.errors import BudgetExceeded, EvidenceError
from aia.history import observation_from_json, recent_observations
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


def cfg(**kw): return Settings(video_url='demo',**kw)


def history_report():
    # Fictional aggregates, deliberately no comments or account identities.
    return {'schema_version':4,'source':'live YouTube API','model':'fixture-model',
        'settings':{'search_scope':'original channel','followup_pages':20,'followup_reply_requests':5,'collection_limit':400},
        'original':{'channel_id':'UCfictionchannel'},'stop_reason':'Discovery allowance reached',
        'automatic_attempted':15,'automatic_sufficient':7,'outcomes':[],
        'usage':{'collection_requests':400,'search_requests':18,'elapsed_seconds':461.34,
                 'by_agent':{'individual':{'requests':9,'input_tokens':35000,'output_tokens':8000},
                             'collective':{'requests':2,'input_tokens':33000,'output_tokens':5800}}},
        'discovery_summary':{'scanned_videos':38,'top_level_pages':240,'extra_reply_requests':152},
        'coverage':[{'examined':1000,'reported_video_comment_count':2000}]}


def test_recommendation_scales_with_objectives_not_naively_per_account():
    small=recommend(cfg(automatic_target=5,maximum_candidates=10))
    large=recommend(cfg(automatic_target=10,maximum_candidates=15),manual_count=5)
    assert small.collection_limit<large.collection_limit<3*small.collection_limit
    assert large.search_limit>=small.search_limit
    assert large.analysis_reserve>=44 and large.analysis_time_reserve>0
    assert large.context_chars>=240000 and large.max_output_tokens>=12000
    assert large.configuration_trace['planned_followup_videos']>small.configuration_trace['planned_followup_videos']
    assert large.maximum_candidates==15
    assert recommend(cfg(),profile='Thorough').collection_limit>small.collection_limit>recommend(cfg(),profile='Quick').collection_limit


def test_calibrates_same_channel_only_and_marks_censored_runs():
    obs=observation_from_json(json.dumps(history_report()).encode())
    base=cfg(automatic_target=10,maximum_candidates=15)
    s=recommend(base,manual_count=5,history=[obs],channel_id='UCfictionchannel',model='fixture-model')
    assert s.collection_limit==625 and s.search_limit==24
    assert s.configuration_trace['comparable_reports']==s.configuration_trace['budget_limited_reports']==1
    assert s.configuration_trace['estimated_collection_requests_per_video']==10.53
    assert s.configuration_trace['historical_split_reply_yield_reports']==0
    assert recommend(base,history=[obs],channel_id='UCdifferent').configuration_trace['comparable_reports']==0
    assert recommend(base.model_copy(update={'search_scope':'all channels'}),history=[obs],channel_id=obs.channel_id).configuration_trace['comparable_reports']==0
    assert recommend(base,history=[obs],channel_id=obs.channel_id,overrides={'followup_pages':100}).configuration_trace['comparable_reports']==0


def test_manual_overrides_preserved_and_auto_dependents_recalculate():
    base=cfg(automatic_target=10,maximum_candidates=15)
    normal=recommend(base,manual_count=5)
    low=recommend(base,manual_count=5,overrides={'collection_limit':200,'followup_pages':4,'model_requests':20,'timeout_seconds':120,'output_tokens':6000})
    assert low.collection_limit==200 and low.followup_pages==4 and low.model_requests==20
    assert low.scan_batch_pages<=4 and low.analysis_reserve<20 and low.analysis_time_reserve<120
    assert low.max_output_tokens<=6000 and low.analysis_output_reserve<6000
    assert low.configuration_trace['origins']['collection_limit']=='manual override'
    assert low.configuration_trace['recommended']['collection_limit']!=200
    assert any('collection' in x.lower() for x in configuration_notes(low))
    high=recommend(base,manual_count=5,overrides={'collection_limit':1000})
    assert high.max_videos>=normal.max_videos and high.search_limit>=normal.search_limit
    assert high.collection_limit==1000
    with pytest.raises(ValueError): recommend(base,overrides={'collection_limit':2001})
    with pytest.raises(ValueError): recommend(base,overrides={'followup_pages':0})
    with pytest.raises(ValueError): recommend(base,overrides={'model_requests':3,'analysis_reserve':4})


def test_hard_limits_hold_even_for_model_copy_and_extreme_objectives():
    with pytest.raises(ValueError): Resources(cfg().model_copy(update={'collection_limit':99999}))
    s=recommend(cfg(automatic_target=30,maximum_candidates=100,desired_additional_comments=100,desired_additional_videos=20),profile='Thorough',manual_count=100)
    for key,value in HARD_LIMITS.as_dict().items(): assert getattr(s,key)<=value
    assert s.configuration_trace['capped'] and s.maximum_candidates==100


def test_history_reads_only_finished_live_scanner_runs(tmp_path):
    report=history_report()
    for name,status,r in [('old','finished',report),('duplicate','finished',report),('partial','running',report),
                          ('demo','finished',{**report,'source':'synthetic'}),('bad','finished',{'schema_version':4})]:
        j=Journal(tmp_path/name/'investigation.sqlite3');j.set('status',status);j.set('report',r)
    rows=recent_observations(tmp_path)
    assert len(rows)==1 and rows[0].collection==400
    assert Observation.from_report({**report,'stop_reason':'Cancelled'}) is None
    with pytest.raises(ValueError): observation_from_json(b'[]')
    with pytest.raises(ValueError): observation_from_json(b'bad json')


def test_historical_reply_yield_can_change_soft_starting_share():
    obs=Observation.from_report(history_report())
    rich=replace(obs,top_pages=100,top_page_matches=1,reply_pages=10,extra_reply_matches=6,split_yield_known=True)
    poor=replace(obs,top_pages=100,top_page_matches=20,reply_pages=10,extra_reply_matches=0,split_yield_known=True)
    assert recommend(cfg(),history=[rich],channel_id=obs.channel_id).reply_budget_share==.4
    assert recommend(cfg(),history=[poor],channel_id=obs.channel_id).reply_budget_share==.25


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
    async def slow_pass(wave):
        e.store.add(source.bundles['demo-celebrity'])
        await asyncio.sleep(.2)
        raise AssertionError('Discovery should have timed out')
    monkeypatch.setattr(e.shared,'run',slow_pass)
    report=await e.execute(source.original)
    assert report['outcomes'][0]['analysis_status']=='complete'
    assert report['usage']['discovery_stop']=='Analysis time reserve reached'
    assert 'Analysis time reserve reached' in report['limiting_resources']
    assert report['usage']['phase']=='finished'


@pytest.mark.asyncio
async def test_reply_soft_budget_defers_without_losing_cursor_then_releases():
    s=cfg(collection_limit=40,adaptive_reply_allocation=True,reply_budget_share=.05)
    r=Resources(s)
    r.reserve_api(False,'comments');r.reserve_api(False,'comments')
    r.allocate_replies(0,0,0,0,True)
    assert not r.allow_extra_replies()
    latest={}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        yt=YouTube(JsonClient(http,r,'fake-key'))
        def update(b,c):latest.update(bundle=b,coverage=c)
        c=await yt.scan(VIDEO,{TARGET_KEY},20,5,4,update)
        assert c['reply_pages']==0 and c['reply_continuable'] and c['top_level_pages']==4
        r.allocate_replies(10,0,5,4,False)
        assert r.allow_extra_replies()
        c=await yt.scan(VIDEO,{TARGET_KEY},20,5,1,update)
        assert c['reply_pages']==1 and c['extra_reply_matches']==1
        assert c['top_level_matches']==1 and c['embedded_reply_matches']==0
        assert c['matching_comments']==2


def test_reply_allocation_responds_to_measured_yield_and_transfers_unused():
    r=Resources(cfg(collection_limit=100,adaptive_reply_allocation=True))
    r.allocate_replies(20,1,10,5,True)
    assert r.reply_soft_limit==40
    r.allocate_replies(20,8,10,0,True)
    assert r.reply_soft_limit==25
    r.by_endpoint['comments']=25
    assert not r.allow_extra_replies()
    r.allocate_replies(20,8,10,0,False)
    assert r.allow_extra_replies()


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
async def test_collective_summary_only_repair_is_bounded_and_disclosed():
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
    assert backend.calls==3 and report['collective_status']=='summary only after repair'
    assert report['collective']['findings']==[] and not report['errors']


def test_streamlit_adaptive_controls_when_available():
    pytest.importorskip('streamlit')
    from streamlit.testing.v1 import AppTest
    from pathlib import Path
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py'),default_timeout=15).run()
    assert not app.exception
    next(b for b in app.button if b.label=='Preview discussion').click().run()
    assert not app.exception
    def collection():return next(m for m in app.metric if m.label=='Collection requests').value
    old=collection()
    app.number_input(key='aia4_target').set_value(10).run()
    assert not app.exception and collection()!=old
    app.checkbox(key='aia4_override_collection_limit').set_value(True).run()
    app.number_input(key='aia4_value_collection_limit').set_value(300).run()
    assert not app.exception and collection()=='300'
    app.number_input(key='aia4_target').set_value(12).run()
    assert not app.exception and collection()=='300'


def test_daily_safeguard_atomic_under_concurrent_reservations(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    quota=DailyQuota(tmp_path/'atomic.sqlite3',collection_limit=7)
    def attempt(_):
        try: quota.reserve(False);return True
        except BudgetExceeded:return False
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert sum(pool.map(attempt,range(24)))==7
    assert quota.snapshot()['used']['collection']==7


def test_derived_calculation_carries_historical_origin_and_advisory_candidate_ceiling():
    obs=Observation.from_report(history_report())
    s=recommend(cfg(automatic_target=10,maximum_candidates=15),manual_count=5,history=[obs],channel_id=obs.channel_id)
    assert s.configuration_trace['candidate_ceiling_at_observed_rate']==22
    assert s.maximum_candidates==15
    assert 'historical calibration' in s.configuration_trace['origins']['collection_limit']
    assert s.configuration_trace['origins']['context_chars']=='application default'


@pytest.mark.asyncio
async def test_adaptive_scheduler_and_budget_stop_with_mock_provider():
    from test_v31 import scenario_handler, initial, ORIGINAL, AUTO, MANUAL, Planner
    s=cfg(automatic_target=1,maximum_candidates=1,selected_accounts=('youtube:'+MANUAL,),
          adaptive_reply_allocation=True,followup_pages=3,scan_batch_pages=1,followup_reply_requests=0,
          desired_additional_comments=1,desired_additional_videos=1,search_limit=2,collection_limit=40,
          videos_per_candidate=1,candidate_collection_requests=5,discovery_rounds=1)
    async with httpx.AsyncClient(transport=httpx.MockTransport(scenario_handler)) as http:
        r=Resources(s);e=Investigation(s,YouTube(JsonClient(http,r,'fictional-key')),Planner(),r)
        report=await e.execute(ORIGINAL,initial())
        assert not report['errors'],report['errors']
        assert report['automatic_sufficient']==1
        assert report['discovery_summary']['top_level_matches']==2
        assert report['usage']['reply_allocation']['soft_request_target']>0
        assert report['usage']['collection_requests']<=s.collection_limit
        assert report['collective'] is not None
    s=cfg(automatic_target=1,maximum_candidates=1,collection_limit=2,adaptive_reply_allocation=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(scenario_handler)) as http:
        r=Resources(s);e=Investigation(s,YouTube(JsonClient(http,r,'fictional-key')),Planner(),r)
        report=await e.execute(ORIGINAL,initial())
        assert report['usage']['collection_requests']==2
        assert report['usage']['discovery_stop']=='Collection request allowance reached'
        assert report['stop_reason']=='Discovery allowance reached'


def test_collective_prompt_matches_signal_specific_validator_and_summary_repair():
    from aia.agents.prompts import COLLECTIVE, DISCOVERY
    for instruction in ('discussion_key','at least two distinct discussions','observed direct interaction','SUMMARY ONLY','empty findings list'):
        assert instruction in COLLECTIVE
    assert 'reply allocation' in DISCOVERY


def test_history_rejects_corrupt_operational_aggregates():
    report=history_report()
    report['usage']['elapsed_seconds']=1e300
    assert Observation.from_report(report) is None
