"""C11, SQLite and a Python oracle for the same metadata-filtered request."""
from collections import Counter, defaultdict
from contextlib import closing
from time import perf_counter_ns
import sqlite3
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab

QUERY = """
WITH eligible AS (
 SELECT m, votes, ROW_NUMBER() OVER (PARTITION BY entity ORDER BY votes DESC,m) AS pos
 FROM films f
 WHERE yr>=:year AND total>=:minimum AND (:mask=0 OR (mask & :mask)<>0)
 AND NOT EXISTS (SELECT 1 FROM history h WHERE h.u=:user AND h.entity=f.entity)
)
SELECT m,votes FROM eligible WHERE pos=1 ORDER BY votes DESC,m LIMIT :k
"""
SAMPLE=[(10,10,1996,2),(11,11,1997,4),(20,20,1999,2),(21,20,1999,2),
        (30,30,1990,6),(40,40,1998,8),(41,40,1998,8),(50,50,0,4)]


def fixture():
    rows=[(1,21,2)]
    for item,v in zip(SAMPLE,[6,6,12,1,9,4,7,5]):
        rows.extend((u+2,item[0],5) for u in range(v))
    return SAMPLE,rows


def build(full):
    if not full:
        films,rows=fixture()
        return films,rows,0
    data=lab.data()
    films=[]
    for item in data["items"]:
        m=int(item[0])
        films.append((m,lab.prepare.MOVIE_ALIASES.get(m,m),int(item[2][-4:] or 0),
                      sum(int(b)<<j for j,b in enumerate(item[5:]))))
    rows=[r[:3] for r in data["u.data"]]
    edit=next(i for i,r in enumerate(rows) if r[1]==50 and r[2]==3 and r[0]!=1)
    return films,rows,edit


