"""Synthetic evidence only. No solver or online consultant."""
import json
import time
from pathlib import Path

import pytest
from server import next_review as nr, research_agent, campaign, science_workflow as wf
from server.trial_policy import VERSION,continuation


@pytest.mark.parametrize("fault",["profile","budget_only","veto","explicit","expiry"])
def test_first_diagnostic_cannot_mask_the_actual_fyp_gap(tmp_path,monkeypatch,fault):
    """Synthetic saved Fluent data through assessment, consultation and the FYP projection."""
    from server import fyp, windows_job, numerical_verification as nv
    from test_numerical_verification import fixture, signal, review
    doc,row,events=fixture("fluent")
    plan=doc["numerical_verification"]
    doc.update(improvement=dict(trial_policy=VERSION,research_agent=True),revision=dict(authorized=True))
    plan["conditions"]["cold"].pop("budget")
    if fault=="profile":
        plan["flow"]=dict(uniform_inlet=True)
        for key in ("profile","transverse"):
            plan["conditions"][key]=dict(role="response",observed="face_"+key,unit="m/s")
            plan["signals"]["face_"+key]=dict(signal("m/s","inlet"),expression=key,
                    source="fluent_saved_face",normal="inward")
        plan["balances"]["power"]["budget"].pop("target")
    if fault=="explicit":
        plan["conditions"]["cold"]["budget"]=dict(kind="unverified")
    now=time.time_ns()
    end=now if fault=="expiry" else now+10**11
    row.update(first_submit_ns=end-14400*10**9,deadline_ns=end,empty_observed_ns=now-1,
               job_root_pid=12,job_created=34)
    monkeypatch.setattr(windows_job,"process_identity",lambda _:None)
    proof=review(doc,row,events)
    assert proof["status"]==nv.UNKNOWN and "no applicable" in proof["gaps"][0]
    original=wf.digest(proof)
    report=dict(submitted=1,deadline_ns=end,watch_end_tick=time.perf_counter_ns()+10**11,
                binding=dict(trial_policy_sha256=wf.digest(doc["improvement"])))
    history=[dict(verification=proof,decision="VERIFY",asset="grid",events=events,finished_ns=now-2)]
    calls=[]
    def consult(payload,until,**kw):
        calls.append((payload["role"],kw["prompt"]))
        return dict.fromkeys(kw["schema"]["required"],"fixture")
    monkeypatch.setattr(research_agent,"consult",consult)
    records=[]
    for _ in range(2):
        out=dict(state="DIAGNOSE",verification=proof,history=history,reason=proof["next_action"])
        if fault=="veto":
            out.update(state="HOLD_AGENT_REVIEW",reason="independent veto")
        if fault=="expiry":
            out.update(state="EXPIRED",reason="original deadline")
        nr.attach(tmp_path,doc,report,out,True)
        packet=out["next_review"]
        key=wf.digest({k:v for k,v in packet.items() if k not in ("record","research","remaining_s")})
        assert packet["record"]=="next-review-"+key+".json"
        records.append(key)
        event=fyp.decide(row,[],dict(improvement=out),now,doc=doc)
        assert not event["physical_pass"] and not packet["execution_authorized"]
        assert event["action"]==("EXPIRED_UNMET" if fault=="expiry" else "BLOCKED_REDIAGNOSE")
        assert event["deadline_ns"]==end and event["complete"]==(fault=="expiry")
        if fault=="profile":
            assert "condition/profile" in event["missing"] and "no applicable" not in event["missing"]
            assert "balance/power: 'target'" in proof["gaps"]
        elif fault=="budget_only":
            assert "diagnostic" in event["missing"] and "no applicable" not in event["missing"]
        elif fault=="explicit":
            assert event["missing"]==proof["next_action"]
        elif fault=="veto":
            assert event["missing"]=="independent veto"
        else:
            assert not calls
    assert records[0]==records[1] and wf.digest(proof)==original
    if fault!="expiry":
        assert [r for r,_ in calls]==["propose","review"]
        assert all(("diagnostic gaps" in p)==(fault in ("profile","budget_only")) for _,p in calls)


