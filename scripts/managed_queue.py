"""Drive the original enrolled MCP services in frozen order on the approved host."""
import argparse
import asyncio
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from server import campaign, fyp_managed as queue, local_cases, science_workflow as wf, workflow_progress as progress
from server.fyp_legacy import direct, require, sha


def register_selection(path, digest, *, drill=False):
    """Compile once from the host selection, including the frozen order on restart."""
    from server import managed_workflow as managed
    path=direct(Path(path).absolute())
    pin=queue.prepare(path,digest,reuse=True)
    parent=Path(wf.read(path)["root"])
    frozen=wf.read(parent/"fyp.json")
    class Entries(dict):
        def __missing__(self,name):
            # A future task's native build is not needed to run the queue head.
            item=frozen["cases"][name]
            task=direct(parent/name/item["task"])
            require(sha(task)==item["task_sha256"],"changed selected task")
            profile=parent/("host-"+wf.digest([pin,name])+".json")
            require(not profile.is_symlink(),"indirect enrollment")
            key=managed.prepare(task,profile,drill=drill,reuse=True,
                                personal=frozen.get("governance")=="personal-v1")
            self[name]=(profile,key,item["operation_id"])
            return self[name]
    return parent/"fyp.json",pin,frozen["cases"],Entries()


def register_comparison(path,digest,*,drill=False):
    """Use the original compare() preparer only before the first run."""
    from server import managed_workflow as managed
    task=direct(Path(path).absolute())
    require(sha(task)==digest,"changed comparison task")
    root=task.parent
    item=wf.read(task)
    plan,=local_cases.selected(root/item["plan"])
    require(plan.get("experiment_id")==root.name,"use the selected comparison task")
    profile=root.parent/("host-"+wf.digest([str(task),digest])+".json")
    if not profile.exists():
        key=managed.prepare(task,profile,drill=drill,reuse=True)
    else:
        key=sha(direct(profile))
    with managed.enrolled(profile,key,item["operation_id"]) as owner:
        require(owner.task==task and owner.cfg["artifacts"][task.name]==digest and
                owner.cfg["allow_stop_drill"] is drill and "comparison_fyp_sha256" in owner.cfg,
                "changed comparison scope")
    return profile,key


def selection(profiles):
    """Host supplies the existing registrations, never a path from a paper or a tool."""
    entries = {}
    file = pin = None
    for profile, digest in profiles:
        profile = direct(Path(profile).absolute())
        require(sha(profile)==digest, "changed host registration")
        cfg = wf.read(profile)
        require("comparison_fyp_sha256" not in cfg, "mixed queue types")
        root = Path(cfg["root"])
        register = direct(queue.register(root))
        require(cfg["fyp_sha256"]==sha(register) and file in (None,register)
                and root.name not in entries, "mixed or duplicate enrollment")
        file, pin = register, cfg["fyp_sha256"]
        entries[root.name] = (profile, digest, cfg["operation_id"])
    frozen = wf.read(file)
    cases = frozen["cases"]
    require(entries.keys()==cases.keys() and all(entries[k][2]==v["operation_id"]
            for k,v in cases.items()), "supply exactly the frozen case registrations")
    return file, pin, cases, entries


def comparison_selection(profiles):
    """Independent grants have no common register. Keep the host's frozen order."""
    entries = {}
    roots, operations = set(), set()
    first_paper=None
    observed_only=set()
    for path,digest in profiles:
        profile=direct(Path(path).absolute())
        require(sha(profile)==digest, "changed host registration")
        cfg=wf.read(profile)
        if not entries and "comparison_fyp_sha256" not in cfg:
            return None
        require("comparison_fyp_sha256" in cfg and "fyp_sha256" not in cfg, "mixed queue types")
        root=Path(cfg["root"])
        paper,name,op=local_cases.identity(cfg)
        require(first_paper in (None,paper) and name not in entries
                and root not in roots and op not in operations, "mixed or duplicate comparison")
        first_paper=paper
        require(sha(direct(root/"fyp.json"))==cfg["comparison_fyp_sha256"],"changed comparison register")
        if entries and (root/".paper2simu-local"/"cases.sqlite3").exists() and campaign.ledger_rows(root/cfg["task"]):
            # A later reservation means every predecessor must already be closed.
            observed_only=set(entries)
        entries[name]=(profile,digest,cfg["operation_id"])
        roots.add(root)
        operations.add(op)
    return (entries,observed_only) if entries else None


