"""在 ua / ub 的训练集上验证贡献和重训稳定性，测试集评分不参与扰动。"""
import argparse
import csv
import gzip
import random
import sys
from pathlib import Path
from statistics import mean

import numpy as np

import labcore as lab
import prepare
from integrity import verify_batch
from model import EASE, EASE_REG, FORMAL_METHODS, POPULAR, WEIGHTED, Recommender

K = 10
P = 0.9
SEEDS = (42, 43, 44)
PARAMS = {m: 0 if m == POPULAR else EASE_REG if m == EASE else 10 for m in FORMAL_METHODS}


def overlap(a, b, p=P):
    """两个等长的无重复实体榜单，RBO 使用有限前缀外推式。"""
    if not a or len(a)!=len(b) or len(set(a))!=len(a) or len(set(b))!=len(b) or not 0<p<1:
        raise ValueError('稳定性对照需要等长、非空、无重复的榜单和有效的 p')
    left, right, rbo = set(), set(), 0.
    for depth, (x,y) in enumerate(zip(a,b), 1):
        left.add(x)
        right.add(y)
        fraction = len(left & right)/depth
        rbo += (1-p)*fraction*p**(depth-1)
    return len(left & right)/len(left | right), rbo + fraction*p**len(a)


def matrix(model, method):
    if method==POPULAR:
        return None, None, None
    history = model.strength if method==WEIGHTED else model.fav
    coeff = model.coefficients(method,PARAMS[method])
    scores = history @ coeff
    # 保留负分以便在干预后重新判断哪些电影有正分。
    return history, coeff, scores


def ranked(model, scores, excluded):
    if scores is not None:
        scores = np.where(scores>1e-12,scores,0.)
    return model.rank_scores(scores,excluded,K)[0]


def keys(model, items):
    return [model.entity[m-1] for m,_ in items]


def interventions(model, method, lists, weights, coeff, scores, split):
    """只屏蔽单项预测输入。训练矩阵、其余权重和候选集合全部不变。"""
    for u,items in enumerate(lists):
        if not items or items[0][1]<=0:
            continue
        target, before = items[0]
        w = weights[u]
        active = np.flatnonzero(w)
        if len(active)<2:
            continue
        terms = w*coeff[:,target-1]
        lab.require(abs(terms.sum()-before)<1e-9, '贡献之和与原得分不一致')
        strongest = int(np.argmax(terms))
        lab.require(terms[strongest]>0, '找不到正贡献')
        rng = random.Random(42+u)
        other = int(rng.choice(active[active!=strongest]))
        record = dict(dataset=split,method=method,user_id=u+1,target=target,before=before)
        for label,index in [('key',strongest),('control',other)]:
            delta = w[index]*coeff[index]
            after = scores[u]-delta
            reranked = ranked(model,after[None,:],model.seen_entities[u:u+1])[0]
            rank = next((i for i,(m,_) in enumerate(reranked,1) if m==target),0)
            record.update({label+'_movie':index+1,label+'_contribution':float(terms[index]),
                           label+'_score':float(after[target-1]),label+'_rank':rank,
                           label+'_exit':int(rank==0),label+'_lost_first':int(rank!=1),
                           label+'_entity_exit':int(model.entity[target-1] not in keys(model,reranked))})
        yield record


def check_reference(source, split, base):
    verify_batch(source,required=True)
    checked = set()
    with (source/(split+'_recommendations.csv')).open(encoding='utf8') as stream:
        for row in csv.DictReader(stream):
            if row['profile']!='fixed10':
                continue
            method,u,rank = row['method'],int(row['user_id']),int(row['rank'])
            movie,score = base[method][u-1][rank-1]
            lab.require(movie==int(row['movie_id']) and abs(score-float(row['score']))<1e-9,
                        '原始榜单与五模型批次不一致')
            checked.add((method,u,rank))
    lab.require(len(checked)==5*943*K,'正式对照缺行')
    return len(checked)


