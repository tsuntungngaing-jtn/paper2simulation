"""Synthetic saved COMSOL quantities. No solver or external research process."""
import hashlib
import json
import time

import pytest

from server import (implementation_controls as controls, research_agent,
                    science_workflow as wf, improve_case)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixture(root):
    parent=b"double n=/*p2s:bands*/1; double load=3;"
    (root/"base.java").write_bytes(parent)
    (root/"source.txt").write_bytes(b"Table A. Mesh along heat source.")
    candidate=sha(parent.replace(b"*/1;",b"*/2.0;"))
    proposal=dict(key="bands",initial=1,hypothetical=2,factor="local_mesh",sha256=candidate,
                  source="Table A",hypothesis="gradient",alternative="end losses",falsifier="peak rises")
    doc=dict(paper_file="source.txt",improvement=dict(trial_policy="response-v1",research_agent=True,
             diagnostic_proposals=[proposal],fixed_fields=["load"]),
             metrics=dict(peak=dict(unit="K",reference=300,source="table",definition="peak T")),
             diagnostic_readbacks=dict(flow=dict(domain="flow",reference=2,abs_tol=.1,source="test",
                                                  definition="signed flux",unit="kg/s")))
    reader=b"3\npeak\t400\nflow\t2\n"
    native=root/"native"
    native.mkdir()
    (native/"independent.tsv").write_bytes(reader)
    (native/"model.mph").write_bytes(b"synthetic")
    (native/"results.csv").write_bytes(b"synthetic results")
    row=dict(solver="comsol",state="CLOSED",input_sha256=sha(parent),submissions=1,active_at_close=0,
             first_submit_ns=time.time_ns(),finished_ns=time.time_ns(),exit_code=0,job_root_pid=1,
             ready=dict(folder=str(native),java_pid=2),independent_pid=3,independent_sha256=sha(reader),
             returned=dict(solved=True),readback=dict(quantities={
                 k:dict(computed=v,reopened=v) for k,v in (("peak",400),("flow",2))}))
    row["readback"].update(mph_sha256=sha(b"synthetic"),csv_sha256=sha(b"synthetic results"))
    row.update(folder=str(root),deadline_ns=row["first_submit_ns"]+14400*10**9,watch_end_tick=time.perf_counter_ns()+14400*10**9)
    trial,error=improve_case.assess(doc,row,controls.initial(doc))
    assert not error
    trial.update(decision="KEEP",elapsed_s=20,selected_after=trial["asset"])
    out=dict(history=[trial])
    note=dict(unresolved=[],text_pages=1,paper_sha256=sha((root/"source.txt").read_bytes()),
              knowledge=dict(numerics=dict(hits=[],page_leads=["Table A"],query="mesh")))
    def review(point,replay=False):
        return controls.review_control(root,root,doc,dict(recipe="base.java"),row,row,out,note,point,
                                       wf.digest(doc),replay,10**9)
    return doc,row,out,note,review


def test_pending_is_not_permission(tmp_path,monkeypatch):
    doc,row,out,note,review=fixture(tmp_path)
    monkeypatch.setattr(research_agent,"consult",lambda *a,**kw:pytest.fail("unexpected consultation"))
    proposal=doc["improvement"]["diagnostic_proposals"][0]
    assert "controls" not in doc and "numerical_verification" not in doc
    key=proposal["sha256"]
    point,method=controls.choose(doc,out,note)
    assert method=="RESOLUTION_CHECK" and point=={"bands":2}
    with pytest.raises(ValueError,match="control change"):
        review(dict(point,load=4))
    proposal["sha256"]="a"*64
    with pytest.raises(ValueError,match="recipe"):
        review(point)
    proposal["sha256"]=key
    for field,value in (("factor","material"),("key","load"),("source"," "),("veto",True)):
        old=proposal[field] if field in proposal else False
        proposal[field]=value
        with pytest.raises(ValueError):
            controls.choose(doc,out,note)
        proposal[field]=old
    note["knowledge"]["numerics"]["page_leads"]=[]
    assert controls.choose(doc,out,note)==(None,"NO_RELEVANT_REFERENCE")
    row.pop("independent_sha256")
    with pytest.raises(ValueError,match="independent reopen"):
        review(point)


