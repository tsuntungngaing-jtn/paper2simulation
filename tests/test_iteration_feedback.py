"""Measured feedback and replay across both native solvers. No vendor sessions."""
import pytest

from server import assumption_search as search, rng_newton, rng_native
from test_rng_newton import LOG, TABLE
from test_rng_native import parameters


def test_invalid_is_not_a_score_and_revert_preserves_passing_metric():
    out={"history":[], "best":None}
    def add(asset, x, y, reason=None):
        item=dict(asset=asset,point={"a":len(out["history"])},residuals={"a":x,"b":y})
        out["history"].append(item)
        search.observe(out,item,reason)
        return item
    first=add("first","0.5","3")
    assert add("next","1.1","1.4")["decision"]=="REVERT"
    assert out["feedback"]["absolute_error_change"]=={"a":"0.6","b":"-1.6"}
    invalid=add("no fields","0","0","NATIVE_REVIEW")
    assert invalid["decision"]=="INVALID" and "residuals" not in invalid
    assert out["best"]==first and out["feedback"]["retained"]=="first"
    assert out["feedback"]["action"]=="diagnose_without_fitting"
    assert add("good","0.4","0.6")["decision"]=="KEEP"
    assert out["feedback"]["previous"]=="first"


def test_continue_after_invalid_midpoint_from_last_good_coordinate():
    best=dict(point=dict(x=0.,locked=9.),residuals=dict(y="2"),decision="KEEP")
    history=[best,dict(point=dict(x=1.,locked=9.),residuals=dict(y="4"),decision="REVERT"),
             dict(point=dict(x=.5,locked=9.),decision="INVALID")]
    point,method=search.propose({"x":[0.,1.]},history,best)
    assert point["x"] in (.25,.75) and point["locked"]==9.
    assert method=="untried_interval"


def test_extended_then_backtracked_then_initial_field_at_same_cap():
    p=dict(parameters(),stationary="extend",subiterations=2)
    measured=rng_newton.trace((LOG+"\nRNG Newton joint tol maxsubiter=4\n").encode(),TABLE.encode(),p)
    q,_=rng_newton.experiment(p,measured)
    assert q==dict(parameters(),stationary="backtracking")
    log=LOG.replace("] hnlin","] bcktrack")+"\nRNG backtracking joint fullest onevery tol maxsubiter=4\n"
    trace=rng_newton.trace(log.encode(),TABLE.encode(),q)
    r,_=rng_newton.experiment(q,trace)
    assert r==dict(q,flow_seed="inlet")
    source=rng_native.render(r)
    assert 'block.set("maxsubiter",' not in source and rng_native.verify(source)==r
    assert rng_native.signals(p)==rng_native.signals(r)
    legacy=dict(q,newton_cap=8)
    assert rng_native.verify(rng_native.render(legacy))==legacy
    with pytest.raises(ValueError):
        rng_newton.trace(log.encode(),TABLE.encode(),legacy)
    assert rng_newton.experiment(q,dict(trace,rises=[1,0]))[0]==r
    with pytest.raises(ValueError):
        rng_newton.trace(log.replace("maxsubiter=4","maxsubiter=5").encode(),TABLE.encode(),q)
