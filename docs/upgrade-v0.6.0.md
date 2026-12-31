# Upgrade from v0.5.1

Use the new release in a separate directory first. Stop the previous running Streamlit process. Keep a backup of your old project, `.env` and `outputs/`. The new archive contains only source, tests, documentation and fictional fixtures. It does not overwrite your API keys or historical databases.

1. Extract `AIA-v0.6.0.zip`. Open its root directory in VS Code.
2. Copy your previous `.env` to the new root, without exposing it in version control. Optionally copy the previous `outputs/` folder if you want historical reports in the saved investigations workspace. Otherwise leave them separate. Do not copy old source code into the new release.
3. Create/activate the virtual environment and install the current dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m compileall -q src tests app.py
python -m pytest -q
python -m aia demo --output outputs/demo-v060
```

The test suite and demo require no actual API key and make no paid calls. The demo is fictional and will not be presented as a live authenticity assessment. On macOS/Linux use `source .venv/bin/activate`.

4. Launch `python -m streamlit run app.py`. Verify the new settings and idle indicator, and confirm the real GUI renders properly. The release environment could not install Streamlit or the Agents SDK, so the associated import/GUI tests must be rerun locally.
5. Before any live run, confirm your model availability and provider charges; use the review workflow. Check that the intended scope, numerical floors, maximum expansion, reserve count and independent resource limits match your objective. The first live run should be bounded and closely observed rather than assumed to reproduce a historical outcome.
6. Download the report and execution trace. Verify discovery has no model requests, account tasks run only after collection, cache hits/writes are reported if available, and findings link to actual evidence. Compare billing exports, not estimates alone. Stop if unexpected provider errors or spending appear.

The approved HTML GUI reference is included in `docs/gui-prototype.html` for visual comparison only. The runtime uses native Streamlit controls backed by actual job state, not the prototype's simulated data. Minor rendering differences are possible. Prior upgrade guides are historical documentation, not the current workflow. No automated database migration or rewrite of old investigation data is required. Old reports do not acquire telemetry that was never recorded.
