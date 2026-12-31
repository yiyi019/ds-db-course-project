"""Read-only integration checks on explicit experiment batches."""
from collections import defaultdict
import csv
import gzip
import json
import math
import os
import re
import tempfile
import shutil
from statistics import median
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from lab_export import windows
from lab_export.run import TASKS, lineage, SITE_SNAPSHOT
from acceptance.browser import check
from db_index.run import seed_spec
from integrity import verify_batch
from model import FORMAL_METHODS, METHODS


def audit_release(root, methods):
    """正式、历史两套清单各自验证，不把独立实验的产物并入旧清单。"""
    manifest=lab.load(root/"verification.json")
    lab.require(manifest["batch"]==root.name and manifest["dataset_sha256"]==lab.prepare.SHA,
                "批次标识或数据集不匹配")
    outputs=manifest["outputs"]
    files={f.relative_to(root).as_posix() for f in root.rglob("*")
           if f.is_file() and f.name!=".DS_Store"}
    lab.require(files==set(outputs)|{"verification.json"},"发布文件与摘要清单不一致")
    for name,digest in outputs.items():
        path=root/name
        lab.require(not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
                    and lab.sha(path)==digest,name)
    stage=root/"stage2"
    meta=verify_batch(stage,required=True)
    lab.require(set(meta["models"])==set(methods),"发布批次模型集合不一致")
    audit=lab.load(root/"stage3/run.json")
    db=lab.load(root/"stage3/database.json")
    lab.require(audit["tasks"]["database"]["status"]=="PASS" and
                audit["inputs"]=={**meta["output_sha256"],"run.json":lab.sha(stage/"run.json")},
                "数据库回读来源与模型批次不一致")
    users=lab.load(stage/"clean.json")["users"]
    k=lab.load(stage/"selection.json")["K"]
    lab.require(db["batches"]==8 and db["model_results"]==db["batches"]*len(methods) and
                db["readback_rows"]==db["model_results"]*users*k and db["forbidden_seen"]==0,
                "数据库模型、回读行数或训练交集不符")
    return len(outputs)


def audit_releases():
    current=audit_release(lab.CURRENT,FORMAL_METHODS)
    historical=audit_release(lab.HISTORICAL,METHODS)
    verify_batch(lab.BASELINE,required=True)
    lab.require((lab.BASELINE/"data/c_top.csv").read_bytes()==
                (lab.CURRENT/"stage2/data/c_top.csv").read_bytes(),"基线热门榜与当前批次不符")
    return dict(official_batch=lab.CURRENT.name,official_files=current,
                historical_batch=lab.HISTORICAL.name,historical_files=historical,
                baseline=lab.input_path(lab.BASELINE))


def audit_index(folder):
    params=lab.load(folder/"run.json")["params"]
    expected=seed_spec(lab.CURRENT)
    lab.require(all(params.get(k)==v for k,v in expected.items()),"D1 未使用当前五模型固定方案")
    n=expected["seed_rows"]
    batches=params["batches"]
    initial=n*batches-(batches-1)*len(expected["methods"])*expected["k"]
    trials=[]
    for r in lab.read(folder/"raw.csv"):
        if r["op"]=="append":
            lab.require((int(r["initial"]),int(r["affected"]),int(r["rows_after"]))==
                        (initial,n,initial+n),"D1 追加行数不匹配")
            trials.append((r["variant"],int(r["trial"])))
    lab.require(params["trials"]==10 and sorted(trials)==[(v,t) for v in ("base","index") for t in range(1,11)],
                "D1 追加轮次缺失")
    return n


def audit_models(p):
    def key(r):
        return tuple(r[k] for k in ("dataset","method","profile","seed","k","truth"))
    totals=defaultdict(lambda:[0,0,0,0.,0])
    with gzip.open(p/"users.csv.gz","rt",encoding="utf8") as src:
        for r in csv.DictReader(src):
            t=totals[key(r)]
            t[0]+=1
            t[4]+=int(r["pads"])
            if int(r["relevant"]):
                t[1]+=1
                t[2]+=int(r["hits"])
                t[3]+=int(r["hits"])/int(r["relevant"])
    count=0
    for row in lab.read(p/"summary.csv"):
        if row["group"]!="all":
            continue
        a,b,c,d,e=totals.pop(key(row))
        lab.require((a,b,c,e)==tuple(int(row[k]) for k in ("served","valid","hits","pads")),key(row))
        lab.require(abs(d/b-float(row["recall"]))<1e-10 if b else not row["recall"],"召回复算失败")
        count+=1
    lab.require(not totals and count,"汇总缺行")
    return count


