"""M1: entity-aware tuning, split sensitivity and temporally ordered holdouts."""
from contextlib import ExitStack
from statistics import mean
from time import perf_counter
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from evaluation.protocol import (dataset, protocols, model_for, random_split, fingerprint,
                                 Report, SEEDS, KS)
from model import METHODS, POPULAR, IUF
from stage2 import GRID, score, holdout, select, SPLITS
from integrity import verify_batch


def validate(ds, data, shape, aliases, full):
    grid = GRID if full else (1,3,10)
    baseline = {}
    if full and ds=="ua":
        outputs=lab.load(lab.HISTORICAL/"verification.json")["outputs"]
        for f in ("stage2/validation.csv","stage2/selection.json","stage2/metrics.csv"):
            lab.require(lab.sha(lab.HISTORICAL/f)==outputs[f],f)
        for row in lab.read(lab.HISTORICAL/"stage2/validation.csv"):
            baseline[row["method"],int(row["L"])]=float(row["recall"])
    raw, plans, rows = [], [], []
    options = [(False,42)]+[(True,seed) for seed in SEEDS]
    for fixed,seed in options:
        train,val = random_split(data[ds+".base"],seed,fixed)
        model = model_for(train,shape,aliases)
        truth = holdout(val,shape[0])
        split_id = fingerprint(train,val)
        if baseline and not fixed:
            original=model_for(train,shape,{})
            for (method,L),recall in baseline.items():
                old,*_=score(original,method,L,truth,len(val))
                lab.require(abs(old["recall"]-recall)<1e-12,"未能复现原验证集")
        name = "leave10" if fixed else "ratio20"
        batch = []
        for method in METHODS[1:]:
            for L in grid:
                stats,*_ = score(model,method,L,truth,len(val))
                previous = baseline.get((method,L)) if not fixed else None
                batch.append(dict(dataset=ds,split=name,seed=seed,split_sha=split_id,**stats,
                                  old_recall=previous,change=stats["recall"]-previous if previous is not None else None))
        plan = {m:select(batch,m,grid) for m in METHODS[1:]}
        plans.append(dict(dataset=ds,split=name,seed=seed,**plan))
        print(name,seed,plan,flush=True)
        if fixed:
            rows.extend(batch)
        raw.extend(batch)
    avg = [dict(dataset=ds,method=m,L=L,**{k:mean(row[k] for row in rows
           if row["method"]==m and row["L"]==L) for k in ("recall","precision","ndcg","coverage")})
           for m in METHODS[1:] for L in grid]
    choice = {m:select(avg,m,grid) for m in METHODS[1:]}
    return dict(ratio={m:plans[0][m] for m in METHODS[1:]}, repeated=choice), raw, plans, avg


def main(a,out,work):
    """M1. 仅在各自 base 上验证。时间对照继续使用预先固定的 L=10。"""
    lab.require(not a.inputs,"M1 无上游参数")
    data,shape,aliases,genres = dataset(a.full)
    chosen,raw,plans,means = {},[],[],[]
    for ds in SPLITS:
        chosen[ds],records,choices,avg = validate(ds,data,shape,aliases,a.full)
        raw.extend(records)
        plans.extend(choices)
        means.extend(avg)
    lab.save(out/"raw.csv",raw)
    lab.save(out/"choices.csv",plans)
    lab.save(out/"validation_means.csv",means)
    lab.dump(out/"frozen.json",dict(grid=GRID if a.full else (1,3,10),fixed=10,datasets=chosen,
                                    rule="mean recall, mean precision, smaller L"))
    timings = []
    with ExitStack() as stack:
        report=Report(out,genres,stack)
        for ds,split in protocols(data).items():
            model=model_for(split[0],shape,aliases)
            report.bind(ds,model,split)
            # The first entry is the per-user reference for every comparison.
            cache={}
            for method in (IUF,POPULAR,METHODS[1],METHODS[3]):
                params = {"fixed10":0 if method==POPULAR else 10}
                if ds in ("ua","ub"):
                    params.update(selected=chosen[ds]["ratio"].get(method,0),
                                  repeated=chosen[ds]["repeated"].get(method,0))
                for profile,L in params.items():
                    if (method,L) not in cache:
                        t=perf_counter()
                        cache[method,L] = model.recommend(method,L,max(KS))
                        timings.append(dict(dataset=ds,method=method,L=L,elapsed_s=perf_counter()-t))
                    report.evaluate(method,profile,*cache[method,L])
            print(ds,report.splits[ds],flush=True)
        report.close()
    if a.full:
        for ds,drop in (("ua",36),("ub",28)):
            lab.require(report.splits[ds]["unreachable"]==drop,ds+" 别名")
        lookup={(r["dataset"],r["profile"],r["method"]):r for r in report.summary
                if r["group"]=="all" and r["k"]==10 and r["truth"]=="original"}
        source=lab.CURRENT/"stage2"
        verify_batch(source,required=True)
        for old in lab.read(source/"metrics.csv"):
            if old["method"] not in METHODS:
                continue
            r=lookup[old["dataset"],old["profile"],old["method"]]
            for k in ("hits","precision","recall","ndcg","coverage"):
                lab.require(abs(r[k]-float(old[k]))<1e-10, f"{k} differed {r}")
    lab.save(out/"timings.csv",timings)
    a.checks.update(rankings="PASS", aliases="PASS",official_rows=16 if a.full else 0,
                    original_validation_rows=34 if a.full else 0,
                    pair_reference="ItemCF-IUF L10",paired_resamples=2000)
    return dict(seeds=SEEDS,k=KS,L=chosen,time_rule="all boundary ties to test",
                genre="1-cosine, known only",novelty="-log2((votes+1)/(sum votes+M))")


if __name__=="__main__":
    lab.run("M1",main)
