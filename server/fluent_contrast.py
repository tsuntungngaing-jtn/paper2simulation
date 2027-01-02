"""Single-setting contrasts for ordinary prepared Fluent 23.1 trials.

Review the exact parent + numerical command, then materialize that command only.
A settings probe/build never initializes, iterates, scores or grants a revision.
"""
import os
from pathlib import Path
import time

from . import channel_revision, local_cases, fluent_round, managed_job, prepared_review, science_workflow as wf
from .numerical_verification import require
from .revision_assets import immutable


def nodes(settings):
    methods = settings.solution.methods
    result = {}
    if methods.gradient_scheme.is_active():
        result["gradient"] = methods.gradient_scheme
    disc = methods.discretization_scheme
    if disc.is_active() and "pressure" in disc.get_object_names():
        result["pressure"] = disc["pressure"]
    return result


def methods(settings):
    m = settings.solution.methods
    return dict(gradient=m.gradient_scheme.get_state() if m.gradient_scheme.is_active() else None,
                schemes=m.discretization_scheme.get_state() if m.discretization_scheme.is_active() else {})


def changed(before, field, value):
    if field == "gradient":
        return dict(before, gradient=value)
    require(field == "pressure" and field in before["schemes"], "unknown interpolation")
    return dict(before, schemes=dict(before["schemes"], pressure=value))


def verify_methods(settings, spec):
    actual = methods(settings)
    require(actual == changed(spec["before"], spec["field"], spec["value"]),
            "unexpected discretization after loading the case")
    return actual


def entry():
    """Runs under channel_revision.build's original-clock Job and Guard."""
    from .clinic_urf import ALIASES, release
    from .windows_job import lock_input
    path = Path.cwd()
    cfg = wf.read(path/"input.json")
    source = Path(cfg["case"])
    with lock_input(source):
        require(fluent_round._hash(source) == cfg["parent"], "changed baseline")
        session = fluent_round.launch()
        try:
            require(release(session.get_fluent_version()) in ALIASES["23.1.0"], "different Fluent release")
            settings = session.settings
            settings.file.read_case(file_name=str(source))
            before = methods(settings)
            controls = nodes(settings)
            allowed = {k: v.allowed_values() or [] for k, v in controls.items()}
            result = dict(worker=os.getpid(), input=wf.digest(cfg), before=before, allowed=allowed)
            spec = cfg["change"]
            if spec:
                require(spec["before"] == before and spec["parent"] == cfg["parent"]
                        and spec["value"] in allowed[spec["field"]], "changed native option")
                controls[spec["field"]].set_state(spec["value"])
                result["applied"] = verify_methods(settings, spec)
                target = path/"prepared.cas.h5"
                require(not target.exists(), "existing contrast output")
                session.tui.file.write_case(target.name)
                result["output"] = fluent_round._hash(target)
        finally:
            session.exit()
    immutable(path/"status.json", wf.encode(result).encode())


def applicable(doc, plan):
    cfg = doc.get("improvement", {})
    return bool(plan.get("solver") == "fluent" and plan.get("version") in ("23.1", "23.1.0")
                and not plan.get("profile") and not plan.get("transient") and not plan.get("urf")
                and doc.get("analysis_type") != "transient" and cfg.get("trial_policy") == "response-v1"
                and cfg.get("research_agent") is True and doc.get("revision", {}).get("authorized") is True
                and (doc.get("numerical_verification") or {}).get("veto") is False
                and managed_job.binding.get() is None)


def scope(root, doc, plan, base, rows, contract):
    folder = root/".paper2simu-science"/wf.digest(list(local_cases.identity(base)[:2]))[:24]
    frozen = wf.read(folder/"submitted.json")
    require(applicable(doc, plan) and base["science_snapshot_sha256"] == wf.digest(frozen)
            and contract == wf.digest([frozen, base["first_submit_ns"], base["deadline_ns"], None,
                                       doc["improvement"], doc["revision"]])
            and frozen["trial_policy_sha256"] == wf.digest(doc["improvement"])
            and frozen["verification_sha256"] == wf.digest(doc["numerical_verification"])
            and frozen["metrics"] == doc["metrics"], "changed ordinary correction scope")
    for row in [base, *rows]:
        require(not row.get("workflow_owner") and not row.get("s09_profile")
                and row["state"] == "CLOSED" and row["exit_code"] == row["active_at_close"] == 0
                and row["submissions"] == 1 and row["terminal_sha256"]
                and local_cases.identity(row) == local_cases.identity(base) == local_cases.identity(doc)
                and row["first_submit_ns"] == base["first_submit_ns"] and row["deadline_ns"] == base["deadline_ns"],
                "unverified ordinary contrast history")
    return folder, wf.digest([contract, wf.digest(doc), [r["terminal_sha256"] for r in [base, *rows]]])


