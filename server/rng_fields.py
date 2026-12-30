"""Reduce saved, steady channel measurements for read-only review. No user expressions run."""
import json
import re

from . import rng_eta, rng_native
from .comsol_java import consistent
from .managed_job import require
from .scientific_readback import number


def _same(a, b):
    # Existing CSV round-trip tolerance for equivalent reductions, not a physics budget.
    require(consistent(number(a), number(b)), "inconsistent saved-field reduction")


def _reports(params, quantities, bindings, geometry, fields):
    specs = rng_native.signals(params)
    raw = {k for k, spec in specs.items() if spec["source"] != "NativeRecipe/derived"}
    nodes = bindings["orig"+str(len(raw))]
    more = bindings["further"]
    sol = geometry["data"]
    require(re.fullmatch(r"sol[0-9]+", sol) and sol == more["solution"] and
            geometry["datasetType"] == "Solution" and geometry["solType"] == "Stationary"
            and geometry["solEmpty"] is False and set(nodes) == set(more["direct"]) == raw
            and set(specs) == set(quantities), "changed report inventory or solution")
    values = {}
    for name, spec in specs.items():
        pair = quantities[name]
        v = values[name] = number(pair["reopened"])
        _same(v, pair["computed"])
        require(pair.get("unit", spec["unit"]) == spec["unit"], "changed reader unit")
        if name in raw:
            node = nodes[name]
            require(node["dataset"] == "rngData" and node["solution"] == sol and
                    node["type"] == spec["source"].split("/")[1] and node["expr"] == [spec["expression"]]
                    and node["entities"] == geometry["sels"][spec["selection"]]
                    and node.get("unit", spec["unit"]) == spec["unit"]
                    and number(more["direct"][name]) == v, "changed native report: "+name)
    for repeat in (fields["checkplanes"]["pressure"], fields["reconfirm"]["verified_values"]):
        for name, (kind, data, faces, value) in repeat.items():
            node = nodes[name]
            require((kind, data, faces) == (node["type"], node["dataset"], node["entities"])
                    and number(value) == values[name], "changed repeat observation")
    source = rng_native.render(params)
    expressions = more["expressions"]
    require({"rngStatic","rngMuEff","rngS2","rngR","rngG","rngHeat","rngRwall"} <= expressions.keys()
            and all('{' + json.dumps(k) + ',' + json.dumps(v) + '}' in source
                    for k, v in expressions.items()), "changed field definition")
    rng_eta.verify(quantities)
    v = values
    for key, value in (("energyInOutward", v["inConduction"]-v["enthalpyIn"]),
                       ("energyOut", v["outConduction"]+v["enthalpyOut"]),
                       ("jointOutward", -v["jointPower"]), ("dpTotal", v["pressIn"]-v["pressExit"]),
                       ("bodyDarcy", 4*v["bodyFanning"]),
                       ("channelResistance", (v["peakBase"]-v["temperatureIn"])/v["heatedPower"])):
        _same(v[key], value)
    if "postReactionX" in v:
        _same(v["postReactionX"], v["postPressureX"]+v["postViscousX"])
    return v, dict(direct=len(raw), derived=len(v)-len(raw), total=len(v))


def _probes(sides, sels, singles, settings):
    evaluator, tags = settings["evaluator"], settings["wallbranches"]["probes"]
    exprs = dict(Strain="sqrt(abs(rngS2))", Production="rngG", Correction="rngR")
    result = {}
    for region in ("rngInlet","rngWall"):
        p = singles[region]
        faces = sels[region]
        up = [f for f in faces if sides[f] == "up"]
        mask = "||".join("dom=="+str(f) for f in up)
        expected = [f"if({mask},up({e}),down({e}))" if 0 < len(up) < len(faces) else
                    f"{sides[faces[0]]}({e})" for e in exprs.values()]
        require(p["faces"] == faces and p["original"] == list(exprs.values())
                and p["fluid_side"] == expected, "changed probe faces or orientation")
        for name, expr in zip(exprs, expected):
            for kind, op in (("minimum","MinSurface"),("maximum","MaxSurface")):
                tag = region+name+kind
                node = tags[tag]
                operator = evaluator["operators"][op]
                require(node["expr"] == exprs[name] and node["type"] == kind
                        and node["points"] == operator["points"] == "integration"
                        and node["intorder"] == operator["intorder"] == evaluator["probe"]
                        and "d(comp1." in p["original_"+op][exprs[name]], "unmatched derivative probe")
                result[tag] = number(p["fluid_side_"+op][expr])
            require(result[region+name+"minimum"] <= result[region+name+"maximum"], "reversed extrema")
    return dict(finite=len(result), failed_original=len(result), final_field=result)


