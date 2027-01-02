"""Diagnosis-driven input corrections. Only case_revision may release a solve."""
from pathlib import Path
import time
import os

from . import managed_job
from . import failed_diagnosis, local_cases as local, revision_assets, round_events
from . import science_workflow as wf
from .science_review import number

require = failed_diagnosis.require


def numerical_retry(row,trial,note,cap):
    """A positively observed cap can justify more steps, never an inferred convergence."""
    events = trial["events"]
    return (events["termination"]=="LIMIT_UNCONFIRMED"
            and events["actual_iterations"]==cap==row["returned"]["iteration_limit"]
            and events["reopen_iterations"]=="MEASURED_ZERO"
            and events["save"]==events["reopen"]=="VERIFIED"
            and row["state"]=="CLOSED" and row["exit_code"]==0
            and not trial.get("diagnosis") and not note["unresolved"]
            and all(trial["point"][k]==v for k,v in note["locked"].items()))


def excluded_retry(row, trial, previous, note, cap):
    """An unmeasured reopen cannot supply any fitted output. Use a verified prior cap only."""
    events=trial["events"]
    return (events["termination"]=="LIMIT_UNCONFIRMED"
            and events["actual_iterations"]==cap==row["returned"]["iteration_limit"]
            and events["save"]==events["reopen"]=="VERIFIED"
            and events["reopen_iterations"]=="UNKNOWN"
            and row["state"]=="CLOSED" and row["exit_code"]==0
            and "residuals" not in trial and not note["unresolved"]
            and previous["point"]==trial["point"] and previous["iteration_cap"]*2==cap
            and len(trial.get("diagnosis",[]))==1 and trial["diagnosis"][0]["domain"]=="metric"
            and trial["diagnosis"][0].get("read_only") is True)


def terminal_checkpoint(directory, row):
    """Called by the original writer after the Job drains, before FAILED is committed."""
    if row["solver"] == "fluent":
        names = ("result.cas.h5", "result.dat.h5")
    else:
        native = Path(row["ready"]["folder"])
        require(native.parent == directory and native.resolve(strict=True) == native,
                "unexpected Java worker folder")
        directory = native
        names = ("solved-before-results.mph",)
    hashes = {}
    for name in names:
        path = directory / name
        require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_size > 0,
                "invalid terminal checkpoint")
        hashes[name] = local.fr._hash(path)
    if row["solver"] == "fluent":
        require(wf.read(directory/"saved.json") == hashes, "failed save pair inconsistent")
    return hashes


def failed_binding(root, base):
    """Keep the failed parent immutable. No inference from a file alone."""
    if base["solver"] == "fluent":
        _, pair = failed_diagnosis.check_parent(root,base,returning_owner=True)
        require(base.get("failed_checkpoint") == pair, "missing or changed terminal checkpoint")
        return wf.digest([base,pair])
    from .windows_job import process_identity
    folder = Path(base["folder"])
    native = Path(base["ready"]["folder"])
    require(base["solver"] == "comsol" and base["state"] == "FAILED"
            and base["submissions"] == 1 and base["active_at_close"] == 0
            and type(base["exit_code"]) is int and base["finished_ns"] >= base["returned"]["at_ns"]
            >= base["first_submit_ns"] > 0 and folder.resolve(strict=True) == folder
            and folder.parent == root/".paper2simu-local" and folder.name.startswith("run-")
            and native.resolve(strict=True) == native and native.parent == folder,
            "unknown failed Java Job")
    for pid, birth in (("job_root_pid","job_created"),("supervisor_pid","supervisor_birth")):
        require(number(base[birth]) > 0 and (process_identity(base[pid]) != base[birth]
                or (pid=="supervisor_pid" and base[pid]==os.getpid())), "parent still active")
    for name in ("ready","returned"):
        require(wf.read(folder/(name+".json")) == base[name], "changed Java receipt")
    require(wf.read(folder/"release.json") == dict(operation_id=base["operation_id"],
            deadline_ns=base["deadline_ns"]) and
            local.fr._hash(folder/"NativeRecipe.java") == base["input_sha256"], "changed Java parent")
    solved = native/"solved-before-results.mph"
    require(solved.resolve(strict=True) == solved and solved.stat().st_size > 0,
            "no pre-extraction MPH checkpoint")
    require(base.get("failed_checkpoint") == terminal_checkpoint(folder, base),
            "missing or changed terminal checkpoint")
    return wf.digest(base)


def candidates(root, doc, plan, base, generated=None, *, scheme=False):
    key = "case" if base["solver"] == "fluent" else "recipe"
    result = {}
    items = [generated] if generated else doc["improvement"].get("corrections", [])
    for i, item in enumerate(items):
        path = root / item[key]
        stamp = item["sha256"]
        extra = set()
        if generated and not scheme and doc.get("study") and "construction" in doc and key=="case":
            cap = item["iterations"]
            require(type(cap) is int and cap>=plan["iterations"], "invalid study iteration cap")
            extra.add("iterations")
        require(path.resolve(strict=True) == path and path.is_relative_to(root)
                and path.is_file() and path.name.endswith(".cas.h5" if key=="case" else ".java")
                and path.stat().st_size and local.fr._hash(path) == stamp
                and stamp not in result and stamp != base["input_sha256"]
                and stamp not in plan.get("historical_case_hashes", [])
                and item["origin"] == "NEW_FROM_PAPER" and item["parent_sha256"] == base["input_sha256"]
                and item["domain"] in ("metric","numerics","geometry","flow","thermal","material")
                and isinstance(item["source"],str) and item["source"].strip()
                and set(item) == {key,"sha256","origin","parent_sha256","domain","source"} | extra,
                "invalid, duplicate or changed corrective asset")
        child = dict(plan, **{key:item[key]}, case_sha256=stamp)
        if extra:
            child["iterations"] = cap
        if key == "case" and not child.get("version"):
            child["version"] = wf.read(Path(base["folder"])/"plan.json")["version"]
        result[stamp] = (i, item, child)
    return result


