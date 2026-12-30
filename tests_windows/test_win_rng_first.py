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
from test_managed_workflow import CHILD, DRILL, READER, m, fx
from test_rng_native import reviewed
from test_rng_research import channel, reply


_NEWTON_LOG = """RNG step ss3 [comp1_rngZ, comp1_rngQ] hnlin
RNG scale comp1_rngQ manual 1
RNG scale comp1_rngZ manual 1
特征: 稳态求解器 1 (sol1/s1)
找不到解。
在 系数形式偏微分方程 2:
达到最大牛顿迭代次数。
返回的解不收敛。
"""
_PROGRESS = """系数形式偏微分方程 2
Iter SolEst ResEst Damping Stepsize #Res #Jac #Sol LinErr LinRes
1 9.4 1000 0.0001000 9.4 3 1 2 1e-14 3e-12
2 1.2 30 0.02 2 4 2 4 1e-14 3e-12
3 0.1 2 0.4 0.15 5 3 6 1e-14 3e-12
"""


@pytest.mark.parametrize("mode", ["first", "extended-first", "veto", "tamper", "candidate", "authority", "foreign", "late",
                                  "failure","experiment-veto","decision","metric","physical","interrupted",
                                  "newton","newton-veto","newton-mismatch","newton-no-drill","newton-failure",
                                  "newton-expired","newton-chain","newton-extended","newton-chain-hold","newton-chain-long",
                                  "newton-extended+revision","newton-chain-long+revision",
                                  "newton-mismatch+revision","newton-extended+denied"])
