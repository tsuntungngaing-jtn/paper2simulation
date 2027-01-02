"""Diagnostics from one sealed, stationary, single-phase Fluent 23.1, 24.2 or 25.2 pair.

The caller audits the Job and independent reader. No field sampled here
replaces a frozen native report, a pressure tap, or a numerical error budget.
"""
from pathlib import Path
import re

from .clinic_urf import ALIASES
from .fluent_native_provider import _dataset
from .fluent_settings import unique
from .native_artifact import checked_file, verify_stream


def _need(ok, error):
    if not ok:
        raise ValueError(error)


def _local(root, path):
    import h5py
    obj=root
    for part in path.split("/"):
        _need(isinstance(obj,h5py.Group) and isinstance(obj.get(part,getlink=True),h5py.HardLink),
              "missing or indirect HDF5 object "+path)
        obj=obj[part]
    return obj


def _unit(ds, expected):
    for attr in ("unit","units","Unit","Units"):
        if attr in ds.attrs:
            value=ds.attrs[attr]
            if hasattr(value,"item"):
                value=value.item()
            if isinstance(value,bytes):
                value=value.decode()
            _need(value==expected,"unexpected saved field unit")


def _chunks(group,n,unit):
    """One-based Fluent face identifiers. Disjoint chunks need not span interiors."""
    import h5py
    import numpy as np
    result=np.full(n,np.nan)
    ranges=[]
    for key in group:
        ds=_dataset(group,key,h5py)
        _unit(ds,unit)
        bounds=[np.asarray(ds.attrs[k]).item() for k in ("minId","maxId")]
        _need(all(type(v) is int for v in bounds),"nonintegral face range")
        a,b=bounds[0]-1,bounds[1]
        _need(0<=a<b<=n and ds.size==b-a and all(b<=l or a>=h for l,h in ranges),
              "missing or repeated face range")
        ranges.append((a,b))
        result[a:b]=ds[:]
    return result


def _zones(case, mesh, reader_version):
    import h5py
    def text(key):
        ds=_local(case,key)
        _need(isinstance(ds,h5py.Dataset) and not (ds.external or ds.is_virtual),"external case metadata")
        return unique(ds[:]).decode("utf8")
    version=text("settings/Version")
    _need(version in ("23.1","23.1.0","24.2","25.2","25.2.0") and text("settings/Solver")=="ANSYS_FLUENT",
          "unverified Fluent case format")
    if reader_version is not None or version in ("25.2","25.2.0"):
        release={"23.1":"23.1.0","25.2.0":"25.2"}.get(version,version)
        _need(reader_version in ALIASES[release],"different Fluent reader version")
    threads=text("settings/Thread Variables")
    topology=_local(mesh,"faces/zoneTopology")
    ids=_dataset(topology,"id",h5py)[:]
    _need(ids.dtype.kind in "ui" and len(ids)==len(set(ids)),"duplicate or invalid face zone id")
    names=list(zip(map(int,ids),text("meshes/1/faces/zoneTopology/name").split(";"),strict=True))
    lo,hi=(_dataset(topology,key,h5py)[:] for key in ("minId","maxId"))
    _need(lo.dtype.kind in "ui" and hi.dtype.kind in "ui","nonintegral face zone bounds")
    rows=list(zip(names,map(int,lo),map(int,hi),strict=True))
    last=0
    for _,a,b in sorted(rows,key=lambda z:z[1]):
        _need(last<a<=b,"overlapping face zones")
        last=b
    zones={}
    # Use active CAS thread types. Zone names alone do not encode direction.
    for zid,kind,name in re.findall(r"\(39 \((\d+) ([\w-]+) ([^\s()]+) 1\)",threads):
        if kind not in ("velocity-inlet","mass-flow-inlet","pressure-inlet","pressure-outlet","outflow"):
            continue
        matches=[(l,h) for (i,k),l,h in rows if k==name and i==int(zid)]
        _need(len(matches)==1 and name not in zones and sum(k==name for _,k in names)==1,
              "ambiguous or unmatched boundary zone")
        (l,h),=matches
        zones[name]=dict(id=int(zid),kind=kind,min_id=l,max_id=h,face_count=h-l+1)
    _need(zones,"no supported boundary thread")
    return zones,last


