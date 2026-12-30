"""Closed, numeric-only 3D matching-surface recipe for the managed Java worker."""
from pathlib import Path
import json
import math
import re
from .scientific_readback import number
from .rng_closure import BULK, MODEL, transport

TAG = "// rng-channel-v1 "
TEMPLATE = Path(__file__).resolve().parents[1]/"scripts"/"RngChannel.java"
UNITS = {**dict.fromkeys(("bodyL","tailL","spanW","ductH","baseT","sideT","hotStart","hotEnd",
                         "postR","postX","pickTol","rngHmin","rngHmax","rngGap"),"m"),
         "rngRho":"kg/m^3","rngMu":"Pa*s","rngKf":"W/(m*K)","rngKs":"W/(m*K)",
         "rngCp":"J/(kg*K)","rngSpeed":"m/s","rngPout":"Pa","rngTin":"K","rngLoad":"W/m^2",
         "rngKin":"m^2/s^2","rngEin":"m^2/s^3","rngK0":"m^2/s^2","rngE0":"m^2/s^3",
         "rngCmuW":"1","rngKappa":"1","rngElog":"1","rngPrt":"1"}
VARIABLES = dict(BULK,
    rngKeff="rngKf+rngRho*rngCp*rngNut/rngPrt",
    rngUstar="rngCmuW^0.25*sqrt(rngK)",
    rngYp="rngRho*rngUstar*rngGap/rngMu",
    rngUp="log(rngElog*rngYp)/rngKappa",
    rngEw="rngUstar^3/(rngKappa*rngGap)",
    rngUn="u*nx+v*ny+w*nz",
    rngUx="u-rngUn*nx",rngUy="v-rngUn*ny",rngUz="w-rngUn*nz",
    rngDrag="rngRho*rngUstar/rngUp",
    rngPr="rngMu*rngCp/rngKf",rngRatio="rngPr/rngPrt",
    rngPj="9.24*(rngRatio^0.75-1)*(1+0.28*exp(-0.007*rngRatio))",
    rngTp="rngPrt*(rngUp+rngPj)",
    rngRwall="rngTp/(rngRho*rngCp*rngUstar)",
    rngTf="rngTin+rngFluidRise*1[K]",rngTs="rngTin+rngSolidRise*1[K]",
    rngHeat="(rngTs-rngTf)/rngRwall")
