"""One read-only measurement of an enrolled comparison's existing Fluent pair."""
from contextlib import ExitStack
from pathlib import Path
import re
import sys
import time

from . import fluent_round as fr, managed_job, science_workflow as wf, windows_job
from .clinic_approval import sha
from .managed_job import require


def command():
    # observe_reopen checks a live reader distinct from its owning Job root.
    from .local_workers import command as worker
    return [sys.executable, "-I", "-B", "-c",
            "import subprocess,sys;sys.exit(subprocess.call(sys.argv[1:]))",
            *worker("counter-reopen")]


def _file(path):
    require(path.resolve(strict=True)==path and path.is_file() and path.stat().st_nlink==1,
            "indirect counter evidence")
    return path


def _scope(row, step):
    return dict(parent_terminal=row["terminal_sha256"], original_reader=wf.digest(row["readback"]),
                staged_plan=sha(_file(Path(row["folder"])/"plan.json")),
                saved=row["saved"], saved_step=step, submissions=0,
                **{k:row[k] for k in ("workflow_owner","paper","case_id","operation_id","plan_sha256",
                                      "input_sha256","first_submit_ns","deadline_ns","watch_end_tick")})


def _measure(old, fresh, step):
    if fresh["version"]!=old["version"] or wf.digest(fresh["raw"])!=wf.digest(old["raw"]):
        return "REOPEN_REPORT_OR_VERSION_MISMATCH"
    if fresh["iteration_evidence"]!="MEASURED_ZERO":
        return "UNKNOWN_REOPEN_COUNT"
    if (type(fresh["additional_iterations"]) is not int or fresh["additional_iterations"]!=0
            or any(type(fresh[k]) is not int or fresh[k]!=step for k in ("iterations_before","iterations_after"))):
        return "REOPEN_COUNT_MISMATCH"
    split, observations = fresh["counter_split"], fresh["counter_observations"]
    if type(split) is not int or not 0<split<len(observations):
        return "UNVERIFIED_COUNTER_SAMPLES"
    for sample in (observations[:split],observations[split:]):
        last=sample[-1]
        if (last["source"] not in ("rp_vars(iteration)","scheme(get-current-iteration)","residual-history")
                or last["status"]!="MEASURED" or type(last["value"]) is not int or last["value"]!=step
                or any(o["value"] is not None or o["status"]=="MEASURED" for o in sample[:-1])):
            return "UNVERIFIED_COUNTER_SAMPLES"


