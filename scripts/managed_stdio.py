"""Host-enrolled local stdio transport. No command or path arguments."""
import os
from pathlib import Path
import sys

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--personal-archive",nargs=2,metavar=("REQUEST_SHA256","USER_DECISION_REF"))
    parser.add_argument("--rng-recovery",nargs=3,metavar=("FAILED_TERMINAL_SHA256","REPAIR_SHA256","AUTHORIZATION_REF"),
                        help="Bind the original failed release, proposed repair and existing host authority")
    parser.add_argument("--rng-evidence",nargs=2,metavar=("FILE","SHA256"),
                        help="Supply a local JSON review_sha256, source and text for an existing RNG HOLD")
    parser.add_argument("--rng-fields",nargs=2,metavar=("ZIP","SHA256"),
                        help="Read-only review of additional measurements on an existing CLOSED RNG solution")
    parser.add_argument("--rng-first-coupled",nargs=5,
                        metavar=("CANDIDATE_SHA256","REVIEW_FILE","REVIEW_SHA256","AUTHORIZATION_REF","DECISION_REF"),
                        help="Bind a reviewed coupled RNG recipe to its unsubmitted conditional first trial")
    args=parser.parse_args()
    if (args.rng_recovery or args.rng_first_coupled or args.rng_fields) and (args.personal_archive or os.environ.get("P2S_INCIDENT_ACTION")):
        parser.error("RNG recovery cannot be used for archival")
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from server.managed_workflow import Service,create
    service=Service(os.environ["P2S_ENROLLMENT"],os.environ["P2S_ENROLLMENT_SHA256"],
                    enable_stop=os.environ.get("P2S_SCOPED_STOP")=="1",
                    rng_recovery=args.rng_recovery,rng_first=args.rng_first_coupled,rng_evidence=args.rng_evidence,
                    rng_fields=args.rng_fields)
    try:
        create(service,incident=os.environ.get("P2S_INCIDENT_ACTION"),
               personal=args.personal_archive).run(transport="stdio")
    finally:
        service.disconnect()
