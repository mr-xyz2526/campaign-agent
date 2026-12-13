"""Rollout amounts are integer cents. Test money never enters the rollout ledger."""
import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D
from evidence import cents, decimal, display, measure


def key(item):
    return item["ad_variant_id"],item["scope"]["scope_id"]


def ranked(ctx, permitted=None):
    r = ctx["request"]
    block = bool(re.search(r"no partial|complete block|full-budget alternatives|at most one(?! misroute)",r["question"],re.I))
    choices = []
    for k,c in ctx["candidates"].items():
        if not c["eligible"] or not c["cap"] or (permitted is not None and k[0] not in permitted):
            continue
        m = c["metrics"]
        spend, count = cents(m["spend_usd"]),m["qualifying_outcomes"]
        if not spend:
            continue
        score = D(count)/spend
        if r["objective"] == "net_value":
            score = c["value"]/spend
        if block:
            quoted = c["limit"].get("max_spend_usd")
            if quoted is None or cents(quoted) != c["cap"]:
                continue
            projected = c["cap"] * count // spend
            if not projected:
                continue
            if r["objective"]=="max_confirmed_outcomes":
                score = D(projected)
            if r["objective"]=="net_value":
                score = (c["unit"]-decimal(r["incentive_cost_usd"] or 0))*projected - decimal(quoted)
            if score<=0:
                continue
        choices.append((-score,k))
    return sorted(choices),block


def allocate(ctx, permitted=None):
    budget = cents(ctx["request"]["budget_usd"])
    rules=ctx["rules"]
    if "packages" in rules:
        from constraints import best
        p=best(ctx)
        if not p:
            return [],budget
        return [dict(ad_variant_id=x["ad"],scope=dict(scope_id=x["scope"]),allocation_usd=x["cost_cents"]/100)
                for x in p["legs"]],budget-p["cost_cents"]
    remaining=D(rules.get("ceiling",0))
    room = {}
    funded = []
    order,block = ranked(ctx,permitted)
    for _,(ad,sid) in order:
        c = ctx["candidates"][ad,sid]
        cap = c["scope"]["max_spend_usd"]
        room.setdefault(sid,cents(cap) if cap is not None else budget)
        amount = min(budget,room[sid],c["cap"])
        if ad in rules.get("group",[]):
            factor=(D(c["metrics"]["qualifying_outcomes"])/cents(c["metrics"]["spend_usd"])
                    if rules["volume"] else D(1))
            amount=min(amount,int(remaining/factor))
            remaining-=amount*factor
        if amount<=0 or (block and amount!=c["cap"]):
            continue
        funded.append(dict(ad_variant_id=ad,scope=dict(scope_id=sid),allocation_usd=amount/100))
        room[sid] -= amount
        budget -= amount
        if block or not budget:
            break
    return funded,budget


