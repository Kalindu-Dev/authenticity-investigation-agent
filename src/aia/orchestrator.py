"""Approved strategy -> deterministic discovery -> bounded semantic analysis."""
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
from aia.validation import validate_account, validate_collective, validate_finding
from aia.models import ReviewLevel, Confidence
from aia.analysis.patterns import participation_patterns, reply_interactions

class Investigation:
    def __init__(self,settings,source,backend,resources,emit=lambda *a:None,checkpoint=lambda r:None,approve_plan=None):
        if settings.model_dump()!=resources.settings.model_dump():
            raise ConfigurationError('Investigation settings and enforced resource settings differ')
        self.settings,self.source,self.backend,self.resources=resources.settings,source,backend,resources
        self.store=EvidenceStore(self.settings,source.synthetic,getattr(getattr(source,'client',None),'cache',None))
        self.emit_callback,self.checkpoint=emit,checkpoint
        self.approve_plan=approve_plan
        self.contract=None; self.current_target=0; self.completion_reason=None; self.completion_detail=""
        self.planned_ids=[]; self.attempted_ids=set(); self.progress_log=[]; self.no_progress=0
        self.initial_collection_requests=0; self.approval_seconds=0.0; self.approval_started=None
        self.strategy_usage=None; self.finalization_error=None
        self.discovery_completion=None; self.approved_contract=None; self.proposed_contract=None
        self.total_deadline=None; self.discovery_deadline=None; self.analysis_resource_errors=[]
        self.original=None; self.outcomes=[]; self.collective=None; self.collective_status='not run'
        self.stop_reason='Not started'; self.errors=[]; self.plan=None
        self.automatic_attempted=0; self.automatic_sufficient=0; self.replacements=0
        self.shared=SharedDiscovery(self); self.scan_targets=set(); self.manual=[]; self.pool=[]; self.eligible=[]
        self.reviewed={}; self.required_ids=[]; self.links_done=False
        self.excluded_accounts={k if k.startswith('youtube:') else 'youtube:'+k for k in settings.excluded_accounts}
        self.excluded_comments=set(settings.excluded_comments)
        self.strategy_feedback=''; self.discovery_status='not started'; self.strategy_history=[]

    def emit(self,role,event,message,target=None,details=None):
        details=dict(details or {})
        if event.startswith(('validation','repair')):
            invocation=getattr(self.backend,'last_invocation',{}).get((role,target))
            if invocation:details.setdefault('invocation_id',invocation)
        self.emit_callback({'time':datetime.now(timezone.utc).isoformat(),'role':role,'event':event,
            'message':message,'target':target,'details':details or {},'usage':self.resources.snapshot()})

    def is_excluded(self,c):
        return c.account_key in self.excluded_accounts or c.key in self.excluded_comments or c.native_id in self.excluded_comments

    def additional(self,key):
        return tuple(r for r in self.store.records(accounts={key}) if self.original and r.comment.discussion_key!=self.original.discussion.key)

    def global_collection_exhausted(self):
        r,s=self.resources,self.settings
        return (r.cancelled.is_set() or r.provider_collection_blocked or r.daily_collection_blocked or r.collection_requests>=s.collection_limit or self.store.count>=s.max_evidence)

    def new_outcome(self,account,included):
        result={'account':account.model_dump(mode='json'),'key':account.key,'origin':'user' if included else 'automatic',
            'status':'in progress','qualifying':'undetermined','target_met':False,'retired':False,'discovery':[],'errors':[],
            'assessment':None,'additional_comments':0,'additional_videos':0,'specialist_reviews':[],
            'evidence_floor_met':False,'review_current':False}
        self.outcomes.append(result)
        if not included: self.automatic_attempted+=1
        self.emit('executor','assignment','Included account admitted' if included else 'Agent-selected candidate admitted',account.key)
        return result

    def reviews_for(self,key):
        # Latest specialist evaluations carry the relevant observations to synthesis;
        # the full history stays in the report. Avoid repeated unbounded transcripts.
        o=next((o for o in self.outcomes if o['key']==key),None)
        if not o:return []
        latest={x['specialist']:x for x in o['specialist_reviews']}
        return list(latest.values())

    def evidence_counts(self, key):
        return self.store.counts(key,self.original.discussion.key if self.original else None)

    def floor_met(self,key):
        if not self.contract:return False
        comments,videos=self.evidence_counts(key)
        return self.store.has_account(key) and comments>=self.contract.minimum_additional_comments and videos>=self.contract.minimum_additional_videos

    def numeric_pool(self):
        return [a for a in self.pool if self.floor_met(a.key)]

    def numeric_objective(self):
        required=self.settings.automatic_target+self.contract.reserve_candidates
        return len(self.numeric_pool())>=required and all(self.floor_met(a.key) for a in self.manual)

    def refresh(self):
        for o in self.outcomes:
            o['additional_comments'],o['additional_videos']=self.evidence_counts(o['key'])
            o['evidence_floor_met']=self.floor_met(o['key'])
            if not o.get('analysis_status') and self.contract:
                o['status']='numerically qualified' if o['evidence_floor_met'] else 'insufficient evidence'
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
        room=max(0,self.current_target-len(occupied))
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
        target=self.current_target if c else 0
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
            'initial_coverage':c.discussion_target if c else 0,'maximum_coverage':(c.maximum_coverage if c.maximum_coverage is not None else c.discussion_target) if c else 0,
            'numerically_qualified_accounts':len(self.numeric_pool()),'numeric_target_with_reserves':self.settings.automatic_target+(c.reserve_candidates if c else 0),
            'included_numerically_qualified':sum(self.floor_met(a.key) for a in self.manual),
            'coverage_boundary_reached':coverage_met,'coverage_objective_met':coverage_complete,
            'automatic_target':self.settings.automatic_target,'automatic_target_met':self.qualified_count(),
            'automatic_objective_met':automatic_met,'included_accounts':len(included),
            'included_target_met':sum(o['target_met'] for o in included),'included_objective_met':included_met,
            'account_objectives_met':automatic_met and included_met,
            'search_topics_attempted':len(self.shared.queries),'search_pages_by_topic':dict(self.shared.search_pages),
            'search_topics_target':c.search_topics if c else 0,'search_pages_per_topic':c.search_pages_per_topic if c else 0,
            'no_progress_actions':self.no_progress}

    def objective_boundary(self):
        if not self.contract:return None
        p=self.coverage_progress()
        if self.contract.mode=='original_only':return 'original_scope_completed'
        if self.contract.mode=='evidence_or_coverage' and self.numeric_objective() and (not self.contract.full_coverage or p['coverage_boundary_reached']):
            return 'objectives_achieved'
        maximum=self.contract.maximum_coverage if self.contract.maximum_coverage is not None else self.contract.discussion_target
        if p['coverage_boundary_reached'] and (self.contract.mode=='fixed_coverage' or self.current_target>=maximum):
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
            'resource_delta':{k:round(after.get(k,0)-before.get(k,0),2) for k in keys},
            'coverage':counts})

    def account_by_key(self,key):
        return next(a for a in self.manual+self.pool if a.key==key)

    async def scan_ids(self,ids):
        allowed=set(self.available_for_objective())
        room=max(0,self.current_target-len(set(self.planned_ids)-self.shared.excluded))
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
            # No semantic calls while collecting. Finish each discussion before
            # advancing; even an incomplete scan is explicitly accounted for.
            while vid in self.shared.available():
                self.resources.check_discovery(); self.resources.tool_calls+=1
                before_scan=self.progress_signature()
                try:
                    await self.shared.scan(vid)
                    if self.progress_signature()==before_scan and vid in self.shared.available():
                        raise CollectionError('Scan continuation made no measurable progress')
                except BudgetExceeded:raise
                except AIAError as exc:
                    self.shared.failed.add(vid);self.shared.record({'video':vid,'error':str(exc)});break
            self.refresh()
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
        self.emit('executor','decision',d.rationale,details={'action':d.action})
        self.checkpoint(self.report())
        if d.action in {'search','search_next'}:await self.shared.search(d.query[:250],next_page=d.action=='search_next')
        elif d.action=='uploads':
            try:await self.shared.uploads(d.upload_count)
            finally:
                if self.plan.initial_method=='uploads' and self.contract.mode in {'fixed_coverage','evidence_or_coverage'}:
                    self.planned_ids=list(dict.fromkeys(self.planned_ids+self.shared.upload_ids[:self.current_target]))
                    if self.plan.full_coverage:self.required_ids=list(self.planned_ids)
        elif d.action=='links':self.links_done=True; self.shared.seed_links()
        elif d.action=='scan':await self.scan_ids(d.video_ids)
        else:raise ConfigurationError('Non-collection operation is not executable by discovery')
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
            data=revised.model_dump() if isinstance(revised,CompletionContract) else dict(revised)
            if data['mode']=='fixed_coverage':data.update(maximum_coverage=data['discussion_target'],expansion_increment=0)
            approved=CompletionContract.model_validate(data)
            if approved.mode!=self.contract.mode or approved.full_coverage!=self.contract.full_coverage:
                raise ConfigurationError('Approval cannot change the strategy method or coverage mode')
            if 'search' not in self.plan.methods and (approved.search_topics or approved.search_pages_per_topic):
                raise ConfigurationError('Search objectives are not part of the proposed strategy')
            if 'search' in self.plan.methods and not (approved.search_topics and approved.search_pages_per_topic):
                raise ConfigurationError('Search strategy requires positive exploration objectives')
            if approved.reserve_candidates>max(0,self.settings.maximum_candidates-self.settings.automatic_target):
                raise ConfigurationError('Reserve candidates exceed maximum accounts')
            if approved.mode!='original_only' and not (approved.minimum_additional_comments or approved.minimum_additional_videos):
                raise ConfigurationError('Follow-up investigation requires a positive evidence floor')
            self.contract=approved
            self.current_target=approved.discussion_target
        finally:
            elapsed=monotonic()-start; self.approval_seconds+=elapsed
            self.resources.resume_clock(); self.approval_started=None
            for t,deadline in zip(timers,deadlines):t.reschedule(deadline+elapsed if deadline is not None else None)
        self.emit('strategist','approved','Completion criteria approved by user',details=self.contract.model_dump(mode='json'))

    async def discover(self):
        self.resources.set_phase('planning')
        self.emit('strategist','assignment','Design objective-specific investigation strategy')
        by_key={a.key:a for a in self.eligible}
        strategy_before=self.resources.snapshot()
        for attempt in range(self.settings.model_retries+1):
            try:
                result=await self.backend.strategy(self)
                plan=Strategy.model_validate(result.model_dump() if isinstance(result,Strategy) else result)
                if plan.candidate_priority:raise EvidenceError('Candidate ordering is determined by the user-selected Python ranking')
                if 'factual' in plan.specialists and not self.settings.factual_analysis:raise EvidenceError('Factual analysis is disabled')
                if plan.target_mode=='qualifying_findings' and not ((plan.final_individual and self.settings.final_individual) or 'factual' in plan.qualifying_specialists):raise EvidenceError('Qualifying findings require enabled semantic analysis')
                self.contract=build_contract(self.settings,plan)
                self.plan=plan
                self.current_target=self.contract.discussion_target
                break
            except (ValueError,EvidenceError) as exc:
                self.strategy_feedback='Invalid structured strategy: '+str(exc)
                self.emit('strategist','validation_rejected',self.strategy_feedback)
                self.emit('strategist','repair','Correct invalid strategy')
                if attempt>=self.settings.model_retries:raise EvidenceError('Strategist could not produce a valid strategy') from None
        self.emit('strategist','validation_accepted','Strategy contract validated')
        self.strategy_usage=self.usage_delta(strategy_before,self.resources.snapshot())
        self.proposed_contract=self.contract.model_dump(mode='json')
        self.checkpoint(self.report())
        if self.approve_plan:
            await self.review_plan_with_user()
        self.approved_contract=self.contract.model_dump(mode='json')
        self.pool=self.eligible[:self.settings.maximum_candidates] if self.settings.automatic_target else []
        # Keep the entire eligible pool searchable, but enforce the approved
        # admission ceiling separately. Ranking and all numerical checks are Python.
        self.scan_targets={a.key for a in self.manual+self.eligible}
        self.resources.set_phase('discovery')
        self.emit('executor','phase','Execute approved discovery contract without model calls')
        self.checkpoint(self.report())
        if self.contract.mode=='original_only':
            self.stop_discovery('original_scope_completed','Original discussion collected')
            return
        c=self.contract
        # Approved methods only; enumerate incrementally, not one query per account.
        methods=list(dict.fromkeys([self.plan.initial_method,*self.plan.methods]))
        async def operation(action,query='',upload_count=0,video_ids=()):
            d=ManagerDecision(action=action,query=query,video_ids=list(video_ids),upload_count=upload_count,candidate_keys=[],rationale='Deterministic execution of approved '+action)
            try:await self.perform(d)
            except CollectionError as exc:
                self.emit('executor','tool_error',str(exc))
                if action=='uploads':self.shared.uploads_done=True
            except BudgetExceeded:
                # Search quota may be unavailable independently of cached/known videos.
                if action not in {'search','search_next'} or self.global_collection_exhausted() or self.resources.discovery_stop:raise
        while True:
            self.resources.check_discovery()
            if self.global_collection_exhausted():raise BudgetExceeded('Collection or evidence allowance exhausted')
            if self.objective_boundary():break
            before=self.progress_signature()
            # Execute each approved method in order. Uploads are extended in playlist order.
            for method in methods:
                if self.objective_boundary():break
                if method=='uploads' and not self.shared.uploads_done and self.shared.upload_count<self.current_target:
                    await operation('uploads',upload_count=self.current_target)
                elif method=='links' and not self.links_done:
                    await operation('links')
                elif method=='search':
                    # Take one page per query in approved order, then remaining pages.
                    queries=list(dict.fromkeys(q[:250] for q in self.plan.queries if q.strip()))[:c.search_topics]
                    for page in range(c.search_pages_per_topic):
                        for query in queries:
                            if self.objective_boundary() or not self.shared.can_search():break
                            key=query_key(query)
                            if self.shared.search_pages.get(key,0)!=page:continue
                            if page and key not in self.shared.search_tokens:continue
                            await operation('search_next' if page else 'search',query=query)
                            # Scan discovered discussions before requesting more search pages.
                            while (ids:=self.available_for_objective()) and not self.objective_boundary():
                                sig=self.progress_signature();await operation('scan',video_ids=ids[:10])
                                if self.progress_signature()==sig:break
                while (ids:=self.available_for_objective()) and not self.objective_boundary():
                    sig=self.progress_signature();await operation('scan',video_ids=ids[:10])
                    if self.progress_signature()==sig:break
            if self.objective_boundary():break
            maximum=c.maximum_coverage if c.maximum_coverage is not None else c.discussion_target
            can_expand=bool(self.shared.available()) or ('uploads' in methods and not self.shared.uploads_done) or ('search' in methods and self.shared.can_search() and any(self.shared.search_pages.get(query_key(q[:250]),0)==0 or (query_key(q[:250]) in self.shared.search_tokens and self.shared.search_pages.get(query_key(q[:250]),0)<c.search_pages_per_topic) for q in self.plan.queries[:c.search_topics]))
            if c.mode=='evidence_or_coverage' and self.current_target<maximum and not self.numeric_objective() and can_expand:
                old=self.current_target; self.current_target=min(maximum,old+c.expansion_increment)
                self.emit('executor','coverage_expanded','Expand approved discussion coverage',details={'previous':old,'current':self.current_target,'maximum':maximum,'qualified':len(self.numeric_pool())})
                self.checkpoint(self.report())
                continue
            if self.progress_signature()==before or not self.available_for_objective():
                reason='resource_limited' if self.discovery_blocked_by_resources() else 'coverage_exhausted'
                self.stop_discovery(reason,'Available approved discovery exhausted' if reason=='coverage_exhausted' else 'Collection resource safeguard reached')
                return
        reason=self.objective_boundary()
        self.stop_discovery(reason,{'objectives_achieved':'Numerical evidence collection objectives achieved','coverage_completed':'Approved discussion coverage completed','coverage_incomplete':'Approved discussion coverage attempted with gaps'}[reason])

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
                        self.resources.collective_expected=self.plan.final_collective and self.settings.final_collective and len(self.manual)+min(self.settings.automatic_target,len(self.numeric_pool()))>=2
                        self.emit('orchestrator','phase','Review retained evidence and finalize assessments')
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
        self.emit('orchestrator','finalizing','Finalize report')
        for o in self.outcomes:
            if o['status']=='in progress':o['status']='interrupted' if self.resources.cancelled.is_set() else ('not evaluated' if not o['specialist_reviews'] else 'insufficient evidence')
            if not o.get('analysis_status'):o['analysis_status']='not requested' if self.plan and not self.plan.final_individual else 'not run'
        if self.plan and self.stop_reason not in {'Cancelled','Time budget exhausted'} and self.settings.automatic_target:
            self.stop_reason+=f' (agent-selected target: {self.qualified_count()}/{self.settings.automatic_target})'
        terminal_phase=self.resources.phase
        self.resources.set_phase('finished'); self.emit('orchestrator','finished',self.stop_reason,details={'terminal_phase':terminal_phase})
        report=self.report(); self.checkpoint(report);return report

    async def analyze(self):
        """A numerical gate precedes every account task; reserve candidates are lazy."""
        s=self.settings
        qualified=self.numeric_pool()
        self.emit('executor','qualification','Numerical qualification complete',details={'eligible':len(self.pool),'qualified':len(qualified),'reserve_target':self.contract.reserve_candidates})
        async def assess(o,account):
            self.refresh()
            key=o['key']
            if not o['evidence_floor_met']:
                o.update(status='insufficient evidence',analysis_status='not eligible')
                self.emit('executor','insufficient','Numerical evidence floor not met',key)
                return
            if not (self.plan.final_individual and s.final_individual) and 'factual' not in self.plan.specialists:
                o.update(status='sufficient',analysis_status='not requested',target_met=self.plan.target_mode=='assessment')
                return
            self.emit('individual','assignment','Interpret qualified account evidence',key)
            try:
                async with asyncio.timeout(self.resources.individual_time_left()):
                    factual=None
                    account_requested=self.plan.final_individual and s.final_individual
                    if account_requested:
                        output,visible=await self.backend.individual(self,account)
                        output,partial=await self.validate_with_repairs(output,{key},visible,'individual')
                        o['assessment']=output.model_dump(mode='json')
                        o['analysis_status']='partial' if partial else 'complete'
                        o['status']='insufficient evidence' if output.review_level==ReviewLevel.INSUFFICIENT else 'sufficient'
                        o['qualifying']=output.qualifying
                        self.reviewed[(key,'individual')]=visible
                    # Research is conditional on a concrete claim, unless the
                    # approved strategy is a dedicated factual-only task.
                    if 'factual' in self.plan.specialists and s.factual_analysis and (not account_requested or output.factual_claims):
                        records=self.store.records(accounts={key})
                        kwargs={}
                        if account_requested:
                            claims=output.factual_claims
                            claim_ids={c.evidence_id for claim in claims for c in claim.citations}
                            records=tuple(r for r in records if r.evidence_id in claim_ids)
                            kwargs['claims']=[claim.model_dump(mode='json') for claim in claims]
                        factual,vis,urls=await self.backend.review(self,account,'factual',records,[],final=True,**kwargs)
                        validate_review(factual,self,key,vis,'factual',urls)
                        o['specialist_reviews'].append({'specialist':'factual','review':factual.model_dump(mode='json'),'reviewed_evidence_ids':sorted(vis),'new_evidence_count':len(vis),'source_urls_returned':sorted(urls)})
                        self.reviewed[(key,'factual')]=vis
                    if not account_requested:
                        o.update(status='sufficient' if factual and factual.status=='sufficient' else 'insufficient evidence',analysis_status='complete' if factual else 'not requested',qualifying=factual.qualifying if factual else 'undetermined')
                    if not factual and 'factual' in self.plan.qualifying_specialists:o['qualifying']='undetermined'
                    if factual and 'factual' in self.plan.qualifying_specialists:
                        if len(self.plan.qualifying_specialists)==1:o['qualifying']=factual.qualifying
                        elif factual.qualifying!='yes':o['qualifying']=factual.qualifying
                    o['review_current']=o['analysis_status']=='complete'
                    o['target_met']=o['status']=='sufficient' and o['review_current'] and (self.plan.target_mode=='assessment' or o['qualifying']=='yes')
            except (AIAError,TimeoutError) as exc:
                o.update(analysis_status='incomplete',status='not evaluated')
                o['errors'].append(str(exc) or 'Individual time allowance reached')
                if isinstance(exc,(BudgetExceeded,TimeoutError)):self.analysis_resource_errors.append(str(exc) or 'Individual time allowance reached')
            self.emit('individual','completed',o['analysis_status'],key)
            self.checkpoint(self.report())
        # Included accounts are always reported, but are not sent to the model
        # when they lack the approved numerical evidence.
        for o in list(self.outcomes):
            if o['origin']=='user':await assess(o,self.account_by_key(o['key']))
        for account in qualified:
            if self.qualified_count()>=s.automatic_target or self.analysis_resource_errors:break
            self.resources.check()
            o=self.new_outcome(account,False)
            await assess(o,account)
            # A technical failure must not trigger an endless paid replacement loop.
            if o['analysis_status']=='incomplete':break
        # Keep numerical-only exclusions auditable, without generating model work.
        initial_keys={a.key for a in self.pool[:s.automatic_target]}
        self.replacements=sum(o['origin']=='automatic' and o['key'] not in initial_keys for o in self.outcomes)
        targets={o['key'] for o in self.outcomes if o['evidence_floor_met'] and o.get('analysis_status') in {'complete','not requested'} and o['status']=='sufficient'}
        if len(targets)<2 or not (self.plan.final_collective and s.final_collective):return
        self.collective_status='incomplete';self.emit('collective','assignment','Interpret cross-account evidence')
        try:
            output,visible=await self.backend.collective(self,targets)
            output,partial=await self.validate_with_repairs(output,targets,visible,'collective')
            self.collective=output.model_dump(mode='json')
            self.collective_status='partial' if partial else 'complete'
        except AIAError as exc:
            self.errors.append('Collective: '+str(exc))
            if isinstance(exc,BudgetExceeded):self.analysis_resource_errors.append(str(exc))
        self.emit('collective','completed',self.collective_status)

    async def validate_with_repairs(self,output,targets,visible,role):
        """Preserve valid items; one bounded repair pass, never regenerate the report."""
        collective=role=='collective'
        key=next(iter(targets)) if not collective else None
        def validate(value,allowed_visible):
            if collective:validate_collective(value,targets,self.store,allowed_visible)
            else:validate_account(value,key,self.store,allowed_visible)
        valid=[]; invalid=[]
        for finding in output.findings:
            try:
                if collective:validate_collective(output.model_copy(update={'findings':[finding]}),targets,self.store,visible)
                else:validate_finding(finding,self.store,targets,visible)
                valid.append(finding)
            except EvidenceError as exc:invalid.append((finding,str(exc)))
        if not invalid:
            if not collective and output.review_level==ReviewLevel.INSUFFICIENT and output.confidence==Confidence.HIGH:
                output=output.model_copy(update={'confidence':Confidence.LOW})
                self.emit(role,'validation_corrected','Reduced inconsistent confidence for insufficient evidence',key)
            try:
                validate(output,visible)
                self.emit(role,'validation_accepted','Structured assessment validated',key)
                return output,False
            except EvidenceError as exc:
                self.emit(role,'validation_rejected',str(exc),key)
                raise
        for finding,error in invalid:self.emit(role,'validation_rejected',error,key,{'finding':finding.model_dump(mode='json')})
        # Repair only one bounded packet of invalid findings; valid items stay untouched.
        repaired=[]; used=set(visible)
        if self.settings.model_retries and hasattr(self.backend,'repair_findings'):
            try:
                result,repair_visible=await self.backend.repair_findings(self,role,targets,invalid,visible)
                used.update(repair_visible)
                for finding in result[:len(invalid)]:
                    try:
                        if collective:validate_collective(output.model_copy(update={'findings':[finding]}),targets,self.store,repair_visible)
                        else:validate_finding(finding,self.store,targets,repair_visible)
                        repaired.append(finding)
                    except EvidenceError as exc:self.emit(role,'validation_rejected',str(exc),key)
            except AIAError as exc:
                self.emit(role,'repair_failed',str(exc),key)
                if isinstance(exc,BudgetExceeded):self.analysis_resource_errors.append(str(exc))
        # Original summary may refer to rejected findings. Replace it with a
        # conservative deterministic summary instead of trusting unsupported text.
        merged=valid+repaired
        update={'findings':merged,'summary':f'{len(merged)} evidence-backed findings retained after validation. The original synthesis could not be fully validated; review the findings and limitations.', 'limitations':[*output.limitations,f'{len(invalid)} original findings failed validation; {len(repaired)} repaired findings retained.']}
        if not collective:update.update(review_level=ReviewLevel.INSUFFICIENT,confidence=Confidence.LOW,qualifying='undetermined',factual_claims=[])
        result=output.model_copy(update=update)
        validate(result,used)
        self.emit(role,'validation_partial','Retained independently validated findings',key,{'valid':len(valid),'repaired':len(repaired),'rejected':len(invalid)})
        return result,True

    def limiting_resources(self):
        r,s=self.resources,self.settings
        limits=[]
        if r.collection_requests>=s.collection_limit: limits.append('collection request allowance')
        if s.search_limit and r.search_requests>=s.search_limit: limits.append('search request allowance')
        if r.provider_collection_blocked: limits.append('YouTube provider collection quota')
        if r.provider_search_blocked: limits.append('YouTube provider search quota')
        if r.daily_collection_blocked: limits.append('application daily collection safeguard')
        if r.daily_search_blocked: limits.append('application daily search safeguard')
        if self.store.count>=s.max_evidence: limits.append('retained evidence allowance')
        if len(self.store.bundles())>=s.max_videos: limits.append('stored video allowance')
        if r.discovery_stop: limits.append(r.discovery_stop)
        if r.discovery_model_blocked: limits.append('planning model allowance or reserve')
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
            unreviewed={role:len({r.evidence_id for r in self.store.records(accounts={o['key']})}-self.reviewed.get((o['key'],role),set())) for role in (['individual']+(['factual'] if 'factual' in self.plan.specialists else []))} if self.plan else {}
            outcomes.append({**o,'unreviewed_evidence_by_specialist':unreviewed,'final_additional_comments':len(extra),'final_additional_videos':len({r.comment.discussion_key for r in extra})})
        rows=self.store.records(accounts=targets)
        original_rows=self.store.records(discussion=self.original.discussion.key) if self.original else ()
        parents={(r.comment.discussion_key,r.comment.parent_id) for r in rows if r.comment.parent_id}
        context=tuple(r for r in self.store.records() if (r.comment.discussion_key,r.comment.native_id) in parents)
        evidence={r.evidence_id:r for r in (*original_rows,*rows,*context)}
        patterns=participation_patterns(tuple(evidence.values()),targets,limit=20)
        report={'schema_version':7,'source':'synthetic' if self.source.synthetic else 'live YouTube API',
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
                'outcomes':outcomes,'candidate_pool':[{'key':a.key,'additional_comments':self.evidence_counts(a.key)[0],'additional_videos':self.evidence_counts(a.key)[1],'numerically_qualified':self.floor_met(a.key),'admitted':a.key in targets} for a in self.pool],'strategy_decisions':self.strategy_history,'required_video_ids':self.required_ids,'required_coverage_complete':bool(self.required_ids) and all(self.shared.coverage.get(v,{}).get('complete',False) for v in self.required_ids) and not self.shared.upload_limitations and len(self.shared.upload_ids)>=self.shared.upload_count,'scan_eligible_accounts':len(self.scan_targets),'scan_eligible_account_keys':sorted(self.scan_targets),'discovery_summary':self.shared.summary(),'shared_discovery':self.shared.history,'collective':self.collective,'collective_status':self.collective_status,'usage':self.resources.snapshot(),
                'coverage':[{'video':b.discussion.model_dump(mode='json'),'sampled':len(b.comments),
                             'complete':b.complete,'limitations':b.limitations,'top_level':sum(c.parent_id is None for c in b.comments),'replies':sum(c.parent_id is not None for c in b.comments),
                             **self.shared.coverage.get(b.discussion.native_id,{})} for b in self.store.bundles()],
                'evidence':[r.model_dump(mode='json') for r in evidence.values()],
                'reply_interactions':reply_interactions(tuple(evidence.values()),targets),
                'participation':[{'accounts':p.account_keys,'videos':p.discussion_keys,'evidence_ids':p.evidence_ids} for p in patterns],
                'limitations':['Scans cover accessible returned pages only; missing matches do not establish absence or authenticity.',
                    'Follow-up scans match the full eligible original-account pool; admission is bounded by Maximum accounts.',
                    'Numerical evidence qualification is separate from semantic analysis; no account identity, sponsorship or automation is verified.']}

        p=report['completion_progress']
        report['final_objectives_achieved']=bool(self.contract and p['account_objectives_met'] and (self.contract.mode!='fixed_coverage' or p['coverage_objective_met']))
        report['analysis_completion']={'individual_requested':bool(self.plan and self.plan.final_individual and self.settings.final_individual),
            'individual_eligible':sum(o['evidence_floor_met'] and bool(self.plan and self.plan.final_individual and self.settings.final_individual) for o in self.outcomes),
            'individual_completed':sum(o.get('analysis_status')=='complete' and o.get('assessment') is not None for o in self.outcomes),
            'collective_status':self.collective_status, 'resource_errors':self.analysis_resource_errors,'unexpected_error':self.finalization_error}
        a=report['analysis_completion']
        analysis_ok=(not a['individual_requested'] or a['individual_eligible']==a['individual_completed']) and (not self.plan or not self.plan.final_collective or not self.settings.final_collective or sum(o['status']=='sufficient' and o['evidence_floor_met'] for o in self.outcomes)<2 or a['collective_status'] in {'complete','summary only after repair'})
        report['finalization_status']='resource_limited' if self.analysis_resource_errors else 'error' if self.finalization_error else 'complete' if self.resources.phase=='finished' and self.plan and self.approved_contract and analysis_ok else 'incomplete' if self.resources.phase=='finished' else 'in_progress'
        report['tuning_metrics']=tuning_metrics(report)
        return report
