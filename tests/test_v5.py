"""Strategy-driven regressions, with mock API transport and scripted specialists.
No real platform, model, or research requests are made by these tests.
"""
import asyncio
import httpx
import pytest
from aia.agents.engine import Baseline
from aia.config import Settings
from aia.errors import ConfigurationError, EvidenceError
from aia.models import Citation
from aia.orchestrator import Investigation
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.resources import Resources
from aia.scan_benchmark import comment, OTHER
from aia.selection import candidates
from aia.strategy import EvidenceReview, ManagerDecision, validate_review
from test_v31 import initial, ORIGINAL, VIDEOS, CHANNEL, MANUAL, AUTO, REPLACEMENT, cfg

LATER='later000001'
SOURCE='https://example.com/research/fictional'


def settings(**kw):
    return cfg(**{'video_url':'https://www.youtube.com/watch?v='+ORIGINAL,
                  'instructions':'Examine preceding channel uploads for recurring participation.',
                  'automatic_target':1,'maximum_candidates':2,'selected_accounts':('youtube:'+MANUAL,),
                  'followup_pages':10,'scan_batch_pages':2,'followup_reply_requests':100,
                  'collection_limit':200,**kw})


class UploadPlan(Baseline):
    async def strategy(self,e):
        return (await super().strategy(e)).model_copy(update={
            'scope':'original_prior','methods':['uploads'],'initial_method':'uploads',
            'initial_upload_count':3,'queries':[],'full_coverage':True,
            'review_interval_videos':1,'included_coverage_target':3})


def transport_for(calls):
    def transport(req):
        ep=req.url.path.split('/')[-1]; p=req.url.params
        calls.append((ep,dict(p)))
        if ep=='channels':
            return httpx.Response(200,json={'items':[{'contentDetails':{'relatedPlaylists':{'uploads':'UUfiction'}}}]})
        if ep=='playlistItems':
            ids=VIDEOS[1:] if p.get('pageToken') else (LATER,ORIGINAL,VIDEOS[0])
            payload={'items':[{'contentDetails':{'videoId':v}} for v in ids]}
            if not p.get('pageToken'):payload['nextPageToken']='next'
            return httpx.Response(200,json=payload)
        if ep=='videos':
            dates={LATER:'2026-02-01T00:00:00Z',ORIGINAL:'2026-01-01T00:00:00Z',**{v:f'2025-12-{30-i:02d}T00:00:00Z' for i,v in enumerate(VIDEOS)}}
            return httpx.Response(200,json={'items':[{'id':v,'snippet':{'title':v,'channelId':CHANNEL,'publishedAt':dates[v],'thumbnails':{'high':{'url':'https://i.ytimg.com/vi/'+v+'/hqdefault.jpg'}}},'statistics':{'commentCount':'3','likeCount':'9'}} for v in p['id'].split(',')]})
        if ep=='commentThreads':
            v=p['videoId']
            return httpx.Response(200,json={'items':[{'snippet':{'topLevelComment':comment(v+'parent',MANUAL),'totalReplyCount':1}},{'snippet':{'topLevelComment':comment(v+'auto',AUTO),'totalReplyCount':0}}]})
        if ep=='comments':
            return httpx.Response(200,json={'items':[comment(p['parentId']+'hidden',REPLACEMENT,'Fictional qualifying claim')]})
        raise AssertionError('Unexpected operation '+ep)
    return transport


async def run_uploads(backend,s=None):
    s=s or settings(); r=Resources(s); calls=[]
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport_for(calls))) as http:
        yt=YouTube(JsonClient(http,r,'fictional-key'))
        e=Investigation(s,yt,backend,r)
        report=await e.execute(ORIGINAL,preview=initial())
        return report,calls


def test_preceding_upload_window_no_search_complete_replies():
    report,calls=asyncio.run(run_uploads(UploadPlan()))
    assert not report['errors'],report['errors']
    assert report['required_video_ids']==list(VIDEOS)
    assert report['required_coverage_complete']
    assert [p['videoId'] for ep,p in calls if ep=='commentThreads']==list(VIDEOS)
    assert [p['parentId'] for ep,p in calls if ep=='comments']==[v+'parent' for v in VIDEOS]
    assert report['usage']['search_requests']==0
    assert len([1 for ep,p in calls if ep=='playlistItems'])==2
    assert report['agent_selected_target_met']==1
    assert report['automatic_attempted']==1
    assert all(o['final_additional_comments']==3 for o in report['outcomes'])


class QualifyingPlan(UploadPlan):
    async def strategy(self,e):
        return (await super().strategy(e)).model_copy(update={'specialists':['factual'],'qualifying_specialists':['factual'],'target_mode':'qualifying_findings','review_batch_comments':1,'final_individual':False})

    async def review(self,e,account,role,records,previous,final=False,repair=None):
        qualifies=account.native_id==REPLACEMENT and any('qualifying claim' in r.comment.text for r in records)
        has_followup=any(r.comment.discussion_key!=e.original.discussion.key for r in records)
        rows=[r for r in records if 'qualifying claim' in r.comment.text] if qualifies else list(records)
        return EvidenceReview(status='sufficient' if has_followup else 'needs_more',qualifying='yes' if qualifies else ('no' if has_followup else 'undetermined'),
            summary='Scripted fixture determination, not actual fact checking.',citations=[Citation(evidence_id=r.evidence_id,quote=r.comment.text) for r in rows],source_urls=[SOURCE] if qualifies else [],gaps=[]),{r.evidence_id for r in records},{SOURCE} if qualifies else set()


