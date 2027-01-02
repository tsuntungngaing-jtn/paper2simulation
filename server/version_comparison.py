"""Explicit paired version experiments, anchored to an existing ordinary local ledger."""
import hashlib
import json
import os
import re
import sqlite3
import zipfile
from contextlib import closing, contextmanager, nullcontext
from contextvars import ContextVar
from pathlib import Path

from . import local_cases as local
from . import science_workflow as science

HOME = ".paper2simu-comparisons"
_active = ContextVar("comparison", default=None)


def _ledger(root):
    return root / ".paper2simu-local" / "cases.sqlite3"


def _identity(path):
    # Pin the actual directory/file, not just a drive letter and a reusable path.
    stat = path.stat()
    if (not path.is_absolute() or path.resolve(strict=True)!=path
            or not stat.st_ino or (path.is_file() and stat.st_nlink!=1)):
        raise ValueError("indirect comparison storage")
    return [stat.st_dev,stat.st_ino]


def _location(root, selection):
    home=selection.parent.parent
    if (root.parent.name!=HOME or home.name!=HOME or HOME in home.parent.parts
            or selection!=home/"authorizations"/(root.name+".json")
            or root.parent==home or not root.is_dir()):
        raise ValueError("invalid comparison project or experiment root")
    _identity(selection)
    grant=science.read(selection)
    if Path(grant.get("experiment_root",""))!=root or grant["experiment_id"]!=root.name:
        raise ValueError("experiment root differs from original selection")
    parent=_ledger(home.parent)
    for directory in (home/"registry",home.parent/".paper2simu-local"/"pair-locks",
                      root/".paper2simu-local",root/".paper2simu-science"):
        if directory.resolve()!=directory:
            raise ValueError("redirected comparison directory")
    for file in (_ledger(root),root/".fyp.sqlite3"):
        if file.exists():
            _identity(file)
    return dict(selection=str(selection),selection_sha256=local.fr._hash(selection),
                parent_ledger=str(parent),parent_id=_identity(parent),root_id=_identity(root))


def record_root(home, record):
    """All paired siblings, including ones on a different volume, share the original registry."""
    exp=record["experiment_id"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,95}",exp):
        raise ValueError("invalid sibling path")
    if "location" not in record and "experiment_root" not in record:
        root=home/exp
        if root.resolve()!=root:
            raise ValueError("invalid sibling path")
        return root
    root=Path(record["experiment_root"])
    grant=home/"authorizations"/(exp+".json")
    if (root.name!=exp or _location(root,grant)!=record["location"]
            or science.digest(science.read(grant))!=record["snapshot"]["selection_sha256"]):
        raise ValueError("registered comparison location changed")
    return root


