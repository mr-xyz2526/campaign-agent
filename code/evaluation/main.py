"""Per-case deterministic checks plus batched LLM semantic review."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from campaign_agent import (  # noqa: E402
    OUTPUT_COLUMNS,
    Dataset,
    finite_number,
    json_dumps,
    money,
    parse_date,
)
from llm_client import ResponsesClient  # noqa: E402


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def parse_array(raw: str, field: str, issues: list[str]) -> list[dict[str, Any]]:
    try:
        value = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        issues.append(f"{field}: invalid JSON ({exc.msg})")
        return []
    if not isinstance(value, list):
        issues.append(f"{field}: expected JSON array")
        return []
    if any(not isinstance(item, dict) for item in value):
        issues.append(f"{field}: every array item must be an object")
        return []
    return value


def trace_index(path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return result
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("case_id"):
                result[str(row["case_id"])] = row
    return result


def audit_case(
    request: dict[str, str],
    output: dict[str, str] | None,
    dataset: Dataset,
) -> dict[str, Any]:
    case_id = request["case_id"]
    issues: list[str] = []
    notes: list[str] = []
    if output is None:
        return {"case_id": case_id, "status": "fail", "issues": ["missing output row"], "notes": []}

    allocations = parse_array(output.get("allocations_json", ""), "allocations_json", issues)
    metrics = parse_array(output.get("decision_metrics_json", ""), "decision_metrics_json", issues)
    creative = parse_array(output.get("creative_recommendations_json", ""), "creative_recommendations_json", issues)
    comparisons = parse_array(output.get("comparisons_json", ""), "comparisons_json", issues)
    refs = parse_array(output.get("evidence_refs_json", ""), "evidence_refs_json", issues)

    context = dataset.request_context(request)
    candidates = context["candidates_by_key"]
    expected_sources = context["source_ids"]
    by_candidate = {(c["ad_id"], c["scope_id"]): c for c in context["packet"]["candidates"]}

    budget = money(request.get("budget_usd"))
    allocated_total = Decimal("0.00")
    for allocation in allocations:
        ad_id = str(allocation.get("ad_variant_id", ""))
        scope_id = str((allocation.get("scope") or {}).get("scope_id", ""))
        pair = (ad_id, scope_id)
        amount = money(allocation.get("allocation_usd"))
        allocated_total += amount
        candidate = by_candidate.get(pair)
        if candidate is None:
            issues.append(f"allocation references unknown ad/scope: {ad_id}/{scope_id}")
            continue
        if not candidate["scope_eligible"]:
            issues.append(f"allocation uses ineligible scope: {scope_id}")
        if candidate["secondary"].get("meets_limit") is not True:
            issues.append(f"allocation lacks a confirmed secondary-metric pass: {ad_id}/{scope_id}")
        if candidate["primary"].get("status") != "confirmed" or candidate["primary"].get("value") is None:
            issues.append(f"allocation lacks a confirmed primary metric: {ad_id}/{scope_id}")
        cap = candidate.get("allocation_cap_usd")
        if cap is not None and amount > money(cap):
            issues.append(f"allocation exceeds cap for {ad_id}/{scope_id}")
    unallocated = money(output.get("unallocated_budget_usd"))
    if allocated_total + unallocated != budget:
        issues.append(f"budget does not reconcile: allocated {allocated_total} + unallocated {unallocated} != {budget}")

    if list(output.keys())[:len(OUTPUT_COLUMNS)] != OUTPUT_COLUMNS:
        issues.append("output columns are missing or not in the required order")
    if output.get("case_id") != case_id:
        issues.append("output case_id does not match request")
    if not output.get("rationale", "").strip():
        issues.append("rationale is empty")

    valid_ids = {str(c["ad_id"]) for c in context["packet"]["candidates"]}
    for item in metrics:
        ad_id = str(item.get("ad_variant_id", ""))
        scope_id = str((item.get("scope") or {}).get("scope_id", ""))
        candidate = by_candidate.get((ad_id, scope_id))
        if candidate is None:
            issues.append(f"metric refers to unknown candidate: {ad_id}/{scope_id}")
            continue
        expected_primary = candidate["primary"]
        actual_primary = item.get("primary", {})
        if actual_primary.get("name") != expected_primary.get("name"):
            issues.append(f"primary metric name mismatch: {ad_id}/{scope_id}")
        if actual_primary.get("status") != expected_primary.get("status"):
            issues.append(f"primary status mismatch: {ad_id}/{scope_id}")
        expected_value = finite_number(expected_primary.get("value"))
        actual_value = finite_number(actual_primary.get("value"))
        if expected_value is None:
            if actual_value is not None:
                issues.append(f"primary value should be unavailable: {ad_id}/{scope_id}")
        elif actual_value is None or abs(expected_value - actual_value) > 0.011:
            issues.append(f"primary value mismatch: {ad_id}/{scope_id}")
        expected_secondary = candidate["secondary"]
        actual_secondary = item.get("secondary", {})
        if actual_secondary.get("name") != expected_secondary.get("name"):
            issues.append(f"secondary metric name mismatch: {ad_id}/{scope_id}")
        if actual_secondary.get("operator") != expected_secondary.get("operator"):
            issues.append(f"secondary operator mismatch: {ad_id}/{scope_id}")
        if actual_secondary.get("meets_limit") != expected_secondary.get("meets_limit"):
            issues.append(f"secondary limit status mismatch: {ad_id}/{scope_id}")
        if ad_id not in valid_ids:
            issues.append(f"unknown creative ID in metrics: {ad_id}")

    for ref in refs:
        source_id = str(ref.get("source_id", ""))
        if source_id not in expected_sources:
            issues.append(f"evidence reference is not in the retrieved case packet: {source_id}")
    for item in creative:
        ad_id = item.get("ad_variant_id")
        if ad_id and str(ad_id) not in valid_ids:
            issues.append(f"creative recommendation references unknown ad: {ad_id}")
        source_id = item.get("source_id")
        if source_id and str(source_id) not in expected_sources:
            issues.append(f"creative recommendation references unknown source: {source_id}")
    for item in comparisons:
        comparison_id = item.get("comparison_id")
        if item.get("status") == "analyzed" and comparison_id and str(comparison_id) not in expected_sources:
            issues.append(f"comparison references unavailable comparison: {comparison_id}")
        if item.get("status") == "proposed" and (not item.get("varied") or not item.get("held_fixed") or not item.get("decision_rule")):
            issues.append("proposed comparison lacks varied/held-fixed factors or a decision rule")

    status = "fail" if issues else "pass"
    return {"case_id": case_id, "status": status, "issues": issues, "notes": notes}


def llm_review(
    audits: list[dict[str, Any]],
    requests: dict[str, dict[str, str]],
    outputs: dict[str, dict[str, str]],
    traces: dict[str, dict[str, Any]],
    client: ResponsesClient,
    batch_size: int,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    judgments: dict[str, dict[str, Any]] = {}
    usage: list[dict[str, Any]] = []
    for start in range(0, len(audits), batch_size):
        batch = audits[start:start + batch_size]
        payload_cases = []
        for audit in batch:
            case_id = audit["case_id"]
            trace = traces.get(case_id, {})
            payload_cases.append({
                "case_id": case_id,
                "question": requests[case_id].get("question", ""),
                "structured_request": {k: requests[case_id].get(k) for k in (
                    "campaign_id", "as_of", "decision_deadline", "budget_usd", "objective", "success_event",
                    "outcome_value_usd", "incentive_cost_usd", "secondary_metric", "secondary_operator", "secondary_limit_pct",
                )},
                "agent_trace": {
                    "route": trace.get("route"),
                    "route_reasons": trace.get("route_reasons"),
                    "candidate_summary": trace.get("candidate_summary"),
                    "completed_comparisons": trace.get("completed_comparisons"),
                    "plan": trace.get("plan"),
                },
                "output": outputs.get(case_id),
                "deterministic_audit": audit,
            })
        response, meta = client.evaluate_batch(payload_cases)
        usage.append(meta)
        for result in response.get("results", []):
            if result.get("case_id"):
                judgments[str(result["case_id"])] = result
    return judgments, usage


def write_reports(
    repo_root: Path,
    audits: list[dict[str, Any]],
    judgments: dict[str, dict[str, Any]],
    agent_traces: dict[str, dict[str, Any]],
    eval_usage: list[dict[str, Any]],
    skip_llm: bool,
) -> None:
    eval_dir = repo_root / "code" / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# Evaluation results", "", f"Scored cases reviewed: {len(audits)}", ""]
    totals = Counter()
    for audit in audits:
        case_id = audit["case_id"]
        judgement = judgments.get(case_id)
        if audit["status"] == "fail":
            verdict = "FAIL"
        elif judgement:
            verdict = judgement.get("verdict", "needs_review").replace("_", " ").upper()
        elif skip_llm:
            verdict = "NEEDS REVIEW"
        else:
            verdict = "NEEDS REVIEW"
        totals[verdict] += 1
        trace = agent_traces.get(case_id, {})
        lines.append(f"## {case_id}: {verdict}")
        lines.append("")
        lines.append(f"- Route: `{trace.get('route', 'missing trace')}`")
        lines.append(f"- Deterministic checks: `{audit['status']}`")
        for issue in audit.get("issues", []):
            lines.append(f"- Check failure: {issue}")
        if judgement:
            for key in ("evidence", "reasoning", "decision", "summary"):
                if judgement.get(key):
                    lines.append(f"- LLM {key}: {judgement[key]}")
        elif skip_llm:
            lines.append("- LLM semantic review skipped by request.")
        elif not agent_traces:
            lines.append("- LLM semantic review unavailable because the agent trace file is missing.")
        lines.append("")
    lines.extend([
        "## Summary", "",
        f"- Pass: {totals['PASS']}",
        f"- Needs review: {totals['NEEDS REVIEW']}",
        f"- Fail: {totals['FAIL']}",
        "",
        "A deterministic hard-check failure takes precedence over an LLM pass. LLM verdicts review semantic evidence and reasoning; they do not replace arithmetic or constraint checks.",
    ])
    (eval_dir / "evaluation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    decision_usage = [t.get("llm_usage") for t in agent_traces.values() if t.get("llm_usage")]
    total_input = sum(int(x.get("input_tokens", 0)) for x in decision_usage + eval_usage)
    total_output = sum(int(x.get("output_tokens", 0)) for x in decision_usage + eval_usage)
    total_tokens = sum(int(x.get("total_tokens", 0)) for x in decision_usage + eval_usage)
    model_counts = Counter(str(x.get("model", "unknown")) for x in decision_usage + eval_usage)
    model_tokens: dict[str, dict[str, int]] = {}
    for usage in decision_usage + eval_usage:
        model = str(usage.get("model", "unknown"))
        totals = model_tokens.setdefault(model, {"input": 0, "output": 0})
        totals["input"] += int(usage.get("input_tokens", 0))
        totals["output"] += int(usage.get("output_tokens", 0))
    estimated_cost = 0.0
    missing_price_models: list[str] = []
    for model, tokens in model_tokens.items():
        suffix = "".join(char if char.isalnum() else "_" for char in model.upper()).strip("_")
        input_rate = finite_number(os.environ.get(f"OPENAI_{suffix}_INPUT_USD_PER_MILLION"))
        output_rate = finite_number(os.environ.get(f"OPENAI_{suffix}_OUTPUT_USD_PER_MILLION"))
        if len(model_tokens) == 1:
            input_rate = input_rate if input_rate is not None else finite_number(os.environ.get("OPENAI_INPUT_USD_PER_MILLION"))
            output_rate = output_rate if output_rate is not None else finite_number(os.environ.get("OPENAI_OUTPUT_USD_PER_MILLION"))
        if input_rate is None or output_rate is None:
            missing_price_models.append(model)
            continue
        estimated_cost += (tokens["input"] * input_rate + tokens["output"] * output_rate) / 1_000_000
    request_count = len(audits)
    usage_lines = [
        "# Model usage report", "",
        "Counts are from the full run represented by `output.csv` and the evaluator batches.", "",
        f"- Requests evaluated: {request_count}",
        f"- Decision model calls: {len(decision_usage)}",
        f"- Evaluator model calls: {len(eval_usage)}",
        f"- Total model calls: {len(decision_usage) + len(eval_usage)}",
        f"- Input tokens: {total_input}",
        f"- Output tokens: {total_output}",
        f"- Total tokens: {total_tokens}",
        f"- Average tokens per scored request: {total_tokens / max(1, request_count):.2f}",
        "- Models: " + (", ".join(f"`{model}` ({count} calls)" for model, count in sorted(model_counts.items())) or "none"),
    ]
    if missing_price_models:
        missing = ", ".join(f"`{model}`" for model in sorted(missing_price_models))
        usage_lines.append(f"- Estimated cost: not calculated; set model-specific input/output token prices for {missing}.")
    else:
        usage_lines.append(f"- Estimated cost: ${estimated_cost:.6f}")
        usage_lines.append(f"- Estimated cost per scored request: ${estimated_cost / max(1, request_count):.6f}")
    (eval_dir / "usage_report.md").write_text("\n".join(usage_lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate each generated campaign plan.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--skip-llm", action="store_true", help="Run deterministic checks only.")
    parser.add_argument("--batch-size", type=int, default=5, help="Cases per LLM evaluator call.")
    args = parser.parse_args()
    root = args.repo_root.resolve()
    output_path = args.output or root / "output.csv"
    requests_list = read_csv(root / "dataset" / "marketing_requests.csv")
    if not output_path.exists():
        raise SystemExit(f"Missing output file: {output_path}")
    outputs_list = read_csv(output_path)
    outputs_by_id: dict[str, dict[str, str]] = {}
    duplicate_outputs: set[str] = set()
    for row in outputs_list:
        case_id = str(row.get("case_id", ""))
        if case_id in outputs_by_id:
            duplicate_outputs.add(case_id)
        outputs_by_id[case_id] = row
    request_by_id = {str(row["case_id"]): row for row in requests_list}
    dataset = Dataset(root / "dataset")
    audits = [audit_case(req, outputs_by_id.get(req["case_id"]), dataset) for req in requests_list]
    for audit in audits:
        if audit["case_id"] in duplicate_outputs:
            audit["issues"].append("duplicate output case_id")
            audit["status"] = "fail"
    extra_ids = set(outputs_by_id) - set(request_by_id)
    if extra_ids:
        for audit in audits:
            if audit["case_id"] == audits[0]["case_id"]:
                audit["issues"].append(f"output contains unknown case IDs: {sorted(extra_ids)[:5]}")
                audit["status"] = "fail"
                break
    trace_path = root / "code" / "traces" / "agent_trace.jsonl"
    traces = trace_index(trace_path)
    client = ResponsesClient()
    judgments: dict[str, dict[str, Any]] = {}
    eval_usage: list[dict[str, Any]] = []
    llm_skipped = args.skip_llm or not client.enabled
    if not llm_skipped:
        try:
            judgments, eval_usage = llm_review(
                audits, request_by_id, outputs_by_id, traces, client, max(1, args.batch_size)
            )
        except Exception as exc:
            print(f"LLM semantic evaluation failed: {exc}")
            llm_skipped = True
    write_reports(root, audits, judgments, traces, eval_usage, llm_skipped)
    print(f"Evaluated {len(audits)} cases; report: {root / 'code' / 'evaluation' / 'evaluation.md'}")
    if llm_skipped:
        print("LLM semantic review was skipped or unavailable; cases without deterministic failures are marked needs_review.")


if __name__ == "__main__":
    main()
