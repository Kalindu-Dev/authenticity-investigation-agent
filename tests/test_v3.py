"""Regressions motivated by the first live report. All providers are mocked."""
import asyncio
import httpx
import pytest
from aia.agents.engine import Baseline, Plan
from aia.config import Settings
from aia.discovery import query_key
from aia.errors import CollectionError, BudgetExceeded
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.resources import Resources
from aia.state import EvidenceStore
from aia.models import Confidence, ReviewLevel
from aia.validation import validate_account
from test_v2 import comment


def cfg(**kw): return Settings(video_url='demo',**kw)


def thread(i): return {'snippet':{'topLevelComment':comment(i),'totalReplyCount':0}}


def test_progressive_samples_resume_and_merge():
    calls=[]
    def handler(req):
        endpoint=req.url.path.split('/')[-1]
        calls.append((endpoint,req.url.params.get('pageToken')))
        if endpoint=='videos': return httpx.Response(200,json={'items':[{'id':'abcdefghijk','snippet':{'title':'Test'}}]})
        if req.url.params.get('pageToken')=='next': return httpx.Response(200,json={'items':[thread('c'),thread('d')]})
        return httpx.Response(200,json={'items':[thread('a'),thread('b')],'nextPageToken':'next'})
    async def check():
        settings=cfg(); r=Resources(settings); store=EvidenceStore(settings)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yt=YouTube(JsonClient(http,r,'fake'))
            b=await yt.sample('abcdefghijk',2,0); store.add(b)
            assert not b.complete and len(b.comments)==2
            b=await yt.sample('abcdefghijk',4,0); store.add(b)
            assert b.complete and len(store.records())==4
            assert [c.native_id for c in b.comments]==['a','b','c','d']
            assert r.collection_requests==3
        assert calls==[('videos',None),('commentThreads',None),('commentThreads','next')]
    asyncio.run(check())


def test_batch_metadata_and_structured_scope():
    calls=[]
    def handler(req):
        endpoint=req.url.path.split('/')[-1]; calls.append(endpoint)
        if endpoint=='search':
            assert req.url.params['channelId']=='UCtest'
            assert req.url.params['publishedBefore']=='2026-01-01T00:00:00Z'
            return httpx.Response(200,json={'items':[{'id':{'videoId':v},'snippet':{'title':'Test','channelId':c}} for v,c in [('abcdefghijk','UCtest'),('12345678901','UCother')]]})
        if endpoint=='videos':
            assert req.url.params['id']=='abcdefghijk,12345678901'
            return httpx.Response(200,json={'items':[{'id':i,'snippet':{'title':'Test','channelId':'UCtest'}} for i in req.url.params['id'].split(',')]})
        return httpx.Response(200,json={'items':[thread('a')]})
    async def check():
        r=Resources(cfg())
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yt=YouTube(JsonClient(http,r,'fake'))
            rows=await yt.search('topic',5,channel_id='UCtest',published_before='2026-01-01T00:00:00Z')
            assert [v['id'] for v in rows]==['abcdefghijk']
            await yt.prefetch(['abcdefghijk','12345678901'])
            await yt.sample('abcdefghijk',10,0); await yt.sample('12345678901',10,0)
            assert r.by_endpoint=={'search':1,'videos':1,'commentThreads':2}
            assert r.cache_hits['metadata']==2
    asyncio.run(check())


def test_api_error_reason_not_raw_message():
    async def check():
        r=Resources(cfg(retries=0))
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(400,json={'error':{'message':'secret','errors':[{'reason':'invalidParameter'}]}}))) as http:
            with pytest.raises(CollectionError,match='invalidParameter') as exc:
                await JsonClient(http,r,'secret').get('videos',{})
            assert 'secret' not in str(exc.value) and r.collection_requests==1
    asyncio.run(check())


def test_shared_queries_and_manual_auto_in_same_wave():
    class Counting(Demo):
        def __init__(self): super().__init__(); self.searches=[]; self.samples=[]
        async def search(self,q,limit): self.searches.append(q); return await super().search(q,limit)
        async def sample(self,vid,limit,reply_requests):
            self.samples.append(vid); return await super().sample(vid,limit,reply_requests)
    class Planner(Baseline):
        async def plan(self,e): return Plan(topics=['topic'],queries=['one two','two one','different'])
    settings=cfg(automatic_target=3,maximum_candidates=4,selected_accounts=('demo-a',))
    source=Counting(); e=Investigation(settings,source,Planner(),Resources(settings))
    report=asyncio.run(e.execute(source.original))
    assert len(source.searches)==len({query_key(q) for q in source.searches})
    assert len(source.samples)==len(set(source.samples))
    assert report['outcomes'][0]['origin']=='user' and report['automatic_sufficient']==3
    assert report['outcomes'][0]['discovery']==report['outcomes'][1]['discovery']
    assert report['collective'] and not report['errors']


