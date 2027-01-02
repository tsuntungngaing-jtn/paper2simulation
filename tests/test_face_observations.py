"""Synthetic saved fields. No Fluent API, process, or production reads."""
import hashlib
import pytest

from server.face_observations import reconstruct

def pair(root, fault=None, *, index=0, version="24.2"):
    h5py=pytest.importorskip("h5py")
    case=root/"result.cas.h5"
    data=root/"result.dat.h5"
    # Two ports share the same named zone. Split only the first inlet into
    # triangles. Cell witnesses lie between x=0 (inlet) and x=1 (outlet).
    with h5py.File(case,"w") as c:
        c["settings/Version"]=[version.encode()]
        c["settings/Solver"]=[b"ANSYS_FLUENT"]
        c["settings/Thread Variables"]=[b"(39 (40 mass-flow-inlet feed 1)(\n))\n(39 (41 pressure-outlet drain 1)(\n))"]
        c["settings/Rampant Variables"]=[b""]
        m=c.create_group("meshes/1")
        z=m.create_group("faces/zoneTopology")
        z["id"]=[40,42 if fault=="zone" else 41]
        z["name"]=[b"feed;drain"]
        z["minId"]=[1,3 if fault=="overlap" else 4]
        z["maxId"]=[3,5]
        m["nodes/coords/1"]=[[x,y*(1+index),z] for x in (0.,1.)
                             for y,z in ((0,0),(0,1),(1,1),(1,0),(2,0),(2,1),(3,1))]
        m["faces/nodes/1/nnodes"]=[3,3,3,4,3]
        p=[1,2,3,1,3,4,5,6,7,8,9,10,11,12,13,14]
        if fault=="duplicate":
            p[3:6]=[3,2,1]
        if fault=="bad index":
            p[0]=0
        m["faces/nodes/1/nodes"]=p
        m["faces/c0/1"]=[1,1,2,1,2]
        m["faces/c0/1"].attrs.update(minId=[1],maxId=[5])
        if fault=="interior":
            m["faces/c1/1"]=[2]
            m["faces/c1/1"].attrs.update(minId=[1],maxId=[1])
    with h5py.File(data,"w") as d:
        f=d.create_group("results/1/phase-1/faces")
        for key,values in dict(SV_FLUX=[-3.-index,1.,-2.,4.+index,0.],SV_U=[5.,-2.,4.,3.,0.],
                               SV_V=[0.,0.,0.,1.,0.],SV_W=[0.]*5,SV_DENSITY=[1.]*5).items():
            if (fault=="no density" and key=="SV_DENSITY") or (fault=="no velocity" and key=="SV_W"):
                continue
            if fault=="sign" and key=="SV_FLUX":
                values[0]=3.
            for block,a,b in (("1",1,2),("2",3,5)):
                ds=f.create_dataset(key+"/"+block,data=values[a-1:b])
                ds.attrs.update(minId=[a],maxId=[b])
        if fault=="units":
            f["SV_FLUX/1"].attrs["units"]="lb/s"
        if fault=="hole":
            del f["SV_FLUX/1"]
        if fault=="repeat":
            f["SV_FLUX/3"]=f["SV_FLUX/1"]
        if fault=="external":
            del f["SV_FLUX/1"]
            f["SV_FLUX/1"]=h5py.ExternalLink("unbound.h5","/SV_FLUX")
        if fault=="multiphase":
            d.create_group("results/1/phase-2")
    return dict(folder=str(root.resolve()),saved={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                                                 for p in (case,data)})


