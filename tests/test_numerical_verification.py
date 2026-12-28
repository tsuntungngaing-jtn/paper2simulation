"""All budgets and solver responses below are synthetic verification fixtures."""
from copy import deepcopy
import pytest
from server import numerical_verification as nv, assumption_search, science_review, science_workflow as wf


def signal(unit,selection,**extra):
    return dict(unit=unit,source="fixture native report "+selection,selection=selection,window="steady",
                expression="fixture integral "+selection,**extra)


def criterion(name,unit,tol,**kw):
    return dict(method_source="synthetic benchmark eq. 1",applicability="constant coefficients",
        limitations="not valid for nonlinear material",qoi_reason="same control volume and units",
        next_check="inspect signed surface integrals",unit=unit,
        budget=dict(absolute=tol,comparison="<=",unit=unit,kind="approved_accuracy",target=name,
                    scope="steady conduction",review="fixture independent review A",
                    source="synthetic pre-solve accuracy contract section 2",
                    derivation="full absolute allocation for this benchmark observation"),**kw)


def slab(*assets):
    # k constant, q'''=0, T(0)=90, T(L)=110 => T=90+20*x/L and mean=100 K.
    return dict(regime="steady conduction",version="fixture-v1",review="synthetic review",veto=False,
        solver_criterion="native convergence record",dataset="saved",solution="final",
        signals=dict(setpoint=signal("K","left BC"),wall=signal("K","left wall"),
                     **{k:signal("W",k,normal="outward",frame="fixed") for k in ("left","right")}),
        equations=["energy"],builds={a:dict(settings={"cold":dict(locator="BC left",value=90,unit="K")},
             fixed="same slab/BC/material/reports",mesh="grid-"+a) for a in assets},
        conditions=dict(cold=criterion("condition/cold","K",.01,role="input",paper=90,
                                       effective="setpoint",observed="wall")),
        balances=dict(power=criterion("balance/power","W",.01,equation="energy",control_volume="slab",
                    window="steady",regime="steady",frame="fixed",flux_kind="native_discrete",
                    storage=0,source=0,storage_definition="steady",source_definition="no generation",
                    faces=["left","right"],outward={"left":"left","right":"right"})),
        accuracy=dict(bulk=dict(solution=criterion("accuracy/bulk/solution","K",.05,method="analytic",
                    definition="mean",window="steady",reference_source="Fourier slab: T=90+20*x/L",
                    matching_conditions="constant k, fixed face temperatures, no source",
                    independence="integrate the exact field over x/L from 0 to 1",value=100))))


def fixture(solver="comsol"):
    doc=dict(paper="test",case_id="one",operation_id="op",
        numerical_verification=slab("grid"),metrics=dict(bulk=dict(
            definition="mean",unit="K",source="synthetic comparison",reference=100)))
    values=dict(setpoint=90,wall=90,left=10,right=-10,bulk=100)
    rb=dict(quantities={k:dict(computed=v,reopened=v) for k,v in values.items()}) if solver=="comsol" else dict(
        raw=values,iteration_evidence="MEASURED_ZERO",additional_iterations=0)
    row=dict(paper="test",case_id="one",operation_id="op",solver=solver,readback=rb,
        plan_sha256="plan",input_sha256="grid",independent_sha256="read",terminal_sha256="terminal",
        state="CLOSED",submissions=1,active_at_close=0,exit_code=0)
    events=dict(termination="CONVERGED" if solver=="fluent" else "SOLVER_RETURNED",
                job_key=["synthetic"],reopen="VERIFIED",save="VERIFIED")
    return doc,row,events


def review(d,r,e):
    return nv.assess(d,r,e,science_review.evaluate(d["metrics"],r))


@pytest.mark.parametrize("fault",["none","parent","used","veto","experiment","qoi","series","axis",
    "foreign","unverified","conflict","missing","resolved","physical","changed","invalid"])