def _segments(params, v, fields, geo, data, settings):
    sels, adj = geo["sels"], geo["adj"]
    fluid = set(sels["rngFluid"])
    def domain(face):
        pair = adj[str(face)]
        require(len(pair) == 2 and sorted(i for i in pair if i > 0) == fields["reconfirm"]["sides"][str(face)],
                "changed adjacent domains")
        found = [i for i in pair if i in fluid]
        require(len(found) == 1, "ambiguous fluid side")
        return found[0]

    inlet, section, outlet = (sels[k][0] for k in ("rngInlet","section","rngOutlet"))
    body, tail = domain(inlet), domain(outlet)
    faces = [inlet,section,outlet,*sels["rngWall"],*sels["top"]]
    require(len(faces) == len(set(faces)) and set(data["top"]) == {str(f) for f in sels["top"]}
            and body != tail and len(adj[str(section)]) == 2 and set(adj[str(section)]) == fluid == {body,tail}
            and fields["reconfirm"]["sides"][str(section)] == sorted(fluid)
            and all(len(sels[k]) == 1 for k in ("rngInlet","section","rngOutlet")), "unbound channel sections")
    sides = {f:("up" if adj[str(f)][0] == domain(f) else "down")
             for f in [inlet,outlet,*sels["rngWall"]]}
    area = number(v["areaIn"], True)
    flux, lateral, wall = {}, {}, {}
    for key, face, d, pressure, x in (
        ("in",inlet,body,"pressIn",0), ("bodyExit",section,body,"pressBody",params["bodyL"]),
        ("tailIn",section,tail,"pressBody",params["bodyL"]),
        ("out",outlet,tail,"pressExit",params["bodyL"]+params["tailL"])):
        a = data["axial"][key]
        side = ("up","down")[adj[str(face)].index(d)]
        _same(a["1"], area)
        _same(number(a["x"])/area, x)
        _same(number(a["nx"])/area, -1 if key == "in" else 1)
        if "faces" in fields["checkplanes"]:
            require([[a[t]] for t in ("1","x","nx","ny","nz","rngStatic")] ==
                    fields["checkplanes"]["faces"][str(face)], "changed plane geometry")
        _same(a["rngStatic"]/a["1"], v[pressure])
        _same(a["p"]-a["(2/3)*rngRho*rngK"], a["rngStatic"])
        _same(a["rngRho*u"], params["rngRho"]*a["u"])
        # +x on all cuts. Modified p already includes the isotropic k term.
        flux[key] = (a["rngRho*u"], a["rngRho*u^2"]+a["p"]-a[f"2*rngMuEff*{side}(d(u,x))"],
                     a["rngRho*rngCp*u*(rngTf-rngTin)"]+a[f"-rngKeff*{side}(d(rngFluidRise,x))*1[K]"])
    for i,(a,b) in enumerate((("massInOutward","massOut"), ("momentumInX","momentumOutX"),
                              ("energyInOutward","energyOut"))):
        _same(-flux["in"][i], v[a])
        _same(flux["out"][i], v[b])
    for key, d in (("body",body),("tail",tail)):
        w = data["wall"][key]
        branch = settings["wallbranches"][key]
        faces = [f for f in sels["rngWall"] if domain(f) == d]
        require(faces and faces == branch["faces"] and all(sides[f] == branch["fluid"] for f in faces)
                and (key != "body" or faces == sels["joint"]), "unbound wall segment")
        integral = branch["integral"]
        _same(integral["1"], number(w["1"],True))
        _same(integral["rngDrag*rngUx"], w["rngDrag*rngUx"])
        wall[key] = dict(drag_pa=w["rngDrag*rngUx"]/area)
        for label, expr in (("momentum","rngYp>rngLm"),("heat","rngPr*rngYp>rngLt")):
            part = number(integral[f"if({expr},1,0)"])
            require(0 <= part <= integral["1"], "invalid wall partition")
            wall[key][label+"_upper_fraction"] = part/integral["1"]
        faces = [w]+[data["top"][str(f)] for f in sels["top"] if domain(f) == d]
        lateral[key] = (sum(f["rngRho*rngUn"] for f in faces),
                        sum(f["rngRho*rngUn*u"]+f["p*nx"] for f in faces)+w["rngDrag*rngUx"],
                        -v["jointPower"] if key == "body" else 0)
    _same(data["wall"]["body"]["rngDrag*rngUx"]+data["wall"]["tail"]["rngDrag*rngUx"],v["dragWall"])
    lateral["full"] = [a+b for a,b in zip(lateral["body"],lateral["tail"])]
    balance = {}
    for k,a,b,dp in (("body","in","bodyExit",v["dpBody"]),("tail","tailIn","out",v["dpTotal"]-v["dpBody"]),
                     ("full","in","out",v["dpTotal"])):
        m,f,q = [y-x+z for x,y,z in zip(flux[a],flux[b],lateral[k])]
        balance[k] = dict(mass_kg_s=m,momentum_n=f,energy_w=q,dp_pa=dp,implied_dp_pa=dp+f/area)
    return sides, balance, wall


