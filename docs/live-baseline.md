> Historical v0.4.0 development record. The automatic calibration mechanism and command described below were removed in v0.5.0; these historical values are not active defaults.

# First live v0.2 investigation — aggregate baseline

Source: user's supplied `investigation.json` / `investigation.html`. Computed from structured report, not an additional provider run. The report itself is not redistributed in this archive.

| Metric | v0.2 reported |
|---|---:|
| Manual / automatic attempted | 5 / 3 |
| Sufficient / insufficient / budget limited | 1 / 6 / 1 |
| Additional evidence comments | 1 |
| Completed individual / collective assessments | 0 / 0 |
| Logical searches / actual search requests | 24 / 13 |
| Logical video inspections / distinct attempted videos | 36 / 10 |
| Sampled comments / complete samples | 1470 / 0 |
| Collection requests | 45 |
| Model requests (discovery) | 69 (67) |
| Input / output tokens | 96921 / 3950 |
| Elapsed seconds | 283.31 |

The report's repeated query and video histories motivated shared discovery; the model request cap, not the collection count or input token total, curtailed discovery. All candidates received overlapping queries. The one successful discovery did not produce a valid assessment: the output paired insufficient evidence with high confidence. The same video produced HTTP 400 in four histories, but the raw provider error reason is absent. No claim is made that a new release resolves the underlying provider error. There is no ground truth about whether accounts were paid or automated, nor knowledge of the total relevant available comments; absence in a partial sample cannot measure recall.

For a new comparison, use the same original video and optional selections if still available, same model and similar global budgets; select the original-channel scope explicitly. Report new per-wave configuration and desired evidence separately because old candidate-specific budgets have changed meaning. Compare report summaries using `python -m aia.benchmark --report <path>`. Inspect the returned evidence and error reasons. Live discussions can change between runs, so the result is a practical comparison rather than a controlled experiment.

## Second live investigation — v0.3.0

Recomputed from the supplied schema-3 JSON and corroborated by its HTML report. Neither report nor any account identifiers are included in the code archive.

| Metric | v0.3.0 reported |
|---|---:|
| Manual / automatic attempted | 5 / 15 |
| Replacements | 5 |
| Sufficient / insufficient | 0 / 20 |
| Additional evidence / completed assessments | 0 / 0 |
| Search requests / unique returned video IDs | 6 / 27 |
| Distinct follow-up videos sampled | 10 |
| Unexamined returned video IDs | 17 |
| Final follow-up retained sample size | 1,500 (10 × 150) |
| Complete follow-up samples | 0 |
| Collection requests | 26 (5 video metadata, 21 comment-thread pages) |
| Model requests | 3 (1 planning, 2 discovery) |
| Input / output tokens | 2,808 / 751 |
| Elapsed seconds (JSON usage) | 46.89 |
| Stop reason | Maximum automatic candidates reached |

Only 26/180 collection requests, 6/20 search requests and 3/80 model requests were used. The five-video shared-wave limit and the 150-comment retained cap were too restrictive for the result queue. The previously useful menopause-related video appeared in the new search results but was not sampled. The resolved scope was `all channels`, despite user guidance requesting earlier same-channel videos; the report does not establish why. The new UI uses a dedicated scope key and displays resolved settings.

These findings motivate the streaming scanner, continuation beyond the automatic admission ceiling, re-evaluation of previously unresolved candidates, stronger coverage accounting, and less restrictive OpenAI context/resource defaults. The new defaults are testable hypotheses, not verified live-optimal values. The generated large-scan benchmark is deliberately fictional and tests evidence matching, not whether real accounts are suspicious. Keep the same original sample size (120), model, guidance and manual selections for the next live acceptance run if available; explicitly set the scope to original channel and use Balanced with 10/15 automatic target/maximum. Record both coverage and actual usage instead of treating lower request counts as success by themselves.

## Third live investigation — v0.3.1

The supplied schema-4 JSON and HTML were examined; the structured metrics were recalculated from JSON. No original report, account IDs or comment content is bundled in this release.

| Metric | v0.3.1 reported |
|---|---:|
| Manual / automatic attempted | 5 / 15 |
| Sufficient manual / automatic | 2 / 7 |
| Replacements | 5 |
| Additional matching comments | 20 |
| Completed individual / collective assessments | 9 / 0 |
| Offered / scanned follow-up videos | 113 / 38 |
| Follow-up comments and replies examined | 33,597 |
| Follow-up evidence records retained | 28 |
| Total exported evidence records | 148 |
| Search requests | 18 / 20 |
| Collection requests | 400 / 400 |
| Endpoint attempts: commentThreads / comments | 241 / 152 |
| Other collection attempts | 7 |
| Model requests | 16 / 160 |
| Input / output tokens | 153,522 / 16,528 |
| Elapsed seconds | 461.34 / 1,800 |
| Stop reason | Discovery allowance reached |

The collection cap, rather than the OpenAI allowance, was exhausted. No provider quota block was reported. The scanner and shared matching yielded substantially more evidence than v0.3.0, though budgets differed and this is not an equal-cost comparison. Extra reply requests accounted for 38% of collection attempts, but prior reports do not separate match yield by reply source, so they cannot establish that reply requests were unproductive. The new per-source counters support future calibration. All nine individual assessments completed; collective validation rejected a finding because it lacked two distinct discussions. The new validator retains strict multi-discussion provenance for recurring group claims and uses signal-appropriate criteria for other observations. A successful retrieval/assessment does not imply suspicious behavior.

The actual v0.3.1 JSON was passed to `python -m aia.calibration --report ...` during development. With the same objectives and no overrides, the calculator recommends 48 planned follow-up videos, 625 collection attempts, 24 search attempts, 150 collection attempts per shared pass, 44 protected model requests, 300,000 total output tokens, 440,000/88,000 protected input/output tokens, 1,980 seconds total and 990 seconds protected for analysis. These are estimates from one capped live run (10.53 collection requests per scanned video), not empirically proven optimal budgets. The GUI uses up to five comparable historical reports and recalculates if objectives or relevant overrides change.
