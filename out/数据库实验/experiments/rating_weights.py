"""离线对照实验。运行 python3 -B experiments/rating_weights.py [--output 新目录]。

固定普通 ItemCF 的高分共现、近邻、热门排序和评价标准，只改变历史评分的贡献。
不注册模型，不调参，不写数据库或更新正式批次。
"""
import argparse
from copy import copy
import csv
from pathlib import Path
import platform
from statistics import median
import sys
from time import perf_counter_ns
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from integrity import digest
from model import ITEM, Recommender
from prepare import SHA, new_output, prepare, staged_output, validate_split
from stage2 import K, holdout, score, write_json, write_rows

L = 10
STRATEGIES = {
    'binary': '4、5 分权重为 1，其他为 0',
    'raw': '使用原始 1～5 分，低分也产生正向贡献',
    'centered': '已评电影的评分减去个人训练集均分，未评为 0',
    'adaptive': '有高分时用 binary，否则用 centered。空历史或低分全相同时按热度补位',
}


def weights(ratings, strategy):
    if strategy == 'binary':
        return (ratings >= 4).astype(float)
    if strategy == 'raw':
        return ratings.astype(float)
    if strategy not in ('centered', 'adaptive'):
        raise ValueError(f'未知权重策略 {strategy}')
    seen = ratings > 0
    counts = seen.sum(axis=1, keepdims=True)
    means = ratings.sum(axis=1, keepdims=True) / np.maximum(counts, 1)
    centered = (ratings - means) * seen
    if strategy == 'centered':
        return centered
    likes = ratings >= 4
    return np.where(likes.any(axis=1, keepdims=True), likes, centered)


def partitions(folder, archive):
    """沿用 prepare 的随机种子和验证集，两个测试集分别使用各自的训练数据。"""
    with (folder/'ratings.csv').open(encoding='utf8', newline='') as f:
        reader = csv.reader(f)
        next(reader)
        rows = [tuple(map(int,row)) for row in reader]
    with (folder/'split.csv').open(encoding='utf8', newline='') as f:
        parts = {(int(r['user_id']), int(r['movie_id'])): r['part'] for r in csv.DictReader(f)}
    a,v,t = ([r for r in rows if parts[r[:2]] == p] for p in 'AVT')
    with zipfile.ZipFile(archive) as z:
        base,test = ([tuple(map(int,r.split())) for r in z.read('ml-100k/ub.'+suffix).splitlines()]
                     for suffix in ('base','test'))
    validate_split(rows,base,test,set(range(1,944)),label='ub')
    if {r[:2] for r in t}.intersection(r[:2] for r in test):
        raise ValueError('ua 与 ub 的测试记录重叠')
    return [('ua','V',a,v), ('ua','T',a+v,t), ('ub','T',base,test)]


def compare(train, test, shape=(943,1682)):
    """共用同一份相似度缓存。每种策略预热一次，再轮换顺序各测四次。"""
    base = Recommender((row[:3] for row in train), shape)
    ratings = np.zeros(shape, dtype=np.uint8)
    for u,m,r,_ in train:
        ratings[u-1,m-1] = r
    if any(base.seen[u-1,m-1] for u,m,_,_ in test):
        raise ValueError('训练与评价记录重叠')
    truth = holdout(test,shape[0])
    fixed = base.neighbors(False)
    results = {}
    samples = {key: [] for key in STRATEGIES}
    order = list(STRATEGIES)
    for iteration in range(len(order)+1):
        for key in order:
            # 仅替换副本的历史矩阵。不能用加权后的评分重新计算电影相似度。
            trial = copy(base)
            start = perf_counter_ns()
            trial.fav = weights(ratings,key)
            result = score(trial,ITEM,L,truth,len(test))
            elapsed = (perf_counter_ns()-start)/1e6
            if trial.neighbors(False) is not fixed:
                raise RuntimeError('实验中电影相似度发生变化')
            if not iteration:
                results[key] = result
            else:
                if result != results[key]:
                    raise RuntimeError(f'{key} 重复运行的排行或指标不一致')
                samples[key].append(elapsed)
        if iteration:
            order = order[1:]+order[:1]

    for key,(summary,lists,pads,details) in results.items():
        summary.update(median_ms=median(samples[key]))
        users = []
        for u,items in enumerate(lists,1):
            relevant,hits,p,r,ndcg = details.get(u,(0,0,None,None,None))
            n = int(base.seen[u-1].sum())
            users.append(dict(user_id=u,history=n,likes=int(base.fav[u-1].sum()),
                              train_mean=float(ratings[u-1].sum()/n) if n else None,
                              relevant=relevant,hits=hits,precision=p,recall=r,ndcg=ndcg,
                              personalized=len(items)-pads[u-1],fallback_slots=pads[u-1],
                              top10=' '.join(str(m) for m,_ in items)))
        yield key,summary,users,samples[key]


def run(destination):
    with staged_output(destination) as work:
        out,source = work/'results',work/'input'
        archive = prepare(source,offline=True)
        metrics,users,timings = [],[],[]
        for dataset,split,train,test in partitions(source/'data',archive):
            for strategy,stats,records,times in compare(train,test):
                tag = dict(dataset=dataset,split=split,strategy=strategy)
                metrics.append(dict(**tag,**stats))
                users.extend(dict(**tag,**row) for row in records)
                timings.extend(dict(**tag,round=i,ms=ms) for i,ms in enumerate(times,1))
                print(dataset,split,strategy,'hits',stats['hits'],'fallback',stats['fallback_slots'],
                      'median_ms',round(stats['median_ms'],2),flush=True)
        write_rows(out/'metrics.csv',metrics)
        write_rows(out/'users.csv',users)
        write_rows(out/'timings.csv',timings)
        summary = dict(dataset_sha256=SHA,seed=42,method=ITEM,L=L,K=K,positive_at=4,
                       python=platform.python_version(),numpy=np.__version__,strategies=STRATEGIES,
                       protocol='ua 验证用 A 训练、V 评价。ua 和 ub 测试各用对应的 base 训练、test 评价。',
                       evaluation='留出集无高分时个人精确率、召回率和 NDCG 留空，不计入均值。覆盖率和补位统计含所有用户。',
                       timing='每组预热一次，轮换四轮。毫秒数含权重计算、943 人推荐和指标计算，不含读盘及共用相似度构建。',
                       metrics=metrics,example_685=[r for r in users if r['user_id']==685],
                       source_sha256={p.relative_to(ROOT).as_posix():digest(p) for p in
                                      [Path(__file__).resolve(),ROOT/'src/prepare.py',
                                       ROOT/'src/model.py',ROOT/'src/stage2.py']},
                       output_sha256={p.name:digest(p) for p in sorted(out.glob('*.csv'))})
        write_json(out/'summary.json',summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,help='仅接受新目录，默认在 runs 下另建批次')
    args = parser.parse_args()
    target = args.output or new_output('rating_weights')
    try:
        run(target)
    except (OSError,ValueError,RuntimeError) as exc:
        parser.error(str(exc))
    print('PASS',target)
