"""Verify a host-pinned FYP allocation export. No network, credentials or legacy DB."""
from pathlib import Path
import re
import sqlite3
import time
from contextlib import closing

from . import local_cases, science_workflow as wf
from .fyp_legacy import require, direct, sha


def pinned(path, digest):
    file = direct(Path(path))
    require(sha(file) == digest, "changed handoff evidence")
    return file


def previous(parent, path, frozen, prior_id):
    from .fyp_managed import verify_owners, neighbors
    file = direct(Path(path))
    require(file.name == "fyp.json" and file.parent.parent == parent.parent
            and file.parent != parent, "unrelated receiving workspace")
    old = wf.read(file)
    pin = sha(file)
    require(old["host"] == frozen["host"] and old["paper"] == frozen["paper"]
            and old["handoff"]["board_sha256"] == frozen["handoff"]["board_sha256"]
            and list(old["cases"].values())[-1]["case_id"] == prior_id, "wrong transfer order")
    verify_owners(file.parent, old, pin)
    journal = direct(file.parent / ".fyp.sqlite3")
    done = {}
    with closing(sqlite3.connect(journal.as_uri()+"?mode=ro", uri=True)) as db:
        for p, key, event in db.execute("SELECT * FROM journal ORDER BY rowid"):
            require(p == pin and key in old["cases"], "foreign transfer event")
            done[key] = wf.decode(event)
    require(all(done.get(k, {}).get("complete") is True for k in old["cases"]),
            "preceding transfer still in progress")
    neighbors(file.parent, old["cases"], None, done)


def allocation(frozen):
    h = frozen.get("handoff")
    require(h and all(c.get("admission") == "host-transfer-v1" for c in frozen["cases"].values()),
            "missing or mixed host transfer")
    # This digest comes from the independently read back assignment, via the
    # reviewed selection. Do not derive trust from files in the case directory.
    board = wf.read(pinned(h["board"], h["board_sha256"]))
    release = wf.read(pinned(h["release"], board["release_sha256"]))
    accepted = wf.read(pinned(h["acceptance"], board["acceptance_sha256"]))
    src, dst = release["issuer"], accepted["receiver"]
    prefix = src.lower()+"_"
    order = "frozen_cases_in_order" if "frozen_cases_in_order" in release else "frozen_water_cases_in_order"
    ids = release[order]
    lock = release["selection_sha256"]
    require(src and dst and src != dst and release["historical_owner"] == src
            and release["intended_sole_receiver"] == dst
            and accepted["receiver_host"] == frozen["host"]
            and accepted["release_receipt_id"] == release["receipt_id"]
            and accepted["release_sha256"] == board["release_sha256"]
            and release["instruction_acknowledged"] is True
            and release["release_status"] == f"RELEASED_BY_{src}_PENDING_SOLE_ACCEPTANCE_BY_{dst}"
            and accepted["acceptance_status"] == f"{dst}_SCOPE_ACCEPTED_BY_AUTHORIZED_COORDINATOR_PENDING_SHARED_FYP_READBACK"
            and release[prefix+"future_submission"] is False
            and release[prefix+"future_scheduling"] is False
            and release[prefix+"local_duplicate_claim_found"] is False
            and release[prefix+"local_new_operations_in_flight"] == 0, "unreleased or conflicting owner")
    require(release["paper"] == accepted["paper"] == frozen["paper"]
            and release["doi"] == accepted["doi"] == h["doi"]
            and accepted["original_source_pdf_sha256"] == frozen["paper_sha256"]
            and lock == accepted["selection_sha256"]
            and ids == accepted[order] == [r["case_id"] for r in release["cases"]]
            and len(ids) == len(set(ids)) and set(ids) == set(accepted["frozen_cases_verified"]),
            "different frozen study")
    old = {}
    require(board["spreadsheet_id"] and len(board["tasks"]) == len(board["handoffs"]) == len(ids),
            "incomplete FYP readback")
    for r, row, hand in zip(release["cases"], board["tasks"], board["handoffs"]):
        cid = r["case_id"]
        task_id = accepted["acceptance_id"]+"-"+cid
        source = f"selection.lock {lock} / {cid} {accepted['frozen_cases_verified'][cid]}"
        require(row[:2] == [task_id, frozen["paper"]] and
                hand[:3] == ["HANDOFF-"+task_id, task_id, frozen["paper"]]
                and row[4] == hand[3] == dst+" / "+frozen["host"]
                and row[7] == hand[6] == source and release["receipt_id"] in row[17],
                "conflicting FYP allocation")
        start, end = int(r["first_submit_ns"]), int(r["deadline_ns"])
        require(r["terminal"] == "CLOSED" and r["action"] == "EXPIRED_UNMET"
                and r["complete"] is True and r["physical_pass"] is False
                and r["scientific_pass"] is False and r["all_active_at_close_zero"] is True
                and r["all_exit_zero"] is True and r["native_jobs"] == len(r["job_root_pids"]) > 0
                and all(type(pid) is int and pid > 0 for pid in r["job_root_pids"])
                and start > 0 and end-start == local_cases.FOUR_HOURS_NS and end <= time.time_ns()
                and all(re.fullmatch("[0-9a-f]{64}", r[k]) for k in
                        ("journal_sha256", "native_ledger_sha256", "terminal_sha256")),
                "unresolved source Job")
        old[cid] = r["old_operation"].strip().casefold()
    require(len(set(old.values())) == len(ids) and all(old.values()), "ambiguous source operation")
    return ids, old, release, accepted


def check(parent, frozen):
    h = frozen.get("handoff")
    ids, old, release, accepted = allocation(frozen)
    pinned(h["lock"], release["selection_sha256"])
    cases = list(frozen["cases"].values())
    chosen = [c["case_id"] for c in cases]
    require(chosen[0] in ids, "ambiguous source case")
    offset = ids.index(chosen[0])
    require(ids[offset:offset+len(chosen)] == chosen, "changed transfer order")
    if offset:
        require(h.get("previous_round"), "missing preceding receiving round")
        previous(parent, h["previous_round"], frozen, ids[offset-1])
    for c in cases:
        cid = c["case_id"]
        require(c["paired_operation_id"] == release["cases"][ids.index(cid)]["old_operation"]
                and c["operation_id"].strip().casefold() not in old.values()
                and "never_submitted" not in c and not any(k.startswith("legacy") for k in c),
                "wrong historical pair or reused operation")
        pinned(c["frozen_file"], accepted["frozen_cases_verified"][cid])
