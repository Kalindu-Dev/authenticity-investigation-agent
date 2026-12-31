"""Specialized task contexts, bounded tool results and an offline baseline."""
from __future__ import annotations
import json
from collections import deque
from aia.models import (AccountAssessment, CollectiveAssessment, CollectiveFinding,
    Finding, Citation, Confidence, ReviewLevel, Signal)
from aia.analysis.patterns import participation_patterns, repeated_statements

def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',',':'))


def records_packet(records, char_limit):
    """Fit whole records, interleaved by account/video; do not silently trim text."""
    rows, visible = [], set()
    groups = {}
    for r in records:
        groups.setdefault((r.comment.account_key,r.comment.discussion_key), deque()).append(r)
    used=2
    active=deque(groups.values())
    while active:
        group=active.popleft()
        r=group.popleft(); c=r.comment
        if group: active.append(group)
        row={'id':r.evidence_id,'video':c.discussion_id,'discussion_key':c.discussion_key,'account':c.account_key,
             'text':c.text,'parent':c.parent_id,'likes':c.score,
             'time':c.published_at.isoformat() if c.published_at else None}
        size=len(compact(row))+(1 if rows else 0)
        if used+size>char_limit: continue
        rows.append(row); visible.add(r.evidence_id); used+=size
    return rows, visible


def fit_evidence(payload, records, char_limit):
    """Preserve available context, and explicitly disclose any omitted evidence records."""
    packet=dict(payload,evidence=[],evidence_scope={'available':len(records),'included':0,'omitted':len(records)})
    rows, visible=records_packet(records,max(0,char_limit-len(compact(packet))-128))
    packet['evidence']=rows
    packet['evidence_scope']={'available':len(records),'included':len(rows),'omitted':len(records)-len(rows)}
    return packet,visible


class Baseline:
    name = 'offline deterministic baseline'
    async def individual(self,e,account,repair=None):
        records = e.store.records(accounts={account.key})
        findings = []
        for group in repeated_statements(records)[:10]:
            findings.append(Finding(signal=Signal.REPETITION,observation='The same normalized statement occurs in different sampled videos.',
                interpretation='Repeated wording may reflect a consistent opinion or reused text.',
                citations=[Citation(evidence_id=r.evidence_id,quote=r.comment.text[:1000]) for r in group[:10]],
                limitations=['Only normalized repetition was measured.']))
        return AccountAssessment(account_key=account.key,review_level=ReviewLevel.WEAK if findings else ReviewLevel.NONE,
            confidence=Confidence.LOW,summary='Deterministic repetition check; semantic analysis not performed.',findings=findings,
            limitations=['Offline baseline; not a model assessment.']),{r.evidence_id for r in records}
    async def collective(self,e,targets,repair=None):
        records = e.store.records(accounts=targets)
        findings=[]
        for p in participation_patterns(records,targets,limit=10):
            if len(p.evidence_ids)>150:
                continue
            findings.append(CollectiveFinding(signal=Signal.PARTICIPATION,account_keys=list(p.account_keys),discussion_keys=list(p.discussion_keys),
                observation='These accounts appeared in each listed sampled discussion.',
                interpretation='Shared interests are a possible explanation for co-participation.',
                citations=[Citation(evidence_id=i,quote=e.store.evidence(i).comment.text[:1000]) for i in p.evidence_ids],
                limitations=['Sampled co-participation only.']))
        return CollectiveAssessment(summary='Deterministic co-participation check.',findings=findings,
            limitations=['Offline baseline; no semantic assessment.']),{r.evidence_id for r in records}

    async def strategy(self,e):
        from aia.strategy import Strategy
        return Strategy(objective=e.settings.instructions or 'Offline fictional repeated-participation exercise',
            scope='all_channels',methods=['search'],initial_method='search',initial_upload_count=0,
            queries=[e.original.discussion.title],full_coverage=True,coverage_goal='Examine the fictional discussions',
            stages=['Collect','Review','Summarize'],specialists=['patterns'],
            evidence_criteria='A fictional follow-up statement is needed for a repeated-participation assessment.',
            qualifying_criteria='Not applicable in the offline assessment exercise.',target_mode='assessment',qualifying_specialists=[],
            review_batch_comments=5,review_interval_videos=5,included_effort_plan='Review the available fixture',included_coverage_target=0,candidate_priority=[],final_individual=True,final_collective=True,rationale='Offline fixture only',minimum_additional_comments=1,minimum_additional_videos=1)

    async def manage(self,e,state):
        from aia.strategy import ManagerDecision
        if state['available_videos']:
            return ManagerDecision(action='scan',query='',video_ids=[v['id'] for v in state['available_videos']],upload_count=0,candidate_keys=[],rationale='Examine available fictional discussions')
        from aia.discovery import query_key
        if state['can_search']:
            unused=[q for q in e.plan.queries if query_key(q) not in e.shared.queries]
            if unused:return ManagerDecision(action='search',query=unused[0],video_ids=[],upload_count=0,candidate_keys=[],rationale='Explore another planned fixture query')
        return ManagerDecision(action='finish',query='',video_ids=[],upload_count=0,candidate_keys=[],rationale='Available fixture exhausted')

    async def review(self,e,account,role,records,previous,final=False,repair=None):
        from aia.strategy import EvidenceReview
        rows=[r for r in records if r.comment.discussion_key!=e.original.discussion.key]
        return EvidenceReview(status='sufficient' if rows else 'needs_more',qualifying='undetermined',
            summary='Offline fixture: follow-up evidence available.' if rows else 'No follow-up evidence in supplied fixture rows.',
            citations=[Citation(evidence_id=r.evidence_id,quote=r.comment.text[:1000]) for r in rows[:10]],source_urls=[],gaps=[]),{r.evidence_id for r in records},set()
