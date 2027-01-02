"""Synthetic settings, eligibility and append-only review. No Fluent launch."""
import time
import pytest
from server import fluent_settings as cas, numerical_verification as nv, setting_review as sr
from server import science_workflow as wf, managed_workflow, research_agent
from test_numerical_verification import fixture, review

THREADS="""(39 (19 velocity-inlet feed 1)(
 (velocity-spec . 2)
 (frame-of-reference . 0)
 (vmag (constant . 1.8) (profile "" ""))
 (t (constant . 90) (profile "" ""))
))
(39 (23 pressure-outlet drain 1)(
 (radial? . #f)
 (avg-press-spec? . #f)
 (targeted-mf-boundary? . #f)
 (p (constant . 101) (profile "" ""))
))
(39 (42 wall hot 1)(
 (thermal-bc . 1)
 (q (constant . 24000) (profile "" ""))
))
"""
ZONES=[(19,"feed"),(23,"drain"),(42,"hot")]
TEMP="readback.json boundaries.velocity_inlet.feed.thermal.temperature"

MASS="""(39 (19 mass-flow-inlet feed 1)(
 (frame-of-reference . 0)
 (open-channel? . #f)
 (phase-spec . 0)
 (system-coupling? . #f)
 (flow-spec . 0)
 (mass-flow (constant . 1.2e-3) (profile "" ""))
 (mass-flux (constant . 77) (profile "" ""))
 (t0 (constant . 309) (profile "" ""))
))
"""
INLET="setup.json boundaries.mass_flow_inlet.feed."


def write_settings_case(path,text,offset):
    h5py=pytest.importorskip("h5py")
    with h5py.File(path,"w") as f:
        f["settings/Version"]=[b"24.2"]
        f["settings/Solver"]=[b"ANSYS_FLUENT"]
        f["settings/Thread Variables"]=[text.replace("(39 (19 ",f"(39 ({19+offset} ").encode()]
        f["settings/Rampant Variables"]=[b"(temperature/solve? #t)"]
        f["meshes/1/faces/zoneTopology/name"]=[b"feed;drain;hot"]
        f["meshes/1/faces/zoneTopology/id"]=[19+offset,23,42]