def summarize(params, quantities, bindings, fields, probes, settings):
    """Treat measurements as supplemental observations, never as missing frozen criteria."""
    try:
        keys = [k for k in fields if re.fullmatch(r"field\d*", k)]
        require(len(keys) == 1, "ambiguous field source")
        data, geo = fields[keys[0]], fields["adj"+keys[0][5:]]
        ctrl = settings["ctrlfull"]
        require(ctrl["solution_tags"] == [geo["data"]] and settings["evaluator"]["nonempty"] is True
                and fields["reconfirm"]["solution_empty"] is False, "unbound saved solution")
        counts = [r[k] for r,k in ((bindings["further"],"feature_count"), (fields["reconfirm"],"numerical_nodes"),
                                     (settings["evaluator"],"nodes")) if k in r]
        require(len(set(counts)) <= 1 and all(r.get("remaining_transient_node",False) is False for r in
                (bindings["further"],settings["evaluator"],settings["wallbranches"],probes["singles"]))
                and fields["reconfirm"].get("transient_tag_remains",False) is False, "changed evaluator tree")
        for ids in geo["sels"].values():
            require(ids and all(type(i) is int and i>0 for i in ids) and len(set(ids)) == len(ids),
                    "invalid native selection")
        v, matched = _reports(params, quantities, bindings, geo, fields)
        sides, balance, wall = _segments(params, v, fields, geo, data, settings)
        probe = _probes(sides, geo["sels"], probes["singles"], settings)
        if "epsilon" in bindings["further"]:
            eps = bindings["further"]["epsilon"]
            side = sides[geo["sels"]["rngInlet"][0]]
            _same(eps["u*rngEin"], v["epsFeed"])
            _same(eps[f"u*rngE-rngD*rngE*{side}(d(rngZ,x))"], v["epsFlux"])
            _same(eps["u*rngE"] + eps[f"-rngD*rngE*{side}(d(rngZ,x))"], v["epsFlux"])
        for name, expr, key in (("heater","rngLoad","heatedPower"),("interfaceIntegral","rngHeat","jointPower"),
                                ("interfaceIntegral","1","jointArea")):
            _same(data[name][expr], v[key])
        avg = data["interfaceStats"]["AvSurface"]
        jump, rise = number(avg["rngTs-rngTf"]), number(avg["rngTf-rngTin"])
        _same(jump+rise, avg["rngTs-rngTin"])
        _same(avg["rngTs-rngTin"]+params["rngTin"], v["jointTemperature"])
        power = number(v["heatedPower"],True)
        version = re.search(r"COMSOL Multiphysics (\d+\.\d+).*?:\s*(\d+)\)",ctrl["saved_version"])
        if "stationary" in settings["wallbranches"]:
            _same(float(settings["wallbranches"]["stationary"]["stol"]), ctrl["tolerance"])
        context = dict(dataset="rngData",solution=geo["data"],stationary_tolerance=number(ctrl["tolerance"],True),
                       software_version=version[1]+" build "+version[2] if version else "UNKNOWN")
        result = dict(context=context,matched=matched,balance=balance,wall=wall,probes=probe,
                      thermal=dict(power_w=power,jump_k_per_w=jump/power,fluid_k_per_w=rise/power,
                                   inlet_offset_k_per_w=(params["rngTin"]-v["temperatureIn"])/power,
                                   peak_minus_joint_k_per_w=(v["peakBase"]-v["jointTemperature"])/power),
                      epsilon=dict(flux_minus_feed_m5_s4=v["epsFlux"]-v["epsFeed"]),
                      limitations=["Final field only. No recovered iteration history or termination certificate.",
                                   "Surface integrals, not native discrete balances. Internal traces can differ.",
                                   "No whole-device power normalization or numerical error bound."])
        json.dumps(result,allow_nan=False)
        return result
    except (KeyError, IndexError, TypeError, ArithmeticError, AttributeError) as exc:
        raise ValueError("incomplete saved-field evidence") from exc
