"""Objective-based completion regressions. No live API or model calls."""
import asyncio
import httpx
import pytest
from aia.agents.engine import Baseline
from aia.completion import PROFILES, build_contract, CompletionContract
from aia.config import Settings
from aia.errors import ConfigurationError
from aia.jobs import Worker
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.resources import Resources
from aia.strategy import ManagerDecision
from test_v5 import (UploadPlan, QualifyingPlan, settings, run_uploads, transport_for,
                     ORIGINAL, VIDEOS, initial)


def test_profiles_are_objective_defaults_not_resource_calibration():
    fields=('collection_limit','search_limit','model_requests','input_tokens','output_tokens',
            'timeout_seconds','analysis_reserve','context_chars','max_output_tokens')
    configs=[Settings(video_url='demo',depth_profile=p) for p in PROFILES]
    assert [PROFILES[s.depth_profile]['discussion_target'] for s in configs]==[15,50,100]
    assert all(tuple(getattr(s,k) for k in fields)==tuple(getattr(configs[0],k) for k in fields) for s in configs)
    assert all(s.discussion_target is None for s in configs)


def test_coverage_completion_not_resource_exhaustion():
    r,calls=asyncio.run(run_uploads(UploadPlan()))
    assert r['completion_reason']=='coverage_completed'
    assert r['final_objectives_achieved'] and r['finalization_status']=='complete'
    assert r['completion_progress']['coverage_objective_met']
    assert r['completion_progress']['complete_video_ids']==list(VIDEOS)
    assert r['usage']['collection_requests']<r['settings']['collection_limit']
    assert r['tuning_metrics']['collection_requests_per_scanned_video']==round(r['usage']['collection_requests']/3,6)
    for k in ('collection_requests','search_requests','model_requests','input_tokens','output_tokens'):
        assert sum(p[k] for p in r['usage']['usage_by_phase'].values())==r['usage'][k]
    assert sum(x['resource_delta']['collection_requests'] for x in r['progress_log'])==r['usage']['collection_requests']


def test_full_coverage_continues_despite_early_findings():
    class Early(UploadPlan):
        async def strategy(self,e):
            return (await super().strategy(e)).model_copy(update={'review_batch_comments':1})
    r,_=asyncio.run(run_uploads(Early()))
    assert r['completion_reason']=='coverage_completed'
    assert all(not x['resource_delta']['model_requests'] and not x['coverage']['account_objectives_met'] for x in r['progress_log'])
    assert r['required_coverage_complete']


def test_evidence_or_coverage_stops_early():
    class Early(UploadPlan):
        async def strategy(self,e):
            return (await super().strategy(e)).model_copy(update={'completion_mode':'evidence_or_coverage','review_batch_comments':1,'full_coverage':False,'reserve_candidates':0})
    r,calls=asyncio.run(run_uploads(Early()))
    assert not r['errors'],r['errors']
    assert r['completion_reason']=='objectives_achieved'
    assert r['completion_progress']['account_objectives_met']
    assert not r['completion_progress']['coverage_boundary_reached']
    assert sum(ep=='commentThreads' for ep,_ in calls)==1


def test_unmet_qualifying_target_does_not_force_resource_exhaustion():
    r,_=asyncio.run(run_uploads(QualifyingPlan()))
    assert r['completion_reason']=='coverage_completed'
    assert r['completion_progress']['coverage_objective_met']
    assert not r['completion_progress']['included_objective_met']
    assert not r['final_objectives_achieved']
    assert r['usage']['collection_requests']<r['settings']['collection_limit']
    assert r['finalization_status']=='complete'


def test_numeric_evidence_floor_independent_of_specialist_sufficiency():
    r,_=asyncio.run(run_uploads(UploadPlan(),settings(minimum_additional_comments=10)))
    assert r['completion_reason']=='coverage_completed'
    assert r['automatic_sufficient']==0 and r['automatic_attempted']==0
    assert r['agent_selected_target_met']==0
    assert all(not o['evidence_floor_met'] for o in r['outcomes'])


def test_resource_interrupt_is_not_objective_completion():
    r,_=asyncio.run(run_uploads(UploadPlan(),settings(collection_limit=6)))
    assert r['completion_reason']=='resource_limited'
    assert not r['completion_progress']['coverage_objective_met']
    assert r['tuning_metrics']['resource_utilization']['collection_requests']['fraction']==1


def test_manager_cannot_finish_before_coverage():
    class Premature(UploadPlan):
        async def manage(self,e,state):
            return ManagerDecision(action='finish',query='',video_ids=[],upload_count=0,candidate_keys=[],rationale='Finish now')
    r,calls=asyncio.run(run_uploads(Premature()))
    assert r['completion_reason']=='coverage_completed'
    assert r['required_coverage_complete']
    assert sum(ep=='commentThreads' for ep,_ in calls)==len(VIDEOS)
    assert not any(d['action']=='finish' for d in r['strategy_decisions'])


def test_approval_overrides_objective_before_collection_and_pauses_clock():
    async def check():
        s=settings(); r=Resources(s); calls=[]
        async def approve(plan,contract):
            assert not calls and r.paused_at is not None
            elapsed=r.elapsed(); await asyncio.sleep(.03)
            assert r.elapsed()==elapsed
            return contract.model_copy(update={'discussion_target':2})
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport_for(calls))) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            e=Investigation(s,yt,UploadPlan(),r,approve_plan=approve)
            report=await e.execute(ORIGINAL,preview=initial())
        assert report['proposed_completion_contract']['discussion_target']==3
        assert report['approved_completion_contract']['discussion_target']==2
        assert report['completion_reason']=='coverage_completed'
        assert report['approval_wait_seconds']>=.02
        assert not report['usage']['clock_paused']
        assert sum(ep=='commentThreads' for ep,_ in calls)==2
        assert report['settings']['collection_limit']==s.collection_limit
    asyncio.run(check())


def test_worker_approval_and_cancellation(tmp_path):
    async def check():
        s=Settings(video_url='demo',automatic_target=1,maximum_candidates=2)
        w=Worker(s,demo=True,root=tmp_path,review_strategy=True)
        e=Investigation(s,Demo(),Baseline(),Resources(s)); e.original=e.store.add(e.source.bundles[e.source.original])
        plan=await e.backend.strategy(e); contract=build_contract(s,plan)
        task=asyncio.create_task(w.await_approval(plan,contract))
        await asyncio.sleep(.01)
        assert w.journal.get('status')=='awaiting_approval'
        with pytest.raises(ConfigurationError):w.approve({'collection_limit':1})
        with pytest.raises(ValueError):w.approve({'discussion_target':1,'maximum_coverage':1,'minimum_additional_videos':2})
        w.approve({'discussion_target':5}); approved=await task
        assert approved.discussion_target==5 and w.journal.get('status')=='running'
        task=asyncio.create_task(w.await_approval(plan,contract)); await asyncio.sleep(.01);w.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(check())


def test_finite_topical_exploration_without_matches():
    class Empty(Demo):
        async def search(self,q,limit):return []
    class Topics(Baseline):
        async def strategy(self,e):
            return (await super().strategy(e)).model_copy(update={'queries':['one','two','three','four'],'full_coverage':False,'discussion_target':5})
    s=Settings(video_url='demo',search_topics=2,search_pages_per_topic=1,automatic_target=1,maximum_candidates=1)
    report=asyncio.run(Investigation(s,Empty(),Topics(),Resources(s)).execute('demo-original'))
    assert report['completion_reason']=='coverage_exhausted'
    assert report['completion_progress']['search_topics_attempted']==2
    assert not report['final_objectives_achieved']
    assert not report['errors']
