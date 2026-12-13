# Campaign Agent

Campaign Agent recommends which ads and placements to fund for 30 client campaigns. Each request gets a budget split, an explanation backed by dated records, and any relevant creative edits or controlled comparisons. The challenge supplies 37 worked examples and 500 scored requests.

This is a participant solution for HackerRank Orchestrate December 2026, *Are the Campaigns Working?* See the [problem statement](problem_statement.md), [JSON guide](dataset/output_json.md), [architecture](docs/ARCHITECTURE.md), [project status](docs/PROJECT_STATUS.md) and [submission instructions](SUBMISSION.md).

## Local results

The [evaluation](code/evaluation/evaluation.md) records 500 hard passes and 500 semantic passes after [targeted revisions](docs/SEMANTIC_REVIEW.md). The reviewer reused unchanged inputs and supplied critiques for revisions. These local results are subject to model judgment and do not predict an official score.

## Reproduce a run

Use Python 3.12 with the supplied `dataset/` and `code/` side by side. If using the submission archive, extract its contents into `code/`. Run the commands from their parent directory. In Windows PowerShell use `py -3.12` to create the environment.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r code/requirements.txt
```

On macOS or Linux use `python3.12 -m venv .venv`, then `source .venv/bin/activate` and the same pip command. Set `OPENAI_API_KEY` in the shell or copy `code/.env.example` to `code/.env` and fill in the key locally.

These commands can incur API charges. Use a fresh checkout for independent measurements. Run the agent before its matching evaluator.

```sh
python code/main.py --sample
python code/evaluation/main.py --sample
python code/main.py --scored
python code/evaluation/main.py --scored --resume-usage
python -m pytest -q code/test_guardrails.py code/test_requests.py
```

The sample artifacts live in `code/.cache/sample/`. Only the evaluator reads the worked plans during a run. The scored agent writes `output.csv` at the root and records per-case evidence and run metadata in `code/traces/`. The evaluator writes `evaluation.md` and `usage_report.md` under `code/evaluation/`. An exit status of 1 after a completed review means some verdicts still need attention. The artifact tests require generated runs and skip absent runs.

## Targeted review and reproduction

After the first scored evaluation, run these commands from the project root with the same response cache and matching traces.

```sh
python code/refine.py --workers 8
python code/evaluation/main.py --scored --resume-usage
```

The refinement stage uses the previous verdict as a critique, verifies current evidence and regenerates flagged cases. It also rechecks missing playback inspections. The writer rebuilds the complete CSV from validated plans. Each evaluation audits every case, with prior semantic verdicts reusable by a hash of the review input. The scoring prompt stays fixed. A subsequent refinement pass can focus on remaining issues. See the per-case reasoning in `code/evaluation/evaluation.md`.

For a byte comparison, use a separate extraction with the supplied dataset and the same local scored response cache. Place the archived traces in `code/traces/` as supplied. Run `python code/refine.py --cached-only`. This recomputes every plan using the recorded review context and cached model responses. The archive excludes the cache per submission instructions. A fresh live execution can produce different prose or judgments.

## System architecture

```mermaid
flowchart LR
    Q[Request CSV] --> A[Python orchestrator]
    A --> L[Luna classification]
    L --> P[Planner]
    B[Briefs and eight SQLite databases] --> E[Read-only evidence queries]
    E --> C[Metrics and constraints]
    C --> P
    M[Media] --> V[OpenCV and Terra]
    V --> P
    P <-->|Case evidence tool| S[Sol]
    P --> H[Python validator]
    H --> O[CSV and traces]
    O --> R[Evaluator]
    E --> R
    R --> J[Sol semantic review]
    J --> F[Verdicts and usage report]
```

## End-to-end agent workflow

```mermaid
flowchart TD
    A[Classify the complete question] --> B[Retrieve records available by as_of]
    B --> C[Calculate outcomes and secondary rates]
    C --> D{Overlapping packages?}
    D -->|Yes| E[Compare valid combinations and projected rates]
    D -->|No| F[Rank eligible placements and apply caps]
    E --> G[Check comparisons and creative requirements]
    F --> G
    G --> H{Needs interpretation?}
    H -->|Yes| I[Inspect relevant visuals and explain using Sol]
    H -->|No| T[Render a template]
    I --> K[Recompute after any placement approval]
    K --> N[Validate budget, metrics, sources and schema]
    T --> N
    N --> O[Write LF CSV and evidence traces]
    O --> U[Rebuild evidence and review meaning]
```

## How decisions are made

- `evidence.py` filters delivery dates and report publication dates through the inclusive request cutoff. Ad limits must also be effective by that date. Missing or unsettled values remain null. Measured zeros stay numeric.
- `constraints.py` extracts minimum outcome counts and dated group limits. It checks peer context and measurement windows, identifies Telugu script and English copy in the supplied language cases, and records audience language separately. A creative approval can require a particular body language even when the audience setting differs.
- `policy.py` uses integer cents, protects the secondary limit before display rounding, and applies ad, capacity, scope and group caps. For the signed package requests it compares standalone combinations and the exclusive bundle using projected totals and any individual market ceiling. Unsupported spend remains available.
- Completed A/B findings use each arm’s own deliveries. Multiple changes support a comparison of whole variants. The cost of a proposed test includes both arms and recognized fees. Delivery time and reporting lag affect readiness. Future tests leave today’s rollout balance unchanged.
- `planner.py` sends the case evidence to Sol when interpretation is needed. OpenCV samples frames at regular intervals and segment midpoints. Terra can miss brief scenes and cannot verify audio. `contract.py` checks closed schemas, source IDs and reconstructed values.
- The evaluator rebuilds the evidence, cross-checks the CSV and trace, then asks Sol to assess meaning in batches of four. A hard failure takes precedence. Sample comparisons and model verdicts are local checks, with no official score implied.

## Reproducibility and costs

Live responses can vary. Both entry points support `--workers` and `--cached-only`. A replay requires matching cached inputs, schemas, media and evidence. Each uncached Sol planning exchange uses a tool request and a response request. Reconciliation can add calls. The usage report applies the price constants in `llm_client.py`. The scored `--resume-usage` flag counts all recorded API responses in the scored cache journal, including earlier stages of the same job. Use a separate fresh cache for each new job. Keep credentials, caches and local environments out of archives.
