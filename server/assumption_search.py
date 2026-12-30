"""Deterministic bounded proposals from comparable, evaluated native checkpoints."""

import math
from decimal import Decimal
from itertools import pairwise

from .science_review import number


def loss(scores):
    residuals = {}
    for name, s in scores.items():
        if s["status"] not in ("PASS", "FAIL"):
            raise ValueError("missing metric cannot be fitted")
        scale = (
            number(s["abs_tol"])
            if s["mode"] == "absolute"
            else abs(number(s["reference"])) * Decimal("0.15")
        )
        residuals[name] = str((number(s["actual"]) - number(s["reference"])) / scale)
    if not residuals:
        raise ValueError("empty targets")
    return residuals


def retain(best, trial):
    from .numerical_verification import supported
    if not supported(trial):
        return False
    if best is None:
        return True
    old, new = best["residuals"], trial["residuals"]
    if old.keys() != new.keys():
        raise ValueError("different targets")
    if any(abs(Decimal(old[k])) < 1 <= abs(Decimal(new[k])) for k in old):
        return False

    def rank(r):
        a = [abs(Decimal(v)) for v in r.values()]
        return max(a), sum(a)

    return rank(new) < rank(old)


def observe(out, trial, error=None):
    """Record the same incumbent and decision for CLI and managed correction loops."""
    old=out.get("best")
    if error:
        trial.update(decision="INVALID",reason=error)
        trial.pop("residuals",None)
        trial.pop("objective",None)
    elif trial.get("residuals") and retain(old,trial):
        out["best"]=trial
        trial["decision"]="KEEP"
    else:
        trial.setdefault("decision","REVERT")
    trial["selected_after"]=(out.get("best") or {}).get("asset")
    out["feedback"]=feedback(out["history"])


def feedback(history):
    """Keep failed observations out of model fitting. Compare against the retained solve."""
    if not history:
        return {}
    latest=history[-1]
    previous=next((t for t in reversed(history[:-1]) if t.get("decision")=="KEEP"),None)
    anchor=latest if latest.get("decision")=="KEEP" else previous
    note=dict(decision=latest.get("decision"),retained=(anchor or {}).get("asset"),
              previous=(previous or {}).get("asset"),reason=latest.get("reason"),
              termination=(latest.get("events") or {}).get("termination"))
    if latest.get("decision") in ("INVALID","HOLD","SUPERSEDED"):
        note["action"]="diagnose_without_fitting"
    elif latest.get("decision")=="REVERT":
        note["action"]="restore_incumbent"
    else:
        note["action"]="check_targets"
    if anchor and anchor.get("residuals"):
        signed=anchor["residuals"]
        worst=max(signed,key=lambda k:abs(Decimal(str(signed[k]))))
        note.update(worst=worst,signed_error=str(signed[worst]),point=anchor.get("point"))
    if (previous and previous.get("residuals") and latest.get("residuals")
            and latest.get("decision") in ("KEEP","REVERT")
            and previous["residuals"].keys()==latest["residuals"].keys()):
        from .numerical_verification import supported
        if supported(latest):
            note["absolute_error_change"]={
                k:str(abs(Decimal(str(value)))-abs(Decimal(str(previous["residuals"][k]))))
                for k,value in latest["residuals"].items()}
    return note


def propose(bounds, history, best):
    """Try a signed bracket, then OAT endpoints, then bisect around the incumbent."""
    if not best:
        return None,"NO_VALID_ANCHOR"
    center = best["point"]
    seen = [r["point"] for r in history]
    worst = max(best["residuals"], key=lambda k: abs(Decimal(best["residuals"][k])))
    options = []
    for name, (lo, hi) in sorted(bounds.items()):
        line = [
            r
            for r in history
            if r.get("residuals") and worst in r["residuals"]
            and r.get("decision") not in ("INVALID","SUPERSEDED","HOLD")
            and name in r["point"] and all(r["point"].get(k) == v for k, v in center.items() if k != name)
        ]
        line.sort(key=lambda r: r["point"][name])

        def add(priority, value, method, name=name, lo=lo, hi=hi):
            point = {**center, name: value}
            if math.isfinite(value) and lo <= value <= hi and point not in seen:
                options.append((priority, name, value, point, method))

        for a, b in pairwise(line):
            left, right = a["point"][name], b["point"][name]
            ra, rb = Decimal(a["residuals"][worst]), Decimal(b["residuals"][worst])
            if ra * rb < 0:
                ratio = ra / (ra - rb)
                if Decimal("0.1") <= ratio <= Decimal("0.9"):
                    add(
                        0,
                        float(number(left) + (number(right) - number(left)) * ratio),
                        "bracket_secant",
                    )
                add(1, left / 2 + right / 2, "bracket_bisection")
        add(2, lo, "oat_lower")
        add(2, hi, "oat_upper")
        for a, b in pairwise(line):
            left, right = a["point"][name], b["point"][name]
            if center[name] in (left, right):
                add(
                    3 - 0.5 * (right - left) / (hi - lo),
                    left / 2 + right / 2,
                    "local_bisection",
                )
        # Previously a failed midpoint could exhaust a continuous axis even
        # though most of the permitted interval had never been explored.
        if hi>lo and name!="property_case":
            used=sorted({lo,hi,*(p[name] for p in seen if name in p and lo<=p[name]<=hi
                         and all(p.get(k)==v for k,v in center.items() if k!=name))})
            for a,b in pairwise(used):
                x=a/2+b/2
                if a<x<b and not any(math.isclose(x,v,rel_tol=1e-12) for v in (a,b)):
                    add(5-(b-a)/(hi-lo),x,"untried_interval")
    if options:
        _, _, _, point, method = min(options, key=lambda o: o[:3])
        return point, method
    return None, "EXHAUSTED"


def choose_pool(pool, history, proposal, bounds):
    unused = [p for p in pool if not any(r["point"] == p for r in history)]
    if not unused:
        return None

    def distance(p):
        return sum(
            ((p[k] - proposal[k]) / (hi - lo)) ** 2 for k, (lo, hi) in bounds.items()
        )

    return min(unused, key=distance)
