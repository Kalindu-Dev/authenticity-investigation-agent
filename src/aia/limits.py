"""Application safety ceilings, separate from approved per-run budgets.

These are code-level ceilings, not quotas or suggested spending amounts.
"""
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class HardLimits:
    collection_limit: int = 2000
    search_limit: int = 100
    model_requests: int = 500
    input_tokens: int = 10_000_000
    output_tokens: int = 1_000_000
    timeout_seconds: int = 14_400
    maximum_candidates: int = 100
    max_evidence: int = 30_000
    max_videos: int = 200
    max_output_tokens: int = 64_000
    context_chars: int = 1_000_000
    model_timeout_seconds: int = 600
    retries: int = 2

    def as_dict(self):
        return asdict(self)

    def enforce(self, settings):
        for key, cap in self.as_dict().items():
            if getattr(settings, key) > cap:
                raise ValueError(f'{key} exceeds application hard ceiling ({cap:,})')


HARD_LIMITS = HardLimits()
