"""No network, solver, host credentials or production receipts."""
import json
from types import SimpleNamespace

import pytest

from server import case_flow, fyp, fyp_board as board, vendor_connect as vendor
from test_score_binding import fixture


@pytest.mark.parametrize("host,expected", [("PC8","journal"), ("PC9","java")])
def test_reuse_config_does_not_create_session_or_transfer_grant(tmp_path,monkeypatch,capsys,host,expected):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    monkeypatch.setattr(vendor.socket,"gethostname",lambda: host)
    for machine in ("PC7","PC8","PC9"):
        monkeypatch.setattr(vendor,machine,machine if machine==host else None)
    fluent=tmp_path/"fluent.exe"
    comsol=tmp_path/"bin/win64/comsol.exe"
    monkeypatch.setattr(vendor,"V231",str(fluent))
    route=vendor.describe(tmp_path)
    assert route["route"]==expected
    for file in (fluent,comsol,tmp_path/"java/win64/jre/bin/java.exe"):
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_bytes(b"fixture")
    vendor.remember(dict(route,observed_version=route["version"],operation_id="foreign",token="secret"))
    active,other=(fluent,comsol) if expected=="journal" else (comsol,fluent)
    other.write_bytes(b"unrelated change")
    assert vendor.previous(route)
    assert vendor.main(SimpleNamespace(root=tmp_path,open=tmp_path/"reuse"))==0
    cached=json.loads(capsys.readouterr().out)
    assert cached["connection"]=="REUSED_CONFIGURATION" and not cached["live_session"]
    assert "foreign" not in vendor._cache().read_text() and "secret" not in vendor._cache().read_text()
    assert not (tmp_path/"reuse"/"readback.json").exists()
    active.write_bytes(b"modified")
    assert not vendor.previous(route)
    vendor._cache().write_text("bad cache")
    assert not vendor.previous(route)


def test_ordinary_selection_reused_and_grant_checked(tmp_path,monkeypatch):
    task,*_=fixture(tmp_path)
    doc=fyp.wf.read(task)
    task.write_text(json.dumps(dict(doc,fyp=True)))
    compiled=case_flow.run("new",task,False)["effective_task"]
    from pathlib import Path
    path=Path(compiled)
    frozen=fyp.wf.read(path)
    selection=tmp_path/"selection.json"
    raw=selection.read_bytes()
    selection.write_text(json.dumps(dict(fyp.wf.read(selection),authorized=False)))
    with pytest.raises(ValueError):
        fyp.dispatch(None,"new",path,True,None)
    assert not (tmp_path/"fyp.json").exists()
    selection.write_bytes(raw)
    calls=[]
    def intercept(mode,actual,execute,observations):
        calls.append((mode,actual,execute))
        raise RuntimeError("stop before native worker")
    for _ in range(2):
        with pytest.raises(RuntimeError,match="stop before"):
            fyp.dispatch(intercept,"new",task,True,None)
    reg=fyp.wf.read(tmp_path/"fyp.json")
    assert list(reg["cases"])==[path.name]
    assert reg["cases"][path.name]["reference"]["metrics_sha256"]==fyp.wf.digest(frozen["metrics"])
    assert calls==[("new",path,True)]*2


def rows():
    base=dict(paper="example",case_id="x",operation_id="op",solver="fluent",submissions=1,
              state="CLOSED",exit_code=0,active_at_close=0,job_root_pid=7,job_created=1.5,
              first_submit_ns=1000000000,deadline_ns=14401000000000,finished_ns=2000000000,
              input_sha256="first",terminal_sha256="sealed",independent_pid=42)
    return [base,dict(base,job_created=2.5,input_sha256="second",state="FAILED",exit_code=1,
                      finished_ns=3000000000,error="secret log")]


