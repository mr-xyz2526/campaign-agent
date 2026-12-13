"""One read-only, date-bounded view per case. No global report indexes."""
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import date
from decimal import Decimal as D, ROUND_HALF_EVEN


def decimal(x):
    v = D(str(x))
    if not v.is_finite():
        raise ValueError("nonfinite number")
    return v


def cents(x):
    v = decimal(x) * 100
    if v < 0 or v != int(v):
        raise ValueError("negative or fractional cents")
    return int(v)


def display(x):
    return float(decimal(x).quantize(D(".01"), rounding=ROUND_HALF_EVEN))


def latest(rows, *keys):
    seen = {}
    for r in rows:
        k = tuple(r[x] for x in keys)
        if k not in seen or r["reported_on"] > seen[k]["reported_on"]:
            seen[k] = r
    return list(seen.values())


def lookup(folder, r):
    day = date.fromisoformat(r["as_of"]).isoformat()
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        db.row_factory = sqlite3.Row
        for table in ("ads", "case_scopes", "delivery_report", "outcome_reports", "secondary_reports",
                      "video_segment_metrics", "ab_tests", "ad_limits"):
            db.execute(f"ATTACH DATABASE ? AS db_{table}", ((folder / (table+".sqlite")).resolve().as_uri()+"?mode=ro",))
        db.execute("PRAGMA query_only=ON")

        def rows(sql, *args):
            return [dict(x) for x in db.execute(sql, args)]

        peers = bool(re.search(r"peer|competitor|benchmark|borrow|rival", r["question"], re.I))
        scopes = rows("SELECT * FROM case_scopes WHERE case_id=? OR (case_id IS NULL AND ?)",
                      r["case_id"], peers)
        ads = rows("SELECT * FROM ads WHERE campaign_id=? AND (ad_source='campaign' OR ?)",
                   r["campaign_id"], peers)
        deliveries = rows("""SELECT d.* FROM delivery_report d JOIN case_scopes s USING(scope_id)
            JOIN ads a USING(ad_id) WHERE d.delivery_date<=? AND a.campaign_id=? AND
            ((s.case_id=? AND a.ad_source='campaign') OR
             (? AND s.case_id IS NULL AND a.ad_source='peer')) ORDER BY delivery_id""",
                          day, r["campaign_id"], r["case_id"], peers)
        ids = [d["delivery_id"] for d in deliveries]
        evidence = {}
        for table in ("outcome_reports", "secondary_reports", "video_segment_metrics", "ab_tests"):
            evidence[table] = rows(f"""SELECT * FROM {table} WHERE reported_on<=?
                AND delivery_id IN ({','.join('?' for _ in ids) or 'NULL'}) ORDER BY reported_on,delivery_id""",
                                    day, *ids)
        limits = rows("""SELECT l.* FROM ad_limits l JOIN case_scopes s USING(scope_id)
            WHERE s.case_id=? AND l.reported_on<=? AND l.effective_on<=?
            ORDER BY effective_on,reported_on,limit_id""", r["case_id"], day, day)
    return dict(scopes=scopes, ads=ads, deliveries=deliveries, limits=limits, **evidence)


def status(records, field, size, dimension):
    if not records:
        return "unavailable"
    if any(x[field] is None and x.get("settles_on") for x in records):
        return "pending"
    if len(records) != size or len({x[dimension] for x in records}) != 1:
        return "partial_window"
    if any(x[field] is None for x in records):
        return "unavailable"
    return "confirmed"


def unit_value(r, ad, limit):
    text = r["question"]
    match = re.search(r"\$([\d.]+)\s*(?:per qualifying \w+ )?for "+re.escape(ad)+r"\b", text)
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", text)
    if match and not any(d > r["as_of"] for d in dates):
        return decimal(match[1])
    term = re.search(r"\$(\d+(?:\.\d+)?) per (?:qualifying|retained|eligible|fulfilled)", limit.get("reason",""), re.I)
    if term:
        return decimal(term[1])
    return decimal(r["outcome_value_usd"]) if r["outcome_value_usd"] else None


def measure(r, deliveries, data, unit):
    ids = {x["delivery_id"] for x in deliveries}
    spend = sum(decimal(x["spend_usd"]) for x in deliveries)
    outcomes = latest([x for x in data["outcome_reports"] if x["delivery_id"] in ids
                       and x["event"] == r["success_event"] and x["stage"] == "outcome" and
                       ("signed seven-day reconciliation" not in r["question"].lower() or
                        (x["measurement_definition"] or "").lower().startswith("signed seven-day reconciliation"))], "delivery_id")
    rates = latest([x for x in data["secondary_reports"] if x["delivery_id"] in ids
                    and x["metric"] == r["secondary_metric"]], "delivery_id")
    # Reconciliation updates a count within the same retained-order definition.
    outcomes=[dict(x,measurement_definition=None) if
              (x["measurement_definition"] or "").startswith("Signed return reconciliation.")
              and r["success_event"].startswith("retained_") else x for x in outcomes]
    ps = status(outcomes, "count", len(ids), "measurement_definition")
    n = sum(x["count"] for x in outcomes) if ps == "confirmed" else None
    goal = r["objective"]
    value = None
    if n is not None:
        if goal == "cost_per_outcome" and n:
            value = spend / n
        elif goal == "max_confirmed_outcomes":
            value = D(n)
        elif goal == "net_value" and unit is not None:
            value = (unit - decimal(r["incentive_cost_usd"] or 0))*n - spend
        if value is None:
            ps = "unavailable"
    ss = status(rates, "numerator", len(ids), "window_days")
    den = sum(x["denominator"] for x in rates) if rates and all(
        x["denominator"] is not None for x in rates) else None
    num = sum(x["numerator"] for x in rates) if ss == "confirmed" else None
    if ss == "confirmed" and (not den or any(not x["denominator"] for x in rates)):
        ss = "unavailable"
    op, bound = r["secondary_operator"], decimal(r["secondary_limit_pct"])
    if op not in ("<=", ">=") or not 0 <= bound <= 100:
        raise ValueError("invalid secondary constraint")
    passed = rate = None
    if ss == "confirmed":
        rate = display(D(num*100)/den)
        passed = num*100 <= bound*den if op == "<=" else num*100 >= bound*den
    return dict(spend_usd=float(spend), qualifying_outcomes=n,
                primary=dict(name=goal, value=display(value) if value is not None else None,
                             unit="count" if goal=="max_confirmed_outcomes" else "USD", status=ps),
                secondary=dict(name=r["secondary_metric"], value=rate, unit="percent", status=ss,
                               operator=op, limit=float(bound), meets_limit=passed,
                               numerator=num, denominator=den)), value


