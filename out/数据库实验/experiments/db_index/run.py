"""File-backed paired experiments. Timed SQL never touches an existing database."""
from contextlib import closing
import math
from time import perf_counter_ns as clock
import shutil
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from integrity import verify_batch
from model import FORMAL_METHODS
from stage2 import methods_for

RATINGS = """CREATE TABLE r(u INT,m INT,rating INT CHECK(rating BETWEEN 1 AND 5),
                           PRIMARY KEY(u,m)) WITHOUT ROWID"""
RECS = """CREATE TABLE r(batch INT,method TEXT,u INT,pos INT,m INT,score REAL,fallback INT,
                        PRIMARY KEY(batch,method,u,pos), UNIQUE(batch,method,u,m)) WITHOUT ROWID"""
LATEST = """SELECT batch,pos,m FROM r WHERE method='ItemCF' AND u=:u AND batch=(
          SELECT MAX(batch) FROM r WHERE method='ItemCF' AND u=:u) ORDER BY pos"""
MOVIE = "SELECT COUNT(*),SUM(rating),AVG(rating) FROM r WHERE m=50"


def connect(path, journal="DELETE"):
    db=sqlite3.connect(path,isolation_level=None,timeout=0.5)
    db.execute("PRAGMA foreign_keys=ON")
    lab.require(db.execute("PRAGMA journal_mode="+journal).fetchone()[0].upper()==journal,"journal")
    db.execute("PRAGMA synchronous=FULL")
    return db


def seed_spec(batch):
    """取单批应有规模，不能从实际读到的推荐条数反推。"""
    stage=batch/"stage2"
    meta=verify_batch(stage,required=True)
    plan=lab.load(stage/"selection.json")
    methods=methods_for(plan)
    users=lab.load(stage/"clean.json")["users"]
    k=plan["K"]
    lab.require(users>0 and set(meta["models"])==set(methods),"推荐批次模型不一致")
    if batch==lab.CURRENT:
        lab.require(methods==FORMAL_METHODS,"当前正式批次必须包含五种模型")
    rows=[r for r in lab.read(stage/"metrics.csv") if r["dataset"]=="ua" and r["profile"]=="fixed10"]
    lab.require(sorted(r["method"] for r in rows)==sorted(methods) and
                all(int(r["K"])==k and int(r["total_users"])==users for r in rows),"单批指标不完整")
    return dict(batch=batch.name,dataset="ua",profile="fixed10",methods=list(methods),users=users,
                k=k,seed_rows=users*k*len(methods),source=lab.sha(stage/"ua_recommendations.csv"))


def validate_seed(recs,spec):
    slots=set()
    for method,u,pos,*_ in recs:
        lab.require(method in spec["methods"] and 1<=u<=spec["users"] and 1<=pos<=spec["k"],
                    "推荐模型、用户或名次越界")
        slots.add((method,u,pos))
    lab.require(len(slots)==len(recs)==spec["seed_rows"],"单批推荐缺失或名次重复")


def payload(full):
    if not full:
        ratings=[(i,m,3 if i%2 else 4) for i in range(1,9) for m in (10,50)]
        recs=[("ItemCF",u,p,p*10+u,0.5,0) for u in (1,2,3) for p in range(1,4)]
        spec=dict(batch="fixture",methods=["ItemCF"],users=3,k=3,source="fixture",seed_rows=len(recs))
    else:
        spec=seed_spec(lab.CURRENT)
        recs=[(r["method"],int(r["user_id"]),int(r["rank"]),int(r["movie_id"]),
               float(r["score"]),int(r["is_fallback"]))
              for r in lab.read(lab.CURRENT/"stage2/ua_recommendations.csv") if r["profile"]==spec["profile"]]
        ratings=[x[:3] for x in lab.data()["u.data"]]
    validate_seed(recs,spec)
    return ratings,recs,spec


