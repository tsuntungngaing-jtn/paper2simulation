"""Synthetic integration. No vendor runtime, process approval or physical validation."""
import asyncio
import json
import socket
from contextlib import nullcontext
import zipfile

import pytest

from scripts import check_comsol_java as java
from server import managed_workflow as managed, rng_closure, rng_inspect as probe, rng_native as wall


def parameters():
    values=dict.fromkeys(wall.UNITS,1.)
    values.update(bodyL=.12,spanW=.02,ductH=.015,baseT=.004,sideT=.002,tailL=.025,
                  hotStart=.03,hotEnd=.075,postR=0,postX=.05,pickTol=1.e-7,
                  rngHmin=.0001,rngHmax=.002,rngGap=.0005)
    return values


def reviewed(veto=False):
    return dict(veto=veto,review="synthetic test",signals=wall.signals(),
                wall_model=dict(method="rng-equilibrium",attached_high_re=True,matching_surface="gap",
                                inlet_basis="k and epsilon",outlet_basis="forward",regime_basis="fixture"))


def test_initial_branch_is_advisory_only():
    p=parameters()
    p.update(rngK0=.15598551273789665,rngRho=1.1769955884,rngMu=1.8537340509e-5,
             rngCmuW=.0845,rngKappa=.41,rngElog=9.8)
    code=wall.render(p)
    assert "y+=6.7601094, outside the momentum log branch" in wall.initial_warning(p)
    assert wall.verify(code)==p and code==wall.render(p)
    p.update(rngK0=1.e-300,rngMu=1.e200)
    assert "unavailable" in wall.initial_warning(p)


def test_attached_channel(tmp_path):
    p=parameters()
    text=wall.render(p)
    assert wall.verify(text)==p and rng_closure.implementation(text)
    assert "rngDrag*(rngUx*test(u)" in text and "log(rngEw/rngE0)" in text
    assert '"joint","g","rngHeat/1[W/m]"' in text and '"joint","g","-rngHeat/1[W/m]"' in text
    assert "rngMuEff" in text and "rngStatic" in text and "setSolveFor" in text
    assert "runAll" not in text and "runAll" not in probe.PROBE and "isEmpty()" in probe.PROBE
    with pytest.raises(ValueError,match="changed native"):
        rng_closure.implementation(text.replace("-rngHeat/","rngHeat/"))
    asset=tmp_path/"NativeRecipe.java"
    asset.write_text(text,encoding="utf8")
    doc=dict(numerical_verification=reviewed())
    wall.check_scope(doc,asset)
    rng_closure.check_release(doc,asset,None)
    doc["numerical_verification"]["signals"]["heatedPower"]["selection"]="joint"
    with pytest.raises(ValueError,match="signal"):
        wall.check_scope(doc,asset)
    plan=doc["numerical_verification"]=reviewed()
    plan["balances"]=dict(mass=dict(outward={"rngInlet":"massIn"}))
    with pytest.raises(ValueError,match="outward"):
        wall.check_scope(doc,asset)


@pytest.mark.parametrize("change",[dict(postR=-1),dict(postR=.015),dict(rngGap=0),dict(rngGap=.011),
    dict(rngE0=float("nan")),dict(rngKin=True),dict(rngTin='");m.study("std1").run();'),
    dict(extra=42),dict(hotStart=.11),dict(rngHmin=.1)])
def test_invalid_channel(change):
    with pytest.raises(ValueError):
        wall.render(dict(parameters(),**change))


def test_wake_not_inferred_from_geometry(tmp_path):
    asset=tmp_path/"NativeRecipe.java"
    asset.write_text(wall.render(dict(parameters(),postR=.001)),encoding="utf8")
    plan=reviewed()
    doc=dict(numerical_verification=plan)
    with pytest.raises(ValueError,match="separation"):
        wall.check_scope(doc,asset)
    plan["wall_model"].update(wake_evidence=True)
    with pytest.raises(ValueError,match="separation"):
        wall.check_scope(doc,asset)
    plan["wall_model"].update(attached_high_re=False)
    with pytest.raises(ValueError,match="attachment"):
        wall.check_scope(doc,asset)


@pytest.mark.parametrize("key,value",[("minStress",0),("momentumBranch",-1),("heatBranch",0),
                                      ("backOut",1),("backIn",1),("minResistance",-1)])
