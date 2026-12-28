"""Resolved settings. Every non-secret investigation limit is explicit."""
from pydantic import Field, model_validator
from aia.models import Record


class Settings(Record):
    video_url: str = Field(min_length=1, max_length=2000)
    instructions: str = Field(default="", max_length=2000)
    selected_comments: tuple[str, ...] = Field(default=(), max_length=50)
    selected_accounts: tuple[str, ...] = Field(default=(), max_length=50)
    automatic_target: int = Field(default=5, ge=0, le=30)
    maximum_candidates: int = Field(default=10, ge=0, le=100)
    ranking: str = Field(default="score", pattern="^(score|rank)$")
    initial_comments: int = Field(default=120, ge=1, le=500)
    initial_reply_requests: int = Field(default=8, ge=0, le=50)
    followup_comments: int = Field(default=150, ge=1, le=1000)
    followup_reply_requests: int = Field(default=3, ge=0, le=30)
    search_limit: int = Field(default=20, ge=0, le=100)
    collection_limit: int = Field(default=180, ge=1, le=2000)
    searches_per_candidate: int = Field(default=3, ge=1, le=12)
    candidate_collection_requests: int = Field(default=36, ge=1, le=500)
    videos_per_candidate: int = Field(default=5, ge=1, le=20)
    discovery_rounds: int = Field(default=3, ge=1, le=10)
    search_scope: str = Field(default="original channel", pattern="^(original channel|all channels)$")
    search_results: int = Field(default=5, ge=1, le=15)
    min_additional_comments: int = Field(default=1, ge=1, le=20)
    min_additional_videos: int = Field(default=1, ge=1, le=10)
    desired_additional_comments: int = Field(default=3, ge=1, le=100)
    desired_additional_videos: int = Field(default=2, ge=1, le=20)
    max_evidence: int = Field(default=5000, ge=500, le=30000)
    max_videos: int = Field(default=60, ge=1, le=200)
    timeout_seconds: int = Field(default=900, ge=10, le=14400)
    model_requests: int = Field(default=80, ge=1, le=500)
    analysis_reserve: int = Field(default=12, ge=0, le=100)
    input_tokens: int = Field(default=250000, ge=5000, le=5000000)
    output_tokens: int = Field(default=40000, ge=512, le=500000)
    max_output_tokens: int = Field(default=1500, ge=256, le=8000)
    context_chars: int = Field(default=16000, ge=3000, le=60000)
    retries: int = Field(default=1, ge=0, le=2)
    input_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    output_price: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    spending_limit: float | None = Field(default=None, gt=0, le=1000, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_limits(self):
        if self.maximum_candidates < self.automatic_target:
            raise ValueError("Maximum candidates must be at least automatic target")
        if self.analysis_reserve >= self.model_requests:
            raise ValueError("Analysis reserve must be smaller than model request limit")
        if self.max_output_tokens > self.output_tokens:
            raise ValueError("Per-response output limit exceeds total output allowance")
        if self.spending_limit is not None and (self.input_price is None or self.output_price is None):
            raise ValueError("A spending allowance requires both per-million-token prices")
        return self
