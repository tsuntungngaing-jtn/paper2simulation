"""Verified Fluent face observations. No paper scores or release authority."""
from contextlib import ExitStack
from pathlib import Path

from . import campaign, fluent_reopen, managed_job, round_events, science_workflow as wf
from .managed_job import require
from .revision_assets import immutable
from .windows_job import lock_input


FIELDS = {"forward_flux", "reverse_flux", "per_branch_flux", "profile", "transverse"}


def _read(owner, base, row, trial, plan_hash):
    """Authenticate the actual completed pair, including any separate counter receipt."""
    require(owner.key and row.get("workflow_owner") == owner.key, "wrong saved field owner")
    return _verified(owner.root, row, trial, plan_hash, lambda: owner.check(row, base))


def _verified(root, row, trial, plan_hash, audit):
    from . import face_observations
    folder = Path(row["folder"])
    require(folder.resolve(strict=True) == folder and folder.parent == root / ".paper2simu-local",
            "foreign saved field directory")
    with ExitStack() as locks:
        for name in ("result.cas.h5", "result.dat.h5"):
            path = folder / name
            require(path.resolve(strict=True) == path, "indirect saved field")
            locks.enter_context(lock_input(path))
        audit()
        view = fluent_reopen.effective(row)
        reader = view["readback"]
        events = round_events.describe(row)
        binding = trial["verification"]["binding"]
        require(row["input_sha256"] == trial["asset"]
                and events["job_key"] == binding["job"] == trial["events"]["job_key"]
                and events["termination"] == "CONVERGED" and events["save"] == events["reopen"] == "VERIFIED"
                and binding["terminal"] == row["terminal_sha256"] and binding["checkpoint"] == row["saved"]
                and binding["plan"] == row["plan_sha256"] and binding["verification"] == plan_hash
                and binding["readback"] == wf.digest(reader) and reader["iteration_evidence"] == "MEASURED_ZERO"
                and reader["iterations_before"] == reader["iterations_after"] == events["actual_iterations"]
                and reader["additional_iterations"] == 0, "unbound saved field reader or trial")
        item = dict(asset=trial["asset"], job=events["job_key"], terminal_sha256=row["terminal_sha256"],
                    plan_sha256=row["plan_sha256"], saved=row["saved"], reader_sha256=binding["readback"],
                    reader={k: reader[k] for k in ("pid", "created_at", "iterations_before", "iterations_after",
                                                   "additional_iterations", "iteration_evidence")})
        if "counter_terminal_sha256" in reader:
            item["counter_terminal_sha256"] = reader["counter_terminal_sha256"]
        try:
            item["observations"] = face_observations.reconstruct(row)
        except (ImportError, OSError, ValueError, KeyError, TypeError, ArithmeticError, RuntimeError) as exc:
            # Do not turn an unsupported dataset into an observation, or abandon other Jobs.
            item["observations"] = {"gaps": [str(exc) if isinstance(exc, ValueError) else type(exc).__name__]}
        return item


def measured(doc, row, events, binding):
    """Re-derive only from this sealed Job. Never take measurements from an exported review."""
    return _measurement(doc, row, events, binding)["observations"]


def _measurement(doc, row, events, binding):
    import sqlite3
    from . import improve_case, local_cases
    from .clinic_approval import sha
    from .managed_workflow import Enrollment, audit
    root = Path(row["folder"]).parent.parent
    key = local_cases.identity(doc)
    pin = root / ".paper2simu-science" / wf.digest(list(key[:2]))[:24] / "submitted.json"
    owner = managed_job.binding.get()
    ordinary = owner is None and row.get("workflow_owner") is None
    try:
        if ordinary:
            rows = campaign.case_rows(root, key)
            require(rows and all(r.get("workflow_owner") is None and not r.get("s09_profile")
                                 for r in rows), "mixed saved face ownership")
            base, *revisions = rows
        else:
            base, revisions = improve_case.history(root, row)
    except sqlite3.Error as exc:
        raise ValueError("unavailable saved face ledger") from exc
    require(base and (ordinary or base.get("workflow_owner")) and doc.get("analysis_type") != "transient"
            and binding["identity"] == list(key) and binding["solver"] == row["solver"] == "fluent"
            and sha(pin) == base["science_snapshot_sha256"], "unbound saved face plan")
    frozen = wf.read(pin)
    require(binding["verification"] == frozen["verification_sha256"] == wf.digest(doc["numerical_verification"]),
            "unbound saved face plan")
    # Status calls decorate the ledger row. Audit the actual terminal, never the decoration.
    matches = [r for r in [base,*revisions] if r.get("terminal_sha256") == binding["terminal"]]
    require(len(matches)==1 and all(row.get(k)==v for k,v in matches[0].items()),
            "different saved face terminal")
    row = matches[0]
    require(local_cases.identity(row)==local_cases.identity(base)==local_cases.identity(doc)
            and (row is base or row["revision_of"]==base["input_sha256"])
            and row["first_submit_ns"]==base["first_submit_ns"] and row["deadline_ns"]==base["deadline_ns"],
            "different saved face case")
    trial = dict(asset=binding["job"][-1], events=events, verification=dict(binding=binding))
    if isinstance(owner, Enrollment):
        return _read(owner,base,row,trial,binding["verification"])
    if ordinary:
        # An ordinary revision belongs to the original native Job, not to an
        # Enrollment. Verify both terminals, not just a shared null owner.
        require(base["solver"] == "fluent" and base["input_sha256"] == frozen["asset_sha256"]
                and frozen["metrics"] == doc["metrics"] and base["submissions"] == row["submissions"] == 1
                and base["deadline_ns"] - base["first_submit_ns"] == local_cases.FOUR_HOURS_NS,
                "unbound ordinary saved face parent")
        if row is not base:
            require(row["metrics"] == frozen["metrics"] and row["evidence"]["parent_job"]
                    == [base["job_root_pid"], base["job_created"]], "different saved face parent Job")
            audit(base, root)
    else:
        require(row.get("workflow_owner") == base["workflow_owner"], "wrong saved field owner")
    return _verified(root, row, trial, binding["verification"], lambda: audit(row, root))


