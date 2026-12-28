# First live v0.2 investigation — aggregate baseline

Source: user's supplied `investigation.json` / `investigation.html`. Computed from structured report, not an additional provider run. The report itself is not redistributed in this archive.

| Metric | v0.2 reported |
|---|---:|
| Manual / automatic attempted | 5 / 3 |
| Sufficient / insufficient / budget limited | 1 / 6 / 1 |
| Additional evidence comments | 1 |
| Completed individual / collective assessments | 0 / 0 |
| Logical searches / actual search requests | 24 / 13 |
| Logical video inspections / distinct attempted videos | 36 / 10 |
| Sampled comments / complete samples | 1470 / 0 |
| Collection requests | 45 |
| Model requests (discovery) | 69 (67) |
| Input / output tokens | 96921 / 3950 |
| Elapsed seconds | 283.31 |

The report's repeated query and video histories motivated shared discovery; the model request cap, not the collection count or input token total, curtailed discovery. All candidates received overlapping queries. The one successful discovery did not produce a valid assessment: the output paired insufficient evidence with high confidence. The same video produced HTTP 400 in four histories, but the raw provider error reason is absent. No claim is made that a new release resolves the underlying provider error. There is no ground truth about whether accounts were paid or automated, nor knowledge of the total relevant available comments; absence in a partial sample cannot measure recall.

For a new comparison, use the same original video and optional selections if still available, same model and similar global budgets; select the original-channel scope explicitly. Report new per-wave configuration and desired evidence separately because old candidate-specific budgets have changed meaning. Compare report summaries using `python -m aia.benchmark --report <path>`. Inspect the returned evidence and error reasons. Live discussions can change between runs, so the result is a practical comparison rather than a controlled experiment.
