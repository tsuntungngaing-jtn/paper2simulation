"""Numerical evidence from frozen definitions and independently reopened reports.

No solver calls, launch authority, paper-score thresholds or inferred tolerances.
"""
import math
from decimal import Decimal
from . import scientific_readback as si
from .native_convergence import review_native_convergence
from .response_evidence import scalar

SUPPORTED = "SUPPORTED"
UNKNOWN = "NEEDS_EVIDENCE"
CONFLICT = "CONFLICT"
AXES = {"space","time","local_mesh","wall_mesh","solver","quadrature","sampling",
        "geometry","boundary","material","model"}
NUMERICAL = AXES - {"geometry","boundary","material","model"}
UNITS = {"mass":"kg/s","energy":"W","momentum":"N","force":"N","charge":"A","species":"kg/s"}
ERRORS = (ValueError,KeyError,TypeError,ArithmeticError,AttributeError,IndexError)


def require(test, message):
    if not test:
        raise ValueError(message)


def text_fields(spec,*keys):
    return all(isinstance(spec.get(k),str) and spec[k].strip() for k in keys)


def decision(out,spec,error):
    """An error estimate needs an independently justified absolute budget in its own unit."""
    out["absolute_error"]=si.number(abs(error))
    rule=spec.get("budget",{})
    out["budget"]=rule
    require(text_fields(spec,"method_source","applicability","limitations","qoi_reason","next_check"),
            "document method, regime, exceptions, target relevance and next check")
    if not rule:
        out["diagnostic"]="unbudgeted measurement"
    require(rule.get("kind") in ("paper","standard","propagation","approved_accuracy","analytic_bound")
            and text_fields(rule,"source","derivation","scope") and rule.get("unit")==out["unit"],
            "no applicable, separately sourced numerical error budget")
    limit=si.number(rule["absolute"])
    require(limit>=0 and rule.get("comparison") in ("<","<="),"invalid absolute budget or comparator")
    ok=abs(error)<limit if rule["comparison"]=="<" else abs(error)<=limit
    out["status"]=SUPPORTED if ok else CONFLICT


def flux_signals(plan):
    """Resolve declared inward reports by face, without touching a submitted plan."""
    signals=dict(plan.get("signals",{}))
    for balance_spec in plan.get("balances",{}).values():
        names=balance_spec.get("native_inward")
        if not isinstance(names,list):
            continue
        for face,key in balance_spec["outward"].items():
            matches=[name for name in names if signals.get(name,{}).get("selection")==face]
            if key in signals or len(matches)!=1:
                continue
            name=matches[0]
            native=signals[name]
            if native.get("normal")=="inward" and "native_report" not in native:
                signals[key]=dict(native,normal="outward",native_report=name,
                    expression="-("+native["expression"]+")",sign_source="native_inward / "+native["source"])
    return dict(plan,signals=signals)


def read_from(plan,row,observed,*,saved_faces=None):
    settings={}
    faces=None
    if row["solver"]=="fluent" and row.get("input_sha256"):
        from .fluent_settings import bind
        settings=bind(plan,row,observed)
    def read(key,unit,*,face_condition=None):
        nonlocal faces
        if row["solver"]=="fluent" and key.startswith("setting_"):
            if settings.get(key) is None:
                raise ValueError(key+": "+observed.get(key,{}).get("missing","no bound CAS setting"))
            require(observed[key]["unit"]==unit,"wrong CAS setting unit")
            return settings[key]
        spec=plan["signals"][key]
        require(text_fields(spec,"source","selection","window","unit","expression") and spec["unit"]==unit,
                "missing selection, time window or unit mismatch: "+key)
        for field in ("dataset","solution","version"):
            require(spec.get(field,plan[field])==plan[field],"signal belongs to a different "+field)
        rb=row["readback"]
        if row["solver"]=="comsol":
            require(spec["source"]!="fluent_saved_face","expected a Fluent saved face")
            from .comsol_java import consistent
            pair=rb["quantities"][key]
            require(pair.get("unit",unit)==unit,"native unit mismatch")
            value=si.number(pair["reopened"])
            observed[key]=dict(spec,computed=si.number(pair["computed"]),reopened=value)
            require(consistent(observed[key]["computed"],value),"inconsistent independently reopened signal")
        elif row["solver"]=="fluent":
            if spec["source"]=="fluent_saved_face":
                from .saved_face_review import scalar as face_value
                targets=[name for name,c in plan["conditions"].items() if c.get("observed")==key]
                require(saved_faces and face_condition and targets==[face_condition] and "native_report" not in spec
                        and plan["conditions"][face_condition]["role"] in ("realization","response")
                        and "factor" not in spec, "ambiguous saved face condition")
                flow=plan.get("flow",{})
                if flow.get("uniform_inlet") and face_condition in ("profile","transverse"):
                    require(plan["conditions"][face_condition]["role"]=="realization",
                            "verify the prescribed inlet profile")
                if faces is None:
                    faces=saved_faces()
                value=si.number(face_value(faces,spec,face_condition,flow))
                observed[key]=dict(spec,reopened=value,zone_id=faces["zones"][spec["selection"]]["id"])
            elif "native_report" in spec:
                # Fluent flux reports can be positive INTO the control volume.
                # Bind the original selection explicitly. Never infer sign from
                # an inlet/outlet name, the measured value, or a target.
                native=spec["native_report"]
                original=plan["signals"][native]
                require("native_report" not in original and text_fields(spec,"frame","sign_source")
                        and spec.get("normal")=="outward" and original.get("normal") in ("inward","outward")
                        and unit in set(UNITS.values())
                        and all(spec[k]==original[k] for k in ("frame","selection","window","unit")),
                        "inconsistent signed native flux binding")
                raw=read(native,unit)
                value=-raw if original["normal"]=="inward" else raw
                observed[key]=dict(spec,native_value=raw,reopened=value)
            else:
                value=si.number(scalar(rb["raw"],key,unit))
                observed[key]=dict(spec,reopened=value)
        else:
            raise ValueError("no independent report adapter")
        return value
    return read