def test_review_sibling_does_not_inherit_a_certificate(fault):
    from server import science_workflow as wf
    address="accuracy/bulk/wall"
    item=dict(sha256="wall",domain="numerics",parent_sha256="grid")
    proposal=dict(veto=False,qoi="bulk",axis="wall_mesh",addresses=address,hypothesis="wall gradient",
        alternative="iteration drift",prediction="rise",falsifier="fall",source="slab",review="fixture")
    spec=dict(axis="wall_mesh",series=["grid","wall"])
    plan=dict(veto=False,experiments=dict(wall=proposal),accuracy=dict(bulk=dict(wall=spec)))
    if fault=="parent": item["parent_sha256"]="other"
    if fault=="veto": plan["veto"]=True
    if fault=="experiment": proposal["veto"]=True
    if fault=="qoi": proposal["qoi"]="pressure"
    if fault=="series": spec["series"]=["grid","solver","wall"]
    if fault=="axis": spec["axis"]="solver"
    if fault=="physical": item["domain"]="material"
    def row(asset):
        v=dict(asset=asset,reopen="VERIFIED",status=nv.UNKNOWN,checks={},sample=dict(asset=asset),
               binding=dict(verification=wf.digest(plan),identity=["paper","case","op"],solver="comsol"))
        return dict(asset=asset,decision="VERIFY",verification=v)
    history=[row("grid"),row("wall" if fault=="used" else "solver")]
    first,last=[h["verification"] for h in history]
    if fault!="missing":
        first["checks"][address]=dict(status=nv.UNKNOWN,axis="wall_mesh")
    if fault=="resolved": last["checks"][address]=dict(status=nv.SUPPORTED)
    if fault=="foreign": last["binding"]["identity"][-1]="other"
    if fault=="unverified": last["reopen"]="NOT_RUN"
    if fault=="conflict": last["status"]=nv.CONFLICT
    if fault=="changed": proposal["review"]="different review"
    if fault=="invalid": history[-1]["decision"]="INVALID"
    before=wf.digest(history)
    assert not nv.permitted(plan,"wall",item,{},history=history)
    assert nv.permitted({},"wall",item,None,history=history)
    assert not nv.permitted(plan,"wall",item,last)
    assert nv.permitted(plan,"wall",item,last,history=history)==(fault=="none")
    assert wf.digest(history)==before and not nv.supported(history[-1])


@pytest.mark.parametrize("scenario",[
    "first","solver","time","space","wall_mesh","local_mesh",
    "sampling","quadrature","geometry","material","physical","parent","used","foreign","unknown",
    "score","sample","source","origin","review","veto","case-veto","qoi","series","axis",
    "missing-build","fixed","settings","changed-grid","unchanged-grid"])
