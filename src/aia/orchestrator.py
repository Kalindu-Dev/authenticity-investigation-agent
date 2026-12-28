"""Serial deterministic orchestration, bounded replacements, and validated reports."""
from __future__ import annotations
import asyncio
from datetime import datetime, timezone
from aia.agents.engine import Plan
from aia.discovery import SharedDiscovery
from aia.errors import AIAError, BudgetExceeded, CollectionError, EvidenceError
from aia.selection import candidates
from aia.state import EvidenceStore
from aia.validation import validate_account, validate_collective
from aia.analysis.patterns import participation_patterns, reply_interactions

class Investigation:
    def __init__(self,settings,source,backend,resources,emit=lambda *a:None,checkpoint=lambda r:None):
        self.settings,self.source,self.backend,self.resources=settings,source,backend,resources
        self.store=EvidenceStore(settings,source.synthetic)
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
    def emit(self,role,event,message,target=None,details=None):
        self.emit_callback({'time':datetime.now(timezone.utc).isoformat(),'role':role,'event':event,
            'message':message,'target':target,'details':details or {},'usage':self.resources.snapshot()})
    async def sample(self,identifier,depth=None):
        self.resources.check()
        cached=self.store.get(identifier)
        depth=depth or self.settings.followup_comments
        if cached and (cached.complete or len(cached.comments)>=depth):
            return cached
        if not cached and len(self.store.bundles())>=self.settings.max_videos:
            raise BudgetExceeded('Video storage allowance exhausted')
        remaining=self.settings.max_evidence-len(self.store.records())+(len(cached.comments) if cached else 0)
        if remaining<=0:
            raise BudgetExceeded('Evidence storage allowance exhausted')
        bundle=await self.source.sample(identifier,min(depth,remaining),self.settings.followup_reply_requests)
        if bundle.discussion.native_id!=identifier:
            raise CollectionError('Source returned a different video')
        return self.store.add(bundle)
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
        return (r.cancelled.is_set() or r.provider_collection_blocked or r.collection_requests>=s.collection_limit or
                len(self.store.records())>=s.max_evidence)

    def new_outcome(self,account,manual):
        result={'account':account.model_dump(mode='json'),'key':account.key,'origin':'user' if manual else 'automatic',
                'status':'in progress','discovery':[],'errors':[],'assessment':None,'additional_comments':0,'additional_videos':0}
        self.outcomes.append(result)
        if not manual: self.automatic_attempted+=1
        self.emit('discovery','assignment','Candidate admitted to shared discovery',account.key)
        return result

    def finish_wave(self,wave,status,refs):
        for result in wave:
            rows=self.additional(result['key'])
            result['additional_comments']=len(rows)
            result['additional_videos']=len({r.comment.discussion_key for r in rows})
            result['status']='sufficient' if self.sufficient(result['key']) else status
            result['discovery']=refs
            if result['origin']=='automatic':
                if result['status']=='sufficient': self.automatic_sufficient+=1
                elif result['status']=='insufficient evidence':
                    self.emit('orchestrator','slot_released','Automatic candidate had insufficient evidence',result['key'])
            self.emit('discovery','completed',result['status'],result['key'])
        self.checkpoint(self.report())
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
        for o in self.outcomes:
            if o['status']=='in progress':
                rows=self.additional(o['key'])
                o['status']='interrupted'
                o['additional_comments']=len(rows)
                o['additional_videos']=len({r.comment.discussion_key for r in rows})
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
        self.emit('planning','assignment','Plan topic discovery')
        try:
            self.plan=await self.backend.plan(self)
            self.plan=Plan(topics=[x[:200] for x in self.plan.topics[:8] if x.strip()],
                           queries=[x[:250] for x in self.plan.queries[:8] if x.strip()])
        except AIAError as exc:
            self.errors.append('Planning: '+str(exc))
            self.plan=Plan(topics=[bundle.discussion.title[:200]],queries=[bundle.discussion.title[:200]])
        self.emit('planning','completed','Discovery plan ready')
        self.checkpoint(self.report())
        pool=automatic[:s.maximum_candidates]
        initial=min(s.automatic_target,len(pool))
        wave=[self.new_outcome(a,True) for a in manual]+[self.new_outcome(a,False) for a in pool[:initial]]
        position=initial
        discovery_status='insufficient evidence'
        while wave:
            discovery_status,refs=await self.shared.run(wave)
            self.finish_wave(wave,discovery_status,refs)
            if discovery_status in {'technical failure','budget limited'} or self.global_collection_exhausted(): break
            slots=min(s.automatic_target-self.automatic_sufficient,len(pool)-position)
            if slots<=0: break
            wave=[]
            for account in pool[position:position+slots]:
                self.replacements+=1
                self.emit('orchestrator','replacement','Next ranked automatic candidate selected',account.key)
                wave.append(self.new_outcome(account,False))
            position+=slots
        # Freeze accepted slots at discovery time; later shared samples may add evidence.
        accepted=[r for r in self.outcomes if r['status']=='sufficient']
        for result in accepted:
            self.resources.check()
            if len(accepted)>=2 and self.resources.model_requests>=s.model_requests-1:
                result['analysis_status']='incomplete'
                result['errors'].append('Remaining model request reserved for collective analysis')
                continue
            key=result['key']
            account=next(a for a in manual+automatic if a.key==key)
            self.emit('individual','assignment','Compare collected statements',key)
            try:
                output,visible=await self.backend.individual(self,account)
                try:
                    validate_account(output,key,self.store,visible)
                except EvidenceError as exc:
                    self.emit('individual','repair','Correct invalid structured output',key)
                    output,visible=await self.backend.individual(self,account,repair=str(exc))
                    validate_account(output,key,self.store,visible)
                result['assessment']=output.model_dump(mode='json')
                result['analysis_status']='complete'
            except AIAError as exc:
                result['analysis_status']='incomplete'
                result['errors'].append(str(exc))
            self.emit('individual','completed',result['analysis_status'],key)
            self.checkpoint(self.report())
        targets={r['key'] for r in accepted}
        if len(targets)>=2:
            self.emit('collective','assignment','Examine recurring participation')
            try:
                output,visible=await self.backend.collective(self,targets)
                try:
                    validate_collective(output,targets,self.store,visible)
                except EvidenceError as exc:
                    self.emit('collective','repair','Correct invalid structured output')
                    output,visible=await self.backend.collective(self,targets,repair=str(exc))
                    validate_collective(output,targets,self.store,visible)
                self.collective=output.model_dump(mode='json')
            except AIAError as exc:
                self.errors.append('Collective: '+str(exc))
            self.emit('collective','completed','Collective analysis finished')
        if self.automatic_sufficient>=s.automatic_target:
            self.stop_reason='Automatic target reached'
        elif self.global_collection_exhausted() or discovery_status=='budget limited':
            self.stop_reason='Discovery allowance reached'
        elif discovery_status=='technical failure':
            self.stop_reason='Discovery stopped after technical failure'
        elif self.automatic_attempted>=s.maximum_candidates:
            self.stop_reason='Maximum automatic candidates reached'
        else:
            self.stop_reason='Candidate queue ended or discovery stopped'
    def report(self):
        targets={r['key'] for r in self.outcomes}
        outcomes=[]
        for o in self.outcomes:
            extra=self.additional(o['key'])
            outcomes.append({**o,'final_additional_comments':len(extra),'final_additional_videos':len({r.comment.discussion_key for r in extra})})
        rows=self.store.records(accounts=targets)
        original_rows=self.store.records(discussion=self.original.discussion.key) if self.original else ()
        evidence={r.evidence_id:r for r in (*original_rows,*rows)}
        patterns=participation_patterns(tuple(evidence.values()),targets,limit=20)
        return {'schema_version':3,'source':'synthetic' if self.source.synthetic else 'live YouTube API',
                'backend':self.backend.name,'model':getattr(self.backend,'model_name',None),'settings':self.settings.model_dump(mode='json'),
                'original':self.original.discussion.model_dump(mode='json') if self.original else None,
                'plan':self.plan.model_dump(mode='json') if self.plan else None,
                'stop_reason':self.stop_reason,'errors':self.errors,'automatic_attempted':self.automatic_attempted,
                'automatic_sufficient':self.automatic_sufficient,'replacements':self.replacements,
                'outcomes':outcomes,'shared_discovery':self.shared.history,'collective':self.collective,'usage':self.resources.snapshot(),
                'coverage':[{'video':b.discussion.model_dump(mode='json'),'sampled':len(b.comments),
                             'complete':b.complete,'limitations':b.limitations,'top_level':sum(c.parent_id is None for c in b.comments),'replies':sum(c.parent_id is not None for c in b.comments)} for b in self.store.bundles()],
                'evidence':[r.model_dump(mode='json') for r in evidence.values()],
                'reply_interactions':reply_interactions(tuple(evidence.values()),targets),
                'participation':[{'accounts':p.account_keys,'videos':p.discussion_keys,'evidence_ids':p.evidence_ids} for p in patterns],
                'limitations':['Samples are not complete account histories. Absence of evidence is not evidence of absence.',
                    'Observations cannot establish undisclosed compensation, automation, or intent.']}
