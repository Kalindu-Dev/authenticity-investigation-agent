"""Shared resumable collection operations chosen by the investigation strategy."""
import re
from collections import Counter
from aia.errors import AIAError, BudgetExceeded, CollectionError


def query_key(query):
    q=' '.join(query.casefold().split())
    return q if any(x in q for x in ('"','|','-')) else ' '.join(sorted(set(q.split())))


class SharedDiscovery:
    def __init__(self, engine):
        self.e=engine
        self.history=[]; self.queries=set(); self.search_tokens={}; self.search_seen_tokens={}; self.search_texts={}; self.search_pages={}; self.offered={}; self.groups=[]
        self.failed=set(); self.excluded=set(); self.coverage={}; self.uploads_done=False
        self.priority=[]; self.linked=[]; self.pass_number=0
        self.upload_count=0; self.upload_ids=[]; self.upload_limitations=[]

    def record(self, entry):
        self.history.append({'pass':self.pass_number,**entry})
        self.e.checkpoint(self.e.report())

    def seed_links(self):
        if self.e.source.synthetic: return []
        desc=self.e.original.discussion.description
        self.linked=list(dict.fromkeys(re.findall(r'https?://(?:www\.)?(?:youtu\.be/|youtube\.com/watch\?v=)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])',desc)))
        ids=self.offer([{'id':v,'title':'Linked from original description','description':''} for v in self.linked])
        self.record({'strategy':'original description links','results':ids})
        return ids

    async def search(self, query, *, next_page=False):
        e=self.e; s=e.settings; key=query_key(query)
        if not key or (not next_page and key in self.queries): return
        if next_page:
            query=self.search_texts[key]
            page_token=self.search_tokens.pop(key)
        else:
            page_token=None; self.search_texts[key]=query
        self.queries.add(key); self.search_pages[key]=self.search_pages.get(key,0)+1; e.resources.tool_calls+=1
        e.emit('discovery','tool_start','Search related videos',details={'query':query})
        d=e.original.discussion
        kwargs={}
        if not e.source.synthetic:
            if e.plan.scope in {'original_prior','original_channel'}:kwargs['channel_id']=d.channel_id
            if e.plan.scope in {'original_prior','all_prior'}:kwargs['published_before']=d.published_at.isoformat() if d.published_at else None
        try:
            if ('channel_id' in kwargs and not d.channel_id) or ('published_before' in kwargs and not d.published_at): raise CollectionError('Original channel or publication metadata unavailable')
            if hasattr(e.source,'search_page'):
                rows,token=await e.source.search_page(query,s.search_results,**kwargs,page_token=page_token)
                used=self.search_seen_tokens.setdefault(key,set())
                if page_token:used.add(page_token)
                if token and token not in used:self.search_tokens[key]=token
                elif token:self.record({'query':query,'error':'Repeated search pagination token'})
            else: rows=await e.source.search(query,s.search_results,**kwargs)
            ids=self.offer(rows)
            self.record({'query':query,'next_page':next_page,'more_pages':key in self.search_tokens,'results':ids}); e.emit('discovery','tool_end',f'{len(ids)} related videos returned')
        except BudgetExceeded as exc:
            self.record({'query':query,'error':str(exc)})
            raise
        except AIAError as exc:
            self.record({'query':query,'error':str(exc)}); e.emit('discovery','tool_error',str(exc)); raise

    def offer(self, videos):
        ids=[]
        for v in videos:
            if v['id']==self.e.original.discussion.native_id: continue
            if v['id'] not in self.offered or self.offered[v['id']]['title']=='Linked from original description':
                self.offered[v['id']]=v
            ids.append(v['id'])
        if ids: self.groups.append(list(dict.fromkeys(ids)))
        return ids

    def ordered(self):
        # Favor explicit related links and corroboration across different result lists.
        seen=set(); ordered=[]
        for rank in range(max((len(g) for g in self.groups),default=0)):
            for group in self.groups:
                if rank<len(group) and group[rank] not in seen:
                    seen.add(group[rank]); ordered.append(group[rank])
        votes=Counter(v for g in self.groups for v in g)
        rank={v:i for i,v in enumerate(ordered)}
        preference={v:i for i,v in enumerate(self.priority)}
        return sorted(ordered,key=lambda v:(v not in self.linked,v not in preference,preference.get(v,0),-votes[v],rank[v]))

    def available(self):
        e=self.e
        return [v for v in self.ordered() if v not in self.failed and v not in self.excluded and
                ((v not in self.coverage and len(e.store.bundles())<e.settings.max_videos) or
                 self.coverage.get(v,{}).get('can_continue',False))]

    def can_search(self):
        r,s=self.e.resources,self.e.settings
        return r.search_requests<s.search_limit and not r.provider_search_blocked and not r.daily_search_blocked

    async def uploads(self,limit):
        e=self.e; e.resources.tool_calls+=1
        e.emit('discovery','tool_start','Enumerate preceding channel uploads',details={'requested':limit})
        if not hasattr(e.source,'prior_uploads'):
            raise CollectionError('Source cannot enumerate preceding uploads')
        self.upload_count=limit
        try:
            rows,done,limitations=await e.source.prior_uploads(e.original.discussion,limit)
        except (BudgetExceeded,CollectionError):
            rows,done,limitations=e.source.prior_upload_results(e.original.discussion,limit)
            self.upload_ids=list(dict.fromkeys(self.upload_ids+self.offer(rows)))
            self.upload_limitations=list(dict.fromkeys(self.upload_limitations+limitations+['Upload enumeration interrupted']))
            self.record({'strategy':'preceding uploads','results':self.upload_ids,'limitations':self.upload_limitations})
            raise
        self.uploads_done=done and len(rows)<limit
        self.upload_ids=list(dict.fromkeys(self.upload_ids+self.offer(rows)))
        self.upload_limitations=list(dict.fromkeys(self.upload_limitations+limitations))
        self.record({'strategy':'preceding uploads','requested':limit,'results':self.upload_ids,'playlist_exhausted':done,'limitations':limitations})
        e.emit('discovery','tool_end',f'{len(self.upload_ids)} preceding uploads available')
        return self.upload_ids

    def update(self, vid, bundle, coverage):
        e=self.e
        if bundle.discussion.native_id!=vid:
            raise CollectionError('Source returned a different video')
        # Keep every committed batch even if cancellation or quota exhaustion interrupts the next page.
        # If a page contains more matching evidence than fits, commit the records that do fit and
        # disclose the evidence loss rather than dropping the whole page or claiming full retention.
        coverage=dict(coverage)
        retained=tuple(c for c in bundle.comments if not e.is_excluded(c))
        if len(retained)!=len(bundle.comments):
            bundle=bundle.model_copy(update={'comments':retained})
            coverage['retained']=len(retained)
        previous=e.store.get(vid)
        existing={c.key for c in previous.comments} if previous else set()
        additions=[c for c in bundle.comments if c.key not in existing]
        room=e.settings.max_evidence-len(e.store.records())
        capped=len(additions)>room
        if capped:
            additions.sort(key=lambda c:c.account_key not in e.scan_targets)
            retained=(*[c for c in bundle.comments if c.key in existing],*additions[:max(0,room)])
            limits=(*bundle.limitations,'Evidence storage limit reached; some matching/context records omitted')
            bundle=bundle.model_copy(update={'comments':retained,'complete':False,'limitations':limits})
            coverage.update(retained=len(retained),matching_comments_examined=coverage['matching_comments'],
                matching_comments=sum(c.account_key in e.scan_targets for c in retained),complete=False,
                can_continue=False,limitations=list(limits),storage_limited=True)
        e.store.add(bundle)
        self.coverage[vid]=coverage
        e.emit('discovery','scan_progress',f"{coverage['examined']} comments examined; {coverage['matching_comments']} matches retained",details={'video':vid,**coverage})
        if capped: raise BudgetExceeded('Evidence storage allowance exhausted')

    async def scan(self,vid):
        e=self.e; s=e.settings
        if e.plan.scope!='all_channels' and hasattr(e.source,'metadata'):
            from aia.platforms.youtube import timestamp
            meta=e.source.metadata.get(vid,{})
            if not meta:raise CollectionError('Video metadata unavailable')
            if e.plan.scope in {'original_prior','original_channel'}:
                if not e.original.discussion.channel_id:raise CollectionError('Original channel ID unavailable')
                if meta.get('channelId')!=e.original.discussion.channel_id:
                    self.excluded.add(vid); self.record({'video':vid,'excluded':'Video outside strategy channel scope'}); return
            if e.plan.scope in {'original_prior','all_prior'}:
                published=timestamp(meta.get('publishedAt'))
                if not published or not e.original.discussion.published_at:
                    raise CollectionError('Video or original publication date unavailable')
                if published>=e.original.discussion.published_at:
                    self.excluded.add(vid); self.record({'video':vid,'excluded':'Video outside prior-publication scope'}); return
        if hasattr(e.source,'scan'):
            coverage=await e.source.scan(vid,e.scan_targets,s.followup_pages,s.followup_reply_requests,s.scan_batch_pages,
                                         lambda b,c:self.update(vid,b,c),full_replies=e.plan.full_coverage)
        else:
            # Synthetic/test sources use their complete fixture, not the old live sampler.
            b=await e.source.sample(vid,s.followup_pages*100,s.followup_reply_requests)
            matched=tuple(c for c in b.comments if c.account_key in e.scan_targets)
            parent_ids={c.parent_id for c in matched if c.parent_id}
            matched=tuple(c for c in b.comments if c.account_key in e.scan_targets or c.native_id in parent_ids)
            coverage={'examined':len(b.comments),'retained':len(matched),'matching_comments':sum(c.account_key in e.scan_targets for c in matched),
                      'top_level_examined':sum(c.parent_id is None for c in b.comments),
                      'replies_examined':sum(c.parent_id is not None for c in b.comments),
                      'complete':b.complete,'can_continue':False,'limitations':list(b.limitations)}
            self.update(vid,b.model_copy(update={'comments':matched}),coverage)
        self.record({'video':vid,'sampled':coverage['examined'],**coverage})

    def summary(self):
        visited=set(self.coverage)
        scanned={v for v,c in self.coverage.items() if c.get('top_level_pages',0) or c['examined'] or c['complete']}
        return {'passes':self.pass_number,'preceding_upload_ids':self.upload_ids,'upload_limitations':self.upload_limitations,'offered_videos':len(self.offered),
                'visited_videos':len(visited),'scanned_videos':len(scanned),
                'unscanned_video_ids':[v for v in self.ordered() if v not in scanned],
                'failed_video_ids':sorted(self.failed),'excluded_video_ids':sorted(self.excluded),'continuable_videos':len(self.available()) if self.e.original else 0,
                'followup_examined':sum(c['examined'] for c in self.coverage.values()),
                'followup_retained':sum(c['retained'] for c in self.coverage.values()),
                'followup_matching_comments':sum(c['matching_comments'] for c in self.coverage.values()),
                'top_level_pages':sum(c.get('top_level_pages',0) for c in self.coverage.values()),
                'extra_reply_requests':sum(c.get('reply_pages',0) for c in self.coverage.values()),
                'top_level_matches':sum(c.get('top_level_matches',0) for c in self.coverage.values()),
                'embedded_reply_matches':sum(c.get('embedded_reply_matches',0) for c in self.coverage.values()),
                'extra_reply_matches':sum(c.get('extra_reply_matches',0) for c in self.coverage.values()),
                'reply_successful_pages':sum(c.get('reply_successful_pages',0) for c in self.coverage.values())}