@pytest.mark.parametrize("fault",[None,"foreign","wrong-plan","missing-reopen","unknown-count","invalid-sample"])
def test_limit_preserves_only_bound_diagnostics(tmp_path,monkeypatch,fault):
    from server import managed_job,managed_workflow,numerical_verification as nv,saved_face_review as faces
    from test_numerical_verification import fixture,slab
    doc,template,events=fixture("fluent")
    plan=doc["numerical_verification"]=slab("base","refined","limit")
    plan.update(required_observations=["forward_flux"],equations=["energy","momentum"])
    doc.update(improvement=dict(trial_policy=VERSION,research_agent=True,corrections=[]),
               revision=dict(authorized=True))
    report=dict(submitted=1,deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11,
                binding=dict(verification_sha256=wf.digest(plan),trial_policy_sha256=wf.digest(doc["improvement"])))
    history=[]
    rows=[]
    for n,asset in enumerate(plan["builds"]):
        limit=asset=="limit"
        term="LIMIT_UNCONFIRMED" if limit else "CONVERGED"
        row=dict(template,input_sha256=asset,terminal_sha256="terminal-"+asset,deadline_ns=report["deadline_ns"],
                 first_submit_ns=report["deadline_ns"]-14400*10**9)
        event=dict(events,termination=term,job_key=["host","test","one","op","fluent",10+n,90+n,asset],
                   iteration_source="session-v1",reopen_iterations="MEASURED_ZERO",actual_iterations=50 if limit else n+1)
        scores={} if limit else wf.evaluate(doc["metrics"],row)
        proof=nv.assess(doc,row,event,scores,history)
        history.append(dict(asset=asset,decision="INVALID" if limit else "VERIFY",events=event,
                            scores=scores,verification=proof,reason=term if limit else None))
        rows.append(row)
    if fault=="foreign": history[1]["events"]["job_key"][3]="elsewhere"
    if fault=="wrong-plan": history[1]["verification"]["binding"]["verification"]="other"
    if fault=="missing-reopen": history[1]["events"]["reopen"]="NOT_VERIFIED"
    if fault=="unknown-count": history[-1]["events"]["reopen_iterations"]="UNKNOWN"
    if fault=="invalid-sample": proof["sample"]=history[1]["verification"]["sample"]
    out=dict(state="DIAGNOSE",history=history,verification=proof,reason=proof["next_action"])
    before=wf.digest(history)
    packet=nr.brief(doc,report,out)
    assert packet["prior_outcome"]=="UNCONFIRMED_CONVERGENCE" and not packet["execution_authorized"]
    assert packet["last_scores"]=={} and not packet["retained"]
    assert [c["asset"] for c in packet["checks"] if c["axis"]=="momentum"]==([] if fault else ["refined"])
    task=tmp_path/"task.json"
    task.write_text(wf.encode(doc))
    owner=managed_workflow.Enrollment(dict(action="RUN_AND_REVIEW"),"key",tmp_path,task,dict(doc,solver="fluent"))
    owner.folder.mkdir(parents=True)
    reads=[]
    def read(owner,base,row,trial,plan_hash):
        reads.append(trial["asset"])
        return dict(asset=trial["asset"],reader=dict(pid=trial["events"]["job_key"][5]+100,created_at=10),
                    observations=dict(zones={"in":{}},forward_flux=dict(by_zone={"in":1})))
    monkeypatch.setattr(faces,"_read",read)
    monkeypatch.setattr(campaign,"ledger_rows",lambda _:rows)
    monkeypatch.setattr(managed_job,"check_open",lambda:None)
    monkeypatch.setattr(managed_workflow,"expired",lambda _:False)
    token=managed_job.binding.set(owner)
    try:
        if fault:
            assert not faces.collect(owner.folder,doc,report,history)
        else:
            calls=[]
            def consult(payload,until,**kw):
                calls.append(payload["role"])
                assert "never score or fit a capped trial" in kw["prompt"]
                review=payload["diagnosis"]
                assert review["verification"]==proof and review["reason"]==proof["next_action"]
                assert review["checks"][0]["asset"]=="refined" and review["checks"][0]["axis"]=="saved_faces"
                assert [j["asset"] for j in review["saved_fields"]["jobs"]]==["base","refined"]
                return dict.fromkeys(kw["schema"]["required"],"synthetic")
            monkeypatch.setattr(research_agent,"consult",consult)
            for _ in range(2):
                nr.attach(owner.folder,doc,report,out,True)
                packet=out.pop("next_review")
                assert packet["research"]["state"]=="REVIEWED" and not packet["execution_authorized"]
            assert calls==["propose","review"]
    finally:
        managed_job.binding.reset(token)
    assert reads==([] if fault else ["base","refined"]*2)
    assert wf.digest(history)==before


