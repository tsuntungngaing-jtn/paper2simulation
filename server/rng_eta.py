"""Optional smooth-channel references, evaluated separately by both Java readers.

The Dittus-Boelter and Fanning Blasius correlations here define a published
normalization (doi:10.18280/ijht.360315, equations 9–12), not a flow-regime test.
"""
import json
import re

from .scientific_readback import number


_CP = ("cpIn","AvSurface","rngInlet","rngCp","J/(kg*K)")
_RATIOS = {
    "bulkPr": "viscosityIn*cpIn/conductivityIn",
    "nuInfinity": "0.023*pow(rectangularRe,0.8)*pow(bulkPr,0.4)",
    "fInfinity": "0.079*pow(rectangularRe,-0.25)",
    "etaEq10": "(jointNuInlet/nuInfinity)/cbrt(bodyFanning/fInfinity)",
}


def signals():
    rows=[_CP]+[(k,"derived","joint-rngInlet-section",v,"1") for k,v in _RATIOS.items()]
    return {key:dict(source="NativeRecipe/"+kind,selection=face,expression=expr,unit=unit,
                     window="steady") for key,kind,face,expr,unit in rows}


def augment(source):
    """Append to the fixed native reductions. Never accept expressions from a task."""
    reports,reduce="/*REPORTS*/","/*REDUCTIONS*/"
    if source.count(reports)!=1 or source.count(reduce)!=1:
        raise ValueError("missing channel reduction hook")
    lines=[reduce]
    for key,expr in _RATIOS.items():
        refs=set()
        def token(match):
            name=match[0]
            if name in ("pow","cbrt"):
                return "Math."+name
            refs.add(name)
            return f'values.get("{name}")'
        java=re.sub(r"[a-zA-Z][a-zA-Z0-9]*",token,expr)
        guard=" && ".join(f'values.getOrDefault("{k}",0.0)>0' for k in sorted(refs))
        lines.append(f'if ({guard}) derived(values,"{key}",{java});')
    cp="{"+",".join(map(json.dumps,_CP))+"}"
    return source.replace(reports,reports+",\n        "+cp).replace(reduce,"\n        ".join(lines))


def verify(quantities):
    """Replay from each set of raw SI observations before allowing a frozen score."""
    from .comsol_java import consistent
    for field in ("computed","reopened"):
        def read(name):
            pair=quantities[name]
            a,b=number(pair["computed"]),number(pair["reopened"])
            if not consistent(a,b):
                raise ValueError("inconsistent independent readback "+name)
            return pair[field]
        def positive(name):
            return number(read(name),True)
        def check(name,value):
            if not consistent(positive(name),number(value,True)):
                raise ValueError("inconsistent channel reduction "+name)
            return value
        u=check("bulkSpeed",positive("flowIn")/positive("areaIn"))
        dh,rho,mu,k=map(positive,("rectangularDh","densityIn","viscosityIn","conductivityIn"))
        re_bulk=check("rectangularRe",rho*u*dh/mu)
        dp=check("dpBody",read("pressIn")-read("pressBody"))
        f=check("bodyFanning",dp*dh/(2*rho*u*u*positive("bodyLength")))
        rise=number(read("jointTemperature")-read("temperatureIn"),True)
        nu=check("jointNuInlet",positive("heatedPower")*dh/(positive("jointArea")*rise*k))
        pr=check("bulkPr",mu*positive("cpIn")/k)
        nu_ref=check("nuInfinity",.023*re_bulk**.8*pr**.4)
        f_ref=check("fInfinity",.079*re_bulk**(-.25))
        check("etaEq10",(nu/nu_ref)/(f/f_ref)**(1/3))
