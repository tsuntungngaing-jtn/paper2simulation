"""Read segregated iteration evidence, never classify convergence or release a trial."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import re

from . import managed_job, science_workflow as wf
from .managed_job import require


def _text(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


def _numbers(line):
    values=[float(x.strip()) for x in line.split(",")]
    require(all(math.isfinite(x) and x>=0 for x in values),"invalid solver estimate")
    return values


def parse(progress,native,independent,*,outer=False):
    """Count completed outer groups. Inner Newton counters and CFL alone are insufficient."""
    settings=re.compile(r"^(?:.*\s)?(s\d+)(?:\.(se\d+))?\s+(stol|segterm|ntolfact)\s*=\s*(\S+)\s*$")
    def reads(raw):
        return [m.groups() for line in _text(raw).splitlines() if (m:=settings.fullmatch(line))]
    params=reads(independent)
    require(len(params)==3 and reads(native)==params*2,"missing or inconsistent solver settings")
    (s,child,_,tol),(s2,seg,_,term),(s3,seg2,_,factor)=params
    require([p[2] for p in params]==["stol","segterm","ntolfact"] and not child and s==s2==s3
            and seg and seg==seg2 and term=="tol" and
            all(math.isfinite(float(v)) and float(v)>0 for v in (tol,factor)),"unsupported stopping settings")
    lines=[s.strip() for s in _text(progress).splitlines() if s.strip()]
    rows=[]
    for i,line in enumerate(lines):
        m=re.fullmatch(r"(?:分离式?求解器迭代|Segregated solver iteration)\s*(\d+)[。.]?",line,re.I)
        if m:
            require(int(m[1])==len(rows)+1,"discontinuous segregated iterations")
            rows.append(dict(iteration=int(m[1])))
        elif line.rstrip(":：") in ("分离组误差估计","Error estimates for segregated groups"):
            require(rows and "estimates" not in rows[-1] and i+1<len(lines),"ambiguous group estimates")
            rows[-1]["estimates"]=_numbers(lines[i+1])
        elif re.fullmatch(r"(?:伪时间步进\s*CFL\s*比率|Pseudo time stepping CFL ratio)[:：]?",line,re.I):
            require(rows and "estimates" in rows[-1] and "cfl" not in rows[-1] and i+1<len(lines),
                    "ambiguous CFL observation")
            rows[-1]["cfl"],=_numbers(lines[i+1])
    require(rows and all("cfl" in r and len(r["estimates"])==len(rows[0]["estimates"]) for r in rows),
            "incomplete segregated trace")
    if outer:
        return rows
    return dict(actual_iterations=len(rows),iteration_kind="segregated outer iterations",
                solver=s,group=seg,stol=float(tol),segterm=term,ntolfact=float(factor),
                last=rows[-1],trace_sha256=wf.digest(rows),convergence="NOT_CERTIFIED")


def read(row,expected=None,*,outer=False):
    """Only the original Job directory. Hash side logs at read time, separately from the terminal."""
    from . import windows_job
    from .fyp_legacy import direct
    parent=Path(row["folder"])
    native=Path(row["ready"]["folder"])
    require(row["solver"]=="comsol" and row["state"]=="CLOSED" and row["submissions"]==1
            and row["exit_code"]==row["active_at_close"]==0 and native.parent==parent
            and native==Path(row["readback"]["folder"]) and row.get("terminal_sha256")
            and row.get("independent_sha256"),"unbound solver trace")
    with ExitStack() as locks:
        raw={}
        for name in ("progress.log","native.log","independent.log","NativeRecipe.java","independent.tsv"):
            path=direct((parent if name=="NativeRecipe.java" else native)/name)
            locks.enter_context(windows_job.lock_input(path))
            raw[name]=path.read_bytes()
        hashes={k:hashlib.sha256(v).hexdigest() for k,v in raw.items()}
        require(hashes["NativeRecipe.java"]==row["input_sha256"] and
                hashes["independent.tsv"]==row["independent_sha256"]==managed_job.verify_reader(row)
                and (expected is None or hashes==expected),"different recipe, reader or solver trace")
    if outer:
        return parse(raw["progress.log"],raw["native.log"],raw["independent.log"],outer=True)
    return dict(parse(raw["progress.log"],raw["native.log"],raw["independent.log"]),
                hashes=hashes,operation_id=row["operation_id"],job=row["job_root_pid"],
                terminal_sha256=row["terminal_sha256"],independent_sha256=row["independent_sha256"])


def add_trace(packet,row,expected=None):
    """Only augment a fresh packet. Do not mutate native events, the ledger or an old request."""
    obs=packet["observations"]
    last=packet["attempts"][-1]
    require(last.get("actual_iterations") is None and last["termination"]=="SOLVER_RETURNED"
            and last["reopen"]=="VERIFIED" and obs["asset"]==row["input_sha256"]==last["asset"]
            and all(obs[k]==row[k] for k in ("terminal_sha256","independent_sha256","operation_id")),
            "different COMSOL attempt")
    trace=read(row,expected)
    packet["solver_trace"]=trace
    last["actual_iterations"]=trace["actual_iterations"]


def _derived(row,specs,*,measured=None):
    """Only arithmetic on original, independently reopened named quantities."""
    from .comsol_java import consistent
    require(isinstance(specs,list) and managed_job.verify_reader(row)==row["independent_sha256"],
            "different independent measurements")
    values=row["readback"]["quantities"]
    if measured is not None:
        require("CFLCMP" not in values,"cannot replace original measurement")
        values=dict(values,CFLCMP=None)
    result={}
    for spec in specs:
        op,names=spec["op"],spec["names"]
        require(isinstance(names,list) and len(names)>=2 and len(set(names))==len(names)
                and all(k in values for k in names) and (op=="sum" or
                (op in ("difference","ratio") and len(names)==2)), "invalid saved-field contrast")
        if op=="sum":
            names=sorted(names)
        numbers=[]
        for k in names:
            if k=="CFLCMP" and measured is not None:
                numbers.append(measured["CFLCMP"])
                continue
            pair=values[k]
            require(consistent(pair["computed"],pair["reopened"]),"changed reopened field")
            numbers.append(float(pair["reopened"]))
        if measured is not None and "CFLCMP" in names:
            require(op=="ratio" and names[0]=="CFLCMP" and names[1].endswith("submincfl")
                    and consistent(numbers[1],measured["submincfl"]),"different CFL target")
        require(op!="ratio" or numbers[1]!=0,"undefined ratio")
        value=(math.fsum(numbers) if op=="sum" else numbers[0]-numbers[1] if op=="difference"
               else numbers[0]/numbers[1])
        require(math.isfinite(value),"nonfinite contrast")
        item=dict(op=op,names=names,values=numbers,result=value)
        result[wf.digest(item)]=item
    return result


def stop_context(row,trace):
    """Reconstruct observations from the same audited Job. Never infer a stopping test."""
    rows=read(row,trace["hashes"],outer=True)
    require(wf.digest(rows)==trace["trace_sha256"] and rows[-1]==trace["last"]
            and len(rows)==trace["actual_iterations"],"different outer history")
    guard=row.get("guard",{})
    state="UNKNOWN"
    if guard:
        require(guard["job_root_pid"]==row["job_root_pid"] and guard["deadline_ns"]==row["deadline_ns"]
                and guard["state"]==guard["receipt"]["reason"]=="DISARMED","different terminal guard")
        state=guard["state"]
    return dict(outer=rows,guard=state,active_at_close=row["active_at_close"],
                terminal_sha256=row["terminal_sha256"],stop_reason="UNKNOWN",
                effective_tolerance="UNKNOWN",convergence="NOT_CERTIFIED")


def verify_evidence(row,packet,data):
    obs=packet["observations"]
    require(row["solver"]=="comsol" and row["state"]=="CLOSED" and row["submissions"]==1
            and row["exit_code"]==row["active_at_close"]==0 and row.get("workflow_owner")
            and row.get("independent_sha256") and row.get("terminal_sha256")
            and obs["asset"]==row["input_sha256"] and obs["quantities"]==row["readback"]["quantities"]
            and all(obs[k]==row[k] for k in ("operation_id","terminal_sha256","independent_sha256"))
            and data["prior_request"]==wf.digest(packet) and data["prior_review"]["decision"]=="HOLD"
            and packet["deadline_ns"]==row["deadline_ns"],"different held measurements")
    fields=data["fields"]
    previous=packet.get("reconsideration",{})
    measured=data.get("saved_cfl")
    if measured is not None:
        from .saved_cfl import evidence
        require(measured==evidence(row,data["solver_trace"])
                and any("CFLCMP" in item["names"] for item in fields.values()),"changed saved CFL")
    require(not previous.get("saved_cfl") or previous["saved_cfl"]==measured,"lost saved CFL")
    require(fields==_derived(row,list(fields.values()),measured=measured) and
            all(fields.get(k)==v for k,v in previous.get("fields",{}).items()),"changed field contrast")
    if "solver_trace" in data:
        require(data["solver_trace"]==read(row,data["solver_trace"]["hashes"]),"changed trace")
    context=data.get("stop_context")
    if "stop_context" in data:
        require(context==stop_context(row,data["solver_trace"]),"changed stopping evidence")
    require(not previous.get("stop_context") or context==previous["stop_context"],"lost stopping evidence")
    require(set(data)<= {"fields","prior_request","prior_review","solver_trace","saved_cfl","stop_context"}
            and (not packet.get("solver_trace") or data.get("solver_trace")==packet["solver_trace"])
            and (fields!=previous.get("fields",{}) or data.get("solver_trace")!=packet.get("solver_trace")
                 or context!=previous.get("stop_context")),
            "no new bound evidence")


def supplement(owner,receipt,*,reconsider=False):
    """Append a non-executing second opinion to a held, independently reopened baseline."""
    from . import campaign, managed_workflow as mw, next_review, prepared_review
    from .clinic_approval import sha
    from .fyp_legacy import direct
    from .revision_assets import immutable
    row,=campaign.ledger_rows(owner.task)
    folder=owner.folder
    doc=wf.read(owner.task)
    meta=receipt["binding"]
    # enrolled() has already pinned exactly one register and the plan on its own route.
    comparison="comparison_fyp_sha256" in owner.cfg
    register=owner.cfg["comparison_fyp_sha256" if comparison else "fyp_sha256"]
    require(managed_job.binding.get() is owner and owner.cfg["action"]=="RUN_AND_REVIEW"
            and meta["operation"]==row["operation_id"] and meta["recipe_sha256"]==row["input_sha256"]
            and meta["task_sha256"]==sha(owner.task) and meta["fyp_sha256"]==register
            and (not comparison or meta["experiment_id"]==owner.plan["experiment_id"])
            and row["workflow_owner"]==owner.key and doc["revision"]["authorized"] is True
            and all(row[k]==receipt["case_event"][k] for k in ("terminal_sha256","independent_sha256",
                "job_root_pid","independent_pid","first_submit_ns","deadline_ns")),"different trace scope")
    def check():
        managed_job.check_open()
        require(not mw.expired(row) and campaign.ledger_rows(owner.task)==[row],"expired or changed trial")
    check()
    owner.check(row,row)
    mw.check_generation(row,mw.boot_marker())
    key=receipt["sent"]["request"]
    require(re.fullmatch("[0-9a-f]{64}",key),"invalid review digest")
    packet=wf.read(direct(folder/("options-"+key+".json")))
    require(wf.digest(packet)==key and len(packet["attempts"])==1 and
            packet["deadline_ns"]==row["deadline_ns"] and (reconsider or "solver_trace" not in packet),
            "changed review request")
    record=prepared_review.receipt(folder,packet["contract"],[])
    require(record and record["request"]==key and record["review"]["decision"]=="HOLD"
            and record["review"]["asset"]==receipt["saved"]["asset"]
            and receipt["review_record_sha256"] in (
                sha(direct(folder/("review-"+key+".json"))),
                sha(direct(prepared_review.decision_file(folder,packet["contract"],[])))),
            "not the original held review")
    if reconsider:
        from .implementation_controls import ordinary
        require(ordinary(doc),"different control route")
        fields=dict(packet.get("reconsideration",{}).get("fields",{}))
        specs=receipt.get("contrasts",[])
        measured=packet.get("reconsideration",{}).get("saved_cfl")
        data=dict(prior_request=key,prior_review=record["review"],fields=fields)
        if packet.get("solver_trace"):
            data["solver_trace"]=packet["solver_trace"]
        elif receipt.get("logs") and (not specs or any("CFLCMP" in spec["names"] for spec in specs)):
            enriched=dict(packet,attempts=[dict(packet["attempts"][0])])
            add_trace(enriched,row,receipt["logs"]["hashes"])
            data["solver_trace"]=enriched["solver_trace"]
        if measured is None and "CFLCMP" not in row["readback"]["quantities"] and any(
                "CFLCMP" in spec["names"] for spec in specs):
            from .saved_cfl import evidence
            require("solver_trace" in data and all(
                spec["op"]=="ratio" and len(spec["names"])==2 and spec["names"][0]=="CFLCMP"
                and spec["names"][1] in row["readback"]["quantities"]
                and spec["names"][1].endswith("submincfl") for spec in specs
                if "CFLCMP" in spec["names"]),"expected CFL ratio and original solver trace")
            require(data["solver_trace"]==read(row,data["solver_trace"]["hashes"]),"changed trace")
            measured=evidence(row,data["solver_trace"],owner=owner,check=check)
            check()
        if measured is not None:
            data["saved_cfl"]=measured
        if receipt.get("stop_context") is True or packet.get("reconsideration",{}).get("stop_context"):
            require("solver_trace" in data,"missing original solver trace")
            data["stop_context"]=stop_context(row,data["solver_trace"])
        fields.update(_derived(row,specs,measured=measured))
        verify_evidence(row,packet,data)
        check()
        path=folder/("evidence-"+key+".json")
        require(path.resolve()==path,"indirect reconsideration")
        immutable(path,wf.encode(data).encode())
        return dict(record=path.name,original_review="HOLD",execution_authorized=False,
                    new_submissions=0,next_action="workflow_run")
    add_trace(packet,row,receipt["logs"]["hashes"])
    packet.update(state="DIAGNOSE",prior_request=key,prior_review=record["review"],
                  watch_end_tick=row["watch_end_tick"],execution_authorized=False)
    stamp=wf.digest(packet)
    path=folder/("trace-"+stamp+".json")
    answer=folder/("trace-answer-"+stamp+".json")
    require(path.resolve()==path and answer.resolve()==answer,"indirect trace record")
    immutable(path,wf.encode(packet).encode())
    check()
    if not answer.exists():
        result=next_review._resume(folder,stamp,packet,doc)
        check()
        require(result["state"]=="REVIEWED","incomplete trace consultation")
        immutable(answer,wf.encode(dict(request=stamp,research=result,execution_authorized=False)).encode())
    response=wf.read(direct(answer))
    require(response["request"]==stamp and response["execution_authorized"] is False
            and [r["role"] for r in response["research"]["reviews"]]==["propose","review"],
            "changed trace answer")
    return dict(record=path.name,answer=answer.name,original_review="HOLD",execution_authorized=False,
                new_submissions=0,solver_trace=packet["solver_trace"])


def main():
    from . import managed_workflow as mw, standalone
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("receipt",type=Path)
    args.add_argument("sha256")
    args.add_argument("--reconsider",action="store_true",
                      help="Attach new evidence for formal review on the next workflow_run")
    args=args.parse_args()
    data=args.receipt.read_bytes()
    require(hashlib.sha256(data).hexdigest()==args.sha256,"different trace receipt")
    receipt=json.loads(data)
    with mw.enrolled(Path(os.environ["P2S_ENROLLMENT"]),os.environ["P2S_ENROLLMENT_SHA256"],
                     receipt["binding"]["operation"]) as owner, standalone.exclusive():
        token=managed_job.binding.set(owner)
        try:
            print(json.dumps(supplement(owner,receipt,reconsider=args.reconsider),allow_nan=False))
        finally:
            managed_job.binding.reset(token)


if __name__=="__main__":
    main()