def condition(out,spec,read,build,name,solver=None):
    role=spec["role"]
    out.update(role=role,unit=spec["unit"])
    require(role in ("response","input","realization"),"unknown condition role")
    if spec.get("kind")=="bulk_re":
        require(spec.get("definition")=="constant_property_bulk","supply the problem-specific Reynolds definition")
        require(out["unit"]=="1","dimensionless Reynolds number required")
        length=({"length_m":read(spec["length"],"m")} if "length" in spec else
                {"wetted_perimeter_m":read(spec["perimeter"],"m")})
        require(not ("length" in spec and "perimeter" in spec),"ambiguous length")
        area=read(spec["area"],"m^2")
        q=read(spec["volume"],"m^3/s")
        if spec.get("normal")=="outward":
            q=-q
        require(spec.get("normal") in ("outward","inward"),"define inlet orientation")
        rho=read(spec["density"],"kg/m^3")
        mu=read(spec["viscosity"],"Pa*s")
        bulk=si.bulk(area_m2=area,volume_in_m3_s=q,rho_kg_m3=rho,mu_pa_s=mu,**length)
        actual=bulk["measured_re"]
        out.update(bulk,area_m2=area,volume_m3_s=q,density=rho,viscosity=mu)
        if "mass" in spec:
            out["measured_mass_in_kg_s"]=read(spec["mass"],"kg/s")*(-1 if spec["normal"]=="outward" else 1)
    else:
        if role=="input" or solver=="fluent":
            require(not str(spec.get("observed","")).startswith("setting_"),"setting reused as measured response")
        actual=(read(spec["observed"],out["unit"],face_condition=name) if solver=="fluent"
                else read(spec["observed"],out["unit"]))
    out["actual"]=actual
    if role=="response":
        out["status"]="OBSERVED"
        return
    target=si.number(spec["paper"])
    out.update(paper=target,delta=actual-target)
    if spec.get("relative_basis") and target:
        out["relative_difference"]=(actual-target)/abs(target)
    if role=="input":
        # The reviewed recipe extraction is keyed by the actual native asset.
        setup=build["settings"][name]
        require(text_fields(setup,"locator") and setup["unit"]==out["unit"],"recipe setting provenance")
        compiled=si.number(setup["value"])
        effective=read(spec["effective"],out["unit"])
        require(spec["effective"]!=spec.get("observed"),"setting reused as measured response")
        out.update(compiled=setup,effective=effective)
        out["stage_errors"]=[compiled-target,effective-compiled,effective-target,actual-target]
    decision(out,spec,max(map(abs,out.get("stage_errors",[actual-target]))))


def balance(out,spec,read):
    equation=spec["equation"]
    unit=spec["unit"]
    kind=spec["flux_kind"]
    out.update(unit=unit,equation=equation,flux_kind=kind,volume=spec["control_volume"])
    require(text_fields(spec,"control_volume","window","source_definition","storage_definition")
            and unit and unit==UNITS.get(equation,unit),"control volume, terms, interval or units missing")
    require(kind in ("native_discrete","field_integral","reaction"),"unidentified flux origin")
    require(spec["frame"] in ("fixed","relative_to_boundary"),"use boundary-relative moving fluxes")
    require(spec["regime"] in ("steady","transient"),"missing time regime")
    def term(key):
        if key=="storage" and spec["regime"]=="transient":
            require(isinstance(spec[key],str),"transient storage rate must be measured")
        if type(spec[key]) in (int,float) and spec[key]==0:
            return 0.0
        return read(spec[key],unit)
    store,source=term("storage"),term("source")
    if not spec["faces"] and not spec["outward"] and text_fields(spec,"closed_impermeable"):
        # No open faces, with the zero boundary term explicitly justified.
        out.update(storage=store,source=source,net_outward=0.,residual=store-source,outward={})
        decision(out,spec,store-source)
        return
    flux={face:read(key,unit) for face,key in spec["outward"].items()}
    require(len(set(spec["outward"].values()))==len(flux),"repeated surface signal")
    result=si.balance(expected_faces=spec["faces"],outward=flux,source=source,accumulation=store)
    out.update(result,storage=store,source=source,outward=flux)
    if "normalization" in spec:
        norm=spec["normalization"]
        scale=read(norm["key"],unit)
        if text_fields(norm,"basis") and scale>0:
            out["normalized_residual"]=result["residual"]/scale
    decision(out,spec,result["residual"])


def trend(points,axis):
    """Use ordered, independently measured axis values. Never label integration a mesh test."""
    require(axis in AXES and len(points)>1,"need comparable observations")
    axes=set(points[0]["axes"])
    require(axis in axes and axes<=AXES and all(set(p["axes"])==axes for p in points),
            "incomplete factor inventory")
    changed=sorted(k for k in axes if len({p["axes"][k] for p in points})>1)
    values=[si.number(p["value"]) for p in points]
    result=dict(changed=changed,values=values,differences=[b-a for a,b in zip(values,values[1:])])
    if len(changed)>1:
        return dict(result,classification="CONFOUNDED")
    if changed!=[axis]:
        return dict(result,classification="WRONG_AXIS")
    return dict(result,classification="SENSITIVITY",levels=[p["axes"][axis] for p in points])


def richardson(levels,values):
    """Equal-ratio observed-order model only. No claim of asymptotic behaviour from three points."""
    require(len(levels)==len(values)==3,"three distinct levels needed for unknown order")
    h,m,f=[Decimal(str(si.number(x,True))) for x in levels]
    require(h>m>f and h*f==m*m,"need decreasing, geometrically similar spacing")
    a,b,c=map(si.number,values)
    require(b!=c and (a-b)/(b-c)>1,"flat, oscillatory or nondecaying trend")
    r=float(h/m)
    ratio=(a-b)/(b-c)
    p=si.number(math.log(ratio)/math.log(r),True)
    correction=si.number((c-b)/(ratio-1))
    return dict(ratio=r,observed_order=p,extrapolated=si.number(c+correction),
                estimated_error=abs(correction))


