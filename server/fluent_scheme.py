"""Late-bound single-scheme sensitivity within one frozen managed Fluent experiment."""
from hashlib import sha256
from pathlib import Path
import re
import time

from . import fluent_settings as cas, managed_job, prepared_review, science_workflow as wf
from .numerical_verification import require, text_fields

FIELDS=("k/scheme","epsilon/scheme","omega/scheme")
PAIR=("result.cas.h5","result.dat.h5")


def active_fields(config):
    """case-config selects the transport pair. Inactive RP settings often coexist."""
    def flag(name):
        token="(rp-"+name+"?"
        if token not in config:
            return None
        require(config.count(token)==1,"ambiguous turbulence flag")
        return cas.unique(re.findall(re.escape(token)+r"\s+\.\s+(#[tf])\)",config))
    ke,kw=flag("ke"),flag("kw")
    require(flag("turb")=="#t" and (ke=="#t") != (kw=="#t"),
            "inactive or ambiguous turbulence transport")
    return ("k/scheme","omega/scheme" if kw=="#t" else "epsilon/scheme")


def snapshot(path,stamp,*,pinned=False):
    """Compare logical HDF content, including topology, coordinates and active model settings."""
    import h5py
    require(path.resolve(strict=True)==path and path.stat().st_nlink==1 and cas.fr._hash(path)==stamp,
            "unbound scheme asset")
    def fingerprint(group):
        parts=[]
        for key in sorted(group.attrs):
            value=group.attrs[key]
            require(hasattr(value,"dtype") and not value.dtype.hasobject,"unsupported variable-length attribute")
            parts.append((key,value.dtype.str,value.shape,sha256(value.tobytes()).hexdigest()))
        if isinstance(group,h5py.Dataset):
            require(not group.is_virtual and not group.external and not group.dtype.hasobject,
                    "indirect scheme dataset")
            if group.name=="/settings/Rampant Variables":
                text=cas.unique(group[:]).decode("utf8")
                config=cas.unique([s for s in text.splitlines() if re.match(r"\s*\(\s*case-config\s",s)])
                for field in active_fields(config):
                    pattern=r"(?m)^\("+re.escape(field)+r" ([01])\)$"
                    values[field]=int(cas.unique(re.findall(pattern,text)))
                    require(len(re.findall(r"(?m)^[ \t]*\([ \t]*"+re.escape(field)+r"(?=\s|\))",text))==1,
                            "ambiguous scheme")
                    text=re.sub(pattern,"("+field+" <order>)",text)
                # Only for an exact pre-pinned CAS, tolerate regenerated session metadata.
                if pinned:
                    text=re.sub(r"(?m)^\((?:context/map-r17\+|species/isat-file|dynamesh/motion-history/basename) .*$",
                                "",text)
                parts.append(sha256(text.encode()).hexdigest())
            else:
                parts.append((group.dtype.str,group.shape,sha256(group[()].tobytes()).hexdigest()))
        else:
            for name in sorted(group):
                require(isinstance(group.get(name,getlink=True),h5py.HardLink),"indirect scheme object")
                parts.append((name,fingerprint(group[name])))
        return wf.digest(parts)

    values={}
    with h5py.File(path,"r") as file:
        signature=fingerprint(file)
        require(cas.unique(file["settings/Version"][:])==b"24.2" and
                cas.unique(file["settings/Solver"][:])==b"ANSYS_FLUENT" and
                "meshes/1" in file and "settings/Thread Variables" in file and len(values)==2,
                "unverified Fluent scheme format")
    require(cas.fr._hash(path)==stamp,"changed scheme asset")
    return signature,values


def draft_slots(path,stamp,*,qoi,source):
    """Draft response_schemes for an unfrozen task. No CAS editing or grants."""
    require(text_fields(dict(qoi=qoi,source=source),"qoi","source"),"missing scheme target or source")
    _,orders=snapshot(path,stamp)
    return {field:dict(case=field.split("/")[0]+"-order.cas.h5",qoi=qoi,source=source)
            for field,order in orders.items() if order==0}


