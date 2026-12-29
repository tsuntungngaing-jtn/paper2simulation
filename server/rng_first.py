"""A host-authorized, reviewed coupled RNG first input. Never a retry grant."""
from hashlib import sha256
from pathlib import Path

from . import campaign, rng_native, science_workflow as wf, trial_policy
from .clinic_approval import sha
from .fyp_legacy import direct, require
from .revision_assets import immutable
from .windows_job import lock_input


def present(owner):
    # Interrupted publication must not silently restore the original recipe.
    return any((owner.folder/name).exists() for name in
               ("rng-first.json","rng-first-review.json","rng-first-coupled.java"))


def _locked(stack, path, stamp):
    stack.enter_context(lock_input(direct(path)))
    require(sha(path)==stamp, "changed first RNG evidence")


def _derive(owner, candidate, review):
    """Regenerate from the locked original. Never accept externally supplied Java."""
    doc=wf.read(owner.task)
    source=owner.root/owner.plan["recipe"]
    parent=sha(source)
    proposal=doc.get("numerical_verification",{}).get("experiments",{}).get(candidate,{})
    require(owner.cfg["action"]=="RUN_AND_REVIEW" and owner.plan["solver"]=="comsol"
            and not owner.cfg["r4"] and owner.cfg.get("governance")=="personal-v1"
            and owner.cfg["artifacts"][str(source.relative_to(owner.root))]==parent
            and owner.plan.get("case_sha256",parent)==parent and not proposal.get("veto")
            and trial_policy.enabled(doc) and doc["improvement"].get("research_agent") is True
            and doc.get("autonomy",{}).get("authorized",True) is True
            and doc.get("revision",{}).get("authorized",True) is True
            and not doc.get("calibration_plan") and not doc.get("rng_benchmark")
            and not doc.get("strict_reproduction"), "not a conditional RNG first trial")
    params=rng_native.verify(source.read_text(encoding="utf-8-sig"))
    require("stationary" not in params,"already using a revised stationary sequence")
    delta=review["delta"]
    require(delta=={"stationary":"coupled"} or (
            delta.get("stationary")=="extend" and set(delta)=={"stationary","subiterations"}
            and type(delta["subiterations"]) is int), "unexpected stationary change")
    revised=dict(params,**delta)
    data=rng_native.render(revised).encode()
    before,after=rng_native.signals(params),rng_native.signals(revised)
    require(sha256(data).hexdigest()==candidate!=parent
            and all(after.get(k)==v for k,v in before.items())
            and sorted(review["added"])==sorted(after.keys()-before.keys()),
            "different coupled RNG recipe or observations")
    opinion=review["independent_review"]
    require(review["operation"]==owner.cfg["operation_id"]
            and review["task_sha256"]==sha(owner.task)
            and review["original"]["NativeRecipe.java"]==parent
            and review["candidate"]["NativeRecipe.java"]==candidate
            and review["profile_and_artifacts_match"] is True
            and review["original_signals_unchanged"] is True
            and review["state"]=="HOLD" and review["native_run"] is False
            and type(review["submissions"]) is int and review["submissions"]==0
            and type(review["compile_exit"]) is int and review["compile_exit"]==0
            and review["first_submit_ns"] is review["deadline_ns"] is None
            and sorted(review["metrics"])==sorted(doc["metrics"])
            and opinion["status"]=="CONDITIONAL" and opinion["identity"].strip()
            and opinion["scope"].strip() and opinion["checks"].strip()
            and opinion["execution_authorized"] is False,
            "missing or mismatched independent conditional review")
    return data


def bind(owner, options, stack, *, observe=False):
    """The trusted stdio host pins the independent evidence and the decision covering this candidate."""
    from .fyp_managed import register
    path=owner.folder/"rng-first.json"
    prior=wf.read(direct(path)) if path.exists() else None
    require(options or (observe and prior), "original coupled RNG host binding required")
    require("fyp_sha256" in owner.cfg and owner.plan["solver"]=="comsol",
            "expected an original FYP COMSOL registration")
    frozen=wf.read(direct(register(owner.root)))
    case=frozen["cases"][owner.root.name]
    require(frozen["authorized"] is True and case["admission"]=="first-managed-v1"
            and case["never_submitted"] is True and case["task_sha256"]==sha(owner.task)
            and case["operation_id"]==owner.cfg["operation_id"], "wrong first RNG selection")
    if options:
        candidate,file,review_hash,ref,decision=options
        require(ref.strip() and ref==frozen["authorization_ref"] and decision.strip(),
                "missing original authority or first RNG decision")
        review_path=Path(file)
    else:
        candidate,review_hash,decision=prior["candidate"],prior["review_sha256"],prior["decision_ref"]
        review_path=owner.folder/"rng-first-review.json"
    _locked(stack,review_path,review_hash)
    review=wf.read(review_path)
    data=_derive(owner,candidate,review)
    record=dict(owner=owner.key,operation=owner.cfg["operation_id"],task_sha256=sha(owner.task),
                original=owner.asset_hash,candidate=candidate,review_sha256=review_hash,
                fyp_sha256=owner.cfg["fyp_sha256"],build_sha256=sha(owner.folder/"build.json"),
                decision_ref=decision,delta=review["delta"])
    receipt=owner.folder/"rng-first-review.json"
    asset=owner.folder/"rng-first-coupled.java"
    if prior is None:
        require(not observe and not campaign.ledger_rows(owner.task)
                and not (owner.folder/"submitted.json").exists(), "already submitted RNG case")
        immutable(receipt,review_path.read_bytes())
        immutable(asset,data)
    else:
        require(prior==record, "changed first RNG binding")
    _locked(stack,receipt,review_hash)
    _locked(stack,asset,candidate)
    rng_native.check_scope(wf.read(owner.task),asset)
    if prior is None:
        immutable(path,wf.encode(record).encode())
    _locked(stack,path,wf.digest(record))
    owner.rng_first=record
    owner.rng_asset=asset
    owner.asset_hash=candidate


def verify_snapshot(owner,row):
    pin=wf.read(owner.folder/"submitted.json")
    require(pin.get("rng_first")==owner.rng_first and pin["asset_sha256"]==row["input_sha256"]==owner.asset_hash
            and row["science_snapshot_sha256"]==wf.digest(pin)
            and sha(direct(Path(row["folder"])/"NativeRecipe.java"))==owner.asset_hash,
            "changed coupled RNG submission")
