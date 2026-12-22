"""第二阶段四种结构的基准统计。只比较同一规模、同一负载内的校验和。"""
import csv
import math
from collections import defaultdict
from statistics import mean, median, quantiles

from prepare import save

STORES = ('array', 'sorted', 'hash', 'indexed')
SIZES = (10000, 50000, 100000)
LOADS = ('independent', 'mixed')
OPERATIONS = ('build', 'lookup', 'filter', 'update', 'top')
HASH_FIELDS = ('buckets', 'occupied', 'collisions', 'max_chain', 'load_factor', 'mean_probes')


def aggregate(raw):
    groups = defaultdict(list)
    checksums = {}
    crossings = {}
    sizes = {}
    chains = {}
    for row in raw:
        n, store, mode = int(row['n']), row['store'], row['workload']
        if n not in SIZES or store not in STORES or mode not in LOADS:
            raise ValueError(f'未知基准组合 {(n,store,mode)}')
        groups[n,store,mode].append(row)
        checksum = int(row['checksum'])
        if checksums.setdefault((n,mode), checksum) != checksum:
            raise ValueError(f'{n} {mode} 结果校验和不一致')
        changes = int(row['crossings'])
        if not 0 < changes <= 50000 or crossings.setdefault(n, changes) != changes:
            raise ValueError('跨阈值修改次数不一致')
        size = int(row['bytes'])
        if size <= 0 or sizes.setdefault((n,store), size) != size:
            raise ValueError('同一结构的空间统计不一致')
        if store in ('hash', 'indexed'):
            stats = tuple(row[field] for field in HASH_FIELDS)
            if int(stats[1])+int(stats[2]) != n or chains.setdefault(n,stats) != stats:
                raise ValueError('桶分布与联合键索引不一致')

    records = []
    for n in SIZES:
        for mode in LOADS:
            for store in STORES:
                rows = groups[n,store,mode]
                if sorted(int(r['trial']) for r in rows) != list(range(1,11)):
                    raise ValueError(f'{n} {mode} {store} 缺轮次或轮次重复')
                for op in OPERATIONS:
                    counts = {1 if op=='build' else int(r[op+'_count']) for r in rows}
                    expected = dict(build=1,lookup=50000,filter=100,update=50000,top=50)[op]
                    if counts != {expected}:
                        raise ValueError(f'{op} 操作数量不符合实验设定')
                    times = [float(r[op+'_ms']) for r in rows]
                    if any(not math.isfinite(t) or t <= 0 for t in times):
                        raise ValueError(f'{op} 耗时无效')
                    q1, _, q3 = quantiles(times, n=4, method='inclusive')
                    records.append((n,mode,store,op,expected,len(rows),median(times),q3-q1,
                                    mean(times)*1000/expected,sizes[n,store],crossings[n]))
    return records,chains


def medians(records):
    times, memory = {},{}
    for n,mode,store,op,_,_,ms,_,_,size,_ in records:
        times[n,mode,store,op] = ms
        memory[n,store] = size
    return {mode:[(n,store,*(times[n,mode,store,op] for op in OPERATIONS),memory[n,store])
                  for n in SIZES for store in STORES] for mode in LOADS}


def summarize(path, output):
    with path.open(encoding='utf8',newline='') as f:
        rows = list(csv.DictReader(f))
    records,chains = aggregate(rows)
    save(output/'bench_summary.csv',
         'n,workload,store,operation,count,trials,median_ms,iqr_ms,mean_us_per_op,bytes,crossings',records)
    save(output/'hash_stats.csv','n,store,'+','.join(HASH_FIELDS),
         [(n,store,*chains[n]) for n in SIZES for store in ('hash','indexed')])
    return len(rows)
