"""Deterministic two-connection schedules on isolated database files."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from time import perf_counter_ns
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from db_index.run import connect


SCHEMA = """
CREATE TABLE score(u INT PRIMARY KEY,r INT CHECK(r BETWEEN 1 AND 5));
INSERT INTO score VALUES(1,3),(2,4);
CREATE TABLE batch(b INT PRIMARY KEY,done INT NOT NULL DEFAULT 0);
CREATE TABLE model(b INT PRIMARY KEY REFERENCES batch);
CREATE TABLE detail(b INT REFERENCES model,pos INT,m INT,PRIMARY KEY(b,pos));
INSERT INTO batch VALUES(1,1);
INSERT INTO model VALUES(1);
INSERT INTO detail VALUES(1,1,10),(1,2,20);
"""
SCORE = "SELECT r,(SELECT COUNT(*) FROM score WHERE r>=4) FROM score WHERE u=1"
LIST = "SELECT b,pos,m FROM detail WHERE b=(SELECT MAX(b) FROM batch WHERE done=1) ORDER BY pos"
OLD = [(1,1,10),(1,2,20)]
NEW = [(2,1,20),(2,2,10)]
STEPS = ["INSERT INTO batch VALUES(2,0)","INSERT INTO model VALUES(2)",
         "INSERT INTO detail VALUES(2,1,20)","INSERT INTO detail VALUES(2,2,10)",
         "UPDATE batch SET done=1 WHERE b=2"]


def concurrent(path):
    barrier=Barrier(2,timeout=5)
    def read():
        with closing(sqlite3.connect(path,timeout=0.5,isolation_level=None)) as db:
            db.execute("BEGIN")
            value=db.execute(LIST).fetchall()
            barrier.wait()  # Both snapshots must be open at the same time.
            db.commit()
            return value
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(lambda _: read(), range(2)))


def schedule(path,mode,trial,events):
    with closing(connect(path,mode)) as left,closing(connect(path,mode)) as right:
        left.executescript(SCHEMA)
        def event(who,phase,fn,expected,code=0):
            t=perf_counter_ns()
            err=0
            try:
                value=fn()
            except sqlite3.Error as exc:
                err=exc.sqlite_errorcode
                value=None
                if not code:
                    raise
            elapsed=(perf_counter_ns()-t)/1e6
            lab.require(err==code and value==expected,(case,phase,err,value,expected))
            events.append(dict(journal=mode,trial=trial,scenario=case,step=len(events)+1,
                               session=who,phase=phase,observed=repr(value),expected=repr(expected),
                               error_code=err,elapsed_ms=elapsed,transaction_A=int(left.in_transaction),
                               transaction_B=int(right.in_transaction),status="PASS"))
        def execute(who,sql,expected=-1,phase=None,code=0):
            db=left if who=="A" else right
            event(who,phase or sql,lambda:db.execute(sql).rowcount,expected,code)
        def read(who,sql,expected):
            db=left if who=="A" else right
            event(who,"live" if sql==SCORE else "saved",lambda:db.execute(sql).fetchall(),expected)
        for cas in (False,True):
            case="conditional" if cas else "overwrite"
            execute("A","UPDATE score SET r=3 WHERE u=1",1,"reset")
            for who in "AB":
                read(who,SCORE,[(3,1)])
            # Independent autocommit statements model two stale forms submitted in order.
            execute("A","UPDATE score SET r=4 WHERE u=1",1,"write4")
            execute("B","UPDATE score SET r=5 WHERE u=1"+(" AND r=3" if cas else ""),
                    0 if cas else 1,"write5")
            read("B",SCORE,[(4 if cas else 5,2)])
        for commit in (False,True):
            case="committed" if commit else "rolled_back"
            execute("A","UPDATE score SET r=3 WHERE u=1",1,"reset")
            execute("A","BEGIN IMMEDIATE")
            execute("A","UPDATE score SET r=5 WHERE u=1",1,"write5")
            read("A",SCORE,[(5,2)])
            read("B",SCORE,[(3,1)])
            read("B",LIST,OLD)
            execute("A","COMMIT" if commit else "ROLLBACK")
            read("B",SCORE,[(5,2)] if commit else [(3,1)])
            read("B",LIST,OLD)
        case="writer_busy"
        right.execute("PRAGMA busy_timeout=30")
        execute("A","BEGIN IMMEDIATE")
        execute("B","BEGIN IMMEDIATE",None,"busy",sqlite3.SQLITE_BUSY)
        execute("A","ROLLBACK")
        execute("B","BEGIN IMMEDIATE")
        execute("B","ROLLBACK")
        for stop in range(1,4):
            case=["header","model","partial"][stop-1]
            execute("A","BEGIN IMMEDIATE")
            for sql in STEPS[:stop]:
                execute("A",sql,1)
            read("B",LIST,OLD)
            event("B","uncommitted",lambda:right.execute("SELECT COUNT(*) FROM batch WHERE b=2").fetchone()[0],0)
            execute("A","INSERT INTO batch VALUES(1,0)",None,"inject_duplicate",
                    sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY)
            execute("A","ROLLBACK")
            read("B",LIST,OLD)
            event("B","cleanup",lambda:[right.execute("SELECT COUNT(*) FROM "+t+" WHERE b=2").fetchone()[0]
                  for t in ("batch","model","detail")],[0,0,0])
        case="retry"
        execute("A","BEGIN IMMEDIATE")
        for sql in STEPS:
            execute("A",sql,1)
        read("B",LIST,OLD)
        execute("A","COMMIT")
        read("B",LIST,NEW)
        event("B+C","parallel_snapshots",lambda:concurrent(path),[NEW,NEW])
        event("A","foreign_key_check",lambda:left.execute("PRAGMA foreign_key_check").fetchall(),[])
        lab.require(not left.in_transaction and not right.in_transaction,"残留事务")


def main(a,out,work):
    """Replay isolated DELETE and WAL transactions with explicit waits and failpoints."""
    lab.require(not a.inputs,"D2 仅复用 D1 的连接方式")
    events=[]
    for trial in range(1,a.trials+1):
        for mode in (["WAL","DELETE"] if trial%2 else ["DELETE","WAL"]):
            schedule(work/f"{mode}_{trial}.db",mode,trial,events)
    lab.save(out/"raw.csv",events)
    lab.save(out/"summary.csv",lab.summarize(events,["journal","scenario","phase","session"],["elapsed_ms"]))
    a.checks.update(conflict="PASS",atomicity="PASS",saved="PASS",readers="PASS",foreign_keys="PASS",
                    sqlserver="BLOCKED: separate Windows test")
    return dict(trials=a.trials,source="synthetic transaction fixture even in full mode",
                isolation="read_uncommitted=0",timeout_ms=30,unit="wall ms per event including waits")


if __name__=="__main__":
    lab.run("D2",main)
