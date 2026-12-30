"""Production MCP, Windows Job, SQLite and reader with synthetic Java and consultations."""
import tempfile
import pytest
from test_managed_workflow import CHILD, READER, m, fx, asyncio, sys
from test_fyp_migration import legacy, PATTERN, put, old, queue
from test_discovery import WALL, JAVA, EXPOSED, hypothesis
from test_case_revision import synthetic_stop
from server import discovery, java_study_stop, research_agent


def test_unsolved_probe_real_job_and_reopen(tmp_path,monkeypatch):
    """Windows locks, exclusive mutex, two owned processes, synthetic payload only."""
    import json, socket
    from server import rng_inspect as probe
    from test_rng_native import parameters
    source=tmp_path/"probe.json"
    source.write_text(json.dumps(dict(host=socket.gethostname(),action="INSPECT_UNSOLVED",
        authorization_ref="fixture",operation_id="probe",root=str(tmp_path),version=[6,3],
        parameters=parameters())))
    child="""import pathlib,sys
assert input()=='START'
f=pathlib.Path('unsolved.mph')
stage=sys.argv[1]
if stage=='build': f.write_bytes(b'unsolved')
assert f.read_bytes()==b'unsolved'
pathlib.Path(stage+'.txt').write_text('tree')
"""
    monkeypatch.setattr(probe,"compile_probe",lambda *args:[sys.executable,"-I","-S","-c",child])
    monkeypatch.setattr(probe.java,"compiler",lambda root:[source])
    monkeypatch.setattr(probe.standalone,"discover",lambda path:tmp_path)
    monkeypatch.setattr(probe.standalone,"version",lambda path:(6,3))
    monkeypatch.setattr(probe.standalone,"observe",lambda:dict(load=0,processes=[],freeKiB=10**8))
    result=probe.inspect(source,m.sha(source),tmp_path/"fresh")
    assert result["active_at_close"]==result["submissions"]==0
    assert set(result["workers"])=={"build","reopen"}
    assert result["state"]=="UNSOLVED_TREE_REOPENED"