REPORTS = [
    ("areaIn","IntSurface","rngInlet","1","m^2"),
    ("speedSetting","AvSurface","rngInlet","rngSpeed","m/s"),
    ("densityIn","AvSurface","rngInlet","rngRho","kg/m^3"),
    ("viscosityIn","AvSurface","rngInlet","rngMu","Pa*s"),
    ("conductivityIn","AvSurface","rngInlet","rngKf","W/(m*K)"),
    ("bodyLength","AvSurface","section","x","m"),
    ("rectangularDh","AvSurface","rngInlet","2*spanW*ductH/(spanW+ductH)","m"),
    ("wetThreeSides","AvSurface","rngInlet","spanW+2*ductH","m"),
    ("flowIn","IntSurface","rngInlet","u","m^3/s"),
    ("forwardIn","IntSurface","rngInlet","max(u,0[m/s])","m^3/s"),
    ("speedIn","AvSurface","rngInlet","u","m/s"),
    ("profile2","AvSurface","rngInlet","(u-rngSpeed)^2","m^2/s^2"),
    ("cross2","AvSurface","rngInlet","v^2+w^2","m^2/s^2"),
    ("backIn","IntSurface","rngInlet","max(-u,0[m/s])","m^3/s"),
    ("massIn","IntSurface","rngInlet","rngRho*u","kg/s"),
    ("massInOutward","IntSurface","rngInlet","-rngRho*u","kg/s"),
    ("massOut","IntSurface","rngOutlet","rngRho*u","kg/s"),
    ("momentumInX","IntSurface","rngInlet","-(rngRho*u^2+p-2*rngMuEff*ux)","N"),
    ("momentumOutX","IntSurface","rngOutlet","rngRho*u^2+p-2*rngMuEff*ux","N"),
    ("backOut","IntSurface","rngOutlet","max(-u,0[m/s])","m^3/s"),
    ("turbIn","AvSurface","rngInlet","rngK","m^2/s^2"),
    ("epsIn","AvSurface","rngInlet","rngE","m^2/s^3"),
    ("pressIn","AvSurface","rngInlet","rngStatic","Pa"),
    ("pressBody","AvSurface","section","rngStatic","Pa"),
    ("pressExit","AvSurface","rngOutlet","rngStatic","Pa"),
    ("peakBase","MaxSurface","baseBottom","rngTs","K"),
    ("temperatureIn","AvSurface","rngInlet","rngTf","K"),
    ("heatedPower","IntSurface","heater","rngLoad","W"),
    ("jointPower","IntSurface","joint","rngHeat","W"),
    ("enthalpyOut","IntSurface","rngOutlet","rngRho*rngCp*u*(rngTf-rngTin)","W"),
    ("enthalpyIn","IntSurface","rngInlet","rngRho*rngCp*u*(rngTf-rngTin)","W"),
    ("inConduction","IntSurface","rngInlet","rngKeff*rngFluidRisex*1[K]","W"),
    ("outConduction","IntSurface","rngOutlet","-rngKeff*rngFluidRisex*1[K]","W"),
    ("jointArea","IntSurface","joint","1","m^2"),
    ("jointTemperature","AvSurface","joint","rngTs","K"),
    ("yMin","MinSurface","rngWall","rngYp","1"),
    ("yMax","MaxSurface","rngWall","rngYp","1"),
    ("upMin","MinSurface","rngWall","rngUp","1"),
    ("momentumBranch","MinSurface","rngWall","min(rngYp-1/rngKappa,rngYp-rngUp)","1"),
    ("heatBranch","MinSurface","joint","min(rngYp-1/(rngKappa*rngRatio),rngPr*rngYp-rngTp)","1"),
    ("minStress","MinSurface","rngWall","rngDrag*rngUx","Pa"),
    ("dragWall","IntSurface","rngWall","rngDrag*rngUx","N"),
    ("minMu","MinVolume","rngFluid","rngMuEff","Pa*s"),
    ("minResistance","MinSurface","joint","rngRwall","m^2*K/W"),
    ("epsMismatch","MaxSurface","rngWall","abs(rngE-rngEw)","m^2/s^3"),
    ("gap","AvSurface","rngWall","rngGap","m"),
    ("normalLeak","MaxSurface","rngWall","abs(rngUn)","m/s"),
]

# The interior normal points from down to up. Only fluid carries u,v,w,p.
# (down - up) therefore takes the outward fluid trace on either orientation.
POST_REPORTS = [
    ("dragFlat","IntSurface","rngFlat","rngDrag*rngUx","N"),
    ("postPressureX","IntSurface","rngPost","nx*(down(p)-up(p))","N"),
    ("postViscousX","IntSurface","rngPost",
     "nx*(up(2*rngMuEff*ux)-down(2*rngMuEff*ux))"
     "+ny*(up(rngMuEff*(uy+vx))-down(rngMuEff*(uy+vx)))"
     "+nz*(up(rngMuEff*(uz+wx))-down(rngMuEff*(uz+wx)))","N"),
]
POST_REACTION = ("rngPost","postPressureX+postViscousX","N")
POST_MOMENTUM = dict(rngInlet="momentumInX",rngOutlet="momentumOutX",
                     rngFlat="dragFlat",rngPost="postReactionX")

# Fixed arithmetic only, recomputed by both JVMs from their own measurements.
# These names explicitly distinguish conventions. The task chooses which to score.
DERIVED = {
    "energyInOutward":("rngInlet","inConduction-enthalpyIn","W"),
    "energyOut":("rngOutlet","outConduction+enthalpyOut","W"),
    "jointOutward":("joint","-jointPower","W"),
    "dpBody":("rngInlet-section","pressIn-pressBody","Pa"),
    "dpTotal":("rngInlet-rngOutlet","pressIn-pressExit","Pa"),
    "bulkSpeed":("rngInlet","flowIn/areaIn","m/s"),
    "rectangularRe":("rngInlet","densityIn*bulkSpeed*rectangularDh/viscosityIn","1"),
    "bodyFanning":("rngInlet-section","dpBody*rectangularDh/(2*densityIn*bulkSpeed*bulkSpeed*bodyLength)","1"),
    "bodyDarcy":("rngInlet-section","4*bodyFanning","1"),
    "channelResistance":("baseBottom-heater","(peakBase-temperatureIn)/heatedPower","K/W"),
    "jointNuInlet":("joint-rngInlet",
                    "heatedPower*rectangularDh/(jointArea*(jointTemperature-temperatureIn)*conductivityIn)","1"),
}
OUTWARD={"massInOutward","massOut","energyInOutward","energyOut","jointOutward",
         "momentumInX","momentumOutX","dragWall"}


