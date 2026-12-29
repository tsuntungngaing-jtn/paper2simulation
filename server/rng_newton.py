"""Read a native log-variable substep. A Newton iteration is not a paper trial."""
import math
import re

from .fyp_legacy import require


PDE = r"(?:系数形式偏微分方程|Coefficient Form PDE)\s*2\b"
LIMIT = r"(?:达到(?:了)?最大牛顿迭代次数|Maximum number of Newton iterations reached)"
HEADER = re.compile(r"^\s*Iter\s+SolEst\s+ResEst\s+Damping\s+Stepsize\s+#Res\s+#Jac\s+#Sol\b",re.I)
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


def trace(native,progress,params=None):
    """Only the last, contiguous inner Newton table of the failed Q/Z group."""
    text=decode(native)
    require(re.search(PDE+r"\s*[:：]?\s*"+LIMIT,text,re.I)
            and re.search(r"稳态求解器|Stationary Solver",text,re.I),
            "no native stationary RNG Newton limit")
    mode=(params or {}).get("stationary","coupled")
    method="bcktrack" if mode=="backtracking" else "hnlin"
    blocks=re.findall(r"RNG step (\S+) \[([^\]]+)\] "+method+r"\b",text)
    groups={tag for tag,fields in blocks
            if sorted(re.sub(r"^comp1[_.]","",v.strip()) for v in fields.split(","))==["rngQ","rngZ"]}
    require(len(groups)==1,"missing or ambiguous joint RNG Newton step")
    for name in ("rngQ","rngZ"):
        values=re.findall(r"RNG scale (?:comp1[_.])?"+name+r" manual (\S+)",text)
        require(values and all(float(v)==1 for v in values),"different RNG log scale")
    lines=decode(progress).splitlines()
    header=max((i for i,s in enumerate(lines) if HEADER.match(s)),default=-1)
    require(header>=0,"missing Newton iteration table")
    # Never splice the end of an outer iteration or a different segregated group.
    label=next((s for s in reversed(lines[:header])
                if s.strip(" -=\t") and not PROGRESS.match(s.strip())),"")
    require(re.search(PDE,label,re.I),"unbound final Newton group")
    rows=[]
    for line in lines[header+1:]:
        fields=line.split()
        if not fields or PROGRESS.match(line.strip()):
            continue
        if not fields[0].isdigit():
            require(not re.search(r"^\s*(?:Iter\s|[+-]?\d|.*(?:偏微分方程|Coefficient Form PDE))",line,re.I),
                    "ambiguous Newton trace")
            continue
        require(len(fields)>=8 and int(fields[0])==len(rows)+1,"incomplete Newton iteration sequence")
        sol,res,damp,step=map(float,fields[1:5])
        counts=list(map(int,fields[5:8]))
        require(all(math.isfinite(x) and x>=0 for x in (sol,res,step)) and 0<damp<=1
                and all(x>=0 for x in counts)
                and (not rows or all(x>=y for x,y in zip(counts,rows[-1][4:]))),
                "invalid Newton estimates or counters")
        rows.append([sol,res,damp,step,*counts])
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
