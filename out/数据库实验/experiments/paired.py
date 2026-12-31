"""由正式批次生成网页配对统计。python -B experiments/paired.py [--check]

按用户配对，在每套测试划分内独立统计。区间仅反映给定模型与划分下的
用户抽样波动，不包括重新划分数据、训练或选择参数的不确定性。
"""
import argparse
import csv
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from integrity import verify_batch
from model import POPULAR, ITEM, IUF, WEIGHTED, EASE, FORMAL_METHODS
from prepare import model_source
from stage2 import BANDS

SAMPLES = 2000
SEED = 42
PAIRS = ((IUF, POPULAR), (WEIGHTED, POPULAR), (ITEM, POPULAR), (IUF, ITEM), (EASE, IUF))
PROFILES = ('fixed10', 'selected')
OUTPUT = ROOT / 'web' / 'paired.js'


def index_users(rows, dataset):
    """按方案、模型和用户编号索引，保留零正例用户供配对检查。"""
    tables = {(p, m): {} for p in PROFILES for m in FORMAL_METHODS}
    for row in rows:
        key = row['profile'], row['method']
        uid = int(row['user_id'])
        if row['dataset'] != dataset or key not in tables or uid in tables[key]:
            raise ValueError('逐用户记录的划分、方案或唯一性异常')
        history, relevant, hits = (int(row[k]) for k in ('history', 'relevant', 'hits'))
        if uid < 1 or history < 0 or not 0 <= hits <= relevant <= 10:
            raise ValueError('逐用户记录数值越界')
        tables[key][uid] = history, relevant, hits
    return tables


def summarize(delta):
    return dict(users=len(delta), better=int((delta > 0).sum()),
                equal=int((delta == 0).sum()), worse=int((delta < 0).sum()),
                delta=round(float(delta.mean()), 12) if len(delta) else None)


def compare(left, right):
    if left.keys() != right.keys():
        raise ValueError('两种模型的用户集合不同')
    history, delta = [], []
    for uid in sorted(left):
        size, relevant, hits = left[uid]
        if (size, relevant) != right[uid][:2]:
            raise ValueError(f'用户 {uid} 的训练历史长度或正例数不一致')
        if relevant:
            history.append(size)
            delta.append((hits - right[uid][2]) / relevant)
    if not delta:
        raise ValueError('没有可评估的用户')
    history, delta = np.array(history), np.array(delta)

    # 每次有放回抽取与有效用户数等量的差值，避免拆散同一用户的两条成绩。
    rng = np.random.default_rng(SEED)
    draws = rng.choice(delta, size=(SAMPLES, len(delta)), replace=True)
    lo, hi = np.percentile(draws.mean(axis=1), [2.5, 97.5])
    segments = []
    for low, high, label in BANDS:
        mask = history >= low
        if high is not None:
            mask &= history < high
        segments.append(dict(label=label, **summarize(delta[mask])))
    return dict(**summarize(delta), lo=round(float(lo), 12), hi=round(float(hi), 12),
                segments=segments)


def snapshot():
    source = model_source()
    verify_batch(source, required=True)
    groups = {}
    for dataset in ('ua', 'ub'):
        with (source / f'{dataset}_users.csv').open(encoding='utf8', newline='') as f:
            tables = index_users(csv.DictReader(f), dataset)
        for profile in PROFILES:
            groups[f'{dataset}_{profile}'] = [
                dict(method=method, base=base,
                     **compare(tables[profile, method], tables[profile, base]))
                for method, base in PAIRS
            ]
    return dict(batch=source.parent.name, samples=SAMPLES, seed=SEED, groups=groups)


def script(data):
    return 'window.movieLabPaired = ' + json.dumps(data, allow_nan=False) + ';\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='只核对网页统计，不写入文件')
    args = parser.parse_args()
    text = script(snapshot())
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text(encoding='utf8') != text:
            parser.error('网页统计与正式批次不一致，请运行 python -B experiments/paired.py')
    else:
        OUTPUT.write_text(text, encoding='utf8', newline='\n')
    print('PASS', OUTPUT)
