"""Advisory handoff for direct workflow consumers. Never authorizes a release."""
import time

from .trial_policy import continuation

PARENT_KEYS = ("paper", "case_id", "operation_id", "solver", "input_sha256",
               "science_snapshot_sha256", "job_root_pid", "job_created",
               "first_submit_ns", "deadline_ns", "watch_end_tick", "terminal_sha256")


def measured_cap(doc,report,row):
    """Route only a recorded, zero-step reopened study limit to numerical recovery."""
    cfg=doc.get("improvement",{})
    events=report["native_events"]
    cap=(row.get("returned") or {}).get("iteration_limit")
    return (row.get("solver")=="fluent" and doc.get("study") and "construction" in doc
            and cfg.get("trial_policy")=="response-v1" and cfg.get("parameter_learning")=="study-v3"
            and cfg.get("research_agent",True) is True and not cfg.get("corrections")
            and (doc.get("numerical_verification",{}).get("veto") is False or
                 "numerical_verification" not in doc)
            and type(cap) is int and cap>0 and events.get("actual_iterations")==cap
            and events.get("termination")=="LIMIT_UNCONFIRMED"
            and events.get("reopen_iterations")=="MEASURED_ZERO"
            and events.get("save")==events.get("reopen")=="VERIFIED")


def prepared_cap(doc,report,row):
    """Route a managed initial limit to prepared review, never to study learning."""
    from . import managed_job, science_workflow as wf
    owner=managed_job.binding.get()
    cfg=doc.get("improvement",{})
    events=report.get("native_events") or {}
    cap=(row.get("returned") or {}).get("iteration_limit")
    pin=report.get("binding") or {}
    plan=doc.get("numerical_verification") or {}
    return bool(events.get("termination")=="LIMIT_UNCONFIRMED" and row.get("solver")=="fluent"
            and owner and row.get("workflow_owner") and row["workflow_owner"]==getattr(owner,"key",None)
            and not row.get("revision_of") and row.get("terminal_sha256")
            and events.get("iteration_source")=="session-v1" and type(cap) is int and cap>0
            and events.get("actual_iterations")==cap and events.get("reopen_iterations")=="MEASURED_ZERO"
            and events.get("save")==events.get("reopen")=="VERIFIED"
            and cfg.get("trial_policy")=="response-v1" and cfg.get("research_agent") is True
            and cfg.get("corrections") and plan.get("veto") is False
            and pin.get("trial_policy_sha256")==wf.digest(cfg) and pin.get("verification_sha256")==wf.digest(plan))


def review(doc, report, row, execute):
    entry = continuation(doc, report, execute)
    result = dict(entry=entry, native_state=report["native_state"],
                  verdict=report["verdict"], execution_authorized=False)
    events = report["native_events"]
    result["termination"] = events["termination"]
    failed = [key for key, metric in report["metrics"].items() if metric["status"] == "FAIL"]
    result["failed_metrics"] = failed
    if not execute or report["verdict"] != "REVIEW" or not report["submitted"]:
        return dict(result, action=entry)
    if (row.get("state") != "CLOSED" or row.get("submissions") != 1
            or row.get("exit_code") != 0 or row.get("active_at_close") != 0):
        return dict(result, action="RECONCILE_PARENT")
    # A successful parent and an independent stop drill are different processes.
    result["stop_drill"] = "NOT_CHECKED"
    prepared=prepared_cap(doc,report,row)
    retry=prepared or measured_cap(doc,report,row)
    if row["solver"]=="fluent" and events["termination"]!="CONVERGED" and not retry:
        return dict(result, action="DIAGNOSE_CONVERGENCE")
    if entry != "ENTER_CORRECTION":
        return dict(result, action=entry)
    from .numerical_verification import supported
    if not retry and ((not failed and supported(report)) or any(
            v["status"] not in ("PASS","FAIL") for v in report["metrics"].values())):
        return dict(result, action="DIAGNOSE_READBACK")
    if not all(row.get(k) for k in PARENT_KEYS):
        return dict(result, action="UNBOUND_PARENT")
    result["parent"] = {key: row[key] for key in PARENT_KEYS}
    # A host-specific profile may bind the original executor. Never infer a new one.
    if row.get("s09_profile"):
        result["parent"]["s09_profile"] = row["s09_profile"]
    if (row["deadline_ns"] - row["first_submit_ns"] != 14400 * 10**9
            or report["deadline_ns"] != row["deadline_ns"]):
        return dict(result, action="CLOCK_MISMATCH")
    if time.time_ns() >= row["deadline_ns"] or time.perf_counter_ns() >= row["watch_end_tick"]:
        return dict(result, action="EXPIRED")
    if (report.get("queue") and report["queue"][0].get("read_only")
            and not (prepared and report["queue"][0].get("domain")=="numerics")
            or doc["improvement"].get("max_revisions") == 0):
        return dict(result, action="DIAGNOSE_ONLY")
    axes = sorted(report.get("binding", {}).get("adjustable", {}))
    cfg = doc["improvement"]
    discover = (cfg.get("trial_policy") == "response-v1" and cfg.get("research_agent") is not False
                and cfg.get("pivot_strategy") == "physics-discovery-v1")
    if not axes and not (discover or doc.get("controls") or doc["improvement"].get("corrections")
                         or (row["solver"]=="fluent" and cfg.get("response_schemes"))
                         or report.get("binding", {}).get("repair_source")):
        return dict(result, action="NO_BOUND_TRIAL")
    return dict(result, action="REVIEW_TRIAL", frozen_axes=axes, next_required=[
        "evidence", "bounded change", "prediction", "falsifier", "remaining budget",
        "original executor", "independent stop evidence", "independent reopen", "keep or revert"])