def limit_pair(root,axis="solver",fault=None):
    """Independent synthetic CAS files, with the same BCs on different zone IDs."""
    from types import SimpleNamespace
    fields=dict(rate=("mass_flow_inlet.feed.momentum.mass_flow_rate","kg/s",.0012),
                total=("mass_flow_inlet.feed.thermal.total_temperature","K",309),
                pressure=("pressure_outlet.drain.momentum.gauge_pressure","Pa",101),
                flux=("wall.hot.thermal.heat_flux","W/m^2",24000))
    builds={}
    pins={}
    for i,label in enumerate(("original","change")):
        path=root/(label+".cas.h5")
        text=MASS+THREADS[THREADS.index("(39 (23 "):]
        if i and fault=="inactive": text=text.replace("flow-spec . 0","flow-spec . 1")
        if i and fault=="native": text=text.replace("constant . 101","constant . 102")
        write_settings_case(path,text,i)
        h=cas.fr._hash(path)
        data=dict(case_sha=h,boundaries={})
        slots={}
        source=label+"/settings.json"
        for key,(field,unit,value) in fields.items():
            slots[key]=dict(locator=source+" boundaries."+field,value=value,unit=unit)
            branch=data["boundaries"]
            for part in field.split("."): branch=branch.setdefault(part,{})
            branch.update(option="value",value=value,unit=unit)
        if i and fault=="case": data["case_sha"]=next(iter(builds))
        if i and fault=="reading": branch["value"]=23999
        if i and fault=="units": branch["unit"]="W"
        if i and fault=="mode": branch["option"]="profile"
        if i and fault=="bool": branch["value"]=True
        if i and fault=="missing-key": branch.pop("value")
        if i and fault=="slot-unit": slots["flux"]["unit"]="W"
        if i and fault=="field": slots["flux"]["locator"]=source+" boundaries.wall.other.thermal.heat_flux"
        if i and fault=="frozen": slots["flux"]["value"]=23999
        if i and fault=="escape": slots["rate"]["locator"]="change/../"+slots["rate"]["locator"]
        file=root/source
        file.parent.mkdir()
        file.write_text(wf.encode(data))
        grid=dict(native=h,setup_digest=cas.fr._hash(file))
        if fault=="profile": pins[source]=grid.pop("setup_digest")
        if i and fault=="unpinned": grid.pop("setup_digest")
        if i and fault=="conflicting": pins[source]="f"*64
        if i and fault=="grid": grid["native"]=next(iter(builds))
        if i and fault=="missing": file.unlink()
        if (i and fault=="drift") or (not i and fault=="base"): file.write_bytes(file.read_bytes()+b" ")
        if (i and fault=="cas") or (not i and fault=="parent"): path.write_bytes(b"other")
        builds[h]=dict(fixed="fixed physics",mesh="grid" if axis=="solver" else label,
                       settings=slots,discretization=grid)
    base,h=builds
    item=dict(parent_sha256=base,sha256=h,case=path.name,source="synthetic fixture",
              domain="numerics",origin="NEW_FROM_PAPER")
    proposal=dict(hypothesis="iteration instability",alternative="spatial error",prediction="converge",
        falsifier="limit again",review="reviewed",source=item["source"],axis=axis,
        qoi="bulk",addresses="accuracy/bulk/contrast",veto=False)
    plan=dict(builds=builds,experiments={h:proposal},veto=False,
              conditions={k:dict(role="input",unit=v[1]) for k,v in fields.items()},
              accuracy=dict(bulk=dict(contrast=dict(axis=axis,series=[base,h]))))
    doc=dict(numerical_verification=plan,metrics=dict(bulk={}),improvement=dict(
        corrections=[item],research_agent=True,trial_policy="response-v1"))
    owner=SimpleNamespace(root=root,asset_hash=base,cfg=dict(artifacts=pins),task=root/"task.json",
                          plan=dict(solver="fluent",version="24.2",case="original.cas.h5"))
    owner.task.write_text(wf.encode(doc))
    events=dict(job_key=["host","paper","case","op","fluent",1,2,base],termination="LIMIT_UNCONFIRMED",
        iteration_source="session-v1",reopen_iterations="MEASURED_ZERO",save="VERIFIED",reopen="VERIFIED")
    history=[dict(asset=base,events=events,decision="INVALID",reason=events["termination"],
        verification=dict(asset=base,status=nv.UNKNOWN,reopen="VERIFIED",checks={},termination=events["termination"]))]
    return owner,doc,history,h


