"""Strategy-driven execution: agents choose, Python validates, collects and accounts."""
from __future__ import annotations
import asyncio
from time import monotonic
from datetime import datetime, timezone
from aia.agents.engine import compact
from aia.completion import CompletionContract, build_contract, objective_defaults, tuning_metrics
from aia.limits import HARD_LIMITS
from aia.discovery import SharedDiscovery, query_key
from aia.errors import AIAError, BudgetExceeded, CollectionError, EvidenceError, ConfigurationError
from aia.selection import candidates
from aia.state import EvidenceStore
from aia.strategy import Strategy, ManagerDecision, validate_review, CAPABILITIES
from aia.validation import validate_account, validate_collective
from aia.analysis.patterns import participation_patterns, reply_interactions

class Investigation:
    def __init__(self,settings,source,backend,resources,emit=lambda *a:None,checkpoint=lambda r:None,approve_plan=None):
        if settings.model_dump()!=resources.settings.model_dump():
            raise ConfigurationError('Investigation settings and enforced resource settings differ')
        self.settings,self.source,self.backend,self.resources=resources.settings,source,backend,resources
        self.store=EvidenceStore(self.settings,source.synthetic)
        self.emit_callback,self.checkpoint=emit,checkpoint
        self.approve_plan=approve_plan
        self.contract=None; self.completion_reason=None; self.completion_detail=""
        self.planned_ids=[]; self.attempted_ids=set(); self.progress_log=[]; self.no_progress=0
        self.initial_collection_requests=0; self.approval_seconds=0.0; self.approval_started=None
        self.strategy_usage=None; self.last_manager_usage=None; self.finalization_error=None
        self.discovery_completion=None; self.approved_contract=None; self.proposed_contract=None
        self.total_deadline=None; self.discovery_deadline=None; self.analysis_resource_errors=[]
        self.original=None; self.outcomes=[]; self.collective=None; self.collective_status='not run'
        self.stop_reason='Not started'; self.errors=[]; self.plan=None
        self.automatic_attempted=0; self.automatic_sufficient=0; self.replacements=0
        self.shared=SharedDiscovery(self); self.scan_targets=set(); self.manual=[]; self.pool=[]; self.eligible=[]
        self.position=0; self.reviewed={}; self.required_ids=[]; self.links_done=False
        self.excluded_accounts={k if k.startswith('youtube:') else 'youtube:'+k for k in settings.excluded_accounts}
        self.excluded_comments=set(settings.excluded_comments)
        self.manager_feedback=''; self.strategy_feedback=''; self.discovery_status='not started'; self.strategy_history=[]
        self.last_review_coverage=0; self.last_review_signature=None; self.review_coverage={}; self.review_final=set()

    def emit(self,role,event,message,target=None,details=None):
        self.emit_callback({'time':datetime.now(timezone.utc).isoformat(),'role':role,'event':event,
            'message':message,'target':target,'details':details or {},'usage':self.resources.snapshot()})

    def is_excluded(self,c):
        return c.account_key in self.excluded_accounts or c.key in self.excluded_comments or c.native_id in self.excluded_comments

    def additional(self,key):
        return tuple(r for r in self.store.records(accounts={key}) if self.original and r.comment.discussion_key!=self.original.discussion.key)

    def global_collection_exhausted(self):
        r,s=self.resources,self.settings
        return (r.cancelled.is_set() or r.provider_collection_blocked or r.daily_collection_blocked or r.collection_requests>=s.collection_limit or len(self.store.records())>=s.max_evidence)

    def new_outcome(self,account,included):
        result={'account':account.model_dump(mode='json'),'key':account.key,'origin':'user' if included else 'automatic',
            'status':'in progress','qualifying':'undetermined','target_met':False,'retired':False,'discovery':[],'errors':[],
            'assessment':None,'additional_comments':0,'additional_videos':0,'specialist_reviews':[],
            'evidence_floor_met':False,'review_current':False}
        self.outcomes.append(result)
        if not included: self.automatic_attempted+=1
        self.emit('manager','assignment','Included account admitted' if included else 'Agent-selected candidate admitted',account.key)
        return result

    def reviews_for(self,key):
        # Latest specialist evaluations carry the relevant observations to synthesis;
        # the full history stays in the report. Avoid repeated unbounded transcripts.
        o=next((o for o in self.outcomes if o['key']==key),None)
        if not o:return []
        latest={x['specialist']:x for x in o['specialist_reviews']}
        return list(latest.values())

    def refresh(self):
        for o in self.outcomes:
            rows=self.additional(o['key']); o['additional_comments']=len(rows)
            o['additional_videos']=len({r.comment.discussion_key for r in rows})
            o['evidence_floor_met']=not self.contract or (len(rows)>=self.contract.minimum_additional_comments and o['additional_videos']>=self.contract.minimum_additional_videos)
            latest={x['specialist']:x['review'] for x in self.reviews_for(o['key'])}
            if not self.plan or not all(role in latest for role in self.plan.specialists):continue
            if all(latest[role]['status']=='sufficient' for role in self.plan.specialists):
                o['status']='sufficient'
            elif any(latest[role]['status']=='low_relevance' for role in self.plan.specialists):
                o['status']='low relevance'
            else:o['status']='insufficient evidence'
            quals=[latest[role]['qualifying'] for role in (self.plan.qualifying_specialists or self.plan.specialists)]
            o['qualifying']='yes' if quals and all(q=='yes' for q in quals) else ('no' if 'no' in quals else 'undetermined')
            record_ids={r.evidence_id for r in self.store.records(accounts={o['key']})}
            o['review_current']=all(record_ids<=self.reviewed.get((o['key'],role),set()) for role in self.plan.specialists)
            o['target_met']=o['status']=='sufficient' and o['review_current'] and o['evidence_floor_met'] and (self.plan.target_mode=='assessment' or o['qualifying']=='yes')
        self.automatic_sufficient=sum(o['origin']=='automatic' and o['status']=='sufficient' for o in self.outcomes)

    def qualified_count(self):
        return sum(o['origin']=='automatic' and o['target_met'] for o in self.outcomes)

    def pending_required(self):
        available=set(self.shared.available())
        return [v for v in self.required_ids if v in available]

    def available_for_objective(self):
        available=self.shared.available()
        if not self.contract:return available
        if self.contract.mode=='original_only':return []
        selected=set(self.planned_ids)
        # Only successful in-scope selections occupy a coverage slot. Failed
        # attempts occupy a slot but never count as complete coverage.
        occupied=selected-self.shared.excluded
        room=max(0,self.contract.discussion_target-len(occupied))
        existing=[v for v in available if v in selected]
        if self.contract.mode=='fixed_coverage' and self.plan.initial_method=='uploads':
            # Consecutive uploads are frozen as the intended window. Never
            # silently substitute a different video for a failed discussion.
            return [v for v in self.planned_ids if v in available]
        new=[v for v in available if v not in selected] if room else []
        return list(dict.fromkeys(existing+new))

    def coverage_progress(self):
        c=self.contract
        planned=list(dict.fromkeys(self.planned_ids))
        occupied=[v for v in planned if v not in self.shared.excluded]
        examined=[v for v in occupied if v in self.shared.coverage and
                  (self.shared.coverage[v].get('examined',0) or self.shared.coverage[v].get('complete'))]
        complete=[v for v in occupied if self.shared.coverage.get(v,{}).get('complete',False)]
        terminal=[v for v in occupied if v in self.shared.failed or (v in self.shared.coverage and not self.shared.coverage[v].get('can_continue',False))]
        # A fixed upload window includes inaccessible/excluded IDs as gaps.
        if c and c.mode=='fixed_coverage' and self.plan.initial_method=='uploads':
            terminal.extend(v for v in planned if v in self.shared.excluded)
        included=[o for o in self.outcomes if o['origin']=='user']
        target=c.discussion_target if c else 0
        coverage_met=bool(c and (c.mode=='original_only' or len(terminal)>=target))
        if c and c.full_coverage and c.mode!='original_only':
            coverage_complete=coverage_met and len(complete)>=target
        else:
            coverage_complete=coverage_met and (c.mode=='original_only' or len(examined)>=target)
        if c and self.plan.initial_method=='uploads' and self.shared.upload_limitations:
            coverage_complete=False
        automatic_met=self.qualified_count()>=self.settings.automatic_target
        included_met=all(o['target_met'] for o in included)
        return {'mode':c.mode if c else None,'discussion_target':target,'planned_video_ids':planned,
            'attempted_video_ids':sorted(self.attempted_ids),'terminal_video_ids':list(dict.fromkeys(terminal)),
            'examined_video_ids':examined,'complete_video_ids':complete,'pending_video_ids':[v for v in planned if v not in terminal],
            'coverage_boundary_reached':coverage_met,'coverage_objective_met':coverage_complete,
            'automatic_target':self.settings.automatic_target,'automatic_target_met':self.qualified_count(),
            'automatic_objective_met':automatic_met,'included_accounts':len(included),
            'included_target_met':sum(o['target_met'] for o in included),'included_objective_met':included_met,
            'account_objectives_met':automatic_met and included_met,
            'search_topics_attempted':len(self.shared.queries),'search_pages_by_topic':dict(self.shared.search_pages),
            'search_topics_target':c.search_topics if c else 0,'search_pages_per_topic':c.search_pages_per_topic if c else 0,
            'no_progress_actions':self.no_progress}

    def objective_boundary(self):
        """Task boundaries are independent of resource counters."""
        if not self.contract:return None
        p=self.coverage_progress()
        if self.contract.mode=='original_only':return 'original_scope_completed'
        if self.contract.mode=='evidence_or_coverage' and p['account_objectives_met']:
            return 'objectives_achieved'
        if p['coverage_boundary_reached']:
            return 'coverage_completed' if p['coverage_objective_met'] else 'coverage_incomplete'
        return None

    def stop_discovery(self,reason,detail):
        self.completion_reason=reason; self.completion_detail=detail
        self.discovery_status=detail; self.stop_reason=detail
        self.discovery_completion=self.coverage_progress()

    def progress_signature(self):
        return (len(self.shared.offered),len(self.shared.failed),len(self.shared.excluded),
            len(self.shared.coverage),sum(c.get('examined',0) for c in self.shared.coverage.values()),
            sum(c.get('top_level_pages',0)+c.get('reply_pages',0) for c in self.shared.coverage.values()),
            sum(not c.get('can_continue',False) for c in self.shared.coverage.values()),
            len(self.store.records()),len(self.outcomes),sum(len(o['specialist_reviews']) for o in self.outcomes),
            sum(bool(o['retired']) for o in self.outcomes))

    @staticmethod
    def usage_delta(before,after):
        keys=('search_requests','collection_requests','model_requests','input_tokens','output_tokens','elapsed_seconds','hosted_web_search_calls')
        return {k:round(after.get(k,0)-before.get(k,0),2) for k in keys}

    def discovery_blocked_by_resources(self):
        s,r=self.settings,self.resources
        if self.global_collection_exhausted() or r.discovery_stop:return True
        if len(self.store.bundles())>=s.max_videos and any(v not in self.shared.coverage and v not in self.shared.failed and v not in self.shared.excluded for v in self.shared.offered):return True
        if 'search' in self.plan.methods and not self.shared.can_search():
            if len(self.shared.queries)<self.contract.search_topics or any(self.shared.search_pages.get(k,0)<self.contract.search_pages_per_topic for k in self.shared.search_tokens):return True
        return False

    def log_operation(self,d,before,signature):
        after=self.resources.snapshot(); changed=self.progress_signature()!=signature
        self.no_progress=0 if changed else self.no_progress+1
        keys=('search_requests','collection_requests','model_requests','input_tokens','output_tokens','elapsed_seconds','hosted_web_search_calls')
        coverage=self.coverage_progress()
        counts={k:(len(v) if isinstance(v,list) else v) for k,v in coverage.items()}
        self.progress_log.append({'operation':d.action,'rationale':d.rationale,'changed_progress':changed,
            'manager_decision_usage':self.last_manager_usage,
            'resource_delta':{k:round(after.get(k,0)-before.get(k,0),2) for k in keys},
            'coverage':counts})
        self.last_manager_usage=None

    def account_by_key(self,key):
        return next(a for a in self.manual+self.pool if a.key==key)

    def review_signature(self):
        return (len(self.outcomes),len(self.store.records()),sum(c.get('examined',0) for c in self.shared.coverage.values()),len(self.shared.failed))

    async def review_accounts(self,*,final=False,force=False):
        if not self.plan:return
        changed=False
        for o in self.outcomes:
            account=self.account_by_key(o['key']); records=self.store.records(accounts={account.key})
            if not records:continue
            for role in dict.fromkeys(self.plan.specialists):
                key=(account.key,role); seen=self.reviewed.setdefault(key,set())
                unseen=[r for r in records if r.evidence_id not in seen]
                # Re-evaluate unchanged text once at the final coverage boundary if coverage
                # advanced since the last review. This is not a repeated API collection.
                coverage_stamp=(len(self.shared.coverage),sum(c.get('examined',0) for c in self.shared.coverage.values()))
                coverage_only=final and key not in self.review_final and self.review_coverage.get(key)!=coverage_stamp and bool(seen)
                if not unseen and not coverage_only:continue
                if not (final or force or len(unseen)>=self.plan.review_batch_comments):continue
                # Give the specialist new records first, plus prior reviewed material for comparisons.
                # If a packet is too large, process remaining unseen records in successive packets.
                while unseen or coverage_only:
                    self.resources.check()
                    previous=self.reviews_for(account.key)
                    ordered=tuple(unseen)+tuple(r for r in records if r.evidence_id in seen)
                    self.emit(role,'assignment','Evaluate evidence against investigation criteria',account.key,{'new_records':len(unseen)})
                    try:
                        out,visible,urls=await self.backend.review(self,account,role,ordered,previous,final=final)
                        try:validate_review(out,self,account.key,visible,role,urls)
                        except EvidenceError as exc:
                            out,visible,urls=await self.backend.review(self,account,role,ordered,previous,final=final,repair=str(exc))
                            validate_review(out,self,account.key,visible,role,urls)
                        fresh={r.evidence_id for r in unseen}&visible
                        if not fresh and not coverage_only:raise EvidenceError('Specialist did not receive any unreviewed evidence')
                        seen.update(visible); self.review_coverage[key]=coverage_stamp
                        if final:self.review_final.add(key)
                        coverage_only=False
                        changed=True
                        o['specialist_reviews'].append({'specialist':role,'review':out.model_dump(mode='json'),
                            'reviewed_evidence_ids':sorted(visible),'new_evidence_count':len(fresh),'coverage_at_review':list(coverage_stamp),'source_urls_returned':sorted(urls)})
                        self.emit(role,'completed',out.status+' / '+out.qualifying,account.key)
                    except BudgetExceeded:raise
                    except AIAError as exc:
                        changed=True
                        o['errors'].append(role+': '+str(exc)); self.emit(role,'tool_error',str(exc),account.key)
                        break
                    unseen=[r for r in records if r.evidence_id not in seen]
        self.refresh()
        if force or final:
            self.last_review_signature=self.review_signature(); self.last_review_coverage=len(self.shared.coverage)
        if changed or force or final:self.checkpoint(self.report())

    def admit_replacements(self,*,final=False,retained_only=False):
        """A negative assessment is retained. Admit new accounts only for unmet slots."""
        if not self.plan or self.position>=len(self.pool):return False
        if self.plan.initial_method!='original_only' and not any(c.get('examined',0) or c.get('complete') for c in self.shared.coverage.values()):return False
        if self.plan.initial_method=='original_only' and not any(o['specialist_reviews'] for o in self.outcomes):return False
        active=sum(o['origin']=='automatic' and not o['target_met'] and not o['retired'] and
            (o['status'] in {'in progress','insufficient evidence'} or (o['status']=='sufficient' and (not o.get('review_current') or not o.get('evidence_floor_met') or self.plan.target_mode=='assessment' or o['qualifying']=='undetermined')))
            for o in self.outcomes)
        # At the end of available meaningful coverage, unresolved slots can be filled from
        # the pre-scanned bounded pool without discarding existing accounts or rescanning.
        slots=max(0,self.settings.automatic_target-self.qualified_count()-(0 if final else active))
        count=0
        while count<slots and self.position<len(self.pool):
            account=self.pool[self.position]; self.position+=1
            if retained_only and self.plan.initial_method!='original_only' and not self.additional(account.key):continue
            self.replacements+=1; self.new_outcome(account,False); count+=1
        return bool(count)

    def manager_state(self):
        s=self.settings; r=self.resources; available=self.available_for_objective(); pending=self.pending_required()
        state={'strategy':self.plan.model_dump(mode='json'),'objective':s.instructions,'capabilities':CAPABILITIES,
            'completion_contract':self.contract.model_dump(mode='json') if self.contract else None,'completion_progress':self.coverage_progress(),
            'included_effort':s.included_effort,'target':s.automatic_target,'target_met':self.qualified_count(),
            'candidate_ceiling':s.maximum_candidates,'remaining_candidate_pool':len(self.pool)-self.position,
            'remaining':{'collection':max(0,s.collection_limit-r.collection_requests),'search':max(0,s.search_limit-r.search_requests),
                'model_requests_before_reserve':max(0,s.model_requests-s.analysis_reserve-r.model_requests),
                'discovery_minutes':round(r.discovery_time_left()/60,2),'input_tokens':max(0,s.input_tokens-r.input_tokens),'output_tokens':max(0,s.output_tokens-r.output_tokens)},
            'scope_summary':{k:v for k,v in self.shared.summary().items() if k!='unscanned_video_ids'},
            'required_remaining':pending,'required_not_completed':[v for v in self.required_ids if not self.shared.coverage.get(v,{}).get('complete',False)],
            'can_search':'search' in self.plan.methods and self.shared.can_search() and len(self.store.bundles())<s.max_videos and len(self.shared.queries)<self.contract.search_topics and not pending,
            'search_next_queries':[self.shared.search_texts[k] for k in self.shared.search_tokens if 'search' in self.plan.methods and len(self.store.bundles())<s.max_videos and self.shared.can_search() and self.shared.search_pages.get(k,0)<self.contract.search_pages_per_topic and not pending],
            'can_extend_uploads':'uploads' in self.plan.methods and not self.shared.uploads_done and self.shared.upload_count<self.contract.discussion_target and len(self.store.bundles())<s.max_videos and not pending,
            'upload_count':self.shared.upload_count,'links_done':self.links_done,
            'attempted_queries':[h['query'] for h in self.shared.history if 'query' in h],
            'recent_operations':self.shared.history[-12:],'validation_feedback':self.manager_feedback,
            'accounts':[{'key':o['key'],'included':o['origin']=='user','status':o['status'],'qualifying':o['qualifying'],
                'target_met':o['target_met'],'retired':o['retired'],'review_current':o.get('review_current',False),'additional_comments':o['additional_comments'],'additional_videos':o['additional_videos'],
                'reviews':[{'specialist':x['specialist'],'status':x['review']['status'],'qualifying':x['review']['qualifying'],
                    'summary':x['review']['summary'],'gaps':x['review']['gaps']} for x in self.reviews_for(o['key'])]} for o in self.outcomes],
            'available_videos':[]}
        # The manager can compare multiple topical avenues before selecting discussions.
        # Finite topic/page objectives independently bound exploration.
        if self.source.synthetic and hasattr(self.source,'bundles') and set(self.source.bundles)-{self.original.discussion.native_id}<=set(self.shared.offered):
            state['can_search']=False; state['search_next_queries']=[]
        # Send only eligible IDs; full required sequence remains visible even if descriptions are omitted.
        used=len(compact(state)); room=s.context_chars-256
        for vid in dict.fromkeys(pending+available):
            v=self.shared.offered[vid]; c=self.shared.coverage.get(vid,{})
            row={'id':vid,'title':v['title'],'description':v.get('description','')[:1500],'published_at':v.get('published_at'),'channel_id':v.get('channel_id'),
                 'examined':c.get('examined',0),'matching_comments':c.get('matching_comments',0),'required':vid in pending,
                 'top_level_exhausted':c.get('top_level_exhausted',False),'unexamined_replies':c.get('unexamined_replies_in_seen_threads',0)}
            if used+len(compact(row))+1>room:break
            state['available_videos'].append(row); used+=len(compact(row))+1
        return state

    def validate_action(self,d,state):
        if not d.rationale.strip():raise EvidenceError('Manager action needs a rationale')
        if d.action in {'uploads','search','links'} and d.action not in self.plan.methods:raise EvidenceError('Operation is outside approved strategy methods')
        pending=self.pending_required()
        if pending and d.action not in {'scan','review','replace'}:raise EvidenceError('Complete the required upload coverage before changing discovery')
        if d.action=='scan':
            allowed={v['id'] for v in state['available_videos']}
            if not d.video_ids or len(set(d.video_ids))!=len(d.video_ids) or not set(d.video_ids)<=allowed:
                raise EvidenceError('Select only distinct available video IDs supplied to the manager')
            occupied=set(self.planned_ids)-self.shared.excluded
            if len(occupied|set(d.video_ids))>self.contract.discussion_target:raise EvidenceError('Scan selection exceeds remaining discussion coverage slots')
            if pending and d.video_ids!=pending[:len(d.video_ids)]:raise EvidenceError('Scan the next consecutive required videos in order')
        if d.action=='search' and (not state['can_search'] or not query_key(d.query) or query_key(d.query[:250]) in self.shared.queries):
            raise EvidenceError('Search is unavailable or query was already attempted')
        if d.action=='search_next' and (query_key(d.query[:250]) not in {query_key(q) for q in state['search_next_queries']}):
            raise EvidenceError('Search continuation requires an available previous query with a next page')
        if d.action=='uploads' and (not state['can_extend_uploads'] or not self.shared.upload_count<d.upload_count<=self.contract.discussion_target):
            raise EvidenceError('Upload extension must increase the cumulative target')
        if d.action=='replace':
            eligible={o['key'] for o in self.outcomes if o['origin']=='automatic' and not o['retired'] and not o['target_met']}
            if (not self.shared.coverage and self.plan.initial_method!='original_only') or self.qualified_count()>=self.settings.automatic_target or self.position>=len(self.pool) or not d.candidate_keys or not set(d.candidate_keys)<=eligible:
                raise EvidenceError('Replacement requires an attempted scan, remaining candidate slots and nonqualifying agent-selected accounts')
        if d.action=='finish' and not self.objective_boundary():
            raise EvidenceError('Completion contract not yet met. Continue approved work or report a genuine execution failure; do not finish based on a rationale alone.')
        if d.action=='links' and self.links_done:raise EvidenceError('Description links were already offered')
        if d.action=='review' and self.last_review_signature==self.review_signature():raise EvidenceError('No changed evidence or coverage to review')

    async def scan_ids(self,ids):
        allowed=set(self.available_for_objective())
        room=max(0,self.contract.discussion_target-len(set(self.planned_ids)-self.shared.excluded))
        selected=set(self.planned_ids)
        ids=[v for v in ids if v in allowed]
        new_ids=[v for v in ids if v not in selected][:room]
        ids=[v for v in ids if v in selected or v in new_ids]
        self.planned_ids=list(dict.fromkeys(self.planned_ids+ids))
        if self.plan.full_coverage:self.required_ids=list(dict.fromkeys(self.required_ids+ids))
        if hasattr(self.source,'prefetch'):
            try:await self.source.prefetch(ids)
            except BudgetExceeded:raise
            except CollectionError as exc:
                # A failed metadata batch is a real coverage gap, not permission to
                # repeatedly issue the same unsuccessful request. Preserve completed cache entries.
                failed=[v for v in ids if v not in getattr(self.source,'metadata',{})]
                for vid in failed:
                    self.attempted_ids.add(vid);self.shared.failed.add(vid)
                    self.shared.record({'video':vid,'error':'Metadata prefetch: '+str(exc)})
                ids=[v for v in ids if v not in failed]
        for vid in ids:
            if vid not in self.shared.available():continue
            self.resources.check_discovery(); self.resources.tool_calls+=1
            self.attempted_ids.add(vid)
            self.emit('discovery','tool_start','Scan discussion',details={'video':vid})
            before_scan=self.progress_signature()
            try:
                await self.shared.scan(vid)
                if self.progress_signature()==before_scan and vid in self.shared.available():
                    raise CollectionError('Scan made no measurable progress')
            except BudgetExceeded:raise
            except AIAError as exc:
                self.shared.failed.add(vid); self.shared.record({'video':vid,'error':str(exc)})
                self.emit('discovery','tool_error',str(exc),details={'video':vid})
            # Review meaningful new evidence even within a very large discussion.
            await self.review_accounts(); self.admit_replacements()
            # Complete this video before moving on for a consecutive full-coverage strategy.
            while self.plan.full_coverage and vid in self.shared.available():
                self.resources.check_discovery(); self.resources.tool_calls+=1
                before_scan=self.progress_signature()
                try:
                    await self.shared.scan(vid)
                    if self.progress_signature()==before_scan and vid in self.shared.available():
                        raise CollectionError('Scan continuation made no measurable progress')
                except BudgetExceeded:raise
                except AIAError as exc:
                    self.shared.failed.add(vid); self.shared.record({'video':vid,'error':str(exc)});break
                await self.review_accounts(); self.admit_replacements()
            self.refresh()
            if len(self.shared.coverage)-self.last_review_coverage>=self.plan.review_interval_videos:
                await self.review_accounts(force=True); self.admit_replacements()
                if self.pending_required():break
            else:
                await self.review_accounts()
                self.admit_replacements()
            if self.objective_boundary():break
            if self.global_collection_exhausted():raise BudgetExceeded('Collection or evidence allowance exhausted')

    async def perform(self,d):
        before=self.resources.snapshot(); signature=self.progress_signature()
        try:return await self._perform(d)
        finally:
            self.log_operation(d,before,signature)
            self.checkpoint(self.report())

    async def _perform(self,d):
        self.shared.pass_number+=1
        self.strategy_history.append(d.model_dump(mode='json'))
        self.emit('manager','decision',d.rationale,details={'action':d.action})
        self.checkpoint(self.report())
        if d.action in {'search','search_next'}:await self.shared.search(d.query[:250],next_page=d.action=='search_next')
        elif d.action=='uploads':
            try:await self.shared.uploads(d.upload_count)
            finally:
                if self.plan.initial_method=='uploads' and self.contract.mode=='fixed_coverage':
                    self.planned_ids=list(dict.fromkeys(self.planned_ids+self.shared.upload_ids[:self.contract.discussion_target]))
                    if self.plan.full_coverage:self.required_ids=list(self.planned_ids)
        elif d.action=='links':self.links_done=True; self.shared.seed_links()
        elif d.action=='scan':await self.scan_ids(d.video_ids)
        elif d.action=='review':await self.review_accounts(force=True);self.admit_replacements()
        elif d.action=='replace':
            for o in self.outcomes:
                if o['key'] in d.candidate_keys:
                    o['retired']=True; o['replacement_reason']=d.rationale
            self.admit_replacements()
        elif d.action=='finish':
            reason=self.objective_boundary()
            if not reason:raise EvidenceError('Completion objective not reached')
            self.stop_discovery(reason,d.rationale);return False
        return True

    async def review_plan_with_user(self):
        timers=[t for t in (self.total_deadline,self.discovery_deadline) if t is not None]
        deadlines=[t.when() for t in timers]
        for t in timers:t.reschedule(None)
        start=monotonic(); self.approval_started=start
        self.resources.pause_clock()
        self.emit('strategist','approval_requested','Review proposed completion criteria before collection')
        try:
            revised=await self.approve_plan(self.plan,self.contract)
            approved=CompletionContract.model_validate(revised.model_dump() if isinstance(revised,CompletionContract) else revised)
            if approved.mode!=self.contract.mode or approved.full_coverage!=self.contract.full_coverage:
                raise ConfigurationError('Approval cannot change the strategy method or coverage mode')
            if 'search' not in self.plan.methods and (approved.search_topics or approved.search_pages_per_topic):
                raise ConfigurationError('Search objectives are not part of the proposed strategy')
            if 'search' in self.plan.methods and not (approved.search_topics and approved.search_pages_per_topic):
                raise ConfigurationError('Search strategy requires positive exploration objectives')
            self.contract=approved
        finally:
            elapsed=monotonic()-start; self.approval_seconds+=elapsed
            self.resources.resume_clock(); self.approval_started=None
            for t,deadline in zip(timers,deadlines):t.reschedule(deadline+elapsed if deadline is not None else None)
        self.emit('strategist','approved','Completion criteria approved by user',details=self.contract.model_dump(mode='json'))

    async def discover(self):
        self.resources.set_phase('discovery')
        self.emit('strategist','assignment','Design objective-specific investigation strategy')
        by_key={a.key:a for a in self.eligible}
        strategy_before=self.resources.snapshot()
        for attempt in range(2):
            try:
                result=await self.backend.strategy(self)
                plan=Strategy.model_validate(result.model_dump() if isinstance(result,Strategy) else result)
                if not set(plan.candidate_priority)<=set(by_key):raise EvidenceError('Strategist selected an unknown or excluded candidate')
                self.contract=build_contract(self.settings,plan)
                self.plan=plan;break
            except (ValueError,EvidenceError) as exc:
                self.strategy_feedback='Invalid structured strategy: '+str(exc)
                self.emit('strategist','repair','Correct invalid strategy')
                if attempt:raise EvidenceError('Strategist could not produce a valid strategy') from None
        self.strategy_usage=self.usage_delta(strategy_before,self.resources.snapshot())
        self.proposed_contract=self.contract.model_dump(mode='json')
        self.checkpoint(self.report())
        if self.approve_plan:
            await self.review_plan_with_user()
        self.approved_contract=self.contract.model_dump(mode='json')
        ranked=[by_key[k] for k in self.plan.candidate_priority]+[a for a in self.eligible if a.key not in self.plan.candidate_priority]
        self.pool=ranked[:self.settings.maximum_candidates] if self.settings.automatic_target else []
        self.scan_targets={a.key for a in self.manual+self.pool}
        self.position=min(self.settings.automatic_target,len(self.pool))
        for a in self.pool[:self.position]:self.new_outcome(a,False)
        self.emit('strategist','completed','Strategy ready',details={'methods':self.plan.methods,'scope':self.plan.scope})
        self.checkpoint(self.report())
        # The plan determines the first collection operation. No implicit topical search.
        d=ManagerDecision(action='review' if self.plan.initial_method=='original_only' else self.plan.initial_method,query=self.plan.queries[0] if self.plan.initial_method=='search' else '',
            video_ids=[],upload_count=self.contract.discussion_target if self.plan.initial_method=='uploads' else 0,candidate_keys=[],rationale='Execute strategist’s initial discovery stage')
        try:await self.perform(d)
        except CollectionError as exc:
            self.manager_feedback=str(exc)
            if d.action=='uploads':self.shared.uploads_done=True
        except BudgetExceeded as exc:
            if self.global_collection_exhausted():raise
            self.manager_feedback=str(exc)
        while True:
            self.refresh()
            boundary=self.objective_boundary()
            if boundary:
                self.stop_discovery(boundary,{'objectives_achieved':'Account objectives achieved',
                    'coverage_completed':'Planned discussion coverage completed',
                    'coverage_incomplete':'Planned discussion window attempted with coverage gaps',
                    'original_scope_completed':'Original discussion evaluated'}[boundary]);break
            self.resources.check_discovery()
            if self.global_collection_exhausted():raise BudgetExceeded('Collection or evidence allowance exhausted')
            state=self.manager_state()
            # A finite objective scope can be exhausted even with ample API allowance.
            if not self.available_for_objective() and not state['can_search'] and not state['search_next_queries'] and not state['can_extend_uploads'] and ('links' not in self.plan.methods or self.links_done):
                resource_blocked=self.discovery_blocked_by_resources()
                self.stop_discovery('resource_limited' if resource_blocked else 'coverage_exhausted',
                    'Available objective coverage exhausted' if not resource_blocked else 'Available discovery blocked by a resource safeguard');break
            unused_planned=any(query_key(q[:250]) not in self.shared.queries for q in self.plan.queries) and state['can_search']
            if self.no_progress>=3 and not self.available_for_objective() and not unused_planned and not state['search_next_queries'] and not state['can_extend_uploads']:
                self.stop_discovery('no_progress','Three consecutive discovery operations yielded no meaningful progress');break
            # Required sequential window is executed in bounded groups of videos; the manager
            # reviews real progress and may request analysis, but cannot skip the approved window.
            self.emit('manager','assignment','Choose next investigative operation')
            manager_before=self.resources.snapshot()
            for attempt in range(2):
                state=self.manager_state()
                try:
                    raw=await self.backend.manage(self,state)
                    d=ManagerDecision.model_validate(raw.model_dump() if isinstance(raw,ManagerDecision) else raw)
                    self.validate_action(d,state);break
                except (ValueError,EvidenceError) as exc:
                    self.manager_feedback=str(exc);self.emit('manager','repair','Correct invalid manager action')
                    if attempt:
                        visible_ids={v['id'] for v in state['available_videos']}
                        pending=[v for v in (self.pending_required() or self.available_for_objective()) if v in visible_ids]
                        if pending:
                            room=max(0,self.contract.discussion_target-len(set(self.planned_ids)-self.shared.excluded))
                            selected=set(self.planned_ids); existing=[v for v in pending if v in selected]
                            ids=(existing+[v for v in pending if v not in selected][:room])[:self.plan.review_interval_videos]
                            d=ManagerDecision(action='scan',query='',video_ids=ids,upload_count=0,candidate_keys=[],rationale='Continue approved coverage after invalid manager actions')
                        elif state['can_search'] and (unused:=[q for q in self.plan.queries if query_key(q[:250]) not in self.shared.queries]):
                            d=ManagerDecision(action='search',query=unused[0],video_ids=[],upload_count=0,candidate_keys=[],rationale='Use another approved query after invalid manager actions')
                        elif state['search_next_queries']:
                            d=ManagerDecision(action='search_next',query=state['search_next_queries'][0],video_ids=[],upload_count=0,candidate_keys=[],rationale='Continue available search page after invalid manager actions')
                        elif state['can_extend_uploads']:
                            d=ManagerDecision(action='uploads',query='',video_ids=[],upload_count=self.contract.discussion_target,candidate_keys=[],rationale='Complete approved upload enumeration')
                        elif 'links' in self.plan.methods and not self.links_done:
                            d=ManagerDecision(action='links',query='',video_ids=[],upload_count=0,candidate_keys=[],rationale='Offer approved description links')
                        else:raise EvidenceError('Manager could not produce a valid next action') from None
            self.last_manager_usage=self.usage_delta(manager_before,self.resources.snapshot())
            self.manager_feedback=''
            try:
                if not await self.perform(d):break
            except CollectionError as exc:
                self.manager_feedback=str(exc)
                # A broken upload enumerator cannot be retried indefinitely with larger counts.
                if d.action=='uploads': self.shared.uploads_done=True
            except BudgetExceeded as exc:
                if self.global_collection_exhausted() or self.resources.discovery_stop:raise
                self.manager_feedback=str(exc)
                if d.action not in {'search','search_next'}:raise
        self.stop_reason=self.discovery_status

    async def execute(self,identifier,preview=None):
        s=self.settings
        try:
            async with asyncio.timeout(s.timeout_seconds) as self.total_deadline:
                if not self.source.synthetic and not s.instructions.strip():raise ConfigurationError('What do you want to find? is required')
                self.emit('collection','assignment','Load original discussion')
                bundle=preview or await self.source.sample(identifier,s.initial_comments,s.initial_reply_requests)
                if bundle.discussion.native_id!=identifier:raise CollectionError('Loaded video mismatch')
                self.manual,automatic=candidates(bundle,s)
                self.original=self.store.add(bundle.model_copy(update={'comments':tuple(c for c in bundle.comments if not self.is_excluded(c))}))
                self.initial_collection_requests=self.resources.collection_requests
                self.eligible=automatic if s.automatic_target else []
                for a in self.manual:self.new_outcome(a,True)
                self.emit('collection','completed',f'{len(self.original.comments)} initial comments available')
                self.checkpoint(self.report())
                if not self.manual and not self.eligible:self.stop_discovery('no_candidates','No investigation candidates selected')
                else:
                    try:
                        async with asyncio.timeout(self.resources.discovery_time_left()) as self.discovery_deadline:await self.discover()
                    except (BudgetExceeded,TimeoutError) as exc:
                        self.resources.discovery_stop=str(exc) or 'Protected analysis time reached'
                        self.stop_discovery('resource_limited','Discovery allowance reached: '+self.resources.discovery_stop)
                    except AIAError as exc:
                        self.errors.append(str(exc)); self.stop_discovery('execution_error','Discovery stopped: '+str(exc))
                    if not self.resources.cancelled.is_set() and self.plan and self.approved_contract:
                        self.resources.set_phase('analysis')
                        self.resources.collective_expected=self.plan.final_collective and len(self.outcomes)>=2
                        self.emit('orchestrator','phase','Review retained evidence and finalize assessments')
                        try:
                            await self.review_accounts(final=True)
                            # Do not replace solely because an operational failure prevented assessment.
                            if not self.errors and not (not self.shared.coverage and any('error' in h for h in self.shared.history)):
                                retained_only=bool(self.global_collection_exhausted() or self.resources.discovery_stop)
                                while self.admit_replacements(final=True,retained_only=retained_only):await self.review_accounts(final=True)
                        except BudgetExceeded as exc:self.errors.append('Final evidence review: '+str(exc)); self.analysis_resource_errors.append(str(exc))
                        await self.analyze()
        except (TimeoutError,asyncio.CancelledError):
            self.stop_reason='Cancelled' if self.resources.cancelled.is_set() else 'Time budget exhausted'
        except BudgetExceeded as exc:
            self.stop_reason=str(exc); self.errors.append(str(exc))
            if self.resources.phase=='analysis':self.analysis_resource_errors.append(str(exc))
            else:self.completion_reason='resource_limited'
        except AIAError as exc:
            self.stop_reason=str(exc);self.errors.append(str(exc));self.finalization_error=str(exc)
        except Exception as exc:
            self.stop_reason='Unexpected execution failure: '+type(exc).__name__; self.errors.append(self.stop_reason);self.finalization_error=self.stop_reason
        if self.resources.cancelled.is_set():self.stop_reason='Cancelled'; self.completion_reason='cancelled'
        elif self.stop_reason=='Time budget exhausted':
            if self.resources.phase=='analysis':self.analysis_resource_errors.append(self.stop_reason)
            else:self.completion_reason='resource_limited'
        elif not self.completion_reason:self.completion_reason='execution_error'
        if not self.completion_detail:self.completion_detail=self.stop_reason
        self.refresh()
        for o in self.outcomes:
            if o['status']=='in progress':o['status']='interrupted' if self.resources.cancelled.is_set() else ('not evaluated' if not o['specialist_reviews'] else 'insufficient evidence')
            if not o.get('analysis_status'):o['analysis_status']='not requested' if self.plan and not self.plan.final_individual else 'not run'
        if self.plan and self.stop_reason not in {'Cancelled','Time budget exhausted'} and self.settings.automatic_target:
            self.stop_reason+=f' (agent-selected target: {self.qualified_count()}/{self.settings.automatic_target})'
        self.resources.set_phase('finished'); self.emit('orchestrator','finished',self.stop_reason)
        report=self.report(); self.checkpoint(report);return report

    async def analyze(self):
        s=self.settings
        accepted=[o for o in self.outcomes if o['status']=='sufficient' or o['origin']=='user']
        self.resources.collective_expected=self.plan.final_collective and len(accepted)>=2
        for o in accepted if self.plan.final_individual else []:
            self.resources.check()
            key=o['key']; account=self.account_by_key(key)
            self.emit('individual','assignment','Synthesize account evidence',key)
            try:
                async with asyncio.timeout(self.resources.individual_time_left()):
                    output,visible=await self.backend.individual(self,account)
                    try:validate_account(output,key,self.store,visible)
                    except EvidenceError as exc:
                        self.emit('individual','repair','Correct invalid structured output',key)
                        output,visible=await self.backend.individual(self,account,repair=str(exc));validate_account(output,key,self.store,visible)
                    o['assessment']=output.model_dump(mode='json');o['analysis_status']='complete'
            except (AIAError,TimeoutError) as exc:
                o['analysis_status']='incomplete';o['errors'].append(str(exc) or 'Individual time allowance reached')
                if isinstance(exc,(BudgetExceeded,TimeoutError)):self.analysis_resource_errors.append(str(exc) or 'Individual time allowance reached')
            self.emit('individual','completed',o['analysis_status'],key);self.checkpoint(self.report())
        targets={o['key'] for o in accepted}
        if len(targets)<2 or not self.plan.final_collective:return
        self.collective_status='incomplete';self.emit('collective','assignment','Synthesize collective evidence')
        try:
            output,visible=await self.backend.collective(self,targets)
            try:validate_collective(output,targets,self.store,visible)
            except EvidenceError as exc:
                self.emit('collective','repair','Correct invalid structured output')
                output,visible=await self.backend.collective(self,targets,repair=str(exc))
                try:validate_collective(output,targets,self.store,visible)
                except EvidenceError as second:
                    output,visible=await self.backend.collective(self,targets,repair='SUMMARY ONLY: '+str(second)+'. Return no findings; summarize available evidence and gaps.')
                    validate_collective(output,targets,self.store,visible)
                    if output.findings:raise EvidenceError('Summary-only repair returned findings')
                    self.collective_status='summary only after repair'
            self.collective=output.model_dump(mode='json')
            if self.collective_status=='incomplete':self.collective_status='complete'
        except AIAError as exc:
            self.errors.append('Collective: '+str(exc))
            if isinstance(exc,BudgetExceeded):self.analysis_resource_errors.append(str(exc))
        self.emit('collective','completed',self.collective_status)
    def limiting_resources(self):
        r,s=self.resources,self.settings
        limits=[]
        if r.collection_requests>=s.collection_limit: limits.append('collection request allowance')
        if s.search_limit and r.search_requests>=s.search_limit: limits.append('search request allowance')
        if r.provider_collection_blocked: limits.append('YouTube provider collection quota')
        if r.provider_search_blocked: limits.append('YouTube provider search quota')
        if r.daily_collection_blocked: limits.append('application daily collection safeguard')
        if r.daily_search_blocked: limits.append('application daily search safeguard')
        if len(self.store.records())>=s.max_evidence: limits.append('retained evidence allowance')
        if len(self.store.bundles())>=s.max_videos: limits.append('stored video allowance')
        if r.discovery_stop: limits.append(r.discovery_stop)
        if r.discovery_model_blocked: limits.append('discovery model allowance or reserve')
        if r.model_requests>=s.model_requests: limits.append('model request allowance')
        if r.input_tokens+r.unresolved_input_estimate>=s.input_tokens: limits.append('input token allowance')
        if r.output_tokens+r.unresolved_output_estimate>=s.output_tokens: limits.append('output token allowance')
        if any(not c.get('top_level_exhausted',False) and c.get('top_level_pages',0)>=s.followup_pages for c in self.shared.coverage.values()):limits.append('per-video top-level page safeguard')
        if any(c.get('unexamined_replies_in_seen_threads',0) and c.get('reply_pages',0)>=s.followup_reply_requests for c in self.shared.coverage.values()):limits.append('per-video reply safeguard')
        if r.cancelled.is_set(): limits.append('user cancellation')
        if r.elapsed()>=s.timeout_seconds: limits.append('overall time allowance')
        return list(dict.fromkeys(limits))

    def report(self):
        targets={r['key'] for r in self.outcomes}
        outcomes=[]
        for o in self.outcomes:
            extra=self.additional(o['key'])
            unreviewed={role:len({r.evidence_id for r in self.store.records(accounts={o['key']})}-self.reviewed.get((o['key'],role),set())) for role in self.plan.specialists} if self.plan else {}
            outcomes.append({**o,'unreviewed_evidence_by_specialist':unreviewed,'final_additional_comments':len(extra),'final_additional_videos':len({r.comment.discussion_key for r in extra})})
        rows=self.store.records(accounts=targets)
        original_rows=self.store.records(discussion=self.original.discussion.key) if self.original else ()
        parents={(r.comment.discussion_key,r.comment.parent_id) for r in rows if r.comment.parent_id}
        context=tuple(r for r in self.store.records() if (r.comment.discussion_key,r.comment.native_id) in parents)
        evidence={r.evidence_id:r for r in (*original_rows,*rows,*context)}
        patterns=participation_patterns(tuple(evidence.values()),targets,limit=20)
        report={'schema_version':6,'source':'synthetic' if self.source.synthetic else 'live YouTube API',
                'backend':self.backend.name,'model':getattr(self.backend,'model_name',None),'agent_models':getattr(self.backend,'models',{}),'settings':self.settings.model_dump(mode='json'),'application_hard_limits':HARD_LIMITS.as_dict(),
                'original':self.original.discussion.model_dump(mode='json') if self.original else None,
                'plan':self.plan.model_dump(mode='json') if self.plan else None,
                'stop_reason':self.stop_reason,'completion_reason':self.completion_reason,'completion_detail':self.completion_detail,
                'completion_contract':self.contract.model_dump(mode='json') if self.contract else None,
                'proposed_completion_contract':self.proposed_contract,'approved_completion_contract':self.approved_contract,
                'approval_wait_seconds':round(self.approval_seconds,2),'strategy_usage':self.strategy_usage,'analysis_resource_errors':self.analysis_resource_errors,
                'objective_defaults':objective_defaults(self.settings),'completion_progress':self.coverage_progress(),
                'discovery_completion':self.discovery_completion,'progress_log':self.progress_log,
                'initial_collection_requests':self.initial_collection_requests,'limiting_resources':self.limiting_resources(),'errors':self.errors,'automatic_attempted':self.automatic_attempted,
                'automatic_sufficient':self.automatic_sufficient,'agent_selected_target_met':self.qualified_count(),'replacements':self.replacements,
                'outcomes':outcomes,'strategy_decisions':self.strategy_history,'required_video_ids':self.required_ids,'required_coverage_complete':bool(self.required_ids) and all(self.shared.coverage.get(v,{}).get('complete',False) for v in self.required_ids) and not self.shared.upload_limitations and len(self.shared.upload_ids)>=self.shared.upload_count,'scan_eligible_accounts':len(self.scan_targets),'scan_eligible_account_keys':sorted(self.scan_targets),'discovery_summary':self.shared.summary(),'shared_discovery':self.shared.history,'collective':self.collective,'collective_status':self.collective_status,'usage':self.resources.snapshot(),
                'coverage':[{'video':b.discussion.model_dump(mode='json'),'sampled':len(b.comments),
                             'complete':b.complete,'limitations':b.limitations,'top_level':sum(c.parent_id is None for c in b.comments),'replies':sum(c.parent_id is not None for c in b.comments),
                             **self.shared.coverage.get(b.discussion.native_id,{})} for b in self.store.bundles()],
                'evidence':[r.model_dump(mode='json') for r in evidence.values()],
                'reply_interactions':reply_interactions(tuple(evidence.values()),targets),
                'participation':[{'accounts':p.account_keys,'videos':p.discussion_keys,'evidence_ids':p.evidence_ids} for p in patterns],
                'limitations':['Scans cover accessible returned pages only; missing matches do not establish absence or authenticity.',
                    'Follow-up scan targets include the bounded eligible replacement pool; reports assess admitted candidates only.',
                    'Coverage and specialist assessments are recorded separately; unevaluated evidence is identified in each account review.']}

        p=report['completion_progress']
        report['final_objectives_achieved']=bool(self.contract and p['account_objectives_met'] and (self.contract.mode!='fixed_coverage' or p['coverage_objective_met']))
        report['analysis_completion']={'individual_requested':bool(self.plan and self.plan.final_individual),
            'individual_eligible':sum(o['status']=='sufficient' or o['origin']=='user' for o in self.outcomes),
            'individual_completed':sum(o.get('analysis_status')=='complete' for o in self.outcomes),
            'collective_status':self.collective_status, 'resource_errors':self.analysis_resource_errors,'unexpected_error':self.finalization_error}
        a=report['analysis_completion']
        analysis_ok=(not a['individual_requested'] or a['individual_eligible']==a['individual_completed']) and (not self.plan or not self.plan.final_collective or a['individual_eligible']<2 or a['collective_status'] in {'complete','summary only after repair'})
        report['finalization_status']='resource_limited' if self.analysis_resource_errors else 'error' if self.finalization_error else 'complete' if self.resources.phase=='finished' and self.plan and self.approved_contract and analysis_ok else 'incomplete' if self.resources.phase=='finished' else 'in_progress'
        report['tuning_metrics']=tuning_metrics(report)
        return report
