# Campaign Agent

An evidence-grounded agent for the HackerRank Orchestrate challenge, **“Are the Campaigns Working?”** It recommends which campaign ads to fund, where to run them, how much to allocate, and what creative or experiment to consider. The project is a participant solution built on the [challenge data repository](https://github.com/interviewstreet/hackerrank-orchestrate-december26) and is maintained in [mr-xyz2526/campaign-agent](https://github.com/mr-xyz2526/campaign-agent).

The agent uses Python for data retrieval, metric calculations, budget allocation, and hard validation. Models interpret each request’s free-text question, help with creative or ambiguous recommendations, and inspect selected media. The calculations and verified evidence packet constrain the recommendation.

## Start here

1. Read the [challenge contract](problem_statement.md) for input and output requirements.
2. Read [the architecture and run guide](code/README.md) for setup, commands, model routing, and evaluator details.
3. Read the [project status and known gaps](docs/PROJECT_STATUS.md) before relying on benchmark claims or preparing a submission.
4. Follow [AGENTS.md](AGENTS.md) for repository workflow and development logging.

## Quick start

Requires Python 3.12 and an OpenAI API key for uncached model calls. Commands below use the Windows Python launcher; use `python` instead of `py -3.12` where appropriate on other systems.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r code\requirements.txt
Copy-Item code\.env.example code\.env
```

Add the API key to the ignored `code/.env` file, or set `OPENAI_API_KEY` in your shell. Never commit the key. Then run the sample agent and evaluator:

```powershell
py code\main.py --sample
py code\evaluation\main.py --sample
```

These commands can make billable model calls. Add `--cached-only` to replay only when the matching response cache already exists. See [the run guide](code/README.md) for the full 500-request commands and where generated files go.

## How a request is handled

```mermaid
flowchart TD
    A[Request row and free-text question] --> B[Luna classifies questions in batches]
    B --> C[Python retrieves case evidence bounded by as_of]
    C --> D[Python calculates metrics, eligibility, caps, and rollout]
    D --> E{Needs interpretation or media inspection?}
    E -->|No| F[Deterministic rationale and plan]
    E -->|Yes| G[Sol reviews the full case packet]
    E -->|Visual details matter| H[OpenCV samples image or video frames]
    H --> I[Terra describes visible content]
    I --> G
    F --> J[Strict schema and deterministic validation]
    G --> J
    J --> K[CSV output and trace]
    K --> L[Evaluator: hard audit, then semantic review]
```

The question field is part of the task. Luna receives each request’s `case_id` and complete question, classifies ten requests per call, and returns routing labels. When Sol is needed, it receives the request, campaign brief, all retrieved candidate evidence for that case, computed metrics, deterministic rollout, applicable comparison results, media observations, and verified citation IDs. It does not receive only the fields flagged for interpretation. See [the architecture guide](docs/ARCHITECTURE.md) for the responsibilities and boundaries of each module.

## Repository map

| Path | Purpose |
| --- | --- |
| `code/campaign_agent.py` | CLI, request batching, orchestration, output and trace writing |
| `code/evidence.py` | Read-only SQLite retrieval, `as_of` cutoffs, evidence records, metric calculations |
| `code/policy.py` | Candidate ranking, budget and cap allocation, comparison summaries, test feasibility |
| `code/planner.py` | Deterministic/model routing, prompt, full case packet, creative and test validation |
| `code/llm_client.py` | Responses API, strict JSON schemas, model IDs, cache, usage records |
| `code/vision.py` | Selected still/video frame sampling and visual model calls |
| `code/video_evidence.py` | Optional local video scene/frame manifest utility |
| `code/contract.py` | Output JSON schema and deterministic post-generation checks |
| `code/evaluation/` | Hard audit, semantic evaluator, reports |
| `code/test_guardrails.py` | Offline guardrail test suite |
| `dataset/` | Challenge requests, briefs, creatives, SQL evidence, sample output |
| `problem_statement.md`, `SUBMISSION.md` | Challenge contract and packaging instructions |
| `docs/` | Project architecture and current status |

## Dataset at a glance

The supplied synthetic dataset contains 500 scored requests, 37 worked sample requests, 30 campaign briefs, 221 ads, 1,239 case scopes, 2,155 deliveries, 4,571 outcome-report rows, 2,193 secondary-report rows, 792 ad limits, 210 A/B assignment rows, and 594 video-segment metric rows. `dataset/media/` contains 60 still images and 28 videos. The request `question` field carries case-specific instructions such as how to interpret outcomes, compare variants, handle approvals, or propose a test; it must be read alongside the structured request fields.

The root-level `output.csv` is a generated artifact and is ignored by Git. `dataset/output.csv` is the supplied blank template and remains tracked. Generated traces and local caches are also ignored; see [project status](docs/PROJECT_STATUS.md) for the current benchmark and artifact caveats.

## Current status

The project has a runnable hybrid-agent implementation, a local evaluator, sample and scored run modes, and an offline guardrail suite. The checked-in evaluation report records 500 cases as **needs review** because its semantic review was skipped; the accompanying report records zero model calls for that baseline. A separate recorded audit covers 248 non-video requests and explicitly skips 252 video-related requests. These are not a 500-case semantic pass. Also, the ignored local deterministic baseline was produced outside the tracked agent path and does not satisfy the tracked Python output validator as written. Resolve that reproducibility gap before treating the baseline as the current agent’s verified output or preparing a final submission. Details and evidence are in [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md).

## Challenge and submission references

- [Problem statement and output contract](problem_statement.md)
- [Solution setup and run guide](code/README.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Current status and known gaps](docs/PROJECT_STATUS.md)
- [Submission packaging](SUBMISSION.md)
- [Development log instructions](AGENTS.md#development-transcript)
