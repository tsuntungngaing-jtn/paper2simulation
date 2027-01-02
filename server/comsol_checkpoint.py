"""Read two existing COMSOL checkpoints of a failed comparison. Never dispatch a study."""
from contextlib import ExitStack
from pathlib import Path
import argparse
import json
import math
import os
import subprocess
import sys
import time

from . import campaign, corrective, fluent_round as fr, fyp_legacy, managed_job
from . import managed_workflow as mw, science_workflow as wf, standalone, version_comparison, windows_job
from .clinic_approval import sha
from .comsol_java import consistent
from .managed_job import require

BEFORE="solved-before-results.mph"
AFTER="model.mph"
# SHA of the old Java mesh lookup implementation, staged by the failed reader.
LEGACY_MESH_SOURCE="cde083db1dc67e2dd01b367a10e4b6459303b7ea8c26cb8d4a494b13901c792e"


def scope(owner,row,receipt):
    owner.check_binding(row,row)
    require(row["solver"]=="comsol" and owner.cfg.get("comparison_fyp_sha256")
            and row["state"]=="FAILED" and row["submissions"]==1 and row["exit_code"]!=0
            and row["active_at_close"]==0 and row.get("save_receipt_present") is False
            and not row.get("readback") and not row.get("independent_pid")
            and receipt["experiment_id"]==owner.plan["experiment_id"]
            and receipt["fyp_sha256"]==owner.cfg["comparison_fyp_sha256"]
            and receipt["task_sha256"]==sha(owner.task)
            and receipt["metrics_sha256"]==wf.digest(wf.read(owner.task)["metrics"])
            and all(receipt[k]==row[k] for k in ("operation_id","paper","case_id","job_root_pid",
                "job_created","state","terminal_sha256","first_submit_ns","deadline_ns","input_sha256",
                "failed_checkpoint","returned","exit_code","submissions","active_at_close","finished_ns")),
            "different failed comparison or receipt")
    files=receipt["actual_model_files_sha256"]
    hashes={x["file"]:x["sha256"] for x in files}
    require(len(files)==2 and set(hashes)=={BEFORE,AFTER} and hashes[BEFORE]!=hashes[AFTER]
            and {BEFORE:hashes[BEFORE]}==row["failed_checkpoint"],"wrong MPH pair")
    return dict(owner=owner.key,terminal=row["terminal_sha256"],task=receipt["task_sha256"],
                experiment=receipt["experiment_id"],operation=row["operation_id"],receipt=wf.digest(receipt),
                first_submit_ns=row["first_submit_ns"],deadline_ns=row["deadline_ns"],
                checkpoint=hashes[BEFORE],supplemental_model=hashes[AFTER],new_submissions=0)


def read_values(path):
    values={}
    for line in path.read_text(encoding="utf8").splitlines():
        key,value=line.split("\t")
        require(key not in values and value and key.startswith(("fact.","recipe.","volume.")),
                "ambiguous checkpoint read")
        if not key.startswith("fact."):
            value=float(value)
            require(math.isfinite(value),"nonfinite checkpoint")
        values[key]=value
    require(all("fact."+k in values for k in ("solver","component","geometry","mesh","dofs","vector",
                "coordinates","quality")) and int(values["fact.dofs"])>0, "missing solution evidence")
    require(any(k.startswith("recipe.") and not k.startswith("recipe.mesh_") for k in values),
            "no original physical quantities")
    cells=0
    for t in ("tet","prism","pyr","hex"):
        key="volume.mesh_cells_"+t
        if key in values:
            require(values[key].is_integer() and values[key]>0 and "fact.entities_"+t in values
                    and "fact.connectivity_"+t in values,"missing volume evidence")
            cells+=int(values[key])
    require(cells>0 and values["volume.mesh_element_count"]==cells
            and "volume.mesh_min_quality" in values and "recipe.mesh_element_count" in values
            and "recipe.mesh_min_quality" in values,"incomplete mesh readback")
    return values


def differences(a,b):
    return {k:[a.get(k),b.get(k)] for k in sorted(a.keys()|b.keys())
            if k not in a or k not in b or not (a[k]==b[k] if k.startswith("fact.")
                                                 else consistent(a[k],b[k]))}


