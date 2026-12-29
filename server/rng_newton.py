"""Read a native log-variable substep. A Newton iteration is not a paper trial."""
import math
import re

from .fyp_legacy import require


PDE = r"(?:系数形式偏微分方程|Coefficient Form PDE)\s*2\b"
LIMIT = r"(?:达到(?:了)?最大牛顿迭代次数|Maximum number of Newton iterations reached)"
HEADER = re.compile(r"^\s*Iter\s+SolEst\s+ResEst\s+Damping\s+Stepsize\s+#Res\s+#Jac\s+#Sol\b",re.I)
OUTER = re.compile(r"(?:分离式求解器迭代|Segregated solver iteration)\s*(\d+)[。.]*$",re.I)
FLOW = re.compile(r"(?:速度|Velocity)\s+u\s*[,，]\s*(?:压力|Pressure)\s+p",re.I)
FLOW_HEADER = re.compile(r"Iter\s+SolEst\s+Damping\s+Stepsize\s+#Res\s+#Jac\s+#Sol\b",re.I)
GROUP_SUMMARY = re.compile(r"(?:分离组误差估计|Segregated group error estimates|"
                           r"Error estimates for segregated groups)\s*[:：]?",re.I)
CFL = re.compile(r"(?:伪时间步进\s*|Pseudo[- ]time stepping\s+)CFL\s*(?:比率|ratio)\s*[:：]?",re.I)
PROGRESS = re.compile(
    r"^(?:(?:当前进度|Current progress|Progress|Memory|内存)\s*[:：]|"
    r"预计.*内存(?:使用|用量)|Estimated\b.*\bmemory\b|"
    r"找到.*矩阵|(?:Found|Detected).+matrix|缩放因变量|Scales? for dependent variables|"
    r"已使用.*零空间|.*null.space function|.*\(comp1\.rng[QZ]\)\s*[:：])",re.I)


