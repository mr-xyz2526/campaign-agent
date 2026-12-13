"""Offline request regression tests and optional generated-artifact checks."""
import json
import re
import pytest
from campaign_agent import ROOT, read, locations
from evidence import context, cents
from policy import allocate, verify
from contract import metrics, check
from constraints import comparable, best, language
from evaluation.review import audit, parse

DATA=ROOT/"dataset"
ROWS=read(DATA/"marketing_requests.csv")
SAMPLES=read(DATA/"sample_marketing_requests.csv")
GOLD={r["case_id"]:parse(r) for r in read(DATA/"sample_output.csv")}
MIN=[r for r in ROWS if "at least" in r["question"] and "confirmed outcomes before" in r["question"]]
GROUP=[r for r in ROWS if "shared cap" in r["question"]]


def test_coverage():
    assert (len(SAMPLES),len(MIN),len(GROUP))==(37,40,18)


@pytest.mark.parametrize("r",SAMPLES,ids=lambda r:r["case_id"])
def test_sample(r):
    ctx=context(DATA,r)
    answer=GOLD[r["case_id"]]
    key=lambda a:(a["ad_variant_id"],a["scope"]["scope_id"])
    actual={key(a):a for a in metrics(ctx)}
    for m in answer["decision_metrics_json"]:
        for field in ("primary","secondary"):
            assert m[field].items() <= actual[key(m)][field].items()
    if not any("sign-off" in x.get("reason","") for x in ctx["data"]["limits"]):
        a,b=allocate(ctx)
        assert sorted(a,key=key)==sorted(answer["allocations_json"],key=key)
        assert b==cents(answer["unallocated_budget_usd"])


@pytest.mark.parametrize("r",MIN,ids=lambda r:r["case_id"])
def test_minimum(r):
    ctx=context(DATA,r)
    minimum=int(re.search(r"at least (\d+)",r["question"])[1])
    assert ctx["rules"]["minimum"]==minimum
    a,b=allocate(ctx)
    verify(ctx,a,b/100)
    for x in a:
        c=ctx["candidates"][x["ad_variant_id"],x["scope"]["scope_id"]]
        assert c["metrics"]["qualifying_outcomes"]>=minimum
        c["metrics"]["qualifying_outcomes"]=minimum-1
        with pytest.raises(ValueError):
            verify(ctx,a,b/100)
        c["metrics"]["qualifying_outcomes"]=minimum


@pytest.mark.parametrize("r",GROUP,ids=lambda r:r["case_id"])
def test_group(r):
    ctx=context(DATA,r)
    a,b=allocate(ctx)
    verify(ctx,a,b/100)
    limit=int(re.search(r"is \$(\d+)",r["question"])[1])
    assert sum(cents(x["allocation_usd"]) for x in a)<=limit*100
    assert ctx["rules"]["ceiling"]==limit*100
    if a:
        ctx["request"]=dict(r,question=r["question"].replace(f"is ${limit}", "is $0"))
        with pytest.raises(ValueError):
            verify(ctx,a,b/100)


def case(i):
    return context(DATA,next(r for r in ROWS if r["case_id"]==f"case_{i}"))


@pytest.mark.parametrize("i,values,count",[(293,[60,60],20),(442,[42,58],17)])
def test_bundle(i,values,count):
    ctx=case(i)
    a,b=allocate(ctx)
    assert [x["allocation_usd"] for x in a]==values and best(ctx)["orders"]==count
    verify(ctx,a,b/100)
    a[0]["allocation_usd"]-=1
    with pytest.raises(ValueError):
        verify(ctx,a,b/100+1)


@pytest.mark.parametrize("i,lang",[(388,"en"),(455,"te"),(640,"te"),(641,"te")])
def test_copy(i,lang):
    ctx=case(i)
    a,_=allocate(ctx)
    assert a
    for x in a:
        copy,audience=language(ctx["candidates"][x["ad_variant_id"],x["scope"]["scope_id"]])
        assert copy==lang
        if i>=640:
            assert audience==lang


def test_peer():
    ctx=case(68)
    c=next(c for c in ctx["candidates"].values() if c["eligible"])
    assert not comparable(c,c,ctx["request"])  # No documented outcome window.
    for x in c["outcome_reports"]:
        if x["stage"]=="outcome":
            x["measurement_definition"]="retained after seven days"
    assert comparable(c,c,ctx["request"])
    for field in ("country","audience","channel","platform","region"):
        assert not comparable(c,dict(c,scope={**c["scope"],field:"other"}),ctx["request"])


@pytest.mark.parametrize("sample",[True,False])
def test_run_artifacts(sample):
    source,path,traces,_=locations(ROOT,sample)
    if not (traces/"run.json").exists():
        pytest.skip("generate this run first")
    data=path.read_bytes()
    assert b"\r" not in data and data.endswith(b"\n")
    rows=read(path)
    requests=read(source)
    lines=(traces/"agent_trace.jsonl").read_text(encoding="utf8").splitlines()
    assert len(rows)==len(lines)==len(requests)
    for r,row,line in zip(requests,rows,lines):
        assert all(audit(DATA,r,row,json.loads(line),None).values())

