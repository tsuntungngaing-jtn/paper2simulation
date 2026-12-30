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


def saved(folder, doc, report, trial, packet):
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
    snapshot = dict(owner=owner.key, identity=list(owner.identity), experiment=owner.plan.get("experiment_id"),
                job=binding["job"], asset=trial["asset"], terminal_sha256=binding["terminal"],
                independent_pid=row["independent_pid"], independent_sha256=binding["independent"],
                mph_sha256=rb["mph_sha256"], csv_sha256=rb["csv_sha256"],
                first_submit_ns=base["first_submit_ns"], deadline_ns=base["deadline_ns"],
                task_sha256=wf.digest(doc), verification_sha256=binding["verification"],
                supplemental_logs=verification["probe_diagnostics"]["sha256"], execution_authorized=False)
    if getattr(owner,"rng_fields",None):
        snapshot["field_evidence"] = field_evidence(owner, doc, row, snapshot, packet)
    return snapshot


def field_evidence(owner, doc, row, saved, packet):
    """Only the enrolled local host can supply a pinned archive. Never run its scripts."""
    from io import BytesIO
    from zipfile import ZipFile, BadZipFile
    from . import rng_fields, rng_native, science_workflow as wf
    from .clinic_approval import sha
    from .revision_assets import immutable, record_path

    path, pin = owner.rng_fields
    raw = direct(record_path(Path(path))).read_bytes()
    require(sha256(raw).hexdigest() == pin.lower(), "changed field archive")
    names = ("bindings.json","fields.json","individual-probes.json","settings.json")
    try:
        with ZipFile(BytesIO(raw)) as z:
            require(len(z.namelist()) == len(set(z.namelist())), "duplicate field archive member")
            files = {k:z.read(k) for k in (*names,"independent.tsv","review-receipt.json")}
            lines = z.read("SHA256SUMS").decode("utf-8-sig").splitlines()
            hashes = {name:h for h,name in (line.split() for line in lines)}
            require(len(lines) == len(hashes) and all(sha256(data).hexdigest() == hashes[k]
                    for k,data in files.items()), "changed field archive member")
    except (KeyError, BadZipFile) as exc:
        raise ValueError("incomplete field archive") from exc

    def read(name):
        return wf.decode(files[name].decode("utf-8-sig"))

    ref = read("review-receipt.json")
    key = ref["review_key"]
    require(re.fullmatch("[0-9a-f]{64}",key) and packet["mode"] == "READ_ONLY"
            and packet["execution_authorized"] is False and saved["owner"] == ref["enrollment_sha256"]
            and ref["task_sha256"] in (sha(owner.task),wf.digest(doc))
            and ref["experiment"] == saved["experiment"] and ref["mph_sha256"] == saved["mph_sha256"]
            and hashes["independent.tsv"] == saved["independent_sha256"]
            and all(ref[k] == row[k] for k in ("operation_id","terminal_sha256","input_sha256","plan_sha256",
                    "job_root_pid","independent_pid","independent_sha256","submissions","exit_code","active_at_close"))
            and all(str(ref[k]) == str(row[k]) for k in ("first_submit_ns","deadline_ns","finished_ns")),
            "wrong saved solution, reader, operation or clock")

    def previous(part):
        name = "next-review-"+part+key+".json"
        data = direct(record_path(owner.folder/name)).read_bytes()
        require(sha256(data).hexdigest() == ref["record_hashes"][name],"changed original review")
        return wf.decode(data.decode("utf-8-sig"))

    prior = previous("")
    answer = previous("answer-")
    prior_saved = dict(prior["numerical_followup"]["saved_rng"])
    earlier = prior_saved.pop("field_evidence", None)
    require(wf.digest({k:v for k,v in prior.items() if k!="remaining_s"}) == key
            and prior_saved == saved and prior["mode"] == "READ_ONLY" and prior["execution_authorized"] is False
            and answer["state"] == "REVIEWED" and [r["role"] for r in answer["reviews"]] == ["propose","review"]
            and answer == ref["answer"], "unbound prior field review")

    recipe = direct(Path(row["folder"])/"NativeRecipe.java").read_bytes()
    require(sha256(recipe).hexdigest() == saved["asset"],"changed original recipe")
    # Match the universal-newline Java reader only after checking the exact original bytes.
    params = rng_native.verify(recipe.decode("utf-8-sig").replace("\r\n","\n"))
    bindings,fields,probes,settings = map(read,names)
    require("field"+str(row["job_root_pid"]) in fields or "field" in fields, "wrong measurement job")
    observations = rng_fields.summarize(params,row["readback"]["quantities"],bindings,fields,probes,settings)
    # A second copy, a different ZIP layout or a rewritten narrative is not new evidence.
    supplement = dict(observations=observations, prior_review=key, execution_authorized=False)
    if earlier and earlier["observations"] == observations:
        supplement = earlier
    trace = dict(archive_sha256=pin.lower(), source={k:hashes[k] for k in files}, prior_review=key,
                 terminal=row["terminal_sha256"], observations=wf.digest(observations))
    immutable(owner.folder/("rng-fields-"+pin.lower()+".json"),wf.encode(trace).encode())
    return supplement
