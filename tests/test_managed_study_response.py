"""Synthetic native ledger and consultations. Exercise the actual managed correction loop."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from server import (adaptive_repair, case_revision, corrective, fluent_settings, improve_case,
                    managed_workflow as m, numerical_verification as nv, program_author,
                    research_agent, review_handoff, science_review, science_workflow as wf, study_stop)
from test_fluent_settings import TEMP, THREADS, ZONES
from test_numerical_verification import fixture, review
from test_study_critique import STUDY, PRELIMINARY, REVIEW


@pytest.mark.parametrize("scenario",["ordinary","prepared","abstain","duplicate","tamper","cap","repeat_cap"])
def test_workflow_run_study(tmp_path,monkeypatch,scenario):
    root=tmp_path.resolve()
    task=root/"task.json"
    (root/"base.cas.h5").write_bytes(b"base")
    parent=m.sha(root/"base.cas.h5")
    identity=dict(paper="test",case_id="one",operation_id="op",solver="fluent")
    plan=dict(identity,case="base.cas.h5",version="24.2",iterations=10,case_sha256=parent)
    (root/"plan.json").write_text(wf.encode(plan))
    (root/"stop.json").write_text("{}")
    metric=dict(reference=100,definition="pressure drop",source="Fig A",unit="Pa")
    cfg=dict(STUDY,max_revisions="until_deadline")
    def asset(point):
        name=wf.digest(point)+".cas.h5"
        if not (root/name).exists():
            (root/name).write_text(wf.encode(point))
        return dict(case=name,sha256=m.sha(root/name),parent_sha256=parent,domain="geometry",
                    origin="NEW_FROM_PAPER",source="synthetic width")
    if scenario=="prepared":
        cfg["corrections"]=[dict(asset({"opaque":1}),domain="numerics")]
        cfg["prepared"]=True
    doc=dict(identity,plan="plan.json",metrics=dict(dp=metric),improvement=cfg,
             revision=dict(authorized=True,reason="width",stop_receipt="stop.json"),
             study=dict(intent="hydraulic response"),construction=dict(intent="inlet"))
    task.write_text(wf.encode(doc))
    binding=dict(trial_policy_sha256=wf.digest(cfg),asset_sha256=parent,repair_source={"paper_sha256":"synthetic"},
                 adjustable={"width":dict(value=1.,unit="mm")})
    model=dict(program=dict(parameters=dict(width=1.),spec={},script=[]))
    binding["artifact"]="model-"+wf.digest(model)[:24]+".json"
    (root/binding["artifact"]).write_text(wf.encode(model))
    (root/"submitted.json").write_text(wf.encode(binding))
    first=time.time_ns()-10**10
    end=first+m.lc.FOUR_HOURS_NS
    base=dict(identity,input_sha256=parent,job_root_pid=1,job_created=1,state="CLOSED",
              deadline_ns=end,first_submit_ns=first,watch_end_tick=time.perf_counter_ns()+end-time.time_ns(),
              exit_code=0,submissions=1,active_at_close=0,finished_ns=first+10**9,
              terminal_sha256="terminal",plan_sha256=m.lc.fr.content_digest(plan),
              science_snapshot_sha256=wf.digest(binding))
    events=dict(reopen="VERIFIED",save="VERIFIED",termination="CONVERGED",iteration_started=True)
    def scores(value):
        return science_review.evaluate(doc["metrics"],dict(base,readback={"raw":{"dp":value}}))
    report=dict(queue=[dict(domain="calibration")],binding=binding,submitted=True,verdict="REVIEW",
                native_events=events,metrics=scores(165),native_state="CLOSED",deadline_ns=end)
    if scenario in ("cap","repeat_cap"):
        base["returned"]={"iteration_limit":10}
        report.update(metrics=dict(dp=dict(metric,status="NOT_RUN")),
            native_events=dict(events,termination="LIMIT_UNCONFIRMED",actual_iterations=10,
                               reopen_iterations="MEASURED_ZERO",timing={"solve_s":1}))
    owner=SimpleNamespace(task=task,root=root,folder=root,plan=plan,cfg={},recovery=None,check=lambda *a:None)
    rows=[base]
    calls=[]
    proposals=[]
    def inspect(root,doc,report,trial):
        return dict(asset=trial["asset"],submission_ns=trial["submission_ns"],text_pages=1,
                    domains=["flow"],knowledge={},paper_matches=[],scores=trial["scores"],failures=[],
                    unresolved=[],locked={},fields=dict(width=dict(domain="geometry",
                        action="ASSUMPTION",bounds=[.5,3.])))
    def consult(data,*a,**kw):
        calls.append(data)
        if "context" in data:
            proposals.append(data["context"]["suggested"])
            return dict(REVIEW,choice="abstain" if scenario=="abstain" else "design")
        return PRELIMINARY
    def materialize(root,folder,doc,report,plan,base,point,contract,note,build):
        assert point==note["trial_plan"]["point"]==note["point"]
        if note["method"]=="NUMERICAL_REBUILD":
            assert scenario in ("cap","repeat_cap") and point=={"width":1}
            limit=note["iteration_cap"]
            assert limit in (20,40)
            return dict(asset(dict(point,cap=limit)),iterations=limit)
        if build:
            assert proposals[-1]==point
        return dict(asset(point),iterations=note["iteration_cap"])
    def release(path,execute,child,correction,contract):
        changed=wf.read(path)
        stamp=changed["case_sha256"]
        corrective.verify_release(root,base,child,changed,stamp,correction,rows[1:])
        assert stamp not in [r["input_sha256"] for r in rows]
        n=len(rows)
        row=dict(base,revision_of=parent,input_sha256=stamp,metrics=doc["metrics"],
                 correction_contract=contract,plan_sha256=m.lc.fr.content_digest(changed),
                 revision_submit_ns=first+n*10**9,started_ns=first+n*10**9,
                 finished_ns=first+(n+1)*10**9)
        if scenario=="repeat_cap" and n==1:
            row["returned"]={"iteration_limit":20}
        if len(correction)==9:
            row["study_decision"]=wf.digest(correction[-1])
        rows.append(row)
        return dict(state="CLOSED",new_submissions=1)
    def assess(doc,row,point):
        n=rows.index(row)
        if n==1 and scenario=="repeat_cap":
            return dict(asset=row["input_sha256"],events=dict(report["native_events"],actual_iterations=20),
                        point=point,scores=report["metrics"],submission_ns=row["revision_submit_ns"]),"NATIVE_REVIEW"
        if n==0 and scenario in ("cap","repeat_cap"):
            return dict(asset=parent,events=report["native_events"],point=point,
                        scores=report["metrics"],submission_ns=first),"NATIVE_REVIEW"
        s=scores([165,171,155,156,149,102][n])
        return dict(asset=row["input_sha256"],events=events,scores=s,point=point,
                    submission_ns=row.get("revision_submit_ns",first),residuals=improve_case.search.loss(s)),None
    monkeypatch.setattr(m.campaign,"ledger_rows",lambda path:list(rows))
    monkeypatch.setattr(m.progress,"unreleased",lambda *a:False)
    monkeypatch.setattr(m,"boot_marker",lambda:dict(started_ns=first-1))
    monkeypatch.setattr(wf,"run",lambda *a,**kw:(report,root))
    monkeypatch.setattr(study_stop,"ensure",lambda *a:None)
    monkeypatch.setattr(improve_case,"history",lambda *a:(base,rows[1:]))
    monkeypatch.setattr(improve_case,"assess",assess)
    monkeypatch.setattr(science_review,"checked_scores",lambda d,row,e:(assess(d,row,{})[0]["scores"],[]))
    monkeypatch.setattr(adaptive_repair,"inspect_result",inspect)
    monkeypatch.setattr(adaptive_repair,"materialize",materialize)
    monkeypatch.setattr(program_author,"model",lambda s,c,p:(None,dict(mask_sha256=
        "same" if scenario=="duplicate" else wf.digest(p))))
    monkeypatch.setattr(research_agent,"consult",consult)
    monkeypatch.setattr(case_revision,"run",release)
    monkeypatch.delenv("P2S_BO_PYTHON",raising=False)
    service=m.Service(task,m.sha(task))
    monkeypatch.setattr(service,"work",lambda operation:m.run(owner))
    api=m.create(service)
    def submit():
        asyncio.run(api.call_tool("workflow_run",dict(operation_id="op",enrollment_sha256=service.key)))
        result=service.future.result()
        assert "correction" in result,result
        return result["correction"]
    try:
        result=submit()
        if scenario in ("abstain","duplicate"):
            assert len(rows)==1 and result["state"] in ("HOLD_AGENT_REVIEW","NO_RESOLVED_ALTERNATIVE"),result
            return
        assert result["state"]=="CONDITIONAL_PASS",result
        assert len(rows)==6 and result["new_submissions"]==5
        assert all(r["first_submit_ns"]==first and r["deadline_ns"]==end for r in rows)
        if scenario=="repeat_cap":
            assert [h["decision"] for h in result["history"][:2]]==["INVALID","INVALID"]
            assert [h["trial_plan"]["proposed_cap"] for h in result["history"][1:3]]==[20,40]
            assert all(not h.get("residuals") for h in result["history"][:2])
            assert result["best"]["asset"]==rows[-1]["input_sha256"]
            before=len(calls)
            assert submit()["new_submissions"]==0 and len(calls)==before and len(rows)==6
            return
        expected_calls=2*len(proposals)+int(scenario=="cap")
        assert len(calls)==expected_calls and len(proposals)==(4 if scenario in ("prepared","cap") else 5)
        if scenario=="cap":
            assert "residuals" not in result["history"][0]
            assert result["history"][1]["trial_plan"]["proposed_cap"]==20
        assert result["research_summary"]["falsifier"]==REVIEW["falsifier"]
        assert calls[-2]["previous_hypothesis"]["decision"]=="KEEP"
        assert calls[-2]["design"]["observations"]==len(proposals)
        if scenario=="tamper":
            rows[-1]["study_decision"]="different"
        replay=submit()
        assert replay["state"]==("REVISION_MISMATCH" if scenario=="tamper" else "CONDITIONAL_PASS"),replay
        assert replay["new_submissions"]==0 and len(calls)==expected_calls
    finally:
        service.disconnect()


@pytest.mark.parametrize("input_value,expected",[(90,nv.SUPPORTED),(20,nv.CONFLICT)])
def test_new_build_reads_both_settings(monkeypatch,input_value,expected):
    doc,row,events=fixture("fluent")
    plan=doc["numerical_verification"]
    plan["builds"]["grid"]["settings"]["cold"]["locator"]=TEMP
    plan["conditions"]["cold"]["effective"]="setting_cold"
    row.update(revision_of="grid",input_sha256="new",study_decision="decision",
               folder=".",saved={"result.cas.h5":"saved"})
    row["readback"].update(pid=10)
    seen=[]
    def read(path,stamp):
        seen.append((path.name,stamp))
        return (THREADS.replace(". 90)",f". {input_value})") if stamp=="new" else THREADS),ZONES,True
    monkeypatch.setattr(fluent_settings,"read_case",read)
    result=review(doc,row,events)
    assert seen==[("current.cas.h5","new"),("result.cas.h5","saved")]
    assert result["status"]==expected
    assert result["build"]["fixed"]=="new" and "new" not in plan["builds"]


def test_disjoint_series_cannot_supply_each_others_certificates():
    doc,row,events=fixture("fluent")
    tests=doc["numerical_verification"]["accuracy"]["bulk"]
    tests["other"]=dict(tests["solution"],series=["other"],value=123)
    assert review(doc,row,events)["status"]==nv.SUPPORTED
    del tests["solution"]
    assert review(doc,row,events)["status"]==nv.UNKNOWN


def test_handoff_only_measured_study_limit():
    from test_review_handoff import fixture
    doc,report,row=fixture()
    doc.update(study={"intent":"fixture"},construction={},improvement=STUDY)
    row.update(returned={"iteration_limit":20})
    report["native_events"].update(termination="LIMIT_UNCONFIRMED",actual_iterations=20,
                                    save="VERIFIED",reopen="VERIFIED",reopen_iterations="MEASURED_ZERO")
    assert review_handoff.review(doc,report,row,True)["action"]=="REVIEW_TRIAL"
    for edit in (dict(actual_iterations=19),dict(reopen_iterations="UNKNOWN"),dict(save="UNKNOWN")):
        bad=dict(report,native_events=dict(report["native_events"],**edit))
        assert review_handoff.review(doc,bad,row,True)["action"]=="DIAGNOSE_CONVERGENCE"


def test_fit_uses_only_credible_coordinates():
    from server.seed_research import eligible, select
    from test_seed_research import answer, proposal
    note=dict(text_pages=1,unresolved=[],locked={},fields=dict(
        base_m=dict(action="ASSUMPTION",bounds=[.0002,.0003],basis="fixture",domain="geometry")))
    report=dict(binding=dict(adjustable=dict(base_m=dict(value=.00025,unit="m"))))
    baseline=dict(point=dict(base_m=.00025),decision="KEEP",residuals={"a":"2","b":".5"})
    lost=dict(point=dict(base_m=.00028),decision="REVERT",method="geometry",residuals={"a":"1.3","b":"1.1"})
    invalid=dict(lost,point=dict(base_m=.00027),verification=dict(status=nv.UNKNOWN),
                 residuals={"a":".3","b":".1"})
    history=[baseline,lost,invalid]
    fields,anchor,_=eligible({},report,note,history)
    assert anchor==baseline["point"]
    payload=dict(eligible=fields,anchor=anchor)
    args=(answer(proposal(.0002501)),payload,history)
    assert select(*args,dict(evidence_pivot=True))[0]==dict(base_m=.0002501)
    assert not select(*args,dict(evidence_pivot=True,resolution=dict(base_m=.000001)))[0]


def test_display_shortlist_cannot_cap_geometry_search(tmp_path,monkeypatch):
    original=dict(program=dict(parameters={},spec={},script=[]))
    name="model-"+wf.digest(original)[:24]+".json"
    (tmp_path/name).write_text(wf.encode(original))
    monkeypatch.setattr(program_author,"model",lambda s,c,p:(None,dict(mask_sha256=int(p["width"]))))
    ranked=[dict(width=w) for w in (1.1,1.2,1.3,1.4,1.5,2.0)]
    best=dict(point=dict(width=1))
    note=dict(locked={},design=dict(alternatives=[dict(point=p) for p in ranked[:4]]))
    result=program_author.resolved_point(dict(construction={}),tmp_path,dict(binding=dict(artifact=name)),
        note,dict(history=[best],best=best),ranked[0],"MC_EHVI",before_review=True,ranked=ranked)
    assert result==(ranked[-1],"MC_EHVI") and len(note["mesh_exclusions"])==5


def test_unverified_new_response_gets_fresh_diagnosis(tmp_path,monkeypatch):
    from server import next_review
    doc=dict(improvement=STUDY,revision=dict(authorized=True),metrics={"dp":{"definition":"pressure drop"}})
    report=dict(submitted=True,deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11,
                binding=dict(trial_policy_sha256=wf.digest(STUDY)))
    verification=dict(status=nv.UNKNOWN,gaps=["check wall flow"],next_action="read the wall zones")
    result=dict(state="DIAGNOSE",history=[dict(asset="new",decision="VERIFY",verification=verification)],
                trial_basis=REVIEW,research_summary=REVIEW,verification=verification)
    calls=[]
    def consult(data,until,**kw):
        calls.append(data["role"])
        assert data["diagnosis"]["numerical_followup"]["previous_plan"]==REVIEW
        assert data["diagnosis"]["verification"]==verification
        return dict.fromkeys(kw["schema"]["required"],"synthetic")
    monkeypatch.setattr(research_agent,"consult",consult)
    for _ in range(2):
        current=dict(result)
        next_review.attach(tmp_path,doc,report,current,True)
        assert current["research_summary"]["numerical_followup"]["state"]=="REVIEWED"
        assert not current["next_review"]["execution_authorized"]
    assert calls==["propose","review"]
