import com.comsol.model.*;
import com.comsol.model.util.ModelUtil;
import java.util.*;
import java.nio.file.*;

/** Rendered as NativeRecipe.java. Only numeric case data enter the template. */
final class NativeRecipe {
    static final String STUDY="std1";
    static final String[] equations={"spf","rngk","rnge","heatf","heats"};
    static final String[] groups={"rngFluid","rngSolid","rngInlet","rngOutlet","section",
        "rngWall","joint","top","heater","baseBottom"/*POST_GROUPS*/};
    static final String[][] parameters={
        /*PARAMETERS*/
    };
    static final String[][] variables={
        /*VARIABLES*/
    };
    static final String[][] reports={
        /*REPORTS*/
    };
    static void require(boolean ok,String message) {
        if (!ok) throw new IllegalStateException(message);
    }
    static double val(Model m,String key) { return m.param().evaluate(key); }
    static void block(Model m,String tag,double x,double y,double z,double l,double w,double h) {
        var g=m.component("comp1").geom("geom1");
        g.create(tag,"Block");
        var b=g.feature(tag);
        b.set("pos",new double[]{x,y,z});
        b.set("size",new double[]{l,w,h});
        b.set("selresult","on");
    }
    static Set<Integer> ids(int[] a) {
        Set<Integer> result=new TreeSet<>();
        for(int n:a) result.add(n);
        return result;
    }
    static Set<Integer> plane(Model m,String tag,int axis,double pos) {
        var c=m.component("comp1");
        c.selection().create(tag,"Box");
        var box=c.selection(tag);
        box.set("entitydim",2);
        box.set("condition","inside");
        String coord="xyz".substring(axis,axis+1);
        box.set(coord+"min",pos-val(m,"pickTol"));
        box.set(coord+"max",pos+val(m,"pickTol"));
        return ids(box.entities());
    }
    static void select(Model m,String tag,int dim,Set<Integer> items) {
        require(!items.isEmpty(),"empty selection "+tag);
        var c=m.component("comp1");
        c.selection().create(tag,"Explicit");
        c.selection(tag).geom("geom1",dim);
        c.selection(tag).set(items.stream().mapToInt(Integer::intValue).toArray());
    }
    static void geometry(Model m) {
        m.component().create("comp1",true);
        var c=m.component("comp1");
        c.geom().create("geom1",3);
        var g=c.geom("geom1");
        double l=val(m,"bodyL"),a=val(m,"hotStart"),b=val(m,"hotEnd"),w=val(m,"spanW"),
            h=val(m,"ductH"),s=val(m,"sideT"),d=val(m,"baseT"),r=val(m,"postR"),t=val(m,"tailL");
        block(m,"bs1",0,-s,-d,a,w+2*s,d);
        block(m,"bs2",a,-s,-d,b-a,w+2*s,d);
        block(m,"bs3",b,-s,-d,l-b,w+2*s,d);
        block(m,"left",0,-s,0,l,s,h);
        block(m,"right",0,w,0,l,s,h);
        block(m,"bulk",0,0,0,l,w,h);
        block(m,"tail",l,0,0,t,w,h);
        if (r>0) {
            g.create("pin","Cylinder");
            // BEGIN POST
            g.feature("pin").set("selresult","on");
            // END POST
            g.feature("pin").set("pos",new double[]{val(m,"postX"),w/2,0});
            g.feature("pin").set("r",r);
            g.feature("pin").set("h",h);
            g.create("passage","Difference");
            var diff=g.feature("passage");
            diff.selection("input").set("bulk");
            diff.selection("input2").set("pin");
            diff.set("keepsubtract",true);
            diff.set("selresult","on");
        }
        g.run();
        Set<Integer> fluid=ids(c.selection(r>0?"geom1_passage_dom":"geom1_bulk_dom").entities());
        Set<Integer> tail=ids(c.selection("geom1_tail_dom").entities());
        require(fluid.size()==1 && tail.size()==1 && Collections.disjoint(fluid,tail),"passage split");
        fluid.addAll(tail);
        Set<Integer> solid=new TreeSet<>(), faces=new TreeSet<>(), joint=new TreeSet<>(), section=new TreeSet<>();
        for(int i=1;i<=g.getNDomains();i++) if(!fluid.contains(i)) solid.add(i);
        require(solid.size()==(r>0?6:5),"unexpected solid domains");
        select(m,"rngFluid",3,fluid);
        select(m,"rngSolid",3,solid);
        for(int i=1;i<=g.getNBoundaries();i++) {
            Set<Integer> adj=ids(g.getAdj(2,3,i));
            if(Collections.disjoint(adj,fluid)) continue;
            if(adj.containsAll(fluid)) { section.add(i); continue; }
            faces.add(i);
            if(!Collections.disjoint(adj,solid)) joint.add(i);
        }
        require(section.size()==1 && joint.size()>0,"missing interface or pressure section");
        select(m,"section",2,section);
        select(m,"joint",2,joint);
        Set<Integer> in=plane(m,"inbox",0,0),out=plane(m,"outbox",0,l+t),top=plane(m,"topbox",2,h);
        in.retainAll(faces); out.retainAll(faces); top.retainAll(faces);
        require(in.size()==1 && out.size()==1,"inlet/outlet topology");
        select(m,"rngInlet",2,in); select(m,"rngOutlet",2,out); select(m,"top",2,top);
        faces.removeAll(in); faces.removeAll(out); faces.removeAll(top);
        require(faces.containsAll(joint),"unexpected fluid-solid boundary");
        select(m,"rngWall",2,faces);
        // BEGIN POST
        postFaces(m,true);
        // END POST
        Set<Integer> bottom=plane(m,"bottomBox",2,-d);
        select(m,"baseBottom",2,bottom);
        var heated=c.selection("geom1_bs2_dom").entities();
        require(heated.length==1,"strip missing");
        bottom.retainAll(ids(g.getAdj(3,2,heated[0])));
        require(bottom.size()==1,"heater topology");
        select(m,"heater",2,bottom);
    }