@pytest.mark.parametrize("fault",[None,"damaged","reopen","residual","count","unknown"])
def test_limit_is_not_a_missing_save(fault):
    from server import numerical_verification as nv
    from test_numerical_verification import fixture
    doc,row,event=fixture("fluent")
    event.update(termination="LIMIT_UNCONFIRMED",reopen_iterations="MEASURED_ZERO",actual_iterations=3000)
    if fault=="damaged": event["save"]="CHECKPOINT_CHANGED"
    if fault=="reopen": event["reopen"]="NOT_VERIFIED"
    if fault=="residual": row["active_at_close"]=1
    if fault=="count": row["readback"]["iteration_evidence"]="UNKNOWN"
    if fault=="unknown": event["termination"]="UNKNOWN"
    result=nv.assess(doc,row,event,{})
    assert result["status"]==nv.UNKNOWN and not result["checks"] and not result["paper_scores"]
    assert "binding" not in result and "sample" not in result
    assert ("LIMIT_UNCONFIRMED" in result["next_action"])==(fault is None)
    if not fault:
        assert "verify original terminal" not in result["next_action"]


@pytest.mark.parametrize("error",["FIELD_TOO_LONG","BLANK_FIELD","MISSING_FIELD","EXTRA_FIELD",
    "NOT_A_STRING","NOT_AN_OBJECT","TOOL_TIMEOUT","TOOL_ERROR","INVALID_RESPONSE","UNKNOWN_ASSET",
    "ASSET_MISMATCH","IDENTICAL_HYPOTHESES","DEADLINE_ELAPSED",None])
def test_independent_diagnostic_reply(monkeypatch,error):
    asset="a"*64
    packet=dict(deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11,
        untried={asset:dict(diagnostic_only=True,eligible_for_review=False)},execution_authorized=False)
    calls=[]
    def consult(payload,until,**kw):
        calls.append(payload["role"])
        fields=kw["schema"]["required"]
        assert "1800" in kw["prompt"] and all(k in kw["prompt"] for k in fields)
        answer=dict.fromkeys(fields,"observed")
        answer.update(asset=asset,alternative="different",reason="a"*1800)
        if payload["role"]=="propose":
            return answer
        assert payload["prior"]==[dict(role="propose",answer=answer)]
        if error=="TOOL_TIMEOUT":raise TimeoutError("sensitive")
        if error=="TOOL_ERROR":raise RuntimeError("sensitive")
        if error=="INVALID_RESPONSE":raise ValueError("sensitive")
        if error=="DEADLINE_ELAPSED":monkeypatch.setattr(nr.managed_job,"remaining",lambda _:0)
        if error=="FIELD_TOO_LONG":answer["reason"]="sensitive"+"x"*1792
        if error=="BLANK_FIELD":answer["hypothesis"]="  "
        if error=="MISSING_FIELD":del answer["alternative"]
        if error=="EXTRA_FIELD":answer["sensitive"]="sensitive"
        if error=="NOT_A_STRING":answer["asset"]=["sensitive"]
        if error=="NOT_AN_OBJECT":return ["sensitive"]
        if error=="UNKNOWN_ASSET":answer["asset"]="sensitive"
        if error=="ASSET_MISMATCH":answer["asset"]="NONE"
        if error=="IDENTICAL_HYPOTHESES":answer["alternative"]=" observed "
        return answer
    monkeypatch.setattr(research_agent,"consult",consult)
    result=nr.dispatch(packet,{})
    assert calls==["propose","review"] and "sensitive" not in json.dumps(result)
    assert result.get("reason")==error and not packet["execution_authorized"]
    if error:
        assert result["state"]==("EXPIRED" if error=="DEADLINE_ELAPSED" else "PENDING")
        assert result["failed_role"]=="review" and len(result["reviews"])==1
    else:
        assert result["state"]=="REVIEWED" and len(result["reviews"])==2


def test_only_resume_proposal_for_unchanged_evidence(tmp_path,monkeypatch):
    cfg=dict(trial_policy=VERSION,research_agent=True)
    doc=dict(improvement=cfg,revision=dict(authorized=True))
    report=dict(submitted=1,deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11,
                binding=dict(trial_policy_sha256=wf.digest(cfg)))
    calls=[]
    def consult(payload,until,**kw):
        calls.append(payload["role"])
        if len(calls)==2:raise TimeoutError("private")
        return dict.fromkeys(kw["schema"]["required"],"review evidence")
    monkeypatch.setattr(research_agent,"consult",consult)
    def run():
        out=dict(state="DIAGNOSE")
        nr.attach(tmp_path,doc,report,out,True)
        return out["next_review"]["research"]
    assert run()["state"]=="PENDING"
    assert run()["state"]==run()["state"]=="REVIEWED"
    assert calls==["propose","review","review"]
    report["native_asset"]="changed"
    assert run()["state"]=="REVIEWED"
    assert calls[-2:]==["propose","review"]


