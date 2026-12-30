"""Render the steady constant-density OpenFOAM Foundation v12 RNG bulk equations.

No model, license or runner is opened. The ordinary managed recipe remains the
only COMSOL entry. See docs/rng-closure.md for the matching-surface contract.
"""
import argparse
from pathlib import Path

BUILD = "/*p2s:rng-build*/"
CHECK = "/*p2s:rng-verify*/"
MODEL = "/*p2s:of12-rng-bulk-v1*/"

# Named SI expressions in dependency order. S2 = grad(U) : dev(2 symm grad(U)).
BULK = {
    "rngK": "rngK0*exp(rngQ)",
    "rngE": "rngE0*exp(rngZ)",
    "rngS2": ("2*(d(u,x)^2+d(v,y)^2+d(w,z)^2)"
              "+(d(u,y)+d(v,x))^2+(d(u,z)+d(w,x))^2+(d(v,z)+d(w,y))^2"
              "-(2/3)*(d(u,x)+d(v,y)+d(w,z))^2"),
    "rngNut": "0.0845*rngK^2/rngE",
    "rngEta": "sqrt(abs(rngS2))*rngK/rngE",
    "rngR": "rngEta*(1-rngEta/4.38)/(1+0.012*rngEta^3)",
    "rngG": "rngNut*rngS2",
    "rngSk": "rngG-rngE",
    "rngSe": "((1.42-rngR)*rngG-1.68*rngE)*rngE/rngK",
    "rngD": "rngMu/rngRho+rngNut/0.71942",
    "rngMuEff": "rngMu+rngRho*rngNut",
    "rngStatic": "p-(2/3)*rngRho*rngK",
}


def transport(field, scale, source):
    # -div(D exp(q) grad(q)) = S/K0 - exp(q) U.grad(q).
    advection = "+".join(f"{v}*d({field},{x})" for v, x in zip("uvw", "xyz"))
    return {"da": "0", "c": f"rngD*exp({field})/1[m^2/s]",
            "f": f"({source}/{scale}-exp({field})*({advection}))/1[m^2/s]"}


def specific_variables():
    """Rates in the incompressible limit of Foundation v12 RNGkEpsilon.C, lines 276–338.

    Keep log arguments dimensionless. A reciprocal branch evaluates R without
    forming a large eta or eta cubed. At zero strain both G and R*G have zero
    velocity derivative. Neither a floor nor a frozen Jacobian is needed.
    """
    return dict(
        rngS2="(2/3)*((d(u,x)-d(v,y))^2+(d(v,y)-d(w,z))^2+(d(w,z)-d(u,x))^2)"
              "+(d(u,y)+d(v,x))^2+(d(u,z)+d(w,x))^2+(d(v,z)+d(w,y))^2",
        rngLogTime="log(rngK0/1[m^2/s^2])-log(rngE0/1[m^2/s^3])+rngQ-rngZ",
        rngNut="exp(log(0.0845)+log(rngK0/1[m^2/s^2])+rngQ+rngLogTime)*1[m^2/s]",
        rngLogEta="if(rngS2>0,rngLogTime+0.5*log(rngS2*1[s^2]),0)",
        rngEtaSmall="if(rngLogEta>0,exp(-rngLogEta),exp(rngLogEta))",
        rngR="if(rngS2>0,if(rngLogEta>0,rngEtaSmall*(rngEtaSmall-1/4.38)/(rngEtaSmall^3+0.012),"
             "rngEtaSmall*(1-rngEtaSmall/4.38)/(1+0.012*rngEtaSmall^3)),0)",
        rngRateG="if(rngS2>0,exp(log(0.0845)+rngLogTime+log(rngS2*1[s^2]))/1[s],0[1/s])",
        rngRateE="exp(-rngLogTime)/1[s]")


