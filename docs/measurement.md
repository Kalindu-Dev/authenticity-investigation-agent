# Measurement and billing — v0.6.0

The v0.5.1 live baseline recorded 119 requests, 1,034,949 input tokens and 50,526 output tokens. The supplied December 29 usage and cost exports reconciled aggregate usage and approximately $1.546227 charged. The run reported no cached-input hits. Ten Manager decisions selected already approved sequential batches. These historical observations motivate the new architecture; they are not measured v0.6.0 results.

## Inspect a new live run

The report Usage tab separates requests, tokens, cache counts, unresolved reservations, resource constraints and phases. Discovery must show zero model requests. Numerical qualification and scan coverage are distinct from analytical success. The Coverage tab includes the considered pool and available evidence. Compare model work and outcome quality, not only call count.

`outputs/<id>/investigation.sqlite3` contains the persistent journal and saved report. `execution_trace.json` is written by the worker when a report returns. The Execution trace tab can also export the journal-derived trace. Each request has its role, assigned target, timestamps (UTC), duration, reported input/output tokens, cumulative tokens, percent of the investigation's reported tokens, cache metrics if provided, estimated cost if configured, task purpose, prepared SDK hook input, output and validation/repair events. Source IDs and actual retained evidence allow inspection. Raw hidden/encrypted reasoning is not logged. Known credential values are redacted. The trace can contain user input and comment evidence; protect it like the report. Older runs lack newer trace fields.

A request that did not return usage is not assumed free. Its reservation remains unresolved and reduces available budget. Usage details missing from the SDK are marked unknown instead of invented. Estimated costs apply configured rates; cache writes and cached inputs have separate fields. Hosted tool fees are not included. Dollar ceilings use a preflight estimate plus maximum output, not a hard provider-side guarantee. Verify actual charges and cache classes using your OpenAI usage and cost exports. Configure explicit pricing only from your provider's current applicable rates; the previous rate table is not hardcoded.

## Caching

Prompts reuse the same versioned static instructions and approved plan ahead of changing evidence. Auto mode selects explicit breakpoints on supported model families with a compatible SDK. The reusable prefix is marked for repeated account/factual tasks; one-off tasks do not request unnecessary explicit writes. The prompt is not padded for caching. Different models, changed prefixes, tool turns, expiration and provider behavior may alter reuse. The trace includes the prefix hash and SDK-reported raw usage for diagnosis. Real cache effectiveness requires a live test. See [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching) and [Agents SDK model settings](https://openai.github.io/openai-agents-python/models/).

## Offline measurement

```sh
python -m aia.benchmark
python -m aia.benchmark --scanner
python -m aia.benchmark --report path/to/report.json
```

The fictional benchmark measures retrieval against known fixture records, not authenticity detection. Existing report comparisons do not invoke inference. Do not interpret scripted model accounting as paid API usage. A fair live comparison uses the same objective, selection, model and comparable evidence and reports changes in coverage, evidence quality, elapsed time, calls, tokens and billed cost.