def _components(polygons):
    """Edge-connected ports in a zone, ordered by their first mesh face."""
    edges={}
    neighbors=[set() for _ in polygons]
    for i,p in enumerate(polygons):
        for u,v in zip(p,p[1:]+p[:1]):
            edge=tuple(sorted((u,v)))
            if edge in edges:
                j=edges[edge]
                _need(j is not None,"nonmanifold port")
                neighbors[i].add(j)
                neighbors[j].add(i)
                edges[edge]=None
            else:
                edges[edge]=i
    seen=set()
    for i in range(len(polygons)):
        if i not in seen:
            todo={i}
            block=[]
            while todo:
                j=todo.pop()
                seen.add(j)
                block.append(j)
                todo.update(neighbors[j]-seen)
            yield sorted(block)


def _mesh(mesh,n):
    """One 3D mesh block. Orient each polygon away from its adjacent cell."""
    import h5py
    import numpy as np
    coords=_local(mesh,"nodes/coords")
    conn=_local(mesh,"faces/nodes")
    _need(set(coords)==set(conn)=={"1"},"unsupported mesh partition")
    ds=_local(coords,"1")
    _need(isinstance(ds,h5py.Dataset) and not (ds.external or ds.is_virtual)
          and ds.ndim==2 and ds.shape[1]==3 and ds.dtype.kind=="f","expected 3D node coordinates")
    _unit(ds,"m")
    xyz=ds[:].astype(float)
    sizes,ids=(_dataset(conn,"1/"+key,h5py)[:] for key in ("nnodes","nodes"))
    _need(sizes.dtype.kind in "iu" and ids.dtype.kind in "iu" and len(sizes)==n
          and sizes.min()>=3 and sizes.sum()==len(ids) and ids.min()>0 and ids.max()<=len(xyz)
          and np.isfinite(xyz).all(),"bad mesh connectivity")
    ids=ids.astype(int)-1
    ends=np.r_[0,sizes.astype(int).cumsum()]
    centers=np.add.reduceat(xyz[ids],ends[:-1],axis=0)/sizes[:,None]
    c0=_chunks(_local(mesh,"faces/c0"),n,"1")
    c1=_chunks(_local(mesh,"faces/c1"),n,"1") if "c1" in mesh["faces"] else np.zeros(n)
    # Face-centroid mean is only an interior witness for the orientation of
    # convex cells. It is not the volume centroid used in a volume integral.
    sums=np.zeros((n+1,3))
    count=np.zeros(n+1)
    for cells in (c0,c1):
        good=np.isfinite(cells)&(cells>0)
        ix=cells[good].astype(int)
        _need((ix==cells[good]).all() and (ix<=n).all(),"invalid adjacent cell id")
        np.add.at(sums,ix,centers[good])
        np.add.at(count,ix,1)
    seen=set()

    def polygon(i):
        _need(c0[i]>0 and not c1[i]>0,"not an exterior c0 boundary")
        owner=int(c0[i])
        p=ids[ends[i]:ends[i+1]]
        pts=xyz[p]
        key=tuple(sorted(map(tuple,pts)))
        _need(len(set(key))==len(p) and key not in seen,"duplicate boundary face or vertex")
        seen.add(key)
        delta=pts-centers[i]
        vector=np.cross(delta,np.roll(delta,-1,axis=0)).sum(axis=0)/2
        orientation=vector@(centers[i]-sums[owner]/count[owner])
        _need(np.isfinite(orientation) and orientation!=0,"indeterminate boundary normal")
        return p.tolist(),vector*np.sign(orientation)
    return polygon,xyz


