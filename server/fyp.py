"""Frozen paper queue. The native ledger remains the only submission authority."""
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import local_cases as local, science_workflow as wf
from .improve_case import history
from .round_events import describe


def decide(base, rows, result, now, *, doc=None):
    last = rows[-1] if rows else base
    start, end = base.get("first_submit_ns"), base.get("deadline_ns")
    out = dict(first_submit_ns=start, deadline_ns=end,
               remaining_s=max(0, end-now)/1e9 if end else None,
               operation=last.get("operation_id"), terminal=last.get("state"),
               stop_reason=last.get("stop_clock") or last.get("error"),
               complete=False, physical_pass=False, allow_skip=False)
    def pending(action, missing):
        return dict(out, action=action, missing=missing)
    from .windows_job import process_identity
    for row in [base, *rows]:
        if row["state"] not in ("FAILED","TIMEOUT","CLOSED"):
            return pending("OBSERVE_ORIGINAL","native exit")
        if (type(row.get("exit_code")) is not int or row.get("active_at_close") != 0
                or not row.get("empty_observed_ns") or not row.get("job_created")
                or not row.get("job_root_pid") or row.get("deadline_ns")!=end or row.get("first_submit_ns")!=start
                or process_identity(row["job_root_pid"]) == row["job_created"]):
            return pending("RECONCILE","exit, owner identity and empty Job observation")
    if not start or not end or end-start != local.FOUR_HOURS_NS:
        return pending("RECONCILE","original clock")
    follow = result.get("improvement") or {}
    state = follow.get("state") or result.get("verdict")
    out.update(reason=state, evidence=result.get("report"), next_review=follow.get("next_review"))
    if rows and result.get("report") and not follow.get("history"):
        journal = Path(result["report"]).with_name("improvement.json")
        if journal.exists():
            recorded = wf.read(journal)
            if recorded["state"] == state:
                follow = recorded
                if not out["next_review"]:
                    out["next_review"]=recorded.get("next_review")
    trials = follow.get("history", [])
    if follow.get("research_summary"):
        out["research_summary"]=follow["research_summary"]
    verification=follow.get("verification") or result.get("verification")
    if verification:
        out["verification"]=verification
    elif doc is not None:
        out["numerical_status"]="NOT_RUN"
    if trials:
        out["rounds"] = [dict({k:t.get(k) for k in ("asset","decision","scores","trial_plan","test_result","axis","elapsed_s","reason","selected_after","point","method")},
                              **({"verification":t["verification"]} if t.get("verification") else {}),
                              reopen=t.get("events",{}).get("reopen"),
                              remaining_ns=max(0,end-t["finished_ns"]) if t.get("finished_ns") else None)
                         for t in trials]
    if state in ("PASS","CONDITIONAL_PASS") and last["state"]=="CLOSED":
        native=describe(last)
        if native.get("iteration_source")=="session-v1" and native.get("termination")!="CONVERGED":
            return pending("BLOCKED_REDIAGNOSE","no verified Fluent convergence")
        if verification or (doc is not None and "numerical_verification" in doc):
            from .numerical_verification import archive_matches
            if not archive_matches(doc,base,rows,verification):
                return pending("BLOCKED_REDIAGNOSE","unverified numerical evidence for selected native result")
        if (last["exit_code"]==0 and last.get("finished_ns",end+1)<=end
                and native["reopen"]=="VERIFIED"
                and (not rows or (len(trials)==len(rows)+1 and
                     trials[-1]["asset"]==last["input_sha256"]))):
            return dict(out, complete=True, physical_pass=True, action=state)
        return pending("RECONCILE","matching independently reopened score")
    if state in ("PASS","CONDITIONAL_PASS"):
        return pending("RECONCILE","unverified passing receipt")
    if now>=end and (last["state"]=="TIMEOUT" or state or last["state"]=="FAILED"):
        return dict(out, complete=True, action="EXPIRED_UNMET")
    if last["state"]=="FAILED":
        return pending("RECOVER_NUMERICS","same model convergence and verified restart")
    return pending("BLOCKED_REDIAGNOSE",follow.get("reason") or follow.get("actions") or
                   "Recheck saved fields, sections, units and averaging. Need a source-backed untried axis, predicted response and falsifier.")


