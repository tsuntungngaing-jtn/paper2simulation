"""Synthetic SI fields, without a geometry-specific baseline or solver."""
import pytest

from server import rng_eta, rng_native, science_review
from test_rng_native import parameters


def observations():
    raw=dict(flowIn=.02,areaIn=.01,densityIn=1,viscosityIn=1.e-5,conductivityIn=.01,
             cpIn=1000,rectangularDh=.05,pressIn=4,pressBody=0,pressExit=-9,
             bodyLength=1,heatedPower=1,jointArea=.01,jointTemperature=310,temperatureIn=300)
    raw.update(bulkSpeed=2,rectangularRe=10000,dpBody=4,bodyFanning=.025,bodyDarcy=.1,
               jointNuInlet=50,bulkPr=1,nuInfinity=.023*10000**.8,fInfinity=.0079)
    raw["etaEq10"]=50/raw["nuInfinity"]*(.0079/.025)**(1/3)
    return {k:dict(computed=v,reopened=v) for k,v in raw.items()}


def score(q):
    metrics=dict(efficiency=dict(key="etaEq10",reference=1.,source="synthetic",
                                 definition="smooth channel normalization",unit="1"))
    row=dict(solver="comsol",state="CLOSED",submissions=1,exit_code=0,active_at_close=0,
             readback=dict(quantities=q))
    return science_review.evaluate(metrics,row)["efficiency"]


def test_independent_replay():
    q=observations()
    rng_eta.verify(q)
    assert score(q)["status"]=="PASS"
    q["cpIn"]["reopened"]=800
    with pytest.raises(ValueError,match="inconsistent"):
        rng_eta.verify(q)
    assert score(q)["status"]=="MISSING"


@pytest.mark.parametrize("key,value",[("cpIn",None),("flowIn",0),("pressBody",4),
    ("jointTemperature",300),("bodyFanning",.1),("bulkPr",-.9),("fInfinity",0),
    ("nuInfinity",50),("etaEq10",1.),("jointNuInlet",float("inf"))])
def test_invalid_terms_cannot_pass(key,value):
    q=observations()
    if value is None:
        del q[key]
    else:
        q[key]=dict(computed=value,reopened=value)
    with pytest.raises((ValueError,KeyError)):
        rng_eta.verify(q)
    assert score(q)["status"]=="MISSING"


def test_native_reduction_is_opt_in_and_reopened():
    p=parameters()
    p.update(rngKappa=.41,rngElog=9.8,rngCmuW=.0845,rngPrt=.85)
    assert "etaEq10" not in rng_native.render(p)
    candidate=dict(p,stationary="coupled")
    recipe=rng_native.render(candidate)
    assert rng_native.verify(recipe)==candidate
    assert rng_native.signals(candidate)["etaEq10"]["unit"]=="1"
    assert '"cpIn","AvSurface","rngInlet","rngCp","J/(kg*K)"' in recipe
    assert recipe.index('derived(values,"jointNuInlet"')<recipe.index('derived(values,"etaEq10"')
    assert 'Math.cbrt(values.get("bodyFanning")/values.get("fInfinity"))' in recipe
    assert 'values.getOrDefault("jointNuInlet",0.0)>0' in recipe
    assert "return reduce(readReports(m,true));" in recipe