def _read(case,data,reader_version):
    import numpy as np
    _need(set(_local(case,"meshes"))=={"1"},"ambiguous mesh")
    mesh=_local(case,"meshes/1")
    zones,n=_zones(case,mesh,reader_version)
    steps=_local(data,"results")
    _need([s for s in steps if s.isdigit()]==["1"] and
          [s for s in _local(steps,"1") if s.startswith("phase-")]==["phase-1"],
          "ambiguous saved result or phase")
    fields=_local(steps,"1/phase-1/faces")
    polygon,nodes=_mesh(mesh,n)
    rate=_chunks(_local(fields,"SV_FLUX"),n,"kg/s")
    gaps=[]
    out=dict(zones=zones,gaps=gaps,source="results/1/phase-1/faces/SV_FLUX",
             sign="SV_FLUX outward positive; forward inward at inlet, outward at outlet; reverse magnitude")
    for key in ("forward_flux","reverse_flux","per_branch_flux"):
        out[key]=dict(unit="kg/s",by_zone={})
    out["geometry"]=dict(unit="m^2",by_zone={},source="meshes/1/faces/nodes/1",bounds_m={})
    vectors={}
    for name,z in zones.items():
        start=z["min_id"]-1
        ix=slice(start,z["max_id"])
        faces,normal=zip(*(polygon(i) for i in range(start,z["max_id"])))
        sign=-1 if z["kind"].endswith("inlet") else 1
        area=np.linalg.norm(normal,axis=1)
        flow=sign*rate[ix]
        _need(np.isfinite(flow).all() and (area>0).all(),"missing boundary flux or area")
        out["geometry"]["by_zone"][name]=float(area.sum())
        xyz=nodes[list({v for p in faces for v in p})]
        out["geometry"]["bounds_m"][name]=[xyz.min(axis=0).tolist(),xyz.max(axis=0).tolist()]
        out["forward_flux"]["by_zone"][name]=float(flow.clip(min=0).sum())
        out["reverse_flux"]["by_zone"][name]=float((-flow).clip(min=0).sum())
        # These are geometric openings. No inference about downstream connectivity.
        normal=np.asarray(normal)
        z["discrete_outward_kg_s"]=float(rate[ix].sum())
        z["ports"]=[]
        for b in _components(faces):
            vertices=nodes[list({v for i in b for v in faces[i]})]
            z["ports"].append(dict(first_face_id=start+1+b[0],face_count=len(b),
                area_m2=float(area[b].sum()),outward_area_vector_m2=normal[b].sum(axis=0).tolist(),
                bounds_m=[vertices.min(axis=0).tolist(),vertices.max(axis=0).tolist()],
                forward_kg_s=float(flow[b].clip(min=0).sum()),reverse_kg_s=float((-flow[b]).clip(min=0).sum()),
                net_kg_s=float(flow[b].sum())))
        out["per_branch_flux"]["by_zone"][name]=[p["net_kg_s"] for p in z["ports"]]
        vectors[name]=(ix,normal,area,sign)

    for key in ("SV_U","SV_V","SV_W","SV_DENSITY"):
        if key not in fields:
            gaps.append("missing face field "+key)
    if any(k not in fields for k in ("SV_U","SV_V","SV_W")):
        return out
    velocities=np.column_stack([_chunks(_local(fields,k),n,"m/s") for k in ("SV_U","SV_V","SV_W")])
    density=_chunks(_local(fields,"SV_DENSITY"),n,"kg/m^3") if "SV_DENSITY" in fields else None
    for name,(ix,normal,area,sign) in vectors.items():
        velocity=velocities[ix]
        if not np.isfinite(velocity).all():
            gaps.append("incomplete face velocity "+name)
            continue
        vn=np.einsum("ij,ij->i",velocity,normal)/area
        _need(not ((np.sign(vn)*np.sign(rate[ix]))<0).any(),"opposed velocity and discrete flux signs")
        vt=velocity-vn[:,None]*normal/area[:,None]
        z=zones[name]
        if density is not None:
            rho=density[ix]
            if np.isfinite(rho).all() and (rho>0).all():
                z["field_outward_kg_s"]=float((rho*vn*area).sum())
            else:
                gaps.append("incomplete or invalid face density "+name)
        z["forward_mean_m_s"]=float(sign*np.average(vn,weights=area))
        for key,delta in (("profile",vn-np.average(vn,weights=area)),("transverse",np.linalg.norm(vt,axis=1))):
            measure=out.setdefault(key,dict(unit="m/s",by_zone={},method="area RMS of normal fluctuation" if
                                            key=="profile" else "area RMS of tangential speed"))
            measure["by_zone"][name]=float(np.sqrt(np.average(delta**2,weights=area)))
    return out


def reconstruct(row):
    """Read verified handles. The caller holds both lock_input locks for this entire call."""
    import h5py
    import numpy as np
    root=Path(row["folder"])
    saved=row["saved"]
    cas,dat=(checked_file(root/name,suffix,saved[name]) for name,suffix in
             (("result.cas.h5",".cas.h5"),("result.dat.h5",".dat.h5")))
    _need(not cas.samefile(dat),"expected independent CAS and DAT")
    with cas.open("rb") as a,dat.open("rb") as b:
        verify_stream(a,saved[cas.name])
        verify_stream(b,saved[dat.name])
        with h5py.File(a,"r") as case,h5py.File(b,"r") as data,np.errstate(over="raise",invalid="raise",divide="raise"):
            return _read(case,data,row.get("readback",{}).get("version"))
