"""Synthetic ordinary FYP replay through case_flow and the real revision transaction."""
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import socket
import sqlite3
import time
from types import SimpleNamespace

import pytest

from server import (case_flow, case_revision, channel_revision, fluent_contrast as fc,
                    fluent_round, improve_case, local_cases, next_review, research_agent,
                    round_events, saved_face_review, science_workflow as wf, windows_job)
from test_numerical_verification import fixture


class Setting:
    def __init__(self, *values):
        self.values = values
        self.value = values[0]

    def is_active(self):
        return True

    def allowed_values(self):
        return list(self.values)

    def get_state(self):
        return self.value

    def set_state(self, value):
        self.value = value


class Schemes(dict):
    def is_active(self):
        return True

    def get_object_names(self):
        return list(self)

    def get_state(self):
        return {k: v.value for k, v in self.items()}


def settings():
    methods = SimpleNamespace(gradient_scheme=Setting("cell", "node"),
                              discretization_scheme=Schemes(pressure=Setting("standard", "second"),
                                                            energy=Setting("second")))
    obj = SimpleNamespace(solution=SimpleNamespace(methods=methods),
                          file=SimpleNamespace(read_case=lambda file_name: None))
    return obj


def test_one_method_only():
    api = settings()
    spec = dict(field="gradient", value="node", before=fc.methods(api))
    fc.nodes(api)["gradient"].set_state("node")
    fc.verify_methods(api, spec)
    api.solution.methods.discretization_scheme["energy"].set_state("first")
    with pytest.raises(ValueError):
        fc.verify_methods(api, spec)