def specific_transport(field):
    """Divide the strong equation by the positive transported quantity a=a0*exp(q).

    div(D grad(a))/a = div(D grad(q)) + D |grad(q)|² even for variable D.
    This changes the discrete weighting. Normalize the flux boundary too.
    """
    if field not in ("rngQ", "rngZ"):
        raise ValueError("unknown RNG log field")
    source = "rngRateG-rngRateE" if field == "rngQ" else "(1.42-rngR)*rngRateG-1.68*rngRateE"
    gradient = "+".join(f"d({field},{x})^2" for x in "xyz")
    advection = "+".join(f"{v}*d({field},{x})" for v, x in zip("uvw", "xyz"))
    return {"da": "0", "c": "rngD/1[m^2/s]",
            "f": f"({source}+rngD*({gradient})-({advection}))/1[m^2/s]"}


def blocks(thermal):
    common = ['{', 'var rngC=m.component("comp1");']
    build = common + ['rngC.variable().create("rngVars");',
                      'rngC.variable("rngVars").selection().named("rngFluid");']
    check = common.copy()

    def assign(obj, key, value, getter="getString"):
        build.append(f'{obj}.set("{key}","{value}");')
        check.append(f'if (!"{value}".equals({obj}.{getter}("{key}"))) '
                     f'throw new IllegalStateException("RNG {key} mismatch");')

    expressions = dict(BULK)
    if thermal:
        expressions["rngKeff"] = "rngKf+rngRho*rngCp*rngNut/rngPrt"
    for key, value in expressions.items():
        assign('rngC.variable("rngVars")', key, value, "get")
    for tag, field, scale, source, prefix in (
            ("rngk", "rngQ", "rngK0", "rngSk", "rngK"),
            ("rnge", "rngZ", "rngE0", "rngSe", "rngE")):
        build.append(f'rngC.physics().create("{tag}","CoefficientFormPDE","geom1");')
        definition = f'var {tag}=rngC.physics("{tag}");'
        build.append(definition)
        check.append(definition)
        build.append(f'{tag}.field("dimensionless").field("{field}");')
        build.append(f'{tag}.selection().named("rngFluid");')
        check.append(f'if (!"{field}".equals({tag}.field("dimensionless").field())) '
                     'throw new IllegalStateException("RNG field mismatch");')
        for key, value in transport(field, scale, source).items():
            assign(f'{tag}.feature("cfeq1")', key, value)
        for name, selection, suffix in (("rin", "rngInlet", "in"), ("rw", "rngWall", "w")):
            build.extend([f'{tag}.create("{name}","DirichletBoundary",2);',
                          f'{tag}.feature("{name}").selection().named("{selection}");'])
            assign(f'{tag}.feature("{name}")', "r", f"log({prefix}{suffix}/{scale})")
        for obj, selection in ((tag, "rngFluid"), (f'{tag}.feature("rin")', "rngInlet"),
                               (f'{tag}.feature("rw")', "rngWall")):
            check.append(f'if ({obj}.selection().entities().length==0 || '
                         f'!java.util.Arrays.equals({obj}.selection().entities(),'
                         f'rngC.selection("{selection}").entities())) '
                         'throw new IllegalStateException("RNG domain/boundary mismatch");')
    fp = 'rngC.physics("spf").feature("fp1")'
    for name, value in (("rho", "rngRho"), ("mu", "rngMuEff")):
        assign(fp, name+"_mat", "userdef")
        assign(fp, name, value)
    if thermal:
        fluid = 'rngC.physics("ht").feature("fluid1")'
        assign(fluid, "k_mat", "userdef")
        assign(fluid, "k", "rngKeff")
    return tuple("\n".join(lines + ["}"]) for lines in (build, check))


def render(template, thermal=False):
    if (template.count(BUILD) != 1 or template.count(CHECK) != 1 or MODEL in template
            or not 0 <= template.find("void build(") < template.index(BUILD)
            < template.find("void verifyTree(") < template.index(CHECK)):
        raise ValueError("expected build and verifyTree insertion points in a fresh recipe")
    build, check = blocks(thermal)
    return template.replace(BUILD, MODEL + "\n" + build).replace(CHECK, check)


