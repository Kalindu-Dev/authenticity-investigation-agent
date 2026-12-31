# Authenticity Investigation Agent — v0.6.0

AIA is a **multi-agent AI investigation tool** to analyze YouTube comments and find potential bot accounts that could be used to manipulate the public or for financial gains. After a video URL and what to investigate is submitted by a user, the Strategist Agent analyzes everything including the user input given in natural language and creates a comprehensive plan for the whole investigation.  It gives structured output for the python based evidence collection and also natural language prompts for the other 3 Agents: Account Analyst, Fact Checker, Collective Analyst. They analyce the collected evidence (A Large collection of past comments by the account) and determines whether there's any evidence of harmful or misleading behavior such as spreading misinformation, public opinion manipulation, trolling, and coordinated product marketing. 

## Architecture at a glance

![AIA architecture: Strategist Agent, Python collector, Account Analyst Agent, Fact Checking Agent, Collective Analyst, and evidence-grounded reporting](docs/images/architecture.svg)

The Strategist Agent plans the investigation and generates role-specific agent instructions. The Python collector executes the approved collection plan and applies minimum evidence requirements. Python also orchestrates subsequent analysis. **No AI model calls are made during discovery.** Analytical agents run as required by the approved strategy; the diagram shows the typical workflow, not simultaneous execution. See the [architecture documentation](docs/architecture.md) for details.

## Install and run

Python 3.11 or newer is required. For an existing installation, follow [the v0.6.0 upgrade guide](docs/upgrade-v0.6.0.md). Windows PowerShell, from the extracted project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

On macOS/Linux activate with `source .venv/bin/activate` instead. For a **new** installation only, copy `.env.example` to `.env` and fill `OPENAI_API_KEY`, `YOUTUBE_API_KEY` and `AIA_MODEL` with your actual values. Keep an existing `.env` rather than overwriting it. Do not commit keys or outputs.

```powershell
python -m pytest -q
python -m aia demo --output outputs/demo-v060
python -m streamlit run app.py
```

The first two commands do not call OpenAI or YouTube. The last opens the actual application. Loading a video uses YouTube; starting an investigation may use both services.

## Workflow

1. Load a YouTube video and enter **What do you want to find out?**
2. Optionally make Manual Selection and exclusions. Set **Initial target**, **Maximum accounts**, and ranking (Most likes by default).
3. Choose depth and review independent advanced resource limits. Depth changes objectives, not model or YouTube allowances.
4. Select **Plan investigation**. Under **Review**, check the Strategist Agent's methods, scope, minimum evidence requirements, expansion policy and agent instructions. Edit applicable objectives, then select **Approve and continue**. If review is disabled, the validated strategy executes automatically; the UI warns about unintended scope or mistakes.
5. Python collects the approved discussions, matches all eligible original authors and numerically qualifies candidates. It extends approved evidence-driven coverage without model calls. Once discovery ends, the Account Analyst Agent begins analysis; reserve candidates are only analyzed if needed. There is no automatic return to discovery.
6. Follow the lifecycle indicator and live progress. Review **Investigation Findings Overview** and the Collective, Coverage, Evidence, Usage and Execution trace tabs. Download JSON, HTML and the trace.

## v0.6.0 changes

- One comprehensive Strategist Agent task in normal operation, with a structured executable discovery contract and objective-specific instructions for analysis.
- No Manager model or periodic specialist assessments. Hard guard against OpenAI requests in discovery. Deterministic qualification, expansion, candidate admission and replacement. Fixed windows stay fixed; original-only plans collect no follow-up evidence.
- Investigation-scoped SQLite cache (temporary evidence store), including search and pagination responses, and indexed evidence. Cache hits do not consume a new API request. Raw cache is removed at worker termination; abandoned caches older than 24 hours are cleaned on a subsequent launch.
- Consolidated Account Analyst Agent, Fact Checking Agent when relevant, and Collective Analyst when applicable. Minimum evidence requirements are separate from semantic conclusions. Valid findings survive targeted repairs, rather than full-output retries.
- Compact evidence packets, stable shared prompt prefixes, optional explicit cache breakpoints for supported models/SDK, measured cache usage where available, and individual invocation telemetry.
- Independent, lower default model ceilings, optional configurable token cost safeguard, and complete local execution trace with request purpose, model, target, timing, reported usage, evidence IDs, response and validation events.
- Refined native Streamlit interface: approved wording, layout separation, phase-aware animation, clear findings labels and configuration impact hints. The [approved visual reference](docs/gui-prototype.html) is a fictional design prototype, not the runtime or a production dependency.

## Documentation

- [Architecture](docs/architecture.md)
- [Configuration and limits](docs/configuration.md)
- [Upgrade and local acceptance checks](docs/upgrade-v0.6.0.md)
- [Verification results and limitations](docs/verification.md)
- [Measurement and billing](docs/measurement.md)
- [Historical baseline](docs/live-baseline.md) (historical only)

No paid inference or live YouTube requests were made while preparing this release. Semantic quality, actual token savings, provider compatibility, prompt-cache hit rates and native Streamlit end-to-end behavior require local/live acceptance checks. This release does not include your original reports, billing records, database or credentials.

AIA works only with accessible returned API records; it cannot retrieve a person's complete history or establish payment, automation or identity from comments. Keep evidence and traces private, delete saved investigations when no longer needed, and review the [YouTube API developer policies](https://developers.google.com/youtube/terms/developer-policies) before public deployment. The application is not a public multi-user service yet.
