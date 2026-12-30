"""Opt-in log-variable block for the native RNG stationary sequence.

COMSOL 6.3 Programming Reference, Advanced (Table 6-25), SegregatedStep (Table 6-66) and
Variables (Table 6-81). Q and Z are dimensionless log ratios, so a unit
step is one natural-log unit. Leave damping values to the nonlinear solver.
"""

_TEMPLATE = r"""
    static SolverFeature activeSolver(SolverFeatureList nodes,String type) {
        SolverFeature found=null;
        for(String tag:nodes.tags()) {
            var node=nodes.get(tag);
            if(!type.equals(node.getType()) || !node.isActive()) continue;
            require(found==null,"ambiguous active "+type);
            found=node;
        }
        require(found!=null,"missing active "+type);
        return found;
    }
    static String logName(String name) {
        for(String v:new String[]{"rngQ","rngZ"})
            if(name.equals(v) || name.equals("comp1_"+v) || name.equals("comp1."+v)) return v;
        return null;
    }
    static void stationary(Model m,boolean configure) {
        var seq=m.sol(NativeComsol.solver(m));
        var vars=activeSolver(seq.feature(),"Variables");
        var stat=activeSolver(seq.feature(),"Stationary");
        var seg=activeSolver(stat.feature(),"Segregated");
        Map<String,SolverFeature> fields=new HashMap<>();
        for(String tag:vars.feature().tags()) {
            var field=vars.feature(tag);
            String name=logName(tag);
            if(name==null && field.hasProperty("comp")) {
                String[] comp=field.getStringArray("comp");
                if(comp.length==1) name=logName(comp[0]);
            }
            if(name!=null) require(fields.put(name,field)==null,"duplicate field "+name);
        }
        Map<String,String> members=new LinkedHashMap<>();
        List<String> steps=new ArrayList<>();
        for(String tag:seg.feature().tags()) {
            var step=seg.feature(tag);
            if(!"SegregatedStep".equals(step.getType()) || !step.isActive()) continue;
            String[] group=step.getStringArray("segvar");
            System.err.println("RNG step "+tag+" "+Arrays.toString(group)+" "+step.getString("subdtech"));
            int before=members.size();
            for(String item:group) {
                String name=logName(item);
                for(var entry:fields.entrySet())
                    if(item.equals(entry.getValue().tag())) name=entry.getKey();
                if(name!=null) require(members.put(name,item)==null,"duplicate step member "+name);
            }
            if(members.size()==before) continue;
            require(members.size()-before==group.length && "all".equals(step.getString("segvarspec")),
                    "cannot isolate RNG block in "+tag);
            steps.add(tag);
        }
        require(members.size()==2 && fields.keySet().equals(members.keySet()),"missing RNG log fields");
        // Log per-field estimates for the existing termination criterion only.
        for(String tag:stat.feature().tags()) {
            var node=stat.feature(tag);
            if("Advanced".equals(node.getType()) && node.isActive() && node.hasProperty("convinfo")) {
                if(configure) node.set("convinfo","detailed");
                System.err.println("RNG solver log "+tag+" "+node.getString("convinfo"));
            }
        }
        var block=seg.feature(steps.get(0));
        if(configure) {
            if(steps.size()>1) {
                seg.feature().remove(steps.get(1));
                block.set("segvar",members.values().toArray(new String[0]));
            }
/*RNG_NEWTON*/
        for(var field:fields.values()) {
            if(configure) {
                field.set("scalemethod","manual");
                field.set("scaleval","1");
            }
            String method=field.getString("scalemethod");
            String value=field.getString("scaleval");
            System.err.println("RNG scale "+field.tag()+" "+method+" "+value);
            require("manual".equals(method) && Double.parseDouble(value)==1,"RNG log scale changed");
        }
        if(configure) stationary(m,false);
    }
"""

# Preserve the bytes of the reviewed parent.
_BLOCK = _TEMPLATE.replace("/*RNG_NEWTON*/", r"""            block.set("subdtech","hnlin");
        } else {
            require(steps.size()==1 && "hnlin".equals(block.getString("subdtech")),
                    "RNG joint nonlinear step changed");
        }""")

