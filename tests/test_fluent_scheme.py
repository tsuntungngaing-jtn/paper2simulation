"""Real HDF containers, synthetic workers/reviewers. No commercial solver."""
import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
import time
import shutil

import h5py
import pytest

from server import (case_revision, corrective, fluent_scheme as fs, improve_case, managed_workflow as m,
                    research_agent, science_review, science_workflow as wf, windows_job)
from test_numerical_verification import fixture


def build(path,k=0,e=0,zone=b"water",mesh=1):
    with h5py.File(path,"w") as h:
        h.create_dataset("settings/Version",data=[b"24.2"],dtype="S5")
        h.create_dataset("settings/Solver",data=[b"ANSYS_FLUENT"],dtype="S13")
        h.create_dataset("settings/Thread Variables",data=[zone],dtype="S12")
        h["meshes/1/cells"]=[mesh]
        h.create_dataset("settings/Rampant Variables",dtype="S256",data=[(
            "(37 (\n(rp-ke? #f)\n(case-config ((rp-ke? . #t) (rp-turb? . #t)))\n"
            f"(k/scheme {k})\n(epsilon/scheme {e})\n))").encode()])
    return m.sha(path)


def saved(path,asset):
    path.mkdir()
    shutil.copyfile(asset,path/"current.cas.h5")
    shutil.copyfile(asset,path/fs.PAIR[0])
    (path/fs.PAIR[1]).write_bytes(asset.name.encode())
    hashes={name:m.sha(path/name) for name in fs.PAIR}
    (path/"saved.json").write_text(wf.encode(hashes))
    return dict(folder=str(path),input_sha256=m.sha(asset),saved=hashes,terminal_sha256=asset.name,readback=dict(pid=42))


@pytest.mark.parametrize("side",[0,1])
@pytest.mark.parametrize("member",[0,1,"both"])
def test_same_mesh_crossed_pair(tmp_path,side,member):
    rows=[]
    for i in range(2):
        asset=tmp_path/f"trial{i}.cas.h5"
        build(asset,k=i,e=1-i)
        rows.append(saved(tmp_path/str(i),asset))
    own,other=rows[side],rows[1-side]
    assert fs.pair(own)["orders"]=={"k/scheme":side,"epsilon/scheme":1-side}
    assert fs.pair(other)["orders"]!=fs.pair(own)["orders"]
    for i,name in enumerate(fs.PAIR):
        if member in (i,"both"):
            shutil.copyfile(tmp_path/str(1-side)/name,tmp_path/str(side)/name)
    with pytest.raises(ValueError,match="CAS/DAT"):
        fs.pair(own)


@pytest.mark.parametrize("change",[dict(k=1,mesh=2),dict(k=1,zone=b"salt"),dict(k=1,e=1),dict(e=1),{}])
def test_one_control_only(tmp_path,change):
    plan=dict(case="baseline.cas.h5",version="24.2",solver="fluent")
    base=dict(input_sha256=build(tmp_path/plan["case"]))
    build(tmp_path/"slot.cas.h5",**change)
    doc=dict(metrics={"bulk":{}},improvement=dict(response_schemes={"k/scheme":
        dict(case="slot.cas.h5",source="test",qoi="bulk")}))
    with pytest.raises(ValueError,match="isolated"):
        fs.candidate(tmp_path,doc,plan,base,"k/scheme")


