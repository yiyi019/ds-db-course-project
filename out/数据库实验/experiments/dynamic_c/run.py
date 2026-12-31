"""Replay identical dynamic requests against four layouts and two CSR variants."""
import csv
import random
import subprocess
import numpy as np
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from dynamic_c.generator import synthetic

HEADER = ("store,trial,active,successful_writes,bytes,peak_bytes,rebuilds,load_ms,"
          "sort_once_ms,csr_ms,total_ms,checksum,state,get_ms,filter_ms,insert_ms,"
          "delete_ms,update_ms,top_ms").split(",")
TRACE = "type,store,step,op,user,movie,rating,result,visited,active".split(",")
LOADS = dict(read=(85,5,10),write=(20,70,10),rank=(10,20,70),mixed=(50,30,20))
SEED=42


def requests(rows,nu,nm,load,count):
    rng=random.Random(SEED)
    read,write,rank=(p*count//100 for p in LOADS[load])
    # Keep I/D balanced. Each delete targets an inserted key.
    edits=max(1,write//3)
    ops=list("G"*(read//2)+"F"*(read-read//2)+"U"*(write-2*edits)+"T"*rank+"X"*(2*edits))
    rng.shuffle(ops)
    occupied=set(map(int,rows[rows[:,0]==1,1]))
    spare=iter(rng.sample(sorted(set(range(1,nm+1))-occupied),edits))
    inserted=None
    result=[]
    for op in ops:
        u,m,r=map(int,rows[rng.randrange(len(rows))])
        if op=="X" and inserted is None:
            inserted=next(spare)
            result.append(("I",1,inserted,5))
        elif op=="X":
            result.append(("D",1,inserted,0))
            inserted=None
        else:
            if op=="G" and rng.randrange(2): m=rng.randint(1,nm)
            result.append((op,u,m,4 if op=="F" else (3 if r>=4 else 5)))
    return result


def replay(binary,work,rows,nu,nm,ops,trials,aliases,detail=False):
    rows.astype(np.int32,copy=False).tofile(work/"rows.bin")
    text=f"{len(rows)} {nu} {nm} {len(ops)} {trials} {int(detail)}\n"
    text+=" ".join(str(aliases.get(i,i)) for i in range(1,nm+1))+"\n"
    text+="".join(f"{ord(o)} {u} {m} {r}\n" for o,u,m,r in ops)
    lines=subprocess.check_output([str(binary),str(work/"rows.bin")],input=text,text=True)
    result=list(csv.DictReader(lines.splitlines(),fieldnames=TRACE if detail else HEADER))
    lab.require(len(result)==6*(len(ops) if detail else trials),"重放不完整")
    return result


def oracle(rows,nm,ops):
    ratings={(u,m):r for u,m,r in rows}
    expected=[]
    for op,u,m,r in ops:
        pair=u,m
        if op=="G": v=ratings.get(pair,0)
        elif op=="F": v=sum(7*j+y for (i,j),y in ratings.items() if i==u and y>=r)
        elif op=="T":
            votes={j:0 for j in range(1,nm+1) if (u,j) not in ratings}
            for (_,j),y in ratings.items():
                if j in votes: votes[j]+=y>=4
            v=0
            for j in sorted(votes,key=lambda j:(-votes[j],j))[:10]:
                v=(v*1000003+31*j+votes[j])%(2**64)
        elif op=="D":
            v=int(ratings.pop(pair,None) is not None)
        else:
            v=int(1<=r<=5 and ((pair in ratings)==(op=="U")))
            if v: ratings[pair]=r
        expected.append((int(v),len(ratings)))
    return expected


def fixture(binary,work):
    rows=[(2,5,4),(1,3,3),(3,1,1),(2,1,2),(4,6,5),(1,7,4)]
    ops=[("G",1,7,0),("F",1,1,4),("I",1,3,1),("I",1,2,5),("U",1,3,4),
         ("T",2,1,0),("U",1,3,3),("D",1,2,0),("D",1,2,0),("D",3,1,0),
         ("F",3,1,1),("U",1,3,6),("G",1,3,0),("T",1,1,0)]
    ops += [("I",3,8,4),("F",3,8,4),("D",3,8,0)]*5
    expected=oracle(rows,8,ops)
    trace=replay(binary,work,np.array(rows),4,8,ops,1,{},True)
    for row in trace:
        lab.require((int(row["result"]),int(row["active"]))==expected[int(row["step"])],row)
    return trace


def main(a,out,work):
    """C1. Four real mixes and one balanced stress mix per synthetic population."""
    binary=lab.compile_c(work,"dynamic_c/bench.c")
    trace=fixture(binary,work)
    lab.save(out/"trace.csv",trace)
    raw,operations=[],[]
    def run(rows,nu,nm,dist,loads,requests_n,alias):
        n=len(rows)
        share=float((rows[:,1]<=nm//100).mean())
        for name in loads:
            ops=requests(rows,nu,nm,name,requests_n)
            operations.append(dict(n=n,distribution=dist,load=name,requests=ops,sha=lab.key(ops)))
            lab.dump(out/"operations.json",operations)
            rr=replay(binary,work,rows,nu,nm,ops,a.trials,alias)
            writes=sum(o[0] in "IUD" for o in ops)
            for row in rr:
                lab.require(int(row["active"])==n and int(row["successful_writes"])==writes,row)
                raw.append(dict(n=n,users=nu,movies=nm,distribution=dist,head_share=share,
                                load=name,requests=len(ops),throughput=len(ops)*1000/max(float(row["total_ms"]),1e-6),**row))
            print(n,dist,name,rr[0]["checksum"],flush=True)
    if a.full:
        real=np.asarray(lab.data()["u.data"],dtype=np.int32)[:,:3]
        run(real,943,1682,"real",LOADS,200,lab.prepare.MOVIE_ALIASES)
    sizes=[10000,50000,100000] if a.full else [1000]
    for size in sizes:
        n=size*(100 if a.full else 10)
        for dist in ("uniform","tail","hot"):
            run(synthetic(size,size,n,dist,SEED),size,size,dist,["mixed"],40,{})
    lab.save(out/"raw.csv",raw)
    lab.save(out/"summary.csv",lab.summarize(raw,["n","distribution","load","store"],
        ["head_share","requests","successful_writes","bytes","peak_bytes","rebuilds","load_ms",
         "sort_once_ms","csr_ms","total_ms","throughput",*HEADER[-6:]]))
    a.checks.update(oracle_steps=len(trace),cross_store="PASS",balanced_writes="PASS")
    return dict(seed=SEED,mix=LOADS,scale=sizes,trials=a.trials,numpy=np.__version__)


if __name__=="__main__":
    lab.run("C1",main)
