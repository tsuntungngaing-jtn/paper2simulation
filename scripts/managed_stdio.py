"""Host-enrolled local stdio transport. No command or path arguments."""
import os
from pathlib import Path
import sys

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--personal-archive",nargs=2,metavar=("REQUEST_SHA256","USER_DECISION_REF"))
    parser.add_argument("--rng-recovery",nargs=3,metavar=("FAILED_TERMINAL_SHA256","REPAIR_SHA256","AUTHORIZATION_REF"),
                        help="Bind existing host authority for a missing RNG revision, never a baseline")
    parser.add_argument("--rng-stop-drill",action="store_true",
                        help="Only with existing authority for the disposable stop fixture")
    args=parser.parse_args()
    if args.rng_recovery and (args.personal_archive or os.environ.get("P2S_INCIDENT_ACTION")):
        parser.error("RNG recovery cannot be used for archival")
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from server.managed_workflow import Service,create
    service=Service(os.environ["P2S_ENROLLMENT"],os.environ["P2S_ENROLLMENT_SHA256"],
                    enable_stop=os.environ.get("P2S_SCOPED_STOP")=="1",
                    rng_recovery=args.rng_recovery,rng_stop_drill=args.rng_stop_drill)
    try:
        create(service,incident=os.environ.get("P2S_INCIDENT_ACTION"),
               personal=args.personal_archive).run(transport="stdio")
    finally:
        service.disconnect()
