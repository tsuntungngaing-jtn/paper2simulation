import com.comsol.model.Model;
import com.comsol.model.util.ModelUtil;
import java.io.*;
import java.nio.file.*;
import java.util.TreeMap;
import java.security.MessageDigest;
import java.security.DigestOutputStream;
import java.util.Base64;

/** Only load the saved copy and extract the reviewed quantities. No study run. */
public final class IndependentRead {
    /** Separate evidence for a failed save comparison, never independent.tsv. */
    public static final class Checkpoint {
        private static String digest(double[][] coordinates, int[][] cells, int[] entities) throws Exception {
            var md=MessageDigest.getInstance("SHA-256");
            try (var stream=new DataOutputStream(new BufferedOutputStream(
                    new DigestOutputStream(OutputStream.nullOutputStream(),md)))) {
                for (double[] a:coordinates) {
                    stream.writeInt(a.length);
                    for (double v:a) {
                        if (!Double.isFinite(v)) throw new IOException("nonfinite field or coordinate");
                        stream.writeDouble(v);
                    }
                }
                for (int[] a:cells) {
                    stream.writeInt(a.length);
                    for (int v:a) stream.writeInt(v);
                }
                stream.writeInt(entities.length);
                for (int v:entities) stream.writeInt(v);
            }
            return Base64.getEncoder().encodeToString(md.digest());
        }

        private static void inspect(String name, boolean beforeResults) throws Exception {
            String tag=ModelUtil.uniquetag("checkpoint");
            Model m=ModelUtil.loadCopy(tag,Path.of(name).toRealPath().toString());
            try {
                String[] components=m.component().tags();
                System.err.println("checkpoint="+beforeResults+" components="+java.util.Arrays.toString(components));
                if (components.length!=1) throw new IOException("ambiguous component");
                String c=components[0];
                String[] geometry=m.component(c).geom().tags();
                System.err.println("component="+c+" geometries="+java.util.Arrays.toString(geometry));
                if (geometry.length!=1) throw new IOException("ambiguous geometry");
                String g=geometry[0], seq=NativeComsol.solver(m);
                var mesh=NativeComsol.solvedMesh(m,c,g);
                var sol=m.sol(seq);
                var u=sol.getU(1);
                if (u.length==0 || sol.getSize()[0]!=u.length) throw new IOException("solution length");
                var facts=new TreeMap<String,String>();
                facts.put("solver",seq);
                facts.put("component",c);
                facts.put("geometry",g);
                facts.put("mesh",mesh.tag());
                facts.put("solver_mesh","["+sol.getMesh(g)+"]");
                facts.put("dofs",Integer.toString(u.length));
                facts.put("vector",digest(new double[][]{u},new int[0][],new int[0]));
                facts.put("coordinates",digest(mesh.getVertex(),new int[0][],new int[0]));
                String measure=mesh.stat().getQualityMeasure();
                facts.put("quality",measure);
                for (String type:mesh.getTypes()) {
                    int n=mesh.getNumElem(type);
                    if (n==0) continue;
                    int[] entities=mesh.getElemEntity(type);
                    if (entities.length!=n) throw new IOException("entity count mismatch");
                    var counts=new TreeMap<Integer,Integer>();
                    for (int id:entities) counts.merge(id,1,Integer::sum);
                    facts.put("entities_"+type,counts.toString());
                    facts.put("connectivity_"+type,digest(new double[0][],mesh.getElem(type),entities));
                }
                // Evaluate the original result definitions first. Do not normalize their selection.
                if (beforeResults) NativeRecipe.results(m);
                var original=NativeComsol.read(m);
                var volume=NativeComsol.volumeMesh(mesh,measure);
                if (!java.util.Arrays.equals(u,sol.getU(1))) throw new IOException("solution changed");
                StringBuilder rows=new StringBuilder();
                facts.forEach((k,v)->rows.append("fact.").append(k).append('\t').append(v).append('\n'));
                original.forEach((k,v)->rows.append("recipe.").append(k).append('\t').append(v).append('\n'));
                volume.forEach((k,v)->rows.append("volume.").append(k).append('\t').append(v).append('\n'));
                Files.writeString(Path.of(beforeResults?"checkpoint.tsv":"saved.tsv"),
                                  rows,StandardOpenOption.CREATE_NEW);
            } finally {
                ModelUtil.remove(tag);
            }
        }

        public static void main(String[] args) {
            try {
                if (args.length!=2 || !"READ".equals(new BufferedReader(
                        new InputStreamReader(System.in)).readLine())) throw new IOException("held");
                ModelUtil.initStandalone(false);
                inspect(args[0],true);
                inspect(args[1],false);
            } catch (Throwable e) {
                e.printStackTrace();
                System.exit(1);
            }
            System.exit(0);
        }
    }

    public static void main(String[] args) {
        try {
            if (args.length != 0 || !"READ".equals(new BufferedReader(
                    new InputStreamReader(System.in)).readLine())) throw new IOException("held");
            ModelUtil.initStandalone(false);
            String tag = ModelUtil.uniquetag("verify");
            Model m = ModelUtil.loadCopy(tag, Path.of("model.mph").toRealPath().toString());
            if (m.sol(NativeComsol.solver(m)).isEmpty()) throw new IOException("empty solution");
            NativeRecipe.verifyTree(m);
            StringBuilder text = new StringBuilder().append(ProcessHandle.current().pid()).append('\n');
            for (var entry : new TreeMap<String,Double>(NativeRecipe.extract(m)).entrySet()) {
                if (!Double.isFinite(entry.getValue())) throw new IOException("non-finite");
                text.append(entry.getKey()).append('\t').append(entry.getValue()).append('\n');
            }
            ModelUtil.remove(tag);
            Files.writeString(Path.of("independent.tsv"),text,StandardOpenOption.CREATE_NEW);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
