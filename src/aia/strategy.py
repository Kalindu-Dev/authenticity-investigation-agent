"""Contracts shared by the strategist, manager, specialists and Python executor."""
from typing import Literal
from urllib.parse import urlsplit
from pydantic import model_validator
from aia.models import Record, Citation
from aia.errors import EvidenceError
from aia.validation import _citations

Specialist = Literal['content', 'factual', 'patterns']
Method = Literal['uploads', 'search', 'links', 'original_only']

CAPABILITIES = {
    'original_only': 'Assess the loaded discussion without further YouTube discovery when the objective does not require other discussions.',
    'uploads': 'Enumerate preceding accessible uploads of the original channel in upload-playlist order, with publication verification. No search requests. Can extend the same enumeration.',
    'search': 'Topical search for videos, up to 50 references per request, optionally restricted to original channel and earlier publication. Use search_next for returned pagination tokens. No author-history search.',
    'links': 'Offer explicit YouTube video links from the original description, subject to scope checks.',
    'scan': 'Batch video metadata and scan top-level threads with embedded replies, optionally enumerate all remaining accessible replies. Match stable author IDs locally across the fixed candidate pool.',
    'content': 'Interpret claims, narrative, relevance, promotional statements, meaning and counterexamples.',
    'factual': 'Evaluate factual claims. Optional hosted web research; distinguish verified, contradicted, disputed, opinion and unverified. No claim of verification without retrieved source references.',
    'patterns': 'Compare chronology, consistency, recurrence, wording, behavior and relationships across evidence.',
    'individual': 'Evidence-grounded final account synthesis including specialist results.',
    'collective': 'Evidence-grounded synthesis across accounts with validated evidence references.',
}

class Strategy(Record):
    objective: str
    scope: Literal['original_prior','original_channel','all_prior','all_channels']
    methods: list[Method]
    initial_method: Method
    initial_upload_count: int
    queries: list[str]
    full_coverage: bool
    coverage_goal: str
    stages: list[str]
    specialists: list[Specialist]
    evidence_criteria: str
    qualifying_criteria: str
    qualifying_specialists: list[Specialist]
    target_mode: Literal['assessment','qualifying_findings']
    review_batch_comments: int
    review_interval_videos: int
    included_effort_plan: str
    included_coverage_target: int
    candidate_priority: list[str]
    final_individual: bool
    final_collective: bool
    rationale: str
    completion_mode: Literal['fixed_coverage', 'evidence_or_coverage', 'original_only'] | None = None
    discussion_target: int | None = None
    minimum_additional_comments: int | None = None
    minimum_additional_videos: int | None = None

    expansion_increment: int | None = None
    maximum_coverage: int | None = None
    reserve_candidates: int | None = None
    account_analysis_instructions: str = ''
    factual_analysis_instructions: str = ''
    collective_analysis_instructions: str = ''

    @model_validator(mode='after')
    def validate_plan(self):
        if not self.objective.strip() or not self.evidence_criteria.strip() or not self.coverage_goal.strip():
            raise ValueError('Objective, coverage and evidence criteria must be explicit')
        if self.initial_method not in self.methods or not self.specialists:
            raise ValueError('Initial method and specialists must be declared')
        if 'original_only' in self.methods and len(set(self.methods))!=1:
            raise ValueError('Original-only cannot be mixed with follow-up methods')
        if 'uploads' in self.methods and not 1 <= self.initial_upload_count <= 5000:
            raise ValueError('Uploads require a positive initial coverage target')
        if 'search' in self.methods and (not self.queries or not self.queries[0].strip()):
            raise ValueError('Initial search requires a query')
        if not set(self.qualifying_specialists)<=set(self.specialists):
            raise ValueError('Qualifying specialists must be selected specialists')
        if self.target_mode=='qualifying_findings' and not self.qualifying_specialists:
            raise ValueError('Qualifying-findings targets require at least one qualifying specialist')
        if self.included_coverage_target<0 or len(set(self.candidate_priority))!=len(self.candidate_priority):
            raise ValueError('Invalid included coverage target or duplicate candidate priorities')
        if self.review_batch_comments<1 or self.review_interval_videos<1:
            raise ValueError('Review intervals must be positive')
        return self

class ManagerDecision(Record):
    action: Literal['uploads','search','search_next','links','scan','review','replace','finish']
    query: str
    video_ids: list[str]
    upload_count: int
    candidate_keys: list[str]
    rationale: str

class EvidenceReview(Record):
    status: Literal['sufficient','needs_more','low_relevance']
    qualifying: Literal['yes','no','undetermined']
    summary: str
    citations: list[Citation]
    source_urls: list[str]
    gaps: list[str]


def validate_review(review, engine, account, visible, role, verified_urls=()):
    if not review.summary.strip():
        raise EvidenceError('Specialist summary is empty')
    if review.citations:
        _citations(review.citations,engine.store,{account},visible)
    elif review.status=='sufficient' or review.qualifying=='yes':
        raise EvidenceError('Positive sufficiency or qualifying findings require evidence citations')
    if review.qualifying=='yes' and review.status!='sufficient':
        raise EvidenceError('Qualifying finding must meet sufficiency criteria')
    if role=='factual':
        for url in review.source_urls:
            parts=urlsplit(url)
            if parts.scheme not in {'https','http'} or not parts.hostname or parts.username is not None or parts.password is not None:
                raise EvidenceError('Invalid factual source URL')
        if any(url not in verified_urls for url in review.source_urls):
            raise EvidenceError('Factual sources must be returned by the research tool')
        if review.qualifying=='yes' and not review.source_urls:
            raise EvidenceError('Factual qualifying finding requires retrieved sources')
    elif review.source_urls:
        raise EvidenceError('Only the factual specialist can attach external sources')
