"""Optional references for hypothesis generation. Never used for eligibility or scoring."""
import re

GUIDANCE = (" Use applicable review_only leads to test alternatives. They are not observations, "
            "requirements or authorization. If used, cite the ID in the existing explanation.")

# Source digests are of the original publisher documents, not of simulated results.
MANUALS = {
    "SegOuter": ("comsol", "6.3", "segtermonres|segterm|segregated|分离求解", "Segregated",
        "https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_solver.51.41.html",
        "8e5e179ce19b5b7441eba07d789263a6913ce7eddb76714013d98b675a8102e2",
        "For segterm=tol check active tolerance and ntolfact. segtermonres=off uses solution error. Separate outer groups from inner Newton estimates. A printed estimate alone cannot identify the stop reason."),
    "SegStep": ("comsol", "6.3", "subntolfact|subtermonres|submincfl|subtermconst", "SegregatedStep",
        "https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_solver.51.42.html",
        "1e206fd023841b5545fe554f71e5eb74de2c32694872e1dbb85b0039c4e02498",
        "Check the active group method before interpreting substep limits or subntolfact. Inner termination does not establish outer convergence."),
    "PseudoTime": ("comsol", "6.3", "cflcmp|submincfl|pseudo time|伪时间", "About the Stationary Solver",
        "https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_ref_solver.36.118.html",
        "033c020017b9a0cc4191e3883c31897c2283c62d5080e7229f662f4df566d49e",
        "Compare the complete outer error sequence with the normalized pseudo-time CFL progression. A rounded ratio of one or final CFLCMP matching its target cannot alone certify convergence."),
    "HeatBalance": ("comsol", "6.3", "net_h_w|heat_w|heat balance|热量|热平衡", "Heat and Energy Balance",
        "https://doc.comsol.com/6.3/doc/com.comsol.help.heat/heat_ug_theory.07.110.html",
        "5608f3d9f8523878f5571335e1b91f034f90c33d3b5b359e71459ca46d207882",
        "Keep the original control volume and sign. Separate port enthalpy, conduction, wall input and losses. Check heated footprint versus exposed area and heater setpoint versus actual surface temperature. Internal interfaces cancel across adjacent volumes."),
    "FaceFlux": ("fluent", "24.2", "sv_flux|mass-weighted average|质量加权平均", "25.3 Surface Integration",
        "https://ansyshelp.ansys.com/public/Views/Secured/corp/v242/en/flu_th/flu_th_SurfaceIntegration.html",
        "c91c18c8131b0b1690708915b1ac001d78f0ac1f9130c64a17568f8b2c75a792",
        "Distinguish area averages, mass-weighted averages and signed net transport. Check face normals and reverse flow. Preserve the original pressure stations and static or total definition."),
    "WaterViscosity": ("", "", "water viscosity|水黏度|水粘度", "IAPWS R12-08 pp. 5–9",
        "https://iapws.org/technical-guidance/release/viscosity.download",
        "6e89cafb61618f38aeca88a5740181948db7300d2b4beafbb4228bb164657bef",
        "For ordinary liquid water at ambient conditions, compare local temperature and density against the implemented viscosity. A negligible viscosity change weakens a thermal explanation for changed pressure loss. Do not replace frozen properties."),
}


def reference(key):
    solver, version, _, locator, url, sha, summary = MANUALS[key]
    return dict(id=key, source_id=url, locator=locator, source_sha256=sha,
                book=f"{solver.upper()} {version}".strip() or "IAPWS",
                summary=summary, use="review_only", status="candidate", pack="PortableCFD",
                relation="direct", path=[])


def manuals(question):
    text = question.casefold()
    versions = set(re.findall(r"(?<!\d)(?:2\d|6)\.\d+(?!\d)", text))
    versions.update(y+"."+r for y,r in re.findall(r"20(\d\d)\s*r([12])", text))
    return [reference(key) for key,(solver,version,pattern,*_) in MANUALS.items()
            if (not solver or (solver in text and versions == {version}
                and not ("comsol" in text and "fluent" in text)))
            and re.search(pattern, text)]


def _fluent_242(*records):
    """Check only supplied solver metadata. Never open a plan path from a task."""
    solvers = set()
    versions = set()
    for row in records:
        if not isinstance(row, dict):
            continue
        if row.get("solver"):
            solvers.add(str(row["solver"]).strip().lower())
        if row.get("version") not in (None, ""):
            match = re.fullmatch(r"(?:fluent\s+)?24\.2(?:\.(\d+))?", str(row["version"]).strip(), re.I)
            if not match:
                return False
            versions.add(match[1])
    return solvers == {"fluent"} and bool(versions) and len(versions - {None}) <= 1


