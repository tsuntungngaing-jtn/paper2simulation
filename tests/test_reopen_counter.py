"""Synthetic, read-only PyFluent counters. No vendor processes or real clocks."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from server import fluent_round as fr


@pytest.fixture
def session(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path/"saved.json").write_text("{}")
    now=[0.]
    monkeypatch.setattr(fr,"time",SimpleNamespace(monotonic=lambda:now[0],
                         sleep=lambda interval:now.__setitem__(0,now[0]+interval)))
    scheme=SimpleNamespace(eval=Mock(side_effect=RuntimeError),
                           string_eval=Mock(return_value="((3 (unsteady? . #f)))"))
    return SimpleNamespace(rp_vars=Mock(side_effect=RuntimeError),scheme=scheme,
                           monitors=SimpleNamespace(get_monitor_set_data=Mock()))


def test_synchronous_counter_before_and_after(session):
    session.scheme.eval.side_effect=[316,317]
    obs=[]
    assert [fr.iteration_count(session,obs) for _ in range(2)]==[316,317]
    assert [r["value"] for r in obs]==[None,316,None,317]
    assert obs[0]["status"]=="RuntimeError" and obs[1]["source"]=="scheme(get-current-iteration)"
    session.scheme.eval.assert_called_with("(get-current-iteration)")
    session.scheme.string_eval.assert_not_called()
    session.monitors.get_monitor_set_data.assert_not_called()


def test_direct_counter_is_only_a_reopen_fallback(session,tmp_path):
    (tmp_path/"saved.json").unlink()
    session.scheme.eval.side_effect=[5]
    assert fr.iteration_count(session) is None
    assert fr.iteration_count(session,checkpoint_read=True)==5
    session.rp_vars.side_effect=[6]
    assert fr.iteration_count(session,checkpoint_read=True)==6
    session.scheme.eval.assert_called_once_with("(get-current-iteration)")


def trace(steps):
    return steps,dict(continuity=[1.]*len(steps),energy=[2.]*len(steps))


def test_monitor_arrives_after_read(session):
    read=session.monitors.get_monitor_set_data
    read.side_effect=[KeyError("residual"),([],{}),trace([1,2]),trace([1.,2.,3.])]
    obs=[]
    assert fr.iteration_count(session,obs)==3
    assert read.call_count==4 and obs[-1]==dict(source="residual-history",value=3,status="MEASURED")


@pytest.mark.parametrize("bad,reason",[
    (KeyError("residual"),"MONITOR_PENDING"),(RuntimeError("private"),"RuntimeError"),
    (([],{}),"MONITOR_EMPTY"),(trace([1,2]),"PARTIAL_HISTORY"),
    (([1,2,3],{"continuity":[1,2,3]}),"MISSING_CURVES"),
    (trace([1,2,3,4]),"SAVED_POINT_MISMATCH"),(trace([1,1,3]),"NONCONTIGUOUS_STEPS"),
    (trace([1,3,4]),"NONCONTIGUOUS_STEPS"),(trace([True,2,3]),"NONINTEGER_STEP"),
    (trace([1,2.5,3]),"NONINTEGER_STEP"),(trace([1,2,float("nan")]),"NONINTEGER_STEP")])
def test_saved_point_cannot_replace_monitor(session,bad,reason):
    read=session.monitors.get_monitor_set_data
    if isinstance(bad,Exception):
        read.side_effect=bad
    else:
        read.return_value=bad
    obs=[]
    assert fr.iteration_count(session,obs) is None
    assert obs[-1]==dict(source="residual-history",value=None,status=reason)


@pytest.mark.parametrize("value",[None,True,3.2,-1,"3"])
def test_invalid_direct_counter_and_missing_saved_point(session,value):
    session.scheme.eval.side_effect=[value]
    session.scheme.string_eval.return_value="()"
    obs=[]
    assert fr.iteration_count(session,obs) is None
    assert obs[-1]["status"]=="INVALID_SAVED_POINT" and all(o["value"] is None for o in obs)


@pytest.mark.parametrize("change",["report","version","delta","step","single","saved","conflict","unknown"])
def test_independent_samples_and_reports_must_match(change):
    from server.fluent_reopen import _measure
    old=dict(version="24.2",raw=[{"flow":[0.12,0]}])
    sample=dict(source="scheme(get-current-iteration)",status="MEASURED",value=316)
    fresh=dict(old,iteration_evidence="MEASURED_ZERO",iterations_before=316,iterations_after=316,
               additional_iterations=0,counter_split=1,counter_observations=[sample,sample])
    assert _measure(old,fresh,316) is None
    fresh.update(dict(report=dict(raw=[{"flow":[0.13,0]}]),version=dict(version="25.2"),
                      delta=dict(additional_iterations=False),step=dict(iterations_after=317),
                      single=dict(counter_split=2),saved=dict(counter_observations=[dict(sample,source="autosave"),sample]),
                      conflict=dict(counter_observations=[sample,dict(sample,value=315)]),
                      unknown=dict(iteration_evidence="UNKNOWN"))[change])
    assert _measure(old,fresh,316)
