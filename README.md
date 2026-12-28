# Authenticity Investigation Agent — v0.4.0

A private, local workspace for evidence-grounded examination of YouTube discussions. AIA distinguishes finding relevant public comments from assessing what those comments actually show. Recurring participation, shared interests or similar language alone do not establish payment, automation, coordination or intent.

## Install or upgrade

Python 3.11+ is required. To upgrade v0.3.1, copy the release files into the existing project, replacing matching files. Preserve `.git/`, `.venv/`, `.env` and `outputs/`; back up investigation data first. No source files were deleted and no new package dependencies were introduced.

From the project root in PowerShell:

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m aia demo --output outputs/demo-v040
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m streamlit run app.py
```

For a fresh install, first run `python -m venv .venv`. On Linux/macOS, activate with `source .venv/bin/activate`. The UI initially uses fictional offline data. For live use, set `OPENAI_API_KEY`, `YOUTUBE_API_KEY` and `AIA_MODEL` in `.env` and disable offline mode. Never commit credentials or investigation reports. The CLI demo and offline benchmarks do not make paid API requests.

## Running an investigation

1. Enter the original video URL and choose **Quick**, **Balanced** (normal use) or **Thorough**. Choose the automatic account target and optionally set a manual maximum for automatic candidates, including replacements. Select original-channel or broader scope and supply optional guidance.
2. Preview the original discussion. Optionally select specific comments/accounts; their authors are deduplicated and do not consume automatic candidate slots.
3. Review the **Calculated investigation budget**. AIA recalculates resource allowances from your objectives and the selected scope, and uses comparable local historical reports when available. You can optionally import an earlier JSON report in **Historical calibration**. You can switch history off for a cold-start comparison.
4. Leave calculated values alone for ordinary runs. If necessary, expand **Advanced resource limits** and check an individual override. Checked values remain fixed while other values are recalculated; uncheck to restore the calculated value. Preview settings are in a separate expander because changing the original sample requires a new preview.
5. Review warnings and the approved budget, then start. Watch live scan progress, resource use and analysis. Download the HTML/JSON or open the saved local investigation later.

## How the settings work together

```text
Your objectives (accounts, scope, evidence depth, profile)
                      |
     Previous comparable run statistics (optional)
                      |
           Calculated resource allowances
                      |
      Your individual overrides + hard ceilings
                      |
                Approved run budget
                      |
         Search -> scan -> retain -> analyze