def test_flow_mismatch_or_unresolved_readback_cannot_trigger_refinement(tmp_path):
    doc,row,out,note,review=fixture(tmp_path)
    for value in (dict(computed=3,reopened=3),{}):
        row["readback"]["quantities"]["flow"]=value
        trial,error=improve_case.assess(doc,row,controls.initial(doc))
        assert error=="CORRECT_MODEL" and trial["diagnosis"] and "residuals" not in trial
        assert controls.choose(doc,dict(history=[trial]),note)==(None,"DIAGNOSE")


def test_prepared_only_one_input_change(tmp_path):
    doc,row,out,note,review=fixture(tmp_path)
    raw=(tmp_path/"base.java").read_bytes()
    pool={}
    for i,data in enumerate((raw.replace(b"*/1",b"*/2.0"),raw.replace(b"*/1",b"*/2").replace(b"=3",b"=4"),
                             raw.replace(b"load",b"power"))):
        name=f"v{i}.java"
        (tmp_path/name).write_bytes(data)
        pool[sha(data)]=(i,dict(recipe=name,domain="numerics"),{})
    prepared=controls.prepared_changes(tmp_path,dict(recipe="base.java"),row,pool)
    assert list(prepared)==[next(iter(pool))]
    (tmp_path/"v0.java").write_bytes(raw)
    with pytest.raises(ValueError,match="prepared recipe"):
        controls.prepared_changes(tmp_path,dict(recipe="base.java"),row,pool)


def test_authority_is_bound_to_candidate_and_original_clock(tmp_path,monkeypatch):
    doc,row,out,note,review=fixture(tmp_path)
    point,_=controls.choose(doc,out,note)
    calls=[]
    def consult(ctx,*args,**kwargs):
        calls.append(ctx["role"])
        asset,=ctx["options"]
        if ctx["role"]=="review":
            return dict(asset="b"*64,decision="ACCEPT",reason="foreign")
        return dict(asset=asset,hypothesis="gradient",alternative="end losses",prediction="peak falls",
                    evidence="Table A",falsifier="peak rises",next_check="inspect heat flux")
    monkeypatch.setattr(research_agent,"consult",consult)
    with pytest.raises(ValueError,match="unbound"):
        review(point)
    assert not list(tmp_path.glob("prepared-*.json"))
    row["watch_end_tick"]=time.perf_counter_ns()-1
    with pytest.raises(TimeoutError):
        review(point)
    assert calls==["propose","review"]


@pytest.mark.parametrize("role",["propose","review"])
@pytest.mark.parametrize("fault,field",[
    ("NOT_AN_OBJECT",None),("MISSING_FIELD","asset"),("EXTRA_FIELD",None),
    ("NOT_A_STRING","asset"),("BLANK_FIELD","asset"),("UNKNOWN_ASSET","asset")])
def test_rejected_response_is_scoped_and_redacted(tmp_path,monkeypatch,role,fault,field):
    doc,row,out,note,review=fixture(tmp_path)
    point,_=controls.choose(doc,out,note)
    calls=[]
    def consult(data,*args,**kwargs):
        calls.append(data["role"])
        asset,=data["options"]
        answer={k:k for k in kwargs["schema"]["required"]}
        answer["asset"]=asset
        if data["role"]!=role:
            return answer
        if fault=="NOT_AN_OBJECT": return ["private"]
        if fault=="MISSING_FIELD": del answer["asset"]
        if fault=="EXTRA_FIELD": answer["private-key"]="private"
        if fault=="NOT_A_STRING": answer["asset"]=["private"]
        if fault=="BLANK_FIELD": answer["asset"]="  "
        if fault=="UNKNOWN_ASSET": answer["asset"]=row["input_sha256"]
        return answer
    monkeypatch.setattr(research_agent,"consult",consult)
    with pytest.raises(ValueError,match="unbound prepared response") as exc:
        review(point)
    request,=tmp_path.glob("options-*.json")
    # The ordinary COMSOL path stores at most 240 characters of the reason.
    assert json.loads(str(exc.value)[:240])==dict(error="unbound prepared response",role=role,
        field=field,code=fault,request=sha(request.read_bytes()))
    assert calls==(["propose"] if role=="propose" else ["propose","review"])
    assert not list(tmp_path.glob("review-*.json")) and not list(tmp_path.glob("prepared-*.json"))
    assert "private" not in request.read_text(encoding="utf8")