def frozen_review(root,doc,labels,fault=None,*,legacy=False):
    """The task cites the response. Only the request pins settings for each CAS."""
    plan=doc["numerical_verification"]
    assets={}
    for name,h in labels.items():
        path=root/name/"settings.json"
        data=wf.read(path)
        data.pop("case_sha")
        path.write_text(wf.encode(data))
        assets[name]=dict(asset=h,settings=cas.fr._hash(path))
        plan["builds"][h]["discretization"]=dict(cells=10,fluid=8,builder="fixture")
    parent,child=labels
    assert assets[parent]["settings"]==assets[child]["settings"]
    if fault=="foreign-parent": assets[parent]["asset"]="a"*64
    if fault=="foreign-child": assets[child]["asset"]="b"*64
    if fault=="swap": assets[parent],assets[child]=assets[child],assets[parent]
    if fault=="missing-tag": del assets[child]
    if fault=="pin": assets[child]["settings"]="d"*64
    if fault=="child-veto": assets[child]["veto"]=True
    if fault=="parent-hold": assets[parent]["hold"]=True
    if fault=="ambiguous-tag": assets["other"]=assets[child]
    if fault=="conflict": plan["builds"][labels[child]]["discretization"]["setup_digest"]="e"*64
    request=root/"review-0123456789abcdef.json"
    response=root/"response-0123456789abcdef.json"
    review=dict(case_id=doc["case_id"],operation_id=doc["operation_id"],assets=assets,metrics=doc["metrics"])
    if fault=="cross-case": review["case_id"]="other"
    if fault=="operation": review["operation_id"]="other"
    if fault=="metrics": review["metrics"]={"temperature":{}}
    if fault=="string": review["paper"]=doc["paper"]
    if fault=="wrong-id": review["paper"]="other"
    if legacy:
        doc["target_figure"]="Fig 7"
        review["case"]=review.pop("case_id")
        review.pop("operation_id")
        figures={}
        for n in ("2","7"):
            path=root/f"sample-Fig{n}-publisher.jpg"
            path.write_bytes(("publisher "+n).encode())
            figures[n]=cas.fr._hash(path)
        metric,=doc["metrics"].values()
        paper=review["paper"]=dict(text_sha256=doc["round_evidence"]["paper_sha256"],figures=figures,
            figure=doc["target_figure"],inputs=doc["inputs"],reference=[300,metric["reference"]],
            interpretation="Published data at the selected flow")
        if fault=="inputs": paper["inputs"]={"different":1}
        if fault=="reference": paper["reference"][1]+=1
        if fault=="x": paper["reference"][0]=True
        if fault=="target": paper["figure"]="Fig 3"
        if fault=="unknown": paper["id"]=doc["paper"]
        if fault=="text": paper["text_sha256"]="a"*64
        if fault=="missing-text": del paper["text_sha256"]
        if fault=="empty": paper["figures"]={}
        if fault=="swap-figures": figures["2"],figures["7"]=figures["7"],figures["2"]
        if fault=="figure-copy": (root/"other-Fig7-publisher.jpg").write_bytes(path.read_bytes())
        if fault=="figure-drift": path.write_bytes(b"other")
        if fault=="figure-missing": path.unlink()
    request.write_text(wf.encode(review))
    answer=dict(request=cas.fr._hash(request),decision=fault if fault in ("VETO","HOLD") else "ACCEPT")
    if legacy:
        answer=dict(request=answer["request"],review={k:dict(asset=h,decision="ACCEPT",reason="input review")
                                                     for k,h in labels.items()})
        result=answer["review"][child]
        if fault=="wrong-asset": result["asset"]=labels[parent]
        if fault=="no-asset": del answer["review"][child]
        if fault=="ambiguous": answer["review"]["other"]=result
        if fault=="wrong-response": answer["paper"]="other"
        if fault=="HOLD": result["decision"]="HOLD"
        if fault=="hold-detail": result["decision"]="HOLD_REVIEW"
        if fault=="VETO": answer["review"][parent]["decision"]="VETO"
    if fault=="no-response": answer.pop("decision")
    if fault=="state": answer["state"]="HOLD"
    response.write_text(wf.encode(answer))
    if fault=="copies":
        second=root/"copy"
        second.mkdir()
        (second/response.name).write_bytes(response.read_bytes())
    ref="Reviewed in "+response.name+" SHA256 "+cas.fr._hash(response)+"."
    plan["review"]="response-v1. "+ref
    item,=[v for v in doc["improvement"]["corrections"] if v["sha256"]==labels[child]]
    item["source"]+=" "+ref
    proposal=plan["experiments"][labels[child]]
    proposal["review"]=ref+" Verify independently after solving."
    if fault=="traversal": plan["review"]=ref.replace("response-","../response-")
    if fault=="duplicate": item["source"]+=" "+ref
    if fault=="different": proposal["review"]=ref.replace("0123","1123")
    if fault=="absent": proposal["review"]="generic review"
    if fault=="qoi": proposal["qoi"]="other"
    if fault=="duplicate-key":
        response.write_text('{"request":"duplicate",'+wf.encode(answer)[1:])
        repeated=ref.replace(ref.split()[-1][:-1],cas.fr._hash(response))
        proposal["review"]=item["source"]=plan["review"]=repeated
    if fault=="missing": request.unlink()
    if fault=="response": response.write_bytes(response.read_bytes()+b" ")
    if fault=="request": request.write_bytes(request.read_bytes()+b" ")
    if fault=="source": (root/child/"settings.json").write_text("{}")
    return request,response


@pytest.mark.parametrize("fault",[None,"foreign-parent","foreign-child","swap","missing-tag","pin",
    "ambiguous-tag","conflict","cross-case","operation","metrics","VETO","HOLD","traversal","duplicate",
    "different","absent","missing","response","request","source","unsealed-task","drift","duplicate-key",
    "child-veto","parent-hold","no-response","state","qoi","copies","string","wrong-id"])