def context(folder, r):
    data = lookup(folder, r)
    campaign = r["campaign_id"]
    briefs = [(p, p.read_text(encoding="utf8")) for p in sorted((folder/"campaign_briefs").glob("*.md"))]
    path, brief = next((p,t) for p,t in briefs if f"Campaign ID** `{campaign}`" in t)
    goal = re.search(r"Primary metric\*\* (.*)", brief)[1]
    default = "cost_per_outcome" if goal.startswith("Cost") else (
        "net_value" if "contribution" in goal else "max_confirmed_outcomes")
    total, allowance = [cents(x) for x in re.findall(r"USD ([\d.]+)\b", brief)[:2]]
    if cents(r["budget_usd"]) > total:
        raise ValueError("request exceeds campaign budget")
    override = default != r["objective"]
    allowed = not override or bool(re.search(
        {"net_value":r"contribution|net value", "max_confirmed_outcomes":r"more |most |maximize|largest|highest",
         "cost_per_outcome":r"cost per"}[r["objective"]],r["question"],re.I))
    sources = {f"{path.name}#success-criteria":goal, f"{path.name}#budget":brief.split("## Budget")[-1].strip()}
    ads = {a["ad_id"]:a for a in data["ads"]}
    scopes = {s["scope_id"]:s for s in data["scopes"]}
    limits = {(x["ad_id"],x["scope_id"]):x for x in data["limits"]}
    groups = defaultdict(list)
    for d in data["deliveries"]:
        groups[d["ad_id"],d["scope_id"]].append(d)
    candidates = {}
    for (ad, sid), ds in groups.items():
        a, s, lim = ads[ad], scopes[sid], limits.get((ad,sid),{})
        unit = unit_value(r,ad,lim)
        metrics, value = measure(r,ds,data,unit)
        k = (ad,sid)
        ids = [x["delivery_id"] for x in ds]
        history = {t:[x for x in data[t] if x["delivery_id"] in ids] for t in
                   ("outcome_reports","secondary_reports","video_segment_metrics")}
        history["video_segment_metrics"] = latest(history["video_segment_metrics"],"delivery_id",
                                                  "segment_start_ms","segment_end_ms")
        cap = min(cents(x) for x in (s["max_spend_usd"],lim.get("max_spend_usd"),r["budget_usd"]) if x is not None)
        capacity = lim.get("remaining_capacity")
        if capacity is not None:
            if not capacity or not metrics["qualifying_outcomes"]:
                cap = 0
            else:
                cap = min(cap,cents(metrics["spend_usd"])*capacity//metrics["qualifying_outcomes"])
        eligible = allowed and s["eligible"]==1 and a["ad_source"]=="campaign" and bool(
            metrics["secondary"]["meets_limit"] and value is not None and metrics["qualifying_outcomes"]
            and (value>0 or r["objective"]=="cost_per_outcome"))
        candidates[k] = dict(ad=a, scope=s, limit=lim, deliveries=ds, metrics=metrics,
                             cap=cap, eligible=eligible, unit=unit, value=value, **history)
        sources[ad] = f"{a['brand']} {a['ad_source']} creative and CTA"
        sources[sid] = f"{s['region']} {s['audience']}, eligibility {s['eligible']}, scope cap {s['max_spend_usd']}"
        if lim:
            sources[lim["limit_id"]] = f"{ad} {sid} effective {lim['effective_on']}. {lim['reason']}"
        for d in ds:
            sources[d["delivery_id"]] = f"{ad} {sid} on {d['delivery_date']}, spend USD {d['spend_usd']}"
        for t, records in history.items():
            for x in records:
                desc = x.get("event") or x.get("metric") or f"{x.get('segment_start_ms')}-{x.get('segment_end_ms')} ms"
                sources[x.get("report_id") or x["segment_report_id"]] = f"{x['delivery_id']} {desc} reported {x['reported_on']}"
    for x in data["ab_tests"]:
        sources[x["comparison_id"]] = "Recorded arms " + ", ".join(
            z["arm_id"]+" "+z["delivery_id"] for z in data["ab_tests"] if z["comparison_id"]==x["comparison_id"])
    from constraints import constraints
    ctx = dict(request=r, brief=brief, override=override, allowed=allowed, allowance=allowance,
                candidates=candidates, sources=sources, data=data)
    ctx["rules"]=constraints(ctx)
    return ctx
