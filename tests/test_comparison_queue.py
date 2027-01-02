"""Synthetic comparison registrations. The native MCP verifier is exercised separately."""
import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

import pytest

from scripts import managed_queue as runner
from server import local_cases, science_workflow as wf


def register(parent, name):
    root=parent/(".paper2simu-comparisons")/name
    root.mkdir(parents=True)
    task=dict(paper="paper",case_id=name,operation_id="op-"+name)
    (root/"task.json").write_text(json.dumps(task))
    file=root/"fyp.json"
    file.write_text(json.dumps(dict(paper="paper",cases={"task.json":task})))
    cfg=dict(task,root=str(root),task="task.json",comparison_fyp_sha256=runner.sha(file))
    path=parent/(name+".profile")
    path.write_text(json.dumps(cfg))
    return path,runner.sha(path)


def finish(entry, action="PASS", *, job_state="CLOSED"):
    profile,key=entry
    task=wf.read(profile)
    root=Path(task["root"])
    end=1+local_cases.FOUR_HOURS_NS
    row=dict(wf.read(root/"task.json"),workflow_owner=key,first_submit_ns=1,deadline_ns=end,
             state=job_state,active_at_close=0)
    event=dict(complete=True,physical_pass=action=="PASS",action=action,owner=key,
               operation=row["operation_id"],terminal=row["state"],first_submit_ns=1,deadline_ns=end)
    if action=="PASS":
        event["ledger"]=wf.digest([row])
    native=root/".paper2simu-local"
    native.mkdir()
    with closing(sqlite3.connect(native/"cases.sqlite3")) as db,db:
        db.execute("CREATE TABLE cases(paper,id,op,data)")
        db.execute("INSERT INTO cases VALUES(?,?,?,?)",(*local_cases.identity(row),wf.encode(row)))
    frozen=wf.read(root/"fyp.json")
    with closing(sqlite3.connect(root/".fyp.sqlite3")) as db,db:
        db.execute("CREATE TABLE journal(pin,name,event)")
        db.execute("INSERT INTO journal VALUES(?,?,?)",
                   (wf.digest([list(frozen["cases"]),frozen]),"task.json",wf.encode(event)))
    return dict(state=action,case_complete=True,workflow_complete=True,scientific_pass=event["physical_pass"],
                request=dict(enrollment=key,state=action,ledger=wf.digest([row])))


def test_separate_registrations_reconnect_and_stop(tmp_path,monkeypatch):
    # Same task filename, independent frozen profiles. Host order is deliberately nonalphabetic.
    profiles=[register(tmp_path,name) for name in ("z","a","y")]
    sealed={}
    calls=[]
    disconnected=True
    async def invoke(profile,digest,op,*,status_only=False):
        nonlocal disconnected
        if op in sealed:
            return sealed[op]
        if status_only:
            return dict(state="NO_MANAGED_REQUEST",case_complete=False)
        calls.append(op)
        sealed[op]=finish((profile,digest),"EXPIRED_UNMET" if op=="op-z" else "PASS")
        if disconnected:
            disconnected=False
            raise ConnectionError("lost observer after durable commit")
        return sealed[op]
    monkeypatch.setattr(runner,"invoke",invoke)
    with pytest.raises(ConnectionError):
        asyncio.run(runner.supervise(profiles))
    observed=asyncio.run(runner.observe_queue(profiles))
    assert observed["head"]=="a" and not observed["execution_performed"]
    assert not observed["cases"]["z"]["scientific_pass"] and calls==["op-z"]
    assert asyncio.run(runner.supervise(profiles))==0
    assert asyncio.run(runner.supervise(profiles))==0
    assert asyncio.run(runner.observe_queue(profiles))["head"] is None
    assert calls==["op-z","op-a","op-y"]


@pytest.mark.parametrize("change",["case_only","workflow_only","missing_request","foreign_ledger",
                                  "wrong_operation","wrong_commit","unconfirmed_timeout","uncommitted","legacy"])
