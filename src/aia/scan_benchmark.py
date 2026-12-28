"""Fictional paginated provider for reproducible deep-scan evaluation (zero network calls)."""
import httpx
from aia.config import Settings
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.resources import Resources

VIDEO='fiction0001'
TARGET='UCfictiontarget'
OTHER='UCfictionother'
TARGET_KEY='youtube:'+TARGET
MATCHES={'t250','t999','t1725','reply-hidden'}


def comment(identifier,author=OTHER,text='A fictional discussion statement.'):
    # Both authors intentionally have identical display names: stable ID must be used.
    return {'id':identifier,'snippet':{'authorChannelId':{'value':author},
            'authorDisplayName':'Fictional account','textDisplay':text,'likeCount':1,
            'publishedAt':'2025-01-01T00:00:00Z'}}


def thread(i):
    row={'snippet':{'topLevelComment':comment('t'+str(i),TARGET if 't'+str(i) in MATCHES else OTHER),
                    'totalReplyCount':0}}
    if i==350:
        row['snippet']['totalReplyCount']=2
        row['replies']={'comments':[comment('reply-embedded')]}
    return row


def handler(request):
    endpoint=request.url.path.split('/')[-1]
    if endpoint=='videos':
        return httpx.Response(200,json={'items':[{'id':VIDEO,'snippet':{'title':'Fictional large discussion'},'statistics':{'commentCount':'2002'}}]})
    if endpoint=='commentThreads':
        index=int(request.url.params.get('pageToken','0'))
        page={'items':[thread(i) for i in range(index*100,(index+1)*100)]}
        if index<19: page['nextPageToken']=str(index+1)
        return httpx.Response(200,json=page)
    if endpoint=='comments':
        assert request.url.params['parentId']=='t350'
        return httpx.Response(200,json={'items':[comment('reply-embedded'),comment('reply-hidden',TARGET)]})
    raise AssertionError('Unexpected mocked endpoint: '+endpoint)


async def run_scan_benchmark():
    settings=Settings(video_url='demo',followup_pages=20,scan_batch_pages=4)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        old_resources=Resources(settings); old=YouTube(JsonClient(http,old_resources,'fictional-key'))
        old_sample=await old.sample(VIDEO,150,3)
        old_matches={c.native_id for c in old_sample.comments if c.account_key==TARGET_KEY}
        resources=Resources(settings); yt=YouTube(JsonClient(http,resources,'fictional-key'))
        latest={}
        def update(bundle,coverage): latest.update(bundle=bundle,coverage=coverage)
        while True:
            coverage=await yt.scan(VIDEO,{TARGET_KEY},settings.followup_pages,settings.followup_reply_requests,
                                   settings.scan_batch_pages,update)
            if not coverage['can_continue']: break
        observed={c.native_id for c in latest['bundle'].comments if c.account_key==TARGET_KEY}
        def scores(matches):
            return {'matches':len(matches),'recall':len(matches&MATCHES)/len(MATCHES),
                    'precision':len(matches&MATCHES)/len(matches) if matches else None}
        return {'dataset':'fictional 2,000 top-level comments and 2 replies; 4 known target comments',
                'old_150_comment_sample':{**scores(old_matches),'sampled':len(old_sample.comments),
                                          'collection_requests':old_resources.collection_requests},
                'streaming_scan':{**scores(observed),'examined':coverage['examined'],
                                  'retained_including_parent_context':coverage['retained'],
                                  'top_level_pages':coverage['top_level_pages'],'reply_pages':coverage['reply_pages'],
                                  'complete':coverage['complete'],'collection_requests':resources.collection_requests},
                'provider_network_requests':0,'model_requests':0}