def audit_times(p,keys,field):
    def key(r):
        return tuple(r[k] for k in keys)
    groups=defaultdict(list)
    for row in lab.read(p/"raw.csv"):
        v=float(row[field])
        lab.require(v>=0 and math.isfinite(v),"无效时间")
        groups[key(row)].append(v)
    summary=lab.read(p/"summary.csv")
    for r in summary:
        values=groups.pop(key(r))
        lab.require(len(values)==int(r["trials"]) and abs(median(values)-float(r[field]))<1e-12,key(r))
    lab.require(not groups and summary,"分组不完整")
    return len(summary)


def damaged(path,work):
    tmp=work/("corrupt_"+path.name)
    shutil.copytree(path,tmp)
    with (tmp/"checks.json").open("ab") as fp:
        fp.write(b" ")
    try:
        lab.verify(tmp)
    except ValueError as exc:
        lab.require(str(exc)=="checks.json","非预期拒绝原因")
        return "REJECTED"
    raise ValueError("接受了损坏副本")


def audit_profiles(metrics):
    """逐个对照正式方案，防止选参结果与固定参数表混用。"""
    records={}
    for r in metrics:
        if r["truth"]!="original" or r["k"]!="10" or r["dataset"] not in ("ua","ub"):
            continue
        if r["method"] not in FORMAL_METHODS:
            continue
        key=r["dataset"],r["profile"],r["method"]
        lab.require(key not in records,"网页评估行重复")
        records[key]=r
    expected=lab.read(lab.CURRENT/"stage2/metrics.csv")
    for row in expected:
        # 每个划分的两套近邻方案共用一份 EASE 结果。
        profile="extension" if row["method"]=="EASE" else row["profile"]
        key=row["dataset"],profile,row["method"]
        r=records.get(key)
        lab.require(r and r.get("param",0)==int(row["lambda"] or row["L"]),f"网页参数不符 {key}")
        lab.require((r["served"],r["valid"],r["pads"])==
                    (row["total_users"],row["users"],row["fallback_slots"]) and
                    all(abs(float(r[k])-float(row[k]))<1e-10 for k in
                        ("precision","recall","ndcg","coverage","covered")),f"网页指标不符 {key}")
    lab.require(len(records)==18 and len(expected)==20,"网页评估方案不完整")
    return len(expected)


def web_audit(inputs):
    w=inputs["W"]
    summary=lab.read(w/"summary.csv")[0]
    rows=lab.read(w/"raw.csv")
    snap=(w/"snapshot.js").read_text(encoding="utf8").strip()
    lab.require(snap.startswith("window.MOVIE_LAB=") and snap.endswith(";"),"网页快照格式")
    obj=json.loads(snap.split("=",1)[1][:-1])
    lab.require(obj["sources"]==[dict(r,rows=int(r["rows"])) for r in rows],"网页数据来源")
    for r in rows:
        p=inputs[r["task"]]
        lab.require(r["manifest"]==lab.sha(p/"manifest.json") and r["batch"]==p.name,"网页批次不匹配")
    lab.require(len(rows)==int(summary["inputs"])==len(TASKS) and
        sum(int(r["rows"]) for r in rows)==int(summary["rows"]),"网页计数")
    for k in ("cases","metrics","trace"):
        lab.require(len(obj[k])==int(summary["steps" if k=="trace" else k]),k)
    lab.require(obj["cases"]==lab.read(inputs["F1"]/"cases.csv") and
                obj["heap"]==lab.load(inputs["C2"]/"heap.json"),"网页来源错配")
    lab.require(obj["writes"]==lab.load(inputs["D1"]/"run.json")["params"] and
                obj["db"]==lab.read(inputs["D1"]/"summary.csv"),"数据库网页来源错配")
    lab.require(obj["mode"]==lab.load(w/"run.json")["mode"],"网页模式不符")
    if obj["mode"]=="full":
        lab.require(obj["version"]==3,"网页数据版本不符")
        audit_profiles(obj["metrics"])
        lab.require(obj["windows"]==windows.verify(inputs["F1"]), "五模型真机数据错配")
        lab.require(obj["evidence"]==windows.HISTORY_SHA and obj["server"]==windows.historical(),
                    "四模型历史留档错配")
    return len(rows)