def test_prepared_limit_is_reviewable_without_inventing_a_control(scenario):
    axis=scenario if scenario in nv.AXES else "solver"
    if scenario=="unchanged-grid": axis="space"
    plan=slab("base","tried","next")
    if axis=="time": plan["regime"]="transient conduction"
    item=dict(sha256="next",parent_sha256="base",domain="numerics",origin="NEW_FROM_PAPER",
              source="synthetic conduction study")
    proposal=dict(axis=axis,qoi="bulk",addresses="accuracy/bulk/test",veto=False,domain="numerics",
        hypothesis="unresolved iteration",alternative="poor conditioning",prediction="residual decay",
        falsifier="residual stagnation",source=item["source"],review="independent fixture")
    plan["experiments"]={"next":proposal}
    spec=plan["accuracy"]["bulk"]["test"]=dict(axis=axis,series=["base","next"])
    child=plan["builds"]["next"]
    if axis in ("solver","time") or scenario=="unchanged-grid": child["mesh"]=plan["builds"]["base"]["mesh"]
    if scenario=="changed-grid": child["mesh"]="different"
    if scenario=="missing-build": plan["builds"].pop("next")
    if scenario=="fixed": child["fixed"]="different material"
    if scenario=="settings": child["settings"]["cold"]["value"]=92
    if scenario=="physical": item["domain"]="material"
    if scenario=="parent": item["parent_sha256"]="other"
    if scenario=="source": item["source"]=""
    if scenario=="origin": item["origin"]="HISTORICAL"
    if scenario=="review": proposal.pop("review")
    if scenario=="veto": proposal["veto"]=True
    if scenario=="case-veto": plan["veto"]=True
    if scenario=="qoi": proposal["qoi"]="other"
    if scenario=="series": spec["series"]=["other","next"]
    if scenario=="axis": spec["axis"]="space"
    def capped(asset,pid):
        events=dict(job_key=["host","paper","case","op","fluent",pid,123+pid,asset],
            save="VERIFIED",reopen="VERIFIED",termination="LIMIT_UNCONFIRMED",actual_iterations=1000,
            iteration_source="session-v1",reopen_iterations="MEASURED_ZERO")
        verification=dict(asset=asset,status=nv.UNKNOWN,reopen="VERIFIED",checks={},termination=events["termination"])
        return dict(asset=asset,events=events,decision="INVALID",reason=events["termination"],verification=verification)
    history=[capped("base",1)]
    if scenario!="first": history.append(capped("next" if scenario=="used" else "tried",2))
    if scenario=="foreign": history[-1]["events"]["job_key"][3]="other"
    if scenario=="unknown": history[0]["events"]["reopen_iterations"]="UNKNOWN"
    if scenario=="score": history[0]["residuals"]={"bulk":0}
    if scenario=="sample": history[0]["verification"]["sample"]=dict(asset="base")
    before=wf.digest(history)
    evidence=history[-1]["verification"]
    assert not nv.permitted(plan,"next",item,evidence,history=history)
    allowed=scenario in ("first","solver","time","space","wall_mesh","local_mesh")
    assert not nv.permitted(plan,"next",item,evidence,history=history,prepared_metrics=("pressure",))
    assert nv.permitted(plan,"next",item,evidence,history=history,prepared_metrics=("bulk",))==allowed
    assert wf.digest(history)==before and not nv.supported(history[-1])


@pytest.mark.parametrize("fault",["none","veto","hold","no-source","changed","mesh","input","fixed","series",
    "operation","job","terminal","sample","reopen","conflict","used","same-check","later-limit","cost"])
