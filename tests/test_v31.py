"""Deep scanning and scheduling regressions with entirely fictional public-discussion data."""
import asyncio
import httpx
import pytest
from aia.agents.engine import Baseline, Plan, fit_evidence
from aia.config import Settings, PROFILES, configuration_notes
from aia.errors import BudgetExceeded, CollectionError
from aia.models import Account, Comment, Discussion, DiscussionBundle, EvidenceRecord, Platform, utc_now
from aia.orchestrator import Investigation
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.resources import Resources
from aia.scan_benchmark import VIDEO, TARGET, TARGET_KEY, OTHER, MATCHES, comment, handler, run_scan_benchmark


def cfg(**kwargs): return Settings(video_url='demo',**kwargs)


def test_large_scan_benchmark_finds_deep_and_hidden_matches():
    result=asyncio.run(run_scan_benchmark())
    assert result['old_150_comment_sample']['matches']==0
    scan=result['streaming_scan']
    assert scan['matches']==4 and scan['recall']==scan['precision']==1
    assert scan['examined']==2002 and scan['retained_including_parent_context']==5
    assert scan['top_level_pages']==20 and scan['reply_pages']==1
    assert scan['collection_requests']==22 and scan['complete']
    assert result['provider_network_requests']==result['model_requests']==0


def test_streaming_resumes_pages_without_nonmatching_bodies_or_handle_matching():
    async def check():
        s=cfg(); r=Resources(s); calls=[]; updates=[]
        def transport(req):
            calls.append((req.url.path.split('/')[-1],req.url.params.get('pageToken')))
            return handler(req)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            a=await yt.scan(VIDEO,{TARGET_KEY},20,5,4,lambda b,c:updates.append((b,c)))
            assert a['examined']==402 and a['matching_comments']==2 and not a['complete']
            cursor=yt.scanner.cursors[VIDEO]
            assert len(cursor.retained)==3 and len(cursor.seen_top)==400
            assert len(cursor.reply_queue)==0 and not yt.cursors
            while a['can_continue']:
                a=await yt.scan(VIDEO,{TARGET_KEY},20,5,4,lambda b,c:updates.append((b,c)))
            assert [p for ep,p in calls if ep=='commentThreads']==[None,*map(str,range(1,20))]
            assert {c.native_id for c in updates[-1][0].comments if c.account_key==TARGET_KEY}==MATCHES
            assert a['reported_video_comment_count']==2002
            assert a['unexamined_replies_in_seen_threads']==0
            with pytest.raises(CollectionError,match='target set changed'):
                await yt.scan(VIDEO,{'youtube:other'},20,5,4,lambda *_:None)
    asyncio.run(check())


def test_page_budget_preserves_partial_evidence_and_can_resume_next_pass():
    async def check():
        r=Resources(cfg(collection_limit=20)); latest={}
        def update(b,c): latest.update(bundle=b,coverage=c)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            r.candidate_collection_end=4 # metadata + 3 top-level pages
            with pytest.raises(BudgetExceeded,match='pass'):
                await yt.scan(VIDEO,{TARGET_KEY},20,5,4,update)
            assert latest['coverage']['examined']==300
            assert {c.native_id for c in latest['bundle'].comments}=={'t250'}
            r.candidate_collection_end=None
            await yt.scan(VIDEO,{TARGET_KEY},20,5,1,update)
            assert latest['coverage']['examined']==402
            assert latest['coverage']['top_level_pages']==4
    asyncio.run(check())


def test_reply_cap_and_top_exhaustion_are_independent():
    async def check():
        r=Resources(cfg()); latest={}
        def update(b,c):latest.update(bundle=b,coverage=c)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            c=await yt.scan(VIDEO,{TARGET_KEY},20,0,20,update)
            assert c['top_level_exhausted'] and not c['complete'] and not c['can_continue']
            assert c['examined']==2001 and c['unexamined_replies_in_seen_threads']==1
            assert c['matching_comments']==3 and r.by_endpoint.get('comments',0)==0
    asyncio.run(check())