def test_qualifying_replacement_preserves_negative_and_included_accounts():
    report,calls=asyncio.run(run_uploads(QualifyingPlan()))
    assert not report['errors'],report['errors']
    assert report['required_coverage_complete']
    assert report['automatic_attempted']==2 and report['replacements']==1
    assert report['automatic_sufficient']==2 and report['agent_selected_target_met']==1
    outcomes={o['key']:o for o in report['outcomes']}
    assert outcomes['youtube:'+AUTO]['qualifying']=='no'
    assert outcomes['youtube:'+MANUAL]['origin']=='user' and outcomes['youtube:'+MANUAL]['qualifying']=='no'
    assert outcomes['youtube:'+REPLACEMENT]['qualifying']=='yes'
    assert outcomes['youtube:'+REPLACEMENT]['final_additional_comments']==3
    assert len([1 for ep,p in calls if ep=='commentThreads'])==3


def test_full_reply_queue_retains_all_parents():
    async def check():
        r=Resources(settings()); calls=[]
        def transport(req):
            ep=req.url.path.split('/')[-1]
            if ep=='videos':return httpx.Response(200,json={'items':[{'id':VIDEOS[0],'snippet':{'title':'fiction'}}]})
            if ep=='commentThreads':return httpx.Response(200,json={'items':[{'snippet':{'topLevelComment':comment(f'p{i}'),'totalReplyCount':1}} for i in range(40)]})
            if ep=='comments':
                p=req.url.params['parentId'];calls.append(p)
                return httpx.Response(200,json={'items':[comment(p+'reply',AUTO if p=='p39' else OTHER)]})
            raise AssertionError(ep)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key')); latest={}
            while True:
                c=await yt.scan(VIDEOS[0],{'youtube:'+AUTO},10,100,2,lambda b,c:latest.update(bundle=b,coverage=c),full_replies=True)
                if not c['can_continue']:break
            assert c['complete'] and c['reply_pages']==40 and len(set(calls))==40
            assert c['examined']==80
            assert {x.native_id for x in latest['bundle'].comments if x.account_key=='youtube:'+AUTO}=={'p39reply'}
    asyncio.run(check())


class WrongManager(UploadPlan):
    async def manage(self,e,state):
        return ManagerDecision(action='search',query='Forbidden extra search',video_ids=[],upload_count=0,candidate_keys=[],rationale='Scripted invalid action')


def test_manager_cannot_override_approved_method():
    report,calls=asyncio.run(run_uploads(WrongManager()))
    assert not any(ep=='search' for ep,p in calls)
    assert report['required_coverage_complete']
    assert [p['videoId'] for ep,p in calls if ep=='commentThreads']==list(VIDEOS)


def test_exclusions_and_conflicting_comment_selection():
    s=settings(excluded_comments=('original1',),excluded_accounts=('youtube:'+REPLACEMENT,))
    m,a=candidates(initial(),s)
    assert [x.native_id for x in m]==[MANUAL] and not a
    with pytest.raises(ConfigurationError,match='conflict'):
        candidates(initial(),settings(selected_comments=('original1',),excluded_accounts=('youtube:'+AUTO,)))


def test_config_independent_and_required_objective():
    a=Settings(video_url='demo',instructions='One objective')
    b=Settings(video_url='demo',instructions='Another objective',automatic_target=30,maximum_candidates=40,included_effort='maximum')
    for name in ('collection_limit','search_limit','model_requests','context_chars','input_tokens','output_tokens','timeout_seconds'):
        assert getattr(a,name)==getattr(b,name)
    assert not any('calibration' in name or 'per_candidate' in name for name in a.model_dump())
    report,calls=asyncio.run(run_uploads(UploadPlan(),settings(instructions='')))
    assert 'required' in report['stop_reason'] and not calls


def test_budget_limited_window_is_not_reported_complete():
    report,calls=asyncio.run(run_uploads(UploadPlan(),settings(collection_limit=6)))
    assert report['usage']['collection_requests']==6
    assert report['required_video_ids']==list(VIDEOS)
    assert not report['required_coverage_complete']
    assert report['usage']['search_requests']==0


