# Authenticity Investigation Agent — v0.3.0

Private, locally operated investigation workspace for examining sampled YouTube discussions. The application distinguishes evidence discovery from semantic assessment and reports observable patterns with references to underlying comments. Repeated participation or language alone is not proof of payment, automation, intent or coordination.

## Installation

Extract into a new directory (keep v0.2.0 for comparison). Python 3.11+ is required. In PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m aia demo --output outputs/demo
python -m aia.benchmark
python -m streamlit run app.py
```

On Linux/macOS use `source .venv/bin/activate`. The Streamlit app defaults to offline fictional data. Preview the discussion, select optional comments/accounts, configure the investigation and start. The local dashboard displays real recorded events and allows cancellation. Saved results are in `outputs/`.

For live use copy `.env.example` to `.env`, supply `OPENAI_API_KEY`, `YOUTUBE_API_KEY`, and `AIA_MODEL` (your chosen model available in your account). Do not copy credentials into report files or commands. Disable offline mode. YouTube and OpenAI requests are bounded by configured budgets; provider charges/quotas are separate. No external service is required in offline mode.

## What changed from v0.2

- Shared discovery waves: manual selections and the initial automatic selections share one set of topic searches and video samples. Replacement candidates reuse the job-local store. The next ranked account replaces an insufficient automatic target only; manual targets never trigger replacement. Candidate ceiling and global resource limits remain enforced.
- Four specialized SDK agents remain. Planning produces a topic plan; discovery revises a shared search plan in structured single-turn calls. Python executes API operations and handles deduplication, sampling, limits, and slot accounting. Individual and collective agents interpret evidence. Direct model-directed per-video tool loops are removed.
- The default **original channel** scope uses a channel ID and an earlier-publication constraint, with a recent uploads playlist as a bounded alternative. Select **all channels** for broader topical discovery. Search results are interleaved across distinct queries. Keyword permutations are deduplicated heuristically. No direct YouTube author-comment-history or author-filter endpoint is assumed.
- Comment collection is progressive: full pages and embedded replies are buffered, top-level comments are never trimmed after retention, and later collection can resume a page cursor. Evidence is merged by comment ID. The original preview and follow-up limits remain distinct. Metadata is batched (up to 50 IDs per request). Unused buffered comments are not report evidence and the preview cursor is not persisted across the preview/worker boundary.
- Separate minimum evidence and desired evidence: by default 1 additional comment in 1 additional video makes a candidate eligible for analysis; the desired depth is 3 comments across 2 videos. Discovery continues until desired coverage or a resource/scope bound, not merely the eligibility threshold. A higher minimum implicitly raises the effective desired depth.
- Sanitized API error details (endpoint, status, reason, attempt), separate provider quota blocking, per-endpoint counts and estimated search/read quota buckets. The actual cause of the earlier HTTP 400 is unknown; this version improves diagnostics rather than claiming to fix that provider failure.
- Invalid assessment output gets one bounded repair attempt; original validation remains active. Analysis eligibility does not establish analytical confidence. Reserve one remaining model request for collective analysis where possible (token/spending limits may still prevent it).
- Shared discovery history is exported once; outcome `discovery` lists reference zero-based indices into that history. Report schema is now 3. The GUI can display existing v2 saved reports. Final evidence counts distinguish later shared evidence from the evidence at the slot decision. Reports and checkpoints remain local; no automatic crash resume.

## Settings changes

| Setting | Default / meaning |
|---|---|
| Automatic target / maximum candidates | 5 / 10 |
| Search scope | original channel (choose all channels for broad topical search) |
| Initial / follow-up retained comment caps | 120 / 150 |
| Initial / follow-up extra reply requests | 8 / 3 |
| Global search / collection requests | 20 / 180 |
| Searches / collection requests / distinct videos per shared wave | 3 / 36 / 5 |
| Rounds per shared wave | 3 |
| Minimum extra comments / videos | 1 / 1 |
| Desired extra comments / videos | 3 / 2 |
| Model requests / reserved analysis calls | 80 / 12 |
| Input / output token allowances | 250,000 / 40,000 |
| Time allowance | 900 seconds |

Old setting keys `searches_per_candidate`, `candidate_collection_requests`, and `videos_per_candidate` are retained for easy report comparison but now apply to a shared wave; these values are not equivalent per-account work allowances. `agent_turns` and `agent_tools` have been removed because the SDK roles use single-turn structured responses. All effective controls are accessible in the GUI except credentials and model (`.env`). The source, budgets, and SDK execution remain sequential. A wave can stop early if every candidate meets its desired evidence depth; the individual acceptance decision is independent of suspiciousness. Replacement slots are frozen once decided, so late evidence is reported separately rather than retroactively changing the candidate cap.

## Evaluation

```powershell
python -m aia.benchmark
python -m aia.benchmark --report path\to\investigation.json
```

The first command computes recall/precision against known matching records in the bundled fictional dataset; it is not a semantic accuracy benchmark. The second summarizes a v2 or v3 report without making API calls. No ground-truth authenticity labels are available for live reports, so recall or accuracy cannot be inferred from those. Compare actual provider usage, coverage, evidence, valid assessments and time; dynamic content and changed wave semantics mean this is not a strictly identical experiment.

Read `docs/architecture.md`, `docs/verification.md`, and `docs/live-baseline.md` for further detail, actual checks and limitations. SDK and Streamlit imports could not be tested in the build environment. Live acceptance testing, browser rendering, calibration against diverse controlled datasets and real performance measurement remain necessary before increasing budgets.
