"""Read constant SI boundary settings from the sealed Fluent 24.2 CAS, never a field mean."""
from pathlib import Path
import math
import re

from . import fluent_round as fr

# Explicitly supported single-phase modes. Do not treat an inactive constant
# behind a profile, component, target mass-flow or temperature BC as effective.
MASS_INLET={"flow-spec":"0","frame-of-reference":"0","open-channel?":"#f",
            "phase-spec":"0","system-coupling?":"#f"}
MODES={
    ("mass_flow_inlet","momentum.mass_flow_rate"):("mass-flow","kg/s",MASS_INLET),
    ("mass_flow_inlet","thermal.total_temperature"):("t0","K",MASS_INLET),
    ("velocity_inlet","momentum.velocity"):("vmag","m/s",{"velocity-spec":"2","frame-of-reference":"0"}),
    ("velocity_inlet","thermal.temperature"):("t","K",{}),
    ("pressure_outlet","momentum.gauge_pressure"):("p","Pa",{"radial?":"#f","avg-press-spec?":"#f",
                                                           "targeted-mf-boundary?":"#f"}),
    ("wall","thermal.heat_flux"):("q","W/m^2",{"thermal-bc":"1"}),
}


def unique(values):
    if len(values)!=1:
        raise ValueError("missing or ambiguous CAS setting")
    return values[0]


def constant(threads,zones,locator,unit,energy):
    match=re.search(r"(?:^|[ .])(?:boundaries|boundary_conditions)\.([\w_]+)\.([\w-]+)\.([\w.]+)$",locator)
    if not match:
        raise ValueError("unbound CAS locator")
    kind,zone,field=match.groups()
    key,expected,modes=MODES[kind,field]
    if unit!=expected or (field.startswith("thermal.") and not energy):
        raise ValueError("CAS unit or energy equation mismatch")
    zone_id=unique([i for i,name in zones if name==zone])
    header=f"{zone_id} {kind.replace('_','-')} {zone} 1)("
    block=unique([b for b in threads.split("(39 (") if b.startswith(header+"\n")])
    for option,value in modes.items():
        observed=unique(re.findall(r"(?m)^ \("+re.escape(option)+r" \. ([^()\s]+)\)$",block))
        if observed!=value:
            raise ValueError("unsupported active boundary mode "+option)
    line=unique([s for s in block.splitlines() if s.startswith(" ("+key+" ")])
    m=re.fullmatch(r' \('+key+r' \(constant \. ([0-9.eE+-]+)\) \(profile "" ""\)\)',line)
    if not m or not math.isfinite(float(m[1])):
        raise ValueError("unsupported nonconstant CAS setting")
    return dict(selection=zone,zone_id=zone_id,field=field,unit=unit,reopened=float(m[1]),
                expression=line.strip(),locator=locator,modes=modes,energy=energy)


def read_case(path,stamp):
    import h5py
    if path.resolve(strict=True)!=path or fr._hash(path)!=stamp:
        raise ValueError("changed native CAS")
    with h5py.File(path,"r") as file:
        def array(key):
            part=file
            for name in key.split("/"):
                if not isinstance(part.get(name,getlink=True),h5py.HardLink):
                    raise ValueError("indirect native dataset")
                part=part[name]
            if part.is_virtual or part.external:
                raise ValueError("external native dataset")
            return part[:]
        def text(key):
            return unique(array("settings/"+key)).decode("utf8")
        if text("Version")!="24.2" or text("Solver")!="ANSYS_FLUENT":
            raise ValueError("unverified native format")
        prefix="meshes/1/faces/zoneTopology/"
        names=unique(array(prefix+"name")).decode("utf8").split(";")
        zones=list(zip(map(int,array(prefix+"id")),names,strict=True))
        if len({zone_id for zone_id,_ in zones})!=len(zones):
            raise ValueError("duplicate native zone id")
        threads=text("Thread Variables")
        energy="(temperature/solve? #t)" in text("Rampant Variables").splitlines()
    if fr._hash(path)!=stamp:
        raise ValueError("native CAS changed during inspection")
    return threads,zones,energy


def study_build(plan,row):
    """Use frozen locators only. Read compiled values from this revision's own CAS."""
    asset=row["input_sha256"]
    slots=plan["builds"][row["revision_of"]]["settings"]
    case=read_case(Path(row["folder"])/"current.cas.h5",asset)
    settings={}
    for name,spec in plan["conditions"].items():
        if spec.get("role")!="input":
            continue
        slot=slots[name]
        if not spec["effective"].startswith("setting_") or slot["unit"]!=spec["unit"]:
            raise ValueError("bind an independently readable study input")
        item=constant(*case[:2],slot["locator"],slot["unit"],case[2])
        settings[name]=dict(locator=slot["locator"],unit=slot["unit"],value=item["reopened"])
    # The new model has no inherited mesh or physical-equivalence certificate.
    build=dict(settings=settings,fixed=asset,mesh=asset)
    return dict(plan,builds={**plan["builds"],asset:build})


def bind(plan,row,observed):
    """Only bind the distinct effective keys of reviewed, asset-specific input conditions."""
    settings=plan.get("builds",{}).get(row["input_sha256"],{}).get("settings",{})
    declarations=plan.get("conditions",{})
    keys=[v.get("effective") for v in declarations.values() if v.get("role")=="input"]
    result={}
    case=None
    for name,spec in declarations.items():
        key=spec.get("effective")
        if (spec.get("role")!="input" or not isinstance(key,str) or not key.startswith("setting_")
                or key==spec.get("observed") or keys.count(key)!=1):
            continue
        try:
            setting=settings[name]
            if setting["unit"]!=spec["unit"]:
                raise ValueError("setting and condition units differ")
            if case is None:
                stamp=row["saved"]["result.cas.h5"]
                case=read_case(Path(row["folder"])/"result.cas.h5",stamp)
            threads,zones,energy=case
            item=constant(threads,zones,setting["locator"],setting["unit"],energy)
            declared=plan.get("signals",{}).get(key)
            if declared is not None and (any(declared[k]!=item[k] for k in ("selection","unit"))
                    or any(declared.get(k,plan[k])!=plan[k] for k in ("solution","version","dataset"))):
                raise ValueError("setting selection changed")
            observed[key]=dict(item,source="settings/Thread Variables",case_sha256=stamp,
                               input_sha256=row["input_sha256"],solution_reader_pid=row["readback"]["pid"])
            result[key]=item["reopened"]
        except (ImportError,KeyError,TypeError,ValueError,OSError,RuntimeError,AttributeError) as exc:
            observed[key]=dict(missing=str(exc))
            result[key]=None
    return result
