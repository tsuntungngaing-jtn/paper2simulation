"""Channel tests with synthetic fields and a local review double. No solver."""
import math
import pytest
from server import research_agent, rng_native as wall, rng_research as research
from test_rng_native import parameters, reviewed


def channel():
    return dict(parameters(),rngGap=.0004,rngKin=.1,rngEin=12,rngRho=1.2,rngMu=1.8e-5,
                rngKappa=.41,rngElog=9.8,rngCmuW=.0845,rngPrt=.85,rngCp=1005,rngKf=.026)


def reply():
    return dict(verdict="HOLD",quote="",reason="flux changes the edge trace",
                alternative="verify upstream profile",falsifier="unbalanced flux",
                next_check="inspect inlet gradient",query="upstream turbulence")


def test_inlet_correction_preserves_controls_and_veto(tmp_path,monkeypatch):
    p=channel()
    body=wall.render(p)
    calls=[]
    def advise(payload,until,**kwargs):
        calls.append(payload)
        return reply()
    monkeypatch.setattr(research_agent,"consult",advise)
    for veto in ("inlet","inlet","new evidence"):
        result=research.propose(p,veto,tmp_path,consult=True)
    assert len(calls)==2 and result["research_summary"]==reply()
    assert not result["execution_authorized"] and result["inlet_trace"]["missing"]
    assert wall.render(p)==body
    candidate=dict(p,**result["changes"])
    assert candidate["rngEin"]==p["rngEin"] and candidate["rngGap"]==p["rngGap"]
    text=wall.render(candidate)
    assert wall.verify(text)==candidate and "postCuts" not in text
    assert '"ein","FluxBoundary","rngInlet","g","u*(rngEin-rngE)/rngE0/1[m^2/s]"' in text
    assert '"ew","DirichletBoundary","rngWall"' in text
    assert "u*rngE-rngD*rngE*rngZx" in text
    assert not research.propose(candidate,"other",tmp_path)["changes"]
    asset=tmp_path/"NativeRecipe.java"
    asset.write_text(text)
    plan=reviewed()
    with pytest.raises(ValueError,match="attachment"):
        wall.check_scope(dict(numerical_verification=plan),asset)
    plan["wall_model"].update(method="rng-composite",attached_high_re=False)
    plan["veto"]=True
    with pytest.raises(ValueError,match="attachment"):
        wall.check_scope(dict(numerical_verification=plan),asset)
    with pytest.raises(ValueError,match="changed native"):
        wall.verify(text.replace("rngEin-rngE","rngE-rngEin"))


def test_consult_failure_never_manufactures_review(tmp_path,monkeypatch):
    def fail(*a,**kw):
        raise OSError("offline")
    monkeypatch.setattr(research_agent,"consult",fail)
    out=research.propose(dict(channel(),postR=.001),"review separation",tmp_path,consult=True)
    assert "research_summary" not in out and out["research_failure"]=="offline"
    assert out["changes"]["postProbe"] and not out["execution_authorized"]


def test_unsupported_crossover_leaves_the_original_available(tmp_path):
    p=parameters()
    original=wall.render(p)
    out=research.propose(p,"check wall coefficients",tmp_path)
    assert out["candidate_gap"]=="no momentum crossover"
    assert not out["changes"] and "candidate_sha256" not in out
    assert original==wall.render(p)


@pytest.mark.parametrize("y",[.01,6.,11.,12.,13.,100.])
def test_wall_limits_and_native_formulas(y):
    p=dict(channel(),wallLaw="composite")
    p["rngKin"]=(y*p["rngMu"]/p["rngRho"]/p["rngGap"])**2/math.sqrt(p["rngCmuW"])
    measured=wall.inlet_trace(p,composite=True)
    nu=p["rngMu"]/p["rngRho"]
    gap=p["rngGap"]
    scale=y*nu/gap
    gamma=.001*y**4/(1+y)
    assert measured["epsilon"]==pytest.approx(2*nu*p["rngKin"]/gap**2*math.exp(-gamma)
        +scale**3/(p["rngKappa"]*gap)*math.exp(-1/gamma))
    if y<=11:
        assert measured["shear"]==pytest.approx(p["rngMu"]*p["rngSpeed"]/gap)
        assert measured["thermal_resistance"]==pytest.approx(gap/p["rngKf"])
    if y==12:
        assert (measured["momentum"],measured["thermal"])==("log","linear")
    if y>=13:
        log=wall.inlet_trace(p)
        for key in ("shear","thermal_resistance"):
            assert measured[key]==pytest.approx(log[key])
    text=wall.render(p)
    assert "rngMu/rngGap*max(1,rngYp/rngLm)" in text and "exp(-1/rngGamma)" in text
    assert "rngGap/rngKf/max(1,rngPr*rngYp/rngLt)" in text


def test_composite_keeps_reversal_and_reports_flux(tmp_path):
    from server.clinic_approval import sha
    from test_numerical_verification import fixture,review
    p=dict(channel(),wallLaw="composite",epsilonInlet="upstream-flux")
    asset=tmp_path/"NativeRecipe.java"
    asset.write_text(wall.render(p))
    doc,row,events=fixture()
    row.update(folder=str(tmp_path),input_sha256=sha(asset))
    plan=doc["numerical_verification"]
    plan.update(reviewed(),balances={})
    plan["wall_model"].update(method="rng-composite",attached_high_re=False)
    plan["signals"]=wall.signals(p)
    values=row["readback"]["quantities"]
    for key in plan["signals"]:
        v=0 if key.startswith("back") else -1 if key.endswith("Branch") else 1
        values[key]=dict(computed=v,reopened=v)
    values["epsFlux"]=dict(computed=2,reopened=2)
    result=review(doc,row,events)
    assert result["wall_gaps"]==[] and result["epsilon_flux_residual_m5_s4"]==1
    assert result["status"]!="SUPPORTED"
    for key in ("backOut","minStress","minDragCoefficient","minResistance","epsWallMin","epsFeed","epsFlux"):
        values[key]=dict(computed=-1,reopened=-1)
        assert key in str(review(doc,row,events)["wall_gaps"])