def test_no_successor_without_both_closures(tmp_path,monkeypatch,change):
    profiles=[register(tmp_path,name) for name in ("first","next")]
    if change=="legacy":
        result=dict(state="LEGACY_NONOVERLAP_ONLY",job_root_pid=43256,case_complete=False)
    elif change=="uncommitted":
        result=dict(state="PASS",case_complete=True,workflow_complete=True)
    elif change=="unconfirmed_timeout":
        result=finish(profiles[0],"EXPIRED_UNMET",job_state="TIMEOUT")
    else:
        result=finish(profiles[0])
        if change=="case_only":
            result["workflow_complete"]=False
        if change=="workflow_only":
            result["case_complete"]=False
        if change=="missing_request":
            result.pop("request")
        if change=="foreign_ledger":
            result["request"]["ledger"]="foreign"
        if change in ("wrong_operation","wrong_commit"):
            root=Path(wf.read(profiles[0][0])["root"])
            with closing(sqlite3.connect(root/".fyp.sqlite3")) as db,db:
                event=wf.decode(db.execute("SELECT event FROM journal").fetchone()[0])
                event["operation" if change=="wrong_operation" else "ledger"]="foreign"
                db.execute("UPDATE journal SET event=?",(wf.encode(event),))
    async def invoke(profile,digest,op):
        assert op=="op-first"
        return result
    monkeypatch.setattr(runner,"invoke",invoke)
    assert asyncio.run(runner.supervise(profiles))==3


@pytest.mark.parametrize("step",["HOLD_EVIDENCE","REDIAGNOSE","HOLD_BUDGET","RECOVER_RESEARCH_TOOL"])
def test_wait_for_changed_evidence_or_actual_deadline(tmp_path,monkeypatch,step):
    profiles=[register(tmp_path,name) for name in ("first","next")]
    end=1+local_cases.FOUR_HOURS_NS
    tick=SimpleNamespace(now=end-130*10**9,token="before")
    monkeypatch.setattr(runner,"time",SimpleNamespace(time_ns=lambda:tick.now))
    monkeypatch.setattr(runner.progress,"evidence_key",lambda path:tick.token)
    calls=[]
    async def sleep(seconds):
        tick.now+=round(seconds*10**9)
        tick.token="reviewed"
    async def invoke(profile,digest,op):
        calls.append((op,tick.now))
        if op=="op-first" and tick.now<end:
            return dict(state="BLOCKED_REDIAGNOSE",request=dict(evidence_key=tick.token,
                        control=dict(step=step,deadline_ns=end,case_complete=False)))
        return finish((profile,digest),"EXPIRED_UNMET" if op=="op-first" else "PASS")
    monkeypatch.setattr(runner.asyncio,"sleep",sleep)
    monkeypatch.setattr(runner,"invoke",invoke)
    assert asyncio.run(runner.supervise(profiles[:1],once=True))==3
    assert calls==[("op-first",tick.now)]
    calls.clear()
    assert asyncio.run(runner.supervise(profiles))==0
    expected=[("op-first",end-130*10**9)]
    expected.append(("op-first",end-70*10**9))
    assert calls==expected+[("op-first",end),("op-next",end)]


@pytest.mark.parametrize("successor",[False,True])
def test_pending_reviewer_waits_without_retry_until_original_expiry(tmp_path,monkeypatch,successor):
    profiles=[register(tmp_path,"first")]
    if successor:
        profiles.append(register(tmp_path,"next"))
    end=1+local_cases.FOUR_HOURS_NS
    tick=SimpleNamespace(now=end-130*10**9)
    monkeypatch.setattr(runner,"time",SimpleNamespace(time_ns=lambda:tick.now))
    calls=[]
    sealed={}
    async def sleep(seconds):
        tick.now+=round(seconds*10**9)
    async def invoke(profile,digest,op,*,status_only=False):
        if op in sealed:
            return sealed[op]
        assert not status_only
        calls.append((op,tick.now))
        if tick.now<end:
            return dict(state="BLOCKED_REDIAGNOSE",
                        control=dict(step="RECOVER_RESEARCH_TOOL",deadline_ns=end,case_complete=False))
        sealed[op]=finish((profile,digest),"EXPIRED_UNMET" if op=="op-first" else "PASS")
        return sealed[op]
    monkeypatch.setattr(runner.asyncio,"sleep",sleep)
    monkeypatch.setattr(runner,"invoke",invoke)
    assert asyncio.run(runner.supervise(profiles))==0
    assert asyncio.run(runner.supervise(profiles))==0
    expected=[("op-first",end-130*10**9),("op-first",end)]
    assert calls==expected+([("op-next",end)] if successor else [])
    assert not sealed["op-first"]["scientific_pass"]


