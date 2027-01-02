"""Read constant SI boundary settings from the sealed Fluent 24.2 or 25.2 CAS."""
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


def read_case(path,stamp,reader_version=None):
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
        from .clinic_urf import ALIASES
        version=text("Version")
        if version not in ("24.2","25.2","25.2.0") or text("Solver")!="ANSYS_FLUENT":
            raise ValueError("unverified native format")
        if (version!="24.2" or reader_version is not None) and reader_version not in ALIASES[version.removesuffix(".0")]:
            raise ValueError("different Fluent reader version")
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


def _pinned_json(path,pin):
    from hashlib import sha256
    from . import science_workflow as wf
    from .native_artifact import checked_file
    raw=checked_file(path,".json",pin).read_bytes()
    if sha256(raw).hexdigest()!=pin:
        raise ValueError("changed settings source")
    return wf.decode(raw.decode("utf-8-sig"))


_RESPONSE=re.compile(r"response-[0-9a-f]{16}\.json")


def _reference(text):
    if len(_RESPONSE.findall(text))!=1:
        raise ValueError("ambiguous input review")
    return unique(re.findall(r"(?<![\w.:/\\-])response-([0-9a-f]{16})\.json\s+SHA256\s+([0-9a-f]{64})(?!\w)",text))


def _paper_sources(owner,doc,review):
    """A legacy request cites the enrolled text and publisher figures in place of the ID."""
    from . import science_workflow as wf
    from .native_artifact import checked_file
    paper=review["paper"]
    if (set(paper)!={"text_sha256","figure","figures","inputs","reference","interpretation"}
            or not isinstance(doc["paper"],str) or not doc["paper"].strip()
            or review["case"]!=doc["case_id"] or wf.digest(review["metrics"])!=wf.digest(doc["metrics"])
            or not paper["inputs"] or wf.digest(paper["inputs"])!=wf.digest(doc["inputs"])
            or not paper["figure"] or paper["figure"]!=doc["target_figure"]
            or not isinstance(paper["interpretation"],str) or not paper["interpretation"].strip()
            or not isinstance(paper["figures"],dict) or not paper["figures"]):
        raise ValueError("different reviewed paper evidence")
    # The abscissa belongs to the cited case, not to the score. The request
    # binds the full inputs and metrics independently of this plotted pair.
    x,y=paper["reference"]
    wf.number(x)
    if wf.number(y)!=wf.number(unique(list(doc["metrics"].values()))["reference"]):
        raise ValueError("different reviewed reference")
    text=Path(doc["paper_file"])
    stamp=paper["text_sha256"]
    artifacts=owner.cfg["artifacts"]
    if (text.anchor or ".." in text.parts or stamp!=doc["round_evidence"]["paper_sha256"]
            or unique([v for k,v in artifacts.items() if Path(k)==text])!=stamp
            or fr._hash(checked_file(owner.root/text,".txt",stamp))!=stamp):
        raise ValueError("different reviewed text")
    # The enrolled text is already locked. Hold the separately cited figures
    # with the request and response when releasing a reviewed revision.
    figures={}
    for number,pin in paper["figures"].items():
        if not re.fullmatch("[0-9]+",number):
            raise ValueError("invalid reviewed figure")
        path=unique(list(owner.root.rglob("*-Fig"+number+"-publisher.jpg")))
        if (fr._hash(checked_file(path,".jpg",pin))!=pin
                or any(owner.root/k==path and v!=pin for k,v in artifacts.items())):
            raise ValueError("different reviewed figure")
        figures[path]=pin
    return figures


def _review_pin(owner,doc,asset,relative,verified):
    """Follow the task's review references. A preflight answer conveys no release authority."""
    from . import science_workflow as wf
    plan=doc["numerical_verification"]
    key,pin=_reference(plan["review"])
    if asset!=owner.asset_hash:
        item=unique([v for v in doc["improvement"]["corrections"] if v["sha256"]==asset])
        proposal=plan["experiments"][asset]
        if (item["parent_sha256"]!=owner.asset_hash or proposal.get("veto") is not False
                or proposal["qoi"] not in doc["metrics"]
                or _reference(item["source"])!=(key,pin) or _reference(proposal["review"])!=(key,pin)):
            raise ValueError("different candidate review")
    # The citation is a basename. Never search outside this experiment or
    # choose the first of several local copies.
    response=unique(list(owner.root.rglob("response-"+key+".json")))
    request=response.with_name("review-"+key+".json")
    answer=_pinned_json(response,pin)
    review=_pinned_json(request,answer["request"])
    tag=unique([t for t,v in review["assets"].items() if v["asset"]==asset])
    if relative.parts!=(tag,"settings.json"):
        raise ValueError("different reviewed settings directory")
    if not doc["metrics"] or not (answer.keys()-{"request"}):
        raise ValueError("missing input review evidence")
    records=[review,answer,review["assets"][tag]]
    figures={}
    legacy=isinstance(review.get("paper"),dict)
    if legacy:
        figures=_paper_sources(owner,doc,review)
        result=answer["review"][tag]
        if (result["asset"]!=asset or not isinstance(result["decision"],str)
                or re.search(r"\b(?:VETO|HOLD|BLOCKED|REJECT|DENY)\b",result["decision"].upper().replace("_"," "))
                or not isinstance(result["reason"],str) or not result["reason"].strip()
                or sum(r["asset"]==asset for r in answer["review"].values())!=1):
            raise ValueError("different reviewed asset")
        records.append(result)
    for record in records:
        for name in ("case_id","operation_id","experiment_id","paper","case","operation"):
            if legacy and record is review and name=="paper":
                continue
            field={"case":"case_id","operation":"operation_id"}.get(name,name)
            if name in record and record[name]!=doc.get(field,owner.plan.get(field)):
                raise ValueError("different reviewed case")
        if (("metrics" in record and wf.digest(record["metrics"])!=wf.digest(doc["metrics"]))
                or ("metrics_sha256" in record and record["metrics_sha256"]!=wf.digest(doc["metrics"]))):
            raise ValueError("different reviewed metrics")
        if (record.get("veto") or record.get("hold") or any(
                str(record[k]).strip().upper() in ("","NONE","UNKNOWN","VETO","HOLD","BLOCKED","REJECT","DENY")
                for k in ("decision","verdict","status","state") if k in record)):
            raise ValueError("input review withheld")
    if verified is not None:
        verified.update(figures)
        verified.update({response:pin,request:answer["request"]})
    return review["assets"][tag]["settings"]