    // BEGIN POST
    static void postFaces(Model m,boolean build) {
        var c=m.component("comp1");
        var g=c.geom("geom1");
        Set<Integer> pin=ids(c.selection("geom1_pin_dom").entities());
        pin.retainAll(ids(c.selection("rngSolid").entities()));
        require(pin.size()==1,"missing solid post");
        Set<Integer> fluid=ids(c.selection("rngFluid").entities());
        Set<Integer> post=new TreeSet<>();
        // Keep each fluid-facing cylinder patch. Exclude the cap and the root.
        for(int face:g.getAdj(3,2,pin.iterator().next()))
            if(!Collections.disjoint(ids(g.getAdj(2,3,face)),fluid)) post.add(face);
        Set<Integer> flat=ids(c.selection("rngWall").entities());
        require(!post.isEmpty() && flat.containsAll(post) &&
                ids(c.selection("joint").entities()).containsAll(post),"post outside wetted wall");
        flat.removeAll(post);
        require(!flat.isEmpty(),"missing non-post walls");
        if(build) {
            select(m,"rngPost",2,post);
            select(m,"rngFlat",2,flat);
        }
        require(post.equals(ids(c.selection("rngPost").entities())) &&
                flat.equals(ids(c.selection("rngFlat").entities())),"changed wall partition");
    }

