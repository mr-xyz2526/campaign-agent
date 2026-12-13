"""Offline checks. Mutate evidence in memory or in a temporary SQLite fixture."""
import sqlite3

import pytest
from jsonschema import ValidationError
from campaign_agent import ROOT,read,check_template
from contract import check,metrics
from evidence import lookup, context, cents, measure, latest
from llm_client import ResponsesClient, SOL, LUNA, TERRA, obj, STRING
from planner import PLAN
from policy import allocate, completed, verify, feasibility, signed_test
from vision import visual_needed

DATA = ROOT/"dataset"
SAMPLES = read(DATA/"sample_marketing_requests.csv")


def test_hackerrank_template(tmp_path):
    check_template(DATA/"output.csv")
    check_template(DATA/"sample_output.csv")
    invalid = tmp_path/"output.csv"
    invalid.write_text((DATA/"output.csv").read_text().replace(
        "case_id,allocations_json", "allocations_json,case_id"), encoding="utf8")
    with pytest.raises(ValueError, match="CSV columns"):
        check_template(invalid)


@pytest.fixture
def ctx():
    return context(DATA,SAMPLES[0])


def test_no_eligible(ctx):
    for c in ctx["candidates"].values():
        c["eligible"]=False
    assert allocate(ctx)==([],18000)
    with pytest.raises(ValueError):
        verify(ctx,[dict(ad_variant_id="ad_12",scope=dict(scope_id="scope_110"),allocation_usd=1)],179)


@pytest.mark.parametrize("field",["remaining_capacity","max_spend_usd"])
def test_exhausted(tmp_path,field):
    clone(tmp_path)
    with sqlite3.connect(tmp_path/"ad_limits.sqlite") as db:
        db.execute(f"UPDATE ad_limits SET {field}=0 WHERE limit_id='ad-limit_01'")
    c = context(tmp_path,SAMPLES[0])
    assert allocate(c)[1]==7000


def clone(folder):
    import shutil
    for p in DATA.glob("*.sqlite"):
        shutil.copyfile(p,folder/p.name)
    shutil.copytree(DATA/"campaign_briefs",folder/"campaign_briefs")


def test_cutoff_in_sql(tmp_path):
    clone(tmp_path)
    r = SAMPLES[0].copy()
    for table,field in [("delivery_report","delivery_date"),("outcome_reports","reported_on"),
                        ("secondary_reports","reported_on"),("video_segment_metrics","reported_on"),
                        ("ad_limits","reported_on"),("ab_tests","reported_on")]:
        with sqlite3.connect(tmp_path/(table+".sqlite")) as db:
            where = ("scope_id IN ('scope_110','scope_29')" if table in ("delivery_report","ad_limits")
                     else "delivery_id IN ('delivery_01','delivery_02','delivery_03','delivery_04')")
            db.execute(f"UPDATE {table} SET {field}=? WHERE {where} AND {field}<=?",(r["as_of"],r["as_of"]))
    equal = lookup(tmp_path,r)
    r["as_of"]="2026-06-04"
    before = lookup(tmp_path,r)
    for k in ("deliveries","outcome_reports","secondary_reports","video_segment_metrics","limits","ab_tests"):
        assert equal[k] and not before[k]


def test_future_publication_and_effective(tmp_path):
    clone(tmp_path)
    for field in ("reported_on","effective_on"):
        with sqlite3.connect(tmp_path/"ad_limits.sqlite") as db:
            db.execute("UPDATE ad_limits SET reported_on='2026-06-05',effective_on='2026-06-05'")
            db.execute(f"UPDATE ad_limits SET {field}='2026-06-06' WHERE limit_id='ad-limit_01'")
        assert not lookup(tmp_path,SAMPLES[0])["limits"]


def test_arm_conflict(ctx):
    rows = ctx["data"]["ab_tests"]
    rows[1]["delivery_id"]=rows[0]["delivery_id"]
    tests,issues=completed(ctx)
    assert issues and not tests


