"""Host-only, fixed-recipe Windows COMSOL construction. No solve tool or study release."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import time

from scripts import check_comsol_java as java
from . import rng_native, standalone
from .managed_job import require
from .windows_job import lock_input


PROBE = r"""
import com.comsol.model.*;
import com.comsol.model.util.ModelUtil;
import java.nio.file.*;
import java.io.*;
import java.util.*;

public final class InspectRng {
    public static void main(String[] args) throws Exception {
        if (args.length!=1 || !Set.of("build","reopen").contains(args[0]) ||
            !"START".equals(new BufferedReader(new InputStreamReader(System.in)).readLine()))
            throw new IOException("host release required");
        ModelUtil.initStandalone(false);
        String tag=ModelUtil.uniquetag("inspect");
        Path mph=Path.of("unsolved.mph").toAbsolutePath();
        boolean build=args[0].equals("build");
        Model m=build ? ModelUtil.create(tag) : ModelUtil.loadCopy(tag,mph.toString());
        try {
            if(build) {
                NativeRecipe.build(m);
                m.study(NativeRecipe.STUDY).createAutoSequences("sol");
                NativeRecipe.results(m);
            }
            NativeRecipe.verifyTree(m);
            NativeRecipe.require(m.sol(NativeComsol.solver(m)).isEmpty(),"unexpected solution");
            NativeRecipe.readReports(m,false);
            var c=m.component("comp1");
            List<String> tree=new ArrayList<>();
            tree.add("version="+ModelUtil.getComsolVersion());
            tree.add("elements="+c.mesh("mesh1").getNumElem());
            for(String[] pair:NativeRecipe.parameters) tree.add(pair[0]+"="+m.param().get(pair[0]));
            for(String[] pair:NativeRecipe.variables) tree.add(pair[0]+"="+c.variable("rngVars").get(pair[0]));
            tree.add("drag="+c.common("drag").getString("weakExpression"));
            tree.add("compressibility="+c.physics("spf").prop("PhysicalModelProperty").getString("Compressibility"));
            for(String t:NativeRecipe.groups) tree.add(t+"="+Arrays.toString(c.selection(t).entities()));
            for(String[] spec:NativeRecipe.reports) tree.add("report="+Arrays.toString(spec));
            for(String t:NativeRecipe.equations) {
                var p=c.physics(t);
                tree.add(t+"="+p.getType()+" "+m.study("std1").feature("stat").solveFor("/physics/"+t));
                for(String f:p.feature().tags()) {
                    var feature=p.feature(f);
                    tree.add(t+"/"+f+"="+feature.getType()+" "+feature.isActive());
                    for(String key:new String[]{"c","f","da","mu","rho","p0","U0in","r","g"}) {
                        if(!feature.hasProperty(key)) continue;
                        String kind=feature.getValueType(key);
                        String actual=kind.endsWith("Matrix") ? Arrays.deepToString(feature.getStringMatrix(key)) :
                            kind.endsWith("Array") ? Arrays.toString(feature.getStringArray(key)) : feature.getString(key);
                        tree.add(t+"/"+f+"/"+key+" "+kind+"="+actual);
                    }
                }
            }
            if(build) {
                if(Files.exists(mph)) throw new IOException("occupied output");
                m.save(mph.toString());
            }
            Files.write(Path.of(args[0]+".txt"),tree,StandardOpenOption.CREATE_NEW);
        } catch (Exception e) {
            for(String t:m.component().tags()) {
                var c=m.component(t);
                for(String p:c.physics().tags()) {
                    var physics=c.physics(p);
                    for(String f:physics.feature().tags()) {
                        var node=physics.feature(f);
                        System.err.println(p+"/"+f+" "+node.getType()+" "+Arrays.toString(node.properties()));
                    }
                }
            }
            throw e;
        } finally { ModelUtil.remove(tag); }
        System.exit(0);
    }
}
"""


def compile_probe(root, target, code):
    files=java.sources()
    files["NativeRecipe.java"]=code.encode("utf8")
    cmd=java.compile_worker(root,target,files)
    path=target/"InspectRng.java"
    with path.open("x",encoding="utf8") as f:
        f.write(PROBE)
    java.compile_sources(root,target,[path],extra=True)
    return [cmd[0],"-XX:ActiveProcessorCount=1","-cp",java.phase_classpath(root,target),"InspectRng"]


def inspect(path,pin,output):
    """Inputs are host-bound numerical data only. Never load a caller's Java file or MPH."""
    require(not standalone.managed(os.environ) and not os.environ.get("P2S_ENROLLMENT"),
            "separate original host inspection context required")
    with lock_input(path), standalone.exclusive():
        require(standalone.sha(path)==pin,"changed inspection configuration")
        cfg=json.loads(path.read_text(encoding="utf-8-sig"))
        require(cfg["host"]==socket.gethostname() and cfg["action"]=="INSPECT_UNSOLVED"
                and cfg["authorization_ref"].strip() and cfg["operation_id"].strip(),"wrong inspection scope")
        if "timeout_s" in cfg:
            require(type(cfg["timeout_s"]) is int and cfg["timeout_s"]>0,"bounded host timeout required")
        root=standalone.discover(os.environ.get("COMSOL_ROOT") or cfg["root"])
        require(root==Path(cfg["root"]).resolve(strict=True),"use the host COMSOL_ROOT")
        version=list(standalone.version(root))
        require(version==cfg["version"],"changed COMSOL installation")
        code=rng_native.render(cfg["parameters"])
        reason=standalone.resources(standalone.observe())
        require(not reason,reason)
        output.mkdir()
        target=output/"source"
        target.mkdir()
        cmd=compile_probe(root,target,code)
        env=java.java_environment(root)
        compiler=java.compiler(root)
        report=dict(state="INSPECTING",operation_id=cfg["operation_id"],config_sha256=pin,
                    compiler="javac" if len(compiler)==1 else "ecj",
                    compiler_sha256=standalone.sha(compiler[0] if len(compiler)==1 else compiler[2]),
                    recipe_sha256=hashlib.sha256(code.encode()).hexdigest(),version=version,
                    submissions=0,first_submit_ns=None,scientific_pass="NOT_RUN",workers={})
        # Explicit shared limits stay shared. Otherwise use the original host worker limit.
        shared_end=time.monotonic()+cfg["timeout_s"] if "timeout_s" in cfg else None
        def launch(stage):
            end=shared_end if shared_end is not None else time.monotonic()+standalone.WORKER_TIMEOUT_S
            def release(pid):
                reason=standalone.resources(standalone.observe(),pid)
                require(not reason,reason)
                require(time.monotonic()<end,"inspection expired")
            left=end-time.monotonic()
            require(left>0,"inspection expired")
            pid=standalone.owned(cmd+[stage],output,env,output/(stage+".log"),left,release)
            report["workers"][stage]=pid
            require((output/(stage+".txt")).stat().st_size>0,"missing tree receipt")
        launch("build")
        mph=output/"unsolved.mph"
        require(mph.stat().st_size>0,"empty unsolved model")
        with lock_input(mph):
            before=standalone.sha(mph)
            launch("reopen")
            require(standalone.sha(mph)==before,"changed unsolved model")
        require((output/"build.txt").read_bytes()==(output/"reopen.txt").read_bytes(),
                "different independently reopened tree")
        report.update(state="UNSOLVED_TREE_REOPENED",mph_sha256=before,
                      tree_sha256=standalone.sha(output/"reopen.txt"),active_at_close=0)
        with (output/"inspection.json").open("x",encoding="utf8") as f:
            json.dump(report,f,indent=2)
        return report


def create(path,pin,output):
    from mcp.server.fastmcp import FastMCP
    from .managed_workflow import runtime_identity
    api=FastMCP("Paper2Simu unsolved inspection")
    @api.tool()
    def inspection_status()->dict:
        """Identify this process. No COMSOL startup."""
        return runtime_identity("inspection")
    @api.tool()
    def inspect_unsolved(config_sha256:str)->dict:
        """Inspect only the numerical specification fixed by the local host."""
        require(config_sha256==pin,"wrong host binding")
        return inspect(path,pin,output)
    return api


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config",type=Path)
    parser.add_argument("sha256")
    parser.add_argument("output",type=Path)
    parser.add_argument("--stdio",action="store_true")
    args=parser.parse_args()
    inputs=args.config.resolve(strict=True),args.sha256,args.output.absolute()
    if args.stdio:
        create(*inputs).run(transport="stdio")
    else:
        print(json.dumps(inspect(*inputs)))