def scalar(obs, spec, condition, flow):
    """One declared steady boundary and sign convention. Never collapse a list of ports."""
    key, zone = spec["expression"], spec["selection"]
    require(key in FIELDS and spec["window"] == "steady" and zone in obs.get("zones", {}),
            "unknown saved face measurement, window or zone")
    boundary = obs["zones"][zone]
    forward = "inward" if boundary["kind"].endswith("inlet") else "outward"
    require(spec.get("normal") == forward and obs.get(key, {}).get("unit") == spec["unit"],
            "missing saved field or wrong direction or unit")
    value = obs[key]["by_zone"][zone]
    if key == "per_branch_flux":
        require(condition in flow.get("branches",()) and len(value)==len(boundary["ports"])==1,
                "need a single identified branch per zone")
        return value[0]
    if key in ("profile","transverse") and flow.get("uniform_inlet"):
        require(forward=="inward", "uniform inlet requires an inlet measurement")
    require(condition == key, "different saved face condition")
    return value


def collect(folder, doc, report, history, *, task=None):
    """Attach a diagnostic receipt to the original case, never a release."""
    from .managed_workflow import Enrollment, expired
    from .numerical_verification import prior_observation, requirements
    owner = managed_job.binding.get()
    if doc.get("analysis_type") == "transient" or not history:
        return
    if owner is not None:
        if (not isinstance(owner, Enrollment) or owner.plan["solver"] != "fluent"
                or owner.cfg.get("action") != "RUN_AND_REVIEW"):
            return
        task = owner.task
    elif task is None:
        return
    plan = doc.get("numerical_verification") or {}
    needed = FIELDS.intersection(requirements(doc).get("required_observations", ()))
    source = prior_observation(doc,history) or history[-1]
    verification = source.get("verification") or {}
    if owner is None and (verification.get("binding") or {}).get("solver") != "fluent":
        return
    if not needed or not any(verification.get("checks", {}).get("condition/"+key, {}).get("missing")
                             for key in needed):
        return
    plan_hash = wf.digest(plan)
    key = campaign.local_cases.identity(doc)
    if owner is not None:
        require(owner.folder == folder and task.parent == owner.root and key == owner.identity,
                "changed saved field scope")
    require(folder == task.parent / ".paper2simu-science" / wf.digest(list(key[:2]))[:24] and wf.read(task) == doc
            and report["binding"]["verification_sha256"] == plan_hash, "changed saved field scope")
    rows = campaign.ledger_rows(task)
    require(len(rows) == len(history) and rows[0]["deadline_ns"] == report["deadline_ns"]
            and all(r["state"] == "CLOSED" for r in rows), "unfinished or changed saved field history")
    base = rows[0]
    jobs = []
    readers = set()
    for row, trial in zip(rows, history):
        managed_job.check_open()
        if expired(base):
            return
        if trial.get("decision") == "INVALID" or not (trial.get("verification") or {}).get("binding"):
            continue
        if owner is None:
            require(row.get("workflow_owner") is None and row["input_sha256"] == trial["asset"],
                    "different ordinary saved face trial")
            item = _measurement(doc, row, trial["events"], trial["verification"]["binding"])
        else:
            item = _read(owner, base, row, trial, plan_hash)
        reader = item["reader"]
        identity = (reader["pid"], reader["created_at"])
        require(identity not in readers, "duplicate independent reader")
        readers.add(identity)
        obs = item["observations"]
        item["unobserved"] = sorted(k for k in needed if not obs.get("zones")
                                    or set(obs["zones"]) != set(obs.get(k, {}).get("by_zone", {})))
        jobs.append(item)
    managed_job.check_open()
    if not jobs or expired(base):
        return
    require(campaign.ledger_rows(task) == rows, "changed jobs during saved field review")
    receipt = dict(owner=owner.key if owner else None, identity=list(key),
                   experiment=owner.plan.get("experiment_id") if owner else None,
                   first_submit_ns=base["first_submit_ns"], deadline_ns=base["deadline_ns"],
                   task_sha256=wf.digest(doc), verification_sha256=plan_hash, required=sorted(needed),
                   execution_authorized=False, jobs=jobs)
    stamp = wf.digest(receipt)
    path = folder / ("saved-faces-"+stamp+".json")
    require(path.resolve() == path, "indirect saved field receipt")
    immutable(path, wf.encode(receipt).encode())
    return dict(record=path.name, sha256=stamp, jobs=jobs, required=sorted(needed))