def test_no_new_measurement_reuses_hold_new_trial_has_its_own_review(tmp_path,monkeypatch):
    doc,row,out,note,review=fixture(tmp_path)
    doc["controls"]=[dict(key="bands",role="resolution",initial=1,upper=4,source="Table A")]
    del doc["improvement"]["diagnostic_proposals"]
    calls=[]
    def consult(ctx,*args,**kwargs):
        calls.append((ctx["role"],ctx["observations"]["quantities"]["peak"]["reopened"]))
        asset,=ctx["options"]
        if ctx["role"]=="review":
            return dict(asset=asset,decision="ACCEPT" if len(ctx["attempts"])==1 else "HOLD",reason="flux")
        return dict(asset=asset,hypothesis="gradient",alternative="end losses",prediction="peak falls",
                    evidence="Table A",falsifier="peak rises",next_check="inspect heat flux")
    monkeypatch.setattr(research_agent,"consult",consult)
    point,_=controls.choose(doc,out,note)
    first=review(point)
    assert first["review"]["decision"]=="ACCEPT"
    assert review(point,True)==first
    row["readback"]["quantities"]["peak"]=dict(computed=370,reopened=370)
    reader=tmp_path/"native"/"independent.tsv"
    reader.write_bytes(b"3\npeak\t370\nflow\t2\n")
    row["independent_sha256"]=sha(reader.read_bytes())
    child=dict(row,input_sha256=first["proposal"]["asset"])
    trial,error=improve_case.assess(doc,child,point)
    assert not error
    trial.update(decision="KEEP",elapsed_s=30,selected_after=trial["asset"])
    out["history"].append(trial)
    point,_=controls.choose(doc,out,note)
    for _ in range(2):
        held=controls.review_control(tmp_path,tmp_path,doc,dict(recipe="base.java"),row,child,out,note,
                                     point,wf.digest(doc),False,10**9)
        assert held["review"]["decision"]=="HOLD"
    assert calls==[("propose",400),("review",400),("propose",370),("review",370)]