def _original(root, plan, *, sibling=None, proofs=None, located=False):
    file = _ledger(root)
    if not file.is_file() or file.resolve() != file:
        raise ValueError("original ledger unavailable")
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        base = local.snapshot(db, plan)
        if not base or not base.get("first_submit_ns") or not base.get("job_created"):
            raise ValueError("missing original submitted Job")
        if (not base.get("job_root_pid") or base.get("submissions") != 1 or
                base.get("deadline_ns") != base["first_submit_ns"] + local.FOUR_HOURS_NS):
            raise ValueError("inconsistent original Job or deadline")
        if located:
            _identity(file)
            folder=Path(base["folder"])
            if folder.parent!=file.parent:
                raise ValueError("copied comparison ledger")
            _identity(folder)
            if sibling or base.get("terminal_sha256"):
                terminal=_inside(folder,"terminal-c2.json")
                if (local.fr._hash(terminal)!=base.get("terminal_sha256")
                        or science.read(terminal)!={k:v for k,v in base.items() if k!="terminal_sha256"}):
                    raise ValueError("changed original terminal")
        rows = [base]
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='case_revisions'").fetchone():
            rows += [json.loads(r[0]) for r in db.execute(
                "SELECT data FROM case_revisions WHERE paper=? AND case_id=?",
                local.identity(plan)[:2])]
        if (proofs is not None and sibling and len(rows)==1 and base.get("state")=="SUBMITTED"
                and base.get("solver")=="fluent" and "guard" not in base):
            from .legacy_pair import inspect
            try:
                proofs.append(inspect(root,base,sibling))
            except (KeyError,TypeError,OSError) as exc:
                raise ValueError(f"HOLD_RECONCILE: legacy sibling evidence unavailable: {exc}") from exc
            return base,{base["input_sha256"]}
        for row in rows:
            if (row.get("state") not in ("CLOSED", "FAILED", "TIMEOUT")
                    or row.get("active_at_close") != 0 or not row.get("finished_ns")):
                kind="baseline" if row is base else "revision"
                missing=[]
                if row.get("state") not in ("CLOSED","FAILED","TIMEOUT"):
                    missing.append("terminal_state")
                if row.get("active_at_close")!=0:
                    missing.append("job_empty")
                if not row.get("finished_ns"):
                    missing.append("finished_ns")
                raise ValueError(f"paired Job active or ownership uncertain ({kind}, "
                    f"state={row.get('state')}, job={row.get('job_root_pid')}, "
                    f"deadline_ns={base['deadline_ns']}, missing={','.join(missing)}). "
                    "Read copied receipts with server.clinic_reconcile. No resubmission.")
    used = {r["input_sha256"] for r in rows}
    for r in rows:
        used.update((r.get("saved") or {}).values())
        used.update(v for k,v in (r.get("readback") or {}).items() if k.endswith("_sha256"))
    return base, used


def _pair(plan):
    return science.digest(list(local.identity(plan)[:2]))


def _inside(root, name):
    path = root / name
    if (not path.is_file() or path.resolve() != path
            or not path.resolve().is_relative_to(root)):
        raise ValueError("expected local comparison input")
    return path


def _version(archive, expected, *, repair=None):
    if not archive.is_file() or local.fr._hash(archive) != expected:
        raise ValueError("version archive digest mismatch")
    root = Path(__file__).resolve().parents[1]
    # The registration describes the original build for the entire experiment.
    # On managed continuation compare the host's runtime to its own manifest.
    with zipfile.ZipFile(archive) as z:
        names = {n[len("paper2simu/"):] for n in z.namelist()
                 if n.startswith(("paper2simu/server/", "paper2simu/scripts/")) and n.endswith(".py")}
        actual = {p.relative_to(root).as_posix() for d in ("server", "scripts")
                  for p in (root/d).rglob("*.py")}
        if len(set(z.namelist())) != len(z.namelist()) or not names or (names != actual and repair is None):
            raise ValueError("different project code inventory")
        names.add("paper2simu/SKILL.md")
        original={name:z.read("paper2simu/"+name) for name in names}
        actual.add("paper2simu/SKILL.md")
        active={name:(root/name).read_bytes() for name in actual}
        manifest=(root/"RELEASE_MANIFEST.json").read_bytes()

        archived=science.digest({n:hashlib.sha256(b).hexdigest() for n,b in original.items()})
        if original!=active or manifest!=z.read("paper2simu/RELEASE_MANIFEST.json"):
            if repair is None:
                changed=sorted(name for name in names if active[name]!=original[name])
                raise ValueError("version package differs from active code: "+
                                 (changed[0] if changed else "RELEASE_MANIFEST.json"))
            hashes={n:hashlib.sha256(b).hexdigest() for n,b in active.items()}
            published={r["path"]:r["sha256"] for r in json.loads(manifest)["files"]
                       if r["path"]=="paper2simu/SKILL.md" or
                       (r["path"].startswith(("server/","scripts/")) and r["path"].endswith(".py"))}
            if published!=hashes:
                raise ValueError("repair runtime differs from release manifest")
            repair.update(original_archive=expected,original_code=archived,active_code=science.digest(hashes),
                          active_manifest=hashlib.sha256(manifest).hexdigest())
        return archived


