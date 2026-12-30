"""Equation-level tests. These do not certify a COMSOL solution or wall model."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from server import rng_closure as rng, native_reports

TEMPLATE = """class NativeRecipe {
    static void build(Model m){ /*p2s:rng-build*/ }
    static void verifyTree(Model m){ /*p2s:rng-verify*/ }
}"""
AVAILABLE = dict(scope=True, version=True, adapter=True, source="fixture")
ABSENT = dict(unavailable=True, source="fixture: no adapter")


def kernel(k, e, shear, rotation=0):
    # Only constant expressions compiled into this package. No recipe/task text.
    env = dict(rngK0=1, rngE0=1, rngQ=math.log(k), rngZ=math.log(e),
               exp=math.exp, sqrt=math.sqrt, abs=abs, rngMu=1, rngRho=2, p=10)
    for key, expr in rng.BULK.items():
        for a in "uvw":
            for b in "xyz":
                value = {("u", "y"):shear-rotation, ("v", "x"):rotation}.get((a,b),0)
                expr = expr.replace(f"d({a},{b})", f"({value})")
        env[key] = eval(expr.replace("^","**"), {"__builtins__":{}}, env)
    return env


class Closure(unittest.TestCase):
    def test_decay_exact_integral(self):
        # Zero strain. d(epsilon)/dk=C2 epsilon/k, hence epsilon/k^C2 is conserved.
        k, e = 2., 1.
        dt = 1/32
        def derivative(a,b):
            state = kernel(a,b,0)
            return state["rngSk"], state["rngSe"]
        for _ in range(32):
            a,b = derivative(k,e)
            c,d = derivative(k+dt*a/2,e+dt*b/2)
            f,g = derivative(k+dt*c/2,e+dt*d/2)
            h,i = derivative(k+dt*f,e+dt*g)
            k += dt*(a+2*c+2*f+h)/6
            e += dt*(b+2*d+2*g+i)/6
        self.assertAlmostEqual(k, 2*1.34**(-1/.68), places=7)
        self.assertAlmostEqual(e, 1.34**(-1.68/.68), places=7)

    def test_manufactured_shear_and_rotation(self):
        # Independent expanded source in terms of eta, not (C1-R)*G.
        for eta in (0, 2, 4.38, 7):
            state = kernel(2,1,eta/2,rotation=3)
            extra = .0845*eta**3*(1-eta/4.38)/(1+.012*eta**3)
            self.assertAlmostEqual(state["rngSe"], (1.42*.0845*eta**2-1.68-extra)/2)
            self.assertAlmostEqual(state["rngSk"], .0845*eta**2-1)
            self.assertAlmostEqual(state["rngD"], .5+.338/.71942)
            self.assertAlmostEqual(state["rngStatic"], 10-8/3)
            self.assertAlmostEqual(state["rngMuEff"], 1+.676)

    def test_nonuniform_log_transport(self):
        # SI, k=2 exp(x), eps=3 exp(-x), U=(4,0,0), nu=1. Independent
        # -div(D grad phi)+U.grad phi-source vs transformed PDE coefficients.
        for field,scale,source,sign in (("rngQ","rngK0","rngSk",1),("rngZ","rngE0","rngSe",-1)):
            eq = rng.transport(field,scale,source)
            def value(key,x):
                env = {field:sign*x,scale:2 if sign==1 else 3,source:5,
                       "rngD":1+.0845*(4/3)*math.exp(3*x)/.71942,
                       "exp":math.exp,"u":4,"v":0,"w":0}
                expr = eq[key].replace("[m^2/s]","")
                for axis in "xyz":
                    expr = expr.replace(f"d({field},{axis})",str(sign if axis=="x" else 0))
                return eval(expr, {"__builtins__":{}}, env)
            h = 1e-5
            actual = -sign*(value("c",h)-value("c",-h))/(2*h)-value("f",0)
            d = .0845*4/(3*.71942)
            expected = -(1+d)-sign*3*d+4*sign-5/(2 if sign==1 else 3)
            self.assertAlmostEqual(actual,expected,places=8)

    def test_readback_and_thermal_selection(self):
        for thermal in (True,False):
            code = rng.render(TEMPLATE,thermal)
            self.assertEqual(rng.implementation(code),thermal)
            self.assertEqual("rngKeff" in code,thermal)
            self.assertIn('log(rngEw/rngE0)',code)
            self.assertIn('log(rngKin/rngK0)',code)
            self.assertIn('rngStatic',code)
            with self.assertRaises(ValueError):
                rng.implementation(code.replace("0.0845","0.09",1))
            with self.assertRaises(ValueError):
                rng.render(code)

    def test_order_and_missing_evidence(self):
        routes = {"sst":AVAILABLE}
        self.assertEqual(rng.choose(routes),"investigate:comsol-equations")
        routes["comsol-equations"] = AVAILABLE
        self.assertEqual(rng.choose(routes),"comsol-equations")
        self.assertEqual(rng.match(dict(routes,fluent=AVAILABLE),
                                   dict(solver="fluent",viscous="rng-ke"),None),"fluent")
        routes["comsol-equations"] = dict(AVAILABLE,benchmark="PASS")
        self.assertEqual(rng.choose(routes),"benchmark")
        self.assertEqual(rng.choose(dict(routes,fluent=AVAILABLE)),"fluent")
        self.assertEqual(rng.choose(dict(routes,openfoam=AVAILABLE)),"openfoam")
        routes["comsol-equations"] = ABSENT
        self.assertEqual(rng.choose(routes),"investigate:openfoam")
        routes["fluent"] = AVAILABLE
        self.assertEqual(rng.choose(routes),"fluent")
        routes["openfoam"] = AVAILABLE
        self.assertEqual(rng.choose(routes),"openfoam")
        with self.assertRaises(ValueError):
            rng.match(routes,dict(solver="fluent",viscous="sst"),None)
        routes["openfoam"] = ABSENT
        self.assertEqual(rng.match(routes,dict(solver="fluent",viscous="rng-ke"),None),"fluent")
        routes["fluent"] = ABSENT
        self.assertEqual(rng.match(routes,dict(solver="fluent",viscous="sst"),None),"sst")
        routes["sst"] = dict(AVAILABLE,scope=False)
        self.assertEqual(rng.choose(routes),"investigate:sst")

    def test_selected_reference_is_derived_only_from_a_completed_predecessor(self):
        cases={"wind":dict(task="independent.json",task_sha256="pinned"),"paper":{}}
        event=dict(physical_pass=True,complete=True,action="CONDITIONAL_PASS",
                   terminal_chain=["a","b"],verification={"fixture":1})
        def resolve(name,**change):
            return rng.preceding_reference(Path("round"),cases,{"wind":dict(event,**change)},"paper",name)
        ref=resolve("wind")
        self.assertEqual(ref["terminal_sha256"],"b")
        self.assertEqual(ref["task_sha256"],"pinned")
        for bad in (dict(action="EXPIRED_UNMET"),dict(physical_pass=False),dict(verification={}),
                    dict(terminal_chain=[]),dict(complete=False)):
            with self.assertRaises(ValueError):
                resolve("wind",**bad)
        for name in ("paper","other"):
            with self.assertRaises(ValueError):
                resolve(name)
        doc={"rng_routes":{"comsol-equations":dict(AVAILABLE,benchmark={"selected_case":"wind"})}}
        with self.assertRaisesRegex(ValueError,"managed queue"):
            rng.check_release(doc,None,None)
        with patch.object(rng,"verify_benchmark") as verify:
            rng.check_release(doc,None,MagicMock(rng_reference=ref))
            verify.assert_called_once_with(ref,None)

    def test_fluent_prepared_readback(self):
        settings = MagicMock()
        visc = settings.setup.models.viscous
        plan = dict(version="25.2",viscous="rng-ke")
        visc.model.get_state.return_value = "k-epsilon"
        visc.k_epsilon_model.get_state.return_value = "realizable"
        with self.assertRaises(ValueError):
            native_reports.verify(settings,plan)
        visc.k_epsilon_model.get_state.return_value = "rng"
        native_reports.verify(settings,plan)

    def test_benchmark_replay(self):
        from server.clinic_approval import sha
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/"bench"
            folder.mkdir()
            recipe = folder/"NativeRecipe.java"
            recipe.write_text(rng.render(TEMPLATE))
            asset = root/"recipe.java"
            asset.write_bytes(recipe.read_bytes())
            task = folder/"task.json"
            task.write_text('{"rng_benchmark":true,"metrics":{"k":{}},"numerical_verification":{"accuracy":{"k":{"a":{"method":"analytic"}}}}}')
            ref = dict(task=str(task),task_sha256=sha(task),terminal_sha256="fixture",verification={})
            row = dict(solver="comsol",folder=str(folder),terminal_sha256="fixture",input_sha256=sha(recipe))
            with patch("server.campaign.ledger_rows",return_value=[row]), \
                    patch("server.managed_workflow.audit") as audit, \
                    patch("server.numerical_verification.archive_matches",return_value=False) as replay:
                with self.assertRaisesRegex(ValueError,"unverified benchmark"):
                    rng.verify_benchmark(ref,asset)
                replay.return_value = True
                rng.verify_benchmark(ref,asset)
                audit.assert_called_with(row,folder.resolve())
                asset.write_text(rng.render(TEMPLATE,thermal=True))
                with self.assertRaisesRegex(ValueError,"different benchmark"):
                    rng.verify_benchmark(ref,asset)