def test_bad_wall_blocks_numerical_support(tmp_path,key,value):
    from test_numerical_verification import fixture,review
    asset=tmp_path/"NativeRecipe.java"
    asset.write_text(wall.render(parameters()),encoding="utf8")
    doc,row,events=fixture()
    row.update(folder=str(tmp_path),input_sha256=managed.sha(asset))
    doc["numerical_verification"].update(reviewed())
    doc["numerical_verification"]["balances"]={}
    values={name:dict(reopened=0 if name.startswith("back") else 1,
                      computed=0 if name.startswith("back") else 1) for name in wall.signals()}
    assert not wall.applicability(values)
    values[key]=dict(reopened=value,computed=value)
    row["readback"]["quantities"].update(values)
    result=review(doc,row,events)
    assert result["status"]!="SUPPORTED" and key in result["wall_gaps"][0]
    assert result["checks"]["wall/validity"]["status"]=="NEEDS_EVIDENCE"


def test_post_force_on_either_fluid_side():
    # Reverse both the COMSOL interface orientation and the active trace.
    # The outward normal from the fluid is (3/5,4/5,0) in either convention.
    signals=wall.signals(dict(parameters(),postR=.001))
    for sign in (1,-1):
        fields=dict(nx=.6*sign,ny=.8*sign,nz=0,p=10,rngStatic=7,rngMuEff=2,
                    ux=1,uy=-1,vx=4,uz=0,wx=0,
                    down=lambda x:x if sign==1 else 0,up=lambda x:x if sign==-1 else 0)
        def traction(key):
            return eval(signals[key]["expression"],{"__builtins__":{}},fields)
        assert traction("postPressureX")==pytest.approx(6)
        assert traction("postViscousX")==pytest.approx(-7.2)


def test_post_scope_rejects_missing_or_overlapping_tractions(tmp_path):
    asset=tmp_path/"NativeRecipe.java"
    p=dict(parameters(),postR=.001)
    code=wall.render(p)
    asset.write_text(code,encoding="utf8")
    plan=reviewed()
    plan["signals"]=wall.signals(p)
    plan["wall_model"]["wake_evidence"]="synthetic scope only"
    doc=dict(numerical_verification=plan)
    assert "postFaces(m,false)" in code and "flat.removeAll(post)" in code
    assert "rngPost" not in wall.render(parameters())
    for bad in (dict(rngWall="dragWall"),dict(wall.POST_MOMENTUM,rngWall="dragWall"),
                dict(wall.POST_MOMENTUM,rngPost="postViscousX"),
                dict(wall.POST_MOMENTUM,rngFlat="postReactionX"),
                dict(rngInlet="momentumInX",rngOutlet="momentumOutX",rngFlat="dragFlat")):
        plan["balances"]=dict(momentum=dict(outward=bad))
        with pytest.raises(ValueError,match="outward"):
            wall.check_scope(doc,asset)
    plan["balances"]=dict(momentum=dict(outward=wall.POST_MOMENTUM))
    wall.check_scope(doc,asset)
    for key,field,bad in (("postPressureX","unit","Pa"),("postViscousX","selection","rngWall"),
                          ("postReactionX","normal","inward"),("postReactionX","expression","postPressureX-postViscousX")):
        plan["signals"]=wall.signals(p)
        plan["signals"][key][field]=bad
        with pytest.raises(ValueError,match="signal"):
            wall.check_scope(doc,asset)
    with pytest.raises(ValueError,match="changed native"):
        wall.verify(code.replace("down(p)-up(p)","up(p)-down(p)"))


