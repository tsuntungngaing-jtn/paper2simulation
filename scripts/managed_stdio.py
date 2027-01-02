"""Host-enrolled local stdio transport. No command or path arguments."""
import os
from pathlib import Path
import sys

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--personal-archive",nargs=2,metavar=("REQUEST_SHA256","USER_DECISION_REF"))
    args=parser.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from server.managed_workflow import Service,create
    service=Service(os.environ["P2S_ENROLLMENT"],os.environ["P2S_ENROLLMENT_SHA256"],
                    enable_stop=os.environ.get("P2S_SCOPED_STOP")=="1")
    # This transport serves one pinned enrollment. Its independent workers
    # inherit the same installation even after another release is installed.
    if "COMSOL_ROOT" not in os.environ:
        import hashlib
        import json
        raw=service.file.read_bytes()
        if hashlib.sha256(raw).hexdigest()==service.key:
            root=json.loads(raw).get("solver_root")
            if root:
                os.environ["COMSOL_ROOT"]=root
    try:
        create(service,incident=os.environ.get("P2S_INCIDENT_ACTION"),
               personal=args.personal_archive).run(transport="stdio")
    finally:
        service.disconnect()