def reports(post,params=None):
    p=params or {}
    raw=list(REPORTS)
    if p.get("stationary") in ("coupled","extend","backtracking"):
        # Extrema of the saved fluid solution, not of rejected Newton iterates.
        raw.extend((name+bound,bound+"Volume","rngFluid",field,"1")
                   for name,field in (("logK","rngQ"),("logEpsilon","rngZ"))
                   for bound in ("Min","Max"))
    if "epsilonInlet" in p:
        raw.extend([
            ("epsFeed","IntSurface","rngInlet","u*rngEin","m^5/s^4"),
            ("epsFlux","IntSurface","rngInlet","u*rngE-rngD*rngE*rngZx","m^5/s^4"),
            ("epsInletMax","MaxSurface","rngInlet","rngE","m^2/s^3")])
    if "wallLaw" in p:
        raw.extend([("minDragCoefficient","MinSurface","rngWall","rngDrag","kg/(m^2*s)"),
                    ("epsWallMin","MinSurface","rngWall","rngEw","m^2/s^3")])
    if post:
        if "postProbe" in p:
            raw=[(key,kind,"rngFlat" if key=="minStress" else face,expr,unit)
                 for key,kind,face,expr,unit in raw]
            raw.append(("minStressAll","MinSurface","rngWall","rngDrag*rngUx","Pa"))
        return raw+POST_REPORTS,dict(DERIVED,postReactionX=POST_REACTION)
    return raw,DERIVED


def signals(params=None):
    post=params is not None and params["postR"]>0
    raw,derived=reports(post,params)
    rows=raw+[(key,"derived",*spec) for key,spec in derived.items()]
    result={name:dict(source="NativeRecipe/"+kind,selection=selection,expression=expr,
                      unit=unit,window="steady") for name,kind,selection,expr,unit in rows}
    outward=(OUTWARD-{"dragWall"}) | set(POST_MOMENTUM.values()) if post else OUTWARD
    for key in outward:
        result[key].update(normal="outward",frame="fixed")
    if (params or {}).get("stationary") in ("coupled","extend","backtracking"):
        from . import rng_eta
        result.update(rng_eta.signals())
    return result


def reductions(post=False):
    raw,derived=reports(post)
    output=[]
    available={r[0] for r in raw}
    for name,(_,expr,_) in derived.items():
        keys=set(re.findall("[A-Za-z][A-Za-z0-9]*",expr))
        if not keys<=available:
            raise ValueError("unbound report dependency")
        values=re.sub("[A-Za-z][A-Za-z0-9]*",lambda m:'values.get("'+m[0]+'")',expr)
        guard=" && ".join('values.containsKey("'+key+'")' for key in sorted(keys))
        output.append('if ('+guard+') derived(values,"'+name+'",'+values+');')
        available.add(name)
    return "\n        ".join(output)


def inlet_trace(p,*,composite=False):
    """Scale implied by the prescribed inlet k, not by initialization or a solution."""
    from .scientific_readback import equilibrium_wall
    return equilibrium_wall(distance=p["rngGap"],k=p["rngKin"],rho=p["rngRho"],mu=p["rngMu"],
        speed=p["rngSpeed"],cmu=p["rngCmuW"],kappa=p["rngKappa"],E=p["rngElog"],attached=True,
        cp=p["rngCp"],conductivity=p["rngKf"],prt=p["rngPrt"],composite=composite)