def remaining(base):
    return min(managed_job.remaining(base["deadline_ns"]), managed_job.ceiling(base)-time.perf_counter_ns())


def native(root, folder, doc, plan, base, spec, *, run=False):
    cfg = dict(case=str(root/plan["case"]), parent=base["input_sha256"], version=plan["version"],
               change=spec, terminal=base["terminal_sha256"])
    path = folder/("methods-"+wf.digest(cfg)[:24])
    if run:
        managed_job.check_open()
        channel_revision.authorize_build(root, path, doc, plan, base, cfg)
        if not (path/"job.json").exists():
            with (path/"started.json").open("x", encoding="utf8") as f:
                f.write(wf.encode(cfg))
            channel_revision.build(path, base["deadline_ns"], managed_job.ceiling(base), contrast=True)
    job = wf.read(path/"job.json")
    result = wf.read(path/"status.json")
    require(path.resolve(strict=True) == path and wf.read(path/"input.json") == cfg
            and result["input"] == wf.digest(cfg) and result["worker"] in job["members"]
            and job["exit_code"] == job["active_at_close"] == 0
            and job["closed_ns"] < job["deadline_ns"] == base["deadline_ns"]
            and fluent_round._hash(root/plan["case"]) == cfg["parent"], "invalid settings receipt")
    if not spec:
        return result
    target = path/"prepared.cas.h5"
    require(result["before"] == spec["before"] and spec["value"] in result["allowed"][spec["field"]]
            and result["applied"] == changed(spec["before"], spec["field"], spec["value"])
            and target.resolve(strict=True) == target and fluent_round._hash(target) == result["output"],
            "changed numerical contrast")
    return dict(case=str(target.relative_to(root)), sha256=result["output"], origin="NEW_FROM_PAPER",
                parent_sha256=cfg["parent"], domain="numerics", source=description(spec))


def description(spec):
    return "Fluent Solution Methods, same original Case. "+spec["field"]+" -> "+spec["value"]


def options(probe, base, rows):
    used = {wf.digest(r["scheme_trial"]["contrast"]) for r in rows if "scheme_trial" in r}
    before = probe["before"]
    for field, values in probe["allowed"].items():
        for value in values:
            if not isinstance(value, str) or not value.strip() or changed(before, field, value) == before:
                continue
            spec = dict(before=before, parent=base["input_sha256"], field=field, value=value)
            key = wf.digest(spec)
            if key not in used:
                yield key, spec


