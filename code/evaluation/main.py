"""Audit generated CSV and matching trace, then review semantic quality."""
import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from campaign_agent import ROOT, locations, read
from llm_client import ResponsesClient, PRICES, compact
from review import audit, judge, review_input


def usage_table(calls,n,title):
    paid = [x for x in calls if not x.get("cached")]
    lines = [f"## {title}","",f"Requests {n}. Cache hits {len(calls)-len(paid)}.",
             "", "| OpenAI model | Calls | Input | Output | Total | USD |",
             "|---|---:|---:|---:|---:|---:|"]
    totals = [0,0,0,0,0.]
    for name,(inp,out) in PRICES.items():
        group = [x for x in paid if x["model"]==name]
        i = sum(x["input_tokens"] for x in group)
        o = sum(x["output_tokens"] for x in group)
        values = [len(group),i,o,i+o,(i*inp+o*out)/1e6]
        totals = [a+b for a,b in zip(totals,values)]
        lines.append(f"| {name} | {len(group)} | {i} | {o} | {i+o} | {values[-1]:.6f} |")
    lines.extend([f"| All | {totals[0]} | {totals[1]} | {totals[2]} | {totals[3]} | {totals[4]:.6f} |",
                  "",f"Per request {totals[3]/n:.2f} tokens and USD {totals[4]/n:.6f}.",
                  "Standard uncached token prices. Cache writes, service discounts and taxes excluded.",""])
    return lines


def indexed(rows):
    items = {x["case_id"]:x for x in rows}
    if len(items)!=len(rows):
        raise ValueError("duplicate IDs")
    return items


def evaluate(root,sample,live,workers,resume_usage=False):
    source,output,directory,reports = locations(root,sample)
    reports.mkdir(parents=True,exist_ok=True)
    requests = indexed(read(source))
    rows = indexed(read(output))
    traces = indexed([json.loads(s) for s in (directory/"agent_trace.jsonl").read_text(encoding="utf8").splitlines()])
    run = json.loads((directory/"run.json").read_text(encoding="utf8"))
    refs = indexed(read(root/"dataset"/"sample_output.csv")) if sample else {}
    if rows.keys()!=requests.keys() or traces.keys()!=requests.keys() or (sample and refs.keys()!=requests.keys()):
        raise ValueError("case coverage mismatch")
    if b"\r" in output.read_bytes():
        raise ValueError("non-LF output")
    scores, errors, inputs = {},{},[]
    for k,r in requests.items():
        try:
            scores[k] = audit(root/"dataset",r,rows[k],traces[k],refs.get(k))
            inputs.append(review_input(traces[k],refs.get(k)))
        except Exception as exc:
            errors[k] = str(exc)[:250]
    usage = list(run["classification"])+[x for t in traces.values() for x in t["usage"]]
    judgments = {}
    cache = root/"code"/".cache"/("responses" if sample else "scored_responses")

    if not sample:
        from refine import digest
        pending=[]
        for item in inputs:
            saved=cache/"verified"/(digest(item)+".json")
            if saved.exists():
                v=json.loads(saved.read_text(encoding="utf8"))
                if v["case_id"]!=item["case_id"]:
                    raise ValueError("review cache ID mismatch")
                judgments[v["case_id"]]=v
            else:
                pending.append(item)
        inputs=pending

    def review(batch):
        client = ResponsesClient(cache,live)
        try:
            return judge(client,batch),client.calls
        except Exception as exc:
            return [dict(case_id=x["case_id"],verdict="needs_review",reason="Review unavailable "+type(exc).__name__)
                    for x in batch],client.calls

    with ThreadPoolExecutor(workers) as pool:
        for batch,calls in pool.map(review,[inputs[i:i+4] for i in range(0,len(inputs),4)]):
            usage.extend(calls)
            judgments.update(indexed(batch))
    current=list(usage)
    if resume_usage:
        if sample:
            raise ValueError("usage journal is only for scored runs")
        records=[json.loads(p.read_text(encoding="utf8")) for p in sorted((cache/"usage").glob("*.json"))]
        ids={x["response_id"] for x in records}
        usage=records+[x for x in usage if x.get("response_id") not in ids]
    (directory/"judge.json").write_text(compact(judgments),encoding="utf8")
    (directory/"evaluation_usage.json").write_text(compact(usage),encoding="utf8")
    counts = Counter()
    details = []
    for k in requests:
        t = traces[k]
        failed = [field for field,passed in scores.get(k,{}).items() if not passed]
        j = judgments.get(k,dict(verdict="fail",reason=errors.get(k,"missing")))
        outcome = "fail" if failed or k in errors else j["verdict"]
        if t["issues"] and outcome=="pass":
            outcome="needs_review"
        counts[outcome]+=1
        details += [f"## {k} · {outcome.upper()}","",
                    f"Evidence cutoff {requests[k]['as_of']}. Route {t['route']}. "
                    f"Checked {len(t['evidence']['sources'])} sources.",
                    "Hard checks "+("failed" if k in errors else "passed")+".",
                    "Reference mismatches "+", ".join(failed)+"." if failed else "",
                    " ".join(t["issues"]),j["reason"],""]
    n = len(rows)
    lines = ["# "+("Sample benchmark" if sample else "Scored evaluation"),"",
             f"Hard checks {n-len(errors)}/{n}. Overall {counts['pass']}/{n} passed, "
             f"{counts['fail']} failed, {counts['needs_review']} need review.",""]
    if sample:
        for label in ("rollout","metrics","sources","creative","comparisons"):
            lines.append(f"- {label.capitalize()} {sum(x[label] for x in scores.values())}/{n}")
        lines += ["","Rollout compares placements, dollar amounts and balance ignoring order. "
                  "Metrics compare every worked field by placement. Evidence requires all worked SQL IDs. "
                  "Creative checks target, edit topic and relevant timestamp or quote. Tests check design, "
                  "arms, switch limit and supplied costs. Sol separately judges meaning against the question "
                  "and worked rationale. This is a local rubric, not an official score.",""]
    (reports/"evaluation.md").write_text("\n".join(lines+details).rstrip()+"\n",encoding="utf8",newline="\n")
    report = ["# OpenAI usage",""]+usage_table(current,n,"Final generation and evaluation")
    if resume_usage:
        report+=usage_table(usage,n,"Entire scored job including cache preparation, earlier attempts and final run")
        report+=["The second total includes the first. Cached responses count as zero new tokens. Do not add these totals together.",""]
    if sample and (directory/"development_usage.json").exists():
        history = json.loads((directory/"development_usage.json").read_text())
        for p in sorted(directory.glob("review-*.json")):
            history.extend(json.loads(p.read_text()))
        report += usage_table(history,n,"Measured sample API calls during development, including retries and review")
    (reports/"usage_report.md").write_text("\n".join(report),encoding="utf8",newline="\n")
    print("\n".join(lines))
    return counts["pass"]==n


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sample",action="store_true")
    mode.add_argument("--scored",action="store_true")
    parser.add_argument("--cached-only",action="store_true")
    parser.add_argument("--workers",type=int,default=4)
    parser.add_argument("--resume-usage",action="store_true",help="Include the entire scored cache's usage journal")
    args = parser.parse_args()
    if not evaluate(ROOT,args.sample,not args.cached_only,args.workers,args.resume_usage):
        raise SystemExit(1)
