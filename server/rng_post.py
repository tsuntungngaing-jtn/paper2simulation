"""Optional circular-post observations. Angles start at the upstream pole.

The two sides follow increasing angle towards the wake. The stress convention
is fluid on solid, as in postViscousX. No pressure term enters that projection.
"""
import math

from .scientific_readback import number


def _plan(p):
    probe=p["postProbe"]
    keys=("angles_rad","heights_m","offsets_m","wake_m")
    if (not isinstance(probe,dict) or set(probe)-{"errors"}!=set(keys)
            or p["postR"]<=0):
        raise ValueError("postProbe needs a circular post and all four sample axes")
    for key in keys:
        axis=probe[key]
        if not isinstance(axis,list) or not axis or any(number(v,True)<=a for a,v in zip([0]+axis,axis)):
            raise ValueError("postProbe needs increasing positive "+key)
    if (probe["angles_rad"][-1]>=math.pi or probe["heights_m"][-1]>=p["ductH"]
            or p["postX"]+p["postR"]+probe["wake_m"][-1]>=p["bodyL"]+p["tailL"]):
        raise ValueError("postProbe sample outside open arc or fluid")
    radius=p["postR"]+probe["offsets_m"][-1]
    for a in probe["angles_rad"]:
        if (radius*math.sin(a)>=p["spanW"]/2
                or not 0<p["postX"]-radius*math.cos(a)<p["bodyL"]+p["tailL"]):
            raise ValueError("postProbe offset outside fluid")
    if "errors" in probe:
        e=probe["errors"]
        if (not isinstance(e,dict) or set(e)!={"shear_pa","velocity_m_s","basis"}
                or not isinstance(e["basis"],str) or not e["basis"].strip()
                or number(e["shear_pa"])<0 or number(e["velocity_m_s"])<0):
            raise ValueError("postProbe needs sourced absolute shear and velocity uncertainties")
    return probe


def _traction(axis):
    terms=[]
    for normal in "xyz":
        a,b="uvw"["xyz".index(axis)],"uvw"["xyz".index(normal)]
        strain="2*rngMuEff*"+a+normal if axis==normal else f"rngMuEff*({a}{normal}+{b}{axis})"
        terms.append(f"n{normal}*(up({strain})-down({strain}))")
    return "+".join(terms)


# COMSOL 6.3 Interp: Solution datasets take dimension from selection, not edim.
# Values are ordered [expression][solution][point]. Recreate the same probes
# in each reader, without editing the stored solution or integrated reports.
_JAVA="""
    static void postSample(Model m,Map<String,Double> out,String group,
                           Map<String,double[]> points,String[] names,String[] expr) {
        var n=m.result().numerical().create("rngSample","Interp");
        try {
            n.set("data","rngData");
            n.selection().named(group);
            n.set("expr",expr);
            n.set("ext",0.0);
            n.set("coorderr","off");
            double[][] xyz=new double[3][points.size()];
            int i=0;
            for (double[] point:points.values()) {
                for (int d=0;d<3;d++) xyz[d][i]=point[d];
                i++;
            }
            n.setInterpolationCoordinates(xyz);
            require(ids(n.selection().entities()).equals(ids(m.component("comp1").selection(group).entities()))
                    && Arrays.equals(n.getStringArray("expr"),expr),"post sample wiring");
            if (out==null) return;
            double[][][] data=n.getData();
            require(data.length==names.length,"post field count");
            for (int j=0;j<data.length;j++) {
                require(data[j].length==1 && data[j][0].length==points.size(),"post sample shape");
                i=0;
                for (String key:points.keySet())
                    derived(out,key+"_"+names[j],data[j][0][i++]);
            }
        } finally { m.result().numerical().remove("rngSample"); }
    }
    static void postCuts(Model m,Map<String,Double> out) {
        double[] angle={@angles_rad},height={@heights_m},offset={@offsets_m},wake={@wake_m};
        double x=val(m,"postX"),y=val(m,"spanW")/2,r=val(m,"postR");
        Map<String,double[]> wall=new LinkedHashMap<>(),fluid=new LinkedHashMap<>();
        for (int h=0;h<height.length;h++) {
            double z=height[h];
            wall.put("front"+h,new double[]{x-r,y,z});
            wall.put("rear"+h,new double[]{x+r,y,z});
            for (int j=0;j<wake.length;j++)
                fluid.put("wake"+h+"_"+j,new double[]{x+r+wake[j],y,z});
            for (int side=0;side<2;side++) for (int a=0;a<angle.length;a++) {
                double dx=-Math.cos(angle[a]),dy=(side==0?-1:1)*Math.sin(angle[a]);
                String key="arc"+h+"_"+side+"_"+a;
                wall.put(key,new double[]{x+r*dx,y+r*dy,z});
                for (int j=0;j<offset.length;j++) {
                    double s=r+offset[j];
                    fluid.put(key+"_"+j,new double[]{x+s*dx,y+s*dy,z});
                }
            }
        }
        postSample(m,out,"rngPost",wall,
            new String[]{"tx","ty","tz","p","u","v","w","yp","x","y","z"},
            new String[]{@stress,"rngStatic/1[Pa]","u/1[m/s]","v/1[m/s]","w/1[m/s]","rngYp",
                         "x/1[m]","y/1[m]","z/1[m]"});
        postSample(m,out,"rngFluid",fluid,new String[]{"u","v","w","x","y","z"},
            new String[]{"u/1[m/s]","v/1[m/s]","w/1[m/s]","x/1[m]","y/1[m]","z/1[m]"});
    }
"""