def pair(row):
    """Never pair same-mesh output by cell count or file name."""
    folder=Path(row["folder"])
    saved=row["saved"]
    current=folder/"current.cas.h5"
    require(current.resolve(strict=True)==current and cas.fr._hash(current)==row["input_sha256"]
            and set(saved)==set(PAIR) and saved==wf.read(folder/"saved.json") and
            all((folder/n).resolve(strict=True)==folder/n and cas.fr._hash(folder/n)==saved[n] for n in PAIR),
            "changed CAS/DAT receipt")
    _,actual=snapshot(folder/PAIR[0],saved[PAIR[0]])
    _,expected=snapshot(current,row["input_sha256"])
    require(actual==expected,"reopened orders differ from the submitted asset")
    return dict(input_sha256=row["input_sha256"],saved=saved,orders=actual,
                terminal=row["terminal_sha256"],reader=row["readback"]["pid"])


def diagnostic(base,trial):
    """Read the common parent only. No unregistered assets enter the candidate pool."""
    from .fluent_reopen import effective
    owner=managed_job.binding.get()
    row=effective(base)
    check=trial.get("verification") or {}
    binding=check.get("binding") or {}
    reader=row.get("readback") or {}
    if (not owner or not row.get("workflow_owner") or row["workflow_owner"]!=getattr(owner,"key",None)
            or not row.get("terminal_sha256") or getattr(owner,"parent",None)!=row["terminal_sha256"]
            or trial.get("decision")=="INVALID" or check.get("termination")!="CONVERGED"
            or check.get("reopen")!="VERIFIED" or check.get("asset")!=row["input_sha256"]
            or binding.get("terminal")!=row["terminal_sha256"] or binding.get("checkpoint")!=row.get("saved")
            or binding.get("readback")!=wf.digest(reader) or reader.get("iteration_evidence")!="MEASURED_ZERO"
            or reader.get("additional_iterations")!=0):
        return
    try:
        evidence=pair(row)
    except (ImportError,KeyError,OSError,RuntimeError,TypeError,ValueError):
        return  # Optional diagnosis cannot block a separate saved-field review.
    return dict(parent=evidence,diagnostic_only=True,
                contrasts={field:[0,1] for field,current in evidence["orders"].items() if current==0})


def candidate(root,doc,plan,base,field):
    spec=doc["improvement"]["response_schemes"][field]
    require(field in FIELDS and text_fields(spec,"case","source","qoi") and spec["qoi"] in doc["metrics"]
            and plan["solver"]=="fluent" and plan["version"]=="24.2","unbound scheme scope")
    name=spec["case"]
    path=root/name
    require(path.name==name and name.endswith(".cas.h5") and ":" not in name,"invalid scheme slot")
    stamp=cas.fr._hash(path)
    pinned="sha256" in spec
    require(not pinned or spec["sha256"]==stamp,"changed frozen scheme")
    before,initial=snapshot(root/plan["case"],base["input_sha256"],pinned=pinned)
    after,orders=snapshot(path,stamp,pinned=pinned)
    require(before==after and initial.get(field)==0 and orders=={**initial,field:1},
            "not an isolated first to second order scheme change")
    item=dict(case=name,sha256=stamp,parent_sha256=base["input_sha256"],origin="NEW_FROM_PAPER",
              domain="numerics",source=spec["source"])
    return dict(field=field,item=item,fixed=before,initial=initial,orders=orders,qoi=spec["qoi"])


def context(doc,contract,rows):
    owner=managed_job.binding.get()
    base=rows[0]
    require(owner and owner.key==base["workflow_owner"] and owner.parent==base["terminal_sha256"]
            and wf.read(owner.task)==doc and doc["revision"]["authorized"] is True
            and doc["numerical_verification"]["veto"] is False
            and doc["improvement"]["research_agent"] is True and doc["improvement"]["trial_policy"]=="response-v1",
            "original managed scheme owner required")
    for row in rows:
        owner.check(row,base)
    return wf.digest([owner.key,wf.digest(doc),contract,rows])