def _log_variables(variables,composite):
    # Cancel epsilon/k analytically in the production term before exponentiation.
    # At zero strain R multiplies S², whose derivative w.r.t. velocity is zero.
    variables.update(
        rngNut="0.0845*rngK0^2/rngE0*exp(2*rngQ-rngZ)",
        rngEta="if(abs(rngS2)>0,sqrt(abs(rngS2))*rngK0/rngE0*exp(rngQ-rngZ),0)",
        rngR="if(rngEta>1,(1/rngEta-1/4.38)/((1/rngEta)^3+0.012)/rngEta,"
             "rngEta*(1-rngEta/4.38)/(1+0.012*rngEta^3))",
        rngSe="(1.42-rngR)*0.0845*rngK*rngS2-1.68*rngE0^2/rngK0*exp(2*rngZ-rngQ)",
        rngUstar="rngCmuW^0.25*sqrt(rngK0)*exp(0.5*rngQ)",
        rngUp="(log(rngElog*rngRho*rngCmuW^0.25*sqrt(rngK0)*rngGap/rngMu)+0.5*rngQ)/rngKappa",
        rngLogEw="log((rngCmuW^0.25*sqrt(rngK0))^3/(rngKappa*rngGap*rngE0))+1.5*rngQ",
        rngWallLog="rngLogEw",
        rngEw="rngE0*exp(rngWallLog)")
    if composite:
        # Compute the wall Dirichlet trace directly as logaddexp(a,b).
        # The second summand has zero weight at gamma=0. COMSOL if is lazy.
        variables.update(
            rngViscLog="log(2*(rngMu/rngRho)*rngK0/(rngGap^2*rngE0))+rngQ-rngGamma",
            rngOuterLog="if(rngGamma>0,rngLogEw-1/rngGamma,rngViscLog)",
            rngWallLog="if(rngGamma>0,if(rngViscLog>=rngOuterLog,"
                       "rngViscLog+log(1+exp(rngOuterLog-rngViscLog)),"
                       "rngOuterLog+log(1+exp(rngViscLog-rngOuterLog))),rngViscLog)")


def _flow_seed(source, variables, post):
    """Initial guess only. The inlet, pressure datum and traction remain in physics()."""
    velocity=["rngSpeed","0","0"]
    if post:
        # Streamfunction U Y F(t), t=X²+Y², restricted to the fluid t>=a².
        # F(a²)=0 and F=1 with two continuous derivatives outside the
        # inscribed circle. Extend a²/t linearly inside the solid in case
        # the initializer evaluates a point off the selected fluid domain.
        variables.update(
            rngSeedX="x-postX",rngSeedY="y-spanW/2",
            rngSeedT="rngSeedX^2+rngSeedY^2",
            rngSeedB="min(spanW/2,min(postX,bodyL-postX))^2",
            rngSeedH="(rngSeedB-rngSeedT)/(rngSeedB-postR^2)",
            rngSeedA="if(rngSeedT>=postR^2,postR^2/rngSeedT,2-rngSeedT/postR^2)",
            rngSeedF="if(rngSeedT<rngSeedB,1-rngSeedA*rngSeedH^3,1)",
            rngSeedFt="if(rngSeedT<rngSeedB,rngSeedH^2*(rngSeedH*"
                      "if(rngSeedT>=postR^2,rngSeedA/rngSeedT,1/postR^2)"
                      "+3*rngSeedA/(rngSeedB-postR^2)),0[1/m^2])")
        velocity=["rngSpeed*(rngSeedF+2*rngSeedY^2*rngSeedFt)",
                  "-2*rngSpeed*rngSeedX*rngSeedY*rngSeedFt","0"]
    anchor='        var spf=c.physics("spf");'
    if source.count(anchor)!=1:
        raise ValueError("missing RNG flow initialization point")
    return source.replace(anchor,anchor+'''
        var initial=spf.feature("init1");
        String[] seed={'''+','.join(map(json.dumps,velocity))+'''};
        if(build) initial.set("u",seed);
        require(initial.isActive() && Arrays.equals(seed,initial.getStringArray("u")),
                "RNG initial velocity changed");
        System.err.println("RNG initial velocity setting "+Arrays.toString(seed));''')


