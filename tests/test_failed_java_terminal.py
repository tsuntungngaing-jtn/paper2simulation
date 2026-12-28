"""Synthetic Job receipts. No COMSOL process is started."""
from contextlib import nullcontext
import json
from types import SimpleNamespace

import pytest
from server import fyp_legacy as old, java_study_stop as drill, managed_job


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf8")


def test_source_failure_localization():
    from server.rng_recovery import failure_text
    message="除零错误。\n- 变量: comp1.rngSe\n- 定义为: (comp1.rngE*other)/comp1.rngK"
    for encoding in ("utf8","gb18030"):
        assert failure_text(message.encode(encoding))==message
    for other in ("License error",message.replace("rngSe","rngSk"),
                  message.replace("rngK","rngK0"),message.replace("除零错误","未知错误")):
        with pytest.raises(ValueError):
            failure_text(other.encode())


def test_early_verification_keeps_seal_guard_and_deadline(tmp_path, monkeypatch):
    start = 1000
    end = start + old.local.FOUR_HOURS_NS
    folder = tmp_path/"job"
    folder.mkdir()
    monkeypatch.setattr(old.windows_job, "process_identity", lambda _: None)
    receipt = dict(reason="DISARMED", terminated=None, token="a"*32, pid=45,
                   end_tick=900, deadline_ns=end, request_ns=1015, returned_ns=1016)
    guard = dict(receipt=receipt, job_root_pid=42, state="DISARMED",
                 **{k:receipt[k] for k in ("token","pid","end_tick","deadline_ns")})
    guard_file = folder/("guard-"+receipt["token"]+".json")
    write(guard_file, receipt)
    write(folder/"release.json", dict(operation_id="op", deadline_ns=end))
    row = dict(state="FAILED", folder=str(folder), workflow_owner="original", paper="paper",
               case_id="case", operation_id="op", solver="comsol", input_sha256="f"*64,
               first_submit_ns=start, deadline_ns=end, release_published_ns=1001, finished_ns=1020,
               job_root_pid=42, job_created=1.5, submissions=1, active_at_close=0, guard=guard,
               exit_code=1, error="worker incomplete", empty_observed_ns=1014)

    def seal(**changes):
        data = dict(row, **changes)
        file = folder/"terminal-c2.json"
        write(file, data)
        return dict(data, terminal_sha256=old.sha(file))

    def verify(data, now=1021):
        return old.terminal(data, tmp_path, None, now, verify_failed=True)

    original = seal()
    proof = verify(original)
    assert proof["classification"] == "FAILED_VERIFIED"
    assert not proof["retry_authorized"] and not proof["clock_elapsed"]
    assert verify(original, end)["classification"] == "FAILED_EXPIRED"
    with pytest.raises(ValueError):
        old.terminal(original, tmp_path, None, 1021, managed_failure=True)
    for change in (dict(empty_observed_ns=None), dict(active_at_close=1), dict(exit_code=0),
                   dict(stop_requested_ns=1010), dict(release_published_ns=1016),
                   dict(workflow_owner=None), dict(deadline_ns=end+1)):
        with pytest.raises(ValueError):
            verify(seal(**change))
    original = seal()
    with pytest.raises(ValueError):
        verify(dict(original, job_root_pid=43))
    write(guard_file, dict(receipt, pid=99))
    with pytest.raises(ValueError):
        verify(original)
    write(guard_file, receipt)
    write(folder/"release.json", dict(operation_id="another", deadline_ns=end))
    with pytest.raises(ValueError):
        verify(original)


def test_failed_drill_requires_original_authorization_and_eligible_parent(tmp_path, monkeypatch):
    from server import rng_recovery
    plan = dict(case_id="case", operation_id="op", solver="comsol", paper="paper", recipe="r.java")
    task = tmp_path/"task.json"
    write(task, dict(plan, plan="plan.json", revision=dict(authorized=True, stop_receipt="stop-drill/stop.json")))
    write(tmp_path/"plan.json", plan)
    (tmp_path/"r.java").write_text("fixture")
    end = drill.time.time_ns() + 200*10**9
    row = dict(plan, state="FAILED", submissions=1, workflow_owner="owner", active_at_close=0,
               exit_code=1, deadline_ns=end, first_submit_ns=end-drill.lc.FOUR_HOURS_NS,
               watch_end_tick=drill.time.perf_counter_ns()+200*10**9, terminal_sha256="seal",
               input_sha256=old.sha(tmp_path/"r.java"), plan_sha256=drill.lc.fr.content_digest(plan),
               job_root_pid=42, job_created=1.5)
    monkeypatch.setattr(drill, "history", lambda *_: (row, []))
    monkeypatch.setattr(drill, "revision_owner", lambda *_: nullcontext())
    calls = []
    owner = SimpleNamespace(parent="seal", task=task, cfg=dict(allow_stop_drill=False),
                            check=lambda a,b: calls.append((a,b)))

    def stop_before_fixture(*args):
        raise RuntimeError("reached original drill approval")

    monkeypatch.setattr(drill, "_approval", stop_before_fixture)
    token = managed_job.binding.set(owner)
    try:
        with pytest.raises(ValueError, match="STOP_DRILL_NOT_ENROLLED"):
            drill.ensure(task)
        owner.cfg["allow_stop_drill"] = True
        monkeypatch.setattr(rng_recovery, "eligible", lambda _: False)
        with pytest.raises(ValueError, match="no matching clean Java baseline"):
            drill.ensure(task)
        monkeypatch.setattr(rng_recovery, "eligible", lambda base: base is row)
        with pytest.raises(RuntimeError, match="reached original drill approval"):
            drill.ensure(task)
        assert calls == [(row,row), (row,row)]
        row["watch_end_tick"] = 0
        with pytest.raises(ValueError, match="EXPIRED"):
            drill.ensure(task)
    finally:
        managed_job.binding.reset(token)
    with pytest.raises(ValueError, match="STOP_DRILL_NOT_ENROLLED"):
        drill.ensure(task)
    assert not (tmp_path/"stop-drill").exists()