def run(out,full):
    if full:
        data = lab.data()
        splits = {name:[r[:3] for r in data[name+'.base']] for name in ('ua','ub')}
        shape = (943,1682)
    else:
        splits = {'fixture':[(u,m,5 if (u+m)%4 else 2) for u in range(1,25)
                             for m in range(1,33) if (u+2*m)%7<3]}
        shape = (24,32)
    summary, effects, checks = [], [], {}
    with gzip.open(out/'per_user.csv.gz','wt',newline='',encoding='utf8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['dataset','method','drop_pct','seed','user_id','jaccard','rbo','before','after'])
        for name,rows in splits.items():
            original = Recommender(rows,shape)
            base = {}
            for method in FORMAL_METHODS:
                history,coeff,scores = matrix(original,method)
                base[method] = ranked(original,scores,original.seen_entities)
                if method!=POPULAR:
                    cases = list(interventions(original,method,base[method],history,coeff,scores,name))
                    lab.require(cases,'无可对照的个性化首位推荐')
                    effects.extend(cases)
                    fields = ['contribution','exit','lost_first','entity_exit']
                    summary.append(dict(dataset=name,method=method,paired_users=len(cases),
                        **{k:mean(r[k] for r in cases) for k in
                           (t+'_'+f for t in ('key','control') for f in fields)}))
            checks[name] = check_reference(prepare.FIVE_BATCH/'stage2',name,base) if full else 0
            for seed in SEEDS if full else (42,):
                indices = list(range(len(rows)))
                random.Random(seed).shuffle(indices)
                for pct in (5,10) if full else (5,):
                    removed = set(indices[:round(len(indices)*pct/100)])
                    model = Recommender((r for i,r in enumerate(rows) if i not in removed),shape)
                    for method in FORMAL_METHODS:
                        modified = ranked(model,matrix(model,method)[2],original.seen_entities)
                        values = []
                        for u,(first,second) in enumerate(zip(base[method],modified,strict=True)):
                            a,b = keys(original,first),keys(original,second)
                            lab.require(len(a)==K and not set(b)&original.seen_entities[u], '扰动后有已评实体')
                            j,r = overlap(a,b)
                            writer.writerow([name,method,pct,seed,u+1,j,r,' '.join(map(str,a)),' '.join(map(str,b))])
                            values.append((j,r))
                        yield dict(dataset=name,method=method,drop_pct=pct,seed=seed,
                                   dropped=len(removed),users=len(values),jaccard=mean(t[0] for t in values),
                                   rbo=mean(t[1] for t in values))
    lab.save(out/'counterfactual.csv',effects)
    lab.save(out/'counterfactual_summary.csv',summary)
    lab.dump(out/'checks.json',dict(matched_reference_slots=checks,paired_cases=len(effects),
                                   contribution_tolerance=1e-9,seen_entity_violations=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=('smoke','full'),default='smoke')
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    target = args.output or prepare.new_output('explanations')
    full = args.mode=='full'
    with prepare.staged_output(target) as work:
        out = work/'results'
        raw = list(run(out,full))
        lab.save(out/'raw.csv',raw)
        summary = []
        for dataset,method,pct in sorted({(r['dataset'],r['method'],r['drop_pct']) for r in raw}):
            group = [r for r in raw if (r['dataset'],r['method'],r['drop_pct'])==(dataset,method,pct)]
            summary.append(dict(dataset=dataset,method=method,drop_pct=pct,seeds=len(group),
                                jaccard=mean(r['jaccard'] for r in group),rbo=mean(r['rbo'] for r in group)))
        lab.save(out/'summary.csv',summary)
        lab.dump(out/'run.json',dict(status='PASS',mode=args.mode,params=PARAMS,k=K,rbo_p=P,
            seeds=SEEDS if full else [42],data=prepare.SHA if full else 'fixture',
            control='one uniformly sampled other nonzero history weight, seed 42 + zero-based user',
            intervention='remove one contribution, freeze fit, weights and exclusions; rank 0 means outside top K',
            stability='refit after deleting 5% / 10% of training rows, freeze original seen entities',
            python=sys.version.split()[0],numpy=np.__version__,
            sources={p.relative_to(lab.ROOT).as_posix():lab.source_sha(p) for p in
                     (Path(__file__).resolve(),lab.EXP/'labcore.py',lab.ROOT/'src/model.py',lab.ROOT/'src/prepare.py')}))
        lab.dump(out/'manifest.json',{p.name:lab.sha(p) for p in out.iterdir() if p.is_file()})
    print('PASS',target)


if __name__=='__main__':
    main()