def propose(root, doc, plan, base, rows, contract, out, vetoes, budget, source):
    from .saved_face_review import measured
    folder, key = scope(root, doc, plan, base, rows, contract)
    history = out["history"]
    seen = [r["input_sha256"] for r in rows]
    directory = folder/"contrasts"
    directory.mkdir(exist_ok=True)
    prior = prepared_review.receipt(directory, key, seen)
    if prior and prior["review"]["decision"] != "ACCEPT":
        out["prepared_review"] = prior
        return "HOLD_AGENT_REVIEW" if prior["review"]["decision"] == "HOLD" else "DIAGNOSE"
    if remaining(base) <= budget:
        return "INSUFFICIENT_TIME"
    # Validate the actual original terminals, readers and saved pairs. Missing
    # tractions/budgets stay in the research packet; no numerical PASS is inferred.
    faces = []
    for row, trial in zip([base, *rows], history, strict=True):
        v = trial["verification"]
        if row is not base and trial is not history[-1] and trial.get("reason")=="LIMIT_UNCONFIRMED":
            # An earlier exhausted solve has no response to compare. Keep the
            # attempt and its identity, but never synthesize an observation.
            from .managed_workflow import audit
            audit(row, root)
            faces.append(None)
            continue
        if (trial.get("reason") or trial["decision"] in ("INVALID", "SUPERSEDED", "HOLD")
                or v["status"] == "CONFLICT" or v.get("paper_scores") != trial["scores"]
                or set(trial["scores"]) != set(doc["metrics"]) or not trial["scores"]
                or not all(score["status"] in ("PASS", "FAIL") for score in trial["scores"].values())
                or ("scheme_trial" in row and not v.get("scheme_receipt"))):
            return "DIAGNOSE"
        faces.append(measured(doc, row, trial["events"], v["binding"]))
    if remaining(base) <= budget:
        return "INSUFFICIENT_TIME"
    probe = native(root, directory, doc, plan, base, None, run=True)
    specs = dict(options(probe, base, rows))
    if not specs:
        return "DIAGNOSE"
    # Every possible input here is an exact command on the common frozen R0,
    # never an arbitrary Case, physical parameter or code supplied by an agent.
    experiments = {h: dict(axis="scheme", command=spec, source=description(spec))
                   for h, spec in specs.items()}
    numerical = dict(doc["numerical_verification"], experiments=experiments)
    scoped = dict(doc, numerical_verification=numerical)
    eligible_inputs = {h: (i, exp, None) for i, (h, exp) in enumerate(experiments.items())}
    choices = [(False, i, budget, 0, h) for i, h in enumerate(experiments) if h not in vetoes]
    if not choices:
        return "DIAGNOSE"
    review = prepared_review.select(directory, scoped, key, base, history, choices, eligible_inputs,
                                    vetoes, source, faces=faces)
    out["prepared_review"] = review
    if review["review"]["decision"] != "ACCEPT":
        return "HOLD_AGENT_REVIEW" if review["review"]["decision"] == "HOLD" else "DIAGNOSE"
    chosen = review["proposal"]["asset"]
    packet = wf.read(directory/("options-"+review["request"]+".json"))
    require(packet["attempts"] == [prepared_review.response(t) for t in history]
            and packet["saved_fields"] == faces and packet["options"][chosen]["experiment"] == experiments[chosen],
            "different reviewed response")
    if remaining(base) <= budget:
        return "INSUFFICIENT_TIME"
    spec = specs[chosen]
    item = native(root, directory, doc, plan, base, spec, run=True)
    require(item["sha256"] not in {c["sha256"] for c in doc["improvement"].get("corrections", [])}
            and item["sha256"] not in seen, "duplicate numerical contrast")
    proposal = dict(review["proposal"], axis="scheme", source=item["source"], command=spec,
                    review=review["review"]["reason"], veto=False)
    return dict(context=key, change=dict(field=spec["field"], item=item), contrast=spec,
                review=review, experiment=proposal)


def check(root, doc, plan, base, rows, contract, record, *, replay=False):
    folder, key = scope(root, doc, plan, base, rows, contract)
    directory = folder/"contrasts"
    seen = [r["input_sha256"] for r in rows]
    previous = prepared_review.receipt(folder, contract, seen)
    spec = record["contrast"]
    h = wf.digest(spec)
    approved = prepared_review.receipt(directory, key, seen, h)
    require((not previous or previous["review"]["decision"] == "VETO")
            and key == record["context"] and approved and record["review"] == approved
            and h not in approved["vetoes"] and (replay or remaining(base) > approved["cost_ns"]),
            "stale, vetoed or unaffordable numerical contrast")
    packet = wf.read(directory/("options-"+approved["request"]+".json"))
    probe = native(root, directory, doc, plan, base, None)
    item = native(root, directory, doc, plan, base, spec)
    require(dict(options(probe, base, rows)).get(h) == spec
            and packet["options"][h]["experiment"]["command"] == spec
            and [t["asset"] for t in packet["attempts"]] == [base["input_sha256"], *seen]
            and all((not t["binding"] and t["termination"]=="LIMIT_UNCONFIRMED") or
                    t["binding"]["terminal"] == r["terminal_sha256"]
                    for t,r in zip(packet["attempts"],[base,*rows],strict=True))
            and record["change"] == dict(field=spec["field"], item=item)
            and record["experiment"] == dict(approved["proposal"], axis="scheme", source=item["source"],
                command=spec, review=approved["review"]["reason"], veto=False),
            "unbound contrast or changed settings")
    return item


def reopened(plan, row):
    record = row["scheme_trial"]
    spec = record["contrast"]
    reader = row["readback"]
    actual = changed(spec["before"], spec["field"], spec["value"])
    require(reader["iteration_evidence"] == "MEASURED_ZERO" and reader["additional_iterations"] == 0
            and reader.get("contrast") == actual and row["input_sha256"] == record["change"]["item"]["sha256"]
            and row["revision_of"] == spec["parent"], "different reopened interpolation")
    builds = plan.get("builds", {})
    parent = builds.get(row["revision_of"], {})
    derived = dict(parent, fixed=wf.digest([parent.get("fixed"), spec]))
    return dict(plan, builds={**builds, row["input_sha256"]: derived}), dict(
        parent=spec["parent"], field=spec["field"], methods=actual, reader=reader["pid"])