def comparison_closed(profile,digest,operation,result):
    """Only advance on the same local FYP commit and native terminal audited by MCP."""
    from server.fyp_legacy import terminal
    require(sha(profile)==digest,"changed host registration")
    cfg=wf.read(profile)
    root=Path(cfg["root"])
    if "comparison_location" in cfg:
        from server import version_comparison as vc
        loc=cfg["comparison_location"]
        home=Path(loc["selection"]).parent.parent
        record=wf.read(direct(home/"registry"/vc._pair(cfg)/(root.name+".json")))
        require(record["location"]==loc and record["workflow_owner"]==digest
                and vc.record_root(home,record)==root,"changed external comparison")
    file=direct(root/"fyp.json")
    require(sha(file)==cfg["comparison_fyp_sha256"],"changed comparison register")
    frozen=wf.read(file)
    pin=wf.digest([list(frozen["cases"]),frozen])
    with closing(sqlite3.connect(direct(root/".fyp.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        latest={}
        for stamp,name,raw in db.execute("SELECT pin,name,event FROM journal ORDER BY rowid"):
            require(stamp==pin and name in frozen["cases"],"foreign local journal")
            latest[name]=wf.decode(raw)
    require(latest.keys()==frozen["cases"].keys() and all(e.get("complete") is True for e in latest.values())
            and result.get("workflow_complete") is True,"incomplete comparison register")
    event=latest[cfg["task"]]
    rows=campaign.ledger_rows(root/cfg["task"])
    request=result.get("request") or {}
    if rows and (rows[0].get("readback") or {}).get("iteration_evidence")=="UNKNOWN":
        proof=(request.get("observation") or {}).get("counter_reopen")
        require(proof and ((proof["state"]=="NEEDED" and not event.get("counter_reopen"))
                or event.get("counter_reopen")==proof)
                and (event["action"]=="EXPIRED_UNMET" or proof["state"]=="MEASURED_ZERO"),
                "unverified counter outcome")
    require(rows and local_cases.identity(rows[0])==local_cases.identity(cfg)
            and request.get("enrollment")==digest==event.get("owner")
            and request.get("ledger")==wf.digest(rows)==event.get("ledger",request.get("ledger"))
            and event["operation"]==rows[-1]["operation_id"]
            and cfg["operation_id"]==operation and request["state"]==result["state"]==event["action"]
            and event["action"] in ("PASS","CONDITIONAL_PASS","EXPIRED_UNMET")
            and event["first_submit_ns"]==rows[0]["first_submit_ns"]
            and event["deadline_ns"]==rows[0]["deadline_ns"]==event["first_submit_ns"]+local_cases.FOUR_HOURS_NS
            and (time.time_ns()>=event["deadline_ns"] and not event["physical_pass"] if event["action"]=="EXPIRED_UNMET"
                 else event["physical_pass"] is True and event["terminal"]=="CLOSED")
            and event["terminal"]==rows[-1]["state"] and all(r["active_at_close"]==0
                and r["workflow_owner"]==digest and r["state"] in ("CLOSED","FAILED","TIMEOUT") for r in rows),
            "comparison request, native outcome or owner changed")
    if rows[-1]["state"]!="CLOSED":
        terminal(rows[-1],root/".paper2simu-local",None,time.time_ns(),managed_failure=True)


async def comparison_result(entry, *, status_only=False):
    result=await invoke(*entry,status_only=True) if status_only else await invoke(*entry)
    if result.get("case_complete") or result.get("workflow_complete"):
        try:
            require(result.get("case_complete") is True,"incomplete comparison case")
            comparison_closed(*entry,result)
        except (KeyError,TypeError,ValueError,OSError,sqlite3.Error) as exc:
            return dict(state="HOLD_RECONCILE",reason=str(exc),case_complete=False)
    return result


def head(file,pin,cases,entries,archived=None):
    require(sha(file)==pin, "changed queue")
    ledger = file.parent/".fyp.sqlite3"
    done = {}
    if ledger.exists():
        with closing(sqlite3.connect(direct(ledger).as_uri()+"?mode=ro",uri=True)) as db:
            for stamp,name,raw in db.execute("SELECT pin,name,event FROM journal ORDER BY rowid"):
                event = wf.decode(raw)
                require(stamp==pin and event["owner"]==entries[name][1], "foreign queue receipt")
                done[name] = event
    from server.fyp_incident import apply as apply_incidents
    apply_incidents(file.parent,wf.read(file),pin,done)
    if archived is not None:
        archived.update(k for k,v in done.items() if "incident" in v)
    current = next((k for k in cases if not done.get(k,{}).get("complete")),None)
    if current is None:
        queue.neighbors(file.parent,cases,None,done)
    return current


async def invoke(profile,digest,operation,*,history_output=None,status_only=False,incident=None,personal=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    env = dict(os.environ,P2S_ENROLLMENT=str(profile),P2S_ENROLLMENT_SHA256=digest)
    env.pop("P2S_INCIDENT_ACTION",None)
    if incident:
        env["P2S_INCIDENT_ACTION"]=incident
    extra=[]
    if personal is not None:
        require(incident=="personal" and history_output is None and not status_only,"wrong archive route")
        extra=["--personal-archive",*personal]
    script="managed_stdio.py"
    if history_output is not None:
        script="history_stdio.py"
        env["P2S_HISTORY_OUTPUT"]=str(history_output)
    params = StdioServerParameters(command=sys.executable,
             args=[str(Path(__file__).with_name(script).resolve()),*extra],env=env)
    args = dict(operation_id=operation,enrollment_sha256=digest)
    async with stdio_client(params) as (reader,writer), ClientSession(reader,writer) as session:
        await session.initialize()

        async def call(tool):
            response = await session.call_tool(tool,args)
            require(not response.isError, tool+" failed: "+str(response.content))
            return json.loads(response.content[0].text)

        if incident:
            return await call("workflow_reconcile")
        status = await call("workflow_status")
        if status_only or status["state"] in ("RUNNING","PREPARING") or (
                status["state"]=="HOLD_RECONCILE" and status.get("observation",{}).get("reconciliation")):
            return status
        if status.get("case_complete") and "comparison_fyp_sha256" in wf.read(profile):
            return status
        result = await call("workflow_run")
        while result["state"] in ("QUEUED_ONLY","IN_PROGRESS","RUNNING","PREPARING"):
            await asyncio.sleep(1)
            result = await call("workflow_status")
        return result


async def observe_queue(profiles):
    comparisons=comparison_selection(profiles)
    if comparisons:
        observations={}
        entries,observed_only=comparisons
        for name,entry in entries.items():
            result=await comparison_result(entry,status_only=True)
            if name in observed_only and not result.get("case_complete"):
                result=dict(result,state="HOLD_RECONCILE",reason="later comparison already reserved")
            observations[name]={k:result.get(k) for k in
                ("state","reason","case_complete","workflow_complete","next_action","observation","scientific_pass")}
        current=next((k for k,v in observations.items() if not v["case_complete"]),None)
        return dict(head=current,cases=observations,execution_performed=False)
    file,pin,cases,entries=selection(profiles)
    archived=set()
    current=head(file,pin,cases,entries,archived)
    if (file.parent/".fyp.sqlite3").exists():
        queue.verify_owners(file.parent,wf.read(file),pin)
    observations={}
    for name in cases:
        result=await invoke(*entries[name],status_only=True)
        observations[name]={k:result.get(k) for k in
            ("state","reason","case_complete","next_action","observation","scientific_pass")}
    for key in archived:
        observations[key]["administrative"]="ADMIN_ARCHIVED_UNMET"
    require(head(file,pin,cases,entries)==current,"queue moved during observation")
    return dict(head=current,cases=observations,execution_performed=False)


def _wait_name(entry,token):
    profile,pin,operation=entry
    return "Local\\Paper2SimuWait-"+wf.digest([str(profile),pin,operation,token])


def request_handoff(profile,pin,token):
    """Signal one live idle wait. This command never constructs an MCP client."""
    from server.windows_job import win32event as api, win32con, pywintypes
    comparison=comparison_selection([(profile,pin)])
    require(comparison,"comparison profile required")
    entry,=comparison[0].values()
    require(time.time_ns()<int(token.split("-",1)[0]),"expired wait")
    try:
        with closing(api.OpenSemaphore(win32con.SEMAPHORE_MODIFY_STATE,False,_wait_name(entry,token))) as handle:
            api.ReleaseSemaphore(handle,1)
    except pywintypes.error as exc:
        raise ValueError("no matching idle wait or already requested") from exc
    print(json.dumps(dict(state="HANDOFF_REQUESTED",operation=entry[2],handoff=token)),flush=True)


@contextmanager
def _idle_wait(entry,deadline):
    if entry is None or os.name!="nt":
        yield None
        return
    from server.windows_job import win32event as api, pywintypes
    token=str(deadline)+"-"+os.urandom(16).hex()
    try:
        handle=api.CreateSemaphore(None,0,1,_wait_name(entry,token))
    except pywintypes.error:
        # Optional local signalling must never prevent ordinary expiry or wakeup.
        yield None
        return
    with closing(handle):
        info=dict(operation=entry[2],pid=os.getpid(),deadline_ns=deadline,handoff=token)
        print(json.dumps(dict(info,state="IDLE_WAIT")),flush=True)
        yield lambda: info if api.WaitForSingleObject(handle,0)==api.WAIT_OBJECT_0 else None


async def supervise(profiles, *, once=False, registered=None):
    comparison=comparison_selection(profiles) if registered is None else None
    notified=None
    if comparison:
        entries,observed_only=comparison
        pending=iter(entries)
        name=next(pending)
    else:
        spec=registered if registered is not None else selection(profiles)
        entries=spec[-1]
    while comparison or (name := head(*spec)) is not None:
        began=time.time_ns()
        if comparison:
            result=await comparison_result(entries[name],status_only=name in observed_only)
            if name in observed_only and not result.get("case_complete"):
                result=dict(result,state="HOLD_RECONCILE",reason="later comparison already reserved")
        else:
            result=await invoke(*entries[name])
        control = result.get("control") or (result.get("request") or {}).get("control",{})
        if result["state"]=="HOLD_RECONCILE":
            control={}
        print(wf.encode(dict(case=name,state=result["state"],step=control.get("step") or result.get("next_action"),
                             reason=result.get("reason") or control.get("reason"),
                             deadline_ns=control.get("deadline_ns"))),flush=True)
        if comparison and result.get("case_complete"):
            name=next(pending,None)
            if name is None:
                return 0
            continue
        if not comparison and head(*spec)!=name:
            continue
        if once:
            return 3
        if comparison and control.get("step")=="REOPEN_COUNTER":
            # Explicitly re-enter the same durable registration, never resubmit its baseline.
            if notified==(name,"REOPEN_COUNTER") or not control.get("deadline_ns") or began>=control["deadline_ns"]:
                return 3
            notified=(name,"REOPEN_COUNTER")
            continue
        if result["state"] in ("RUNNING","PREPARING"):
            await asyncio.sleep(5)
            continue
        deadline = control.get("deadline_ns")
        watch=comparison and control.get("step") in ("HOLD_EVIDENCE","HOLD_BUDGET","REDIAGNOSE",
                                                    "RECOVER_RESEARCH_TOOL")
        if not deadline or (not watch and control.get("step") not in ("HOLD_EVIDENCE","HOLD_BUDGET")):
            return 3
        if began>=deadline or (time.time_ns()>=deadline and not comparison):
            return 3
        if watch:
            cfg=wf.read(entries[name][0])
            task=Path(cfg["root"])/cfg["task"]
            record=result.get("request") or {}
            evidence=record["evidence_key"] if "evidence_key" in record else progress.evidence_key(task)
        # No mutex, licence or worker held. No repeated diagnoses or new clock.
        entry=entries[name] if watch and result["state"]=="BLOCKED_REDIAGNOSE" else None
        released=None
        with _idle_wait(entry,deadline) as poll:
            while time.time_ns()<deadline and (comparison or head(*spec)==name):
                if poll and (released:=poll()):
                    break
                if watch:
                    observed=progress.evidence_key(task)
                    if observed!=evidence and notified!=(name,observed):
                        notified=(name,observed)
                        break
                await asyncio.sleep(min(60,max(0,(deadline-time.time_ns())/1e9)))
        if released and time.time_ns()<deadline:
            print(json.dumps(dict(released,state="WAIT_RELEASED")),flush=True)
            return 3
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--handoff",nargs=3,metavar=("PROFILE","SHA256","WAIT_TOKEN"),
                      help="Request that a waiting comparison driver return without advancing the queue")
    mode.add_argument("--profile",nargs=2,metavar=("FILE","SHA256"),action="append")
    mode.add_argument("--selection",nargs=2,metavar=("FILE","SHA256"),
                      help="Auto-register the host's already authorized ordered selection")
    mode.add_argument("--comparison-task",nargs=2,action="append",metavar=("TASK","SHA256"),
                      help="Auto-register approved independent comparison tasks in host order")
    cli.add_argument("--drill",action="store_true",help="Carry an existing stop-drill grant into auto-registration")
    mode.add_argument("--pair-audit",nargs=2,metavar=("CONSUMER_REGISTRY","SHA256"),
                      help="Replay a consumed comparison proof on the original host without submitting")
    mode.add_argument("--history",nargs=3,metavar=("PROFILE","SHA256","NEW_RECEIPT"),
                      help="Recompute diagnostics for prior direct runs without issuing a launch permit")
    cli.add_argument("--once",action="store_true",help="return at a hold instead of waiting for expiry")
    cli.add_argument("--status-only",action="store_true",help="workflow_status only for all frozen FYP profiles")
    incident=cli.add_mutually_exclusive_group()
    incident.add_argument("--incident-review",metavar="CASE_DIRECTORY")
    incident.add_argument("--incident-accept",metavar="CASE_DIRECTORY")
    incident.add_argument("--personal-archive",nargs=3,metavar=("CASE_DIRECTORY","REQUEST_SHA256","USER_DECISION_REF"),
                          help="Host-authorized, single ordinary incident only. Never launches a solver.")
    options = cli.parse_args()
    registered=None
    if options.handoff:
        if any((options.once,options.status_only,options.drill,options.incident_review,
                options.incident_accept,options.personal_archive)):
            cli.error("--handoff is a standalone request")
        try:
            request_handoff(*options.handoff)
        except (ValueError,OSError,ImportError) as exc:
            cli.error(str(exc))
        raise SystemExit(0)
    if options.drill and not (options.selection or options.comparison_task):
        cli.error("--drill applies only to automatic registration")
    if options.selection or options.comparison_task:
        if options.incident_review or options.incident_accept or options.personal_archive or options.status_only:
            cli.error("observe/archive with the existing --profile entries")
        if options.selection:
            registered=register_selection(*options.selection,drill=options.drill)
        else:
            options.profile=[register_comparison(*pair,drill=options.drill) for pair in options.comparison_task]
    if options.incident_review is not None or options.incident_accept is not None or options.personal_archive:
        if not options.profile or options.once or options.status_only:
            cli.error("incident review requires only the full original profile set")
        file,pin,cases,entries=selection(options.profile)
        name=options.personal_archive[0] if options.personal_archive else options.incident_review or options.incident_accept
        require(name in entries,"unknown incident case")
        action="personal" if options.personal_archive else "accept" if options.incident_accept else "review"
        result=asyncio.run(invoke(*entries[name],incident=action,
                                  personal=options.personal_archive[1:] if options.personal_archive else None))
        print(wf.encode(result))
        raise SystemExit(0 if result["state"]=="ADMIN_ARCHIVED_UNMET" else 3)
    if options.status_only:
        if not options.profile or options.once:
            cli.error("--status-only requires only the complete set of --profile pairs")
        observed=asyncio.run(observe_queue(options.profile))
        print(wf.encode(observed))
        raise SystemExit(3 if any(x["state"].startswith("HOLD") and not x.get("administrative") for x in observed["cases"].values()) else 0)
    if options.pair_audit:
        profile,pin=options.pair_audit
        report=asyncio.run(invoke(Path(os.path.abspath(profile)),pin,"history-"+pin,history_output=""))
        print(wf.encode(report))
        raise SystemExit(0 if report["state"]=="LEGACY_NONOVERLAP_ONLY" else 3)
    if options.history:
        profile,pin,target=options.history
        report=asyncio.run(invoke(Path(os.path.abspath(profile)),pin,"history-"+pin,
                                  history_output=Path(os.path.abspath(target))))
        print(wf.encode(report))
        raise SystemExit(0 if report["state"]=="HISTORY_ANALYZED" else 3)
    else:
        raise SystemExit(asyncio.run(supervise(options.profile,once=options.once,registered=registered)))
