# Configuration and resource limits — v0.5.1

## Investigation settings

These control the user's objective, not resource predictions.

| Setting | Default / behavior |
|---|---|
| YouTube video URL | Required |
| What do you want to find? | Required for a live investigation |
| Accounts/comments to include | Optional, investigated independently of agent-selected targets |
| Accounts/comments to exclude | Optional, conflicts rejected |
| Target accounts | 10 agent-selected accounts meeting the strategy's target mode |
| Maximum accounts to consider | 20 agent-selected candidates including replacements |
| Account selection priority | Relevance order; alternative Most likes |
| Included account investigation effort | Extended; Standard, Extended, Maximum |

The strategist decides which completion mode and evidence criteria are appropriate. Included accounts are never replaced. An effort preference informs the shared coverage window. Negative assessments remain in the report.

### Provisional depth profiles

| Starting objective | Quick | Balanced | Thorough |
|---|---:|---:|---:|
| Distinct follow-up discussions | 15 | 50 | 100 |
| Distinct topical queries, if search applies | 3 | 6 | 10 |
| Result pages per topical query | 1 | 2 | 3 |

These are starting investigation objectives, not resource allocations. The strategist may propose a different discussion window if the objective warrants it, especially for an explicit user-requested window. The user can override the profile, optionally specify additional comment/video floors, and edit the proposed numerical contract before approving it. Original-only strategies use no follow-up coverage or search objectives. Search exploration objectives are finite breadth/depth boundaries, distinct from API quotas. They do not require using every allowed query when the task is already complete.

Three completion modes are supported: `fixed_coverage` (attempt the entire specified window and separately track full coverage), `evidence_or_coverage` (validated account objectives can end discovery early, otherwise stop at the finite coverage boundary), and `original_only` (evaluate the loaded discussion). Numerical evidence floors are checked by Python along with current specialist reviews; there are no universal minimum counts. An insufficient or negative result does not require spending the rest of the resource allowance. The manager cannot override the approved scope or finish prematurely based solely on prose.

## Advanced resource limits

The following are reduced from the v0.5.0 allowances but still generous provisional defaults for quality-first live testing. They are **allowances, not planned consumption**. They do not change automatically when objectives, account counts or effort change. You may reduce them before a run. A higher quota value does not grant a higher provider quota.

| Setting | Internal field | Default |
|---|---|---:|
| YouTube collection requests | `collection_limit` | 4,000 |
| YouTube search requests | `search_limit` | 100 |
| Local daily collection allowance | `daily_collection_limit` | 10,000 |
| Local daily search allowance | `daily_search_limit` | 100 |
| Initial discussion sample | `initial_comments` | 300 |
| Initial extra reply requests | `initial_reply_requests` | 20 |
| Top-level pages per video | `followup_pages` | 1,000 |
| Extra reply requests per video | `followup_reply_requests` | 2,000 |
| Top-level pages per visit | `scan_batch_pages` | 20 |
| Results per search | `search_results` | 50 |
| Maximum visited video bundles | `max_videos` | 2,000 |
| Maximum retained evidence records | `max_evidence` | 100,000 |
| Overall execution time | `timeout_seconds` | 90 min |
| Protected analysis time | `analysis_time_reserve` | 10 min |
| Model requests | `model_requests` | 200 |
| Protected analysis requests | `analysis_reserve` | 30 |
| Input tokens | `input_tokens` | 4,000,000 |
| Output tokens | `output_tokens` | 600,000 |
| Protected analysis input | `analysis_input_reserve` | 500,000 |
| Protected analysis output | `analysis_output_reserve` | 120,000 |
| Max output per model response | `max_output_tokens` | 24,000 |
| Prepared context characters | `context_chars` | 480,000 |
| Model request timeout | `model_timeout_seconds` | 10 min |
| SDK turns per execution | `agent_turns` | 32 |
| Additional YouTube retry attempts | `retries` | 2 |
| Factual hosted web verification | `web_verification` | Enabled |
| Estimated token spending cap | `spending_limit` | Disabled |
| Models by agent role | `*_model` | Inherit `.env` `AIA_MODEL` |

All durations shown in the GUI are minutes; internal settings and JSON preserve seconds. The approved values are fixed for one run. Initial sampling/retry changes require reloading the video. The loaded sample's API attempts count toward the overall run allowance, but loading time is recorded separately from worker time.

The local daily ledger uses `America/Los_Angeles` (Pacific Time) and tracks attempts made in the same output directory. It does not know about external apps or keys/projects. The v0.4.0 UTC ledger is preserved, not converted; v0.5.0 introduced the Pacific ledger; v0.5.1 uses the same ledger. When upgrading mid-quota-day, inspect actual Cloud usage before beginning a large run. Provider quota responses remain authoritative.

The overall resource reserves protect final review/synthesis; they are part of the total, not extra. Individual/specialist synthesis leaves a bounded tail for collective analysis when appropriate. The output allowance is conservatively reserved before each model call, and input usage is estimated and reconciled. A chosen model may have smaller provider-side context/output limits than the configured values. Choose compatible models. The broad technical ceilings in `limits.py` exist to prevent invalid configurations; they are not empirically tuned recommendations.

OpenAI usage may be expensive at these provisional defaults. Optional estimated token spending requires both prices and disables hosted web research because its fees are separate. Estimates use the supplied uniform prices and cannot guarantee a provider billing total. Use actual provider usage and billing controls as well. Cancel an unnecessary run from the activity panel.

## Removed mechanisms

Automatic budget calculation, historical calibration/report imports, dependent recalculation, universal fixed minimum/desired evidence thresholds, shared-pass caps, and automatic reply-share allocation are removed. Existing run history, resource measurement, local quota tracking, selective reply collection, API batching, coverage tracking and protected analysis resources remain. A strategy proposes the completion contract and review intervals, and the manager adapts operations inside the approved objective and resource boundaries. Changing profiles or completion objectives never recalculates resource limits.
