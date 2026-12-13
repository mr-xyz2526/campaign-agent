"""Closed schemas for the parsed values of every CSV cell."""
from jsonschema import Draft202012Validator
from llm_client import STRING, BOOL, array, obj
from planner import CREATIVE, DESIGN, creative_source
from policy import key, verify, completed, feasibility

NUM = dict(type="number", minimum=0)
OPTION = dict(type=["number","null"])
COUNT = dict(type=["integer","null"],minimum=0)
SCOPE = obj(scope_id=STRING)
BASE = dict(name=STRING, value=OPTION, unit=STRING,
            status=dict(enum=["confirmed","unavailable","pending","partial_window","projected"]))
MEASURES = dict(spend_usd=NUM,qualifying_outcomes=COUNT,primary=obj(**BASE),
                secondary=obj(**BASE,operator=dict(enum=["<=",">="]),limit=NUM,
                              meets_limit=dict(type=["boolean","null"]),numerator=COUNT,denominator=COUNT))
RESULT = obj(arm_id=STRING,delivery_ids=array(STRING),**MEASURES)
ANALYZED = obj(status=dict(const="analyzed"),comparison_id=STRING,arms=array(STRING),
               varied=array(STRING),held_fixed=array(STRING),finding=STRING,results=array(RESULT))
PROPOSALS = [obj(status=dict(const="proposed"),comparison_id=dict(type="null"),
                 **DESIGN["properties"],**cost,**timing)
             for cost in ({},dict(estimated_cost_usd=NUM,available_for_test_usd=NUM,
                                  fits_budget=BOOL,per_arm_affordable_usd=NUM,surplus_usd=dict(type="number")))
             for timing in ({},dict(ready_on=STRING,fits_deadline=BOOL))]
SLOT = dict(slot=STRING,estimated_cost_usd=NUM,available_for_test_usd=NUM,
            fits_budget=BOOL,fits_deadline=BOOL,ready_on=STRING,delivery_days=COUNT,
            review_days=COUNT,required_per_arm=COUNT,available_per_arm=COUNT,fits_capacity=BOOL)
PROPOSALS.append(obj(status=dict(const="proposed"),comparison_id=dict(type="null"),
                     **DESIGN["properties"],**SLOT,alternatives=array(obj(**SLOT))))
BOUNDS=obj(best_pct=NUM,worst_pct=NUM,tolerable_additional=COUNT,unresolved=COUNT,authorized=BOOL)
PLACEMENT=dict(ad_variant_id=STRING,scope=SCOPE,**MEASURES)
ROW = obj(case_id=STRING,
          allocations_json=array(obj(ad_variant_id=STRING,scope=SCOPE,allocation_usd=NUM)),
          unallocated_budget_usd=NUM,
          decision_metrics_json=array(dict(oneOf=[obj(**PLACEMENT),obj(**PLACEMENT,uncertainty_bounds=BOUNDS)])),
          creative_recommendations_json=array(CREATIVE),
          comparisons_json=array(dict(oneOf=[ANALYZED,*PROPOSALS])),
          evidence_refs_json=array(obj(source_id=STRING,detail=STRING)), rationale=STRING)
COLUMNS = ROW["required"]
validator = Draft202012Validator(ROW)


def metrics(ctx):
    if "packages" in ctx["rules"]:
        from constraints import best
        p=best(ctx)
        if p:
            rate=100*p["uninstalls"]/p["installs"]
            limit=float(ctx["request"]["secondary_limit_pct"])
            return [dict(ad_variant_id=x["ad"],scope=dict(scope_id=x["scope"]),
                         spend_usd=x["cost_cents"]/100,qualifying_outcomes=x["orders"],
                         primary=dict(name="max_confirmed_outcomes",value=x["orders"],unit="count",status="projected"),
                         secondary=dict(name=ctx["request"]["secondary_metric"]+"_rollout",value=round(rate,2),
                                        unit="percent",status="projected",operator="<=",limit=limit,
                                        meets_limit=rate<=limit,numerator=p["uninstalls"],denominator=p["installs"]))
                    for x in p["legs"]]
    from constraints import routing_bounds
    return [dict(ad_variant_id=a,scope=dict(scope_id=s),**c["metrics"],
                 **({"uncertainty_bounds":bounds} if (bounds:=routing_bounds(ctx["request"],c)) else {}))
            for (a,s),c in ctx["candidates"].items() if c["scope"]["eligible"]==1]


def check(ctx,row,permitted=None):
    validator.validate(row)
    if row["case_id"]!=ctx["request"]["case_id"]:
        raise ValueError("case mismatch")
    verify(ctx,row["allocations_json"],row["unallocated_budget_usd"],permitted)
    if row["decision_metrics_json"]!=metrics(ctx):
        raise ValueError("metrics differ from cutoff records")
    refs = row["evidence_refs_json"]
    if len(refs)!=len(ctx["sources"]) or {x["source_id"]:x["detail"] for x in refs}!=ctx["sources"]:
        raise ValueError("missing or unsupported evidence")
    for z in row["creative_recommendations_json"]:
        if not creative_source(ctx,z):
            raise ValueError("unverified creative source")
    for ref, matches in ctx["rules"].get("peer_matches",{}).items():
        if not matches and f"{ref} is unsuitable as a quantitative benchmark" not in row["rationale"]:
            raise ValueError("unsupported peer benchmark")
    tests = row["comparisons_json"]
    if [x for x in tests if x["status"]=="analyzed"]!=completed(ctx)[0]:
        raise ValueError("completed comparison differs from arm evidence")
    for x in tests:
        if x["status"]=="proposed":
            fields = {k:v for k,v in x.items() if k not in DESIGN["required"]+["comparison_id","status"]}
            if fields!=feasibility(ctx,round(row["unallocated_budget_usd"]*100)):
                raise ValueError("test economics or timeline")
            if len(set(x["arms"]))!=2 or not x["varied"] or not x["held_fixed"]:
                raise ValueError("incomplete design")
