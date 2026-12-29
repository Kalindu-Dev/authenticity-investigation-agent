# AIA v0.5.1 architecture

## Control flow

```text
Load video → mandatory objective → inclusion/exclusion and settings
      ↓
Investigation Strategist (structured Strategy)
      ↓
Completion contract → optional user review / numeric overrides
      ↓
Investigation Manager (structured next action)
      ↕
Python executor → API collection → shared evidence / coverage
      ↕                         ↓
Objective-specific specialist reviews (as evidence arrives)
      ↓
Final individual / collective synthesis when requested by the strategy
      ↓
Local journal + JSON / HTML reports
```

`strategy.py` defines contracts and the available capability registry. The strategist receives the exact user objective, original sample, candidate IDs, configured models, fixed settings, and current usage. It selects permitted methods and scope, initial operation, planned upload window if applicable, full or selective reply coverage, evidence and qualifying criteria, assessment versus qualifying-findings target, specialists, scheduling intervals, included-account effort plan, and final synthesis requirements. These plan values direct work, not configuration recalculation. Model choice is per role, defaulting to `AIA_MODEL`.

The manager receives strategy, available discussion references, real coverage, candidate reviews, remaining resources and previous operations. Actions are `uploads`, `search`, `search_next`, `links`, `scan`, `review`, `replace`, and `finish`. An original-only strategy begins with review, not discovery. Python validates scope, IDs, candidate admissions, repeated queries, required coverage order and repeated unchanged reviews. A manager can adapt the chosen methods' execution within the approved finite coverage window; it cannot silently broaden scope, change completion criteria or change resource limits. Invalid structured decisions receive a bounded repair; for an already-approved required sequence the executor can continue the next videos deterministically. A new investigation is needed to explicitly broaden scope.

## Completion

`completion.py` resolves provisional profile defaults, strategist applicability, explicit user overrides and approval into a validated completion contract. The orchestrator checks numeric floors, current specialist sufficiency and qualifying status, distinct in-scope coverage, terminal scan states and complete pagination independently. In a fixed window all selected discussions must be attempted; inaccessible or partially scanned discussions are recorded as gaps. Evidence-or-coverage mode permits earlier completion when the account objectives are satisfied. The scope can run out even if no account qualifies. Manager finish decisions require a verified boundary; duplicate queries, unchanged reviews, and scan continuations with no measurable progress are rejected or recorded. Failed metadata collection does not cause an unbounded retry loop.

In the GUI the review workflow is enabled by default. A worker pauses after planning without making further API/model calls; the user may edit numerical completion objectives and approve or cancel. The method, scope, coverage mode and resource allowances cannot be changed at this point. Human approval time is excluded from worker and discovery deadlines. Strategy planning and initial loading still consume their appropriate resource allowances. Cancel/restart to change the qualitative objective or method.

The report separates the discovery termination reason, final objective achievement, and finalization status. It includes coverage boundaries and failures, specialist evidence-floor attainment, and resource safeguards reached. Completion of a coverage window does not imply that every account met its qualifying criteria.

## Collection

`platforms/youtube.py` handles batched video metadata, search pages, original sampling and paginated uploads enumeration. Upload enumeration obtains the original channel's uploads playlist, walks pages, verifies publication date and channel using batched metadata, and selects the latest observed strictly preceding accessible uploads. The playlist's order and availability are not guaranteed to establish exact global publication chronology. Missing metadata, repeated page tokens and observed ordering anomalies are reported. Enumeration can resume within the approved finite target; the fixed preceding-upload window is not silently expanded or replaced. No search call is required for this method.

`platforms/scanner.py` streams top-level thread pages with embedded replies, matches stable author channel IDs against the bounded candidate pool, deduplicates comments and retains matching evidence plus useful parent context. Full coverage retains all incomplete reply parents and attempts their remaining reply pages; selective coverage prioritizes useful reply work without a fixed reply-budget ratio. Coverage is based on actual pagination and limitations, not merely the video's published comment count. Scanning work is sequential and bounded by approved resource allowances; the scan visit size is a scheduling unit, not a per-video stop. Full coverage requires accessible pagination exhaustion and no known remaining gaps. Channel-wide comment retrieval was deliberately left out pending a separate benchmark; it is not needed for the consecutive-upload implementation.

`selection.py` resolves included/excluded references from the original sample. Including an identified comment includes its author. Included and excluded selections cannot conflict. Comments without stable author IDs cannot nominate an account. Excluded records are filtered from retained evidence and cannot nominate candidates. A bounded pool of eligible agent-selected accounts is ranked by user preference and objective. All its IDs can be matched during shared scanning, avoiding repeated scans when admitting replacements. Reported assessments distinguish admitted candidates from the pre-scanned reserve pool.

## Evaluation

The content specialist interprets claims and narratives; factual verification evaluates concrete factual claims and can use hosted web search; the pattern specialist examines consistency, participation, timing, repetition and interactions. Strategist-selected specialists progressively review evidence packets. `EvidenceReview` has an independent sufficiency state and qualifying state, exact quotes, evidence IDs, gaps and optional source URLs. A positive factual qualifying finding requires actual URLs returned by the research tool. Source provenance does not independently establish scientific accuracy. The factual specialist is instructed to research claims rather than user identities. Evidence packets may still contain public comment text, video metadata and references; hosted search is optional.

Scheduling batch sizes are chosen by the strategy, not treated as universal evidence thresholds. Previous evaluations and new evidence support iterative judgment; unchanged evidence can be reevaluated at the final coverage boundary. Records not reviewed due to a limit are identified. Negative assessments remain in reports. Replacements only fill unmet agent-selected slots, never replace included accounts, and may reuse previously retained evidence. Included effort translates into planned coverage and strategic stop criteria; it is not a per-account request budget. Final individual and collective analysis are optional; existing signal-specific citation validation and collective repair/summary-only fallback remain.

## Resource and persistence layers

`config.py` holds fixed settings; `limits.py` defines broad technical validation bounds. `resources.py` counts every actual request attempt and model usage, enforces reserves, budgets, time and cancellation. Provider token usage is reconciled after requests; unresolved reservations are reported. The hosted web search tool has separately tracked calls and may have additional fees. No historical resource prediction or adaptive reply quota allocation is active.

`jobs.py` uses a local worker and SQLite journal. API request attempts made during Load video count toward the investigation allowance and persistent daily quota. `quota.py` uses Pacific-time local quota days in a separate SQLite ledger, shared by workers and previews in the same output directory. The ledger is a local estimate, not a Google Cloud quota query. `ui.py` maintains the Streamlit workspace, activity, reports and downloads. `reporting/writer.py` exports schema 6, including structured strategy, actions, reviews, required coverage, actual usage and evidence, proposed/approved contracts, discovery-stop and final progress, strategy/manager/action resource deltas, phase usage and explicit-denominator tuning ratios. Older journals can still be opened; they are not used for calibration. Crash-resume and live budget changes remain unsupported.
