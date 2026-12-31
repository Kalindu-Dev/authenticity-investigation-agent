"""Four live analytical roles, stable cache prefixes, and exact SDK invocation telemetry.

No Manager, Content, or Patterns model is constructed. The existing Agents SDK
continues to run the real Responses API tasks; discovery is independent of it.
"""
from __future__ import annotations
import asyncio
import hashlib
import inspect
import json
import re
from dataclasses import dataclass, field
from time import monotonic
from uuid import uuid4
from agents import Agent, ModelSettings, RunConfig, RunHooks, Runner, WebSearchTool
from agents import OpenAIResponsesModel
from openai import AsyncOpenAI
from aia.agents import prompts
from aia.agents.context import strategy_context, analysis_context, model_input, pack, prepared_chars
from aia.agents.engine import compact
from aia.strategy import Strategy, EvidenceReview
from aia.errors import AIAError, AgentError, BudgetExceeded, ConfigurationError
from aia.models import AccountAssessment, CollectiveAssessment, AccountFindingRepair, CollectiveFindingRepair
from aia.analysis.patterns import participation_patterns, reply_interactions


def jsonable(value):
    if hasattr(value,'model_dump'):return value.model_dump(mode='json')
    if isinstance(value,dict):return {str(k):jsonable(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [jsonable(v) for v in value]
    if value is None or isinstance(value,(str,int,float,bool)):return value
    if hasattr(value,'__dict__'):return jsonable(vars(value))
    return str(value)


def field_value(value,key,default=None):
    return value.get(key,default) if isinstance(value,dict) else getattr(value,key,default)


def supports_explicit(model):
    match=re.match(r'^gpt-(\d+)(?:\.(\d+))?(?:-|$)',model.casefold())
    return bool(match and (int(match[1])>=6 or (int(match[1])==5 and int(match[2] or 0)>=6)))


def safe_response_items(response):
    # Record returned messages and tool requests/results, not hidden/encrypted reasoning.
    return [jsonable(item) for item in response.output if field_value(item,'type')!='reasoning']


def cache_usage(response):
    raw=field_value(response,'raw_usage')
    details=field_value(raw,'input_tokens_details') if raw is not None else None
    if raw is None:details=field_value(response.usage,'input_tokens_details')
    cached=field_value(details,'cached_tokens')
    writes=field_value(details,'cache_write_tokens')
    return cached,writes,jsonable(raw) if raw is not None else None


@dataclass
class Context:
    engine: object
    role: str
    target: str | None = None
    purpose: str = ''
    invocation_id: str = field(default_factory=lambda:uuid4().hex)
    visible: set[str] = field(default_factory=set)
    source_urls: set[str] = field(default_factory=set)
    active_call: int | None = None
    started: float | None = None
    cache_mode: str = 'implicit'


class Hooks(RunHooks):
    async def on_llm_start(self,context,agent,system_prompt,input_items):
        c=context.context
        schema=agent.output_type.model_json_schema() if hasattr(agent.output_type,'model_json_schema') else {}
        tools=[{'name':getattr(t,'name',type(t).__name__),'description':getattr(t,'description',''),'schema':getattr(t,'params_json_schema',{})} for t in agent.tools]
        serial=[jsonable(item) for item in input_items if field_value(item,'type')!='reasoning']
        request={'system_prompt':system_prompt,'input_items':serial,'output_schema':schema,'tools':tools}
        size=len(json.dumps(dict(request,input_items=[jsonable(item) for item in input_items]),default=str,ensure_ascii=False).encode())
        # Conservative preflight. SDK hook context is not the complete HTTP envelope.
        estimate=(size if c.engine.settings.spending_limit is not None else (size+1)//2)+2048
        c.engine.resources.reserve_model(c.role,estimate)
        c.active_call=c.engine.resources.model_requests;c.started=monotonic()
        c.engine.emit(c.role,'model_start','Model request started',c.target,{'invocation_id':c.invocation_id,'call_id':c.active_call,'model':c.engine.backend.models[c.role],
            'purpose':c.purpose,'cache_mode':c.cache_mode,'estimated_input_tokens':estimate,'visible_evidence_ids':sorted(c.visible),'request':request})

    async def on_llm_end(self,context,agent,response):
        c=context.context;u=response.usage
        cached,writes,raw=cache_usage(response)
        c.engine.resources.settle_model(u.input_tokens,u.output_tokens,cached,writes)
        def add_url(url):
            if isinstance(url,str) and url.startswith(('https://','http://')):c.source_urls.add(url)
        for item in response.output:
            if field_value(item,'type')=='web_search_call':
                c.engine.resources.web_search_calls+=1
                for source in field_value(field_value(item,'action'),'sources') or []:add_url(field_value(source,'url'))
            for content in field_value(item,'content') or []:
                for annotation in field_value(content,'annotations') or []:
                    if field_value(annotation,'type')=='url_citation':add_url(field_value(annotation,'url'))
        c.engine.emit(c.role,'model_end','Model response received',c.target,{'invocation_id':c.invocation_id,'call_id':c.active_call,'model':c.engine.backend.models[c.role],
            'input_tokens':u.input_tokens,'output_tokens':u.output_tokens,'cached_input_tokens':cached,'cache_write_tokens':writes,'raw_usage':raw,
            'duration_seconds':round(monotonic()-c.started,6) if c.started is not None else None,'response':safe_response_items(response),'source_urls':sorted(c.source_urls)})
        c.active_call=None;c.started=None


class OpenAIBackend:
    name='OpenAI Agents SDK'
    def __init__(self,model,key,settings):
        self.client=AsyncOpenAI(api_key=key,max_retries=0,timeout=settings.model_timeout_seconds)
        self.model_name=model; self.settings=settings
        self.models={role:getattr(settings,role+'_model') or model for role in ('strategist','individual','factual','collective')}
        self.cache_modes={}; self.last_source_urls=set(); self.last_invocation={}
        fields=set(inspect.signature(ModelSettings).parameters)|set(getattr(ModelSettings,'__dataclass_fields__',{}))
        self.fields=fields
        for role,selected in self.models.items():
            explicit=supports_explicit(selected) and 'prompt_cache_options' in fields
            if settings.prompt_cache_mode=='explicit' and not explicit:
                raise ConfigurationError('Explicit prompt caching requires a supported model and Agents SDK; use Auto or Implicit for this model.')
            self.cache_modes[role]='explicit' if explicit and settings.prompt_cache_mode!='implicit' else 'implicit'
        self.instructions={'strategist':prompts.STRATEGIST,'individual':prompts.INDIVIDUAL,'factual':prompts.FACTUAL,'collective':prompts.COLLECTIVE}
        specs={'strategist':('Investigation Strategist',Strategy),'individual':('Account Analysis Agent',AccountAssessment),
               'factual':('Factual Verification Agent',EvidenceReview),'collective':('Collective Analysis Agent',CollectiveAssessment)}
        self.agents={role:self.make(role,name,output) for role,(name,output) in specs.items()}
        self.repairs={'individual':self.make('individual','Targeted Account Finding Repair',AccountFindingRepair,research=False),
                      'collective':self.make('collective','Targeted Collective Finding Repair',CollectiveFindingRepair,research=False)}

    def make(self,role,name,output,research=None):
        research=role=='factual' and self.settings.web_verification if research is None else research
        options={'max_tokens':self.settings.max_output_tokens,'parallel_tool_calls':False}
        if 'store' in self.fields:options['store']=False
        if 'preserve_raw_usage' in self.fields:options['preserve_raw_usage']=True
        if self.cache_modes[role]=='explicit':options['prompt_cache_options']={'mode':'explicit','ttl':'30m'}
        if research and 'response_include' in self.fields:options['response_include']=['web_search_call.action.sources','reasoning.encrypted_content']
        return Agent(name=name,instructions=None,model=OpenAIResponsesModel(model=self.models[role],openai_client=self.client),output_type=output,
                     tools=[WebSearchTool()] if research else [],model_settings=ModelSettings(**options))

    async def close(self):await self.client.close()

    async def run(self,ctx,shared,payload,*,agent=None,instructions=None,repeatable=False):
        e=ctx.engine;role=ctx.role
        ctx.cache_mode=self.cache_modes[role]
        agent=agent or self.agents[role]
        messages=model_input(instructions or self.instructions[role],shared,payload,ctx.cache_mode=='explicit',repeatable)
        if prepared_chars(messages)>e.settings.context_chars:raise BudgetExceeded('Prepared agent context exceeds configured allowance')
        self.last_invocation[(role,ctx.target)]=ctx.invocation_id
        e.emit(role,'invocation_prepared',ctx.purpose,ctx.target,{'invocation_id':ctx.invocation_id,'model':self.models[role],'cache_mode':ctx.cache_mode,'prefix_sha256':hashlib.sha256(messages[0]['content'][0]['text'].encode()).hexdigest(),'visible_evidence_ids':sorted(ctx.visible),'evidence_scope':payload.get('evidence_scope')})
        try:
            # No tool loop for nonresearch tasks. The factual role has a bounded number of SDK turns.
            async with asyncio.timeout(e.settings.model_timeout_seconds):
                result=await Runner.run(agent,input=messages,context=ctx,hooks=Hooks(),max_turns=e.settings.agent_turns if agent.tools else 1,run_config=RunConfig(tracing_disabled=True))
            self.last_source_urls=set(ctx.source_urls)
            output=result.final_output
            e.emit(role,'agent_output','Structured task output',ctx.target,{'invocation_id':ctx.invocation_id,'output':jsonable(output),'source_urls':sorted(ctx.source_urls)})
            return output
        except (AIAError,asyncio.CancelledError):raise
        except Exception as exc:
            e.emit(role,'invocation_error',f'Model task failed ({type(exc).__name__})',ctx.target,{'invocation_id':ctx.invocation_id})
            raise AgentError(f'Model execution failed ({type(exc).__name__})') from None
        finally:
            if ctx.active_call is not None:
                e.resources.abandon_model()
                e.emit(role,'model_unresolved','Model usage unavailable; reservation retained',ctx.target,{'invocation_id':ctx.invocation_id,'call_id':ctx.active_call,'duration_seconds':round(monotonic()-ctx.started,6) if ctx.started is not None else None})
            else:e.resources.abandon_model()

    async def strategy(self,e):
        shared,packet,visible=strategy_context(e)
        return await self.run(Context(e,'strategist',purpose='Generate executable discovery and analysis contracts',visible=visible),shared,packet)

    async def individual(self,e,account,repair=None):
        shared,packet,visible=analysis_context(e,'individual',{account.key},repair=repair)
        out=await self.run(Context(e,'individual',account.key,'Interpret qualified account evidence',visible=visible),shared,packet,repeatable=True)
        if packet['evidence_scope']['omitted']:
            out=out.model_copy(update={'limitations':[*out.limitations,'Some collected evidence did not fit the model context.']})
        return out,visible

    async def review(self,e,account,role,records,previous,final=False,repair=None,claims=None):
        if role!='factual':raise ConfigurationError('Only factual verification is a separate specialist in v0.6.0')
        shared,packet,visible=analysis_context(e,'factual',{account.key},records,claims=claims,repair=repair)
        out=await self.run(Context(e,'factual',account.key,'Verify relevant concrete claims',visible=visible),shared,packet,repeatable=True)
        if packet['evidence_scope']['omitted']:
            out=out.model_copy(update={'gaps':[*out.gaps,'Some collected evidence did not fit the factual context.']})
        return out,visible,set(self.last_source_urls)

    async def collective(self,e,targets,repair=None):
        shared,packet,visible=analysis_context(e,'collective',targets,repair=repair)
        rows=tuple(r for r in e.store.records(accounts=targets) if r.evidence_id in visible)
        hints={'recurring_participation':[{'account_keys':p.account_keys,'discussion_keys':p.discussion_keys,'evidence_ids':p.evidence_ids} for p in participation_patterns(rows,targets,limit=10) if len(p.evidence_ids)<=150],
               'direct_reply_edges':reply_interactions(rows,targets,limit=15)}
        # Include compact validated account conclusions and deterministic pointers only if they fit.
        notes=[{'account':o['key'],'summary':o['assessment']['summary'],'review_level':o['assessment']['review_level']} for o in e.outcomes if o['key'] in targets and o.get('assessment')]
        for name,extra in [('deterministic_hints',hints),('account_conclusions',notes)]:
            if prepared_chars(model_input(self.instructions['collective'],shared,dict(packet,**{name:extra})))<=e.settings.context_chars:packet[name]=extra
        out=await self.run(Context(e,'collective',purpose='Interpret cross-account evidence',visible=visible),shared,packet)
        if packet['evidence_scope']['omitted']:
            out=out.model_copy(update={'limitations':[*out.limitations,'Some collected evidence did not fit the model context.']})
        return out,visible

    async def repair_findings(self,e,role,targets,invalid,visible):
        ids={c.evidence_id for f,_ in invalid for c in f.citations}&set(visible)
        rows=[r for r in e.store.records(accounts=targets) if r.evidence_id in ids]
        # Only cited/related evidence from the original visible packet is eligible.
        if role=='collective':
            keys={k for f,_ in invalid for k in f.account_keys}&targets
            videos={v for f,_ in invalid for v in f.discussion_keys}
            rows+= [r for r in e.store.records(accounts=keys) if r.evidence_id in visible and r.evidence_id not in ids and r.comment.discussion_key in videos][:30]
        if not rows:return [],set()
        shared={'objective':e.plan.objective,'role':role}
        packet,repair_visible=pack(e,{'invalid_findings':[{'finding':f.model_dump(mode='json'),'error':error} for f,error in invalid],
              'allowed_accounts':sorted(targets)},rows,min(30000,e.settings.context_chars-4000),collective=role=='collective')
        instructions=self.instructions[role]+' Return only corrected finding items. Omit unsupported items. Do not regenerate the summary or valid findings.'
        out=await self.run(Context(e,role,next(iter(targets)) if role=='individual' else None,'Repair only invalid findings',visible=repair_visible),shared,packet,agent=self.repairs[role],instructions=instructions)
        return out.findings,repair_visible