def worker(install,native):
    """Child in the reader Job. The JVM waits for membership before it can load either file."""
    from scripts.check_comsol_java import compile_worker, java_environment, sources
    from .managed_job import compile_reader
    from types import SimpleNamespace
    root=Path(install)
    source=Path.cwd()/"source"
    source.mkdir()
    files=sources()
    files["NativeRecipe.java"]=Path("../NativeRecipe.java").read_bytes()
    with Path("reader.log").open("xb") as log:
        cmd=compile_worker(root,source,files)
        compile_reader(SimpleNamespace(root=root,folder=Path.cwd()))
        with subprocess.Popen([*cmd,"IndependentRead$Checkpoint",str(Path(native)/BEFORE),str(Path(native)/AFTER)],
                env=java_environment(root),stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW) as child:
            fr.publish(Path("reader.json"),dict(pid=child.pid))
            grant=fr.wait_for(Path("member.json"))
            require(grant==dict(pid=child.pid) and child.poll() is None,"reader not admitted")
            child.communicate(input=b"READ\n")
            require(child.returncode==0,"checkpoint reader failed")


def command(install,native):
    return [sys.executable,"-I","-B","-c","import sys;sys.path.insert(0,sys.argv[1]);"
            "from server.comsol_checkpoint import worker;worker(*sys.argv[2:])",
            str(Path(__file__).resolve().parents[1]),str(install),str(native)]


def collect(owner,row,scope,folder,native,check,*,cfl=False):
    from .case_revision import RemainingWatch
    from .clinic_guard import Guard
    busy=standalone.resources(standalone.observe())
    require(not busy,busy)
    check()
    folder.mkdir()
    info=dict(folder=str(folder),workflow_owner=owner.key,deadline_ns=row["deadline_ns"],
              watch_end_tick=row["watch_end_tick"])
    with ExitStack() as locks:
        def reserve():
            check()
            fr.publish(folder/"intent.json",scope)
        launch=command
        outputs=("checkpoint.tsv","saved.tsv")
        if cfl:
            from .saved_cfl import command as launch
            outputs=("cfl.tsv","message.txt")
        job=windows_job.OwnedJob(launch(owner.cfg["solver_root"],native),str(folder),before_create=reserve)
        locks.callback(job.close)
        try:
            watch=RemainingWatch(job,info)
            locks.callback(watch.close)
            guard=Guard(job,info,watch.end)
        except Exception:
            if job.active():
                job.terminate()
            standalone.wait_empty(job)
            fr.publish(folder/"suspended.json",dict(scope=scope,root=job.pid,created=job.created_at,
                       active=job.active(),empty=time.time_ns(),exit_code=job.exit_code()))
            raise
        terminal=dict(scope=scope,root=job.pid,created=job.created_at)
        try:
            check()
            guard.verify()
            job.resume()
            while job.active():
                managed_job.check_open()
                guard.verify()
                if "reader" not in terminal and (folder/"reader.json").exists():
                    pid=wf.read(folder/"reader.json")["pid"]
                    require(type(pid) is int and pid in job.member_pids()
                            and pid not in (job.pid,row["ready"]["java_pid"],row["job_root_pid"]),
                            "reader identity")
                    terminal["reader"]=pid
                    fr.publish(folder/"member.json",dict(pid=pid))
                time.sleep(.02)
        finally:
            try:
                if job.active():
                    job.terminate()
                standalone.wait_empty(job)
                terminal.update(active=job.active(),exit_code=job.exit_code(),empty=time.time_ns())
            finally:
                try:
                    guard.close()
                finally:
                    terminal.update(guard=info["guard"],finished=time.time_ns())
                    terminal["hashes"]={n:sha(folder/n) for n in outputs
                                        if (folder/n).is_file()}
                    fr.publish(folder/"terminal.json",terminal)


def terminal(folder,scope,code):
    rec=wf.read(fyp_legacy.direct(folder/"terminal.json"))
    g=rec["guard"]
    require(rec["scope"]==scope==wf.read(fyp_legacy.direct(folder/"intent.json"))
            and rec["active"]==0 and rec["exit_code"]==code
            and scope["first_submit_ns"]<=rec["empty"]<=rec["finished"]<scope["deadline_ns"]
            and rec["reader"]!=rec["root"] and g["job_root_pid"]==rec["root"]
            and g["deadline_ns"]==scope["deadline_ns"] and g["state"]=="DISARMED"
            and g["receipt"]==wf.read(fyp_legacy.direct(folder/("guard-"+g["token"]+".json")))
            and all(g[k]==g["receipt"][k] for k in ("pid","token","deadline_ns","end_tick"))
            and g["receipt"]["reason"]=="DISARMED" and g["receipt"]["terminated"] is None
            and wf.read(fyp_legacy.direct(folder/"member.json"))==dict(pid=rec["reader"])
            ==wf.read(fyp_legacy.direct(folder/"reader.json")), "unconfirmed checkpoint reader")
    return rec


