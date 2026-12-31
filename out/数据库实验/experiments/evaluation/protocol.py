"""Shared holdouts, metrics and paired user statistics for M1 and M2."""
import csv
import gzip
import random
from collections import defaultdict
from contextlib import ExitStack
from statistics import mean

import numpy as np
import labcore as lab
from model import Recommender, ranking_metrics

SEEDS = (42, 43, 44)
KS = (5, 10, 20)


def grouped(rows):
    groups = defaultdict(list)
    for r in sorted(rows):
        groups[r[0]].append(r)
    return groups


def random_split(rows, seed=42, fixed=False):
    rng = random.Random(seed)
    test = set()
    for rr in grouped(rows).values():
        n = min(10, len(rr)-1) if fixed else round(len(rr)*.2)
        test.update(rng.sample(rr, n))
    return [r for r in rows if r not in test], sorted(test)


def time_split(rows, personal):
    train, test, ties = [], [], 0
    sets = grouped(rows).values() if personal else [rows]
    for rr in sets:
        timestamps = sorted(r[3] for r in rr)
        i = max(0,len(rr)-10) if personal else len(rr)*4//5
        threshold = timestamps[i]
        ties += int(i>0 and timestamps[i-1]==threshold)
        for r in rr:
            (train if r[3]<threshold else test).append(r)
    return train, test, ties


