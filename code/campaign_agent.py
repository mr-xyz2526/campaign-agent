"""Entry point for bounded campaign planning. Sample artifacts are isolated."""
import argparse
import csv
import json
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contract import COLUMNS, check, metrics
from evidence import context
from llm_client import ResponsesClient, compact
from planner import make_plan

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def check_template(template):
    with template.open(encoding="utf-8-sig", newline="") as handle:
        if next(csv.reader(handle), None) != COLUMNS:
            raise ValueError("CSV columns differ from HackerRank's dataset/output.csv")


def locations(root, sample):
    if sample:
        out = root/"code"/".cache"/"sample"
        return root/"dataset"/"sample_marketing_requests.csv",out/"output.csv",out/"traces",out/"evaluation"
    return root/"dataset"/"marketing_requests.csv",root/"output.csv",root/"code"/"traces",root/"code"/"evaluation"


def solve(folder, r, tag, client):
    ctx = context(folder,r)
    funded,left,creative,comparisons,rationale,trace = make_plan(folder,ctx,tag,client)
    row = dict(case_id=r["case_id"],allocations_json=funded,unallocated_budget_usd=left/100,
               decision_metrics_json=metrics(ctx), creative_recommendations_json=creative,
               comparisons_json=comparisons,evidence_refs_json=[
                   dict(source_id=k,detail=v) for k,v in ctx["sources"].items()],
               rationale=" ".join(rationale.split()))
    check(ctx,row,trace["permitted"])
    return row,dict(case_id=r["case_id"],**trace,output=row,usage=client.calls)


def run(root, sample=True, workers=4, live=True):
    check_template(root/"dataset"/"output.csv")
    start = time.monotonic()
    source, output, traces, reports = locations(root,sample)
    for folder in (traces,reports):
        folder.mkdir(parents=True,exist_ok=True)
    requests = read(source)
    ids = [r["case_id"] for r in requests]
    if not ids or not all(ids) or len(ids) != len(set(ids)):
        raise ValueError("Missing or duplicate request IDs")
    cache = root/"code"/".cache"/("responses" if sample else "scored_responses")
    router = ResponsesClient(cache,live)
    tags = {}
    for i in range(0,len(requests),10):
        batch = requests[i:i+10]
        labels = router.classify(batch)
        if sorted(x["case_id"] for x in labels)!=sorted(x["case_id"] for x in batch):
            raise ValueError("classification coverage")
        tags.update({x["case_id"]:x for x in labels})

    def process(r):
        client=ResponsesClient(cache,live)
        for attempt in range(4):
            try:
                return solve(root/"dataset",r,tags[r["case_id"]],client)
            except Exception as exc:
                print(r["case_id"],str(exc)[:120],flush=True)
                if not live or attempt==3 or client.blocked or isinstance(exc,ValueError):
                    raise
                time.sleep(2**attempt)

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(process,requests))
    write_results(output,traces,results,router.calls,workers,time.monotonic()-start,sample)


def write_results(output,traces,results,calls,workers,elapsed,sample):
    with output.with_suffix(".tmp").open("w",encoding="utf8",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=COLUMNS,lineterminator="\n")
        writer.writeheader()
        for row,_ in results:
            record = {k:compact(v) if k.endswith("_json") else v for k,v in row.items()}
            record["unallocated_budget_usd"] = f"{row['unallocated_budget_usd']:.2f}"
            writer.writerow(record)
    path = traces/"agent_trace.jsonl"
    path.with_suffix(".tmp").write_text("".join(compact(t)+"\n" for _,t in results),encoding="utf8",newline="\n")
    (traces/"run.json").write_text(compact(dict(classification=calls,workers=workers,
        elapsed=elapsed,sample=sample)),encoding="utf8")
    path.with_suffix(".tmp").replace(path)
    output.with_suffix(".tmp").replace(output)
    print(f"Wrote {len(results)} plans to {output}")


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sample",action="store_true")
    mode.add_argument("--scored",action="store_true")
    parser.add_argument("--workers",type=int,default=4)
    parser.add_argument("--cached-only",action="store_true")
    args = parser.parse_args()
    run(ROOT,args.sample,args.workers,not args.cached_only)
