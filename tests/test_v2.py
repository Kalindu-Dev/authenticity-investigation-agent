import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import httpx
import pytest
from aia.agents.engine import Baseline, Plan
from aia.config import Settings
from aia.errors import BudgetExceeded, CollectionError, ConfigurationError, EvidenceError
from aia.jobs import Worker, Journal
from aia.models import Citation, Finding, Signal
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.platforms.urls import video_id
from aia.reporting.writer import html_report
from aia.resources import Resources
from aia.selection import candidates
from aia.validation import validate_finding
from aia.analysis.patterns import text_similarity


def cfg(**kwargs):
    return Settings(video_url='demo',**kwargs)


def run(s,source=None,backend=None):
    e=Investigation(s,source or Demo(),backend or Baseline(),Resources(s))
    return e,asyncio.run(e.execute('demo-original'))


def test_demo_complete():
    e,r=run(cfg())
    assert r['source']=='synthetic' and not r['errors']
    assert r['automatic_sufficient']==5
    assert all(x['analysis_status']=='complete' for x in r['outcomes'])
    assert r['collective'] and r['usage']['model_requests']==0
    assert 'Investigation report' in html_report(r)


class Scripted(Baseline):
    def __init__(self,success):
        self.success=set(success)
    async def discover(self,task):
        if task.account.native_id in self.success:
            await super().discover(task)
        # Discard matches for earlier candidates by using a source that exposes only requested success.


class FilteredDemo(Demo):
    def __init__(self,success):
        super().__init__()
        self.success=set(success)
    async def sample(self,identifier,limit,reply_requests):
        b=await super().sample(identifier,limit,reply_requests)
        if identifier!=self.original:
            b=b.model_copy(update={'comments':tuple(c for c in b.comments if c.author and c.author.native_id in self.success)})
        return b


def test_replacement_and_manual_no_replacement():
    s=cfg(automatic_target=2,maximum_candidates=4,selected_accounts=('demo-a',))
    e,r=run(s,FilteredDemo({'demo-c','demo-d'}),Scripted({'demo-c','demo-d'}))
    assert [x['key'] for x in r['outcomes']]==['youtube:demo-a','youtube:demo-b','youtube:demo-c','youtube:demo-d']
    assert r['outcomes'][0]['origin']=='user' and r['outcomes'][0]['status']=='insufficient evidence'
    assert r['automatic_attempted']==3 and r['automatic_sufficient']==2 and r['replacements']==1
    assert r['outcomes'][1]['assessment'] is None


def test_candidate_ceiling():
    _,r=run(cfg(automatic_target=2,maximum_candidates=3),FilteredDemo(set()),Scripted(set()))
    assert r['automatic_attempted']==3 and r['automatic_sufficient']==0
    assert r['replacements']==1 and r['stop_reason']=='Maximum automatic candidates reached'


def test_manual_dedup():
    source=Demo(); b=source.bundles[source.original]
    s=cfg(selected_accounts=('demo-a',),selected_comments=(b.comments[0].key,))
    manual,auto=candidates(b,s)
    assert len(manual)==1 and manual[0].native_id=='demo-a'
    assert all(a.native_id!='demo-a' for a in auto)


def test_technical_failure_does_not_replace_endlessly():
    class Bad(Baseline):
        async def discover(self,task):
            raise CollectionError('Provider unavailable')
    _,r=run(cfg(automatic_target=2,maximum_candidates=5),backend=Bad())
    assert r['automatic_attempted']==1 and r['outcomes'][0]['status']=='technical failure'


def test_evidence_validation_and_html_escape():
    e,r=run(cfg())
    record=e.store.records()[0]
    bad=Finding(signal=Signal.OTHER,observation='x',interpretation='y',citations=[Citation(evidence_id=record.evidence_id,quote='fabricated')],limitations=[])
    with pytest.raises(EvidenceError): validate_finding(bad,e.store,{record.comment.account_key})
    r['original']['title']='<script>alert(1)</script>'
    assert '<script>alert(1)</script>' not in html_report(r)
    assert '&lt;script&gt;' in html_report(r)


def test_url_validation():
    for url in ['https://www.youtube.com/watch?v=abcdefghijk','https://youtu.be/abcdefghijk','https://www.youtube.com/shorts/abcdefghijk']:
        assert video_id(url)=='abcdefghijk'
    for url in ['http://youtu.be/abcdefghijk','https://youtube.com.evil.test/watch?v=abcdefghijk','https://a@youtube.com/watch?v=abcdefghijk','https://youtu.be:81/abcdefghijk','https://youtube.com/watch?v=abcdefghijk&v=12345678901']:
        with pytest.raises(ConfigurationError):video_id(url)


def test_resource_reserve_and_unknown_usage():
    r=Resources(cfg(model_requests=3,analysis_reserve=1,output_tokens=3000,max_output_tokens=1000,search_limit=1))
    r.reserve_api(True)
    with pytest.raises(BudgetExceeded):r.reserve_api(True)
    r.reserve_model('discovery',100);r.settle_model(80,20)
    r.reserve_model('discovery',100);r.settle_model(90,30)
    with pytest.raises(BudgetExceeded):r.reserve_model('discovery',100)
    r.reserve_model('individual',100);r.abandon_model()
    assert r.unknown_model_requests==1 and r.model_requests==3
    assert r.input_tokens==170 and r.by_agent['discovery']['requests']==2


