"""Boundary probe generation and synthetic geometry. No solver or vendor runtime."""
from hashlib import sha256
import shutil
import subprocess

import pytest

from server import numerical_verification as nv, rng_native, rng_observations, rng_stationary
from test_rng_log import P


PREVIOUS = dict(P, stationary="backtracking", flow_seed="inlet")


def test_saved_recipe_is_unchanged():
    old = rng_native.render(PREVIOUS)
    assert sha256(old.encode()).hexdigest() == "6f9164d7928434609b8fb3827b094adfedcc0fb9071dc0549274e72f5a287729"
    assert rng_native.verify(old) == PREVIOUS
    assert "fluidProbe(" not in old
    for bad in (dict(PREVIOUS, probe_side="up"), dict(PREVIOUS, probe_side=None),
                dict(P, probe_side="fluid")):
        with pytest.raises(ValueError):
            rng_native.render(bad)


def test_unbound_namespace_preserves_only_matching_observations():
    from test_numerical_verification import fixture, review
    from server.science_workflow import digest
    doc, row, events = fixture()
    plan = doc["numerical_verification"]
    del plan["dataset"]
    before = digest(doc)
    result = review(doc, row, events)
    assert result["status"] == nv.UNKNOWN and not result["sample"]["comparable"]
    assert result["observations"]["wall"]["missing_context"] == ["dataset"]
    assert result["observations"]["wall"]["reopened"] == 90 and digest(doc) == before
    plan["signals"]["wall"]["solution"] = "other"
    assert "wall" not in review(doc, row, events)["observations"]
    row["readback"]["quantities"]["wall"]["computed"] = 1
    assert not review(doc, row, events)["observations"]


def test_closed_rng_probe_diagnosis_preserves_failures(tmp_path):
    from test_numerical_verification import fixture, review
    from test_rng_native import reviewed
    doc, row, events = fixture()
    source = rng_native.render(PREVIOUS).encode()
    (tmp_path/"NativeRecipe.java").write_bytes(source)
    native = tmp_path/"worker"
    native.mkdir()
    (native/"progress.log").write_text("Warning: 无法计算探针“rngInletStrainmaximum”。\n未正确定义 d 算子\n",
                                      encoding="utf8")
    (native/"native.log").write_text("RNG study usestol=false\n", encoding="utf8")
    (native/"rng-extrema.txt").write_text(
        "% sweep rngInletStrainmaximum rngFluidStrainmaximum\n1 NaN 3\n2 NaN 4\n", encoding="utf8")
    plan = doc["numerical_verification"] = reviewed()
    plan["wall_model"]["method"] = "rng-composite"
    plan.update(signals=rng_native.signals(PREVIOUS), regime="steady flow", equations=["mass"])
    doc["metrics"]["bulk"].update(key="pressBody", unit="Pa")
    row.update(folder=str(tmp_path), input_sha256=sha256(source).hexdigest(), ready=dict(folder=str(native)))
    row["readback"] = dict(folder=str(native), quantities={k:dict(computed=1., reopened=1.) for k in plan["signals"]})
    result = review(doc, row, events)
    assert result["status"] == nv.UNKNOWN and not result["sample"]["comparable"]
    assert result["gaps"].count("review native warnings") == 1
    assert result["paper_scores"]["bulk"]["status"] == "FAIL" and result["termination"] == "SOLVER_RETURNED"
    assert result["native"]["warnings"] and not result["native"]["native_converged_reported"]
    assert result["missing_context"] == ["dataset","solution","version","solver_criterion"]
    assert any("prescribed setting" in g for g in result["gaps"])
    assert set(result["observations"]) == set(plan["signals"])
    probes = result["probe_diagnostics"]
    assert probes["outer"]["nonfinite"] == {"rngInletStrainmaximum":2}
    assert probes["probe_warnings"] == ["rngInletStrainmaximum"]
    assert probes["reported_settings"] == ["RNG study usestol=false"]
    (native/"rng-extrema.txt").write_text("% sweep rngInletStrainmaximum\n1 0 1\n", encoding="utf8")
    assert "rng-extrema.txt" in review(doc, row, events)["probe_diagnostics"]["unavailable"]
    row["ready"]["folder"] = str(tmp_path.parent)
    assert not rng_observations.diagnostics(row)["sha256"]
    plan["veto"] = True
    assert not review(doc, row, events)["observations"]


@pytest.mark.parametrize("text", ["", "% sweep rngFluidKmaximum rngFluidKmaximum\n1 NaN NaN",
                                   "% sweep rngWallEminimum\n1 invalid", "1 NaN"])
def test_invalid_probe_table_is_not_zero(text):
    with pytest.raises(ValueError):
        rng_observations.extrema(text)


