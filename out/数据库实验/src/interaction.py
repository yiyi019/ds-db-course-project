"""全量重算与交互缓存的逐项对照，计时不含文件读取和终端打印。"""
import csv
import json
import math
from statistics import median
from time import perf_counter_ns

from console import RatingSession, neighbors
from prepare import model_source
from stage2 import split_plan
from model import Recommender, METHODS, EASE, ITEM, POPULAR, DEFAULT_WEIGHTS

USERS = (1,42,943)
STEPS = (None,(1,1,4),(1,1,2),(1,1,3),(1,2,5),'reset')


def compare(got, expected, label):
    if len(got)!=len(expected):
        raise ValueError(f'{label} 榜单长度不同')
    for rank,((m,v),(film,score)) in enumerate(zip(got,expected),1):
        if m!=film or not math.isclose(v,score,rel_tol=1e-9,abs_tol=1e-12):
            raise ValueError(f'{label} 第 {rank} 名不一致 {m,v} / {film,score}')


def apply(scores, session, original, step):
    if step=='reset':
        scores.clear()
        scores.update(original)
        session.reset()
    elif step:
        u,m,r = step
        scores[u,m] = r
        session.edit(u,m,r)


def old_history(scores,u):
    return [(m,r) for (uid,m),r in sorted(scores.items()) if uid==u]


def validate(original, L, source):
    scores = original.copy()
    session = RatingSession(original)
    methods = [(ITEM,L)]
    methods += [(m,neighbors(m,'selected',source) if m!=POPULAR else 0) for m in METHODS]
    params = split_plan(json.loads((model_source(source)/'selection.json').read_bytes()),'ua')['profiles']['selected']
    if EASE in params:
        methods.append((EASE,params[EASE]))
    checks = 0
    for step in STEPS:
        apply(scores,session,original,step)
        for u in USERS:
            if session.history(u)!=old_history(scores,u):
                raise ValueError(f'用户 {u} 的历史记录不一致')
        ref = Recommender((u,m,r) for (u,m),r in scores.items())
        for method,L in methods:
            full,_ = ref.recommend_at(method,L,weights=session.weights)
            for u in range(1,944):
                compare(session.recommend(u,method,L),full[u-1],(step,method,L,u))
                checks += 1
    return checks


def benchmark(folder, rounds=5, *, source=None):
    with (folder/'ratings.csv').open(encoding='utf8') as f:
        original = {(int(r['user_id']),int(r['movie_id'])):int(r['rating']) for r in csv.DictReader(f)}
    L = (split_plan(json.loads((source/'selection.json').read_bytes()),'ua')['original_itemcf']
         if source else neighbors(ITEM,'baseline'))
    checks = validate(original,L,source)
    timings = {name:[] for name in ('history','warm_top10','edit_and_reset')}
    def measure(name,cached):
        session = RatingSession(original)
        scores = original.copy()
        if cached and name=='warm_top10':
            session.recommend(1,ITEM,L)
        def top(u):
            if cached:
                return session.recommend(u,ITEM,L)
            ref = Recommender((a,b,r) for (a,b),r in scores.items())
            return ref.recommend(ITEM,L,weights=session.weights)[0][u-1]
        start = perf_counter_ns()
        if name=='history':
            for u in USERS:
                session.history(u) if cached else old_history(scores,u)
        elif name=='warm_top10':
            for u in USERS:
                top(u)
        else:
            for step in STEPS:
                if cached:
                    if step=='reset':
                        session.reset()
                    elif step:
                        session.edit(*step)
                elif step=='reset':
                    scores = original.copy()
                elif step:
                    scores[step[:2]] = step[2]
                top(1)
        return (perf_counter_ns()-start)/1e6

    for i in range(rounds):
        for name,runs in timings.items():
            pair = {}
            for cached in ((True,False) if i%2 else (False,True)):
                pair['cached' if cached else 'full'] = measure(name,cached)
            runs.append(pair)
    return dict(users=943,states=STEPS,lists_checked=checks,benchmark_method=ITEM,L=L,weights=DEFAULT_WEIGHTS,
                query_users=USERS,rounds=rounds,unit='ms/sequence',samples=timings,
                medians={name:{key:median(s[key] for s in runs) for key in ('full','cached')}
                         for name,runs in timings.items()})
