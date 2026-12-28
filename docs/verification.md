# Verification record

This file records checks actually run in the build environment, not a claim of live provider or browser testing.

- Python 3.13 environment; existing pydantic, httpx, Jinja2, python-dotenv and pytest.
- Package installation of `openai-agents>=0.29,<0.31`, `streamlit>=1.37,<2`, and Ruff failed because the environment could not find the required packages. SDK and UI import tests are explicitly skipped when dependencies are absent.
- The fictional offline CLI produced JSON and HTML with five sufficient automatic targets and no recorded errors. No paid API calls were made.
- MockTransport tests exercise HTTP request accounting, embedded reply reuse, reply deduplication, caching, empty comments and sanitized provider failures. This does not validate actual network behavior.
- Before a paid run, install dependencies and run the tests. Start Streamlit with the fictional demo, inspect preview, activity events, saved report and exports. Then use a small live investigation with low candidate/search/model limits and a model accessible to your account. Check returned evidence links, quote provenance, request/token totals, cancellation and actual model behavior before expanding budgets.

## Test output

```text
...............ss...                                                     [100%]
=========================== short test summary info ============================
SKIPPED [1] tests/test_v2.py:202: could not import 'agents': No module named 'agents'
SKIPPED [1] tests/test_v2.py:214: could not import 'streamlit': No module named 'streamlit'
18 passed, 2 skipped in 0.54s
```
