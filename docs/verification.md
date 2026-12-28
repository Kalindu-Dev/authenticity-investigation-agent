# Verification — v0.3.0

Checks executed in the supplied build environment using Python 3.13, the existing pydantic/httpx/Jinja2/python-dotenv/pytest installation, and mocked or fictional sources.

- `python -m compileall -q src tests app.py` passed.
- `python -m pytest -q`: 28 passed, 2 skipped. Skipped tests are the Agents SDK definition and Streamlit import. Installing the pinned SDK/Streamlit dependencies was attempted; the package index available to the build environment did not provide the SDK. No paid API calls were made. Browser rendering, actual SDK execution and live provider pagination remain unverified.
- `python -m aia demo --output /tmp/aia-demo3` ran end-to-end and generated JSON and HTML reports with five sufficient automatic candidates, no recorded errors, five completed offline individual assessments and a collective assessment.
- Regression coverage includes candidate caps/replacement, manual dedup, provider and cancellation failures, URL/quotation validation, resource enforcement, progressive page buffering, batch metadata and channel filters, empty comments, embedded/reply deduplication, cache reuse, sanitized provider reasons and quota blocking, repair of the earlier invalid confidence combination, and shared-query deduplication.

## Controlled comparison

The unmodified v0.2 ZIP and v0.3 both ran the same bundled fictional dataset with their default settings. Neither uses an actual API or model. The v0.3 desired depth is 3 additional comments across 2 videos, while minimum eligibility remains 1/1.

| Metric | v0.2 | v0.3 |
|---|---:|---:|
| Logical discovery operations (reported tool_calls) | 15 | 7 |
| Additional matching evidence records | 16 | 16 |
| Sufficient automatic candidates | 5 | 5 |
| Completed individual / collective assessments | 5 / 1 | 5 / 1 |
| Sampled comments | 26 | 26 |
| Actual provider/model calls | 0 | 0 |

The v0.3 `python -m aia.benchmark` check recovered 16 of 16 known fixture matches (100% record-level recall and precision for this tiny fixture). This measures record retrieval, not semantic or authenticity accuracy. The reduction in logical operations is 8/15, approximately 53%; it is not an observed live token or API saving. The fixture cannot validate real discovery, false positives, or the model's reasoning. Broader controlled cases and a small live repeat are still necessary.

## Acceptance checklist

1. Install in a new environment, run the full suite and the fictional Streamlit workflow. Confirm that previews, activity, cancellation, saved report and download links work.
2. Use your configured model and a small live run. Verify scope, page coverage, request/usage counters, error details and exact evidence links. If the SDK or browser tests fail, share the trace before larger runs.
3. Compare with `docs/live-baseline.md` and the report benchmark. Adjust desired depth and per-wave allowance independently of the global caps. A lower request count is not improvement if useful evidence coverage drops.
