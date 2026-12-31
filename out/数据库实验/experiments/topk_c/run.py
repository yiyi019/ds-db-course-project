"""C2 — feed the same eligible films to four integer Top-K selectors."""
import csv
import subprocess
from time import perf_counter
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from dynamic_c.generator import candidates

FIELDS="algorithm,trial,k,returned,range,reps,copy_ms,select_ms,checksum".split(",")


def measure(program,pairs,trials,trace=False):
    payload=f"{len(pairs)} {trials} {int(trace)}\n"+"".join(f"{m} {v}\n" for m,v in pairs)
    result=subprocess.check_output([str(program)],input=payload,text=True)
    if trace:
        return [[int(v) for v in r] for r in csv.reader(result.splitlines())]
    rows=list(csv.DictReader(result.splitlines(),fieldnames=FIELDS))
    lab.require(len(rows)==trials*8*4,"C2 行数")
    return rows


def real_candidates(rows):
    start=perf_counter()
    votes=[0]*1683
    seen=set()
    entity=lambda m: lab.prepare.MOVIE_ALIASES.get(m,m)
    for u,m,r,_ in rows:
        votes[m]+=r>=4
        if u==1: seen.add(entity(m))
    mid=perf_counter()
    valid=[m for m in range(1,len(votes)) if entity(m) not in seen]
    filtered=perf_counter()
    best={}
    for m in valid:
        g=entity(m)
        if g not in best or votes[best[g]]<votes[m]: best[g]=m
    result=[(m,votes[m]) for m in sorted(best.values())]
    return result,dict(count_ms=(mid-start)*1000,exclude_ms=(filtered-mid)*1000,
                       dedup_ms=(perf_counter()-filtered)*1000)


def main(a,out,work):
    """Supply C1 results with --input to validate the generator version."""
    lab.require(set(a.inputs)=={"C1"},"--input 指定同模式 C1")
    run=lab.load(a.inputs["C1"]/"run.json")
    name="experiments/dynamic_c/generator.py"
    lab.require(run["sources"][name]==lab.source_sha(lab.ROOT/name),"C1 生成器变化")
    binary=lab.compile_c(work,"topk_c/compare.c")
    demo=[(10,6),(11,6),(30,9),(40,4),(41,7),(50,5)]
    lab.dump(out/"heap.json",measure(binary,demo,1,True))
    for vector in ([],demo,[(i,3) for i in range(200)]):
        measure(binary,vector,1)
    raw=[]
    def case(title,pairs,phases=None):
        times=phases or [dict(count_ms=0,exclude_ms=0,dedup_ms=0)]*a.trials
        for row in measure(binary,pairs,a.trials):
            if int(row["k"])<=0: continue
            pre=times[int(row["trial"])-1]
            elapsed=sum(pre.values())+float(row["select_ms"])+float(row["copy_ms"])
            raw.append(dict(source=title,n=len(pairs),**row,**pre,combined_ms=elapsed))
    if a.full:
        rows=lab.data()["u.data"]
        real_candidates(rows)
        timings=[]
        for _ in range(a.trials):
            pairs,t=real_candidates(rows)
            timings.append(t)
        case("real_u1",pairs,timings)
    sizes=[1682,10000,50000,100000] if a.full else [64]
    for size in sizes:
        for name in ("uniform","tail","ties","ascending","descending"):
            case(name,candidates(size,name,42))
    lab.save(out/"raw.csv",raw)
    lab.save(out/"summary.csv",lab.summarize(raw,["source","n","algorithm","k","returned","range"],
        ["select_ms","copy_ms","combined_ms","count_ms","exclude_ms","dedup_ms"]))
    a.checks.update(oracle="qsort: all IDs and votes",edge_cases="PASS",compared=len(raw))
    return dict(k=[5,10,20,50,100,500],seed=42,trials=a.trials,
                combined="sum of Python preparation and C copy/selection; excludes IPC")


if __name__=="__main__":
    lab.run("C2",main)
