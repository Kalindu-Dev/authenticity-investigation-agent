# v0.5.1 verification

Executed in an isolated copy of the v0.5.0 release, using the source package and local mock data. No paid API calls.

| Check | Result |
|---|---|
| `PYTHONPATH=src python -m pytest -q` | 67 passed, 3 skipped |
| `python -m aia.benchmark` | 16/16 fictional matches recovered; precision and recall 1.0; 5/5 assessments; collective result |
| `python -m aia.benchmark --scanner` | 4/4 known matches; 2,002 comments examined; 22 mock collection attempts; full fixture coverage |
| `python -m aia demo --output ...` | JSON/HTML exported; 5/5 sufficient |
| Python compilation | Completed |

Eleven new regression tests exercise independent profile/allowance configuration, full-window completion, early evidence completion, nonqualifying accounts at a finite boundary, quantitative floors, resource-interrupted coverage, rejection of premature manager finish, editable pre-collection approval and clock pausing, worker approval/cancellation, finite topical exploration, and phase/action usage reconciliation. All existing non-skipped v0.5.0 regression tests still pass. The prior Streamlit interaction test was adjusted for the new default Plan investigation button.

Three tests skip because the verification environment lacks `openai-agents` and `streamlit`. Install dependencies and run them locally. No actual provider access, model output quality, browser interaction or real billing was tested here. In particular, validate the strategist's generated contract and the live approval UI. The provisional profiles and safeguards have not been tuned on live data. Channel-wide comment retrieval remains deferred pending separate testing.

See [upgrade instructions](upgrade-v0.5.1.md) and [measurement guide](measurement.md).