def test_coupled_first_managed(tmp_path, monkeypatch, request, mode):
    mode, _, revision = mode.partition("+")
    newton = mode.startswith("newton")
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
    delta = dict(stationary="extend",subiterations=20) if mode=="extended-first" else dict(stationary="extend",subiterations=3) if mode=="newton-extended" else dict(stationary="coupled")
    amended = dict(params, **delta)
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
    if revision:
        t.doc["revision"]=dict(authorized=revision=="revision",reason="Existing numerical correction",
                               stop_receipt="stop-drill/stop.json")
    else:
        del t.doc["revision"]
    t.recipe.write_bytes(rng_native.render(params).encode())
    t.f.write(dict(case_id="duct", operation_id="first", recipe=t.recipe.name, root=str(root), viscous="rng-ke"))
    put(t.task, t.doc)
    monkeypatch.setattr(m, "boot_marker", lambda: dict(record=7, started_ns=1))
    monkeypatch.setattr(m.standalone, "discover", lambda path: root)
    monkeypatch.setattr(m.standalone, "version", lambda path: (6, 3, 0, 0))
    if mode not in ("newton", "newton-failure"):
        monkeypatch.setattr(java_study_stop, "ensure", lambda *a: pytest.fail("unexpected stop drill"))

    reviews = []
    def consult(payload, end, **kwargs):
        if "role" in payload:
            return {k:"inspect the native trace" for k in kwargs["schema"]["required"]}
        if newton and "intervention" in payload:
            reviews.append(payload)
            hold = mode=="newton-veto" or (mode=="newton-chain-hold" and "attempts" in payload)
            return dict(reply(), verdict="HOLD" if hold and not payload.get("supplements") else "MATCH",
                        reason="both inner estimates decrease through the last allowed Newton step",
                        alternative="the matching surface may be incompatible",
                        falsifier="the coupled step reaches its Newton limit again",
                        next_check="read the actual damping sequence and nonlinear residuals")
        return reply()

    monkeypatch.setattr(c3_research.r4.agent, "consult", consult)
    # Keep the managed Java worker and its independent READ-only child.
    script = CHILD[:CHILD.index("v=float(")] + CHILD[CHILD.index("original=subprocess.Popen"):]
    if mode=="failure":
        script=script.replace("original=subprocess.Popen",
            '''sys.argv[2]=sys.argv[2].split('if mode=="failure":')[0]+"\\nraise SystemExit(1)\\n"
original=subprocess.Popen''')
    worker = fx.fx.JAVA.replace("mean_temperature_K", "bulk")
    launches = []

    def command(action):
        if action == "solve" and newton:
            assert len(reviews)==1 and mode in ("newton", "newton-failure")
            return [sys._base_executable, "-I", "-c", DRILL]
        assert action == "independent"
        launches.append(action)
        java = worker
        if mode=="newton-chain-long" and len(launches)==3:
            log=_NEWTON_LOG.replace("] hnlin","] bcktrack")+"RNG backtracking ss3 fullest onevery tol maxsubiter=3\n"
            java=worker.split('if mode=="failure":')[0]+(
                f"sys.stderr.buffer.write({log.encode()!r})\n"
                f"pathlib.Path('progress.log').write_bytes({_PROGRESS.encode()!r})\nsys.exit(1)\n")
        elif (mode.startswith("newton-chain") and len(launches)==2) or (mode=="newton-extended" and len(launches)==1):
            log=_NEWTON_LOG+"RNG Newton ss3 tol maxsubiter=6 subtermonres=auto subntolfact=1\n"
            progress=_PROGRESS+"4 0.09 1 0.5 0.1 6 4 8\n5 0.08 0.9 0.6 0.1 7 5 10\n6 0.07 0.6 0.7 0.1 8 6 12\n"
            java=worker.split('if mode=="failure":')[0]+(
                f"sys.stderr.buffer.write({log.encode()!r})\n"
                f"pathlib.Path('progress.log').write_bytes({progress.encode()!r})\nsys.exit(1)\n")
        elif newton and len(launches)==1:
            java = worker.split('if mode=="failure":')[0] + (
                f"sys.stderr.buffer.write({_NEWTON_LOG.encode()!r})\n"
                f"pathlib.Path('progress.log').write_bytes({_PROGRESS.encode()!r})\n"
                "sys.exit(1)\n")
        elif mode=="newton-failure":
            java = worker.split('if mode=="failure":')[0] + "sys.exit(1)\n"
        return [sys.executable, "-I", "-B", "-c", script, str(fx.fx.ROOT),
                java, READER.replace("mean_temperature_K", "bulk")]

    monkeypatch.setattr(m.lc, "command", command)
    case = dict(directory=root.name, case_id="duct", operation_id="first", task=t.task.name,
                task_sha256=m.sha(t.task), admission="first-managed-v1", never_submitted=True,
                reference=dict(case_id="duct", source="fixture", metrics_sha256=m.wf.digest(t.doc["metrics"])))
    selection = tmp_path / "selection.json"
    put(selection, dict(root=str(parent), authorized=True, authorization_ref="synthetic", host=m.socket.gethostname(),
                        governance="personal-v1", round_id="fresh", paper="paper", paper_sha256=m.sha(root/"paper.txt"),
                        selected=[case]))
    (filename, pin), = queue.prepare(selection, m.sha(selection), profiles=tmp_path / "profiles", drill=newton and mode!="newton-no-drill")
    profile = Path(filename)
    cfg = m.wf.read(profile)
    assert cfg["allow_stop_drill"] == (newton and mode!="newton-no-drill")
    frozen = {root / name:digest for name, digest in cfg["artifacts"].items()}
    frozen.update({parent/"fyp.json":cfg["fyp_sha256"], profile:pin})
    review = tmp_path / "review.json"
    put(review, dict(operation="other" if mode=="foreign" else "first", task_sha256=m.sha(t.task),
                     state="HOLD", submissions=0, first_submit_ns=None, deadline_ns=None, native_run=False,
                     profile_and_artifacts_match=True, compile_exit=0,
                     delta={"rngGap":1} if mode=="physical" else delta,
                     original={"NativeRecipe.java":m.sha(t.recipe)}, candidate={"NativeRecipe.java":candidate},
                     original_signals_unchanged=True, metrics=["changed"] if mode=="metric" else list(t.doc["metrics"]),
                     added=sorted(rng_native.signals(amended).keys()-validation["signals"].keys()),
                     independent_review=dict(identity="independent fixture", execution_authorized=False,
                         status="VETO" if mode=="veto" else "CONDITIONAL",
                         scope="conditional first trial of the coupled candidate only", checks="check Q/Z scales")))
    stamp = m.sha(review)
    options = ("0"*64 if mode=="candidate" else candidate, str(review), stamp,
               "other" if mode=="authority" else "synthetic", "" if mode=="decision" else ("synthetic" if mode=="extended-first" else "user-message-id"))
    if mode=="tamper":
        review.write_bytes(review.read_bytes()+b" ")

    def invoke(binding, **extra):
        service = m.Service(profile, pin, rng_first=binding, **extra)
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
    if revision=="denied":
        assert not rows and not launches and not reviews, result
        return
    if mode=="failure" or newton:
        base,=rows
        assert base["state"]=="FAILED" and base["submissions"]==1 and base["active_at_close"]==0
        assert base["guard"]["state"]=="DISARMED" and base["input_sha256"]==candidate
        assert result["state"]=="RECOVER_NUMERICS" and not result["scientific_pass"], result
        assert invoke(options)[1]["state"]=="RECOVER_NUMERICS"
        assert launches==["independent"] and m.campaign.ledger_rows(t.task)==rows
        if newton:
            assert not reviews and not (root/"stop-drill").exists()
            recovery = rng_native.render(dict(params,stationary="extend",subiterations=3)).encode()
            if mode=="newton-extended":
                recovery=rng_native.render(dict(params,stationary="backtracking")).encode()
            digest = sha256(recovery).hexdigest()
            assert result["native"]["diagnosis"]["candidate"]==digest
            submitted, = root.rglob("submitted.json")
            frozen.update({p:m.sha(p) for p in submitted.parent.glob("rng-first*")})
            frozen[submitted]=base["science_snapshot_sha256"]
            _recover_newton(mode, invoke, t.task, base, recovery, digest, launches, reviews, monkeypatch)
            assert all(m.sha(p)==h for p,h in frozen.items())
        return
    if mode not in ("first","extended-first"):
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
    assert receipt["review_sha256"]==stamp and receipt["decision_ref"]==options[4]
    status, resumed = invoke(options)
    assert status["observation"]["submissions"]==1
    assert resumed["state"]!="HOLD_RECONCILE", resumed
    assert invoke(None)[1]["state"]=="HOLD_RECONCILE"
    assert launches==["independent"] and m.campaign.ledger_rows(t.task)==rows
    assert all(m.sha(p)==digest for p,digest in frozen.items())