def test_volume_and_future_group():
    from constraints import terms
    r=dict(as_of="2026-06-01",question="Group cap of 8 outcomes across ad_1 and ad_2.")
    assert terms(r)["volume"] and terms(r)["ceiling"]==8
    r["question"]="Shared cap covers ad_1 and ad_2 together. Shared cap published and effective on 2026-06-02 is $15."
    assert terms(r)["ceiling"]==0

def test_real_peer_rejected():
    ctx=case(68)
    assert ctx["rules"]["peer_matches"]=={"delivery_1977":[]}


def test_group_volume_allocation():
    ctx=case(82)
    from constraints import terms
    ctx["request"]=dict(ctx["request"],question="Group cap of 1 outcome across ad_135 and ad_136.")
    ctx["rules"]=terms(ctx["request"])
    a,b=allocate(ctx)
    verify(ctx,a,b/100)
    assert a and b>0
    a[0]["allocation_usd"]+=0.01
    with pytest.raises(ValueError):
        verify(ctx,a,(b-1)/100)


def test_temporal_group():
    from constraints import terms
    q="Shared cap covers ad_1 and ad_2 together. Shared cap published and effective on 2026-05-01 was $18. Shared cap published and effective on 2026-05-02 is $11."
    assert terms(dict(question=q,as_of="2026-05-01"))["ceiling"]==1800
    assert terms(dict(question=q,as_of="2026-05-02"))["ceiling"]==1100

@pytest.mark.parametrize("i,winner,worst",[(642,"ad_191",2),(643,"ad_107",3)])
def test_pending_cohort_bounds(i,winner,worst):
    ctx=case(i)
    a,b=allocate(ctx)
    verify(ctx,a,b/100)
    assert a[0]["ad_variant_id"]==winner
    m=next(x for x in metrics(ctx) if "uncertainty_bounds" in x)
    assert m["secondary"]["numerator"] is None
    assert m["uncertainty_bounds"]["worst_pct"]==worst


def test_latest_signed():
    ctx=case(323)
    assert allocate(ctx)[0][0]["ad_variant_id"]=="ad_05"
    assert ctx["candidates"]["ad_01","scope_490"]["metrics"]["qualifying_outcomes"]==13


def test_locked_asset():
    folder=ROOT/"code/traces"
    if not (folder/"run.json").exists():
        pytest.skip("generate scored run first")
    t=next(x for x in map(json.loads,(folder/"agent_trace.jsonl").read_text(encoding="utf8").splitlines()) if x["case_id"]=="case_639")
    assert t["visual"] and t["permitted"]==[] and not t["output"]["allocations_json"]

@pytest.mark.parametrize("number,triggered",[(83,False),(119,True),(210,False),(232,False),(260,False),(263,False),(551,False)])
def test_experiment_trigger(number,triggered):
    from revision import route
    assert route(case(number),{"experiment":True},"check")["experiment"] is triggered


@pytest.mark.parametrize("number",[246,379,409,618,638])
def test_required_visual_verification(number):
    from revision import route
    assert route(case(number),{},"check")["require_pixels"]


def test_signed_return_reconciliation():
    from policy import completed
    ctx=case(161)
    results,issues=completed(ctx)
    assert not issues
    arm=next(a for z in results for a in z["results"] if "delivery_649" in a["delivery_ids"])
    assert arm["qualifying_outcomes"]==113
    assert arm["secondary"]["meets_limit"] is False


def test_review_cache_binding():
    from refine import digest
    assert digest(dict(case_id="a",rationale="one"))!=digest(dict(case_id="a",rationale="two"))


@pytest.mark.parametrize("number",[52,107,596])
def test_clean_rerun(number):
    from revision import route
    assert route(case(number),{"experiment":False},"check")["experiment"]

def test_control_citation_must_be_in_same_comparison():
    from planner import creative_source
    ctx=case(196)
    item=dict(ad_variant_id="ad_170",source_id="ad_81",reference="ad_81 opening line")
    assert creative_source(ctx,item)
    assert not creative_source(ctx,dict(item,source_id="ad_82",reference="ad_82"))
    assert not creative_source(ctx,dict(item,reference="unrelated wording"))


def test_assignment_provenance():
    from revision import route
    from planner import packet
    from policy import completed
    ctx=case(107)
    intent=route(ctx,dict(revision_version=2),"check assignment")
    a,b=allocate(ctx)
    data=packet(ctx,intent,{},a,b,completed(ctx)[0])
    assert data["assignment_records"]==ctx["data"]["ab_tests"]
    assert all(x["reported_on"]<=ctx["request"]["as_of"] for x in data["assignment_records"])


def test_approval_hold_can_include_future_comparison():
    folder=ROOT/"code/traces"
    if not (folder/"run.json").exists():
        pytest.skip("generate scored run first")
    trace=next(t for t in map(json.loads,(folder/"agent_trace.jsonl").read_text(encoding="utf8").splitlines())
               if t["case_id"]=="case_409")
    row=trace["output"]
    assert trace["visual"]
    assert row["allocations_json"]==[] and row["unallocated_budget_usd"]==120
    proposed=[x for x in row["comparisons_json"] if x["status"]=="proposed"]
    assert len(proposed)==1 and len(set(proposed[0]["arms"]))==2