def test_repeated_page_token_stops_without_claiming_completion():
    async def check():
        def transport(req):
            if req.url.path.endswith('/videos'):return handler(req)
            return httpx.Response(200,json={'items':[{'snippet':{'topLevelComment':comment('same',TARGET),'totalReplyCount':0}}],'nextPageToken':'same-token'})
        r=Resources(cfg()); latest={}
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            c=await yt.scan(VIDEO,{TARGET_KEY},20,0,10,lambda b,c:latest.update(bundle=b,coverage=c))
            assert c['top_level_pages']==2 and c['examined']==1
            assert not c['complete'] and not c['top_level_exhausted'] and not c['can_continue']
            assert 'Repeated top-level page token' in c['limitations']
    asyncio.run(check())


def test_reply_budget_rejection_is_not_counted_as_attempt():
    async def check():
        r=Resources(cfg(collection_limit=20)); latest={}
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            r.candidate_collection_end=5 # metadata and 4 pages, no additional reply request
            with pytest.raises(BudgetExceeded):
                await yt.scan(VIDEO,{TARGET_KEY},20,1,4,lambda b,c:latest.update(bundle=b,coverage=c))
            assert latest['coverage']['reply_pages']==0
            r.candidate_collection_end=None
            await yt.scan(VIDEO,{TARGET_KEY},20,1,1,lambda b,c:latest.update(bundle=b,coverage=c))
            assert latest['coverage']['reply_pages']==1
            assert 'reply-hidden' in {c.native_id for c in latest['bundle'].comments}
    asyncio.run(check())


ORIGINAL='origin00001'
VIDEOS=('related0001','related0002','related0003')
CHANNEL='UCfictionchannel'
MANUAL='UCmanual'
AUTO='UCautomatic'
REPLACEMENT='UCreserve'


def initial():
    d=Discussion(platform=Platform.YOUTUBE,native_id=ORIGINAL,title='Fictional original',
                 source_url='https://www.youtube.com/watch?v='+ORIGINAL,channel_id=CHANNEL,
                 published_at='2026-01-01T00:00:00Z')
    rows=[]
    for i,a in enumerate((MANUAL,AUTO,REPLACEMENT)):
        rows.append(Comment(platform=Platform.YOUTUBE,native_id='original'+str(i),discussion_id=ORIGINAL,
            author=Account(platform=Platform.YOUTUBE,native_id=a,display_name='Fictional'),text='Original fictional statement',
            source_url=d.source_url,rank=i,score=30-i))
    return DiscussionBundle(discussion=d,comments=tuple(rows),complete=True)


class Planner(Baseline):
    async def plan(self,e): return Plan(topics=['Fictional'],queries=['Fictional topic'])


def scenario_handler(req):
    endpoint=req.url.path.split('/')[-1]
    if endpoint=='search':
        return httpx.Response(200,json={'items':[{'id':{'videoId':v},'snippet':{'title':v,'channelId':CHANNEL}} for v in VIDEOS]})
    if endpoint=='videos':
        return httpx.Response(200,json={'items':[{'id':v,'snippet':{'title':v,'channelId':CHANNEL,'publishedAt':'2025-01-01T00:00:00Z'}} for v in req.url.params['id'].split(',')]})
    if endpoint=='commentThreads':
        vid=req.url.params['videoId']; page=int(req.url.params.get('pageToken','0'))
        # First two videos have no early matches. The third has matches on its third page.
        author=OTHER if vid!=VIDEOS[2] or page<2 else MANUAL
        items=[{'snippet':{'topLevelComment':comment(f'{vid}-{page}-{i}',author if i==0 else (AUTO if vid==VIDEOS[2] and page==2 and i==1 else OTHER)),
                           'totalReplyCount':0}} for i in range(100)]
        data={'items':items}
        if page<2:data['nextPageToken']=str(page+1)
        return httpx.Response(200,json=data)
    if endpoint=='channels':return httpx.Response(200,json={'items':[{'contentDetails':{'relatedPlaylists':{'uploads':'UUfiction'}}}]})
    if endpoint=='playlistItems':return httpx.Response(200,json={'items':[]})
    raise AssertionError(endpoint)