@pytest.mark.parametrize("fault", ["none","pin","job","model","reader","task","clock","review","recipe","manifest"])
def test_closed_archive_requires_original_review_and_reader(tmp_path, fault):
    from types import SimpleNamespace
    from zipfile import ZipFile
    from test_rng_fields import evidence
    from server import science_workflow as wf
    from server.revision_assets import record_path
    params, quantities, bindings, fields, probes, settings = evidence()
    def encode(data):
        return wf.encode(data).encode()
    recipe = rng_native.render(params).encode()
    (tmp_path/"NativeRecipe.java").write_bytes(recipe)
    asset = sha256(recipe).hexdigest()
    task = tmp_path/"task.json"
    doc = dict(original="test")
    task.write_bytes(encode(doc))
    reader = b"123\n" + b"".join((k+"\t"+str(v["computed"])+"\n").encode() for k,v in quantities.items())
    row = dict(operation_id="OP", terminal_sha256="terminal", input_sha256=asset, plan_sha256="plan",
               job_root_pid=99, independent_pid=123, independent_sha256=sha256(reader).hexdigest(),
               submissions=1, exit_code=0, active_at_close=0, first_submit_ns=10, deadline_ns=14400000000010,
               finished_ns=200)
    saved = dict(owner="owner", experiment="test", mph_sha256="model", asset=asset,
                 independent_sha256=row["independent_sha256"],execution_authorized=False)
    packet = dict(mode="READ_ONLY",execution_authorized=False,numerical_followup=dict(saved_rng=saved))
    key = wf.digest(packet)
    answer = dict(state="REVIEWED", reviews=[dict(role=r) for r in ("propose","review")])
    records = {}
    for part, value in (("",dict(packet,remaining_s=100)),("answer-",answer)):
        name = "next-review-"+part+key+".json"
        record_path(tmp_path/name).write_bytes(encode(value))
        records[name] = wf.digest(value)
    ref = dict(row,review_key=key,answer=answer,record_hashes=records,enrollment_sha256="owner",
               task_sha256=wf.digest(doc),experiment="test",mph_sha256="model")
    archive = tmp_path/"review.zip"
    owner = SimpleNamespace(folder=tmp_path,task=task)
    if fault=="job": ref["job_root_pid"]+=1
    if fault=="model": ref["mph_sha256"]="different"
    if fault=="task": ref["task_sha256"]="other"
    if fault=="clock": ref["deadline_ns"]+=1
    if fault=="review": records[name]="different"
    if fault=="reader": reader+=b"x"
    if fault=="recipe": (tmp_path/"NativeRecipe.java").write_bytes(recipe+b" ")
    row.update(folder=str(tmp_path),readback=dict(quantities=quantities))
    def ingest(comment):
        files={"bindings.json":encode(bindings),"review-receipt.json":encode(ref),"fields.json":encode(fields),
               "individual-probes.json":encode(probes),"settings.json":encode(settings),"independent.tsv":reader}
        with ZipFile(archive,"w") as z:
            for n,v in files.items():
                z.writestr(n,v)
            z.writestr("SHA256SUMS","\n".join(sha256(v).hexdigest()+"  "+n for n,v in files.items()))
            z.comment=comment
        owner.rng_fields=[str(archive),"bad" if fault=="pin" else sha256(archive.read_bytes()).hexdigest()]
        return rng_observations.field_evidence(owner,doc,row,saved,packet)
    if fault=="manifest":
        fields["field98"]=fields.pop("field99")
    if fault!="none":
        with pytest.raises(ValueError):
            ingest(b"")
    else:
        item=ingest(b"")
        assert item==ingest(b"different packaging") and not item["execution_authorized"]
        assert item["observations"]["context"]["solution"]=="sol7" and item["prior_review"]==key


@pytest.mark.parametrize("radius", [0, .00075])
def test_only_boundary_gradient_diagnostics_change(radius):
    base = dict(PREVIOUS, postR=radius)
    params = dict(base, probe_side="fluid")
    source = rng_native.render(params)
    assert rng_native.verify(source) == params
    assert rng_native.signals(base) == rng_native.signals(params)
    assert 'if(!domain && ("Strain".equals(pair[0]) || "Production".equals(pair[0])' in source
    assert '|| "Correction".equals(pair[0])' in source
    assert source.index("ambiguous fluid side") < source.index("comp.probe().create(")
    assert 'comp.geom("geom1").getUpDown(),ids(comp.selection("rngFluid").entities())' in source
    restored = source.replace(rng_stationary._FLUID_SIDE, "").replace(rng_stationary._PROBE_EXPR, "")
    restored = restored.replace('probe.set("expr",value);', 'probe.set("expr",pair[1]);')
    assert restored.split("\n", 1)[1] == rng_native.render(base).split("\n", 1)[1]
    with pytest.raises(ValueError):
        rng_native.verify(restored)


@pytest.mark.skipif(not (shutil.which("javac") and shutil.which("java")), reason="needs standalone JDK")
def test_outer_inlet_internal_interfaces_and_ambiguous_faces(tmp_path):
    # Columns: exterior, fluid-solid, solid-fluid, fluid-fluid, solid-void.
    src = """import java.util.*;
class Probe {
""" + rng_stationary._FLUID_SIDE + """
    static void check(String expected, int... faces) {
        int[][] sides={{0,9,5,2,5},{2,5,9,9,0}};
        String expr=fluidProbe(sides, Set.of(2,9), faces, "sqrt(abs(rngS2))");
        if(!Objects.equals(expected,expr)) throw new AssertionError(expr);
    }
    public static void main(String[] args) {
        check("down(sqrt(abs(rngS2)))",1);
        check("up(sqrt(abs(rngS2)))",2);
        check("if(dom==2,up(sqrt(abs(rngS2))),down(sqrt(abs(rngS2))))",1,2,3);
        check(null,1,4);
        check(null,2,5);
        check(null);
    }
}
"""
    (tmp_path / "Probe.java").write_text(src, encoding="utf8")
    subprocess.run(["javac", "-proc:none", "Probe.java"], cwd=tmp_path, check=True)
    subprocess.run(["java", "-cp", str(tmp_path), "Probe"], cwd=tmp_path, check=True)
