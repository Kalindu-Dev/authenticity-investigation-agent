# Configuration — v0.6.0

Depth and completion objectives never automatically raise resource allowances. Profile values are starting planning defaults, not fixed provider budgets. The Strategist can propose objective-specific criteria, explicit overrides take precedence, and the review step displays the actual contract. Original-only requires zero additional-discussion evidence.

| Profile | Initial coverage | Expansion | Maximum coverage | Additional comments | Additional videos | Search topics/pages |
|---|---:|---:|---:|---:|---:|---|
| Quick | 15 | 15 | 100 | 15 | 5 | 3 / 1 |
| Balanced | 50 | 25 | 300 | 50 | 20 | 6 / 2 |
| Thorough | 100 | 50 | 750 | 100 | 40 | 10 / 3 |

Initial automatic target: 10. Maximum accounts: 100. Ranking: Most likes (`score`). Reserve candidates: up to 5 within the maximum-minus-target room, if included in the approved strategy. Maximum configurable candidate pool is 5,000; the actual pool is limited by the eligible sampled original authors. Manual selection is separate. Fixed coverage stays fixed. Evidence-driven expansion is bounded by maximum coverage and other safeguards.

## Direct AI impact

| Setting | Default |
|---|---:|
| Model requests | 40 |
| Total input tokens | 200,000 |
| Total output tokens | 30,000 |
| Maximum output tokens per request | 4,000 |
| Maximum prepared context characters | 120,000 |
| Model timeout | 600 seconds |
| Maximum factual SDK turns | 8 |
| Strategy repair allowance | 1 |
| Finding repair enabled | Yes (one targeted repair packet per assessment) |
| Protected analysis requests | 4 |
| Protected analysis input/output tokens | 30,000 / 8,000 |
| Account, factual and collective analysis | Enabled, conditional on strategy/evidence |
| Hosted web verification | Enabled, conditional factual tool |
| Prompt caching | Auto |

Blank per-role model fields inherit `AIA_MODEL`. There is no Manager, Content or Patterns model in the new live path; old configuration fields for these roles remain readable for compatibility. Model turns are not the same as individual API requests. One non-research task normally has one request; invalid planning, targeted repairs and factual tools may require additional requests. Preparation/estimation may block a call even if measured cumulative tokens are below a ceiling. These are application safeguards, not a purchased token balance or a guarantee of exact billing.

Optional prices per million tokens: normal input, cached input, cache writes, output. A monetary ceiling requires input and output prices and disabling hosted research (tool fees are not included). Unknown cache classifications use conservative configured rates. For different per-role prices the UI uses one configured set of rates, so enter conservative applicable values. Provider billing exports remain authoritative.

## Indirect AI impact

Depth, coverage, qualification floors and account selection affect the evidence and number of eligible analytical tasks. They do not trigger calls on configuration change or during collection. Raising the maximum candidate count does not analyze all those candidates. Settings that disable analysis can yield a collection-only or factual-only report.

## Operational and YouTube settings

Strategy approval on by default. Overall execution 90 minutes, with 10 minutes protected for analysis. Approval waiting pauses the active clock. Temporary cache on, 24-hour response expiry. Raw cache removed at worker termination; abandoned-file cleanup runs when another investigation starts. Retained reports and traces need separate deletion. These operational controls do not intrinsically cause model calls.

Default YouTube application ceilings: 100 search requests and 4,000 collection requests per investigation; local daily safeguards 100 search requests and 10,000 collection units. Initial sample 300 comments, up to 20 extra reply requests; follow-up top-level cap 1,000 pages per video and reply cap 2,000 requests per video. Scan chunks 20 pages. Evidence cap 100,000 records, video cap 2,000. Actual coverage depends on accessible data, local and provider limits. Provider quota rules can change; check the console. Local daily counts use Pacific time. Cache hits are counted separately from provider calls. No quota circumventing behavior.

`Settings` and `HARD_LIMITS` validate inputs including reserve/total relations, explicit coverage boundaries, exclusion conflicts and output limits. Approval edits cannot change the method or completion mode. Follow-up contracts need a positive numerical floor. Very small budgets may prevent planning or finalization; incomplete outcomes are reported rather than fabricating results.