def test_frozen_review_sources(tmp_path,fault):
    from server import managed_job
    owner,doc,history,h=limit_pair(tmp_path.resolve())
    doc.update(paper="sample",case_id="case",operation_id="op")
    owner.identity=wf.local_cases.identity(doc)
    labels=dict(original=owner.asset_hash,change=h)
    request,response=frozen_review(owner.root,doc,labels,fault)
    owner.task.write_text(wf.encode(doc))
    owner.cfg["artifacts"][owner.task.name]=cas.fr._hash(owner.task)
    if fault=="unsealed-task": owner.cfg["artifacts"].clear()
    if fault=="drift": owner.task.write_bytes(owner.task.read_bytes()+b" ")
    item,=doc["improvement"]["corrections"]
    token=managed_job.binding.set(owner)
    try:
        pins={}
        allowed=nv.permitted(doc["numerical_verification"],h,item,history[-1]["verification"],
            history=history,prepared_metrics=doc["metrics"],input_pins=pins)
        assert allowed is (fault in (None,"string"))
        paths=[request,response,*(owner.root/t/"settings.json" for t in labels)]
        assert pins==({h:{p:cas.fr._hash(p) for p in paths}} if allowed else {})
    finally:
        managed_job.binding.reset(token)


@pytest.mark.parametrize("fault",[None,"cross-case","metrics","inputs","target","reference","x","unknown",
    "text","missing-text","artifact","paper-drift","empty","swap-figures","figure-copy","figure-drift",
    "figure-missing","wrong-asset","no-asset","ambiguous","wrong-response","HOLD","hold-detail","VETO","source",
    "request","response","different","cas-drift","task-drift"])
def test_legacy_paper_review(tmp_path,fault):
    from server import managed_job
    owner,doc,history,h=limit_pair(tmp_path.resolve())
    path=owner.root/"paper.txt"
    path.write_bytes(b"frozen source")
    stamp=cas.fr._hash(path)
    doc.update(paper="sample",paper_file=path.name,case_id="channel-300",operation_id="op-300",
        inputs={"flow":300},round_evidence=dict(paper_sha256=stamp),metrics=dict(bulk=dict(reference=.2)))
    owner.identity=wf.local_cases.identity(doc)
    labels=dict(original=owner.asset_hash,change=h)
    request,response=frozen_review(owner.root,doc,labels,fault,legacy=True)
    owner.task.write_text(wf.encode(doc))
    owner.cfg["artifacts"]={owner.task.name:cas.fr._hash(owner.task),path.name:stamp}
    if fault=="artifact": del owner.cfg["artifacts"][path.name]
    if fault=="paper-drift": path.write_bytes(b"other")
    if fault=="task-drift": owner.task.write_bytes(owner.task.read_bytes()+b" ")
    if fault=="cas-drift": (owner.root/"change.cas.h5").write_bytes(b"other")
    item,=doc["improvement"]["corrections"]
    token=managed_job.binding.set(owner)
    try:
        pins={}
        assert nv.permitted(doc["numerical_verification"],h,item,history[-1]["verification"],
            history=history,prepared_metrics=doc["metrics"],input_pins=pins) is (fault is None)
        files=[request,response,*owner.root.glob("*.jpg"),*(owner.root/t/"settings.json" for t in labels)]
        assert pins==({h:{p:cas.fr._hash(p) for p in files}} if fault is None else {})
    finally:
        managed_job.binding.reset(token)


@pytest.mark.parametrize("fault",[None,"profile","inactive","native","case","reading","units","mode",
    "bool","missing-key","slot-unit","field","frozen","escape","unpinned","conflicting","grid","missing","drift","base","cas",
    "parent","owner","task","veto","no-binding"])
