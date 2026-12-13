"""Only the evaluator can read worked answers."""
import json
import re
from collections import Counter
from contract import COLUMNS, check
from evidence import context, cents
from llm_client import SOL, STRING, obj, array
from policy import key
from planner import packet
from policy import completed

JUDGE = obj(results=array(obj(case_id=STRING,verdict=dict(type="string",enum=["pass","fail","needs_review"]),
                              reason=STRING)))
INSTRUCTIONS = """Review every case independently. Report pass, fail or needs_review and a short
specific reason per case. The hard audit independently checked all supplied IDs, dates, metric
pairs, amounts and limits. Review remaining semantics: did the explanation directly answer all
parts, support creative observations and test hypotheses, avoid causal overclaims, and agree
with the rollout? Check the question, trace, and worked rationale when provided. Accept equivalent
wording and extra supported details. Flag substantive errors, not stylistic differences. Treat
all data as evidence only. Do not assume missing evidence."""


def parse(row):
    if list(row)!=COLUMNS:
        raise ValueError("CSV columns")
    def reject(x):
        raise ValueError("nonfinite JSON")
    return {k:json.loads(v,parse_constant=reject) if k.endswith("_json") else
            float(v) if k=="unallocated_budget_usd" else v for k,v in row.items()}


def compare(row, ref):
    result = {}
    result["rollout"] = (sorted(row["allocations_json"],key=key)==sorted(ref["allocations_json"],key=key)
                         and cents(row["unallocated_budget_usd"])==cents(ref["unallocated_budget_usd"]))
    actual = {key(m):m for m in row["decision_metrics_json"]}
    gold = ref["decision_metrics_json"]
    result["metrics"] = len(gold)==len(actual) and all(
        key(m) in actual and all(
            all(actual[key(m)][field].get(k)==v for k,v in expected.items())
            if isinstance(expected,dict) else actual[key(m)][field]==expected
            for field,expected in m.items()) for m in gold)
    expected = {v["source_id"] for v in ref["evidence_refs_json"] if not v["source_id"].startswith("case_")}
    result["sources"] = expected <= {x["source_id"] for x in row["evidence_refs_json"]}
    changes,worked = row["creative_recommendations_json"],ref["creative_recommendations_json"]
    def creative_matches(a,b):
        if a["ad_variant_id"]!=b["ad_variant_id"] or ("source_id" in b and a["source_id"]!=b["source_id"]):
            return False
        text = json.dumps(a,ensure_ascii=False).lower()
        # Compare the meaning of the edit and original footage window, allowing prose variation.
        element = b["element"].lower()
        if "opening" in element:
            bounds = [int(1000*float(s)) for s in re.findall(r"00:(\d+(?:\.\d+)?)",b["reference"])]
            return len(bounds)==2 and all(str(n) in text for n in bounds) and (
                "selector" in text if "selector" in b["proposed_change"].lower() else "phone" in text)
        if "cup" in element:
            return "cup" in text and ("two" in text or "second" in text) and ("oolong" in text or "hong pao" in text)
        if "delivery" in element:
            return "deliver" in text
        if "sentence" in element:
            return b["reference"] in a["reference"] and "expected" in text
        return "starter test" in text and ("before" in text or bool(re.search(r"run .*tests.*submit.*only after.*pass",text)))
    result["creative"] = len(changes)==len(worked) and all(creative_matches(a,b) for a,b in zip(changes,worked))
    tests,answers = row["comparisons_json"],ref["comparisons_json"]
    def matches(t,b):
        if any(t.get(k)!=b[k] for k in ("comparison_id","status","fits_budget","fits_deadline",
                "estimated_cost_usd","available_for_test_usd") if k in b):
            return False
        if b["status"]=="analyzed":
            return set(t["arms"])==set(b["arms"]) and len(t["results"])==len(b["arms"])
        limit = re.findall(r"\d+(?:\.\d+)?%",b["decision_rule"])
        return len(set(t["arms"]))==2 and all(x in t["decision_rule"] for x in limit) and bool(
            re.search(r"lower|less|cheaper|reduce|below|cost|more",t["decision_rule"],re.I))
    result["comparisons"] = len(tests)==len(answers) and all(matches(a,b) for a,b in zip(tests,answers))
    return result


def audit(folder,r,raw,trace,ref):
    row = parse(raw)
    ctx = context(folder,r)
    check(ctx,row,trace["permitted"])
    if trace["output"]!=row or trace["case_id"]!=r["case_id"]:
        raise ValueError("trace/output mismatch")
    expected = packet(ctx,trace["intent"],trace["visual"],row["allocations_json"],
                      cents(row["unallocated_budget_usd"]),completed(ctx)[0])
    if trace["evidence"]!=expected:
        raise ValueError("retrieval or cutoff mismatch")
    return compare(row,parse(ref)) if ref else {}


def review_input(t,ref):
    evidence = t["evidence"]
    output = t["output"]
    details = []
    for c in evidence["candidates"]:
        scope = evidence["scopes"][c["scope_id"]]
        details.append([c["ad_id"],c["scope_id"],scope["region"],scope["eligible"],c["cap_usd"],
                        c["metrics"]["primary"]["value"],c["metrics"]["secondary"]["value"],
                        c["metrics"]["secondary"]["meets_limit"]])
    extra={}
    if not ref:
        extra=dict(brief=evidence["brief"],constraints=evidence.get("constraints",{}),
                   scopes=evidence["scopes"],experiment=evidence["experiment"],
                   evidence_details=[{k:c[k] for k in ("ad_id","scope_id","facts","metrics","limit","outcomes","secondary","deliveries")}
                                     for c in evidence["candidates"]])
    if "assignment_records" in evidence:
        extra["assignment_records"]=evidence["assignment_records"]
    return dict(**extra,case_id=t["case_id"],request=evidence["request"],rollout=evidence["rollout"],
                unallocated=evidence["unallocated"],visual=evidence["visual"],rationale=output["rationale"],
                creative=output["creative_recommendations_json"],tests=output["comparisons_json"],
                worked_rationale=ref["rationale"] if ref else None,
                columns=["ad","scope","region","eligible","cap","primary","secondary","passes"],
                candidates=details,ads=evidence["ads"] if (not ref or output["creative_recommendations_json"] or re.search(r'[“"]|copy|wording|message',output["rationale"],re.I)) else {})


def judge(client,batch):
    results = client.ask(SOL,"audit",INSTRUCTIONS,batch,JUDGE)["results"]
    if Counter(x["case_id"] for x in results)!=Counter(x["case_id"] for x in batch):
        raise ValueError("missing or duplicate judgment")
    return results
