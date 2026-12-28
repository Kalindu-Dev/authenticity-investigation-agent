# v0.4.0 verification

## Actual baseline and tests

Base: supplied `AIA-v0.3.1.zip`. Before modification, `python -m pytest -q` reported 42 passed, 2 skipped. The supplied third live JSON was parsed directly to recompute its aggregate metrics and replay the calculator. No live provider calls were made.

Final source and clean release-package checks:

- `python -m pytest -q`: 61 passed, 3 skipped (19 additional passing regression tests, one new optional GUI test).
- Skips: existing SDK definition test, existing Streamlit import test, new Streamlit adaptive-control interaction test. Neither `agents` nor `streamlit` was installed; the package installation attempt failed because no Streamlit distribution was available in this build environment. Live SDK behavior and browser rendering remain unverified.
- `python -m compileall -q src tests app.py`: passed.
- Offline CLI demo: five sufficient automatic candidates, five individual assessments and one collective assessment with the deterministic baseline.
- Small fixture benchmark: 16/16 known matches, 100% fictional recall and precision, 5 individual and 1 collective assessment, 7 logical discovery operations, no network/model requests.
- Deep scanner benchmark: old 150-comment sample found 0 of 4 known matches in 3 mocked requests. Streaming scan examined 2,002 unique comments/replies, recovered 4/4 known matches (100% fictional recall/precision), retained 5 records including parent context, used 22 mocked collection requests (20 thread pages, 1 extra reply page, 1 metadata request). No network/model requests. These are evidence retrieval fixtures, not authenticity ground truth.
- Actual prior live report replay: 48 planned follow-up videos, estimated 10.53 collection attempts per scanned video, 625 collection / 24 search attempts, 150 collection attempts per shared pass, 44 analysis model requests, 1,980 seconds total, 990 seconds protected analysis time. A recommendation, not a live run or validated resource optimum.

New regressions cover account-target and profile scaling; individual override preservation and recalculation; hard ceilings even for unvalidated model copies; same-channel/scope/depth history matching and budget-limited flags; historical reply yield; finished-only journal selection and JSON validation; persistent/atomic daily quota reservation; discovery and collective token/time protection; preserving evidence after discovery timeout; soft reply allocation and release; priority queue selection and incomplete-reply accounting; adaptive scheduling and specific stop details with a mocked provider; signal-specific collective provenance, unsupported claims, and summary-only repair; and the optional Streamlit interaction test. All 42 previously passing offline tests were retained.

## Local acceptance checklist

1. Back up the local repository and `outputs/`. Replace v0.3.1 source/docs/tests with v0.4.0 files; preserve `.git/`, `.venv/`, `.env` and saved investigations. Reinstall the editable project and run the full suite. The three integration tests should not skip on a properly provisioned environment. If the GUI test fails, inspect its actual error before paid use.
2. Run both fictional benchmarks and the CLI demo. In the GUI, preview offline data, change the automatic target, and check that collection, search and analysis allowances update. Override an allowance, change objectives and verify the override persists. Remove it and verify recalculation. Check the concise help, resolved settings, protected-time indicator and saved report rendering.
3. Repeat the same live video and selected accounts, same model and instructions, with Balanced, original channel, target 10, manually set ceiling 15, and original sample 120. Keep adaptive values enabled and import the supplied v0.3.1 JSON if it is not found in local history. Verify the budget trace references a comparable report. If this is the only comparable report, the recommendation should be 625 collection / 24 search requests, as above; additional local reports can alter it. Review local daily and provider quota before starting.
4. Compare resource use, explicit discovery stop, scanned/retained records, per-source match yield, unscanned queue, sufficient candidates, analysis completion and collective validation. Interpret evidence with limitations. If collection still limits discovery, that can be a legitimate bounded outcome; calibrate again from the actual result rather than force the desired evidence target.

## Remaining limitations

The new planner is a transparent heuristic, not a trained predictor. Only a small number of comparable live runs exist; future costs, search results and relevant evidence are uncertain. The model has its own context/output limits and actual token usage may differ from reservation estimates. Runtime requests remain sequential; replies and retained evidence are bounded, the daily safeguard is local to a shared output directory and counts only v0.4.0-and-later app-managed attempts, and there is no automatic crash resume or live budget increase. Semantic truth cannot be guaranteed by quote/provenance validation. SDK/GUI and live behavior need acceptance testing. Report schema 4 is retained with additive fields; no credentials, actual report files or account content are included in the package.
