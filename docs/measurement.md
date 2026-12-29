# Live-run measurements for later tuning

Schema 6 reports preserve raw counters alongside calculated ratios. They are for human comparison, not automatic configuration. Save the final JSON and HTML for every run, including negative or interrupted runs. Prefer comparing investigations of the same method, scope, target mode, model, original sample, depth and qualifying criteria. A positive finding is not ground truth; assess actual evidence quality and coverage separately.

| Report field | Purpose |
|---|---|
| `settings`, `objective_defaults`, `plan` | User inputs, starting profile values and strategist proposal |
| `proposed_completion_contract`, `approved_completion_contract` | Effective objective values before and after approval |
| `discovery_completion`, `completion_progress` | State at discovery stop and after final evidence review |
| `completion_reason`, `final_objectives_achieved`, `finalization_status` | Distinguish discovery boundary, final account/coverage attainment and synthesis completion |
| `limiting_resources`, `analysis_resource_errors` | Reached or blocking safeguards |
| `coverage`, `discovery_summary` | Actual per-video pages, missing replies, complete/partial scans, matching and retained records |
| `outcomes` | Included/agent-selected outcomes, numerical floor and current specialist status, qualifying findings, evidence review history |
| `usage` | Raw requests, provider-reported tokens, unresolved estimates, tool counts, web search counts, elapsed and phase time, agent/endpoint usage, cache hits, usage by phase |
| `initial_collection_requests`, `strategy_usage`, `progress_log` | Initial versus follow-up requests; strategist cost and manager decision/operation resource deltas, including progress changes |
| `approval_wait_seconds` | Human review time, not charged to the execution clock |
| `tuning_metrics` | Coverage/candidate/search exploration attainment, cap-hit counts, resource utilization, requests per scanned video, examined/matching yield, and account qualification/assessment ratios |

Counts in operation progress logs summarize ID lists; final progress and coverage carry the actual IDs. Operation resource deltas exclude the manager call itself; that call is recorded separately. Initial collection counts include the loaded sample's previously charged requests; worker elapsed time does not include video loading. Phase usage includes initial load requests. Reported token usage and unresolved reservation estimates are separate; hosted research has separate call counts and may have separate fees. A null ratio means the denominator was zero. Synthetic runs are explicitly marked and must not be used to estimate live costs.

For a saved JSON report:

```powershell
python -m aia.benchmark --report path\to\investigation.json
```

First tune the coverage/evidence objectives for each type of investigation: examine which objective boundary was reached, which account criteria remain unmet, and whether further useful coverage exists. Then compare measured resource requirements across similar successful and partial runs (including variation and peak use, not only averages). Adjust the advanced resource defaults and technical safeguards independently. Never treat a limit hit as evidence that the task itself was completed.
