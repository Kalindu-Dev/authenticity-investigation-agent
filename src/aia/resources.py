"""Serial execution budgets, tracked independently from provider billing."""
from dataclasses import dataclass, field
from time import monotonic
from threading import Event
from aia.config import Settings
from aia.errors import BudgetExceeded


@dataclass
class Resources:
    settings: Settings
    cancelled: Event = field(default_factory=Event)
    started: float = field(default_factory=monotonic)
    search_requests: int = 0
    collection_requests: int = 0
    model_requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    unknown_model_requests: int = 0
    unresolved_input_estimate: int = 0
    unresolved_output_estimate: int = 0
    tool_calls: int = 0
    by_agent: dict = field(default_factory=dict)
    by_endpoint: dict = field(default_factory=dict)
    cache_hits: dict = field(default_factory=dict)
    candidate_collection_end: int | None = None
    discovery_model_blocked: bool = False
    provider_search_blocked: bool = False
    provider_collection_blocked: bool = False
    pending: tuple[str, int, int] | None = None

    def check(self):
        if self.cancelled.is_set():
            raise BudgetExceeded('Investigation cancelled')
        if monotonic() - self.started >= self.settings.timeout_seconds:
            raise BudgetExceeded('Investigation time budget exhausted')

    def reserve_api(self, search: bool, endpoint: str | None = None):
        self.check()
        if (search and self.provider_search_blocked) or (not search and self.provider_collection_blocked):
            raise BudgetExceeded('YouTube provider quota exhausted for this request category')
        key = 'search_requests' if search else 'collection_requests'
        limit = self.settings.search_limit if search else self.settings.collection_limit
        if not search and self.candidate_collection_end is not None and self.collection_requests >= self.candidate_collection_end:
            raise BudgetExceeded('Shared discovery pass collection allowance exhausted')
        if getattr(self, key) >= limit:
            raise BudgetExceeded(f'{key} budget exhausted')
        setattr(self, key, getattr(self, key) + 1)
        if endpoint:
            self.by_endpoint[endpoint] = self.by_endpoint.get(endpoint, 0) + 1

    def cost(self, inputs=None, outputs=None):
        s = self.settings
        if s.input_price is None or s.output_price is None:
            return None
        return ((self.input_tokens+self.unresolved_input_estimate if inputs is None else inputs) * s.input_price +
                (self.output_tokens+self.unresolved_output_estimate if outputs is None else outputs) * s.output_price) / 1e6

    def reserve_model(self, role: str, estimated_input: int):
        self.check()
        s = self.settings
        if self.pending or (self.unknown_model_requests and s.spending_limit is not None):
            raise BudgetExceeded('Model usage is unresolved; further calls blocked by active reservation or spending safeguard')
        ceiling = s.model_requests - (s.analysis_reserve if role in {'planning','discovery'} else 0)
        output = s.max_output_tokens
        used_input=self.input_tokens+self.unresolved_input_estimate
        used_output=self.output_tokens+self.unresolved_output_estimate
        if (self.model_requests >= ceiling or used_input + estimated_input > s.input_tokens or
                used_output + output > s.output_tokens):
            if role in {'planning','discovery'} and (self.model_requests>=ceiling or used_input>=s.input_tokens or used_output+output>s.output_tokens):
                self.discovery_model_blocked = True
            raise BudgetExceeded('Model request or token allowance exhausted')
        cost = self.cost(used_input + estimated_input, used_output + output)
        if s.spending_limit is not None and cost > s.spending_limit:
            if role in {'planning','discovery'}:
                self.discovery_model_blocked = True
            raise BudgetExceeded('Estimated spending allowance exhausted')
        self.model_requests += 1
        self.pending = (role, estimated_input, output)
        self.by_agent.setdefault(role, {'requests':0,'input_tokens':0,'output_tokens':0})['requests'] += 1

    def settle_model(self, inputs: int, outputs: int):
        if not self.pending:
            raise RuntimeError('No pending model request')
        role, _, _ = self.pending
        self.pending = None
        self.input_tokens += inputs
        self.output_tokens += outputs
        self.by_agent[role]['input_tokens'] += inputs
        self.by_agent[role]['output_tokens'] += outputs

    def abandon_model(self):
        if self.pending:
            _,estimated_input,output_ceiling=self.pending
            self.pending = None
            self.unknown_model_requests += 1
            # Keep actual reported tokens separate; charge unresolved reservations against future limits.
            self.unresolved_input_estimate+=estimated_input
            self.unresolved_output_estimate+=output_ceiling

    def snapshot(self):
        return {'search_requests':self.search_requests,'collection_requests':self.collection_requests,
                'model_requests':self.model_requests,'input_tokens':self.input_tokens,
                'output_tokens':self.output_tokens,'unknown_model_requests':self.unknown_model_requests,
                'unresolved_input_estimate':self.unresolved_input_estimate,'unresolved_output_estimate':self.unresolved_output_estimate,
                'tool_calls':self.tool_calls,'estimated_cost_usd':self.cost(),
                'elapsed_seconds':round(monotonic()-self.started,2),
                'by_agent':{k:dict(v) for k,v in self.by_agent.items()},
                'by_endpoint':dict(self.by_endpoint),'cache_hits':dict(self.cache_hits),
                'estimated_youtube_quota':{'search_calls':self.search_requests,'other_read_units':self.collection_requests},
                'provider_search_blocked':self.provider_search_blocked,'provider_collection_blocked':self.provider_collection_blocked,
                'discovery_model_blocked':self.discovery_model_blocked}
