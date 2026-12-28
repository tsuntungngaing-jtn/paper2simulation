"""Synthetic circular-arc fields and generated reader, without a solver."""
import json
import math

import pytest

from server import rng_native, rng_post
from test_rng_native import parameters


def case():
    probe=dict(angles_rad=[.2,.7,1.1,1.8,2.2,2.8],heights_m=[.002,.012],
               offsets_m=[.0001,.0005],wake_m=[.002,.008,.016],
               errors=dict(shear_pa=.1,velocity_m_s=.05,basis="synthetic intervals"))
    return dict(parameters(),postR=.001,postProbe=probe)


def test_native_post_reader():
    p=case()
    text=rng_native.render(p)
    assert rng_native.verify(text)==p
    assert 'postCuts(m,evaluate?values:null);' in text
    assert text.index("post sample wiring")<text.index("if (out==null) return;")<text.index("n.getData()")
    assert 'postSample(m,out,"rngPost",wall' in text and 'postSample(m,out,"rngFluid",fluid' in text
    assert 'n.selection().named(group)' in text and 'n.set("ext",0.0)' in text
    assert rng_native.signals(p)["minStress"]["selection"]=="rngFlat"
    assert rng_native.signals(p)["minStressAll"]["selection"]=="rngWall"
    assert rng_post._traction("x")==rng_native.signals(p)["postViscousX"]["expression"]
    with pytest.raises(ValueError,match="changed native"):
        rng_native.verify(text.replace("x+r+wake[j]","x-r-wake[j]"))
    p.pop("postProbe")
    assert "postCuts" not in rng_native.render(p)
    assert rng_native.signals(p)["minStress"]["selection"]=="rngWall"


@pytest.mark.parametrize("bad",[dict(angles_rad=[0]),dict(heights_m=[.015]),
    dict(offsets_m=[.03]),dict(wake_m=[.1]),dict(angles_rad=[math.pi]),
    dict(wake_m=[]),dict(offsets_m=[.001,.001]),dict(angles_rad=[.3,.1]),
    dict(angles_rad=[True]),dict(angles_rad=[float("nan")]),dict(angles_rad=["}"]),
    dict(errors=dict(shear_pa=1,velocity_m_s=1,basis="")),dict(extra=True)])
def test_binding_rejects_bad_cut(bad):
    p=case()
    p["postProbe"].update(bad)
    with pytest.raises(ValueError):
        rng_native.render(p)


def fields(p):
    probe=p["postProbe"]
    data={}
    def put(key,**fields):
        for name,v in fields.items():
            data[key+"_"+name]=dict(computed=v,reopened=v)
    xc,yc,r=p["postX"],p["spanW"]/2,p["postR"]
    for h,z in enumerate(probe["heights_m"]):
        for pole,pos in (("front",xc-r),("rear",xc+r)):
            put(pole+str(h),tx=0,ty=0,tz=0,p=10,u=0,v=0,w=0,yp=1,x=pos,y=yc,z=z)
        for j,u in enumerate((-1.,0.,1.)):
            put(f"wake{h}_{j}",u=u,v=0,w=0,x=xc+r+probe["wake_m"][j],y=yc,z=z)
        for i,side in enumerate((-1,1)):
            for a,theta in enumerate(probe["angles_rad"]):
                key=f"arc{h}_{i}_{a}"
                # Independent tangential flow and traction, plus radial stress.
                t=(1,.09,-1,1,-1,1)[a] if h==0 else 1
                x,y=math.sin(theta),side*math.cos(theta)
                dx,dy=-math.cos(theta),side*math.sin(theta)
                put(key,tx=x*t-3*y,ty=y*t+3*x,tz=.3,p=1e6,u=0,v=0,w=0,yp=2,
                    x=xc+r*dx,y=yc+r*dy,z=z)
                for j,v in enumerate((t,1)):
                    s=r+probe["offsets_m"][j]
                    put(f"{key}_{j}",u=x*v,v=y*v,w=.4,x=xc+s*dx,y=yc+s*dy,z=z)
    return data


def test_two_sides_heights_offsets_and_wake_are_separate():
    p=case()
    result=rng_post.assess(p,fields(p))
    json.dumps(result,allow_nan=False)
    assert len(result["poles"])==4 and len(result["cuts"])==8
    assert result["wake"][0]["recoveries_m"]==[[.002,.016]]
    assert "reattachment" not in str(result["wake"])
    for cut in result["cuts"]:
        first=cut["samples"][0]
        assert first["shear_pa"]==pytest.approx(1)
        assert first["shear_z_pa"]==.3 and first["speed_z_m_s"]==.4
        assert first["sampled_offset_m"]==pytest.approx(cut["offset_m"])
        if cut["height_m"]==.002 and cut["offset_m"]==.0001:
            assert [e["candidate"] for e in cut["events"]]==["separation","reattachment"]*2
            # Shear interval [.2,1.1] overlaps velocity interval [.7,1.1].
            assert cut["events"][0]["angles_rad"]==[.7,1.1]
        else:
            assert not cut["events"]
    assert result["gaps"]


@pytest.mark.parametrize("fault",["missing","changed","errors","collapsed"])
def test_no_bracket_across_missing_data_or_without_uncertainty(fault):
    p=case()
    data=fields(p)
    if fault=="missing":
        del data["arc0_0_1_ty"]
    elif fault=="changed":
        data["arc0_0_1_0_u"]["reopened"]=20.
    elif fault=="collapsed":
        for axis in "xyz":
            data["arc0_0_1_0_"+axis]=data["arc0_0_1_"+axis]
    else:
        del p["postProbe"]["errors"]
    result=rng_post.assess(p,data)
    assert result["gaps"]
    events=result["cuts"][0]["events"]
    assert len(events)==(0 if fault=="errors" else 3)
    assert all(e["angles_rad"][0]>=1.1 for e in events)


def test_bound_reader_drives_numerical_review(tmp_path):
    from server.clinic_approval import sha
    from test_numerical_verification import fixture,review
    from test_rng_native import reviewed
    p=case()
    asset=tmp_path/"NativeRecipe.java"
    asset.write_text(rng_native.render(p),encoding="utf8")
    doc,row,events=fixture()
    row.update(folder=str(tmp_path),input_sha256=sha(asset))
    plan=doc["numerical_verification"]
    plan.update(reviewed(),balances={})
    plan["signals"]=rng_native.signals(p)
    # The sampling plan can be reviewed before any field exists.
    assert rng_native.check_scope(doc,asset)==p
    quantities=row["readback"]["quantities"]
    for name in plan["signals"]:
        v=0 if name.startswith("back") or name=="minStressAll" else 1
        quantities[name]=dict(computed=v,reopened=v)
    quantities.update(fields(p))
    result=review(doc,row,events)
    assert result["post"]["cuts"][0]["events"][0]["candidate"]=="separation"
    assert result["wall_gaps"]==result["post"]["gaps"]
    assert result["checks"]["wall/validity"]["status"]=="NEEDS_EVIDENCE"
    plan["veto"]=True
    with pytest.raises(ValueError,match="review matching"):
        rng_native.check_scope(doc,asset)