def create(db,family,ratings,recs,batches,n):
    db.execute("BEGIN")
    if family=="movie":
        db.execute(RATINGS)
        db.executemany("INSERT INTO r VALUES(?,?,?)",ratings[n:])
        db.execute("CREATE TABLE extra(u,m,rating)")
        db.executemany("INSERT INTO extra VALUES(?,?,?)",ratings[:n])
        db.execute("CREATE TABLE edits(u,m,PRIMARY KEY(u,m)) WITHOUT ROWID")
        db.execute("INSERT INTO edits SELECT u,m FROM r WHERE rating=3 ORDER BY u,m LIMIT ?",(n,))
    else:
        db.execute(RECS)
        db.execute("CREATE TABLE extra(method,u,pos,m,score,fallback)")
        db.executemany("INSERT INTO extra VALUES(?,?,?,?,?,?)",recs)
        for i in range(1,batches+1):
            db.execute("INSERT INTO r SELECT ?,* FROM extra WHERE ?=1 OR u<>1",(i,i))
    db.commit()


def commands(family,ratings,recs,batches,n):
    if family=="movie":
        scores=[r for u,m,r in ratings[n:] if m==50]
        return [("movie",MOVIE,{},[(len(scores),sum(scores),sum(scores)/len(scores))]),
                ("insert","INSERT INTO r SELECT * FROM extra",{},n),
                ("update","UPDATE r SET rating=4 WHERE (u,m) IN (SELECT u,m FROM edits)",{},n),
                ("delete","DELETE FROM r WHERE (u,m) IN (SELECT u,m FROM extra)",{},n)]
    seq=[]
    for name,user,last in [("early",1,1),("recent",2,batches),("absent",999,0)]:
        expected=sorted((last,p,m) for method,u,p,m,*_ in recs if u==user and method=="ItemCF")
        seq.append((name,LATEST,dict(u=user),expected))
    seq.append(("append","INSERT INTO r SELECT :batch,* FROM extra",{},len(recs)))
    return seq


def crossover(summary):
    pairs={(r["op"],r["variant"]):r for r in summary}
    def time(op,v):
        return pairs[op,v]["total_ms"]
    rows=[]
    for op in ["movie","early","recent","absent"]:
        gain=time(op,"base")-time(op,"index")
        for write in (["insert","update","delete"] if op=="movie" else ["append"]):
            extra=time(write,"index")-time(write,"base")
            rows.append(dict(query=op,write=write,gain_ms=gain,extra_ms=extra,
                             reads_per_write=math.ceil(extra/gain) if gain>0 and extra>0 else None,
                             build_ms=pairs[op,"index"]["build_ms"]))
    return rows