def review_key(directory,key,seen,vetoes):
    # A local veto persists if another slot arrives later with no intervening solve.
    while True:
        previous=prepared_review.receipt(directory,key,seen)
        if not previous or previous["review"]["decision"]!="VETO":
            return key
        vetoes.update(previous["vetoes"])
        key=wf.digest([key,previous])


def check(root,doc,plan,base,rows,contract,record):
    """Recheck the new binding in the original writer transaction before owner.claim."""
    if "contrast" in record:
        from .fluent_contrast import check as check_contrast
        return check_contrast(root,doc,plan,base,rows,contract,record)
    key=context(doc,contract,[base,*rows])
    change=record["change"]
    stamp=change["item"]["sha256"]
    folder=managed_job.binding.get().folder
    seen=[r["input_sha256"] for r in rows]
    old=prepared_review.receipt(folder,contract,seen)
    vetoes=dict(old["vetoes"]) if old else {}
    if old and old["review"]["decision"]=="ACCEPT":
        review=prepared_review.receipt(folder,contract,seen,stamp)
        key=wf.digest([key,contract])
    else:
        require(not old or old["review"]["decision"]=="VETO","changed case hold")
        key=review_key(folder/"schemes",key,seen,vetoes)
        review=prepared_review.receipt(folder/"schemes",key,seen,stamp)
    require(record["context"]==key and review and review==record["review"] and stamp not in vetoes
            and stamp not in review["vetoes"]
            and candidate(root,doc,plan,base,change["field"])==change
            and record["pair"]==pair(rows[-1] if rows else base)
            and not any(r.get("scheme_trial",{}).get("change",{}).get("field")==change["field"] for r in rows)
            and min(managed_job.remaining(base["deadline_ns"]),managed_job.ceiling(base)-time.perf_counter_ns())
                >review["cost_ns"],"stale scheme review or insufficient original budget")
    return change["item"]