def test_mixed_limit_independent_review_only(fault):
    from server import next_review
    plan=slab("parent","wall","solver")
    child=plan["builds"]["solver"]
    child["mesh"]=plan["builds"]["parent"]["mesh"]
    spec=dict(axis="solver",series=["parent","solver"])
    plan["accuracy"]["bulk"]["iteration"]=spec
    corrections=[]
    plan["experiments"]={}
    for asset,domain,address in (("solver","numerics","accuracy/bulk/iteration"),
                                   ("solid","material","condition/solid"),("path","geometry","condition/path")):
        corrections.append(dict(sha256=asset,domain=domain,parent_sha256="parent",origin="NEW_FROM_PAPER",source="fixture"))
        plan["experiments"][asset]=dict(axis="solver" if asset=="solver" else domain,domain=domain,qoi="bulk",
            addresses=address,veto=False,hypothesis="conditioning",alternative="spatial bias",
            prediction="residuals decrease",falsifier="persistent oscillations",review="independent",source="fixture")
    cfg=dict(corrections=corrections,trial_policy="response-v1",research_agent=True)
    doc=dict(metrics={"bulk":{}},numerical_verification=plan,improvement=cfg)
    if fault=="no-source": corrections[0]["source"]=""
    if fault=="fixed": child["fixed"]="other"
    if fault=="mesh": child["mesh"]="other"
    if fault=="input": child["settings"]["cold"]["value"]=80
    if fault=="series": spec["series"].insert(1,"wall")
    def attempt(asset,pid,limited=True):
        job=["host","PAPER","Case","op","fluent",pid,pid+10,asset]
        term="LIMIT_UNCONFIRMED" if limited else "CONVERGED"
        events=dict(job_key=job,save="VERIFIED",reopen="VERIFIED",reopen_iterations="MEASURED_ZERO",
                    iteration_source="session-v1",termination=term,actual_iterations=1000 if limited else 201)
        v=dict(status=nv.UNKNOWN,checks={},asset=asset,reopen="VERIFIED",termination=term)
        row=dict(asset=asset,decision="INVALID" if limited else "VERIFY",events=events,verification=v)
        if limited:
            return dict(row,reason=term)
        binding=dict(identity=["paper","case","op"],solver="fluent",verification=wf.digest(plan),job=job,terminal="sealed")
        v.update(binding=binding,sample=dict(binding=deepcopy(binding),asset=asset,values={"bulk":116.2},comparable=False))
        return row
    history=[attempt("parent",1),attempt("damping",2),attempt("wall",3,False)]
    v=history[-1]["verification"]
    if fault=="operation": v["binding"]["identity"][-1]="foreign"
    if fault=="job": history[-1]["events"]["job_key"][3]="foreign"
    if fault=="terminal": v["binding"].pop("terminal")
    if fault=="sample": v["sample"]["asset"]="parent"
    if fault=="reopen": history[-1]["events"]["reopen_iterations"]="UNKNOWN"
    if fault=="conflict": v["status"]=nv.CONFLICT
    if fault=="changed": plan["review"]="changed"
    if fault=="same-check": v["checks"]["accuracy/bulk/iteration"]=dict(status=nv.SUPPORTED)
    if fault=="used": history.append(attempt("solver",4))
    if fault=="later-limit": history.append(attempt("another",4))
    vetoes={"case":{}} if fault=="hold" else {"solver":{}} if fault=="veto" else {}
    before=wf.digest(history)
    untried=next_review.untried(doc,history,vetoes)
    assert {h for h,t in untried.items() if t["eligible_for_review"]}==(
        {"solver"} if fault in ("none","later-limit","cost") else set())
    for h in ("solid","path"):
        assert not untried[h]["eligible_for_review"]
        assert untried[h]["diagnostic_only"]==(fault in ("none","cost","veto","fixed","input","mesh","no-source","series","same-check"))
    if fault=="cost":
        cfg["trial_costs"]=dict(solver=dict(elapsed_s=42,source="mock",prediction="fall",falsifier="rise"))
        assert not next_review.prepared_choices(cfg,{"solver":(0,corrections[0],{})},[],history,[],42*10**9,1,0)
    assert wf.digest(history)==before and not history[0]["verification"].get("sample")


@pytest.mark.parametrize("solver",["comsol","fluent"])
def test_analytic_slab(solver):
    doc,row,events=fixture(solver)
    verified=review(doc,row,events)
    assert verified["status"]==nv.SUPPORTED,verified
    assert verified["bulk_re"]=="NOT_APPLICABLE"
    assert verified["checks"]["accuracy/bulk/solution"]["absolute_error"]==0
    if solver=="comsol":
        assert not verified["native"]["native_converged_reported"]
    events["reopen"]="NOT_VERIFIED"
    assert review(doc,row,events)["status"]==nv.UNKNOWN


