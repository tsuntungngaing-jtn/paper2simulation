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
    monkeypatch.setattr(fluent_settings,"read_case",lambda p,h:(THREADS.replace("101","0"),ZONES,True))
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