def choose(routes):
    """Rank reviewed findings. No finding here can grant permission to execute."""
    unresolved = None
    for name in ("comsol-equations", "openfoam", "fluent", "sst"):
        if name == "sst" and unresolved:
            return unresolved
        row = routes.get(name, {})
        sourced = isinstance(row.get("source"), str) and row["source"].strip()
        if sourced and row.get("unavailable") is True:
            continue
        if not sourced or not all(row.get(key) is True for key in ("scope", "version", "adapter")):
            if name != "sst":
                unresolved = unresolved or "investigate:" + name
                continue
            return "investigate:" + name
        if name == "comsol-equations":
            if "benchmark" not in row:
                # Keep a previously selected native RNG route reproducible.
                # An unbenchmarked conversion is still available ahead of SST.
                unresolved = name
                continue
            ref = row.get("benchmark")
            if isinstance(ref, dict) and ((set(ref)=={"selected_case"} and ref["selected_case"])
                                          or ref=={"mode":"held-out"}):
                return name
            if not isinstance(ref, dict) or not all(ref.get(k) for k in (
                    "task", "task_sha256", "terminal_sha256", "verification")):
                unresolved = "benchmark"
                continue
        return name
    return "no-supported-route"


def implementation(recipe):
    from . import rng_native
    if recipe.startswith(rng_native.TAG):
        rng_native.verify(recipe)
        return True
    for thermal in (False, True):
        if MODEL in recipe and all(part in recipe for part in blocks(thermal)):
            return thermal
    raise ValueError("missing or changed RNG equations or readback")


def preceding_reference(parent, cases, done, current, name):
    """Resolve a frozen dependency from the current queue's audited journal only."""
    if name not in cases or list(cases).index(name) >= list(cases).index(current):
        raise ValueError("benchmark must precede this case in the frozen selection")
    event = done.get(name, {})
    if (event.get("complete") is not True or event.get("physical_pass") is not True
            or event.get("action") not in ("PASS", "CONDITIONAL_PASS")
            or not event.get("terminal_chain") or not event.get("verification")):
        raise ValueError("no completed independent benchmark evidence in this round")
    case = cases[name]
    return dict(task=str(parent/name/case["task"]), task_sha256=case["task_sha256"],
                terminal_sha256=event["terminal_chain"][-1], verification=event["verification"])


def held_out(doc, thermal):
    """Require a different observable and an independent reference, never a fitting target."""
    from .numerical_verification import text_fields
    from .scientific_readback import number
    plan = doc.get("numerical_verification") or {}
    refs = plan.get("held_out", {})
    if (doc.get("rng_benchmark") or plan.get("veto") is not False
            or not text_fields(plan,"review") or not isinstance(refs,dict)):
        raise ValueError("need independently reviewed held-out validation")
    metrics = doc["metrics"]
    scored = {v.get("key",k) for k,v in metrics.items()} | set(metrics)
    scored.update(s["report"] for v in metrics.values() for s in v.get("inputs",{}).values())
    sources = {v["source"].strip().casefold() for v in metrics.values() if v.get("source")}
    def locator(signal):
        return tuple(signal.get(k) for k in ("expression","selection","window"))
    used = {locator(plan["signals"][k]) for k in scored if k in plan["signals"]}
    required = {"flow","thermal"} if thermal else {"flow"}
    for key, spec in refs.items():
        signal = plan["signals"][key]
        if (spec.get("field") not in ("flow","thermal") or key in scored
                or str(spec.get("reference_source")).strip().casefold() in sources
                or spec.get("method") not in ("analytic","manufactured","reference")
                or not text_fields(spec,"independence","matching_conditions","reference_source","unit","definition")
                or locator(signal) in used
                or not text_fields(signal,"expression","selection","window")
                or signal.get("unit") != spec["unit"] or signal["window"]!=spec.get("window")):
            raise ValueError("independent unscored reference with matching units required")
        used.add(locator(signal))
        number(spec["value"])
        required.discard(spec["field"])
    if required:
        raise ValueError("missing held-out fields: " + ", ".join(sorted(required)))