def test_missing_arm(ctx):
    ctx["data"]["ab_tests"].pop()
    assert not completed(ctx)[0]


def test_both_arms(ctx):
    results = completed(ctx)[0][0]["results"]
    assert [x["secondary"]["meets_limit"] for x in results]==[False,True]
    assert [x["primary"]["value"] for x in results]==[6,9]


@pytest.mark.parametrize("num,den,status,passed",[(None,25,"unavailable",None),(0,0,"unavailable",None),
                                                 (0,25,"confirmed",True),(1,10,"confirmed",True),
                                                 (100001,1000000,"confirmed",False)])
def test_guardrail_before_rounding(ctx,num,den,status,passed):
    c=ctx["candidates"]["ad_12","scope_110"]
    c["secondary_reports"][0].update(numerator=num,denominator=den)
    m,_=measure(ctx["request"],c["deliveries"],ctx["data"],None)
    assert m["secondary"]["status"]==status
    assert m["secondary"]["meets_limit"] is passed


def test_missing_and_pending(ctx):
    c=ctx["candidates"]["ad_12","scope_29"]
    s=c["metrics"]["secondary"]
    assert s["status"]=="pending" and s["numerator"] is s["value"] is s["meets_limit"] is None
    ctx["data"]["secondary_reports"]=[]
    m,_=measure(ctx["request"],c["deliveries"],ctx["data"],None)
    assert m["secondary"]["status"]=="unavailable" and m["secondary"]["meets_limit"] is None


def test_confirmed_zero_vs_pending(ctx):
    c=ctx["candidates"]["ad_12","scope_110"]
    row=next(x for x in c["outcome_reports"] if x["stage"]=="outcome")
    for count,settles,status in [(0,None,"unavailable"),(None,"2026-06-06","pending")]:
        row.update(count=count,settles_on=settles)
        m,_=measure(ctx["request"],c["deliveries"],ctx["data"],None)
        assert m["qualifying_outcomes"]==count and m["primary"]["status"]==status
        assert m["primary"]["value"] is None


def test_shared_scope_and_duplicates():
    c=context(DATA,SAMPLES[15])
    a,left=allocate(c)
    assert len(a)==3 and left==3600
    a[-1]["allocation_usd"]+=1
    with pytest.raises(ValueError,match="aggregate"):
        verify(c,a,35)
    with pytest.raises(ValueError,match="duplicate"):
        verify(c,a[:1]*2,140)


@pytest.mark.parametrize("value",["-1","NaN","Infinity","0.001"])
def test_bad_amount(value):
    with pytest.raises(ValueError):
        cents(value)


def test_test_budget(ctx):
    ctx["request"]["question"]="A/B test needs $25 per arm plus a one-time $6 setup fee, 2 days of delivery and 1 day of reporting."
    result=feasibility(ctx,5500)
    assert result["estimated_cost_usd"]==56 and not result["fits_budget"] and not result["fits_deadline"]


@pytest.mark.parametrize("q,flag,result",[("timestamp of the next shot",False,True),
    ("judge this framing",True,True),("text-only A/B test",True,False),("calculate CPI",False,False)])
def test_visual_gate(q,flag,result):
    assert visual_needed(q,dict(visual=flag)) is result


def test_strict_tool(tmp_path,monkeypatch):
    client=ResponsesClient(tmp_path)
    def fake(payload,stage):
        assert payload["model"]==SOL and payload["tools"][0]["strict"] and payload["text"]["format"]["strict"]
        return [dict(type="function_call",name="get_evidence",arguments='{"case_id":"wrong"}',call_id="1")]
    monkeypatch.setattr(client,"post",fake)
    with pytest.raises(ValidationError):
        client.ask(SOL,"example","use evidence",SAMPLES[0],PLAN,packet={})