def accuracy(out,spec,qoi,unit,samples):
    method=spec["method"]
    out.update(method=method,unit=unit)
    actual=samples[-1]["values"][qoi]
    require(spec["unit"]==unit and text_fields(spec,"definition","window"),"incompatible target definition")
    if method in ("analytic","manufactured","reference"):
        reference=si.number(spec["value"])
        out.update(actual=actual,reference=reference,delta=actual-reference)
        require(text_fields(spec,"reference_source","matching_conditions","independence"),
                "independent matched reference required")
        decision(out,spec,actual-reference)
        return
    axis=spec["axis"]
    out["axis"]=axis
    points=[dict(fixed=s["fixed"],mesh=s["mesh"],axes=s["axes"],value=s["values"][qoi],asset=s["asset"],
                 comparable=s["comparable"],binding=s.get("binding")) for s in samples if qoi in s["values"]]
    require(points and points[-1]["asset"]==samples[-1]["asset"],"no comparable current result")
    if method in ("richardson","gci"):
        points=points[-3:]
    elif method=="sensitivity":
        points=points[-2:]
    else:
        raise ValueError("unknown verification method")
    out["assets"]=[p["asset"] for p in points]
    out.update(trend(points,axis))
    if (any(p["fixed"]!=points[0]["fixed"] for p in points)
            or (axis not in ("space","local_mesh","wall_mesh")
                and any(p["mesh"]!=points[0]["mesh"] for p in points))):
        out["classification"]="CONFOUNDED"
    require(all(p["comparable"] for p in points),"unverified operating conditions or balance")
    if any(p["binding"] for p in points):
        for key in ("terminal","job"):
            require(len({str(p["binding"][key]) for p in points})==len(points),"reused native solution")
    require(out["classification"]=="SENSITIVITY" and len(set(out["assets"]))==len(points),
            "separate changes or repeat on distinct native assets")
    require(points[0]["fixed"] and all(p["fixed"]==points[0]["fixed"] for p in points),
            "missing or changed invariant model fingerprint")
    if axis in ("space","wall_mesh","local_mesh"):
        require(all(p["mesh"] for p in points) and len({p["mesh"] for p in points})==len(points),
                "missing or duplicate grid identity")
    elif any(p["mesh"]!=points[0]["mesh"] or not p["mesh"] for p in points):
        raise ValueError("mesh not held fixed")
    if method=="sensitivity":
        # Only a sensitivity budget for this factor. It cannot prove grid independence.
        require(axis in NUMERICAL,"implementation changes are not discretization tests")
        decision(out,spec,out["differences"][-1])
        return
    require(axis in ("space","time") and (axis=="space" or method=="richardson"),
            "wrong refinement dimension")
    require(text_fields(spec,"systematic_family","smoothness","asymptotic_evidence","other_errors"),
            "justify grid family, smooth expansion, asymptotic range and subdominant errors")
    out.update(richardson(out["levels"],out["values"]))
    error=out["estimated_error"]
    if method=="gci":
        factor=si.number(spec["safety_factor"],True)
        require(factor>=1 and text_fields(spec,"factor_basis"),"missing GCI safety justification")
        error*=factor
        out["absolute_gci"]=error
    decision(out,spec,error)

def scope(plan,doc):
    """Select equations from the declared model, not from the paper identifier."""
    import re
    model=str(doc.get("physics",{}))+" "+str(plan.get("regime",""))
    equations=set(plan.get("equations",[]))
    for key,pattern in (
        ("mass",r"fluid flow|microchannel|navier.stokes|incompressible|multiphase|流动|流体|多相流"),
        ("momentum",r"momentum transport|动量输运"),
        ("energy",r"heat transfer|conduction|thermal energy|传热|导热"),
        ("force",r"solid mechanics|elasticity|固体力学|弹性力学"),
        ("charge",r"electric current|charge transport|电流"),
        ("species",r"species transport|组分输运")):
        if re.search(pattern,model,re.I):
            equations.add(key)
    if any(c.get("kind")=="bulk_re" for c in plan.get("conditions",{}).values()):
        equations.add("mass")
    return equations


def requirements(doc):
    """Derive the audit inventory before solving. Never synthesize measurements or budgets."""
    plan=doc.get("numerical_verification") or {}
    try:
        equations=sorted(scope(plan,doc))
        conditions=set(plan.get("required_observations",[]))
        if "mass" in equations:
            flow=plan.get("flow",{})
            conditions.update(flow.get("branches",[]))
            if flow.get("parallel") and not flow.get("branches"):
                conditions.add("per_branch_flux")
            if flow.get("uniform_inlet"):
                conditions.update(("profile","transverse"))
            if flow.get("backflow"):
                conditions.update(("forward_flux","reverse_flux"))
            if flow.get("pressure_drop"):
                conditions.update(("upstream_pressure","downstream_pressure"))
        return dict(equations=equations,required_observations=sorted(conditions),
            outputs={k:{f:v.get(f) for f in ("definition","unit","source","window")}
                     for k,v in doc["metrics"].items()},
            transient=doc.get("analysis_type")=="transient",axes=plan.get("axes",{}),
            controls=[v["key"] for v in doc.get("controls",[])])
    except ERRORS as exc:
        return dict(missing=str(exc))