@pytest.mark.parametrize("version",["23.1","23.1.0","24.2"])
def test_outward_and_local_decomposition(tmp_path,version):
    row=pair(tmp_path,version=version)
    result=reconstruct(row)
    assert result["gaps"]==[]
    assert result["geometry"]["by_zone"]==dict(feed=1.5,drain=1.5)
    assert result["forward_flux"]["by_zone"]==dict(feed=5.,drain=4.)
    assert result["reverse_flux"]["by_zone"]==dict(feed=1.,drain=0.)
    assert result["per_branch_flux"]["by_zone"]==dict(feed=[2.,2.],drain=[4.,0.])
    assert result["zones"]["feed"]["ports"][0]==dict(first_face_id=1,face_count=2,area_m2=1.,
        outward_area_vector_m2=[-1.,0.,0.],bounds_m=[[0.,0.,0.],[0.,1.,1.]],
        forward_kg_s=3.,reverse_kg_s=1.,net_kg_s=2.)
    assert result["zones"]["feed"]["discrete_outward_kg_s"]==-4.
    # Cross-check direction, not equality between field and conservative flux.
    assert result["zones"]["feed"]["field_outward_kg_s"]==-3.5
    assert result["profile"]["by_zone"]["feed"]==pytest.approx((86/9)**.5)
    assert result["transverse"]["by_zone"]["drain"]==pytest.approx((2/3)**.5)
    assert result==reconstruct(row)
    assert len(list(tmp_path.iterdir()))==2


def test_252_saved_face_version(tmp_path):
    row=pair(tmp_path,version="25.2")
    assert not reconstruct(dict(row,readback=dict(version="25.2.0")))["gaps"]
    with pytest.raises(ValueError):
        reconstruct(dict(row,readback=dict(version="24.2")))


def test_saved_face_release_must_match_reader(tmp_path):
    with pytest.raises(ValueError,match="case format"):
        reconstruct(pair(tmp_path,version="unknown"))
    row=pair(tmp_path,version="23.1")
    with pytest.raises(ValueError,match="reader version"):
        reconstruct(dict(row,readback=dict(version="24.2")))
    assert reconstruct(dict(row,readback=dict(version="23.1.0")))["gaps"]==[]


def test_partial_field_keeps_discrete_observations(tmp_path):
    result=reconstruct(pair(tmp_path,"no density"))
    assert result["forward_flux"]["by_zone"]["feed"]==5.
    assert "profile" in result and result["gaps"]==["missing face field SV_DENSITY"]
    assert "field_outward_kg_s" not in result["zones"]["feed"]
    result=reconstruct(pair(tmp_path,"no velocity"))
    assert result["gaps"]==["missing face field SV_W"]
    assert "profile" not in result and "transverse" not in result


def test_frozen_face_conditions_do_not_reuse_net_or_aggregate_ports(tmp_path):
    from server import numerical_verification as nv
    from test_numerical_verification import criterion
    obs=reconstruct(pair(tmp_path))
    plan=dict(version="fixture",dataset="saved",solution="final",signals={},conditions={},
              flow=dict(branches=["branch"],uniform_inlet=True))
    observed={}
    reads=[]
    read=nv.read_from(plan,dict(solver="fluent",readback={"raw":[{"forward_flux":[999]}]}),
                      observed,saved_faces=lambda:reads.append(True) or obs)
    def check(key,unit,**options):
        name="branch" if key=="per_branch_flux" else key
        plan["signals"][key]=dict(dict(source="fluent_saved_face",expression=key,selection="feed",
                                       normal="inward",unit=unit,window="steady"),**options)
        spec=plan["conditions"][name]=criterion("condition/"+name,unit,0,
            role="realization",observed=key,paper=0)
        out={}
        nv.condition(out,spec,read,{},name,"fluent")
        return out
    for key in ("forward_flux","reverse_flux","profile","transverse"):
        out=check(key,obs[key]["unit"])
        assert out["actual"]==obs[key]["by_zone"]["feed"]
        assert observed[key]["zone_id"]==40
        assert out["status"]==(nv.CONFLICT if out["actual"] else nv.SUPPORTED)
    assert reads==[True]
    with pytest.raises(ValueError,match="single identified branch"):
        check("per_branch_flux","kg/s")
    # A named single opening only, never the sum across unrelated ports.
    obs["per_branch_flux"]["by_zone"]["feed"]=[3.]
    obs["zones"]["feed"]["ports"]=obs["zones"]["feed"]["ports"][:1]
    assert check("per_branch_flux","kg/s")["actual"]==3.
    for field in (dict(normal="outward"),dict(selection="drain"),dict(selection="absent"),
                  dict(window="transient"),dict(expression="reverse_flux"),dict(factor="space")):
        with pytest.raises(ValueError):
            check("forward_flux","kg/s",**field)
    with pytest.raises(ValueError):
        check("profile","kg/s")
    with pytest.raises(ValueError,match="inlet measurement"):
        check("profile","m/s",selection="drain",normal="outward")
    plan["conditions"]["transverse"]["role"]="response"
    with pytest.raises(ValueError,match="prescribed inlet"):
        read("transverse","m/s",face_condition="transverse")
    del obs["reverse_flux"]
    with pytest.raises(ValueError):
        check("reverse_flux","kg/s")
    with pytest.raises(ValueError):
        read("transverse","m/s")  # Cannot use a condition as a balance or numerical axis.


