"""Post-run RNG observations for diagnosis, never a solver or error certificate."""
from collections import Counter
from hashlib import sha256
import math
from pathlib import Path
import re

from .fyp_legacy import direct
from .managed_job import require
from .rng_newton import decode


TAG = r"\brng(?:Fluid|Inlet|Wall)[A-Za-z]+(?:minimum|maximum)\b"


def extrema(text):
    """Preserve invalid counts by column. Do not serialize NaN or infer rejected steps."""
    names = []
    counts = Counter()
    samples = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("%"):
            tags = re.findall(TAG, line)
            if tags:
                require(not names and len(set(tags)) == len(tags), "ambiguous probe columns")
                names = tags
            continue
        fields = line.split()
        require(names and len(fields) == len(names)+1 and math.isfinite(float(fields[0])),
                "unmatched probe columns")
        samples += 1
        counts.update(name for name, value in zip(names, fields[1:]) if not math.isfinite(float(value)))
    require(samples, "missing outer observations")
    return dict(samples=samples, columns=len(names), nonfinite=dict(counts), invalid=sum(counts.values()))


def diagnostics(row):
    # Logs are supplemental snapshots. They were not part of the old terminal seal.
    result = dict(sha256={}, warnings=[], unavailable=[], scope="outer observations only")
    try:
        folder = Path(row["ready"]["folder"])
        require(folder.parent == Path(row["folder"]) and folder.resolve(strict=True) == folder
                and folder == Path(row["readback"]["folder"]), "unbound probe folder")
    except (ValueError, KeyError, TypeError, OSError):
        result["unavailable"].append("probe folder")
        return result
    for name in ("progress.log", "native.log", "rng-extrema.txt"):
        try:
            raw = direct(folder/name).read_bytes()
            result["sha256"][name] = sha256(raw).hexdigest()
            text = decode(raw)
            if name == "rng-extrema.txt":
                result["outer"] = extrema(text)
                if result["outer"]["invalid"]:
                    result["warnings"].append("Nonfinite outer probe samples. See counts by column.")
            elif name == "progress.log":
                warnings = [s for s in text.splitlines() if re.match(r"\s*(?:Warning|警告)[:：]", s, re.I)]
                result["warning_lines"] = len(warnings)
                result["probe_warnings"] = sorted(set(re.findall(TAG, "\n".join(warnings))))
                if warnings:
                    result["warnings"].append("Native progress warnings recorded. Inspect the original progress log.")
                if re.search(r"\bd\s+算子|d operator|operator ['\"]?d\b", text, re.I):
                    result["warnings"].append("Check the derivative evaluation side in the native probe warning.")
                result["solver_versions"] = sorted(set(re.findall(r"COMSOL ([0-9.]+) progress", text)))
                result["solution_tags"] = sorted(set(re.findall(r"\((sol\d+)\)", text)))
            else:
                result["missing_probes"] = sorted(set(re.findall("RNG probe UNKNOWN ("+TAG+")", text)))
                if result["missing_probes"]:
                    result["warnings"].append("Fluid side unresolved. Probe omitted.")
                result["reported_settings"] = sorted(set(s for s in text.splitlines()
                    if s.startswith(("RNG stopping ", "RNG study "))))
        except (OSError, ValueError):
            result["unavailable"].append(name)
    return result


def saved(folder, doc, report, trial):
    """Bind the read-only supplement inside the existing immutable next-review packet."""
    from . import campaign, managed_job, round_events, science_workflow as wf
    from .managed_workflow import Enrollment, expired
    owner = managed_job.binding.get()
    verification = trial.get("verification") or {}
    if ("probe_diagnostics" not in verification or not isinstance(owner, Enrollment)
            or owner.plan["solver"] != "comsol" or trial.get("decision") == "INVALID"):
        return
    managed_job.check_open()
    rows = campaign.ledger_rows(owner.task)
    base, row = rows[0], rows[-1]
    if expired(base):
        return
    binding = verification["binding"]
    require(owner.folder == folder and wf.read(owner.task) == doc
            and binding["verification"] == report["binding"]["verification_sha256"]
            == wf.digest(doc["numerical_verification"]) and report["deadline_ns"] == base["deadline_ns"],
            "changed RNG review scope")
    owner.check(row, base)
    rb = row["readback"]
    events = round_events.describe(row)
    require(row["state"] == "CLOSED" and events["reopen"] == events["save"] == "VERIFIED"
            and events["job_key"] == trial["events"]["job_key"] == binding["job"]
            and row["input_sha256"] == trial["asset"] == verification["asset"]
            and row["terminal_sha256"] == binding["terminal"] and row["plan_sha256"] == binding["plan"]
            and row["independent_sha256"] == binding["independent"] and wf.digest(rb) == binding["readback"]
            and diagnostics(row) == verification["probe_diagnostics"], "changed RNG evidence")
    if expired(base):
        return
    return dict(owner=owner.key, identity=list(owner.identity), experiment=owner.plan.get("experiment_id"),
                job=binding["job"], asset=trial["asset"], terminal_sha256=binding["terminal"],
                independent_pid=row["independent_pid"], independent_sha256=binding["independent"],
                mph_sha256=rb["mph_sha256"], csv_sha256=rb["csv_sha256"],
                first_submit_ns=base["first_submit_ns"], deadline_ns=base["deadline_ns"],
                task_sha256=wf.digest(doc), verification_sha256=binding["verification"],
                supplemental_logs=verification["probe_diagnostics"]["sha256"], execution_authorized=False)
