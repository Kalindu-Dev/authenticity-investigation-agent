"""Bounded, resumable video sampling; request pages are reused within a job."""
from datetime import datetime
from urllib.parse import quote
from dataclasses import dataclass, field
from collections import deque
from aia.errors import BudgetExceeded, CollectionError
from aia.models import Account, Comment, Discussion, DiscussionBundle, Platform
from aia.platforms.urls import canonical_url

COMMENT_FIELDS = 'id,snippet(authorChannelId/value,authorDisplayName,textDisplay,likeCount,publishedAt)'
THREAD_FIELDS = ('nextPageToken,items(snippet(totalReplyCount,topLevelComment('+COMMENT_FIELDS+')),'
                 'replies/comments('+COMMENT_FIELDS+'))')
META_FIELDS = 'items(id,snippet(title,description,publishedAt,channelTitle,channelId),statistics/commentCount)'

def timestamp(value):
    return datetime.fromisoformat(value.replace('Z','+00:00')) if value else None

@dataclass
class Cursor:
    discussion: Discussion
    comments: list = field(default_factory=list)
    seen: set = field(default_factory=set)
    pending: deque = field(default_factory=deque)
    top_pending: deque = field(default_factory=deque)
    parents: dict = field(default_factory=dict)
    token: str | None = None
    tokens: set = field(default_factory=set)
    top_done: bool = False
    reply_pages: int = 0
    limitations: set = field(default_factory=set)
    top_count: int = 0

