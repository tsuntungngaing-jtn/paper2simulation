"""Offline checks of the injected solver block. No COMSOL runtime or solver."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from server import rng_inspect, rng_native, rng_stationary
from tests.test_rng_native import parameters


class Stationary(unittest.TestCase):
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
            source.write_text(_TREE.replace("/*BLOCK*/", rng_stationary._BLOCK), encoding="utf8")
            subprocess.run(["javac", "-proc:none", str(source)], cwd=tmp, check=True)
            subprocess.run(["java", "-cp", tmp, "Tree"], cwd=tmp, check=True)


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
        String getString(String k){return (String)p.get(k);}
        String[] getStringArray(String k){return (String[])p.get(k);}
        void set(String k,Object v){p.put(k,v);}
        SolverFeatureList feature(){return children;}
        SolverFeature feature(String t){return children.get(t);}
        SolverFeature add(String t,String kind,String... group){
            var f=new SolverFeature();
            f.tag=t; f.type=kind; children.put(t,f);
            f.set("segvar",group); f.set("segvarspec","all"); f.set("subdtech","const");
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
        z.set("subdtech","const"); rejected(m,false);
        z.set("subdtech","hnlin"); q.set("scaleval","2"); rejected(m,false);
        q.set("scaleval","1"); z.active=false; rejected(m,false);
    }
}
"""
