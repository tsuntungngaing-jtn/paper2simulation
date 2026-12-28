"""Synthetic evidence only. No solver or online consultant."""
import json
import time
from pathlib import Path

import pytest
from server import next_review as nr, research_agent, campaign, science_workflow as wf
from server.trial_policy import VERSION,continuation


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
