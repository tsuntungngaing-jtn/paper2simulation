"""Synthetic failure before the next Q/Z row. No field values or convergence are implied."""
import pytest

from server.rng_newton import trace, experiment, flow_readback
from server import rng_native, rng_recovery
from test_rng_native import parameters


LOG="""RNG step ss3 [comp1_rngZ] const
RNG step ss4 [comp1_rngQ] const
RNG step ss5 [comp1_p, comp1_u] const
RNG step ss3 [comp1_rngZ, comp1_rngQ] bcktrack
RNG step ss5 [comp1_p, comp1_u] const
RNG backtracking ss3 fullest onevery tol maxsubiter=20 subtermonres=auto subntolfact=10.0
RNG scale comp1_rngQ manual 1
RNG scale comp1_rngZ manual 1.0
Stationary Solver 1 (sol1/s1)
In Coefficient Form PDE 2:
Undefined value found.
Undefined value found in the equation residual vector.
There are 55 degrees of freedom giving NaN/Inf in the vector for the variable comp1.rngQ.
at coordinates: (0.1, 0.1, 0.1)
There are 29 degrees of freedom giving NaN/Inf in the vector for the variable comp1.rngZ.
"""

PROGRESS="""Segregated solver iteration 1.
Coefficient Form PDE 2
Dependent variable rngZ (comp1.rngZ): 1
Iter SolEst ResEst Damping Stepsize #Res #Jac #Sol LinErr LinRes
  1 1 30 1 1 3 1 1 1e-15 0
Memory: 1100/1200 2000/2100
  2 0.08 0.009 1 0.08 4 2 2 1e-15 0
Velocity u, Pressure p
Pressure (comp1.p): 1
Iter SolEst Damping Stepsize #Res #Jac #Sol LinErr LinRes
  1 1.6 0.5 1.6 2 1 1 1e-15 0
Segregated group error estimates
0, 1, 1, 0.82
Updated residuals for segregated groups (#Res)
3, 3, 15, 3
Segregated group residual estimates
1e+04, 1.2e+04, 2.5e+03, 1.8e+03
Pseudo time stepping CFL ratio:
0.17
Segregated solver iteration 2.
Coefficient Form PDE 2
Current progress: 5 % - assembling
Iter SolEst ResEst Damping Stepsize #Res #Jac #Sol LinErr LinRes
"""


def read(log=LOG,progress=PROGRESS,**params):
    return trace(log.encode(),progress.encode(),dict(stationary="backtracking",**params))


def test_distinguish_failed_residual_from_previous_sweep():
    result=read()
    assert result["group"]=="ss3" and result["flow_group"]=="ss5"
    assert result["kind"]=="nonfinite_residual" and result["cap"]==20
    assert result["failed_outer"]==2 and result["failed_rows"]==0
    assert result["steps"]==2 and result["last"]==[.08,.009,1,.08,4,2,2]
    assert result["flow_step"]==[1.6,.5,1.6,2,1,1] and result["damping"]==.5
    assert read(LOG.replace("ss3","newQZ").replace("ss5","flow"),
                PROGRESS.replace("0.5","0.32"))["damping"]==.32
    with pytest.raises(ValueError):
        read(newton_cap=40)


def test_localized_residual_with_intervening_thermal_blocks():
    native=LOG.split("Stationary")[0]+"""- 特征: 稳态求解器 1 (sol1/s1)
系数形式偏微分方程 2
找到未定义的值。
- 详细信息: 在  中找到未定义的值方程残余矢量.
有 24 个自由度，在变量 comp1.rngZ 的矢量中为 NaN/Inf。
有 15 个自由度，在变量 comp1.rngQ 的矢量中为 NaN/Inf。
"""
    progress=PROGRESS.replace("Segregated solver iteration","分离式求解器迭代").replace(
        "Velocity u, Pressure p","速度 u，压力 p").replace("Coefficient Form PDE 2","""系数形式偏微分方程 3
因变量 rngFluidRise (comp1.rngFluidRise): 1
Iter SolEst Damping Stepsize #Res #Jac #Sol LinErr LinRes
  1 1.0 1.0 1.0 2 1 1 1e-15 0
系数形式偏微分方程 2""")
    progress=progress.replace("Segregated group error estimates","分离组误差估计").replace(
        "Pseudo time stepping CFL ratio:","伪时间步进 CFL 比率：")
    assert trace(native.encode("gb18030"),progress.encode(),dict(stationary="backtracking"))==read()