def main(a,out,work):
    """Verify M1 M2 C1 C2 F1 D1 D2 W, recalculate aggregates and reject modified copies."""
    x=a.inputs
    lab.require(set(x)==TASKS|{"W"},"需要显式指定 8 份不同的输入")
    lineage({k:x[k] for k in TASKS},a.mode)
    meta=lab.verify(x["W"],"W",a.mode)
    lab.require(set(meta["inputs"])==TASKS and all(meta["inputs"][t]["sha"]==lab.sha(x[t]/"manifest.json")
                                               for t in TASKS),"W 上游清单不匹配")
    lab.require(meta["sources"]==lab.sources("W"),"网页源码版本不匹配")
    stats={"C1":("n distribution load store","total_ms"),
           "C2":("source n algorithm k","select_ms"),"D1":("family op variant","total_ms"),
           "D2":("journal scenario phase session","elapsed_ms"),"F1":("scenario k variant","ms")}
    rows=[]
    for k,p in sorted(x.items()):
        if k in stats:
            keys,field=stats[k]
            count=audit_times(p,keys.split(),field)
        elif k in ("M1","M2"):
            field="recall/hits/pads"
            count=audit_models(p)
        else:
            field="lineage"
            count=web_audit(x)
        rows.append(dict(task=k,source=p.name,manifest=lab.sha(p/"manifest.json"),metric=field,
                         groups=count,result="PASS",tamper=damaged(p,work)))
    lab.save(out/"raw.csv",rows)
    lab.save(out/"summary.csv",[dict(verified=len(rows),recomputed=sum(r["groups"] for r in rows),
                 rejected=sum(r["tamper"]=="REJECTED" for r in rows))])
    a.checks.update(recomputed="PASS",tampering="PASS",web="SKIP: fixture mode",
                    windows="SKIP: fixture mode")
    if a.full:
        a.checks.update(audit_releases())
        a.checks.update(windows="PASS", windows_archive=windows.RECORD.name,
                        windows_sha256=windows.RECORD_SHA, windows_live_run=False,
                        windows_scope="stage3, 04 (6 plans), 05 (10 trials), 06 (two sessions), 07 (F1 case 2 only)")
        a.checks["index_seed_rows"]=audit_index(x["D1"])
        a.checks["web"]=check(x,out,work)
        a.checks["installed_snapshot_matches"]=lab.sha(x["W"]/"snapshot.js")==lab.sha(SITE_SNAPSHOT)
        if os.getenv("T1_LAB_REGRESSION"):
            log=Path(os.environ["T1_LAB_REGRESSION"]).read_text(encoding="utf8")
            verdicts=re.findall(r"^Ran (\d+ tests? in [0-9.]+s)\s*\n(OK[^\n]*|FAILED[^\n]*)$",log,re.M)
            lab.require(len(verdicts)==1 and verdicts[0][1]=="OK","未取得无跳过的测试报告")
            log=log.replace(str(lab.ROOT.parents[1]),".").replace(str(Path.home()),"~")
            temp=Path(tempfile.gettempdir())
            for candidate in (str(temp.resolve()),str(temp)):
                log=log.replace(candidate+os.sep,"<temp>/")
            log=re.sub(r"(?:/private)?/var/folders/[^/]+/[^/]+/T/","<temp>/",log)
            (out/"unittest.log").write_text(log,encoding="utf8")
            a.checks["regression"]=verdicts[0][0]
    return dict(scope="local",full_includes_browser=a.full,tests={p.name:lab.source_sha(p) for p in
                sorted((lab.ROOT/"tests").glob("*")) if p.suffix in (".py",".cjs")})


if __name__=="__main__":
    lab.run("Q",main)
