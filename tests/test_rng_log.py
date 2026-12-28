"""Offline source and tangent checks, no claim about a vendor nonlinear iterate."""
import ast
import hashlib
import math
import re

import pytest

from server import rng_native


# Frozen SI inputs and worker digest from the failed first submission.
P=dict(bodyL=.05,tailL=.05,spanW=.005,ductH=.01,baseT=.003,sideT=.00075,
       hotStart=.02,hotEnd=.03,postR=0,postX=.025,pickTol=1e-7,rngHmin=.0001,
       rngHmax=.001,rngGap=.0005,rngRho=1.1769955884,rngMu=1.8537340509e-5,
       rngKf=.02638446571,rngKs=202.4,rngCp=1006.3739077,rngSpeed=6.449506704400405,
       rngPout=0,rngTin=300,rngLoad=1,rngKin=.15598551273789665,rngEin=20.69007895614226,
       rngK0=.15598551273789665,rngE0=20.69007895614226,rngCmuW=.0845,rngKappa=.41,
       rngElog=9.8,rngPrt=.85,wallLaw="composite",epsilonInlet="upstream-flux")


def test_old_recipe_and_coupled_flux():
    old=rng_native.render(P)
    assert hashlib.sha256(old.encode()).hexdigest()=="44716f77002e71506f9dab05cff9e5875cbd2193215ba541f86e80ee10d49a71"
    for bad in (False,None,"auto"):
        with pytest.raises(ValueError):
            rng_native.render(dict(P,stationary=bad))
    p=dict(P,stationary="coupled")
    new=rng_native.render(p)
    assert rng_native.verify(new)==p
    assert '"logKMin","MinVolume","rngFluid","rngQ","1"' in new
    assert '"logEpsilonMax","MaxVolume","rngFluid","rngZ","1"' in new
    assert 'rngE/rngK"' not in new and 'log(rngEw/rngE0)' not in new
    assert '"rngWall","r","rngWallLog"' in new
    for expr in ("u*(rngEin-rngE)/rngE0/1[m^2/s]","u*rngE-rngD*rngE*rngZx"):
        assert expr in new and expr in old


class LazyIf(ast.NodeTransformer):
    """Match COMSOL if(): never evaluate the unused argument."""
    def visit_Call(self,node):
        self.generic_visit(node)
        return ast.IfExp(*node.args) if node.func.id=="branch" else node


def fields(q,z,shear):
    # Evaluate only fixed package expressions, never task text.
    source=rng_native.render(dict(P,stationary="coupled"))
    formulas=dict(re.findall(r'\{"(rng\w+)","([^"]+)"\}',source))
    env=dict(P,rngQ=q,rngZ=z,rngS2=shear**2,exp=math.exp,log=math.log,sqrt=math.sqrt,abs=abs)
    for key in ("rngK","rngE","rngNut","rngEta","rngR","rngSe","rngUstar","rngYp","rngUp",
                "rngGamma","rngLogEw","rngViscLog","rngOuterLog","rngWallLog","rngEw"):
        code=ast.parse(formulas[key].replace("^","**").replace("if(","branch("),mode="eval")
        expr=ast.fix_missing_locations(LazyIf().visit(code))
        env[key]=eval(compile(expr,"<fixed SI>","eval"),{"__builtins__":{}},env)
    return env


@pytest.mark.parametrize("q,z,shear",[(0,0,0),(-1,1,200),(1,-.4,-640)])
def test_source_and_log_jacobian(q,z,shear):
    f=fields(q,z,shear)
    k,e=f["rngK"],f["rngE"]
    eta=abs(shear)*k/e
    d=1+.012*eta**3
    r=eta*(1-eta/4.38)/d
    dr=(1-2*eta/4.38-3*.012*eta**2*r)/d
    nu=.0845*k**2/e
    assert f["rngNut"]==pytest.approx(nu)
    assert f["rngSe"]==pytest.approx(((1.42-r)*nu*shear**2-1.68*e)*e/k)
    loss=1.68*e**2/k
    a=.0845*k*shear**2
    tangent=(a*(1.42-r-eta*dr)+loss,a*eta*dr-2*loss,.0845*k*shear*(2*(1.42-r)-eta*dr))
    h=1e-5
    for i,slope in enumerate(tangent):
        lo=[q,z,shear]
        hi=lo.copy()
        lo[i]-=h
        hi[i]+=h
        assert (fields(*hi)["rngSe"]-fields(*lo)["rngSe"])/(2*h)==pytest.approx(slope)
    y,g=f["rngYp"],f["rngGamma"]
    visc=2*P["rngMu"]/P["rngRho"]*k/P["rngGap"]**2*math.exp(-g)
    outer=f["rngUstar"]**3/(P["rngGap"]*P["rngKappa"])*math.exp(-1/g)
    assert f["rngWallLog"]==pytest.approx(math.log((visc+outer)/P["rngE0"]))
    dg=.5*g*(4-y/(1+y))
    slope=(visc*(1-dg)+outer*(1.5+dg/g**2))/(visc+outer)
    assert (fields(q+h,z,shear)["rngWallLog"]-fields(q-h,z,shear)["rngWallLog"])/(2*h)==pytest.approx(slope)


def test_underflow_is_distinct_from_zero_physical_scales():
    f=fields(-800,-400,0)
    assert f["rngK"]==0 and f["rngE"]>0 and f["rngGamma"]==0
    assert f["rngSe"]==pytest.approx(-1.68*P["rngE0"]**2/P["rngK0"])
    assert f["rngWallLog"]==f["rngViscLog"] and math.isfinite(f["rngWallLog"])
    assert math.isfinite(f["rngUp"]) and f["rngUstar"]>0
    f=fields(-400,-800,1)
    assert f["rngE"]==0 and math.isfinite(f["rngR"])
    assert f["rngNut"]==pytest.approx(.0845*P["rngK0"]**2/P["rngE0"])
