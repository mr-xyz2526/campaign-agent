# Project status · 13 December 2026

The [scored evaluation](../code/evaluation/evaluation.md) records 500/500 hard checks, 466 passes (93.2%), 18 failures and 16 cases needing review. These are local results. Search the report for `FAIL` and `NEEDS_REVIEW` to inspect individual decisions. Semantic concerns include creative attribution, test designs and uncertain approvals. A model verdict cannot override a failed constraint.

The [usage report](../code/evaluation/usage_report.md) separates the last cached run from the whole scored job. The job used 1,681 recorded API calls and 6,877,394 tokens at an estimated USD 17.10 including earlier attempts. A fresh run may cost a different amount.

## Verification

- The 37 worked examples passed all five reference categories and semantic review using cached responses. The complete offline regression suite passed 151 tests with both runs present.
- The scored CSV has 500 unique request IDs, the supplied header, compact JSON arrays and LF line endings. Its traces and both reports were regenerated together. The prior deterministic baseline is obsolete.
- The allocator and verifier cover all 40 minimum thresholds, 18 shared limits, and both overlapping package requests. See [architecture](ARCHITECTURE.md) for the package arithmetic.
- Peer benchmarks require comparable delivery and measurement conditions. Language checks distinguish body copy from the audience setting. The English, Telugu and Spanish heuristics apply to this dataset and do not provide general language detection.
- Signed seven-day reconciliation takes precedence over operational exports where the request specifies it. Bounded routing audits retain pending measurements and expose the possible range separately. The locked storefront request requires viewing the artwork even when a text-only alternative is prohibited.

## Submission handoff

The scored output and archives are local artifacts excluded from Git. Follow [SUBMISSION.md](../SUBMISSION.md) and [agent_trace_instructions.md](../agent_trace_instructions.md). Refresh the development transcript after the active coding session closes. Keep the remaining semantic verdicts visible in the reports. Fix issues in the implementation and rerun the pipeline if revising the submission.