@pytest.mark.parametrize("fault",["none","thermal","flow","reuse","missing","alias","changed","window"])
def test_held_out_same_solution(tmp_path,fault):
    from server.rng_closure import render
    from server.clinic_approval import sha
    d,r,e=fixture()
    code=tmp_path/"NativeRecipe.java"
    code.write_text(render("void build(Model m){/*p2s:rng-build*/} void verifyTree(Model m){/*p2s:rng-verify*/}",True))
    r.update(folder=str(tmp_path),input_sha256=sha(code))
    d["rng_routes"]={"comsol-equations":dict(scope=True,adapter=True,version=True,
                     source="synthetic",benchmark={"mode":"held-out"})}
    plan=d["numerical_verification"]
    plan["builds"][r["input_sha256"]]=plan["builds"].pop("grid")
    plan["held_out"]={}
    for name,field,unit,value in (("speed","flow","m/s",2),("surface","thermal","K",91)):
        plan["signals"][name]=signal(unit,name)
        plan["held_out"][name]=criterion("held_out/"+name,unit,.02,field=field,method="reference",
            value=value,definition=name,window="steady",reference_source="independent fixture",
            independence="never used for fitting",matching_conditions="same fixture")
        v=value+int(fault==field)
        r["readback"]["quantities"][name]=dict(computed=v,reopened=v)
    if fault=="reuse": plan["held_out"]["speed"]["reference_source"]=d["metrics"]["bulk"]["source"]
    if fault=="missing": plan["held_out"].pop("surface")
    if fault=="alias": plan["signals"]["bulk"]=dict(plan["signals"]["surface"],source="other label")
    if fault=="changed": code.write_text("different")
    if fault=="window": plan["held_out"]["speed"]["window"]="peak"
    result=review(d,r,e)
    expected=nv.SUPPORTED if fault=="none" else nv.CONFLICT if fault in ("flow","thermal") else nv.UNKNOWN
    assert result["status"]==expected,result
    assert set(result["paper_scores"])=={"bulk"}
    if fault=="none":
        assert result["checks"]["held_out/speed"]["actual"]==2
        assert result["checks"]["held_out/surface"]["actual"]==91


def test_wall_matching_scope_and_heat_normalization():
    from server.scientific_readback import equilibrium_wall,resistance
    import math
    inputs=dict(distance=.01,k=4,rho=1,mu=.0001,speed=8,cmu=1/16,kappa=.4,E=10,
                cp=1000,conductivity=.1,prt=1)
    result=equilibrium_wall(**inputs,attached=True)
    assert result["y_plus_k"]==100 and result["epsilon"]==250
    assert result["shear"]==pytest.approx(8*.4/math.log(1000))
    assert result["thermal_resistance"]==pytest.approx(math.log(1000)/400)
    assert "shear" not in equilibrium_wall(**inputs,attached=False)
    assert "shear" not in equilibrium_wall(**dict(inputs,distance=.0001),attached=True)
    assert "thermal_resistance" not in equilibrium_wall(**dict(inputs,conductivity=10),attached=True)
    with pytest.raises(ValueError):
        equilibrium_wall(**dict(inputs,distance=0),attached=True)
    assert "system_k_w" not in resistance(peak_k=312,inlet_k=300,power_w=2)
    assert resistance(peak_k=312,inlet_k=300,power_w=2,equivalent_units=3)["system_k_w"]==2
    d,r,e=fixture()
    plan=d["numerical_verification"]
    fields=dict(inputs,signed_shear=result["shear"],peak=312,inlet=300,power=2,reported=2)
    units=dict(distance="m",k="m^2/s^2",rho="kg/m^3",mu="Pa*s",speed="m/s",cmu="1",kappa="1",
               E="1",signed_shear="Pa",peak="K",inlet="K",power="W",reported="K/W")
    for key,unit in units.items():
        plan["signals"][key]=signal(unit,key)
        r["readback"]["quantities"][key]=dict(computed=fields[key],reopened=fields[key])
    plan["conditions"]["stress"]=criterion("condition/stress","Pa",.01,role="realization",
        kind="equilibrium_wall",quantity="shear",attached=True,wall_basis="fixture smooth wall",
        attachment_basis="fixture attached flow",observed="signed_shear",signed_shear="signed_shear",
        **{k:k for k in inputs})
    plan["conditions"]["thermal"]=criterion("condition/thermal","K/W",.01,role="realization",
        kind="resistance",quantity="system_k_w",power_basis="three identical repeats",equivalent_units=3,
        observed="reported",peak="peak",inlet="inlet",power="power")
    assert review(d,r,e)["status"]==nv.SUPPORTED
    plan["conditions"]["thermal"]["quantity"]="unit_k_w"
    assert review(d,r,e)["status"]==nv.CONFLICT
    plan["conditions"]["thermal"]["quantity"]="system_k_w"
    r["readback"]["quantities"]["signed_shear"]=dict(computed=-1,reopened=-1)
    assert review(d,r,e)["status"]==nv.UNKNOWN