@pytest.mark.parametrize("decision",["ACCEPT","HOLD","VETO","expired","stale","case_hold","late","two"])
def test_workflow_late_trial(tmp_path,monkeypatch,decision):
    root=tmp_path.resolve()
    task=root/"task.json"
    doc,base,events=fixture("fluent")
    parent=build(root/"base.cas.h5")
    base.update({k:v for k,v in saved(root/"baseline",root/"base.cas.h5").items() if k!="readback"})
    base["readback"].update(pid=42)
    base["readback"]["raw"]["bulk"]=140
    plan=dict(paper="test",case_id="one",operation_id="op",case="base.cas.h5",version="24.2",
              solver="fluent",case_sha256=parent)
    (root/"plan.json").write_text(wf.encode(plan))
    (root/"stop.json").write_text("{}")
    seed=build(root/"grid.cas.h5",mesh=2)
    trial=dict(case="grid.cas.h5",sha256=seed,domain="numerics",parent_sha256=parent,
               origin="NEW_FROM_PAPER",source="synthetic mesh")
    cfg=dict(prepared=True,corrections=[trial],research_agent=True,trial_policy="response-v1",
             response_schemes={"k/scheme":dict(case="k.cas.h5",qoi="bulk",source="synthetic transport")})
    if decision in ("two","late"):
        cfg["response_schemes"]["epsilon/scheme"]=dict(case="e.cas.h5",qoi="bulk",source="synthetic dissipation")
    doc.update(improvement=cfg,revision=dict(authorized=True,reason="numerics",stop_receipt="stop.json"),
               plan="plan.json")
    nv=doc["numerical_verification"]
    nv["builds"][parent]=nv["builds"].pop("grid")
    nv["experiments"]={seed:dict(veto=True)}
    task.write_text(wf.encode(doc))
    original=m.sha(task)
    binding=dict(trial_policy_sha256=wf.digest(cfg),verification_sha256=wf.digest(nv),asset_sha256=parent)
    report=dict(binding=binding,queue=[])
    (root/"submitted.json").write_text(wf.encode(binding))
    first=time.time_ns()-10**10
    end=first+m.lc.FOUR_HOURS_NS
    base.update(first_submit_ns=first,deadline_ns=end,finished_ns=first+10**9,
                watch_end_tick=time.perf_counter_ns()+end-time.time_ns(),workflow_owner="owner",
                plan_sha256=m.lc.fr.content_digest(plan),science_snapshot_sha256=wf.digest(binding))
    owner=SimpleNamespace(task=task,key="owner",parent=base["terminal_sha256"],folder=root,
                          check=lambda r,b:None)
    rows=[]
    calls=[]
    def consult(payload,until,**kwargs):
        calls.append(payload["role"])
        if payload["role"]=="propose":
            return dict(asset=next(iter(payload["options"])),hypothesis="transport diffusion",
                        alternative="boundary error",prediction="bulk decreases",falsifier="bulk rises",
                        evidence="synthetic",next_check="read retained flux")
        if decision=="late" and len(calls)==2:
            return dict(asset=payload["proposal"]["asset"],decision="VETO",reason="local only")
        return dict(asset=payload["proposal"]["asset"],decision=decision if decision in ("HOLD","VETO")
                    else "ACCEPT",reason="synthetic reviewer")
    def run(path,execute,child,correction,contract):
        if decision=="stale":
            base["terminal_sha256"]="changed"
        record=corrective.verify_release(root,base,child,wf.read(path),wf.read(path)["case_sha256"],correction,rows)
        assert record["review"]["review"]["decision"]=="ACCEPT"
        child_row=dict(base,scheme_trial=record,revision_of=parent,metrics=doc["metrics"],
                       correction_contract=contract,started_ns=first+10**9,finished_ns=first+2*10**9,
                       plan_sha256=m.lc.fr.content_digest(wf.read(path)))
        child_row.update(saved(root/f"child{len(rows)}",root/wf.read(path)["case"]))
        child_row["readback"]=base["readback"]
        rows.append(child_row)
        return dict(state="CLOSED",new_submissions=1)
    monkeypatch.setattr(research_agent,"consult",consult)
    monkeypatch.setattr(case_revision,"run",run)
    monkeypatch.setattr(windows_job,"lock_input",lambda p:nullcontext())
    monkeypatch.setattr(improve_case,"history",lambda *a:(base,list(rows)))
    monkeypatch.setattr(improve_case,"assess",lambda doc,row,point:(dict(asset=row["input_sha256"],
        events=events,scores=science_review.evaluate(doc["metrics"],row),point=point,residuals=dict(bulk=2)),None))
    def work(operation):
        token=m.managed_job.binding.set(owner)
        out=dict(history=[],best=None,new_submissions=0)
        try:
            return corrective.run(task,report,root,doc,out,lambda state,**kw:dict(out,state=state,**kw),True)
        finally:
            m.managed_job.binding.reset(token)
    service=m.Service(task,original)
    monkeypatch.setattr(service,"work",work)
    api=m.create(service)
    def submit():
        asyncio.run(api.call_tool("workflow_run",dict(operation_id="op",enrollment_sha256=original)))
        return service.future.result()
    try:
        assert submit()["state"]=="DIAGNOSE"
        assert not calls and not rows
        build(root/"k.cas.h5",k=1)
        if decision in ("late","two"):
            if decision=="late":
                assert submit()["state"]=="HOLD_AGENT_REVIEW" and not rows
            build(root/"e.cas.h5",e=1)
        if decision=="expired":
            base["first_submit_ns"]-=m.lc.FOUR_HOURS_NS
            base["deadline_ns"]-=m.lc.FOUR_HOURS_NS
            base["finished_ns"]-=m.lc.FOUR_HOURS_NS
            assert submit()["state"]=="EXPIRED" and not calls
        elif decision=="stale":
            with pytest.raises(ValueError,match="owner"):
                submit()
        elif decision=="case_hold":
            from server import prepared_review
            original_receipt=prepared_review.receipt
            monkeypatch.setattr(prepared_review,"receipt",lambda *a:dict(vetoes={},review=dict(decision="HOLD")))
            with pytest.raises(ValueError,match="hold"):
                submit()
            monkeypatch.setattr(prepared_review,"receipt",original_receipt)
        else:
            result=submit()
            assert result["state"]==("HOLD_AGENT_REVIEW" if decision in ("HOLD","VETO") else "DIAGNOSE"),result
            if rows:
                field=rows[-1]["scheme_trial"]["change"]["field"]
                assert result["verification"]["scheme_receipt"]["orders"][field]==1
                assert result["verification"]["checks"]["scheme/"+field]["delta"]==0
                assert rows[0]["deadline_ns"]==end and rows[0]["first_submit_ns"]==first
            assert submit()["new_submissions"]==0
            assert calls==["propose","review"]*(2 if decision in ("late","two") else 1)
        assert len(rows)==dict(ACCEPT=1,late=1,two=2).get(decision,0) and m.sha(task)==original
    finally:
        service.disconnect()
