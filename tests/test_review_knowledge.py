"""Offline replay of redacted observations, with simulated research answers."""
import time

import pytest

from server import next_review, prepared_review, research_agent, science_workflow as wf
from server.portable_cards import curated
from server.review_knowledge import leads


def test_missing_and_inapplicable(monkeypatch):
    assert not leads({"metrics":{"wavelength":{}}}, {})
    trace = {"solver_trace":{"convergence":"NOT_CERTIFIED"}}
    assert not leads({}, trace, {"solver":"comsol","version":"6.1"})
    assert all("applicability" in item for item in leads({}, trace))
    assert not leads({}, trace, {"solver":"fluent","version":"24.2"})
    def missing(query):
        raise FileNotFoundError
    monkeypatch.setattr("server.portable_cards.curated", missing)
    assert not leads({"metrics":{"dp":{}}}, {})


def test_exact_manual():
    assert curated("COMSOL 6.3 CFLCMP")[0]["use"] == "review_only"
    assert not curated("COMSOL 6.1 CFLCMP")
    assert not curated("COMSOL 6.1 6.3 CFLCMP")
    assert curated("Fluent 24.2 SV_FLUX")[0]["locator"].startswith("25.3")
    assert not curated("Fluent 23.1 SV_FLUX")


@pytest.mark.parametrize("heat,outer", [(1.269792, 18), (2.9827151973550077, 21)])
def test_heat_hold(tmp_path, monkeypatch, heat, outer):
    seen = []
    def consult(packet, *args, **kwargs):
        seen.append(packet["role"])
        assert packet["solver_trace"]["convergence"] == "NOT_CERTIFIED"
        refs = packet["review_only"]
        assert all(len(r["source_sha256"]) == 64 for r in refs)
        assert {"HeatBalance", "SegOuter", "PseudoTime"} <= {r["id"] for r in refs}
        if packet["role"] == "propose":
            return dict(asset="a", hypothesis="end losses", alternative="heat definition",
                        prediction="lower heat", falsifier="unchanged", evidence="ports", next_check="flux")
        return dict(asset="a", decision="HOLD", reason="unresolved")
    monkeypatch.setattr(research_agent,"consult",consult)
    base = dict(deadline_ns=time.time_ns()+10**11, watch_end_tick=time.perf_counter_ns()+10**11)
    doc = dict(metrics={"heat_W":{}}, numerical_verification={"version":"6.3.0.290"})
    trial = dict(asset="b", decision="VERIFY", scores={"heat_W":{"actual":heat}},
                 selected_after=None, elapsed_s=1, events=dict(termination="SOLVER_RETURNED"))
    args = (tmp_path, doc, "contract", base, [trial], {"a":({"source":"test"},1)}, {}, {})
    kw = dict(native={"asset":"b"}, renewed={"solver_trace":dict(actual_iterations=outer,convergence="NOT_CERTIFIED")})
    result = prepared_review.choose(*args, **kw)
    assert result["review"]["decision"] == "HOLD"
    assert prepared_review.choose(*args, **kw) == result
    assert seen == ["propose","review"]


def test_pressure_diagnosis(monkeypatch):
    seen = []
    def consult(payload, *args, **kwargs):
        seen.append(payload["role"])
        assert {"PC9K2E","PC9K3E"} <= {r["id"] for r in payload["review_only"]}
        return dict.fromkeys(kwargs["schema"]["required"], "check ports")
    monkeypatch.setattr(research_agent,"consult",consult)
    packet = dict(deadline_ns=time.time_ns()+10**11,watch_end_tick=time.perf_counter_ns()+10**11,
                  execution_authorized=False)
    before = wf.digest(packet)
    result = next_review.dispatch(packet,dict(metrics={"dp":{"reference":42,"unit":"Pa"}}))
    assert result["state"] == "REVIEWED" and seen == ["propose","review"]
    assert wf.digest(packet) == before


def fluent_doc():
    # Version spelling and metric names from the redacted report. Synthetic material fields.
    return dict(solver="fluent", metrics={"dp":{}, "rtot":{}}, plan="plan.json",
                model={"built":{"fluid":"water-liquid"}},
                numerical_verification={"version":"Fluent 24.2.0"})


