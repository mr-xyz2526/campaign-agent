"""Request terms are extracted before allocation and rechecked on output."""
import re
from itertools import combinations
from evidence import cents, decimal


def terms(r):
    q = r["question"]
    minimum = re.search(r"at least (\d+) confirmed outcomes", q, re.I)
    group = re.search(r"shared cap covers ([^.]+) together", q, re.I)
    caps = re.findall(r"shared cap published and effective on ([\d-]+) (?:was|is) \$?(\d+(?:\.\d+)?)\s*(units?|outcomes?)?", q, re.I)
    result = {"minimum": int(minimum[1]) if minimum else 1}
    simple = re.search(r"(?:shared|group) cap (?:of )?\$?(\d+(?:\.\d+)?)\s*(units?|outcomes?)? (?:across|for|covers) ([^.]+)",q,re.I)
    if simple:
        group = re.search(r"(ad_\d+.*)",simple[3])
        if not group:
            raise ValueError("missing shared cap members")
        caps.append((r["as_of"],simple[1],simple[2] or ""))
    if group:
        ads = re.findall(r"ad_\d+", group[1])
        day, amount, unit = max((x for x in caps if x[0] <= r["as_of"]),
                                key=lambda x:x[0], default=(None, "0", ""))
        if len(ads)<2:
            raise ValueError("incomplete shared group")
        result.update(group=ads, day=day, volume=bool(unit),
                      ceiling=int(amount) if unit else cents(amount))
    return result


def language(c):
    body = c["ad"]["ad_copy"] or ""
    script = "te" if re.search(r"[\u0c00-\u0c7f]",body) else (
        "en" if re.search("[a-zA-Z]",body) else "unknown")
    if re.search(r"\b(?:prueba|comparte|enlace|cliente)\b",body,re.I):
        script="es"
    return script, (c["scope"]["language"] or "").split("-")[0].lower()


def routing_bounds(r,c):
    q=r["question"]
    if "worst-case rate" not in q or language(c)!=("es","es"):
        return None
    cohort=re.search(r"fixed (\d+)-checkout cohort",q)
    audit=re.search(r"records (\d+) misroutes among the (\d+) adjudicated",q)
    secondary=c["metrics"]["secondary"]
    if not audit or not cohort or secondary["status"]!="pending":
        return None
    n=int(cohort[1])
    count,done=map(int,audit.groups())
    if not 0<=count<=done<=n or not n or n!=secondary["denominator"] or "at most one misroute" not in q:
        raise ValueError("invalid cohort")
    maximum=int(decimal(r["secondary_limit_pct"])*n/100)
    return dict(best_pct=100*count/n,worst_pct=100*(count+n-done)/n,
                tolerable_additional=max(0,maximum-count),unresolved=n-done,
                authorized=count+n-done<=maximum)


def constraints(ctx):
    r, candidates = ctx["request"], ctx["candidates"]
    rule = terms(r)
    notes = " ".join(c["limit"].get("reason","") for c in candidates.values())
    target = re.search(r"(?:only the |requires .*? in |only |must use )(English|Telugu)\b", notes+" "+r["question"],re.I)
    if target or re.search("Telugu|approved language",r["question"],re.I):
        required = {"english":"en","telugu":"te"}[target[1].lower()] if target else None
        rule["languages"] = {}
        for (ad,s),c in candidates.items():
            body,audience = language(c)
            rule["languages"][ad+"/"+s] = [body,audience]
            if required and (body!=required or ('audience language' in r['question'].lower() and audience!=required)):
                c["eligible"]=False
        rule["required_language"]=required
    for (a,s),c in candidates.items():
        bounds=routing_bounds(r,c)
        if bounds:
            rule["routing_bounds"]=dict(ad=a,**bounds)
            c["eligible"]=bool(bounds["authorized"] and ctx["allowed"] and c["scope"]["eligible"]==1
                               and c["ad"]["ad_source"]=="campaign" and c["metrics"]["primary"]["status"]=="confirmed")
        if (c["metrics"]["qualifying_outcomes"] or 0)<rule["minimum"]:
            c["eligible"]=False
        if c["ad"]["ad_source"]=="peer":
            for d in c["deliveries"]:
                if d["delivery_id"] in r["question"]:
                    rule.setdefault("peer_matches",{})[d["delivery_id"]]=[
                        f"{ad}/{sid}" for (ad,sid),other in candidates.items()
                        if other["ad"]["ad_source"]=="campaign" and other["scope"]["eligible"]
                        and comparable(c,other,r)]
    if "bundle overlaps" in r["question"]:
        rule["packages"]=packages(ctx)
    return rule


