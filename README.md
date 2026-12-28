# Authenticity Investigation Agent — v0.2.0

Private, local YouTube discussion investigation workspace. This is a redesign of v0.1.0, not an incremental change to the old scoped multi-platform CLI. It discovers related video discussions from one starting video and examines observed evidence. It does not establish hidden sponsorship, motive, identity or automation from comments alone.

## Quick start

Python 3.11 or newer. From the extracted repository root:

```bash
python -m venv .venv
```

Activate the environment:

- Windows PowerShell: `.venv\Scripts\Activate.ps1`
- macOS/Linux: `source .venv/bin/activate`

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
python -m streamlit run app.py
```

The app listens on `127.0.0.1:8501`. Start with **Offline fictional demo** enabled; no credentials or paid calls are needed. Preview the discussion, choose optional comments/accounts, adjust settings, and start. A headless offline smoke test is also available:

```bash
python -m aia demo
```

The smoke test writes `outputs/demo/report.json` and `outputs/demo/report.html`.

### Live mode

Copy `.env.example` to `.env` in the repository root, then supply your own `OPENAI_API_KEY`, `YOUTUBE_API_KEY` and `AIA_MODEL` (an available Responses API model with structured output and tool calling). The model is deliberately not hard-coded. Restart the local app if environment variables change. Turn off the fictional demo and enter one YouTube video URL. Preview uses the YouTube Data API; starting the investigation reuses that sample and charges the preview's request counts to that job. Repeated previews are independent operations, not a daily quota manager.

No JSON configuration file or manually supplied related-video URL list is required. The UI includes manual selection from the original sample, ranking, candidate targets, separate request and token controls, evidence sufficiency, bounded retries and resolved configuration. Credentials and the model identifier are read from `.env`/environment only. Live mode uses the OpenAI Agents SDK; the demo uses an explicitly labeled deterministic backend and does not exercise live model behavior.

## Workflow

1. Python samples the original video and relevant replies, filters empty comments and normalizes stable channel identifiers. Comments without stable author IDs remain evidence but are not selectable.
2. The planning agent extracts topics and proposes search phrases. Discovery uses related-discussion topic searches, not personal identity searches. It can refine queries and choose which returned videos to sample.
3. Python matches author identifiers in bounded discussion samples; a sample is reused across candidates, so the same video need not be fetched repeatedly. There is no author-comment-history endpoint, so search coverage is incomplete. Discovery is not a comprehensive history collection.
4. The deterministic scheduler processes explicit targets separately and then ranked automatic candidates. A sufficient automatic candidate fills a slot; insufficient evidence releases a slot and the next ranked candidate is tried. No replacement for user-selected targets. The maximum total automatic candidates, per-candidate allowances, and global limits prevent unbounded retries. Persistent technical failure stops automatic scheduling rather than traversing the entire queue. Accounts already supported by cached evidence can skip redundant discovery.
5. Individual and collective agents receive bounded evidence packets and produce structured observations. Python validates account references, exact quotations and collective coverage. Ordinary explanations and counterevidence remain important. A valid citation does not guarantee semantic correctness.
6. SQLite stores activity events and report checkpoints. The UI presents real task/tool events, resource usage, candidate outcomes, and JSON/HTML report exports. Cancellation propagates to the worker task. A restart can inspect saved checkpoints, not resume an interrupted agent run.

## Limits and defaults

The defaults are initial engineering choices, not empirically optimized values. Automatic target 5, maximum candidates 10; up to 3 distinct queries and 5 sampled videos per candidate; 36 collection requests per candidate; 20 search and 180 collection requests per job; 80 model requests, with 12 reserved for analysis; 250,000 reported input and 40,000 output tokens; 900-second worker timeout. Default sufficiency is one additional comment in one additional video. Increase that threshold if the investigation requires stronger coverage. Sufficiency measures available evidence, not suspicion. The initial 120-comment and follow-up 150-comment limits are samples, not guarantees of complete retrieval.

All those values and more are editable in the UI. Search counts and other API requests are tracked separately, including retries. These are application request counts, not a claim about actual Google quota-unit charges. Search and sample caching is job-local. Search is a first-page result set per distinct query; new rounds can change the query. Included replies are reused; extra reply requests are bounded. Top-level samples get priority and a fraction of the sample can be reserved for replies.

The SDK's `on_llm_start` reserves requests and estimated input/output allowance before a model call, and `on_llm_end` records actual reported usage. Input preflight uses a conservative UTF-8 size plus framing estimate, not an exact tokenizer or guaranteed billing cap. The output cap is per model call. Failed calls without usage stop further model calls; their actual token cost may be unknown. The optional estimated cost uses user-entered per-million-token prices (no automatic pricing lookup, cached-token discount, or provider billing guarantee). The worker is sequential in v0.2.0 to keep reservations, cancellation and replacement deterministic. The preview has its own timeout. No parallel agent concurrency or per-role model selection is implemented yet.

## Project structure

```text
app.py                          Streamlit entrypoint
src/aia/
  config.py                     validated settings
  models.py                     reused normalized evidence / assessment contracts
  resources.py                  request, time and model accounting
  platforms/                    fixed YouTube API client, URL parser, fictional source
  selection.py                  deterministic target queue
  state.py                      job-local evidence store
  orchestrator.py               discovery, replacement, analysis, reports
  agents/                       four SDK agents, discovery tools, offline baseline
  analysis/patterns.py           deterministic repetition, co-participation, replies
  validation.py                 reused evidence validation
  jobs.py                       SQLite checkpoint/event journal and worker
  reporting/writer.py            escaped HTML and JSON exports
  ui.py                         Streamlit workspace
  fixtures/youtube.json          retained fictional fixture
tests/                          v0.2 tests (replaces old interface-specific tests)
docs/                           architecture, migration and verification notes
```

## Verification and known limitations

See `docs/verification.md` for the actual results from this delivery. The supplied archive does not contain real keys, virtual environments, original generated outputs or a `.git` directory. OpenAI Agents SDK and Streamlit dependencies could not be installed in the build environment, so live model execution, Streamlit rendering and true provider quota/billing behavior are not verified. Mocked HTTP tests and the fictional fixture do not prove live discovery quality. Run the complete suite in your own environment before a paid run, then start with very small budgets. The original API schema fix for whitespace-only comments is covered by a mock test.

See `docs/architecture.md` for design trade-offs. Existing v0.1 reports and config files are not migrated. Keep the original repository or a branch before replacing it. This package is an implementation candidate with a verified offline engine, not a production-tested release.
