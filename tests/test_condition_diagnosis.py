"""Offline CAS projection and same-case, read-only hypothesis review."""
import pytest
from server import fluent_settings, numerical_verification as nv, science_workflow as wf
from test_fluent_settings import THREADS, ZONES
from test_numerical_verification import fixture, criterion, signal, review


@pytest.mark.parametrize("face",[None,"drain","other"])
def test_outlet_setting_does_not_bound_a_pressure_difference(monkeypatch,face):
    doc,row,events=fixture("fluent")
    plan=doc["numerical_verification"]
    plan["flow"]=dict(pressure_drop=True)
    key="setting_exit"
    spec=criterion("condition/exit","Pa",0,role="input",effective=key,observed="tap",paper=0)
    spec.pop("budget")
    plan["conditions"]["exit"]=spec
    plan["builds"]["grid"]["settings"]["exit"]=dict(unit="Pa",value=0,
        locator="boundaries.pressure_outlet.drain.momentum.gauge_pressure")
    plan["signals"]["tap"]=signal("Pa",face or "drain")
    doc["metrics"]["drop"]=dict(definition="static drop",unit="Pa",source="fixture",reference=100)
    row.update(folder=".",saved={"result.cas.h5":"frozen"})
    row["readback"].update(pid=12)
    raw=row["readback"]["raw"]
    raw.update(drop=115,setting_exit=78)
    if face:
        raw["tap"]=.25
    monkeypatch.setattr(fluent_settings,"read_case",lambda p,h,reader_version=None:(THREADS.replace("101","0"),ZONES,True))
    report=review(doc,row,events)
    check=report["checks"]["condition/exit"]
    assert check["status"]==report["status"]==nv.UNKNOWN
    assert report["observations"][key]["reopened"]==0
    assert report["paper_scores"]["drop"]["status"]=="FAIL"
    assert "both frozen tap reports" in report["next_action"]
    assert not report.get("uncertainty")
    if face:
        assert check["setting_minus_recipe_pa"]==0 and check["actual"]==.25
    else:
        assert "actual" not in check
    assert check.get("field_minus_setting_pa")==(.25 if face=="drain" else None)
    plan["conditions"]["second"]=dict(role="response",unit="Pa",observed=key)
    assert review(doc,row,events)["checks"]["condition/second"]["status"]==nv.UNKNOWN


@pytest.mark.parametrize("fault",["none","used","case","solver","reopen","invalid","veto","changed",
                                 "parent","source","qoi","axis","template","plan_veto"])
def test_physical_alternative_for_evidence_design_only(fault):
    doc,row,events=fixture("fluent")
    plan=doc["numerical_verification"]
    plan["conditions"]["cold"].pop("budget")
    item=dict(sha256="alt",origin="NEW_FROM_PAPER",domain="material",source="Fig A",parent_sha256="grid")
    proposal=dict(domain="material",axis="material",qoi="bulk",addresses="condition/conductivity",
        source="Table B",review="independent",veto=False,hypothesis="conductivity changed",
        alternative="contact resistance",prediction="mean falls",falsifier="mean rises")
    plan["experiments"]=dict(alt=proposal)
    if fault=="veto": proposal["veto"]=True
    if fault=="plan_veto": plan["veto"]=True
    if fault=="axis": proposal["axis"]="space"
    if fault=="template": proposal["prediction"]="Resolve observed discrepancy: TEST"
    if fault=="source": proposal["source"]=""
    if fault=="parent": item["parent_sha256"]="other"
    if fault=="qoi": proposal["qoi"]="not_observed"
    first=review(doc,row,events)
    row["input_sha256"]="alt" if fault=="used" else "child"
    last=review(doc,row,events)
    history=[dict(asset=v["asset"],verification=v,decision="VERIFY") for v in (first,last)]
    if fault=="case": first["binding"]["identity"][1]="elsewhere"
    if fault=="solver": first["binding"]["solver"]="other"
    if fault=="reopen": last["reopen"]="NOT_RUN"
    if fault=="invalid": history[-1]["decision"]="INVALID"
    if fault=="changed": proposal["source"]="different"
    before=wf.digest(history)
    assert nv.diagnostic_candidate(plan,"alt",item,last,history=history)==(fault=="none")
    assert not nv.permitted(plan,"alt",item,last,history=history)
    assert wf.digest(history)==before and last["status"]==nv.UNKNOWN


@pytest.mark.parametrize("fault",["first","paired","diagnostics","conflict","wrong-setting","missing",
    "confounded","veto","unknown","parent","wrong-plan","unreviewed","used","gci","no-agent"])
