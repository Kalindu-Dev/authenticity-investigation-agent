# Upgrade directly from AIA v0.4.0 to v0.5.1

This is a complete replacement archive based on v0.5.0; there is no need to install that intermediate version.

1. Stop Streamlit. Back up the repository and outputs; commit or stash unrelated work.
2. Extract the ZIP to a temporary location. Copy the **contents** of `AIA-v0.5.1` into the existing repository, replacing matching files. Preserve `.git`, `.venv`, `.env`, and `outputs`. Do not overwrite your API credentials.
3. Remove the obsolete modules from the v0.4.0 repository (ZIP overlays cannot delete files):

```powershell
Remove-Item src/aia/calibration.py, src/aia/history.py -ErrorAction SilentlyContinue
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m aia demo --output outputs/demo-v051
python -m streamlit run app.py
```

The old UTC quota ledger remains intact. The Pacific-time ledger introduced in v0.5.0 starts independently of the old ledger, so check actual remaining YouTube quota before the first live run. Reports remain readable; no calibration imports occur.

## First live run

Repeat the earlier channel investigation with the same URL, objective, included accounts, 10 target and 15 maximum candidates, and Most likes if matching the prior ranking. For a controlled candidate comparison, set the original comment sample to 120 and extra initial reply requests to 8 before loading. Keep the same model or document deliberate model changes. Choose Balanced and leave **Review strategy before follow-up collection** enabled. Inspect whether the strategist selects preceding uploads, full coverage and a fixed window, rather than unnecessary topical searches. Edit the proposed window if needed before approving. The profile default is 50 discussions; it is not a guarantee the approved plan will use that number.

The reduced provisional advanced defaults are still potentially expensive for a single run: 4,000 collection requests, 100 search calls, 200 model requests, 4M input tokens, 600k output tokens and 90 minutes. Check remaining provider quotas, model context and your spending comfort; reduce safeguards independently if needed. Do not use a full quota as the investigation's success criterion. Save both JSON and HTML. See [measurement guide](measurement.md) for the recorded data and subsequent tuning process.

## Git commits — direct upgrade from v0.4.0

After copying the files and running the tests, execute from the repository root. The groups reflect the final combined v0.5.0/v0.5.1 change set; intermediate commits may depend on later groups. Never stage `.env`, `outputs`, or unrelated files.

```powershell
git add -A -- src/aia/config.py src/aia/limits.py src/aia/resources.py src/aia/quota.py src/aia/calibration.py src/aia/history.py
git commit -m "Separate objective settings from fixed resource safeguards and remove calibration"

git add -- src/aia/models.py src/aia/selection.py src/aia/platforms/youtube.py src/aia/platforms/scanner.py
git commit -m "Add preceding-upload enumeration and comprehensive reply collection"

git add -- src/aia/completion.py src/aia/strategy.py src/aia/discovery.py src/aia/orchestrator.py src/aia/agents
git commit -m "Implement strategy-driven investigation with objective-based completion and specialist reviews"

git add -- src/aia/jobs.py src/aia/ui.py src/aia/reporting src/aia/cli.py src/aia/benchmark.py
git commit -m "Add strategy approval workspace and detailed completion and resource telemetry"

git add -- tests README.md docs pyproject.toml src/aia/__init__.py
git commit -m "Add completion regressions and document v0.5.1 release"

git status --short
```

If the obsolete modules were never tracked, omit their paths from the first command. Check status for remaining intended changes. After local verification and acceptance:

```powershell
git tag v0.5.1
```
