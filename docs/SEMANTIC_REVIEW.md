# Review of the 34 flagged plans

The first review covered all 500 scored requests and returned 466 passes, 18 failures and 16 cases needing review. This table groups every flagged request by its main issue. Numbers refer to the suffix of each case ID.

| Main issue | Cases | Engineering response |
| --- | --- | --- |
| Conditional experiment incorrectly required, including unsettled zeros | 83, 210, 232, 260, 263, 551 | Inspect the eligible current cohort. A measured zero can trigger a test even when cost per outcome is undefined. Defer on a missing or pending count. |
| Incomplete reruns or attribution beyond the documented design | 52, 58, 107, 337, 596, 632 | Separate historical controls from proposed controls. Request an eligible-only randomized rerun when needed and distinguish association from causation. |
| Unsupported creative references or weak peer evidence | 119, 170, 190, 193, 196, 251, 415, 458, 528, 550 | Rebuild edits from the catalog, distinguish the edited ad from its inspiration and cite the specific peer detail. Treat engagement separately from qualifying results. |
| Approval, crop or playback ambiguity | 61, 246, 409, 516, 638 | Inspect the served frames or actual crop, require evidence for each cue and rerank after approval. Case 379 shared the missed playback inspection and was also regenerated. |
| Incomplete treatment or unsupported reason for exclusion | 267, 276, 465, 533, 618 | Ask for a concrete treatment, keep other cues fixed and use evidenced eligibility reasons. |
| Qualification criteria or signed count correction | 129, 161 | Include the qualifying event window and deduplication rule. Treat the signed return adjustment as a replacement count within the retained-order definition. |

The earlier reviewer comments are passed as fallible critique. The planner still receives the original question and cutoff evidence. The evaluator reruns the hard audit on every row and can reuse semantic verdicts only for matching review inputs. The scoring prompt and pass criteria are unchanged. See the [current verdicts](../code/evaluation/evaluation.md) for unresolved findings.