def _recover_newton(mode, invoke, task, base, recovery, digest, launches, reviews, monkeypatch):
    terminal = base["terminal_sha256"]
    root = task.parent
    assert base["deadline_ns"] == base["first_submit_ns"]+14400*10**9
    if mode=="newton-mismatch":
        for wrong in (("0"*64, digest, "synthetic"), (terminal, base["input_sha256"], "synthetic"),
                      (terminal, digest, "unrelated")):
            _, blocked = invoke(None, rng_recovery=wrong)
            assert blocked["state"] in ("HOLD_RECONCILE", "RECOVER_NUMERICS")
            assert not reviews and not (root/"stop-drill").exists()
            assert len(launches)==1 and m.campaign.ledger_rows(task)==[base]
        return

    grant = dict(rng_recovery=(terminal, digest, "synthetic"))
    if mode=="newton-expired":
        from types import SimpleNamespace
        from time import perf_counter_ns
        # A test-only time provider for the deadline observer. Keep the actual ledger untouched.
        clock = SimpleNamespace(time_ns=lambda:base["deadline_ns"]+1, perf_counter_ns=perf_counter_ns)
        monkeypatch.setattr(queue, "time", clock)
        monkeypatch.setattr(m.progress, "time", clock)
        _, sealed = invoke(None, **grant)
        assert sealed["state"]=="EXPIRED_UNMET" and sealed["case_complete"] and not sealed["scientific_pass"]
        assert invoke(None, **grant)[1]["case_complete"]
        assert not reviews and not (root/"stop-drill").exists()
        assert len(launches)==1 and m.campaign.ledger_rows(task)==[base]
        return
    status, result = invoke(None, **grant)
    assert status["observation"]["submissions"]==1
    assert not result.get("scientific_pass") and not result.get("case_complete"), result
    if mode.startswith("newton-chain"):
        rows=m.campaign.ledger_rows(task)
        held=mode=="newton-chain-hold"
        count=2 if held else 4 if mode=="newton-chain-long" else 3
        record=result["request"]["correction"]
        assert len(rows)==count, record.get("reason")
        assert [r["state"] for r in rows]==["FAILED"]*(count-1)+["FAILED" if held else "CLOSED"]
        assert len(reviews)==count-1+int(held)
        assert all(review["evidence"]["terminal"]==rows[i]["terminal_sha256"]
                   for i,review in enumerate(reviews))
        if held:
            assert record["state"]=="HOLD_AGENT_REVIEW"
        else:
            assert rows[-1]["input_sha256"]==reviews[-1]["candidate"] and rows[-1]["numerical_review"]
            assert rows[-1]["independent_sha256"]==managed_job.verify_reader(rows[-1])
        assert all(r["deadline_ns"]==base["deadline_ns"] and r["active_at_close"]==0 for r in rows)
        for attempt in record["history"][:len(reviews)]:
            assert attempt["decision"]=="INVALID" and not attempt["scores"]
        observed,replayed=invoke(None,**grant)
        assert observed["observation"]["submissions"]==count and replayed["state"]!="HOLD_RECONCILE",replayed
        replay=replayed["request"]["correction"]
        assert replay["state"]==record["state"] and replay["new_submissions"]==0, replay.get("reason")
        assert len(launches)==count and len(reviews)==count-1+int(held) and m.campaign.ledger_rows(task)==rows
        if held:
            _revisit_hold(invoke, task, grant, rows, launches, reviews)
        return
    assert len(reviews)==1 and reviews[0]["candidate"]==digest, result
    assert reviews[0]["evidence"]["terminal"]==terminal
    rows = m.campaign.ledger_rows(task)
    assert rows[0]==base
    if mode=="newton-veto":
        assert result["request"]["correction"]["state"]=="HOLD_AGENT_REVIEW"
        assert rows==[base] and len(launches)==1 and not (root/"stop-drill").exists()
        _revisit_hold(invoke, task, grant, rows, launches, reviews)
        return

    assert len(rows)==2, (result.get("state"), result.get("control",{}).get("reason"))
    child = rows[1]
    assert child["revision_of"]==base["input_sha256"] and child["input_sha256"]==digest
    assert (Path(child["folder"])/"NativeRecipe.java").read_bytes()==recovery
    assert child["workflow_owner"]==base["workflow_owner"]
    assert child["first_submit_ns"]==base["first_submit_ns"] and child["deadline_ns"]==base["deadline_ns"]
    assert child["active_at_close"]==0 and child["guard"]["state"]=="DISARMED"
    assert not (root/"stop-drill").exists()
    history = result["request"]["correction"]["history"]
    assert history[0]["decision"]=="INVALID" and not history[0]["scores"]
    if mode=="newton-failure":
        assert child["state"]=="FAILED" and history[1]["decision"]=="INVALID"
        assert not history[1]["scores"]
    else:
        assert child["state"]=="CLOSED" and child["exit_code"]==0
        assert child["independent_sha256"]==managed_job.verify_reader(child)
    observed, replay = invoke(None, **grant)
    assert observed["observation"]["submissions"]==2
    assert replay["state"]!="HOLD_RECONCILE", replay.get("reason")
    assert len(launches)==2 and len(reviews)==1 and m.campaign.ledger_rows(task)==rows


