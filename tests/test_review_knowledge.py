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
