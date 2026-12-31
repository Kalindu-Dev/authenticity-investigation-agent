"""Fixed user settings and independently editable advanced allowances. No calibration."""
from pydantic import Field, model_validator
from aia.models import Record
from aia.limits import HARD_LIMITS

class Settings(Record):
    video_url: str = Field(min_length=1, max_length=2000)
    # Empty is permitted for the video-loading operation only. Live execution requires an objective.
    instructions: str = Field(default='', max_length=20000)
    selected_comments: tuple[str,...] = Field(default=(), max_length=100)
    selected_accounts: tuple[str,...] = Field(default=(), max_length=100)
    excluded_comments: tuple[str,...] = Field(default=(), max_length=1000)
    excluded_accounts: tuple[str,...] = Field(default=(), max_length=1000)
    automatic_target: int = Field(default=10, ge=0, le=100)
    maximum_candidates: int = Field(default=100, ge=0, le=HARD_LIMITS.maximum_candidates)
    ranking: str = Field(default='score', pattern='^(score|rank)$')
    included_effort: str = Field(default='extended', pattern='^(standard|extended|maximum)$')
    depth_profile: str = Field(default='balanced', pattern='^(quick|balanced|thorough)$')
    # None inherits the profile or lets the strategist select an applicable evidence floor.
    discussion_target: int | None = Field(default=None, ge=1, le=5000)
    search_topics: int | None = Field(default=None, ge=1, le=100)
    search_pages_per_topic: int | None = Field(default=None, ge=1, le=50)
    minimum_additional_comments: int | None = Field(default=None, ge=0, le=10000)
    minimum_additional_videos: int | None = Field(default=None, ge=0, le=5000)
    completion_mode: str | None = Field(default=None, pattern='^(fixed_coverage|evidence_or_coverage|original_only)$')
    expansion_increment: int | None = Field(default=None, ge=1, le=5000)
    maximum_coverage: int | None = Field(default=None, ge=1, le=5000)
    reserve_candidates: int = Field(default=5, ge=0, le=100)
    final_individual: bool = True
    final_collective: bool = True
    factual_analysis: bool = True
    prompt_cache_mode: str = Field(default='auto', pattern='^(auto|implicit|explicit)$')
    model_retries: int = Field(default=1, ge=0, le=5)
    cache_enabled: bool = True
    cache_retention_hours: int = Field(default=24, ge=1, le=24)
    initial_comments: int = Field(default=300, ge=1, le=10000)
    initial_reply_requests: int = Field(default=20, ge=0, le=1000)
    followup_pages: int = Field(default=1000, ge=1, le=10000)
    scan_batch_pages: int = Field(default=20, ge=1, le=100)
    followup_reply_requests: int = Field(default=2000, ge=0, le=10000)
    search_limit: int = Field(default=100, ge=0, le=HARD_LIMITS.search_limit)
    daily_search_limit: int = Field(default=100, ge=0, le=10000)
    daily_collection_limit: int = Field(default=10000, ge=0, le=100000)
    collection_limit: int = Field(default=4000, ge=1, le=HARD_LIMITS.collection_limit)
    search_results: int = Field(default=50, ge=1, le=50)
    max_evidence: int = Field(default=100000, ge=500, le=HARD_LIMITS.max_evidence)
    max_videos: int = Field(default=2000, ge=1, le=HARD_LIMITS.max_videos)
    timeout_seconds: int = Field(default=5400, ge=10, le=HARD_LIMITS.timeout_seconds)
    model_requests: int = Field(default=40, ge=1, le=HARD_LIMITS.model_requests)
    analysis_reserve: int = Field(default=4, ge=0, le=5000)
    input_tokens: int = Field(default=200000, ge=5000, le=HARD_LIMITS.input_tokens)
    output_tokens: int = Field(default=30000, ge=512, le=HARD_LIMITS.output_tokens)
    model_timeout_seconds: int = Field(default=600, ge=30, le=HARD_LIMITS.model_timeout_seconds)
    max_output_tokens: int = Field(default=4000, ge=256, le=HARD_LIMITS.max_output_tokens)
    context_chars: int = Field(default=120000, ge=3000, le=HARD_LIMITS.context_chars)
    analysis_time_reserve: int = Field(default=600, ge=0, le=14400)
    analysis_input_reserve: int = Field(default=30000, ge=0, le=20000000)
    analysis_output_reserve: int = Field(default=8000, ge=0, le=10000000)
    agent_turns: int = Field(default=8, ge=1, le=500)
    retries: int = Field(default=2, ge=0, le=HARD_LIMITS.retries)
    cached_input_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    cache_write_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    input_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    output_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    spending_limit: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False)
    web_verification: bool = True
    strategist_model: str = ''
    manager_model: str = ''
    content_model: str = ''
    factual_model: str = ''
    patterns_model: str = ''
    individual_model: str = ''
    collective_model: str = ''

    @model_validator(mode='after')
    def check_limits(self):
        HARD_LIMITS.enforce(self)
        coverage_ceiling=self.maximum_coverage if self.completion_mode!='fixed_coverage' else self.discussion_target
        if coverage_ceiling is not None and self.minimum_additional_videos is not None and self.minimum_additional_videos > coverage_ceiling:
            raise ValueError('Minimum additional videos cannot exceed discussion coverage target')
        if self.maximum_coverage is not None and self.discussion_target is not None and self.maximum_coverage < self.discussion_target:
            raise ValueError('Maximum coverage cannot be below initial coverage')
        for reserve,total in [('analysis_time_reserve','timeout_seconds'),('analysis_input_reserve','input_tokens'),('analysis_output_reserve','output_tokens'),('analysis_reserve','model_requests')]:
            if getattr(self,reserve)>=getattr(self,total): raise ValueError(f'{reserve} must be smaller than {total}')
        if self.initial_comments>self.max_evidence: raise ValueError('Initial sample cannot exceed retained evidence allowance')
        if self.scan_batch_pages>self.followup_pages: raise ValueError('Scan batch cannot exceed per-video pages')
        if self.maximum_candidates<self.automatic_target: raise ValueError('Maximum accounts must be at least target accounts')
        if self.max_output_tokens>self.output_tokens: raise ValueError('Per-response output limit exceeds total')
        if self.spending_limit is not None and (self.input_price is None or self.output_price is None):
            raise ValueError('Spending allowance requires both token prices')
        if self.spending_limit is not None and self.web_verification:
            raise ValueError('Disable hosted web verification when using a token-only spending ceiling; tool fees are separate')
        if set(self.selected_accounts)&set(self.excluded_accounts) or set(self.selected_comments)&set(self.excluded_comments):
            raise ValueError('Included and excluded selections conflict')
        return self


def configuration_notes(s):
    notes=[]
    if s.collection_limit<s.initial_reply_requests+2: notes.append('Collection allowance may not cover initial loading.')
    if s.analysis_output_reserve and s.analysis_output_reserve<s.max_output_tokens: notes.append('Protected output is smaller than one maximum response.')
    if s.discussion_target is not None and s.discussion_target>=s.max_videos: notes.append('Requested discussion coverage exceeds the follow-up slots available under the visited-video safeguard.')
    if s.model_requests-s.analysis_reserve<2: notes.append('Planning allowance leaves fewer than two requests before protected analysis.')
    if s.output_tokens-s.analysis_output_reserve<s.max_output_tokens: notes.append('Planning output allowance cannot reserve even one maximum response.')
    return notes
