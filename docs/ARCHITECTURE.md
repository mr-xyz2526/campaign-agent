# Architecture and decision boundaries

This document describes the implementation in `code/`. The challenge’s authoritative input and output requirements remain in [problem_statement.md](../problem_statement.md).

## Request lifecycle

1. **Classify the question.** `campaign_agent.run()` reads only the selected request CSV and asks Luna to classify requests in batches of ten. The request’s full `question` is included with its case ID. Luna labels whether visual evidence, an experiment, or special booking interpretation may be needed and extracts a short task description. It does not calculate metrics or allocate budget.
2. **Retrieve cutoff evidence.** `evidence.lookup()` opens the supplied SQLite files read-only. It selects campaign ads and case scopes, and includes peer ads when the question signals a peer/competitor comparison. Deliveries are bounded by `delivery_date <= as_of`; outcome, secondary, video-segment and A/B records are bounded by `reported_on <= as_of`. Ad limits must be both published and effective by the cutoff. Only records joined to the selected case’s delivery IDs enter its evidence packet.
3. **Calculate metrics.** The Python evidence layer uses the latest published snapshot for each report dimension. It tracks missing, pending, partial-window, confirmed and unavailable evidence separately. The secondary threshold is evaluated from its raw numerator and denominator, before the displayed percentage is rounded. A missing denominator or pending settlement does not become a measured zero.
4. **Build the deterministic rollout.** `policy.py` filters to eligible campaign placements with confirmed primary evidence and a confirmed secondary result that meets the requested limit. It ranks placements by the requested primary objective, then allocates integer cents subject to the remaining request budget, scope spend caps, ad spend caps, fulfillment capacity, and any complete-block constraint. A/B test money is calculated separately and does not reduce the rollout balance. Unsupported budget remains unallocated.
5. **Choose interpretation and media work.** `planner.py` routes straightforward cases to a rules-based rationale. Ambiguous questions, explicit experiments, relevant completed comparisons, booking conditions, visual requests, and question cues can route to Sol. `vision.py` uses OpenCV to sample relevant still images or video frames; only then does Terra describe visible details. Audio and unseen frames are not inferred.
6. **Constrain model output.** For a Sol decision, the model receives the complete retrieved case packet: brief, request, all candidate metrics and constraints, computed rollout, comparison evidence, selected visual observations, and the citation IDs. The tool call is case-bound and uses a strict JSON schema. Python validates returned IDs, proposed test fields, creative evidence and the final output. The model can explain or propose; the verified allocation and metrics are recalculated and checked by Python.
7. **Write and review.** `contract.py` checks strict JSON shapes, budget reconciliation, eligibility, caps, evidence references, test feasibility, and metric equality against the cutoff records. The CSV and one trace per request are written only after the plans are checked. The evaluator reconstructs the evidence packet and hard-audits output and trace consistency. For semantic quality it asks Sol to review cases in batches of four; semantic review requires live API access or matching cached responses.

## Model call map

| Model | Called by | Input | Role |
| --- | --- | --- | --- |
| `gpt-6-luna` | `llm_client.py` via `campaign_agent.py` | Ten case IDs and their full free-text questions | Intent/routing labels and a short task summary |
| `gpt-6.2-sol` | `planner.py` | Full per-case evidence packet and request question | Interpret ambiguous instructions, explain the verified rollout, suggest creative changes or tests |
| `gpt-6.1-terra` | `vision.py` | Selected still-image or sampled video frames | Describe visible creative content only |
| `gpt-6.2-sol` | `code/evaluation/review.py` | Four audited cases at a time with their evidence and decisions | Semantic evaluation after hard checks |

The Luna classification call currently runs for every batch. The decision call is conditional, but the implementation still sends the full retrieved case packet when it calls Sol. Do not describe this architecture as calling a model only with flagged fields.

Responses are cached by the request payload, schema, visual bytes and evidence packet. Sample and scored caches are separate. A cache hit avoids a new API call but is a replay of prior model output, not an independent trial. The evaluator uses the scored/sample cache namespace corresponding to the run.

## Source map

- `campaign_agent.py`: CLI modes, input validation, model routing batch, worker pool, CSV and trace output.
- `evidence.py`: read-only SQL, cutoff enforcement, campaign brief parsing, statuses and derived metrics.
- `policy.py`: ranking, cent-level allocation, deterministic verifier, completed comparisons and test economics.
- `planner.py`: decision routing, Sol schema/prompt, evidence packet, media selection, and final narrative checks.
- `vision.py`: media gating, OpenCV sampling, Terra requests.
- `llm_client.py`: API transport, model names, cache keys, usage accounting, and strict function/JSON schemas.
- `contract.py`: closed output schema and final cross-field checks.
- `evaluation/main.py`, `evaluation/review.py`: deterministic audit, sample reference comparison, semantic review, usage/evaluation reports.
- `video_evidence.py`: optional local scene detection and frame manifest generation; it does not allocate budget or make campaign recommendations.
- `test_guardrails.py`: offline fixtures for cutoffs, missing/pending evidence, caps, comparisons, model schemas and creative routing.

## Key calculations

- **Cost per outcome:** observed spend divided by confirmed qualifying outcomes when the objective is cost per outcome.
- **Max confirmed outcomes:** confirmed qualifying outcome count.
- **Net value:** `(signed unit value - incentive cost) * confirmed outcomes - observed spend`, using terms supported by the request, ad limit or campaign data.
- **Secondary limit:** compare `numerator / denominator` with the requested `<=` or `>=` percentage limit using integer cross-multiplication. The displayed percentage is rounded only after pass/fail is determined.
- **Allocation rank:** outcomes per observed dollar for cost/volume objectives; net value per observed dollar for net-value objectives. Whole-block questions require full supported blocks. Each placement is then limited by budget, scope cap, ad cap and conservative capacity derived from observed outcome yield.
- **A/B comparison:** summarize each arm from that arm’s assigned delivery IDs. Conflicted, incomplete or partial-window evidence is not represented as a settled comparison.
- **Experiment feasibility:** include both arm prices and recognized setup fees; check available testing allowance, remaining budget and timing where the question supplies the information.

See `policy.py` and `evidence.py` for the exact implementation. These calculations are optimization and allocation rules for this challenge dataset, not a general-purpose causal-inference engine.

## Conditions supplied in request text

The evidence layer attaches parsed rules from `constraints.py` before ranking. All 40 minimum-count requests block candidates below the stated count. For the 18 shared limits, the group ledger applies across scope IDs and uses the most recent terms available at the cutoff. A volume cap uses observed outcome yield. The validator recomputes the group total from the funded rows.

The package solver enumerates the fixed standalones, their combination and the mutually exclusive two-market bundle. It uses projected uninstall counts over projected installs, with an additional market check when requested. In case 293 the two standalone buys produce 20 orders at 4/40 uninstalls. In case 442 the Seattle standalone exceeds the local ceiling, leaving the 17-order bundle at 2/30 as the best feasible choice.

A peer needs matching placement, market, audience, outcome definition and window for a quantitative benchmark. An unmatched peer can still supply a creative idea. Body language and audience settings are logged separately. A signed body-copy requirement selects the appropriate script even when the placement uses a different audience language. The language heuristic is specific to the English and Telugu copy in this release.
