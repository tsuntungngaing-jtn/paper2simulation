"""MCP and Windows Job integration with synthetic COMSOL processes and review data."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

import pytest

from server import c3_research, java_study_stop, managed_job, rng_native, rng_research
from test_discovery import WALL
from test_fyp_migration import put, queue
from test_managed_workflow import CHILD, READER, m, fx
from test_rng_native import reviewed
from test_rng_research import channel, reply


@pytest.mark.parametrize("mode", ["first", "veto", "tamper", "candidate", "authority", "foreign", "late",
                                  "failure","experiment-veto","decision","metric","physical","interrupted"])
def test_coupled_first_managed(tmp_path, monkeypatch, request, mode):
    parent = tmp_path / "round"
    parent.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(parent))
    t = fx.Loop()
    t.setUp()
    request.addfinalizer(t.doCleanups)
    root = t.f.root
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    (root / "paper.txt").write_text(WALL)
    params = dict(channel(), postR=.001, wallLaw="composite", epsilonInlet="upstream-flux")
    params["postProbe"] = rng_research._probe(params)
    amended = dict(params, stationary="coupled")
    source = rng_native.render(amended).encode()
    candidate = sha256(source).hexdigest()
    validation = reviewed()
    validation["wall_model"].update(method="rng-composite", attached_high_re=False)
    validation["signals"] = rng_native.signals(params)
    if mode=="experiment-veto":
        validation["experiments"]={candidate:dict(veto=True)}
    t.doc.update(case_id="duct", operation_id="first", paper_file="paper.txt", target_figure="Figure A",
                 inputs={}, solver="comsol", numerical_verification=validation,
                 rng_routes={"comsol-equations": dict(scope=True, version=True, adapter=True, source="fixture")},
                 improvement=dict(trial_policy="response-v1", pivot_strategy="physics-discovery-v1",
                                  research_agent=True, max_revisions="until_deadline"),
                 metrics=dict(bulk=dict(reference=300, unit="K", definition="mean", source="fixture")))
    del t.doc["revision"]
    t.recipe.write_bytes(rng_native.render(params).encode())
    t.f.write(dict(case_id="duct", operation_id="first", recipe=t.recipe.name, root=str(root), viscous="rng-ke"))
    put(t.task, t.doc)
    monkeypatch.setattr(m, "boot_marker", lambda: dict(record=7, started_ns=1))
    monkeypatch.setattr(m.standalone, "discover", lambda path: root)
    monkeypatch.setattr(m.standalone, "version", lambda path: (6, 3, 0, 0))
    monkeypatch.setattr(java_study_stop, "ensure", lambda *a: pytest.fail("unexpected stop drill"))

    def consult(payload, end, **kwargs):
        if "role" in payload:
            return {k:"inspect the native trace" for k in kwargs["schema"]["required"]}
        return reply()

    monkeypatch.setattr(c3_research.r4.agent, "consult", consult)
    # Keep the managed Java worker and its independent READ-only child.
    script = CHILD[:CHILD.index("v=float(")] + CHILD[CHILD.index("original=subprocess.Popen"):]
    if mode=="failure":
        script=script.replace("original=subprocess.Popen",
            '''sys.argv[2]=sys.argv[2].split('if mode=="failure":')[0]+"\\nraise SystemExit(1)\\n"
original=subprocess.Popen''')
    cmd = [sys.executable, "-I", "-B", "-c", script, str(fx.fx.ROOT),
           fx.fx.JAVA.replace("mean_temperature_K", "bulk"), READER.replace("mean_temperature_K", "bulk")]
    launches = []

    def command(action):
        assert action == "independent"
        launches.append(action)
        return cmd

    monkeypatch.setattr(m.lc, "command", command)
    case = dict(directory=root.name, case_id="duct", operation_id="first", task=t.task.name,
                task_sha256=m.sha(t.task), admission="first-managed-v1", never_submitted=True,
                reference=dict(case_id="duct", source="fixture", metrics_sha256=m.wf.digest(t.doc["metrics"])))
    selection = tmp_path / "selection.json"
    put(selection, dict(root=str(parent), authorized=True, authorization_ref="synthetic", host=m.socket.gethostname(),
                        governance="personal-v1", round_id="fresh", paper="paper", paper_sha256=m.sha(root/"paper.txt"),
                        selected=[case]))
    (filename, pin), = queue.prepare(selection, m.sha(selection), profiles=tmp_path / "profiles", drill=False)
    profile = Path(filename)
    cfg = m.wf.read(profile)
    assert not cfg["allow_stop_drill"]
    frozen = {root / name:digest for name, digest in cfg["artifacts"].items()}
    frozen.update({parent/"fyp.json":cfg["fyp_sha256"], profile:pin})
    review = tmp_path / "review.json"
    put(review, dict(operation="other" if mode=="foreign" else "first", task_sha256=m.sha(t.task),
                     state="HOLD", submissions=0, first_submit_ns=None, deadline_ns=None, native_run=False,
                     profile_and_artifacts_match=True, compile_exit=0,
                     delta={"rngGap":1} if mode=="physical" else {"stationary":"coupled"},
                     original={"NativeRecipe.java":m.sha(t.recipe)}, candidate={"NativeRecipe.java":candidate},
                     original_signals_unchanged=True, metrics=["changed"] if mode=="metric" else list(t.doc["metrics"]),
                     added=sorted(rng_native.signals(amended).keys()-validation["signals"].keys()),
                     independent_review=dict(identity="independent fixture", execution_authorized=False,
                         status="VETO" if mode=="veto" else "CONDITIONAL",
                         scope="conditional first trial of the coupled candidate only", checks="check Q/Z scales")))
    stamp = m.sha(review)
    options = ("0"*64 if mode=="candidate" else candidate, str(review), stamp,
               "other" if mode=="authority" else "synthetic", "" if mode=="decision" else "user-message-id")
    if mode=="tamper":
        review.write_bytes(review.read_bytes()+b" ")

    def invoke(binding):
        service = m.Service(profile, pin, rng_first=binding)
        api = m.create(service)
        async def call(name):
            args = dict(operation_id="first", enrollment_sha256=pin)
            return json.loads((await api.call_tool(name, args))[0].text)
        try:
            observed = asyncio.run(call("workflow_status"))
            assert asyncio.run(call("workflow_run"))["state"] == "QUEUED_ONLY"
            return observed, service.future.result(timeout=60)
        finally:
            service.disconnect()

    if mode=="interrupted":
        build,=root.rglob("build.json")
        (build.parent/"rng-first-review.json").write_bytes(review.read_bytes())
        assert invoke(None)[1]["state"]=="HOLD_RECONCILE"
        assert not launches and not m.campaign.ledger_rows(t.task)
        return
    if mode=="late":
        # An unrelated ordinary first launch in this synthetic registration
        # cannot later acquire a different first input.
        invoke(None)
        old, = m.campaign.ledger_rows(t.task)
        assert old["input_sha256"] == m.sha(t.recipe)
    observed, result = invoke(options)
    rows = m.campaign.ledger_rows(t.task)
    assert all(m.sha(p)==digest for p,digest in frozen.items())
    assert not (root/"stop-drill").exists()
    if mode=="failure":
        base,=rows
        assert base["state"]=="FAILED" and base["submissions"]==1 and base["active_at_close"]==0
        assert base["guard"]["state"]=="DISARMED" and base["input_sha256"]==candidate
        assert result["state"]=="RECOVER_NUMERICS" and not result["scientific_pass"], result
        assert invoke(options)[1]["state"]=="RECOVER_NUMERICS"
        assert launches==["independent"] and m.campaign.ledger_rows(t.task)==rows
        return
    if mode!="first":
        assert result["state"]=="HOLD_RECONCILE", result
        assert rows == ([old] if mode=="late" else [])
        assert len(launches) == int(mode=="late")
        return

    assert observed["state"]=="NO_MANAGED_REQUEST"
    assert len(rows)==1, result
    base = rows[0]
    assert base["state"]=="CLOSED" and base["exit_code"]==base["active_at_close"]==0
    assert base["guard"]["state"]=="DISARMED" and base["submissions"]==1
    assert base["deadline_ns"]==base["first_submit_ns"]+14400*10**9
    assert base["workflow_owner"]==pin and not base.get("revision_of")
    assert base["input_sha256"]==candidate and (Path(base["folder"])/"NativeRecipe.java").read_bytes()==source
    assert base["independent_sha256"]==managed_job.verify_reader(base)
    assert not result.get("scientific_pass") and result["state"]!="HOLD_RECONCILE", result
    submitted, = root.rglob("submitted.json")
    snapshot = m.wf.read(submitted)
    assert snapshot["asset_sha256"]==candidate and m.sha(submitted)==base["science_snapshot_sha256"]
    receipt = snapshot["rng_first"]
    assert receipt["original"]==m.sha(t.recipe) and receipt["candidate"]==candidate
    assert receipt["owner"]==pin and receipt["task_sha256"]==case["task_sha256"]
    assert receipt["review_sha256"]==stamp and receipt["decision_ref"]=="user-message-id"
    status, resumed = invoke(options)
    assert status["observation"]["submissions"]==1
    assert resumed["state"]!="HOLD_RECONCILE", resumed
    assert invoke(None)[1]["state"]=="HOLD_RECONCILE"
    assert launches==["independent"] and m.campaign.ledger_rows(t.task)==rows
    assert all(m.sha(p)==digest for p,digest in frozen.items())