def verify_release(root, base, task, child, stamp, guard, history):
    """Reconcile inside the same writer transaction as the ordinary revision."""
    source, expected, binding, prior, *auto = guard
    doc = wf.read(source)
    require(source.parent == root and wf.digest(doc) == expected
            and doc["revision"]["authorized"] is True
            and not doc["revision"].get("input_sha256")
            and base["science_snapshot_sha256"] and base.get("stop_requested_ns") is None
            and [r["input_sha256"] for r in history] == prior
            and all(r.get("active_at_close")==0 and r["submissions"]==1 and
                    r["state"] in ("CLOSED","FAILED") for r in history),
            "changed recovery scope or stale attempt sequence")
    (plan,) = local.selected(root/doc["plan"])
    generated = None
    if len(auto)==2:
        from .fluent_scheme import check
        contract,record=auto
        generated=check(root,doc,plan,base,history,contract,record)
    elif len(auto)==3:
        from .prepared_review import receipt
        folder,contract,review=auto
        pin=wf.read(folder/"submitted.json")
        require(wf.digest(pin)==base["science_snapshot_sha256"] and
                contract==wf.digest([pin,base["first_submit_ns"],base["deadline_ns"],binding,
                                     doc["improvement"],doc["revision"]]) and
                receipt(folder,contract,prior,stamp)==review and stamp not in review["vetoes"],
                "unverified prepared selection")
    elif auto:
        from .adaptive_repair import materialize
        folder, report, point, contract, note = auto
        generated = materialize(root,folder,doc,report,plan,base,point,contract,note,False)
        require(wf.read(folder/("decision-"+wf.digest(note)+".json"))==note,
                "changed repair evidence")
        from .implementation_controls import ordinary
        if plan["solver"]=="comsol" and ordinary(doc) and note.get("method")=="RESOLUTION_CHECK":
            from .prepared_review import receipt
            require(note.get("numerical_review") and generated["sha256"]==stamp
                    and receipt(folder,contract,prior,stamp)==note["numerical_review"],
                    "changed numerical control review")
    require(local.fr.content_digest(plan) == base["plan_sha256"] and
            candidates(root,doc,plan,base,generated,scheme=len(auto)==2)[stamp][2] == child, "changed recovery input")
    if base["state"] == "FAILED":
        require(failed_binding(root,base)==binding, "failed checkpoint changed")
    else:
        require(base["state"]=="CLOSED" and base["exit_code"]==0 and
                not round_events.checkpoint_changed(base), "closed checkpoint changed")
    child_doc = wf.read(task)
    request = child_doc["revision"]
    require(child_doc == dict(doc, plan=child_doc["plan"], revision=request)
            and wf.read(root/child_doc["plan"]) == child
            and request.get("authorized") is True, "changed corrective task")
    require(request["stop_receipt"] == doc["revision"]["stop_receipt"]
            and request["parent_sha256"] == base["input_sha256"], "changed recovery request")
    if len(auto)==2:
        return record


