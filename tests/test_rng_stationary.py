"""Offline checks of the injected solver block. No COMSOL runtime or solver."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from server import rng_inspect, rng_native, rng_stationary
from tests.test_rng_native import parameters


class Stationary(unittest.TestCase):
    def test_repairs_change_only_the_coupled_newton_step(self):
        p = dict(parameters(), stationary="coupled")
        parent = rng_native.render(p)
        for patch in (dict(stationary="extend", subiterations=13), dict(stationary="backtracking")):
            params = dict(p, **patch)
            source = rng_native.render(params)
            self.assertEqual(rng_native.verify(source), params)
            self.assertEqual(rng_native.signals(p), rng_native.signals(params))
            before, after = parent.split(rng_stationary._BLOCK)
            self.assertTrue(source.split("\n",1)[1].startswith(before.split("\n",1)[1]))
            self.assertTrue(source.endswith(after))
            self.assertNotIn("/*OBSERVED*/",source)
            self.assertNotIn("runAll",source)
            for key in ("subiter","subtermauto","subntolfact","subtermonres"):
                self.assertNotIn(f'.set("{key}",',source)
            if params["stationary"] == "extend":
                self.assertIn('limit==13',source)
                self.assertIn('Math.addExact(limit,13)',source)
                self.assertNotIn('"bcktrack"',source)
            else:
                self.assertIn('block.set("subtermconst",mode)',source)
                self.assertIn('block.set("subjtech","onevery")',source)
                self.assertNotIn('.set("maxsubiter",',source)

    def test_limit_belongs_only_to_a_bound_extension(self):
        for value in (True, 2.5, "13", 0, -3, 2**30, None):
            with self.assertRaises(ValueError):
                rng_native.render(dict(parameters(), stationary="extend", subiterations=value))
        for extra in ({},dict(stationary="coupled"),dict(stationary="backtracking")):
            with self.assertRaises(ValueError):
                rng_native.render(dict(parameters(), subiterations=13, **extra))
        with self.assertRaises(ValueError):
            rng_native.render(dict(parameters(),stationary="extend"))

    def test_opt_in_and_independent_read(self):
        original = rng_native.render(parameters())
        self.assertEqual(original, rng_stationary.augment(original, {}))
        self.assertNotIn("configureStationary", original)
        with self.assertRaises(ValueError):
            rng_stationary.augment(original, {"stationary": "changed"})
        with self.assertRaises(ValueError):
            rng_stationary.augment(original.replace("void results", "void other"), {"stationary": "coupled"})
        source = rng_stationary.augment(original, {"stationary": "coupled"})
        self.assertIn("if(m.sol(NativeComsol.solver(m)).isEmpty()) stationary(m,true);", source)
        self.assertIn("readReports(Model m,boolean evaluate) {\n        stationary(m,false);", source)
        self.assertIn("NativeRecipe.readReports(m,false)", rng_inspect.PROBE)
        worker = (rng_native.TEMPLATE.parent / "NativeComsol.java").read_text(encoding="utf8")
        order = [worker.index(marker) for marker in (
            'm.study(NativeRecipe.STUDY).createAutoSequences("sol")', "configureStationary.accept(m)",
            'event("HELD ', 'expect("SOLVE ', 'if (tx==null) m.sol(seq).runAll()')]
        self.assertEqual(sorted(order), order)
        self.assertNotIn("runAll", source)

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "needs standalone JDK")
    def test_native_block_on_synthetic_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "Tree.java"
            for mode, block in (("coupled",rng_stationary._BLOCK),
                                ("extend",rng_stationary._EXTEND.replace("/*OBSERVED*/","13")),
                                ("backtracking",rng_stationary._BACKTRACK)):
                source.write_text(_TREE.replace("/*BLOCK*/", block), encoding="utf8")
                subprocess.run(["javac", "-proc:none", str(source)], cwd=tmp, check=True)
                subprocess.run(["java", "-cp", tmp, "Tree",mode], cwd=tmp, check=True)


_TREE = r"""
import java.util.*;
class Tree {
    static void require(boolean ok,String msg) { if(!ok) throw new IllegalStateException(msg); }
    static class NativeComsol { static String solver(Model m) {return "attached";} }
    static class Model extends SolverFeature { Model sol(String tag) {return this;} }
    static class SolverFeatureList extends LinkedHashMap<String,SolverFeature> {
        String[] tags(){return keySet().toArray(new String[0]);}
    }
    static class SolverFeature {
        String type,tag;
        boolean active=true;
        SolverFeatureList children=new SolverFeatureList();
        Map<String,Object> p=new HashMap<>();
        String tag(){return tag;}
        String getType(){return type;}
        boolean isActive(){return active;}
        boolean hasProperty(String k){return p.containsKey(k);}
        int getInt(String k){return (Integer)p.get(k);}
        double getDouble(String k){return (Double)p.get(k);}
        String getString(String k){return (String)p.get(k);}
        String[] getStringArray(String k){return (String[])p.get(k);}
        void set(String k,Object v){p.put(k,v);}
        SolverFeatureList feature(){return children;}
        SolverFeature feature(String t){return children.get(t);}
        SolverFeature add(String t,String kind,String... group){
            var f=new SolverFeature();
            f.tag=t; f.type=kind; children.put(t,f);
            f.set("segvar",group); f.set("segvarspec","all"); f.set("subdtech","const");
            f.set("subtermauto","tol"); f.set("maxsubiter",13); f.set("subiter",3);
            f.set("subtermonres","auto"); f.set("subntolfact",2.5);
            return f;
        }
    }
    /*BLOCK*/
    static void rejected(Model m,boolean configure){
        try { stationary(m,configure); throw new AssertionError(); }
        catch(IllegalStateException expected){}
    }
    public static void main(String[] args){
        var m=new Model();
        var vars=m.add("variables","Variables");
        var q=vars.add("comp1_rngQ","Field");
        vars.add("dissipation","Field").set("comp",new String[]{"comp1.rngZ"});
        var stat=m.add("steady","Stationary");
        var seg=stat.add("iterations","Segregated");
        var adv=stat.add("logging","Advanced"); adv.set("convinfo","on");
        seg.add("disabled","SegregatedStep","comp1_rngQ").active=false;
        var heat=seg.add("temperature","SegregatedStep","comp1_rngFluidRise");
        var z=seg.add("first","SegregatedStep","dissipation");
        var k=seg.add("second","SegregatedStep","comp1_rngQ");
        var up=seg.add("flow","SegregatedStep","comp1_u","comp1_p");
        rejected(m,false);
        k.set("segvar",new String[]{"comp1_rngQ","comp1_p"});
        rejected(m,true);
        k.set("segvar",new String[]{"comp1_rngQ"});
        stationary(m,true);
        stationary(m,false);
        require("detailed".equals(adv.getString("convinfo")),"field diagnostics");
        require(Arrays.equals(z.getStringArray("segvar"),new String[]{"dissipation","comp1_rngQ"}),"block");
        require("const".equals(up.getString("subdtech")) && "const".equals(heat.getString("subdtech")),"other");
        String selected=z.getString("subdtech");
        z.set("subdtech","const"); rejected(m,false);
        z.set("subdtech",selected); q.set("scaleval","2"); rejected(m,false);
        q.set("scaleval","1"); z.active=false; rejected(m,false);
        z.active=true;
        require(z.getDouble("subntolfact")==2.5 && "auto".equals(z.getString("subtermonres")),"tolerance");
        require(z.getInt("subiter")==3 && up.getInt("maxsubiter")==13 && heat.getInt("maxsubiter")==13,"scope");
        if("extend".equals(args[0])){
            require("hnlin".equals(selected) && z.getInt("maxsubiter")==26,"extended");
            z.set("maxsubiter",14); rejected(m,false); rejected(m,true);
            z.set("maxsubiter",13); z.set("subtermauto","itertol"); rejected(m,true);
        } else if("backtracking".equals(args[0])){
            require("bcktrack".equals(selected) && "tol".equals(z.getString("subtermconst")),"technique");
            require("fullest".equals(z.getString("subbackmethod")) && "onevery".equals(z.getString("subjtech")),"Jacobian");
            z.set("subjtech","minimal"); rejected(m,false);
            z.set("subtermauto","itertol"); stationary(m,true);
            require("itertol".equals(z.getString("subtermconst")) && z.getInt("subiter")==3,"itertol");
            z.set("subtermconst","iter"); rejected(m,false);
        }
    }
}
"""