def _setting_source(owner,build,asset,path,verified=None):
    """Read the frozen build's own settings file, never a sibling's report."""
    from . import science_workflow as wf
    relative=Path(path)
    if relative.anchor or ".." in relative.parts or ":" in path:
        raise ValueError("nonlocal settings locator")
    pins=[v for k,v in owner.cfg["artifacts"].items() if Path(k)==relative]
    grid=build.get("discretization",{})
    if grid.get("native",asset)!=asset:
        raise ValueError("different build asset")
    if "setup_digest" in grid:
        pins.append(grid["setup_digest"])
    doc=wf.read(owner.task)
    plan=doc["numerical_verification"]
    if _RESPONSE.search(plan.get("review","")):
        task_pin=owner.cfg["artifacts"][owner.task.name]
        if (_pinned_json(owner.task,task_pin)!=doc or owner.identity!=wf.local_cases.identity(doc)
                or plan.get("veto") is not False or plan["builds"][asset]!=build):
            raise ValueError("different frozen settings task")
        pins.append(_review_pin(owner,doc,asset,relative,verified))
    if not pins or len(set(pins))!=1:
        raise ValueError("missing or conflicting settings digest")
    data=_pinned_json(owner.root/relative,pins[0])
    if data.get("case_sha",asset)!=asset:
        raise ValueError("different settings asset")
    return data,pins[0]


def same_inputs(plan,item,input_pins=None):
    """Resolve distinct file locators against both frozen Fluent inputs after a limit."""
    from . import managed_job, science_workflow as wf
    from .native_artifact import checked_file
    parent,child=item["parent_sha256"],item["sha256"]
    inputs={k:v for k,v in plan.get("conditions",{}).items() if v.get("role")=="input"}
    a,b=(plan["builds"][h].get("settings",{}) for h in (parent,child))
    if all(a.get(k) and a[k]==b.get(k) for k in inputs) and not _RESPONSE.search(plan.get("review","")):
        return True
    owner=managed_job.binding.get()
    if (not owner or owner.asset_hash!=parent or owner.plan["solver"]!="fluent"
            or owner.plan["version"]!="24.2"):
        return False
    doc=wf.read(owner.task)
    if wf.digest(plan)!=wf.digest(doc["numerical_verification"]) or item not in doc["improvement"]["corrections"]:
        return False
    for name in inputs:
        _,field=a[name]["locator"].rsplit(" ",1)
        if (dict(a[name],locator=b[name]["locator"])!=b[name]
                or b[name]["locator"].rsplit(" ",1)[-1]!=field):
            return False
    verified={}
    for asset,case,slots in ((parent,owner.plan["case"],a),(child,item["case"],b)):
        path=owner.root/case
        if not path.is_relative_to(owner.root):
            return False
        threads,zones,energy=read_case(checked_file(path,".cas.h5",asset),asset)
        sources={}
        for name,spec in inputs.items():
            slot=slots[name]
            source,field=slot["locator"].rsplit(" ",1)
            if source not in sources:
                sources[source],pin=_setting_source(owner,plan["builds"][asset],asset,source,verified)
                verified[owner.root/source]=pin
            observed=sources[source]
            for key in field.split("."):
                observed=observed[key]
            unit=spec["unit"]
            if isinstance(observed,dict):
                if observed.get("option","value")!="value" or observed.get("unit",unit)!=unit:
                    return False
                observed=observed["value"]
            actual=constant(threads,zones,field,unit,energy)
            if (slot["unit"]!=unit or not (wf.number(observed)==wf.number(slot["value"])
                    ==wf.number(actual["reopened"]))):
                return False
    if input_pins is not None:
        input_pins[child]=verified
    return True


def study_build(plan,row):
    """Use frozen locators only. Read compiled values from this revision's own CAS."""
    asset=row["input_sha256"]
    slots=plan["builds"][row["revision_of"]]["settings"]
    case=read_case(Path(row["folder"])/"current.cas.h5",asset,row.get("readback",{}).get("version"))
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
                case=read_case(Path(row["folder"])/"result.cas.h5",stamp,row["readback"].get("version"))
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