def dataset(full):
    if full:
        d = lab.data()
        genres = np.array([[int(v) for v in item[6:]] for item in d["items"]],dtype=float)
        return d, (943,1682), lab.prepare.MOVIE_ALIASES, genres
    rows = [(u,(3*u+i)%48+1,(i*u+i+u)%5+1,100*u+i//3) for u in range(1,17) for i in range(23)]
    d = {"u.data":rows}
    for name,seed in zip(("ua","ub"),SEEDS):
        d[name+".base"], d[name+".test"] = random_split(rows,seed,True)
    return d, (16,48), {48:47}, np.eye(5)[np.arange(48)%5]


def protocols(data):
    return {"ua":(data["ua.base"],data["ua.test"],0),
            "ub":(data["ub.base"],data["ub.test"],0),
            "personal":time_split(data["u.data"],True),
            "global":time_split(data["u.data"],False)}


def fingerprint(train,test):
    return lab.key([sorted(train),sorted(test)])


def model_for(train,shape,aliases):
    return Recommender((row[:3] for row in train),shape=shape,aliases=aliases)


def labels(model, test):
    truth = defaultdict(set)
    dropped = []
    for u,m,r,t in test:
        lab.require(not model.seen[u-1,m-1],"训练测试键重叠")
        relevant = truth[u]
        if r>=4:
            relevant.add(m)
            if model.entity[m-1] in model.seen_entities[u-1]:
                dropped.append(dict(user=u,movie=m,reason="already_rated_alias"))
    result = {}
    for u,rr in truth.items():
        ent = lambda m:model.entity[m-1]
        good = {m for m in rr if ent(m) not in model.seen_entities[u-1]}
        result[u] = dict(original=rr, reachable=good, entity={ent(m) for m in good})
    return result,dropped


def genre_distances(genres):
    norm = np.linalg.norm(genres,axis=1)
    unit = genres/np.maximum(1,norm[:,None])
    result = 1-unit@unit.T
    result[norm==0,:] = np.nan
    result[:,norm==0] = np.nan
    return result


def paired(a,b):
    lab.require(a.keys()==b.keys() and a,"配对人群不同或为空")
    d = np.array([a[u]-b[u] for u in sorted(a)])
    rng = np.random.default_rng(42)
    means = np.concatenate([rng.choice(d,(100,len(d))).mean(axis=1) for _ in range(20)])
    lo,hi = np.quantile(means,[.025,.975])
    return dict(n=len(d),delta=float(d.mean()),lo=float(lo),hi=float(hi),
                wins=int((d>0).sum()),losses=int((d<0).sum()),ties=int((d==0).sum()))


class Report:
    """Store a single top-20 stream. Metrics at smaller K are prefix reductions."""
    def __init__(self,out,genres,stack:ExitStack):
        self.out = out
        self.distance = genre_distances(genres)
        self.summary, self.splits, self.excluded = [],{},[]
        self.pairs, self.refs, self.examples = [],{},[]
        self.people = self.writer(stack,"users","dataset,profile,method,seed,user,group,k,truth,relevant,hits,precision,recall,ndcg,pads")
        self.ranks = self.writer(stack,"rankings","dataset,profile,method,seed,user,rank,movie,score,pad")

    def writer(self,stack,name,header):
        f = stack.enter_context(gzip.open(self.out/(name+".csv.gz"),"wt",encoding="utf8",newline="",compresslevel=2))
        w = csv.writer(f)
        w.writerow(header.split(","))
        return w

    def bind(self,ds,model,split):
        train,test,ties = split
        self.ds,self.model = ds,model
        self.truth,drop = labels(model,test)
        self.excluded.extend(dict(dataset=ds,**r) for r in drop)
        self.groups = {u:("warm" if model.seen[u-1].any() else "cold") for u in self.truth}
        self.splits[ds] = dict(sha=fingerprint(train,test),train=len(train),test=len(test),
                               users=len(self.truth),ties=ties,unreachable=len(drop),
                               cold=list(self.groups.values()).count("cold"))
        self.novel = -np.log2((model.votes+1)/(model.votes.sum()+len(model.votes)))

    def evaluate(self,method,profile,lists,pads,seed=0):
        model,ds = self.model,self.ds
        key = (ds,profile,method,seed)
        scores = {}
        buckets = defaultdict(list)
        for u,truth in self.truth.items():
            items = lists[u-1]
            ids = [m for m,_ in items]
            entities = [model.entity[m-1] for m in ids]
            seen = model.seen_entities[u-1]
            lab.require(len(ids)==min(20,model.entity_count-len(seen))==len(set(entities))
                        and seen.isdisjoint(entities),f"榜单不合法 {ds} {u}")
            boundary = len(ids)-pads[u-1]
            for rank,(m,v) in enumerate(items,1):
                self.ranks.writerow((*key,u,rank,m,v,int(rank>boundary)))
            for k in KS:
                chosen = ids[:k]
                ix = np.array(chosen,dtype=int)-1
                sub = self.distance[np.ix_(ix,ix)]
                tri = sub[np.triu_indices(len(ix),1)]
                ild = float(np.nanmean(tri)) if np.isfinite(tri).any() else None
                popularity = float(model.votes[ix].mean()) if len(ix) else None
                novelty = float(self.novel[ix].mean()) if len(ix) else None
                pad = max(0,len(ix)-boundary)
                for rule,relevant in truth.items():
                    if rule=="entity":
                        ranked = [(e,0) for e in entities[:k]]
                        covered = entities[:k]
                    else:
                        ranked,covered = items[:k],chosen
                    result = ranking_metrics(ranked,relevant,k) if relevant else (0,None,None,None)
                    self.people.writerow((*key,u,self.groups[u],k,rule,len(relevant),*result,pad))
                    if k==10 and rule=="original" and relevant:
                        scores[u] = result[2]
                    record = (result,covered,pad,popularity,novelty,ild)
                    for group in ("all",self.groups[u]):
                        buckets[group,k,rule].append(record)
        for (group,k,rule),records in buckets.items():
            valid = [r[0] for r in records if r[0][1] is not None]
            n = len(records)
            cover = len({x for r in records for x in r[1]})
            base = model.entity_count if rule=="entity" else len(model.entity)
            def avg(i):
                v = [r[i] for r in records if r[i] is not None]
                return mean(v) if v else None
            self.summary.append(dict(dataset=ds,profile=profile,method=method,seed=seed,
                group=group,k=k,truth=rule,served=n,valid=len(valid),hits=sum(r[0] for r in valid),
                precision=mean(r[1] for r in valid) if valid else None,
                recall=mean(r[2] for r in valid) if valid else None,
                ndcg=mean(r[3] for r in valid) if valid else None,
                hr=mean(r[0]>0 for r in valid) if valid else None,covered=cover,
                denominator=base,coverage=cover/base,pads=sum(r[2] for r in records),
                pad_rate=sum(r[2] for r in records)/max(1,sum(len(r[1]) for r in records)),
                popularity=avg(3),novelty=avg(4),diversity=avg(5)))
        if ds not in self.refs:
            self.refs[ds]=scores
        elif scores:
            ref=self.refs[ds]
            result=paired(scores,ref)
            self.pairs.append(dict(dataset=ds,profile=profile,method=method,seed=seed,**result))
            u = (min if result["delta"]>=0 else max)(scores,key=lambda u:scores[u]-ref[u])
            self.examples.append(dict(dataset=ds,profile=profile,method=method,seed=seed,
                                      user=u,recall=scores[u],reference=ref[u]))
        return scores

    def close(self):
        lab.save(self.out/"summary.csv",self.summary)
        lab.save(self.out/"paired.csv",self.pairs)
        lab.save(self.out/"cases.csv",self.examples)
        lab.dump(self.out/"splits.json",self.splits)
        lab.dump(self.out/"excluded.json",self.excluded)