def inspect(row, step):
    """Verify a separately closed Job. Missing counts never satisfy a science claim."""
    root=Path(row["folder"])
    folder=root/"counter-reopen"
    require(folder.resolve()==folder,"indirect counter directory")
    info=dict(state="NEEDED",reason="unknown reopen count",saved_step=step,
              original_pid=row["readback"]["pid"],parent_terminal=row["terminal_sha256"],
              original=row["readback"]["counter_observations"])
    if not folder.exists():
        return info
    def read(name):
        return wf.read(_file(folder/name))
    if (folder/"precreate.json").exists():
        require(read("precreate.json")==_scope(row,step) and not (folder/"job.json").exists()
                and not (folder/"intent.json").exists(),"unverified counter preparation")
        return dict(info,state="UNVERIFIED",reason="COUNTER_NOT_CREATED")
    if (folder/"suspended.json").exists():
        stopped=read("suspended.json")
        require(stopped["scope"]==read("intent.json")==_scope(row,step)
                and not (folder/"job.json").exists() and stopped["exit_code"]==124
                and type(stopped["active_at_close"]) is int and stopped["active_at_close"]==0
                and stopped["empty_observed_ns"]>=row["finished_ns"]
                and windows_job.process_identity(stopped["pid"])!=stopped["created"],
                "unverified suspended reader")
        return dict(info,state="UNVERIFIED",reason="COUNTER_NOT_RESUMED",terminal_sha256=sha(folder/"suspended.json"))
    launch=read("job.json")
    guard=launch["guard"]
    require(launch["scope"]==read("intent.json")==_scope(row,step) and launch["folder"]==str(folder)
            and read("plan.json")==wf.read(_file(root/"plan.json")) and read("saved.json")==row["saved"]
            and guard["job_root_pid"]==launch["job_root_pid"] and guard["deadline_ns"]==row["deadline_ns"]
            and 0<guard["end_tick"]<=row["watch_end_tick"]
            and windows_job.process_identity(launch["job_root_pid"])!=launch["job_created"],
            "unresolved or foreign counter Job")
    token=guard["token"]
    require(re.fullmatch("[a-f0-9]{32}",token),"counter Guard identity")
    proof=read("guard-"+token+".json")
    require(all(proof[k]==guard[k] for k in ("pid","token","deadline_ns","margin_ns","end_tick")),
            "changed counter Guard")
    info.update(state="UNVERIFIED",job=launch["job_root_pid"],created=launch["job_created"])
    if proof["reason"] in ("DEADLINE","OWNER_LOST"):
        empty=read("guard-"+token+"-empty.json")
        require(proof["terminated"] is True and all(empty[k]==proof[k] for k in
                ("pid","token","reason","deadline_ns","end_tick"))
                and empty["job_root_pid"]==launch["job_root_pid"] and empty["workflow_owner"]==row["workflow_owner"]
                and type(empty["active_at_close"]) is int and empty["active_at_close"]==0
                and empty["empty_observed_ns"]>=proof["returned_ns"],"counter Job clearance unverified")
        return dict(info,reason="COUNTER_"+proof["reason"],empty_sha256=wf.digest(empty))
    terminal=read("terminal.json")
    require(proof["reason"]=="DISARMED" and terminal["guard"]==proof
            and terminal["launch_sha256"]==wf.digest(launch)
            and type(terminal["active_at_close"]) is int and terminal["active_at_close"]==0
            and row["finished_ns"]<=terminal["empty_observed_ns"]<=proof["returned_ns"]<=terminal["finished_ns"]
            and type(terminal["exit_code"]) is int,"unverified counter terminal")
    info.update(terminal_sha256=sha(folder/"terminal.json"),exit_code=terminal["exit_code"])
    if terminal.get("error") or terminal["exit_code"] or terminal["finished_ns"]>=row["deadline_ns"]:
        return dict(info,reason=terminal.get("error") or "COUNTER_READER_FAILED_OR_EXPIRED")
    fresh=terminal["readback"]
    raw=read("readback.json")
    require(fresh==dict(raw,created_at=fresh["created_at"],iteration_evidence=fresh["iteration_evidence"])
            and raw["pid"]==read("observed.json")["pid"] and raw["pid"] in terminal["members"]
            and raw["pid"] not in (launch["job_root_pid"],row["ready"]["pid"])
            and fresh["created_at"]>=launch["job_created"]
            and (raw["pid"],fresh["created_at"])!=(row["readback"]["pid"],row["readback"]["created_at"])
            and windows_job.process_identity(raw["pid"])!=fresh["created_at"],"unverified counter reader")
    reason=_measure(row["readback"],fresh,step)
    info.update(reader=raw["pid"],observations=raw["counter_observations"])
    if reason:
        return dict(info,reason=reason)
    owner=managed_job.binding.get()
    if owner and owner.key==row["workflow_owner"] and owner.cfg.get("comparison_fyp_sha256"):
        owner.counter_view=(row,dict(fresh,counter_terminal_sha256=info["terminal_sha256"]))
    return dict(info,state="MEASURED_ZERO",reason=None)


def effective(row):
    """An in-memory science view only, scoped to this audited enrollment and sealed row."""
    view=getattr(managed_job.binding.get(),"counter_view",None)
    if view and row.get("terminal_sha256")==view[0]["terminal_sha256"]:
        original, fresh=view
        if all(row.get(k)==v for k,v in original.items()):
            return dict(row,readback=fresh)
    return row


