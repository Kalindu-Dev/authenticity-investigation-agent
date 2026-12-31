# Architecture — v0.6.0

The production path uses fresh YouTube data and live OpenAI inference. Offline fixtures are restricted to tests and the CLI demo. Previous investigation data is not a dependency.

## Lifecycle

```mermaid
flowchart TD
 A[Load original discussion] --> B[Strategist: discovery + analysis contracts]
 B --> C[Optional user review]
 C --> D[Python executes approved discovery]
 D --> E[Cache API response and index matched evidence]
 E --> F{Numerical target and reserves met?}
 F -->|No, expansion permitted| D
 F -->|Yes or boundary reached| G[Freeze collected evidence]
 G --> H[Python admits numerically qualified candidates]
 H --> I[Account Analysis when requested]
 I --> J[Validate and repair affected findings only]
 J --> K[Conditional factual research]
 K --> L{More qualified candidates needed?}
 L -->|Yes, reserve available| H
 L -->|No| M[Conditional collective analysis]
 M --> N[Validate and export report and trace]
```

There is no model call during discovery. `Resources.reserve_model()` rejects any attempt in that phase. A new investigation can collect live evidence independently of earlier runs.

### Planning

`Strategy` specifies scope, approved discovery methods, ordered queries, numerical criteria, coverage limits and objective-specific account/factual/collective instructions. The planner receives the executor's capabilities, relevant original-discussion metadata and a bounded sample of evidence (manual selections prioritized), settings and resource limits. It does not receive the entire history or an unrestricted tool loop. One successful planning invocation is normal; invalid plans can consume configured repair attempts. The plan is validated before execution. Explicit user overrides and approval edits determine `CompletionContract`. Approval wait is excluded from the active time allowance. The UI exposes the plan and criteria.

### Discovery and qualification

`Investigation.discover()` runs the approved methods: preceding uploads, approved topical queries and pages, or linked videos. Original-only has no follow-up. The fixed-coverage mode never expands. Evidence-driven coverage can repeat collection in increments, using the same approved method/scope, up to the maximum. Empty batches do not automatically imply exhaustion. Source exhaustion, incomplete scans, quotas, cancellation and time boundaries are recorded. The user can approve lower or higher objective-appropriate floors.

`SharedDiscovery` handles metadata, unique video selection, pagination and reply collection. All eligible original-discussion authors are matched during shared scans. `EvidenceStore` deduplicates comment IDs, maintains account/discussion indexes and counts; `InvestigationCache` also stores the temporary normalized records. The ranked admission pool is bounded by Maximum accounts; manual accounts are independent and never replaced. The engine seeks the initial target plus available qualified reserves. A reserve is not an additional model task. No numerical requirement proves suspicious activity. Unqualified manual accounts get an insufficient-evidence result without cross-video model analysis.

`JsonClient` caches successful responses under a normalized endpoint/parameter hash including pagination. It checks this cache before consuming a YouTube request reservation. In-memory source caches and progress cursors also avoid duplicates. Raw data is investigation-local, with expiry; cache files are deleted at normal worker termination, and abandoned caches older than 24 hours are cleaned at later worker startup. Retained evidence and traces are intentionally separate saved outputs; delete them when no longer needed. The preview request occurs before the worker, so the loaded bundle and its measured usage are passed into the run rather than recollected.

### Analysis

Four live model roles: Strategist, Account Analysis (internally `individual`), Factual Verification, Collective Analysis. Content and pattern reasoning are dimensions of the consolidated account task. Separate factual research is conditional on an approved factual task and relevant cited claims, or an explicit factual-only strategy. External source URLs must be returned by the research tool; search is for claims, not commenter identity. Collective analysis is conditional on the approved plan, settings and suitable retained target accounts. Reserve candidates can replace semantically inadequate results; ordinary behavior completes an assessment target. An explicit qualifying-findings target differs from an assessment target. The engine never collects more YouTube evidence after model analysis starts.

Prepared text uses a stable developer prefix and a variable evidence packet with original/follow-up distinctions, counts, selected metadata and limitations. Whole records are omitted when necessary and omissions reported. Explicit caching is selected only where model and SDK fields support it; no cache-hit guarantee. Evidence validation checks visible IDs, exact quote substrings, account/discussion boundaries and group relationships. Invalid findings alone may receive a targeted repair; accepted items are retained, incomplete assessments marked accordingly. A repair can be omitted if no adequate evidence or allowance remains. Valid references do not prove semantic correctness.

### Resource accounting and outputs

`Resources` maintains serial reservations, independent safeguards, phase and per-role usage. Token estimates before calls are conservative heuristics, not exact provider billing. Missing usage remains unresolved. Tool fees are separate. `Journal` stores SDK hook request/response events, durations, reported tokens, cache details, source URLs, validation and repair events, with known credentials redacted and reasoning excluded. The trace joins stable call and invocation IDs and computes cumulative reported usage and proportions; the SDK hook is not a byte-exact HTTP log.

The worker uses a local background thread and SQLite journal. Streamlit refreshes real progress and renders the approved phase indicator. The final report provides four evidence-based display labels with expanded supporting details, no authenticity probability. Synthetic and partial results cannot receive a positive suspicious-activity label. JSON report schema is 7; trace schema is 1. Prior report schemas remain accessible through the saved investigation workspace where supported.

## Main modules

| Module | Responsibility |
|---|---|
| `strategy.py`, `completion.py` | Validated plan and numerical completion contract |
| `orchestrator.py`, `discovery.py`, `selection.py` | Deterministic executor and candidate admission |
| `state.py`, `cache.py`, `platforms/` | Deduplicated records and temporary API caching |
| `agents/context.py`, `agents/prompts.py` | Planner capabilities, stable prompt and evidence packets |
| `agents/openai_backend.py` | Live SDK roles and request telemetry |
| `validation.py`, `models.py`, `analysis/` | Typed results, citation validation and deterministic patterns |
| `config.py`, `resources.py`, `quota.py` | Independent resource controls |
| `jobs.py`, `ui.py`, `presentation.py`, `reporting/` | Lifecycle, persistence and reports |