def test_no_momentum_terms_triggers_the_existing_momentum_diagnosis():
    from server.next_review import brief
    for gap in ("missing momentum balance","balance/momentum: missing pressure","missing energy balance"):
        packet=brief({},{"verification":{"gaps":[gap]}},{"state":"DIAGNOSE"})
        assert any(v["axis"]=="momentum" for v in packet["checks"])==("momentum" in gap)
        assert packet["execution_authorized"] is False
    packet=brief({},{"verification":{"gaps":["accuracy/q/local: incomplete factor inventory"]}},
                 {"state":"DIAGNOSE"})
    assert any(v["axis"]=="discretization" for v in packet["checks"])


@pytest.mark.parametrize("fault",["sign","hole","repeat","zone","overlap","bad index","interior","duplicate",
                                  "units","external","multiphase","result.cas.h5","result.dat.h5"])
def test_reject_unsafe_readback(tmp_path,fault):
    row=pair(tmp_path,fault)
    if fault in row["saved"]:
        with (tmp_path/fault).open("ab") as f:
            f.write(b"changed")
    with pytest.raises(ValueError):
        reconstruct(row)


@pytest.mark.parametrize("fault",["foreign_trial","reader","owner","advanced","wrong_job",
                                  "binding","foreign_pair","members","altered_pair","foreign_reader"])
def test_only_original_zero_step_trial_can_supply_fields(tmp_path, monkeypatch, fault):
    from contextlib import nullcontext
    from test_revision_limit import archive
    from server import face_observations, round_events, saved_face_review as review

    owner,base,row,folder=archive(tmp_path.resolve(),fault,converged=True)
    events=round_events.describe(row)
    link=dict(job=events["job_key"],terminal=row["terminal_sha256"],checkpoint=row["saved"],
              plan=row["plan_sha256"],verification="plan",readback=review.wf.digest(row["readback"]))
    trial=dict(verification=dict(binding=link),asset=row["input_sha256"],events=events)
    if fault=="wrong_job":
        link["job"]=events["job_key"][:-2]+[999,row["input_sha256"]]
    if fault=="foreign_trial":
        link["terminal"]="f"*64
    if fault=="foreign_reader":
        link["readback"]="f"*64
    if fault=="foreign_pair":
        link["checkpoint"]={**row["saved"],"result.dat.h5":"f"*64}
    if fault=="altered_pair":
        (folder/"result.dat.h5").write_bytes(b"changed")
    monkeypatch.setattr(review,"lock_input",lambda _:nullcontext())
    monkeypatch.setattr(face_observations,"reconstruct",lambda _:pytest.fail("read unauthorized fields"))
    with pytest.raises(ValueError):
        review._read(owner,base,row,trial,"plan")