def test_separate_limit_sources(tmp_path,fault):
    from server import managed_job,next_review
    owner,doc,history,h=limit_pair(tmp_path.resolve(),fault=fault)
    doc["numerical_verification"]["review"]="response-v1 input verification"
    owner.task.write_text(wf.encode(doc))
    if fault=="owner": owner.asset_hash=h
    if fault=="task": owner.task.write_text("{}")
    pin=wf.digest([doc,history])
    token=managed_job.binding.set(None if fault=="no-binding" else owner)
    try:
        record=next_review.untried(doc,history,{h:{}} if fault=="veto" else {})[h]
        assert record["eligible_for_review"] is (fault in (None,"profile"))
        assert not record["diagnostic_only"]
        if fault!="veto":
            pins={}
            item,=doc["improvement"]["corrections"]
            assert nv.permitted(doc["numerical_verification"],h,item,history[-1]["verification"],
                history=history,prepared_metrics=doc["metrics"],input_pins=pins)==record["eligible_for_review"]
            paths=[owner.root/label/"settings.json" for label in ("original","change")]
            assert pins==({h:{p:cas.fr._hash(p) for p in paths}} if record["eligible_for_review"] else {})
        assert wf.digest([doc,history])==pin
    finally:
        managed_job.binding.reset(token)


@pytest.mark.parametrize("field,unit,key,value",[
    ("momentum.mass_flow_rate","kg/s","mass-flow",.0012),
    ("thermal.total_temperature","K","t0",309)])
def test_mass_inlet_mode(field,unit,key,value):
    def read(block=MASS,units=unit,energy=True):
        return cas.constant(block,ZONES,INLET+field,units,energy)["reopened"]
    assert read()==value
    if unit=="K":
        with pytest.raises(ValueError):
            read(energy=False)
    with pytest.raises(ValueError):
        read(units="kg")
    for old,new in (("flow-spec . 0","flow-spec . 1"),("frame-of-reference . 0","frame-of-reference . 1"),
                    ("open-channel? . #f","open-channel? . #t"),("phase-spec . 0","phase-spec . 1"),
                    ("system-coupling? . #f","system-coupling? . #t")):
        with pytest.raises(ValueError):
            read(MASS.replace(old,new))
    line=next(s for s in MASS.splitlines() if s.startswith(" ("+key+" "))
    with pytest.raises(ValueError):
        read(MASS.replace(line,line.replace('profile ""','profile "inlet"')))


def test_mass_inlet_checkpoint(tmp_path):
    h5py=pytest.importorskip("h5py")
    path=tmp_path/"result.cas.h5"
    with h5py.File(path,"w") as f:
        f["settings/Version"]=[b"24.2"]
        f["settings/Solver"]=[b"ANSYS_FLUENT"]
        f["settings/Thread Variables"]=[MASS.encode()]
        f["settings/Rampant Variables"]=[b"(temperature/solve? #t)"]
        f["meshes/1/faces/zoneTopology/name"]=[b"feed"]
        f["meshes/1/faces/zoneTopology/id"]=[19]
    row=dict(folder=str(tmp_path),input_sha256="base",saved={path.name:cas.fr._hash(path)},readback=dict(pid=42))
    settings=dict(rate=dict(locator=INLET+"momentum.mass_flow_rate",unit="kg/s"),
                  total=dict(locator=INLET+"thermal.total_temperature",unit="K"))
    plan=dict(builds=dict(base=dict(settings=settings)),conditions={k:dict(role="input",
        effective="setting_"+k,unit=s["unit"]) for k,s in settings.items()})
    observations={}
    assert cas.bind(plan,row,observations)==dict(setting_rate=.0012,setting_total=309)
    assert observations["setting_rate"]["solution_reader_pid"]==42
    with h5py.File(path,"a") as f:
        f["settings/Thread Variables"][0]=MASS.replace("309","310").encode()
    assert cas.bind(plan,row,{})==dict(setting_rate=None,setting_total=None)


@pytest.mark.parametrize("field,unit,value",[
    ("velocity_inlet.feed.momentum.velocity","m/s",1.8),
    ("velocity_inlet.feed.thermal.temperature","K",90),
    ("pressure_outlet.drain.momentum.gauge_pressure","Pa",101),
    ("wall.hot.thermal.heat_flux","W/m^2",24000)])
def test_cas_constant(field,unit,value):
    assert cas.constant(THREADS,ZONES,"boundaries."+field,unit,True)["reopened"]==value


