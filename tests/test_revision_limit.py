"""Synthetic session-v1 archives. No solver, historical artifacts or clock changes."""
import json

import pytest

from server import clinic_reconcile as clinic, fluent_trace as trace, managed_workflow as managed
from server import round_events, science_review


def archive(root, fault=None, converged=False, *, initial=False):
    folder=root/".paper2simu-local"/("run-fixture" if initial else "revision-fixture")
    folder.mkdir(parents=True)

    def save(name, obj):
        path=folder/(name+".json")
        path.write_text(json.dumps(obj),encoding="utf8")
        return trace.fr._hash(path)

    def asset(name):
        path=folder/name
        path.write_bytes(name.encode())
        return trace.fr._hash(path)

    first=1_700_000_000_000_000_000
    end=first+managed.lc.FOUR_HOURS_NS
    key=dict(paper="synthetic",case_id="channel",operation_id="test",solver="fluent")
    plan=dict(key,iterations=1000,checkpoint_interval=250,case_sha256=asset("current.cas.h5"),
              reports=["bulk","pin"],version="24.2")
    owner=managed.Enrollment({},"a"*64,root,root/"task.json",plan)
    base=dict(key,input_sha256="b"*64,job_root_pid=10,job_created=100,first_submit_ns=first,
              deadline_ns=end,watch_end_tick=500)
    row=dict(key,folder=str(folder),workflow_owner=owner.key,first_submit_ns=first,deadline_ns=end,
             watch_end_tick=500,revision_of=base["input_sha256"],evidence=dict(parent_job=[10,100]),
             revision_submit_ns=first+20,job_root_pid=11,job_created=120,submissions=1,
             input_sha256=plan["case_sha256"],plan_sha256=save("plan",plan),
             score_context=dict(reports=plan["reports"]),state="CLOSED",exit_code=0,
             active_at_close=0,empty_observed_ns=first+40,finished_ns=first+50,ready=dict(pid=12))
    save("ready",row["ready"])
    save("release",dict(operation_id="test",deadline_ns=end))
    receipt=dict(reason="DISARMED",token="c"*32,pid=13,deadline_ns=end,end_tick=500)
    row["guard"]=dict(receipt,state="DISARMED",job_root_pid=11,receipt=receipt)
    save("guard-"+receipt["token"],receipt)
    row["saved"]={name:asset(name) for name in ("result.cas.h5","result.dat.h5")}
    save("saved",row["saved"])

    lines=[f"{i} .03 .02 .01 0:00:01 {(-i)%250}" for i in range(1,1001)]
    terminal="!  1000 solution is converged" if converged else None
    if terminal:
        lines.append(terminal)
    if fault=="gap":
        lines.pop(520)
    if fault=="repeat":
        lines[520]=lines[519]
    if fault=="early":
        lines.pop()
    if fault=="wrong span":
        lines[249]="250 .03 .02 .01 0:00:01 250"
    telemetry=dict(subscription="REGISTERED",residual_rows=1000,last_step=1000,terminal_line=terminal)
    if fault=="sampled":
        telemetry["residual_rows"]=999
    if fault=="contradiction":
        telemetry["terminal_line"]="!  1000 solution is converged"
    if fault=="unregistered":
        telemetry.pop("subscription")
    event=dict(source="session-v1",pid=12,operation="test",input_sha256=row["input_sha256"],
               folder=str(folder),deadline_ns=end,at_ns=first+30,before=None,after=None,lines=lines)
    if fault=="foreign":
        event["operation"]="different"
    row["returned"]=dict(at_ns=event["at_ns"],iteration_source="session-v1",iteration_delta=None,
                         iteration_limit=1000,telemetry=telemetry,output_sha256=save("iteration-output",event))
    save("returned",row["returned"])
    row["stream_binding"]=trace.bind(row)
    raw=dict(pid=14,raw=[dict(bulk=[100.0],pin=[42.0,0])],iterations_before=1000,
             iterations_after=1000,additional_iterations=0)
    if fault=="reader":
        raw["pid"]=12
    if fault=="count":
        raw.update(iterations_before=999,iterations_after=999)
    if fault=="advanced":
        raw.update(iterations_after=1001,additional_iterations=1)
    if fault=="unknown":
        raw.update(iterations_before=None,iterations_after=None,additional_iterations=None,
                   counter_observations=[dict(value=None,status="MONITOR_PENDING")])
    if fault=="report":
        raw["raw"][0].pop("pin")
    save("readback",raw)
    save("observed",dict(pid=raw["pid"]))
    row["readback"]=dict(raw,created_at=130,iteration_evidence="MEASURED_ZERO")
    if initial:
        owner.cfg.update(action="RUN_AND_REVIEW")
        owner.asset_hash=plan["case_sha256"]
        owner.folder.mkdir(parents=True)
        pin=owner.folder/"submitted.json"
        pin.write_text(json.dumps(dict(asset_sha256=owner.asset_hash)),encoding="utf8")
        row.update(science_snapshot_sha256=trace.fr._hash(pin),plan_sha256=trace.fr.content_digest(plan))
        row.pop("revision_of")
        if fault!="child time":
            row.pop("revision_submit_ns")
        if fault!="child parent":
            row.pop("evidence")
        if fault=="unknown":
            row["readback"]["iteration_evidence"]="UNKNOWN"
        if fault=="empty time":
            row["empty_observed_ns"]=first+29
        if fault=="snapshot":
            row["science_snapshot_sha256"]="d"*64
        if fault=="unbound":
            row["science_snapshot_sha256"]=None
        base=row
    if fault=="mapping":
        row["score_context"]["reports"]=["bulk"]
    if fault=="case":
        save("plan",dict(plan,case_id="other"))
    if fault=="owner":
        row["workflow_owner"]="f"*64
    if fault=="parent":
        row["evidence"]["parent_job"]=[10,101]
    if fault=="binding":
        row["stream_binding"]["pid"]=15
    if fault=="baseline":
        row.pop("revision_of")
    if fault=="members":
        row["active_at_close"]=1
    clinic.seal(row)
    return owner,base,row,folder