def assess(doc,row,events,scores,history=()):
    """Recompute each decision from this sealed trial and its same-case predecessors."""
    from .fluent_reopen import effective
    original=row
    row=effective(row)
    plan=doc.get("numerical_verification") or {}
    result=dict(status=UNKNOWN,asset=row.get("input_sha256"),observations={},checks={},gaps=[],
                termination=events.get("termination"),reopen=events.get("reopen"),
                paper_scores=scores,grid_independence="NOT_CLAIMED")
    gaps=result["gaps"]
    try:
        require(row["state"]=="CLOSED" and row["exit_code"]==row["active_at_close"]==0
                and row["submissions"]==1 and events["reopen"]=="VERIFIED" and events["save"]=="VERIFIED",
                "verify original terminal and reopened solution")
        rb=row["readback"]
        if row["solver"]=="fluent" and events["termination"]=="LIMIT_UNCONFIRMED":
            require(events.get("reopen_iterations")==rb.get("iteration_evidence")=="MEASURED_ZERO"
                    and rb.get("additional_iterations")==0,"verify independent zero-step read")
            gaps.append("LIMIT_UNCONFIRMED: Fluent reached the iteration limit without confirmed convergence.")
            result["next_action"]=gaps[0]+" Review the iteration trace and stopping criteria. Exclude this trial from scoring and fitting."
            return result
        require(events["termination"] in ("CONVERGED","SOLVER_RETURNED"),"verify native termination")
        from .science_review import evaluate,score_limit
        result["paper_scores"]=evaluate(doc["metrics"],row)
        if result["paper_scores"]!=scores:
            gaps.append("triage findings or inconsistent paper scores")
        if row["solver"]=="comsol":
            from .comsol_java import consistent
            for pair in rb["quantities"].values():
                require(consistent(si.number(pair["computed"]),si.number(pair["reopened"])),
                        "inconsistent native/reopened results")
        require(row["solver"]!="fluent" or (events["termination"]=="CONVERGED"
                and rb.get("iteration_evidence")=="MEASURED_ZERO" and rb.get("additional_iterations")==0),
                "check Fluent convergence and independent zero-step read")
        result["native"]=review_native_convergence(dict(solver={"comsol":"COMSOL","fluent":"Fluent"}[row["solver"]],
            execution="success",termination="converged" if events["termination"]=="CONVERGED" else "unknown",
            termination_log_ref=row.get("terminal_sha256"),configured_criterion=plan.get("solver_criterion"),
            warnings=rb.get("warnings",row.get("returned",{}).get("warnings",[]))))
        from .science_workflow import digest
        from .local_cases import identity
        require(identity(doc)==identity(row),"different case or operation")
        asset=row["input_sha256"]
        result["binding"]=dict(identity=list(identity(row)),solver=row["solver"],job=events.get("job_key"),
             terminal=row.get("terminal_sha256"),plan=row.get("plan_sha256"),readback=digest(rb),
             independent=row.get("independent_sha256"),verification=digest(plan),
             checkpoint=row.get("saved") or {k:v for k,v in rb.items() if k.endswith("sha256")})
        if plan.get("veto") is not False:
            gaps.append("independent numerical review missing or vetoed")
        if not row.get("terminal_sha256") or not row.get("plan_sha256") or not events.get("job_key"):
            gaps.append("missing original terminal, Job or plan digest")
        if row["solver"]=="comsol" and not row.get("independent_sha256"):
            gaps.append("independent reader receipt missing")
        if not text_fields(plan,"regime","review","dataset","solution","version","solver_criterion"):
            gaps.append("bind regime, source version, independent review, solution, dataset and solver criterion")
        if result["native"]["warnings"]:
            gaps.append("review native warnings")
        result["context"]={k:plan.get(k) for k in ("regime","review","dataset","solution","version")}
        if row["solver"]=="fluent":
            plan=flux_signals(plan)
            if row.get("study_decision") and asset not in plan.get("builds",{}):
                from .fluent_settings import study_build
                try:
                    plan=study_build(plan,row)
                except (ImportError,OSError,RuntimeError) as exc:
                    raise ValueError("unavailable compiled study settings") from exc
            if "scheme_trial" in row:
                from .fluent_scheme import reopened
                try:
                    plan,result["scheme_receipt"]=reopened(plan,row)
                except (ImportError,OSError,RuntimeError) as exc:
                    raise ValueError("unavailable scheme evidence") from exc
        def saved_faces():
            from .saved_face_review import measured
            try:
                return measured(doc,original,events,result["binding"])
            except (ImportError,OSError,RuntimeError) as exc:
                raise ValueError("unavailable verified saved faces") from exc
        read=read_from(plan,row,result["observations"],saved_faces=saved_faces)
        build=plan.get("builds",{}).get(asset,{})
        result["build"]=build
        inventory=result["inventory"]=requirements(doc)
        equations=result["equations"]=inventory["equations"]
        checks=result["checks"]
        diagnostics=[]
        if "contrast" in row.get("scheme_trial",{}) and history and history[0]["asset"]==row["revision_of"]:
            # Only signed responses on the same baseline. Never count a change
            # of interpolation as a mesh refinement or a convergence certificate.
            for qoi,metric in doc["metrics"].items():
                a,b=history[0]["scores"][qoi],scores[qoi]
                if all(v.get("status") in ("PASS","FAIL") for v in (a,b)):
                    checks["scheme/"+qoi]=dict(axis="scheme",qoi=qoi,status="OBSERVED",
                        parent=row["revision_of"],unit=metric["unit"],
                        delta=si.number(b["actual"])-si.number(a["actual"]))
        for field,spec in doc.get("improvement",{}).get("response_schemes",{}).items():
            qoi=spec["qoi"]
            # Only a matched response is an observation, never a grid certificate.
            change=row.get("scheme_trial",{}).get("change",{})
            item=checks["scheme/"+field]=dict(axis="scheme",qoi=qoi,status=UNKNOWN,
                next_check="Compare to the common parent at unchanged mesh and physical inputs")
            if change.get("field")==field and history and history[0]["asset"]==row["revision_of"]:
                a=history[0]["scores"][qoi]
                b=scores[qoi]
                if all(v.get("status") in ("PASS","FAIL") for v in (a,b)):
                    item.update(status="OBSERVED",parent=row["revision_of"],unit=doc["metrics"][qoi]["unit"],
                                delta=si.number(b["actual"])-si.number(a["actual"]))

        def check(name,spec,fn,*args):
            item=checks[name]=dict(status=UNKNOWN,basis=spec)
            try:
                fn(item,spec,*args)
                if item["status"] in (SUPPORTED,CONFLICT):
                    rule=spec["budget"]
                    require(rule["scope"]==plan["regime"] and rule["target"]==name
                            and text_fields(rule,"review") and rule["source"]!=spec.get("score_source"),
                            "budget does not match the reviewed regime and target")
            except ERRORS as exc:
                item.update(status=UNKNOWN,missing=str(exc))
            if item["status"] not in (SUPPORTED,"OBSERVED"):
                reason=str(item.get("missing") or spec.get("next_check"))
                # A CAS pressure datum, an outlet field and the drop between two
                # taps are three different quantities even when all are in Pa.
                if fn is condition and spec.get("role")=="input" and row["solver"]=="fluent":
                    setting=result["observations"].get(spec.get("effective"),{})
                    if setting.get("field")=="momentum.gauge_pressure":
                        field=result["observations"].get(spec.get("observed"),{})
                        if "effective" in item:
                            item["setting_minus_recipe_pa"]=item["stage_errors"][1]
                            if field.get("selection")==setting["selection"]:
                                item["field_minus_setting_pa"]=item["actual"]-item["effective"]
                        reason+=". Check the reopened outlet face, gauge datum and averaging against the CAS."
                        if plan.get("flow",{}).get("pressure_drop"):
                            reason+=(" Bound pressure-drop uncertainty separately using both frozen tap reports "
                                     "and their common reference.")
                gaps.append(name+": "+reason)
                if item.get("diagnostic"):
                    diagnostics.append(gaps[-1])

        conditions=plan.get("conditions",{})
        if not conditions or not any(c.get("role")=="input" for c in conditions.values()):
            gaps.append("verify a prescribed setting, reviewed recipe and actual field")
        for name,spec in conditions.items():
            check("condition/"+name,spec,condition,read,build,name,row["solver"])
        for key in inventory["required_observations"]:
            if key not in conditions:
                checks["condition/"+key]=dict(status=UNKNOWN,missing="missing local condition or branch")
                gaps.append("missing local condition or branch: "+key)
        if "mass" in equations:
            flow=plan.get("flow",{})
            for key in flow.get("branches",[]):
                if conditions.get(key,{}).get("role")=="response" and flow.get("prescribed_split"):
                    gaps.append("compare prescribed branch distribution: "+key)
            sections=[plan["signals"][conditions[k]["observed"]]["selection"]
                      for k in flow.get("branches",[]) if k in conditions]
            if len(sections)!=len(set(sections)):
                gaps.append("repeated branch selection")
            if flow.get("pressure_drop") and not text_fields(flow,"averaging","pressure_definition"):
                gaps.append("verify pressure planes, pressure type and averaging")
        if "mass" not in equations:
            result["bulk_re"]="NOT_APPLICABLE" if equations else "NOT_RUN"
        balances=plan.get("balances",{})
        if not equations:
            gaps.append("identify governing balances and control volumes")
        for equation in equations:
            if not any(b.get("equation")==equation for b in balances.values()):
                checks.setdefault("balance/"+equation,dict(status=UNKNOWN,missing="missing balance"))
                gaps.append("missing "+equation+" balance")
                if equation=="momentum":
                    diagnostics.append(gaps[-1])
        for name,spec in balances.items():
            def control(out,spec,read):
                for key in [*spec["outward"].values(),spec["storage"],spec["source"]]:
                    if isinstance(key,str):
                        require(plan["signals"][key]["window"]==spec["window"],"different storage/flux windows")
                surfaces=[plan["signals"][key]["selection"] for key in spec["outward"].values()]
                require(len(set(surfaces))==len(surfaces) and set(surfaces)==set(spec["faces"]),
                        "missing or repeated selected face")
                for face,key in spec["outward"].items():
                    signal=plan["signals"][key]
                    require(signal["selection"]==face and signal.get("normal")=="outward"
                            and signal.get("frame")==spec["frame"],"check normals or moving-boundary frame")
                require(not doc.get("analysis_type")=="transient" or spec["regime"]=="transient",
                        "transient storage required")
                require(not plan.get("moving_boundary") or spec["frame"]=="relative_to_boundary",
                        "moving control surface requires relative flux")
                balance(out,spec,read)
            check("balance/"+name,spec,control,read)
        axes={}
        try:
            for axis,key in plan.get("axes",{}).items():
                require(axis in AXES,"unknown refinement axis")
                require(plan["signals"][key].get("factor")==axis,"different measured factor")
                axes[axis]=read(key,plan["signals"][key]["unit"])
        except ERRORS as exc:
            gaps.append("read effective numerical settings: "+str(exc))
        values={k:si.number(s["actual"]) for k,s in scores.items() if s.get("status") in ("PASS","FAIL")}
        sample=result["sample"]=dict(asset=asset,axes=axes,values=values,comparable=not gaps,
               binding=result["binding"],fixed=build.get("fixed"),mesh=build.get("mesh"))
        samples=[]
        for trial in history:
            previous=trial.get("verification",{}).get("sample")
            if previous and previous["binding"]["identity"]==sample["binding"]["identity"] and all(
                    previous["binding"][k]==sample["binding"][k] for k in ("verification","solver")):
                samples.append(previous)
        samples.append(sample)
        for qoi,metric in doc["metrics"].items():
            tests=plan.get("accuracy",{}).get(qoi,{})
            # An asset outside a named series neither fails it nor inherits its
            # certificate. The current QoI still needs its own applicable evidence.
            tests={k:t for k,t in tests.items() if "series" not in t or asset in t["series"]}
            if events["termination"]!="CONVERGED" and not any(
                    t.get("method") in ("analytic","manufactured","reference") or
                    t.get("axis")=="solver" for t in tests.values()):
                gaps.append("bound iterative error for "+qoi+"; solver return alone is inconclusive")
            if not tests:
                gaps.append("estimate numerical error for "+qoi)
                diagnostics.append(gaps[-1])
            for label,spec in tests.items():
                def target(out,spec):
                    require(spec["definition"]==metric["definition"] and
                            spec["window"]==metric.get("window",spec["window"]),"target definition or window changed")
                    series=samples
                    if "series" in spec:
                        series=[s for s in samples if s["asset"] in spec["series"]]
                        require(series and series[-1] is sample,"outside reviewed verification series")
                    accuracy(out,spec,qoi,metric["unit"],series)
                check("accuracy/"+qoi+"/"+label,spec,target)
            if tests and not any(t.get("method") in ("analytic","manufactured","reference","gci")
                    or (t.get("method")=="richardson" and t.get("axis")=="space") for t in tests.values()):
                gaps.append("no independent spatial or total-error estimate for "+qoi)
                diagnostics.append(gaps[-1])
            if doc.get("analysis_type")=="transient" and not any(t.get("axis")=="time" or
                    t.get("method") in ("analytic","manufactured","reference") for t in tests.values()):
                gaps.append("verify internal time discretization for "+qoi)
        for qoi,metric in doc["metrics"].items():
            # Worst-case interval from reviewed bounds only, not statistical confidence.
            spec=plan.get("bounds",{}).get(qoi)
            if not spec:
                continue
            require(text_fields(spec,"total_bound_derivation","correlations","review","source")
                    and spec["unit"]==metric["unit"] and spec["terms"],"justify propagated total bound")
            radius=Decimal(0)
            for key,term in spec["terms"].items():
                item=checks[key]
                bound=si.number(term["bound"])
                require(item["status"]==SUPPORTED and bound>=item["absolute_error"]
                        and term["unit"]==item["unit"] and text_fields(term,"basis"),
                        "unsupported uncertainty component")
                radius+=abs(Decimal(str(si.number(term["sensitivity"]))))*Decimal(str(bound))
            distance=abs(Decimal(str(values[qoi]))-Decimal(str(metric["reference"])))
            sensitive=distance-radius<score_limit(metric)<=distance+radius
            result.setdefault("uncertainty",{})[qoi]=dict(basis=spec,radius=str(radius),score_sensitive=sensitive)
            if sensitive:
                gaps.append("numerical bound spans frozen score boundary: "+qoi)
        if not doc["metrics"] or set(values)!=set(doc["metrics"]):
            gaps.append("incomplete reopened target quantities")
        if diagnostics:
            result["diagnostics"]=diagnostics
        result["status"]=CONFLICT if any(c["status"]==CONFLICT for c in checks.values()) else (
            UNKNOWN if gaps else SUPPORTED)
    except ERRORS as exc:
        gaps.append("missing verification evidence: "+str(exc))
    result["next_action"]=("Check saved fields and source definitions first. "+gaps[0]) if gaps else "Compare frozen paper scores"
    return result