def propose(root,doc,plan,base,rows,contract,folder,out,vetoes,budget,execute,source,prepared=None):
    """Only a registered operator slot can accept new bytes after the paper task is frozen."""
    from . import numerical_verification as nv
    cfg=doc["improvement"]
    seen=[r["input_sha256"] for r in rows]
    old=prepared_review.receipt(folder,contract,seen)
    if old:
        vetoes.update(old["vetoes"])
        if old["review"]["decision"]=="ACCEPT" and old["proposal"]["asset"] in (prepared or {}):
            return None
        require(old["review"]["decision"]!="HOLD","preserve the existing case hold")
    key=context(doc,contract,[base,*rows])
    directory=folder/"schemes"
    key=review_key(directory,key,seen,vetoes)
    joint=bool(prepared and (not old or old["review"]["decision"]=="ACCEPT")
               and not prepared_review.receipt(directory,key,seen))
    if joint:
        key=wf.digest([key,contract])
        directory=folder
    last=out["history"][-1]
    verification=last["verification"]
    require(last["events"]["termination"]=="CONVERGED" and last["events"]["reopen"]=="VERIFIED"
            and ("scheme_trial" not in (rows[-1] if rows else base) or verification.get("scheme_receipt"))
            and all(c["effective"] in verification.get("observations",{})
                    for c in doc["numerical_verification"]["conditions"].values() if c["role"]=="input")
            and verification.get("observations") and verification.get("checks")
            and not any(v.get("missing") for k,v in verification["observations"].items()
                        if k.startswith("setting_")),"bind effective settings and reopened response first")
    prior=pair(rows[-1] if rows else base)
    used={r["scheme_trial"]["change"]["field"] for r in rows if "scheme_trial" in r}
    options={}
    changes={}
    numerical=doc["numerical_verification"]
    experiments=dict(numerical.get("experiments",{}))
    reserved={i["sha256"] for i in cfg.get("corrections",[])}|set(seen)
    for field,spec in cfg["response_schemes"].items():
        if field in used or not (root/spec["case"]).is_file():
            continue
        if last["scores"].get(spec["qoi"],{}).get("status") not in ("PASS","FAIL"):
            continue
        try:
            change=candidate(root,doc,plan,base,field)
        except (ValueError,OSError,KeyError) as exc:
            # A late file may still be under construction. Never relax a pin,
            # replace a reviewed asset, or silently ignore a changed baseline.
            if ("sha256" in spec or (old and old["review"]["decision"]=="ACCEPT")
                    or prepared_review.receipt(directory,key,seen)
                    or cas.fr._hash(root/plan["case"])!=base["input_sha256"]):
                raise
            out.setdefault("scheme_exclusions",{})[field]=str(exc)
            continue
        item=change["item"]
        stamp=item["sha256"]
        require(stamp not in reserved and stamp not in experiments and stamp not in options
                and stamp not in plan.get("historical_case_hashes",[]),"reused or reserved scheme input")
        if stamp in vetoes:
            continue
        options[stamp]=(len(options),item,None)
        changes[stamp]=change
        experiments[stamp]=dict(axis="scheme",change=change,parent=base["input_sha256"],prior=prior,
            context=key,scope="Advection scheme sensitivity only. Compare to original parent at fixed mesh. "
            "Never infer mesh convergence or alter physical inputs.")
    review_id=contract if joint else key
    if not options and prepared_review.receipt(directory,review_id,seen):
        return "HOLD_AGENT_REVIEW"
    if not options:
        return None
    if joint:
        # The reviewer sees the *same* reopened evidence and remaining budget for
        # both prepared and newly bound discretizations. No mesh-first queue.
        options.update(prepared)
    if not execute:
        return "RESEARCH_PENDING"
    from .next_review import prepared_choices
    choices=prepared_choices(cfg,options,seen,out["history"],["numerics"],
        managed_job.remaining(base["deadline_ns"]),budget,int(cfg.get("reserve_s",0)*1e9))
    if not choices:
        return "INSUFFICIENT_TIME"
    directory.mkdir(exist_ok=True)
    scoped=dict(doc,numerical_verification=dict(numerical,experiments=experiments))
    review=prepared_review.select(directory,scoped,review_id,base,out["history"],choices,options,vetoes,source)
    out["prepared_review"]=review
    if review["review"]["decision"]!="ACCEPT":
        return "HOLD_AGENT_REVIEW"
    stamp=review["proposal"]["asset"]
    if joint and stamp in prepared:
        return None  # The accepted prepared receipt is consumed by the ordinary writer.
    request=wf.read(directory/("options-"+review["request"]+".json"))
    require(request["options"][stamp]["experiment"]==experiments[stamp] and
            request["attempts"]==[prepared_review.response(t) for t in out["history"]],
            "stale scheme evidence")
    change=changes[stamp]
    proposal=dict(review["proposal"],axis="scheme",addresses="scheme/"+change["field"],
                  source=change["item"]["source"],qoi=change["qoi"],review=review["review"]["reason"],veto=False)
    experiments[stamp]=proposal
    require(nv.permitted(scoped["numerical_verification"],stamp,change["item"],verification),
            "unreviewed scheme experiment")
    return dict(context=key,change=change,review=review,pair=prior,experiment=proposal)


def reopened(plan,row):
    """Rebind inherited input locators only after reading both actual discretization orders."""
    record=row["scheme_trial"]
    if "contrast" in record:
        from .fluent_contrast import reopened as read_contrast
        return read_contrast(plan,row)
    change=record["change"]
    receipt=pair(row)
    require(receipt["orders"]==change["orders"] and row["input_sha256"]==change["item"]["sha256"]
            and row["revision_of"]==change["item"]["parent_sha256"],"different reopened scheme")
    build=plan["builds"][row["revision_of"]]
    # Isolate the scheme from every mesh/refinement series, even with identical cell counts.
    derived=dict(build,fixed=wf.digest([build["fixed"],receipt["orders"]]))
    return dict(plan,builds={**plan["builds"],row["input_sha256"]:derived}),receipt