def test_initial_limit_preserves_unscored_original(tmp_path):
    owner,base,row,folder=archive(tmp_path.resolve(),initial=True)
    before={p.name:trace.fr._hash(p) for p in folder.iterdir()}
    owner.check(row,base)
    evidence=clinic.inspect_pair_member(row,folder)
    assert evidence["classification"]=="FLUENT_LIMIT_UNCONFIRMED"
    assert evidence["actual_iterations"]==1000 and not evidence["retry_authorized"]
    assert clinic.inspect(row,folder)["classification"]=="HOLD_RECONCILE"
    doc=dict(metrics=dict(bulk=dict(reference=100,unit="K",source="fixture",definition="mean")))
    scores,_=science_review.checked_scores(doc,row,round_events.describe(row))
    assert scores["bulk"]["status"]=="NOT_RUN"
    owner.check(row,base)
    assert before=={p.name:trace.fr._hash(p) for p in folder.iterdir()}


@pytest.mark.parametrize("fault",[
    "gap","early","sampled","contradiction","foreign","reader","count","advanced","unknown",
    "report","case","owner","binding","members","snapshot","unbound","child time","child parent",
    "empty time","terminal","guard","pair",
])
def test_initial_limit_requires_complete_bound_receipts(tmp_path,fault):
    owner,base,row,folder=archive(tmp_path.resolve(),fault,initial=True)
    missing={"terminal":"terminal-c2.json","guard":"guard-"+"c"*32+".json","pair":"result.dat.h5"}
    if fault in missing:
        (folder/missing[fault]).unlink()
    with pytest.raises((ValueError,FileNotFoundError)):
        owner.check(row,base)


