"""Data retrieval, metric computation, routing, and plan validation."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sqlite3
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterable

from llm_client import ResponsesClient


OUTPUT_COLUMNS = [
    "case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
    "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale",
]
VALID_STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}
CENT = Decimal("0.01")


def money(value: Any) -> Decimal:
    try:
        return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0.00")


def as_float(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def finite_number(value: Any) -> float | None:
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_sqlite(path: Path, table: str) -> list[dict[str, Any]]:
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')]
    finally:
        connection.close()


def parse_ad_values(question: str) -> dict[str, float]:
    """Extract explicitly stated per-ad dollar values; arithmetic remains in code."""
    found: dict[str, float] = {}
    pattern = re.compile(
        r"\$\s*(\d+(?:\.\d+)?)\s*(?:per\s+(?:qualifying\s+)?(?:unit|outcome)\s*)?(?:for|on)\s+(ad_\d+)",
        re.IGNORECASE,
    )
    for value, ad_id in pattern.findall(question or ""):
        found[ad_id] = float(value)
    return found


class Dataset:
    """Read-only indexes over the supplied request, SQLite, and brief files."""

    def __init__(self, dataset_dir: Path):
        self.dataset_dir = dataset_dir
        self.requests = load_csv(dataset_dir / "marketing_requests.csv")
        self.sample_requests = load_csv(dataset_dir / "sample_marketing_requests.csv")
        self.ads = load_sqlite(dataset_dir / "ads.sqlite", "ads")
        self.scopes = load_sqlite(dataset_dir / "case_scopes.sqlite", "case_scopes")
        self.deliveries = load_sqlite(dataset_dir / "delivery_report.sqlite", "delivery_report")
        self.outcomes = load_sqlite(dataset_dir / "outcome_reports.sqlite", "outcome_reports")
        self.secondary = load_sqlite(dataset_dir / "secondary_reports.sqlite", "secondary_reports")
        self.ad_limits = load_sqlite(dataset_dir / "ad_limits.sqlite", "ad_limits")
        self.ab_tests = load_sqlite(dataset_dir / "ab_tests.sqlite", "ab_tests")
        self.video_segments = load_sqlite(dataset_dir / "video_segment_metrics.sqlite", "video_segment_metrics")
        self.briefs = self._load_briefs()

        self.ads_by_id = {str(row["ad_id"]): row for row in self.ads}
        self.ads_by_campaign: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.ads:
            self.ads_by_campaign[str(row.get("campaign_id", ""))].append(row)
        self.scopes_by_case: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.scopes:
            self.scopes_by_case[str(row.get("case_id", ""))].append(row)
        self.deliveries_by_scope: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.deliveries:
            self.deliveries_by_scope[str(row.get("scope_id", ""))].append(row)
        self.outcomes_by_delivery: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.outcomes:
            self.outcomes_by_delivery[str(row.get("delivery_id", ""))].append(row)
        self.secondary_by_delivery: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.secondary:
            self.secondary_by_delivery[str(row.get("delivery_id", ""))].append(row)
        self.limits_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for row in self.ad_limits:
            self.limits_by_pair[(str(row.get("scope_id", "")), str(row.get("ad_id", "")))].append(row)
        self.tests_by_delivery: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.ab_tests:
            self.tests_by_delivery[str(row.get("delivery_id", ""))].append(row)
        self.video_by_delivery: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.video_segments:
            self.video_by_delivery[str(row.get("delivery_id", ""))].append(row)

    def _load_briefs(self) -> dict[str, str]:
        briefs: dict[str, str] = {}
        folder = self.dataset_dir / "campaign_briefs"
        for path in folder.glob("*.md"):
            text = path.read_text(encoding="utf-8")
            match = re.search(r"Campaign ID\s*`(campaign_\d+)`", text)
            if match:
                briefs[match.group(1)] = text
        return briefs

    def request_scopes(self, case_id: str) -> list[dict[str, Any]]:
        return list(self.scopes_by_case.get(case_id, []))

    def _latest(self, records: Iterable[dict[str, Any]], cutoff: date, key_fields: tuple[str, ...]) -> list[dict[str, Any]]:
        grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for row in records:
            reported = parse_date(row.get("reported_on"))
            if reported and reported <= cutoff:
                grouped[tuple(row.get(field) for field in key_fields)].append(row)
        latest: list[dict[str, Any]] = []
        for entries in grouped.values():
            entries.sort(key=lambda row: parse_date(row.get("reported_on")) or date.min)
            latest.append(entries[-1])
        return latest

    def latest_limit(self, scope_id: str, ad_id: str, cutoff: date) -> dict[str, Any] | None:
        valid = []
        for row in self.limits_by_pair.get((scope_id, ad_id), []):
            effective = parse_date(row.get("effective_on"))
            reported = parse_date(row.get("reported_on"))
            if (effective is None or effective <= cutoff) and (reported is None or reported <= cutoff):
                valid.append(row)
        valid.sort(key=lambda row: (parse_date(row.get("effective_on")) or date.min, parse_date(row.get("reported_on")) or date.min))
        return valid[-1] if valid else None

    def candidate_records(self, request: dict[str, str]) -> tuple[list[dict[str, Any]], set[str]]:
        case_id = request["case_id"]
        campaign_id = request["campaign_id"]
        cutoff = parse_date(request.get("as_of")) or date.min
        request_scopes = self.request_scopes(case_id)
        scope_by_id = {str(scope["scope_id"]): scope for scope in request_scopes}
        campaign_ads = [row for row in self.ads_by_campaign.get(campaign_id, []) if row.get("ad_source") == "campaign"]

        observed: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        valid_delivery_ids: set[str] = set()
        for scope_id in scope_by_id:
            for delivery in self.deliveries_by_scope.get(scope_id, []):
                delivery_date = parse_date(delivery.get("delivery_date"))
                if delivery_date and delivery_date <= cutoff:
                    ad_id = str(delivery.get("ad_id", ""))
                    ad = self.ads_by_id.get(ad_id)
                    if ad and str(ad.get("campaign_id")) == campaign_id and ad.get("ad_source") == "campaign":
                        observed[(ad_id, scope_id)].append(delivery)
                        valid_delivery_ids.add(str(delivery["delivery_id"]))

        pairs = set(observed)
        # Include untested ads in eligible scopes as test candidates, but never treat them as proven winners.
        for scope_id, scope in scope_by_id.items():
            if bool(int(scope.get("eligible") or 0)):
                for ad in campaign_ads:
                    pairs.add((str(ad["ad_id"]), scope_id))

        candidates: list[dict[str, Any]] = []
        refs: set[str] = {case_id, f"brief:{campaign_id}"}
        success_event = request.get("success_event", "")
        secondary_metric = request.get("secondary_metric", "")
        objective = request.get("objective", "")
        ad_values = parse_ad_values(request.get("question", ""))
        request_value = finite_number(request.get("outcome_value_usd"))
        incentive = finite_number(request.get("incentive_cost_usd")) or 0.0

        for ad_id, scope_id in sorted(pairs):
            scope = scope_by_id[scope_id]
            ad = self.ads_by_id[ad_id]
            deliveries = observed.get((ad_id, scope_id), [])
            delivery_ids = [str(row["delivery_id"]) for row in deliveries]
            spend = sum(float(row.get("spend_usd") or 0) for row in deliveries)
            impressions = sum(int(row.get("impressions") or 0) for row in deliveries)
            clicks = sum(int(row.get("clicks") or 0) for row in deliveries)
            interactions = sum(int(row.get("interactions") or 0) for row in deliveries)
            video_starts = sum(int(row.get("video_starts") or 0) for row in deliveries)
            funnel_events, funnel_refs = self._candidate_funnel(delivery_ids, cutoff)
            refs.update(funnel_refs)
            video_segments = self._candidate_video_segments(delivery_ids, cutoff)
            refs.update(str(row["segment_report_id"]) for row in video_segments if row.get("segment_report_id"))
            delivery_refs = set(delivery_ids)
            refs.update(delivery_refs)
            refs.add(scope_id)

            outcomes, outcome_status, outcome_refs = self._candidate_outcomes(
                delivery_ids, success_event, cutoff
            )
            refs.update(outcome_refs)
            secondary_data, secondary_status, secondary_refs = self._candidate_secondary(
                delivery_ids, secondary_metric, cutoff
            )
            refs.update(secondary_refs)
            limit = self.latest_limit(scope_id, ad_id, cutoff)
            if limit:
                refs.add(str(limit.get("limit_id")))
            scope_cap = finite_number(scope.get("max_spend_usd"))
            ad_cap = finite_number(limit.get("max_spend_usd")) if limit else None
            if scope_cap is not None and ad_cap is not None:
                allocation_cap = min(scope_cap, ad_cap)
            else:
                allocation_cap = scope_cap if scope_cap is not None else ad_cap
            remaining_capacity = finite_number(limit.get("remaining_capacity")) if limit else None

            primary = self._primary_metric(
                objective=objective,
                spend=spend,
                outcomes=outcomes,
                outcome_status=outcome_status,
                unit_value=ad_values.get(ad_id, request_value),
                incentive_cost=incentive,
            )
            secondary_metric_object = self._secondary_metric(
                secondary_data,
                secondary_status,
                request.get("secondary_operator", ""),
                finite_number(request.get("secondary_limit_pct")),
                secondary_metric,
            )
            supporting_metrics = self._supporting_metrics(
                spend, outcomes, primary=primary, secondary=secondary_metric_object,
            )
            source_ids = sorted(
                delivery_refs | outcome_refs | secondary_refs | funnel_refs
                | {str(row["segment_report_id"]) for row in video_segments if row.get("segment_report_id")}
                | ({str(limit.get("limit_id"))} if limit else set()) | {scope_id, ad_id}
            )
            refs.add(ad_id)
            candidate = {
                "ad_id": ad_id,
                "scope_id": scope_id,
                "scope": {k: scope.get(k) for k in ("country", "region", "audience", "platform", "channel", "device", "os", "language", "age_band", "eligible")},
                "scope_eligible": bool(int(scope.get("eligible") or 0)),
                "scope_cap_usd": scope_cap,
                "ad_cap_usd": ad_cap,
                "allocation_cap_usd": allocation_cap,
                "remaining_capacity": remaining_capacity,
                "ad_limit_reason": limit.get("reason") if limit else None,
                "delivery_count": len(deliveries),
                "delivery_ids": delivery_ids,
                "spend_usd": round(spend, 2),
                "delivery_metrics": {
                    "impressions": impressions,
                    "clicks": clicks,
                    "interactions": interactions,
                    "video_starts": video_starts,
                    "ctr_pct": round(clicks / impressions * 100.0, 4) if impressions else None,
                    "cpc_usd": round(spend / clicks, 4) if clicks else None,
                    "cpm_usd": round(spend / impressions * 1000.0, 4) if impressions else None,
                },
                "funnel_events": funnel_events,
                "video_segments": video_segments,
                "qualifying_outcomes": outcomes,
                "outcomes_status": outcome_status,
                "primary": primary,
                "supporting_metrics": supporting_metrics,
                "secondary": secondary_metric_object,
                "evidence_refs": source_ids,
                "creative": {
                    "copy": ad.get("ad_copy", ""),
                    "cta": ad.get("cta", ""),
                    "media_path": ad.get("media_path", ""),
                    "ad_source": ad.get("ad_source", ""),
                },
            }
            candidates.append(candidate)
        return candidates, refs

    def _candidate_outcomes(self, delivery_ids: list[str], event: str, cutoff: date) -> tuple[int | None, str, set[str]]:
        if not delivery_ids:
            return None, "unavailable", set()
        rows = []
        for delivery_id in delivery_ids:
            matches = [r for r in self.outcomes_by_delivery.get(delivery_id, []) if str(r.get("event")) == event and r.get("stage") == "outcome"]
            rows.extend(matches)
        latest = self._latest(rows, cutoff, ("delivery_id", "event", "stage"))
        if not latest:
            return None, "unavailable", set()
        total = 0
        pending = False
        for row in latest:
            count = finite_number(row.get("count"))
            if count is not None:
                total += int(count)
            settles = parse_date(row.get("settles_on"))
            if settles and settles > cutoff:
                pending = True
        if pending:
            status = "pending"
        elif len(latest) < len(delivery_ids):
            status = "partial_window"
        else:
            status = "confirmed"
        return total, status, {str(r.get("report_id")) for r in latest if r.get("report_id")}

    def _candidate_funnel(self, delivery_ids: list[str], cutoff: date) -> tuple[list[dict[str, Any]], set[str]]:
        rows = []
        for delivery_id in delivery_ids:
            rows.extend(r for r in self.outcomes_by_delivery.get(delivery_id, []) if r.get("stage") == "funnel")
        latest = self._latest(rows, cutoff, ("delivery_id", "event", "stage"))
        grouped: dict[str, int] = defaultdict(int)
        statuses: dict[str, set[str]] = defaultdict(set)
        refs: set[str] = set()
        for row in latest:
            event = str(row.get("event", ""))
            grouped[event] += int(row.get("count") or 0)
            settles = parse_date(row.get("settles_on"))
            statuses[event].add("pending" if settles and settles > cutoff else "confirmed")
            if row.get("report_id"):
                refs.add(str(row["report_id"]))
        result = [
            {"event": event, "count": count, "status": "pending" if "pending" in statuses[event] else "confirmed"}
            for event, count in sorted(grouped.items())
        ]
        return result, refs

    def _candidate_video_segments(self, delivery_ids: list[str], cutoff: date) -> list[dict[str, Any]]:
        segments = []
        for delivery_id in delivery_ids:
            for row in self.video_by_delivery.get(delivery_id, []):
                reported = parse_date(row.get("reported_on"))
                if reported and reported <= cutoff:
                    segments.append({
                        "segment_report_id": row.get("segment_report_id"),
                        "delivery_id": delivery_id,
                        "start_ms": row.get("segment_start_ms"),
                        "end_ms": row.get("segment_end_ms"),
                        "playbacks_at_start": row.get("playbacks_at_start"),
                        "playbacks_at_end": row.get("playbacks_at_end"),
                        "cta_clicks": row.get("cta_clicks"),
                    })
        return segments

    def _candidate_secondary(self, delivery_ids: list[str], metric: str, cutoff: date) -> tuple[dict[str, Any], str, set[str]]:
        if not delivery_ids:
            return {"numerator": None, "denominator": None, "window_days": None, "value_pct": None}, "unavailable", set()
        rows = []
        for delivery_id in delivery_ids:
            rows.extend(r for r in self.secondary_by_delivery.get(delivery_id, []) if str(r.get("metric")) == metric)
        latest = self._latest(rows, cutoff, ("delivery_id", "metric", "window_days"))
        if not latest:
            return {"numerator": None, "denominator": None, "window_days": None, "value_pct": None}, "unavailable", set()
        windows = {int(r.get("window_days") or 0) for r in latest}
        numerator = sum(int(r.get("numerator") or 0) for r in latest)
        denominator = sum(int(r.get("denominator") or 0) for r in latest)
        pending = any((parse_date(r.get("settles_on")) or date.min) > cutoff for r in latest if r.get("settles_on"))
        if len(windows) > 1 or len(latest) < len(delivery_ids):
            status = "partial_window"
        elif pending:
            status = "pending"
        elif denominator == 0:
            status = "unavailable"
        else:
            status = "confirmed"
        value = (numerator / denominator * 100.0) if denominator else None
        return {
            "numerator": numerator,
            "denominator": denominator,
            "window_days": next(iter(windows)) if len(windows) == 1 else None,
            "value_pct": round(value, 4) if value is not None else None,
        }, status, {str(r.get("report_id")) for r in latest if r.get("report_id")}

    @staticmethod
    def _primary_metric(
        objective: str,
        spend: float,
        outcomes: int | None,
        outcome_status: str,
        unit_value: float | None,
        incentive_cost: float,
    ) -> dict[str, Any]:
        if outcomes is None or outcome_status == "unavailable":
            return {"name": objective, "value": None, "unit": "USD" if objective != "max_confirmed_outcomes" else "outcomes", "status": "unavailable"}
        if outcome_status == "pending":
            status = "pending"
        else:
            status = "confirmed"
        if objective == "cost_per_outcome":
            value = round(spend / outcomes, 4) if outcomes > 0 else None
            return {"name": objective, "value": value, "unit": "USD", "status": status if outcomes > 0 else "unavailable"}
        if objective == "max_confirmed_outcomes":
            return {"name": objective, "value": int(outcomes), "unit": "outcomes", "status": status}
        if objective == "net_value":
            if unit_value is None:
                return {"name": objective, "value": None, "unit": "USD", "status": "unavailable"}
            value = unit_value * outcomes - incentive_cost * outcomes - spend
            return {"name": objective, "value": round(value, 4), "unit": "USD", "status": status}
        return {"name": objective or "unknown", "value": None, "unit": "unknown", "status": "unavailable"}

    @staticmethod
    def _secondary_metric(data: dict[str, Any], status: str, operator: str, limit: float | None, name: str) -> dict[str, Any]:
        value = data.get("value_pct")
        meets: bool | None = None
        if status == "confirmed" and value is not None and limit is not None:
            if operator == "<=":
                meets = value <= limit
            elif operator == ">=":
                meets = value >= limit
        unit = "percent"
        return {
            "name": name,
            "value": value,
            "unit": unit,
            "status": status,
            "operator": operator,
            "limit": limit,
            "meets_limit": meets,
            "numerator": data.get("numerator"),
            "denominator": data.get("denominator"),
            "window_days": data.get("window_days"),
        }

    @staticmethod
    def _supporting_metrics(
        spend: float,
        outcomes: int | None,
        primary: dict[str, Any],
        secondary: dict[str, Any],
    ) -> list[dict[str, Any]]:
        metrics: list[dict[str, Any]] = []
        if outcomes is not None and spend > 0:
            metrics.append({
                "name": "qualifying_outcomes_per_100_usd_observed_spend",
                "value": round(outcomes / spend * 100.0, 4),
                "unit": "outcomes_per_100_USD",
                "status": primary.get("status"),
            })
        if primary.get("name") == "net_value" and primary.get("value") is not None and spend > 0:
            metrics.append({
                "name": "net_contribution_per_dollar_of_observed_spend",
                "value": round(float(primary["value"]) / spend, 4),
                "unit": "USD_per_USD",
                "status": primary.get("status"),
            })
        value = secondary.get("value")
        limit = secondary.get("limit")
        if value is not None and limit is not None:
            gap = (limit - value) if secondary.get("operator") == "<=" else (value - limit)
            metrics.append({
                "name": "secondary_limit_headroom_percentage_points",
                "value": round(gap, 4),
                "unit": "percentage_points",
                "status": secondary.get("status"),
            })
        denominator = secondary.get("denominator")
        if denominator and limit is not None:
            if secondary.get("operator") == "<=":
                max_numerator = math.floor(float(limit) / 100.0 * int(denominator))
                metrics.append({
                    "name": "maximum_secondary_numerator_at_limit",
                    "value": max_numerator,
                    "unit": "events",
                    "status": secondary.get("status"),
                })
            elif secondary.get("operator") == ">=":
                min_numerator = math.ceil(float(limit) / 100.0 * int(denominator))
                metrics.append({
                    "name": "minimum_secondary_numerator_at_limit",
                    "value": min_numerator,
                    "unit": "events",
                    "status": secondary.get("status"),
                })
        return metrics

    def completed_comparisons(self, request: dict[str, str], delivery_to_pair: dict[str, tuple[str, str]], cutoff: date) -> list[dict[str, Any]]:
        comparison_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.ab_tests:
            delivery_id = str(row.get("delivery_id", ""))
            if delivery_id not in delivery_to_pair:
                continue
            reported = parse_date(row.get("reported_on"))
            if reported and reported <= cutoff:
                comparison_groups[str(row.get("comparison_id"))].append(row)
        results: list[dict[str, Any]] = []
        for comparison_id, rows in sorted(comparison_groups.items()):
            arms = sorted({str(r.get("arm_id")) for r in rows})
            varied = sorted({str(r.get("changed_element")) for r in rows if r.get("changed_element")})
            held = sorted({str(r.get("held_fixed")) for r in rows if r.get("held_fixed")})
            arm_details: list[dict[str, Any]] = []
            for arm_id in arms:
                arm_rows = [r for r in rows if str(r.get("arm_id")) == arm_id]
                pairs = sorted({delivery_to_pair[str(r.get("delivery_id"))] for r in arm_rows})
                arm_details.append({"arm_id": arm_id, "ad_scope_pairs": [{"ad_id": a, "scope_id": s} for a, s in pairs]})
            results.append({
                "status": "analyzed",
                "comparison_id": comparison_id,
                "arms": arms,
                "varied": varied,
                "held_fixed": held,
                "finding": "",
                "decision_rule": "",
                "arm_details": arm_details,
                "source_ids": [comparison_id, *sorted({str(r.get("delivery_id")) for r in rows})],
            })
        return results

    def request_context(self, request: dict[str, str]) -> dict[str, Any]:
        cutoff = parse_date(request.get("as_of")) or date.min
        candidates, refs = self.candidate_records(request)
        candidate_by_key = {(c["ad_id"], c["scope_id"]): c for c in candidates}
        delivery_to_pair: dict[str, tuple[str, str]] = {}
        for candidate in candidates:
            for delivery_id in candidate["delivery_ids"]:
                delivery_to_pair[delivery_id] = (candidate["ad_id"], candidate["scope_id"])
        comparisons = self.completed_comparisons(request, delivery_to_pair, cutoff)
        for comparison in comparisons:
            refs.update(comparison["source_ids"])

        scopes = []
        for scope in self.request_scopes(request["case_id"]):
            scopes.append({k: scope.get(k) for k in (
                "scope_id", "country", "region", "audience", "platform", "channel", "device", "os",
                "language", "age_band", "eligible", "max_spend_usd",
            )})
            refs.add(str(scope.get("scope_id")))
        campaign_id = request["campaign_id"]
        peer_creatives = self._peer_context(
            request, cutoff, scope_by_id={str(s["scope_id"]) for s in self.request_scopes(request["case_id"])}
        )
        for peer in peer_creatives:
            refs.update(peer.get("evidence_refs", []))
        context = {
            "request": {
                "case_id": request.get("case_id"),
                "campaign_id": campaign_id,
                "question": request.get("question", ""),
                "as_of": request.get("as_of"),
                "decision_deadline": request.get("decision_deadline"),
                "budget_usd": finite_number(request.get("budget_usd")),
                "objective": request.get("objective"),
                "success_event": request.get("success_event"),
                "outcome_value_usd": finite_number(request.get("outcome_value_usd")),
                "incentive_cost_usd": finite_number(request.get("incentive_cost_usd")),
                "secondary_metric": request.get("secondary_metric"),
                "secondary_operator": request.get("secondary_operator"),
                "secondary_limit_pct": finite_number(request.get("secondary_limit_pct")),
            },
            "campaign_brief": self.briefs.get(campaign_id, ""),
            "scopes": scopes,
            "candidates": candidates,
            "peer_creatives": peer_creatives,
            "completed_comparisons": comparisons,
            "source_ids": sorted(refs),
            "policy": {
                "fund_only_eligible_scopes": True,
                "fund_only_when_secondary_limit_is_confirmed_and_passes": True,
                "use_only_evidence_reported_by_as_of": True,
                "do_not_forecast_unless_question_supplies_a_projection_rule": True,
                "leave_unsupported_budget_unallocated": True,
                "peer_ads_are_benchmarks_only_and_never_fundable": True,
            },
        }
        # Preserve all candidate pairs, but keep the returned map for validation.
        return {"packet": context, "candidates_by_key": candidate_by_key, "source_ids": refs}

    def _peer_context(self, request: dict[str, str], cutoff: date, scope_by_id: set[str]) -> list[dict[str, Any]]:
        peers = [a for a in self.ads_by_campaign.get(request.get("campaign_id", ""), []) if a.get("ad_source") == "peer"]
        result: list[dict[str, Any]] = []
        for ad in peers:
            ad_id = str(ad["ad_id"])
            deliveries = []
            for scope_id in scope_by_id:
                for row in self.deliveries_by_scope.get(scope_id, []):
                    when = parse_date(row.get("delivery_date"))
                    if str(row.get("ad_id")) == ad_id and when and when <= cutoff:
                        deliveries.append(row)
            if not deliveries and not re.search(r"\b(peer|competitor|benchmark|reference)\b", (request.get("question") or "").lower()):
                continue
            delivery_ids = [str(d["delivery_id"]) for d in deliveries]
            funnel, funnel_refs = self._candidate_funnel(delivery_ids, cutoff)
            outcomes, outcome_status, outcome_refs = self._candidate_outcomes(delivery_ids, request.get("success_event", ""), cutoff)
            secondary, secondary_status, secondary_refs = self._candidate_secondary(delivery_ids, request.get("secondary_metric", ""), cutoff)
            result.append({
                "ad_id": ad_id,
                "brand": ad.get("brand"),
                "copy": ad.get("ad_copy", ""),
                "cta": ad.get("cta", ""),
                "media_path": ad.get("media_path", ""),
                "performance": {
                    "delivery_count": len(deliveries),
                    "delivery_ids": delivery_ids,
                    "spend_usd": round(sum(float(d.get("spend_usd") or 0) for d in deliveries), 2),
                    "impressions": sum(int(d.get("impressions") or 0) for d in deliveries),
                    "clicks": sum(int(d.get("clicks") or 0) for d in deliveries),
                    "qualifying_outcomes": outcomes,
                    "outcomes_status": outcome_status,
                    "funnel_events": funnel,
                    "secondary": self._secondary_metric(secondary, secondary_status, request.get("secondary_operator", ""), finite_number(request.get("secondary_limit_pct")), request.get("secondary_metric", "")),
                },
                "evidence_refs": [ad_id, *delivery_ids, *sorted(funnel_refs | outcome_refs | secondary_refs)],
            })
        return result


def should_use_llm(request: dict[str, str], context: dict[str, Any], enabled: bool, force: bool = False) -> tuple[bool, list[str]]:
    if force:
        return True, ["forced_by_cli"]
    if not enabled:
        return False, ["OPENAI_API_KEY_missing"]
    question = (request.get("question") or "").lower()
    flags: list[str] = []
    checks = {
        "creative_or_media_judgment": r"\b(copy|wording|headline|caption|cta|image|video|visual|opening|shot|scene|frame|timestamp|creative|ad says|message)\b",
        "test_or_comparison_design": r"\b(a/b|a-b|ab test|test next|propose a test|design a test|what to compare|held fixed|varied)\b",
        "causal_or_claim_review": r"\b(what can we claim|credit.*edit|caused|causal|single creative edit|lift caused)\b",
        "custom_booking_or_projection_rule": r"\b(signed|quote|no partial|complete block|round down|projected count|largest number|which order|order in which|released another|inventory|capacity|booking cap)\b",
        "request_mentions_pending_evidence": r"\b(pending|still coming|arrive tomorrow|cannot change today|not yet settled|by cutoff)\b",
        "custom_scenario": r"\b(stress[- ]test|one additional|additional return|what if|extra return|test the cohort)\b",
        "custom_metric_or_unit_conversion": r"\b(per\s+\$?100|per\s+dollar|percentage[- ]point|per\s+unit\s+of\s+spend|net contribution per)\b",
        "custom_threshold_or_minimum": r"\b(at least\s+\d+|minimum of\s+\d+|no more than\s+\d+|at most\s+\d+|only if|require\s+at least)\b",
        "peer_or_benchmark_judgment": r"\b(peer|competitor|benchmark|reference extract|past campaign report)\b",
    }
    for flag, pattern in checks.items():
        if re.search(pattern, question):
            if flag == "custom_scenario" and re.search(r"one (additional|extra|more) return", question) and not re.search(r"what if|projection|hypothetical|scenario", question):
                continue
            flags.append(flag)
    objective = request.get("objective", "")
    candidates: list[dict[str, Any]] = context["packet"]["candidates"]
    fundable = [c for c in candidates if c["scope_eligible"] and c["secondary"]["meets_limit"] is True and c["primary"]["status"] == "confirmed" and c["primary"]["value"] is not None]
    if objective == "net_value" and not finite_number(request.get("outcome_value_usd")) and not parse_ad_values(question):
        flags.append("net_value_needs_value_interpretation")
    if objective not in {"cost_per_outcome", "max_confirmed_outcomes", "net_value"}:
        flags.append("unmapped_primary_objective")
    if len(fundable) > 1:
        scores = sorted((finite_number(c["primary"].get("value")) for c in fundable if c["primary"].get("value") is not None), reverse=(objective != "cost_per_outcome"))
        if len(scores) > 1 and abs(scores[0] - scores[1]) < 1e-9:
            flags.append("deterministic_tie")
    if not fundable:
        flags.append("no_confirmed_guardrail_passing_candidate")
    return bool(flags), flags


def _allocation_cap(candidate: dict[str, Any], budget_left: Decimal) -> Decimal:
    cap = finite_number(candidate.get("allocation_cap_usd"))
    if cap is None:
        return budget_left
    return min(budget_left, money(cap))


def deterministic_plan(request: dict[str, str], context: dict[str, Any], route_reasons: list[str]) -> dict[str, Any]:
    objective = request.get("objective", "")
    candidates = context["packet"]["candidates"]
    budget = money(request.get("budget_usd"))
    fundable = [
        c for c in candidates
        if c["scope_eligible"]
        and c["secondary"]["meets_limit"] is True
        and c["primary"]["status"] == "confirmed"
        and c["primary"]["value"] is not None
        and (objective == "cost_per_outcome" or float(c["primary"]["value"]) > 0)
        and money(c.get("allocation_cap_usd") if c.get("allocation_cap_usd") is not None else budget) > 0
    ]
    reverse = objective != "cost_per_outcome"
    fundable.sort(key=lambda c: (
        -float(c["primary"]["value"]) if reverse else float(c["primary"]["value"]),
        c["ad_id"], c["scope_id"],
    ))
    remaining = budget
    allocations: list[dict[str, Any]] = []
    for candidate in fundable:
        if remaining <= 0:
            break
        amount = _allocation_cap(candidate, remaining)
        amount = amount.quantize(CENT, rounding=ROUND_FLOOR)
        if amount <= 0:
            continue
        allocations.append({
            "ad_variant_id": candidate["ad_id"],
            "scope": {"scope_id": candidate["scope_id"]},
            "allocation_usd": float(amount),
        })
        remaining -= amount

    rationale_parts: list[str] = []
    if allocations:
        first = allocations[0]
        chosen = context["candidates_by_key"][(first["ad_variant_id"], first["scope"]["scope_id"])]
        primary = chosen["primary"]
        secondary = chosen["secondary"]
        rationale_parts.append(
            f"Fund {chosen['ad_id']} in {chosen['scope'].get('region') or chosen['scope'].get('country') or chosen['scope_id']} "
            f"because its confirmed {objective} is {primary['value']} {primary['unit']} and its "
            f"{secondary['name']} is {secondary['value']}% against the {secondary['operator']} {secondary['limit']}% limit."
        )
        if len(allocations) > 1:
            rationale_parts.append("Additional placements receive budget in the deterministic primary-metric order, subject to their caps.")
    else:
        rationale_parts.append("No eligible placement has both a confirmed primary result and a confirmed secondary-metric pass, so the budget remains unallocated.")

    scenario = _single_extra_return_scenario(request, context, allocations)
    if scenario:
        rationale_parts.append(scenario)
    if remaining > 0:
        rationale_parts.append(f"${remaining:.2f} remains unallocated because the evidence-supported placements are capped or no further candidate passes the guardrail.")
    if route_reasons:
        rationale_parts.append("Deterministic route: the request maps to implemented rules and needs no unresolved creative or instruction interpretation.")

    return {
        "action": "allocate" if allocations else "hold",
        "allocations": allocations,
        "creative_recommendations": [],
        "comparisons": [],
        "evidence_refs": [],
        "rationale": " ".join(rationale_parts),
        "uncertainties": [],
        "asset_observations": [],
        "additional_facts": [],
        "unallocated": remaining,
    }


def _single_extra_return_scenario(request: dict[str, str], context: dict[str, Any], allocations: list[dict[str, Any]]) -> str | None:
    question = (request.get("question") or "").lower()
    if not re.search(r"one additional return|one extra return|counting one additional return|count one more return", question):
        return None
    candidates = [c for c in context["packet"]["candidates"] if c["secondary"].get("numerator") is not None and c["secondary"].get("denominator")]
    if not candidates:
        return None
    chosen = next((c for c in candidates if any(a["ad_variant_id"] == c["ad_id"] and a["scope"]["scope_id"] == c["scope_id"] for a in allocations)), None)
    if chosen is None:
        # Explain the best evidenced currently passing candidate, if one exists.
        passing = [c for c in candidates if c["secondary"].get("meets_limit") is True]
        chosen = passing[0] if passing else candidates[0]
    data = chosen["secondary"]
    after = (int(data["numerator"]) + 1) / int(data["denominator"]) * 100.0
    op = data.get("operator")
    limit = data.get("limit")
    passes = (after <= limit) if op == "<=" else (after >= limit) if op == ">=" and limit is not None else None
    verdict = "would still meet" if passes else "would exceed" if op == "<=" else "would fall below" if op == ">=" else "cannot be checked against"
    return (
        f"Stress test for {chosen['ad_id']}: adding one return changes the reviewed rate from "
        f"{data['numerator']}/{data['denominator']} to {data['numerator'] + 1}/{data['denominator']} "
        f"({after:.2f}%), which {verdict} the {limit}% limit."
    )


def llm_media(dataset: Dataset, context: dict[str, Any], cache: dict[str, Any]) -> list[dict[str, str]]:
    media: list[dict[str, str]] = []
    root = dataset.dataset_dir.resolve()
    media_records = [
        {"ad_id": candidate["ad_id"], **(candidate.get("creative") or {})}
        for candidate in context["packet"]["candidates"]
    ]
    media_records.extend(context["packet"].get("peer_creatives", []))
    for candidate in media_records:
        relative = candidate.get("media_path") or ""
        if not relative:
            continue
        full = (dataset.dataset_dir / relative).resolve()
        try:
            full.relative_to(root)
        except ValueError:
            continue
        if not full.is_file():
            continue
        media.append({"media_path": relative, "absolute_path": str(full), "ad_id": candidate["ad_id"]})
    # Same media path may be referenced by several ads; attach it only once per case.
    unique: dict[str, dict[str, str]] = {}
    for item in media:
        unique.setdefault(item["media_path"], item)
    return [item for item in unique.values() if not cache.get(item["media_path"], {}).get("observation")]


def validate_model_plan(
    request: dict[str, str],
    context: dict[str, Any],
    plan: dict[str, Any],
) -> tuple[bool, list[str], list[dict[str, Any]], Decimal]:
    errors: list[str] = []
    candidates: dict[tuple[str, str], dict[str, Any]] = context["candidates_by_key"]
    budget = money(request.get("budget_usd"))
    allocations: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for item in plan.get("allocations", []):
        ad_id = str(item.get("ad_variant_id", ""))
        scope_id = str(item.get("scope_id") or (item.get("scope") or {}).get("scope_id", ""))
        pair = (ad_id, scope_id)
        candidate = candidates.get(pair)
        amount = money(item.get("allocation_usd"))
        if candidate is None:
            errors.append(f"unknown_candidate:{ad_id}:{scope_id}")
            continue
        if not candidate["scope_eligible"]:
            errors.append(f"ineligible_scope:{ad_id}:{scope_id}")
        if candidate["secondary"].get("meets_limit") is not True:
            errors.append(f"secondary_not_confirmed_pass:{ad_id}:{scope_id}")
        if candidate["primary"].get("status") != "confirmed" or candidate["primary"].get("value") is None:
            errors.append(f"primary_not_confirmed:{ad_id}:{scope_id}")
        if amount <= 0:
            errors.append(f"nonpositive_allocation:{ad_id}:{scope_id}")
        allocations[pair] += amount
    output_allocations: list[dict[str, Any]] = []
    total = Decimal("0.00")
    for pair, amount in sorted(allocations.items()):
        candidate = candidates[pair]
        cap = candidate.get("allocation_cap_usd")
        if cap is not None and amount > money(cap):
            errors.append(f"cap_exceeded:{pair[0]}:{pair[1]}")
        total += amount
        output_allocations.append({
            "ad_variant_id": pair[0],
            "scope": {"scope_id": pair[1]},
            "allocation_usd": float(amount),
        })
    if total > budget:
        errors.append("budget_exceeded")
    unallocated = budget - total
    if unallocated < 0:
        unallocated = Decimal("0.00")
    return not errors, errors, output_allocations, unallocated


def clean_model_payload(plan: dict[str, Any], valid_source_ids: set[str], candidates: dict[tuple[str, str], dict[str, Any]]) -> dict[str, Any]:
    valid_ad_ids = {key[0] for key in candidates}
    creative = []
    for item in plan.get("creative_recommendations", []):
        ad_id = item.get("ad_variant_id")
        source_id = item.get("source_id")
        if ad_id is not None and ad_id not in valid_ad_ids:
            continue
        if source_id and source_id not in valid_source_ids:
            continue
        if item.get("proposed_change"):
            creative.append(item)
    comparisons = []
    valid_comparison_ids = {sid for sid in valid_source_ids if sid.startswith("ab-test_")}
    for item in plan.get("comparisons", []):
        cid = item.get("comparison_id")
        if cid and cid not in valid_comparison_ids:
            continue
        comparisons.append(item)
    refs = []
    seen: set[str] = set()
    for item in plan.get("evidence_refs", []):
        sid = str(item.get("source_id", ""))
        if sid in valid_source_ids and sid not in seen:
            refs.append({"source_id": sid, "detail": str(item.get("detail", ""))})
            seen.add(sid)
    return {
        "creative_recommendations": creative,
        "comparisons": comparisons,
        "evidence_refs": refs,
        "rationale": str(plan.get("rationale", "")),
        "uncertainties": [str(x) for x in plan.get("uncertainties", [])],
        "asset_observations": plan.get("asset_observations", []),
        "additional_facts": plan.get("additional_facts", []),
        "action": plan.get("action", "hold"),
    }


class CampaignAgent:
    def __init__(self, repo_root: Path, allow_llm: bool = True, force_llm: bool = False):
        self.repo_root = repo_root
        self.dataset = Dataset(repo_root / "dataset")
        self.client = ResponsesClient()
        self.allow_llm = allow_llm and self.client.enabled
        self.force_llm = force_llm
        self.asset_cache_path = repo_root / "code" / ".cache" / "asset_observations.json"
        self.asset_cache_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.asset_cache = json.loads(self.asset_cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.asset_cache = {}
        self.trace_path = repo_root / "code" / "traces" / "agent_trace.jsonl"
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self.usage: dict[str, Any] = {"model": self.client.model, "decision_calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    def run_case(self, request: dict[str, str]) -> dict[str, Any]:
        context = self.dataset.request_context(request)
        use_llm, reasons = should_use_llm(request, context, self.allow_llm, self.force_llm)
        plan: dict[str, Any]
        route = "deterministic"
        trace: dict[str, Any] = {
            "case_id": request["case_id"],
            "route": route,
            "route_reasons": reasons,
            "request": context["packet"]["request"],
            "candidate_summary": context["packet"]["candidates"],
            "completed_comparisons": context["packet"]["completed_comparisons"],
        }
        llm_meta: dict[str, Any] | None = None
        validation_errors: list[str] = []

        if use_llm:
            route = "llm"
            media = llm_media(self.dataset, context, self.asset_cache)
            packet = context["packet"]
            if self.asset_cache:
                current_media_paths = {m["media_path"] for m in media}
                current_media_paths.update(
                    (c.get("creative") or {}).get("media_path", "")
                    for c in packet["candidates"]
                    if (c.get("creative") or {}).get("media_path")
                )
                current_media_paths.update(
                    c.get("media_path", "") for c in packet.get("peer_creatives", []) if c.get("media_path")
                )
                cached = [
                    {"media_path": key, **value}
                    for key, value in self.asset_cache.items()
                    if key in current_media_paths
                ]
                packet["cached_creative_observations"] = cached
            try:
                model_plan, llm_meta = self.client.decide(packet, media)
                self.usage["decision_calls"] += 1
                for field in ("input_tokens", "output_tokens", "total_tokens"):
                    self.usage[field] += int(llm_meta.get(field, 0))
                valid, validation_errors, model_allocations, unallocated = validate_model_plan(request, context, model_plan)
                if valid:
                    plan = clean_model_payload(model_plan, context["source_ids"], context["candidates_by_key"])
                    plan["allocations"] = model_allocations
                    plan["unallocated"] = unallocated
                    plan["model_accepted"] = True
                    for observation in plan["asset_observations"]:
                        media_path = str(observation.get("media_path", ""))
                        if media_path and observation.get("observation"):
                            self.asset_cache[media_path] = observation
                else:
                    plan = deterministic_plan(request, context, ["model_plan_rejected"])
                    trace["model_plan_rejected"] = True
            except Exception as exc:
                trace["llm_error"] = str(exc)
                plan = deterministic_plan(request, context, ["llm_unavailable_fallback"])
        else:
            plan = deterministic_plan(request, context, reasons)

        row = self._output_row(request, context, plan)
        trace.update({
            "route": route,
            "route_reasons": reasons,
            "plan": plan,
            "output_row": row,
            "validation_errors": validation_errors,
            "llm_usage": llm_meta,
        })
        with self.trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json_dumps(trace) + "\n")
        if self.asset_cache:
            self.asset_cache_path.write_text(json.dumps(self.asset_cache, ensure_ascii=False, indent=2), encoding="utf-8")
        return row

    def _output_row(self, request: dict[str, str], context: dict[str, Any], plan: dict[str, Any]) -> dict[str, str]:
        budget = money(request.get("budget_usd"))
        allocations = plan.get("allocations", [])
        total = sum((money(a.get("allocation_usd")) for a in allocations), Decimal("0.00"))
        unallocated = max(Decimal("0.00"), budget - total)
        metrics = []
        for candidate in context["packet"]["candidates"]:
            if candidate["delivery_count"] == 0:
                continue
            metrics.append({
                "ad_variant_id": candidate["ad_id"],
                "scope": {"scope_id": candidate["scope_id"]},
                "spend_usd": candidate["spend_usd"],
                "delivery_metrics": candidate["delivery_metrics"],
                "funnel_events": candidate["funnel_events"],
                "video_segments": candidate["video_segments"],
                "qualifying_outcomes": candidate["qualifying_outcomes"],
                "primary": candidate["primary"],
                "supporting_metrics": candidate["supporting_metrics"],
                "secondary": candidate["secondary"],
            })
        refs = plan.get("evidence_refs", [])
        if not refs:
            refs = self._default_evidence_refs(context)
        output = {
            "case_id": request["case_id"],
            "allocations_json": json_dumps(allocations),
            "unallocated_budget_usd": f"{unallocated:.2f}",
            "decision_metrics_json": json_dumps(metrics),
            "creative_recommendations_json": json_dumps(plan.get("creative_recommendations", [])),
            "comparisons_json": json_dumps(plan.get("comparisons", [])),
            "evidence_refs_json": json_dumps(refs),
            "rationale": (plan.get("rationale") or "").strip(),
        }
        return output

    def _default_evidence_refs(self, context: dict[str, Any]) -> list[dict[str, str]]:
        refs: list[dict[str, str]] = []
        for candidate in context["packet"]["candidates"]:
            if not candidate["delivery_count"]:
                continue
            ids = candidate["evidence_refs"]
            for sid in ids:
                if sid == candidate["scope_id"]:
                    detail = f"Eligible scope and spend cap for {candidate['scope_id']}"
                elif sid in candidate["delivery_ids"]:
                    detail = f"Delivery record for {candidate['ad_id']} in {candidate['scope_id']}"
                else:
                    detail = f"Outcome or secondary-metric report used for {candidate['ad_id']} in {candidate['scope_id']}"
                refs.append({"source_id": sid, "detail": detail})
        if context["packet"]["request"].get("case_id"):
            refs.append({"source_id": context["packet"]["request"]["case_id"], "detail": "Request objective, budget, cutoff, and metric limits"})
        return refs

    def run(self, output_path: Path, limit: int | None = None, only_cases: set[str] | None = None) -> list[dict[str, str]]:
        if self.trace_path.exists():
            self.trace_path.unlink()
        requests = self.dataset.requests
        if only_cases:
            requests = [r for r in requests if r.get("case_id") in only_cases]
        if limit is not None:
            requests = requests[:limit]
        rows = [self.run_case(request) for request in requests]
        with output_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        self.client.cleanup_uploaded_videos()
        self.write_usage_report()
        return rows

    def write_usage_report(self) -> None:
        input_rate = finite_number(__import__("os").environ.get("OPENAI_INPUT_USD_PER_MILLION"))
        output_rate = finite_number(__import__("os").environ.get("OPENAI_OUTPUT_USD_PER_MILLION"))
        cost = None
        if input_rate is not None and output_rate is not None:
            cost = (self.usage["input_tokens"] * input_rate + self.usage["output_tokens"] * output_rate) / 1_000_000
        count = max(1, self.usage["decision_calls"])
        lines = [
            "# Model usage report",
            "",
            f"- Model: `{self.client.model}`",
            f"- Decision calls: {self.usage['decision_calls']}",
            f"- Input tokens: {self.usage['input_tokens']}",
            f"- Output tokens: {self.usage['output_tokens']}",
            f"- Total tokens: {self.usage['total_tokens']}",
            f"- Average tokens per request with a model call: {self.usage['total_tokens'] / count:.2f}",
        ]
        if cost is None:
            lines.append("- Estimated cost: not calculated; set `OPENAI_INPUT_USD_PER_MILLION` and `OPENAI_OUTPUT_USD_PER_MILLION` for the selected model.")
        else:
            lines.append(f"- Estimated cost: ${cost:.6f}")
            lines.append(f"- Estimated cost per model request: ${cost / count:.6f}")
        (self.repo_root / "code" / "evaluation" / "usage_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    import argparse
    import os

    parser = argparse.ArgumentParser(description="Generate campaign plans from the supplied case evidence.")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    parser.add_argument("--limit", type=int, default=None, help="Process only the first N requests (for development).")
    parser.add_argument("--case-id", action="append", help="Process a selected case ID; may be repeated.")
    parser.add_argument("--no-llm", action="store_true", help="Use deterministic routing and templated explanations only.")
    parser.add_argument("--force-llm", action="store_true", help="Route every processed case to the LLM.")
    args = parser.parse_args()
    repo_root = args.repo_root.resolve()
    output_path = args.output or (repo_root / "output.csv")
    agent = CampaignAgent(repo_root, allow_llm=not args.no_llm, force_llm=args.force_llm)
    rows = agent.run(output_path, args.limit, set(args.case_id) if args.case_id else None)
    print(f"Wrote {len(rows)} plans to {output_path}")
    if not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY is not set; LLM-routed cases used the deterministic fallback.")


if __name__ == "__main__":
    main()