def retain_expired_evidence(event, previous, rows):
    """Expiry may re-enter without rescoring. Retain only the same managed run's observations."""
    if (not previous or not event.get("owner") or event.get("action")!="EXPIRED_UNMET"
            or any(not event.get(k) or previous.get(k)!=event[k]
                   for k in ("owner","operation","first_submit_ns","deadline_ns"))):
        return
    trials=previous.get("rounds") or []
    if trials and [t.get("asset") for t in trials]!=[r["input_sha256"] for r in rows]:
        return
    event["previous_reason"]=previous.get("reason")
    for key in ("rounds","verification","research_summary","next_review"):
        if previous.get(key) and not event.get(key):
            event[key]=previous[key]
    if event.get("verification"):
        event.pop("numerical_status",None)


def register_round(path, doc):
    """Project an authorized ordinary selection into the local queue, in source order."""
    from .case_flow import source
    from .campaign import ledger_rows
    from .revision_assets import immutable
    root = path.parent
    rnd = doc["round_evidence"]
    plan, = local.selected(root/doc["plan"])
    if "experiment_id" in plan or ledger_rows(path) or local.identity(plan)!=local.identity(doc):
        raise ValueError("use original register or comparison enrollment")
    source(root,doc,plan)
    selection = wf.read(root/rnd["selection"])
    cases = {}
    for item in selection["cases"]:
        here = local.identity(item)==local.identity(doc)
        name = path.name if here else item.get("task")
        if not name or Path(name).name!=name or (root/name).resolve()!=root/name or name in cases:
            raise ValueError("ambiguous ordered selection, use original fyp.json")
        task = doc if here else wf.read(root/name)
        evidence = task["round_evidence"]
        if (local.identity(task)!=local.identity(item) or task["paper"]!=doc["paper"]
                or any(evidence[k]!=rnd[k] for k in ("round_id","selection","paper_sha256"))
                or not here and ledger_rows(root/name)):
            raise ValueError("different selected task or prior submission")
        case = task["case_id"]
        cases[name] = dict(case_id=case,reference=dict(case_id=case,source=evidence["metrics_source"],
                                                       metrics_sha256=wf.digest(task["metrics"])))
    if not cases or next(iter(cases))!=path.name:
        raise ValueError("start with the first selected task")
    frozen = dict(paper=doc["paper"],round_id=rnd["round_id"],cases=cases)
    immutable(root/"fyp.json",json.dumps(frozen,indent=2,allow_nan=False).encode())


