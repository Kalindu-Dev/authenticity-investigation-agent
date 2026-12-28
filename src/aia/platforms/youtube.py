"""Bounded discussion sampling with embedded replies, page caching, and coverage."""
from datetime import datetime
from urllib.parse import quote
from aia.errors import BudgetExceeded, CollectionError
from aia.models import Account, Comment, Discussion, DiscussionBundle, Platform
from aia.platforms.urls import canonical_url


COMMENT_FIELDS = 'id,snippet(authorChannelId/value,authorDisplayName,textDisplay,likeCount,publishedAt)'
THREAD_FIELDS = ('nextPageToken,items(snippet(totalReplyCount,topLevelComment('+COMMENT_FIELDS+')),'
                 'replies/comments('+COMMENT_FIELDS+'))')


def timestamp(value):
    return datetime.fromisoformat(value.replace('Z','+00:00')) if value else None


class YouTube:
    synthetic = False
    def __init__(self, client):
        self.client = client
        self.search_cache = {}
        self.cache = {}
        self.failed = {}

    async def search(self, query, limit):
        query = ' '.join(query.split())[:250]
        if not query:
            raise CollectionError('Empty topic query')
        key = (query.casefold(),limit)
        if key not in self.search_cache:
            data = await self.client.get('search',{'part':'snippet','type':'video','q':query,
                'maxResults':limit,'fields':'items(id/videoId,snippet/title,snippet/description)'})
            try:
                result = []
                for item in data['items']:
                    identifier = item['id']['videoId']
                    canonical_url(identifier)
                    result.append({'id':identifier,'title':item['snippet']['title'][:200],
                                   'description':item['snippet'].get('description','')[:300]})
                self.search_cache[key] = result
            except (KeyError,TypeError,ValueError):
                raise CollectionError('Unexpected search response') from None
        return self.search_cache[key]

    async def sample(self, identifier, limit, reply_requests):
        key = (identifier,limit,reply_requests)
        if key in self.cache:
            return self.cache[key]
        if key in self.failed:
            raise CollectionError(self.failed[key])
        try:
            bundle = await self._sample(identifier,limit,reply_requests)
        except CollectionError as exc:
            self.failed[key] = str(exc)
            raise
        except (KeyError,TypeError,ValueError,IndexError,AttributeError):
            self.failed[key] = 'Unexpected YouTube response format'
            raise CollectionError(self.failed[key]) from None
        self.cache[key] = bundle
        return bundle

    async def _sample(self, identifier, limit, reply_requests):
        url = canonical_url(identifier)
        meta = await self.client.get('videos',{'part':'snippet','id':identifier,
            'fields':'items(id,snippet(title,description,publishedAt,channelTitle))'})
        items = meta['items']
        if not items or items[0]['id'] != identifier:
            raise CollectionError('Video unavailable')
        snippet = items[0]['snippet']
        discussion = Discussion(platform=Platform.YOUTUBE,native_id=identifier,title=snippet['title'],
            description=snippet.get('description','')[:30000],source_url=url,
            published_at=timestamp(snippet.get('publishedAt')),community=snippet.get('channelTitle'))
        comments, seen, limitations = [],set(),set()
        parents = []
        token, tokens = None,set()
        # Top-level comments get priority; embedded replies are collected afterwards.
        while len(comments) < limit:
            params = {'part':'snippet,replies','videoId':identifier,'order':'relevance',
                      'textFormat':'plainText','maxResults':min(100,limit-len(comments)),
                      'fields':THREAD_FIELDS}
            if token:
                params['pageToken'] = token
            try:
                page = await self.client.get('commentThreads',params)
            except (BudgetExceeded,CollectionError):
                if not comments:
                    raise
                limitations.add('Further comment pages unavailable')
                break
            for thread in page['items']:
                top = thread['snippet']['topLevelComment']
                if len(comments) >= limit:
                    limitations.add('Top-level sample capped')
                    break
                self._append(top,identifier,None,comments,seen,limitations)
                embedded = thread.get('replies',{}).get('comments',[])
                parents.append((top['id'],embedded,thread['snippet'].get('totalReplyCount',0)))
            token = page.get('nextPageToken')
            if not token:
                break
            if token in tokens:
                limitations.add('Repeated page token')
                break
            tokens.add(token)
        if token:
            limitations.add('Further top-level pages may exist')
        # Reserve a fraction of sample capacity for replies by trimming only if necessary.
        if any(total for _,_,total in parents) and len(comments) >= limit and limit >= 5:
            keep = max(1,limit - max(1,limit//5))
            comments = comments[:keep]
            seen = {c.native_id for c in comments}
            limitations.add('Top-level sample capped to allow replies')
        for parent, embedded, total in parents:
            if parent not in seen:
                continue
            for item in embedded:
                if len(comments) >= limit:
                    limitations.add('Reply sample capped')
                    break
                self._append(item,identifier,parent,comments,seen,limitations)
            if total <= len({x['id'] for x in embedded}):
                continue
            token, tokens = None,set()
            while reply_requests and len(comments) < limit:
                reply_requests -= 1
                params = {'part':'snippet','parentId':parent,'textFormat':'plainText',
                          'maxResults':100,'fields':'nextPageToken,items('+COMMENT_FIELDS+')'}
                if token:
                    params['pageToken'] = token
                try:
                    page = await self.client.get('comments',params)
                except (BudgetExceeded,CollectionError):
                    limitations.add('Further reply pages unavailable')
                    break
                for item in page['items']:
                    if len(comments) >= limit:
                        limitations.add('Reply sample capped')
                        break
                    self._append(item,identifier,parent,comments,seen,limitations)
                token = page.get('nextPageToken')
                if not token or token in tokens:
                    if token:
                        limitations.add('Repeated reply page token')
                    break
                tokens.add(token)
            if sum(c.parent_id == parent for c in comments) < total:
                limitations.add('Some replies not sampled')
        return DiscussionBundle(discussion=discussion,comments=tuple(comments),
            complete=not limitations,limitations=tuple(sorted(limitations)))

    @staticmethod
    def _append(item, video, parent, comments, seen, limitations):
        if item['id'] in seen:
            return
        snippet = item['snippet']
        text = snippet.get('textDisplay','')
        if not text.strip():
            limitations.add('Empty YouTube comments omitted')
            return
        author_id = (snippet.get('authorChannelId') or {}).get('value')
        author = Account(platform=Platform.YOUTUBE,native_id=author_id,
            display_name=snippet.get('authorDisplayName') or 'Unknown') if author_id else None
        if not author:
            limitations.add('Some comments lack stable author IDs')
        comment = Comment(platform=Platform.YOUTUBE,native_id=item['id'],discussion_id=video,
            author=author,text=text[:30000],parent_id=parent,rank=len(comments),score=snippet.get('likeCount'),
            source_url=canonical_url(video)+'&lc='+quote(item['id'],safe=''),
            published_at=timestamp(snippet.get('publishedAt')))
        comments.append(comment)
        seen.add(item['id'])