def example(tmp_path,monkeypatch):
    monkeypatch.delenv(board.TARGET,raising=False)
    task=tmp_path/"task.json"
    task.write_text(json.dumps(dict(paper="Example",private_review="secret")))
    monkeypatch.setattr(board.round_events,"describe",lambda r:dict(termination="CONVERGED"
        if r["state"]=="CLOSED" else "UNKNOWN",actual_iterations=231,reopen_iterations="MEASURED_ZERO"))
    trial=dict(asset="first",decision="VERIFY",point={"segments":24},
               scores={"dp":dict(actual=12,unit="Pa",reference=10,error=".2",status="FAIL",
                                 source=r"C:\private\secret")})
    revision=dict(trial,asset="second",decision="INVALID",axis="segments",
                  trial_plan={"research":{"review":"secret"},"prediction":"lower drop"})
    event=dict(action="DIAGNOSE",rounds=[trial,revision])
    for _ in range(2):
        board.publish(tmp_path,task,rows()+[dict(rows()[0],submissions=0)],event)
        assert len(list((tmp_path/".fyp-runs").glob("*.json")))==2
    return task,event


def test_native_events_do_not_count_replay_or_report_failed_scores(tmp_path,monkeypatch):
    task,event=example(tmp_path,monkeypatch)
    paths=list((tmp_path/".fyp-runs").glob("*.json"))
    assert len(paths)==2 and all(b"secret" not in p.read_bytes() for p in paths)
    first,second=sorted((json.loads(p.read_bytes()) for p in paths),key=lambda x:x["detail"]["round"])
    assert len(first["cells"])==14 and first["detail"]["scores"]["dp"]["status"]=="FAIL"
    assert first["detail"]["decision"]=="VERIFY"
    assert second["detail"]["scores"]=="NOT_RUN" and second["detail"]["change"]["axis"]=="segments"
    assert second["detail"]["decision"]=="INVALID"
    assert json.loads(first["cells"][4])["deadline_ns"]==14401000000000
    assert board.record({},rows()[0],0,event["rounds"][1],{})["detail"]["scores"]=="NOT_RUN"
    monkeypatch.setenv(board.TARGET,"sandbox")
    monkeypatch.setattr(board.subprocess,"Popen",lambda *a,**kw: (_ for _ in ()).throw(OSError()))
    board.publish(tmp_path,task,rows(),event)


class Sheets:
    def __init__(self):
        self.rows=[]
        self.tags={}
        self.offline=True

    def get(self,url,**kw):
        if self.offline:
            raise ConnectionError()
        if "developerMetadata/" in url:
            data=self.tags[int(url.split("/")[-1])]
        elif "/values/" in url:
            data={"values":[board.HEADER]}
        else:
            data={"sheets":[dict(properties=dict(title=board.TAB,sheetId=17))]}
        return SimpleNamespace(raise_for_status=lambda:None,json=lambda:data)

    def post(self,url,json,**kw):
        assert url.endswith(":batchUpdate")
        meta,append=json["requests"]
        tag=meta["createDeveloperMetadata"]["developerMetadata"]
        cells=append["appendCells"]
        assert cells["sheetId"]==17
        if tag["metadataId"] not in self.tags:
            self.tags[tag["metadataId"]]=tag
            self.rows.append([v["userEnteredValue"]["stringValue"] for v in cells["rows"][0]["values"]])
        raise TimeoutError("response lost after commit")


def test_board_outage_restart_and_lost_ack(tmp_path,monkeypatch):
    example(tmp_path,monkeypatch)
    monkeypatch.setenv(board.TARGET,"isolated")
    session=Sheets()
    with pytest.raises(ConnectionError):
        board.sync(tmp_path,session)
    session.offline=False
    assert board.sync(tmp_path,session)==2
    assert board.sync(tmp_path,session)==0
    for p in (tmp_path/".fyp-runs").glob("*.sent"):
        p.unlink()
    assert board.sync(tmp_path,session)==2 and len(session.rows)==2
    for tag in session.tags.values():
        tag["metadataValue"]="another-job"
    for p in (tmp_path/".fyp-runs").glob("*.sent"):
        p.unlink()
    with pytest.raises(TimeoutError):
        board.sync(tmp_path,session)