def run(path, report, folder, doc, out, finish, execute):
    from . import improve_case as loop, case_revision
    root = path.parent
    plan_path = (root/doc["plan"]).resolve(strict=True)
    (plan,) = local.selected(plan_path)
    base, rows = loop.history(root,plan)
    first, end = base["first_submit_ns"],base["deadline_ns"]
    cfg = doc["improvement"]
    req = doc.get("revision",{})
    from .trial_policy import enabled
    limit = cfg.get("max_revisions", "until_deadline" if enabled(doc) else None)
    reserve = number(cfg.get("reserve_s",0))
    parent = base["input_sha256"]
    from .review_handoff import prepared_cap
    initial_limit=prepared_cap(doc,report,base)
    out.update(first_submit_ns=first, deadline_ns=end, actions=report["queue"])
    if (plan_path.parent != root or base["submissions"] != 1 or base["active_at_close"] != 0
            or not 0 < first <= time.time_ns() or end-first != local.FOUR_HOURS_NS
            or base.get("stop_requested_ns") is not None or doc.get("environment_block")
            or doc.get("calibration_plan") or reserve < 0 or wf.undefined_metrics(doc["metrics"])
            or (limit != "until_deadline" and (type(limit) is not int or limit<0))
            or base.get("science_snapshot_sha256") != wf.digest(report["binding"])
            or wf.read(folder/"submitted.json") != report["binding"]
            or base["plan_sha256"] != local.fr.content_digest(plan)
            or parent != report["binding"]["asset_sha256"]):
        return finish("BASELINE_MISMATCH")
    if execute and (req.get("authorized") is not True or not str(req.get("reason") or "").strip()
                    or req.get("parent_sha256",parent)!=parent or req.get("input_sha256")):
        return finish("NO_REVISION_AUTHORITY")
    binding = failed_binding(root,base) if base["state"]=="FAILED" else None
    from . import physics_agent
    physics = physics_agent.active(root,cfg)
    schemes=bool(enabled(doc) and cfg.get("response_schemes") and base["solver"]=="fluent")
    from . import fluent_contrast
    contrasts=(fluent_contrast.applicable(doc,plan) and not base.get("workflow_owner")
               and not base.get("s09_profile") and base["state"]=="CLOSED"
               and (cfg.get("corrections") or cfg.get("prepared") or not report["binding"].get("repair_source")))
    auto = not (cfg.get("corrections") or schemes or contrasts)
    discover = physics and auto and cfg.get("pivot_strategy")=="physics-discovery-v1"
    study = bool(doc.get("study") and "construction" in doc and plan["solver"]=="fluent")
    learning = bool("construction" in doc and plan["solver"]=="fluent"
                    and enabled(doc) and cfg.get("parameter_learning")=="study-v3"
                    and cfg.get("research_agent",True) is True)
    cap = plan.get("iterations")
    pool = candidates(root,doc,plan,base)
    seeds = set(pool)
    seeded = bool(schemes or contrasts or (seeds and enabled(doc) and not auto))
    point = {k:v["value"] for k,v in report["binding"].get("adjustable",{}).items()} if auto or seeded else {}
    generated_plans = {}
    study_plans = {}
    vetoes = {}
    from . import implementation_controls as impl
    ordinary=plan["solver"]=="comsol" and impl.ordinary(doc)
    controls = auto and plan["solver"]=="comsol" and impl.offered(doc)
    if controls:
        point.update(impl.initial(doc))
    contract = wf.digest([report["binding"],first,end,binding,cfg,req])
    if schemes or contrasts:
        for i,previous in enumerate(rows):
            if "scheme_trial" in previous:
                record=previous["scheme_trial"]
                if "contrast" in record:
                    fluent_contrast.check(root,doc,plan,base,rows[:i],contract,record,replay=True)
                item=record["change"]["item"]
                require(previous["input_sha256"]==item["sha256"] and item["sha256"] not in pool,
                        "different recorded scheme")
                pool.update(candidates(root,doc,plan,base,item,scheme=True))
                seeds.add(item["sha256"])
    lock = folder/"correction-contract.json"
    if lock.exists() and wf.read(lock)["contract"] != contract:
        return finish("REVISION_MISMATCH")
    from .continuation import authorized
    previous_cap=limit
    resumed=authorized(folder,doc,base,rows,contract,limit)
    if resumed:
        limit="until_deadline"
        out["continuation"]=wf.digest(wf.read(folder/"continue-original.json"))
    science = dict(doc,diagnostic_readbacks={**doc.get("diagnostic_readbacks",{}),
                   **report["binding"].get("diagnostic_readbacks",{})})
    estimate = base["finished_ns"]-first
    reread = False
    seen = []
    row = base
    while True:
        stamp = row["input_sha256"]
        if row is not base:
            if (stamp not in pool or stamp in seen or row["revision_of"]!=parent
                    or row.get("correction_contract") != contract
                    or local.identity(row)!=local.identity(plan) or row["first_submit_ns"]!=first
                    or row["deadline_ns"]!=end or row["metrics"]!=doc["metrics"]
                    or row["plan_sha256"] != local.fr.content_digest(pool[stamp][2])):
                return finish("REVISION_MISMATCH")
            seen.append(stamp)
        if (row["state"] not in ("FAILED","CLOSED") or row.get("active_at_close")!=0
                or row["submissions"]!=1 or row.get("stop_requested_ns") is not None
                or row.get("finished_ns",end+1)>end or type(row.get("exit_code")) is not int):
            return finish("REVISION_ACTIVE_OR_UNCERTAIN")
        if round_events.checkpoint_changed(row):
            out["best"] = None
            return finish("CHECKPOINT_CHANGED")
        trial, error = loop.assess(science,row,point)
        if enabled(doc) and not error and trial["events"].get("reopen") != "VERIFIED":
            trial.pop("residuals",None)
            trial.pop("objective",None)
            error="REOPEN_NOT_VERIFIED"
        trial["elapsed_s"]=max(0,row["finished_ns"]-row.get("started_ns",first))/1e9
        trial["method"] = "baseline" if row is base else pool[stamp][1]["domain"]
        if physics or seeded or cfg.get("evidence_pivot") is True or controls:
            trial["finished_ns"]=row["finished_ns"]
        if seeded and stamp in seeds:
            trial["trial_plan"] = dict(cfg.get("trial_costs",{}).get(stamp,{}),
                                       evidence=pool[stamp][1]["source"])
            from .prepared_review import receipt
            try:
                if "scheme_trial" in row:
                    review=row["scheme_trial"]["review"]
                    chosen=wf.digest(row["scheme_trial"]["contrast"]) if "contrast" in row["scheme_trial"] else stamp
                    require(review["proposal"]["asset"]==chosen and review["review"]["decision"]=="ACCEPT",
                            "unbound recorded scheme review")
                else:
                    review=receipt(folder,contract,seen[:-1],stamp)
                    if initial_limit:
                        require(review,"missing prepared limit review")
            except (KeyError,ValueError,TypeError,OSError) as exc:
                return finish("REVISION_MISMATCH",reason=str(exc))
            if review:
                trial["trial_plan"]["research"]=review
                vetoes.update(review["vetoes"])
                out["prepared_review"]=review
        if stamp in generated_plans:
            trial["trial_plan"] = generated_plans[stamp]
            trial["axis"] = generated_plans[stamp]["field"]
        elif stamp in study_plans:
            trial["trial_plan"]=study_plans[stamp]
        elif controls and row is not base and (out.get("trial_basis") or {}).get("implementation"):
            trial["trial_plan"]=out["trial_basis"]
            trial["axis"]=trial["trial_plan"]["implementation"]["key"]
        trial["decision"] = "INVALID" if error else "REVERT"
        from .numerical_verification import record as verify_trial, supported, permitted
        verify_trial(science,report,row,trial,out)
        needs_verification=not supported(trial)
        verification_plan=doc.get("numerical_verification") or {}
        if trial.get("verification") or learning:
            trial["finished_ns"]=row["finished_ns"]
        out["history"].append(trial)
        if error:
            trial["reason"] = error
        if auto or (learning and point and report["binding"].get("repair_source")):
            from . import adaptive_repair
            note = adaptive_repair.inspect_result(root,doc,report,trial)
            if study:
                trial["iteration_cap"] = cap
            if reread:
                from .research_agent import reread as revisit
                if not revisit(root,doc,report,note):
                    return finish("REVISION_MISMATCH", reason="source verification lost")
            if note["unresolved"] or any(point[k]!=v for k,v in note["locked"].items()):
                trial.pop("residuals",None)
                trial.pop("objective",None)
                if not error:
                    trial["decision"] = "SUPERSEDED"
                    trial["reason"] = "SOURCE_REVIEW" if note["unresolved"] else "SOURCE_MISMATCH"
        if "residuals" in trial and loop.search.retain(out["best"],trial):
            trial["decision"] = "KEEP"
            out["best"] = trial
        if (stamp in generated_plans
                and "response_test" in generated_plans[stamp]):
            from .response_evidence import evaluate
            trial["test_result"]=evaluate(trial["trial_plan"]["response_test"],trial.get("residuals"))
            test=trial["trial_plan"]["response_test"]
            if "expected_value" in test and "residuals" in trial:
                actual=float(trial["scores"][test["target"]]["actual"])
                expected=test["expected_value"]
                trial["test_result"].update(actual=actual,expected=expected,
                    prediction_error=None if expected is None else actual-expected,
                    scope="score response only; mechanism unverified")
        trial["selected_after"] = out["best"]["asset"] if out["best"] else None
        estimate = max(estimate,row["finished_ns"]-row.get("started_ns",first))
        replay = len(seen)<len(rows)
        learn=learning and (not replay or "study_decision" in rows[len(seen)])
        if replay and not auto and (not seeded or rows[len(seen)]["input_sha256"] in seeds):
            point = {}
            row = rows[len(seen)]
            continue
        if not replay and not needs_verification and out["best"] and all(v["status"]=="PASS" for v in out["best"]["scores"].values()):
            return finish("CONDITIONAL_PASS")
        left = managed_job.remaining(end)
        out["remaining_s"] = max(left,0)/1e9
        if not replay and left<=0:
            return finish("EXPIRED")
        if limit!="until_deadline" and len(seen)>=limit:
            return finish("BUDGET_EXHAUSTED")
        budget = estimate+int(reserve*10**9)
        out["comparable_trial_s"]=estimate/1e9
        if (not replay and left<=budget and (auto or not enabled(doc))
                and not (controls and trial.get("verification"))):
            return finish("INSUFFICIENT_TIME")
        issues = [v["domain"] for v in trial.get("diagnosis",[])]
        if needs_verification:
            issues.insert(0,"numerics")
            retry=(auto and study and learn and verification_plan.get("veto") is False
                   and numerical_retry(row,trial,note,cap))
            if auto and not controls and not retry:
                return finish("DIAGNOSE",reason=trial["verification"]["next_action"])
        if trial["events"]["termination"]=="LIMIT_UNCONFIRMED":
            issues.insert(0,"numerics")
        if error=="EXTRACTION_REVIEW" or (trial["events"].get("checkpoint_diagnostic") or {}).get("invalid"):
            issues.insert(0,"metric")
        guard = (path,wf.digest(doc),binding,list(seen))
        input_pins={}
        reviewing=seeded and cfg.get("research_agent") is True and out["history"][0].get("reason")!="LIMIT_UNCONFIRMED"
        available={h:entry for h,entry in pool.items() if h not in seen and h not in vetoes
                   and permitted(verification_plan,h,entry[1],trial.get("verification"),history=out["history"],
                                 prepared_metrics=doc["metrics"] if initial_limit or reviewing else (),
                                 input_pins=input_pins)}
        def supplement():
            from .fluent_scheme import propose
            require(report["binding"].get("trial_policy_sha256")==wf.digest(cfg)
                    and report["binding"].get("verification_sha256")==wf.digest(verification_plan),
                    "changed scheme verification scope")
            frozen=report["binding"].get("repair_source")
            source=(root/doc["paper_file"],frozen["paper_sha256"]) if frozen else None
            return propose(root,doc,plan,base,rows,contract,folder,out,vetoes,budget,execute,source,
                           prepared=available)

        extra=selection=None
        if seeded:
            from .next_review import prepared_choices
            from . import prepared_review
            old=prepared_review.receipt(folder,contract,seen)
            if old:
                out["prepared_review"]=old
                vetoes.update(old["vetoes"])
                available={h:v for h,v in available.items() if h not in vetoes}
                if replay and old["review"]["decision"]!="VETO":
                    return finish("REVISION_MISMATCH",reason="Generated trial conflicts with a prepared receipt")
                if (old["review"]["decision"]=="HOLD" and not (
                        ordinary and not seen and execute and prepared_review.pending(folder,old))) or (
                        ordinary and old["review"]["decision"]=="VETO" and not available and not replay):
                    require(old["review"].get("reason"),"invalid case hold receipt")
                    return finish("HOLD_AGENT_REVIEW",reason=old["review"]["reason"])
        if seeded and not replay:
            if schemes and not contrasts:
                used={r["scheme_trial"]["change"]["field"] for r in rows if "scheme_trial" in r}
                ready=any(k not in used and (root/v["case"]).is_file()
                          for k,v in cfg["response_schemes"].items())
                if ready and not error and trial.get("verification",{}).get("observations"):
                    extra=supplement()
                    if isinstance(extra,str):
                        return finish(extra)
            if available and not extra:
                if ordinary:
                    available=impl.prepared_changes(root,plan,base,available)
                    if not available:
                        return finish("DIAGNOSE",reason="No single numerical change bound to the parent recipe")
                choices=prepared_choices(cfg,available,seen,out["history"],issues,left,budget,int(reserve*10**9))
                if not choices:
                    return finish("INSUFFICIENT_TIME",reason="No remaining verified candidate fits the original clock")
                _,_,cost,_,target=choices[0]
                if execute and (ordinary or (cfg.get("research_agent") is True and trial.get("verification"))):
                    if (report["binding"].get("trial_policy_sha256")!=wf.digest(cfg)
                            or (not ordinary and report["binding"].get("verification_sha256")!=wf.digest(verification_plan))):
                        return finish("REVISION_MISMATCH")
                    try:
                        frozen=report["binding"].get("repair_source")
                        source=(root/doc["paper_file"],frozen["paper_sha256"]) if frozen else None
                        kwargs={}
                        if ordinary:
                            kwargs["native"]=impl.measurements(science,row,trial)
                        review=prepared_review.select(folder,doc,contract,base,out["history"],choices,
                                                      available,vetoes,source,**kwargs)
                    except (KeyError,ValueError,TypeError,RuntimeError,OSError) as exc:
                        if managed_job.remaining(end)<=0:
                            return finish("EXPIRED")
                        return finish("HOLD_AGENT_REVIEW",reason=str(exc))
                    out["prepared_review"]=review
                    decision=review["review"]["decision"]
                    if decision=="HOLD":
                        return finish("HOLD_AGENT_REVIEW",reason=review["review"]["reason"])
                    if decision=="VETO":
                        # Only these exact assets were rejected. No physical fit while
                        # verification is outstanding, and no bypass of a case HOLD.
                        available={}
                        if not contrasts and (ordinary or needs_verification or not report["binding"].get("repair_source")):
                            return finish("HOLD_AGENT_REVIEW",reason=review["review"]["reason"])
                    else:
                        target,cost=review["proposal"]["asset"],review["cost_ns"]
                        guard+=(folder,contract,review)
                if available:
                    selection=target,cost
            if (contrasts and not available and not error and not extra
                    and (needs_verification or cfg.get("prepared") or not report["binding"].get("repair_source"))):
                if not execute:
                    return finish("RESEARCH_PENDING",reason="Review a response-driven numerical contrast")
                if not req.get("stop_receipt") or not managed_job.stop_path(root,req["stop_receipt"]).is_file():
                    return finish("STOP_RECEIPT_UNAVAILABLE")
                if wf.read(path)!=doc:
                    return finish("INPUT_CHANGED")
                frozen=report["binding"].get("repair_source")
                source=(root/doc["paper_file"],frozen["paper_sha256"]) if frozen else None
                extra=fluent_contrast.propose(root,doc,plan,base,rows,contract,out,vetoes,budget,source)
                if isinstance(extra,str):
                    verdict=(out.get("prepared_review") or {}).get("review",{})
                    reason=verdict.get("reason") if verdict.get("decision") in ("VETO","HOLD") else None
                    return finish(extra,reason=reason or trial["verification"]["next_action"])
                out["research_summary"]=dict(reviewed=True,experiment=extra["experiment"],
                                             asset=extra["change"]["item"]["sha256"])
        extending = seeded and (replay or not available) and not needs_verification and not extra
        if replay and seeded and not extending:
            return finish("REVISION_MISMATCH",reason="Unable to reconstruct research extension")
        resume_study=extending and learn and bool(report["binding"].get("adjustable"))
        if extending:
            if report["binding"].get("trial_policy_sha256") != wf.digest(cfg):
                return finish("REVISION_MISMATCH", reason="Changed seed policy")
            if physics or cfg.get("evidence_pivot") is True or resume_study:
                from .science_review import checked_scores
                scores,findings=checked_scores(science,row,trial["events"])
                if error or findings or scores!=trial["scores"] or trial["events"].get("reopen")!="VERIFIED":
                    return finish("DIAGNOSE",reason="Verify seed scores and reopened fields")
            if not report["binding"].get("repair_source") or cfg.get("research_agent") is False:
                return finish("EXHAUSTED", reason="No frozen paper source or research disabled")
            if not replay and not execute:
                return finish("RESEARCH_PENDING", reason="Prepared trials measured. Re-diagnosis required.")
            if not replay and (wf.read(path)!=doc or not req.get("stop_receipt")
                    or not managed_job.stop_path(root,req["stop_receipt"]).is_file()):
                return finish("INPUT_CHANGED" if wf.read(path)!=doc else "STOP_RECEIPT_UNAVAILABLE")
        if resume_study:
            from . import adaptive_repair
            # Prepared assets have no certified coordinates in the study. Use their
            # responses for diagnosis only. Never reconstruct a different incumbent.
            if not out["best"] or not out["best"]["point"] or not supported(out["history"][0]):
                return finish("DIAGNOSE",reason="Bind the retained build and verified study coordinates")
            note=adaptive_repair.inspect_result(root,doc,report,trial)
            if not point and (note["locked"] or note["unresolved"]):
                return finish("DIAGNOSE",reason="Verify paper constants against the unmapped prepared asset")
            if not replay and left<=budget:
                return finish("INSUFFICIENT_TIME")
        elif extending:
            from . import seed_research, adaptive_repair
            try:
                if physics and cfg.get("pivot_strategy")=="physics-discovery-v1":
                    from . import discovery
                    if not replay and managed_job.remaining(end)<=budget:
                        return finish("INSUFFICIENT_TIME")
                    note=adaptive_repair.inspect_result(root,doc,report,trial)
                    if note["unresolved"]:
                        return finish("DIAGNOSE",reason="Unresolved source evidence")
                    note=discovery.propose(root,folder,doc,report,out,contract,base,replay,budget,plan,row,note)
                else:
                    note = seed_research.propose(root,folder,doc,report,out,contract,base,replay,budget,plan,observed_row=row)
            except (OSError,RuntimeError,ValueError,KeyError,TypeError) as exc:
                if not replay and managed_job.remaining(end)<=0:
                    return finish("EXPIRED")
                return finish("REVISION_MISMATCH" if replay else "CORRECTION_REVIEW",
                              reason="Seed research: "+str(exc)[:240])
            point = note["point"]
            if not replay and managed_job.remaining(end)<=0:
                return finish("EXPIRED")
            if point is None:
                research=out["research_summary"]
                return finish("REVISION_MISMATCH" if replay else "NO_BOUND_TRIAL",
                              reason=research.get("blocker") or "; ".join(research["rejected"]) or research["diagnosis"])
            if not replay:
                if managed_job.remaining(end)<=budget:
                    return finish("INSUFFICIENT_TIME",reason="No documented shorter build and solve for this trial")
                managed_job.check_open()
                if wf.read(path)!=doc:
                    return finish("INPUT_CHANGED")
            try:
                item=adaptive_repair.materialize(root,folder,doc,report,plan,base,point,contract,note,not replay)
                if item["sha256"] in pool or item["sha256"]==parent:
                    return finish("REVISION_MISMATCH" if replay else "NO_BOUND_TRIAL",
                                  reason="Generated input duplicates a measured asset")
                pool.update(candidates(root,doc,plan,base,item))
            except (KeyError,ValueError,TypeError,OSError,RuntimeError) as exc:
                return finish("REVISION_MISMATCH" if replay else "BUILD_REQUIRED",reason=str(exc))
            target=item["sha256"]
            generated_plans[target]=note["trial_plan"]
            if replay:
                row=rows[len(seen)]
                if row["input_sha256"]!=target:
                    return finish("REVISION_MISMATCH")
                continue
            guard += (folder,report,point,contract,note)
        if auto or resume_study:
            ranked=[]
            policy = (folder,end,replay) if (
                (resumed and len(seen)>=previous_cap) or cfg.get("policy")=="adaptive-22"
                or (learn and "policy" not in cfg)) else None
            # A recorded iteration-only retry stays immutable on replay.
            redirect = None
            if (study and policy and trial["point"] and cfg.get("parameter_learning")=="study-v3"
                    and not (replay and (rows[len(seen)].get("returned") or {}).get("iteration_limit")==2*cap)):
                from .stagnation import redirect as stalled
                if numerical_retry(row,trial,note,cap):
                    redirect=stalled(row,out["history"],plan["iterations"])
                elif len(seen)>=2 and "iteration_cap" in out["history"][-2] and excluded_retry(row,trial,out["history"][-2],note,cap):
                    previous=out["history"][-2]
                    prior=rows[len(seen)-2]
                    if numerical_retry(prior,previous,note,previous["iteration_cap"]):
                        redirect=stalled(prior,out["history"][:-1],plan["iterations"])
                        if redirect:
                            redirect["discarded_unknown_reopen"]=stamp
                if redirect:
                    note["numerical_redirect"]=redirect
            selected_control=False
            exhausted_control=False
            if controls:
                impl.enrich(root,doc,note)
                physical_trial = stamp in generated_plans
                point,method=impl.choose(doc,out,note,physical_trial=physical_trial,
                    remaining_ns=end-row["finished_ns"],default_ns=budget,reserve_ns=int(reserve*10**9))
                if method=="INSUFFICIENT_TIME":
                    return finish(method,reason="No applicable reviewed control fits the original clock")
                if ordinary and point and method=="RESOLUTION_CHECK":
                    if report["binding"].get("trial_policy_sha256")!=wf.digest(cfg):
                        return finish("REVISION_MISMATCH",reason="Changed control policy")
                    if not (execute or replay):
                        return finish("RESEARCH_PENDING",reason="Review the reopened response and exact numerical change")
                    try:
                        decision=impl.review_control(root,folder,science,plan,base,row,out,note,point,
                                                     contract,replay,budget)
                    except (OSError,RuntimeError,ValueError,KeyError,TypeError,OverflowError) as exc:
                        if not replay and managed_job.remaining(end)<=0:
                            return finish("EXPIRED")
                        return finish("REVISION_MISMATCH" if replay else "HOLD_AGENT_REVIEW",reason=str(exc)[:240])
                    # Old executed controls replay only via their exact immutable decision below.
                    if decision:
                        note["numerical_review"]=decision
                        review=decision["review"]
                        proposal=decision["proposal"]
                        out["research_summary"]=dict(proposal,review=review,reviewed=review["decision"]=="ACCEPT")
                        if review["decision"]!="ACCEPT":
                            return finish("HOLD_AGENT_REVIEW",reason=review["reason"])
                        note["numerical_experiment"]=proposal
                    elif not replay or cfg.get("diagnostic_proposals"):
                        return finish("REVISION_MISMATCH",reason="Missing numerical control review")
                if (discover and point and trial.get("verification") and (execute or replay)):
                    try:
                        point,method=impl.investigate(folder,doc,out,note,base,contract,replay,budget,int(reserve*10**9))
                    except (OSError,RuntimeError,ValueError,KeyError,TypeError,OverflowError) as exc:
                        return finish("REVISION_MISMATCH" if replay else "DIAGNOSE",reason=str(exc)[:240])
                    if not point:
                        return finish(method,reason=out["research_summary"]["next_check"])
                if trial.get("verification") and point:
                    from .numerical_verification import experiment
                    note["numerical_experiment"]=experiment(verification_plan,note["field"])
                    from .next_review import documented_cost
                    budget=documented_cost(note["numerical_experiment"],int(reserve*10**9)) or budget
                    out["estimated_with_reserve_s"]=budget/1e9
                elif needs_verification:
                    return finish("DIAGNOSE",reason=trial["verification"]["next_action"])
                if not replay and left<=budget:
                    return finish("INSUFFICIENT_TIME")
                exhausted_control=(enabled(doc) and not error and not point and not note["unresolved"]
                    and not trial.get("diagnosis") and out["best"] and
                    (method in ("NO_FURTHER_SUPPORTED_CONTROL","CONTROL_ALREADY_TRIED")
                     or note.get("response_policy",{}).get("route")=="review_definition"))
                if exhausted_control:
                    from .science_review import checked_scores
                    scores,findings=checked_scores(science,row,trial["events"])
                    out["control_review"]=dict(asset=stamp,trigger=method,findings=findings,
                        same_scores=scores==trial["scores"],locked=note["locked"],
                        adjustable=sorted(note["fields"]),reopen=trial["events"]["reopen"])
                    if findings or scores!=trial["scores"] or trial["events"]["reopen"]!="VERIFIED":
                        return finish("DIAGNOSE",reason="Resolve saved score or measurement mismatch")
                selected_control=(physical_trial or point is not None
                                  or method!="NO_FURTHER_SUPPORTED_CONTROL" or not note["fields"])
            if (discover and not controls and not study and not error and not note["unresolved"]
                    and all(trial["point"].get(k)==v for k,v in note["locked"].items())):
                point,method=None,"DISCOVER"
            elif selected_control:
                pass
            elif learning and not learn:
                note,point,method=adaptive_repair.propose(doc,report,out,note,policy=policy,legacy_route=True)
            elif learn:
                note,point,method=adaptive_repair.propose(doc,report,out,note,policy=policy,ranked=ranked)
            elif policy:
                note,point,method=adaptive_repair.propose(doc,report,out,note,policy=policy)
            else:
                note,point,method = adaptive_repair.propose(doc,report,out,note)
            if study:
                if needs_verification and redirect:
                    return finish("DIAGNOSE",reason=trial["verification"]["next_action"])
                if redirect:
                    if not note.get("design") or not point or point==trial["point"]:
                        return finish("DIAGNOSE",reason="no distinct valid alternative to stalled point")
                    cap=plan["iterations"]
                elif numerical_retry(row,trial,note,cap):
                    # Fixed physical inputs; an invalid iterate is never a calibration target.
                    point,method = dict(trial["point"]),"NUMERICAL_REBUILD"
                    cap *= 2
                    budget += int((trial["events"]["timing"]["solve_s"] or 0)*1e9)
                    if not replay and left<=budget:
                        return finish("INSUFFICIENT_TIME", required_s=budget/1e9)
                elif error:
                    point,method = None,"DIAGNOSE"
                note["iteration_cap"] = cap
            from . import research_agent
            agent_route = ("construction" in doc or doc.get("template_type") in research_agent.TYPES
                           or cfg.get("research_agent") is True
                           or (report["binding"].get("approval_key") and doc.get("template_type")=="channel"
                               and cfg.get("research_agent",True) is True))
            from .trial_policy import local_pivot
            local_response = local_pivot(cfg) and not agent_route
            routing = note.get("response_policy", {})
            if (local_response and not controls and not study and not error
                    and trial.get("test_result") and trial.get("axis")
                    and trial["decision"]=="KEEP"):
                routing = dict(route="review_definition", trigger="measured_response", axis=trial["axis"])
                point,method = None,"DIAGNOSE"
            if error=="REOPEN_NOT_VERIFIED":
                return finish("DIAGNOSE",reason=error)
            if routing.get("route")=="review_definition" and method=="DIAGNOSE":
                out["diagnostic"]=routing
                agent_route=False
            pivot = (enabled(doc) and cfg.get("evidence_pivot") is True
                     and (cfg.get("research_agent") is True or local_response) and not controls and not study
                     and not point and (method=="EXHAUSTED" or
                        (method=="DIAGNOSE" and routing.get("route")=="review_definition")))
            if (physics and not controls and not study and not error
                    and not note.get("unresolved") and not selected_control
                    and not any(trial["point"].get(k)!=v for k,v in note["locked"].items())
                    and method!="NUMERICAL_REBUILD"):
                pivot=True
                local_response=False
            # Numerical controls do not exhaust a separately frozen physical
            # policy. Keep the retained discretization when changing mechanism.
            if (exhausted_control and (physics or local_response)
                    and not any(trial["point"].get(k)!=v for k,v in note["locked"].items())
                    and (discover or note["fields"])):
                pivot=True
                selected_control=False
                routing=dict(route="review_definition",trigger=out["control_review"]["trigger"])
            if (not pivot and not agent_route and not study and not error and not point
                    and enabled(doc) and managed_job.binding.get() and doc.get("target_figure")
                    and cfg.get("research_agent") is not False and not cfg.get("pivot_strategy")
                    and not note["unresolved"] and note["fields"] and out["best"]
                    and (exhausted_control or method=="EXHAUSTED"
                         or routing.get("route")=="review_definition")):
                # No implicit expansion to late-bound setters or an external agent.
                # A literal scoped statement can still support an unused frozen axis.
                local_response=pivot=True
                selected_control=False
                routing=dict(route="review_definition",trigger=method)
            if needs_verification:
                pivot=agent_route=False
            if pivot:
                agent_route=False
                if not replay and not execute:
                    return finish("RESEARCH_PENDING")
                if not replay and (not req.get("stop_receipt") or not managed_job.stop_path(root,req["stop_receipt"]).is_file()):
                    return finish("STOP_RECEIPT_UNAVAILABLE")
                if wf.read(path)!=doc or report["binding"].get("trial_policy_sha256")!=wf.digest(cfg):
                    return finish("INPUT_CHANGED")
                from .science_review import checked_scores
                from . import seed_research
                scores,findings=checked_scores(science,row,trial["events"])
                if (error or findings or scores!=trial["scores"] or not report["binding"].get("repair_source")
                        or note["unresolved"] or trial["events"].get("reopen")!="VERIFIED"):
                    return finish("DIAGNOSE",reason="Verify source, scores and reopened fields")
                try:
                    if discover:
                        from . import discovery
                        note=discovery.propose(root,folder,doc,report,out,contract,base,replay,budget,plan,row,note)
                    else:
                        note=seed_research.propose(root,folder,doc,report,out,contract,base,replay,budget,plan,
                                                   trigger=routing if local_response else None, observed_row=row)
                except (OSError,RuntimeError,ValueError,KeyError,TypeError) as exc:
                    return finish("REVISION_MISMATCH" if replay else "CORRECTION_REVIEW",reason=str(exc)[:240])
                point,method=note["point"],note["method"]
                if not point:
                    return finish("REVISION_MISMATCH" if replay else "NO_BOUND_TRIAL",reason=str(out["research_summary"]))
            reviewed_design=learn and "design" in note and method!="NUMERICAL_REBUILD"
            if reviewed_design:
                from .program_author import resolved_point
                point,method=resolved_point(doc,folder,report,note,out,point,method,before_review=True,ranked=ranked)
                if not point:
                    return finish("REVISION_MISMATCH" if replay else method,reason="No distinct study geometry")
            if agent_route and not selected_control and (execute or replay):
                if not replay and (not req.get("stop_receipt") or not managed_job.stop_path(root,req["stop_receipt"]).is_file()):
                    return finish("STOP_RECEIPT_UNAVAILABLE")
                if wf.read(path)!=doc:
                    return finish("INPUT_CHANGED")
                point,method = research_agent.respond(root,doc,folder,report,note,out,point,method,
                                                       contract,end,replay)
                if reviewed_design and point:
                    from .program_author import resolved_point
                    require(note.get("study_review"),"missing independent study review")
                    resolved,_=resolved_point(doc,folder,report,dict(note),out,point,method,before_review=True,ranked=[])
                    if resolved!=point:
                        return finish("REVISION_MISMATCH" if replay else "HOLD_AGENT_REVIEW",
                                      reason="Reviewed point does not resolve to a distinct native geometry")
                elif "construction" in doc and method!="NUMERICAL_REBUILD":
                    from .program_author import resolved_point
                    point,method=resolved_point(doc,folder,report,note,out,point,method)
                if method=="REEXTRACT_REQUIRED":
                    from .science_review import checked_scores
                    scores,findings=checked_scores(science,row,trial["events"])
                    note["read_only_recheck"]=dict(asset=stamp,scores=scores,findings=findings,
                        same_scores=scores==trial["scores"],scope="SAVED_READBACK_ONLY",
                        unresolved="Confirm sections, weights and window against source before another trial")
                reread = reread or note["agent"].get("reread",False)
                if not replay and managed_job.remaining(end)<=budget:
                    return finish("INSUFFICIENT_TIME")
            if controls and point and not selected_control and not pivot:
                point={**{k:trial["point"][k] for k in impl.initial(doc)},**point}
            if "design" in note and point and out.get("best"):
                note["changed_fields"] = sorted(k for k in point if point[k]!=out["best"]["point"][k])
                if note["changed_fields"]:
                    note["field"] = note["changed_fields"][0]
            if enabled(doc) and not pivot:
                if reviewed_design and not (execute or replay):
                    return finish("RESEARCH_PENDING",reason="Review the distinct design before building")
                if note.get("study_review"):
                    routing=note["study_review"]
                elif reviewed_design:
                    out["research_summary"]=dict(reviewed=False,asset=stamp,
                        reason=note.get("agent",{}).get("review_block") or method,
                        next_check="Resolve the unverified design against the cited evidence")
                elif learn and method=="NUMERICAL_REBUILD":
                    routing=dict(hypothesis="The recorded iteration limit truncated the solve",
                        alternative="The fixed model is not approaching a converged solution",
                        prediction="Converge beyond the previous cap at unchanged model settings",
                        falsifier="A further recorded cap leaves the response unresolved",
                        next_check="Verify native iteration history, saved fields and zero-step reopen",
                        original_cap=trial["iteration_cap"],proposed_cap=cap)
                # Replay uses the original finish timestamp, never a fresh clock.
                note["trial_plan"] = dict(
                    method=method, prior_asset=stamp, deadline_ns=end,
                    remaining_at_checkpoint_ns=end-row["finished_ns"], estimated_ns=budget,
                    prediction=routing.get("prediction", "Resolve observed discrepancy: "+method),
                    falsifier=routing.get("falsifier", "Unresolved discrepancy or invalid reopened result"),
                    next_check=routing.get("next_check"))
                if note.get("study_review") or (learn and method=="NUMERICAL_REBUILD"):
                    note["trial_plan"].update(routing,point=point,changed_fields=note.get("changed_fields",["iterations"]))
                    out["trial_basis"]=note["trial_plan"]
                    out["research_summary"]=dict(note["trial_plan"],prior_scores=trial["scores"],
                                                 evidence_calls=out.get("agent_calls",[])[-1:] if note.get("study_review") else [])
            if selected_control and point and note.get("implementation"):
                proposal=note.get("numerical_experiment") or {}
                out["trial_basis"]=dict(proposal,implementation=note["implementation"],
                                        prior_asset=stamp,deadline_ns=end)
                if proposal and enabled(doc):
                    out["trial_basis"]["next_check"]=proposal.get("next_check") or proposal.get("addresses") or proposal["falsifier"]
                    if note.get("research"):
                        out["trial_basis"].update(research=note["research"],calls=note["calls"],
                                                 next_check=note["research"]["next_check"])
                    note["trial_plan"].update(out["trial_basis"])
            note.update(contract=contract,point=point,method=method)
            record = folder/("decision-"+wf.digest(note)+".json")
            if replay and learn and rows[len(seen)]["study_decision"]!=wf.digest(note):
                return finish("REVISION_MISMATCH",reason="different reviewed study decision")
            if replay and not record.is_file():
                return finish("REVISION_MISMATCH",reason="missing or changed evidence record")
            revision_assets.immutable(record,wf.encode(note).encode())
            if not pivot:
                out.setdefault("decisions",[]).append(str(record))
            if point is None or (not point and method!="NUMERICAL_REBUILD"):
                if selected_control:
                    return finish("REVISION_MISMATCH" if replay else method,reason=method,evidence=str(record))
                if agent_route and execute:
                    out["unresolved"] = {"evidence":str(record),"reason":method,
                                         "fields":note["unresolved"]}
                    return finish("REVISION_MISMATCH" if replay else method)
                out["agent_request"] = {"source":str(record),"reason":method,
                    "next":"A01 核实目标图表及单位，A02 检索适用依据，A03 排查诊断，A04 按原截止重建"}
                return finish("REVISION_MISMATCH" if replay else method)
            out["proposal"] = dict(point=point,method=method,evidence=str(record))
            if not replay:
                if not execute:
                    return finish("CORRECTION_PROPOSED")
                if not req.get("stop_receipt") or not managed_job.stop_path(root,req["stop_receipt"]).is_file():
                    return finish("STOP_RECEIPT_UNAVAILABLE")
                if wf.read(path)!=doc or managed_job.remaining(end)<=budget:
                    return finish("INPUT_CHANGED" if wf.read(path)!=doc else "INSUFFICIENT_TIME")
                revision_assets.immutable(lock,wf.encode({"contract":contract}).encode())
            try:
                item = adaptive_repair.materialize(root,folder,doc,report,plan,base,point,
                                                   contract,note,not replay)
                if note.get("numerical_review") and item["sha256"]!=note["numerical_review"]["proposal"]["asset"]:
                    raise ValueError("review and materialized recipe differ")
            except (KeyError, ValueError, OSError, TypeError, RuntimeError) as exc:
                out["agent_request"] = {"source":str(record),"next":"A04 复核模型绑定和原生重建回执"}
                return finish("REVISION_MISMATCH" if replay else "BUILD_REQUIRED",reason=str(exc))
            addition = candidates(root,doc,plan,base,item)
            require(item["sha256"] not in pool,"duplicate generated input")
            pool.update(addition)
            if pivot:
                generated_plans[item["sha256"]]=note["trial_plan"]
            elif note.get("study_review") or (learn and method=="NUMERICAL_REBUILD"):
                study_plans[item["sha256"]]=note["trial_plan"]
            if replay:
                row = rows[len(seen)]
                if row["input_sha256"]!=item["sha256"]:
                    return finish("REVISION_MISMATCH")
                continue
            guard += (folder,report,point,contract,note)
        eligible=pool if auto or extending else available
        options = [(item["domain"] not in issues, i, h) for h,(i,item,_) in eligible.items() if h not in seen]
        if not options and not extra:
            if needs_verification:
                if (execute and seeded and not schemes and cfg.get("research_agent") is True
                        and plan.get("solver")=="fluent" and plan.get("version")=="24.2"):
                    from .fluent_scheme import diagnostic
                    evidence=diagnostic(base,out["history"][0])
                    if evidence:
                        out["scheme_diagnostic"]=evidence
                return finish("DIAGNOSE",reason=trial["verification"]["next_action"])
            return finish("EXHAUSTED")
        if resume_study:
            target=item["sha256"]
            out["estimated_with_reserve_s"]=budget/1e9
        elif extending:
            out["trial_basis"]=generated_plans[target]
            out["estimated_with_reserve_s"]=budget/1e9
        elif selection:
            target,budget=selection
            out["estimated_with_reserve_s"]=budget/1e9
            out["trial_basis"]=cfg.get("trial_costs",{}).get(target)
        elif not extra:
            _,_,target = min(options)
        if extra:
            item=extra["change"]["item"]
            target=item["sha256"]
            pool.update(candidates(root,doc,plan,base,item,scheme=True))
            seeds.add(target)
            budget=extra["review"]["cost_ns"]
            out.update(trial_basis=extra["experiment"],estimated_with_reserve_s=budget/1e9)
            guard+=(contract,extra)
        if not auto and not extending:
            point = {}
        _,item,child = pool[target]
        out["proposal"] = item
        if not execute:
            return finish("CORRECTION_PROPOSED")
        if not req.get("stop_receipt") or not managed_job.stop_path(root,req["stop_receipt"]).is_file():
            return finish("STOP_RECEIPT_UNAVAILABLE")
        if wf.read(path)!=doc:
            return finish("INPUT_CHANGED")
        revision_assets.immutable(lock,wf.encode({"contract":contract}).encode())
        prefix = ".p2s-correct-"+wf.digest([contract,target])
        sibling,task = root/(prefix+".json"),root/(prefix+"-task.json")
        revision_assets.immutable(sibling,wf.encode(child).encode())
        request = dict(req,parent_sha256=parent,input_sha256=target,
                       reason=req["reason"]+" / "+item["domain"]+" / "+item["source"])
        revision_assets.immutable(task,wf.encode(dict(doc,plan=sibling.name,revision=request)).encode())
        finish("REQUESTED")
        if managed_job.remaining(end)<=budget:
            return finish("INSUFFICIENT_TIME")
        from contextlib import ExitStack
        from .windows_job import lock_input
        from .native_artifact import checked_file
        with ExitStack() as locks:
            if extra or target in input_pins:
                locks.enter_context(lock_input(root/item["case"]))
            # Keep the exact sources used for this numerical review through release.
            for source,pin in input_pins.get(target,{}).items():
                suffix=".jpg" if source.name.lower().endswith("-publisher.jpg") else ".json"
                locks.enter_context(lock_input(checked_file(source,suffix,pin)))
                require(local.fr._hash(source)==pin,"changed prepared settings")
            receipt = case_revision.run(sibling,True,task,
                correction=guard,contract=contract)
        out["new_submissions"] += receipt["new_submissions"]
        if receipt["state"] not in ("CLOSED","FAILED","REPLAY"):
            return finish(receipt["state"])
        _,rows = loop.history(root,plan)
        if len(rows)<=len(seen) or rows[len(seen)]["input_sha256"]!=target:
            return finish("RECONCILE_LEDGER")
        row = rows[len(seen)]