def decode(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030",errors="replace")


def _members(fields):
    return sorted(re.sub(r"^comp1[_.]","",v.strip()) for v in fields.split(","))


def _rows(lines,*,flow=False,header=None):
    rows=[]
    for line in lines:
        fields=line.split()
        if not fields or PROGRESS.match(line.strip()):
            continue
        if not fields[0].isdigit():
            require(not re.search(r"^\s*(?:Iter\s|[+-]?\d|.*(?:偏微分方程|Coefficient Form PDE))",line,re.I),
                    "ambiguous Newton trace")
            continue
        start=4 if flow else 5
        require(len(fields)>=start+3 and int(fields[0])==len(rows)+1,"incomplete Newton iteration sequence")
        if header:
            require(len(fields)==len(header.split()) and all(math.isfinite(float(x)) for x in fields[start+3:]),
                    "incomplete or nonfinite pre-failure row")
        values=list(map(float,fields[1:start]))
        damp=values[-2]
        counts=list(map(int,fields[start:start+3]))
        require(all(math.isfinite(x) and x>=0 for x in values) and 0<damp<=1
                and all(x>=0 for x in counts)
                and (not rows or all(x>=y for x,y in zip(counts,rows[-1][-3:]))),
                "invalid Newton estimates or counters")
        rows.append([*values,*counts])
    return rows


def _progress(lines):
    return [s.strip() for s in lines if s.strip(" -=\t") and not PROGRESS.match(s.strip())
            and not re.search(r"\(comp1\.\w+\)\s*[:：]",s)]


def _flow_rows(header,lines):
    """COMSOL prints group vectors and a separate CFL scalar after the flow table."""
    end=next((i for i,s in enumerate(lines) if GROUP_SUMMARY.fullmatch(s)),len(lines))
    rows=_rows(lines[:end],flow=True,header=header)
    # Keep rejecting another step, a new table or stray numeric data after the boundary.
    for i in range(end+1,len(lines)):
        s=lines[i]
        if re.match(r"^[+-]?(?:\d|\.\d|nan\b|inf\b)",s,re.I):
            values=s.split(",")
            require((len(values)>1 or CFL.fullmatch(lines[i-1]))
                    and all(math.isfinite(float(v)) for v in values),"ambiguous flow summary")
        else:
            require(not re.search(r"^Iter\s|偏微分方程|Coefficient Form PDE",s,re.I),
                    "unexpected table after flow update")
    return rows


def flow_readback(row,original):
    """Check the printed damping for every flow sweep, including restoration."""
    from hashlib import sha256
    from pathlib import Path
    from .fyp_legacy import direct
    folder=Path(row["ready"]["folder"])
    require(folder.parent==Path(row["folder"]) and folder.resolve(strict=True)==folder,"unbound flow trace")
    raw=direct(folder/"progress.log").read_bytes()
    lines=_progress(decode(raw).splitlines())
    sweeps=[(i,int(m[1])) for i,s in enumerate(lines) if (m:=OUTER.fullmatch(s))]
    require(sweeps,"missing segregated flow trace")
    updates=[]
    for (begin,n),end in zip(sweeps,[i for i,_ in sweeps[1:]]+[len(lines)]):
        indices=[i for i in range(begin,end) if FLOW.fullmatch(lines[i])]
        require(n==len(updates)+1 and len(indices)==1 and indices[0]+2<end
                and FLOW_HEADER.match(lines[indices[0]+1]),"missing or ambiguous flow sweep")
        i=indices[0]+1
        steps=_flow_rows(lines[i],lines[i+1:end])
        require(len(steps)==1,"different number of flow updates")
        updates.append(steps[0][1])
    return dict(progress=sha256(raw).hexdigest(),damping=updates,
                matched=updates==[original/2]+[original]*(len(updates)-1))


def _nonfinite(text,lines,group,params):
    """A complete first Q/Z sweep, one flow update, then a residual failure before row one."""
    # Use the active step order after regrouping, not the original independent Q and Z steps.
    steps=re.findall(r"RNG step (\S+) \[([^\]]+)\] (\S+)",text)
    require(len(steps)>=2 and steps[-2][0]==group and steps[-2][2]=="bcktrack"
            and _members(steps[-2][1])==["rngQ","rngZ"]
            and steps[-1][0]!=group and steps[-1][2]=="const"
            and _members(steps[-1][1])==["p","u"],
            "unbound pressure and velocity step")
    limits=re.findall(r"RNG backtracking (\S+) fullest onevery tol maxsubiter=(\d+)\b",text)
    require(len(set(limits))==1 and limits[0][0]==group,"unbound RNG backtracking limit")
    cap=int(limits[0][1])
    require(params.get("newton_cap",cap)==cap,"different measured backtracking cap")
    error=re.search(r"(?:稳态求解器|Stationary Solver)[^\n]*\n\s*(?:In )?"+PDE+r"[:：]?\s*\n"
                    r"(?:[^\n]*(?:未定义的值|undefined value)[^\n]*\n)?"
                    r"[^\n]*(?:方程残余矢量|equation residual vector)[^\n]*\n",text,re.I)
    require(error and not re.search(r"除零|除以零|division by zero|divide by zero",text,re.I),
            "missing or conflicting RNG residual error")
    # COMSOL may print coordinates between the two variables or repeat the exception.
    detail=re.split(r"稳态求解器|Stationary Solver|系数形式偏微分方程|Coefficient Form PDE",
                    text[error.end():],maxsplit=1,flags=re.I)[0]
    failed=[s for s in detail.splitlines() if "NaN/Inf" in s]
    require(len(failed)>=2 and all(s in failed[:2] for s in text.splitlines() if "NaN/Inf" in s)
            and all(re.search(r"\bcomp1\.rng[QZ]\b",s) for s in failed)
            and sorted(re.findall(r"\bcomp1\.(\w+)","\n".join(failed[:2])))==["rngQ","rngZ"],
            "unbound nonfinite Q/Z residuals")

    # Progress messages and dependent-variable scales can interrupt any table.
    data=_progress(lines)
    sweeps=[(i,int(m[1])) for i,s in enumerate(data) if (m:=OUTER.fullmatch(s))]
    require([n for _,n in sweeps]==[1,2],"need adjacent first and second outer iterations")
    first,second=(i for i,_ in sweeps)
    qz=[i for i,s in enumerate(data) if HEADER.match(s)]
    require(len(qz)==2 and first<qz[0]<second<qz[1]
            and all(re.fullmatch(PDE,data[i-1],re.I) for i in qz),"unbound Q/Z sweeps")
    flow=[i for i,s in enumerate(data) if FLOW.fullmatch(s)]
    require(len(flow)==1 and qz[0]<flow[0]<second-1
            and FLOW_HEADER.match(data[flow[0]+1]),
            "unbound flow update")
    rows=_rows(data[qz[0]+1:flow[0]],header=data[qz[0]])
    update=_flow_rows(data[flow[0]+1],data[flow[0]+2:second])
    require(0<len(rows)<cap and len(update)==1,"missing or ambiguous pre-failure updates")
    require(not _rows(data[qz[1]+1:]),"failure after a reported Q/Z update")
    return dict(kind="nonfinite_residual",group=group,flow_group=steps[-1][0],cap=cap,
                steps=len(rows),first=rows[0],last=rows[-1],flow_step=update[0],damping=update[0][1],
                failed_outer=2,failed_rows=0)


def trace(native,progress,params=None):
    """Read the failed substep, keeping a pre-row failure separate from a Newton limit."""
    text=decode(native)
    mode=(params or {}).get("stationary","coupled")
    nonfinite="NaN/Inf" in text
    require(re.search(r"稳态求解器|Stationary Solver",text,re.I)
            and (nonfinite or re.search(PDE+r"\s*[:：]?\s*"+LIMIT,text,re.I)),
            "no native stationary RNG Newton limit")
    method="bcktrack" if mode=="backtracking" else "hnlin"
    blocks=re.findall(r"RNG step (\S+) \[([^\]]+)\] "+method+r"\b",text)
    groups={tag for tag,fields in blocks if _members(fields)==["rngQ","rngZ"]}
    require(len(groups)==1,"missing or ambiguous joint RNG Newton step")
    for name in ("rngQ","rngZ"):
        values=re.findall(r"RNG scale (?:comp1[_.])?"+name+r" manual (\S+)",text)
        require(values and all(float(v)==1 for v in values),"different RNG log scale")
    lines=decode(progress).splitlines()
    if nonfinite:
        require(mode=="backtracking" and not re.search(LIMIT,text,re.I),"mixed or unsupported nonfinite failure")
        return _nonfinite(text,lines,groups.pop(),params)
    header=max((i for i,s in enumerate(lines) if HEADER.match(s)),default=-1)
    require(header>=0,"missing Newton iteration table")
    # Never splice the end of an outer iteration or a different segregated group.
    label=next((s for s in reversed(lines[:header])
                if s.strip(" -=\t") and not PROGRESS.match(s.strip())),"")
    require(re.search(PDE,label,re.I),"unbound final Newton group")
    rows=_rows(lines[header+1:])
    require(len(rows)>1,"no measured Newton trend")
    if mode in ("extend","backtracking"):
        prefix = ("RNG Newton " if mode=="extend" else "RNG backtracking ")
        controls = (" tol maxsubiter=" if mode=="extend" else " fullest onevery tol maxsubiter=")
        limits = re.findall(re.escape(prefix+next(iter(groups))+controls)+r"(\d+)\b",text)
        require(limits and set(map(int,limits))=={len(rows)}, "active Newton cap differs from trace")
        if mode=="extend":
            require(len(rows)==2*params["subiterations"],"different measured Newton extension")
        if "newton_cap" in params:
            require(len(rows)==params["newton_cap"],"different measured backtracking cap")
    pairs=list(zip(rows,rows[1:]))
    decreases=[sum(b[i]<a[i] for a,b in pairs) for i in (0,1)]
    rises=[sum(b[i]>a[i] for a,b in pairs) for i in (0,1)]
    return dict(group=groups.pop(),steps=len(rows),first=rows[0],last=rows[-1],
                columns="SolEst ResEst Damping Stepsize #Res #Jac #Sol",
                decreases=decreases,rises=rises,
                jacobian_each_step=all(b[5]==a[5]+1 for a,b in pairs))


def experiment(params,observed):
    require("first_flow" not in params,"inspect first flow damping, extrema and residuals before any further change")
    if observed.get("kind")=="nonfinite_residual":
        d=observed["damping"]
        require(params.get("stationary")=="backtracking" and 0<d/2<d<=1,
                "no measured first flow update")
        return dict(params,first_flow=d),dict(
            hypothesis="The first velocity/pressure increment may make the next joint residual or a trial step nonfinite.",
            intervention=f"Test the midpoint between no update and the measured {d:g} flow step "
                         f"({d/2:g} on sweep one only). Restore {d:g} thereafter. Keep Q/Z, caps, "
                         "termination, scales, inlet and wall laws unchanged. Read the solver setting and actual steps.",
            prediction="The second Q/Z sweep reports a finite first Newton row under the same stopping criterion.",
            alternative="A boundary inconsistency, a rejected internal trial or earlier field growth could give the same error.",
            falsifier="The same pre-row residual failure after the confirmed smaller flow update contradicts this prediction. "
                      "An unsupported control or missing trace is inconclusive.",
            next_check="Check the first and subsequent flow damping in progress.log. Compare available outer extrema of "
                       "strain rate, Q, Z, 2Q-Z and 2Z-Q. No inference about an unrecorded trial or overflow.")
    # No target, fitted material, numerical pass threshold or change of tolerance.
    # One equal observation interval tests whether the measured decay persists.
    contracting=all(observed["decreases"]) and not any(observed["rises"])
    if params.get("stationary")=="extend":
        # Repeating the same extension would start from the native default again.
        change=dict(stationary="backtracking")
        hypothesis="The extended highly nonlinear step still reached its cap. Test residual-based step selection."
        intervention="Use backtracking Newton with full estimation and a fresh Jacobian for Q/Z. Read back the native cap and unchanged tolerance."
        prediction="The inner block finishes and the outer solve resumes. Compare estimates at common steps, not unequal final limits."
    elif params.get("stationary")=="backtracking":
        require(contracting,"backtracking stalled; review coupling and initial state")
        n=observed["steps"]
        require(0<n<=2147483647//2,"Newton limit outside native range")
        change=dict(stationary="backtracking",newton_cap=2*n)
        hypothesis="Both estimates contracted under backtracking, but the measured limit interrupted the iteration."
        intervention=f"Extend the measured backtracking limit from {n} to {2*n} with the same stopping test."
        prediction="Both estimates continue to fall and the next outer sweep starts."
    elif contracting:
        n=observed["steps"]
        change=dict(stationary="extend",subiterations=n)
        hypothesis="Both estimates fell without a rise. The inner cap may truncate a contracting update."
        intervention=(f"Confirm tolerance termination and the measured {n}-step limit in the native tree. "
                      f"Allow another {n} inner steps at the original damping, tolerances and scales.")
        prediction="Estimates continue to fall beyond the former limit and the outer iteration resumes."
    else:
        change=dict(stationary="backtracking")
        hypothesis="The estimates did not both decline monotonically. Test residual-based step selection."
        intervention="Use backtracking Newton with full estimation only on Q/Z. Keep original stopping criteria."
        prediction="The recorded residual decreases and the inner step finishes under the original criterion."
    revised=dict(params,**change)
    if revised["stationary"]=="backtracking":
        revised.pop("subiterations",None)
    return revised,dict(hypothesis=hypothesis,intervention=intervention,
        prediction=prediction,alternative="Inconsistent wall or inlet data, coupling or initialization.",
        falsifier="Another inner failure or loss of decay contradicts the predicted improvement. "
                  "No physical inference is possible without a valid reopened solution.",
        next_check="Read the active Newton controls, compare the same inner group, then inspect outer "
                   "convergence, log extrema, reverse flux, wall closure and balances on reopen.")