def supported(report):
    return "verification" not in report or (report.get("verification") or {}).get("status")==SUPPORTED


def record(doc,report,row,trial,out):
    if "verification_sha256" not in report.get("binding",{}):
        return
    evidence=assess(doc,row,trial["events"],trial["scores"],out["history"])
    plan=doc.get("numerical_verification") or {}
    from .science_workflow import digest
    if digest(plan)!=report["binding"]["verification_sha256"]:
        evidence.update(status=UNKNOWN,next_action="restore frozen numerical plan")
        evidence["gaps"].append(evidence["next_action"])
    proposal=experiment(plan,trial["asset"])
    if row.get("scheme_trial"):
        proposal=row["scheme_trial"]["experiment"]
    if proposal:
        evidence["experiment"]=proposal
    prior=(out.get("best") or {}).get("verification",{}).get("checks",{})
    worse=[key for key,c in evidence["checks"].items() if key.startswith(("balance/","condition/"))
           and "absolute_error" in prior.get(key,{}) and "absolute_error" in c
           and c["absolute_error"]>prior[key]["absolute_error"]]
    if worse and evidence["status"]==SUPPORTED and not text_fields(proposal,"tradeoff","review"):
        evidence["status"]=UNKNOWN
        evidence["next_action"]="Explain worsening implementation or balance: "+", ".join(worse)
        evidence["gaps"].append(evidence["next_action"])
    trial["verification"]=out["verification"]=evidence
    out.setdefault("verification_progress",[]).append(dict(asset=trial["asset"],status=evidence["status"],
        gaps=evidence["gaps"],sample=evidence.get("sample")))
    if evidence["status"]!=SUPPORTED and trial.get("decision")!="INVALID":
        trial["decision"]="REVERT" if evidence["status"]==CONFLICT else "VERIFY"


