"""Shared Job stop control across managed solver families."""
from types import SimpleNamespace

import pytest

from server import managed_job as job


@pytest.mark.parametrize("solver", ["fluent", "comsol"])
@pytest.mark.parametrize("change", ["same", "token", "boot", "owner", "root", "r4",
                                    "live", "recovery", "deadline", "legacy", "no receipt"])
def test_guarded_revision(tmp_path, solver, change):
    receipt = dict(reason="DISARMED", pid=8, token="t", deadline_ns=9, end_tick=10)
    guard = dict(receipt, state="DISARMED", job_root_pid=7, receipt=receipt)
    base = dict(solver=solver, workflow_boot={"record": 11}, guard=guard, state="CLOSED",
                job_root_pid=7, watch_end_tick=10, deadline_ns=9, workflow_owner="k",
                terminal_sha256="p", submissions=1, active_at_close=0)
    owner = SimpleNamespace(root=tmp_path, parent="p", checked_parent=base, key="k",
                            cfg={"action":"RUN_AND_REVIEW"}, boot={"record":11})
    if change=="token":
        receipt["token"]="unknown"
    if change=="boot":
        owner.boot={"record":12}
    if change=="owner":
        owner.key="other"
    if change=="root":
        owner.root=tmp_path/"different"
    if change=="r4":
        owner.cfg["r4"]=True
    if change=="live":
        base["active_at_close"]=1
    if change=="recovery":
        owner.recovery={"clock":1}
    if change=="deadline":
        base["deadline_ns"]=11
    if change=="legacy":
        owner.cfg["action"]="RESUME_ONLY"
    if change=="no receipt":
        guard.pop("receipt")
    token=job.binding.set(owner)
    try:
        assert job.guarded_revision(tmp_path) is (change=="same")
        assert job.stop_ready(tmp_path, {}, base) is (change=="same")
    finally:
        job.binding.reset(token)
    assert not job.guarded_revision(tmp_path, base)
    assert not list(tmp_path.iterdir())
