# Configuration guide — v0.4.0

## Three layers of control

**Application ceilings** are code-level guardrails in `src/aia/limits.py`. They bound every validated `Settings` object and are checked again when runtime resources are created. The current global per-investigation ceilings are 2,000 collection attempts, 100 search attempts, 500 model attempts, 10 million input tokens, 1 million output tokens, four hours, 100 automatic candidates, 30,000 retained evidence records and 200 stored videos. Model output/context/time and retry limits also have explicit ceilings. The GUI cannot raise these. Other field bounds (e.g. per-video pages) are validated by `Settings`. Token and spending preflight checks are estimates; provider-reported tokens are known only after a response and actual billing is not guaranteed by local counters.

**Objectives** define the user intent. Automatic target is the desired minimum number of automatic accounts qualifying for analysis, not a required number of concerning results. Maximum automatic candidates includes replacements; it never replaces manually selected accounts. The GUI suggests twice the target as an admission ceiling, with a separate manual ceiling switch. Manual selections from comments/accounts are deduplicated by author. Minimum additional evidence determines eligibility; desired evidence controls further discovery. Discovery can legitimately stop with fewer sufficient candidates than the target.

**Run allowances** are calculated after preview and selection. They are frozen when the worker starts. Per-field manual overrides stay fixed when other objectives change. Dependent automatic values are recalculated: e.g. reducing the total collection allowance can reduce the estimated affordable video count and the automatic search/shared-pass limits; reducing the total time or model allowance adjusts corresponding reserves unless the reserve was explicitly overridden. Inconsistent deliberate overrides are rejected; advisory warnings flag likely shortfalls. A user may choose a smaller budget knowingly. The original sample is fixed once previewed; to enlarge it, override the preview sample and preview again.

## What historical calibration does

AIA reads the most recent 20 local `outputs/*/investigation.sqlite3` journals (read-only) and considers up to five comparable usable reports. It also accepts an optional previous JSON report (up to 32 MiB) through the GUI. Only live schema-4-or-later reports with at least three scanned videos are eligible. Journal status must be `finished`; cancelled, failed and in-progress reports are excluded. The calculator checks the original channel ID, scope, and similar top/reply scan depth. Model-specific analysis history is used only when the model matches. It uses operational aggregates, not account identities, comment text or conclusions. Duplicate aggregate observations are removed. The user can disable history. No report content is sent to a model for budget calculation.

Cold-start costs are provisional profile priors: about 6 / 10.5 / 18 collection attempts per scanned video for Quick / Balanced / Thorough, adjusted for depth. For a comparable history, use the median cost per scanned video, adjusted for changed depths and bounded to plausible page/reply costs. A fixed breadth baseline plus an incremental term for the account objectives and evidence depth estimates distinct follow-up videos. Shared scanning means this is not requests times accounts. The calculation adds 20% contingency plus ten requests for initial/other overhead and rounds upward; profile values act as starting floors unless explicit overrides change dependencies. Time and model allowances include substantial headroom. Recommendations are capped to application ceilings with trace details. The formulas are deliberately simple and auditable; they do not predict whether accounts will qualify.

For the previous live run: 400 collection attempts / 38 scanned follow-up videos = 10.53 attempts per video including overhead. The same Balanced objectives (5 manual, target 10, max 15, desired 3 comments/2 videos) propose 48 follow-up videos. `ceil((48 × 10.53 × 1.20 + 10) / 25) × 25 = 625`. The estimate is not a measured future cost; larger discussions, retries, changes in reply yield and more coverage can change it. Seven of 15 automatic candidates met the minimum in the past budget-limited run; an extrapolated ceiling of 22 is shown as advisory only. A larger collection budget may qualify existing candidates without increasing the ceiling.

The trace records the profile, objectives, comparable/censored report counts, historical operational rates, calculated values, source labels, manual overrides, estimated affordable videos and capped recommendations. The preview sample fields are explicitly recorded as fixed by preview. There is no automatic adjustment to an approved global budget during a run.

## Runtime resource allocation

One YouTube `search.list` HTTP attempt is a search request. Other supported endpoint attempts (`videos.list`, `channels.list`, `playlistItems.list`, `commentThreads.list`, `comments.list`) are collection requests. Each retry counts. Local processing/cache hits, logical tool invocations and OpenAI requests are not collection requests. One logical scan visit can use several API attempts. A successful top-level page can return up to 100 top-level threads plus embedded replies; additional reply pages can also return up to 100 replies. Pages, unique examined comments and retained evidence are distinct counters. Metadata may be batched across many videos.

The separate application daily ledger `outputs/.aia_quota.sqlite3` counts live YouTube attempts across previews, workers and processes sharing this output directory. It has local UTC-day ceilings of 100 search and 8,000 collection attempts. It is not Google Cloud's quota, does not know other applications or API-key projects, and starts counting only after installing v0.4.0. The ledger uses SQLite transactions; if reservation fails, the API attempt is not sent. Keep `outputs/` private and back up the ledger with investigation data. It is not an OpenAI daily billing limit.