    // END POST
    // Reuse the same wiring for construction and read-only verification.
    static void property(com.comsol.model.physics.PhysicsFeature node,String key,String value,boolean build) {
        require(node.hasProperty(key),node.getType()+" missing "+key);
        String type=node.getValueType(key);
        if(build) {
            if(type.endsWith("Matrix")) {
                var matrix=node.getStringMatrix(key);
                int count=0;
                for(String[] row:matrix) count+=row.length;
                require(count==1 || (key.equals("c") && count==9),"unexpected matrix shape "+key);
                int index=0;
                for(String[] row:matrix) for(int j=0;j<row.length;j++)
                    row[j]=index++%4==0?value:"0";
                node.set(key,matrix);
            } else if(type.endsWith("Array")) {
                var array=node.getStringArray(key);
                require(array.length==1 || (key.equals("c") && array.length==9),"unexpected vector "+key);
                for(int i=0;i<array.length;i++) array[i]=i%4==0?value:"0";
                node.set(key,array);
            } else node.set(key,value);
        }
        List<String> values=new ArrayList<>();
        if(type.endsWith("Matrix")) {
            for(String[] row:node.getStringMatrix(key)) Collections.addAll(values,row);
        } else if(type.endsWith("Array")) Collections.addAll(values,node.getStringArray(key));
        else values.add(node.getString(key));
        boolean tensor=key.equals("c") && values.size()==9;
        require(values.size()==1 || tensor,key+" unsupported shape "+type+" "+values);
        for(int i=0;i<values.size();i++) {
            String actual=values.get(i);
            boolean ok=tensor && i%4!=0 ? ("0".equals(actual)||"0.0".equals(actual)) : value.equals(actual);
            require(ok,node.getType()+" "+key+" "+type+" "+values);
        }
    }
    static void boundary(Model m,boolean build,String physics,String tag,String kind,String named,
                         String key,String value) {
        var c=m.component("comp1");
        var p=c.physics(physics);
        if(build) p.create(tag,kind,2);
        var b=p.feature(tag);
        if(build) b.selection().named(named);
        require(b.isActive() && kind.equals(b.getType()) &&
            ids(b.selection().entities()).equals(ids(c.selection(named).entities())),tag+" boundary mismatch");
        if(key!=null) property(b,key,value,build);
    }
    static void physics(Model m,boolean build) {
        var c=m.component("comp1");
        if(build) c.variable().create("rngVars");
        var v=c.variable("rngVars");
        for(String[] pair:variables) {
            if(build) v.set(pair[0],pair[1]);
            require(pair[1].equals(v.get(pair[0])),"variable changed "+pair[0]);
        }
        for(String tag:equations) {
            String type=tag.equals("spf")?"LaminarFlow":"CoefficientFormPDE";
            if(build) c.physics().create(tag,type,"geom1");
            var p=c.physics(tag);
            String selection=tag.equals("heats")?"rngSolid":"rngFluid";
            if(build) p.selection().named(selection);
            require(p.isActive() && p.getType().equals(type) &&
                ids(p.selection().entities()).equals(ids(c.selection(selection).entities())),tag+" domain mismatch");
        }
        var spf=c.physics("spf");
        var physical=spf.prop("PhysicalModelProperty");
        if(build) physical.set("Compressibility","Incompressible");
        require("Incompressible".equals(physical.getString("Compressibility")),"flow compressibility");
        var fp=spf.feature("fp1");
        require(fp.isActive(),"inactive fluid properties");
        property(fp,"rho_mat","userdef",build);
        property(fp,"rho","rngRho",build);
        property(fp,"mu_mat","userdef",build);
        property(fp,"mu","rngMuEff",build);
        boundary(m,build,"spf","sin","Inlet","rngInlet","U0in","rngSpeed");
        boundary(m,build,"spf","sout","Outlet","rngOutlet","p0","rngPout");
        boundary(m,build,"spf","mirror","Symmetry","top",null,null);
        // Impermeability plus a tangential traction. No second no-slip constraint.
        boundary(m,build,"spf","impermeable","Symmetry","rngWall",null,null);
        String traction="-rngDrag*(rngUx*test(u)+rngUy*test(v)+rngUz*test(w))";
        if(build) c.common().create("drag","WeakContribution");
        var drag=c.common("drag");
        if(build) {
            drag.selection().geom("geom1",2);
            drag.selection().named("rngWall");
            drag.set("weakExpression",traction);
        }
        require(drag.isActive() && "WeakContribution".equals(drag.getType()) &&
            traction.equals(drag.getString("weakExpression")) &&
            ids(drag.selection().entities()).equals(ids(c.selection("rngWall").entities())),"missing wall traction");
        for(String[] spec:new String[][]{
            /*TRANSPORT*/
        }) {
            var p=c.physics(spec[0]);
            var field=p.field("dimensionless");
            if(build) { field.field(spec[1]); field.component(new String[]{spec[1]}); }
            require(field.field().equals(spec[1]) && Arrays.equals(field.component(),new String[]{spec[1]}),
                    "wrong dependent variable "+spec[0]);
            var eq=p.feature("cfeq1");
            require(eq.isActive(),"inactive equation "+spec[0]);
            property(eq,"da","0",build);
            property(eq,"c",spec[2],build);
            property(eq,"f",spec[3],build);
        }
        boundary(m,build,"rngk","kin","DirichletBoundary","rngInlet","r","log(rngKin/rngK0)");
        boundary(m,build,"rnge","ein","DirichletBoundary","rngInlet","r","log(rngEin/rngE0)");
        // k has natural zero diffusive flux, epsilon comes from the local matching k.
        boundary(m,build,"rnge","ew","DirichletBoundary","rngWall","r","log(rngEw/rngE0)");
        boundary(m,build,"heatf","tin","DirichletBoundary","rngInlet","r","0");
        boundary(m,build,"heatf","fromSolid","FluxBoundary","joint","g","rngHeat/1[W/m]");
        boundary(m,build,"heats","toFluid","FluxBoundary","joint","g","-rngHeat/1[W/m]");
        boundary(m,build,"heats","strip","FluxBoundary","heater","g","rngLoad/1[W/m]");
        if(build) {
            m.study().create(STUDY);
            m.study(STUDY).create("stat","Stationary");
        }
        var step=m.study(STUDY).feature("stat");
        require(step.isActive() && step.getType().equals("Stationary"),"inactive stationary study");
        for(String tag:equations) {
            String uri="/physics/"+tag;
            if(build) step.setSolveFor(uri,true);
            require(step.solveFor(uri),"inactive physics "+uri);
        }
    }
    static void build(Model m) {
        for(String[] pair:parameters) m.param().set(pair[0],pair[1]);
        geometry(m);
        physics(m,true);
        var c=m.component("comp1");
        c.mesh().create("mesh1");
        var mesh=c.mesh("mesh1");
        mesh.create("tet","FreeTet");
        mesh.feature("size").set("custom","on");
        mesh.feature("size").set("hmax","rngHmax");
        mesh.feature("size").set("hmin","rngHmin");
        mesh.run();
    }
    static void verifyTree(Model m) {
        for(String[] pair:parameters) require(pair[1].equals(m.param().get(pair[0])),"parameter "+pair[0]);
        var c=m.component("comp1");
        for(String tag:groups) require(c.selection(tag).entities().length>0,"empty "+tag);
        // BEGIN POST
        postFaces(m,false);
        // END POST
        physics(m,false);
        var mesh=c.mesh("mesh1");
        require(mesh.getNumElem()>0 && mesh.feature("tet").isActive() &&
            "on".equals(mesh.feature("size").getString("custom")),"mesh size or elements missing");
        require("rngHmax".equals(mesh.feature("size").getString("hmax")) &&
            "rngHmin".equals(mesh.feature("size").getString("hmin")),"mesh bounds changed");
    }
    static void results(Model m) {
        var results=m.result();
        results.dataset().create("rngData","Solution");
        results.dataset("rngData").set("solution",NativeComsol.solver(m));
        for(String[] spec:reports) {
            var n=results.numerical().create(spec[0],spec[1]);
            n.set("data","rngData");
            n.selection().named(spec[2]);
            n.set("expr",new String[]{spec[3]});
            n.set("unit",new String[]{spec[4]});
        }
    }
    static Map<String,Double> readReports(Model m,boolean evaluate) {
        Map<String,Double> values=new TreeMap<>();
        require(NativeComsol.solver(m).equals(m.result().dataset("rngData").getString("solution")),"dataset");
        for(String[] spec:reports) {
            var n=m.result().numerical(spec[0]);
            require(n.getType().equals(spec[1]) && "rngData".equals(n.getString("data")) &&
                ids(n.selection().entities()).equals(ids(m.component("comp1").selection(spec[2]).entities())) &&
                Arrays.equals(n.getStringArray("expr"),new String[]{spec[3]}) &&
                Arrays.equals(n.getStringArray("unit"),new String[]{spec[4]}),"changed report "+spec[0]);
            if(!evaluate) continue;
            double[][] a=n.getReal();
            require(a.length==1 && a[0].length==1 && Double.isFinite(a[0][0]),"invalid "+spec[0]);
            values.put(spec[0],a[0][0]);
        }
        return values;
    }
    static void derived(Map<String,Double> values,String name,double value) {
        // Undefined quantities stay missing. Retain all independently measured fields.
        if(Double.isFinite(value)) values.put(name,value);
    }
    static Map<String,Double> reduce(Map<String,Double> values) {
        /*REDUCTIONS*/
        return values;
    }
    static Map<String,Double> extract(Model m) {
        return reduce(readReports(m,true));
    }
    static Path checkEdit(Model m,Path out) throws Exception {
        var mesh=m.component("comp1").mesh("mesh1");
        mesh.feature("tet").label("Reviewed mesh copy");
        Path edited=out.resolve("edit-check.mph");
        require(!Files.exists(edited),"edit path occupied");
        m.save(edited.toString());
        String tag=ModelUtil.uniquetag("rngEdit");
        Model copy=ModelUtil.loadCopy(tag,edited.toString());
        try {
            verifyTree(copy);
            require(copy.component("comp1").mesh("mesh1").feature("tet").label().equals("Reviewed mesh copy"),
                "edit not persisted");
        } finally { ModelUtil.remove(tag); }
        return edited;
    }
}
