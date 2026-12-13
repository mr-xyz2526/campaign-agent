"""Incremental generation and cache-only reproduction of reviewed decisions."""
import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from campaign_agent import ROOT,read,solve,check_template,locations,write_results
from llm_client import compact,ResponsesClient
from evaluation.review import review_input


def digest(item):
    return hashlib.sha256(compact(item).encode()).hexdigest()


def refine(root,workers,offline):
    start=time.monotonic()
    source,out,directory,reports=locations(root,False)
    check_template(root/"dataset/output.csv")
    requests=read(source)
    prior={t["case_id"]:t for t in map(json.loads,(directory/"agent_trace.jsonl").read_text(encoding="utf8").splitlines())}
    verdicts=json.loads((directory/"judge.json").read_text(encoding="utf8"))
    cache=root/"code/.cache/scored_responses"
    router=ResponsesClient(cache,False)
    tags={t["case_id"]:t for i in range(0,len(requests),10) for t in router.classify(requests[i:i+10])}
    if not (len(requests)==len(prior) and set(prior)==set(tags)==set(verdicts)):
        raise ValueError("inconsistent case coverage")
    review_cache=cache/"verified"
    review_cache.mkdir(exist_ok=True)
    def process(r):
        k=r["case_id"]
        t=prior[k]
        tag=tags[k]
        version=t["intent"].get("revision_version",1)
        feedback=t["intent"].get("review")
        if not offline:
            recheck=any("footage that actually played" in c["limit"].get("reason","")
                        for c in t["evidence"]["candidates"]) and not t["visual"]
            if verdicts[k]["verdict"]=="pass" and not t["issues"] and not recheck:
                if t["evidence"]["request"]!=r:
                    raise ValueError("request changed")
                # Only reuse a completed verdict for the very same review input.
                (review_cache/(digest(review_input(t,None))+".json")).write_text(compact(verdicts[k]),encoding="utf8")
                return t["output"],dict(t,usage=[],reused=True)
            if t["issues"]!=["Rejected unsupported creative reference"]:
                version=3 if "follow-up A/B test" in r["question"] and t["permitted"]==[] else 2
            feedback=("Verify the served playback windows with frames." if recheck else
                      " ".join([verdicts[k]["reason"],*t["issues"]]))
        if feedback:
            if not offline and t["issues"]==["Rejected unsupported creative reference"] and t["intent"].get("review"):
                feedback=t["intent"]["review"]
            tag=dict(tag,review=feedback)
            if version>=2:
                tag["revision_version"]=version
        client=ResponsesClient(cache,not offline)
        for attempt in range(3):
            try:
                return solve(root/"dataset",r,tag,client)
            except OSError as exc:
                if offline or attempt==2:
                    raise
                print(k,type(exc).__name__,flush=True)
                time.sleep(2**attempt)
    with ThreadPoolExecutor(workers) as pool:
        results=list(pool.map(process,requests))
    print("Reused",sum(bool(t.get("reused")) for _,t in results),"plans",flush=True)
    write_results(out,directory,results,router.calls,workers,time.monotonic()-start,False)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--workers",type=int,default=8)
    parser.add_argument("--cached-only",action="store_true")
    args=parser.parse_args()
    refine(ROOT,args.workers,args.cached_only)
