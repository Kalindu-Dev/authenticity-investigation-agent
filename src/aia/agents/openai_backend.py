"""Strategy, management and specialist Agents SDK definitions. No credentials in prompts or diagnostics."""
import json
from dataclasses import dataclass, field
from agents import Agent, ModelSettings, RunConfig, RunHooks, Runner, WebSearchTool
from agents import OpenAIResponsesModel
from openai import AsyncOpenAI
from aia.agents import prompts
from aia.completion import objective_defaults
from aia.agents.engine import compact, fit_evidence
from aia.strategy import Strategy, ManagerDecision, EvidenceReview, CAPABILITIES
from aia.errors import AIAError, AgentError, BudgetExceeded
from aia.models import AccountAssessment, CollectiveAssessment
from aia.analysis.patterns import participation_patterns, reply_interactions

@dataclass
class Context:
    engine: object
    role: str
    target: str | None = None
    source_urls: set[str] = field(default_factory=set)


class Hooks(RunHooks):
    async def on_llm_start(self,context,agent,system_prompt,input_items):
        c = context.context
        # Approximate token usage; use the stricter byte bound when the user opts into spending limits.
        schema = agent.output_type.model_json_schema() if agent.output_type else {}
        tools = [{'name':getattr(t,'name',type(t).__name__),'description':getattr(t,'description',''),'schema':getattr(t,'params_json_schema',{})} for t in agent.tools]
        size=len(json.dumps([system_prompt,input_items,schema,tools],default=str,ensure_ascii=False).encode())
        estimate=(size if c.engine.settings.spending_limit is not None else (size+1)//2)+2048
        c.engine.resources.reserve_model(c.role,estimate)
        c.engine.emit(c.role,'model_start','Model request started',c.target)
    async def on_llm_end(self,context,agent,response):
        c = context.context
        u = response.usage
        c.engine.resources.settle_model(u.input_tokens,u.output_tokens)
        def field_value(obj,key):return obj.get(key) if isinstance(obj,dict) else getattr(obj,key,None)
        def add_url(url):
            if isinstance(url,str) and url.startswith(('https://','http://')):c.source_urls.add(url)
        for item in response.output:
            if field_value(item,'type')=='web_search_call':
                c.engine.resources.web_search_calls+=1
                for source in field_value(field_value(item,'action'),'sources') or []:add_url(field_value(source,'url'))
            for content in field_value(item,'content') or []:
                for annotation in field_value(content,'annotations') or []:
                    if field_value(annotation,'type')=='url_citation':add_url(field_value(annotation,'url'))
        c.engine.emit(c.role,'model_end','Model response received',c.target,{'input_tokens':u.input_tokens,'output_tokens':u.output_tokens})


class OpenAIBackend:
    name = 'OpenAI Agents SDK'
    def __init__(self,model,key,settings):
        self.client = AsyncOpenAI(api_key=key,max_retries=0,timeout=settings.model_timeout_seconds)
        self.model_name = model
        self.models={role:getattr(settings,role+'_model') or model for role in ('strategist','manager','content','factual','patterns','individual','collective')}
        def make(role,name,instructions,output):
            research=role=='factual' and settings.web_verification
            options={'max_tokens':settings.max_output_tokens,'parallel_tool_calls':False}
            if research: options['response_include']=['web_search_call.action.sources']
            return Agent(name=name,instructions=instructions,model=OpenAIResponsesModel(model=self.models[role],openai_client=self.client),output_type=output,
                         tools=[WebSearchTool()] if research else [],model_settings=ModelSettings(**options))
        self.agents = {role:make(role,name,prompt,output) for role,name,prompt,output in [
            ('strategist','Investigation Strategist',prompts.STRATEGIST,Strategy),
            ('manager','Investigation Manager',prompts.MANAGER,ManagerDecision),
            ('content','Content Specialist',prompts.CONTENT,EvidenceReview),
            ('factual','Factual Verification Specialist',prompts.FACTUAL,EvidenceReview),
            ('patterns','Pattern and Consistency Specialist',prompts.PATTERNS,EvidenceReview),
            ('individual','Individual Analysis Agent',prompts.INDIVIDUAL,AccountAssessment),
            ('collective','Collective Analysis Agent',prompts.COLLECTIVE,CollectiveAssessment)]}
        self.last_source_urls=set()
    async def close(self):
        await self.client.close()
    async def run(self,ctx,payload):
        e=ctx.engine
        text=compact(payload)
        if len(text)>e.settings.context_chars:
            raise BudgetExceeded('Initial agent context exceeds configured allowance')
        try:
            result=await Runner.run(self.agents[ctx.role],input=text,context=ctx,
                hooks=Hooks(),max_turns=e.settings.agent_turns,
                run_config=RunConfig(tracing_disabled=True))
            self.last_source_urls=set(ctx.source_urls)
            return result.final_output
        except AIAError:
            raise
        except Exception as exc:
            raise AgentError(f'Model execution failed ({type(exc).__name__})') from None
        finally:
            e.resources.abandon_model()
    async def strategy(self,e):
        records=e.store.records(discussion=e.original.discussion.key)
        s=e.settings
        payload={'objective':s.instructions,'validation_feedback':e.strategy_feedback,'original':e.original.discussion.model_dump(mode='json'),
            'capabilities':CAPABILITIES,'available_models':self.models,'web_verification_enabled':s.web_verification,
            'settings':s.model_dump(mode='json'),'objective_defaults':objective_defaults(s),'usage':e.resources.snapshot(),
            'candidate_pool':[{'account':a.key,'included':i<len(e.manual),'selection_rank':i+1} for i,a in enumerate(e.manual+e.eligible)]}
        payload,_=fit_evidence(payload,records,s.context_chars)
        return await self.run(Context(e,'strategist'),payload)

    async def manage(self,e,state):
        return await self.run(Context(e,'manager'),state)

    async def review(self,e,account,role,records,previous,final=False,repair=None):
        # Research sees statements, not public account names or profile URLs. The assigned key is a local identifier for citation validation.
        all_records=records
        # Leave room for metadata and previous reviews. Prefer the unseen-first order
        # supplied by the executor; remaining records are explicitly reviewed in later packets.
        chosen=[]; used=0
        for row in records:
            size=len(compact(row.comment.model_dump(mode='json')))+100
            if used+size>e.settings.context_chars*0.65 and chosen:break
            chosen.append(row);used+=size
        records=tuple(chosen)
        payload=self.analysis_payload(e,records,repair)
        payload.update(assigned_account=account.key,strategy=e.plan.model_dump(mode='json'),
            previous_reviews=previous,final_review=final,completion_contract=e.contract.model_dump(mode='json') if e.contract else None)
        payload,visible=fit_evidence(payload,records,e.settings.context_chars)
        if not visible: raise BudgetExceeded('No specialist evidence fits context')
        if role=='factual':
            # The specialist needs the claims and citations, not real author identifiers.
            payload['assigned_account']='assigned-account'
            for row in payload['evidence']: row['account']='assigned-account'
        out=await self.run(Context(e,role,account.key),payload)
        if len(visible)<len(all_records):
            out=out.model_copy(update={'gaps':[*out.gaps,'This review packet included a subset of the collected account evidence.']})
        return out,visible,set(self.last_source_urls)

    def analysis_payload(self,e,records,repair):
        vids={r.comment.discussion_id for r in records}
        videos=[]; descriptions={}
        for b in e.store.bundles():
            d=b.discussion
            if d.native_id in vids:
                coverage=e.shared.coverage.get(d.native_id,{})
                if d.description: descriptions[d.native_id]=d.description
                videos.append({'id':d.native_id,'discussion_key':d.key,'title':d.title,'published_at':d.published_at.isoformat() if d.published_at else None,
                    'examined':coverage.get('examined',len(b.comments)),'complete':b.complete,'limitations':list(b.limitations)})
        parents={(r.comment.discussion_key,r.comment.parent_id) for r in records if r.comment.parent_id}
        context=[]
        target_ids={r.evidence_id for r in records}
        for r in e.store.records():
            c=r.comment
            if (c.discussion_key,c.native_id) in parents and r.evidence_id not in target_ids:
                context.append({'id':r.evidence_id,'video':c.discussion_id,'text':c.text,'parent_id':c.native_id})
        # Reserve most of the context for target evidence; ancillary context is explicitly bounded.
        payload={'guidance':e.settings.instructions,'validation_feedback':repair,'videos':videos,'parent_context':[],
                 'discovery_coverage':{'visited':len(e.shared.coverage),'complete':sum(c['complete'] for c in e.shared.coverage.values()),'examined':sum(c['examined'] for c in e.shared.coverage.values()),'required_remaining':len(e.pending_required()),'failed':len(e.shared.failed)},'discovery_stop':e.resources.discovery_stop or e.stop_reason,'completion_contract':e.contract.model_dump(mode='json') if e.contract else None}
        # Include video descriptions when useful context fits; reserve most room for evidence.
        room=max(0,e.settings.context_chars//5-len(compact(payload)))
        for video in videos:
            desc=descriptions.get(video['id'],'')
            size=len(compact(desc))+30
            if desc and size<=room:
                video['description']=desc; room-=size
            elif desc: video['description_omitted']=True
        room=max(0,e.settings.context_chars//3-len(compact(payload)))
        for row in context:
            size=len(compact(row))+1
            if size<=room: payload['parent_context'].append(row); room-=size
        payload['parent_context_omitted']=len(context)-len(payload['parent_context'])
        return payload

    async def individual(self,e,account,repair=None):
        records=e.store.records(accounts={account.key})
        payload=self.analysis_payload(e,records,repair)
        payload['assigned_account']=account.key
        payload['strategy']=e.plan.model_dump(mode='json') if e.plan else None
        payload['specialist_reviews']=e.reviews_for(account.key)
        payload,visible=fit_evidence(payload,records,e.settings.context_chars)
        if not visible: raise BudgetExceeded('No individual evidence fits the context allowance')
        if payload['evidence_scope']['omitted']:
            e.emit('individual','context_limited','Some evidence could not fit the configured context',account.key,payload['evidence_scope'])
        out=await self.run(Context(e,'individual',account.key),payload)
        if payload['evidence_scope']['omitted']:
            out=out.model_copy(update={'limitations':[*out.limitations,'Some collected evidence did not fit the configured model context.']})
        return out,visible

    async def collective(self,e,targets,repair=None):
        records=e.store.records(accounts=targets)
        payload=self.analysis_payload(e,records,repair)
        payload['assigned_accounts']=sorted(targets)
        payload['strategy']=e.plan.model_dump(mode='json') if e.plan else None
        payload['specialist_reviews']={k:e.reviews_for(k) for k in sorted(targets)}
        # Provide all target evidence that fits, not only preselected co-participation patterns.
        payload,visible=fit_evidence(payload,records,e.settings.context_chars)
        if not visible: raise BudgetExceeded('No collective evidence fits the context allowance')
        visible_records=tuple(r for r in records if r.evidence_id in visible)
        hints={'recurring_participation':[{'account_keys':p.account_keys,'discussion_keys':p.discussion_keys,'evidence_ids':p.evidence_ids}
                 for p in participation_patterns(visible_records,targets,limit=12) if len(p.evidence_ids)<=150],
               'direct_reply_edges':reply_interactions(visible_records,targets,limit=30)}
        # Hints do not replace full evidence. Add only if they fit, and never cite them as evidence.
        if len(compact(dict(payload,deterministic_hints=hints)))<=e.settings.context_chars:
            payload['deterministic_hints']=hints
        if payload['evidence_scope']['omitted']:
            e.emit('collective','context_limited','Some evidence could not fit the configured context',details=payload['evidence_scope'])
        out=await self.run(Context(e,'collective'),payload)
        if payload['evidence_scope']['omitted']:
            out=out.model_copy(update={'limitations':[*out.limitations,'Some collected evidence did not fit the configured model context.']})
        return out,visible