@pytest.mark.parametrize("fault",["source","regime","wrong-target","paper","face","sign","missing","veto",
                                  "wrong-case","wrong-unit","clock","duplicate","no-evidence","raw-setting"])
def test_reject_unsupported(fault):
    d,r,e=fixture()
    plan=d["numerical_verification"]
    budget=plan["conditions"]["cold"]["budget"]
    if fault=="source": budget.pop("derivation")
    if fault=="regime": budget["scope"]="turbulent flow"
    if fault=="wrong-target": budget["target"]="condition/hot"
    if fault=="paper": budget.update(kind="paper_score",absolute=.15)
    if fault=="face": plan["balances"]["power"]["outward"].pop("right")
    if fault=="sign": plan["signals"]["left"]["normal"]="inward"
    if fault=="missing": r["readback"]["quantities"].pop("wall")
    if fault=="veto": plan["veto"]=True
    if fault=="wrong-case": r["case_id"]="two"
    if fault=="wrong-unit": plan["signals"]["setpoint"]["unit"]="Pa"
    if fault=="clock": plan["signals"]["left"]["window"]="last cycle"
    if fault=="duplicate": plan["signals"]["left"]["selection"]="right"
    if fault=="no-evidence": d["numerical_verification"]={"status":"PASS"}
    if fault=="raw-setting": plan["conditions"]["cold"]["observed"]="setpoint"
    result=review(d,r,e)
    assert result["status"]==nv.UNKNOWN and result["gaps"]
    assert result["paper_scores"]["bulk"]["status"]=="PASS"


def test_budget_and_immutable_scope():
    d,r,e=fixture("fluent")
    r["readback"]["raw"]["bulk"]=100.03
    assert review(d,r,e)["status"]==nv.SUPPORTED
    original=wf.digest(d["numerical_verification"])
    d["numerical_verification"]["accuracy"]["bulk"]["solution"]["budget"]["absolute"]=.02
    assert wf.digest(d["numerical_verification"])!=original
    assert review(d,r,e)["status"]==nv.CONFLICT


def test_flow_totals_do_not_certify_profile_or_split():
    signals=dict(q=1,area=1,rho=1,mu=1,length=1,profile=2,branch1=.3,branch2=.7)
    flow=criterion("condition/Re","1",.02,kind="bulk_re",area="area",volume="q",density="rho",
            viscosity="mu",length="length",normal="inward",definition="constant_property_bulk",role="realization",paper=1)
    def check(spec):
        out={}
        nv.condition(out,spec,lambda k,u:signals[k],{},"Re")
        return out
    assert check(flow)["status"]==nv.SUPPORTED
    assert check(dict(flow,role="response",paper=3))["status"]=="OBSERVED"
    assert signals["branch1"]+signals["branch2"]==signals["q"]
    for name,v in (("profile",1),("branch1",.5),("branch2",.5)):
        assert check(criterion("condition/"+name,"m/s",.01,observed=name,role="realization",paper=v))["status"]==nv.CONFLICT
    signals["q"]=.8
    assert nv.si.balance(expected_faces=["a","b"],outward=dict(a=-.8,b=.8),source=0,accumulation=0)["residual"]==0
    assert check(flow)["status"]==nv.CONFLICT


@pytest.mark.parametrize("eq,unit",[("mass","kg/s"),("species","kg/s"),("charge","A"),("force","N")])
def test_balance(eq,unit):
    signals=dict(a=-4,b=1,c=2,s=3,storage=4)
    spec=criterion("balance/vol",unit,.001,equation=eq,control_volume="vol",window="step n",
        regime="transient",frame="relative_to_boundary",flux_kind="field_integral",storage="storage",
        source="s",source_definition="production",storage_definition="d/dt",faces=["a","b","c"],
        outward=dict(a="a",b="b",c="c"))
    out={}
    nv.balance(out,spec,lambda k,u:signals[k])
    assert out["residual"]==0 and out["status"]==nv.SUPPORTED
    signals.update(a=1e-29,b=-1e-29,c=0,s=0,storage=0)
    nv.balance(out,spec,lambda k,u:signals[k])
    assert out["residual"]==0 and "normalized_residual" not in out
    if eq=="force": assert nv.scope({},{"physics":"solid mechanics"})=={"force"}


