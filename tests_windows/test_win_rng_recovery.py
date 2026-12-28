"""Actual MCP/Windows Job/SQLite path. Synthetic vendor, reader and reviewers only."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

import pytest
from server import c3_research, java_study_stop, managed_job, rng_native
from test_case_revision import synthetic_stop
from test_discovery import WALL
from test_fyp_migration import put, queue
from test_managed_workflow import CHILD, DRILL, READER, m, fx
from test_rng_native import reviewed
from test_rng_research import channel, reply


@pytest.mark.parametrize("mode", ["legacy","current","veto","changed","no-drill","failure",
                                  "omitted","omitted-veto","omitted-no-drill","omitted-zero","denied"])
def test_managed_rng_failed_baseline(tmp_path, monkeypatch, request, mode):
    legacy, veto = mode=="legacy", mode in ("veto","omitted-veto")
    supplement = mode.startswith("omitted") or mode=="denied"
    parent = tmp_path / "round"
    parent.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(parent))
    t = fx.Loop()
    t.setUp()
    request.addfinalizer(t.doCleanups)
    root = t.f.root
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    (root / "paper.txt").write_text(WALL)
    params = dict(channel(), wallLaw="composite", epsilonInlet="upstream-flux")
    plan = reviewed()
    plan["wall_model"].update(method="rng-composite", attached_high_re=False)
    plan["signals"] = rng_native.signals(params)
    t.doc.update(case_id="channel", operation_id="recover", paper_file="paper.txt", target_figure="Figure A",
                 inputs={}, solver="comsol", ordinary_recovery=True, numerical_verification=plan,
                 rng_routes={"comsol-equations": dict(scope=True, version=True, adapter=True, source="fixture")},
                 improvement=dict(trial_policy="response-v1", pivot_strategy="physics-discovery-v1",
                                  research_agent=True, max_revisions="until_deadline"),
                 metrics=dict(bulk=dict(reference=300, unit="K", definition="mean", source="fixture")))
    t.doc["revision"]["stop_receipt"] = "stop-drill/stop.json"
    if mode=="denied":
        t.doc["revision"]["authorized"] = False
    elif supplement:
        del t.doc["revision"]
        del t.doc["ordinary_recovery"]
        if mode=="omitted-zero":
            t.doc["improvement"]["max_revisions"]=0
    t.recipe.write_text(rng_native.render(params))
    t.f.write(dict(case_id="channel", operation_id="recover", recipe=t.recipe.name, root=str(root), viscous="rng-ke"))
    t.proof["route"] = str(root)
    put(t.task, t.doc)

    def drill(task):
        base, = m.campaign.ledger_rows(task)
        managed_job.check_drill(task, base)
        assert not veto and any("intervention" in c for c in calls)
        folder = root / "stop-drill"
        folder.mkdir()
        synthetic_stop(folder, base, t.proof)
        (folder / "proof.json").rename(folder / "stop.json")

    calls = []

    def consult(payload, end, **kwargs):
        calls.append(payload)
        if "role" in payload:
            return {k:"inspect the native trace" for k in kwargs["schema"]["required"]}
        return dict(reply(), verdict="HOLD" if veto else "MATCH")

    monkeypatch.setattr(c3_research.r4.agent, "consult", consult)
    monkeypatch.setattr(m, "boot_marker", lambda: dict(record=7, started_ns=1))
    if mode!="omitted":
        monkeypatch.setattr(java_study_stop, "ensure", drill)
    monkeypatch.setattr(m.standalone, "discover", lambda path: root)
    monkeypatch.setattr(m.standalone, "version", lambda path: (6, 3, 0, 0))
    script = CHILD[:CHILD.index("v=float(")] + '''
source=Path("NativeRecipe.java").read_text()
if "NativeComsol.configureStationary" not in source:
    sys.argv[2]=sys.argv[2].split('if mode=="failure":')[0]+"""