def experiment(plan,stamp):
    if isinstance(plan,dict) and isinstance(plan.get("experiments"),dict):
        proposal=plan["experiments"].get(stamp)
        if isinstance(proposal,dict):
            return proposal
    return {}


def _reviewed(proposal):
    return (proposal.get("veto") is False
            and text_fields(proposal,"hypothesis","alternative","prediction","falsifier","review","source")
            and not proposal["prediction"].strip().startswith("Resolve observed discrepancy:")
            and proposal["falsifier"].strip()!="Unresolved discrepancy or invalid reopened result"
            and proposal["hypothesis"].strip()!=proposal["alternative"].strip())


def diagnostic_candidate(plan,stamp,item,verification,*,history=()):
    """A frozen physical hypothesis can inform evidence collection. Never a release or a fit."""
    proposal=experiment(plan,stamp)
    domain=item.get("domain")
    axes={"geometry":"geometry","material":"material","flow":"boundary","thermal":"boundary"}
    if (not history or not verification or history[-1].get("verification")!=verification
            or verification.get("status")!=UNKNOWN or plan.get("veto") is not False
            or domain not in axes or proposal.get("domain")!=domain or proposal.get("axis")!=axes[domain]
            or not _reviewed(proposal) or not text_fields(proposal,"qoi","addresses")
            or item.get("origin")!="NEW_FROM_PAPER" or not text_fields(item,"source","parent_sha256","sha256")
            or item["sha256"]!=stamp or item["parent_sha256"]!=history[0].get("asset")
            or any(t.get("asset")==stamp for t in history)):
        return False
    from .science_workflow import digest
    binding=verification.get("binding",{})
    if binding.get("verification")!=digest(plan):
        return False
    if _limited(history[0],history[0]):
        # A later observation can inform a read-only question, never a parent delta.
        return _limit_history(plan,history,proposal["qoi"])
    for trial in (history[0],history[-1]):
        evidence=trial.get("verification") or {}
        sample=evidence.get("sample",{})
        if (trial.get("reason") or trial.get("decision") in ("INVALID","HOLD","SUPERSEDED")
                or evidence.get("reopen")!="VERIFIED" or evidence.get("asset")!=trial.get("asset")
                or sample.get("asset")!=trial.get("asset") or proposal["qoi"] not in sample.get("values",{})
                or any(not binding.get(k) or evidence.get("binding",{}).get(k)!=binding[k]
                       for k in ("identity","solver","verification"))):
            return False
    return True


def _limited(trial, parent):
    """A sealed attempt without a score or a sample, in this same Fluent series."""
    events=trial.get("events",{})
    job=events.get("job_key")
    origin=parent.get("events",{}).get("job_key")
    evidence=trial.get("verification") or {}
    return (trial.get("reason")=="LIMIT_UNCONFIRMED" and trial.get("decision")=="INVALID"
            and "residuals" not in trial and not evidence.get("sample")
            and evidence.get("termination")==events.get("termination")=="LIMIT_UNCONFIRMED"
            and events.get("iteration_source")=="session-v1" and events.get("reopen_iterations")=="MEASURED_ZERO"
            and events.get("save")==events.get("reopen")=="VERIFIED"
            and job and origin and job[:5]==origin[:5] and job[-1]==trial["asset"])


def prior_observation(doc,history):
    """Look past audited Fluent limits for diagnosis only. Never transfer a sample or a verdict."""
    if len(history)<2 or history[-1].get("reason")!="LIMIT_UNCONFIRMED":
        return
    from .science_workflow import digest
    from .local_cases import identity
    try:
        origin=history[0]["events"]["job_key"]
        if len(origin)!=8 or origin[4]!="fluent":
            return
        for trial in reversed(history):
            if _limited(trial,history[0]):
                continue
            if trial is history[-1] or trial.get("reason") or trial["decision"] not in ("KEEP","VERIFY","REVERT"):
                return
            events=trial["events"]
            evidence=trial["verification"]
            binding=evidence["binding"]
            job=events["job_key"]
            sample=evidence["sample"]
            if (len(job)==8 and job[:5]==origin[:5] and job==binding["job"] and binding["terminal"]
                    and binding["identity"]==list(identity(doc)) and binding["solver"]=="fluent"
                    and binding["verification"]==digest(doc["numerical_verification"])
                    and sample["binding"]==binding and sample["asset"]==job[-1]==trial["asset"]==evidence["asset"]
                    and events["termination"]==evidence["termination"]=="CONVERGED"
                    and events["save"]==events["reopen"]==evidence["reopen"]=="VERIFIED"
                    and events["reopen_iterations"]=="MEASURED_ZERO"):
                return trial
            return
    except ERRORS:
        return


