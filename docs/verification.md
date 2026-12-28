# v0.3.1 verification

Base: the supplied AIA-v0.3.0 release archive. Before modification the suite reported 28 passed, 2 skipped. The supplied v0.3.0 live HTML/JSON were inspected and the aggregate results independently recomputed from JSON. No live provider requests were made in this environment.

## Test results

- `python -m pytest -q`: 42 passed, 2 skipped (14 new tests, all previous offline tests retained).
- SDK definition and Streamlit import tests skipped because `openai-agents` and `streamlit` were not installed. Attempted package installation failed because the build environment had no available package distribution. Live SDK compatibility and browser rendering remain unverified.
- `python -m compileall -q src tests app.py` and the offline CLI demo passed using the source path.
- Small fixture benchmark: 16/16 expected matches (100% fictional recall and precision), five completed individual assessments and one collective assessment using the deterministic offline backend.
- Deep scanner benchmark (`python -m aia.benchmark --scanner`): a mocked 2,000 top-level comments and two replies; four known target comments; the 150-comment baseline found zero matches in three logical collection requests. Streaming examined 2,002 unique comments, recovered four matches with no false author matches, retained five records including one parent, and used 22 logical collection requests (one metadata request, 20 thread pages, one extra reply page). No actual network or model requests. It deliberately consumes more read requests to achieve greater coverage. This is a controlled fixture, not a prediction of real recall.

New tests exercise deep matching, stable IDs rather than display names, deduplication, cursor resumption, independent top/reply limits, repeated page tokens, reply budget preflight, late candidate requalification after the admission ceiling, coverage-limited outcomes, full-text context packing, profiles/warnings, partial storage retention, channel-scope exclusions, missing author IDs and unresolved model usage safeguards. Existing tests cover cancellation, validation repair, provider quota handling, HTML escaping, offline orchestration and selection.

## Local acceptance checklist

1. Install/reinstall editable project in existing virtual environment and run the full test suite. SDK and UI integration imports should not be skipped on a correctly provisioned local environment.
2. Run both benchmarks and the fictional demo. Verify that reports and saved journal activity render; check profile switching and resolved channel scope.
3. Run one live investigation using the same URL, original sample 120, model, original instructions and five manual selections if available; choose Balanced with automatic target 10/max 15 and original-channel scope. Confirm page progress and coverage reporting. Review expected higher possible YouTube read usage and model usage before starting.
4. Compare examined comments, retained evidence, eligible/sufficient counts, successful assessments, unknown usage, API attempts and unscanned videos. Assess interpretations manually; there is no real-world ground-truth authenticity label or guaranteed retrieval recall.

Remaining limitations: sequential provider operations; bounded reply scans; mutable public comment pages; no automatic resume across crashes; approximate model token/cost preflight; no analytical chunk-and-synthesize pipeline if the configured context still cannot fit all evidence. Real API behavior, live model compatibility, browser rendering and optimal defaults require acceptance testing. No source files are deleted; dependencies and credentials are unchanged. Report schema advances to 4; historical files remain unchanged and readable.