def render(params):
    controls={"wallLaw","epsilonInlet","postProbe","stationary","subiterations","newton_cap",
              "first_flow","flow_seed","log_transport","flow_search","probe_side"}
    if (not isinstance(params,dict) or set(params)-controls!=set(UNITS)
            or ("probe_side" in params and (params["probe_side"]!="fluid"
                or not {"flow_seed","log_transport","flow_search"}.intersection(params)))
            or ("flow_seed" in params and params["flow_seed"]!="inlet")
            or ("log_transport" in params and params["log_transport"]!="specific")
            or (("flow_seed" in params or "log_transport" in params or "flow_search" in params)
                and ("first_flow" in params or params.get("stationary")!="backtracking"))
            or ("first_flow" in params and params.get("stationary")!="backtracking")
            or ("newton_cap" in params and params.get("stationary")!="backtracking")
            or ("subiterations" in params and params.get("stationary")!="extend")):
        raise ValueError("supply exactly the reviewed channel parameters in SI")
    for key in UNITS:
        number(params[key],key not in ("postR","rngPout","rngLoad","postX"))
    p=params
    if not (0<p["hotStart"]<p["hotEnd"]<p["bodyL"]
            and 0<=p["postR"]<min(p["spanW"]/2,p["postX"],p["bodyL"]-p["postX"])
            and p["rngHmin"]<=p["rngHmax"] and p["rngGap"]<min(p["spanW"]/2-p["postR"],p["ductH"])
            and p["pickTol"]<min(p["baseT"],p["tailL"],p["ductH"],p["hotStart"],p["bodyL"]-p["hotEnd"])):
        raise ValueError("invalid channel, heater, post, matching distance or mesh bounds")
    def table(rows):
        return ",\n        ".join("{"+",".join(json.dumps(v) for v in row)+"}" for row in rows)
    specific="log_transport" in p
    if specific:
        from .rng_closure import specific_transport, specific_variables
    eqs=[]
    for tag,field,scale,source in (("rngk","rngQ","rngK0","rngSk"),("rnge","rngZ","rngE0","rngSe")):
        eq=specific_transport(field) if specific else transport(field,scale,source)
        eqs.append((tag,field,eq["c"],eq["f"]))
    eqs.extend([("heatf","rngFluidRise","rngKeff/1[W/(m*K)]",
                 "-rngRho*rngCp*(u*d(rngFluidRise,x)+v*d(rngFluidRise,y)+w*d(rngFluidRise,z))/1[W/(m*K)]"),
                ("heats","rngSolidRise","rngKs/1[W/(m*K)]","0")])
    source=TEMPLATE.read_text(encoding="utf8")
    inlet='"DirichletBoundary","rngInlet","r","log(rngEin/rngE0)"'
    if "epsilonInlet" in p:
        if p["epsilonInlet"]!="upstream-flux":
            raise ValueError("unknown epsilon inlet")
        # Outward D*d_n(epsilon) = (-u.n)*(epsilon_feed-epsilon).
        # The PDE transports log(epsilon/E0) with c=D*epsilon/E0/(1 m²/s).
        inlet='"FluxBoundary","rngInlet","g","u*(rngEin-rngE)/rngE0/1[m^2/s]"'
        if specific:
            # D*d_n Z = u*(epsilon_feed/epsilon - 1), n=-x.
            inlet='"FluxBoundary","rngInlet","g","u*(exp(log(rngEin/rngE0)-rngZ)-1)/1[m^2/s]"'
    source=source.replace("/*EPS_INLET*/",inlet)
    variables=VARIABLES.copy()
    if "wallLaw" in p:
        if p["wallLaw"]!="composite":
            raise ValueError("unknown wall treatment")
        inlet_trace(p,composite=True)  # check existence of both upper intersections
        # Linear and log layers meet at the upper root. Extend the log function
        # constantly below the minimum of (linear - log) to avoid its small root.
        variables.update(
            rngLm="log(rngElog*max(rngYp,1/rngKappa))/rngKappa",
            rngLt="rngPrt*(log(rngElog*max(rngYp,1/(rngKappa*rngRatio)))/rngKappa+rngPj)",
            rngDrag="rngMu/rngGap*max(1,rngYp/rngLm)",
            rngRwall="rngGap/rngKf/max(1,rngPr*rngYp/rngLt)",
            rngGamma="0.001*rngYp^4/(1+rngYp)",
            rngEw="2*(rngMu/rngRho)*rngK/rngGap^2*exp(-rngGamma)"
                  "+if(rngGamma>0,rngUstar^3/(rngKappa*rngGap)*exp(-1/rngGamma),0[m^2/s^3])")
    if "postProbe" in p:
        from .rng_post import augment
        if p["postR"]<=0:
            raise ValueError("post sampling requires a post")
        source=augment(source,p)
    if "stationary" in p:
        from . import rng_eta, rng_stationary
        _log_variables(variables,"wallLaw" in p)
        if specific:
            for unused in ("rngEta","rngSk","rngSe"):
                variables.pop(unused)
            variables.update(specific_variables())
            if "wallLaw" in p:
                # Divide first to avoid the quartic intermediate at large y+.
                variables["rngGamma"]="0.001*(rngYp/(1+rngYp))*rngYp^3"
        if "flow_seed" in p:
            source=_flow_seed(source,variables,p["postR"]>0)
        source=rng_eta.augment(source).replace("log(rngEw/rngE0)","rngWallLog")
    post=p["postR"]>0
    source=source.replace("/*POST_GROUPS*/",',"rngPost","rngFlat"' if post else "")
    if not post:
        # Keep the unobstructed recipe byte-identical to its frozen version.
        source=re.sub(r"^ +// BEGIN POST\n.*?^ +// END POST\n","",source,flags=re.M|re.S)
    source=TAG+json.dumps(params,sort_keys=True)+"\n"+MODEL+"\n"+source.replace(
        "/*PARAMETERS*/",table((key,str(p[key])+"["+unit+"]") for key,unit in UNITS.items())).replace(
        "/*VARIABLES*/",table(variables.items())).replace("/*TRANSPORT*/",table(eqs)).replace(
        "/*REPORTS*/",table(reports(post,p)[0])).replace("/*REDUCTIONS*/",reductions(post))
    return rng_stationary.augment(source,p) if "stationary" in p else source