def sibling_gap(plan,stamp,item,history):
    """Recover only a pending numerical question, never a certificate or a fit."""
    proposal=experiment(plan,stamp)
    axis=proposal.get("axis")
    address=proposal.get("addresses")
    if (len(history)<2 or item.get("domain")!="numerics" or axis not in NUMERICAL
            or proposal.get("domain","numerics")!="numerics" or item.get("sha256")!=stamp
            or not isinstance(address,str)):
        return False
    parts=address.split("/",2)
    if len(parts)!=3 or parts[0]!="accuracy" or parts[1]!=proposal.get("qoi"):
        return False
    spec=plan.get("accuracy",{}).get(parts[1],{}).get(parts[2],{})
    parent=item.get("parent_sha256")
    series=spec.get("series",[])
    if (not parent or history[0]["asset"]!=parent or spec.get("axis")!=axis
            or not isinstance(series,list) or not series or series[0]!=parent or stamp not in series):
        return False
    from .science_workflow import digest
    first=history[0].get("verification") or {}
    binding=first.get("binding",{})
    if binding.get("verification")!=digest(plan):
        return False
    for index,trial in enumerate(history):
        evidence=trial.get("verification") or {}
        asset=trial["asset"]
        if index and asset!=stamp and asset not in series and _limited(trial,history[0]):
            continue
        current=evidence.get("binding",{})
        if (asset==stamp or trial.get("reason") or trial.get("decision") in ("INVALID","HOLD","SUPERSEDED")
                or evidence.get("asset")!=asset or evidence.get("reopen")!="VERIFIED"
                or evidence.get("status")!=UNKNOWN or evidence.get("sample",{}).get("asset")!=asset
                or any(not current.get(k) or current[k]!=binding.get(k)
                       for k in ("identity","solver","verification"))):
            return False
        if index and (asset in series or address in evidence["checks"]):
            return False
    check=first["checks"].get(address,{})
    return check.get("status")==UNKNOWN and check.get("axis")==axis


def _limit_history(plan,history,qoi):
    """Check each attempt on its own asset. A limit has no scientific sample."""
    from .science_workflow import digest
    from .local_cases import identity
    first=history[0]
    if not _limited(first,first):
        return False
    origin=first["events"]["job_key"]
    if len(origin)!=8 or origin[4]!="fluent":
        return False
    expected=list(identity(dict(paper=origin[1],case_id=origin[2],operation_id=origin[3])))
    pin=digest(plan)
    for trial in history:
        evidence=trial.get("verification") or {}
        asset=trial["asset"]
        if (evidence.get("asset")!=asset or evidence.get("status")!=UNKNOWN
                or evidence.get("reopen")!="VERIFIED"):
            return False
        if _limited(trial,first):
            if any(s.get("status") in ("PASS","FAIL") for s in trial.get("scores",{}).values()):
                return False
            continue
        events=trial.get("events",{})
        job=events.get("job_key")
        binding=evidence.get("binding") or {}
        sample=evidence.get("sample") or {}
        if (trial.get("reason") or trial.get("decision")!="VERIFY"
                or events.get("termination")!="CONVERGED" or evidence.get("termination")!="CONVERGED"
                or events.get("reopen_iterations")!="MEASURED_ZERO"
                or events.get("save")!="VERIFIED" or events.get("reopen")!="VERIFIED"
                or not job or len(job)!=8 or job[:5]!=origin[:5] or job[-1]!=asset
                or binding.get("job")!=job or binding.get("solver")!=job[4]
                or not binding.get("terminal") or binding.get("verification")!=pin
                or binding.get("identity")!=expected
                or sample.get("binding")!=binding or sample.get("asset")!=asset
                or qoi not in sample.get("values",{})):
            return False
    return True


def _initial_limit_option(plan,stamp,item,proposal,history,input_pins=None):
    """Review an independent numerical question without inventing a parent response."""
    axis=proposal["axis"]
    qoi=proposal.get("qoi")
    parts=proposal["addresses"].split("/",2)
    if (axis not in NUMERICAL-{"sampling","quadrature"} or proposal.get("domain","numerics")!="numerics"
            or item.get("origin")!="NEW_FROM_PAPER" or not text_fields(item,"source")
            or len(parts)!=3 or parts[:2]!=["accuracy",qoi] or not qoi):
        return False
    parent=history[0]["asset"]
    spec=plan.get("accuracy",{}).get(qoi,{}).get(parts[2],{})
    series=spec.get("series")
    if (spec.get("axis")!=axis or not isinstance(series,list) or not series
            or series[0]!=parent or stamp not in series):
        return False
    if not _limit_history(plan,history,qoi) or any(
            t["asset"] in series or proposal["addresses"] in t["verification"]["checks"] for t in history[1:]):
        return False
    builds=plan.get("builds",{})
    a,b=builds.get(parent,{}),builds.get(stamp,{})
    mesh_change=axis in ("space","local_mesh","wall_mesh")
    if (not a.get("fixed") or a["fixed"]!=b.get("fixed") or not a.get("mesh") or not b.get("mesh")
            or (a["mesh"]!=b["mesh"])!=mesh_change):
        return False
    from .fluent_settings import same_inputs
    try:
        return same_inputs(plan,item,input_pins)
    except ERRORS+(OSError,ImportError,RuntimeError):
        return False


def _geometry_review(history):
    """Optional sensitivity gaps can inform a geometry review, never certify a comparison."""
    for trial in history:
        v=trial.get("verification") or {}
        if (v.get("status") not in (SUPPORTED,UNKNOWN) or v.get("termination")!="CONVERGED"
                or v.get("reopen")!="VERIFIED" or trial.get("decision") in ("INVALID","HOLD","SUPERSEDED")
                or trial.get("reason") or not v.get("sample")):
            return False
        pending=set(v.get("gaps",()))-set(v.get("diagnostics",()))
        for key,c in v["checks"].items():
            # A field response may differ from the imposed value. A contradictory
            # prescription, recipe or effective setting is a different problem.
            if c.get("role")=="input" and c.get("diagnostic"):
                errors=c.get("stage_errors",())
                if len(errors)<3 or any(errors[:3]):
                    return False
            if not key.startswith("accuracy/") or c.get("method")!="sensitivity":
                continue
            missing=c.get("missing")
            if (missing=="need comparable observations" or
                    (missing=="unverified operating conditions or balance"
                     and c.get("classification")=="SENSITIVITY")):
                pending.discard(key+": "+missing)
        if pending:
            return False
    return True


