# Campaign budget agent

This solution builds one plan per row in `dataset/marketing_requests.csv`.

## Design

- Python's standard library reads the request CSV, campaign briefs, creative catalog, and SQLite reports.
- Code performs joins, applies the `as_of` cutoff, computes the primary and secondary metrics, enforces eligibility and caps, and checks allocations.
- A deterministic router sends requests to the LLM when the free-text question includes creative review, a test or comparison, custom booking/projection rules, pending evidence called out by the client, a metric tie, or an unresolved objective/value.
- An LLM-routed case receives the complete relevant case packet: the verbatim request, brief, all candidate ad/scope pairs, metrics, caps, reporting statuses, completed comparisons, and relevant creative. It returns a strict JSON plan; code validates the plan before using it.
- Routine cases use the deterministic policy and a factual rationale template. A model response that violates an eligibility, secondary-metric, cap, or budget check is rejected in favor of the deterministic fallback.
- Creative observations are cached by media path in `code/.cache/asset_observations.json`. Hosted video files are uploaded only while processing a run and are deleted at the end.
- Per-case retrieval, routing, and decisions are recorded in `code/traces/agent_trace.jsonl` for the evaluator.

The model is not asked to calculate metric values. Supported primary objectives are `cost_per_outcome` (minimize), `max_confirmed_outcomes` (maximize), and `net_value` (maximize when a value is supplied). Secondary checks honor the request's operator (`<=` or `>=`). Pending or incomplete evidence is never treated as confirmed.

## Configure the model

Set these environment variables before a full run, either in your shell or in a local `code/.env` file. The agent reads that file automatically. Start from `code/.env.example`; `.env` is ignored by Git.

```text
OPENAI_API_KEY=your-key-here
OPENAI_MODEL=gpt-6.2-sol
OPENAI_VIDEO_MODEL=gpt-6.3-astra
```

GPT-6.2 Sol is the default for text and image cases. Requests that attach a video use GPT-6.3 Astra because Sol does not currently support video input. This preserves video analysis for the cases that need it while using Sol for the rest. You can override either model with the environment variables above. The default endpoint is OpenAI's Responses API at `https://api.openai.com/v1`. See the [GPT-6.2 Sol model page](https://developers.openai.com/api/docs/models/gpt-6.2-sol), [video understanding guide](https://developers.openai.com/api/docs/guides/tools-video-understanding), and [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses).

Optional settings:

```text
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_TIMEOUT_SECONDS=180
OPENAI_MAX_OUTPUT_TOKENS=5000
# OPENAI_GPT_6_2_SOL_INPUT_USD_PER_MILLION=
# OPENAI_GPT_6_2_SOL_OUTPUT_USD_PER_MILLION=
# OPENAI_GPT_6_3_ASTRA_INPUT_USD_PER_MILLION=
# OPENAI_GPT_6_3_ASTRA_OUTPUT_USD_PER_MILLION=
```

Set per-model token prices to get a cost estimate in `evaluation/usage_report.md`. Keep your real API key in the ignored `.env` file or your shell environment; never commit or share it in chat.

## Run

From the repository root:

```bash
python code/main.py
```

Useful development options:

```bash
python code/main.py --limit 5
python code/main.py --case-id case_01 --case-id case_08
python code/main.py --no-llm
python code/main.py --force-llm
```

The default output is the root `output.csv`. The required columns and JSON-array fields follow `problem_statement.md` and `dataset/output_json.md`.

## Evaluate

After generating the full `output.csv` and traces:

```bash
python code/evaluation/main.py
```

The evaluator runs exact checks for row coverage, JSON shape, evidence references, budget reconciliation, eligibility, and caps, then asks the LLM to judge evidence use, reasoning, creative claims, and decision quality in batches. Use `--skip-llm` for only the deterministic checks. It writes one verdict per case to `code/evaluation/evaluation.md` and updates the usage report.

## Reproducibility and limitations

- Data is filtered at each case's `as_of` date. Candidate performance only uses the matching success event and secondary metric.
- The deterministic fallback uses observed confirmed results, hard limits, and caps. It does not claim a marginal-return curve for spend above observed history.
- LLM output can vary by model and prompt. The response schema, per-case trace, and deterministic validator make that variation inspectable.
- Estimated model cost is only produced when both token price settings are supplied.
