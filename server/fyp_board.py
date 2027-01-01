"""One-way publication of terminal native attempts. Never consulted by the solver."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile

from . import __version__, round_events

HEADER = ["Run ID","Task ID","Paper ID","设备","会话","状态","输入版本","技能版本",
          "新增迭代上限","已用迭代","保存点","日志/结果","下一步","更新时间"]
TAB = "运行与交接"
TARGET = "P2S_FYP_SPREADSHEET_ID"


def encode(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def public(value):
    """Never export paths, free-form reviewer replies, environment or raw errors."""
    if isinstance(value,str):
        if re.search(r"[/\\]{2}|[A-Za-z]:[/\\]|(?:^|\s)/\w|[\\]|@|(?i:token|secret|password|bearer|credential)",value):
            return None
        return value
    if type(value) in (int,float,bool):
        return value


def pick(obj, keys):
    if not isinstance(obj,dict):
        return {}
    return {k:public(obj[k]) for k in keys.split() if k in obj and public(obj[k]) is not None}


def release():
    path=Path(__file__).resolve().parents[1]/"RELEASE_MANIFEST.json"
    return __version__+(" "+hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "")


def record(doc,row,index,trial,event):
    if (row.get("submissions")!=1 or row.get("state") not in ("CLOSED","FAILED","TIMEOUT")
            or not all(row.get(k) for k in ("input_sha256","job_root_pid","job_created",
                                             "first_submit_ns","deadline_ns","operation_id"))):
        return
    host=socket.gethostname()
    keys="paper case_id operation_id job_root_pid job_created first_submit_ns deadline_ns input_sha256"
    identity=pick(row,keys)
    run="p2s-"+digest([host]+[row.get(k) for k in keys.split()])
    if trial.get("asset")!=row["input_sha256"]:
        trial={}
    events=round_events.describe(row)
    status=pick(events,"termination save reopen reopen_iterations actual_iterations")
    decision=trial.get("decision")
    scores={}
    if (row["state"]=="CLOSED" and row.get("exit_code")==row.get("active_at_close")==0
            and decision!="INVALID" and events.get("termination") in ("CONVERGED","SOLVER_RETURNED")):
        for name,values in (trial.get("scores") or {}).items():
            if public(name):
                scores[name]=pick(values,"unit reference actual mode error status formula source window")
    plan=trial.get("trial_plan") or {}
    change=pick(trial,"axis method reason elapsed_s selected_after")
    change.update(pick(plan,"method field prediction falsifier prior_asset source"))
    if plan:
        change["plan_sha256"]=digest(plan)
    if isinstance(trial.get("point"),dict):
        change["parameters"]={k:v for k,v in trial["point"].items() if public(k) and type(v) in (float,int)}
    if isinstance(trial.get("test_result"),dict):
        change["response"]=pick(trial["test_result"],"actual expected prediction_error status")
    summary=dict(round=index,kind="修订" if index else "首算",change=change,
                 decision=public(decision) or "NOT_RUN",scores=scores or "NOT_RUN",
                 evidence=pick(row,"terminal_sha256 output_sha256 independent_pid finished_ns revision_submit_ns exit_code active_at_close"),
                 **status)
    if row.get("error"):
        summary["error_sha256"]=digest(row["error"])
    payload=encode(summary)
    if len(payload.encode("utf-16-le"))>100000:  # Google Sheets' per-cell limit
        payload=encode(dict(detail=run+".json",sha256=digest(summary),decision=summary["decision"]))
    updated=datetime.fromtimestamp((row.get("finished_ns") or row["first_submit_ns"])/1e9,timezone.utc)
    next_step=pick(event.get("next_review"),"state next_action method")
    rounds=event.get("rounds") or []
    if index+1<len(rounds):
        next_step=pick(rounds[index+1],"axis method asset")
    cells=[run,public(doc.get("task_id")) or public(row.get("case_id")) or public(doc.get("case_id")),
           public(doc.get("paper")),host,encode(dict(identity,solver=public(row.get("solver")),
           case=public(row.get("case_id")),version=public((row.get("readback") or {}).get("version")))),
           row["state"],row["input_sha256"],release(),(row.get("returned") or {}).get("iteration_limit"),
           events.get("actual_iterations"),public(row.get("terminal_sha256")),payload,
           encode(dict(action=public(event.get("action")),review=next_step)),updated.isoformat()]
    return dict(cells=[str(x) if x is not None else "" for x in cells],detail=summary)


def publish(parent,task,rows,event):
    """After journal commit only. No network or worker launch without host configuration."""
    try:
        if not rows:
            return
        doc=json.loads(task.read_bytes())
        trials=event.get("rounds") or []
        folder=parent/".fyp-runs"
        target=os.getenv(TARGET)
        queued=False
        for index,row in enumerate(rows):
            trial=trials[index] if index<len(trials) else {}
            if not index and not trial and event.get("evidence"):
                file=Path(event["evidence"]).with_name("report.json")
                if file.is_file():
                    report=json.loads(file.read_bytes())
                    if (report.get("native_asset")==row.get("input_sha256")
                            and report.get("deadline_ns")==row.get("deadline_ns")
                            and report.get("native_events",{}).get("job_key")==round_events.describe(row).get("job_key")
                            and report.get("native_events",{}).get("job_key")):
                        trial=dict(asset=report["native_asset"],scores=report["metrics"])
            data=record(doc,row,index,trial,event)
            if not data:
                continue
            folder.mkdir(exist_ok=True)
            path=folder/(data["cells"][0]+".json")
            if not path.exists():
                with tempfile.NamedTemporaryFile(dir=folder,delete=False) as temp:
                    temp.write(encode(data).encode())
                try:
                    if os.name=="nt":
                        os.rename(temp.name,path)
                    else:
                        os.link(temp.name,path)
                except FileExistsError:
                    pass
                finally:
                    Path(temp.name).unlink(missing_ok=True)
            queued=True
        if queued and target:
            # No synchronous API calls inside an execution lock or guard.
            subprocess.Popen([sys.executable,"-I","-B","-c",
                "import sys;sys.path.insert(0,sys.argv[1]);from server.fyp_board import sync;sync(sys.argv[2])",
                str(Path(__file__).resolve().parents[1]),str(parent)],stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True,
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except Exception as exc:
        print("FYP journal retained; board pending",type(exc).__name__,file=sys.stderr)


def sync(parent,session=None):
    """Idempotent drain. A lost reply cannot append the same native attempt twice."""
    target=os.environ[TARGET]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+",target):
        raise ValueError("invalid spreadsheet ID")
    folder=Path(parent)/".fyp-runs"
    pending=[p for p in folder.glob("p2s-*.json") if not p.with_suffix("."+target+".sent").exists()]
    if not pending:
        return 0
    if session is None:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession
        credentials,_=google.auth.default(scopes=["https://www.googleapis.com/auth/spreadsheets"])
        session=AuthorizedSession(credentials)
    api="https://sheets.googleapis.com/v4/spreadsheets/"+target
    def get(url):
        response=session.get(api+url,timeout=15)
        response.raise_for_status()
        return response.json()
    sheets=get("?fields=sheets.properties")["sheets"]
    sheet,=[s["properties"]["sheetId"] for s in sheets if s["properties"]["title"]==TAB]
    if get("/values/"+TAB+"!A1:N1")["values"]!=[HEADER]:
        raise ValueError("board layout changed, retained locally")
    for file in sorted(pending,key=lambda p:p.stat().st_mtime_ns):
        data=json.loads(file.read_bytes())
        cells=data["cells"]
        run=cells[0]
        if file.is_symlink() or len(cells)!=len(HEADER) or file.stem!=run or not re.fullmatch("p2s-[0-9a-f]{64}",run):
            raise ValueError("invalid board projection")
        stamp=int(run[4:12],16)%2147483647 or 1
        # Sheets applies both operations atomically. Metadata IDs are unique
        # per spreadsheet. A collision with another key must never mark sent.
        tag=dict(metadataId=stamp,metadataKey="paper2simu",metadataValue=run,
                 location=dict(spreadsheet=True),visibility="DOCUMENT")
        values=[dict(userEnteredValue=dict(stringValue=v)) for v in cells]
        requests=[dict(createDeveloperMetadata=dict(developerMetadata=tag)),
                  dict(appendCells=dict(sheetId=sheet,rows=[dict(values=values)],fields="userEnteredValue"))]
        try:
            response=session.post(api+":batchUpdate",json=dict(requests=requests),timeout=15)
            response.raise_for_status()
        except Exception:
            if get("/developerMetadata/"+str(stamp))!=tag:
                raise
        file.with_suffix("."+target+".sent").touch()
    return len(pending)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path,help="directory containing the FYP journal")
    print(sync(parser.parse_args().root))