@pytest.mark.parametrize("step",["REDIAGNOSE","RECOVER_RESEARCH_TOOL","REOPEN_COUNTER"])
def test_stale_expiry_does_not_spin_or_skip(tmp_path,monkeypatch,step):
    profiles=[register(tmp_path,name) for name in ("first","next")]
    calls=[]
    async def invoke(profile,digest,op):
        calls.append(op)
        assert len(calls)==1
        return dict(state="BLOCKED_REDIAGNOSE",control=dict(step=step,deadline_ns=1))
    monkeypatch.setattr(runner,"invoke",invoke)
    assert asyncio.run(runner.supervise(profiles))==3
    assert calls==["op-first"]


def test_counter_reentry_then_unmet_handoff(tmp_path,monkeypatch):
    profiles=[register(tmp_path,name) for name in ("first","next")]
    end=1+local_cases.FOUR_HOURS_NS
    tick=SimpleNamespace(now=end-10**9)
    monkeypatch.setattr(runner,"time",SimpleNamespace(time_ns=lambda:tick.now))
    calls=[]
    async def sleep(seconds):
        tick.now+=round(seconds*10**9)
    async def invoke(profile,digest,op):
        calls.append((op,tick.now))
        if tick.now<end:
            assert len(calls)<=2 and op=="op-first"
            return dict(state="BLOCKED_REDIAGNOSE",
                        control=dict(step="REOPEN_COUNTER" if len(calls)==1 else "REDIAGNOSE",deadline_ns=end))
        return finish((profile,digest),"EXPIRED_UNMET" if op=="op-first" else "PASS")
    monkeypatch.setattr(runner.asyncio,"sleep",sleep)
    monkeypatch.setattr(runner,"invoke",invoke)
    assert asyncio.run(runner.supervise(profiles))==0
    assert calls==[("op-first",end-10**9)]*2+[("op-first",end),("op-next",end)]


def test_mixed_or_changed_profiles(tmp_path):
    first=register(tmp_path,"first")
    second=register(tmp_path,"next")
    with pytest.raises(ValueError,match="duplicate"):
        asyncio.run(runner.supervise([first,first]))
    with pytest.raises(ValueError,match="changed host"):
        asyncio.run(runner.supervise([first,(second[0],first[1])]))
    second[0].write_text(json.dumps(dict(fyp_sha256="ordinary")))
    with pytest.raises(ValueError,match="mixed"):
        asyncio.run(runner.supervise([first,(second[0],runner.sha(second[0]))]))


def test_no_new_launch_before_an_already_reserved_successor(tmp_path,monkeypatch):
    profiles=[register(tmp_path,name) for name in ("first","next")]
    finish(profiles[1])
    async def invoke(profile,digest,op,*,status_only=False):
        assert status_only and op=="op-first"
        return dict(state="NO_MANAGED_REQUEST",case_complete=False)
    monkeypatch.setattr(runner,"invoke",invoke)
    assert asyncio.run(runner.supervise(profiles))==3


