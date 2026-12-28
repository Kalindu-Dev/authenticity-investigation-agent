"""Four specialized Agents SDK definitions. No credentials in prompts or diagnostics."""
import json
from dataclasses import dataclass
from agents import Agent, ModelSettings, RunConfig, RunHooks, Runner
from agents import OpenAIResponsesModel
from openai import AsyncOpenAI
from aia.agents import prompts
from aia.agents.engine import Plan, DiscoveryStrategy, compact, fit_evidence
from aia.errors import AIAError, AgentError, BudgetExceeded
from aia.models import AccountAssessment, CollectiveAssessment
from aia.analysis.patterns import participation_patterns, reply_interactions

@dataclass
class Context:
    engine: object
    role: str
    target: str | None = None


class Hooks(RunHooks):
    async def on_llm_start(self,context,agent,system_prompt,input_items):
        c = context.context
        # Approximate token usage; use the stricter byte bound when the user opts into spending limits.
        schema = agent.output_type.model_json_schema() if agent.output_type else {}
        tools = [{'name':t.name,'description':t.description,'schema':t.params_json_schema} for t in agent.tools]
        size=len(json.dumps([system_prompt,input_items,schema,tools],default=str,ensure_ascii=False).encode())
        estimate=(size if c.engine.settings.spending_limit is not None else (size+1)//2)+2048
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
        self.client = AsyncOpenAI(api_key=key,max_retries=0,timeout=settings.model_timeout_seconds)
        self.model_name = model
        self.model = OpenAIResponsesModel(model=model,openai_client=self.client)
        def make(name,instructions,output,tools=None):
            return Agent(name=name,instructions=instructions,model=self.model,output_type=output,
                         tools=tools or [],model_settings=ModelSettings(max_tokens=settings.max_output_tokens,parallel_tool_calls=False))
        self.agents = {'planning':make('Investigation Planning Agent',prompts.PLANNING,Plan),
                       'discovery':make('Evidence Discovery Agent',prompts.DISCOVERY,DiscoveryStrategy),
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
                hooks=Hooks(),max_turns=6,
                run_config=RunConfig(tracing_disabled=True))
            return result.final_output
        except AIAError:
            raise
        except Exception as exc:
            raise AgentError(f'Model execution failed ({type(exc).__name__})') from None
        finally:
            e.resources.abandon_model()
    async def plan(self,e):
        # Supply the original discussion and full distinct comments as space permits.
        records=e.store.records(discussion=e.original.discussion.key)
        payload={'title':e.original.discussion.title,'description':e.original.discussion.description,
                 'scope':e.settings.search_scope,'guidance':e.settings.instructions,
                 'original_video':e.original.discussion.native_id}
        # Planning does not need stable author identifiers or full metadata for every comment.
        texts=[]; seen=set(); used=len(compact(dict(payload,comments=[])))+256
        for r in records:
            text=r.comment.text; key=' '.join(text.casefold().split())
            if not key or key in seen: continue
            seen.add(key)
            size=len(compact(text))+1
            if used+size>e.settings.context_chars: continue
            texts.append(text); used+=size
        payload.update(comments=texts,original_sample_size=len(records),included_distinct_comments=len(texts))
        if len(compact(payload))>e.settings.context_chars:
            raise BudgetExceeded('Planning metadata exceeds context allowance; increase context characters')
        return await self.run(Context(e,'planning'),payload)

    async def refine(self,e,history):
        s=e.settings
        payload={'topics':e.plan.topics,'scope':s.search_scope,'guidance':s.instructions,
                 'original_title':e.original.discussion.title,'recent_coverage':history,
                 'candidate_progress':[{'status':o['status'],'manual':o['origin']=='user',
                    'additional_comments':len(e.additional(o['key'])), 'desired_met':e.discovery_goal(o['key'])} for o in e.outcomes],
                 'previous_queries':[h['query'] for h in e.shared.history if 'query' in h],
                 'remaining_search_requests':max(0,s.search_limit-e.resources.search_requests),
                 'remaining_collection_requests':max(0,s.collection_limit-e.resources.collection_requests),
                 'per_video_top_level_page_limit':s.followup_pages,'per_video_extra_reply_limit':s.followup_reply_requests,
                 'reply_allocation':e.resources.reply_allocation,'discovery_time_remaining_seconds':round(e.resources.discovery_time_left()),
                 'eligible_account_count':len(e.scan_targets),
                 'available_videos':[]}
        used=len(compact(payload))+256
        available=set(e.shared.available())
        for vid in e.shared.ordered():
            v=e.shared.offered[vid]; coverage=e.shared.coverage.get(vid,{})
            row={'id':vid,'title':v['title'],'description':v.get('description',''),
                 'examined':coverage.get('examined',0),'matching_comments':coverage.get('matching_comments',0),
                 'top_level_pages':coverage.get('top_level_pages',0),'reported_comment_count':coverage.get('reported_video_comment_count'),
                 'unexamined_replies':coverage.get('unexamined_replies_in_seen_threads'),
                 'can_continue':vid in available}
            size=len(compact(row))+1
            if used+size>s.context_chars: continue
            payload['available_videos'].append(row); used+=size
        return await self.run(Context(e,'discovery'),payload)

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
        payload={'guidance':e.settings.instructions,'validation_feedback':repair,'videos':videos,'parent_context':[]}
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
