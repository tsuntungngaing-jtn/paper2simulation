"""Isolated signed-flux, source review and replay tests. No vendor or live agent."""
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
    with pytest.raises(ValueError):
        pr.receipt(tmp_path,"contract",[],"grid")
    base["watch_end_tick"]=time.perf_counter_ns()
    with pytest.raises(TimeoutError):
        pr.select(tmp_path,doc,"other",base,[t],choices,pool,{})