# 6.3 Reference, Fully Coupled, Termination Technique. Only "tol" uses
# Maximum number of iterations. "itertol" uses Number of iterations and
# may finish an inner sweep before tolerance. Never exchange those modes.
_EXTEND = _TEMPLATE.replace("/*RNG_NEWTON*/", r"""            block.set("subdtech","hnlin");
            String mode=block.getString("subtermauto");
            int limit=block.getInt("maxsubiter");
            System.err.println("RNG parent "+block.tag()+" "+mode+" maxsubiter="+limit);
            require("tol".equals(mode) && limit==/*OBSERVED*/,"different RNG Newton limit or mode");
            String stop=block.getString("subtermonres");
            double factor=block.getDouble("subntolfact");
            block.set("maxsubiter",Math.addExact(limit,/*OBSERVED*/));
            require(stop.equals(block.getString("subtermonres")) && factor==block.getDouble("subntolfact"),
                    "RNG Newton tolerance changed");
        } else {
            String mode=block.getString("subtermauto");
            int limit=block.getInt("maxsubiter");
            require(steps.size()==1 && "hnlin".equals(block.getString("subdtech"))
                    && "tol".equals(mode) && limit==2*/*OBSERVED*/,"RNG joint extended step changed");
            System.err.println("RNG Newton "+block.tag()+" "+mode+" maxsubiter="+limit
                    +" subtermonres="+block.getString("subtermonres")+" subntolfact="+block.getDouble("subntolfact"));
        }""")

# Backtracking uses the residual and system matrix to estimate a step (6.3
# Reference, Fully Coupled, Backtracking (Newton)). subjtech applies to
# bcktrack, not hnlin. The stationary default is already onevery.
_BACKTRACK = _TEMPLATE.replace("/*RNG_NEWTON*/", r"""            block.set("subdtech","hnlin");
            // bcktrack uses subtermconst, whose default is fixed iterations.
            // Carry over the effective automatic Newton stopping technique.
            String mode=block.getString("subtermauto");
            require("tol".equals(mode) || "itertol".equals(mode),"unknown RNG termination");
            String limitKey="tol".equals(mode) ? "maxsubiter" : "subiter";
            int limit=block.getInt(limitKey);
            String stop=block.getString("subtermonres");
            double factor=block.getDouble("subntolfact");
            block.set("subdtech","bcktrack");
            block.set("subbackmethod","fullest");
            block.set("subjtech","onevery");
            block.set("subtermconst",mode);
            require(mode.equals(block.getString("subtermconst")) && limit==block.getInt(limitKey)
                    && stop.equals(block.getString("subtermonres")) && factor==block.getDouble("subntolfact"),
                    "RNG Newton termination changed");
        } else {
            String mode=block.getString("subtermconst");
            String method=block.getString("subbackmethod");
            String jac=block.getString("subjtech");
            require(steps.size()==1 && "bcktrack".equals(block.getString("subdtech"))
                    && "fullest".equals(method) && "onevery".equals(jac)
                    && ("tol".equals(mode) || "itertol".equals(mode)),
                    "RNG joint backtracking step changed");
            String limitKey="tol".equals(mode) ? "maxsubiter" : "subiter";
            System.err.println("RNG backtracking "+block.tag()+" "+method+" "+jac+" "+mode
                    +" "+limitKey+"="+block.getInt(limitKey)+" subtermonres="+block.getString("subtermonres")
                    +" subntolfact="+block.getDouble("subntolfact"));
        }""")


# Retain the old recipe bytes for evidence replay only. Table 6-66 documents
# subdamp as a real value, not as a per-iteration callback.
_FLOW_GROUP = r"""
        SolverFeature flow=null;
        for(String tag:seg.feature().tags()) {
            var step=seg.feature(tag);
            if(!step.isActive() || !"SegregatedStep".equals(step.getType())) continue;
            var group=new HashSet<String>();
            for(String field:step.getStringArray("segvar")) group.add(field.replaceFirst("^comp1[_.]",""));
            if(!group.contains("u") && !group.contains("p")) continue;
            require(flow==null && group.equals(Set.of("u","p")),"ambiguous flow group");
            flow=step;
        }
"""
_FLOW = _FLOW_GROUP + r"""        require(flow!=null && "const".equals(flow.getString("subdtech")) &&
            "iter".equals(flow.getString("subtermconst")) && flow.getInt("subiter")==1,
            "expected one constant flow step");
        String schedule="if(niterCMP==1,/*TRIAL*/,/*ORIGINAL*/)";
        if(configure) {
            require(flow.getDouble("subdamp")==/*ORIGINAL*/,"flow damping changed before trial");
            flow.set("subdamp",schedule);
        }
        String actual=flow.getString("subdamp");
        System.err.println("RNG flow "+flow.tag()+" subdamp="+actual);
        require(schedule.equals(actual.replaceAll("\\s+","")),"first-only flow schedule unavailable");
        if(configure) {
            // The last active group is u,p. Outer probes cannot observe a rejected inner trial.
            var file=Path.of("rng-extrema.txt").toAbsolutePath();
            require(!Files.exists(file),"existing RNG probe data");
            m.result().table().create("rngExtrema","Table");
            var table=m.result().table("rngExtrema");
            table.set("storetable","inmodelandonfile");
            table.set("filename",file.toString());
            String[] expr={"sqrt(abs(rngS2))","rngQ","rngZ","2*rngQ-rngZ","2*rngZ-rngQ"};
            String[] names={"Strain","Q","Z","NutLog","SinkLog"};
            for(int i=0;i<expr.length;i++) for(String kind:new String[]{"minimum","maximum"}) {
                String tag="rng"+names[i]+kind;
                m.component("comp1").probe().create(tag,"Domain");
                var probe=m.component("comp1").probe(tag);
                probe.selection().named("rngFluid");
                probe.set("type",kind);
                probe.set("points","integration");
                probe.set("expr",expr[i]);
                probe.set("table","rngExtrema");
                probe.genResult(seq.tag());
            }
            seg.set("probesel","all");
        }
"""


