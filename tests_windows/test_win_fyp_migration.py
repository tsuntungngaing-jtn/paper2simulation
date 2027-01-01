"""Production MCP, Windows Job, SQLite and reader with synthetic Java and consultations."""
import tempfile
import pytest
from test_managed_workflow import CHILD, READER, m, fx, asyncio, sys
from test_fyp_migration import legacy, PATTERN, put, old, queue
from test_discovery import WALL, JAVA, EXPOSED, hypothesis
from test_case_revision import synthetic_stop
from server import discovery, java_study_stop, research_agent


@pytest.mark.parametrize("controls",[False,True,"reverted","lost","lost_pid","first","ACCEPT","HOLD","VETO",
                                     "cached-ACCEPT","cached-VETO","wrong-asset"])
def test_fyp_managed(tmp_path,monkeypatch,request,controls):
    cached=str(controls).startswith("cached-")
    if cached:
        controls=controls.split("-")[1]
    parent=tmp_path/"round"
    parent.mkdir()
    monkeypatch.setattr(tempfile,"tempdir",str(parent))
    t=fx.Loop()
    t.setUp()
    request.addfinalizer(t.doCleanups)
    root=t.f.root
    monkeypatch.setattr(tempfile,"tempdir",str(tmp_path))
    source=WALL+" Alternative net flux 9500 W/m2."
    (root/"paper.txt").write_text(source)
    t.doc.update(case_id="Re300",operation_id="new300",paper_file="paper.txt",target_figure="Figure A",
                 solver="comsol",inputs={},ordinary_recovery=True,
                 improvement=dict(trial_policy="response-v1",pivot_strategy="physics-discovery-v1"),
                 metrics=dict(bulk=dict(reference=105,unit="K",definition="mean",source="fixture")))
    t.doc["revision"]["stop_receipt"]="stop-drill/stop.json"
    if controls:
        t.doc["controls"]=[dict(key="segments",initial=24,upper=48,role="resolution",source="fixture mesh")]
        t.doc["improvement"].update(research_agent=True,max_revisions="until_deadline")
        if controls=="first":
            t.doc["improvement"].update(series_review=True,max_revisions="until_deadline")
    t.recipe.write_text(JAVA+("\ndouble segments=/*p2s:segments*/24;" if controls else ""))
    pending=controls in ("ACCEPT","HOLD","VETO","wrong-asset")
    if controls:
        import hashlib
        candidate=hashlib.sha256(t.recipe.read_bytes().replace(b"*/24;",b"*/48.0;")).hexdigest()
    if pending:
        t.doc.pop("controls")
        t.doc["improvement"]["diagnostic_proposals"]=[dict(key="segments",initial=24,hypothetical=48,
            sha256=candidate,factor="local_mesh",source="fixture mesh",scope="review after reopen",
            hypothesis="unresolved edge",alternative="flux definition",falsifier="peak increases")]
    t.f.write(dict(case_id="Re300",operation_id="new300",recipe="recipe.java",root=str(root)))
    t.proof["route"]=str(root)
    put(t.task,t.doc)
    def drill(*args,**kwargs):
        base,=m.lc.run(t.f.path,status=True)
        folder=root/"stop-drill"
        folder.mkdir()
        synthetic_stop(folder,base,t.proof)
        (folder/"proof.json").rename(folder/"stop.json")
    monkeypatch.setattr(java_study_stop,"ensure",drill)
    monkeypatch.setattr(m.standalone,"discover",lambda path:root)
    monkeypatch.setattr(m.standalone,"version",lambda path:(6,3,0,0))
    script=CHILD[:CHILD.index("v=float(")]+'''source=Path("NativeRecipe.java").read_text()
temp="115" if "(10[W/(m^2*K)])*(T-300[K])" in source else "131" if "9500[W/m^2]" in source else "130"
'''+CHILD[CHILD.index("sys.argv[2]="):]
    if controls=="reverted":
        # Synthetic scalar with the observed Re100 error shape, not a Darcy calculation.
        script=script.replace('else "130"', 'else "483.378" if "*/48.0;" in source else "477.939"')
        script=script.replace('else "131"', 'else "485"')
    elif controls:
        script=script.replace('else "130"', 'else "121.19" if "*/48.0;" in source else "121.2015"')
        if pending:
            script=script.replace('"121.19"', '"115"')
    cmd=[sys.executable,"-I","-B","-c",script,str(fx.fx.ROOT),
         fx.fx.JAVA.replace("mean_temperature_K","bulk"),READER.replace("mean_temperature_K","bulk")]
    monkeypatch.setattr(m.lc,"command",lambda mode:cmd)
    calls=[]
    numerical=[]
    def decide(ctx,end,**opts):
        if controls=="wrong-asset" and "diagnosis" in ctx:
            # A separate read-only diagnosis completes, without authorizing a trial.
            return {k:"inspect original measurement" for k in opts["schema"]["required"]}
        if "options" in ctx:
            assert list(ctx["options"])==[candidate]
            assert opts["schema"]["properties"]["asset"]["enum"]==[candidate]
            assert ctx["observations"]["quantities"]["bulk"]["reopened"]==121.2015 or controls=="reverted"
            numerical.append(ctx["role"])
            if ctx["role"]=="review":
                assert ctx["proposal"]["asset"]==candidate
                if controls=="wrong-asset":
                    if numerical.count("review")==1:
                        return dict(asset=ctx["observations"]["asset"],decision="ACCEPT",reason="private")
                    return dict(asset=candidate,decision="HOLD",reason="independent hold")
                return dict(asset=candidate,decision=controls if pending else "ACCEPT",reason="fixture review")
            return dict(asset=candidate,hypothesis="local mesh",alternative="heat source",
                        prediction="mean falls",falsifier="mean rises",evidence="fixture mesh",next_check="flux")
        assert ctx["readback"] and not ctx["declared"]
        if controls=="first":
            assert ctx["prior_cases"]==[] and ctx["frozen_controls"]==t.doc["controls"]
            assert ctx["source_checks"] and ctx["history"][1]["decision"]=="KEEP"
        if opts["schema"]==discovery.REVIEW:
            return dict(scope_matches=True,consistent=True,unfrozen=True,no_double_count=True,reason="fixture")
        proposal=hypothesis(False)
        calls.append(len(ctx["history"]))
        if controls=="reverted":
            assert ctx["anchor"]["segments"]==24 and ctx["history"][1]["decision"]=="REVERT"
        if len(calls)==1:
            proposal=dict(proposal,kind="boundary",parameters=[],mechanism="supply",
                          quote="Alternative net flux 9500 W/m2.",expected_value=120 if controls else 123.5,
                          changes=[dict(EXPOSED[0],value=9500)])
        else:
            assert ctx["history"][-1]["decision"]=="REVERT"
        return dict(diagnosis="missing mechanism",next_check="balance",trials=[proposal])
    monkeypatch.setattr(research_agent,"consult",decide)
    m.wf.run(t.task,False,True)
    def fixture_audit(task,pin):
        with monkeypatch.context() as patch:
            patch.setattr(old.windows_job,"process_identity",lambda pid:None)
            return old.audit(task,pin)
    monkeypatch.setattr(queue,"audit",fixture_audit)
    cases={}
    for pattern in PATTERN:
        name="Re"+str(pattern[0])
        folder=root if name=="Re300" else parent/name
        folder.mkdir(exist_ok=True)
        doc=dict(t.doc,case_id=name,operation_id="new"+str(pattern[0]))
        put(folder/t.task.name,doc)
        (folder/"paper.txt").write_text(source)
        if controls=="first":
            cases[folder.name]=dict(case_id=name,operation_id=doc["operation_id"],task=t.task.name,
                task_sha256=m.sha(folder/t.task.name),admission="first-managed-v1",never_submitted=True,
                reference=dict(case_id=name,source="fixture",metrics_sha256=m.wf.digest(doc["metrics"])))
            continue
        task,file=legacy(tmp_path/name,pattern,{k:v for k,v in doc.items() if k!="controls"},report_only=True,compiled=True)
        (task.parent/"paper.txt").write_text(source)
        cases[folder.name]=dict(case_id=name,operation_id=doc["operation_id"],task=t.task.name,
            task_sha256=m.sha(folder/t.task.name),legacy_task=str(task),legacy_task_sha256=m.sha(task),
            ledger_sha256=m.sha(file),reference=dict(case_id=name,source="fixture",metrics_sha256=m.wf.digest(doc["metrics"])))
    reg=parent/"fyp.json"
    selection=tmp_path/"selection.json"
    put(selection,dict(root=str(parent),authorized=True,authorization_ref="synthetic",host=m.socket.gethostname(),
                 round_id="fresh",paper="paper",paper_sha256=m.sha(root/"paper.txt"),
                 selected=[dict(case,directory=name) for name,case in cases.items()]))
    import pytest
    spec=m.wf.read(selection)
    with pytest.raises(ValueError,match="digest"):
        queue.prepare(selection,"0"*64)
    put(selection,dict(spec,authorized=False))
    with pytest.raises(ValueError,match="unbound"):
        queue.prepare(selection,m.sha(selection))
    put(selection,spec)
    if controls=="first":
        for bad in (dict(never_submitted=False),dict(ledger_sha256="c"*64),dict(admission="unknown")):
            put(selection,dict(spec,selected=[dict(spec["selected"][0],**bad)]))
            with pytest.raises(ValueError):
                queue.prepare(selection,m.sha(selection))
        put(selection,spec)
        storage=root/".paper2simu-local"
        storage.mkdir()
        with pytest.raises(ValueError,match="existing history"):
            queue.prepare(selection,m.sha(selection))
        storage.rmdir()
    assert queue.prepare(selection,m.sha(selection))==m.sha(reg)
    with pytest.raises(FileExistsError):
        queue.prepare(selection,m.sha(selection))
    changed=m.wf.read(reg)
    changed["cases"][root.name]["reference"]["metrics_sha256"]="0"*64
    with pytest.raises(ValueError,match="reference"):
        queue.validate(reg,changed)

    file=tmp_path/"host.json"
    if controls=="first":
        from scripts import managed_queue as driver
        auto=driver.register_selection(selection,m.sha(selection),drill=True)
        file,key,op=auto[-1][driver.head(*auto)]
        assert op=="new300" and len(auto[-1])==1
    else:
        key=m.prepare(t.task,file,drill=True)
    service=m.Service(file,key)
    request.addfinalizer(service.close)
    api=m.create(service)
    args=dict(operation_id="new300",enrollment_sha256=key)
    async def call(name):
        import json
        return json.loads((await api.call_tool(name,args))[0].text)
    before=asyncio.run(call("workflow_status"))
    assert before["state"]=="NO_MANAGED_REQUEST" and not before["case_complete"]
    if controls is True:
        # Command preparation failed before the Job constructor was entered.
        with monkeypatch.context() as pre:
            def reject(mode):
                raise FileNotFoundError("worker unavailable")
            pre.setattr(m.lc,"command",reject)
            assert asyncio.run(call("workflow_run"))["state"]=="QUEUED_ONLY"
            held=service.future.result(timeout=20)
            assert held["state"]=="HOLD_PREPARATION" and held["next_action"]=="RESOLVE_PREPARATION"
            assert held["observation"]["submissions"]==0 and held["control"]["deadline_ns"] is None
            row,=m.campaign.ledger_rows(t.task)
            assert row["launch_attempted"] is False
        service.disconnect()
        service=m.Service(file,key)
        request.addfinalizer(service.close)
        api=m.create(service)
    if controls in ("lost","lost_pid"):
        from contextlib import closing
        import sqlite3
        from scripts import managed_queue as runner
        from server import windows_job
        accepted=[]
        original=m.lc.run
        def lose(*args,**kwargs):
            if kwargs.get("status"):
                return original(*args,**kwargs)
            accepted.append(args)
            raise OSError("receipt lost after spawn")
        if controls=="lost":
            monkeypatch.setattr(m.lc,"run",lose)
        else:
            monkeypatch.setattr(windows_job,"OwnedJob",lose)
        spec=(reg,m.sha(reg),cases,{root.name:(file,key,"new300")})
        monkeypatch.setattr(runner,"selection",lambda _:spec)
        seen=[]
        async def invoke(profile,digest,operation):
            assert (profile,digest,operation)==spec[-1][root.name]
            await call("workflow_status")
            assert (await call("workflow_run"))["state"]=="QUEUED_ONLY"
            service.future.result(timeout=20)
            seen.append(await call("workflow_status"))
            return seen[-1]
        monkeypatch.setattr(runner,"invoke",invoke)
        assert asyncio.run(runner.supervise([],once=True))==3
        service.disconnect()
        service=m.Service(file,key)
        request.addfinalizer(service.close)
        api=m.create(service)
        assert asyncio.run(runner.supervise([],once=True))==3
        assert len(accepted)==1
        assert runner.head(*spec)==root.name
        with closing(sqlite3.connect(parent/".fyp.sqlite3")) as db:
            events=[m.wf.decode(e) for e, in db.execute("select event from journal order by rowid")]
        assert events[-1]["reserved"] and not events[-1]["complete"]
        assert events[-1]["missing"]=="receipt lost after spawn"
        assert list((root/".paper2simu-science").glob("*/submitted.json"))
        if controls=="lost_pid":
            row,=m.campaign.ledger_rows(t.task)
            assert row["launch_attempted"] is True and not row.get("job_root_pid")
        for response in seen:
            assert response["state"]=="HOLD_RECONCILE" and not response["case_complete"]
            assert response["next_action"]=="RECONCILE_ORIGINAL"
            assert not response.get("observation",{}).get("deadline_ns")
        return
    if cached:
        from server import implementation_controls
        with monkeypatch.context() as old_version:
            old_version.setattr(implementation_controls,"offered",lambda doc:doc.get("controls",[]))
            old_version.setattr(research_agent,"consult",lambda *a,**kw:dict(
                diagnosis="unbound mapping",next_check="saved definitions",trials=[]))
            assert asyncio.run(call("workflow_run"))["state"]=="QUEUED_ONLY"
            held=service.future.result(timeout=20)
            assert held["control"]["step"]=="HOLD_EVIDENCE",held
            assert held["request"]["correction"]["state"]=="NO_BOUND_TRIAL"
            parent,=m.campaign.ledger_rows(t.task)
            assert not numerical
        service.disconnect()
        service=m.Service(file,key)
        request.addfinalizer(service.close)
        api=m.create(service)
        available=asyncio.run(call("workflow_status"))
        assert available["next_action"]=="workflow_run",available
        assert available["request"]==held["request"] and not numerical
    assert asyncio.run(call("workflow_run"))["state"]=="QUEUED_ONLY"
    assert asyncio.run(call("workflow_run"))["state"]=="IN_PROGRESS"
    service.disconnect()  # observer EOF after acceptance does not cancel the Job
    result=service.future.result()
    print(result.get("state"),result.get("reason"),calls)
    if controls:
        assert numerical==["propose","review"],result
    if pending:
        rows=m.campaign.ledger_rows(t.task)
        assert len(rows)==(2 if controls=="ACCEPT" else 1),result
        if cached:
            assert parent==rows[0]
            archive,=(root/".paper2simu-science").glob("*/prior-*.json")
            assert m.wf.read(archive)==held["request"]
        assert len({r["deadline_ns"] for r in rows})==1
        assert len({r["first_submit_ns"] for r in rows})==1
        assert all(r["submissions"]==1 and r["independent_sha256"] and r["guard"]["state"]=="DISARMED"
                   and r["state"]=="CLOSED" and not r["active_at_close"] for r in rows)
        if controls=="ACCEPT":
            assert rows[1]["input_sha256"]==candidate and result["state"]=="CONDITIONAL_PASS"
        else:
            assert result["native"]["correction"]["state"]=="HOLD_AGENT_REVIEW"
        if controls=="wrong-asset":
            import json
            issue=json.loads(result["request"]["correction"]["reason"])
            assert issue==dict(error="unbound prepared response",role="review",field="asset",
                               code="UNKNOWN_ASSET",request=issue["request"])
            options,=(root/".paper2simu-science").glob("*/options-*.json")
            assert issue["request"]==m.sha(options)
            assert not list(options.parent.glob("review-*.json"))
            assert not list(options.parent.glob("prepared-*.json"))
            assert result["native"]["correction"]["next_review"]["research"]["state"]=="REVIEWED"
            assert result["control"]["step"]=="REDIAGNOSE"
        again=m.Service(file,key)
        request.addfinalizer(again.close)
        if controls=="wrong-asset":
            api=m.create(again)
            assert asyncio.run(call("workflow_run"))["state"]=="QUEUED_ONLY"
            resumed=again.future.result(timeout=20)
            assert resumed["native"]["correction"]["state"]=="HOLD_AGENT_REVIEW"
            assert numerical==["propose","review"]*2
            assert m.campaign.ledger_rows(t.task)==rows
            assert m.wf.read(options.parent/("review-"+issue["request"]+".json"))["review"]["decision"]=="HOLD"
            return
        again.work("new300")
        assert m.campaign.ledger_rows(t.task)==rows and numerical==["propose","review"]
        return
    assert result["state"]=="CONDITIONAL_PASS",(result.get("native"),result.get("case",{}).get("missing"))
    assert result["request"]["correction"]==result["native"]["correction"]
    assert result["remaining"]==["Re100","Re500","Re800","Re1000"] and not result["workflow_complete"]
    assert calls==([2,3] if controls else [1,2])
    assert result["request"]["entry"]=="mcp.workflow_run"
    assert result["control"]["case_complete"] and not result["scientific_pass"]
    if controls:
        assert result["native"]["correction"]["control_review"]["same_scores"]
        history=result["case"]["rounds"]
        if controls=="reverted":
            assert [float(t["scores"]["bulk"]["error"]) for t in history[:2]]==pytest.approx([3.5518,3.6036])
            assert [t["decision"] for t in history]==["KEEP","REVERT","REVERT","KEEP"]
            assert history[1]["selected_after"]==history[0]["asset"]==history[2]["selected_after"]
        else:
            assert float(history[0]["scores"]["bulk"]["error"])==pytest.approx(.1543)
        assert history[-1]["test_result"] and history[-2]["test_result"]
    assert [r["decision"] for r in result["case"]["rounds"]][-2:]==["REVERT","KEEP"]
    rows=m.campaign.ledger_rows(t.task)
    assert len(rows)==(4 if controls else 3) and all(r["independent_sha256"] for r in rows)
    assert len({r["first_submit_ns"] for r in rows})==1
    assert all(r["state"]=="CLOSED" and r["submissions"]==1 and
               r["exit_code"]==r["active_at_close"]==0 and r["guard"]["state"]=="DISARMED"
               for r in rows)
    if controls:
        from pathlib import Path
        recipes=[(Path(r["folder"])/"NativeRecipe.java").read_text() for r in rows]
        assert "*/48.0;" in recipes[1]
        if controls=="reverted":
            assert all("*/24;" in source for source in recipes[2:])
            assert "9500[W/m^2]" in recipes[2] and "(10[W/(m^2*K)])" in recipes[3]
        else:
            assert all("*/48.0;" in source for source in recipes[2:])
    assert len({r["deadline_ns"] for r in rows})==1
    if controls=="first":
        reopened=driver.register_selection(selection,m.sha(selection),drill=True)
        assert reopened[-1][root.name]==(file,key,op)
        recorded=[m.wf.read(p) for p in (parent/".fyp-runs").glob("p2s-*.json")]
        assert len(recorded)==len(rows)
        assert {p["cells"][6] for p in recorded}=={r["input_sha256"] for r in rows}
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(parent/".fyp.sqlite3")) as db:
        done={n:m.wf.decode(e) for n,e in db.execute("select name,event from journal order by rowid")}
    with pytest.raises(ValueError,match="unregistered"):
        queue.neighbors(parent,cases,"Re100",{})
    queue.neighbors(parent,cases,"Re100",done)
    again=m.Service(file,key)
    request.addfinalizer(again.close)
    api=m.create(again)
    restored=asyncio.run(call("workflow_status"))
    assert restored["state"]=="CONDITIONAL_PASS" and restored["case_complete"]
    assert restored["observation"]["submissions"]==len(rows)
    assert again.work("new300")["state"]=="HOLD_RECONCILE"
    assert m.campaign.ledger_rows(t.task)==rows