def test_search_permutation_dedup_preserves_operators():
    assert query_key('Collagen skin')==query_key('skin COLLAGEN')
    assert query_key('skin -collagen')!=query_key('skin collagen')
    assert query_key('"skin collagen"')!=query_key('"collagen skin"')


def test_repair_path_runs_once_and_preserves_validation():
    # A scripted backend exercises orchestration without real API calls.
    class FakeLive(Demo):
        async def search(self,q,limit,**kwargs): return await super().search(q,limit)
    class Repair(Baseline):
        def __init__(self):self.repairs=0
        async def individual(self,e,account,repair=None):
            out,visible=await super().individual(e,account)
            if repair:
                self.repairs+=1
                return out.model_copy(update={'review_level':ReviewLevel.INSUFFICIENT,'confidence':Confidence.LOW}),visible
            return out.model_copy(update={'review_level':ReviewLevel.INSUFFICIENT,'confidence':Confidence.HIGH}),visible
    s=cfg(automatic_target=1,maximum_candidates=1,search_scope='all channels')
    backend=Repair(); report=asyncio.run(Investigation(s,FakeLive(),backend,Resources(s)).execute('demo-original'))
    assert backend.repairs==1
    assert report['outcomes'][0]['analysis_status']=='complete'


def test_zero_search_budget_is_not_an_absence_claim():
    s=cfg(search_limit=0,automatic_target=2,maximum_candidates=4)
    report=asyncio.run(Investigation(s,Demo(),Baseline(),Resources(s)).execute('demo-original'))
    assert report['automatic_attempted']==2 and report['replacements']==0
    assert all(o['status']=='budget limited' for o in report['outcomes'])


def test_full_page_reused_without_trimming_top_level_comments():
    def handler(req):
        endpoint=req.url.path.split('/')[-1]
        if endpoint=='videos': return httpx.Response(200,json={'items':[{'id':'abcdefghijk','snippet':{'title':'Test'}}]})
        assert req.url.params['maxResults']=='100'
        if req.url.params.get('pageToken')=='next': return httpx.Response(200,json={'items':[thread(f'c{i}') for i in range(100,150)]})
        return httpx.Response(200,json={'items':[thread(f'c{i}') for i in range(100)],'nextPageToken':'next'})
    async def check():
        r=Resources(cfg())
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yt=YouTube(JsonClient(http,r,'fake'))
            first=await yt.sample('abcdefghijk',80,3)
            assert len(first.comments)==80 and r.collection_requests==2
            second=await yt.sample('abcdefghijk',100,3)
            assert len(second.comments)==100 and r.collection_requests==2
            final=await yt.sample('abcdefghijk',150,3)
            assert len(final.comments)==150 and final.complete and r.collection_requests==3
            assert set(c.native_id for c in first.comments)<=set(c.native_id for c in final.comments)
    asyncio.run(check())


def test_fixture_benchmark_has_known_ground_truth():
    from aia.benchmark import fixture_benchmark
    result=fixture_benchmark()
    assert result['fixture_recall']==1.0 and result['fixture_precision']==1.0
    assert result['completed_individual']==5 and result['collective_completed']
    assert result['logical_video_inspections']<=4


def test_provider_quota_blocked_separately_from_collection():
    async def check():
        r=Resources(cfg(retries=0))
        def handler(req):
            if req.url.path.endswith('/search'):
                return httpx.Response(403,json={'error':{'errors':[{'reason':'quotaExceeded'}]}})
            return httpx.Response(200,json={})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yt=JsonClient(http,r,'fake')
            with pytest.raises(BudgetExceeded,match='quotaExceeded'): await yt.get('search',{})
            with pytest.raises(BudgetExceeded,match='provider quota'): await yt.get('search',{})
            await yt.get('videos',{})
            assert r.search_requests==1 and r.collection_requests==1 and r.provider_search_blocked
    asyncio.run(check())