@pytest.mark.parametrize("decision", ["ACCEPT", "HOLD", "VETO", "expired", "tamper", "veto_plan", "wrong_reader", "empty"])
def test_ordinary_contrast(tmp_path, monkeypatch, capsys, decision):
    root = tmp_path.resolve()
    sha = fluent_round._hash
    task = root/"task.json"
    doc, base, events = fixture("fluent")
    (root/"base.cas.h5").write_bytes(b"synthetic baseline")
    (root/"seed.cas.h5").write_bytes(b"synthetic axial refinement")
    parent, seed = sha(root/"base.cas.h5"), sha(root/"seed.cas.h5")
    plan = dict(paper="test", case_id="one", operation_id="op", case="base.cas.h5", version="23.1.0",
                solver="fluent", case_sha256=parent, reports=["bulk"])
    (root/"plan.json").write_text(wf.encode(plan))
    item = dict(case="seed.cas.h5", sha256=seed, parent_sha256=parent, origin="NEW_FROM_PAPER",
                domain="numerics", source="controlled mesh")
    cfg = dict(trial_policy="response-v1", corrections=[item], prepared=True, research_agent=True)
    if decision=="empty":
        cfg["corrections"]=[]
    doc.update(improvement=cfg, revision=dict(authorized=True, reason="numerics", stop_receipt="stop.json"),
               plan="plan.json")
    nv = doc["numerical_verification"]
    nv["builds"][parent] = nv["builds"].pop("grid")
    nv["builds"][seed] = dict(nv["builds"][parent], mesh="seed")
    nv["conditions"]["cold"].pop("budget")
    nv["equations"].append("momentum")
    nv["accuracy"] = {}
    nv["veto"] = decision == "veto_plan"
    nv["experiments"] = {seed: dict(axis="space", qoi="bulk", addresses="accuracy/bulk/space",
        source=item["source"], hypothesis="truncation", alternative="heat loading",
        prediction="bulk falls", falsifier="bulk rises", review="independent test", veto=False)}
    task.write_text(wf.encode(doc))
    frozen = dict(case_id="one", reference=dict(case_id="one", source="fixture", metrics_sha256=wf.digest(doc["metrics"])))
    (root/"fyp.json").write_text(wf.encode(dict(paper="test", cases={task.name: frozen})))
    folder = root/".paper2simu-science"/wf.digest(["test", "one"])[:24]
    folder.mkdir(parents=True)
    pin = dict(trial_policy_sha256=wf.digest(cfg), verification_sha256=wf.digest(nv),
               asset_sha256=parent, metrics=doc["metrics"])
    (folder/"submitted.json").write_bytes(wf.encode(pin).encode())
    first = time.time_ns() - (15000 if decision == "expired" else 30)*10**9
    end = first + local_cases.FOUR_HOURS_NS
    base.update(input_sha256=parent, job_root_pid=12, job_created=1.2, empty_observed_ns=first+1,
                first_submit_ns=first, deadline_ns=end, finished_ns=first+10**9, folder=str(root/"original"),
                watch_end_tick=time.perf_counter_ns()+end-time.time_ns(),
                plan_sha256=fluent_round.content_digest(plan), science_snapshot_sha256=wf.digest(pin))
    base["readback"].update(pid=13)
    base["readback"]["raw"]["bulk"] = 140
    storage = root/".paper2simu-local"
    storage.mkdir()
    (root/"original").mkdir()
    (root/"original/plan.json").write_text(wf.encode(plan))
    with closing(sqlite3.connect(storage/"cases.sqlite3")) as db:
        db.execute("CREATE TABLE cases(paper,id,op,data)")
        db.execute("INSERT INTO cases VALUES(?,?,?,?)", ("test","one","op",wf.encode(base)))
        db.commit()
    proof = {k:base[k] for k in ("paper","case_id","operation_id","input_sha256","deadline_ns",
                                "first_submit_ns","job_root_pid","job_created")}
    proof.update(solver="fluent", transport="pyfluent-ownedjob", host=socket.gethostname(), iteration=2,
                 job_id="fixture", route="23.1.0", exit_code=124, active_at_close=0, independent=True, phase="iteration")
    (root/"stop.log").write_text(wf.encode(proof))
    (root/"stop.json").write_text(wf.encode(dict(proof,log="stop.log",log_sha256=sha(root/"stop.log"))))
    report = dict(binding=pin, submitted=True, verdict="REVIEW", queue=[], native_state="CLOSED")
    original = sha(task)
    calls, runs, builds = [], [], []

    def consult(payload, until, **kwargs):
        calls.append(payload["role"])
        h = next(iter(payload["options"]))
        if "saved_fields" in payload:
            assert len(payload["saved_fields"]) == len(runs)+1
            assert "missing momentum balance" in payload["attempts"][-1]["gaps"]
            assert payload["attempts"][-1]["scores"]["bulk"]["actual"] == 140-len(runs)
        if payload["role"] == "review":
            return dict(asset=h, reason="independent", decision=decision if "saved_fields" in payload
                        and decision in ("HOLD","VETO") else "ACCEPT")
        return dict(asset=h,hypothesis="numerical diffusion",alternative="source error",prediction="bulk falls",
                    falsifier="bulk rises",evidence="fixture",next_check="check reheating")

    def build(path, deadline, tick, *, contrast):
        assert deadline == end and contrast
        builds.append(path)
        with monkeypatch.context() as patch:
            patch.chdir(path)
            api=settings()
            tui=SimpleNamespace(file=SimpleNamespace(write_case=lambda name:Path(name).write_text(wf.encode(fc.methods(api)))))
            patch.setattr(fluent_round,"launch",lambda:SimpleNamespace(settings=api,tui=tui,exit=lambda:None,
                                                                     get_fluent_version=lambda:"23.1.0"))
            fc.entry()
        (path/"job.json").write_text(wf.encode(dict(exit_code=0, active_at_close=0, closed_ns=time.time_ns(),
                                                   deadline_ns=end, members=[os.getpid()])))
        if decision=="tamper" and (path/"prepared.cas.h5").exists():
            (path/"prepared.cas.h5").write_bytes(b"wrong asset")

    def perform(db, key, row, parent_dir, storage, child):
        assert row["first_submit_ns"] == first and row["deadline_ns"] == end
        runs.append(row["input_sha256"])
        rb = dict(base["readback"], pid=42+len(runs), raw=dict(base["readback"]["raw"],bulk=140-len(runs)))
        if row.get("scheme_trial"):
            rb["contrast"] = wf.read(root/child["case"])
            if decision == "wrong_reader":
                rb["contrast"] = {}
        row.update(state="CLOSED",readback=rb,empty_observed_ns=time.time_ns(),submissions=1,
                   terminal_sha256="receipt"+str(len(runs)),exit_code=0,active_at_close=0,
                   finished_ns=time.time_ns(),job_created=5.5,job_root_pid=101+len(runs))
        case_revision.save(db,key,row)

    monkeypatch.setattr(windows_job,"process_identity",lambda pid:None)
    monkeypatch.setattr(windows_job,"lock_input",lambda p:nullcontext())
    monkeypatch.setattr(research_agent,"consult",consult)
    monkeypatch.setattr(channel_revision,"build",build)
    monkeypatch.setattr(wf,"run",lambda *a,**kw:(report,folder))
    monkeypatch.setattr(case_revision,"perform",perform)
    monkeypatch.setattr(round_events,"checkpoint_changed",lambda row:False)
    monkeypatch.setattr(round_events,"record",lambda *a:None)
    monkeypatch.setattr(round_events,"describe",lambda row:dict(events,iteration_started=True))
    monkeypatch.setattr(saved_face_review,"measured",lambda *a:dict(forward_flux=1))
    monkeypatch.setattr(next_review,"attach",lambda *a,**kw:None)

    def run():
        case_flow.main(["new",str(task),"--execute"])
        return json.loads(capsys.readouterr().out)
    result=run()
    assert original == sha(task)
    if decision=="expired":
        assert not builds and not runs and result["case"]["action"]=="EXPIRED_UNMET"
        return
    if decision=="veto_plan":
        assert not builds and not runs
        return
    assert runs and (runs[0]==seed or decision=="empty"), result.get("native",result).get("reason",str(result)[:250])
    if decision in ("HOLD","VETO","tamper"):
        assert len(runs)==1 and builds
        if decision=="tamper":
            assert "changed numerical contrast" in result["native"]["reason"]
            return
    elif decision=="wrong_reader":
        assert len(runs)==2
        assert not result["native"]["verification"].get("scheme_receipt")
        return
    else:
        assert len(runs)==len(set(runs))==(2 if decision=="empty" else 3), str(result["native"].get("reason"))
        assert result["native"]["verification"]["checks"]["scheme/bulk"]["delta"]==-len(runs)
        assert result["native"]["history"][-1]["decision"]=="VERIFY"
    assert not result["scientific_pass"]
    previous = (list(calls), list(builds), list(runs))
    again = run()
    assert "native" in again and again["native"]["new_submissions"]==0
    assert previous==(calls,builds,runs)
