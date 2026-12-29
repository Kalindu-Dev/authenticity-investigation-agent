"""Job-local, resumable public discussion scanner; no model calls per page."""
from collections import deque
from dataclasses import dataclass, field
from aia.errors import BudgetExceeded, CollectionError
from aia.models import Discussion, DiscussionBundle


@dataclass
class ScanCursor:
    discussion: Discussion
    targets: frozenset
    reported_count: int | None = None
    full_replies: bool = False
    retained: dict = field(default_factory=dict)
    seen_top: set = field(default_factory=set)
    seen_replies: set = field(default_factory=set)
    token: str | None = None
    tokens: set = field(default_factory=set)
    top_exhausted: bool = False
    top_pages: int = 0
    reply_pages: int = 0
    top_level_matches: int = 0
    embedded_reply_matches: int = 0
    extra_reply_matches: int = 0
    reply_successful_pages: int = 0
    reply_threads_deferred: int = 0
    reply_queue: deque = field(default_factory=deque)
    missing_replies: int = 0
    missing_author_ids: int = 0
    limitations: set = field(default_factory=set)
    errors: set = field(default_factory=set)
    top_failed: bool = False

    def coverage(self, page_cap, reply_cap):
        limits = set(self.limitations) | self.errors
        if not self.top_exhausted:
            limits.add('Top-level page limit reached' if self.top_pages >= page_cap else 'Further top-level threads may exist')
        if self.missing_replies:
            limits.add('Some replies not examined')
        if self.missing_author_ids:
            limits.add('Some examined comments lack stable author IDs')
        return {'top_level_examined':len(self.seen_top), 'replies_examined':len(self.seen_replies),
                'examined':len(self.seen_top)+len(self.seen_replies), 'retained':len(self.retained),
                'matching_comments':sum(c.account_key in self.targets for c in self.retained.values()),
                'top_level_pages':self.top_pages, 'reply_pages':self.reply_pages,
                'top_level_matches':self.top_level_matches,'embedded_reply_matches':self.embedded_reply_matches,
                'extra_reply_matches':self.extra_reply_matches,'reply_successful_pages':self.reply_successful_pages,
                'reply_threads_deferred':self.reply_threads_deferred,
                'top_level_continuable':not self.top_exhausted and not self.top_failed and self.top_pages<page_cap,
                'reply_continuable':bool(self.reply_queue) and self.reply_pages<reply_cap,
                'top_level_exhausted':self.top_exhausted, 'unexamined_replies_in_seen_threads':self.missing_replies,
                'missing_author_ids':self.missing_author_ids, 'reported_video_comment_count':self.reported_count,
                'can_continue':(not self.top_exhausted and not self.top_failed and self.top_pages<page_cap) or (bool(self.reply_queue) and self.reply_pages<reply_cap),
                'complete':not limits, 'limitations':sorted(limits)}

    def bundle(self, page_cap, reply_cap):
        coverage=self.coverage(page_cap,reply_cap)
        return DiscussionBundle(discussion=self.discussion,comments=tuple(self.retained.values()),
                                complete=coverage['complete'],limitations=tuple(coverage['limitations']))