@pytest.mark.parametrize("post",[False,True])
def test_reopened_channel_drives_bulk_balance_and_frozen_score(tmp_path,post):
    from test_numerical_verification import fixture,review,criterion
    asset=tmp_path/"NativeRecipe.java"
    p=parameters()
    if post:
        p["postR"]=.001
    asset.write_text(wall.render(p),encoding="utf8")
    doc,row,events=fixture()
    row.update(folder=str(tmp_path),input_sha256=managed.sha(asset))
    plan=doc["numerical_verification"]
    plan.update(reviewed(),regime="steady incompressible heat transfer",equations=["mass","energy"],
                balances={},conditions={},accuracy={})
    plan["signals"]=wall.signals(p)
    quantities=dict.fromkeys(plan["signals"],1.)
    if post:
        plan["wall_model"]["wake_evidence"]="synthetic"
        plan["equations"].append("momentum")
        quantities.update(momentumInX=-9,momentumOutX=3,dragFlat=2,dragWall=7,
                          postPressureX=5,postViscousX=-1)
    quantities.update(backOut=0,backIn=0,flowIn=.5,areaIn=.25,densityIn=2,viscosityIn=.01,
        rectangularDh=.2,inConduction=1,enthalpyIn=0,outConduction=0,enthalpyOut=5,jointPower=6,
        massInOutward=-1,massOut=1,pressIn=5,pressBody=2,pressExit=1,peakBase=320,
        temperatureIn=300,heatedPower=10,bodyLength=1)
    # Only package arithmetic, no expressions from a task.
    for key,(_,expr,_) in wall.reports(post)[1].items():
        quantities[key]=eval(expr,{"__builtins__":{}},quantities)
    assert quantities["bodyFanning"]==pytest.approx(.0375)
    assert quantities["bodyDarcy"]==pytest.approx(.15)
    assert quantities["channelResistance"]==2 and quantities["dpTotal"]==4
    row["readback"]["quantities"]={k:dict(computed=v,reopened=v) for k,v in quantities.items()}
    doc["metrics"]=dict(pressure=dict(key="dpBody",definition="body",unit="Pa",reference=3,source="fixture"))
    plan["conditions"]["bulk"]=dict(kind="bulk_re",role="response",unit="1",area="areaIn",
        density="densityIn",viscosity="viscosityIn",length="rectangularDh",normal="inward",
        volume="flowIn",definition="constant_property_bulk")
    terms=[("mass","kg/s",["massInOutward","massOut"]),
           ("energy","W",["energyInOutward","energyOut","jointOutward"])]
    if post:
        terms.append(("momentum","N",wall.POST_MOMENTUM.values()))
    for equation,unit,keys in terms:
        outward={plan["signals"][k]["selection"]:k for k in keys}
        spec=criterion("balance/"+equation,unit,0,equation=equation,control_volume="fluid",
            window="steady",regime="steady",frame="fixed",flux_kind="field_integral",
            storage=0,source=0,storage_definition="steady",source_definition="no generation",
            faces=list(outward),outward=outward)
        spec["budget"]["scope"]=plan["regime"]
        plan["balances"][equation]=spec
    result=review(doc,row,events)
    assert result["checks"]["condition/bulk"]["actual"]==80
    assert result["checks"]["balance/mass"]["residual"]==result["checks"]["balance/energy"]["residual"]==0
    assert result["paper_scores"]["pressure"]["status"]=="PASS" and result["status"]=="NEEDS_EVIDENCE"
    if post:
        assert result["checks"]["balance/momentum"]["residual"]==0
        assert result["observations"]["postViscousX"]["reopened"]==-1
        pairs=row["readback"]["quantities"]
        pairs["postPressureX"]["reopened"]=-5
        assert "inconsistent native/reopened" in str(review(doc,row,events)["gaps"])
        pairs["postPressureX"]["computed"]=-5
        assert "inconsistent post reaction" in str(review(doc,row,events)["gaps"])
        del pairs["postPressureX"]
        assert "postPressureX" in str(review(doc,row,events)["gaps"])


def test_bundled_compiler_only(tmp_path,monkeypatch):
    plugins=tmp_path/"plugins"
    plugins.mkdir()
    java_dir=tmp_path/"java/win64/jre/bin"
    java_dir.mkdir(parents=True)
    (java_dir/"java.exe").touch()
    with pytest.raises(FileNotFoundError):
        java.tools(tmp_path,allow_batch=True)
    def jar(name):
        with zipfile.ZipFile(plugins/name,"w") as z:
            z.writestr("org/eclipse/jdt/internal/compiler/batch/Main.class","fixture")
    jar("org.eclipse.jdt.core_3.test.jar")
    assert java.tools(tmp_path,allow_batch=True)==java_dir
    assert java.compiler(tmp_path)[-1]=="-11"
    (plugins/"com.comsol.api.jar").touch()
    def run(cmd,**kw):
        from pathlib import Path
        args=Path(next(x[1:] for x in cmd if str(x).startswith("@"))).read_text()
        assert "com.comsol.api.jar" in args and "*" not in args and "-proc:none" in cmd
    monkeypatch.setattr(java.subprocess,"run",run)
    java.compile_sources(tmp_path,tmp_path,["recipe.java"],extra=True)
    jar("org.eclipse.jdt.core.compiler.batch_test.jar")
    with pytest.raises(FileNotFoundError):
        java.compiler(tmp_path)
    (java_dir/"javac.exe").touch()
    assert java.compiler(tmp_path)==[java_dir/"javac.exe"]