def main(a,out,work):
    """Compare otherwise identical primary/unique keys with and without each extra index."""
    lab.require(not a.inputs,"D1 无上游参数")
    ratings,recs,spec=payload(a.full)
    batches,n=(10,500) if a.full else (3,2)
    rows,plans=[],{}
    for family,ddl in [("movie","CREATE INDEX IX_movie ON r(m,rating)"),
                       ("latest","CREATE INDEX IX_latest ON r(method,u,batch DESC)")]:
        steps=commands(family,ratings,recs,batches,n)
        templates={}
        initial=len(ratings)-n if family=="movie" else (
            len(recs)*batches-(batches-1)*sum(row[1]==1 for row in recs))
        for variant in ("base","index"):
            template=work/f"{family}_{variant}.db"
            with closing(connect(template)) as db:
                create(db,family,ratings,recs,batches,n)
                build=0
                if variant=="index":
                    start=clock()
                    db.execute(ddl)
                    build=(clock()-start)/1e6
                db.execute("ANALYZE")
                pages=None
                if db.execute("SELECT sqlite_compileoption_used('ENABLE_DBSTAT_VTAB')").fetchone()[0]:
                    pages=db.execute("SELECT COALESCE(SUM(pgsize),0) FROM dbstat WHERE name=?",
                                     ("IX_"+family,)).fetchone()[0]
                size=db.execute("PRAGMA page_size").fetchone()[0]
                lab.require(db.execute("SELECT COUNT(*) FROM r").fetchone()[0]==initial,"初始行数")
                templates[variant]=(template,build,pages,size)
                for op,sql,params,expected in steps:
                    if isinstance(expected,list):
                        plans[variant+"_"+op]=dict(expected=expected,plan=db.execute(
                            "EXPLAIN QUERY PLAN "+sql,params).fetchall())
        for trial in range(a.trials+1):
            for variant in (("base","index") if trial%2==0 else ("index","base")):
                template,build,pages,size=templates[variant]
                path=work/"scratch.db"
                shutil.copyfile(template,path)
                with closing(connect(path)) as db:
                    count=initial
                    batch=batches+trial+1
                    for op,sql,params,expected in steps:
                        read=isinstance(expected,list)
                        params={**params,"batch":batch}
                        reps=(20 if family=="movie" else 5) if read else 1
                        if read:
                            lab.require(db.execute(sql,params).fetchall()==expected,"预热读")
                        else:
                            db.execute("BEGIN IMMEDIATE")
                        start=clock()
                        if read:
                            values=[db.execute(sql,params).fetchall() for _ in range(reps)]
                            affected=len(values[-1])
                        else:
                            affected=db.execute(sql,params).rowcount
                        stop=clock()
                        if not read:
                            db.commit()
                        end=clock()
                        if read:
                            lab.require(all(x==expected for x in values),op)
                            result=values[-1]
                        else:
                            lab.require(affected==expected,op)
                            count+=affected*{"insert":1,"delete":-1,"update":0,"append":1}[op]
                            lab.require(db.execute("SELECT COUNT(*) FROM r").fetchone()[0]==count,"行数回读")
                            if op=="append":
                                lab.require(db.execute("SELECT COUNT(*) FROM r WHERE batch=?",(batch,)).fetchone()[0]
                                            ==affected,"追加明细数")
                                result=db.execute(LATEST,dict(u=1)).fetchall()
                                lab.require(result==[(batch,p,m) for _,p,m in steps[0][3]],"追加后回读")
                            else:
                                edited=op!="insert"
                                result=db.execute("SELECT COUNT(*),SUM(rating) FROM r JOIN edits USING(u,m)").fetchone()
                                lab.require(result==(n,n*(4 if edited else 3)),"改分聚合")
                                added=db.execute("SELECT COUNT(*) FROM r JOIN extra USING(u,m,rating)").fetchone()[0]
                                lab.require(added==(0 if op=="delete" else n),"评分回读")
                        if trial:
                            rows.append(dict(family=family,op=op,variant=variant,trial=trial,initial=initial,
                                repeats=reps,affected=affected,rows_after=count,checksum=lab.key(result),
                                statement_ms=(stop-start)/1e6/reps,commit_ms=0 if read else (end-stop)/1e6,
                                total_ms=((stop if read else end)-start)/1e6/reps,build_ms=build,
                                index_bytes=pages,db_bytes=size*db.execute("PRAGMA page_count").fetchone()[0]))
                    if family=="movie":
                        db.execute("UPDATE r SET rating=3 WHERE (u,m) IN (SELECT u,m FROM edits)")
                    else:
                        db.execute("DELETE FROM r WHERE batch=?",(batch,))
                    lab.require(db.execute("SELECT COUNT(*) FROM r").fetchone()[0]==initial
                                and not db.in_transaction,"恢复基数")
    for r in rows:
        r["peak_db_bytes"]=max(t["db_bytes"] for t in rows if all(
            t[k]==r[k] for k in ("family","variant","trial")))
        pair=[t for t in rows if t["op"]==r["op"] and t["trial"]==r["trial"]]
        lab.require(len(pair)==2 and pair[0]["checksum"]==pair[1]["checksum"],"索引两侧不同")
    fields=["statement_ms","commit_ms","total_ms","build_ms","peak_db_bytes","affected"]
    if rows[0]["index_bytes"] is not None:
        fields.append("index_bytes")
    summary=lab.summarize(rows,["family","op","variant"],fields)
    lab.save(out/"raw.csv",rows)
    lab.save(out/"summary.csv",summary)
    lab.save(out/"tradeoff.csv",crossover(summary))
    lab.dump(out/"plans.json",plans)
    a.checks.update(snapshots="PASS",rows="PASS",early=1,recent=batches,absent=0,
                    dbstat="PASS" if "index_bytes" in fields else "SKIP",
                    sqlserver="BLOCKED: separate Windows test")
    return dict(batches=batches,trials=a.trials,edit_rows=n,**spec,
                journal="DELETE",sync="FULL",peak="post-commit main database pages only",
                clock="ms per read or committed batch, BEGIN excluded, one DDL measurement")


if __name__=="__main__":
    lab.run("D1",main)