def dispatch(run, mode, path, execute, observations, *, owner=None):
    if owner is not None and mode!="compare":
        if mode!="new":
            raise ValueError("invalid managed FYP mode")
        from .fyp_managed import dispatch as managed_dispatch
        return managed_dispatch(owner,run)
    path = Path(path).resolve()
    root = path.parent
    manifest = root/"fyp.json"
    dbfile = root/".fyp.sqlite3"
    if owner is not None:
        from .clinic_approval import sha
        if (not execute or owner.task!=path or owner.cfg.get("comparison_fyp_sha256")!=sha(manifest)
                or owner.cfg["action"]!="RUN_AND_REVIEW"):
            raise ValueError("unbound comparison enrollment")
    if not execute:
        return run(mode,path,execute,observations)
    from .fyp_managed import protect
    protect(root)
    doc = wf.read(path)
    if (mode=="new" and "score_binding" in doc and "round_evidence" in doc
            and (not manifest.exists() or path.name not in wf.read(manifest)["cases"])):
        from .score_binding import prepare_task
        path=prepare_task(path)
        doc=wf.read(path)
    identity = local.identity(doc)
    if not manifest.exists() and not dbfile.exists():
        required=doc.get("fyp") or doc.get("level") in ("L1","L2") or any(x.startswith(("cand-","fyp")) for x in identity)
        if not required:
            return run(mode,path,execute,observations)
        if mode!="new" or not doc.get("round_evidence"):
            raise ValueError("missing frozen fyp.json")
        register_round(path,doc)
    frozen = wf.read(manifest)
    cases = frozen["cases"]
    if not cases or len({v["case_id"].casefold() for v in cases.values()})!=len(cases) or identity[:2]!=(frozen["paper"].casefold(),cases[path.name]["case_id"].casefold()):
        raise ValueError("frozen case mismatch")
    with closing(sqlite3.connect(dbfile,timeout=0)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS journal(pin,name,event)")
        db.execute("BEGIN IMMEDIATE")
        pin = wf.digest([list(cases), frozen])
        done = {}
        for old,name,event in db.execute("SELECT * FROM journal ORDER BY rowid"):
            if pin!=old:
                raise ValueError("frozen register changed")
            done[name]=json.loads(event)
            if owner is not None and name==path.name and "counter_reopen" in done[name]:
                proof=done[name]["counter_reopen"]
                if done[name]["owner"]!=owner.key or getattr(owner,"recorded_counter",proof)!=proof:
                    raise ValueError("changed comparison counter receipt")
                owner.recorded_counter=proof
        current=next((k for k in cases if not done.get(k,{}).get("complete")),None)
        def result_for(event):
            closed=all(done.get(k,{}).get("complete") for k in cases)
            return dict(case=event,workflow_complete=closed,
                        **({"state":event["action"]} if owner is not None else {}),
                        scientific_pass=closed and all(done[k]["physical_pass"] for k in cases),
                        remaining=[k for k in cases if not done.get(k,{}).get("complete")])
        if current!=path.name:
            # A crash can separate the committed comparison from its workflow
            # projection. Re-project that exact terminal only, without a new row.
            event=done.get(path.name,{})
            if (owner is not None and current is None and event.get("owner")==owner.key
                    and event.get("complete") is True and event.get("ledger")):
                from . import campaign, fyp_managed
                sealed=campaign.ledger_rows(path)
                if (sealed and event["ledger"]==wf.digest(sealed)
                        and event.get("operation")==sealed[-1]["operation_id"]
                        and event.get("terminal")==sealed[-1]["state"]
                        and event.get("first_submit_ns")==sealed[0]["first_submit_ns"]
                        and event.get("deadline_ns")==sealed[0]["deadline_ns"]):
                    expired=event["action"]=="EXPIRED_UNMET"
                    native=fyp_managed.observe(owner,sealed)
                    if not expired and (sealed[0].get("readback") or {}).get("iteration_evidence")=="UNKNOWN":
                        if (event.get("counter_reopen") or {}).get("state")!="MEASURED_ZERO":
                            raise ValueError("unverified counter on comparison replay")
                    if ((expired and not event["physical_pass"] and time.time_ns()>=event["deadline_ns"]
                            and native in (None,"EXPIRED_UNMET")) or
                            (native is None and event["action"] in ("PASS","CONDITIONAL_PASS")
                             and event["physical_pass"] is True)):
                        return result_for(event)
            raise ValueError(f"no resubmission or skip, current={current}")
        base,rows=None,[]
        def save(event):
            if owner is not None:
                event["owner"]=owner.key
                if event["complete"]:
                    event["ledger"]=wf.digest([base,*rows])
                if getattr(owner,"comparison_repair",None):
                    event["comparison_repair"]=owner.comparison_repair
                if getattr(owner,"recorded_counter",None):
                    event["counter_reopen"]=owner.recorded_counter
                if event["action"]=="EXPIRED_UNMET":
                    retain_expired_evidence(event,done.get(path.name),[base,*rows])
            done[path.name]=event
            db.execute("INSERT INTO journal VALUES(?,?,?)",(pin,path.name,json.dumps(event)))
            db.commit()
            from .fyp_board import publish
            if base:
                publish(root,path,[base,*rows],event)
            return result_for(event)
        case=cases[path.name]
        ref=case.get("reference")
        if not ref and case.get("reference_file"):
            evidence=root/case["reference_file"]
            if evidence.is_file() and wf.digest(wf.read(evidence))==case["reference_sha256"]:
                ref=wf.read(evidence)
        if not ref or ref.get("case_id")!=case["case_id"] or not ref.get("source") or not doc.get("metrics") or ref.get("metrics_sha256")!=wf.digest(doc["metrics"]):
            return save(dict(action="BLOCKED_REFERENCE",missing=case["case_id"],complete=False))
        try:
            if mode not in ("new","revise","compare"):
                raise ValueError("use new, compare or revise")
            plan,=local.selected(root/doc["plan"])
            if local.identity(plan)!=identity:
                raise ValueError("plan mismatch")
            from .version_comparison import HOME
            if mode=="compare":
                if (root.parent.name!=HOME or plan.get("experiment_id")!=root.name
                        or not doc.get("round_evidence") or observations is not None
                        or local.identity(dict(case,paper=frozen["paper"],
                            operation_id=case.get("operation_id",identity[2])))!=identity):
                    raise ValueError("unbound comparison experiment")
            elif "experiment_id" in plan or root.parent.name.casefold()==HOME:
                raise ValueError("independent version trials require compare")
            def ledger():
                return history(root,plan) if (root/".paper2simu-local/cases.sqlite3").exists() else (None,[])
            base,rows=ledger()
            if mode=="compare":
                from .case_flow import run as comparison
                if owner is None and run is not comparison:
                    raise ValueError("use the original comparison entry")
                if owner is not None:
                    from .managed_workflow import run as managed
                    if run is not managed:
                        raise ValueError("use the original managed comparison entry")
                if base:
                    if (base.get("plan_sha256")!=local.fr.content_digest(plan)
                            or any(r.get("workflow_owner")!=(owner.key if owner else None) for r in [base,*rows])):
                        raise ValueError("changed comparison plan or owner")
                    replay=comparison(mode,path,False,None)
                    if replay["state"]!="REPLAY":
                        raise ValueError("missing comparison registration")
                    previous=done.get(path.name,{})
                    if owner is not None and previous.get("owner")==owner.key:
                        owner.prior_next_review=previous.get("next_review")
                    check=decide(base,rows,{},time.time_ns())
                    if check["action"] in ("OBSERVE_ORIGINAL","RECONCILE"):
                        return save(check)
                if owner is not None:
                    result=run(owner)
                    verdict=dict(verdict=result["state"],improvement=result.get("correction"),verification=result.get("verification"),
                                 report=str(owner.folder/"report.md"))
                elif base:
                    report,folder=wf.run(path,False)
                    result=dict(replay,verdict=report["verdict"],verification=report.get("verification"),report=str(folder/"report.md"))
                    result["improvement"]=wf.continue_authorized(path,report,time.time_ns()<base["deadline_ns"])
                    verdict=result
                else:
                    result=comparison(mode,path,True,None)
                    verdict=result
                base,rows=ledger()
                if base and owner is not None:
                    from .fyp_managed import observe
                    status=observe(owner,[base,*rows])
                    if status and not (status=="EXPIRED_UNMET" and result["state"]==status):
                        verdict=dict(verdict=status)
                    # The previous release could hold before the last Job
                    # reached the scientific journal. Rebuild only on a first
                    # reconnect after expiry, never by restarting correction.
                    last=rows[-1] if rows else base
                    if (verdict.get("verdict")=="EXPIRED"
                            and len(done.get(path.name,{}).get("rounds") or [])!=len(rows)+1
                            and last.get("returned",{}).get("iteration_source")=="session-v1"
                            and describe(last)["termination"]=="LIMIT_UNCONFIRMED"):
                        from .next_review import sealed_history
                        _,sealed,trials,_,_=sealed_history(path)
                        if sealed!=[base,*rows] or trials[-1].get("reason")!="LIMIT_UNCONFIRMED":
                            raise ValueError("changed iteration limit history")
                        verdict["improvement"]=dict(state="EXPIRED",history=trials,
                                                    verification=trials[-1].get("verification"))
                if not base:
                    return dict(save(dict(action="HOLD_PREPARATION",complete=False,
                                          missing=result.get("reason") or result["state"])),native=result)
                return dict(save(decide(base,rows,verdict,time.time_ns(),doc=doc)),native=result)
            if base:
                if base.get("plan_sha256")!=local.fr.content_digest(plan):
                    raise ValueError("changed original plan")
                check=decide(base,rows,{},time.time_ns())
                if check["action"] in ("OBSERVE_ORIGINAL","RECONCILE") or (
                        check["action"]=="EXPIRED_UNMET" and base["state"]!="CLOSED"):
                    return save(check)
                if mode=="new":
                    from .improve_case import run as improve
                    result=improve(path, time.time_ns()<base["deadline_ns"])
                    base,rows=ledger()
                    return dict(save(decide(base,rows,{"improvement":result},time.time_ns(),doc=doc)),native=result)
            elif mode!="new":
                raise ValueError("missing baseline")
            result=run(mode,path,execute,observations)
            base,rows=ledger()
            if not base:
                raise ValueError("missing receipt")
            event=decide(base,rows,result if mode=="new" else {"improvement":result},time.time_ns(),doc=doc)
            return dict(save(event),native=result)
        except Exception as exc:
            save(dict(action="BLOCKED_REVIEW",missing=str(exc),complete=False))
            raise
