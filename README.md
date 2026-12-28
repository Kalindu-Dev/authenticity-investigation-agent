# Authenticity Investigation Agent — v0.3.1

Private, local workspace for evidence-grounded examination of YouTube discussions. AIA distinguishes evidence discovery from semantic assessment. Repeated participation or language alone is not proof of payment, automation, intent or coordination.

## Install or upgrade

Python 3.11+ is required. Upgrade an existing v0.3.0 repository by copying the release files over its source, tests and documentation, while preserving `.git/`, `.venv/`, `.env` and `outputs/`. Back up local investigation data first. There are no source-file deletions or new package dependencies in this update. Run from the project root in PowerShell:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m aia demo --output outputs/demo
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m streamlit run app.py
```

For a fresh install first run `python -m venv .venv`. On Linux/macOS activate with `source .venv/bin/activate`. The UI defaults to fictional offline data. For live use, supply `OPENAI_API_KEY`, `YOUTUBE_API_KEY` and `AIA_MODEL` in `.env`, disable offline mode, preview the original discussion, optionally select comments/accounts, check the resolved configuration and start. No paid calls are made by the fictional demo or benchmarks. The local dashboard shows recorded events; results live under `outputs/`. Do not commit credentials or reports.

## What's new in 0.3.1

- Follow-up collection now scans pages of up to 100 top-level threads in time order, processing embedded replies too. The local scanner compares stable author channel IDs against the bounded eligible candidate set, retaining matching comments plus relevant parent context. Unrelated bodies are discarded after each page, except bounded pending reply context. The original preview remains a sample for candidate selection. There is no author-history or author-filter API dependency.
- The scanner persists page tokens and unique IDs within the job, rotates between videos, and can resume across discovery passes without re-fetching successful pages. It separately limits extra reply requests, records gaps and missing author IDs, and handles repeated tokens and partial failures. The application never treats partial coverage as evidence of absence.
- Discovery uses existing search results across passes, explicit links from the original description, distinct topic queries, result-list overlap, bounded channel uploads and model-proposed video priorities. Original-channel mode verifies channel and prior publication metadata. Wider/deeper scanning is bounded by the global budget, not just the old five-video wave limit.
- Automatic candidate limits govern admission, not termination of ongoing shared discovery. Manual and earlier automatic candidates remain eligible for later evidence and are reconsidered before analysis. The eligible replacement pool is fixed at start to reuse prior scans; only admitted candidates are assessed. Late promotions can yield more sufficient admitted accounts than the desired target without exceeding the maximum attempted cap. The target is a desired minimum, not an accusation or a guaranteed result.
- Four SDK agents remain. Planning and analysis receive much more useful context, including full comment text where it fits. Discovery can propose new queries and prioritize previously offered videos. The analytical payload includes video metadata, limited parent context and explicit omitted-evidence counts. Model allowances are generous across profiles; Python handles routine page scanning without model calls. Exact-quote and target validation and bounded repair remain active.
- New Quick, Balanced and Thorough scan profiles, advanced settings and consistency warnings. Live dashboard and schema-4 reports separate examined comments, retained evidence, page requests, top-level exhaustion, reply gaps, provider metadata, unscanned results and actual usage. Existing saved reports remain viewable. No automatic crash resume is added.

## Balanced defaults

These are provisional engineering defaults, not empirically validated live settings. All profiles use the same model allowances; the scan/time allowances differ.

| Setting | Balanced |
|---|---:|
| Automatic target / max attempted | 5 / 10 |
| Original initial sample / extra reply requests | 120 / 8 |
| Top-level pages per follow-up video / pages per visit | 20 / 4 |
| Extra reply requests per follow-up video | 5 |
| Global search / other collection requests | 20 / 400 |
| Searches / collection requests / distinct videos per shared pass | 5 / 100 / 12 |
| Discovery rounds per shared pass / results per search | 4 / 10 |
| Minimum extra comments / videos | 1 / 1 |
| Desired extra comments / videos | 3 / 2 |
| Max stored evidence / videos | 12,000 / 60 |
| Time allowance | 1,800 seconds |
| Model requests / analysis reserve | 160 / 40 |
| Input / output token allowances | 2,000,000 / 250,000 |
| Per-call output tokens / context characters | 12,000 / 240,000 |
| Per-model request timeout | 180 seconds |

A 20-page cap allows up to 2,000 top-level threads per video plus embedded replies and up to five extra reply requests. It is not a guarantee of reaching 2,000 or finding any target comments. Actual HTTP attempts including retries, metadata and preview count against the global collection allowance; scan page counters describe successful top-level pages and logical extra reply attempts. YouTube project quotas and model charges are independent. A 400-request allowance is a ceiling, not a target. The former `followup_comments` setting remains accepted for old settings/report compatibility, but is not a live scan limit. The older `*_per_candidate` keys now refer to shared pass limits and are not directly comparable to v0.2.

| Profile | Top pages/video | Pages/visit | Extra replies/video | Global search / collection | Time |
|---|---:|---:|---:|---:|---:|
| Quick | 5 | 2 | 2 | 8 / 90 | 600 s |
| Balanced | 20 | 4 | 5 | 20 / 400 | 1,800 s |
| Thorough | 60 | 6 | 15 | 35 / 1,000 | 3,600 s |

Advanced settings can override presets. Check the resolved scope: use `original channel` for same-channel historical videos. OpenAI preflight estimates are approximate and model-specific context/output support may differ; lower limits only when necessary or when explicitly budgeting spend. An unresolved model request is reported separately and reserved usage is estimated against remaining limits; an explicit spending cap blocks further requests after unresolved usage. Actual provider bills can differ from estimates.

## Offline evaluation and live acceptance

```powershell
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m aia.benchmark --report path\to\investigation.json
```

The first command evaluates the small bundled fictional fixture. The second uses a fictional provider with 2,000 top-level comments, two replies and four known target matches, comparing the old 150-comment sample with the new scanner. It performs no network calls. These evaluate evidence retrieval, not semantic authenticity classification. The third summarizes existing reports without API requests. For old reports `followup_examined` is only the reported sample count; actual raw fetched-page coverage cannot be reconstructed.

For a repeat of the two prior live runs, keep the original URL, selected accounts, model and guidance; use Balanced, explicitly select Original channel, set automatic target 10/max 15, and keep initial sample 120. The new page and resource limits deliberately differ from v0.3.0. Record actual usage, coverage and validated assessments. Changing comments and selection mean this is not a strictly controlled live comparison. The test suite passed offline; live SDK/Streamlit dependencies could not be installed in the build environment, so validate locally before paid runs. See `docs/architecture.md`, `docs/live-baseline.md` and `docs/verification.md`.
