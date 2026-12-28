"""Opt-in log-variable block for the native RNG stationary sequence.

COMSOL 6.3 Programming Reference, Advanced (Table 6-25), SegregatedStep (Table 6-66) and
Variables (Table 6-81). Q and Z are dimensionless log ratios, so a unit
step is one natural-log unit. Leave damping values to the nonlinear solver.
"""

_BLOCK = r"""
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
            block.set("subdtech","hnlin");
        } else {
            require(steps.size()==1 && "hnlin".equals(block.getString("subdtech")),
                    "RNG joint nonlinear step changed");
        }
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


def augment(source, params):
    if "stationary" not in params:
        return source
    if params["stationary"] != "coupled":
        raise ValueError("unknown RNG stationary strategy")
    build = "    static void build(Model m) {"
    results = "    static void results(Model m) {"
    reports = "    static Map<String,Double> readReports(Model m,boolean evaluate) {"
    if any(source.count(anchor) != 1 for anchor in (build, results, reports)):
        raise ValueError("RNG stationary recipe anchors missing or ambiguous")
    # The solve worker calls the hook before HELD. InspectRng creates the
    # empty sequence then results directly. Neither reader may reconfigure it.
    return source.replace(build, _BLOCK + build +
        "\n        NativeComsol.configureStationary=model->stationary(model,true);").replace(
        results, results + "\n        if(m.sol(NativeComsol.solver(m)).isEmpty()) stationary(m,true);").replace(
        reports, reports + "\n        stationary(m,false);")
