"""Shared discovery passes with progressive breadth and depth, not per-account resampling."""
import re
from collections import Counter
from aia.errors import AIAError, BudgetExceeded, CollectionError


def query_key(query):
    q=' '.join(query.casefold().split())
    return q if any(x in q for x in ('"','|','-')) else ' '.join(sorted(set(q.split())))


class SharedDiscovery:
    def __init__(self, engine):
        self.e=engine
        self.history=[]; self.queries=set(); self.offered={}; self.groups=[]
        self.failed=set(); self.excluded=set(); self.coverage={}; self.uploads_done=False
        self.pending_queries=[]; self.priority=[]; self.linked=[]; self.pass_number=0
        self.last_refinement_signature=None

    def record(self, entry):
        self.history.append({'pass':self.pass_number,**entry})
        self.e.checkpoint(self.e.report())

    def seed(self):
        self.pending_queries.extend(q[:250] for q in self.e.plan.queries)
        if self.e.source.synthetic: return
        # Only explicit YouTube video links from the original description, never arbitrary URLs.
        desc=self.e.original.discussion.description
        self.linked=list(dict.fromkeys(re.findall(r'https?://(?:www\.)?(?:youtu\.be/|youtube\.com/watch\?v=)([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])',desc)))[:20]
        self.offer([{'id':v,'title':'Linked from original description','description':''} for v in self.linked])
        if self.linked: self.record({'strategy':'original description links','results':self.linked})

    async def search(self, query):
        e=self.e; s=e.settings; key=query_key(query)
        if not key or key in self.queries: return
        self.queries.add(key); e.resources.tool_calls+=1
        e.emit('discovery','tool_start','Search related videos',details={'query':query})
        d=e.original.discussion
        kwargs={'channel_id':d.channel_id,'published_before':d.published_at.isoformat() if d.published_at else None} if s.search_scope=='original channel' and not e.source.synthetic else {}
        try:
            if kwargs and not d.channel_id: raise CollectionError('Original channel ID unavailable')
            ids=self.offer(await e.source.search(query,s.search_results,**kwargs))
            self.record({'query':query,'results':ids}); e.emit('discovery','tool_end',f'{len(ids)} related videos returned')
        except BudgetExceeded as exc:
            self.record({'query':query,'error':str(exc)})
        except AIAError as exc:
            self.record({'query':query,'error':str(exc)}); e.emit('discovery','tool_error',str(exc))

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
        return len(self.e.store.bundles())<s.max_videos and r.search_requests<s.search_limit and not r.provider_search_blocked and not r.daily_search_blocked

    def top_work(self, vid):
        c=self.coverage.get(vid)
        return c is None or c.get('top_level_continuable',not c.get('top_level_exhausted',True))

    def allocate_replies(self, choices):
        c=list(self.coverage.values())
        self.e.resources.allocate_replies(sum(x.get('top_level_pages',0) for x in c),
            sum(x.get('top_level_matches',0)+x.get('embedded_reply_matches',0) for x in c),
            sum(x.get('reply_successful_pages',0) for x in c),sum(x.get('extra_reply_matches',0) for x in c),
            any(self.top_work(v) for v in choices))

    def has_queries(self):
        return any(query_key(q) and query_key(q) not in self.queries for q in self.pending_queries)

    def can_upload(self):
        e=self.e
        return len(e.store.bundles())<e.settings.max_videos and not self.uploads_done and e.settings.search_scope=='original channel' and e.original.discussion.channel_id and hasattr(e.source,'uploads')

    async def uploads(self):
        if not self.can_upload(): return
        e=self.e; self.uploads_done=True; e.resources.tool_calls+=1
        e.emit('discovery','tool_start','List recent channel uploads')
        try:
            ids=self.offer(await e.source.uploads(e.original.discussion.channel_id,min(50,e.settings.search_results*2)))
            self.record({'strategy':'channel uploads','results':ids})
            e.emit('discovery','tool_end',f'{len(ids)} uploads returned')
        except AIAError as exc:
            self.record({'strategy':'channel uploads','error':str(exc)})

    def update(self, vid, bundle, coverage):
        e=self.e
        if bundle.discussion.native_id!=vid:
            raise CollectionError('Source returned a different video')
        # Keep every committed batch even if cancellation or quota exhaustion interrupts the next page.
        # If a page contains more matching evidence than fits, commit the records that do fit and
        # disclose the evidence loss rather than dropping the whole page or claiming full retention.
        coverage=dict(coverage)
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
        if s.search_scope=='original channel' and hasattr(e.source,'metadata'):
            from aia.platforms.youtube import timestamp
            meta=e.source.metadata.get(vid,{})
            if not e.original.discussion.channel_id or meta.get('channelId')!=e.original.discussion.channel_id:
                if not meta or not e.original.discussion.channel_id:
                    raise CollectionError('Video or original channel metadata unavailable')
                self.excluded.add(vid); self.record({'video':vid,'excluded':'Video outside configured channel scope'}); return
            published=timestamp(meta.get('publishedAt'))
            if not published or not e.original.discussion.published_at:
                raise CollectionError('Video or original publication date unavailable')
            if published>=e.original.discussion.published_at:
                self.excluded.add(vid); self.record({'video':vid,'excluded':'Video outside prior-publication scope'}); return
        if hasattr(e.source,'scan'):
            coverage=await e.source.scan(vid,e.scan_targets,s.followup_pages,s.followup_reply_requests,s.scan_batch_pages,
                                         lambda b,c:self.update(vid,b,c))
        else:
            # Synthetic/test sources use their complete fixture, not the old live sampler.
            b=await e.source.sample(vid,s.followup_pages*100,s.followup_reply_requests)
            matched=tuple(c for c in b.comments if c.account_key in e.scan_targets)
            coverage={'examined':len(b.comments),'retained':len(matched),'matching_comments':len(matched),
                      'top_level_examined':sum(c.parent_id is None for c in b.comments),
                      'replies_examined':sum(c.parent_id is not None for c in b.comments),
                      'complete':b.complete,'can_continue':False,'limitations':list(b.limitations)}
            self.update(vid,b.model_copy(update={'comments':matched}),coverage)
        self.record({'video':vid,'sampled':coverage['examined'],**coverage})

    async def refine(self):
        e=self.e
        if (not self.can_search() and not self.available()) or e.resources.discovery_model_blocked or (e.resources.unknown_model_requests and e.settings.spending_limit is not None): return
        signature=(len(self.queries),len(self.offered),sum(x['examined'] for x in self.coverage.values()))
        if signature==self.last_refinement_signature: return
        self.last_refinement_signature=signature
        try:
            e.emit('discovery','assignment','Review shared discovery coverage')
            revised=await e.backend.refine(e,self.history[-30:])
            fresh=[q[:250] for q in revised.queries[:20] if query_key(q[:250]) not in self.queries and query_key(q[:250]) not in {query_key(x) for x in self.pending_queries}]
            self.pending_queries.extend(fresh)
            self.priority=list(dict.fromkeys(v for v in getattr(revised,'priority_video_ids',[]) if v in self.offered))
            self.record({'strategy':'refinement','new_queries':fresh,'priority_video_ids':self.priority,'rationale':getattr(revised,'rationale','')[:4000]})
            e.emit('discovery','completed','Shared discovery strategy reviewed')
        except AIAError as exc:
            self.record({'strategy':'refinement','error':str(exc)})

    def work_possible(self):
        return bool(self.available() or (self.can_search() and self.has_queries()) or self.can_upload())

    def summary(self):
        visited=set(self.coverage)
        scanned={v for v,c in self.coverage.items() if c.get('top_level_pages',0) or c['examined'] or c['complete']}
        return {'passes':self.pass_number,'offered_videos':len(self.offered),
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

    async def run(self,outcomes):
        e=self.e; s=e.settings; self.pass_number+=1
        start=len(self.history); examined=set(); queries=0
        initial_collection=e.resources.collection_requests
        e.resources.candidate_collection_end=initial_collection+s.candidate_collection_requests
        pass_limited=False
        try:
            for round_number in range(s.discovery_rounds):
                e.resources.check_discovery()
                if all(e.discovery_goal(o['key']) for o in outcomes): break
                if e.global_collection_exhausted(): break
                before=(len(self.queries),sum(x['examined']+x.get('top_level_pages',0)+x.get('reply_pages',0) for x in self.coverage.values()),len(self.coverage),len(self.failed),len(self.excluded),self.uploads_done)
                # Keep pending search results across passes. Never discard them due to replacement.
                count=0
                # Do not spend the entire search budget creating a queue that the
                # approved collection budget cannot reach. Allow fresh searches
                # again as the unscanned backlog shrinks.
                while self.can_search() and self.has_queries() and queries<s.searches_per_candidate and count<2 and (
                    not s.adaptive_reply_allocation or sum(v not in self.coverage for v in self.available()) < max(4,s.videos_per_candidate*2)) :
                    q=next(q for q in self.pending_queries if query_key(q) and query_key(q) not in self.queries)
                    await self.search(q[:250]); queries+=1; count+=1
                if not self.available() and self.can_upload(): await self.uploads()
                choices=self.available()
                self.allocate_replies(choices)
                if not e.resources.allow_extra_replies():
                    choices=[v for v in choices if self.top_work(v)]
                # Rotate by completed page depth, then priority. Give unexamined videos a first visit before extending.
                order={v:i for i,v in enumerate(choices)}
                choices.sort(key=lambda v:(self.coverage.get(v,{}).get('top_level_pages',0),order[v]))
                # Give the discovery agent a bounded deeper-scan preference without starving
                # the rest of the queue. Other slots retain breadth-first rotation.
                deeper=[v for v in self.priority if v in choices and v in self.coverage][:max(1,s.videos_per_candidate//3)]
                choices=deeper+[v for v in choices if v not in deeper]
                selected=[]; remaining=s.videos_per_candidate-len(examined)
                for v in choices:
                    if v in examined: selected.append(v)
                    elif remaining>0: selected.append(v); remaining-=1
                choices=selected
                if hasattr(e.source,'prefetch') and choices:
                    await e.source.prefetch(choices)
                    for vid in choices:
                        meta=e.source.metadata.get(vid,{}) if hasattr(e.source,'metadata') else {}
                        if meta:
                            self.offered[vid].update(title=meta.get('title',self.offered[vid]['title']),description=meta.get('description','')[:1500])
                for vid in choices:
                    if all(e.discovery_goal(o['key']) for o in outcomes): break
                    if vid not in examined and len(examined)>=s.videos_per_candidate: continue
                    if e.global_collection_exhausted(): break
                    if e.resources.collection_requests>=e.resources.candidate_collection_end:
                        pass_limited=True; break
                    # Recalculate after every visit; reply-only work can use
                    # unused allocation once broader top-level work is gone.
                    self.allocate_replies(self.available())
                    if not e.resources.allow_extra_replies() and not self.top_work(vid): continue
                    examined.add(vid); e.resources.tool_calls+=1
                    e.emit('discovery','tool_start','Scan shared discussion',details={'video':vid})
                    try:
                        await self.scan(vid)
                    except BudgetExceeded as exc:
                        self.record({'video':vid,**self.coverage.get(vid,{}),'error':str(exc)}); pass_limited=True; break
                    except CollectionError as exc:
                        self.failed.add(vid); self.record({'video':vid,**self.coverage.get(vid,{}),'error':str(exc)}); e.emit('discovery','tool_error',str(exc))
                if e.global_collection_exhausted() or pass_limited: break
                if all(e.discovery_goal(o['key']) for o in outcomes): break
                if round_number==0 and self.can_upload(): await self.uploads()
                if (not self.available() and not (self.can_search() and self.has_queries())) or (round_number+1<s.discovery_rounds and (not self.has_queries() or round_number%2==0)):
                    await self.refine()
                after=(len(self.queries),sum(x['examined']+x.get('top_level_pages',0)+x.get('reply_pages',0) for x in self.coverage.values()),len(self.coverage),len(self.failed),len(self.excluded),self.uploads_done)
                if before==after and not (self.can_search() and self.has_queries()): break
        except BudgetExceeded as exc:
            self.record({'strategy':'pass budget','error':str(exc)}); pass_limited=True
        except CollectionError as exc:
            self.record({'strategy':'metadata batch','error':str(exc)})
            return 'technical failure',list(range(start,len(self.history)))
        finally:
            e.resources.candidate_collection_end=None
        if e.global_collection_exhausted() or e.resources.discovery_stop: status='budget limited'
        elif not self.coverage and (not self.can_search() and not self.offered): status='budget limited'
        elif not any(x['examined'] or x.get('top_level_pages',0) or x['complete'] for x in self.coverage.values()) and any('error' in h for h in self.history): status='technical failure'
        elif pass_limited or self.work_possible() or self.failed or any(not x['complete'] for x in self.coverage.values()): status='coverage limited'
        else: status='insufficient evidence'
        return status,list(range(start,len(self.history)))
