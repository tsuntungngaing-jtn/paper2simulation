"""Synthetic COMSOL group traces. Never use the failed solve for scoring."""
import pytest
from server import c3_research as c3

from server.rng_newton import trace, experiment


LOG="""RNG step first [comp1_u, comp1_p] const
RNG step joint [comp1_rngQ, comp1_rngZ] hnlin
RNG scale comp1_rngQ manual 1
RNG scale comp1_rngZ manual 1.0
Stationary Solver 1
In Coefficient Form PDE 2:
Maximum number of Newton iterations reached.
"""
TABLE="""Coefficient Form PDE 2
  Iter SolEst ResEst Damping Stepsize #Res #Jac #Sol LinErr LinRes
  1 1e+2 60 0.003 1 3 1 2 0 0
  2 20  30 0.1 0.2 4 2 4 0 0
  3 20  10 0.2 0.3 5 3 6 0 0
  4 12  10 0.3 0.4 6 4 8 0 0
"""


def test_selects_only_observed_substep():
    old=dict(stationary="coupled",wallLaw="composite",rngKin=1.25)
    sample=trace(LOG.encode(),(TABLE.replace("PDE 2","PDE 1")+TABLE).encode())
    assert sample["decreases"]==[2,2] and sample["jacobian_each_step"]
    assert experiment(old,sample)[0]==dict(old,stationary="extend",subiterations=4)
    other=trace(LOG.encode(),TABLE.replace("4 12","4 21").encode())
    change,design=experiment(old,other)
    assert change==dict(old,stationary="backtracking")
    assert design["alternative"] and design["falsifier"] and design["next_check"]


@pytest.mark.parametrize("log,table",[
    (LOG.replace("PDE 2","PDE 1"),TABLE),
    (LOG.replace("Newton iterations","segregated iterations"),TABLE),
    (LOG.replace("rngQ,","u,"),TABLE),
    (LOG.replace("manual 1","manual 2"),TABLE),
    (LOG,TABLE.replace("3 20","4 20")),
    (LOG,TABLE.replace("3 20","3 NaN")),
    (LOG,TABLE.replace("6 4 8","6 1 8")),
    (LOG,TABLE.replace("0.3 0.4","0 0.4")),
    (LOG,TABLE+TABLE.replace("PDE 2","PDE 3")),
    (LOG,TABLE+"5 3 2"),
    (LOG,""),
])
def test_unverified_substep_is_not_a_candidate(log,table):
    with pytest.raises(ValueError):
        trace(log.encode(),table.encode())


def test_chinese_system_codepage():
    log=LOG.replace("Stationary Solver","稳态求解器").replace("Coefficient Form PDE 2:","系数形式偏微分方程 2：")
    log=log.replace("Maximum number of Newton iterations reached.","达到最大牛顿迭代次数。")
    table=TABLE.replace("Coefficient Form PDE","系数形式偏微分方程")
    assert trace(log.encode("gb18030"),table.encode("gb18030"))["steps"]==4


def test_bound_cached_review_cannot_omit_falsification(tmp_path):
    role="rng-numerics"
    key=c3.wf.digest([role,{},"prompt",c3.SCHEMA])
    reply=dict.fromkeys(c3.FIELDS,"evidence")
    reply.update(verdict="MATCH",falsifier="  ")
    c3.save(tmp_path/("c3-"+role+"-"+key+".json"),
            dict(role=role,key=key,request={},reply=reply,sha=c3.wf.digest(reply)))
    with pytest.raises(ValueError,match="incomplete C3 review"):
        c3.consult(tmp_path,{},role,"prompt",None)


def test_native_progress_messages_do_not_hide_or_cross_a_group():
    prelude="""当前进度: 9 % - 组装稀疏模式
Memory: 1100/1200 2000/2100
找到非对称矩阵。
缩放因变量：
因变量 rngZ (comp1.rngZ): 1
因变量 rngQ (comp1.rngQ): 1
已使用正交零空间函数。
当前进度: 9 % - 矩阵分解
Memory: 1300/1400 1500/1600
预计“MUMPS”中的总内存使用率为：1.25 GB。
"""
    mixed=TABLE.replace("  Iter",prelude+"  Iter").replace("  3 20","Memory: 10/20 20/30\n  3 20")
    assert trace(LOG.encode(),mixed.encode())["steps"]==4
    english=mixed.replace("预计“MUMPS”中的总内存使用率为：1.25 GB。","Estimated total memory usage in MUMPS: 1.25 GB.")
    assert trace(LOG.encode(),english.encode())["steps"]==4
    for different in ("系数形式偏微分方程 4","Iter SolEst Damping Stepsize","Laminar Flow"):
        with pytest.raises(ValueError):
            trace(LOG.encode(),mixed.replace(prelude,different+"\n"+prelude).encode())