def ordinary_archive(root, fault=None):
    """Issue a sealed parent and a different revision with no Managed owner."""
    from contextlib import closing
    import json
    import sqlite3
    from unittest.mock import patch
    from test_revision_limit import archive, clinic, trace
    from server import science_workflow as wf

    def write(path,value):
        path.write_text(json.dumps(value),encoding="utf8")
        return trace.fr._hash(path)

    with patch.object(clinic,"seal"):  # seal only the completed synthetic fixtures below
        owner,base,_,first=archive(root,converged=True,initial=True)
        _,_,child,second=archive(root,converged=True)
    metrics=dict(bulk=dict(reference=90,unit="K",source="fixture",definition="mean"))
    cfg=dict(trial_policy="response-v1",corrections=[],research_agent=True)
    nv=dict(regime="steady fluid flow",version="23.1",review="fixture",veto=False,required_observations=["forward_flux"],
            dataset="fixture",solution="fixture",solver_criterion="fixture",conditions={},
            signals={},builds={},equations=["mass","momentum"],axes={},balances={},accuracy={})
    doc=dict(paper=base["paper"],case_id=base["case_id"],operation_id=base["operation_id"],
             plan="plan.json",metrics=metrics,numerical_verification=nv,improvement=cfg,revision=dict(authorized=True))
    write(owner.task,doc)
    (root/"in.cas.h5").write_bytes((first/"current.cas.h5").read_bytes())
    base["science_snapshot_sha256"]=write(owner.folder/"submitted.json",dict(
        asset_sha256=base["input_sha256"],metrics=metrics,verification_sha256=wf.digest(nv),
        trial_policy_sha256=wf.digest(cfg)))
    write(owner.folder/"correction-contract.json",dict(contract="fixture"))
    base.update(job_root_pid=10,job_created=100)
    base["guard"]["job_root_pid"]=10
    child.update(revision_of=base["input_sha256"],metrics=metrics,correction_contract="fixture")
    if fault=="parent":
        child["evidence"]["parent_job"][1]+=1
    (second/"current.cas.h5").write_bytes(b"revised fixture")
    child["input_sha256"]=trace.fr._hash(second/"current.cas.h5")
    for i,(row,folder) in enumerate(((base,first),(child,second))):
        if not (fault=="mixed" and i):
            row.pop("workflow_owner")
        plan=dict(wf.read(folder/"plan.json"),version="23.1.0",case_sha256=row["input_sha256"],case="in.cas.h5")
        write(folder/"plan.json",plan)
        if not i:
            write(root/"plan.json",plan)
        row["plan_sha256"]=trace.fr.content_digest(plan)
        row["saved"]=pair(folder,index=i,version="23.1")["saved"]
        write(folder/"saved.json",row["saved"])
        reader=dict(wf.read(folder/"readback.json"),pid=14+i,version="23.1.0")
        row["readback"].update(reader)
        write(folder/"readback.json",reader)
        write(folder/"observed.json",dict(pid=14+i))
        stream=folder/"iteration-output.json"
        row["returned"]["output_sha256"]=write(stream,dict(wf.read(stream),input_sha256=row["input_sha256"]))
        write(folder/"returned.json",row["returned"])
        row["stream_binding"]=trace.bind(row)
        clinic.seal(row)
    with closing(sqlite3.connect(first.parent/"cases.sqlite3")) as db:
        db.execute("CREATE TABLE cases(paper,id,op,data)")
        db.execute("INSERT INTO cases VALUES (?,?,?,?)",(*owner.identity,json.dumps(base)))
        db.execute("CREATE TABLE case_revisions(paper,case_id,input_sha256,data)")
        db.execute("INSERT INTO case_revisions VALUES (?,?,?,?)",
                   (*owner.identity[:2],child["input_sha256"],json.dumps(child)))
        db.commit()
    return owner.task


@pytest.fixture
def ordinary_task(tmp_path,monkeypatch):
    import os
    from server import saved_face_review
    if os.name!="nt":
        # POSIX CI can exercise the sealed artifacts, not Windows sharing modes.
        monkeypatch.setattr(saved_face_review,"lock_input",lambda p:p.open("rb"))
    return ordinary_archive(tmp_path.resolve()/"case")