def test_cost_preflight():
    r=Resources(cfg(input_price=100,output_price=100,spending_limit=0.01))
    with pytest.raises(BudgetExceeded):r.reserve_model('planning',1000)


def test_config_validation():
    with pytest.raises(ValueError):cfg(automatic_target=5,maximum_candidates=2)
    with pytest.raises(ValueError):cfg(spending_limit=1)


def comment(i,text='hello',author='UC123'):
    return {'id':i,'snippet':{'authorChannelId':{'value':author},'authorDisplayName':'fictional','textDisplay':text,'likeCount':5,'publishedAt':'2026-01-01T00:00:00Z'}}


def test_http_sampling_embedded_replies_empty_fix_and_cache():
    calls=[]
    def handler(req):
        assert req.url.host=='www.googleapis.com'
        endpoint=req.url.path.split('/')[-1];calls.append(endpoint)
        if endpoint=='videos':
            payload={'items':[{'id':'abcdefghijk','snippet':{'title':'test'}}]}
        elif endpoint=='commentThreads':
            assert req.url.params['part']=='snippet,replies'
            payload={'items':[{'snippet':{'topLevelComment':comment('a'),'totalReplyCount':1},'replies':{'comments':[comment('b')]}},
                               {'snippet':{'topLevelComment':comment('blank','  '),'totalReplyCount':0}}]}
        elif endpoint=='search':
            payload={'items':[{'id':{'videoId':'abcdefghijk'},'snippet':{'title':'test'}}]}
        else: raise AssertionError('Unnecessary reply fetch')
        return httpx.Response(200,json=payload)
    async def test():
        r=Resources(cfg())
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            source=YouTube(JsonClient(client,r,'test-only'))
            await source.search('topic',5);await source.search('Topic',5)
            b=await source.sample('abcdefghijk',20,5);b2=await source.sample('abcdefghijk',20,5)
            assert b is b2 and len(b.comments)==2 and b.comments[1].parent_id=='a'
            assert any('Empty' in x for x in b.limitations)
            assert r.search_requests==1 and r.collection_requests==2
        assert calls==['search','videos','commentThreads']
    asyncio.run(test())


def test_partial_reply_fetch_dedup():
    def handler(req):
        endpoint=req.url.path.split('/')[-1]
        if endpoint=='videos':return httpx.Response(200,json={'items':[{'id':'abcdefghijk','snippet':{'title':'test'}}]})
        if endpoint=='commentThreads':return httpx.Response(200,json={'items':[{'snippet':{'topLevelComment':comment('a'),'totalReplyCount':2},'replies':{'comments':[comment('b')]}}]})
        return httpx.Response(200,json={'items':[comment('b'),comment('c')]})
    async def test():
        r=Resources(cfg())
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            b=await YouTube(JsonClient(client,r,'test')).sample('abcdefghijk',20,5)
        assert b.complete and [c.native_id for c in b.comments]==['a','b','c'] and r.collection_requests==3
    asyncio.run(test())


def test_http_error_redacts_key():
    async def test():
        r=Resources(cfg(retries=0))
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(403,text='secret'))) as client:
            with pytest.raises(CollectionError) as e:await JsonClient(client,r,'secret').get('videos',{})
            assert 'secret' not in str(e.value)
    asyncio.run(test())


def test_worker_journal(tmp_path):
    w=Worker(cfg(),demo=True,root=tmp_path);w.start();w.thread.join(10)
    assert not w.thread.is_alive() and w.journal.get('status')=='finished'
    report=w.journal.get('report')
    assert report['automatic_sufficient']==5
    assert any(x['event']=='tool_start' for x in w.journal.events())
    assert Journal(w.journal.path).get('report')==report


def test_cancelled_before_start(tmp_path):
    w=Worker(cfg(),demo=True,root=tmp_path);w.cancel();w.start();w.thread.join(5)
    assert w.journal.get('status')=='cancelled'


def test_sdk_definition_contract():
    pytest.importorskip('agents')
    from aia.agents.openai_backend import OpenAIBackend
    async def check():
        backend=OpenAIBackend('gpt-4.1-mini','test-not-a-real-key',cfg())
        try:
            assert set(backend.agents)=={'planning','discovery','individual','collective'}
            assert len(backend.agents['discovery'].tools)==2
        finally:await backend.close()
    asyncio.run(check())


def test_streamlit_import():
    pytest.importorskip('streamlit')
    from aia.ui import main
    assert callable(main)


def test_similarity_retained():
    assert text_similarity('Some Test!','some test')==1


def test_candidate_collection_ceiling():
    r=Resources(cfg(candidate_collection_requests=2))
    r.reserve_api(False)
    r.candidate_collection_end=r.collection_requests+2
    r.reserve_api(False);r.reserve_api(False)
    with pytest.raises(BudgetExceeded):r.reserve_api(False)
    r.candidate_collection_end=None
    r.reserve_api(False)
    assert r.collection_requests==4


def test_midrun_cancellation_preserves_initial_evidence():
    class Slow(Baseline):
        async def discover(self,task):
            await asyncio.sleep(60)
    async def check():
        s=cfg()
        r=Resources(s)
        engine=Investigation(s,Demo(),Slow(),r)
        task=asyncio.create_task(engine.execute('demo-original'))
        await asyncio.sleep(0.01)
        r.cancelled.set();task.cancel()
        report=await task
        assert report['stop_reason']=='Cancelled'
        assert report['evidence'] and report['outcomes'][0]['status']=='interrupted'
    asyncio.run(check())