def test_candidate_ceiling_does_not_end_discovery_and_earlier_candidates_requalify():
    async def check():
        s=cfg(automatic_target=1,maximum_candidates=2,selected_accounts=('youtube:'+MANUAL,),
              videos_per_candidate=1,discovery_rounds=1,followup_pages=3,scan_batch_pages=1,
              desired_additional_comments=1,desired_additional_videos=1,search_limit=2,
              collection_limit=40,candidate_collection_requests=5)
        r=Resources(s); calls=[]
        def transport(req):
            calls.append((req.url.path.split('/')[-1],req.url.params.get('videoId'),req.url.params.get('pageToken')))
            return scenario_handler(req)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            source=YouTube(JsonClient(http,r,'fictional-key'))
            e=Investigation(s,source,Planner(),r)
            report=await e.execute(ORIGINAL,initial())
            assert not report['errors'],report['errors']
            assert report['automatic_attempted']==2 and report['replacements']==1
            assert report['automatic_sufficient']==1 and report['stop_reason']=='Automatic target reached'
            by_key={o['key']:o for o in report['outcomes']}
            for key in ('youtube:'+MANUAL,'youtube:'+AUTO):
                assert by_key[key]['status']=='sufficient' and by_key[key]['analysis_status']=='complete'
                assert by_key[key]['additional_comments']==by_key[key]['final_additional_comments']==1
            assert by_key['youtube:'+REPLACEMENT]['assessment'] is None
            assert report['collective'] is not None
            assert len({p for ep,v,p in calls if ep=='commentThreads' and v==VIDEOS[2]})==3
            assert len([1 for ep,v,p in calls if ep=='commentThreads' and v==VIDEOS[2]])==3
            assert report['schema_version']==4 and any(c.get('examined')==300 for c in report['coverage'])
    asyncio.run(check())


def test_partial_scans_are_coverage_limited_not_negative_evidence():
    async def check():
        s=cfg(automatic_target=1,maximum_candidates=1,search_scope='all channels',
              followup_pages=1,scan_batch_pages=1,followup_reply_requests=0,search_limit=1)
        async with httpx.AsyncClient(transport=httpx.MockTransport(scenario_handler)) as http:
            r=Resources(s); e=Investigation(s,YouTube(JsonClient(http,r,'fictional-key')),Planner(),r)
            report=await e.execute(ORIGINAL,initial())
            assert report['outcomes'][0]['status']=='coverage limited'
            assert report['outcomes'][0]['assessment'] is None
            assert all(not c['complete'] for c in report['coverage'] if 'examined' in c)
    asyncio.run(check())


def test_evidence_packet_keeps_long_text_and_discloses_omissions():
    sample=initial().comments[0].model_copy(update={'text':'Long statement '*300})
    r=EvidenceRecord(evidence_id=sample.key,comment=sample,collected_at=utc_now())
    packet,visible=fit_evidence({'guidance':'test'},(r,),20000)
    assert packet['evidence'][0]['text']==sample.text and visible=={r.evidence_id}
    assert packet['evidence_scope']['omitted']==0
    packet,visible=fit_evidence({'guidance':'test'},(r,),500)
    assert not visible and packet['evidence_scope']['omitted']==1


def test_profiles_defaults_and_warnings():
    balanced=cfg(**PROFILES['Balanced']); thorough=cfg(**PROFILES['Thorough']); quick=cfg(**PROFILES['Quick'])
    assert quick.followup_pages<balanced.followup_pages<thorough.followup_pages
    assert quick.context_chars==balanced.context_chars==thorough.context_chars==240000
    assert balanced.search_scope=='original channel' and balanced.max_output_tokens==12000
    assert configuration_notes(cfg(collection_limit=3))
    with pytest.raises(ValueError):cfg(followup_pages=2,scan_batch_pages=3)


