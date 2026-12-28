"""Four specialized Agents SDK definitions. No credentials in prompts or diagnostics."""
import json
from dataclasses import dataclass
from agents import Agent, ModelSettings, RunConfig, RunHooks, Runner
from agents import OpenAIResponsesModel
from openai import AsyncOpenAI
from aia.agents import prompts
from aia.agents.engine import Plan, compact, records_packet
from aia.analysis.patterns import participation_patterns, reply_interactions
from aia.errors import AIAError, AgentError, BudgetExceeded
from aia.models import AccountAssessment, CollectiveAssessment

@dataclass
class Context:
    engine: object
    role: str
    target: str | None = None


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
                       'discovery':make('Evidence Discovery Agent',prompts.DISCOVERY,Plan),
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
                hooks=Hooks(),max_turns=1,
                run_config=RunConfig(tracing_disabled=True))
            return result.final_output
        except AIAError:
            raise
        except Exception as exc:
            raise AgentError(f'Model execution failed ({type(exc).__name__})') from None
        finally:
            e.resources.abandon_model()
    async def plan(self,e):
        # Topic planning needs language context, not identifiers or every comment.
        snippets=[]; seen=set()
        for r in e.store.records(discussion=e.original.discussion.key):
            text=' '.join(r.comment.text.split())[:240]
            key=text.casefold()
            if not text or key in seen: continue
            if len(compact(snippets+[text]))>min(3000,e.settings.context_chars//4): break
            seen.add(key); snippets.append(text)
            if len(snippets)>=20: break
        return await self.run(Context(e,'planning'),{'title':e.original.discussion.title[:500],
            'description':e.original.discussion.description[:500],'scope':e.settings.search_scope,'guidance':e.settings.instructions,'comment_excerpts':snippets})
    async def refine(self,e,history):
        return await self.run(Context(e,'discovery'),{'topics':e.plan.topics[:8],
            'scope':e.settings.search_scope,'guidance':e.settings.instructions[:500],
            'recent_coverage':history,
            'active_candidates':sum(o['status']=='in progress' for o in e.outcomes),
            'active_candidates_with_minimum_evidence':sum(o['status']=='in progress' and e.sufficient(o['key']) for o in e.outcomes),
            'previous_queries':[h['query'][:250] for h in e.shared.history if 'query' in h][-12:],
            'returned_titles':[v['title'][:120] for v in list(e.shared.offered.values())[:12]],
            'goal':'Propose distinct topical queries only if useful'})
    async def individual(self,e,account,repair=None):
        rows,visible=records_packet(e.store.records(accounts={account.key}),e.settings.context_chars-2500)
        out=await self.run(Context(e,'individual',account.key),{'assigned_account':account.key,
                     'guidance':e.settings.instructions,'evidence':rows,'validation_feedback':repair})
        return out,visible
    async def collective(self,e,targets,repair=None):
        records=e.store.records(accounts=targets)
        patterns=participation_patterns(records,targets,limit=10)
        ids={i for p in patterns for i in p.evidence_ids}
        chosen=tuple(r for r in records if r.evidence_id in ids) or records
        rows,visible=records_packet(chosen,e.settings.context_chars-2500)
        out=await self.run(Context(e,'collective'),{'guidance':e.settings.instructions[:500],'evidence':rows,'validation_feedback':repair,'observed_replies':reply_interactions(tuple(r for r in chosen if r.evidence_id in visible),targets,limit=3)})
        return out,visible
