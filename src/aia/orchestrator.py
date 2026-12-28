"""Serial deterministic orchestration, bounded replacements, and validated reports."""
from __future__ import annotations
import asyncio
from datetime import datetime, timezone
from aia.agents.engine import Plan
from aia.limits import HARD_LIMITS
from aia.discovery import SharedDiscovery
from aia.errors import AIAError, BudgetExceeded, CollectionError, EvidenceError, ConfigurationError
from aia.selection import candidates
from aia.state import EvidenceStore
from aia.validation import validate_account, validate_collective
from aia.analysis.patterns import participation_patterns, reply_interactions

class Investigation:
    def __init__(self,settings,source,backend,resources,emit=lambda *a:None,checkpoint=lambda r:None):
        if settings.model_dump()!=resources.settings.model_dump():
            raise ConfigurationError('Investigation settings and enforced resource settings differ')
        self.settings,self.source,self.backend,self.resources=resources.settings,source,backend,resources
        self.store=EvidenceStore(self.settings,source.synthetic)
        self.emit_callback,self.checkpoint=emit,checkpoint
        self.original=None
        self.outcomes=[]
        self.collective=None
        self.stop_reason='Not started'
        self.errors=[]
        self.automatic_attempted=0
        self.automatic_sufficient=0
        self.replacements=0
        self.plan=None
        self.shared=SharedDiscovery(self)
        self.scan_targets=set()
        self.collective_status='not run'
    def emit(self,role,event,message,target=None,details=None):
        self.emit_callback({'time':datetime.now(timezone.utc).isoformat(),'role':role,'event':event,
            'message':message,'target':target,'details':details or {},'usage':self.resources.snapshot()})
    def additional(self,key):
        if self.original is None:
            return ()
        return tuple(r for r in self.store.records(accounts={key}) if r.comment.discussion_key!=self.original.discussion.key)
    def sufficient(self,key):
        rows=self.additional(key)
        return len(rows)>=self.settings.min_additional_comments and len({r.comment.discussion_key for r in rows})>=self.settings.min_additional_videos
    def discovery_goal(self,key):
        rows=self.additional(key)
        s=self.settings
        return (len(rows)>=max(s.min_additional_comments,s.desired_additional_comments) and
                len({r.comment.discussion_key for r in rows})>=max(s.min_additional_videos,s.desired_additional_videos))

    def global_collection_exhausted(self):
        r,s=self.resources,self.settings
        return (r.cancelled.is_set() or r.provider_collection_blocked or r.daily_collection_blocked or r.collection_requests>=s.collection_limit or
                len(self.store.records())>=s.max_evidence)

    def new_outcome(self,account,manual):
        result={'account':account.model_dump(mode='json'),'key':account.key,'origin':'user' if manual else 'automatic',
                'status':'in progress','discovery':[],'errors':[],'assessment':None,'additional_comments':0,'additional_videos':0}
        self.outcomes.append(result)
        if not manual: self.automatic_attempted+=1
        self.emit('discovery','assignment','Candidate admitted to shared discovery',account.key)
        return result

    def finish_wave(self,wave,status,refs):
        # Later shared pages can promote an earlier candidate. Recompute rather than freeze slots.
        for result in self.outcomes:
            rows=self.additional(result['key'])
            result['additional_comments']=len(rows)
            result['additional_videos']=len({r.comment.discussion_key for r in rows})
            previous=result['status']
            result['status']='sufficient' if self.sufficient(result['key']) else status
            result['discovery']=list(range(len(self.shared.history)))
            if previous!=result['status']:
                self.emit('discovery','completed',result['status'],result['key'])
        self.automatic_sufficient=sum(o['origin']=='automatic' and o['status']=='sufficient' for o in self.outcomes)
        self.checkpoint(self.report())

    def discovery_progress(self):
        return (self.resources.search_requests,self.resources.collection_requests,len(self.shared.queries),
                len(self.shared.offered),len(self.shared.failed),len(self.shared.excluded),
                sum(c['examined']+c.get('top_level_pages',0)+c.get('reply_pages',0) for c in self.shared.coverage.values()),
                self.shared.uploads_done)

    async def execute(self,identifier,preview=None):
        s=self.settings
        try:
            async with asyncio.timeout(s.timeout_seconds):
                await self._execute(identifier,preview)
        except (TimeoutError,asyncio.CancelledError):
            self.stop_reason='Cancelled' if self.resources.cancelled.is_set() else 'Time budget exhausted'
        except AIAError as exc:
            self.stop_reason=str(exc)
            self.errors.append(str(exc))
        except Exception as exc:
            self.stop_reason='Unexpected execution failure: '+type(exc).__name__
            self.errors.append(self.stop_reason)
        if self.resources.cancelled.is_set(): self.stop_reason='Cancelled'
        for o in self.outcomes:
            if o['status']=='in progress' or (not o.get('analysis_status') and self.stop_reason in {'Cancelled','Time budget exhausted'}):
                rows=self.additional(o['key'])
                o['status']='sufficient' if self.sufficient(o['key']) else 'interrupted'
                o['additional_comments']=len(rows)
                o['additional_videos']=len({r.comment.discussion_key for r in rows})
        for o in self.outcomes:
            if o['status']=='sufficient' and not o.get('analysis_status'):
                o['analysis_status']='incomplete'
                o['errors'].append('Analysis did not complete before investigation stopped')
        self.automatic_sufficient=sum(o['origin']=='automatic' and o['status']=='sufficient' for o in self.outcomes)
        self.resources.set_phase('finished')
        self.emit('orchestrator','finished',self.stop_reason)
        report=self.report()
        self.checkpoint(report)
        return report
    async def _execute(self,identifier,preview):
        s=self.settings
        self.emit('collection','assignment','Collect initial discussion')
        bundle=preview or await self.source.sample(identifier,s.initial_comments,s.initial_reply_requests)
        if bundle.discussion.native_id!=identifier:
            raise CollectionError('Preview video mismatch')
        self.original=self.store.add(bundle)
        self.emit('collection','completed',f'{len(bundle.comments)} initial comments')
        self.checkpoint(self.report())
        manual,automatic=candidates(bundle,s)
        if not manual and (not automatic or not s.automatic_target):
            self.stop_reason='No investigation candidates selected'
            return
        self.resources.set_phase('discovery')
        self.emit('planning','assignment','Plan topic discovery')
        try:
            async with asyncio.timeout(self.resources.discovery_time_left() if s.analysis_time_reserve else None):
                self.plan=await self.backend.plan(self)
            self.plan=Plan(topics=[x[:2000] for x in self.plan.topics[:20] if x.strip()],
                           queries=[x[:250] for x in self.plan.queries[:20] if x.strip()])
        except (AIAError,TimeoutError) as exc:
            if isinstance(exc,TimeoutError): self.resources.discovery_stop='Analysis time reserve reached'
            self.errors.append('Planning: '+(str(exc) or 'Analysis time reserve reached'))
            self.plan=Plan(topics=[bundle.discussion.title[:200]],queries=[bundle.discussion.title[:200]])
        self.emit('planning','completed','Discovery plan ready')
        self.checkpoint(self.report())
        pool=automatic[:s.maximum_candidates] if s.automatic_target else []
        # Fix the bounded eligible set for this job. New automatic slots can reuse earlier pages
        # without retaining arbitrary non-candidate comment bodies or re-fetching a video.
        self.scan_targets={a.key for a in manual+pool}
        self.shared.seed()
        initial=min(s.automatic_target,len(pool))
        wave=[self.new_outcome(a,True) for a in manual]+[self.new_outcome(a,False) for a in pool[:initial]]
        position=initial
        discovery_status='insufficient evidence'
        try:
            # Cancel a slow provider/agent call at the discovery deadline, not at
            # the overall deadline, so already retained evidence can be analyzed.
            async with asyncio.timeout(self.resources.discovery_time_left() if s.analysis_time_reserve else None):
                while wave:
                    before=self.discovery_progress()
                    discovery_status,refs=await self.shared.run(wave)
                    self.finish_wave(wave,discovery_status,refs)
                    if discovery_status in {'technical failure','budget limited'} or self.global_collection_exhausted() or self.resources.discovery_stop: break
                    slots=min(max(0,s.automatic_target-self.automatic_sufficient),len(pool)-position)
                    for account in pool[position:position+slots]:
                        self.replacements+=1
                        self.emit('orchestrator','replacement','Next ranked automatic candidate selected',account.key)
                        self.new_outcome(account,False)
                    position+=slots
                    if slots: self.finish_wave(wave,discovery_status,refs)
                    # The automatic ceiling limits admissions, not further discovery of existing candidates.
                    wave=[o for o in self.outcomes if not self.discovery_goal(o['key']) and
                          (o['origin']=='user' or o['status']=='sufficient' or self.automatic_sufficient<s.automatic_target)]
                    if not wave or not self.shared.work_possible():
                        # No pending work; admit any remaining bounded replacements using already collected evidence.
                        if slots and self.automatic_sufficient<s.automatic_target and position<len(pool):
                            wave=[o for o in self.outcomes if not self.discovery_goal(o['key'])]
                            continue
                        break
                    if before==self.discovery_progress() and not slots: break
        except TimeoutError:
            self.resources.discovery_stop='Analysis time reserve reached'
            discovery_status='budget limited'
            self.finish_wave(wave,discovery_status,[])
        # At a discovery limit, admit only already-qualified replacement accounts
        # from the bounded pool. They were matched during shared scanning.
        if self.automatic_sufficient<s.automatic_target and not self.resources.cancelled.is_set():
            remaining=s.automatic_target-self.automatic_sufficient
            eligible=[a for a in pool[position:] if self.sufficient(a.key)][:remaining]
            for account in eligible:
                self.replacements+=1
                self.new_outcome(account,False)
            if eligible: self.finish_wave(wave,discovery_status,[])
        if not self.resources.discovery_stop:
            if self.resources.provider_collection_blocked: self.resources.discovery_stop='YouTube provider collection quota reached'
            elif self.resources.daily_collection_blocked: self.resources.discovery_stop='Application daily collection safeguard reached'
            elif self.resources.collection_requests>=s.collection_limit: self.resources.discovery_stop='Collection request allowance reached'
            elif len(self.store.records())>=s.max_evidence: self.resources.discovery_stop='Retained evidence allowance reached'
        self.resources.set_phase('analysis')
        self.emit('orchestrator','phase','Discovery ended; analyze retained evidence',details={'limiting_resources':self.limiting_resources()})
        accepted=[r for r in self.outcomes if r['status']=='sufficient']
        self.resources.collective_expected=len(accepted)>=2
        for result in accepted:
            self.resources.check()
            protection=self.resources.collective_protection()
            if len(accepted)>=2 and self.resources.model_requests>=s.model_requests-protection['requests']:
                result['analysis_status']='incomplete'
                result['errors'].append('Remaining model requests reserved for collective analysis')
                continue
            if protection['seconds'] and self.resources.individual_time_left()<=0:
                result['analysis_status']='incomplete'
                result['errors'].append('Remaining time reserved for collective analysis')
                continue
            key=result['key']
            account=next(a for a in manual+automatic if a.key==key)
            self.emit('individual','assignment','Compare collected statements',key)
            try:
                async with asyncio.timeout(self.resources.individual_time_left() if protection['seconds'] else None):
                    output,visible=await self.backend.individual(self,account)
                    try:
                        validate_account(output,key,self.store,visible)
                    except EvidenceError as exc:
                        self.emit('individual','repair','Correct invalid structured output',key)
                        output,visible=await self.backend.individual(self,account,repair=str(exc))
                        validate_account(output,key,self.store,visible)
                    result['assessment']=output.model_dump(mode='json')
                    result['analysis_status']='complete'
            except (AIAError,TimeoutError) as exc:
                result['analysis_status']='incomplete'
                result['errors'].append(str(exc) or 'Individual analysis time allowance reached')
            self.emit('individual','completed',result['analysis_status'],key)
            self.checkpoint(self.report())
        targets={r['key'] for r in accepted}
        if len(targets)>=2:
            self.collective_status='incomplete'
            self.emit('collective','assignment','Examine recurring participation')
            try:
                output,visible=await self.backend.collective(self,targets)
                try:
                    validate_collective(output,targets,self.store,visible)
                except EvidenceError as exc:
                    self.emit('collective','repair','Correct invalid structured output')
                    output,visible=await self.backend.collective(self,targets,repair=str(exc))
                    try:
                        validate_collective(output,targets,self.store,visible)
                    except EvidenceError as second:
                        self.emit('collective','repair','Request bounded summary-only synthesis')
                        output,visible=await self.backend.collective(self,targets,repair='SUMMARY ONLY: Prior findings failed validation: '+str(second)+'. Return an empty findings list and a cautious summary of evidence scope and limitations; do not repeat unsupported claims.')
                        validate_collective(output,targets,self.store,visible)
                        if output.findings: raise EvidenceError('Summary-only repair returned findings')
                        self.collective_status='summary only after repair'
                self.collective=output.model_dump(mode='json')
                if self.collective_status!='summary only after repair': self.collective_status='complete'
            except AIAError as exc:
                self.errors.append('Collective: '+str(exc))
            self.emit('collective','completed',self.collective_status)
        if self.automatic_sufficient>=s.automatic_target and all((o['origin']!='user' and o['status']!='sufficient') or self.discovery_goal(o['key']) for o in self.outcomes):
            self.stop_reason='Automatic target reached' if s.automatic_target else 'Manual discovery goals reached'
        elif self.global_collection_exhausted() or discovery_status=='budget limited' or self.resources.discovery_stop:
            self.stop_reason='Discovery allowance reached'
        elif discovery_status=='technical failure':
            self.stop_reason='Discovery stopped after technical failure'
        elif self.automatic_sufficient>=s.automatic_target and s.automatic_target:
            self.stop_reason='Automatic target reached; remaining desired evidence depth not met'
        elif discovery_status=='coverage limited':
            self.stop_reason='Configured discovery coverage limits reached'
        elif s.automatic_target and self.automatic_attempted>=s.maximum_candidates:
            self.stop_reason='Maximum automatic candidates reached'
        else:
            self.stop_reason='Candidate queue ended or discovery stopped'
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
        if r.cancelled.is_set(): limits.append('user cancellation')
        if r.elapsed()>=s.timeout_seconds: limits.append('overall time allowance')
        return limits

    def report(self):
        targets={r['key'] for r in self.outcomes}
        outcomes=[]
        for o in self.outcomes:
            extra=self.additional(o['key'])
            outcomes.append({**o,'final_additional_comments':len(extra),'final_additional_videos':len({r.comment.discussion_key for r in extra})})
        rows=self.store.records(accounts=targets)
        original_rows=self.store.records(discussion=self.original.discussion.key) if self.original else ()
        parents={(r.comment.discussion_key,r.comment.parent_id) for r in rows if r.comment.parent_id}
        context=tuple(r for r in self.store.records() if (r.comment.discussion_key,r.comment.native_id) in parents)
        evidence={r.evidence_id:r for r in (*original_rows,*rows,*context)}
        patterns=participation_patterns(tuple(evidence.values()),targets,limit=20)
        return {'schema_version':4,'source':'synthetic' if self.source.synthetic else 'live YouTube API',
                'backend':self.backend.name,'model':getattr(self.backend,'model_name',None),'settings':self.settings.model_dump(mode='json'),'application_hard_limits':HARD_LIMITS.as_dict(),
                'original':self.original.discussion.model_dump(mode='json') if self.original else None,
                'plan':self.plan.model_dump(mode='json') if self.plan else None,
                'stop_reason':self.stop_reason,'limiting_resources':self.limiting_resources(),'errors':self.errors,'automatic_attempted':self.automatic_attempted,
                'automatic_sufficient':self.automatic_sufficient,'replacements':self.replacements,
                'outcomes':outcomes,'scan_eligible_accounts':len(self.scan_targets),'discovery_summary':self.shared.summary(),'shared_discovery':self.shared.history,'collective':self.collective,'collective_status':self.collective_status,'usage':self.resources.snapshot(),
                'coverage':[{'video':b.discussion.model_dump(mode='json'),'sampled':len(b.comments),
                             'complete':b.complete,'limitations':b.limitations,'top_level':sum(c.parent_id is None for c in b.comments),'replies':sum(c.parent_id is not None for c in b.comments),
                             **self.shared.coverage.get(b.discussion.native_id,{})} for b in self.store.bundles()],
                'evidence':[r.model_dump(mode='json') for r in evidence.values()],
                'reply_interactions':reply_interactions(tuple(evidence.values()),targets),
                'participation':[{'accounts':p.account_keys,'videos':p.discussion_keys,'evidence_ids':p.evidence_ids} for p in patterns],
                'limitations':['Scans cover accessible returned pages only; missing matches do not establish absence or authenticity.',
                    'Follow-up scan targets include the bounded eligible replacement pool; reports assess admitted candidates only.',
                    'Observations cannot establish undisclosed compensation, automation, or intent.']}
