"""Two independent temporary roots. Neither ledger is synthesized by a read."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from server import version_comparison as vc


@pytest.fixture
def pair(tmp_path):
    project=tmp_path.resolve()/"original"
    home=project/vc.HOME
    root=tmp_path.resolve()/"data"/vc.HOME/"trial"
    plan=dict(paper="paper", case_id="point", operation_id="paired", solver="fluent",
              experiment_id=root.name)
    identity=vc.local.identity(plan)
    key="a"*64

    def closed_job(path,pid):
        file=vc._ledger(path)
        folder=file.parent/"job"
        folder.mkdir(parents=True)
        terminal=folder/"terminal-c2.json"
        row=dict(plan,job_root_pid=pid,job_created=pid,submissions=1,first_submit_ns=pid,
                 deadline_ns=pid+vc.local.FOUR_HOURS_NS,finished_ns=pid+1,state="CLOSED",
                 active_at_close=0,folder=str(folder),workflow_owner=key,
                 input_sha256=vc.science.digest(pid))
        terminal.write_text(json.dumps(row))
        row["terminal_sha256"]=vc.local.fr._hash(terminal)
        with closing(sqlite3.connect(file)) as db:
            db.execute("CREATE TABLE cases(paper,id,op,data)")
            db.execute("INSERT INTO cases VALUES(?,?,?,?)",(*identity,json.dumps(row)))
            db.commit()
        return row

    parent=vc._parent_key(closed_job(project,10))
    child=closed_job(root,20)
    grant=dict(experiment_id=root.name,experiment_root=str(root),parent=parent)
    selection=home/"authorizations"/"trial.json"
    selection.parent.mkdir(parents=True)
    selection.write_text(json.dumps(grant))
    task=root/"task.json"
    task.write_text(json.dumps(dict(round_evidence=dict(selection=str(selection)))))
    loc=vc._location(root,selection)
    record=dict(grant,location=loc,identity=list(identity),workflow_owner=key,
                snapshot=dict(selection_sha256=vc.science.digest(grant)),built_sha256=child["input_sha256"])
    file=home/"registry"/vc._pair(plan)/selection.name
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps(record))
    return SimpleNamespace(root=root,home=home,task=task,plan=plan,identity=identity,key=key,
                           asset_hash=child["input_sha256"],selection=selection,record=file,
                           cfg=dict(comparison_location=loc,comparison_fyp_sha256="b"*64))


def test_read_original_registry_and_external_sibling(pair):
    assert vc.verify_location(pair)==pair.home
    assert vc._others(pair.home,pair.plan,None)=={pair.asset_hash}
    assert vc.record_root(pair.home,dict(experiment_id="legacy"))==pair.home/"legacy"
    with patch.object(vc.os,"listdir",side_effect=PermissionError):
        with pytest.raises(PermissionError):
            vc._records(pair.home,pair.plan)
    pair.record.write_text(json.dumps(dict(vc.science.read(pair.record),workflow_owner="c"*64)))
    with pytest.raises(ValueError):
        vc.verify_location(pair)
    with pytest.raises(ValueError):
        vc._others(pair.home,pair.plan,None)


@pytest.mark.parametrize("missing",["parent","child","registry","terminal","selection"])
def test_lost_evidence_never_recreated(pair,missing):
    file=dict(parent=vc._ledger(pair.home.parent),child=vc._ledger(pair.root),
              registry=pair.record,terminal=vc._ledger(pair.home.parent).parent/"job"/"terminal-c2.json",
              selection=pair.selection)[missing]
    file.unlink()
    with pytest.raises((OSError,ValueError)):
        vc.verify_location(pair)
    assert not file.exists()


def test_parent_copy_and_replacement(pair):
    ledger=vc._ledger(pair.home.parent)
    other=pair.home.parent.parent/"copy"
    vc._ledger(other).parent.mkdir(parents=True)
    vc._ledger(other).write_bytes(ledger.read_bytes())
    with pytest.raises(ValueError):
        vc._original(other,pair.plan,located=True)
    vc._ledger(other).replace(ledger)
    with pytest.raises(ValueError):
        vc.verify_location(pair)


def test_volume_lost_or_replaced_at_same_path(pair):
    record=vc.science.read(pair.record)
    pair.root.rename(pair.root.with_name("offline"))
    with pytest.raises((OSError,ValueError)):
        vc.record_root(pair.home,record)
    assert not pair.root.exists()
    pair.root.mkdir()
    with pytest.raises(ValueError):
        vc.record_root(pair.home,record)
    assert not vc._ledger(pair.root).exists()


def test_selection_must_remain_pinned_to_original_project(pair):
    moved=pair.root/"trial.json"
    moved.write_bytes(pair.selection.read_bytes())
    pair.task.write_text(json.dumps(dict(round_evidence=dict(selection=str(moved)))))
    with pytest.raises(ValueError):
        vc.verify_location(pair)
    pair.selection.write_text(json.dumps(dict(vc.science.read(pair.selection),authorization_ref="changed")))
    with pytest.raises(ValueError):
        vc.record_root(pair.home,vc.science.read(pair.record))


def test_pinned_terminal_content_changed(pair):
    terminal=vc._ledger(pair.home.parent).parent/"job"/"terminal-c2.json"
    terminal.write_text("{}")
    with pytest.raises(ValueError):
        vc.verify_location(pair)


def test_terminal_from_another_job_cannot_replace_original(pair):
    ledger=vc._ledger(pair.home.parent)
    foreign=vc._ledger(pair.root).parent/"job"/"terminal-c2.json"
    (ledger.parent/"job"/foreign.name).write_bytes(foreign.read_bytes())
    with closing(sqlite3.connect(ledger)) as db, db:
        row=vc.local.snapshot(db,pair.plan)
        row["terminal_sha256"]=vc.local.fr._hash(foreign)
        db.execute("UPDATE cases SET data=?",(json.dumps(row),))
    with pytest.raises(ValueError):
        vc.verify_location(pair)