@pytest.mark.parametrize("converged",[False,True])
def test_complete_revision_at_limit(tmp_path,converged):
    owner,base,row,folder=archive(tmp_path.resolve(),converged=converged)
    before={p.name:trace.fr._hash(p) for p in folder.iterdir()}
    owner.check(row,base)
    evidence=clinic.inspect_pair_member(row,folder)
    assert evidence["classification"]==("MATCHED_RECEIPTS" if converged else "FLUENT_LIMIT_UNCONFIRMED")
    assert not evidence["retry_authorized"] and evidence["actual_iterations"]==1000
    assert clinic.inspect(row,folder)["classification"]=="HOLD_RECONCILE"
    events=round_events.describe(row)
    assert events["termination"]==("CONVERGED" if converged else "LIMIT_UNCONFIRMED")
    doc=dict(metrics=dict(bulk=dict(reference=100,unit="K",source="fixture",definition="mean")))
    scores,_=science_review.checked_scores(doc,row,events)
    assert scores["bulk"]["status"]==("PASS" if converged else "NOT_RUN")
    assert before=={p.name:trace.fr._hash(p) for p in folder.iterdir()}


@pytest.mark.parametrize("fault",[
    "gap","repeat","early","wrong span","sampled","contradiction","unregistered","foreign",
    "reader","count","advanced","report","mapping","case","owner","parent","binding","baseline","members",
])
def test_limit_never_repairs_inconsistent_receipts(tmp_path,fault):
    owner,base,row,folder=archive(tmp_path.resolve(),fault)
    if fault=="baseline":
        assert clinic.inspect_pair_member(row,folder)["classification"]=="HOLD_RECONCILE"
        with pytest.raises(ValueError):
            managed.audit(row,owner.root)
        return
    with pytest.raises(ValueError):
        owner.check(row,base)


@pytest.mark.parametrize("fault",["none","dependent","veto","physical","reused","bad count","foreign","stale"])
def test_only_independent_untried_numerical_question_survives_limit(tmp_path,fault):
    from server import numerical_verification as nv, science_workflow as wf, improve_case
    owner,base,row,folder=archive(tmp_path.resolve())
    owner.check(row,base)
    parent=base["input_sha256"]
    cap=row["input_sha256"]
    target=cap if fault=="reused" else "d"*64
    item=dict(sha256=target,parent_sha256=parent,domain="material" if fault=="physical" else "numerics")
    address="accuracy/bulk/wall"
    series=[parent,cap,target] if fault=="dependent" else [parent,target]
    proposal=dict(axis="wall_mesh",addresses=address,qoi="bulk",source="synthetic study",veto=fault=="veto",
                  hypothesis="wall gradient",alternative="solver drift",prediction="rise",falsifier="fall",review="fixture")
    plan=dict(veto=False,experiments={target:proposal},accuracy=dict(bulk=dict(wall=dict(axis="wall_mesh",series=series))))
    doc=dict(metrics={},numerical_verification=plan)
    check=dict(status=nv.UNKNOWN,axis="wall_mesh")
    prior=dict(status=nv.UNKNOWN,checks={address:check},termination="CONVERGED",reopen="VERIFIED",
               asset=parent,sample=dict(asset=parent),binding=dict(verification=wf.digest(plan)))
    origin=dict(asset=parent,decision="VERIFY",events=round_events.describe(base),verification=prior)
    trial,error=improve_case.assess(doc,row,{})
    assert error=="LIMIT_UNCONFIRMED"
    trial.update(reason=error,decision="INVALID")
    out=dict(history=[origin],best=None)
    nv.record(doc,dict(binding=dict(verification_sha256=wf.digest(plan))),row,trial,out)
    assert trial["decision"]=="INVALID" and not trial["verification"].get("sample")
    if fault=="bad count":
        trial["events"]["reopen_iterations"]="UNKNOWN"
    if fault=="foreign":
        trial["events"]["job_key"][2]="other"
    if fault=="stale":
        proposal["prediction"]="different"
    history=[origin,trial]
    before=wf.digest(history)
    assert nv.permitted(plan,target,item,trial["verification"],history=history)==(fault=="none")
    assert wf.digest(history)==before


@pytest.mark.parametrize("name",["terminal-c2.json","iteration-output.json","result.dat.h5",
                                  "result.cas.h5","readback.json","guard-"+"c"*32+".json"])
def test_changed_sealed_file(tmp_path,name):
    owner,base,row,folder=archive(tmp_path.resolve())
    (folder/name).write_bytes(b"{}")
    with pytest.raises(ValueError):
        owner.check(row,base)