def mesh_retry(folder,scope,locks):
    """One separate read of the same files after the legacy mesh lookup failed."""
    def locked(path):
        locks.enter_context(windows_job.lock_input(fyp_legacy.direct(path)))
        return path
    previous=locked(folder/"terminal.json")
    rec=terminal(folder,scope,1)
    source=locked(folder/"source"/"NativeComsol.java")
    log=locked(folder/"reader.log")
    scripts=Path(__file__).resolve().parents[1]/"scripts"
    current=locked(scripts/"NativeComsol.java")
    reader=locked(scripts/"IndependentRead.java")
    require(not rec["hashes"] and not any(folder.glob("*.tsv"))
            and sha(source)==LEGACY_MESH_SOURCE and sha(current)!=LEGACY_MESH_SOURCE
            and b"ModelNodeDb.mesh(" in log.read_bytes() and b"ModelDb.mesh(" in log.read_bytes(),
            "not a cleared legacy mesh lookup failure")
    return dict(scope,previous_reader=rec["reader"],previous_terminal_sha256=sha(previous),
                previous_log_sha256=sha(log),previous_source_sha256=sha(source),
                mesh_source_sha256=sha(current),reader_source_sha256=sha(reader))


def review(folder,scope):
    rec=terminal(folder,scope,0)
    results=[]
    for name in ("checkpoint.tsv","saved.tsv"):
        path=fyp_legacy.direct(folder/name)
        with windows_job.lock_input(path):
            require(sha(path)==rec["hashes"][name],"changed checkpoint read")
            results.append(read_values(path))
    mismatch=differences(*results)
    return dict(scope,state="HOLD_RECONCILE",original_state="FAILED",reader=rec["reader"],
                folder=str(folder),checkpoint_read="DIFFERENT" if mismatch else "MATCHED_READS_ONLY",
                differences=mismatch,original_extraction="UNKNOWN",score="NOT_RUN",
                case_complete=False,physical_pass=False,retry_authorized=False)


def run(owner,receipt):
    row,=campaign.ledger_rows(owner.task)
    binding=scope(owner,row,receipt)
    def check():
        managed_job.check_open()
        require(managed_job.binding.get() is owner and not mw.expired(row)
                and campaign.ledger_rows(owner.task)==[row],"expired or changed checkpoint")
    check()
    mw.check_generation(row,mw.boot_marker())
    parent=Path(row["folder"])
    native=Path(row["ready"]["folder"])
    folder=parent/"checkpoint-read"
    require(native.parent==parent and parent.parent==owner.root/".paper2simu-local"
            and folder.resolve()==folder,"indirect checkpoint path")
    with ExitStack() as locks:
        for path in (parent/"terminal-c2.json",parent/"NativeRecipe.java",native/BEFORE,native/AFTER,
                     native/"native.log"):
            locks.enter_context(windows_job.lock_input(fyp_legacy.direct(path)))
        require(sha(native/AFTER)==binding["supplemental_model"] and not (native/AFTER).samefile(native/BEFORE)
                and sha(native/"native.log")==receipt["native_sha256"]["native.log"]
                and b"java.io.IOException: saved result differs: mesh_element_count" in
                (native/"native.log").read_bytes(),"unbound model or failure mode")
        corrective.failed_binding(owner.root,row)
        fyp_legacy.terminal(row,parent.parent,None,time.time_ns(),checkpoint_only=True)
        replay=version_comparison.compare(owner.task,wf.read(owner.task),owner.plan,False)
        require(replay["state"]=="REPLAY" and replay["native_state"]=="FAILED"
                and replay["new_submissions"]==0,"wrong comparison")
        check()
        if folder.exists() and wf.read(fyp_legacy.direct(folder/"terminal.json")).get("exit_code")==1:
            binding=mesh_retry(folder,binding,locks)
            folder=parent/"checkpoint-read-mesh"
            require(folder.resolve()==folder,"indirect mesh checkpoint path")
        if not folder.exists():
            collect(owner,row,binding,folder,native,check)
        check()
        return review(folder,binding)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt",type=Path)
    parser.add_argument("sha256")
    args=parser.parse_args()
    path=args.receipt.resolve(strict=True)
    with windows_job.lock_input(path):
        require(sha(path)==args.sha256,"different receipt")
        receipt=wf.read(path)
    with mw.enrolled(Path(os.environ["P2S_ENROLLMENT"]),os.environ["P2S_ENROLLMENT_SHA256"],
                     receipt["operation_id"]) as owner, standalone.exclusive():
        token=managed_job.binding.set(owner)
        try:
            print(json.dumps(run(owner,receipt),ensure_ascii=False,allow_nan=False))
        finally:
            managed_job.binding.reset(token)


if __name__=="__main__":
    main()
