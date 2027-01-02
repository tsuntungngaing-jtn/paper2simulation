import com.comsol.model.Model;
import com.comsol.model.util.ModelUtil;
import java.io.*;
import java.nio.file.*;
import java.util.*;

/** A separate reader for a saved stationary solution. No recipe or study execution. */
public final class SavedCfl {
    public static void main(String[] args) {
        try {
            if (args.length != 3 || !"READ".equals(new BufferedReader(
                    new InputStreamReader(System.in)).readLine())) throw new IOException("held");
            ModelUtil.initStandalone(false);
            String tag=ModelUtil.uniquetag("readCfl");
            Model m=ModelUtil.loadCopy(tag,Path.of(args[0]).toRealPath().toString());
            if (Arrays.asList(m.param().varnames()).contains("CFLCMP"))
                throw new IOException("shadowed CFLCMP");
            List<String> datasets=new ArrayList<>();
            String seq=null;
            for (String name:m.result().dataset().tags()) {
                var ds=m.result().dataset(name);
                if (!"Solution".equals(ds.getType())) continue;
                String bound=ds.getString("solution");
                if (seq!=null && !seq.equals(bound)) throw new IOException("ambiguous solution");
                seq=bound;
                datasets.add(name);
            }
            if (seq==null || m.sol(seq).isEmpty() || m.sol(seq).getSize()[1]!=1)
                throw new IOException("expected one saved stationary state");
            var s=m.sol(seq).feature(args[1]);
            var group=s.feature(args[2]);
            List<String> lines=new ArrayList<>();
            lines.add(ProcessHandle.current().pid()+"\t"+seq+"\t"+args[1]+"\t"+args[2]);
            lines.add(s.getString("control")+"\t"+s.getDouble("stol")+"\t"+
                      group.getString("segterm")+"\t"+group.getDouble("ntolfact")+"\t"+
                      group.getDouble("submincfl"));
            String log="";
            try { log=s.getString("message"); } catch (RuntimeException unavailable) { }
            Files.writeString(Path.of("message.txt"),log==null?"":log,StandardOpenOption.CREATE_NEW);
            for (String name:datasets) {
                String id=m.result().numerical().uniquetag("readCfl");
                m.result().numerical().create(id,"EvalGlobal");
                var eval=m.result().numerical(id);
                eval.set("data",name);
                eval.set("expr",new String[]{"CFLCMP"});
                double[][] data=eval.getReal();
                if (data.length!=1 || data[0].length!=1 || !Double.isFinite(data[0][0]))
                    throw new IOException("non-scalar CFLCMP");
                lines.add(name+"\t"+seq+"\tCFLCMP\t"+data[0][0]);
            }
            ModelUtil.remove(tag);
            Files.write(Path.of("cfl.tsv"),lines,StandardOpenOption.CREATE_NEW);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
        System.exit(0);
    }
}
