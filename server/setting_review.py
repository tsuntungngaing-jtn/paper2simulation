"""Append a verified settings diagnosis outside the experiment. Never submit or alter the ledger."""
from pathlib import Path
import argparse
import time
from . import campaign, managed_job, next_review
from . import prepared_review, science_workflow as wf
from .revision_assets import immutable


def packet_for(task):
    doc,rows,history,best,report=next_review.sealed_history(task)
    base=rows[0]
    plan=doc["numerical_verification"]
    cfg=doc["improvement"]
    frozen=report["binding"]
    if (base["solver"]!="fluent" or any(r["state"]!="CLOSED" for r in rows)
            or frozen.get("trial_policy_sha256")!=wf.digest(cfg)
            or frozen.get("verification_sha256")!=wf.digest(plan)):
        raise ValueError("unsealed settings review")
    folder=task.parent/".paper2simu-science"/wf.digest(list(campaign.local_cases.identity(doc)[:2]))[:24]
    seen=[]
    vetoes={}
    if (folder/"correction-contract.json").exists():
        contract=wf.read(folder/"correction-contract.json")["contract"]
        for row in rows[1:]:
            if row["correction_contract"]!=contract:
                raise ValueError("different correction scope")
            prior=(row.get("scheme_trial") or {}).get("review") or prepared_review.receipt(
                folder,contract,seen,row["input_sha256"])
            if prior:
                vetoes.update(prior["vetoes"])
            seen.append(row["input_sha256"])
        latest=prepared_review.receipt(folder,contract,seen)
        if latest:
            vetoes.update(latest["vetoes"])
            if latest["review"]["decision"]=="HOLD":
                vetoes["case"]=latest["review"]
    elif len(rows)>1:
        raise ValueError("missing correction contract")
    report["watch_end_tick"]=base["watch_end_tick"]
    last=history[-1]["verification"]
    packet=next_review.brief(doc,report,dict(history=history,best=best,state="DIAGNOSE",
                                              reason=last["next_action"]))
    packet.update(identity=list(campaign.local_cases.identity(doc)),experiment=task.parent.name,
        first_submit_ns=base["first_submit_ns"],task_sha256=wf.digest(doc),vetoes=vetoes,
        clock="ORIGINAL_ONLY",trials=[dict(job=r["job_root_pid"],created=r["job_created"],
            terminal=r["terminal_sha256"],saved=r["saved"],reader=r["readback"]["pid"],
            **prepared_review.response(t),settings={k:v for k,v in t["verification"]["observations"].items()
            if k.startswith("setting_")},conditions={k:v for k,v in t["verification"]["checks"].items()
            if k.startswith("condition/")}) for r,t in zip(rows,history,strict=True)])
    packet["untried"]=next_review.untried(doc,history,vetoes)
    # Historical conditions stay frozen. Show any separately measured zone data
    # alongside those gaps, never as a replacement for a criterion or CAS setting.
    from .saved_face_review import FIELDS, measured
    for item,row,trial in zip(packet["trials"],rows,history,strict=True):
        missing=[k for k in sorted(FIELDS) if k not in plan.get("conditions",{})
                 and "condition/"+k in item["conditions"]]
        if row.get("workflow_owner") is None and doc.get("analysis_type") != "transient":
            # Ordinary case_flow has no managed collector. Keep diagnostics
            # separate even if the frozen plan did not request face checks.
            missing=[*sorted(FIELDS),"geometry"]
        if not missing or item["decision"]=="INVALID" or not item["binding"]:
            continue
        try:
            obs=measured(doc,row,trial["events"],item["binding"])
            item["saved_fields"]={k:obs[k] for k in (*missing,"zones","sign","gaps") if k in obs}
        except (ValueError,KeyError,TypeError,ImportError,OSError,RuntimeError) as exc:
            item["saved_fields"]={"gaps":["unavailable verified saved faces: "+type(exc).__name__]}
    return packet,doc,rows


def append(task,output,review=False):
    task=task.resolve(strict=True)
    output=output.resolve()
    if output.is_relative_to(task.parent):
        raise ValueError("use a separate evidence directory")
    packet,doc,rows=packet_for(task)
    packet.pop("remaining_s",None)
    stamp=wf.digest(packet)
    output.mkdir(parents=True,exist_ok=True)
    result=output/("settings-"+stamp+".json")
    immutable(result,wf.encode(packet).encode())
    if not review:
        return result
    from .managed_workflow import check_generation,boot_marker
    check_generation(rows[0],boot_marker())
    if (doc["improvement"].get("research_agent") is not True or doc["revision"].get("authorized") is not True
            or doc["improvement"].get("trial_policy")!="response-v1"):
        raise ValueError("no original research authority")
    answer=output/("research-"+stamp+".json")
    if answer.exists():
        return answer
    def current():
        if min(managed_job.remaining(packet["deadline_ns"]),packet["watch_end_tick"]-time.perf_counter_ns())<=0:
            raise TimeoutError("expired original clock")
        if campaign.ledger_rows(task)!=rows or wf.read(task)!=doc:
            raise ValueError("changed trial sequence")
    current()
    response=next_review.dispatch(packet,doc)
    current()
    if response["state"]!="REVIEWED":
        raise ValueError("incomplete independent review: "+str(response.get("reason",response["state"])))
    immutable(answer,wf.encode(dict(settings_sha256=stamp,research=response,
        execution_authorized=False,vetoes=packet["vetoes"])).encode())
    return answer


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--review",action="store_true")
    args=parser.parse_args()
    print(append(args.task,args.output,args.review))
