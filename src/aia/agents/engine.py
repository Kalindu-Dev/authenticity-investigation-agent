"""Specialized task contexts, bounded tool results and an offline baseline."""
from __future__ import annotations
import json
from aia.models import (Record, AccountAssessment, CollectiveAssessment, CollectiveFinding,
    Finding, Citation, Confidence, ReviewLevel, Signal)
from aia.analysis.patterns import participation_patterns, repeated_statements

class Plan(Record):
    topics: list[str]
    queries: list[str]

def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',',':'))


def records_packet(records, char_limit):
    rows, visible = [], set()
    # Round-robin over videos preserves cross-discussion coverage.
    groups = {}
    for r in records:
        groups.setdefault(r.comment.discussion_key, []).append(r)
    while any(groups.values()):
        for group in groups.values():
            if not group:
                continue
            r = group.pop(0)
            c = r.comment
            row = {'id':r.evidence_id,'video':c.discussion_id,'account':c.account_key,
                   'text':c.text[:1000],'parent':c.parent_id,'time':c.published_at.isoformat() if c.published_at else None}
            if len(compact(rows+[row])) > char_limit:
                return rows, visible
            rows.append(row)
            visible.add(r.evidence_id)
    return rows, visible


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
