"""Resolved settings. Every non-secret investigation limit is explicit."""
from pydantic import Field, model_validator
from aia.models import Record
from aia.limits import HARD_LIMITS


class Settings(Record):
    video_url: str = Field(min_length=1, max_length=2000)
    instructions: str = Field(default="", max_length=2000)
    selected_comments: tuple[str, ...] = Field(default=(), max_length=50)
    selected_accounts: tuple[str, ...] = Field(default=(), max_length=50)
    automatic_target: int = Field(default=5, ge=0, le=30)
    maximum_candidates: int = Field(default=10, ge=0, le=HARD_LIMITS.maximum_candidates)
    ranking: str = Field(default="score", pattern="^(score|rank)$")
    initial_comments: int = Field(default=120, ge=1, le=1000)
    initial_reply_requests: int = Field(default=8, ge=0, le=50)
    # Legacy report/settings field; live follow-up uses page limits instead.
    followup_comments: int = Field(default=150, ge=1, le=1000)
    followup_pages: int = Field(default=20, ge=1, le=200)
    scan_batch_pages: int = Field(default=4, ge=1, le=50)
    followup_reply_requests: int = Field(default=5, ge=0, le=100)
    search_limit: int = Field(default=20, ge=0, le=HARD_LIMITS.search_limit)
    collection_limit: int = Field(default=400, ge=1, le=HARD_LIMITS.collection_limit)
    searches_per_candidate: int = Field(default=5, ge=1, le=12)
    candidate_collection_requests: int = Field(default=100, ge=1, le=500)
    videos_per_candidate: int = Field(default=12, ge=1, le=50)
    discovery_rounds: int = Field(default=4, ge=1, le=10)
    search_scope: str = Field(default="original channel", pattern="^(original channel|all channels)$")
    search_results: int = Field(default=10, ge=1, le=50)
    min_additional_comments: int = Field(default=1, ge=1, le=20)
    min_additional_videos: int = Field(default=1, ge=1, le=10)
    desired_additional_comments: int = Field(default=3, ge=1, le=100)
    desired_additional_videos: int = Field(default=2, ge=1, le=20)
    max_evidence: int = Field(default=12000, ge=500, le=HARD_LIMITS.max_evidence)
    max_videos: int = Field(default=60, ge=1, le=HARD_LIMITS.max_videos)
    timeout_seconds: int = Field(default=1800, ge=10, le=HARD_LIMITS.timeout_seconds)
    model_requests: int = Field(default=160, ge=1, le=HARD_LIMITS.model_requests)
    analysis_reserve: int = Field(default=40, ge=0, le=450)
    input_tokens: int = Field(default=2000000, ge=5000, le=HARD_LIMITS.input_tokens)
    output_tokens: int = Field(default=250000, ge=512, le=HARD_LIMITS.output_tokens)
    model_timeout_seconds: int = Field(default=180, ge=30, le=HARD_LIMITS.model_timeout_seconds)
    max_output_tokens: int = Field(default=12000, ge=256, le=HARD_LIMITS.max_output_tokens)
    context_chars: int = Field(default=240000, ge=3000, le=HARD_LIMITS.context_chars)
    # Zero reserves preserve explicitly configured legacy/programmatic runs.
    analysis_time_reserve: int = Field(default=0, ge=0, le=7200)
    analysis_input_reserve: int = Field(default=0, ge=0, le=5000000)
    analysis_output_reserve: int = Field(default=0, ge=0, le=500000)
    adaptive_reply_allocation: bool = False
    reply_budget_share: float = Field(default=0.30, ge=0.05, le=0.80)
    configuration_trace: dict = Field(default_factory=dict)
    retries: int = Field(default=1, ge=0, le=HARD_LIMITS.retries)
    input_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    output_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    spending_limit: float | None = Field(default=None, gt=0, le=1000, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_limits(self):
        HARD_LIMITS.enforce(self)
        if self.analysis_time_reserve >= self.timeout_seconds:
            raise ValueError("Analysis time reserve must be smaller than total time")
        if self.analysis_input_reserve >= self.input_tokens or self.analysis_output_reserve >= self.output_tokens:
            raise ValueError("Analysis token reserves must be smaller than total token allowances")
        if self.scan_batch_pages > self.followup_pages:
            raise ValueError("Scan batch cannot exceed the per-video page limit")
        if self.maximum_candidates < self.automatic_target:
            raise ValueError("Maximum candidates must be at least automatic target")
        if self.analysis_reserve >= self.model_requests:
            raise ValueError("Analysis reserve must be smaller than model request limit")
        if self.max_output_tokens > self.output_tokens:
            raise ValueError("Per-response output limit exceeds total output allowance")
        if self.spending_limit is not None and (self.input_price is None or self.output_price is None):
            raise ValueError("A spending allowance requires both per-million-token prices")
        return self


# Profiles change only operational limits; candidate selection is independent.
PROFILES = {
    'Quick': dict(followup_pages=5, scan_batch_pages=2, followup_reply_requests=2,
                  collection_limit=90, candidate_collection_requests=30, search_limit=8,
                  searches_per_candidate=3, videos_per_candidate=6, discovery_rounds=3, timeout_seconds=600),
    'Balanced': {},
    'Thorough': dict(followup_pages=60, scan_batch_pages=6, followup_reply_requests=15,
                     collection_limit=1000, candidate_collection_requests=250, search_limit=35,
                     searches_per_candidate=8, videos_per_candidate=20, discovery_rounds=6, timeout_seconds=3600),
}

def configuration_notes(s):
    notes=[]
    if s.collection_limit < s.followup_pages+s.initial_reply_requests+2:
        notes.append('Collection budget may not cover even one full follow-up scan plus preview.')
    if s.candidate_collection_requests < s.scan_batch_pages+1:
        notes.append('Per-pass allowance is smaller than a typical scan batch; scans may be interrupted.')
    if s.desired_additional_comments<s.min_additional_comments or s.desired_additional_videos<s.min_additional_videos:
        notes.append('Desired evidence is below the minimum; the minimum takes precedence.')
    if s.candidate_collection_requests > s.collection_limit:
        notes.append('Per-pass collection allowance exceeds the global limit; the global limit wins.')
    if s.scan_batch_pages > s.candidate_collection_requests:
        notes.append('A scan visit may exhaust its shared-pass allowance before completion.')
    if s.analysis_reserve < (s.maximum_candidates if s.automatic_target else 0)+s.configuration_trace.get('manual_accounts',len(s.selected_accounts)+len(s.selected_comments))+1:
        notes.append('Analysis reserve may not cover all possible admitted accounts and the group, including replacements.')
    if s.analysis_output_reserve and s.analysis_output_reserve < s.max_output_tokens:
        notes.append('Protected output tokens are smaller than one maximum-length response.')
    if s.configuration_trace.get('planned_followup_videos',0) > s.max_videos-1:
        notes.append('The stored-video limit is below the planned follow-up coverage (the original video uses one slot).')
    suggested=s.configuration_trace.get('objective_collection_estimate',s.configuration_trace.get('recommended',{}).get('collection_limit'))
    if suggested and s.collection_limit < suggested*.75:
        notes.append(f'Collection allowance is below 75% of the calculated recommendation ({suggested:,}); discovery may stop early.')
    if s.configuration_trace.get('planned_followup_videos',0) and s.configuration_trace.get('estimated_affordable_videos',0)<s.configuration_trace['planned_followup_videos']:
        notes.append('The approved collection budget may not support the planned number of follow-up discussions at comparable depth.')
    if s.analysis_time_reserve and s.analysis_time_reserve < (s.maximum_candidates if s.automatic_target else 0)*15:
        notes.append('Protected analysis time may be small for the potential candidate count.')
    return list(dict.fromkeys(notes))
