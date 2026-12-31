"""Compact, stable-prefix model inputs. External evidence is always untrusted.

The common prefix contains only the approved task and invariant instructions.
The account-specific records, counts and repair feedback appear afterwards.
"""
from __future__ import annotations
from collections import deque
from aia.agents.engine import compact
from aia.errors import BudgetExceeded
from aia.completion import objective_defaults


EXECUTOR_CAPABILITIES={
    'uploads':'Enumerate preceding accessible uploads from the original channel playlist; verify publication and channel; extend the same ordered window without a new model call.',
    'search':'Search only approved queries, scope and page limits, with up to 50 results per page. Reuse previously retrieved pages. No author-history API.',
    'links':'Offer explicit video links in the original description, subject to scope verification.',
    'original_only':'Use the original loaded discussion, with no follow-up collection.',
    'scan':'Fetch unique accessible threads and replies; match stable author IDs against the full eligible original pool. Retain matched comments and necessary parent context.',
    'cache':'Investigation-local temporary SQLite response cache and indexed evidence, deduplicated by source ID. No repeated API calls for the same cached request.',
    'qualification':'Python counts additional comments and distinct discussions per account. It ranks, rejects insufficient candidates, and lazily admits replacements within the maximum. Manual accounts are never replaced. Numerical qualification is not evidence of suspicion.',
    'expansion':'Python repeats approved collection operations and extends the window by approved increments until the numerical target plus reserves and manual targets are met, or the coverage/resource/exhaustion boundary is reached. No AI calls during discovery. Fixed coverage is not expanded.',
    'analysis':'After discovery, one account analysis per numerically qualified candidate as needed. It interprets content, patterns, chronology, contradictions and counterevidence. Optional factual agent verifies relevant concrete claims; optional collective agent interprets cross-account evidence. No return to collection once analysis begins. Reserves are analyzed only if needed.',
    'validation':'Python validates exact evidence IDs and quotes and group scope; invalid findings receive a compact repair task, not entire-report regeneration. Report limitations and missing evidence explicitly.',
}


def model_input(instructions, shared, dynamic, explicit=False, repeatable=False):
    stable={'prompt_version':'aia-0.6.0','approved_task':shared}
    block={'type':'input_text','text':instructions+'\n'+compact(stable)}
    if explicit and repeatable:block['prompt_cache_breakpoint']={'mode':'explicit'}
    return [{'role':'developer','content':[block]}, {'role':'user','content':[{'type':'input_text','text':compact(dynamic)}]}]


def prepared_chars(messages):
    """Count actual prepared text, not JSON escaping of already serialized JSON."""
    return 128+sum(len(block.get("text", "")) for message in messages for block in message.get("content", ()))


def analysis_shared(e,role):
    p=e.plan
    return {'objective':p.objective,'user_objective':e.settings.instructions,
            'evidence_criteria':p.evidence_criteria,'qualifying_criteria':p.qualifying_criteria,
            'target_mode':p.target_mode,'analytical_dimensions':[r for r in p.specialists if r!='factual'],
            'qualifying_specialists':p.qualifying_specialists,'factual_requested':'factual' in p.specialists,
            'instructions':getattr(p,{'individual':'account_analysis_instructions','factual':'factual_analysis_instructions','collective':'collective_analysis_instructions'}[role]),
            'original_discussion_key':e.original.discussion.key,
            'approved_discovery_contract':e.contract.model_dump(mode='json') if e.contract else None}


