"""Four specialized Agents SDK definitions. No credentials in prompts or diagnostics."""
import json
from dataclasses import dataclass
from agents import Agent, ModelSettings, RunConfig, RunHooks, Runner, RunContextWrapper, function_tool
from agents import OpenAIResponsesModel
from openai import AsyncOpenAI
from aia.agents import prompts
from aia.agents.engine import Plan, DiscoveryOutcome, compact, records_packet
from aia.analysis.patterns import participation_patterns, reply_interactions
from aia.errors import AIAError, AgentError, BudgetExceeded
from aia.models import AccountAssessment, CollectiveAssessment

@dataclass
class Context:
    engine: object
    role: str
    target: str | None = None
    task: object = None
    tool_count: int = 0


def tool_error(ctx, error):
    if isinstance(error,AIAError):
        return compact({'error':str(error)})
    raise error


def consume(ctx):
    c = ctx.context
    c.engine.resources.check()
    if c.tool_count >= c.engine.settings.agent_tools:
        raise BudgetExceeded('Agent tool allowance exhausted')
    c.tool_count += 1

@function_tool(failure_error_function=tool_error)
async def search_related_videos(ctx: RunContextWrapper[Context], query: str) -> str:
    """Search for videos about a relevant subject using a short topic query."""
    consume(ctx)
    return compact(await ctx.context.task.search(query))

@function_tool(failure_error_function=tool_error)
async def inspect_video(ctx: RunContextWrapper[Context], video_id: str) -> str:
    """Examine a bounded comment sample from a video returned by search."""
    consume(ctx)
    return compact(await ctx.context.task.inspect(video_id))


class Hooks(RunHooks):
    async def on_llm_start(self,context,agent,system_prompt,input_items):
        c = context.context
        # Conservatively reserve by serialized UTF-8 bytes plus tool/schema framing overhead.
        schema = agent.output_type.model_json_schema() if agent.output_type else {}
        tools = [{'name':t.name,'description':t.description,'schema':t.params_json_schema} for t in agent.tools]
        estimate = len(json.dumps([system_prompt,input_items,schema,tools],default=str,ensure_ascii=False).encode())+2048
        c.engine.resources.reserve_model(c.role,estimate)
        c.engine.emit(c.role,'model_start','Model request started',c.target)
    async def on_llm_end(self,context,agent,response):
        c = context.context
        u = response.usage
        c.engine.resources.settle_model(u.input_tokens,u.output_tokens)
        c.engine.emit(c.role,'model_end','Model response received',c.target,{'input_tokens':u.input_tokens,'output_tokens':u.output_tokens})


class OpenAIBackend:
    name = 'OpenAI Agents SDK'
    def __init__(self,model,key,settings):
        self.client = AsyncOpenAI(api_key=key,max_retries=0,timeout=60)
        self.model_name = model
        self.model = OpenAIResponsesModel(model=model,openai_client=self.client)
        def make(name,instructions,output,tools=None):
            return Agent(name=name,instructions=instructions,model=self.model,output_type=output,
                         tools=tools or [],model_settings=ModelSettings(max_tokens=settings.max_output_tokens,parallel_tool_calls=False))
        self.agents = {'planning':make('Investigation Planning Agent',prompts.PLANNING,Plan),
                       'discovery':make('Evidence Discovery Agent',prompts.DISCOVERY,DiscoveryOutcome,[search_related_videos,inspect_video]),
                       'individual':make('Individual Analysis Agent',prompts.INDIVIDUAL,AccountAssessment),
                       'collective':make('Collective Analysis Agent',prompts.COLLECTIVE,CollectiveAssessment)}
    async def close(self):
        await self.client.close()
    async def run(self,ctx,payload):
        e=ctx.engine
        text=compact(payload)
        if len(text)>e.settings.context_chars:
            raise BudgetExceeded('Initial agent context exceeds configured allowance')
        try:
            result=await Runner.run(self.agents[ctx.role],input=text,context=ctx,
                hooks=Hooks(),max_turns=e.settings.agent_turns if ctx.role=='discovery' else 1,
                run_config=RunConfig(tracing_disabled=True))
            return result.final_output
        except AIAError:
            raise
        except Exception as exc:
            raise AgentError(f'Model execution failed ({type(exc).__name__})') from None
        finally:
            e.resources.abandon_model()
    async def plan(self,e):
        rows,_=records_packet(e.store.records(discussion=e.original.discussion.key),max(1000,e.settings.context_chars//3))
        return await self.run(Context(e,'planning'),{'title':e.original.discussion.title[:500],
            'description':e.original.discussion.description[:500],'guidance':e.settings.instructions,'comments':rows})
    async def discover(self,task):
        e=task.engine
        for _ in range(e.settings.discovery_rounds):
            if e.resources.discovery_model_blocked or e.resources.unknown_model_requests:
                raise BudgetExceeded("Discovery model allowance exhausted or usage unresolved")
            if len(task.examined)>=e.settings.videos_per_candidate or (len(task.queries)>=e.settings.searches_per_candidate and not (task.offered.keys()-task.examined)):
                break
            before=(len(task.queries),len(task.examined))
            rows,_=records_packet(e.store.records(accounts={task.account.key}),max(1000,e.settings.context_chars//4))
            try:
                await self.run(Context(e,'discovery',task.account.key,task),{'topics':task.plan.topics[:8],
                    'suggested_queries':task.plan.queries[:8],'guidance':e.settings.instructions[:500],
                    'comments':rows,'previous_attempts':task.history[-8:],
                    'offered_videos':[v for k,v in task.offered.items() if k not in task.examined][:8],
                    'remaining_searches':e.settings.searches_per_candidate-len(task.queries),
                    'remaining_videos':e.settings.videos_per_candidate-len(task.examined),'sufficient':task.enough()})
            except AgentError:
                if before==(len(task.queries),len(task.examined)):
                    raise
            if before==(len(task.queries),len(task.examined)):
                break
    async def individual(self,e,account):
        rows,visible=records_packet(e.store.records(accounts={account.key}),e.settings.context_chars-2500)
        out=await self.run(Context(e,'individual',account.key),{'assigned_account':account.key,
                     'guidance':e.settings.instructions,'evidence':rows})
        return out,visible
    async def collective(self,e,targets):
        records=e.store.records(accounts=targets)
        patterns=participation_patterns(records,targets,limit=10)
        ids={i for p in patterns for i in p.evidence_ids}
        chosen=tuple(r for r in records if r.evidence_id in ids) or records
        rows,visible=records_packet(chosen,e.settings.context_chars-2500)
        out=await self.run(Context(e,'collective'),{'guidance':e.settings.instructions[:500],'evidence':rows,'observed_replies':reply_interactions(tuple(r for r in chosen if r.evidence_id in visible),targets,limit=3)})
        return out,visible