def collect(owner, row, step):
    """Called under the existing enrollment locks and exclusive Windows allocation."""
    from . import campaign, standalone
    from .case_revision import RemainingWatch
    from .clinic_guard import Guard
    from .managed_workflow import check_generation, expired
    root=Path(row["folder"])
    folder=root/"counter-reopen"
    def check():
        managed_job.check_open()
        if expired(row):
            raise TimeoutError("original counter window expired")
        require(managed_job.binding.get() is owner and owner.cfg.get("comparison_fyp_sha256")
                and owner.cfg["action"]=="RUN_AND_REVIEW" and not owner.cfg["r4"]
                and campaign.ledger_rows(owner.task)==[row]
                and row["state"]=="CLOSED" and row["active_at_close"]==row["exit_code"]==0
                and row["empty_observed_ns"]<=row["finished_ns"]<=time.time_ns()
                and windows_job.process_identity(row["job_root_pid"])!=row["job_created"]
                and windows_job.process_identity(row["readback"]["pid"])!=row["readback"]["created_at"],
                "changed owner, clock or unresolved original Job")
        owner.check_binding(row,row)
        check_generation(row,owner.boot)
    check()
    require(not standalone.observe()["processes"],"SIMULATION_BUSY")
    with ExitStack() as locks:
        for name in ("plan.json","saved.json","terminal-c2.json","readback.json",*row["saved"]):
            locks.enter_context(windows_job.lock_input(_file(root/name)))
        plan=dict(owner.plan,case=str((owner.root/owner.plan["case"]).resolve(strict=True)))
        plan.setdefault("round",1)
        plan["case_sha256"]=row["input_sha256"]
        require(plan==wf.read(root/"plan.json") and plan["solver"]=="fluent"
                and plan["version"] in ("24.2","25.2") and sha(root/"terminal-c2.json")==row["terminal_sha256"]
                and row["saved"]==wf.read(root/"saved.json")=={n:sha(root/n) for n in row["saved"]},
                "changed staged plan or checkpoint")
        check()
        scope=_scope(row,step)
        def reserve():
            check()
            fr.publish(folder/"intent.json",scope)
        folder.mkdir()
        try:
            for name,data in (("plan.json",plan),("saved.json",row["saved"])):
                fr.publish(folder/name,data)
                locks.enter_context(windows_job.lock_input(_file(folder/name)))
            job=windows_job.OwnedJob(command(),str(folder),before_create=reserve)
        except Exception:
            if not (folder/"intent.json").exists():
                fr.publish(folder/"precreate.json",scope)
            raise
        locks.callback(job.close)
        record=dict(scope,folder=str(folder))
        try:
            watch=RemainingWatch(job,record)
            locks.callback(watch.close)
            guard=Guard(job,record,watch.end)
        except Exception:
            # The primary thread is still suspended. Witness cleanup before any expiry handoff.
            if job.active():
                job.terminate()
            standalone.wait_empty(job)
            fr.publish(folder/"suspended.json",dict(scope=scope,pid=job.pid,created=job.created_at,
                       active_at_close=job.active(),empty_observed_ns=time.time_ns(),exit_code=job.exit_code()))
            raise
        terminal={}
        try:
            launch=dict(scope=scope,folder=str(folder),job_root_pid=job.pid,job_created=job.created_at,
                        guard=dict(record["guard"]),repair=getattr(owner,"comparison_repair",None))
            fr.publish(folder/"job.json",launch)
            check()
            guard.verify()
            job.resume()
            while job.active():
                managed_job.check_open()
                guard.verify()
                if "readback" not in terminal and (folder/"readback.json").exists():
                    fresh=fr.observe_reopen(job,folder,row["ready"]["pid"])
                    terminal.update(readback=fresh,members=list(job.member_pids()))
                    fr.publish(folder/"observed.json",dict(pid=fresh["pid"]))
                time.sleep(.01)
            if "readback" not in terminal:
                terminal["error"]="NO_REOPEN_READBACK"
        except (OSError,RuntimeError,ValueError,KeyError,TimeoutError) as exc:
            terminal["error"]="COUNTER_READER: "+str(exc)[:180]
        finally:
            try:
                if job.active():
                    job.terminate()
                standalone.wait_empty(job)
                terminal.update(empty_observed_ns=time.time_ns(),active_at_close=job.active(),exit_code=job.exit_code())
            finally:
                try:
                    guard.close()
                except TimeoutError:
                    if record["guard"]["state"]!="DEADLINE":
                        raise
        terminal.update(guard=record["guard"]["receipt"],finished_ns=time.time_ns(),launch_sha256=wf.digest(launch))
        fr.publish(folder/"terminal.json",terminal)
