"""Shared, bounded topic discovery. One video collection serves an entire candidate wave."""
from aia.errors import AIAError, BudgetExceeded, CollectionError
from aia.agents.engine import Plan


def query_key(query):
    # Exact word permutations are redundant for our planner; preserve operators/phrases.
    q=' '.join(query.casefold().split())
    return q if any(x in q for x in ('"','|','-')) else ' '.join(sorted(set(q.split())))


class SharedDiscovery:
    def __init__(self, engine):
        self.e=engine
        self.history=[]
        self.queries=set()
        self.offered={}
        self.groups=[]
        self.failed=set()
        self.depth={}
        self.uploads_done=False

    def record(self, entry):
        self.history.append(entry)
        self.e.checkpoint(self.e.report())

    async def search(self, query):
        e=self.e; s=e.settings; key=query_key(query)
        if not key or key in self.queries: return
        self.queries.add(key)
        e.resources.tool_calls+=1
        e.emit('discovery','tool_start','Search related videos',details={'query':query})
        d=e.original.discussion
        kwargs={'channel_id':d.channel_id,'published_before':d.published_at.isoformat() if d.published_at else None} if s.search_scope=='original channel' and not e.source.synthetic else {}
        try:
            if kwargs and not d.channel_id: raise CollectionError('Original channel ID unavailable')
            videos=await e.source.search(query,s.search_results,**kwargs)
            ids=self.offer(videos)
            self.record({'query':query,'results':ids})
            e.emit('discovery','tool_end',f'{len(ids)} related videos returned')
        except AIAError as exc:
            self.record({'query':query,'error':str(exc)})
            e.emit('discovery','tool_error',str(exc))

    def offer(self, videos):
        ids=[]
        for v in videos:
            if v['id']==self.e.original.discussion.native_id: continue
            self.offered.setdefault(v['id'],v); ids.append(v['id'])
        if ids: self.groups.append(ids)
        return ids

    def ordered(self):
        # Interleave distinct search result lists instead of exhausting the first query.
        seen=set(); ordered=[]
        for rank in range(max((len(g) for g in self.groups),default=0)):
            for group in self.groups:
                if rank<len(group) and group[rank] not in seen:
                    seen.add(group[rank]); ordered.append(group[rank])
        return ordered

    async def uploads(self):
        e=self.e; d=e.original.discussion
        if self.uploads_done or e.settings.search_scope!='original channel' or not d.channel_id or not hasattr(e.source,'uploads'): return
        self.uploads_done=True; e.resources.tool_calls+=1
        e.emit('discovery','tool_start','List recent channel uploads')
        try:
            ids=self.offer(await e.source.uploads(d.channel_id,min(50,e.settings.search_results*2)))
            self.record({'strategy':'channel uploads','results':ids})
            e.emit('discovery','tool_end',f'{len(ids)} uploads returned')
        except AIAError as exc:
            self.record({'strategy':'channel uploads','error':str(exc)})
            e.emit('discovery','tool_error',str(exc))

    async def run(self, outcomes):
        e=self.e; s=e.settings
        start=len(self.history); examined=set(); queries=0
        initial_collection=e.resources.collection_requests
        e.resources.candidate_collection_end=initial_collection+s.candidate_collection_requests
        result='insufficient evidence'
        try:
            plan=e.plan
            for round_number in range(s.discovery_rounds):
                e.resources.check()
                if all(e.discovery_goal(o['key']) for o in outcomes): break
                # A wave uses a shared budget, not the same search loop multiplied by its size.
                query_batch=plan.queries[:max(1,(s.searches_per_candidate+1)//2)] if round_number==0 and s.discovery_rounds>1 else plan.queries
                for query in query_batch:
                    if queries>=s.searches_per_candidate or (e.resources.search_requests>=s.search_limit or e.resources.provider_search_blocked) or len(examined)>=s.videos_per_candidate: break
                    if query_key(query) in self.queries: continue
                    queries+=1
                    await self.search(query[:250])
                # Prefer previously unexamined topic results, then extend partial samples.
                choices=[v for v in self.ordered() if v not in self.failed and v not in self.depth]
                if not choices and round_number==0:
                    await self.uploads()
                    choices=[v for v in self.ordered() if v not in self.failed and v not in self.depth]
                remaining=max(0,s.videos_per_candidate-len(examined))
                take=remaining if round_number+1==s.discovery_rounds else min(remaining,max(1,(s.videos_per_candidate+1)//2))
                choices=choices[:take]
                extend=[v for v in self.offered if v not in self.failed and v in self.depth and self.depth[v]<s.followup_comments and not (e.store.get(v) and e.store.get(v).complete) and (v in examined or remaining>len(choices))]
                choices+=extend[:max(0,s.videos_per_candidate-len(choices))]
                # Metadata batching is bounded by the number of selected videos.
                if hasattr(e.source,'prefetch') and choices:
                    try: await e.source.prefetch(choices)
                    except BudgetExceeded as exc:
                        self.record({'strategy':'metadata batch','error':str(exc)}); result='budget limited'; break
                    except CollectionError as exc:
                        self.record({'strategy':'metadata batch','error':str(exc)}); result='technical failure'; break
                for vid in choices:
                    if all(e.discovery_goal(o['key']) for o in outcomes): break
                    if vid not in examined and len(examined)>=s.videos_per_candidate: continue
                    if e.global_collection_exhausted(): result='budget limited'; break
                    examined.add(vid); e.resources.tool_calls+=1
                    depth=min(s.followup_comments,self.depth.get(vid,0)+100)
                    e.emit('discovery','tool_start','Collect shared discussion sample',details={'video':vid,'limit':depth})
                    try:
                        if s.search_scope=='original channel' and hasattr(e.source,'metadata'):
                            meta=e.source.metadata.get(vid,{})
                            if meta.get('channelId')!=e.original.discussion.channel_id:
                                raise CollectionError('Video outside configured channel scope')
                            from aia.platforms.youtube import timestamp
                            published=timestamp(meta.get('publishedAt'))
                            if published and e.original.discussion.published_at and published>=e.original.discussion.published_at:
                                raise CollectionError('Video outside prior-publication scope')
                        bundle=await e.sample(vid,depth)
                        self.depth[vid]=depth
                        keys={o['key'] for o in outcomes}
                        matched=[c for c in bundle.comments if c.account_key in keys]
                        self.record({'video':vid,'sampled':len(bundle.comments),'complete':bundle.complete,
                                     'matching_comments':len(matched),'matched_candidates':len({c.account_key for c in matched}),
                                     'limitations':list(bundle.limitations)})
                        e.emit('discovery','tool_end',f'{len(bundle.comments)} comments available',details={'video':vid})
                    except BudgetExceeded as exc:
                        self.record({'video':vid,'error':str(exc)}); result='budget limited'; break
                    except CollectionError as exc:
                        self.failed.add(vid); self.record({'video':vid,'error':str(exc)})
                        e.emit('discovery','tool_error',str(exc))
                if all(e.discovery_goal(o['key']) for o in outcomes): break
                if e.global_collection_exhausted() or e.resources.collection_requests>=e.resources.candidate_collection_end:
                    result='budget limited'; break
                if round_number+1>=s.discovery_rounds: break
                if round_number==0: await self.uploads()
                if (len(examined)<s.videos_per_candidate and queries<s.searches_per_candidate and e.resources.search_requests<s.search_limit and not e.resources.provider_search_blocked and not e.resources.discovery_model_blocked and not e.resources.unknown_model_requests):
                    try:
                        e.emit('discovery','assignment','Review shared discovery coverage')
                        revised=await e.backend.refine(e,self.history[-12:])
                        plan=Plan(topics=revised.topics[:8],queries=(revised.queries+e.plan.queries)[:12])
                        e.emit('discovery','completed','Shared discovery strategy reviewed')
                    except AIAError as exc:
                        self.record({'strategy':'refinement','error':str(exc)})
                        plan=Plan(topics=[],queries=[])
                else: plan=Plan(topics=[],queries=e.plan.queries)
                if not choices and not plan.queries and not any(v not in self.depth and v not in self.failed for v in self.offered): break
            if result=='insufficient evidence' and not any('sampled' in h for h in self.history[start:]) and not self.depth and (e.resources.search_requests>=s.search_limit or e.resources.provider_search_blocked) and not self.offered:
                result='budget limited'
            if not any('sampled' in h for h in self.history[start:]) and any('error' in h for h in self.history[start:]) and result=='insufficient evidence':
                result='technical failure'
        finally:
            e.resources.candidate_collection_end=None
        return result, list(range(start,len(self.history)))
