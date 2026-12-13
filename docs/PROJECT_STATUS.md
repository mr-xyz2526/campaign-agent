# Project status and handoff notes

This is a snapshot of the checked-out repository, not a claim of official HackerRank score or final-submission readiness. The [challenge contract](../problem_statement.md) controls the required submission format.

## What is present

- Python hybrid agent, OpenAI Responses API client, local response cache, visual inspection path, deterministic allocation/validation, evaluator, and offline guardrail suite.
- Synthetic input pack: 500 scored requests and 37 sample requests with worked plans; 30 campaign briefs; 221 ads; 1,239 case scopes; 2,155 delivery rows; 4,571 outcome rows; 2,193 secondary-metric rows; 792 ad limits; 210 A/B assignment rows; and 594 video-segment rows.
- 88 creative files: 60 still images and 28 videos.
- A tracked `code/evaluation/evaluation.md` report with 500 case entries. Its recorded summary is 0 pass, 500 needs review, 0 fail. The report says deterministic checks passed and semantic review was skipped. It is not a 500-case semantic pass.
- A tracked `code/evaluation/usage_report.md` that reports zero model calls and zero tokens for the baseline represented there.

## Reproducibility gap to resolve

The workspace has an ignored root `output.csv`, ignored `output_nonvideo_cases.csv`, and ignored contents under `code/traces/`. They are not present in the GitHub repository. The local trace uses a `deterministic` route label and a different trace/output payload from the one written by the tracked `code/campaign_agent.py`, whose routes are `rules` and `sol` and whose trace stores the validated evidence packet and per-case usage. The local CSV also includes metric object fields that the tracked closed schemas in `code/contract.py` do not allow (for example, extra delivery and supporting-metric objects inside `decision_metrics_json`). Therefore the visible local deterministic baseline is not reproducible or verifiable by the tracked evaluator as currently written.

A local ignored `code/evaluation/nonvideo_test_report.md` says that 248 of 248 non-video requests passed a deterministic audit, while 252 video-related cases were skipped and semantic review was not run. That is useful investigation evidence, but the file and the tested output are not tracked and the result should not be presented as a completed full-dataset evaluation.

Before preparing the final submission, generate output and traces with the tracked entry point, run the tracked evaluator against those exact files, check the resulting hard and semantic verdicts, and regenerate the reports from that run. Preserve a clean cache or retain its call records so API usage and cost describe the actual run. Follow [code/README.md](../code/README.md) and [SUBMISSION.md](../SUBMISSION.md).

## Runtime behavior to know

- `python code/main.py --sample` and `--scored` both need live OpenAI access unless run with `--cached-only` and a matching response cache. Luna classification is currently called once per ten-request batch, including cases later routed deterministically.
- Sol is conditional for case interpretation. Terra is called only when the question and classification require relevant visual inspection. The evaluator can make additional Sol calls for semantic reviews.
- The local no-video audit did not use the current full media path for the skipped cases. A passing deterministic audit does not establish that video observations, creative recommendations, or natural-language answers are correct.
- The baseline reports under `code/evaluation/` are checked in, but their recorded run metadata and output/trace are not. Treat them as historical snapshot reports until regenerated from the tracked code.
- Root `output.csv`, `output_nonvideo_cases.csv`, `log.txt`, `code/traces/`, model caches, and temporary case lists/reports are ignored by Git. The blank HackerRank template is `dataset/output.csv`.
- The per-turn development log belongs in `log.txt`; it is intentionally excluded from normal project commits and is packaged separately according to `AGENTS.md` and `SUBMISSION.md`.

## Open work

1. Reconcile the deterministic baseline generator/schema with the checked-in agent and evaluator so one tracked command produces a trace and CSV the tracked hard audit accepts.
2. Regenerate the 37-case sample evaluation with the current agent and inspect every failure; then run all 500 cases only after the sample behavior is understood.
3. Complete semantic and multimodal evaluation for all scored cases, including requests referencing videos and images.
4. Generate final token/cost and evaluation reports from the exact run used for the submission output.
5. Build and inspect the submission archive, keeping dataset inputs, API credentials, caches, development logs, and unrelated local artifacts out of `code.zip`.

No score or cost estimate in this file substitutes for a fresh run. Model prices and API availability can change; consult the model provider before estimating a new run.