@pytest.mark.parametrize("change",[
    ("Segregated group error estimates",""),
    ("Segregated group error estimates","0.17\nSegregated group error estimates"),
    ("1 1.6 0.5 1.6 2 1 1 1e-15 0",""),
    ("0, 1, 1, 0.82","2 0.7 0.5 0.7 3 2 2 0 0"),
    ("3, 3, 15, 3","Iter SolEst Damping Stepsize #Res #Jac #Sol"),
    ("3, 3, 15, 3","Coefficient Form PDE 3"),
    ("3, 3, 15, 3","3, 3, NaN, 3"),
    ("Pseudo time stepping CFL ratio:",""),
])
def test_summary_cannot_supply_or_hide_a_flow_step(tmp_path,change):
    text=PROGRESS.replace(*change)
    with pytest.raises(ValueError):
        read(progress=text)
    job=tmp_path.resolve()
    folder=job/"native"
    folder.mkdir()
    (folder/"progress.log").write_text(text.split("Segregated solver iteration 2")[0],encoding="utf8")
    with pytest.raises(ValueError):
        flow_readback(dict(folder=str(job),ready=dict(folder=str(folder))),.5)


@pytest.mark.parametrize("log",[
    LOG.replace("Stationary Solver","Time-Dependent Solver"),
    LOG.replace("PDE 2","PDE 4"),
    LOG.replace("residual vector","Jacobian"),
    LOG.replace("variable comp1.rngZ","variable comp1.u"),
    LOG.replace("variable comp1.rngZ","variable comp1.rngQ"),
    LOG.replace("comp1_u","comp2_u"),
    LOG.replace("comp1_rngQ] bcktrack","comp1_w] bcktrack"),
    LOG.replace("backtracking ss3","backtracking ss5"),
    LOG.replace("comp1_u] const","comp1_u] hnlin"),
    LOG.replace("manual 1","manual 2"),
    LOG.replace("maxsubiter=20","maxsubiter=2"),
    LOG+"Coefficient Form PDE 2: Maximum number of Newton iterations reached.",
    LOG+"Division by zero.",
])
def test_reject_wrong_or_mixed_native_error(log):
    with pytest.raises(ValueError):
        read(log)


@pytest.mark.parametrize("progress",[
    PROGRESS.replace("iteration 1","iteration 2"),
    PROGRESS.replace("iteration 2","iteration 3"),
    PROGRESS.replace("2 0.08","3 0.08"),
    PROGRESS.replace("2 0.08","2 NaN"),
    PROGRESS.replace("1e-15 0","1e-15"),
    PROGRESS.replace("1e-15 0","1e-15 nan"),
    PROGRESS.replace("0.5","0"),
    PROGRESS.replace("0.5","inf"),
    PROGRESS.replace("Velocity u","Velocity v"),
    PROGRESS.replace("Pressure p","Pressure q"),
    PROGRESS.replace("PDE 2","PDE 3",1),
    PROGRESS.replace("Segregated group","2 1.6 0.5 1.6 3 2 2\nSegregated group"),
    PROGRESS.replace("Velocity u","Coefficient Form PDE 3\nVelocity u"),
    PROGRESS+"1 1 30 1 1 3 1 1 1e-15 0",
    PROGRESS+"1 NaN",
])
def test_reject_missing_invalid_or_misplaced_step(progress):
    with pytest.raises(ValueError):
        read(progress=progress)


