# Campaign planning agent

Run from the checkout root with Python 3.12. Install with `python -m pip install -r code/requirements.txt`.
Set OPENAI_API_KEY in your shell or copy code/.env.example to the ignored code/.env and set it there.
The client uses the OpenAI Responses endpoint. Legacy model entries in an existing .env are ignored.
Code must be alongside dataset/ in a folder called code/ when reproducing an extracted submission.

## Sample benchmark

```sh
python code/main.py --sample
python code/evaluation/main.py --sample
python -m pytest -q code/test_guardrails.py
```

Both scripts accept --workers 4 (default) and --cached-only to prevent network calls.
The latter needs an existing matching response cache. The agent reads only the selected input
CSV. Only the evaluator reads the worked plans. The sample output, trace and reports live in
code/.cache/sample/ under output.csv, traces/ and evaluation/. The sample reports are isolated
from any old scored results. A cached replay checks the same decisions and is not a new
independent model trial.

## Scored run

Generate the root output.csv with `python code/main.py --scored`. Then run
`python code/evaluation/main.py --scored`. These commands replace the corresponding generated
artifacts. Include the matching code/traces/agent_trace.jsonl, run.json, judge.json,
evaluation_usage.json and code/evaluation/{evaluation,usage_report}.md in the submission.
Exclude local .env files, old traces and reports, .cache/, bytecode, local packages, test outputs,
the dataset and development logs. Follow SUBMISSION.md for packaging and the separate transcript.

## Decisions and evidence

- Luna classifies ten questions at a time. Its task description can guide interpretation.
  It cannot alter budgets or observed metrics.
- Read-only SQL restricts deliveries, report publication and both dates of each limit before any
  model sees the case. The latest available snapshot supplies each event. A future settlement
  date can appear on an already published pending row. No later count is inferred.
- Python uses cents, compares the raw secondary fraction before rounding and keeps a shared
  ledger per scope. A measured zero is distinct from unavailable, pending and partial evidence.
  Net value and volume use observed return per dollar for divisible buys. Indivisible quotes
  use whole projected outcomes and cannot be partially funded. Capacity in units is converted
  conservatively using the observed outcome yield. A positive capacity is not a guarantee of future demand.
- Brief totals bound the request and test amounts. The numeric guardrail and remaining budget
  come from the request. Explicit alternate objectives take precedence when supported by the
  request text. Unresolved mismatches are held for review.
- Sol receives the computed rollout and relevant case packet via a case-bound function.
  Creative sign-offs may restrict the set of ads. Python reranks the allowed set and validates
  the result. Responses and function arguments use strict schemas. Local closed JSON schemas
  also validate all parsed CSV fields. Media descriptions are evidence, never spend authorization.
- Terra receives selected images and OpenCV frames at segment midpoints and regular intervals.
  Related copy is available directly from SQL. The separate video_evidence.py utility can build
  a scene manifest. Frame sampling can miss brief visuals and cannot verify spoken audio.
- Only fully assigned comparisons support findings. Arm summaries use the arm's own delivery
  IDs. Proposed test costs include both arms and recognized fees, without reducing rollout
  balance. Signed slots use capacity, delivery days and reporting lag when provided.
- The evaluator reconstructs the cutoff packet and validates the emitted CSV, allocations,
  evidence references and tests. Sol checks the recommendation in batches of four. The local
  benchmark additionally checks worked placements, every supplied metric, SQL citation coverage,
  creative targets and edit topics, completed arms and proposed economics. Free text is judged
  semantically. Model judgments can vary. There is no published official scoring formula here.

## Cost and limits

Responses are cached by instructions, schema, inputs, visual bytes and tool evidence in separate
sample and scored directories. Use a fresh cache for a cold measurement. Cached work costs zero
on replay. For a resumed run retain the earlier call records to account for development spend.
Prices in llm_client.py are standard USD per million input/output tokens from the OpenAI model
pages for [Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol),
[Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) and
[Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra).
Review these before a new run. Usage estimates exclude service discounts, taxes and cache writes.

The 37 examples are development data. Their coverage does not establish generalization to all
booking language, creative approvals or unseen test designs. Exact checks reuse the agent's
evidence calculations, so the separate comparison with worked metrics and the synthetic tests
matter. Unknown source IDs, invalid schema values and incomplete coverage block acceptance.
A passing review does not independently prove every statement in generated prose.
