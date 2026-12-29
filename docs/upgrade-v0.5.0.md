# Upgrade from AIA v0.4.0 to v0.5.0

## Upgrade safely

1. Stop Streamlit and back up your local project and outputs. If using Git, commit or stash unrelated changes first.
2. Extract the v0.5.0 ZIP to a temporary directory. Copy the **contents** of its `AIA-v0.5.0` folder into your existing repository, replacing the matching source, tests and docs. Preserve `.git`, `.venv`, `.env`, and `outputs`. Do not replace your credentials with `.env.example`.
3. Remove the two obsolete calibration modules from the existing repository; a ZIP overlay does not delete them automatically.

```powershell
Remove-Item src/aia/calibration.py, src/aia/history.py -ErrorAction SilentlyContinue
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m aia demo --output outputs/demo-v050
python -m streamlit run app.py
```

The old UTC quota ledger is left intact; the new Pacific ledger begins fresh. If upgrading during a quota day, check remaining actual YouTube quota first. Previous reports and journals remain accessible. No prior reports are imported into the configuration system.

## First live acceptance test

Use the same URL and included accounts as the previous investigation, if still present in the loaded sample. Enter the objective about examining the channel's preceding videos, use Most likes if matching the earlier ranking, set target 10 and maximum 15 if comparing the prior run, and choose Extended included effort. Leave advanced limits unchanged unless the real project quota, model limits or spending comfort requires otherwise. The larger initial sample may yield a different eligible pool; to compare the original sample size, set 120 before Load video (also use the prior reply allowance and ranking). Use the same model for controlled comparison; select a stronger strategist model separately to assess planning quality.

Check the structured plan before judging the run: it should choose preceding uploads without topical search when the user objective does not require topical filtering, choose an appropriate finite initial window, and specify objective-specific evidence criteria. The manager should respect the approved scope, retrieve accessible comments and replies, and report real gaps. A zero-search run is expected for that strategy, not hardcoded for all live objectives.

Then run a different objective that genuinely needs topical discovery. Check that the strategist chooses search, the manager can issue new queries or paginate, and the selected specialists correspond to the task. For factual verification, confirm the provider supports hosted web search for the configured factual model, returned source URLs are present, and actual claim verification is reasonable. Do not judge quality simply by how many suspicious accounts are reported.

Capture the final JSON and HTML and review the real model and collection usage, coverage, incomplete evidence, strategy decisions and outcome quality before adjusting default limits. The included-account effort is an objective-specific plan, not a fixed count of comments.

## Suggested Git commits

Run these after the overlay and local tests. The commands assume you are at the repository root and have already removed the two obsolete modules. They group changes by responsibility; the complete set of changes is needed for v0.5.0 to run. Do not stage `.env`, `outputs`, or unrelated files.

```powershell
git add src/aia/config.py src/aia/limits.py src/aia/resources.py src/aia/quota.py src/aia/jobs.py src/aia/calibration.py src/aia/history.py
git commit -m "Replace automatic calibration with fixed resource allowances"

git add src/aia/models.py src/aia/selection.py src/aia/platforms/youtube.py src/aia/platforms/scanner.py
git commit -m "Add chronological upload enumeration and complete reply scanning"

git add src/aia/strategy.py src/aia/discovery.py src/aia/orchestrator.py src/aia/agents
git commit -m "Implement strategy-driven management and iterative specialist reviews"

git add src/aia/ui.py src/aia/reporting src/aia/cli.py src/aia/benchmark.py src/aia/__init__.py pyproject.toml
git commit -m "Redesign investigation workspace and export strategy-aware reports"

git add tests README.md docs
git commit -m "Add strategy regressions and v0.5.0 migration documentation"
git status --short
```

If the two obsolete files were not tracked, omit their paths from `git add`. Check `git status` for any remaining intended changes before tagging. When the local tests and live acceptance are satisfactory:

```powershell
git tag v0.5.0
```