def operating_conditions():
    # Redacted field histogram. Response names are synthetic.
    scope = "Steady single-phase incompressible water SST and copper conjugate heat transfer"
    return {f"{role}{i}": ({"role":role} if role == "response" else
                           {"role":role, "applicability":scope})
            for role, count in (("response",36), ("input",4), ("realization",6))
            for i in range(count)}


@pytest.mark.parametrize("topology", [False, True, "mixed", "friction"])
def test_bound_review_leads(monkeypatch, tmp_path, topology):
    from server import portable_cards
    queries, calls = [], []
    def lookup(query):
        queries.append(query)
        return curated(query)
    monkeypatch.setattr(portable_cards, "curated", lookup)
    doc = fluent_doc()
    expected = ["PC9K2E","PC9K3E","WaterViscosity","FaceFlux"]
    expected_queries = ["pressure drop","manifold","water viscosity","Fluent 24.2 SV_FLUX"]
    solver = "fluent"
    if topology == "friction":
        # Frozen metric shape, synthetic source and simulated research answers.
        doc = dict(metrics={"Darcy":dict(unit="1", reference=0.105, source="figure",
            definition="2 Dh (areaMean(p,25 feeds)-areaMean(p,25 exits))/(rho Utarget^2 0.010 m); "
                       "verify actual Re via integrated inlet volume flux; strict relative error <0.15")})
        expected, expected_queries, solver = ["PC9K1E"], ["Darcy friction factor"], "comsol"
    elif topology:
        doc["model"] = {"required":["water"],"built":{"water":True}}
        doc["numerical_verification"]["conditions"] = {
            key: {"applicability":"Steady single-phase incompressible water SST and copper conjugate heat transfer"}
            for key in ("pressure", "mass")}
        if topology == "mixed":
            doc["numerical_verification"]["conditions"] = operating_conditions()
    original = wf.digest(doc)
    base = dict(solver=solver, version=None, deadline_ns=time.time_ns()+10**11,
                watch_end_tick=time.perf_counter_ns()+10**11)
    def consult(payload, *args, **kwargs):
        calls.append(payload["role"])
        refs = payload["review_only"]
        assert [r["id"] for r in refs] == expected
        assert all(r["use"] == "review_only" and len(r["source_sha256"]) == 64 for r in refs)
        if "diagnosis" in payload:
            return dict.fromkeys(kwargs["schema"]["required"], "check stations")
        if payload["role"] == "review":
            return dict(asset="a", decision="HOLD", reason="unverified")
        return dict(asset="a", hypothesis="split", alternative="taps", prediction="lower",
                    falsifier="unchanged", evidence="ports", next_check="distribution")
    monkeypatch.setattr(research_agent,"consult",consult)
    assert next_review.dispatch(base,doc)["state"] == "REVIEWED"
    assert queries == expected_queries
    trial = dict(asset="b", decision="VERIFY", selected_after=None, elapsed_s=1, events={},
                 verification={"checks":{}})
    args = (tmp_path,doc,"contract",base,[trial],{"a":({"source":"test"},1)}, {}, {})
    saved = prepared_review.choose(*args)
    assert saved["review"]["decision"] == "HOLD"
    packet = wf.read(tmp_path / ("options-"+saved["request"]+".json"))
    assert wf.digest(packet) == saved["request"] and len(packet["review_only"]) == len(expected)
    assert prepared_review.choose(*args) == saved
    assert calls == ["propose","review"] * 2
    assert wf.digest(doc) == original


@pytest.mark.parametrize("name,definition,unit,hit", [
    ("f", "Fanning friction factor", "1", True),
    ("Darcy_Weisbach_friction_factor", "", "1", True),
    ("摩阻系数", "Fanning", "1", True),
    ("Darcy", "Darcy law for porous media", "1", False),
    ("Darcy_number", "correlation with friction factor", "1", False),
    ("Darcy", "permeability", "m²", False),
    ("Darcy", "达西渗透率", "1", False),
    ("Darcy", "", "1", False),
    ("Fanning", "unknown", "1", False),
    ("f", "2 Dh dp/(rho U^2 L)", "1", False),
    ("Darcy", "2 Dh dp/(rho U^2 L)", "m²", False),
    ("Darcy", "2 Dh dp/(rho U^2 L)", "1", True),
])
def test_friction_scope(name,definition,unit,hit):
    metrics = {name:dict(definition=definition,unit=unit), "other":dict(definition="friction factor")}
    assert ("PC9K1E" in {r["id"] for r in leads({"metrics":metrics},{})}) == hit