def test_factual_positive_requires_retrieved_source():
    async def check():
        s=settings();r=Resources(s)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport_for([]))) as http:
            e=Investigation(s,YouTube(JsonClient(http,r,'fictional-key')),Baseline(),r)
            e.original=e.store.add(initial())
            row=e.store.records(accounts={'youtube:'+AUTO})[0]
            result=EvidenceReview(status='sufficient',qualifying='yes',summary='fictional',citations=[Citation(evidence_id=row.evidence_id,quote=row.comment.text)],source_urls=[SOURCE],gaps=[])
            with pytest.raises(EvidenceError,match='research tool'):
                validate_review(result,e,'youtube:'+AUTO,{row.evidence_id},'factual',set())
            validate_review(result,e,'youtube:'+AUTO,{row.evidence_id},'factual',{SOURCE})
    asyncio.run(check())


def test_search_pagination_same_scope_and_cache():
    async def check():
        r=Resources(settings()); calls=[]
        def transport(req):
            p=req.url.params;calls.append(dict(p))
            assert p['channelId']==CHANNEL and p['publishedBefore']=='2026-01-01T00:00:00Z'
            data={'items':[{'id':{'videoId':VIDEOS[1] if p.get('pageToken') else VIDEOS[0]},'snippet':{'title':'fixture','channelId':CHANNEL}}]}
            if not p.get('pageToken'):data['nextPageToken']='next'
            return httpx.Response(200,json=data)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            args={'channel_id':CHANNEL,'published_before':'2026-01-01T00:00:00Z'}
            a,t=await yt.search_page('Topic',50,**args); b,t2=await yt.search_page('Topic',50,page_token=t,**args)
            assert a[0]['id']==VIDEOS[0] and b[0]['id']==VIDEOS[1] and t2 is None
            assert (await yt.search_page('Topic',50,**args))[0]==a
            assert r.search_requests==len(calls)==2 and r.collection_requests==0
    asyncio.run(check())


def test_original_only_strategy_no_collection_or_final_synthesis():
    class Original(QualifyingPlan):
        async def strategy(self,e):
            return (await super().strategy(e)).model_copy(update={'methods':['original_only'],'initial_method':'original_only','initial_upload_count':0,'scope':'original_channel','included_coverage_target':0,'full_coverage':False,'final_individual':False,'final_collective':False,'minimum_additional_comments':0,'minimum_additional_videos':0})
        async def review(self,e,account,role,records,previous,final=False,repair=None):
            row=records[0];yes=account.native_id==REPLACEMENT
            return EvidenceReview(status='sufficient',qualifying='yes' if yes else 'no',summary='Scripted original discussion review',citations=[Citation(evidence_id=row.evidence_id,quote=row.comment.text)],source_urls=[SOURCE] if yes else [],gaps=[]),{r.evidence_id for r in records},{SOURCE} if yes else set()
    report,calls=asyncio.run(run_uploads(Original()))
    assert not report['errors'] and not calls
    assert report['agent_selected_target_met']==1 and report['replacements']==1
    assert all(o['analysis_status']=='complete' and o['assessment'] is None for o in report['outcomes'])


def test_streamlit_objective_and_independent_settings(monkeypatch,tmp_path):
    pytest.importorskip('streamlit')
    from streamlit.testing.v1 import AppTest
    from aia import ui
    from pathlib import Path
    async def fake_preview(s,*a,**k):return initial(),Resources(s).snapshot()
    monkeypatch.setattr(ui,'preview',fake_preview)
    monkeypatch.chdir(tmp_path)
    app=Path(__file__).resolve().parents[1]/'app.py'
    at=AppTest.from_file(str(app)).run()
    assert not at.exception
    assert not any('demo' in x.label.lower() for x in at.checkbox)
    next(x for x in at.text_input if x.label=='YouTube video URL').set_value('https://www.youtube.com/watch?v='+ORIGINAL).run()
    next(x for x in at.button if x.label=='Load video').click().run()
    assert not at.exception
    assert next(x for x in at.button if x.label=='Plan investigation').disabled
    assert next(x for x in at.number_input if x.label=='Initial target').value==10
    assert next(x for x in at.number_input if x.label=='Maximum accounts').value==100
    next(x for x in at.checkbox if x.label=='Customize investigation objectives').check().run()
    assert not at.exception
    assert next(x for x in at.number_input if x.label=='Qualified reserve candidates').value==5
    assert next(x for x in at.number_input if x.label=='Initial discussion coverage').value==50
    assert next(x for x in at.number_input if x.label=='Expansion increment').value==25
    assert next(x for x in at.number_input if x.label=='Maximum discussion coverage').value==300
    next(x for x in at.checkbox if x.label=='Set numerical evidence floors (if applicable)').check().run()
    assert not at.exception
    assert next(x for x in at.number_input if x.label=='Minimum additional comments per account').value==50
    assert next(x for x in at.number_input if x.label=='Minimum additional videos per account').value==20
    next(x for x in at.text_area if x.label=='What do you want to find out?').set_value('Examine prior discussions').run()
    assert not next(x for x in at.button if x.label=='Plan investigation').disabled
    old=next(x for x in at.number_input if x.label=='YouTube collection requests').value
    next(x for x in at.number_input if x.label=='Initial target').set_value(1).run()
    assert next(x for x in at.number_input if x.label=='YouTube collection requests').value==old