def comparable(a,b,r):
    def signature(c):
        ids={d["delivery_id"] for d in c["deliveries"]}
        def values(rows,field):
            latest={}
            for x in sorted(rows,key=lambda x:x["reported_on"]):
                latest[x["delivery_id"]]=x[field]
            return set(latest.values()) if set(latest)==ids else set()
        return (values([x for x in c["outcome_reports"] if x["event"]==r["success_event"]
                        and x["stage"]=="outcome"],"measurement_definition"),
                values([x for x in c["secondary_reports"] if x["metric"]==r["secondary_metric"]],"window_days"))
    sig=signature(a)
    return (all(a["scope"][k]==b["scope"][k] for k in
                ("country","region","audience","platform","channel","language","device","os","age_band"))
            and all(len(v)==1 and None not in v for v in sig) and sig==signature(b)
            and all(c["metrics"][k]["status"]=="confirmed" for c in (a,b) for k in ("primary","secondary")))


def packages(ctx):
    r=ctx["request"]
    q=r["question"]
    singles=re.findall(r"spend \$(\d+) on (ad_\d+) in (\w+) for (\d+) qualifying orders from (\d+) installs with (\d+) expected uninstall",q)
    bundle=re.findall(r"\$(\d+) on (\w+) (ad_\d+) for (\d+)",q)
    rates={market:(int(installs),int(lost)) for lost,installs,market in
           re.findall(r"(\d+)(?: uninstalls?)? from (\d+) (\w+) installs",q)}
    if len(singles)!=2 or len(bundle)!=2 or len(rates)!=2:
        raise ValueError("incomplete booking terms")
    def leg(cost,ad,market,n,den,num):
        sid,=[s for (a,s),c in ctx["candidates"].items() if a==ad and c["scope"]["region"]==market]
        return dict(ad=ad,scope=sid,cost_cents=cents(cost),orders=int(n),installs=int(den),uninstalls=int(num))
    standalone=[leg(*x) for x in singles]
    options=[list(combo) for size in (1,2) for combo in combinations(standalone,size)]
    options.append([leg(cost,ad,m,n,*rates[m]) for cost,m,ad,n in bundle])
    local=re.search(r"(\d+)% uninstall cap in every funded market",q)
    results=[]
    for legs in options:
        cost=sum(x["cost_cents"] for x in legs)
        den=sum(x["installs"] for x in legs)
        num=sum(x["uninstalls"] for x in legs)
        valid=cost<=cents(r["budget_usd"]) and den>0 and num*100<=decimal(r["secondary_limit_pct"])*den
        for x in legs:
            c=ctx["candidates"][x["ad"],x["scope"]]
            valid=valid and ctx["allowed"] and c["scope"]["eligible"]==1 and c["ad"]["ad_source"]=="campaign" and x["cost_cents"]<=c["cap"] and x["installs"]>0
            capacity=c["limit"].get("remaining_capacity")
            if capacity is not None and x["orders"]>capacity or local and 100*x["uninstalls"]>int(local[1])*x["installs"]:
                valid=False
        results.append(dict(legs=legs,cost_cents=cost,orders=sum(x["orders"] for x in legs),
                            installs=den,uninstalls=num,valid=valid))
    return results


def best(ctx):
    return max((p for p in ctx["rules"]["packages"] if p["valid"]),
               key=lambda p:(p["orders"],-p["cost_cents"]),default=None)