def _records(home, plan):
    directory=home/"registry"/_pair(plan)
    if directory.resolve()!=directory:
        raise ValueError("redirected pair registry")
    try:
        files=os.listdir(directory)
    except FileNotFoundError:
        return []
    records=[]
    for name in files:
        if name.lower().endswith(".json"):
            record=science.read(_inside(directory,name))
            if record["experiment_id"]+".json"!=name:
                raise ValueError("changed comparison registry name")
            records.append(record)
    return records


@contextmanager
def _mutex(home, plan):
    # Short operations on other physical points use different lock files.
    locks = home.parent / ".paper2simu-local" / "pair-locks"
    locks.mkdir(exist_ok=True)
    path=locks / (_pair(plan) + ".sqlite")
    if path.resolve()!=path:
        raise ValueError("redirected pair lock")
    with closing(sqlite3.connect(path, timeout=0 if home.exists() else 10)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        yield


def _others(home, plan, current, proofs=None):
    used = set()
    for record in _records(home, plan):
        if record["experiment_id"] == current:
            continue
        other = record_root(home,record)
        external="location" in record
        base, assets = _original(other, plan, sibling=record, proofs=None if external else proofs,
                                 located=external)
        used.update(assets)
        if (base["input_sha256"] != record["built_sha256"] or
                external and (not record.get("workflow_owner") or base.get("workflow_owner")!=record["workflow_owner"])):
            raise ValueError("registered experiment ledger changed")
    return used


def _consumer(home, plan, proofs, parent):
    from . import comparison_audit
    records = _records(home, plan)
    owners = [r for r in records if r.get("legacy_nonoverlap")]
    if len(proofs)!=1 or len(owners)>1:
        raise ValueError("ambiguous legacy sibling")
    if not owners:
        if any("legacy_consumer" in r for r in records):
            raise ValueError("missing legacy consumer")
        return None
    owner, = owners
    path = home/"registry"/_pair(plan)/(owner["experiment_id"]+".json")
    pin = local.fr._hash(path)
    if owner["parent"]!=parent or any(r.get("legacy_consumer",pin)!=pin for r in records):
        raise ValueError("legacy consumer changed")
    comparison_audit.audit(path,pin,expected=(home/proofs[0]["experiment_id"],list(local.identity(plan))))
    return pin


def verify_location(owner, *, registered=False):
    """Recheck the original project on status, release and re-entry under the host profile."""
    loc=owner.cfg["comparison_location"]
    root=owner.root
    selection=Path(loc["selection"])
    home=selection.parent.parent
    if (not owner.cfg.get("comparison_fyp_sha256") or owner.plan["experiment_id"]!=root.name
            or Path(science.read(owner.task)["round_evidence"]["selection"])!=selection
            or _location(root,selection)!=loc):
        raise ValueError("changed comparison storage or selection")
    parent,_=_original(home.parent,owner.plan,located=True)
    grant=science.read(selection)
    if grant["parent"]!=_parent_key(parent):
        raise ValueError("different original Job")
    record=home/"registry"/_pair(owner.plan)/(root.name+".json")
    if record.exists() or registered or _ledger(root).exists():
        rec=science.read(_inside(record.parent,record.name))
        if not registered and not _ledger(root).is_file():
            raise ValueError("registered experiment missing ledger; do not resubmit")
        if (rec.get("location")!=loc or rec.get("experiment_root")!=str(root) or rec["experiment_id"]!=root.name
                or rec["parent"]!=grant["parent"] or rec["identity"]!=list(owner.identity)
                or rec["snapshot"]["selection_sha256"]!=science.digest(grant)
                or rec["built_sha256"]!=owner.asset_hash or rec.get("workflow_owner")!=owner.key):
            raise ValueError("unbound external comparison registry")
    return home


def check_launch(root, plan):
    """No direct ordinary launch in a reserved experiment directory."""
    if HOME not in [part.casefold() for part in root.parts] and "experiment_id" not in plan:
        return
    current = _active.get()
    if not current or current[:2] != (root, science.digest(plan)):
        raise ValueError("use case_flow.py compare for a version experiment")
    task, digest, selection, selection_hash = current[2:]
    if science.digest(science.read(task)) != digest or science.digest(science.read(selection)) != selection_hash:
        raise ValueError("comparison authority or task changed before submission")
    if selection.parent.parent!=root.parent:
        from .managed_job import binding
        owner=binding.get()
        if owner is None or owner.task!=task or verify_location(owner,registered=True)!=selection.parent.parent:
            raise ValueError("external experiment requires its enrolled comparison owner")


@contextmanager
def revision_owner(root, plan, execute):
    child = root.parent.name.casefold() == HOME
    if not execute:
        yield
        return
    if not child and ("experiment_id" in plan or HOME in [p.casefold() for p in root.parts]):
        raise ValueError("experiment outside original comparison directory")
    home = root.parent if child else root / HOME
    from .managed_job import binding
    owner=binding.get()
    if child and owner and "comparison_location" in owner.cfg:
        if owner.root!=root:
            raise ValueError("different comparison directory")
        home=verify_location(owner,registered=True)
    with _mutex(home, plan):
        if child:
            experiment = plan.get("experiment_id")
            rec = science.read(home/"registry"/_pair(plan)/(root.name + ".json"))
            if (root.name != experiment or rec["experiment_id"] != experiment or record_root(home,rec)!=root
                    or rec["identity"] != list(local.identity(plan))):
                raise ValueError("unregistered experiment revision")
            base, used = _original(home.parent, plan)
            if _parent_key(base) != rec["parent"]:
                raise ValueError("different original Job")
            if science.digest(science.read(home/"authorizations"/(experiment+".json"))) != rec["snapshot"]["selection_sha256"]:
                raise ValueError("original version selection changed")
            prior=getattr(owner,"comparison_repair",None)
            current={} if prior else None
            code=_version(Path(rec["archive"]),rec["version_sha256"],repair=current)
            with closing(sqlite3.connect(_ledger(root).as_uri()+"?mode=ro", uri=True)) as db:
                own = local.snapshot(db, plan)
            if not own or own["input_sha256"] != rec["built_sha256"]:
                raise ValueError("different comparison baseline")
            if prior and (current!=prior or code!=rec["code_sha256"] or owner.root!=root
                          or owner.key!=own.get("workflow_owner") or owner.parent!=own["terminal_sha256"]):
                raise ValueError("changed comparison repair or owner")
        saved_proofs = rec.get("legacy_nonoverlap",[]) if child else []
        successor = rec.get("legacy_consumer") if child else None
        checked = [] if saved_proofs or successor else None
        previous = _others(home, plan, root.name if child else None, checked)
        if successor and _consumer(home,plan,checked,rec["parent"])!=successor:
            raise ValueError("legacy consumer changed")
        if saved_proofs:
            def stable(items):
                return sorted(science.digest({k:v for k,v in item.items() if k!="boot"}) for item in items)
            if stable(checked)!=stable(saved_proofs):
                raise ValueError("legacy sibling evidence changed")
        if child:
            asset = _inside(root, plan["recipe" if plan["solver"] == "comsol" else "case"])
            stamp = local.fr._hash(asset)
            if (asset.stat().st_nlink != 1 or plan.get("origin") != "NEW_FROM_PAPER"
                    or stamp != plan.get("case_sha256") or stamp in used or stamp in previous
                    or stamp in plan.get("historical_case_hashes", [])):
                raise ValueError("historical or unbound comparison revision")
        yield


def _parent_key(row):
    return {k:row[k] for k in ("job_root_pid","job_created","input_sha256",
                               "first_submit_ns","deadline_ns")}


def compare(path, doc, plan, execute):
    from .case_flow import source

    root = path.parent
    home = root.parent
    exp = plan.get("experiment_id")
    if (not isinstance(exp,str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,95}",exp)
            or home.name != HOME or root.name != exp or HOME in home.parent.parts):
        raise ValueError("expected original task/.paper2simu-comparisons/<experiment_id>")
    rnd = doc["round_evidence"]
    _inside(root, doc["plan"])
    _inside(root, doc["paper_file"])
    asset = _inside(root, plan["recipe" if plan["solver"]=="comsol" else "case"])
    if asset.stat().st_nlink != 1:
        raise ValueError("expected independent native input")
    selected=Path(rnd["selection"])
    location=None
    if selected.is_absolute() and selected.parent.parent!=home:
        location=_location(root,selected)
        home=selected.parent.parent
    auth_file = _inside(home, "authorizations/" + exp + ".json")
    if (root/selected).resolve()!=auth_file:
        raise ValueError("use the original project's experiment selection")
    grant = science.read(auth_file)
    if not location and "experiment_root" in grant:
        raise ValueError("external selection requires its original project")
    snapshot = source(root, doc, plan)
    key = list(local.identity(plan))
    if (grant.get("independent_version_experiment") is not True
            or not isinstance(rnd.get("round_id"),str) or not rnd["round_id"].strip()
            or not isinstance(rnd.get("authorization_ref"),str) or not rnd["authorization_ref"].strip()
            or grant.get("cases") is None
            or science.digest(grant) != snapshot["selection_sha256"]
            or grant.get("experiment_id") != exp
            or grant.get("authorization_ref") != rnd["authorization_ref"]
            or grant.get("pair_key") != key[:2]
            or grant.get("version_sha256") != rnd.get("version_sha256")
            or not grant.get("version_sha256")
            or grant.get("metrics_sha256") != science.digest(doc["metrics"])
            or grant.get("built_sha256") != snapshot["asset_sha256"]
            or not doc.get("inputs") or not doc.get("physics")
            or not all(doc["physics"].values()) or doc.get("environment_block")
            or science.topology(doc.get("model",{}))
            or any(not x.get("selected") for x in science.reconstruct(root, doc)[0].values())):
        raise ValueError("independent version authority, pairing or paper build incomplete")
    archive = (root/rnd["package"]).resolve(strict=True)
    from .managed_job import binding as workflow_owner
    owner=workflow_owner.get()
    if location and (execute or owner is not None):
        if (owner is None or owner.task!=path or owner.cfg.get("comparison_location")!=location
                or verify_location(owner)!=home):
            raise ValueError("use the enrolled comparison for external storage")
    repair={} if (not execute and owner is not None and owner.task==path
                  and owner.cfg.get("comparison_fyp_sha256")) else None
    code_hash = _version(archive, grant["version_sha256"],repair=repair)
    lock = home.parent / ".paper2simu-local" / "pair-locks" / (_pair(plan) + ".sqlite")
    with (_mutex(home, plan) if execute or lock.exists() else nullcontext()):
        parent, used = _original(home.parent, plan, located=bool(location))
        if (grant.get("parent") != _parent_key(parent) or snapshot["asset_sha256"] in used
                or plan.get("case_sha256") != snapshot["asset_sha256"]):
            raise ValueError("original Job mismatch or reused native asset")
        binding = dict(code_sha256=code_hash, experiment_id=exp, identity=key, pair_key=key[:2],
                       round_id=rnd["round_id"], version_sha256=grant["version_sha256"],
                       parent=_parent_key(parent), built_sha256=snapshot["asset_sha256"],
                       archive=str(archive), snapshot=snapshot,
                       inputs_sha256=science.digest([doc["inputs"],doc["physics"],doc.get("model")]))
        records = _records(home,plan)
        existing = next((r for r in records if r["experiment_id"] == exp),None)
        if location:
            binding.update(experiment_root=str(root),location=location,
                           workflow_owner=owner.key if owner else (existing or {}).get("workflow_owner"))
        if repair and not existing:
            raise ValueError("repair requires an existing registered comparison")
        for field in ("legacy_nonoverlap","legacy_consumer"):
            if existing and field in existing:
                binding[field]=existing[field]
        if existing and existing != binding:
            raise ValueError("experiment already registered with different evidence")
        if any(r["experiment_id"] != exp and (
                r["code_sha256"] == code_hash or r["round_id"] == binding["round_id"] or r["version_sha256"] == binding["version_sha256"]
                or r["built_sha256"] == binding["built_sha256"]) for r in records):
            raise ValueError("duplicate paired round, version or native input")
        result = dict(mode="compare",experiment_id=exp, pair_key=key[:2],operation_id=key[2],
                      version_sha256=binding["version_sha256"],new_submissions=0,
                      execution_performed=False,first_submit_ns=None,deadline_ns=None)
        if location:
            result.update(experiment_root=str(root),comparison_location=location)
        if existing:
            if not _ledger(root).is_file():
                raise ValueError("registered experiment missing ledger; do not resubmit")
            (prior,) = local.run(root/doc["plan"],status=True)
            if not prior.get("first_submit_ns") or prior.get("input_sha256") != binding["built_sha256"]:
                raise ValueError("registration needs reconciliation; no automatic resubmit")
            if repair:
                if prior.get("workflow_owner")!=owner.key:
                    raise ValueError("repair requires the original managed closed baseline")
                if prior["state"]=="CLOSED":
                    owner.comparison_repair=repair
                elif prior["state"]=="FAILED" and prior.get("solver")=="comsol" and prior.get("failed_checkpoint"):
                    # Replay only. A failed save never gets a revision capability.
                    from . import campaign, fyp_legacy
                    import time
                    base,=campaign.ledger_rows(path)
                    owner.check_binding(base,base)
                    now=time.time_ns()
                    if base.get("terminal_sha256")!=prior.get("terminal_sha256"):
                        raise ValueError("changed comparison terminal")
                    expired=now>=base["deadline_ns"]
                    fyp_legacy.terminal(base,root/".paper2simu-local",None,now,
                                        managed_failure=expired,checkpoint_only=not expired)
                else:
                    raise ValueError("repair requires the original managed closed baseline")
            return dict(result,state="REPLAY",native_state=prior["state"],
                        first_submit_ns=prior["first_submit_ns"],deadline_ns=prior["deadline_ns"])
        if _ledger(root).exists() or any((root/".paper2simu-science").glob("*/submitted.json")):
            raise ValueError("use a fresh experiment directory")
        proofs=[]
        if binding["built_sha256"] in _others(home,plan,exp,proofs):
            raise ValueError("historical input from another version")
        if not proofs and any("legacy_nonoverlap" in r or "legacy_consumer" in r for r in records):
            raise ValueError("missing legacy sibling evidence")
        if proofs:
            if any(r.get("parent")!=binding["parent"] for r in records
                   if r["experiment_id"]==proofs[0]["experiment_id"]):
                raise ValueError("legacy sibling parent mismatch")
            pin=_consumer(home,plan,proofs,binding["parent"])
            field="legacy_consumer" if pin else "legacy_nonoverlap"
            result[field]=binding[field]=pin or proofs
        if not execute:
            return dict(result,state="COMPARISON_READY")
        # The existing workflow validates the build before the durable reservation.
        # Enrolled inputs include a locked build.json. Revalidate without replacing it.
        prepared, folder = science.run(path,False,workflow_owner.get() is None)
        if prepared["binding"]["asset_sha256"] != binding["built_sha256"]:
            raise ValueError("comparison asset changed")
        if proofs:
            verified=[]
            _others(home,plan,exp,verified)
            if verified!=proofs or _consumer(home,plan,verified,binding["parent"])!=pin:
                raise ValueError("legacy evidence changed during preparation")
        registry = home / "registry" / _pair(plan)
        registry.mkdir(parents=True,exist_ok=True)
        with (registry/(exp+".json")).open("x",encoding="utf8") as f:
            f.write(science.encode(binding))
        token = _active.set((root, science.digest(plan), path, science.digest(doc),
                             auth_file, snapshot["selection_sha256"]))
        try:
            report, folder = science.run(path,True,False)
        finally:
            _active.reset(token)
        (row,) = local.run(root/doc["plan"],status=True)
        submitted = int(bool(row.get("first_submit_ns")))
        return dict(result,state=row["state"],native_state=row["state"],verdict=report["verdict"],
                    report=str(folder/"report.md"),new_submissions=submitted,
                    execution_performed=bool(submitted),first_submit_ns=row.get("first_submit_ns"),
                    deadline_ns=row.get("deadline_ns"),events=report["native_events"])