@pytest.mark.parametrize("controls",[False,True,"reverted","lost","lost_pid","first","personal","held-out","no-reference","wall-veto","wall-trial","wall-probes"])
def test_fyp_managed(tmp_path,monkeypatch,request,controls):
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
    cmd=[sys.executable,"-I","-B","-c",script,str(fx.fx.ROOT),
         fx.fx.JAVA.replace("mean_temperature_K","bulk"),READER.replace("mean_temperature_K","bulk")]
    monkeypatch.setattr(m.lc,"command",lambda mode:cmd)
    calls=[]
    def decide(ctx,end,**opts):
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
    if controls in ("personal","held-out","no-reference","wall-veto","wall-trial","wall-probes"):
        import json
        from pathlib import Path
        from scripts import managed_queue
        routes={k:dict(unavailable=True,source="synthetic unsupported route")
                for k in ("comsol-equations","openfoam","fluent")}
        routes["sst"]=dict(scope=True,version=True,adapter=True,source="synthetic conversion")
        if controls in ("held-out","no-reference"):
            from server.rng_closure import render
            for key in ("revision","improvement","controls","ordinary_recovery"):
                t.doc.pop(key,None)
            routes["comsol-equations"]=dict(routes["sst"],benchmark={"mode":"held-out"})
            t.recipe.write_text(render("void build(Model m){/*p2s:rng-build*/} void verifyTree(Model m){/*p2s:rng-verify*/}"))
            t.doc["numerical_verification"]=dict(review="synthetic review",veto=False,
                signals=dict(wake=dict(unit="m/s",selection="plane",expression="u",window="steady")),
                held_out=dict(wake=dict(field="flow",method="reference",unit="m/s",window="steady",
                    definition="mean speed",reference_source="separate experiment",value=1,
                    independence="unscored profile",matching_conditions="fixture")))
            if controls=="no-reference":
                routes["comsol-equations"].pop("benchmark")
                t.doc["numerical_verification"].pop("held_out")
        if controls in ("wall-veto","wall-trial","wall-probes"):
            from server import rng_native
            from test_rng_native import reviewed
            from test_rng_research import channel,reply
            t.doc.pop("controls")
            if controls!="wall-probes":
                t.doc.pop("revision")
                t.doc.pop("ordinary_recovery")
            routes["comsol-equations"]=routes["sst"].copy()
            params=channel()
            trial=controls!="wall-veto"
            plan=t.doc["numerical_verification"]=reviewed(veto=not trial)
            if trial:
                params.update(wallLaw="composite",epsilonInlet="upstream-flux")
                plan["wall_model"].update(method="rng-composite",attached_high_re=False)
            if controls=="wall-probes":
                from test_rng_fields import evidence
                params,q,nodes,measurements,extrema,settings=evidence()
                plan.update(regime="steady incompressible heat transfer",equations=["mass","energy"],
                            conditions=dict(body=dict(role="response",unit="Pa",observed="pressBody")))
                # The synthetic JVM and its independent reader agree. Only a diagnostic probe fails.
                cmd[4]=script[:script.index("sys.argv[2]=")]+script[script.index("original=subprocess.Popen"):]
                values={k:v["reopened"] for k,v in q.items()}
                for name in ("backIn","backOut"):
                    values[name]=nodes["further"]["direct"][name]=0
                csv="quantity,computed,reopened\n"+"".join(f"{k},{v},{v}\n" for k,v in values.items())
                tsv="".join(f"{k}\t{v}\n" for k,v in values.items())
                cmd[-2]=cmd[-2].split('pathlib.Path("results.csv")')[0]+f"""
pathlib.Path("results.csv").write_text({csv!r})
pathlib.Path("progress.log").write_text('Warning: 无法计算探针“rngWallStrainminimum”。\\n',encoding='utf8')
pathlib.Path("rng-extrema.txt").write_text('% sweep rngWallStrainminimum (1/s)\\n1 NaN\\n')
print("P2S REOPENED "+key,flush=True)
"""
                cmd[-1]=READER.replace(r"mean_temperature_K\t300\n",repr(tsv)[1:-1])
                t.doc["metrics"]=dict(bulk=dict(key="pressBody",definition="body",unit="Pa",source="fixture"))
            plan["signals"]=rng_native.signals(params)
            t.recipe.write_text(rng_native.render(params))
            def consult(payload,end,**kw):
                calls.append(payload)
                if controls=="wall-probes":
                    return dict.fromkeys(kw["schema"]["required"],"inspect saved fields only")
                return reply()
            monkeypatch.setattr(research_agent,"consult",consult)
        t.doc["rng_routes"]=routes
        t.doc["metrics"]["bulk"]["reference"]=130
        put(t.task,t.doc)
        t.f.write(dict(case_id="Re300",operation_id="new300",recipe="recipe.java",root=str(root),
                       viscous="sst" if controls=="personal" else "rng-ke"))
        case=dict(directory=root.name,case_id="Re300",operation_id="new300",task=t.task.name,
                  task_sha256=m.sha(t.task),admission="first-managed-v1",never_submitted=True,
                  reference=dict(case_id="Re300",source="fixture",metrics_sha256=m.wf.digest(t.doc["metrics"])))
        selection=tmp_path/"selection.json"
        spec=dict(root=str(parent),authorized=True,authorization_ref="synthetic",host=m.socket.gethostname(),
                  governance="personal-v1",round_id="fresh",paper="paper",paper_sha256=m.sha(root/"paper.txt"),
                  selected=[case])
        put(selection,spec)
        def prepare():
            return queue.prepare(selection,m.sha(selection),profiles=tmp_path/"profiles",drill=True)
        pins=prepare()
        assert prepare()==pins and not m.campaign.ledger_rows(t.task)
        (filename,key),=pins
        file=Path(filename)
        assert managed_queue.selection(pins)[3][root.name][1]==key
        with pytest.raises(ValueError,match="changed personal"):
            m.prepare(t.task,file,personal=True,drill=False)
        assert m.sha(file)==key
        service=m.Service(file,key)
        request.addfinalizer(service.close)
        api=m.create(service)
        args=dict(operation_id="new300",enrollment_sha256=key)
        queued=asyncio.run(api.call_tool("workflow_run",args))
        assert json.loads(queued[0].text)["state"]=="QUEUED_ONLY"
        result=service.future.result()
        if controls=="wall-probes":
            assert result["state"]=="BLOCKED_REDIAGNOSE",result
            row,=m.campaign.ledger_rows(t.task)
            assert row["state"]=="CLOSED" and row["submissions"]==1
            assert not result["scientific_pass"] and not result["case_complete"]
            assert [c["role"] for c in calls]==["propose","review"]
            for c in calls:
                packet=c["diagnosis"]
                assert packet["mode"]=="READ_ONLY" and packet["execution_authorized"] is False
                verification=packet["verification"]
                assert verification["status"]=="NEEDS_EVIDENCE"
                body=verification["observations"]["pressBody"]
                assert body["reopened"]==values["pressBody"] and "dataset" in body["missing_context"]
                probes=verification["probe_diagnostics"]
                assert probes["warnings"] and probes["outer"]["nonfinite"]=={"rngWallStrainminimum":1}
                assert verification["native"]["warnings"] and verification["termination"]=="SOLVER_RETURNED"
                saved=packet["numerical_followup"]["saved_rng"]
                assert saved["execution_authorized"] is False and saved["asset"]==row["input_sha256"]
                assert saved["mph_sha256"]==row["readback"]["mph_sha256"]
                assert probes["sha256"]==saved["supplemental_logs"]
                for field in ("terminal_sha256","independent_sha256","independent_pid","first_submit_ns","deadline_ns"):
                    assert saved[field]==row[field]
            service.disconnect()
            def reconnect(fields=None,expected="BLOCKED_REDIAGNOSE"):
                resumed=m.Service(file,key,rng_fields=fields)
                try:
                    client=m.create(resumed)
                    def runtime():
                        status=asyncio.run(client.call_tool("workflow_status",dict(args,include_runtime=True)))
                        return json.loads(status[0].text)["runtime"]
                    before=runtime()
                    asyncio.run(client.call_tool("workflow_run",args))
                    answer=resumed.future.result()
                    assert answer["state"]==expected,answer
                    if expected=="BLOCKED_REDIAGNOSE":
                        from server import numerical_verification
                        held=(rng_native.render.__code__.co_consts,numerical_verification.assess.__code__.co_consts)
                        assert runtime()==before
                        del held
                    assert m.campaign.ledger_rows(t.task)==[row]
                    assert m.sha(file)==key and m.sha(t.task)==case["task_sha256"]
                finally:
                    resumed.disconnect()
            reconnect()
            assert len(calls)==2
            # Reuse the real immutable request, answer and independent reader in the synthetic job.
            from server.revision_assets import record_path
            from hashlib import sha256
            from zipfile import ZipFile
            archive=tmp_path/"fields.zip"
            folder=root/".paper2simu-science"/m.wf.digest(saved["identity"][:2])[:24]
            answer_file,=folder.glob("next-review-answer-*.json")
            review=answer_file.stem.removeprefix("next-review-answer-")
            records=[record_path(p) for p in (answer_file,folder/("next-review-"+review+".json"))]
            ref={k:row[k] for k in ("operation_id","terminal_sha256","input_sha256","plan_sha256",
                 "job_root_pid","independent_pid","independent_sha256","submissions","exit_code","active_at_close",
                 "first_submit_ns","deadline_ns","finished_ns")}
            ref.update(review_key=review,answer=m.wf.read(records[0]),task_sha256=m.sha(t.task),
                       enrollment_sha256=key,experiment=saved["experiment"],mph_sha256=saved["mph_sha256"],
                       record_hashes={p.name:m.sha(p) for p in records})
            for prefix in ("field","adj"):
                measurements[prefix+str(row["job_root_pid"])]=measurements.pop(prefix+"99")
            files={name+".json":m.wf.encode(v).encode() for name,v in (
                ("bindings",nodes),("fields",measurements),("individual-probes",extrema),
                ("settings",settings),("review-receipt",ref))}
            reader=Path(row["ready"]["folder"])/"independent.tsv"
            files["independent.tsv"]=reader.read_bytes()
            with ZipFile(archive,"w") as z:
                for name,data in files.items():
                    z.writestr(name,data)
                z.writestr("SHA256SUMS","".join(sha256(v).hexdigest()+"  "+k+"\n" for k,v in files.items()))
            pin=[str(archive),m.sha(archive)]
            reconnect(pin)
            assert [c["role"] for c in calls[2:]]==["propose","review"]
            for c in calls[2:]:
                packet=c["diagnosis"]
                supplement=packet["numerical_followup"]["saved_rng"]
                assert supplement["field_evidence"]["observations"]["balance"]["body"]["dp_pa"]==4
                assert supplement["field_evidence"]["prior_review"]==review
                assert packet["mode"]=="READ_ONLY" and packet["execution_authorized"] is False
                assert supplement["execution_authorized"] is False
                assert packet["verification"]["status"]=="NEEDS_EVIDENCE"
                assert supplement["deadline_ns"]==row["deadline_ns"]
            reconnect(pin)
            reconnect()
            assert len(calls)==4
            # Alter only the synthetic fixture after the review. Cached conclusions cannot bypass audit.
            reader.write_text(reader.read_text().replace("pressBody\t0","pressBody\t2"))
            reconnect(pin,"HOLD_RECONCILE")
            assert len(calls)==4
            return
        if controls=="wall-veto":
            assert result["state"]=="HOLD_PREPARATION" and not result["case_complete"],result
            proposal=result["native"]["correction"]
            assert proposal["research_summary"]==reply() and len(calls)==1
            assert proposal["changes"]==dict(wallLaw="composite",epsilonInlet="upstream-flux")
            assert proposal["execution_authorized"] is False
            assert not m.campaign.ledger_rows(t.task) and not list((root/".paper2simu-science").glob("*/submitted.json"))
            assert m.sha(file)==key
            return
        if controls=="wall-trial":
            row,=m.campaign.ledger_rows(t.task)
            assert row["state"]=="CLOSED" and row["submissions"]==1
            assert row["deadline_ns"]-row["first_submit_ns"]==14400*10**9
            assert not result["scientific_pass"] and not result["case_complete"]
            return
        if controls in ("held-out","no-reference"):
            assert result["state"]=="BLOCKED_REDIAGNOSE",result
            assert not result["scientific_pass"] and not result["case_complete"]
            verification=result["case"]["verification"]
            assert verification["paper_scores"]["bulk"]["status"]=="PASS"
            if controls=="held-out":
                assert verification["checks"]["held_out/wake"]["status"]=="NEEDS_EVIDENCE"
            else:
                assert "held_out/wake" not in verification["checks"]
        else:
            assert result["state"]=="CONDITIONAL_PASS",result
            assert result["scientific_pass"] and not result["direct_reproduction_pass"]
        with pytest.raises(ValueError,match="existing history"):
            prepare()
        row,=m.campaign.ledger_rows(t.task)
        assert row["submissions"]==1 and row["active_at_close"]==0
        return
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
    assert queue.prepare(selection,m.sha(selection))==m.sha(reg)
    changed=m.wf.read(reg)
    changed["cases"][root.name]["reference"]["metrics_sha256"]="0"*64
    with pytest.raises(ValueError,match="reference"):
        queue.validate(reg,changed)

    file=tmp_path/"host.json"
    key=m.prepare(t.task,file,drill=True)
    service=m.Service(file,key)
    request.addfinalizer(service.close)
    api=m.create(service)
    args=dict(operation_id="new300",enrollment_sha256=key)
    async def call(name,**kw):
        import json
        return json.loads((await api.call_tool(name,dict(args,**kw)))[0].text)
    before=asyncio.run(call("workflow_status"))
    assert before["state"]=="NO_MANAGED_REQUEST" and not before["case_complete"]
    identified=asyncio.run(call("workflow_status",include_runtime=True))
    assert "runtime" not in before and identified.pop("runtime")==m.runtime_identity()
    assert identified["state"]==before["state"]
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
    assert asyncio.run(call("workflow_run"))["state"]=="QUEUED_ONLY"
    assert asyncio.run(call("workflow_run"))["state"]=="IN_PROGRESS"
    service.disconnect()  # observer EOF after acceptance does not cancel the Job
    result=service.future.result()
    print(result.get("state"),result.get("reason"),calls)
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