def verify(source):
    params=json.loads(source.splitlines()[0][len(TAG):])
    if source!=render(params):
        raise ValueError("changed native wall or equation recipe")
    return params


def check_scope(doc,asset,*,read=None):
    plan=doc.get("numerical_verification") or {}
    wall=plan.get("wall_model") or {}
    params=verify(asset.read_text(encoding="utf8"))
    composite="wallLaw" in params
    if (wall.get("method")!=("rng-composite" if composite else "rng-equilibrium") or plan.get("veto") is not False
            or not isinstance(plan.get("review"),str) or not plan["review"].strip()
            or (not composite and wall.get("attached_high_re") is not True)
            or not all(isinstance(wall.get(k),str) and wall[k].strip() for k in
                       ("matching_surface","inlet_basis","outlet_basis","regime_basis"))):
        raise ValueError("review matching distance, attachment, inlet turbulence and outlet reverse flow")
    if params["postR"]>0 and "postProbe" not in params and (not isinstance(wall.get("wake_evidence"),str) or not wall["wake_evidence"].strip()):
        raise ValueError("review separation and reattachment around the post before release")
    available=signals(params)
    for key,spec in plan.get("signals",{}).items():
        if key not in available or any(spec.get(k)!=available[key][k] for k in
                                       ("selection","expression","unit","window")):
            raise ValueError("signal does not match the native report: "+key)
    for name,balance in plan.get("balances",{}).items():
        outward=balance.get("outward",{})
        for key in outward.values():
            if key not in available or available[key].get("normal")!="outward":
                raise ValueError("need signed outward flux including any obstacle reaction: "+key)
        if params["postR"] and (balance.get("equation",name)=="momentum" or
                                any(available[k]["unit"]=="N" for k in outward.values())):
            faces=balance.get("faces",list(outward))
            if outward!=POST_MOMENTUM or len(faces)!=len(outward) or set(faces)!=set(outward):
                raise ValueError("need signed outward flux including any obstacle reaction: check wall partition")
            for key in (*outward.values(),"postPressureX","postViscousX"):
                spec=plan.get("signals",{}).get(key,{})
                if not spec or any(spec.get(k)!=available[key][k] for k in ("normal","frame") if k in available[key]):
                    raise ValueError("missing or changed post momentum signal: "+key)
            # Only the independent assessment has measurements. Both workers
            # reduce the two surface integrals; retain the terms for diagnosis.
            if read is not None:
                from .comsol_java import consistent
                total=read("postPressureX","N")+read("postViscousX","N")
                if not consistent(read("postReactionX","N"),total):
                    raise ValueError("inconsistent post reaction components")
    return params