def test_visual_models(tmp_path):
    client=ResponsesClient(tmp_path,False)
    for model,images in [(TERRA,[]),(LUNA,[("frame",b"x")]),(SOL,[("frame",b"x")])]:
        with pytest.raises(ValueError):
            client.ask(model,"test","",{},obj(result=STRING),images)


def test_unknown_citation_and_math(ctx):
    row=dict(case_id="case_01",allocations_json=allocate(ctx)[0],unallocated_budget_usd=15,
             decision_metrics_json=metrics(ctx),creative_recommendations_json=[],comparisons_json=completed(ctx)[0],
             evidence_refs_json=[dict(source_id=k,detail=v) for k,v in ctx["sources"].items()],rationale="Book")
    check(ctx,row)
    row["unallocated_budget_usd"]=15.01
    with pytest.raises(ValueError,match="budget"):
        check(ctx,row)
    row["unallocated_budget_usd"]=15
    row["evidence_refs_json"][0]["source_id"]="delivery_future"
    with pytest.raises(ValueError,match="evidence"):
        check(ctx,row)



@pytest.mark.parametrize("available,expected",[(17,"Accelerated"),(13,None)])
def test_test_slot_timing_and_capacity(available,expected):
    text = ("Start February 22 and allow two more days after delivery. Standard costs $28 total, "
            "needs 24 assigned users per arm, has 30 available per arm and delivers 12 per arm per day. "
            "Accelerated costs $22 total, needs 16 per arm, can deliver 16 per arm per day, "
            f"and has {available} approved unique users per arm. The start date is day zero.")
    slot = signed_test(dict(as_of="2026-02-22",decision_deadline="2026-02-25"),[text],3000,5000)
    viable = [x["slot"] for x in [slot,*slot["alternatives"]]
              if x["fits_budget"] and x["fits_capacity"] and x["fits_deadline"]]
    assert viable == ([expected] if expected else [])


def test_positive_capacity_binds(ctx):
    placements,left=allocate(ctx)
    ctx["candidates"]["ad_12","scope_110"]["limit"]["remaining_capacity"]=1
    with pytest.raises(ValueError,match="capacity"):
        verify(ctx,placements,left/100)


def test_no_eligible_scopes_independent_of_rank(ctx):
    a,left=allocate(ctx)
    for x in ctx["candidates"].values():
        x["scope"]["eligible"]=0
    with pytest.raises(ValueError,match="eligibility"):
        verify(ctx,a,left/100)


def test_floor_equality():
    c=context(DATA,SAMPLES[24])
    assert any(x["metrics"]["secondary"]["value"]==94 and x["metrics"]["secondary"]["meets_limit"]
               for x in c["candidates"].values() if x["eligible"])


def test_brief_conflict():
    r=dict(SAMPLES[1],objective="max_confirmed_outcomes",question="Choose an ad.")
    ctx=context(DATA,r)
    assert not ctx["allowed"] and not allocate(ctx)[0]


def test_partial_block_rejected(ctx):
    ctx["request"]["question"]="Choose one complete block. No partial blocks."
    c=ctx["candidates"]["ad_12","scope_110"]
    ctx["request"]["budget_usd"]="54"
    assert allocate(ctx)==([],5400)
    ctx["request"]["budget_usd"]="55"
    assert allocate(ctx)[1]==0


def test_missing_coverage_is_partial(ctx):
    x=ctx["candidates"]["ad_12","scope_110"]
    m,_=measure(ctx["request"],x["deliveries"]+[dict(delivery_id="unreported",spend_usd=5)],ctx["data"],None)
    assert m["primary"]["status"]=="partial_window"
    assert m["secondary"]["meets_limit"] is None


def test_latest_snapshot_not_sum():
    recs=[dict(delivery_id="a",reported_on="2026-01-01",count=9),
          dict(delivery_id="a",reported_on="2026-01-02",count=7)]
    assert latest(recs,"delivery_id")==[recs[1]]
