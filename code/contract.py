"""Closed schemas for the parsed values of every CSV cell."""
from jsonschema import Draft202012Validator
from llm_client import STRING, BOOL, array, obj
from planner import CREATIVE, DESIGN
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
ROW = obj(case_id=STRING,
          allocations_json=array(obj(ad_variant_id=STRING,scope=SCOPE,allocation_usd=NUM)),
          unallocated_budget_usd=NUM,
          decision_metrics_json=array(obj(ad_variant_id=STRING,scope=SCOPE,**MEASURES)),
          creative_recommendations_json=array(CREATIVE),
          comparisons_json=array(dict(oneOf=[ANALYZED,*PROPOSALS])),
          evidence_refs_json=array(obj(source_id=STRING,detail=STRING)), rationale=STRING)
COLUMNS = ROW["required"]
validator = Draft202012Validator(ROW)


def metrics(ctx):
    return [dict(ad_variant_id=a,scope=dict(scope_id=s),**c["metrics"])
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
        ad = z["ad_variant_id"]
        if not any((ad is None or ad==a) and (z["source_id"]==a or any(
                x["segment_report_id"]==z["source_id"] for x in c["video_segment_metrics"]))
                   for (a,s),c in ctx["candidates"].items()):
            raise ValueError("unverified creative source")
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
