"""Out-of-band model comparison on the exact M1 holdouts."""
import csv
import gzip
import statistics
from contextlib import ExitStack
from time import perf_counter
import numpy as np
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labcore as lab
from evaluation.protocol import (dataset, model_for, random_split, protocols,
                                 fingerprint, Report, SEEDS)
from model import IUF, evaluate, fit_ease as ease, EASE_GRID
from stage2 import holdout


def bpr(model, dim, epochs, seed):
    """One unobserved item per positive, simultaneous mini-batch SGD updates."""
    rng = np.random.default_rng(seed)
    nu,nm = model.fav.shape
    users = rng.normal(0,.08,(nu,dim))
    items = rng.normal(0,.08,(nm,dim))
    bias = np.zeros(nm)
    groups = np.array(model.entity)
    mask = np.array([[g in blocked for g in groups] for blocked in model.seen_entities])
    u0,i0 = np.nonzero(model.fav * (~mask.all(axis=1))[:,None])
    lr,wd = .04,.003
    for _ in range(epochs):
        order = rng.permutation(len(i0))
        uu,ii = u0[order],i0[order]
        jj = rng.integers(nm,size=len(ii))
        bad = mask[uu,jj]
        while bad.any():
            jj[bad] = rng.integers(nm,size=int(bad.sum()))
            bad = mask[uu,jj]
        for offset in range(0,len(ii),256):
            part = slice(offset,offset+256)
            u,i,j = uu[part],ii[part],jj[part]
            p,q,v = users[u],items[i],items[j]
            gap = (p*(q-v)).sum(axis=1)+bias[i]-bias[j]
            g = 1/(1+np.exp(np.clip(gap,-40,40)))
            grad = g[:,None]
            np.add.at(users,u,lr*(grad*(q-v)-wd*p))
            np.add.at(items,i,lr*(grad*p-wd*q))
            np.add.at(items,j,lr*(-grad*p-wd*v))
            np.add.at(bias,i,lr*(g-wd*bias[i]))
            np.add.at(bias,j,lr*(-g-wd*bias[j]))
    return users,items,bias


def rank(model,scores,k,positive):
    lab.require(scores.shape==model.seen.shape and np.isfinite(scores).all(),"分数矩阵无效")
    lists,pads = [],[]
    for u,row in enumerate(scores):
        blocked = model.seen_entities[u].copy()
        want = min(k,model.entity_count-len(blocked))
        items = []
        if model.fav[u].any() and want:
            for j in np.argsort(-row,kind="stable"):
                if positive and row[j]<=0:
                    break
                entity = model.entity[j]
                if entity not in blocked and model.votes[j]:
                    items.append((int(j)+1,float(row[j])))
                    blocked.add(entity)
                    if len(items)==want:
                        break
        pads.append(want-len(items))
        for j in model.pop:
            if len(items)==want:
                break
            if model.entity[j] not in blocked:
                blocked.add(model.entity[j])
                items.append((int(j)+1,0.))
        lists.append(items)
    return lists,pads


def predict(model,name,param,seed,k,epochs):
    start = perf_counter()
    if name=="EASE":
        weights = ease(model.fav,param)
        size = weights.nbytes
    else:
        factors,items,bias = bpr(model,param,epochs,seed)
        size = sum(x.nbytes for x in (factors,items,bias))
    mid = perf_counter()
    scores = model.fav@weights if name=="EASE" else factors@items.T+bias
    lists,pads = rank(model,scores,k,name=="EASE")
    return lists,pads,dict(method=name,param=param,seed=seed,train_s=mid-start,
                           predict_s=perf_counter()-mid,parameter_bytes=size)


def main(a,out,work):
    """M2. Requires an explicit matching M1 batch."""
    lab.require(set(a.inputs)=={"M1"},"--input 指定同模式 M1 批次")
    source=a.inputs["M1"]
    lab.require(lab.load(source/"run.json")["sources"]==lab.sources("M1"),"M1 代码版本不匹配")
    data,shape,aliases,genres=dataset(a.full)
    grid={"EASE":list(EASE_GRID),"BPR-MF":[8,16,32]}
    epochs=12 if a.full else 2
    validation,selected=[],{}
    for ds in ("ua","ub"):
        train,val=random_split(data[ds+".base"])
        model=model_for(train,shape,aliases)
        selected[ds]={}
        for name,options in grid.items():
            trials=[]
            for param in options:
                lists,pads,cost=predict(model,name,param,42,10,epochs)
                stats,_=evaluate(lists,holdout(val,shape[0]))
                trials.append(dict(dataset=ds,**cost,recall=stats[-1],precision=stats[-2]))
            selected[ds][name]=max(trials,key=lambda r:(r["recall"],r["precision"],-r["param"]))["param"]
            validation.extend(trials)
    config=dict(datasets=selected,temporal_fixed={"EASE":100,"BPR-MF":16},
                epochs=epochs,seeds=SEEDS,lr=.04,regularization=.003,batch=256)
    lab.dump(out/"frozen.json",config)
    lab.save(out/"validation.csv",validation)
    previous=lab.load(source/"splits.json")
    reference=default_reference(source)
    timed=[]
    with ExitStack() as stack:
        report=Report(out,genres,stack)
        for ds,split in protocols(data).items():
            lab.require(fingerprint(*split[:2])==previous[ds]["sha"],"M1 划分不匹配")
            model=model_for(split[0],shape,aliases)
            report.bind(ds,model,split)
            report.refs[ds]=reference[ds]
            params = selected.get(ds,config["temporal_fixed"])
            for name,param in params.items():
                for seed in ((0,) if name=="EASE" else SEEDS):
                    lists,pads,cost=predict(model,name,param,seed,20,epochs)
                    timed.append(dict(dataset=ds,**cost))
                    report.evaluate(name,"extension",lists,pads,seed)
                    print(ds,name,seed,"K10",round(report.pairs[-1]["delta"],5))
        report.close()
    totals=[]
    for ds in previous:
        rr=[r for r in report.summary if r["dataset"]==ds and r["group"]=="all"
            and r["k"]==10 and r["truth"]=="original" and r["method"]=="BPR-MF"]
        totals.append(dict(dataset=ds,recall_mean=statistics.mean(r["recall"] for r in rr),
                           recall_sd=statistics.stdev(r["recall"] for r in rr)))
    lab.save(out/"raw.csv",timed)
    lab.save(out/"seed_stats.csv",totals)
    a.checks.update(splits="PASS",reference="M1 fixed10 ItemCF-IUF",
                    finite="PASS",seen_and_duplicate="PASS")
    return config


def default_reference(source):
    result={}
    with gzip.open(source/"users.csv.gz","rt",encoding="utf8") as f:
        for r in csv.DictReader(f):
            if (r["truth"]=="original" and r["method"]==IUF and r["profile"]=="fixed10"
                    and r["k"]=="10" and r["recall"]):
                result.setdefault(r["dataset"],{})[int(r["user"])]=float(r["recall"])
    return result


if __name__=="__main__":
    lab.run("M2",main)
