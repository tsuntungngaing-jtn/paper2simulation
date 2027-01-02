"""Isolated signed-flux, source review and replay tests. No vendor or live agent."""
import json
import time

import pytest
from server import prepared_review as pr, numerical_verification as nv
from test_numerical_verification import fixture, review


@pytest.mark.parametrize("fault",["","explicit","unit","normal","selection","duplicate","window","frame"])
def test_signed_flux(fault):
    doc,row,events=fixture("fluent")
    plan=doc["numerical_verification"]
    spec=plan["balances"]["power"]
    signals=plan["signals"]
    spec.update(native_inward=["left","right"],outward=dict(left="a",right="b"))
    for key in spec["native_inward"]:
        signals[key]["normal"]="inward"
    if fault=="explicit":
        signals["a"]=dict(signals["left"],native_report="left",normal="outward",sign_source="test")
    elif fault=="duplicate":
        spec["native_inward"].append("left")
    elif fault:
        signals["left"][fault]="unverified"
    result=review(doc,row,events)
    if fault in ("","explicit"):
        assert result["status"]==nv.SUPPORTED
        assert result["checks"]["balance/power"]["outward"]==dict(left=-10,right=10)
        assert result["observations"]["b"]["native_value"]==-10
        assert "b" not in signals
    else:
        assert result["status"]==nv.UNKNOWN


def test_review_scope(tmp_path,monkeypatch):
    seen=[]
    def agent(data,until,**kw):
        seen.append(data["role"])
        expected=sorted(data["options"]) if data["role"]=="propose" else [data["proposal"]["asset"]]
        assert kw["schema"]["properties"]["asset"]==dict(type="string",enum=expected)
        assert until<base["deadline_ns"] and kw["watch_end_tick"]<base["watch_end_tick"]
        if data["role"]=="propose":
            return dict(asset=next(iter(data["options"])),hypothesis="gradient underresolved",
                alternative="solver stopping error",prediction="peak rises",falsifier="peak falls",
                evidence="wall report",next_check="compare integrated load")
        h=data["proposal"]["asset"]
        return dict(asset=h,decision="VETO" if h=="grid" else "ACCEPT",reason="fixture")
    monkeypatch.setattr(pr.research_agent,"consult",agent)
    doc=dict(metrics={},numerical_verification={})
    base=dict(deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11)
    t=dict(asset="base",decision="VERIFY",elapsed_s=1,selected_after=None,events={},
           verification=dict(checks={},gaps=["load"]))
    pool={h:(0,dict(source="synthetic"),{}) for h in ("grid","tolerance")}
    choices=[(False,False,100,0,h) for h in pool]
    args=(tmp_path,doc,"contract",base,[t],choices,pool)
    result=pr.select(*args,{})
    assert result["review"]["asset"]=="tolerance" and "grid" in result["vetoes"]
    assert pr.select(*args,{})==result
    assert seen==["propose","review"]*2
    assert pr.DESIGN["properties"]["asset"]==pr.REVIEW["properties"]["asset"]=={"type":"string"}
    with pytest.raises(ValueError):
        pr.receipt(tmp_path,"contract",[],"grid")
    base["watch_end_tick"]=time.perf_counter_ns()
    with pytest.raises(TimeoutError):
        pr.select(tmp_path,doc,"other",base,[t],choices,pool,{})


@pytest.mark.parametrize("field,value,code",[
    ("asset","other","ASSET_MISMATCH"),("decision","private","INVALID_DECISION"),
    ("reason"," ","BLANK_FIELD")])
def test_review_cannot_switch_to_another_offer(tmp_path,monkeypatch,field,value,code):
    def agent(data,*args,**kw):
        if data["role"]=="propose":
            return dict(asset="grid",hypothesis="grid",alternative="stopping",evidence="table",
                        prediction="rise",falsifier="fall",next_check="check flux")
        return dict(dict(asset="grid",reason="private",decision="ACCEPT"),**{field:value})
    monkeypatch.setattr(pr.research_agent,"consult",agent)
    base=dict(deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11)
    history=[dict(asset="parent",decision="VERIFY",elapsed_s=1,selected_after=None,
                  events={},verification=dict(checks={}))]
    pool={h:(0,dict(source="test"),{}) for h in ("grid","other")}
    with pytest.raises(ValueError) as exc:
        pr.select(tmp_path,dict(metrics={}),"scope",base,history,
                  [(False,False,1,0,h) for h in pool],pool,{})
    issue=json.loads(str(exc.value))
    assert (issue["role"],issue["field"],issue["code"])==("review",field,code)
    assert "private" not in str(exc.value)
    assert not list(tmp_path.glob("review-*.json")) and not list(tmp_path.glob("prepared-*.json"))


@pytest.mark.parametrize("decision",["ACCEPT","HOLD","VETO"])
def test_sibling_after_local_veto(tmp_path,monkeypatch,decision):
    offered=[]
    def agent(data,until,**kw):
        if data["role"]=="propose":
            h,=data["options"]
            offered.append(h)
            assert set(data["retained_vetoes"])==set(offered[:-1])
            return dict(asset=h,hypothesis="discretization bias",alternative="sampling bias",
                        prediction="drop rises",falsifier="drop falls",evidence="synthetic",
                        next_check="inspect saved cross section")
        h=data["proposal"]["asset"]
        return dict(asset=h,decision="VETO" if h=="grid" else decision,reason="synthetic review")
    monkeypatch.setattr(pr.research_agent,"consult",agent)
    base=dict(deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11)
    history=[dict(asset="base",decision="VERIFY",elapsed_s=1,selected_after=None,events={},
                  verification=dict(checks={},gaps=["pressure"]))]
    def select(*names):
        pool={h:(0,dict(source="synthetic"),{}) for h in names}
        return pr.select(tmp_path,dict(metrics={},numerical_verification={}),"same",base,history,
                         [(False,False,100,0,h) for h in names],pool,{})
    first=select("grid")
    prior=pr.decision_file(tmp_path,"same",[])
    raw=prior.read_bytes()
    assert select("grid")==first
    second=select("grid","solver")
    assert offered==["grid","solver"] and second["review"]["decision"]==decision
    assert prior.read_bytes()==raw and second["vetoes"]["grid"]==first["review"]
    assert select("grid","solver")==second==pr.receipt(tmp_path,"same",[])
    with pytest.raises(ValueError):
        pr.receipt(tmp_path,"same",[],"grid")
    if decision=="ACCEPT":
        assert pr.receipt(tmp_path,"same",[],"solver")==second
        # A genuine later approval cannot replace the veto it was based on.
        prior.write_text(pr.wf.encode(dict(second,context=first["context"])))
        with pytest.raises(ValueError,match="altered prepared"):
            pr.receipt(tmp_path,"same",[],"solver")
    elif decision=="HOLD":
        assert select("wall")==second
    else:
        assert set(select("grid","solver","wall")["vetoes"])=={"grid","solver","wall"}
    assert offered==(["grid","solver","wall"] if decision=="VETO" else ["grid","solver"])
    prior.write_text(pr.wf.encode(dict(first,vetoes={})))
    with pytest.raises(ValueError,match="altered prepared"):
        pr.receipt(tmp_path,"same",[])
