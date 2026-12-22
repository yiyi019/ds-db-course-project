"""复算 C11 优化前后的两批计时。运行 python -B tests/compare_performance.py。
目录中 bench.csv、repeat.csv 为优化后两轮，before/ 中为优化前两轮。
默认输出 CSV 到标准输出，使用 --output 只写入一个尚不存在的文件。
"""
import argparse
import csv
from pathlib import Path
from statistics import median,quantiles
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from benchmarks import SIZES,LOADS,STORES,OPERATIONS,summarize


def load(path):
    with tempfile.TemporaryDirectory() as tmp:
        summarize(path,Path(tmp))
    with path.open(encoding='utf8',newline='') as f:
        return {(int(r['n']),r['workload'],r['store'],int(r['trial'])):r for r in csv.DictReader(f)}


def check(reference,batch):
    if reference.keys()!=batch.keys():
        raise ValueError('两批实验的规模、负载、结构或轮次不一致')
    for key,r in reference.items():
        got = batch[key]
        for column in r.keys() | got.keys():
            if not column.endswith('_ms') and r.get(column)!=got.get(column):
                raise ValueError(f'{key} 的 {column} 不一致')


def elapsed(row,operation):
    # 每轮先相加再取中位数。单列建表时间，不计入操作总耗时。
    if operation=='total':
        return sum(float(row[name+'_ms']) for name in OPERATIONS if name!='build')
    return float(row[operation+'_ms'])


def iqr(values):
    q1,_,q3 = quantiles(values,n=4,method='inclusive')
    return q3-q1


def compare(folder):
    before,after = ([load(path/name) for name in ('bench.csv','repeat.csv')]
                    for path in (folder/'before',folder))
    for batch in (before[1],*after):
        check(before[0],batch)
    result = []
    for n in SIZES:
        for mode in LOADS:
            for store in STORES:
                keys = [(n,mode,store,trial) for trial in range(1,11)]
                for op in (*OPERATIONS,'total'):
                    def times(batch):
                        return [elapsed(batch[k],op) for k in keys]
                    b1,b2,a1,a2 = [times(batch) for batch in (*before,*after)]
                    b,a = b1+b2,a1+a2
                    old,new = median(b),median(a)
                    result.append(dict(n=n,workload=mode,store=store,operation=op,
                        trials_per_version=len(b),bytes=int(before[0][keys[0]]['bytes']),
                        before_ms=round(old,7),after_ms=round(new,7),
                        reduction_pct=round(100*(old-new)/old,3),speedup=round(old/new,4),
                        before_iqr_ms=round(iqr(b),7),after_iqr_ms=round(iqr(a),7),
                        first_before_ms=round(median(b1),7),first_after_ms=round(median(a1),7),
                        repeat_before_ms=round(median(b2),7),repeat_after_ms=round(median(a2),7),
                        faster_in_both=median(a1)<median(b1) and median(a2)<median(b2)))
    return result


def write(stream,rows):
    writer = csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path,nargs='?',default=ROOT/'results_c11_optimized')
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    rows = compare(args.folder)
    if args.output:
        with args.output.open('x',encoding='utf8',newline='') as f:
            write(f,rows)
    else:
        write(sys.stdout,rows)