def applicability(values,params=None):
    """Branch inequalities are model domain constraints, not numerical error tolerances."""
    gaps=[]
    if params and "log_transport" in params:
        # A finite specific rate can coexist with a non-representable physical field.
        for field,scale in (("logK","rngK0"),("logEpsilon","rngE0")):
            try:
                lo,hi=(number(values[field+end]["reopened"]) for end in ("Min","Max"))
                if not 0 < params[scale]*math.exp(lo) <= params[scale]*math.exp(hi) < math.inf:
                    raise ValueError
            except (KeyError,ValueError,OverflowError,TypeError):
                gaps.append("unverified finite positive reconstructed field: "+field)
    branches=("minDragCoefficient","epsWallMin") if params and "wallLaw" in params else (
        "upMin","momentumBranch","heatBranch")
    for key in (*branches,"minStress","minResistance"):
        if number(values[key]["reopened"])<=0:
            gaps.append("outside attached equilibrium wall assumptions: "+key)
    for key in ("backIn","backOut"):
        if number(values[key]["reopened"])!=0:
            gaps.append("review reversed boundary flux and incoming data: "+key)
    if params and "epsilonInlet" in params:
        for key in ("epsFeed","epsFlux"):
            if number(values[key]["reopened"])<=0:
                gaps.append("nonpositive epsilon transport at the prescribed positive inlet: "+key)
    return gaps


def initial_warning(p):
    """Screen the initial scale assuming attachment. Only reopened fields establish applicability."""
    if "wallLaw" in p:
        return
    from .scientific_readback import equilibrium_wall
    try:
        check=equilibrium_wall(distance=p["rngGap"],k=p["rngK0"],rho=p["rngRho"],mu=p["rngMu"],
            speed=p["rngSpeed"],cmu=p["rngCmuW"],kappa=p["rngKappa"],E=p["rngElog"],attached=True,
            cp=p["rngCp"],conductivity=p["rngKf"],prt=p["rngPrt"])
    except (ValueError,ArithmeticError):
        return "Initial wall scale unavailable. Check local wall branches after independent reopen."
    if "missing" in check:
        return (f"Initial k only, assuming attachment: y+={check['y_plus_k']:.8g}, {check['missing']}. "
                "Check local wall branches after independent reopen.")


def compile_only(root,code):
    """Check this exact source against installed API jars without vendor initialization."""
    import hashlib, tempfile
    from types import SimpleNamespace
    from . import rng_inspect, managed_job
    verify(code)
    root=Path(root).resolve(strict=True)
    with tempfile.TemporaryDirectory() as temp:
        source=Path(temp)/"source"
        source.mkdir()
        rng_inspect.compile_probe(root,source,code)
        managed_job.compile_reader(SimpleNamespace(root=root,folder=source.parent))
        names=["NativeRecipe","NativeComsol","IndependentRead","InspectRng"]
        for name in names:
            if not (source/(name+".class")).is_file():
                raise ValueError("compiler did not emit "+name)
    return dict(state="COMPILED_ONLY",classes=names,recipe_sha256=hashlib.sha256(code.encode()).hexdigest(),
                native_execution="NOT_RUN",compiler="javac" if len(rng_inspect.java.compiler(root))==1 else "ecj")


if __name__=="__main__":
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("parameters",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--compile-only",type=Path,metavar="MULTIPHYSICS_ROOT")
    args=cli.parse_args()
    import sys
    params=json.loads(args.parameters.read_text(encoding="utf-8-sig"))
    code=render(params)
    if message:=initial_warning(params):
        print(message,file=sys.stderr)
    with args.output.open("x",encoding="utf8",newline="\n") as stream:
        stream.write(code)
    if args.compile_only:
        print(json.dumps(compile_only(args.compile_only,code)))
