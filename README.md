# Authenticity Investigation Agent — v0.5.1

AIA is a private, local investigation workspace for YouTube discussions. The user defines an investigative objective; a strategist chooses collection methods and analytical capabilities; a manager directs evidence collection and review. Python evaluates explicit completion criteria, enforces independent resource safeguards, validates evidence references, and maintains coverage and activity records.

## Install and run (Windows PowerShell)

Python 3.11 or newer is required. For an existing installation, see [upgrade instructions](docs/upgrade-v0.5.1.md).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

For a new installation only, fill `.env` with your YouTube and OpenAI API keys and an API model available to your account (`AIA_MODEL`). Do not overwrite an existing `.env`. Never commit credentials or reports. AIA uses the OpenAI Agents SDK and YouTube Data API v3; ChatGPT subscription allowances do not pay for API calls.

```powershell
python -m streamlit run app.py
```

1. Enter a YouTube video URL and select **Load video**. The video metadata and an initial discussion sample are retrieved.
2. Enter the required objective in **What do you want to find?**. Be specific about the desired scope and evidence.
3. Optionally include or exclude accounts and comments from the loaded sample.
4. Set the agent-selected account target, maximum candidates, ranking priority, and included-account investigation effort. Set the target to zero for an included-only investigation.
5. Select Quick, Balanced or Thorough depth. Customize objective defaults if desired. Review **Advanced resource limits** separately; these are provisional safety allowances for one run, not completion criteria.
6. Select **Plan investigation** (the default review workflow). Inspect the proposed strategy, adjust applicable numerical objectives, and approve before follow-up collection. Approval wait time is excluded from execution time. Alternatively, disable review to start directly.
7. Follow activity, strategy, coverage, evidence reviews, findings and usage. Download JSON and HTML at completion; cancellation preserves committed evidence.

## What changed

- Explicit completion contracts: a fixed coverage window, evidence-or-coverage completion, or original-only evaluation. Numerical floors supplement specialist judgment. A negative result can complete the intended coverage without satisfying a qualifying-findings target.
- Independent depth profiles and a pre-collection approval step. The executor checks objectives, rejects premature finish requests and records scope exhaustion, coverage gaps, resource interruptions and finalization separately.
- Schema 6 reports include proposed and approved objectives, progress at discovery stop and final review, operation/phase usage and tuning ratios. Nothing automatically changes settings or safeguards from those reports.

- Mandatory objective and structured, objective-specific planning. An upload-enumeration strategy can examine preceding videos from a channel without topical searches. Other objectives may use topical search, search pagination, linked videos or only the original discussion.
- A manager chooses permitted next actions, informed by progressive specialist evaluations and actual coverage. Python validates operations and preserves the fixed candidate pool for efficient shared scans.
- Content, factual verification and pattern/consistency specialists are reused as necessary. Evidence sufficiency and qualifying findings are separate. Negative and inconclusive results are retained, even when additional candidates are admitted.
- Fixed independent advanced resource limits replace automatic calibration, history-based recommendations, per-pass budgets and adaptive reply allocation. Historical investigation reports remain accessible.
- Video loading, explicit inclusions/exclusions, investigation effort, minutes in the UI, independent models and Pacific-time daily quota accounting.

## Verification without paid API calls

```powershell
python -m pytest -q
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m aia demo --output outputs/demo-v051
```

The fictional demo is CLI-only. It uses a deterministic repetition baseline, not an AI assessment. Tests use local fixtures and mocked HTTP responses. See [verification](docs/verification.md) for test coverage and outstanding live acceptance checks.

## Documentation

- [Architecture](docs/architecture.md)
- [Configuration and limits](docs/configuration.md)
- [Upgrade and local acceptance tests](docs/upgrade-v0.5.1.md)
- [Verification results](docs/verification.md)
- [Live-run measurement and tuning guide](docs/measurement.md)
- [Historical v0.3.1 baseline](docs/live-baseline.md) (historical only)

AIA operates on accessible returned API records. It does not have an author-history search endpoint, and unavailable comments or replies cannot be recovered by enumerating uploads. Factual research uses retrieved sources where enabled and may be incomplete or inconclusive. Review the [YouTube API developer policies](https://developers.google.com/youtube/terms/developer-policies) for your intended use, especially retention and analytical processing. Keep local outputs private and avoid submitting unnecessary personal information in investigation objectives.