def test_seed_preserves_backtracking_and_review_scope():
    base=dict(parameters(),stationary="backtracking",newton_cap=20)
    old=rng_native.render(base)
    assert "subdamp" not in old and "rngExtrema" not in old
    observed=read(progress=PROGRESS.replace("0.5","0.32"))
    change,design=experiment(base,observed)
    assert change==dict(base,flow_seed="inlet")
    assert design["falsifier"] and design["alternative"] and design["next_check"]
    assert rng_native.signals(change)==rng_native.signals(base)
    java=rng_native.render(change)
    assert rng_native.verify(java)==change
    assert 'niterCMP' not in java and 'flow.set(' not in java
    assert 'initial.set("u",seed)' in java and 'initial.getStringArray("u")' in java
    assert 'subreserrfact' in java and 'stat.getString("control")' in java
    assert '2*rngQ-rngZ' in java and '2*rngZ-rngQ' in java and 'sqrt(abs(rngS2))' in java
    assert '"rngFluid","rngInlet","rngWall"' in java and 'probe.genResult(' in java
    assert [s for s in java.splitlines() if 'block.set(' in s]==[s for s in old.splitlines() if 'block.set(' in s]
    assert rng_recovery.prompt(dict(evidence=dict(newton=observed)))==rng_recovery.RESIDUAL_REVIEW
    assert rng_recovery.prompt(dict(evidence=dict(newton=dict(steps=7))))==rng_recovery.NEWTON_REVIEW
    # The legacy expression is readable for historical evidence, never a new proposal.
    legacy=dict(base,first_flow=.32)
    assert 'if(niterCMP==1,0.16,0.32)' in rng_native.render(legacy)
    with pytest.raises(ValueError):
        experiment(legacy,observed)
    specific=experiment(change,observed)[0]
    assert specific==dict(change,log_transport="specific")
    limit=dict(decreases=[2,2],rises=[0,0],steps=20)
    assert experiment(change,limit)[0]==specific
    with pytest.raises(ValueError,match="untried"):
        experiment(specific,limit)
    search=experiment(specific,observed)[0]
    assert search==dict(specific,flow_search=.32)
    java=rng_native.render(search)
    assert 'flow.set("submaxdamp",0.32)' in java and 'flow.set("subdamp"' not in java
    assert 'flow.getBoolean("subbacktrackonce")' in java
    with pytest.raises(ValueError,match="untried"):
        experiment(search,observed)
    for invalid in (0,-1,True,2,float("nan"),"0.5"):
        with pytest.raises(ValueError):
            rng_native.render(dict(base,first_flow=invalid))
    with pytest.raises(ValueError):
        rng_native.render(dict(parameters(),stationary="coupled",first_flow=.5))


def test_flow_search_reads_damping_after_residual_and_retains_negative_evidence(tmp_path):
    folder=tmp_path.resolve()/"native"
    folder.mkdir()
    row=dict(folder=str(folder.parent),ready=dict(folder=str(folder)))
    log=LOG.replace("comp1_u] const","comp1_u] bcktrack")
    progress=PROGRESS.replace("Iter SolEst Damping","Iter SolEst ResEst Damping").replace(
        "1 1.6 0.5 1.6","1 1.6 0.07 0.4 1.6")
    assert read(log,progress,flow_search=.5)["damping"]==.4
    with pytest.raises(ValueError):
        read(log,progress,flow_search=.3)
    with pytest.raises(ValueError):
        read(LOG,progress,flow_search=.5)
    first=progress.split("Segregated solver iteration 2")[0]
    for d in (.4,.5,.6):
        (folder/"progress.log").write_text(first.replace("0.4 1.6",f"{d} 1.6"),encoding="utf8")
        result=flow_readback(row,.5,search=True)
        assert result["damping"]==[d] and result["first_reduced"]==(d<.5)
        assert result["matched"]==(d<=.5)


def test_effective_damping_needs_actual_flow_rows(tmp_path):
    job=tmp_path.resolve()
    folder=job/"native"
    folder.mkdir()
    row=dict(folder=str(job),ready=dict(folder=str(folder)))
    steps=PROGRESS.split("Segregated solver iteration 2")[0]
    first=steps.replace("1.6 0.5","1.6 0.25")
    second=steps.replace("iteration 1","iteration 2")
    def check(text):
        (folder/"progress.log").write_bytes(text.encode())
        return flow_readback(row,.5)
    result=check(first+second)
    assert result["matched"] and result["damping"]==[.25,.5]
    assert not check(steps+second)["matched"]
    assert not check(first+second.replace("1.6 0.5","1.6 0.25"))["matched"]
    from test_numerical_verification import fixture, review
    from test_rng_native import reviewed
    from server.clinic_approval import sha
    doc,closed,events=fixture()
    doc["numerical_verification"].update(reviewed(),balances={},conditions={},accuracy={})
    trial=dict(parameters(),stationary="backtracking",first_flow=.5)
    path=job/"NativeRecipe.java"
    path.write_text(rng_native.render(trial),encoding="utf8")
    closed.update(row,input_sha256=sha(path))
    closed["readback"]["quantities"].update({k:dict(computed=1,reopened=1)
                                            for k in rng_native.signals(trial)})
    wrong=review(doc,closed,events)
    assert not wrong["flow_update"]["matched"] and "actual flow damping" in str(wrong["gaps"])
    check(first+second)
    assert review(doc,closed,events)["flow_update"]==result
    (folder/"progress.log").write_bytes(b"")
    assert "unverified flow damping" in str(review(doc,closed,events)["gaps"])
    for text in ("",first+first,first+second.replace("Pressure p","Pressure q"),
                 first+second.replace("1.6 0.5","1.6 NaN"),first+second.split("Velocity")[0]):
        with pytest.raises(ValueError):
            check(text)
