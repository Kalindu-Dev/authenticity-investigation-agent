# Authenticity Investigation Agent — v0.6.0

AIA is a **Multi-Agent investigation tool** to analyze YouTube comments and find potential bot accounts that could be used to manipulate the public or for financial gains. After the user submits a video URL and what to investigate in simple natural language, the Strategist Agent analyzes everything and creates a comprehensive plan for the whole investigation.  It gives structured output for the python based evidence collection and also natural language prompts for the other 3 Agents: Account Analyst, Fact Checker, Collective Analyst. They analyze the collected evidence for each account and determine whether there's signifcant evidence of harmful or misleading activities such as spreading misinformation, public opinion manipulation, trolling, and coordinated product marketing. 

## Architecture at a glance

![AIA architecture: Strategist Agent, Python collector, Account Analyst Agent, Fact Checking Agent, Collective Analyst, and evidence-grounded reporting](docs/images/architecture.svg)

The Strategist Agent plans the investigation and generates role-specific agent instructions. The Python collector executes the approved collection plan and applies minimum evidence requirements for each account. Python also orchestrates subsequent analysis. **No AI model calls are made during discovery.** Analytical agents run as required by the approved strategy; the diagram shows the typical workflow, not simultaneous execution. See the [architecture documentation](docs/architecture.md) for details.

## Install and run

Python 3.11 or newer is required. 

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Copy `.env.example` to `.env` and fill `OPENAI_API_KEY`, `YOUTUBE_API_KEY` and `AIA_MODEL` with your actual values. 

```powershell
python -m pytest -q
python -m aia demo --output outputs/demo-v060
python -m streamlit run app.py
```


## Workflow

1. Load a YouTube video and enter **What do you want to find out?**
2. Optionally make Manual Selection and exclusions. Set **Initial target**, **Maximum accounts**, and ranking.
3. Choose depth and review independent advanced resource limits.
4. Select **Plan investigation**. Under **Review**, check the Strategist Agent's methods, scope, minimum evidence requirements, expansion policy and agent instructions. Edit applicable objectives, then select **Approve and continue**. If review is disabled, the validated strategy executes automatically.
5. Python collects the past video comments, matches all selected accounts and numerically qualifies them. It extends approved evidence-driven coverage without model calls. Once discovery ends, the Account Analyst Agent begins analysis.
6. Follow the lifecycle indicator and live progress. Review **Investigation Findings Overview** and the Collective, Coverage, Evidence, Usage and Execution trace tabs. Download JSON, HTML and the trace.

## v0.6.0 changes

- One comprehensive Strategist Agent task in normal operation, with a structured executable discovery contract and objective-specific instructions for analysis.
- No Manager model or periodic specialist assessments. Hard guard against OpenAI requests in discovery. Deterministic qualification, expansion, candidate admission and replacement. Fixed windows stay fixed; original-only plans collect no follow-up evidence.
- Investigation-scoped SQLite cache (temporary data store), including search and pagination responses, and indexed comments. Cache hits do not consume a new API request. Raw cache is removed at worker termination; abandoned caches older than 24 hours are cleaned on a subsequent launch.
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


AIA works only with accessible returned API records; it cannot retrieve a person's complete history or establish payment, automation or identity from comments. Keep evidence and traces private, delete saved investigations when no longer needed, and review the [YouTube API developer policies](https://developers.google.com/youtube/terms/developer-policies) before public deployment.