@pytest.mark.parametrize("scenario",["same","default","invalid","changed","tree","busy","pin","occupied","version"])
def test_inspection_boundary(tmp_path,monkeypatch,scenario):
    output=tmp_path/"fresh"
    src=tmp_path/"inspect.json"
    src.write_text(json.dumps(dict(host=socket.gethostname(),action="INSPECT_UNSOLVED",
        authorization_ref="synthetic",operation_id="inspection",timeout_s=60,root=str(tmp_path),
        version=[6,3],parameters=parameters())),encoding="utf8")
    if scenario in ("default","invalid"):
        config=json.loads(src.read_bytes())
        config.pop("timeout_s")
        if scenario=="invalid":
            config["timeout_s"]=0
        src.write_text(json.dumps(config))
    pin=managed.sha(src)
    calls=[]
    monkeypatch.setattr(probe,"lock_input",lambda p:nullcontext())
    monkeypatch.setattr(probe,"compile_probe",lambda *args:["fixture"])
    monkeypatch.setattr(java,"compiler",lambda p:[src])
    host=probe.standalone
    monkeypatch.delenv("P2S_ENROLLMENT",raising=False)
    monkeypatch.setattr(host,"managed",lambda env:False)
    monkeypatch.setattr(host,"exclusive",nullcontext)
    monkeypatch.setattr(host,"discover",lambda root:tmp_path)
    monkeypatch.setattr(host,"version",lambda root:[6,4] if scenario=="version" else [6,3])
    monkeypatch.setattr(host,"observe",lambda:dict(load=0,freeKiB=10**8,
                        processes=[dict(ProcessId=500)] if scenario=="busy" else []))
    def worker(cmd,folder,env,log,left,release):
        assert 0<left<=(host.WORKER_TIMEOUT_S if scenario=="default" else 60)
        pid=120+len(calls)
        release(pid)
        mode=cmd[-1]
        calls.append(mode)
        (folder/(mode+".txt")).write_text(mode if scenario=="tree" else "tree")
        if mode=="build" or scenario=="changed":
            (folder/"unsolved.mph").write_bytes(mode.encode())
        return pid
    monkeypatch.setattr(host,"owned",worker)
    if scenario=="occupied":
        output.mkdir()
    if scenario in ("same","default"):
        report=probe.inspect(src,pin,output)
        assert report["state"]=="UNSOLVED_TREE_REOPENED" and report["submissions"]==0
        assert report["first_submit_ns"] is None and report["scientific_pass"]=="NOT_RUN"
        assert report["workers"]==dict(build=120,reopen=121)
    else:
        with pytest.raises((ValueError,FileExistsError)):
            probe.inspect(src,"wrong" if scenario=="pin" else pin,output)
        assert not (output/"inspection.json").exists()
    assert calls==(["build","reopen"] if scenario in ("same","default","changed","tree") else [])


def test_inspection_mcp_reports_actual_process_without_study(tmp_path):
    import os
    api=probe.create(tmp_path/"missing","pin",tmp_path)
    tools=asyncio.run(api.list_tools())
    assert {t.name for t in tools}=={"inspection_status","inspect_unsolved"}
    status=json.loads(asyncio.run(api.call_tool("inspection_status",{}))[0].text)
    assert status["pid"]==os.getpid() and status["native_execution"]=="NOT_PROBED"
    assert status["capabilities"]==["inspect_unsolved"]
    assert "server.rng_native.render" in status["code_sha256"]


def test_loaded_code_survives_read_only_references_and_detects_replacement(monkeypatch):
    import hashlib, marshal
    from server import numerical_verification as nv
    initial=managed.runtime_identity()
    assert initial["code_sha256_algorithm"]=="sha256-marshal2-tagged-constants-v1"
    for f in (wall.render,nv.assess):
        name=f.__module__+"."+f.__qualname__
        code=f.__code__
        held=code.co_consts
        assert managed.runtime_identity()==initial
        legacy=managed.runtime_identity(legacy=True)
        assert "code_sha256_algorithm" not in legacy
        assert legacy["code_sha256"][name]==hashlib.sha256(marshal.dumps(code)).hexdigest()
        del held
        assert managed.runtime_identity()==initial
        with monkeypatch.context() as patch:
            patch.setattr(f,"__code__",code.replace(co_consts=code.co_consts+("different",)))
            assert managed.runtime_identity()["code_sha256"][name]!=initial["code_sha256"][name]
        assert managed.runtime_identity()==initial


def test_runtime_constants_keep_nested_code_types_and_slice_bounds():
    encode=managed._runtime_bytes
    assert encode(slice(None,2))!=encode((None,2,None))
    assert encode(slice(1,2))!=encode(slice(1,3))
    assert encode(frozenset((1,2)))==encode(frozenset((2,1)))!=encode((1,2))
    def source(body):
        return compile("def inner(x): return "+body,"same.py","exec")
    assert encode(source("x+1"))!=encode(source("x+2"))
    assert encode(source("x+1"))!=encode(source("x-1"))
