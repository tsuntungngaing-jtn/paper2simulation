"""Synthetic saved fields. No Fluent API, process, or production reads."""
import hashlib
import pytest

from server.face_observations import reconstruct

def pair(root, fault=None, *, index=0):
    h5py=pytest.importorskip("h5py")
    case=root/"result.cas.h5"
    data=root/"result.dat.h5"
    # Two ports share the same named zone. Split only the first inlet into
    # triangles. Cell witnesses lie between x=0 (inlet) and x=1 (outlet).
    with h5py.File(case,"w") as c:
        c["settings/Version"]=[b"24.2"]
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


def test_outward_and_local_decomposition(tmp_path):
    row=pair(tmp_path)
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


def test_partial_field_keeps_discrete_observations(tmp_path):
    result=reconstruct(pair(tmp_path,"no density"))
    assert result["forward_flux"]["by_zone"]["feed"]==5.
    assert "profile" in result and result["gaps"]==["missing face field SV_DENSITY"]
    assert "field_outward_kg_s" not in result["zones"]["feed"]
    result=reconstruct(pair(tmp_path,"no velocity"))
    assert result["gaps"]==["missing face field SV_W"]
    assert "profile" not in result and "transverse" not in result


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