_FLOW_SEARCH = _FLOW_GROUP + r"""        require(flow!=null && "iter".equals(flow.getString("subtermconst"))
                && flow.getInt("subiter")==1,"expected one flow step");
        if(configure) {
            require("const".equals(flow.getString("subdtech")) &&
                flow.getDouble("subdamp")==/*MAX*/,"parent flow step differs");
            flow.set("subdtech","bcktrack");
            flow.set("subbackmethod","fullest");
            flow.set("subbacktrackonce",true);
            flow.set("submaxdamp",/*MAX*/);
            flow.set("subjtech","onevery");
        } else {
            require("bcktrack".equals(flow.getString("subdtech")) &&
                "fullest".equals(flow.getString("subbackmethod")) && flow.getBoolean("subbacktrackonce") &&
                "onevery".equals(flow.getString("subjtech")) && flow.getDouble("submaxdamp")==/*MAX*/ &&
                flow.getDouble("submindamp")<=/*MAX*/,"flow backtracking controls changed");
            System.err.println("RNG flow search "+flow.tag()+" max="+flow.getDouble("submaxdamp")
                +" min="+flow.getDouble("submindamp"));
        }
"""

_DIAGNOSTICS = r"""
        if(!configure) {
            System.err.println("RNG stopping "+block.tag()+" subtermonres="+block.getString("subtermonres")
                +" subntolfact="+block.getDouble("subntolfact")+" subreserrfact="+block.getDouble("subreserrfact")
                +" segterm="+seg.getString("segterm")+" control="+stat.getString("control")
                +" stol="+stat.getDouble("stol"));
            var study=m.study(STUDY).feature("stat");
            if(study.hasProperty("usestol")) {
                boolean custom=study.getBoolean("usestol");
                System.err.println("RNG study usestol="+custom);
                if(custom) System.err.println("RNG study stol="+study.getDouble("stol"));
            }
            for(String key:new String[]{"control","initmethod","initsol"})
                if(vars.hasProperty(key)) System.err.println("RNG variables "+key+"="+vars.getString(key));
            for(String tag:seg.feature().tags()) {
                var step=seg.feature(tag);
                if(step.isActive() && "SegregatedStep".equals(step.getType())
                        && "const".equals(step.getString("subdtech")))
                    System.err.println("RNG constant "+tag+" subdamp="+step.getDouble("subdamp"));
            }
        } else {
            // Segregated probes sample outer states. They cannot identify rejected line-search trials.
            var file=Path.of("rng-extrema.txt").toAbsolutePath();
            require(!Files.exists(file),"existing RNG probe data");
            m.result().table().create("rngExtrema","Table");
            var table=m.result().table("rngExtrema");
            table.set("storetable","inmodelandonfile");
            table.set("filename",file.toString());
            String[][] expr={{"Speed","sqrt(u^2+v^2+w^2)"},{"Strain","sqrt(abs(rngS2))"},
                {"Q","rngQ"},{"Z","rngZ"},{"NutLog","2*rngQ-rngZ"},{"SinkLog","2*rngZ-rngQ"},
                {"K","rngK"},{"E","rngE"},{"Production","rngG"},{"Mu","rngMuEff"},{"Correction","rngR"}};
            for(String region:new String[]{"rngFluid","rngInlet","rngWall"}) {
                boolean domain=region.equals("rngFluid");
                for(String[] pair:expr) for(String kind:new String[]{"minimum","maximum"}) {
                    String tag=region+pair[0]+kind;
                    var comp=m.component("comp1");
                    comp.probe().create(tag,domain?"Domain":"Boundary");
                    var probe=comp.probe(tag);
                    probe.selection().named(region);
                    probe.set("type",kind);
                    probe.set("points","integration");
                    probe.set("expr",pair[1]);
                    probe.set("descractive","on");
                    probe.set("descr",tag);
                    probe.set("table","rngExtrema");
                    probe.genResult(seq.tag());
                }
            }
            seg.set("probesel","all");
        }
"""