@pytest.mark.parametrize("location",["autonomy","top"])
def test_first_fork_and_direct_build(tmp_path,location,monkeypatch):
    task=tmp_path/"task.json"
    doc=dict(case_id="A",paper="test",plan="plan.json",paper_file="input.txt",
        model=dict(required=["wall"],built=dict(wall="log")),physics=dict(wall="heated"),
        metrics=dict(T=dict(reference=100,unit="K",definition="mean",source="table")),
        revision=dict(authorized=True))
    if location=="top":
        doc["trial_policy"]=VERSION
    else:
        doc["autonomy"]=dict(trial_policy=VERSION)
    task.write_text(json.dumps(doc))
    (tmp_path/"input.txt").write_text("synthetic")
    (tmp_path/"recipe.java").write_text("synthetic")
    (tmp_path/"plan.json").write_text(json.dumps(dict(case_id="A",paper="test",recipe="recipe.java")))
    report=dict(verdict="REVIEW",submitted=1)
    assert continuation(doc,report,True)=="NO_IMPROVEMENT_PLAN"
    def inspect(path,status=False):
        assert status
        return [dict(state="NOT_STARTED")]
    monkeypatch.setattr(wf.local_cases,"run",inspect)
    result,folder=wf.run(task,False,True)
    compiled=Path(result["effective_task"])
    assert campaign.compile_task(task)==compiled
    effective=wf.read(compiled)
    assert continuation(effective,report,True)=="ENTER_CORRECTION"
    assert wf.read(folder/"build.json")["trial_policy_sha256"]==wf.digest(effective["improvement"])
    assert wf.read(task)==doc
    (folder/"submitted.json").write_text("{}")
    assert campaign.compile_task(task)==task
    task.write_text(json.dumps(dict(doc,revision=dict(authorized=False))))
    assert campaign.compile_task(task)==task


def test_short_distinct_frozen_candidate():
    hour=3600*10**9
    pool={k:(i,dict(domain=v),{}) for i,(k,v) in enumerate(
        [("old","flow"),("mesh","numerics"),("tap","metric"),("long","geometry")])}
    cost=dict(source="same size run",elapsed_s=1200,prediction="correct sampling",falsifier="no shift")
    cfg=dict(trial_costs=dict(mesh=cost,tap=cost))
    history=[dict(method="numerics",decision="INVALID")]
    def choose(left):
        return nr.rank_prepared(cfg,pool,["old"],history,["numerics"],left,99*60*10**9,60*10**9)
    assert choose(49*60*10**9)[-1]=="tap"
    assert not choose(1260*10**9)
    cost["source"]=""
    assert not choose(hour)


def test_revert_review_and_expiry(tmp_path,monkeypatch):
    doc=dict(metrics={"dp":{"definition":"pressure drop"},"R":{"definition":"thermal resistance"}},
             improvement=dict(trial_policy=VERSION,research_agent=True),revision=dict(authorized=True))
    report=dict(submitted=1,deadline_ns=time.time_ns()+2940*10**9,watch_end_tick=time.perf_counter_ns()+2940*10**9,binding=dict(adjustable={},trial_policy_sha256=wf.digest(doc["improvement"])))
    best=dict(asset="best",decision="KEEP",scores={"dp":dict(status="FAIL",mode="relative",actual=395.66,reference=100)})
    last=dict(asset="last",method="numerics",decision="INVALID",events=dict(termination="LIMIT_UNCONFIRMED"))
    out=dict(state="INSUFFICIENT_TIME",best=best,history=[best,last],comparable_trial_s=5940)
    calls=[]
    def fake(payload,until,**kw):
        calls.append(payload["role"])
        assert until==report["deadline_ns"] and kw["watch_end_tick"]==report["watch_end_tick"]
        return dict.fromkeys(kw["schema"]["required"],"synthetic")
    monkeypatch.setattr(research_agent,"consult",fake)
    nr.attach(tmp_path,doc,report,out,True)
    packet=out.pop("next_review")
    assert packet["comparisons"]["dp"]["signed_relative_error"]==pytest.approx(2.9566)
    assert packet["retained"]=="best" and packet["prior_outcome"]=="UNCONFIRMED_CONVERGENCE"
    assert [c["axis"] for c in packet["checks"]]==["flow","sections","boundary","thermal"]
    assert packet["execution_authorized"] is False and packet["comparable_trial_s"]>packet["remaining_s"]
    nr.attach(tmp_path,doc,report,out,True)
    assert calls==["propose","review"]
    out.pop("next_review")
    nr.attach(tmp_path,doc,report,dict(out,state="EXPIRED"),True)
    report["watch_end_tick"]=1
    nr.attach(tmp_path,doc,report,out,True)
    assert out.pop("next_review")["remaining_s"]==0 and len(calls)==2
    report["deadline_ns"]=1
    nr.attach(tmp_path,doc,report,out,True)
    assert out["next_review"]["remaining_s"]==0 and len(calls)==2
