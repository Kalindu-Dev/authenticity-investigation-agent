# v0.6.0 release verification

## Checks executed in the release environment

| Check | Result |
|---|---|
| `python -m compileall -q src tests app.py` | Passed |
| `python -m pytest -q` with local source on PYTHONPATH | 80 passed, 3 skipped |
| CLI offline demo | Completed, schema 7, five sufficient fixture accounts, no report errors, zero model requests |
| Fictional evidence retrieval benchmark | 16/16 expected matches, recall and precision 1.0 in fixture |
| Fictional paginated scanner benchmark | 4/4 known target comments, 2,002 examined, complete coverage; zero provider network or model requests |
| Standalone activity markup in Chromium | All ten states (idle + nine labels), motion/static behavior and reduced-motion media query passed |

The three skipped tests require dependencies unavailable in the release environment: SDK agent-definition contract (`test_v2.py`), Streamlit import (`test_v2.py`), Streamlit application interaction (`test_v5.py`). Package installation was attempted but unavailable here. No live OpenAI inference, live YouTube requests or actual SDK model execution occurred. Standalone Chromium testing verifies the generated activity markup, not native Streamlit integration.

## Added regression coverage

`tests/test_v60.py` covers deterministic expansion, zero model calls in discovery, lazy reserve analysis, fixed coverage, hard model-call prohibition, SQLite cache keys and pagination, no caching failed requests, indexed deduplication and numerical counts, conditional factual work, targeted repairs retaining valid findings, stable shared prompt prefix, explicit cache marker shape, context counts, separate cache-cost accounting, unresolved requests, chronological trace redaction, activity states and evidence-based labels. Additional tests cover adaptive floors beyond initial coverage and prepared text length measurement. Existing tests cover cancellation, evidence validation, request quotas, collection coverage, reply pagination, objective and approval controls and report generation. Expectations tied to the obsolete Manager and repeated whole-report repair loop were updated explicitly.

These checks validate software behavior against fictional data and mocked responses, not the quality of new model conclusions or live provider cache hits. The scanner benchmark uses a fixture with 2,000 top-level comments and two replies. The older 150-comment sample misses all four fixture targets; the streaming scan retrieves all four. This does not establish real-world recall or guarantee access to all comments.

## Acceptance checks to perform locally

Install the current dependencies (`python -m pip install -e ".[dev]"`) and rerun the suite, especially the skipped checks. Launch Streamlit and compare its actual layout and phase transitions with the approved design reference. Then use a reviewed, bounded live investigation. Check strategy output validity, zero discovery model calls, numerical qualification, conditional analysis, actual cache usage and complete per-request telemetry. Compare evidence quality and provider cost exports against the prior run. No cost saving or cache hit percentage is claimed as a measured live result for this release.

Public deployment is out of scope: platform terms and data handling, abuse protection, authentication/isolation and cloud deployment still require review.
