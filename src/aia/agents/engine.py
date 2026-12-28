"""Specialized task contexts, bounded tool results and an offline baseline."""
from __future__ import annotations
import json
from dataclasses import dataclass, field
from aia.errors import BudgetExceeded, CollectionError, EvidenceError
from aia.models import (Record, AccountAssessment, CollectiveAssessment, CollectiveFinding,
    Finding, Citation, Confidence, ReviewLevel, Signal)
from aia.analysis.patterns import participation_patterns, repeated_statements

class Plan(Record):
    topics: list[str]
    queries: list[str]

class DiscoveryOutcome(Record):
    summary: str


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


@dataclass
class DiscoveryTask:
    engine: object
    account: object
    plan: Plan
    examined: set = field(default_factory=set)
    queries: set = field(default_factory=set)
    offered: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    budget_errors: list = field(default_factory=list)
    tools: int = 0
    def consume(self):
        e = self.engine
        e.resources.check()
        if self.tools >= e.settings.agent_tools * e.settings.discovery_rounds:
            raise BudgetExceeded('Candidate tool allowance exhausted')
        self.tools += 1
        e.resources.tool_calls += 1
    async def search(self, query):
        self.consume()
        e = self.engine
        query = ' '.join(query.split())[:250]
        if not query:
            raise CollectionError('Empty query')
        key = query.casefold()
        if key in self.queries:
            return {'status':'duplicate query','videos':[]}
        if len(self.queries) >= e.settings.searches_per_candidate:
            raise BudgetExceeded('Candidate search allowance exhausted')
        self.queries.add(key)
        e.emit('discovery','tool_start','Search related videos',self.account.key,{'query':query})
        try:
            videos = await e.source.search(query,e.settings.search_results)
        except (CollectionError,BudgetExceeded) as exc:
            if isinstance(exc,CollectionError):
                self.errors.append(str(exc))
            else:
                self.budget_errors.append(str(exc))
            self.history.append({'query':query,'error':str(exc)})
            e.emit('discovery','tool_error',str(exc),self.account.key)
            raise
        videos = [v for v in videos if v['id'] != e.original.discussion.native_id]
        self.offered.update({v['id']:v for v in videos})
        self.history.append({'query':query,'results':[v['id'] for v in videos]})
        e.emit('discovery','tool_end',f'{len(videos)} candidate videos returned',self.account.key)
        return {'videos':videos}
    async def inspect(self, identifier):
        self.consume()
        e = self.engine
        if identifier not in self.offered:
            raise EvidenceError('Select a video returned by topic search')
        if identifier in self.examined:
            return {'status':'already examined'}
        if len(self.examined) >= e.settings.videos_per_candidate:
            raise BudgetExceeded('Candidate video allowance exhausted')
        self.examined.add(identifier)
        e.emit('discovery','tool_start','Examine related discussion sample',self.account.key,{'video':identifier})
        try:
            bundle = await e.sample(identifier)
        except (CollectionError,BudgetExceeded) as exc:
            if isinstance(exc,CollectionError):
                self.errors.append(str(exc))
            else:
                self.budget_errors.append(str(exc))
            self.history.append({'video':identifier,'error':str(exc)})
            e.emit('discovery','tool_error',str(exc),self.account.key)
            raise
        rows = e.store.records(accounts={self.account.key},discussion=bundle.discussion.key)
        result = {'video':identifier,'matches':len(rows),'sampled':len(bundle.comments),
                  'complete':bundle.complete,'limitations':bundle.limitations,
                  'evidence':records_packet(rows,3500)[0]}
        self.history.append({k:v for k,v in result.items() if k!='evidence'})
        e.emit('discovery','tool_end',f'{len(rows)} matching comments in {len(bundle.comments)} sampled',self.account.key)
        return result
    def enough(self):
        return self.engine.sufficient(self.account.key)


class Baseline:
    name = 'offline deterministic baseline'
    async def plan(self,e):
        title = e.original.discussion.title
        return Plan(topics=[title],queries=[title, title+' review',title+' discussion'])
    async def discover(self,task):
        for query in task.plan.queries[:task.engine.settings.searches_per_candidate]:
            try:
                results = await task.search(query)
                for video in results['videos']:
                    try:
                        await task.inspect(video['id'])
                    except CollectionError:
                        continue
                    if len(task.examined)>=task.engine.settings.videos_per_candidate:
                        return
            except CollectionError:
                continue
    async def individual(self,e,account):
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
    async def collective(self,e,targets):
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