def test_isolated_release_does_not_wake_current_wait(tmp_path,monkeypatch):
    profile,key=register(tmp_path,"first")
    current=tmp_path/"old"
    current.mkdir()
    monkeypatch.setattr(runner.progress,"__file__",str(current/"server"/"workflow_progress.py"))
    (current/"RELEASE_MANIFEST.json").write_text("old")
    end=1+local_cases.FOUR_HOURS_NS
    tick=SimpleNamespace(now=end-90*10**9)
    monkeypatch.setattr(runner,"time",SimpleNamespace(time_ns=lambda:tick.now))
    calls=[]
    async def invoke(*entry):
        calls.append(tick.now)
        if tick.now>=end:
            return finish((profile,key),"EXPIRED_UNMET")
        return dict(state="BLOCKED_REDIAGNOSE",control=dict(step="REDIAGNOSE",deadline_ns=end))
    async def sleep(seconds):
        (tmp_path/"RELEASE_MANIFEST.json").write_text("new")
        tick.now+=round(seconds*10**9)
    monkeypatch.setattr(runner,"invoke",invoke)
    monkeypatch.setattr(runner.asyncio,"sleep",sleep)
    assert asyncio.run(runner.supervise([(profile,key)]))==0
    assert calls==[end-90*10**9,end]


@pytest.mark.skipif(runner.os.name!="nt",reason="Windows session-local semaphore")
def test_idle_comparison_yield_cli(tmp_path,monkeypatch,capsys):
    import subprocess,sys,time
    first=register(tmp_path,"first")
    other=register(tmp_path,"other")
    end=time.time_ns()+local_cases.FOUR_HOURS_NS
    calls=[]
    token=None
    def send(entry):
        return subprocess.run([sys.executable,"-B",runner.__file__,"--handoff",*entry,token],
                              capture_output=True,timeout=30,encoding="utf8",errors="replace")
    async def invoke(*entry):
        calls.append(entry)
        assert len(calls)==1
        return dict(state="BLOCKED_REDIAGNOSE",control=dict(step="REDIAGNOSE",deadline_ns=end))
    async def sleep(seconds):
        nonlocal token
        assert token is None
        token=json.loads(capsys.readouterr().out.splitlines()[-1])["handoff"]
        assert send(other).returncode!=0
        assert send((first[0],other[1])).returncode!=0
        request=send(first)
        assert request.returncode==0,request.stderr
        assert json.loads(request.stdout)["state"]=="HANDOFF_REQUESTED"
        assert send(first).returncode!=0
    monkeypatch.setattr(runner,"invoke",invoke)
    monkeypatch.setattr(runner.asyncio,"sleep",sleep)
    assert asyncio.run(runner.supervise([first,other]))==3
    ack=json.loads(capsys.readouterr().out.splitlines()[-1])
    assert ack["state"]=="WAIT_RELEASED" and ack["deadline_ns"]==end and ack["operation"]=="op-first"
    assert len(calls)==1 and send(first).returncode!=0 and runner.sha(first[0])==first[1]
    assert not list(tmp_path.rglob("*.sqlite3"))


@pytest.mark.skipif(runner.os.name!="nt",reason="Windows session-local semaphore")
def test_pending_handoff_cannot_displace_expiry(tmp_path,monkeypatch,capsys):
    first=register(tmp_path,"first")
    end=1+local_cases.FOUR_HOURS_NS
    tick=SimpleNamespace(now=end-10**9)
    monkeypatch.setattr(runner,"time",SimpleNamespace(time_ns=lambda:tick.now))
    calls=[]
    async def invoke(*entry):
        calls.append(tick.now)
        if tick.now>=end:
            return finish(first,"EXPIRED_UNMET")
        return dict(state="BLOCKED_REDIAGNOSE",control=dict(step="HOLD_EVIDENCE",deadline_ns=end))
    async def sleep(seconds):
        token=json.loads(capsys.readouterr().out.splitlines()[-1])["handoff"]
        runner.request_handoff(*first,token)
        tick.now=end
        with pytest.raises(ValueError,match="expired wait"):
            runner.request_handoff(*first,token)
    monkeypatch.setattr(runner,"invoke",invoke)
    monkeypatch.setattr(runner.asyncio,"sleep",sleep)
    assert asyncio.run(runner.supervise([first]))==0
    assert calls==[end-10**9,end] and "WAIT_RELEASED" not in capsys.readouterr().out