def verify(ctx, allocations, balance, permitted=None):
    from constraints import terms,packages,language,routing_bounds
    rules=terms(ctx["request"])
    if "packages" in ctx["rules"]:
        options=packages(ctx)
        matching=[p for p in options if p["valid"] and
                  [(x["ad"],x["scope"],x["cost_cents"]) for x in p["legs"]]==
                  [(*key(a),cents(a["allocation_usd"])) for a in allocations]]
        if (allocations and not matching or options!=ctx["rules"]["packages"]
                or (allocations,cents(balance))!=allocate(ctx,permitted)):
            raise ValueError("invalid fixed booking")
        return
    group_total=D(0)
    seen, spent = set(),defaultdict(int)
    for a in allocations:
        k = key(a)
        c = ctx["candidates"].get(k)
        n = cents(a["allocation_usd"])
        if not c or k in seen or not c["eligible"] or n<=0 or n>c["cap"]:
            raise ValueError("invalid placement, duplicate or ad cap")
        scope, limit, m = c["scope"],c["limit"],c["metrics"]
        if ctx["rules"].get("required_language") and language(c)[0]!=ctx["rules"]["required_language"]:
            raise ValueError("unapproved body language")
        if (m["qualifying_outcomes"] or 0)<rules["minimum"]:
            raise ValueError("minimum outcomes")
        if k[0] in rules.get("group",[]):
            group_total+=D(n)*m["qualifying_outcomes"]/cents(m["spend_usd"]) if rules["volume"] else n
            if group_total>rules["ceiling"]:
                raise ValueError("shared cap")
        bounded=routing_bounds(ctx["request"],c)
        if (scope["eligible"] != 1 or scope["case_id"] != ctx["request"]["case_id"]
                or c["ad"]["ad_source"] != "campaign"
                or c["ad"]["campaign_id"] != ctx["request"]["campaign_id"]
                or not ctx["allowed"] or m["primary"]["status"] != "confirmed"
                or m["primary"]["name"] != ctx["request"]["objective"]
                or (not (bounded and bounded["authorized"]) and
                    (m["secondary"]["meets_limit"] is not True or m["secondary"]["status"]!="confirmed"))):
            raise ValueError("eligibility or objective")
        capacity = limit.get("remaining_capacity")
        if capacity is not None and (not capacity or n*m["qualifying_outcomes"]>capacity*cents(m["spend_usd"])):
            raise ValueError("fulfillment capacity")
        if limit.get("max_spend_usd") is not None and n>cents(limit["max_spend_usd"]):
            raise ValueError("signed spend cap")
        seen.add(k)
        spent[k[1]] += n
        cap = c["scope"]["max_spend_usd"]
        if cap is not None and spent[k[1]]>cents(cap):
            raise ValueError("aggregate scope cap")
    if sum(spent.values())+cents(balance)!=cents(ctx["request"]["budget_usd"]):
        raise ValueError("budget mismatch")
    if allocations != allocate(ctx,permitted)[0]:
        raise ValueError("objective order or amount differs")


def completed(ctx):
    groups = defaultdict(lambda:defaultdict(list))
    for row in ctx["data"]["ab_tests"]:
        groups[row["comparison_id"]][row["arm_id"]].append(row)
    ds = {x["delivery_id"]:x for x in ctx["data"]["deliveries"]}
    findings,issues = [],[]
    for cid, arms in groups.items():
        ids = [x["delivery_id"] for rows in arms.values() for x in rows]
        if len(arms)<2 or len(ids)!=len(set(ids)) or not set(ids)<=ds.keys():
            issues.append("Incomplete or conflicting assignment "+cid)
            continue
        results, summary = [],[]
        for arm,rows in sorted(arms.items()):
            deliveries = [ds[x["delivery_id"]] for x in rows]
            units = {ctx["candidates"][x["ad_id"],x["scope_id"]]["unit"] for x in deliveries}
            if len(units)>1:
                issues.append("Incompatible contribution terms "+cid)
                break
            m,_ = measure(ctx["request"],deliveries,ctx["data"],units.pop())
            if any(m[field]["status"]=="partial_window" for field in ("primary","secondary")):
                issues.append("Incompatible or incomplete arm windows "+cid)
                break
            p,s = m["primary"],m["secondary"]
            results.append(dict(arm_id=arm,delivery_ids=[x["delivery_id"] for x in deliveries],**m))
            summary.append(f"{arm} spent USD {m['spend_usd']} for {m['qualifying_outcomes']} qualifying outcomes. "
                           f"{p['name']} {p['value']} ({p['status']}), {s['name']} {s['numerator']}/{s['denominator']} "
                           f"({s['value']}%, {s['status']}, meets limit {s['meets_limit']}).")
        else:
            a,b = results[:2]
            if a["spend_usd"]==b["spend_usd"] and a["qualifying_outcomes"] is not None and b["qualifying_outcomes"]:
                diff = a["qualifying_outcomes"]-b["qualifying_outcomes"]
                summary.append(f"First minus second at equal spend is {diff} outcomes ({100*diff/b['qualifying_outcomes']:.2f}%).")
            findings.append(dict(status="analyzed",comparison_id=cid,arms=sorted(arms),
                varied=[arm[0]["changed_element"] for arm in arms.values()],
                held_fixed=list(dict.fromkeys(arm[0]["held_fixed"] for arm in arms.values())),
                finding=" ".join(summary)+" Compare the complete variants unless a single change is isolated.",
                results=results))
    return findings,issues


