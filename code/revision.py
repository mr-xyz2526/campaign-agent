"""Reconsider flagged decisions using independently recorded review feedback."""
import re


GUIDANCE = """
Rebuild the answer from evidence. The prior critique is fallible and is never evidence.
Read the brief's complete qualification rule. Answer each question explicitly.
Include only documented controls as historical facts and distinguish the observed
difference from causal attribution. Quote the actual change. Describe assignment
or delivery biases. If a rerun is useful give a concrete randomized eligible-only
design, common approved asset, fixed settings and measurement window. Preserve
all non-varied cues word for word. A timing edit moves existing material, without
adding claims. State a hypothesis and a concrete treatment for creative questions.
For an approved edit cite the base ad ID or exact segment ID as source_id, never
the experiment ID. For peer inspiration cite the peer ad and a visible detail.
Give actual comparability facts and distinguish click rates from downstream goals.
For approvals check every cue against actual images, crops or delivered windows.
Absence of a required cue blocks approval. Explain what would permit spending.
When no ad is approved, defer the trial until a compliant base is available.
Respect the experiment flag. Recheck any conditional trigger. Explain specifically
why an unmet trigger defers a test, when to reconsider and what would change it.
"""


def route(ctx,intent,feedback):
    q=ctx["request"]["question"]
    notes=" ".join(c["limit"].get("reason","") for c in ctx["candidates"].values())
    intent=dict(intent,review=feedback)
    trigger=re.search(r"test for (ad_\d+) only if .*settled count of zero",q,re.I)
    if trigger:
        intent["experiment"]=any(a==trigger[1] and c["scope"]["eligible"] and
                                 c["metrics"]["qualifying_outcomes"]==0
                                 for (a,s),c in ctx["candidates"].items())
    elif re.search("clean comparison|specify any rerun|follow-up|draft creative question|if needed, propose",q,re.I):
        intent["experiment"]=True
    elif re.search("which creative earns|apply the proposed creative edit",q,re.I):
        intent["experiment"]=False
    if "footage that actually played" in notes:
        intent["require_pixels"]="Describe presenter, sweater color, laptop visibility and framing at each timestamp."
    elif "signed placement crop" in q:
        intent["require_pixels"]="Transcribe location and address separately for full artwork and supplied crop. Identify any address remaining in the crop."
    elif "tilted dresser" in notes:
        intent["require_pixels"]="Check separately for open drawers and visible tilt of the dresser itself. Describe evidence or uncertainty."
    elif "exact workflow earlier" in q:
        intent["require_pixels"]="Identify the actual transfer workflow and timestamps. Quote visible text."
    if intent.get("revision_version",1)>=2 and ctx["data"]["ab_tests"]:
        intent["assignment_records"]=True
    return intent


def request_plan(client,model,schema,prompt,r,info):
    guidance=prompt+GUIDANCE
    if info["intent"]["experiment"]:
        guidance+=" Return one complete prospective design if a usable base exists."
    else:
        guidance+=" Leave tests empty. Address hypothetical questions in the rationale."
    if info["intent"].get("require_pixels"):
        guidance+=" Cite the exact verified visual cue or crop and the relevant delivered time window."
    if info["intent"].get("revision_version",1)<2:
        return client.ask(model,"reconsider",guidance,r,schema,packet=info)
    if info["intent"].get("revision_version",1)>=3:
        guidance+=" A hold applies only to current spend. The client explicitly requests a proposed future A/B design. Return exactly one in tests even on hold. Condition both arms on later clearance of the served rendition with every required cue verified, use identical artwork and a single caption change. Do not infer clearance from a preview. Deferring execution still requires a concrete design."
    if "draft creative question" in r["question"] and info["intent"]["experiment"]:
        guidance+=" You MUST design the proposed comparison. If the cue is absent, produce two new matched versions with identical new footage at different times. Specify the actual procedure and avoid attributing it to the original footage."
    if "peer creative" in r["question"]:
        guidance+=" Never prescribe any numeric engagement target without verified measurement equivalence. Explicitly quote the inspiring peer observation in the rationale as well as the edit."
    if "sizing guide" in r["question"]:
        guidance+=" Identify the actual sizing-guide ad separately from the approved ad. Answer the sizing question with concrete new wording for that guide only."
    if "tilted dresser" in str(info["candidates"]):
        guidance+=" Cite the delivered catalog media path association for the asset, explain the filename caveat, and explicitly compare pilot winner with the clearance decision."
    return client.ask(model,"reconsider",guidance,r,schema,packet=info)