def strategy_context(e):
    s=e.settings; d=e.original.discussion
    shared={'capabilities':EXECUTOR_CAPABILITIES,
            'rules':'Collection and numerical qualification are entirely deterministic. Plan both discovery and analysis. User approval may edit numerical objectives. No numerical resource allowance is automatically increased.'}
    dynamic={'user_objective':s.instructions,'original':{'id':d.native_id,'title':d.title,'channel':d.community,'published_at':str(d.published_at),'description':d.description[:6000]},
             'original_sample':{'comments':len(e.original.comments),'complete':e.original.complete,'limitations':list(e.original.limitations)},
             'selections':{'manual_count':len(e.manual),'eligible_automatic_count':len(e.eligible),'ranking':s.ranking,'initial_target':s.automatic_target,'maximum_accounts':s.maximum_candidates,'included_effort':s.included_effort},
             'settings':{'profile':s.depth_profile,'completion_mode':s.completion_mode,'explicit_objectives':{k:getattr(s,k) for k in ('discussion_target','maximum_coverage','expansion_increment','minimum_additional_comments','minimum_additional_videos','search_topics','search_pages_per_topic')},'defaults':objective_defaults(s),'final_individual':s.final_individual,'final_collective':s.final_collective,'factual_analysis':s.factual_analysis,'web_verification':s.web_verification,'limits':{k:getattr(s,k) for k in ('collection_limit','search_limit','max_videos','max_evidence','timeout_seconds','model_requests','input_tokens','output_tokens','context_chars')}},
             'validation_feedback':e.strategy_feedback}
    # A balanced sample supplies actual subject matter without indiscriminately
    # sending hundreds of complete comments or every account ID to the planner.
    rows=e.store.records(discussion=d.key)
    # Prioritize manually selected evidence, without changing the ranking used by Python.
    manual_keys={a.key for a in e.manual}
    rows=tuple(sorted(rows,key=lambda r:r.comment.account_key not in manual_keys))
    dynamic['original_sample']['identified_authors']=len({r.comment.account_key for r in rows if r.comment.account_key})
    dynamic,visible=pack(e,dynamic,rows,min(s.context_chars-len(compact(shared))-4500, max(12000,s.context_chars//2)),collective=False,metadata=False)
    return shared,dynamic,visible


def pack(e,dynamic,records,limit,*,collective=False,metadata=True,anonymous=False):
    """Fit whole records with the original and follow-up context explicitly marked."""
    records=tuple(records); original=e.original.discussion.key
    packet={**dynamic,'evidence':[],'videos':[],'parent_context':[],'evidence_scope':{'available':len(records),'included':0,'omitted':len(records),'parent_context_omitted':0}}
    # Stable interleaving by account and video avoids a single large discussion consuming the packet.
    groups={}
    for r in records:groups.setdefault((r.comment.account_key,r.comment.discussion_key),deque()).append(r)
    queue=deque(groups.values()); visible=set(); vids=set(); parent_keys=set(); used=len(compact(packet))+256
    metadata_by_key={b.discussion.key:b for b in e.store.bundles()}
    # Reserve room for relevant parent context and the final scope counters.
    room=max(0,int(limit*0.90)) if metadata else limit
    while queue:
        group=queue.popleft();r=group.popleft();c=r.comment
        if group:queue.append(group)
        row={'id':r.evidence_id,'discussion_key':c.discussion_key,'kind':'original' if c.discussion_key==original else 'follow-up','text':c.text,'time':c.published_at.isoformat() if c.published_at else None}
        if collective:row['account']=c.account_key
        if not metadata:row['manual_selection']=c.account_key in {a.key for a in e.manual}
        if c.parent_id:row['parent']='youtube:comment:'+c.parent_id
        if c.score is not None:row['likes']=c.score
        video=None
        if metadata and c.discussion_key not in vids:
            b=metadata_by_key[c.discussion_key];d=b.discussion
            video={'discussion_key':d.key,'title':d.title,'published_at':d.published_at.isoformat() if d.published_at else None,'complete':b.complete}
        added=len(compact(row))+1+(len(compact(video))+1 if video else 0)
        if used+added>room:continue
        packet['evidence'].append(row);visible.add(r.evidence_id);used+=added
        if video:packet['videos'].append(video);vids.add(c.discussion_key)
        if c.parent_id:parent_keys.add((c.discussion_key,c.parent_id))
    context=[]
    if metadata and parent_keys:
        context=[r for r in e.store.records() if (r.comment.discussion_key,r.comment.native_id) in parent_keys and r.evidence_id not in visible]
    for r in context:
        row={'id':r.evidence_id,'discussion_key':r.comment.discussion_key,'text':r.comment.text,'native_comment_id':r.comment.native_id}
        added=len(compact(row))+1
        if used+added>limit:continue
        packet['parent_context'].append(row);used+=added
    packet['evidence_scope']={'available':len(records),'included':len(visible),'omitted':len(records)-len(visible),'parent_context_omitted':len(context)-len(packet['parent_context'])}
    if len(compact(packet))>limit:raise BudgetExceeded('Task context exceeds configured character allowance')
    return packet,visible


def analysis_context(e,role,targets,records=None,claims=None,repair=None):
    shared=analysis_shared(e,role)
    records=e.store.records(accounts=targets) if records is None else tuple(records)
    dynamic={'coverage':{'discussions_examined':len(e.shared.coverage),'complete_discussions':sum(bool(c['complete']) for c in e.shared.coverage.values()),'stop_reason':e.completion_detail,'original_sample_complete':e.original.complete},
             'evidence_counts':{'additional_comments':sum(r.comment.discussion_key!=e.original.discussion.key for r in records),'additional_videos':len({r.comment.discussion_key for r in records if r.comment.discussion_key!=e.original.discussion.key}),'original_comments':sum(r.comment.discussion_key==e.original.discussion.key for r in records)},
             'validation_feedback':repair}
    dynamic['original_discussion']={'title':e.original.discussion.title,'published_at':str(e.original.discussion.published_at)}
    if role=='individual':dynamic['assigned_account']=next(iter(targets))
    elif role=='collective':dynamic['assigned_accounts']=sorted(targets)
    if claims is not None:dynamic['claims_to_verify']=claims
    limit=e.settings.context_chars-len(compact(shared))-4500
    packet,visible=pack(e,dynamic,records,limit,collective=role=='collective',anonymous=role=='factual')
    if not visible:raise BudgetExceeded('No relevant evidence fits the configured context')
    return shared,packet,visible