@pytest.mark.parametrize("fault",["profile","mode","id","duplicate","energy","unbound","ok"])
def test_setting_is_not_field(fault,monkeypatch):
    d,row,e=fixture("fluent")
    plan=d["numerical_verification"]
    plan["builds"]["grid"]["settings"]["cold"]["locator"]=TEMP
    plan["conditions"]["cold"]["effective"]="setting_cold"
    row.update(folder=".",saved={"result.cas.h5":"abc"})
    row["readback"].update(pid=9)
    row["readback"]["raw"]["setting_cold"]=90
    threads=THREADS
    if fault=="profile":
        threads=threads.replace('profile ""','profile "external"')
    if fault=="mode":
        plan["builds"]["grid"]["settings"]["cold"]["locator"]=TEMP.replace("temperature","unknown")
    if fault=="duplicate":
        threads+=THREADS
    def read(path,digest,reader_version=None):
        assert digest=="abc"
        if fault=="unbound":
            raise ValueError("wrong checkpoint")
        return threads,([] if fault=="id" else ZONES),fault!="energy"
    monkeypatch.setattr(cas,"read_case",read)
    result=review(d,row,e)
    assert result["status"]==(nv.SUPPORTED if fault=="ok" else nv.UNKNOWN)
    if fault=="ok":
        assert result["observations"]["setting_cold"]["case_sha256"]=="abc"
        row["readback"]["raw"]["wall"]=93
        assert review(d,row,e)["status"]==nv.CONFLICT


@pytest.mark.parametrize("version",["24.2","25.2"])
def test_file_and_zone_binding(tmp_path,version):
    h5py=pytest.importorskip("h5py")
    path=tmp_path/"result.cas.h5"
    with h5py.File(path,"w") as h:
        h["settings/Version"]=[version.encode()]
        h["settings/Solver"]=[b"ANSYS_FLUENT"]
        h["settings/Thread Variables"]=[THREADS.encode()]
        h["settings/Rampant Variables"]=[b"(temperature/solve? #t)"]
        h["meshes/1/faces/zoneTopology/id"]=[19,23,42]
        h["meshes/1/faces/zoneTopology/name"]=[b"feed;drain;hot"]
    assert cas.read_case(path,cas.fr._hash(path),version)==(THREADS,ZONES,True)
    if version=="25.2":
        with pytest.raises(ValueError,match="version"):
            cas.read_case(path,cas.fr._hash(path))
    with pytest.raises(ValueError,match="version"):
        cas.read_case(path,cas.fr._hash(path),"24.2" if version=="25.2" else "25.2")
    with pytest.raises(ValueError,match="changed native"):
        cas.read_case(path,"different")


def test_read_only_review(tmp_path,monkeypatch):
    root=tmp_path/"work"
    root.mkdir()
    task=root/"task.json"
    d,row,e=fixture("fluent")
    cfg=d["improvement"]=dict(trial_policy="response-v1",research_agent=True,corrections=[])
    d["revision"]=dict(authorized=True)
    task.write_text(wf.encode(d))
    row.update(job_root_pid=18,job_created=123,first_submit_ns=time.time_ns()-1,
               deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11,saved={})
    row["readback"]["pid"]=19
    evidence=review(d,row,e)
    trial=dict(asset="grid",verification=evidence,events=e,decision="VERIFY",elapsed_s=42,
               selected_after=None,scores=evidence["paper_scores"])
    report=dict(deadline_ns=row["deadline_ns"],binding=dict(trial_policy_sha256=wf.digest(cfg),
        verification_sha256=wf.digest(d["numerical_verification"])))
    monkeypatch.setattr(sr.next_review,"sealed_history",lambda task:(d,[row],[trial],None,report))
    monkeypatch.setattr(sr.campaign,"ledger_rows",lambda task:[row])
    monkeypatch.setattr(managed_workflow,"boot_marker",lambda:dict(started_ns=1))
    calls=[]
    def consult(payload,until,**kw):
        calls.append(payload["role"])
        assert until==row["deadline_ns"]
        return dict.fromkeys(kw["schema"]["required"],"mock")
    monkeypatch.setattr(research_agent,"consult",consult)
    out=tmp_path/"out"
    path=sr.append(task,out)
    assert not calls and wf.read(path)["execution_authorized"] is False
    answer=sr.append(task,out,True)
    assert sr.append(task,out,True)==answer and calls==["propose","review"]
    assert list(root.iterdir())==[task]
    with pytest.raises(ValueError):
        sr.append(task,root)
    row["deadline_ns"]=report["deadline_ns"]=time.time_ns()-1
    with pytest.raises(TimeoutError):
        sr.append(task,out,True)
