"""Reopen one sealed MPH for a missing stationary CFL observation only."""
from contextlib import ExitStack
import math
import os
from pathlib import Path
import subprocess
import sys

from . import comsol_checkpoint as checkpoint, fyp_legacy, science_workflow as wf, windows_job
from .clinic_approval import sha
from .comsol_java import consistent
from .managed_job import require

SOURCE=Path(__file__).resolve().parents[1]/"scripts"/"SavedCfl.java"


def command(install,native):
    return [sys.executable,"-I","-B","-c","import sys;sys.path.insert(0,sys.argv[1]);"
            "from server.saved_cfl import worker;worker(*sys.argv[2:])",
            str(SOURCE.parent.parent),str(install),str(native)]


def worker(install,native):
    from scripts.check_comsol_java import java_environment,tools
    from . import fluent_round as fr
    root=Path(install)
    java=tools(root)
    api=root/"apiplugins"
    if not api.is_dir():
        api=root/"plugins"
    env=java_environment(root)
    scope=wf.read(Path("intent.json"))
    require(sha(SOURCE)==scope["reader_source"],"changed reader")
    classes=Path.cwd()/"classes"
    classes.mkdir()
    with Path("reader.log").open("xb") as log:
        subprocess.run([java/"javac.exe","-proc:none","-encoding","UTF-8","-cp",str(api/"*"),
                        "-d",classes,SOURCE],env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
        cmd=[java/"java.exe","-cp",str(classes)+os.pathsep+str(root/"plugins"/"*"),
             "SavedCfl",Path(native)/"model.mph",scope["solver"],scope["group"]]
        with subprocess.Popen(cmd,env=env,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW) as child:
            fr.publish(Path("reader.json"),dict(pid=child.pid))
            grant=fr.wait_for(Path("member.json"))
            require(grant==dict(pid=child.pid) and child.poll() is None,"reader not admitted")
            child.communicate(input=b"READ\n")
            require(child.returncode==0,"CFL reader failed")


def decode(raw,message,pid,trace):
    from .comsol_trace import parse
    header,settings,*lines=raw.decode("utf8").splitlines()
    reader,seq,s,g=header.split("\t")
    control,stol,term,factor,target=settings.split("\t")
    target=float(target)
    require(reader==str(pid) and seq and s==trace["solver"] and g==trace["group"]
            and term==trace["segterm"]=="tol" and control and lines
            and float(stol)==trace["stol"] and float(factor)==trace["ntolfact"]
            and math.isfinite(target) and target>0,"different saved solver controls")
    datasets={}
    for line in lines:
        tag,solution,key,number=line.split("\t")
        value=float(number)
        require(tag and tag not in datasets and solution==seq and key=="CFLCMP"
                and math.isfinite(value) and value>0 and all(consistent(value,x) for x in datasets.values()),
                "different saved CFL observations")
        datasets[tag]=value
    status="UNKNOWN"
    if message.strip():
        # Compare the whole outer history, not only the final nonlinear estimate.
        controls=f"{s} stol={stol}\n{s}.{g} segterm={term}\n{s}.{g} ntolfact={factor}\n".encode()
        observed=parse(message,controls*2,controls)
        require(observed["trace_sha256"]==trace["trace_sha256"],"different saved solver history")
        status="MATCH"
    return dict(solution=seq,datasets=datasets,CFLCMP=value,submincfl=target,control=control,
                settings_product=float(stol)*float(factor),outer_history=status,
                effective_tolerance="UNKNOWN",stop_reason="UNKNOWN",convergence="NOT_CERTIFIED")


def evidence(row,trace,*,owner=None,check=None):
    """Launch only from the enrolled supplement. Recheck the receipt without launching at selection."""
    parent=Path(row["folder"])
    native=Path(row["ready"]["folder"])
    model=native/"model.mph"
    folder=parent/"saved-cfl"
    require(trace and native.parent==parent and native==Path(row["readback"]["folder"])
            and folder.resolve()==folder and row["state"]=="CLOSED" and row["solver"]=="comsol"
            and row.get("workflow_owner") and "CFLCMP" not in row["readback"]["quantities"]
            and all(row[k]==trace[k] for k in ("terminal_sha256","operation_id","independent_sha256"))
            and trace["job"]==row["job_root_pid"],"different CFL source")
    with ExitStack() as locks:
        def lock(path):
            locks.enter_context(windows_job.lock_input(fyp_legacy.direct(path)))
            return path
        require(sha(lock(model))==row["readback"]["mph_sha256"],"changed original MPH")
        scope=dict(owner=row["workflow_owner"],operation=row["operation_id"],job=row["job_root_pid"],
                   terminal=row["terminal_sha256"],reader_hash=row["independent_sha256"],
                   first_submit_ns=row["first_submit_ns"],deadline_ns=row["deadline_ns"],
                   mph=row["readback"]["mph_sha256"],recipe=row["input_sha256"],
                   reader_source=sha(lock(SOURCE)),trace=wf.digest(trace),
                   solver=trace["solver"],group=trace["group"])
        if not folder.exists() and owner is not None:
            require(owner.key==scope["owner"] and parent.parent==owner.root/".paper2simu-local",
                    "foreign CFL owner")
            checkpoint.collect(owner,row,scope,folder,native,check,cfl=True)
        terminal=lock(folder/"terminal.json")
        rec=checkpoint.terminal(folder,scope,0)
        require(row["finished_ns"]<=rec["empty"] and rec["reader"] not in
                (row["independent_pid"],row["ready"]["java_pid"],row["job_root_pid"]),
                "not a subsequent independent reader")
        raw=[]
        for name in ("cfl.tsv","message.txt"):
            path=lock(folder/name)
            require(sha(path)==rec["hashes"][name],"changed CFL reader output")
            raw.append(path.read_bytes())
        return dict(decode(*raw,rec["reader"],trace),reader=rec["reader"],finished_ns=rec["finished"],
                    reader_terminal=sha(terminal),mph=scope["mph"],hashes=rec["hashes"])
