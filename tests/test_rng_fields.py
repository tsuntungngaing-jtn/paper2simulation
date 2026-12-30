"""Synthetic, altered face IDs and trace directions. No model or job."""
import re

import pytest

from server import rng_fields, rng_native
from test_rng_eta import observations
from test_rng_probes import PREVIOUS


def evidence():
    params = dict(PREVIOUS, bodyL=1., tailL=1., spanW=.1, ductH=.1, rngRho=1.)
    specs = rng_native.signals(params)
    values = dict.fromkeys(specs, 1.)
    values.update({k:v["reopened"] for k,v in observations().items()})
    values.update(dpTotal=13., peakBase=315., channelResistance=15., jointPower=1., jointOutward=-1.,
                  energyInOutward=0., energyOut=1., inConduction=0., outConduction=0., enthalpyIn=0.,
                  massInOutward=-.02, massIn=.02, massOut=.02, momentumInX=-.09, momentumOutX=-.04,
                  dragWall=.13, epsFeed=1., epsFlux=1.)
    q = {k:dict(computed=v,reopened=v) for k,v in values.items()}
    sels = dict(rngInlet=[1], section=[2], rngOutlet=[3], rngFluid=[10,11], rngWall=[4,5],
                joint=[4], top=[6,7], heater=[8], baseBottom=[8])
    adj = {"1":[10,0],"2":[10,11],"3":[11,0],"4":[9,10],"5":[0,11],"6":[10,0],"7":[0,11]}
    geo = dict(sels=sels, adj=adj, data="sol7", datasetType="Solution", solType="Stationary", solEmpty=False)
    reconfirm = dict(solution_empty=False,verified_values={},sides={k:sorted(i for i in v if i) for k,v in adj.items()})
    nodes = {k:dict(type=s["source"].split("/")[1],expr=[s["expression"]],dataset="rngData",solution="sol7",
                    entities=sels[s["selection"]]) for k,s in specs.items() if s["source"]!="NativeRecipe/derived"}
    expressions = dict(re.findall(r'\{"(rng\w+)","([^"]+)"\}',rng_native.render(params)))
    more = dict(direct={k:values[k] for k in nodes},solution="sol7",expressions=expressions)
    bindings = {"orig"+str(len(nodes)):nodes,"further":more}

    def plane(x, p, side, heat):
        return {"1":.01,"x":x*.01,"nx":.01 if x else -.01,"u":.02,"rngRho*u":.02,"rngRho*u^2":.04,
                "p":p*.01+.01,"(2/3)*rngRho*rngK":.01,"rngStatic":p*.01,
                f"2*rngMuEff*{side}(d(u,x))":0.,"rngRho*rngCp*u*(rngTf-rngTin)":heat,
                f"-rngKeff*{side}(d(rngFluidRise,x))*1[K]":0.}
    side = {"rngRho*rngUn":0.,"rngRho*rngUn*u":0.,"p*nx":0.}
    data = dict(axial=dict(bodyExit=plane(1,0,"up",1),tailIn=plane(1,0,"down",1),out=plane(2,-9,"up",1)),
                wall={},top={"6":side,"7":side},heater={"rngLoad":1.},
                interfaceIntegral={"rngHeat":1.,"1":.01},interfaceStats=dict(AvSurface={
                    "rngTs-rngTf":6.,"rngTs-rngTin":10.,"rngTf-rngTin":4.}))
    data["axial"]["in"] = plane(0,4,"up",0)
    fields = dict(field99=data,adj99=geo,reconfirm=reconfirm,checkplanes=dict(pressure={}))
    ctrl = dict(solution_tags=["sol7"], tolerance=.002,saved_version="COMSOL Multiphysics 6.3 (Build: 290)")
    settings = dict(ctrlfull=ctrl,evaluator=dict(nonempty=True,operators={},probe="4"),wallbranches=dict(probes={}))
    for name, face, drag in (("body",4,.04),("tail",5,.09)):
        data["wall"][name] = dict(side,**{"1":.01,"rngDrag*rngUx":drag})
        settings["wallbranches"][name] = dict(faces=[face],fluid="down",integral={
            "1":.01,"rngDrag*rngUx":drag,"if(rngYp>rngLm,1,0)":0.,"if(rngPr*rngYp>rngLt,1,0)":0.})
    probes = dict(singles={})
    exprs = dict(Strain="sqrt(abs(rngS2))",Production="rngG",Correction="rngR")
    for region, direction in (("rngInlet","up"),("rngWall","down")):
        p = probes["singles"][region] = dict(faces=sels[region],original=list(exprs.values()),
                                              fluid_side=[f"{direction}({e})" for e in exprs.values()])
        for kind, op in (("minimum","MinSurface"),("maximum","MaxSurface")):
            settings["evaluator"]["operators"][op] = dict(points="integration",intorder="4")
            p["original_"+op] = dict.fromkeys(p["original"],"Exception: d(comp1.u,x)")
            p["fluid_side_"+op] = dict.fromkeys(p["fluid_side"],1.)
            for name, expr in exprs.items():
                settings["wallbranches"]["probes"][region+name+kind] = dict(
                    points="integration",intorder="4",expr=expr,type=kind)
    return params,q,bindings,fields,probes,settings


def test_diagnostic_only():
    result = rng_fields.summarize(*evidence())
    assert result["context"]["solution"]=="sol7" and result["probes"]["finite"]==12
    assert result["thermal"]["jump_k_per_w"]==6 and result["balance"]["body"]["dp_pa"]==4
    for r in result["balance"].values():
        assert r["momentum_n"]==pytest.approx(0) and r["energy_w"]==r["mass_kg_s"]==0
    assert "status" not in result and "execution_authorized" not in result


@pytest.mark.parametrize("fault",["solution","unit","derivative","nodes","formula","face","pair","sign",
                                  "order","probe","missing","derived","wall","ambiguous"])
def test_reject_changed_fields(fault):
    args = evidence()
    _,q,b,f,p,s = args
    if fault=="solution": s["ctrlfull"]["solution_tags"]=["sol1"]
    if fault=="unit": q["massIn"]["unit"]="Pa"
    if fault=="derivative": p["singles"]["rngInlet"]["fluid_side"][1]="down(rngG)"
    if fault=="nodes": b["orig57"]["massIn"]["expr"]=["1"]
    if fault=="formula": b["further"]["expressions"]["rngStatic"]="p"
    if fault=="face": b["orig57"]["massIn"]["entities"]=[3]
    if fault=="pair": q["flowIn"]["computed"]=99
    if fault=="sign": f["field99"]["axial"]["out"]["nx"]=-.01
    if fault=="order": s["evaluator"]["probe"]="3"
    if fault=="probe": p["singles"]["rngWall"]["fluid_side_MaxSurface"]["down(rngG)"]=float("nan")
    if fault=="missing": f["field99"]["axial"].pop("tailIn")
    if fault=="derived": q["etaEq10"]=dict(computed=7.,reopened=7.)
    if fault=="wall": s["wallbranches"]["tail"]["faces"]=[4]
    if fault=="ambiguous": f["adj99"]["adj"]["1"]=[10,11]
    with pytest.raises(ValueError):
        rng_fields.summarize(*args)