class CommentScanner:
    def __init__(self, source):
        self.source=source
        self.cursors={}

    def retain(self,c,item,parent=None,context=False):
        author=(item['snippet'].get('authorChannelId') or {}).get('value')
        if not context and ('youtube:'+str(author)) not in c.targets:
            return False
        rows=[]
        # Use the same parser and source links as the initial discussion collector.
        self.source._append(item,c.discussion.native_id,parent,rows,set(),c.limitations)
        for row in rows:
            c.retained.setdefault(row.native_id,row.model_copy(update={'rank':len(c.retained)}))
        return bool(rows)

    def examine(self,c,item,parent=None):
        seen=c.seen_replies if parent else c.seen_top
        if item['id'] in seen:
            return False
        seen.add(item['id'])
        if not (item['snippet'].get('authorChannelId') or {}).get('value'):
            c.missing_author_ids+=1
        self.retain(c,item,parent)
        return True

    @staticmethod
    def reply_priority(state):
        # Continuations first (avoid wasting a partial fetch), then known target
        # participation, then potential page coverage. Not a suspicion score.
        return (bool(state['token']),state.get('has_match',False),min(100,state['missing']))

    def queue_reply(self,c,top,missing,has_match,reply_cap):
        remaining=reply_cap-c.reply_pages
        if remaining<=0: return
        # Keep only a bounded set of parent bodies. Count skipped reply coverage.
        capacity=max(1,remaining*2)
        candidate={'top':top,'missing':missing,'token':None,'tokens':set(),'has_match':has_match}
        if c.full_replies or len(c.reply_queue)<capacity:
            c.reply_queue.append(candidate)
        else:
            worst=min(c.reply_queue,key=self.reply_priority)
            if self.reply_priority(candidate)>self.reply_priority(worst):
                c.reply_queue.remove(worst)
                c.reply_queue.append(candidate)
            c.reply_threads_deferred+=1

    async def scan(self,identifier,targets,page_cap,reply_cap,batch_pages,on_update,*,full_replies=False):
        from aia.platforms.youtube import COMMENT_FIELDS, THREAD_FIELDS
        source=self.source
        targets=frozenset(targets)
        if identifier not in self.cursors:
            discussion=await source.discussion(identifier)
            self.cursors[identifier]=ScanCursor(discussion,targets,source.comment_counts.get(identifier),full_replies)
        c=self.cursors[identifier]
        if full_replies!=c.full_replies:
            raise CollectionError("Reply coverage policy changed after scanning began")
        if targets!=c.targets:
            raise CollectionError('Scan target set changed; previous pages cannot be reused safely')
        def publish():
            on_update(c.bundle(page_cap,reply_cap),c.coverage(page_cap,reply_cap))
        publish()
        # Bound each visit; the scheduler rotates videos rather than spending the entire quota on one.
        for _ in range(batch_pages):
            if c.top_exhausted or c.top_failed or c.top_pages>=page_cap:
                break
            params={'part':'snippet,replies','videoId':identifier,'order':'time','textFormat':'plainText','maxResults':100,'fields':THREAD_FIELDS}
            if c.token: params['pageToken']=c.token
            try:
                page=await source.client.get('commentThreads',params)
            except CollectionError as exc:
                c.errors.add(str(exc)); c.top_failed=True; publish(); raise
            c.top_pages+=1
            try:
                for thread in page['items']:
                    top=thread['snippet']['topLevelComment']; parent=top['id']
                    if not self.examine(c,top): continue
                    top_match=top['id'] in c.retained
                    c.top_level_matches+=int(top_match)
                    has_match=top_match
                    embedded=thread.get('replies',{}).get('comments',[])
                    for reply in embedded:
                        fresh=self.examine(c,reply,parent)
                        if reply['id'] in c.retained:
                            if fresh: c.embedded_reply_matches+=1
                            has_match=True
                            self.retain(c,top,context=True)
                    ids={x['id'] for x in embedded}
                    missing=max(0,thread['snippet'].get('totalReplyCount',0)-len(ids))
                    c.missing_replies+=missing
                    # Keep parent bodies only for the bounded set of threads eligible for extra reply requests.
                    if missing: self.queue_reply(c,top,missing,has_match,reply_cap)
                c.token=page.get('nextPageToken')
                if not c.token: c.top_exhausted=True
                elif c.token in c.tokens:
                    c.top_failed=True; c.limitations.add('Repeated top-level page token')
                else: c.tokens.add(c.token)
            except (KeyError,TypeError,ValueError,AttributeError) as exc:
                c.top_failed=True; c.errors.add('Malformed YouTube thread response'); publish()
                raise CollectionError('Malformed YouTube thread response') from exc
            publish()
        # At most one extra reply page per visit while top-level scanning is ongoing.
        allowance=reply_cap-c.reply_pages if c.top_exhausted or c.top_failed or c.top_pages>=page_cap else min(1,reply_cap-c.reply_pages)
        allowance=min(allowance,batch_pages)
        for _ in range(max(0,allowance)):
            if not c.reply_queue or not source.client.budget.allow_extra_replies(): break
            state=max(c.reply_queue,key=self.reply_priority)
            c.reply_queue.remove(state); c.reply_queue.appendleft(state)
            state=c.reply_queue[0]; top=state['top']; parent=top['id']
            params={'part':'snippet','parentId':parent,'textFormat':'plainText','maxResults':100,'fields':'nextPageToken,items('+COMMENT_FIELDS+')'}
            if state['token']: params['pageToken']=state['token']
            before=source.client.budget.collection_requests
            c.reply_pages+=1
            try:
                page=await source.client.get('comments',params)
            except BudgetExceeded:
                # A pass/global cap can reject a request before it reaches the API.
                if source.client.budget.collection_requests==before: c.reply_pages-=1
                publish()
                raise
            except CollectionError as exc:
                c.errors.add(str(exc)); c.reply_queue.popleft(); publish(); continue
            c.reply_successful_pages+=1
            try:
                for reply in page['items']:
                    fresh=self.examine(c,reply,parent)
                    if fresh and state['missing']:
                        state['missing']-=1; c.missing_replies-=1
                    if reply['id'] in c.retained:
                        if fresh: c.extra_reply_matches+=1
                        state['has_match']=True
                        self.retain(c,top,context=True)
                token=page.get('nextPageToken')
                if not token or token in state['tokens']:
                    if token: c.limitations.add('Repeated reply page token')
                    if state['missing']: c.limitations.add('Reply count changed or replies unavailable')
                    c.reply_queue.popleft()
                else:
                    state['token']=token; state['tokens'].add(token)
            except (KeyError,TypeError,ValueError,AttributeError) as exc:
                c.errors.add('Malformed YouTube reply response'); c.reply_queue.popleft(); publish()
                raise CollectionError('Malformed YouTube reply response') from exc
            publish()
        return c.coverage(page_cap,reply_cap)
