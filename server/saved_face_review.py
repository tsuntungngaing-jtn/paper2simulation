"""Read-only observations for a managed rediagnosis. Never a scoring or release input."""
from contextlib import ExitStack
from pathlib import Path

from . import campaign, fluent_reopen, managed_job, round_events, science_workflow as wf
from .managed_job import require
from .revision_assets import immutable
from .windows_job import lock_input


FIELDS = {"forward_flux", "reverse_flux", "per_branch_flux", "profile", "transverse"}


def _read(owner, base, row, trial, plan_hash):
    """Authenticate the actual completed pair, including any separate counter receipt."""
    from . import face_observations
    folder = Path(row["folder"])
    require(folder.resolve(strict=True) == folder and folder.parent == owner.root / ".paper2simu-local",
            "foreign saved field directory")
    with ExitStack() as locks:
        for name in ("result.cas.h5", "result.dat.h5"):
            path = folder / name
            require(path.resolve(strict=True) == path, "indirect saved field")
            locks.enter_context(lock_input(path))
        owner.check(row, base)
        view = fluent_reopen.effective(row)
        reader = view["readback"]
        events = round_events.describe(row)
        binding = trial["verification"]["binding"]
        require(row["workflow_owner"] == owner.key and row["input_sha256"] == trial["asset"]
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


def collect(folder, doc, report, history):
    """Called only by next_review under the original host lock and managed binding."""
    from .managed_workflow import Enrollment, expired
    from .numerical_verification import requirements
    owner = managed_job.binding.get()
    if (not isinstance(owner, Enrollment) or owner.plan["solver"] != "fluent"
            or doc.get("analysis_type") == "transient"
            or owner.cfg.get("action") != "RUN_AND_REVIEW" or not history):
        return
    plan = doc.get("numerical_verification") or {}
    needed = FIELDS.intersection(requirements(doc).get("required_observations", ()))
    verification = history[-1].get("verification") or {}
    if not needed or not any(verification.get("checks", {}).get("condition/"+key, {}).get("missing")
                             for key in needed):
        return
    plan_hash = wf.digest(plan)
    require(owner.folder == folder and owner.task.parent == owner.root and wf.read(owner.task) == doc
            and report["binding"]["verification_sha256"] == plan_hash, "changed saved field scope")
    rows = campaign.ledger_rows(owner.task)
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
    require(campaign.ledger_rows(owner.task) == rows, "changed jobs during saved field review")
    receipt = dict(owner=owner.key, identity=list(owner.identity), experiment=owner.plan.get("experiment_id"),
                   first_submit_ns=base["first_submit_ns"], deadline_ns=base["deadline_ns"],
                   task_sha256=wf.digest(doc), verification_sha256=plan_hash, required=sorted(needed),
                   execution_authorized=False, jobs=jobs)
    stamp = wf.digest(receipt)
    path = folder / ("saved-faces-"+stamp+".json")
    require(path.resolve() == path, "indirect saved field receipt")
    immutable(path, wf.encode(receipt).encode())
    return dict(record=path.name, sha256=stamp, jobs=jobs, required=sorted(needed))