def augment(source,params):
    if "postProbe" not in params:
        return source
    java=_JAVA.replace("@stress",",".join('"('+_traction(a)+')/1[Pa]"' for a in "xyz"))
    for key,axis in _plan(params).items():
        if key!="errors":
            java=java.replace("@"+key,",".join(repr(float(v)) for v in axis))
    anchor="    static Map<String,Double> readReports(Model m,boolean evaluate) {"
    end="        return values;\n    }\n    static void derived("
    if source.count(anchor)!=1 or source.count(end)!=1:
        raise ValueError("missing post readback hook")
    return source.replace(anchor,java+anchor).replace(end,"        postCuts(m,evaluate?values:null);\n"+end)


def _changes(samples,error):
    """Bracket across uncertain signs but never across missing measurements."""
    last=None
    for s,v in samples:
        if v is None:
            last=None
        elif abs(v)>error:
            sign=1 if v>0 else -1
            if last and sign!=last[1]:
                yield last[0],s,sign
            last=(s,sign)


def assess(params,values):
    """Inspect independently reopened samples, never infer model validity from a cut."""
    from .comsol_java import consistent
    result=dict(gaps=[],cuts=[],poles=[],wake=[])
    if "postProbe" not in params:
        return result
    probe=_plan(params)
    errors=probe.get("errors")
    gaps=set()
    if not errors:
        gaps.add("post: missing independent shear and velocity uncertainties")

    def read(key,fields):
        row={}
        for field in fields:
            name=key+"_"+field
            pair=values.get(name)
            try:
                v=number(pair["reopened"])
                if not consistent(number(pair["computed"]),v):
                    raise ValueError
            except (TypeError,KeyError,ValueError):
                gaps.add("post: missing or inconsistent readback "+name)
                v=None
            row[field]=v
        return row

    def project(data,x,y):
        if data[x] is not None and data[y] is not None:
            return number(math.sin(theta)*data[x]+side*math.cos(theta)*data[y])

    wall_fields=("tx","ty","tz","p","u","v","w","yp","x","y","z")
    for h,z in enumerate(probe["heights_m"]):
        for label in ("front","rear"):
            result["poles"].append(dict(height_m=z,pole=label,**read(label+str(h),wall_fields)))
        profile=[dict(distance_m=d,**read(f"wake{h}_{j}","uvwxyz")) for j,d in enumerate(probe["wake_m"])]
        recoveries=[]
        if errors:
            speed=errors["velocity_m_s"]
            samples=[(row["distance_m"],row["u"]) for row in profile]
            recoveries=[[l,r] for l,r,sign in _changes(samples,speed) if sign>0]
            if any(v is not None and v < -speed for _,v in samples):
                gaps.add("post: review centreline wake reversal independently of wall reattachment")
        result["wake"].append(dict(height_m=z,samples=profile,recoveries_m=recoveries))
        for i,side in enumerate((-1,1)):
            for j,d in enumerate(probe["offsets_m"]):
                samples=[]
                for a,theta in enumerate(probe["angles_rad"]):
                    key=f"arc{h}_{i}_{a}"
                    wall=read(key,wall_fields)
                    fluid=read(f"{key}_{j}","uvwxyz")
                    tau=project(wall,"tx","ty")
                    ut=project(fluid,"u","v")
                    origin=[wall[k] for k in "xyz"]
                    point=[fluid[k] for k in "xyz"]
                    offset=None
                    if None not in origin+point:
                        offset=number(-(point[0]-origin[0])*math.cos(theta)
                                      +side*(point[1]-origin[1])*math.sin(theta))
                    if offset is None or offset<=0:
                        gaps.add("post: unresolved outward offset from the measured wall")
                        ut=None
                    samples.append(dict(angle_rad=theta,shear_pa=tau,shear_z_pa=wall["tz"],
                                        speed_m_s=ut,speed_z_m_s=fluid["w"],y_plus=wall["yp"],
                                        wall_xyz_m=origin,fluid_xyz_m=point,sampled_offset_m=offset))
                events=[]
                if errors:
                    # Split both series at a missing member of either pair.
                    shear=[]; velocity=[]
                    for row in samples:
                        a,t,v=row["angle_rad"],row["shear_pa"],row["speed_m_s"]
                        if t is None or v is None:
                            t=v=None
                        elif t<=errors["shear_pa"] or v<=errors["velocity_m_s"]:
                            gaps.add("post: reversed or unresolved local attachment, review wall streamlines")
                        shear.append((a,t))
                        velocity.append((a,v))
                    for l,r,s in _changes(shear,errors["shear_pa"]):
                        for u,v,direction in _changes(velocity,errors["velocity_m_s"]):
                            if s==direction and max(l,u)<=min(r,v):
                                events.append(dict(candidate="separation" if s<0 else "reattachment",
                                                   angles_rad=[max(l,u),min(r,v)]))
                result["cuts"].append(dict(height_m=z,side=side,offset_m=d,samples=samples,events=events))
    result["gaps"]=sorted(gaps)
    return result
