"""Specialized task contexts, bounded tool results and an offline baseline."""
from __future__ import annotations
import json
from collections import deque
from aia.models import (Record, AccountAssessment, CollectiveAssessment, CollectiveFinding,
    Finding, Citation, Confidence, ReviewLevel, Signal)
from aia.analysis.patterns import participation_patterns, repeated_statements

class Plan(Record):
    topics: list[str]
    queries: list[str]

class DiscoveryStrategy(Plan):
    priority_video_ids: list[str]
    rationale: str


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
    async def plan(self,e):
        title = e.original.discussion.title
        return Plan(topics=[title],queries=[title, title+' review',title+' discussion'])
    async def refine(self,e,history):
        return Plan(topics=[],queries=[])
    async def individual(self,e,account,repair=None):
        records = e.store.records(accounts={account.key})
        findings = []
        for group in repeated_statements(records)[:10]:
            findings.append(Finding(signal=Signal.REPETITION,observation='The same normalized statement occurs in different sampled videos.',
                interpretation='Repeated wording may reflect a consistent opinion or reused text.',
                citations=[Citation(evidence_id=r.evidence_id,quote=r.comment.text[:1000]) for r in group[:10]],
                limitations=['Text repetition alone does not establish motive or automation.']))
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
                interpretation='Co-participation may reflect shared interests; it does not establish coordination.',
                citations=[Citation(evidence_id=i,quote=e.store.evidence(i).comment.text[:1000]) for i in p.evidence_ids],
                limitations=['Sampled co-participation only.']))
        return CollectiveAssessment(summary='Deterministic co-participation check.',findings=findings,
            limitations=['Offline baseline; no semantic assessment.']),{r.evidence_id for r in records}