def check_release(doc, asset, owner):
    """Honor a frozen validation commitment without prescribing one for every study."""
    routes = doc.get("rng_routes", {})
    if not routes:
        # The bound native recipe already identified the conditional route.
        return
    if choose(routes) != "comsol-equations":
        raise ValueError("check the selected route and any declared independent benchmark")
    if "benchmark" not in routes["comsol-equations"]:
        return
    ref = routes["comsol-equations"]["benchmark"]
    if ref == {"mode":"held-out"}:
        held_out(doc, implementation(asset.read_text(encoding="utf-8-sig")))
        return
    if set(ref)=={"selected_case"}:
        ref = getattr(owner, "rng_reference", None)
        if not ref:
            raise ValueError("resolve benchmark through the frozen managed queue")
    verify_benchmark(ref, asset)


def verify_benchmark(ref, asset):
    """Replay the independent managed benchmark, never a flag or a paper score."""
    from . import campaign, managed_workflow, numerical_verification, science_workflow as wf
    from .clinic_approval import sha
    task = Path(ref["task"]).resolve(strict=True)
    if task.parent == asset.parent.resolve() or sha(task) != ref["task_sha256"]:
        raise ValueError("expected a separate frozen benchmark")
    doc = wf.read(task)
    rows = campaign.ledger_rows(task)
    if (doc.get("rng_benchmark") is not True or not rows
            or rows[-1].get("terminal_sha256") != ref["terminal_sha256"]):
        raise ValueError("missing benchmark terminal")
    for row in rows:
        managed_workflow.audit(row, task.parent)
    last = rows[-1]
    code = Path(last["folder"]) / "NativeRecipe.java"
    from . import rng_native
    old=code.read_text(encoding="utf-8-sig")
    new=asset.read_text(encoding="utf-8-sig")
    if (last["solver"] != "comsol" or sha(code) != last["input_sha256"]
            or old.startswith(rng_native.TAG)!=new.startswith(rng_native.TAG)
            or implementation(old)!=implementation(new)):
        raise ValueError("different benchmark closure")
    if new.startswith(rng_native.TAG):
        before,after=rng_native.verify(old),rng_native.verify(new)
        if any(before.get(k)!=after.get(k) for k in
               ("rngCmuW","rngElog","rngKappa","rngPrt","wallLaw","epsilonInlet")):
            raise ValueError("different benchmark wall coefficients")
    accuracy = doc["numerical_verification"]["accuracy"]
    if not doc["metrics"] or not all(any(
            test["method"] in ("analytic", "manufactured", "reference")
            for test in accuracy[qoi].values()) for qoi in doc["metrics"]):
        raise ValueError("benchmark needs independent matched targets")
    if not numerical_verification.archive_matches(doc, rows[0], rows[1:], ref["verification"]):
        raise ValueError("unverified benchmark readback or scores")


def match(routes, plan, asset):
    """Bind the ordered choice to an actual plan. All supported conversions are conditional."""
    route = choose(routes)
    solver = plan["solver"]
    if route in ("comsol-equations", "benchmark") and solver == "comsol":
        implementation(asset.read_text(encoding="utf-8-sig"))
        return "comsol-equations"
    if route == "fluent" and solver == "fluent" and plan.get("viscous") == "rng-ke":
        return route
    if route == "sst" and solver in ("comsol", "fluent") and plan.get("viscous") == "sst":
        if solver == "comsol" and MODEL.encode() in asset.read_bytes():
            raise ValueError("RNG equations cannot stand in for SST")
        return route
    raise ValueError("RNG route needs evidence or a matching native plan: " + route)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("template", type=Path)
    cli.add_argument("recipe", type=Path)
    cli.add_argument("--thermal", action="store_true")
    args = cli.parse_args()
    code = render(args.template.read_text(encoding="utf-8-sig"), args.thermal)
    with args.recipe.open("x", encoding="utf8", newline="\n") as stream:
        stream.write(code)