def test_cached_no_trial_only_wakes_on_exact_untried_binding(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from server import workflow_progress as progress
    doc,row,*_=fixture(tmp_path)
    owner=SimpleNamespace(task=tmp_path/"task.json",folder=tmp_path,root=tmp_path,
        key="a"*64,identity=["paper","case","op"],cfg=dict(fyp_sha256="b"*64),
        asset_hash=row["input_sha256"],plan=dict(recipe="base.java"),entry="fixture")
    row["workflow_owner"]=owner.key
    owner.task.write_text(wf.encode(doc))
    held=dict(state="BLOCKED_REDIAGNOSE",ledger=wf.digest([row]),
              correction=dict(state="NO_BOUND_TRIAL"),
              control=dict(step="HOLD_EVIDENCE",case_complete=False,deadline_ns=row["deadline_ns"]))
    check=lambda r:progress._new_control(owner,r,[row])
    token=check(held)
    assert token and not check(dict(held,control_reassessment=token))
    assert not check(dict(held,ledger="changed"))
    assert not check(dict(held,control=dict(held["control"],step="HOLD_BUDGET")))
    assert not check(dict(held,control=dict(held["control"],case_complete=True)))
    assert not check(dict(held,correction=dict(state="HOLD_AGENT_REVIEW")))
    assert not check(dict(held,correction=dict(state="NO_BOUND_TRIAL",research_summary={"veto":True})))
    with monkeypatch.context() as scoped:
        scoped.setattr(time,"time_ns",lambda:row["deadline_ns"])
        assert not check(held)
    for field,value in (("workflow_owner","other"),("input_sha256","other"),
                        ("independent_sha256",None),("active_at_close",1),("state","FAILED")):
        wrong=dict(row,**{field:value})
        assert not progress._new_control(owner,dict(held,ledger=wf.digest([wrong])),[wrong])
    proposal=doc["improvement"]["diagnostic_proposals"][0]
    for field,value in (("veto",True),("sha256","f"*64),("hypothetical",3),("source","")):
        with monkeypatch.context() as scoped:
            scoped.setitem(proposal,field,value)
            owner.task.write_text(wf.encode(doc))
            assert not check(held)
    owner.task.write_text(wf.encode(doc))
    monkeypatch.setattr(progress.campaign,"ledger_rows",lambda task:[row])
    progress.checkpoint(owner,"HOLD_EVIDENCE",**held)
    assert progress.receipt(owner) is None
    progress.checkpoint(owner,"HOLD_EVIDENCE",**held)
    assert progress.receipt(owner)["control_reassessment"]==token
    assert len(list(tmp_path.glob("prior-*.json")))==1


@pytest.mark.parametrize("decision",["ACCEPT","HOLD","VETO"])
def test_held_control_new_bound_contrast(tmp_path,monkeypatch,decision):
    from types import SimpleNamespace
    from server import campaign,comsol_trace,managed_job,managed_workflow as mw,prepared_review
    doc,row,out,note,review=fixture(tmp_path)
    doc.update(revision=dict(authorized=True,reason="resolution"))
    row.update(workflow_owner="owner",operation_id="operation",terminal_sha256=sha(b"closed"))
    row["readback"]["quantities"]["base"]=dict(computed=390,reopened=390)
    reader=tmp_path/"native"/"independent.tsv"
    reader.write_bytes(reader.read_bytes()+b"base\t390\n")
    row["independent_sha256"]=sha(reader.read_bytes())
    task=tmp_path/"task.json"
    task.write_bytes(wf.encode(doc).encode())
    owner=SimpleNamespace(task=task,folder=tmp_path,key="owner",check=lambda *_:None,
                          cfg=dict(action="RUN_AND_REVIEW",fyp_sha256="profile"))
    monkeypatch.setattr(campaign,"ledger_rows",lambda _:[row])
    monkeypatch.setattr(mw,"boot_marker",lambda:dict(started_ns=1))
    calls=[]
    def ask(ctx,*args,**kwargs):
        calls.append(ctx["role"])
        asset,=ctx["options"]
        more=ctx.get("reconsideration")
        if more:
            assert more["prior_review"]["decision"]=="HOLD"
            contrast,=more["fields"].values()
            assert contrast["result"]==10
        if ctx["role"]=="review":
            return dict(asset=asset,decision=decision if more else "HOLD",reason="check spread")
        return dict(asset=asset,hypothesis="gradient",alternative="end losses",prediction="peak falls",
                    evidence="Table A",falsifier="peak rises",next_check="inspect heat flux")
    monkeypatch.setattr(research_agent,"consult",ask)
    point,_=controls.choose(doc,out,note)
    old=review(point)
    assert old==review(point)
    key=old["request"]
    record=tmp_path/("review-"+key+".json")
    receipt=dict(binding=dict(operation="operation",recipe_sha256=row["input_sha256"],
        task_sha256=sha(task.read_bytes()),fyp_sha256="profile"),case_event=dict(row),
        sent=dict(request=key),saved=dict(asset=old["proposal"]["asset"]),
        review_record_sha256=sha(record.read_bytes()),
        contrasts=[dict(op="difference",names=["peak","base"])])
    token=managed_job.binding.set(owner)
    try:
        for bad in ([],[dict(op="difference",names=["missing","base"])],
                    [dict(op="ratio",names=["peak","peak"])]):
            with pytest.raises(ValueError):
                comsol_trace.supplement(owner,dict(receipt,contrasts=bad),reconsider=True)
        for _ in range(2):
            result=comsol_trace.supplement(owner,receipt,reconsider=True)
            assert not result["execution_authorized"] and result["new_submissions"]==0
        assert calls==["propose","review"]
        assert prepared_review.receipt(tmp_path,wf.digest(doc),[])==old
        new=review(point)
        assert new["review"]["decision"]==decision and new["request"]!=key
        assert review(point)==new
        assert calls==["propose","review"]*2
        if decision=="ACCEPT":
            assert review(point,True)==new
        else:
            with pytest.raises(ValueError):
                review(point,True)
        assert row==receipt["case_event"] and sha(record.read_bytes())==receipt["review_record_sha256"]
    finally:
        managed_job.binding.reset(token)


def test_control_reconsideration_reaches_revision_once(tmp_path,monkeypatch):
    """Real control selection, materialization and release verification. Simulated solver and owner."""
    from types import SimpleNamespace
    from server import (adaptive_repair,case_revision,comsol_trace,corrective,managed_job,
                        managed_workflow as mw,campaign)
    root=tmp_path.resolve()
    doc,row,_,note,_=fixture(root)
    identity=dict(operation_id="sim",case_id="A",paper="paper",solver="comsol")
    plan=dict(identity,recipe="base.java")
    doc.update(identity,plan="plan.json",revision=dict(authorized=True,reason="test",stop_receipt="stop.json"))
    task=root/"task.json"
    for name,obj in (("plan.json",plan),("task.json",doc),("stop.json",{})):
        (root/name).write_bytes(wf.encode(obj).encode())
    binding=dict(trial_policy_sha256=wf.digest(doc["improvement"]),asset_sha256=row["input_sha256"],
                 adjustable={},repair_source=dict(paper_sha256=note["paper_sha256"]))
    (root/"submitted.json").write_bytes(wf.encode(binding).encode())
    row.update(identity,workflow_owner="key",terminal_sha256=sha(b"closed"),science_snapshot_sha256=wf.digest(binding),
               plan_sha256=mw.lc.fr.content_digest(plan),started_ns=row["first_submit_ns"])
    row["readback"]["quantities"]["base"]=dict(computed=390,reopened=390)
    reader=root/"native"/"independent.tsv"
    reader.write_bytes(reader.read_bytes()+b"base\t390\n")
    row["independent_sha256"]=sha(reader.read_bytes())
    rows=[row]
    report=dict(queue=[dict(domain="numerics")],binding=binding)
    owner=SimpleNamespace(task=task,folder=root,key="key",check=lambda *_:None,
                          cfg=dict(action="RUN_AND_REVIEW",fyp_sha256="profile"))
    monkeypatch.setattr(campaign,"ledger_rows",lambda _:list(rows))
    monkeypatch.setattr(mw,"boot_marker",lambda:dict(started_ns=1))
    monkeypatch.setattr(improve_case,"history",lambda *a:(row,rows[1:]))
    monkeypatch.setattr(adaptive_repair,"scope",lambda *a:binding["repair_source"])
    monkeypatch.setattr(adaptive_repair,"inspect_result",lambda *a:dict(note,fields={},locked={},
                        asset=row["input_sha256"],scores=a[-1]["scores"],failures=[],domains=["numerics"]))
    calls=[]
    def ask(ctx,*args,**kwargs):
        calls.append(ctx["role"])
        asset,=ctx["options"]
        if ctx["role"]=="review":
            return dict(asset=asset,decision="ACCEPT" if "reconsideration" in ctx else "HOLD",reason="spread")
        return dict(asset=asset,hypothesis="gradient",alternative="end losses",prediction="peak falls",
                    evidence="Table A",falsifier="peak rises",next_check="inspect heat flux")
    monkeypatch.setattr(research_agent,"consult",ask)
    def release(path,execute,child,correction,contract):
        changed=wf.read(path)
        stamp=changed["case_sha256"]
        assert execute and len(rows)==1
        corrective.verify_release(root,row,child,changed,stamp,correction,[])
        assert stamp==doc["improvement"]["diagnostic_proposals"][0]["sha256"]
        quantities=dict(row["readback"]["quantities"],peak=dict(computed=305,reopened=305))
        rows.append(dict(row,revision_of=row["input_sha256"],input_sha256=stamp,metrics=doc["metrics"],
                         correction_contract=contract,plan_sha256=mw.lc.fr.content_digest(changed),
                         readback=dict(row["readback"],quantities=quantities),revision_submit_ns=time.time_ns(),
                         finished_ns=time.time_ns(),job_root_pid=10))
        return dict(state="CLOSED",new_submissions=1)
    monkeypatch.setattr(case_revision,"run",release)
    def run():
        out=dict(history=[],best=None,new_submissions=0)
        return corrective.run(task,report,root,doc,out,lambda state,**kw:dict(out,state=state,**kw),True)
    result=run()
    assert result["state"]=="HOLD_AGENT_REVIEW",result["state"]
    frozen,=root.glob("review-*.json")
    record=wf.read(frozen)
    receipt=dict(binding=dict(operation="sim",recipe_sha256=row["input_sha256"],
        task_sha256=sha(task.read_bytes()),fyp_sha256="profile"),case_event=dict(row),
        sent=dict(request=record["request"]),saved=dict(asset=record["proposal"]["asset"]),
        review_record_sha256=sha(frozen.read_bytes()),contrasts=[dict(op="difference",names=["peak","base"])])
    token=managed_job.binding.set(owner)
    try:
        comsol_trace.supplement(owner,receipt,reconsider=True)
    finally:
        managed_job.binding.reset(token)
    result=run()
    assert result["new_submissions"]==1,(result["state"],result.get("reason"))
    again=run()
    assert result["state"]==again["state"]=="CONDITIONAL_PASS",(result["state"],again["state"],again.get("reason"))
    assert again["new_submissions"]==0
    assert len(rows)==2 and calls==["propose","review"]*2
    assert row["deadline_ns"]==rows[-1]["deadline_ns"] and record==wf.read(frozen)