pathlib.Path("progress.log").write_text("Iter SolEst Damping Stepsize #Res #Jac #Sol LinErr LinRes")
print("Exception: Division by zero comp1.rngSe /comp1.rngK",file=sys.stderr)
sys.exit(1)
"""
''' + CHILD[CHILD.index("original=subprocess.Popen"):]
    if mode=="failure":
        script=script.replace('if "NativeComsol.configureStationary" not in source:', 'if True:')
    cmd = [sys.executable, "-I", "-B", "-c", script, str(fx.fx.ROOT),
           fx.fx.JAVA.replace("mean_temperature_K", "bulk"), READER.replace("mean_temperature_K", "bulk")]
    monkeypatch.setattr(m.lc, "command", lambda action: cmd if action=="independent" else
                        [sys._base_executable, "-I", "-c", DRILL])
    case = dict(directory=root.name, case_id="channel", operation_id="recover", task=t.task.name,
                task_sha256=m.sha(t.task), admission="first-managed-v1", never_submitted=True,
                reference=dict(case_id="channel", source="fixture", metrics_sha256=m.wf.digest(t.doc["metrics"])))
    selection = tmp_path / "selection.json"
    put(selection, dict(root=str(parent), authorized=True, authorization_ref="synthetic", host=m.socket.gethostname(),
                        governance="personal-v1", round_id="fresh", paper="paper", paper_sha256=m.sha(root/"paper.txt"),
                        selected=[case]))
    (filename, pin), = queue.prepare(selection, m.sha(selection), profiles=tmp_path / "profiles",
                                     drill=not supplement and mode!="no-drill")
    profile = Path(filename)

    def connect(**options):
        service = m.Service(profile, pin, **options)
        request.addfinalizer(service.close)
        api = m.create(service)

        async def call(name):
            args = dict(operation_id="recover", enrollment_sha256=pin)
            return json.loads((await api.call_tool(name, args))[0].text)
        return service, call

    service, call = connect()
    assert asyncio.run(call("workflow_status"))["state"] == "NO_MANAGED_REQUEST"
    if mode=="omitted":
        fresh, run=connect(rng_recovery=("0"*64,"1"*64,"synthetic"),rng_stop_drill=True)
        assert asyncio.run(run("workflow_run"))["state"]=="QUEUED_ONLY"
        assert fresh.future.result(timeout=60)["state"]=="HOLD_RECONCILE"
        fresh.disconnect()
        assert not m.campaign.ledger_rows(t.task)
    observe = queue.observe

    def old_observe(owner, rows):
        if rows and rows[0]["state"] == "FAILED":
            raise ValueError("HOLD_RECOVER_NUMERICS: verify failed Job before recovery")
        return observe(owner, rows)

    with monkeypatch.context() as old:
        if legacy:
            old.setattr(queue, "observe", old_observe)
        assert asyncio.run(call("workflow_run"))["state"] == "QUEUED_ONLY"
        result = service.future.result(timeout=60)
    rows = m.campaign.ledger_rows(t.task)
    assert rows and rows[0]["state"] == "FAILED", result
    base = rows[0]
    assert base["exit_code"] != 0 and base["active_at_close"] == 0 and base["submissions"] == 1
    assert base["guard"]["state"] == "DISARMED" and not base.get("independent_sha256")
    if legacy:
        assert "HOLD_RECOVER_NUMERICS" in result.get("reason", ""), result
    else:
        assert result["state"] == "RECOVER_NUMERICS", (result.get("state"), result.get("reason"), result.get("failure"))
    java = Path(base["ready"]["folder"])
    assert "Division by zero comp1.rngSe /comp1.rngK" in (java / "native.log").read_text()
    assert not (java / "model.mph").exists()
    if mode=="changed":
        (java/"native.log").write_text("unrelated license error")
    service.disconnect()
    options = {}
    if supplement:
        original, run = connect()
        assert asyncio.run(run("workflow_run"))["state"] == "QUEUED_ONLY"
        missing = original.future.result(timeout=60)
        original.disconnect()
        assert missing["native"]["reason"] == missing["control"]["reason"] == "NO_REVISION_GRANT"
        assert missing["request"]["correction"] is None and m.campaign.ledger_rows(t.task)==[base]
        assert not calls and not (root/"stop-drill").exists()
        assert m.wf.read(profile)["allow_stop_drill"] is False
        terminal = base["terminal_sha256"]
        candidate = sha256(rng_native.render(dict(params,stationary="coupled")).encode()).hexdigest()
        options = dict(rng_recovery=(terminal,candidate,"synthetic"), rng_stop_drill=mode!="omitted-no-drill")
        if mode=="omitted":
            for bad in [(terminal,candidate,"other"), (terminal,"0"*64,"synthetic"), ("0"*64,candidate,"synthetic")]:
                blocked, run = connect(rng_recovery=bad, rng_stop_drill=True)
                assert asyncio.run(run("workflow_run"))["state"] == "QUEUED_ONLY"
                refused = blocked.future.result(timeout=60)
                blocked.disconnect()
                assert refused["state"] in ("HOLD_RECONCILE","RECOVER_NUMERICS"), refused
                assert m.campaign.ledger_rows(t.task) == [base] and not calls and not (root/"stop-drill").exists()
    service, call = connect(**options)
    observed = asyncio.run(call("workflow_status"))
    assert not observed["case_complete"] and not result.get("scientific_pass"), result
    assert asyncio.run(call("workflow_run"))["state"] == "QUEUED_ONLY"
    again = service.future.result(timeout=60)
    rows = m.campaign.ledger_rows(t.task)
    assert rows[0] == base and m.sha(profile) == pin and m.sha(t.task) == case["task_sha256"]
    if mode in ("denied","omitted-no-drill","omitted-zero"):
        assert len(rows)==1 and not (root/"stop-drill").exists() and not again["case_complete"]
        if mode=="denied":
            assert not calls and again["state"] in ("HOLD_RECONCILE","RECOVER_NUMERICS")
        elif mode=="omitted-zero":
            assert not calls and again["control"]["reason"]=="BUDGET_EXHAUSTED"
        else:
            assert any("intervention" in c for c in calls)
            assert again["control"]["reason"]=="STOP_DRILL_NOT_ENROLLED"
        return
    if mode in ("changed","no-drill"):
        assert not calls and len(rows)==1 and not (root/"stop-drill").exists()
        if mode=="changed":
            assert "no native RNG source division failure" in again["reason"]
        else:
            assert again["control"]["reason"]=="STOP_DRILL_NOT_ENROLLED"
        return
    assert calls and len(rows) == (1 if veto else 2), (again.get("state"), again.get("reason"), again.get("failure"))
    service.disconnect()
    service, call = connect(**options)
    replay = asyncio.run(call("workflow_status"))
    assert replay["observation"]["submissions"] == len(rows), replay
    assert asyncio.run(call("workflow_run"))["state"] == "QUEUED_ONLY"
    resumed = service.future.result(timeout=60)
    assert m.campaign.ledger_rows(t.task) == rows
    assert resumed["state"] != "HOLD_RECONCILE", (resumed.get("reason"), resumed.get("failure"))
    assert len([c for c in calls if "intervention" in c])==1
    if veto:
        assert again["request"]["correction"]["state"] == "HOLD_AGENT_REVIEW"
        assert not (root/"stop-drill").exists()
        return
    child = rows[1]
    if supplement:
        assert child["input_sha256"] == candidate
        proof=m.wf.read(root/"stop-drill"/"stop.json")
        assert proof["exit_code"]==124 and proof["active_at_close"]==0
        assert proof["fixture"]["job_root_pid"]!=base["job_root_pid"]
        assert proof["first_submit_ns"]==base["first_submit_ns"]
    follow=again["request"]["correction"]
    assert follow["history"][0]["decision"]=="INVALID" and not follow["history"][0]["scores"]
    assert follow["research_summary"]["candidate"]==child["input_sha256"]
    assert follow["next_review"]["research"]["state"]=="REVIEWED"
    if mode=="failure":
        assert child["state"]=="FAILED" and follow["history"][1]["decision"]=="INVALID"
        assert not again["scientific_pass"] and not again["case_complete"]
        return
    assert child["state"] == "CLOSED" and child["independent_sha256"]
    assert child["first_submit_ns"] == base["first_submit_ns"]
    assert child["deadline_ns"] == base["deadline_ns"] == base["first_submit_ns"] + 14400 * 10**9
    assert child["workflow_owner"] == base["workflow_owner"] == pin
    assert child["submissions"] == 1 and child["active_at_close"] == 0 and child["guard"]["state"] == "DISARMED"
    assert rng_native.verify((Path(child["folder"]) / "NativeRecipe.java").read_text()) == dict(params, stationary="coupled")
    assert not again["scientific_pass"] and not again["case_complete"]