@pytest.mark.parametrize("axis",["quadrature","sampling","solver","geometry"])
def test_confounding(axis):
    a,b=dict(space=2,time=1,**{axis:1}),dict(space=1,time=1,**{axis:2})
    def compare(key):
        return nv.trend([dict(axes=a,value=1),dict(axes=b,value=1)],key)["classification"]
    assert compare("space")=="CONFOUNDED"
    b["space"]=2
    assert compare("space")==compare("time")=="WRONG_AXIS"


def test_qoi_specific():
    spec=criterion("accuracy/T/grid","K",.1,axis="space",method="gci",definition="mean",window="steady",
        systematic_family="uniform",smoothness="polynomial",asymptotic_evidence="exact quadratic truncation",
        other_errors="exact integration",safety_factor=1.25,factor_basis="NASA spatial convergence example")
    samples=[dict(asset=str(x),fixed="one slab",mesh=str(x),axes=dict(space=x),comparable=True,
        values={"T":100+x*x,"second":100+10*x*x}) for x in (1,.5,.25)]
    out={}
    nv.accuracy(out,spec,"T","K",samples)
    assert out["observed_order"]==pytest.approx(2) and out["status"]==nv.SUPPORTED
    nv.accuracy(out,spec,"second","K",samples)
    assert out["status"]==nv.CONFLICT
    for values in ([4,1,2],[1,1,1],[1,2,4]):
        with pytest.raises(ValueError): nv.richardson([4,2,1],values)
    samples[1]["mesh"]=samples[-1]["mesh"]
    with pytest.raises(ValueError): nv.accuracy({},spec,"T","K",samples)
    with pytest.raises(ValueError): nv.accuracy({},spec,"T","K",samples[:2])


def test_evidence_not_fitting():
    d,r,e=fixture("fluent")
    plan=d["numerical_verification"]
    out=dict(history=[],best=None)
    def add(v,power):
        r["readback"]["raw"].update(bulk=v,left=power)
        t=dict(scores=science_review.evaluate(d["metrics"],r),events=e,asset=r["input_sha256"],
               residuals=dict(bulk=str(v-100)))
        nv.record(d,dict(binding=dict(verification_sha256=wf.digest(plan))),r,t,out)
        out["history"].append(t)
        return t
    first=add(100.02,10)
    out["best"]=first
    worse=add(100,15)
    assert not assumption_search.retain(first,worse) and worse["decision"]=="REVERT"
    assert not nv.permitted(plan,"x",dict(domain="material"),worse["verification"])
    assert len(out["verification_progress"])==2


@pytest.mark.parametrize("fault",["warning","mismatch","missing-profile","missing-branch","wrong-solution",
                                  "posthoc","different-window","moving","time","unsupported-budget"])
def test_no_false_certificate(fault):
    doc,row,events=fixture()
    plan=doc["numerical_verification"]
    report=dict(binding=dict(verification_sha256=wf.digest(plan)))
    if fault=="warning": row["readback"]["warnings"]=["inspect residual history"]
    if fault=="mismatch": row["readback"]["quantities"]["bulk"]["computed"]=300
    if fault=="wrong-solution": plan["signals"]["wall"]["solution"]="earlier"
    if fault=="missing-profile": plan["required_observations"]=["profile"]
    if fault=="missing-branch": plan["required_observations"]=["branch-A","branch-B"]
    if fault=="posthoc": plan["conditions"]["cold"]["budget"]["absolute"]=1
    if fault=="different-window": doc["metrics"]["bulk"]["window"]="cycle"
    if fault=="moving": plan["moving_boundary"]=True
    if fault=="time": doc["analysis_type"]="transient"
    if fault=="unsupported-budget": plan["balances"]["power"].pop("budget")
    if fault!="posthoc":
        report["binding"]["verification_sha256"]=wf.digest(plan)
    trial=dict(asset="grid",events=events,scores=science_review.evaluate(doc["metrics"],row))
    nv.record(doc,report,row,trial,dict(history=[]))
    assert not nv.supported(trial)
    if fault=="unsupported-budget":
        assert trial["verification"]["checks"]["balance/power"]["residual"]==0