class YouTube:
    synthetic = False
    def __init__(self, client):
        self.client=client
        self.search_cache={}; self.cache={}; self.failed={}; self.metadata={}; self.cursors={}
        self.upload_cache={}; self.comment_counts={}
        from aia.platforms.scanner import CommentScanner
        self.scanner=CommentScanner(self)
    def hit(self, key):
        d=self.client.budget.cache_hits
        d[key]=d.get(key,0)+1
    async def search(self, query, limit, *, channel_id=None, order='relevance', published_before=None):
        query=' '.join(query.split())[:250]
        if not query: raise CollectionError('Empty topic query')
        key=(query.casefold(),limit,channel_id,order,published_before)
        if key in self.search_cache:
            self.hit('search'); return self.search_cache[key]
        params={'part':'snippet','type':'video','q':query,'maxResults':limit,'order':order,
                'fields':'items(id/videoId,snippet(title,description,channelId,publishedAt))'}
        if channel_id: params['channelId']=channel_id
        if published_before: params['publishedBefore']=published_before
        data=await self.client.get('search',params)
        try:
            result=[]
            for item in data['items']:
                identifier=item['id']['videoId']; canonical_url(identifier); sn=item['snippet']
                if channel_id and sn.get('channelId')!=channel_id: continue
                result.append({'id':identifier,'title':sn['title'][:200],'description':sn.get('description','')[:300]})
            self.search_cache[key]=result
            return result
        except (KeyError,TypeError,ValueError): raise CollectionError('Unexpected search response') from None
    async def uploads(self, channel_id, limit):
        key=(channel_id,limit)
        if key in self.upload_cache:
            self.hit('uploads'); return self.upload_cache[key]
        data=await self.client.get('channels',{'part':'contentDetails','id':channel_id,'fields':'items(contentDetails/relatedPlaylists/uploads)'})
        try: playlist=data['items'][0]['contentDetails']['relatedPlaylists']['uploads']
        except (KeyError,IndexError,TypeError): raise CollectionError('Uploads playlist unavailable') from None
        data=await self.client.get('playlistItems',{'part':'snippet','playlistId':playlist,'maxResults':min(50,limit),'fields':'items(snippet(title,resourceId/videoId))'})
        result=[]
        for item in data.get('items',[]):
            sn=item['snippet']; vid=sn['resourceId']['videoId']; canonical_url(vid)
            result.append({'id':vid,'title':sn['title'][:200],'description':''})
        self.upload_cache[key]=result
        return result
    async def prefetch(self, identifiers):
        ids=list(dict.fromkeys(i for i in identifiers if i not in self.metadata and i not in self.failed))
        for i in ids: canonical_url(i)
        for start in range(0,len(ids),50):
            chunk=ids[start:start+50]
            data=await self.client.get('videos',{'part':'snippet,statistics','id':','.join(chunk),'fields':META_FIELDS})
            for item in data['items']:
                if item['id'] in chunk:
                    self.metadata[item['id']]=item['snippet']
                    count=item.get('statistics',{}).get('commentCount')
                    if count is not None and str(count).isdigit(): self.comment_counts[item['id']]=int(count)
            for i in chunk:
                if i not in self.metadata: self.failed[i]='Video unavailable'
    async def sample(self, identifier, limit, reply_requests):
        key=(identifier,limit,reply_requests)
        if key in self.cache:
            self.hit('sample'); return self.cache[key]
        if identifier in self.failed: raise CollectionError(self.failed[identifier])
        try:
            b=await self._sample(identifier,limit,reply_requests)
        except CollectionError as exc:
            if identifier not in self.cursors or not self.cursors[identifier].comments:
                self.failed[identifier]=str(exc)
            raise
        except (KeyError,TypeError,ValueError,IndexError,AttributeError):
            self.failed[identifier]='Unexpected YouTube response format'
            raise CollectionError(self.failed[identifier]) from None
        if b.complete or len(b.comments)>=limit or (self.cursors[identifier].top_done and not self.cursors[identifier].top_pending and not self.cursors[identifier].pending and all(x["done"] for x in self.cursors[identifier].parents.values())):
            self.cache[key]=b
        return b
    async def discussion(self, identifier):
        if identifier not in self.metadata: await self.prefetch([identifier])
        else: self.hit('metadata')
        if identifier not in self.metadata: raise CollectionError('Video unavailable')
        sn=self.metadata[identifier]
        return Discussion(platform=Platform.YOUTUBE,native_id=identifier,title=sn['title'],description=sn.get('description','')[:30000],source_url=canonical_url(identifier),published_at=timestamp(sn.get('publishedAt')),community=sn.get('channelTitle'),channel_id=sn.get('channelId'))

    async def scan(self, identifier, targets, page_cap, reply_cap, batch_pages, on_update):
        return await self.scanner.scan(identifier,targets,page_cap,reply_cap,batch_pages,on_update)

    async def _sample(self, identifier, limit, reply_requests):
        if identifier not in self.cursors:
            self.cursors[identifier]=Cursor(await self.discussion(identifier))
        c=self.cursors[identifier]
        # Allocate room before fetching, never trim already retained top-level comments.
        top_goal=max(1,limit-limit//5) if reply_requests else limit
        temporary=set()
        async def top_until(goal):
            while c.top_count<goal and len(c.comments)<limit:
                if not c.top_pending:
                    if c.top_done: break
                    # A full page is cheaper than several small ones. Retain unused
                    # threads in the job-local cursor for the next extension.
                    params={'part':'snippet,replies','videoId':identifier,'order':'relevance','textFormat':'plainText','maxResults':100,'fields':THREAD_FIELDS}
                    if c.token: params['pageToken']=c.token
                    try: page=await self.client.get('commentThreads',params)
                    except (BudgetExceeded,CollectionError) as exc:
                        if not c.comments: raise
                        temporary.add(str(exc)); return
                    c.top_pending.extend(page['items'])
                    c.token=page.get('nextPageToken')
                    if not c.token: c.top_done=True
                    elif c.token in c.tokens:
                        c.top_done=True; c.limitations.add('Repeated page token')
                    else: c.tokens.add(c.token)
                    if not c.top_pending: continue
                thread=c.top_pending.popleft()
                top=thread['snippet']['topLevelComment']; parent=top['id']
                if parent in c.parents: continue
                c.top_count+=1
                self._append(top,identifier,None,c.comments,c.seen,c.limitations)
                embedded=thread.get('replies',{}).get('comments',[])
                total=thread['snippet'].get('totalReplyCount',0)
                ids={x['id'] for x in embedded}
                c.parents[parent]={'total':total,'ids':ids,'token':None,'tokens':set(),'done':total<=len(ids)}
                c.pending.extend((parent,x) for x in embedded)
        def drain():
            while c.pending and len(c.comments)<limit:
                parent,item=c.pending.popleft()
                self._append(item,identifier,parent,c.comments,c.seen,c.limitations)
        await top_until(top_goal)
        drain()
        for parent, state in c.parents.items():
            while not state['done'] and c.reply_pages<reply_requests and len(c.comments)<limit:
                params={'part':'snippet','parentId':parent,'textFormat':'plainText','maxResults':100,'fields':'nextPageToken,items('+COMMENT_FIELDS+')'}
                if state['token']: params['pageToken']=state['token']
                c.reply_pages+=1
                try: page=await self.client.get('comments',params)
                except (BudgetExceeded,CollectionError) as exc:
                    temporary.add(str(exc)); break
                for item in page['items']:
                    state['ids'].add(item['id']); c.pending.append((parent,item))
                drain(); state['token']=page.get('nextPageToken')
                if not state['token']:
                    state['done']=True
                    if len(state['ids'])<state['total']: c.limitations.add('Reply count changed or replies unavailable')
                elif state['token'] in state['tokens']:
                    state['done']=True; c.limitations.add('Repeated reply page token')
                else: state['tokens'].add(state['token'])
        if len(c.comments)<limit and not temporary:
            await top_until(c.top_count+limit-len(c.comments)); drain()
        limits=c.limitations|temporary
        if not c.top_done or c.top_pending: limits.add('Further top-level threads may exist')
        if c.pending or any(not p['done'] for p in c.parents.values()): limits.add('Some replies not sampled')
        if len(c.comments)>limit: limits.add("Sample capped")
        return DiscussionBundle(discussion=c.discussion,comments=tuple(c.comments[:limit]),complete=not limits,limitations=tuple(sorted(limits)))
    @staticmethod
    def _append(item, video, parent, comments, seen, limitations):
        if item['id'] in seen: return
        snippet=item['snippet']; text=snippet.get('textDisplay','')
        if not text.strip(): limitations.add('Empty YouTube comments omitted'); return
        author_id=(snippet.get('authorChannelId') or {}).get('value')
        author=Account(platform=Platform.YOUTUBE,native_id=author_id,display_name=snippet.get('authorDisplayName') or 'Unknown') if author_id else None
        if not author: limitations.add('Some comments lack stable author IDs')
        comments.append(Comment(platform=Platform.YOUTUBE,native_id=item['id'],discussion_id=video,author=author,text=text[:30000],parent_id=parent,rank=len(comments),score=snippet.get('likeCount'),source_url=canonical_url(video)+'&lc='+quote(item['id'],safe=''),published_at=timestamp(snippet.get('publishedAt'))))
        seen.add(item['id'])
