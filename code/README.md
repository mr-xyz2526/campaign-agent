# Campaign planning agent

This is the implementation README packaged with the solution. Run commands from the repository root, where `code/` and `dataset/` are siblings. The challenge contract is in [`../problem_statement.md`](../problem_statement.md); the design is explained in [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md). Current evaluation limitations are listed in [`../docs/PROJECT_STATUS.md`](../docs/PROJECT_STATUS.md).

## Requirements and configuration

- Python 3.12
- `OPENAI_API_KEY` for live model calls
- Packages in `code/requirements.txt`

Windows PowerShell setup:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r code\requirements.txt
Copy-Item code\.env.example code\.env
```

Set `OPENAI_API_KEY` in the ignored `code/.env` file, or in the shell environment. Do not add a key to a tracked file, trace, report, or archive. On macOS/Linux, replace `py -3.12` with `python3.12` and use the platform’s virtual-environment activation command.

The API client calls OpenAI’s Responses endpoint. Model IDs are defined in `llm_client.py`: Luna for request-question classification, Sol for conditional case interpretation and semantic review, and Terra for selected visual inputs. Legacy model names in `.env` are ignored.

## Run the 37-case sample

```powershell
py code\main.py --sample
py code\evaluation\main.py --sample
```

The agent writes `code/.cache/sample/output.csv`, its trace under `code/.cache/sample/traces/`, and sample reports under `code/.cache/sample/evaluation/`. The sample evaluator compares against the worked plans in `dataset/sample_output.csv`; the agent itself reads only the selected request CSV and does not read worked answers.

The agent and evaluator may make API calls and incur charges. Luna classification runs on every batch of ten questions. Conditional Sol decisions, Terra visual inspections, and Sol semantic evaluation calls add to usage. Cached responses avoid a new paid call but are not an independent model trial. `--cached-only` prevents network calls and fails if an exact matching cache entry is unavailable.

The offline guardrail suite can be run with:

```powershell
py -m pytest -q code/test_guardrails.py
```

## Run all 500 scored requests

```powershell
py code\main.py --scored
py code\evaluation\main.py --scored
```

The agent writes `output.csv` at the repository root, one trace per request to `code/traces/agent_trace.jsonl`, and run metadata beside the trace. The evaluator validates the exact CSV and trace, writes `code/evaluation/evaluation.md` and `code/evaluation/usage_report.md`, and records review/usage artifacts in `code/traces/`. These generated paths are ignored by Git. The scored output is not the blank `dataset/output.csv` template.

To use fewer worker threads, add `--workers 2` (default: 4). To run without network access, add `--cached-only` to each command and ensure the cache matches the code, prompts, schemas, inputs, and evidence. A fresh cache is required for a new paid-cost measurement.

## Data and decision policy

- Request questions are not discarded. Luna reads the complete free-text question in batches of ten and labels possible visual work, experiment design, and special booking conditions.
- SQL retrieval is read-only and case-scoped. It filters delivery dates and report publication dates by `as_of`; ad-limit rows must also be effective on or before that date. A report published by the cutoff may still explicitly be pending settlement.
- Python calculates primary and secondary metrics, ranks placements, and allocates integer cents. Confirmed eligibility, secondary-limit compliance, budget balance, scope/ad caps, fulfillment capacity, and evidence references are checked independently of model prose.
- When interpretation is needed, Sol sees the complete evidence packet for that case: brief, request, retrieved candidate data, calculations, current rollout, comparisons, selected media observations, and citation IDs. It is not given only the flagged fields.
- When actual visual details can affect the answer, OpenCV extracts selected stills or video frames and Terra describes only visible content. The agent does not inspect audio; frame sampling may miss short-lived visual details.
- Completed A/B summaries use each arm’s assigned delivery IDs. New test costs and timing are checked separately from rollout allocations when the request supplies test conditions.
- The evaluator first checks schema, request/trace coverage, cutoffs, arithmetic, evidence, caps, citations and test feasibility. Sol then reviews semantic quality in batches of four. A semantic `pass` cannot override a hard-check failure.

See [ARCHITECTURE.md](../docs/ARCHITECTURE.md) for module ownership, equations, and model call boundaries.

## Reproducibility and limitations

Exact output can vary with live model responses, model availability, prompt/schema/code changes, and cache contents. Retain call records when resuming a run so development spend is not omitted from usage totals. The usage report uses the standard input/output token prices in `llm_client.py`; it excludes discounts, taxes and cache writes.

The sample contains 37 worked requests; it is not proof of performance on all 500 cases. Current checked-in reports are a recorded deterministic baseline with semantic review skipped, and local generated output/trace artifacts are ignored. They do not currently establish that the tracked agent has passed the complete evaluation. See [`../docs/PROJECT_STATUS.md`](../docs/PROJECT_STATUS.md) before preparing a submission.

## Packaging

Follow [`../SUBMISSION.md`](../SUBMISSION.md). Package the contents of `code/` so these paths exist in the archive:

```text
main.py
campaign_agent.py
requirements.txt
README.md
evaluation/evaluation.md
evaluation/usage_report.md
traces/agent_trace.jsonl
traces/run.json
traces/judge.json
traces/evaluation_usage.json
```

Keep `.env`, API keys, caches, bytecode, the dataset, generated root outputs, and development logs out of `code.zip`. Generate and inspect a fresh archive from the exact run being submitted.