def test_frozen_score_sensitive_and_closed_domain():
    doc,row,e=fixture()
    p=doc["numerical_verification"]
    p["balances"]["power"].update(outward={},faces=[],closed_impermeable="adiabatic closed boundary")
    assert review(doc,row,e)["checks"]["balance/power"]["residual"]==0
    doc["metrics"]["bulk"]["reference"]=87
    p["bounds"]=dict(bulk=dict(unit="K",source="synthetic absolute bound",correlations="worst case",
        total_bound_derivation="triangle inequality",review="synthetic independent review",
        terms={"accuracy/bulk/solution":dict(unit="K",bound=.1,sensitivity=1,basis="synthetic interval")}))
    result=review(doc,row,e)
    assert result["uncertainty"]["bulk"]["score_sensitive"]
    assert result["status"]==nv.UNKNOWN and result["paper_scores"]["bulk"]["status"]=="PASS"


def test_staged_refinement_retains_worse_score_and_rejects_reused_solution():
    doc,row,e=fixture("fluent")
    plan=doc["numerical_verification"]=slab("a","b","c")
    plan["signals"]["h"]=signal("m","grid spacing",factor="space")
    plan["axes"]={"space":"h"}
    plan["accuracy"]["bulk"]=dict(grid=criterion("accuracy/bulk/grid","K",.1,axis="space",
        method="richardson",definition="mean",window="steady",systematic_family="uniform 1D",
        smoothness="quadratic",asymptotic_evidence="synthetic exact quadratic truncation",
        other_errors="synthetic exact integration"))
    doc["metrics"]["bulk"]["reference"]=101
    history=[]
    for tag,h in zip("abc",(1,.5,.25)):
        row.update(input_sha256=tag,terminal_sha256=tag)
        e["job_key"]=[tag]
        row["readback"]["raw"].update(bulk=100+h*h,h=h)
        scores=science_review.evaluate(doc["metrics"],row)
        result=nv.assess(doc,row,e,scores,history)
        history.append(dict(verification=result))
    assert result["status"]==nv.SUPPORTED
    assert history[0]["verification"]["status"]==history[1]["verification"]["status"]==nv.UNKNOWN
    assert float(result["paper_scores"]["bulk"]["error"])>0
    assert result["checks"]["accuracy/bulk/grid"]["extrapolated"]==pytest.approx(100)
    e["job_key"]=["b"]
    assert nv.assess(doc,row,e,scores,history[:-1])["status"]==nv.UNKNOWN
    plan["signals"]["h"]["factor"]="quadrature"
    assert nv.assess(doc,row,e,scores,history[:-1])["status"]==nv.UNKNOWN


def test_parallel_and_thermal_inventory():
    doc=dict(physics={"flow":"fluid flow","solid":"heat transfer"},metrics={},
             numerical_verification=dict(flow=dict(branches=["A","B"],uniform_inlet=True,
                                                    backflow=True,pressure_drop=True)))
    inventory=nv.requirements(doc)
    assert inventory["equations"]==["energy","mass"]
    assert set(inventory["required_observations"])=={"A","B","profile","transverse","forward_flux",
                                                     "reverse_flux","upstream_pressure","downstream_pressure"}
    assert nv.scope({},dict(physics={"solid":"solid mechanics"}))=={"force"}
