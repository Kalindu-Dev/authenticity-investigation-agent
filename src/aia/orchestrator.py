"""Serial deterministic orchestration, bounded replacements, and validated reports."""
from __future__ import annotations
import asyncio
from datetime import datetime, timezone
from aia.agents.engine import DiscoveryTask, Plan
from aia.errors import AIAError, BudgetExceeded, CollectionError
from aia.models import CollectiveAssessment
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
    def emit(self,role,event,message,target=None,details=None):
        self.emit_callback({'time':datetime.now(timezone.utc).isoformat(),'role':role,'event':event,
            'message':message,'target':target,'details':details or {},'usage':self.resources.snapshot()})
    async def sample(self,identifier):
        self.resources.check()
        cached=self.store.get(identifier)
        if cached:
            return cached
        if len(self.store.bundles())>=self.settings.max_videos:
            raise BudgetExceeded('Video storage allowance exhausted')
        remaining=self.settings.max_evidence-len(self.store.records())
        if remaining<=0:
            raise BudgetExceeded('Evidence storage allowance exhausted')
        bundle=await self.source.sample(identifier,min(self.settings.followup_comments,remaining),self.settings.followup_reply_requests)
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
    def global_discovery_exhausted(self):
        r,s=self.resources,self.settings
        return (r.cancelled.is_set() or r.collection_requests>=s.collection_limit or
                len(self.store.bundles())>=s.max_videos or len(self.store.records())>=s.max_evidence or
                (not self.source.synthetic and (r.model_requests>=s.model_requests-s.analysis_reserve or r.unknown_model_requests>0 or r.discovery_model_blocked
                    or r.input_tokens>=s.input_tokens or r.output_tokens>=s.output_tokens)))
    async def discover(self,account,manual):
        self.resources.check()
        task=DiscoveryTask(self,account,self.plan)
        result={'account':account.model_dump(mode='json'),'key':account.key,'origin':'user' if manual else 'automatic',
                'status':'in progress','discovery':[],'errors':[],'assessment':None,'additional_comments':0,'additional_videos':0}
        self.outcomes.append(result)
        self.emit('discovery','assignment','Discover additional evidence',account.key)
        self.resources.candidate_collection_end=self.resources.collection_requests+self.settings.candidate_collection_requests
        try:
            if not self.sufficient(account.key):
                await self.backend.discover(task)
            result['status']='sufficient' if self.sufficient(account.key) else ('technical failure' if task.errors and not any('sampled' in h for h in task.history) else ('budget limited' if task.budget_errors else 'insufficient evidence'))
        except BudgetExceeded as exc:
            result['status']='sufficient' if self.sufficient(account.key) else 'budget limited'
            result['errors'].append(str(exc))
        except AIAError as exc:
            result['status']='sufficient' if self.sufficient(account.key) else 'technical failure'
            result['errors'].append(str(exc))
        except asyncio.CancelledError:
            result['status']='interrupted'
            raise
        finally:
            self.resources.candidate_collection_end=None
            result['discovery']=task.history
            result['errors'].extend(task.errors+task.budget_errors)
            rows=self.additional(account.key)
            result['additional_comments']=len(rows)
            result['additional_videos']=len({r.comment.discussion_key for r in rows})
            self.emit('discovery','completed',result['status'],account.key)
            self.checkpoint(self.report())
        return result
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
        for account in manual:
            if (self.global_discovery_exhausted() or self.resources.search_requests>=s.search_limit) and not self.sufficient(account.key):
                self.outcomes.append({'account':account.model_dump(mode='json'),'key':account.key,'origin':'user',
                    'status':'not attempted: global allowance','discovery':[],'errors':[],'assessment':None,'additional_comments':0,'additional_videos':0})
                continue
            await self.discover(account,True)
        # Account slots only belong to the deterministic scheduler; failures cannot grow the pool.
        for account in automatic[:s.maximum_candidates]:
            if self.automatic_sufficient>=s.automatic_target or ((self.global_discovery_exhausted() or self.resources.search_requests>=s.search_limit) and not self.sufficient(account.key)):
                break
            if self.automatic_attempted>=s.automatic_target:
                self.replacements+=1
                self.emit('orchestrator','replacement','Next ranked automatic candidate selected',account.key)
            self.automatic_attempted+=1
            result=await self.discover(account,False)
            if result['status']=='sufficient':
                self.automatic_sufficient+=1
            elif result['status']=='technical failure':
                # Do not walk the entire queue on a persistent provider failure.
                self.errors.append('Automatic discovery stopped after technical failure')
                break
            else:
                self.emit('orchestrator','slot_released','Automatic candidate had insufficient evidence',account.key)
            self.checkpoint(self.report())
        # Freeze accepted slots at discovery time; later shared samples may add evidence.
        accepted=[r for r in self.outcomes if r['status']=='sufficient']
        for result in accepted:
            self.resources.check()
            key=result['key']
            account=next(a for a in manual+automatic if a.key==key)
            self.emit('individual','assignment','Compare collected statements',key)
            try:
                output,visible=await self.backend.individual(self,account)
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
                validate_collective(output,targets,self.store,visible)
                self.collective=output.model_dump(mode='json')
            except AIAError as exc:
                self.errors.append('Collective: '+str(exc))
            self.emit('collective','completed','Collective analysis finished')
        if self.automatic_sufficient>=s.automatic_target:
            self.stop_reason='Automatic target reached'
        elif self.global_discovery_exhausted() or self.resources.search_requests>=s.search_limit:
            self.stop_reason='Global discovery allowance reached'
        elif self.automatic_attempted>=s.maximum_candidates:
            self.stop_reason='Maximum automatic candidates reached'
        else:
            self.stop_reason='Candidate queue ended or discovery stopped'
    def report(self):
        targets={r['key'] for r in self.outcomes}
        rows=self.store.records(accounts=targets)
        original_rows=self.store.records(discussion=self.original.discussion.key) if self.original else ()
        evidence={r.evidence_id:r for r in (*original_rows,*rows)}
        patterns=participation_patterns(tuple(evidence.values()),targets,limit=20)
        return {'schema_version':2,'source':'synthetic' if self.source.synthetic else 'live YouTube API',
                'backend':self.backend.name,'model':getattr(self.backend,'model_name',None),'settings':self.settings.model_dump(mode='json'),
                'original':self.original.discussion.model_dump(mode='json') if self.original else None,
                'plan':self.plan.model_dump(mode='json') if self.plan else None,
                'stop_reason':self.stop_reason,'errors':self.errors,'automatic_attempted':self.automatic_attempted,
                'automatic_sufficient':self.automatic_sufficient,'replacements':self.replacements,
                'outcomes':self.outcomes,'collective':self.collective,'usage':self.resources.snapshot(),
                'coverage':[{'video':b.discussion.model_dump(mode='json'),'sampled':len(b.comments),
                             'complete':b.complete,'limitations':b.limitations} for b in self.store.bundles()],
                'evidence':[r.model_dump(mode='json') for r in evidence.values()],
                'reply_interactions':reply_interactions(tuple(evidence.values()),targets),
                'participation':[{'accounts':p.account_keys,'videos':p.discussion_keys,'evidence_ids':p.evidence_ids} for p in patterns],
                'limitations':['Samples are not complete account histories. Absence of evidence is not evidence of absence.',
                    'Observations cannot establish undisclosed compensation, automation, or intent.']}