def permitted(plan,stamp,item,verification,*,history=(),prepared_metrics=(),input_pins=None):
    """An untrusted trial cannot license a fit. Use separately reviewed, frozen experiments."""
    if not verification:
        return not (history and plan)
    proposal=experiment(plan,stamp)
    if not isinstance(plan,dict) or plan.get("veto") is not False or proposal.get("veto") is True:
        return False
    # A verified cap consumes its asset and time, but supplies no observation.
    # Keep the complete attempt list for vetoes and review. Only an independent
    # numerical question can use the preceding valid evidence for eligibility.
    independent=(history and prepared_metrics and history[0].get("reason")=="LIMIT_UNCONFIRMED"
                 and verification.get("status")==UNKNOWN
                 and proposal.get("addresses") not in verification.get("checks",{}))
    if independent or (history and history[-1].get("reason")=="LIMIT_UNCONFIRMED"):
        if (history[-1].get("verification")!=verification or item.get("domain")!="numerics"
                or item.get("parent_sha256")!=history[0]["asset"] or item.get("sha256")!=stamp
                or any(t["asset"]==stamp for t in history) or not _reviewed(proposal)
                or proposal.get("axis") not in NUMERICAL|{"geometry","scheme"}
                or not text_fields(proposal,"addresses")):
            return False
        if independent:
            return (proposal.get("qoi") in prepared_metrics
                    and _initial_limit_option(plan,stamp,item,proposal,history,input_pins))
        address=proposal["addresses"].split("/",2)
        series=()
        if len(address)==3 and address[0]=="accuracy":
            series=plan.get("accuracy",{}).get(address[1],{}).get(address[2],{}).get("series",())
        if not isinstance(series,(list,tuple)):
            return False
        while len(history)>1 and _limited(history[-1],history[0]):
            if history[-1]["asset"] in series:
                return False
            history=history[:-1]
        verification=history[-1].get("verification") or {}
        from .science_workflow import digest
        if (history[-1].get("reason") or history[-1].get("decision") in ("INVALID","HOLD","SUPERSEDED")
                or verification.get("reopen")!="VERIFIED" or verification.get("termination")!="CONVERGED"
                or verification.get("binding",{}).get("verification")!=digest(plan)
                or verification.get("sample",{}).get("asset")!=history[-1]["asset"]):
            return False
    if verification["status"]==SUPPORTED and not proposal:
        return True
    if not _reviewed(proposal):
        return False
    if item["domain"]=="numerics" and proposal.get("axis")=="geometry" and not text_fields(proposal,"fixed_contour"):
        return False
    if item["domain"]=="numerics" and proposal.get("axis")=="scheme":
        check=verification["checks"].get(proposal.get("addresses"),{})
        return check.get("axis")=="scheme" and check.get("qoi")==proposal.get("qoi") and check.get("status")==UNKNOWN
    if verification["status"]==SUPPORTED:
        return proposal.get("axis") in AXES
    if (prepared_metrics and item.get("domain")=="geometry" and proposal.get("qoi") in prepared_metrics
            and proposal.get("addresses") not in verification["checks"]
            and diagnostic_candidate(plan,stamp,item,verification,history=history)
            and _geometry_review(history)):
        return True
    # A missing budget does not invalidate a measured response. Let the
    # independent reviewer consider a frozen numerical experiment even when
    # its question isn't a failed check on the most recent mesh.
    if (verification["status"]==UNKNOWN and verification.get("diagnostics")==verification.get("gaps")
            and verification.get("diagnostics") and history and history[-1].get("verification")==verification
            and text_fields(proposal,"addresses") and proposal["addresses"] not in verification["checks"]
            and prepared_metrics and proposal.get("qoi") in prepared_metrics
            and item.get("domain")=="numerics" and proposal.get("axis") in NUMERICAL
            and item.get("parent_sha256")==history[0]["asset"] and item.get("sha256")==stamp
            and not any(t["asset"]==stamp for t in history)
            and verification.get("termination")=="CONVERGED" and verification.get("reopen")=="VERIFIED"
            and verification.get("sample",{}).get("asset")==history[-1]["asset"]):
        from .science_workflow import digest
        if verification["binding"]["verification"]==digest(plan):
            return True
    if proposal.get("addresses") not in verification["checks"]:
        return bool(history and history[-1].get("verification")==verification
                    and sibling_gap(plan,stamp,item,history))
    if verification["checks"][proposal["addresses"]]["status"] not in (UNKNOWN,CONFLICT):
        return False
    if item["domain"]=="numerics" and proposal.get("axis") in NUMERICAL:
        test=verification["checks"][proposal["addresses"]]
        return (test.get("axis") or test.get("basis",{}).get("axis") or proposal["axis"])==proposal["axis"]
    if item["domain"]=="numerics" and proposal.get("axis")=="geometry":
        return (text_fields(proposal,"fixed_contour") and
                verification["checks"][proposal["addresses"]].get("axis") not in NUMERICAL)
    defect=verification["checks"].get(proposal.get("defect"),{})
    return (item["domain"] in ("geometry","flow","thermal","metric","material")
            and defect.get("status")==CONFLICT and defect.get("role")=="input"
            and text_fields(proposal,"documented_correction")
            and proposal.get("axis") in ("boundary","geometry","material","sampling"))


def archive_matches(doc,base,rows,verification):
    """Ignore status labels. Rebuild the selected proof from the submitted plan and ledger."""
    from pathlib import Path
    from . import science_workflow as wf, local_cases, improve_case, assumption_search
    try:
        root=Path(base["folder"]).parent.parent
        key=wf.digest(list(local_cases.identity(base)[:2]))[:24]
        pin=wf.read(root/".paper2simu-science"/key/"submitted.json")
        if (wf.digest(pin)!=base["science_snapshot_sha256"] or pin["metrics"]!=doc["metrics"]
                or pin["verification_sha256"]!=wf.digest(doc["numerical_verification"])):
            return False
        out=dict(history=[],best=None)
        for row in [base,*rows]:
            trial,error=improve_case.assess(doc,row,{})
            record(doc,dict(binding=pin),row,trial,out)
            out["history"].append(trial)
            if not error and assumption_search.retain(out["best"],trial):
                out["best"]=trial
        return (not error and supported(trial) and trial["verification"]==verification
                and all(s["status"]=="PASS" for s in trial["scores"].values()))
    except ERRORS+(OSError,):
        return False
