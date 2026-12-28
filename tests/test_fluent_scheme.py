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


# Order is chosen by the synthetic researcher, not by the insertion order of the files.
# A local veto removes only its target. A case hold survives the next workflow_run.
JOINT = {
    "transport_first": ("k","mesh","epsilon"),
    "mesh_first": ("mesh","epsilon","k"),
    "mesh_over_budget": ("epsilon","k"),
    "reject_mesh": ("mesh","k","epsilon"),
    "reject_transport": ("k","mesh","epsilon"),
    "mixed_transport": ("mesh","epsilon"),
    "incomplete_transport": ("mesh","epsilon"),
    "changed_pinned": (),
    "joint_hold": ("epsilon",),
}


@pytest.mark.parametrize("decision",["ACCEPT","HOLD","VETO","expired","stale","case_hold","late","two",
                                     "no_seed","study_no_seed","siblings",*JOINT])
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
    if decision in ("two","late") or decision in JOINT:
        cfg["response_schemes"]["epsilon/scheme"]=dict(case="e.cas.h5",qoi="bulk",source="synthetic dissipation")
    doc.update(improvement=cfg,revision=dict(authorized=True,reason="numerics",stop_receipt="stop.json"),
               plan="plan.json")
    nv=doc["numerical_verification"]
    nv["builds"][parent]=nv["builds"].pop("grid")
    nv["experiments"]={seed:dict(veto=True)}
    if decision=="siblings":
        del cfg["response_schemes"]
        second=build(root/"local.cas.h5",mesh=3)
        cfg["corrections"].append(dict(trial,case="local.cas.h5",sha256=second))
        nv["accuracy"]["bulk"]={}
        for h,axis in ((seed,"space"),(second,"local_mesh")):
            nv["builds"][h]=dict(nv["builds"][parent],mesh=axis)
            nv["accuracy"]["bulk"][axis]=dict(series=[parent,h],method="sensitivity",axis=axis,
                unit="K",window="steady",definition="mean",next_check="resolve gradient")
            nv["experiments"][h]=dict(veto=False,axis=axis,qoi="bulk",addresses="accuracy/bulk/"+axis,
                source=trial["source"],hypothesis="truncation",alternative="stopping",
                prediction="bulk falls",falsifier="bulk rises",review="synthetic")
    if decision in ("no_seed","study_no_seed"):
        del cfg["corrections"]
        nv["experiments"]={}
        if decision=="study_no_seed":
            cfg["parameter_learning"]="study-v3"
            doc.update(study={"intent":"test"},construction={"intent":"test"})
    if decision in JOINT:
        stamps=dict(mesh=seed,k=build(root/"k.cas.h5",k=1),epsilon=build(root/"e.cas.h5",e=1))
        if decision=="changed_pinned":
            cfg["response_schemes"]["k/scheme"]["sha256"]=stamps["k"]
        nv["builds"][seed]=dict(nv["builds"][parent],mesh="refined slab")
        nv["experiments"][seed]=dict(veto=False,axis="space",addresses="accuracy/bulk/solution",
            source=trial["source"],hypothesis="spatial truncation",alternative="transport diffusion",
            prediction="bulk decreases",falsifier="bulk rises",review="synthetic refinement review")
        cfg["trial_costs"]={stamp:dict(elapsed_s=14400 if decision=="mesh_over_budget" and key=="mesh" else 2,
            source="synthetic comparable runs with save and reopen",prediction="bulk decreases",
            falsifier="bulk rises") for key,stamp in stamps.items()}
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
    offered=[]
    def consult(payload,until,**kwargs):
        calls.append(payload["role"])
        if decision=="siblings":
            options=payload["options"]
            assert set(options)==({second} if rows else {seed,second})
            if rows:
                assert "accuracy/bulk/local_mesh" not in payload["checks"]
                assert options[second]["parent_check"]["asset"]==parent
                assert options[second]["parent_check"]["check"]["status"]=="NEEDS_EVIDENCE"
        if decision in JOINT:
            if payload["role"]=="propose":
                offered.append(payload["options"])
                name=JOINT[decision][len(offered)-1]
                return dict(asset=stamps[name],hypothesis="spatial error" if name=="mesh" else "transport diffusion",
                            alternative="boundary error",prediction="bulk decreases",falsifier="bulk rises",
                            evidence="synthetic",next_check="compare the reopened bulk to the common parent")
            assert payload["options"]==offered[-1]
            choice=payload["proposal"]["asset"]
            verdict="HOLD" if decision=="joint_hold" else "ACCEPT"
            if decision in ("reject_mesh","reject_transport") and len(offered)==1:
                verdict="VETO"
            return dict(asset=choice,decision=verdict,reason="synthetic independent review")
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
        child_row=dict(base,revision_of=parent,metrics=doc["metrics"],
                       correction_contract=contract,started_ns=first+10**9,finished_ns=first+2*10**9,
                       plan_sha256=m.lc.fr.content_digest(wf.read(path)))
        if decision=="siblings":
            assert record is None and correction[-1]["review"]["decision"]=="ACCEPT"
        elif wf.read(path)["case_sha256"]==seed:
            assert decision in JOINT and record is None
            assert correction[-1]["review"]==dict(asset=seed,decision="ACCEPT",reason="synthetic independent review")
        else:
            assert record["review"]["review"]["decision"]=="ACCEPT"
            child_row["scheme_trial"]=record
        child_row.update(saved(root/f"child{len(rows)}",root/wf.read(path)["case"]))
        child_row["readback"]=base["readback"]
        if decision in JOINT:
            child_row["readback"]=dict(base["readback"],raw=dict(base["readback"]["raw"],bulk=135-len(rows)))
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
            if decision in ("no_seed","study_no_seed"):
                return improve_case.run(task,True)
            return corrective.run(task,report,root,doc,out,lambda state,**kw:dict(out,state=state,**kw),True)
        finally:
            m.managed_job.binding.reset(token)
    service=m.Service(task,original)
    if decision in ("no_seed","study_no_seed"):
        report.update(verdict="REVIEW",submitted=False)
        monkeypatch.setattr(wf,"run",lambda *a,**kw:(report,root))
    monkeypatch.setattr(service,"work",work)
    api=m.create(service)
    def submit():
        asyncio.run(api.call_tool("workflow_run",dict(operation_id="op",enrollment_sha256=original)))
        return service.future.result()
    try:
        if decision=="siblings":
            result=submit()
            assert result["state"]=="DIAGNOSE" and result["new_submissions"]==2,result
            assert [r["input_sha256"] for r in rows]==[seed,second]
            assert all((r["revision_of"],r["first_submit_ns"],r["deadline_ns"])==(parent,first,end) for r in rows)
            assert result["best"] is None and all(t["decision"]=="VERIFY" for t in result["history"])
            assert "accuracy/bulk/space" not in result["verification"]["checks"]
            assert submit()["new_submissions"]==0 and calls==["propose","review"]*2
            assert m.sha(task)==original
            return
        if decision in JOINT:
            if decision=="incomplete_transport":
                (root/"k.cas.h5").write_bytes(b"partial HDF")
            if decision in ("mixed_transport","changed_pinned"):
                build(root/"k.cas.h5",k=1,mesh=2)
            if decision=="changed_pinned":
                with pytest.raises(ValueError,match="changed frozen scheme"):
                    submit()
                assert not calls and not rows and m.sha(task)==original
                return
            result=submit()
            state={"mesh_over_budget":"INSUFFICIENT_TIME","joint_hold":"HOLD_AGENT_REVIEW"}.get(decision,"DIAGNOSE")
            assert result["state"]==state,result
            order=JOINT[decision]
            selected=() if decision=="joint_hold" else order[1:] if decision.startswith("reject_") else order
            remaining=set(stamps.values())
            if decision=="mesh_over_budget":
                remaining.remove(seed)
            if decision in ("mixed_transport","incomplete_transport"):
                remaining.remove(stamps["k"])
                assert result["scheme_exclusions"]["k/scheme"]
            assert len(offered)==len(order)
            for option,name in zip(offered,order):
                assert set(option)==remaining
                assert all(v["cost_ns"]==2*10**9 for v in option.values())
                assert all(v["experiment"]["axis"]==("space" if h==seed else "scheme")
                           for h,v in option.items())
                remaining.remove(stamps[name])
            assert [r["input_sha256"] for r in rows]==[stamps[name] for name in selected]
            assert result["new_submissions"]==len(selected)
            for i,(name,row) in enumerate(zip(selected,rows)):
                assert (row["first_submit_ns"],row["deadline_ns"],row["revision_of"])==(first,end,parent)
                evidence=result["history"][i+1]["verification"]
                if name=="mesh":
                    assert "scheme_trial" not in row and "scheme_receipt" not in evidence
                else:
                    field=name+"/scheme"
                    assert evidence["scheme_receipt"]["orders"][field]==1
                    assert evidence["checks"]["scheme/"+field]["delta"]==-5-i
            replay=submit()
            assert replay["state"]==state and replay["new_submissions"]==0
            assert calls==["propose","review"]*len(order) and len(rows)==len(selected)
            assert m.sha(task)==original
            return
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
        assert len(rows)==dict(ACCEPT=1,late=1,two=2,no_seed=1,study_no_seed=1).get(decision,0)
        assert m.sha(task)==original
    finally:
        service.disconnect()