def _revisit_hold(invoke, task, grant, rows, launches, reviews, *,
                  text="Q and Z share the active stationary step ss3 with manual unit scales."):
    """Only fresh evidence against the original HOLD reaches the independent reviewer."""
    n = len(reviews)
    old, = (p for p in task.parent.rglob("c3-rng-numerics-*.json") if m.wf.read(p)["reply"]["verdict"]=="HOLD")
    original = m.sha(old)
    evidence = task.parent.parent.parent / "inspection.json"
    note = dict(review_sha256=original, source="synthetic independent solver tree", text=text)
    replay = invoke(None, **grant)[1]
    assert replay["request"]["correction"]["state"]=="HOLD_AGENT_REVIEW", replay
    assert len(reviews)==n and len(launches)==len(rows)
    for wrong, bad_pin in ((note, True), (dict(note, review_sha256="0"*64), False)):
        put(evidence, wrong)
        pin = "0"*64 if bad_pin else m.sha(evidence)
        _, denied = invoke(None, **grant, rng_evidence=(str(evidence), pin))
        assert len(reviews)==n and len(launches)==len(rows) and m.campaign.ledger_rows(task)==rows, denied
    put(evidence, note)
    _, corrected = invoke(None, **grant, rng_evidence=(str(evidence), m.sha(evidence)))
    assert len(reviews)==n+1 and reviews[-1]["supplements"][-1]["text"]==note["text"], corrected
    assert reviews[-1]["candidate"]==reviews[-2]["candidate"]
    assert reviews[-1]["evidence"]["terminal"]==rows[-1]["terminal_sha256"]
    actual = m.campaign.ledger_rows(task)
    assert actual[:-1]==rows and len(launches)==len(actual), corrected
    child = actual[-1]
    assert child["state"]=="CLOSED" and child["input_sha256"]==reviews[-1]["candidate"]
    assert child["deadline_ns"]==rows[0]["deadline_ns"] and child["first_submit_ns"]==rows[0]["first_submit_ns"]
    assert child["independent_sha256"]==managed_job.verify_reader(child)
    _, resumed = invoke(None, **grant)
    assert resumed["state"]!="HOLD_RECONCILE" and resumed["request"]["correction"]["new_submissions"]==0, resumed
    assert len(reviews)==n+1 and len(launches)==len(actual) and m.campaign.ledger_rows(task)==actual
    assert m.sha(old)==original and m.wf.read(old)["reply"]["verdict"]=="HOLD"


