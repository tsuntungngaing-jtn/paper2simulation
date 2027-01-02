"""Offline synthetic log fragments, sealed review and two simulated research roles."""
from contextlib import nullcontext
import hashlib
import json
import sys
import time
from types import SimpleNamespace

import pytest

from server import campaign, comsol_trace as trace, managed_job, managed_workflow as mw
from server import prepared_review as pr, research_agent, science_workflow as wf, windows_job


SETTINGS=b"sample s1 stol=0.001\nsample s1.se1 segterm=tol\nsample s1.se1 ntolfact=1\n"


def block(i):
    return (f"分离式求解器迭代 {i}。\n   1  0.047  0.5  0.047   3  3  3  180\n"
            "分离组误差估计\n5.7e-07, 0.00012\n伪时间步进 CFL 比率：\n1  \n").encode()


@pytest.mark.parametrize("progress",[b"",block(2),block(1)*2,block(1)+block(3),block(1)[:-4],
                         block(1).replace(b"0.00012",b"NaN"),block(1)+block(2).replace(b", 0.00012",b"")])
def test_reject_ambiguous_traces(progress):
    with pytest.raises(ValueError):
        trace.parse(progress,SETTINGS*2,SETTINGS)


@pytest.mark.parametrize("fault",["none","comparison","formal","saved-cfl","context","other-experiment","other-fyp","log","reader","task","owner","approval","expiry","other-job"])
def test_bound_comsol_trace(tmp_path,monkeypatch,capsys,fault):
    def store(path,raw):
        path.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()
    root=tmp_path.resolve()
    if fault=="saved-cfl":
        root=root/".paper2simu-local"/"job"
        root.mkdir(parents=True)
    native=root/"java"
    native.mkdir()
    clock=time.time_ns()
    end=clock+100*10**9
    task=root/"task.json"
    doc=dict(metrics={},revision=dict(authorized=True),improvement=dict(
        trial_policy="response-v1",research_agent=True))
    pin=store(task,wf.encode(doc).encode())
    field="seg_submincfl" if fault=="saved-cfl" else "x"
    logs={name:store((root if name=="NativeRecipe.java" else native)/name,raw) for name,raw in {
        "independent.tsv":f"8\n{field}\t1\n".encode(),"progress.log":block(1)+block(2),
        "independent.log":SETTINGS,"native.log":SETTINGS*2,"NativeRecipe.java":b"fixture"}.items()}
    asset=logs["NativeRecipe.java"]
    qty={field:dict(computed=1.,reopened=1.)}
    row=dict(operation_id="op",state="CLOSED",job_root_pid=5,independent_pid=8,
        terminal_sha256="terminal",independent_sha256=logs["independent.tsv"],folder=str(root),
        workflow_owner="key",first_submit_ns=end-14400*10**9,deadline_ns=end,
        watch_end_tick=time.perf_counter_ns()+100*10**9,submissions=1,solver="comsol",input_sha256=asset,
        exit_code=0,active_at_close=0,readback=dict(folder=str(native),quantities=qty),
        ready=dict(java_pid=7,folder=str(native)))
    owner=SimpleNamespace(task=task,folder=root,key="key",cfg=dict(action="RUN_AND_REVIEW",fyp_sha256="fyp"),
                          check=lambda a,b:None)
    monkeypatch.setattr(windows_job,"lock_input",lambda _:nullcontext())
    monkeypatch.setattr(campaign,"ledger_rows",lambda _:[row])
    monkeypatch.setattr(mw,"boot_marker",lambda:dict(started_ns=1))
    monkeypatch.setattr(mw,"expired",lambda _:fault=="expiry")
    evidence=dict(asset=asset,operation_id="op",independent_sha256=row["independent_sha256"],
                  quantities=qty,terminal_sha256="terminal")
    trial=dict(asset=asset,decision="VERIFY",elapsed_s=2,selected_after=None,
               events=dict(termination="SOLVER_RETURNED",reopen="VERIFIED",actual_iterations=None))
    history=[trial]
    calls=[]
    def ask(payload,until,**kw):
        calls.append(payload["role"])
        query=payload.get("diagnosis",payload)
        if len(calls)>2:
            assert query["attempts"][0]["actual_iterations"]==2
            assert query["attempts"][0]["termination"]=="SOLVER_RETURNED"
            assert query["solver_trace"]["last"]["estimates"]==[5.7e-7,.00012]
            assert query["solver_trace"]["convergence"]=="NOT_CERTIFIED"
            assert query["solver_trace"]["hashes"]==logs
        answer={k:k for k in kw["schema"]["required"]}
        if "asset" in answer:
            answer["asset"]="candidate"
        if "decision" in answer:
            answer["decision"]="HOLD"
        return answer
    monkeypatch.setattr(research_agent,"consult",ask)
    def select(contract):
        return pr.select(root,doc,contract,row,history,[(False,False,1,0,"candidate")],
                         {"candidate":(0,dict(source="paper"),None)},{},native=evidence)
    # Original HOLD predates the parser.
    with monkeypatch.context() as m:
        if fault!="context":
            m.setattr(trace,"add_trace",lambda *_:None)
        old=select("old")
    key=old["request"]
    review=root/("review-"+key+".json")
    frozen={p:p.read_bytes() for p in root.glob("*.json")}
    receipt=dict(binding=dict(operation="op",recipe_sha256=asset,fyp_sha256="fyp",task_sha256=pin),
        case_event=dict(row),logs=dict(hashes=logs),sent=dict(request=key),saved=dict(asset="candidate"),
        review_record_sha256=hashlib.sha256(review.read_bytes()).hexdigest())
    if fault in ("comparison","other-experiment","other-fyp"):
        owner.cfg["comparison_fyp_sha256"]=owner.cfg.pop("fyp_sha256")
        owner.plan=dict(experiment_id="run")
        receipt["binding"]["experiment_id"]="another" if fault=="other-experiment" else "run"
        if fault=="other-fyp": receipt["binding"]["fyp_sha256"]="other"
    if fault=="log": store(native/"progress.log",block(1))
    if fault=="reader": store(native/"independent.tsv",b"17\nx\t1\n")
    if fault=="task": receipt["binding"]["task_sha256"]="other"
    if fault=="owner": row["workflow_owner"]="other"
    if fault=="approval": receipt["review_record_sha256"]="other"
    if fault=="other-job": receipt["case_event"]["job_root_pid"]=17
    token=managed_job.binding.set(owner)
    try:
        if fault=="context":
            row["guard"]=dict(job_root_pid=5,deadline_ns=end,state="DISARMED",receipt=dict(reason="DISARMED"))
            receipt["stop_context"]=True
            result=trace.supplement(owner,receipt,reconsider=True)
            assert not result["execution_authorized"]
            fresh=select("old")
            packet=wf.read(root/("options-"+fresh["request"]+".json"))
            context=packet["reconsideration"]["stop_context"]
            assert context["outer"][-1]==packet["solver_trace"]["last"]
            assert len(context["outer"])==2 and context["stop_reason"]=="UNKNOWN"
            assert context["guard"]=="DISARMED"
            assert context["convergence"]=="NOT_CERTIFIED"
            assert fresh["review"]["decision"]=="HOLD" and calls==["propose","review"]*2
            assert select("old")==fresh
            with pytest.raises(ValueError,match="no new bound evidence"):
                trace.verify_evidence(row,packet,dict(packet["reconsideration"],prior_request=fresh["request"]))
            context["outer"][0]["cfl"]=2
            with pytest.raises(ValueError):
                trace.verify_evidence(row,wf.read(root/("options-"+key+".json")),packet["reconsideration"])
        elif fault=="saved-cfl":
            from server import comsol_checkpoint as checkpoint
            owner.root=root.parent.parent
            row["finished_ns"]=time.time_ns()-1
            row["readback"]["mph_sha256"]=store(native/"model.mph",b"model")
            # Compile/launch is simulated. Exercise the real guarded terminal and receipt consumers.
            reads=[]
            def collect(owner,row,scope,folder,native,check,*,cfl):
                assert cfl
                check()
                reads.append(scope)
                folder.mkdir()
                def emit(name,data):
                    store(folder/name,wf.encode(data).encode())
                emit("intent.json",scope)
                emit("reader.json",dict(pid=11))
                emit("member.json",dict(pid=11))
                guard=dict(pid=12,token="test",deadline_ns=end,end_tick=row["watch_end_tick"])
                ack=dict(guard,reason="DISARMED",terminated=None)
                emit("guard-test.json",ack)
                hashes={"message.txt":store(folder/"message.txt",block(1)+block(2)),
                    "cfl.tsv":store(folder/"cfl.tsv",b"11\tsol1\ts1\tse1\nstat\t0.001\ttol\t1\t1\n"
                        b"first\tsol1\tCFLCMP\t10000\nsecond\tsol1\tCFLCMP\t10000\n")}
                emit("terminal.json",dict(scope=scope,root=10,reader=11,exit_code=0,active=0,
                    empty=time.time_ns(),finished=time.time_ns(),hashes=hashes,
                    guard=dict(guard,job_root_pid=10,state="DISARMED",receipt=ack)))
            monkeypatch.setattr(checkpoint,"collect",collect)
            # The original held packet did not yet contain a trace.
            receipt.update(contrasts=[dict(op="ratio",names=["CFLCMP",field])])
            for _ in range(2):
                assert trace.supplement(owner,receipt,reconsider=True)["new_submissions"]==0
            assert len(reads)==1
            fresh=select("old")
            packet=wf.read(root/("options-"+fresh["request"]+".json"))
            extra=packet["reconsideration"]["saved_cfl"]
            assert extra["outer_history"]=="MATCH" and extra["stop_reason"]=="UNKNOWN"
            assert extra["CFLCMP"]==10000 and extra["convergence"]=="NOT_CERTIFIED"
            assert calls==["propose","review"]*2 and select("old")==fresh
            assert fresh["review"]["decision"]=="HOLD" and "CFLCMP" not in qty
            for file in (native/"model.mph",root/"saved-cfl"/"cfl.tsv",root/"saved-cfl"/"message.txt"):
                before=file.read_bytes()
                file.write_bytes(b"other")
                with pytest.raises(ValueError):
                    trace.verify_evidence(row,wf.read(root/("options-"+key+".json")),packet["reconsideration"])
                file.write_bytes(before)
        elif fault=="formal":
            # A diagnostic second opinion remains read-only until explicitly offered.
            assert trace.supplement(owner,receipt)["execution_authorized"] is False
            assert select("old")==old
            assert not trace.supplement(owner,receipt,reconsider=True)["execution_authorized"]
            assert pr.receipt(root,"old",[])==old
            fresh=select("old")
            assert fresh["request"]!=key and fresh["review"]["decision"]=="HOLD"
            assert select("old")==fresh
            assert calls==["propose","review"]*3
            with pytest.raises(ValueError):
                trace.supplement(owner,receipt,reconsider=True)
        elif fault in ("none","comparison"):
            from server import standalone
            path=root/"redacted.json"
            checksum=store(path,wf.encode(receipt).encode())
            def enrolled(file,key,operation):
                assert file==root/"profile" and key==owner.key and operation=="op"
                return nullcontext(owner)
            monkeypatch.setattr(mw,"enrolled",enrolled)
            monkeypatch.setattr(standalone,"exclusive",nullcontext)
            monkeypatch.setenv("P2S_ENROLLMENT",str(root/"profile"))
            monkeypatch.setenv("P2S_ENROLLMENT_SHA256",owner.key)
            monkeypatch.setattr(sys,"argv",["server.comsol_trace",str(path),checksum])
            trace.main()
            result=json.loads(capsys.readouterr().out)
            assert result==trace.supplement(owner,receipt)
            assert result["new_submissions"]==0 and not result["execution_authorized"]
            assert calls==["propose","review"]*2
            assert select("old")==old
            assert select("fresh")["review"]["decision"]=="HOLD"
            assert calls==["propose","review"]*3
        else:
            with pytest.raises(ValueError):
                trace.supplement(owner,receipt)
            assert calls==["propose","review"]
        assert trial["events"]["actual_iterations"] is None
        assert all(k.read_bytes()==v for k,v in frozen.items())
    finally:
        managed_job.binding.reset(token)


def test_subsequent_reader_checks_dataset_trace_and_identity():
    from server.saved_cfl import decode
    history=block(1)+block(2)
    t=trace.parse(history,SETTINGS*2,SETTINGS)
    raw=(b"11\tsol1\ts1\tse1\nstat\t0.001\ttol\t1\t10000\n"
         b"first\tsol1\tCFLCMP\t10000\nsecond\tsol1\tCFLCMP\t10000\n")
    assert decode(raw,b"",11,t)["outer_history"]=="UNKNOWN"
    for data,message,pid in [(raw,history,10),(raw,block(1),11),
                             (raw.replace(b"second\tsol1",b"second\tsol2"),history,11),
                             (raw.replace(b"second",b"first"),history,11),
                             (raw.replace(b"0.001",b"0.01"),history,11),
                             (raw.replace(b"CFLCMP",b"other"),history,11),
                             (raw.replace(b"CFLCMP\t10000",b"CFLCMP\tNaN"),history,11),
                             (raw.replace(b"CFLCMP\t10000",b"CFLCMP\t100",1),history,11)]:
        with pytest.raises(ValueError):
            decode(data,message,pid,t)