# COMSOL 6.3 GeomInfo.getUpDown() gives the two adjacent domains per
# boundary (0 = void). At a boundary integration point dom is the face ID.
# Move the whole velocity-gradient expression into its one fluid domain.
_FLUID_SIDE = r"""
    static String fluidProbe(int[][] sides,Set<Integer> fluid,int[] faces,String expr) {
        if(faces.length==0) return null;
        StringJoiner onUp=new StringJoiner("||");
        int count=0;
        for(int face:faces) {
            int up=sides[0][face-1], down=sides[1][face-1];
            boolean a=up>0 && fluid.contains(up), b=down>0 && fluid.contains(down);
            if(a==b) return null; // never report extrema over only a subset of the faces
            if(a) { onUp.add("dom=="+face); count++; }
        }
        if(count==0) return "down("+expr+")";
        if(count==faces.length) return "up("+expr+")";
        return "if("+onUp+",up("+expr+"),down("+expr+"))";
    }
"""

_PROBE_EXPR = r"""                    String value=pair[1];
                    if(!domain && ("Strain".equals(pair[0]) || "Production".equals(pair[0])
                            || "Correction".equals(pair[0]))) {
                        value=fluidProbe(comp.geom("geom1").getUpDown(),ids(comp.selection("rngFluid").entities()),
                            comp.selection(region).entities(),value);
                        if(value==null) {
                            System.err.println("RNG probe UNKNOWN "+tag+" ambiguous fluid side");
                            continue;
                        }
                        System.err.println("RNG probe "+tag+" "+value);
                    }
"""


def augment(source, params):
    if "subiterations" in params and params.get("stationary") != "extend":
        raise ValueError("observed limit requires an RNG extension")
    if "stationary" not in params:
        return source
    if params["stationary"] == "extend":
        n = params.get("subiterations")
        if type(n) is not int or not 0 < 2*n <= 2**31-1:
            raise ValueError("need a positive observed Newton limit that can be doubled in Java")
        block = _EXTEND.replace("/*OBSERVED*/", str(n))
    elif params["stationary"] in ("coupled", "backtracking"):
        block = _BACKTRACK if params["stationary"] == "backtracking" else _BLOCK
    else:
        raise ValueError("unknown RNG stationary strategy")
    if "newton_cap" in params:
        cap=params["newton_cap"]
        if params["stationary"]!="backtracking" or type(cap) is not int or not 1<cap<=2147483647:
            raise ValueError("invalid backtracking cap")
        block=block.replace('block.set("subtermconst",mode);',
            'block.set("subtermconst",mode);\n'
            '            require("tol".equals(mode) && limit<'+str(cap)+',"unexpected termination or cap");\n'
            '            block.set("maxsubiter",'+str(cap)+'); limit='+str(cap)+';')
        block=block.replace('String method=block.getString("subbackmethod");',
            'require("tol".equals(mode) && block.getInt("maxsubiter")=='+str(cap)+',"cap changed");\n'
            '            String method=block.getString("subbackmethod");')
    if "flow_seed" in params or "log_transport" in params or "flow_search" in params:
        anchor="        if(configure) stationary(m,false);"
        change=""
        if "flow_search" in params:
            bound=params["flow_search"]
            if type(bound) not in (int,float) or not 0<bound<=1:
                raise ValueError("invalid measured flow ceiling")
            change=_FLOW_SEARCH.replace("/*MAX*/",str(float(bound)))
        diagnostics=_DIAGNOSTICS
        if params.get("probe_side")=="fluid":
            # Keep previously reviewed, signed recipes byte-identical.
            block=_FLUID_SIDE+block
            create='                    comp.probe().create('
            diagnostics=diagnostics.replace(create,_PROBE_EXPR+create).replace(
                'probe.set("expr",pair[1]);','probe.set("expr",value);')
        block=block.replace(anchor,change+diagnostics+anchor)
    if "first_flow" in params:
        d=params["first_flow"]
        if (params["stationary"]!="backtracking" or type(d) not in (int,float)
                or not 0<d<=1 or d/2==0):
            raise ValueError("invalid observed flow damping")
        hook=_FLOW.replace("/*TRIAL*/",str(d/2)).replace("/*ORIGINAL*/",str(d))
        anchor="        if(configure) stationary(m,false);"
        block=block.replace(anchor,hook+anchor)
    build = "    static void build(Model m) {"
    results = "    static void results(Model m) {"
    reports = "    static Map<String,Double> readReports(Model m,boolean evaluate) {"
    if any(source.count(anchor) != 1 for anchor in (build, results, reports)):
        raise ValueError("RNG stationary recipe anchors missing or ambiguous")
    # The solve worker calls the hook before HELD. InspectRng creates the
    # empty sequence then results directly. Neither reader may reconfigure it.
    return source.replace(build, block + build +
        "\n        NativeComsol.configureStationary=model->stationary(model,true);").replace(
        results, results + "\n        if(m.sol(NativeComsol.solver(m)).isEmpty()) stationary(m,true);").replace(
        reports, reports + "\n        stationary(m,false);")