@pytest.mark.parametrize("mode", ["MATCH", "HOLD", "AUTO", "OMITTED", "DENIED", "EXPIRED", "EXPIRED_NO_TRACE", "LONG",
                                  "NONFINITE"])
def test_rng_comparison_recovery(tmp_path, monkeypatch, request, mode):
    """Replay a failed independently registered comparison on a patched host."""
    from test_version_comparison import Compare, patched_checkout
    from unittest.mock import patch

    verdict = "HOLD" if mode in ("HOLD","LONG") else "MATCH"
    pair = Compare("test_cli")  # expired historical COMSOL parent, fresh comparison directory
    request.addfinalizer(pair.doCleanups)
    if mode=="LONG":
        # A normal comparison root, but the 195-character science directory
        # puts the original review, supplement and revision receipts over MAX_PATH.
        import shutil
        parent = tempfile.TemporaryDirectory(prefix="review-record-path-")
        pair.addCleanup(parent.cleanup)
        prepare = Compare.prepare
        def padded(case, exp):
            size = len(str(case.home/exp/".paper2simu-science"/("a"*24)))
            prepare(case,exp.ljust(len(exp)+195-size,"x"))
        with patch.object(tempfile,"tempdir",parent.name), patch.object(Compare,"prepare",padded):
            pair.setUp()
        # Python cleanup itself may not see the long receipt names.
        assert pair.folder.resolve().is_relative_to(Path(parent.name).resolve())
        pair.addCleanup(shutil.rmtree,"\\\\?\\"+str(pair.folder))
    else:
        pair.setUp()
    original = m.sha(pair.r.db)
    doc = m.wf.read(pair.task)
    params = dict(channel(), wallLaw="composite", epsilonInlet="upstream-flux", stationary="coupled")
    pair.asset.write_bytes(rng_native.render(params).encode())
    asset = m.sha(pair.asset)
    repair = rng_native.render(dict(params, stationary="extend", subiterations=3)).encode()
    digest = sha256(repair).hexdigest()
    plan = dict(m.wf.read(pair.plan), case_sha256=asset, viscous="rng-ke")
    put(pair.plan, plan)
    put(pair.auth, dict(m.wf.read(pair.auth), built_sha256=asset))
    doc["round_evidence"]["built_sha256"] = asset
    validation = reviewed()
    validation["wall_model"].update(method="rng-composite", attached_high_re=False)
    validation["signals"] = rng_native.signals(params)
    doc.update(target_figure="Figure A", solver="comsol", numerical_verification=validation,
               rng_routes={"comsol-equations": dict(scope=True, version=True, adapter=True, source="fixture")},
               improvement=dict(trial_policy="response-v1", pivot_strategy="physics-discovery-v1",
                                research_agent=True, max_revisions="until_deadline"),
               revision=dict(authorized=mode!="DENIED", reason="numerical correction", stop_receipt="stop-drill/stop.json"))
    if mode=="OMITTED":
        del doc["revision"]
    put(pair.task, doc)
    pair.frozen()
    monkeypatch.setattr(m, "boot_marker", lambda: dict(record=7, started_ns=1))
    monkeypatch.setattr(m.standalone, "discover", lambda path: pair.folder)
    monkeypatch.setattr(m.standalone, "version", lambda path: (6, 3, 0, 0))
    monkeypatch.setattr(java_study_stop, "ensure", lambda *a: pytest.fail("unexpected stop drill"))
    reviews, launches = [], []

    def consult(payload, end, **kwargs):
        if "role" in payload:
            return {k:"check original residuals" for k in kwargs["schema"]["required"]}
        if "intervention" in payload:
            reviews.append(payload)
            if payload["evidence"]["newton"].get("kind")=="nonfinite_residual":
                return dict(reply(), verdict="MATCH" if payload.get("supplements") else "HOLD",
                            reason="Check the initial flow field and first velocity update.",
                            falsifier="A nonfinite residual recurs before the next joint step.",
                            next_check="Compare initial velocity and outer estimates without changing damping.")
            return dict(reply(), verdict=verdict, reason="inspect the decreasing joint Newton estimates")
        return reply()

    script = CHILD[:CHILD.index("v=float(")] + CHILD[CHILD.index("original=subprocess.Popen"):]
    def command(action):
        assert action == "independent"
        launches.append(action)
        worker = fx.fx.JAVA
        if len(launches)==1 or mode=="NONFINITE":
            log, progress = _NEWTON_LOG, "" if mode=="EXPIRED_NO_TRACE" else _PROGRESS
            if len(launches)==2:
                log += "RNG Newton ss3 tol maxsubiter=6 subtermonres=auto subntolfact=1\n"
                progress += "4 0.09 1 0.5 0.1 6 4 8\n5 0.08 0.9 0.6 0.1 7 5 10\n6 0.07 0.6 0.7 0.1 8 6 12\n"
            if len(launches)>=3:
                from test_rng_nonfinite import LOG, PROGRESS
                log, progress = LOG, PROGRESS
            if len(launches)==4:
                log = log.split("Stationary Solver")[0] + "RNG initial velocity setting [rngSpeed, 0, 0]\n"
                progress = progress + (
                    "1 0.03 0.002 1 0.03 6 3 3 0 0\nVelocity u, Pressure p\n"
                    "Iter SolEst Damping Stepsize #Res #Jac #Sol LinErr LinRes\n1 0.1 0.5 0.1 4 2 2 0 0\n")
            worker = worker.replace('if mode=="failure": sys.exit(9)',
                f"sys.stderr.buffer.write({log.encode()!r})\n"
                f"pathlib.Path('progress.log').write_bytes({progress.encode()!r})\n"
                + ("sys.exit(1)" if len(launches)<4 else ""))
        return [sys.executable, "-I", "-B", "-c", script, str(fx.fx.ROOT), worker, READER]

    monkeypatch.setattr(c3_research.r4.agent, "consult", consult)
    monkeypatch.setattr(m.lc, "command", command)
    m.wf.run(pair.task, False, True)
    profile = pair.root / "host.json"
    pin = m.prepare(pair.task, profile, drill=False)
    cfg = m.wf.read(profile)
    assert "fyp_sha256" not in cfg and cfg["comparison_fyp_sha256"] == m.sha(pair.folder/"fyp.json")
    frozen = {p:m.sha(p) for p in (profile, pair.auth, pair.asset, pair.plan, pair.task, pair.archive)}

    def invoke(grant=None, evidence=None):
        service = m.Service(profile, pin, rng_recovery=grant, rng_evidence=evidence)
        api = m.create(service)
        async def call(name):
            args = dict(operation_id=doc["operation_id"], enrollment_sha256=pin)
            return json.loads((await api.call_tool(name, args))[0].text)
        try:
            status = asyncio.run(call("workflow_status"))
            assert asyncio.run(call("workflow_run"))["state"] == "QUEUED_ONLY"
            return status, service.future.result(timeout=60)
        finally:
            service.disconnect()

    _, result = invoke()
    base, = m.campaign.ledger_rows(pair.task)
    assert base["state"]=="FAILED" and base["input_sha256"]==asset and not reviews, result
    assert base["workflow_owner"]==pin and base["active_at_close"]==0
    assert base["first_submit_ns"]>pair.original["deadline_ns"]
    assert base["deadline_ns"]==base["first_submit_ns"]+14400*10**9
    authority = doc["round_evidence"]["authorization_ref"]
    grant = (base["terminal_sha256"], digest, authority)
    with patched_checkout(tmp_path/"updated", pair.archive):
        if mode.startswith("EXPIRED"):
            with patch("time.time_ns", return_value=base["deadline_ns"]+1):
                _, sealed = invoke()
                assert sealed["state"]=="EXPIRED_UNMET" and sealed["case_complete"], sealed
                assert not sealed["scientific_pass"] and sealed["case"]["deadline_ns"]==base["deadline_ns"]
                assert invoke()[1]["case_complete"]
            assert not reviews and len(launches)==1 and m.campaign.ledger_rows(pair.task)==[base]
            return
        if mode=="DENIED":
            for binding in (None, grant):
                _, refused = invoke(binding)
                assert not reviews and len(launches)==1 and m.campaign.ledger_rows(pair.task)==[base], refused
            return
        if mode=="AUTO":
            grant = None
        elif mode=="OMITTED":
            _, missing=invoke()
            assert not reviews and len(launches)==1 and m.campaign.ledger_rows(pair.task)==[base], missing
        elif mode=="MATCH":
            for bad in ((grant[0], digest, "unrelated"), (grant[0], asset, authority)):
                _, blocked = invoke(bad)
                assert not reviews and len(launches)==1 and m.campaign.ledger_rows(pair.task)==[base], blocked
        observed, result = invoke(grant)
        assert observed["observation"]["submissions"]==1
        assert observed["diagnosis"]["candidate"]==digest, observed
        if mode=="NONFINITE":
            rows=m.campaign.ledger_rows(pair.task)
            record=result["request"]["correction"]
            assert record["state"]=="HOLD_AGENT_REVIEW", record.get("reason")
            assert len(rows)==len(reviews)==len(launches)==3 and rows[0]==base
            assert all(r["state"]=="FAILED" and r["active_at_close"]==0 for r in rows)
            assert all(t["decision"]=="INVALID" and not t["scores"] for t in record["history"])
            assert [q["evidence"]["terminal"] for q in reviews]==[r["terminal_sha256"] for r in rows]
            assert [q["parameters"]["stationary"] for q in reviews]==["coupled","extend","backtracking"]
            status, held=invoke(grant)
            diagnosis=status["diagnosis"]
            assert diagnosis["evidence"]["newton"]["kind"]=="nonfinite_residual"
            expected=rng_native.render(dict(params,stationary="backtracking",flow_seed="inlet")).encode()
            assert diagnosis["candidate"]==reviews[-1]["candidate"]==sha256(expected).hexdigest()
            assert reviews[-1]["numerical_change"]=={"flow_seed":"inlet"}
            assert 'String[] seed={"rngSpeed","0","0"};' in reviews[-1]["equations_and_controls"]
            assert len(launches)==len(reviews)==3 and not held["scientific_pass"]
            def revisit(_, rng_evidence=None):
                return invoke(grant, rng_evidence)
            _revisit_hold(revisit,pair.task,{},rows,launches,reviews,
                          text="The inlet initial field is tangent to the channel and preserves mass flux. "
                               "The last active group is const u,p with one reported update at damping 0.5.")
            child=m.campaign.ledger_rows(pair.task)[-1]
            assert child["workflow_owner"]==pin and child["revision_of"]==asset
            assert child["comparison_repair"]["original_archive"]==m.sha(pair.archive)
            assert (Path(child["folder"])/"NativeRecipe.java").read_bytes()==expected
            assert m.sha(pair.r.db)==original and all(m.sha(p)==h for p,h in frozen.items())
            return
        assert len(reviews)==1 and reviews[0]["evidence"]["terminal"]==base["terminal_sha256"], result
        assert reviews[0]["candidate"]==digest and not result["scientific_pass"]
        assert result["case"]["comparison_repair"]["original_archive"]==m.sha(pair.archive)
        rows = m.campaign.ledger_rows(pair.task)
        assert rows[0]==base
        if verdict=="MATCH":
            _, child = rows
            assert child["state"]=="CLOSED" and child["exit_code"]==child["active_at_close"]==0
            assert child["input_sha256"]==digest and child["revision_of"]==asset
            assert child["comparison_repair"]==result["case"]["comparison_repair"]
            assert child["workflow_owner"]==pin and child["deadline_ns"]==base["deadline_ns"]
            assert child["first_submit_ns"]==base["first_submit_ns"]
            assert child["independent_sha256"]==managed_job.verify_reader(child)
            assert result["case"]["rounds"][0]["decision"]=="INVALID"
            assert not result["case"]["rounds"][0]["scores"]
        else:
            assert rows==[base] and result["request"]["correction"]["state"]=="HOLD_AGENT_REVIEW"
        observed, replay = invoke(grant)
        assert observed["observation"]["submissions"]==len(rows)
        assert replay["state"]!="HOLD_RECONCILE", replay
        assert len(launches)==len(rows) and len(reviews)==1 and m.campaign.ledger_rows(pair.task)==rows
        if mode=="LONG":
            note=tmp_path/"addition.json"
            put(note,dict(review_sha256=result["request"]["correction"]["review_sha256"],
                          source="fixture ss3",text="Joint estimates fall in the measured table."))
            verdict="MATCH"
            _, revised=invoke(grant,(str(note),m.sha(note)))
            first,child=m.campaign.ledger_rows(pair.task)
            assert first==base and child["state"]=="CLOSED" and child["deadline_ns"]==base["deadline_ns"]
            assert child["independent_sha256"]==managed_job.verify_reader(child)
            assert reviews[-1]["supplements"][0]["prior_hold"]["verdict"]=="HOLD"
            _, replay=invoke(grant)
            assert replay["state"]==revised["state"] and len(launches)==len(reviews)==2
            assert m.campaign.ledger_rows(pair.task)==[first,child]
    assert m.sha(pair.r.db)==original and all(m.sha(p)==h for p,h in frozen.items())
