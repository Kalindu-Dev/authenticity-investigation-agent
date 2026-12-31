"""Serial execution budgets, tracked independently from provider billing."""
from dataclasses import dataclass, field
from time import monotonic
from threading import Event
from aia.config import Settings
from aia.limits import HARD_LIMITS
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
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_detail_unknown_requests: int = 0
    unknown_cache_input_tokens: int = 0
    unknown_model_requests: int = 0
    unresolved_input_estimate: int = 0
    unresolved_output_estimate: int = 0
    tool_calls: int = 0
    by_agent: dict = field(default_factory=dict)
    by_endpoint: dict = field(default_factory=dict)
    cache_hits: dict = field(default_factory=dict)
    discovery_model_blocked: bool = False
    provider_search_blocked: bool = False
    provider_collection_blocked: bool = False
    pending: tuple[str, int, int] | None = None
    daily_quota: object | None = None
    daily_search_blocked: bool = False
    daily_collection_blocked: bool = False
    phase: str = 'initial'
    phase_started: float = field(default_factory=monotonic)
    phase_seconds: dict = field(default_factory=dict)
    discovery_stop: str | None = None
    web_search_calls: int = 0
    collective_expected: bool = False
    paused_at: float | None = None
    phase_usage: dict = field(default_factory=dict)
    phase_baseline: dict = field(default_factory=dict)

    def __post_init__(self):
        # Pydantic model_copy(update=...) does not validate: protect runtime entry points too.
        self.settings=Settings.model_validate(self.settings.model_dump())
        HARD_LIMITS.enforce(self.settings)

    def counters(self):
        return {k:getattr(self,k) for k in ('collection_requests','search_requests','model_requests','input_tokens','output_tokens','web_search_calls','tool_calls')}

    def set_phase(self, phase):
        now=self.paused_at if self.paused_at is not None else monotonic()
        self.phase_usage[self.phase]={k:v-self.phase_baseline.get(k,0)+self.phase_usage.get(self.phase,{}).get(k,0) for k,v in self.counters().items()}
        self.phase_baseline=self.counters()
        self.phase_seconds[self.phase]=self.phase_seconds.get(self.phase,0)+now-self.phase_started
        self.phase, self.phase_started=phase,now

    def pause_clock(self):
        if self.paused_at is not None:raise RuntimeError('Clock already paused')
        self.paused_at=monotonic()

    def resume_clock(self):
        if self.paused_at is None:return
        paused=monotonic()-self.paused_at
        self.started+=paused; self.phase_started+=paused; self.paused_at=None

    def elapsed(self):
        return (self.paused_at if self.paused_at is not None else monotonic())-self.started

    def discovery_time_left(self):
        return max(0,self.settings.timeout_seconds-self.settings.analysis_time_reserve-self.elapsed())

    def check_discovery(self):
        self.check()
        if self.settings.analysis_time_reserve and self.discovery_time_left()<=0:
            self.discovery_stop='Analysis time reserve reached'
            raise BudgetExceeded(self.discovery_stop)

    def collective_protection(self):
        s=self.settings
        if not self.collective_expected: return {'requests':0,'input_tokens':0,'output_tokens':0,'seconds':0}
        # Reserve a bounded tail for the group synthesis and repairs, not an
        # additional budget. Direct legacy runs keep their one-request safeguard.
        return {'requests':min(3,max(1,s.analysis_reserve),max(1,s.model_requests-1)),
                'input_tokens':s.analysis_input_reserve//3,
                'output_tokens':min(s.analysis_output_reserve//3,3*s.max_output_tokens),
                'seconds':min(3*s.model_timeout_seconds,s.analysis_time_reserve//3)}

    def individual_time_left(self):
        return max(0,self.settings.timeout_seconds-self.elapsed()-self.collective_protection()['seconds'])

    def allow_extra_replies(self):
        return True

    def check(self):
        if self.cancelled.is_set():
            raise BudgetExceeded('Investigation cancelled')
        if self.elapsed() >= self.settings.timeout_seconds:
            raise BudgetExceeded('Investigation time budget exhausted')

    def reserve_api(self, search: bool, endpoint: str | None = None):
        self.check_discovery() if self.phase=='discovery' else self.check()
        if (search and self.daily_search_blocked) or (not search and self.daily_collection_blocked):
            raise BudgetExceeded('Application daily YouTube safeguard reached')
        if (search and self.provider_search_blocked) or (not search and self.provider_collection_blocked):
            raise BudgetExceeded('YouTube provider quota exhausted for this request category')
        key = 'search_requests' if search else 'collection_requests'
        limit = self.settings.search_limit if search else self.settings.collection_limit
        if getattr(self, key) >= limit:
            raise BudgetExceeded(f'{key} budget exhausted')
        if self.daily_quota is not None:
            try:
                self.daily_quota.reserve(search)
            except BudgetExceeded:
                if search: self.daily_search_blocked=True
                else: self.daily_collection_blocked=True
                raise
        setattr(self, key, getattr(self, key) + 1)
        if endpoint:
            self.by_endpoint[endpoint] = self.by_endpoint.get(endpoint, 0) + 1

    def cost(self, inputs=None, outputs=None):
        s = self.settings
        if s.input_price is None or s.output_price is None:
            return None
        # Without reported cache detail, charge the conservative highest configured rate.
        worst=max(s.input_price,s.cache_write_price or s.input_price,s.cached_input_price or s.input_price)
        if inputs is not None or outputs is not None:
            return ((self.input_tokens+self.unresolved_input_estimate if inputs is None else inputs)*worst+(self.output_tokens+self.unresolved_output_estimate if outputs is None else outputs)*s.output_price)/1e6
        ordinary=max(0,self.input_tokens-self.cached_input_tokens-self.cache_write_tokens-self.unknown_cache_input_tokens)
        return (ordinary*s.input_price+self.unknown_cache_input_tokens*worst+self.cached_input_tokens*(s.cached_input_price if s.cached_input_price is not None else s.input_price)+self.cache_write_tokens*(s.cache_write_price if s.cache_write_price is not None else s.input_price)+self.unresolved_input_estimate*worst+(self.output_tokens+self.unresolved_output_estimate)*s.output_price)/1e6

    def reserve_model(self, role: str, estimated_input: int):
        if self.phase=='discovery':raise BudgetExceeded('Model calls are prohibited during deterministic discovery')
        discovery=self.phase!='analysis' and role in {'planning','discovery','strategist','manager','content','factual','patterns'}
        self.check_discovery() if discovery else self.check()
        s = self.settings
        if self.pending or (self.unknown_model_requests and s.spending_limit is not None):
            raise BudgetExceeded('Model usage is unresolved; further calls blocked by active reservation or spending safeguard')
        ceiling = s.model_requests - (s.analysis_reserve if discovery else 0)
        input_ceiling=s.input_tokens-(s.analysis_input_reserve if discovery else 0)
        output_ceiling=s.output_tokens-(s.analysis_output_reserve if discovery else 0)
        if role=='individual' or (self.phase=='analysis' and role in {'content','factual','patterns'}):
            protection=self.collective_protection()
            ceiling-=protection['requests']
            input_ceiling-=protection['input_tokens']
            output_ceiling-=protection['output_tokens']
        output = s.max_output_tokens
        used_input=self.input_tokens+self.unresolved_input_estimate
        used_output=self.output_tokens+self.unresolved_output_estimate
        if (self.model_requests >= ceiling or used_input + estimated_input > input_ceiling or
                used_output + output > output_ceiling):
            if discovery and (self.model_requests>=ceiling or used_input>=input_ceiling or used_output+output>output_ceiling):
                self.discovery_model_blocked = True
            raise BudgetExceeded('Model request or token allowance exhausted')
        cost = self.cost()
        if cost is not None:
            worst=max(s.input_price,s.cache_write_price or s.input_price,s.cached_input_price or s.input_price)
            cost+=(estimated_input*worst+output*s.output_price)/1e6
        if s.spending_limit is not None and cost > s.spending_limit:
            if role in {'planning','discovery','strategist','manager','content','factual','patterns'}:
                self.discovery_model_blocked = True
            raise BudgetExceeded('Estimated spending allowance exhausted')
        self.model_requests += 1
        self.pending = (role, estimated_input, output)
        self.by_agent.setdefault(role, {'requests':0,'input_tokens':0,'output_tokens':0})['requests'] += 1

    def settle_model(self, inputs: int, outputs: int, cached=None, writes=None):
        if not self.pending:
            raise RuntimeError('No pending model request')
        role, _, _ = self.pending
        self.pending = None
        self.input_tokens += inputs
        self.output_tokens += outputs
        self.by_agent[role]['input_tokens'] += inputs
        self.by_agent[role]['output_tokens'] += outputs
        unknown=cached is None or writes is None
        if unknown:self.cache_detail_unknown_requests+=1
        cached=max(0,min(inputs,int(cached or 0)));writes=max(0,min(inputs-cached,int(writes or 0)))
        self.cached_input_tokens+=cached;self.cache_write_tokens+=writes
        if unknown:self.unknown_cache_input_tokens+=inputs-cached-writes
        for k,v in [('cached_input_tokens',cached),('cache_write_tokens',writes)]:self.by_agent[role][k]=self.by_agent[role].get(k,0)+v

    def abandon_model(self):
        if self.pending:
            _,estimated_input,output_ceiling=self.pending
            self.pending = None
            self.unknown_model_requests += 1
            # Keep actual reported tokens separate; charge unresolved reservations against future limits.
            self.unresolved_input_estimate+=estimated_input
            self.unresolved_output_estimate+=output_ceiling

    def snapshot(self):
        phases=dict(self.phase_seconds)
        phases[self.phase]=phases.get(self.phase,0)+(self.paused_at if self.paused_at is not None else monotonic())-self.phase_started
        usage_by_phase={k:dict(v) for k,v in self.phase_usage.items()}
        usage_by_phase[self.phase]={k:v-self.phase_baseline.get(k,0)+usage_by_phase.get(self.phase,{}).get(k,0) for k,v in self.counters().items()}
        return {'search_requests':self.search_requests,'collection_requests':self.collection_requests,
                'model_requests':self.model_requests,'input_tokens':self.input_tokens,
                'output_tokens':self.output_tokens,'cached_input_tokens':self.cached_input_tokens,'cache_write_tokens':self.cache_write_tokens,'cache_detail_unknown_requests':self.cache_detail_unknown_requests,'unknown_cache_input_tokens':self.unknown_cache_input_tokens,'unknown_model_requests':self.unknown_model_requests,
                'unresolved_input_estimate':self.unresolved_input_estimate,'unresolved_output_estimate':self.unresolved_output_estimate,
                'tool_calls':self.tool_calls,'estimated_cost_usd':self.cost(),
                'elapsed_seconds':round(self.elapsed(),2),'clock_paused':self.paused_at is not None,'usage_by_phase':usage_by_phase,
                'by_agent':{k:dict(v) for k,v in self.by_agent.items()},
                'by_endpoint':dict(self.by_endpoint),'cache_hits':dict(self.cache_hits),
                'estimated_youtube_quota':{'search_calls':self.search_requests,'other_read_units':self.collection_requests},
                'provider_search_blocked':self.provider_search_blocked,'provider_collection_blocked':self.provider_collection_blocked,
                'discovery_model_blocked':self.discovery_model_blocked,
                'daily_search_blocked':self.daily_search_blocked,'daily_collection_blocked':self.daily_collection_blocked,
                'phase':self.phase,'phase_seconds':{k:round(v,2) for k,v in phases.items()},
                'discovery_stop':self.discovery_stop,'hosted_web_search_calls':self.web_search_calls,'collective_protection':self.collective_protection()}