Adaptive reply allocation starts at a 30% soft share of the collection allowance (or a calibrated/overridden share). After enough top-level and extra reply pages to compare observed unique matching yield, it can shift by +10 or -5 percentage points. This is not a hard sub-budget; while broader top-level work remains, extra replies may be deferred, and when broad work is unavailable, remaining replies can use unused global allowance. Explicit per-video and overall caps always apply. Queue depth is bounded, and reply coverage can remain incomplete. The scheduler also slows new searches when the unscanned backlog is large. It records matching yield from top-level, embedded and extra reply sources independently; these are retrieval measures, not suspicion scores. Counts of matching comments examined can exceed retained counts if storage is capped.

Discovery cannot consume protected analysis model requests or the protected token allowances. The discovery deadline reserves time for analysis and cancels an in-flight discovery operation when reached; already retained evidence is assessed. A bounded portion of the analysis reserve is protected for collective synthesis and repair when multiple accounts qualify. Unused discovery budget remains available for analysis. The overall timeout, provider restrictions, optional spending cap and cancellation are still enforced; no completed assessment is guaranteed if a provider fails or an approved budget is very small.

## Complete advanced field reference

The internal field names remain stable for older settings and reports. In particular `*_per_candidate` fields now mean **shared pass** limits. `followup_comments` is a legacy field; the live scanner uses pages instead.

| GUI label | Internal name | Meaning |
|---|---|---|
| Initial comment sample | `initial_comments` | Comments retained from the original discussion for candidate selection and planning. |
| Initial extra reply requests | `initial_reply_requests` | Extra reply pages permitted while sampling the original discussion. |
| Top-level pages per video | `followup_pages` | Maximum scan depth in one follow-up video; each page returns up to 100 threads. |
| Pages per scan visit | `scan_batch_pages` | Pages read before giving another video a turn; does not change the per-video ceiling. |
| Extra reply requests per video | `followup_reply_requests` | Maximum additional reply pages beyond embedded replies in one video. |
| Search requests | `search_limit` | Total YouTube search API attempts; counted separately from collection. |
| Collection requests | `collection_limit` | Total non-search YouTube API attempts: preview, metadata, comment pages, replies, retries. |
| Searches per shared pass | `searches_per_candidate` | Search operations before reassessing shared discovery; not per account. |
| Collection requests per shared pass | `candidate_collection_requests` | Collection allowance for one pass, inside the global collection budget. |
| Distinct videos per shared pass | `videos_per_candidate` | Distinct videos visited in one pass. Later passes can continue earlier scans. |
| Discovery rounds per shared pass | `discovery_rounds` | Maximum search/scan cycles before reviewing progress and candidate slots. |
| Results per search | `search_results` | Maximum videos returned by each search; not a promise to scan them all. |
| Maximum retained evidence | `max_evidence` | Retained full evidence records, not comments examined by the scanner. |
| Maximum stored videos | `max_videos` | Distinct stored discussions including the original video. |
| Time allowance (seconds) | `timeout_seconds` | Overall run deadline, including discovery and analysis. |
| Model requests | `model_requests` | Total OpenAI model request attempts; not YouTube requests or tool calls. |
| Analysis model request reserve | `analysis_reserve` | Requests protected from planning/discovery for individual and collective analysis. |
| Input token allowance | `input_tokens` | Total estimated/admitted input usage across agents; actual billing is provider-side. |
| Output token allowance | `output_tokens` | Total output allowance across agents. |
| Analysis input token reserve | `analysis_input_reserve` | Input tokens protected from planning/discovery. |
| Analysis output token reserve | `analysis_output_reserve` | Output tokens protected from planning/discovery. |
| Analysis time reserve (seconds) | `analysis_time_reserve` | Time protected from discovery; analysis may use all remaining time. |
| Output tokens per model call | `max_output_tokens` | Maximum response size, subject to model limits; not a target. |
| Context characters per model call | `context_chars` | Prepared context size limit; characters are not tokens. Omitted evidence is reported. |
| Model request timeout (seconds) | `model_timeout_seconds` | Provider request timeout, inside the overall deadline. |
| YouTube API retries | `retries` | Additional attempts after retryable errors; each consumes allowance. |
| Adaptive reply allocation | `adaptive_reply_allocation` | Enable soft budget balancing during shared discovery. |
| Initial reply share | `reply_budget_share` | Starting fraction of the collection allowance for extra replies while broad scans remain. |
| Estimated input/output prices | `input_price`, `output_price` | Optional USD per million tokens; use the chosen provider/model's actual pricing. |
| Estimated spending allowance | `spending_limit` | Optional preflight limit using both prices; unresolved usage blocks further model calls when enabled. |

## If an investigation stops early

- Read **Reached limits** and **Discovery stopped because** in the report, not just the generic stop heading. A per-video or pass cap may restrict coverage even if global allowances remain. A full search budget need not prevent scanning already discovered videos. A full collection budget prevents new collection but does not prevent analysis of retained evidence.
- Compare actual endpoint attempts, unique examined comments, follow-up videos scanned, unscanned results, reply gaps and admitted candidates with minimum/desired evidence. An inadequate sample is not negative evidence about an account.
- If the collection budget was the bottleneck, check the calculated estimate and review the search/collection/scan-depth relationship. Consider a larger approved budget or a more suitable profile rather than blindly increasing every resource. A daily/provider quota block cannot be bypassed with a per-run override.
- If analysis fails, check model limits, actual context omissions, model errors and validation feedback. Higher input/output limits do not guarantee a valid finding. A legitimate assessment can report no supported pattern. Do not interpret an incomplete assessment as an assertion of authenticity or suspicion.