def plan(films,rows,full):
    # Freeze thresholds from the population, before measuring any algorithm.
    counts=Counter(m for _,m,_ in rows)
    ordered=sorted((counts[m] for m,*_ in films),reverse=True)
    profiles=[("all",0,0,0),("year",1995,0,0),("short",1998,0,0),
              ("empty",3000,0,0),("multi",1990,2|4,1),("single",0,8,0)]
    if full:
        for pct in (10,50,90):
            profiles.append((f"p{pct}",0,0,ordered[len(ordered)*pct//100]))
    cases=[]
    for user in ([1,40,405,685,943] if full else [1,2]):
        for name,year,mask,minimum in profiles:
            for k in ([10,20] if full else [3,5]):
                cases.append(dict(user=user,year=year,mask=mask,minimum=minimum,k=k,
                                  scenario=name,change=0))
    cases.append(dict(cases[0],change=5,scenario="edited"))
    if not full:
        cases.append(dict(cases[0],change=-1,scenario="deleted"))
    return cases


def reference(films,rows):
    entity={m:e for m,e,_,_ in films}
    counts,votes,seen=Counter(),Counter(),defaultdict(set)
    for u,m,r in rows:
        counts[m]+=1
        votes[m]+=int(r>=4)
        seen[u].add(entity[m])
    return [(m,e,y,g,counts[m],votes[m]) for m,e,y,g in films],seen


def answer(catalog,blocked,q):
    matches=[(m,v,e) for m,e,y,g,t,v in catalog if y>=q["year"] and t>=q["minimum"]
             and (not q["mask"] or g&q["mask"])]
    selected={}
    for m,v,e in sorted(matches,key=lambda x:(-x[1],x[0])):
        if e not in blocked:
            selected.setdefault(e,(m,v))
    return list(selected.values())[:q["k"]],len(matches),len(selected)


def benchmark_sql(catalog,seen,cases,expected,change,trials):
    rows,plans=[],{}
    # Two identical independent snapshots avoid timing DDL in the query loop.
    with closing(sqlite3.connect(":memory:")) as plain, closing(sqlite3.connect(":memory:")) as idx:
        for db in (plain,idx):
            db.executescript("""CREATE TABLE films(m INTEGER PRIMARY KEY,entity,yr,mask,total,votes);
                CREATE TABLE history(u,entity,PRIMARY KEY(u,entity)) WITHOUT ROWID;""")
            db.executemany("INSERT INTO films VALUES(?,?,?,?,?,?)",catalog)
            db.executemany("INSERT INTO history VALUES(?,?)",((u,e) for u,s in seen.items() for e in s))
        idx.execute("CREATE INDEX ix_f ON films(total,yr,entity,votes DESC,m)")
        idx.execute("ANALYZE")
        for i,q in enumerate(cases):
            if q["change"] == -1:
                for db in (plain,idx):
                    db.execute("UPDATE films SET votes=votes-1,total=total-1 WHERE m=21")
                    db.execute("DELETE FROM history WHERE u=1 AND entity=20")
            elif q["change"]:
                for db in (plain,idx):
                    db.execute("UPDATE films SET votes=votes+? WHERE m=?",change)
            for trial in range(trials+1):
                for j in (trial%2,1-trial%2):
                    db=(plain,idx)[j]
                    variant=("sql_base","sql_index")[j]
                    if not trial:
                        plans[f"{i}-{variant}"]=list(db.execute("EXPLAIN QUERY PLAN "+QUERY,q))
                    start=perf_counter_ns()
                    actual=db.execute(QUERY,q).fetchall()
                    ms=(perf_counter_ns()-start)/1e6
                    lab.require(actual==expected[i],f"{variant} {i}")
                    if trial:
                        rows.append(dict(case=i,variant=variant,trial=trial,inspected=None,ms=ms,checksum=lab.key(actual)))
    return rows,plans


def main(a,out,work):
    """F1. Use full-history counts, optional OR genre filters, and exact aliases."""
    films,rows,edit=build(a.full)
    cases=plan(films,rows,a.full)
    catalog,seen=reference(films,rows)
    u,m,old=rows[edit]
    edited=list(rows)
    edited[edit]=(u,m,5)
    revised,_=reference(films,edited)
    expected,rankings,details=[],[],[]
    for i,q in enumerate(cases):
        movies,history=(reference(films,rows[1:]) if q["change"]==-1 else
                        (revised if q["change"] else catalog,seen))
        items,n,eligible=answer(movies,history[q["user"]],q)
        expected.append(items)
        details.append(dict(case=i,**q,catalog=len(films),matched=n,eligible=eligible,returned=len(items)))
        rankings.extend(dict(case=i,rank=j,movie=x,votes=v) for j,(x,v) in enumerate(items,1))
    if not a.full:
        lab.require(expected[2]==[(41,7),(10,6),(11,6)]==expected[3],"手算样例")
        lab.require(expected[0]==expected[-2]==[(30,9),(41,7),(10,6)] and expected[-1][0]==(20,12),"撤销已评")
    program=lab.compile_c(work,"filtered_topk/query.c")
    fields=("user","year","mask","minimum","k","change")
    payload=[(len(films),len(rows),len(cases),a.trials,edit),*films,*rows,
             *(tuple(q[f] for f in fields) for q in cases)]
    output=subprocess.check_output([str(program)],text=True,input="".join(
        " ".join(map(str,row))+"\n" for row in payload))
    results,setup=[],{}
    for line in output.splitlines():
        parts=line.split(",")
        if parts[0] in ("init","edit","delete"):
            setup[parts[0]]=dict(aggregate_ms=float(parts[1]),sort_ms=float(parts[2]))
            continue
        ix,trial,mode,inspected=map(int,parts[:4])
        rank=[tuple(map(int,s.split(":"))) for s in parts[6:]]
        lab.require(rank==expected[ix],f"C {ix}/{mode} {rank}")
        results.append(dict(case=ix,variant=("scan","heap","early")[mode],
                            trial=trial,inspected=inspected,ms=float(parts[4]),checksum=parts[5]))
    sql,plans=benchmark_sql(catalog,seen,cases,expected,(1-int(old>=4),m),a.trials)
    results.extend(sql)
    lab.require(len(results)==5*a.trials*len(cases),"跨端对照缺项")
    for row in results:
        case=details[row["case"]]
        row.update(scenario=case["scenario"],k=case["k"])
    lab.save(out/"raw.csv",results)
    lab.save(out/"summary.csv",lab.summarize(results,["scenario","k","variant"],["ms"]))
    lab.save(out/"cases.csv",details)
    lab.save(out/"rankings.csv",rankings)
    lab.dump(out/"plans.json",plans)
    lab.dump(out/"catalog.json",dict(movies=catalog,seen={x:sorted(seen[x]) for x in sorted({q["user"] for q in cases})},edit=[m,1-int(old>=4)]))
    lab.dump(out/"setup.json",setup)
    if a.full:
        # The official SQL schema lacks the genre bitmask. Only numbers go into this scratch table.
        with (out/"film_map.sql").open("w",encoding="utf8") as f:
            print("CREATE TABLE #Map(m int PRIMARY KEY,entity int,yr int,genre int);",file=f)
            for start in range(0,len(films),900):
                print("INSERT #Map VALUES "+",".join(map(str,films[start:start+900]))+";",file=f)
            print("GO",file=f)
    a.checks.update(comparisons=len(results),matched="PASS",sqlite="PASS",
                    sqlserver="BLOCKED: separate Windows test")
    return dict(trials=a.trials,queries=len(cases),threshold="all ratings",genre="any",
                history="full",c_repetitions={"scan":5,"heap":100,"early":100})


if __name__=="__main__":
    lab.run("F1",main)