@pytest.mark.parametrize("role", ["input","realization","response","unknown"])
@pytest.mark.parametrize("scope", [None,"Steady single-phase incompressible air SST","unknown"])
def test_optional_response_never_overrides_material_conflicts(role,scope):
    doc = fluent_doc()
    doc["model"] = {"required":["water"],"built":{"water":True}}
    conditions = doc["numerical_verification"]["conditions"] = operating_conditions()
    conditions["response35"] = {"role":role}
    if scope is not None:
        conditions["response35"]["applicability"] = scope
    assert len(conditions) == 46
    expected = role == "response" and scope is None
    for base in (None, {"solver":"fluent"}):
        assert ("WaterViscosity" in {r["id"] for r in leads(doc,{},base)}) == expected


@pytest.mark.parametrize("labeled", [False, True])
def test_responses_cannot_establish_water(labeled):
    doc = fluent_doc()
    doc["model"] = {"required":["water"],"built":{"water":True}}
    conditions = doc["numerical_verification"]["conditions"] = operating_conditions()
    for spec in conditions.values():
        spec["role"] = "response"
        if not labeled:
            spec.pop("applicability",None)
    assert "WaterViscosity" not in {r["id"] for r in leads(doc,{})}


@pytest.mark.parametrize("required,built,other", [
    ([],True,""), (["water"],False,""), (["water"],True,"Steady single-phase incompressible air SST"),
    (["water"],True,"Steady single-phase incompressible water-glycol SST"),
    (["water"],True,"water-a1"), (["water"],True,"see water SST reference"),
    (["water","air"],True,""), (["water"],True,None)])
def test_unconfirmed_topology(required,built,other):
    doc = fluent_doc()
    doc["model"] = {"required":required,"built":{"water":built,"air":"air" in required}}
    conditions = doc["numerical_verification"]["conditions"] = {}
    if other is not None:
        conditions["mass"] = {"applicability":"Steady single-phase incompressible water SST"}
    if other:
        conditions["pressure"] = {"applicability":other}
    assert "WaterViscosity" not in {r["id"] for r in leads(doc,{})}


@pytest.mark.parametrize("version,solver,base", [
    (None,"fluent",{}), ("Fluent 24.2.0","fluent",{"version":"23.1"}),
    ("Fluent 24.2.0","comsol",{"solver":"fluent"}), ("Fluent 24.2.0","",{}),
    ("note Fluent 24.2.0","fluent",{}), ("Fluent 24.2.0","fluent",{"version":"24.2.1"}),
])
def test_conflict_or_unknown(version,solver,base):
    doc = fluent_doc()
    doc["solver"] = solver
    doc["numerical_verification"]["version"] = version
    assert "FaceFlux" not in {r["id"] for r in leads(doc,{},base)}


def test_water_is_a_material_not_a_mention():
    doc = fluent_doc()
    doc["physics"] = {"comment":"water reference"}
    doc["model"] = {"fluid":"air"}
    plan = doc["numerical_verification"]
    plan["fluid"] = {"material":"water"}
    for model in ({"fluid":"air"}, {"fluid":"water-glycol"}):
        doc["model"] = model
        assert "WaterViscosity" not in {r["id"] for r in leads(doc,{})}
    doc["model"] = {}
    assert "WaterViscosity" in {r["id"] for r in leads(doc,{})}
    plan["fluid"]["material_name"] = "air"
    assert "WaterViscosity" not in {r["id"] for r in leads(doc,{})}
    del plan["fluid"]
    assert "WaterViscosity" not in {r["id"] for r in leads(doc,{})}


def test_plan_version_and_material_identity():
    doc = fluent_doc()
    doc["plan"] = {"version":"24.2"}
    assert "FaceFlux" in {r["id"] for r in leads(doc,{},{"version":"24.2.0"})}
    doc["plan"]["version"] = "23.1"
    assert "FaceFlux" not in {r["id"] for r in leads(doc,{})}
    doc["model"] = {"fluid":{"name":"water","material":"air"}}
    assert "WaterViscosity" not in {r["id"] for r in leads(doc,{})}
