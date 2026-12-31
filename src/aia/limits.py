"""Broad technical validation bounds, not tuned investigation recommendations."""
from dataclasses import dataclass, asdict
@dataclass(frozen=True)
class HardLimits:
    collection_limit: int = 100000
    search_limit: int = 10000
    model_requests: int = 10000
    input_tokens: int = 200000000
    output_tokens: int = 50000000
    timeout_seconds: int = 86400
    maximum_candidates: int = 5000
    max_evidence: int = 1000000
    max_videos: int = 10000
    max_output_tokens: int = 128000
    context_chars: int = 4000000
    model_timeout_seconds: int = 1800
    retries: int = 5
    def as_dict(self): return asdict(self)
    def enforce(self,settings):
        for key,cap in self.as_dict().items():
            if getattr(settings,key)>cap: raise ValueError(f'{key} exceeds technical ceiling ({cap:,})')
HARD_LIMITS=HardLimits()