def test_storage_limit_preserves_available_matching_records_and_marks_partial():
    # 499 initial records, one remaining evidence slot; the next page has 2 matches.
    async def check():
        s=cfg(automatic_target=1,maximum_candidates=1,max_evidence=500,search_scope='all channels',
              followup_pages=1,scan_batch_pages=1,followup_reply_requests=0,search_limit=1)
        bundle=initial(); first=bundle.comments[0]
        preview=bundle.model_copy(update={'comments':tuple(first.model_copy(update={'native_id':f'initial-{i}','rank':i}) for i in range(499))})
        def transport(req):
            endpoint=req.url.path.split('/')[-1]
            if endpoint=='commentThreads':
                return httpx.Response(200,json={'items':[{'snippet':{'topLevelComment':comment(f'match{i}',MANUAL),'totalReplyCount':0}} for i in range(2)]})
            return scenario_handler(req)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            r=Resources(s); e=Investigation(s,YouTube(JsonClient(http,r,'fictional-key')),Planner(),r)
            report=await e.execute(ORIGINAL,preview)
            assert len(e.store.records())==500 and not report['errors']
            scan=next(c for c in report['coverage'] if 'examined' in c)
            assert scan['examined']==2 and scan['matching_comments_examined']==2 and scan['retained']==1
            assert scan['storage_limited'] and not scan['complete']
            assert report['outcomes'][0]['additional_comments']==1
    asyncio.run(check())


def test_original_channel_rejects_out_of_scope_linked_video():
    async def check():
        s=cfg(automatic_target=0,maximum_candidates=0,selected_accounts=('youtube:'+MANUAL,),
              search_limit=0,followup_pages=1,scan_batch_pages=1)
        bundle=initial(); bad=VIDEOS[0]
        bundle=bundle.model_copy(update={'discussion':bundle.discussion.model_copy(update={'description':'https://youtu.be/'+bad})})
        scanned=[]
        def transport(req):
            endpoint=req.url.path.split('/')[-1]
            if endpoint=='videos':
                return httpx.Response(200,json={'items':[{'id':bad,'snippet':{'title':'Unrelated','channelId':'UCdifferent','publishedAt':'2025-01-01T00:00:00Z'}}]})
            if endpoint=='commentThreads': scanned.append(req.url.params['videoId'])
            return scenario_handler(req)
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            r=Resources(s); report=await Investigation(s,YouTube(JsonClient(http,r,'fictional-key')),Planner(),r).execute(ORIGINAL,bundle)
            assert not scanned
            assert report['automatic_attempted']==report['replacements']==0
            assert report['outcomes'][0]['origin']=='user' and report['outcomes'][0]['assessment'] is None
            assert bad in report['discovery_summary']['excluded_video_ids']
    asyncio.run(check())


def test_missing_author_id_is_not_a_negative_match_or_complete_scan():
    async def check():
        def transport(req):
            if req.url.path.endswith('/videos'):return handler(req)
            raw=comment('unknown',TARGET); raw['snippet'].pop('authorChannelId')
            return httpx.Response(200,json={'items':[{'snippet':{'topLevelComment':raw,'totalReplyCount':0}}]})
        r=Resources(cfg()); latest={}
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
            yt=YouTube(JsonClient(http,r,'fictional-key'))
            c=await yt.scan(VIDEO,{TARGET_KEY},20,0,4,lambda b,c:latest.update(bundle=b,coverage=c))
            assert c['examined']==1 and c['missing_author_ids']==1 and not c['complete']
            assert c['top_level_exhausted'] and not latest['bundle'].comments
    asyncio.run(check())


def test_unresolved_model_usage_does_not_disable_analysis_without_spending_cap():
    r=Resources(cfg())
    r.reserve_model('discovery',1000);r.abandon_model()
    assert r.input_tokens==r.output_tokens==0
    assert r.unresolved_input_estimate==1000 and r.unresolved_output_estimate==12000
    r.reserve_model('individual',2000);r.settle_model(1500,500)
    assert r.model_requests==2 and r.input_tokens==1500 and r.output_tokens==500
    capped=Resources(cfg(input_price=1,output_price=1,spending_limit=1))
    capped.reserve_model('discovery',1000);capped.abandon_model()
    with pytest.raises(BudgetExceeded,match='spending safeguard'):capped.reserve_model('individual',1000)