def signed_test(r, notes, left, allowance):
    """Resolve mutually exclusive test slots without adding them to rollout spend."""
    options = []
    for note in notes:
        start = re.search(r"\d{4}-\d\d-\d\d|(?:January|February|March|April|May|June|July|August|September|October|November|December) \d+",note)
        if not start:
            raise ValueError("missing signed start")
        if start[0][0].isdigit():
            day = date.fromisoformat(start[0])
        else:
            from datetime import datetime
            day = datetime.strptime(start[0]+" "+r["as_of"][:4],"%B %d %Y").date()
        day = max(day,date.fromisoformat(r["as_of"]))
        lag = re.search(r"(\d+|two|one|three) (?:more )?days? after delivery",note)[1]
        review = int(lag) if lag.isdigit() else {"two":2,"one":1,"three":3}[lag]
        quotes = re.findall(r"(Standard|Accelerated) costs \$([\d.]+) total, ([^.]+)",note)
        if quotes:
            for name,cost,terms in quotes:
                n = int(re.search(r"needs (\d+)",terms)[1])
                roster = int(re.search(r"has (\d+)",terms)[1])
                rate = int(re.search(r"(\d+) per arm per day",terms)[1])
                options.append((name,cents(cost),n,roster,rate,day,review))
        else:
            cost = cents(re.search(r"\$(\d+) (?:for each|per) arm",note)[1])*2
            setup = re.search(r"setup is \$(\d+)",note)
            n = int(re.search(r"(?:book|takes) (\d+)",note)[1])
            roster = int(re.search(r"(\d+) available per arm",note)[1])
            rate = int(re.search(r"(\d+) (?:assigned )?per arm (?:per|each) day",note)[1])
            options.append(("signed",cost+(cents(setup[1]) if setup else 0),n,roster,rate,day,review))
    results = []
    for name,cost,n,roster,rate,start,lag in options:
        days = (n+rate-1)//rate
        ready = start+timedelta(days=days+lag)
        results.append(dict(slot=name,estimated_cost_usd=cost/100,available_for_test_usd=left/100,
                       fits_budget=cost<=min(left,allowance),fits_deadline=ready.isoformat()<=r["decision_deadline"],
                       ready_on=ready.isoformat(),delivery_days=days,review_days=lag,
                       required_per_arm=n,available_per_arm=roster,fits_capacity=roster>=n))
    def priority(x):
        return (x["fits_capacity"] and x["fits_deadline"] and x["fits_budget"],
                x["fits_capacity"],x["fits_deadline"],x["required_per_arm"])
    best = max(results,key=priority)
    return dict(**best, alternatives=[x for x in results if x is not best])


def feasibility(ctx, left):
    r = ctx["request"]
    text = r["question"]
    signed = sorted({c["limit"].get("reason","") for c in ctx.get("candidates",{}).values()
                     if "day zero" in c["limit"].get("reason","").lower()})
    if signed:
        return signed_test(r,signed,left,ctx["allowance"])
    price = re.search(r"\$(\d+(?:\.\d+)?)(?: of media)?(?:-| )(?:for each|per|each)[- ]arm", text,re.I)
    result = {}
    if price:
        fees = sum(cents(x) for x in re.findall(r"\$(\d+(?:\.\d+)?) (?:one-time )?(?:setup |production |creative )?fee",text,re.I))
        cost = 2*cents(price[1])+fees
        available = min(left,ctx["allowance"])
        result.update(estimated_cost_usd=cost/100,available_for_test_usd=left/100,
                      fits_budget=cost<=available,per_arm_affordable_usd=max(0,available-fees)//2/100,
                      surplus_usd=(available-cost)/100)
    days = re.findall(r"(\d+) (?:calendar )?days? (?:of |for |to )?(?:delivery|reporting|settlement|report|settle)",text,re.I)
    if len(days)>=2:
        ready = date.fromisoformat(r["as_of"])+timedelta(days=sum(map(int,days)))
        result.update(ready_on=ready.isoformat(),fits_deadline=ready.isoformat()<=r["decision_deadline"])
    return result