def test_frozen_geometry_review_is_not_an_accuracy_certificate(fault,tmp_path,monkeypatch):
    from server import next_review, science_review
    from test_numerical_verification import slab
    doc,row,events=fixture("fluent")
    plan=doc["numerical_verification"]=slab("grid","child","alt")
    plan["conditions"]["cold"].pop("budget")
    plan["balances"]["power"].pop("budget")
    plan["equations"].append("momentum")
    plan["signals"]["size"]=signal("m","grid",factor="space")
    plan["axes"]={"space":"size"}
    spec=criterion("accuracy/bulk/refine","K",.1,definition="mean",window="steady",
                   method="sensitivity",axis="space",series=["grid","child"])
    spec.pop("budget")
    plan["accuracy"]["bulk"]={} if fault=="diagnostics" else {"refine":spec}
    item=dict(sha256="alt",origin="NEW_FROM_PAPER",domain="geometry",source="drawing",parent_sha256="grid")
    plan["experiments"]=dict(alt=dict(axis="geometry",domain="geometry",addresses="condition/section",
        qoi="bulk",source="drawing",veto=False,hypothesis="unresolved section",alternative="contact resistance",
        prediction="mean falls",falsifier="mean rises",review="independent"))
    doc["improvement"]=dict(research_agent=fault!="no-agent",trial_policy="response-v1",corrections=[item])
    if fault=="gci": spec["method"]="gci"
    if fault=="conflict": plan["conditions"]["cold"]["budget"]=criterion("condition/cold","K",0)["budget"]
    if fault=="parent": item["parent_sha256"]="other"
    if fault=="unreviewed": plan["experiments"]["alt"].pop("review")
    history=[]
    for i,asset in enumerate(["grid"] if fault=="first" else ["grid","child"]):
        row.update(input_sha256=asset,terminal_sha256="terminal"+asset)
        row["readback"]["raw"].update(size=2-i,bulk=120-i)
        events["job_key"]=["fixture",asset]
        if fault=="wrong-setting": row["readback"]["raw"]["setpoint"]=92
        if fault=="conflict": row["readback"]["raw"]["wall"]=92
        if fault=="missing": row["readback"]["raw"].pop("wall",None)
        if fault=="confounded": plan["builds"]["child"]["fixed"]="another"
        if fault=="unknown": events["termination"]="UNKNOWN"
        scores=science_review.evaluate(doc["metrics"],row)
        v=nv.assess(doc,row,events,scores,history)
        history.append(dict(asset=asset,decision="VERIFY",verification=v,events=dict(events),
                            elapsed_s=1,selected_after=None))
    if fault=="wrong-plan": plan["review"]="changed"
    if fault=="used": history.append(dict(history[-1],asset="alt"))
    before=wf.digest(history)
    result=next_review.untried(doc,history,["alt"] if fault=="veto" else [])
    if fault=="used":
        assert not result
        return
    if fault=="paired":
        assert v["checks"]["accuracy/bulk/refine"]["missing"]=="unverified operating conditions or balance"
    assert result["alt"]["eligible_for_review"]==(fault in ("first","paired","diagnostics"))
    assert not nv.permitted(plan,"alt",item,v,history=history)
    assert not nv.supported(history[-1]) and wf.digest(history)==before

    if fault=="paired":
        import time
        from server import prepared_review as pr
        calls=[]
        def answer(packet,*args,**kw):
            calls.append(packet["role"])
            assert list(packet["options"])==["alt"] and packet["checks"]==v["checks"]
            if packet["role"]=="review":
                return dict(asset="alt",decision="HOLD",reason="inspect section first")
            return dict(asset="alt",hypothesis="section loss",alternative="contact resistance",
                        prediction="mean falls",falsifier="mean rises",evidence="drawing",next_check="section")
        monkeypatch.setattr(pr.research_agent,"consult",answer)
        monkeypatch.setattr(pr.managed_job,"ceiling",lambda base:time.perf_counter_ns()+10**11)
        monkeypatch.setattr(pr.managed_job,"remaining",lambda end:10**11)
        pool={"alt":(0,item,{})}
        choices=next_review.prepared_choices(doc["improvement"],pool,[],history,[],10**11,10**9,0)
        for _ in range(2):
            record=pr.select(tmp_path,doc,"contract",dict(deadline_ns=10**11),history,choices,pool,{})
            assert record["review"]["decision"]=="HOLD"
        assert calls==["propose","review"]
