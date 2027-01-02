"""Synthetic handoff, no source database or vendor process."""
import json
import socket
from types import SimpleNamespace

import pytest

from server import fyp_managed as q
from server.fyp_legacy import sha


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf8")
    return str(path)


def example(root, fault=""):
    host = socket.gethostname()
    folder = root/"round"/"sample"
    folder.mkdir(parents=True)
    paper, cid, doi = "P", "case", "10/example"
    pdf = folder/"paper.pdf"
    pdf.write_bytes(b"paper")
    metrics = {"Nu": 5.36}
    task = folder/"task.json"
    write(task, dict(paper=paper, operation_id="fresh", case_id=cid, metrics=metrics, paper_file=pdf.name))
    lock = root/"lock"
    lock.write_bytes(b"selection")
    contract = root/"frozen"
    write(contract, metrics)
    stamp = sha(contract)
    row = dict(case_id=cid, old_operation="old", first_submit_ns="123",
               deadline_ns=str(123+q.local.FOUR_HOURS_NS), terminal="CLOSED",
               action="EXPIRED_UNMET", complete=True, physical_pass=False, scientific_pass=False,
               native_jobs=1, job_root_pids=[12], all_exit_zero=True,
               all_active_at_close_zero=fault!="active", journal_sha256="a"*64,
               native_ledger_sha256="b"*64, terminal_sha256="c"*64)
    common = dict(paper=paper, doi=doi, selection_sha256=sha(lock), frozen_water_cases_in_order=[cid])
    release = root/"release"
    write(release, dict(common, receipt_id="release-id", issuer="A", historical_owner="A",
          intended_sole_receiver="B", instruction_acknowledged=True,
          release_status="RELEASED_BY_A_PENDING_SOLE_ACCEPTANCE_BY_B",
          a_future_submission=fault=="unreleased", a_future_scheduling=False,
          a_local_duplicate_claim_found=False, a_local_new_operations_in_flight=0, cases=[row]))
    acceptance = root/"acceptance"
    write(acceptance, dict(common, receiver="B", receiver_host=host if fault!="host" else "wrong",
          release_receipt_id="release-id", release_sha256=sha(release), acceptance_id="accept",
          original_source_pdf_sha256=sha(pdf), frozen_cases_verified={cid:stamp},
          acceptance_status="B_SCOPE_ACCEPTED_BY_AUTHORIZED_COORDINATOR_PENDING_SHARED_FYP_READBACK"))
    src = f"selection.lock {sha(lock)} / {cid} {stamp}"
    owner = "B / "+host
    board = root/"board"
    write(board, dict(spreadsheet_id="test", release_sha256=sha(release), acceptance_sha256=sha(acceptance),
          tasks=[["accept-case",paper,None,None,owner,None,None,src]+[None]*9+["release-id"]],
          handoffs=[["HANDOFF-accept-case","accept-case",paper,owner if fault!="owner" else "A",None,None,src]]))
    h = dict(board=str(board),board_sha256=sha(board),release=str(release),
             acceptance=str(acceptance),lock=str(lock),doi=doi)
    item = dict(case_id=cid,directory=folder.name,task=task.name,task_sha256=sha(task),
                operation_id="fresh", admission="host-transfer-v1", frozen_file=str(contract),
                paired_operation_id="old" if fault!="pair" else "wrong",
                reference=dict(case_id=cid,source="fig",metrics_sha256=q.wf.digest(metrics)))
    spec = dict(paper=paper,root=str(folder.parent),host=host,round_id="new",
                authorized=True,authorization_ref="user",paper_sha256=sha(pdf),handoff=h,selected=[item])
    selection = root/"selection"
    write(selection,spec)
    if fault in ("board","release","acceptance","lock","frozen"):
        (root/fault).write_bytes(b"changed")
    return selection, task


@pytest.mark.parametrize("fault",["board","release","acceptance","lock","frozen","owner",
                                  "host","pair","unreleased","active"])
def test_reject(tmp_path,fault):
    selection, task = example(tmp_path,fault)
    with pytest.raises(ValueError):
        q.prepare(selection,sha(selection))
    assert not q.register(task.parent).exists()


def test_transfer_dispatch_and_replay(tmp_path):
    selection, task = example(tmp_path)
    pin = q.prepare(selection,sha(selection))
    folder = task.parent
    frozen = q.wf.read(q.register(folder))
    owner = SimpleNamespace(root=folder,task=task,key="owner",identity=q.local.identity(q.wf.read(task)),
                            cfg=dict(fyp_sha256=pin,action="RUN_AND_REVIEW"))
    calls = []
    def no_release(service):
        calls.append(service.key)
        return {"state":"UNKNOWN"}
    assert q.dispatch(owner,no_release)["state"]=="HOLD_RECONCILE"
    with pytest.raises(ValueError,match="unbound or lost native ledger"):
        q.dispatch(owner,no_release)
    assert calls == ["owner"]
    q.verify_owners(folder.parent,frozen,pin)
    frozen["round_id"]="renamed"
    frozen["cases"]["sample"]["operation_id"]="another"
    with pytest.raises(ValueError,match="already registered"):
        q.claim_round(folder.parent,frozen,"changed")
