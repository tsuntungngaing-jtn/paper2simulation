"""A clock-only re-entry must not erase an earlier scientific diagnosis."""
import json
from types import SimpleNamespace

import pytest

from server import (case_flow, fyp, fyp_managed as queue, managed_workflow as managed,
                    version_comparison, windows_job)


@pytest.mark.parametrize("compare", [False, True])
def test_expiry_after_reopened_trials(tmp_path, monkeypatch, compare):
    parent=tmp_path/(version_comparison.HOME if compare else "ordinary")
    root=parent/"experiment"
    root.mkdir(parents=True)
    task=root/"task.json"
    identity=dict(paper="fixture",case_id="solid",operation_id="compression")
    plan=dict(identity,solver="fluent")
    if compare:
        plan["experiment_id"]=root.name
    metrics=dict(force={"unit":"N"})
    task.write_text(json.dumps(dict(identity,plan="plan.json",metrics=metrics,round_evidence=True)))
    (root/"plan.json").write_text(json.dumps(plan))
    case=dict(identity,reference=dict(case_id="solid",source="fixture",metrics_sha256=fyp.wf.digest(metrics)))
    manifest=(root if compare else parent)/"fyp.json"
    manifest.write_text(json.dumps(dict(round_id="a",paper="fixture",cases={(task.name if compare else root.name):case})))
    cfg=dict(action="RUN_AND_REVIEW")
    cfg["comparison_fyp_sha256" if compare else "fyp_sha256"]=queue.sha(manifest)
    owner=SimpleNamespace(root=root,folder=root,task=task,key="owner",cfg=cfg,
                          identity=fyp.local.identity(identity),check=lambda row,base:None,
                          check_binding=lambda row,base:None)
    monkeypatch.setattr(managed,"audit",lambda row,path:None)
    monkeypatch.setattr(windows_job,"process_identity",lambda pid:None)
    monkeypatch.setattr(queue,"validate",lambda *args:None)
    monkeypatch.setattr(case_flow,"run",lambda *args:dict(state="REPLAY"))
    rows=[]
    monkeypatch.setattr(queue.campaign,"ledger_rows",lambda path:rows)
    monkeypatch.setattr(fyp,"history",lambda *args:(rows[0],rows[1:]))
    end=1+fyp.local.FOUR_HOURS_NS
    now=21
    monkeypatch.setattr(fyp.time,"time_ns",lambda:now)

    def run(bound):
        if rows:
            assert now==end and compare
            return dict(state="EXPIRED")
        (root/".paper2simu-local").mkdir()
        version_comparison._ledger(root).touch()
        for i,asset in enumerate(("base","revised")):
            rows.append(dict(identity,workflow_owner=bound.key,state="CLOSED",submissions=1,
                             plan_sha256=fyp.local.fr.content_digest(plan),input_sha256=asset,
                             first_submit_ns=1,deadline_ns=end,finished_ns=10+i,exit_code=0,
                             job_root_pid=20+i,job_created=3+i,active_at_close=0,
                             empty_observed_ns=8+i,terminal_sha256=asset+"-terminal"))
        return dict(state="DIAGNOSE",correction=dict(state="DIAGNOSE",
            history=[dict(asset=r["input_sha256"],events=dict(reopen="VERIFIED")) for r in rows],
            next_review=dict(state="DIAGNOSE"),research_summary=dict(hypothesis="test"),
            verification=dict(asset="revised",status="UNKNOWN")))

    monkeypatch.setattr(managed,"run",run)
    service=managed.Service(manifest,owner.key)
    try:
        pending=service.drive(owner)["case"]
        assert pending["action"]=="BLOCKED_REDIAGNOSE"
        now=end
        final=service.drive(owner)["case"]
        journal=manifest.with_name(".fyp.sqlite3")
        before=journal.read_bytes()
        status=managed.progress.status(owner)
        assert service.drive(owner)==status and journal.read_bytes()==before
    finally:
        service.disconnect()
    assert final["action"]=="EXPIRED_UNMET" and not final["physical_pass"] and len(rows)==2
    assert final["remaining_s"]==0 and "numerical_status" not in final
    snapshot=status["correction"]
    assert snapshot["state"]=="EXPIRED_UNMET" and snapshot["deadline_ns"]==end
    assert snapshot["remaining_s"]==snapshot["new_submissions"]==0
    assert final["first_submit_ns"]==pending["first_submit_ns"]
    for key in ("rounds","next_review","research_summary","verification","deadline_ns"):
        assert snapshot[key]==final[key]==pending[key]


def test_expiry_does_not_rebind_or_replace_observations():
    event=dict(action="EXPIRED_UNMET",owner="a",operation="task",first_submit_ns=1,deadline_ns=2)
    prior=dict(event,action="BLOCKED_REDIAGNOSE",rounds=[dict(asset="base")],research_summary=dict(hypothesis="one"))
    for changed in (dict(owner="b"),dict(operation="other"),dict(first_submit_ns=2),
                    dict(deadline_ns=3),dict(rounds=[dict(asset="other")])):
        fyp.retain_expired_evidence(event,dict(prior,**changed),[dict(input_sha256="base")])
        assert "research_summary" not in event and "rounds" not in event
    event["research_summary"]=dict(state="NO_REOPENED_RESPONSE")
    fyp.retain_expired_evidence(event,prior,[dict(input_sha256="base")])
    assert event["research_summary"]==dict(state="NO_REOPENED_RESPONSE")