def test_ordinary_saved_faces_after_expiry_are_read_only(tmp_path,ordinary_task):
    from server import case_flow, next_review, setting_review, science_workflow as wf
    from server.saved_face_review import measured
    task=ordinary_task
    def hashes():
        return {p:hashlib.sha256(p.read_bytes()).digest() for p in task.parent.rglob("*") if p.is_file()}
    before=hashes()
    assert case_flow.run("audit",task)["new_submissions"]==0
    doc,rows,history,_,_=next_review.sealed_history(task)
    packet=wf.read(setting_review.append(task,tmp_path/"evidence"))
    assert not packet["execution_authorized"] and packet["deadline_ns"]==rows[0]["deadline_ns"]
    for i,(row,t,trial) in enumerate(zip(rows,packet["trials"],history,strict=True)):
        obs=measured(doc,row,trial["events"],t["binding"])
        assert obs["forward_flux"]==t["saved_fields"]["forward_flux"]
        assert obs["forward_flux"]["by_zone"]["feed"]==5+i
        assert not obs["gaps"] and t["decision"]=="VERIFY"
        for field,value in (("identity",["synthetic","channel","other"]),("verification","x"),
                            ("readback","y"),("checkpoint",rows[1-i]["saved"])):
            with pytest.raises(ValueError):
                measured(doc,row,trial["events"],{**t["binding"],field:value})
    assert hashes()==before


def test_ordinary_review_uses_saved_fields_once_and_preserves_gaps(ordinary_task,monkeypatch):
    from server import next_review, research_agent, science_workflow as wf
    task=ordinary_task
    doc,rows,history,_,report=next_review.sealed_history(task)
    folder=next(task.parent.glob(".paper2simu-science/*"))
    before=wf.digest(history)
    report.update(submitted=1,watch_end_tick=rows[0]["watch_end_tick"])
    # Simulate consultation while both clocks of the fixture are open.
    monkeypatch.setattr(next_review.time,"time_ns",lambda:rows[-1]["finished_ns"])
    monkeypatch.setattr(next_review.time,"perf_counter_ns",lambda:100)
    calls=[]
    def consult(payload,until,**kw):
        calls.append(payload["role"])
        packet=payload["diagnosis"]
        assert until==rows[0]["deadline_ns"] and not packet["execution_authorized"]
        jobs=packet["saved_fields"]["jobs"]
        assert [j["observations"]["forward_flux"]["by_zone"]["feed"] for j in jobs]==[5.,6.]
        assert "frozen condition absent" in str(packet["checks"])
        return dict.fromkeys(kw["schema"]["required"],"fixture")
    monkeypatch.setattr(research_agent,"consult",consult)
    for _ in range(2):
        out=dict(state="DIAGNOSE",history=history)
        next_review.attach(folder,doc,report,out,True,task=task)
        packet=out["next_review"]
        assert packet["research"]["state"]=="REVIEWED"
        receipt=wf.read(folder/packet["saved_fields"]["record"])
        assert receipt["owner"] is None and not receipt["execution_authorized"]
        assert [j["terminal_sha256"] for j in receipt["jobs"]]==[r["terminal_sha256"] for r in rows]
    assert calls==["propose","review"] and wf.digest(history)==before
    monkeypatch.setattr(next_review.time,"time_ns",lambda:rows[0]["deadline_ns"])
    out=dict(state="DIAGNOSE",history=history)
    next_review.attach(folder,doc,report,out,True,task=task)
    assert "saved_fields" not in out["next_review"] and calls==["propose","review"]


@pytest.mark.parametrize("fault",["mixed","parent"])
def test_ordinary_saved_faces_reject_wrong_parent_or_owner(tmp_path,fault):
    from server import next_review, saved_face_review
    task=ordinary_archive(tmp_path.resolve(),fault)
    doc,rows,history,_,_=next_review.sealed_history(task)
    trial=history[-1]
    with pytest.raises(ValueError,match="ownership|parent Job|unbound saved face"):
        saved_face_review.measured(doc,rows[-1],trial["events"],trial["verification"]["binding"])