```

AIA has three separate layers: application hard limits, your investigation objectives, and the calculated/overridden allowances for this run. **Limits are ceilings, not consumption targets.** The system does not raise an approved limit while running. Model and YouTube request budgets are separate. When discovery reaches a relevant limit, retained evidence can still be analyzed using protected model, token and time allowances.

### Key settings in plain language

| Setting | Meaning |
|---|---|
| Automatic account target | Desired number of automatically selected accounts with enough additional evidence for analysis; not a target for suspicious findings. |
| Maximum automatic candidates | Most automatic accounts that may be admitted, including replacements. Manual selections are additional. |
| Minimum / desired additional evidence | Minimum comments and distinct follow-up videos required for analysis; desired values are the depth to aim for before stopping discovery for an account. |
| Initial comment sample | Number of comments retained from the original discussion for candidate selection and planning. |
| Search requests | YouTube `search.list` API attempts. Each can return multiple video results. |
| Collection requests | Other YouTube API attempts: metadata, top-level comment pages, extra reply pages and playlists. Preview requests and retries count. |
| Top-level pages per video | Maximum scanning depth in one related video. One page can return up to 100 top-level threads and embedded replies. |
| Extra reply requests per video | Extra requests for replies not already included in returned threads; top-level exhaustion does not mean all replies were read. |
| Pages per scan visit | How many top-level pages to read before another video can get a turn. |
| Shared pass limits | Searches, collection attempts, distinct videos and rounds before the scheduler reassesses progress; **not per account**. |
| Maximum retained evidence / stored videos | Storage ceilings. Scanning unrelated comments does not retain every body; the original video uses one video slot. |
| Model requests / tokens / context | Separate OpenAI call and token allowances, with per-call response and context limits. Context characters are not tokens. |
| Analysis reserves | Portions of requests, tokens and time protected from discovery; they are included in, not added to, overall budgets. |
| Investigation timeout | Overall run deadline (after preview). Preview has its own timeout and its API usage is carried into the run. |

See [Configuration guide](docs/configuration.md) for the complete field reference, calculation example, override behavior, limits and troubleshooting. The GUI includes the same short descriptions as field help, a budget summary, the protected-time bar, and an expandable trace.

## What's new in v0.4.0

- **Adaptive configuration:** deterministic calculation from objectives, profile, scanning depth and operational history. Up to five comparable live scanner runs from the same channel/scope inform estimates; incompatible, cancelled or incomplete journal checkpoints are not used. Prior budget-limited runs are marked as such. Cold-start estimates are available without history. No model calls are needed to compute budgets.
- **Runtime safeguards:** separate hard ceilings, persistent local daily YouTube request accounting (UTC), discovery deadline and token reservations, and a protected tail for collective analysis. All remain within approved global limits; actual provider quotas and charges are independent.
- **Adaptive collection:** retains streaming scanning and stable author-ID matching; meters matches found in top-level comments, embedded replies and extra reply pages separately. A soft reply allocation changes with observed yield and releases unused allocation when broader top-level work is unavailable. Bounded reply queue favors continuation, known participation and page coverage. Search backlog is bounded relative to shared-pass breadth.
- **Scheduling and reporting:** keeps prior candidate requalification, can admit already-qualified eligible replacements after discovery is capped, preserves evidence at the discovery deadline, and records the decisive discovery stop, reached limits, phase timing and budget calculation trace. Schema 4 remains compatible; fields are additive.
- **Collective assessment:** recurring cross-discussion claims still require citations for each claimed account in each claimed discussion. Direct replies, timing and other observations have evidence requirements suited to their signal. Exact-quote and target validation remain in force. A cautious summary without findings is valid; invalid outputs receive bounded repair.

### Profile starting points, not fixed budgets

| Profile | Top-level pages/video | Pages/visit | Extra replies/video | Starting collection / search floor |
|---|---:|---:|---:|---:|
| Quick | 5 | 2 | 2 | 90 / 8 |
| Balanced | 20 | 4 | 5 | 400 / 20 |
| Thorough | 60 | 6 | 15 | 1,000 / 35 |

The calculator may recommend higher or lower dependent allowances based on objectives and overrides, within the hard ceilings. The model context default remains 240,000 characters with up to 12,000 output tokens per call, subject to the chosen model. These are allowances, not forced usage. The direct Python `Settings` class remains usable for explicit legacy/programmatic settings; call `aia.calibration.recommend(...)` to use adaptive defaults outside the UI.

## Offline evaluation and next live test

```powershell
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m aia.benchmark --report path\to\investigation.json
python -m aia.calibration --report path\to\investigation.json
```

The first two commands test fictional known evidence retrieval. The third summarizes existing reports; the fourth calculates a proposed budget from a prior schema-4 live report without calling providers. The estimates are not guarantees of finding evidence or measures of real-world authenticity.

For a repeat of the v0.3.1 investigation: use the same original video, guidance, model, and five manual accounts if still available. Select Balanced, original channel, automatic target 10, manually set maximum 15, and keep initial sample 120. Enable historical calibration, importing the previous JSON if it is not found in local saved journals. Review the resolved budget before starting. The provided v0.3.1 report produces a recommendation of 625 collection requests and 24 searches (with those objectives and no other overrides). Actual budgets may differ if other comparable runs are present or settings change. Live comparisons are not strictly controlled because comments and search results change.

See [Architecture](docs/architecture.md), [live baselines](docs/live-baseline.md) and [verification](docs/verification.md). The full live SDK and browser integration must still be verified locally; offline results do not establish model quality or live-optimal resource settings.
