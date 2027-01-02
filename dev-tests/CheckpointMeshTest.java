import java.lang.reflect.*;
import com.comsol.model.Model;

/** API proxies only. No COMSOL initialization or model files. Run with -ea. */
public final class CheckpointMeshTest implements InvocationHandler {
    String raw="", selected="", geometry="g", second="", last="";
    int calls,expanded;
    boolean wrongCount;
    int[][] nodes={{2},{4},{3},{0},{-1},{1}};
    double[][] xyz={{0,1,0,0,.5},{0,0,1,0,0},{0,0,0,1,0}};

    private Object fake(Class<?> type) {
        return Proxy.newProxyInstance(type.getClassLoader(),new Class<?>[]{type},this);
    }
    private String[] tags(String owner) {
        if (owner.contains("Geom")) return new String[]{"g"};
        if (owner.contains("Mesh")) return second.isEmpty()?new String[]{"seq"}:new String[]{"seq",second};
        return new String[]{NativeRecipe.STUDY};
    }
    public Object invoke(Object proxy,Method method,Object[] args) {
        String owner=proxy.getClass().getInterfaces()[0].getSimpleName();
        switch (method.getName()) {
        case "tags": return tags(owner);
        case "getSolverSequences": return new String[]{"s"};
        case "study": if (method.getReturnType()==String.class) return NativeRecipe.STUDY; break;
        case "isAttached": case "isRealU": return true;
        case "isEmpty": return false;
        case "getSize": return new int[]{20,1};
        case "getMesh": return raw;
        case "mesh":
            if (args!=null) {
                ++calls;
                last=(String)args[0];
                if (last.isBlank()) throw new AssertionError("blank lookup");
            }
            break;
        case "tag": return owner.contains("Solver")?"s":last;
        case "geom": if (method.getReturnType()==String.class) return geometry; break;
        case "geoms": return new String[]{"g"};
        case "meshCases": return new String[]{"main","study/level"};
        case "xmeshInfo": if (args!=null) ++expanded; break;
        case "nDofs": return 20;
        case "gCoords": return xyz;
        case "getVertex": return new double[][]{{0,1,0,0},{0,0,1,0},{0,0,0,1}};
        case "nodes": if (args==null) return nodes; break;
        case "meshTypes": case "getTypes": return new String[]{"tet","tri"};
        case "getNumElem": return wrongCount?2:1;
        case "getElemEntity": return new int[]{7};
        case "getElem": return new int[][]{{0},{1},{2},{3}};
        }
        return fake(method.getReturnType());
    }
    void verify(boolean valid) {
        try {
            Model m=(Model)fake(Model.class);
            selected=NativeComsol.solvedMesh(m,"c","g").tag();
            if (!valid || !"seq".equals(selected)) throw new AssertionError("wrong binding");
        } catch (IllegalStateException e) {
            if (valid) throw e;
        }
    }
    public static void main(String[] args) {
        var p=new CheckpointMeshTest();
        p.raw="foreign"; p.verify(false);
        if (p.calls!=0) throw new AssertionError("unlisted mesh was opened");
        p.raw="seq"; p.verify(true);
        p.geometry="other"; p.verify(false);
        p.raw=""; p.verify(false);
        p.geometry="g"; p.verify(true);
        p.second="seq2"; p.verify(false);
        p.second="";
        var original=System.err;
        var log=new java.io.ByteArrayOutputStream();
        try {
            System.setErr(new java.io.PrintStream(log));
            p.wrongCount=true; p.verify(false);
            p.wrongCount=false; p.nodes[0][0]=1; p.verify(false);
            p.nodes[0][0]=2; p.xyz[1][2]=1.01; p.verify(false);
        } finally { System.setErr(original); }
        for (String reason:new String[]{"element_count","unmatched_connectivity","missing_corner_hits",
                "diagnostic mesh case=study/level","counts={7=1}","extendedLocalNodes=6"})
            if (!log.toString().contains(reason)) throw new AssertionError(reason+" "+log);
        if (p.expanded!=6) throw new AssertionError("diagnostic attribution to secondary cases");
        p.xyz[1][2]=Double.NaN; p.verify(false);
        System.out.println("PASS direct, blank, wrong identity, ambiguous and altered volume meshes");
    }
}
