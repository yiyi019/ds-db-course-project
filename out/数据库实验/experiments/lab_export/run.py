"""Build one portable offline data file. The exporter never writes to the website."""
import json
from collections import Counter
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from lab_export import windows
from evaluation.protocol import dataset, model_for
from filtered_topk.run import fixture, reference

TASKS={"M1","M2","C1","C2","F1","D1","D2"}
# 网页发布物与 web/lab 的源码分开，旧版快照留给对应的历史批次。
P1_RELEASE=lab.ROOT/"runs"/"p1_20261230"
WEB_RELEASE=lab.ROOT/"runs"/"sql_20261231"
SITE_SNAPSHOT=lab.ROOT/"web"/"lab_snapshot.js"


def lineage(inputs,mode):
    lab.require(set(inputs)==TASKS,"需要 M1 M2 C1 C2 F1 D1 D2 各一份")
    meta={}
    for k,p in inputs.items():
        m=lab.verify(p,k,mode)
        lab.require(m["sources"]==lab.sources(k),k+" 源码版本不匹配")
        lab.require(m["dataset"]==(lab.prepare.SHA if mode=="full" else "fixture"),"数据版本不匹配")
        for src,link in m["inputs"].items():
            lab.require(link["sha"]==lab.sha(inputs[src]/"manifest.json"),k+" 上游不匹配")
        meta[k]=m
    lab.require(lab.load(inputs["M1"]/"splits.json")==lab.load(inputs["M2"]/"splits.json"),"划分不匹配")
    return meta


def walk(path):
    rows=lab.read(path/"trace.csv")
    history={(2,5):4,(1,3):3,(3,1):1,(2,1):2,(4,6):5,(1,7):4}
    states=[]
    for row in (r for r in rows if r["store"]=="array"):
        step=row["step"]
        group=[r for r in rows if r["step"]==step]
        lab.require(len(group)==6 and all(len({r[k] for r in group})==1 for k in
                    ("user","movie","rating","op","result","active")),"C1 轨迹不一致")
        pair=int(row["user"]),int(row["movie"])
        if row["result"]=="1" and row["op"] in "IUD":
            if row["op"]=="D":
                del history[pair]
            else:
                history[pair]=int(row["rating"])
        lab.require(len(history)==int(row["active"]),"状态回放")
        counts=Counter(m for (u,m),v in history.items() if v>=4)
        states.append(dict(row,visits={r["store"]:int(r["visited"]) for r in group},
                           votes=[counts[i] for i in range(1,9)]))
    return states


def guest(full):
    data,shape,aliases,_=dataset(full)
    model=model_for(data["u.data"],shape,aliases)
    tables=[]
    for iuf in (False,True):
        sim,order=model.neighbors(iuf)
        tables.append([[[int(j)+1,float(sim[i,j])] for j in row[:10] if sim[i,j]>0]
                       for i,row in enumerate(order)])
    return dict(titles=[r[1] for r in data["items"]] if full else [],neighbors=tables)


def main(a,out,work):
    """Pass seven verified --input directories, one for each measured module."""
    x=a.inputs
    meta=lineage(x,a.mode)
    source=[dict(task=k,batch=p.name,manifest=lab.sha(p/"manifest.json"),
                 rows=len(lab.read(p/"summary.csv"))) for k,p in sorted(x.items())]
    films,ratings=fixture()
    catalog,seen=reference(films,ratings)
    cf=lab.load(x["M1"]/"frozen.json")
    selection=lab.load(x["M2"]/"frozen.json")
    metrics=[]
    for group in ("M1","M2"):
        for r in lab.read(x[group]/"summary.csv"):
            if r["group"]!="all" or r["profile"] not in ("fixed10","selected","extension"):
                continue
            ds,method,profile=r["dataset"],r["method"],r["profile"]
            row={k:r[k] for k in ("dataset","profile","method","k","truth","seed","served","valid",
                "recall","precision","ndcg","coverage","covered","pads","diversity","novelty")}
            if group=="M2":
                row["param"]=selection["datasets"].get(ds,selection["temporal_fixed"])[method]
            elif method!="Popular":
                row["param"]=cf["fixed"] if profile=="fixed10" else cf["datasets"][ds]["ratio"][method]
            metrics.append(row)
    regularization={d:selection["datasets"][d]["EASE"] for d in ("ua","ub")}
    regularization["temporal"]=selection["temporal_fixed"]["EASE"]
    tx=lab.read(x["D2"]/"raw.csv")
    snap=dict(version=3,mode=a.mode,ease=regularization,sources=source,metrics=metrics,trace=walk(x["C1"]),
        heap=lab.load(x["C2"]/"heap.json"),bench=lab.read(x["C1"]/"summary.csv"),
        select=[r for r in lab.read(x["C2"]/"summary.csv") if r["source"] in ("real_u1","ties")],
        f=lab.load(x["F1"]/"catalog.json"),cases=lab.read(x["F1"]/"cases.csv"),
        fixture=dict(movies=catalog,seen={"1":sorted(seen[1])}),guest=guest(a.full),
        sqlite=meta["D1"]["sqlite"],db=lab.read(x["D1"]/"summary.csv"),
        writes=meta["D1"]["params"],tx=[r for r in tx if r["trial"]=="1" and r["journal"]=="WAL"],
        splits=lab.load(x["M1"]/"splits.json"))
    if a.full:
        snap["windows"]=windows.verify(x["F1"])
        snap["server"]=windows.historical()
        snap["evidence"]=windows.HISTORY_SHA
        a.checks["windows_archive"]=snap["windows"]["digest"]
        lab.require(len(snap["f"]["movies"])==len(snap["guest"]["titles"]),"影片目录缺失")
    target=out/"snapshot.js"
    target.write_text("window.MOVIE_LAB="+json.dumps(snap,ensure_ascii=False,allow_nan=False,
                      separators=(",",":")).replace("<","\\u003c")+";\n",encoding="utf8")
    lab.save(out/"raw.csv",source)
    lab.save(out/"summary.csv",[dict(inputs=len(source),rows=sum(r["rows"] for r in source),
        metrics=len(metrics),cases=len(snap["cases"]),steps=len(snap["trace"]),bytes=target.stat().st_size)])
    a.checks.update(input_chain="PASS",snapshot=lab.sha(target),historical_sql=snap.get("evidence","SKIP"))
    return dict(format=3,neighbors=10,guest="frozen item neighbors, transient adaptive weights",
                labels="mock only in smoke",counts="rows in upstream summary files")


if __name__=="__main__":
    lab.run("W",main)