def _water(model, plan, physics):
    names = []
    for record in (model, plan, physics):
        if not isinstance(record, dict):
            continue
        for scope in (record, record.get("built"), record.get("materials"), record.get("flow")):
            if not isinstance(scope, dict):
                continue
            for key in ("fluid", "fluid_material", "medium", "coolant"):
                value = scope.get(key)
                if isinstance(value, dict):
                    labels = [value[k] for k in ("material", "material_name") if k in value]
                    if not labels:
                        continue
                else:
                    labels = [value]
                for label in labels:
                    if isinstance(label, str) and label.strip():
                        names.append(label.strip().casefold())
    if names and not set(names) <= {"water", "water-liquid", "liquid water", "水", "液态水"}:
        return False
    # A built region is a topology claim, not a fluid name. Cross-check it
    # against the frozen operating conditions, never against a file or zone alias.
    if not isinstance(model, dict) or not isinstance(plan, dict):
        return bool(names)
    required, built = model.get("required"), model.get("built")
    if not isinstance(required, list) or "water" not in required:
        return bool(names)
    if not isinstance(built, dict) or not built.get("water") or "air" in required or built.get("air"):
        return False
    conditions = plan.get("conditions")
    if not isinstance(conditions, dict) or not conditions:
        return bool(names)
    # Observations need no applicability label (numerical_verification.condition).
    # A supplied label still has to agree. Responses alone cannot identify the fluid.
    physical = False
    legacy = all(isinstance(item, dict) and "role" not in item for item in conditions.values())
    for item in conditions.values():
        if not isinstance(item, dict):
            return False
        role, scope = item.get("role"), item.get("applicability")
        if role == "response":
            if scope is None or (isinstance(scope, str) and not scope.strip()):
                continue
        elif legacy or role in ("input", "realization"):
            physical = True
        if not isinstance(scope, str) or not re.fullmatch(
                r"steady\s+single-phase\s+incompressible\s+water\s+SST"
                r"(?:\s+and\s+(?!air\b)[\w-]+\s+conjugate\s+heat\s+transfer)?\.?",
                scope.strip(), re.I):
            return False
    return physical


def _friction_query(name, spec):
    """Route a declared convention without inferring or converting a coefficient."""
    if not isinstance(spec, dict):
        return None
    unit = str(spec.get("unit", "")).strip().lower()
    text = (str(name)+" "+str(spec.get("definition", ""))).casefold().replace("_", " ")
    if unit not in ("", "1", "-", "dimensionless", "无量纲") or re.search(
            r"permeab|porous|darcy(?:['’]s)?\s+(?:law|number|velocity)|渗透|多孔|达西定律|达西数", text):
        return None
    label = re.search(r"\b(darcy|fanning)\b", text)
    if not label:
        return None
    explicit = re.search(r"\bfriction[ -]+(?:factor|coefficient)\b|摩阻系数|摩擦因子", text)
    # A dimensionless convention name may be accompanied only by a formula.
    if explicit or (unit and str(name).casefold() == label[1]
                    and re.search(r"\bd\s*h\b", text) and re.search(r"\b(?:dp|p)\b|δp", text)
                    and re.search(r"(?:rho|ρ)\s*\*?\s*u\w*\s*(?:\^2|\*\*2|²)", text)):
        return label[1].title()+" friction factor"
    return None


def leads(doc, packet, base=None):
    """Match physical observables, not paper identifiers or answer text."""
    from .portable_cards import curated
    metrics = doc.get("metrics") or {}
    if not isinstance(metrics, dict):
        return []
    text = " ".join(str(k)+" "+str(v.get("definition","") if isinstance(v,dict) else "")
                    for k,v in metrics.items()).lower().replace("_"," ")
    queries = []
    for name, spec in metrics.items():
        friction = _friction_query(name, spec)
        if friction:
            queries.append(friction)
            break  # Darcy and Fanning share one comparison card.
    if re.search(r"\bdp\b|pressure (drop|loss)|delta p|压降|压损", text):
        queries += ["pressure drop", "manifold"]
    if re.search(r"\bheat w\b|\bnet h w\b|热量|heat (rate|balance)", text):
        queries.append("bulk temperature")
    plan = doc.get("numerical_verification")
    if ("pressure drop" in queries or re.search(r"water viscosity|水[黏粘]度", text)) and _water(
            doc.get("model"), plan, doc.get("physics")):
        queries.append("water viscosity")
    version = (base or {}).get("version") or (plan.get("version") if isinstance(plan, dict) else None)
    solver = str((base or {}).get("solver") or doc.get("solver") or "").lower()
    trace = packet.get("solver_trace")
    if trace and solver in ("", "comsol"):
        queries.append("COMSOL 6.3 segterm subntolfact CFLCMP")
    if "bulk temperature" in queries and solver in ("", "comsol"):
        queries.append("COMSOL 6.3 heat balance")
    if "pressure drop" in queries and _fluent_242(doc, base, doc.get("plan"), plan):
        queries.append("Fluent 24.2 SV_FLUX")
    result = []
    for query in queries:
        try:
            for hit in curated(query) or []:
                if hit["book"] == "COMSOL 6.3":
                    if version and not re.fullmatch(r"6\.3(?:\.\d+)*", str(version)):
                        continue
                    if not version and not trace:
                        continue
                    if not version:
                        hit = dict(hit, applicability="Only if COMSOL 6.3 is confirmed")
                result.append(hit)
        except (OSError, ValueError, TypeError, KeyError, StopIteration, AttributeError):
            continue  # An unavailable optional pack must not stop a review.
    return result
