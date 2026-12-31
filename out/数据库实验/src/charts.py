"""按数据字段校验并绘图，CSV 行顺序不影响统计或标签。"""
import argparse
import csv
import hashlib
import json
import math
import statistics
import uuid
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter, FuncFormatter

import benchmarks
from integrity import verify_batch
from prepare import ROOT, POSTPROCESS, save, new_output, staged_output, result_source, model_source
from model import NEIGHBORS, METHODS, FORMAL_METHODS, EASE, EASE_GRID, POPULAR, WEIGHT_LABELS
from stage2 import GRID, validation_grids, row_param, methods_for, split_plan, INDEPENDENT

KEYS = ('lookup_ms', 'filter_ms', 'update_ms', 'top_ms', 'bytes')
LABELS = {'array':'顺序表', 'hash':'哈希表', 'sorted':'有序表', 'indexed':'用户索引',
          'Popular':'热门榜', 'IUF-Weighted':'IUF＋评分加权'}
COLORS = ['#19688D', '#D45730', '#15857A', '#905BA5', '#B48B2B']
STYLE = {
    'font.sans-serif': ['Microsoft YaHei', 'PingFang SC', 'Hiragino Sans GB',
                        'Noto Sans CJK SC', 'SimHei', 'DejaVu Sans'],
    'axes.spines.top': False, 'axes.spines.right': False,
    'axes.spines.left': False, 'axes.spines.bottom': False,
    'axes.unicode_minus': False, 'axes.titleweight': 'bold', 'font.size': 11,
    'text.color': '#102D43', 'axes.labelcolor': '#395869',
    'xtick.color': '#395869', 'ytick.color': '#395869',
}


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def ordered(keys, first):
    return [key for key in first if key in keys] + sorted(set(keys)-set(first))


def summarize(rows):
    """基线保留原始返回格式，新版按负载分别返回中位数。"""
    if rows and 'workload' in rows[0]:
        records,_ = benchmarks.aggregate(rows)
        return benchmarks.medians(records)
    groups = defaultdict(dict)
    checksums = defaultdict(set)
    for row in rows:
        n, store, trial = int(row['n']), row['store'], int(row['trial'])
        values = tuple(float(row[key]) for key in KEYS)
        if n <= 0 or not store or trial < 1 or any(not math.isfinite(x) or x <= 0 for x in values):
            raise ValueError(f'无效计时记录 {(n, store, trial)}')
        if trial in groups[n, store]:
            raise ValueError(f'重复计时记录 {(n, store, trial)}')
        groups[n, store][trial] = values
        checksums[n].add(int(row['checksum']))
    if not groups:
        raise ValueError('计时表为空')
    sizes = sorted(checksums)
    stores = ordered({s for n,s in groups}, ['array','hash'])
    if not set(benchmarks.SIZES) <= set(sizes) or not {'array','hash'} <= set(stores):
        raise ValueError('基线缺少预期规模或存储结构')
    trials = 5
    summary = []
    for n in sizes:
        if len(checksums[n]) != 1:
            raise ValueError(f'{n} 条评分的计时校验和不一致')
        for store in stores:
            group = groups[n,store]
            if set(group) != set(range(1,trials+1)):
                raise ValueError(f'{n} 条评分的 {store} 缺少轮次，预期 1 到 {trials}')
            values = [statistics.median(series) for series in zip(*group.values())]
            summary.append([n, store, *values])
    return sizes, stores, trials, summary


def grouped_metrics(rows):
    """验证测试集的完整笛卡尔积。近邻模型使用 L，EASE 使用 λ。"""
    groups = defaultdict(dict)
    methods = FORMAL_METHODS if any(r['method']==EASE for r in rows) else METHODS
    for r in rows:
        key = r['dataset'],r['profile']
        method,L = r['method'],row_param(r)
        values = tuple(float(r[k]) for k in ('precision','recall','ndcg','coverage'))
        if (method not in methods or method in groups[key] or int(r['K'])!=10
                or not all(0<=x<=1 for x in values)
                or L not in ((0,) if method==POPULAR else EASE_GRID if method==EASE else (10,) if key[1]=='fixed10' else GRID)):
            raise ValueError(f'测试指标重复或无效 {key} {method}')
        groups[key][method] = L,values
    expected = [(d,p) for d in ('ua','ub') for p in ('fixed10','selected')]
    if set(groups)!=set(expected) or any(set(g)!=set(methods) for g in groups.values()):
        raise ValueError('缺少划分、参数方案或模型指标')
    if EASE in methods and any(groups[d,'fixed10'][EASE][0]!=groups[d,'selected'][EASE][0] for d in ('ua','ub')):
        raise ValueError('同一划分的 EASE 参数必须固定')
    return {key:groups[key] for key in expected}


def split_metrics(rows):
    if rows and 'profile' in rows[0]:
        return grouped_metrics(rows)

    validations = defaultdict(dict)
    tests = {}
    for row in rows:
        split, method, neighbors = row['split'], row['method'], int(row['L'])
        values = (float(row['precision']), float(row['recall']))
        if not method or neighbors < 0 or not all(0 <= x <= 1 for x in values):
            raise ValueError(f'无效指标 {(split, method, neighbors)}')
        if split == 'V':
            if neighbors in validations[method]:
                raise ValueError(f'重复验证指标 {(method, neighbors)}')
            validations[method][neighbors] = values
        elif split == 'T':
            if method in tests:
                raise ValueError(f'重复测试指标 {method}')
            tests[method] = (neighbors, values)
        else:
            raise ValueError(f'未知评测阶段 {split}')
    for method in set(validations) | {'Popular','ItemCF'}:
        if method not in tests:
            raise ValueError(f'缺少 {method} 测试结果')
    for method,(neighbors,_) in tests.items():
        if (neighbors or method=='Popular') and neighbors not in validations[method]:
            raise ValueError(f'缺少 {method} 选定参数 L={neighbors} 的验证结果')
    missing = set(NEIGHBORS) - validations['ItemCF'].keys()
    if missing:
        raise ValueError(f'ItemCF 缺少验证参数 {sorted(missing)}')
    return validations, tests


def style(ax):
    ax.set_axisbelow(True)
    ax.grid(axis='y', color='#DCE5EA')
    ax.tick_params(length=0, pad=7)


def finish(fig, path):
    try:
        fig.tight_layout(pad=1.5)
        fig.savefig(path, dpi=165, facecolor='white')
    finally:
        plt.close(fig)


def bars(path, labels, series, percent=False, title=None):
    fig, ax = plt.subplots(figsize=(max(8, .86*len(series)*len(labels)), 4.6))
    if title:
        fig.suptitle(title)
    width = .8 / len(series)
    for j,(name, ys) in enumerate(series.items()):
        xs = [i + (j-(len(series)-1)/2)*width for i in range(len(labels))]
        b = ax.bar(xs, ys, width*.92, color=COLORS[j%len(COLORS)], label=LABELS.get(name,name))
        ax.bar_label(b, labels=[f'{v:.2%}' if percent else f'{v:.2f}' for v in ys],
                     fontsize=9 if len(series)>2 else 11, padding=3)
    ax.set_xticks(range(len(labels)), labels)
    ax.legend(loc='lower center', bbox_to_anchor=(.5,1), frameon=False, ncol=min(4,len(series)))
    ax.set_ylim(0, max(map(max,series.values()))*1.23 or 1)
    if percent:
        ax.yaxis.set_major_formatter(PercentFormatter(1))
    else:
        ax.set_ylabel('存储空间（MiB）')
    style(ax)
    finish(fig, path)


def validation_plot(validations):
    methods = sorted(m for m,grid in validations.items() if any(grid))
    fig, axes = plt.subplots(len(methods), 1, squeeze=False, figsize=(9,3.8*len(methods)))
    for method,ax in zip(methods, axes[:,0]):
        grid = validations[method]
        ls = sorted(grid)
        for j,label in enumerate(('Precision@10','Recall@10')):
            ax.plot(range(len(ls)), [grid[l][j] for l in ls], marker='os'[j], color=COLORS[j],
                    lw=2.2, label=label)
        ax.set_xticks(range(len(ls)), [str(l) for l in ls])
        ax.set_xlabel('正则项 λ' if method==EASE else '相似邻居数 L')
        ax.set_title(method, loc='left')
        ax.yaxis.set_major_formatter(PercentFormatter(1,decimals=1))
        ax.legend(loc='lower right', bbox_to_anchor=(1,1), ncol=2, frameon=False)
        ax.margins(y=.15)
        style(ax)
    return fig


@plt.rc_context(STYLE)
def render(out, sizes, stores, summary, validations, tests):
    labels = [f'{n//10000} 万条' if n%10000==0 else f'{n:,} 条' for n in sizes]
    medians = {(n,store):values for n,store,*values in summary}
    fig, axs = plt.subplots(2,2,figsize=(11,7))
    titles = ['精确查询 1,000 次','条件筛选 100 次','评分更新 1,000 次','热门前十 50 次']
    for i,(ax,title) in enumerate(zip(axs.flat,titles)):
        style(ax)
        for j,store in enumerate(stores):
            ax.plot(labels, [medians[n,store][i] for n in sizes], color=COLORS[j%len(COLORS)],
                    marker='os^Dv'[j%5], label=LABELS.get(store,store), lw=2.2)
        if i in (0,2):
            ax.set_yscale('log')
            ax.yaxis.set_major_formatter(FuncFormatter(lambda y,_: f'{y:g}'))
        ax.set_ylabel('毫秒'+('（对数轴）' if i in (0,2) else ''))
        ax.set_title(title, loc='left')
        ax.legend(frameon=False,ncol=2,loc='upper left',fontsize=9)
        ax.margins(y=.23)
    finish(fig,out/'timing.png')
    bars(out/'memory.png', labels, {s:[medians[n,s][-1]/1048576 for n in sizes] for s in stores})
    bars(out/'test.png', ['Precision@10','Recall@10'],
         {m:tests[m][1] for m in ordered(tests,['Popular','ItemCF'])}, True)
    finish(validation_plot(validations), out/'validation.png')
    save(out/'median.csv', 'n,store,'+','.join(KEYS), summary)


def web_summary(summary, trials, metrics, tests, comparison):
    """只汇总原页面对比的两种结构和两种模型。"""
    sizes = {s:v[-1] for n,s,*v in summary if n==100000}
    if not {'array','hash'} <= sizes.keys():
        raise ValueError('缺少十万条评分的顺序表或哈希表实验')
    users = {int(row['users']) for row in metrics
             if row['split']=='T' and row['method'] in ('Popular','ItemCF')}
    counts = {k:comparison[k] for k in ('better','equal','worse')}
    if (users != {sum(counts.values())} or comparison['best'] != tests['ItemCF'][0]
            or min(counts.values())<0):
        raise ValueError('逐人对比与本次测试的用户数或参数不一致')
    return dict(batch=uuid.uuid4().hex, trials=trials, users=users.pop(), **counts,
                best=comparison['best'], memory=(sizes['hash']/sizes['array']-1)*100,
                recall=(tests['ItemCF'][1][1]-tests['Popular'][1][1])*100)


def copy_page(out):
    page = ROOT/'01_双击演示.html'
    if page.is_file():
        html = page.read_text(encoding='utf8').replace('src="web/official.js"', 'src="./summary.js"')
        # 导出到独立目录后无须另带 web/。配对统计只属于正式批次。
        html = html.replace('<script src="web/paired.js"></script>', '')
        html = html.replace('<script src="web/five.js"></script>', '')
        html = html.replace('<script src="web/evidence.js"></script>', '')
        html = html.replace('<button id="labTab">实验室</button>', '')
        html = html.replace('<button id="labCompare">前往实验室对照</button>', '')
        html = html.replace('<a id="dbLink" href="web/database.html">数据库</a>', '')
        for tag, asset, block in [
            ('<link rel="stylesheet" href="web/studio.css">', 'studio.css', 'style'),
            ('<script src="web/ease.js"></script>', 'ease.js', 'script'),
            ('<script src="web/titles.js"></script>', 'titles.js', 'script'),
            ('<script src="web/discover.js"></script>', 'discover.js', 'script'),
            ('<script src="web/studio.js"></script>', 'studio.js', 'script'),
        ]:
            if tag in html:
                content = (ROOT/'web'/asset).read_text(encoding='utf8')
                html = html.replace(tag, f'<{block}>\n{content}\n</{block}>')
        (out/page.name).write_text(html,encoding='utf8')


def study_snapshot(source, groups, *, official=False):
    """汇总与图表使用相同的输入。正式页引用留档 PNG，导出页只读本批文件。"""
    rows = read(source/'metrics.csv')
    tests = grouped_metrics(rows)
    selected = {m:L for m,(L,_) in tests['ua','selected'].items()}
    plan = json.loads((source/'selection.json').read_bytes())
    validation = validation_grids(read(source/'validation.csv'),plan)
    records = {}
    for row in rows:
        key = row['dataset'],row['profile']
        method = row['method']
        L,values = tests[key][method]
        if split_plan(plan,key[0])['profiles'][key[1]][method]!=L:
            raise ValueError(f'选参文件与测试指标不匹配 {key} {method}')
        users,total,hits,covered = (int(row[k]) for k in ('users','total_users','hits','covered'))
        if not (0<users<=total and 0<=hits<=10*users and 0<=covered<=1682):
            raise ValueError(f'用户数、命中数或覆盖数无效 {key} {method}')
        if abs(hits/(10*users)-values[0])>1e-9 or abs(covered/1682-values[3])>1e-9:
            raise ValueError(f'命中数或覆盖数与指标不匹配 {key} {method}')
        records[key,method] = dict(method=method,L=L,hits=hits,users=users,total=total,
                                   covered=covered,precision=values[0],recall=values[1],
                                   ndcg=values[2],coverage=values[3])
        if method==EASE:
            records[key,method].update(L=0,**{'lambda':L})
    methods = methods_for(plan)
    if set(methods)!=set(selected):
        raise ValueError('选参文件与测试模型不匹配')
    models = {f'{d}_{p}':[records[(d,p),m] for m in methods] for d,p in tests}
    for group in models.values():
        if len({(r['users'],r['total']) for r in group})!=1:
            raise ValueError('同一对照组的评估人数不一致')
    snapshot = dict(kind='stage2',batch=source.parent.name if official else uuid.uuid4().hex,
                    official=official,models=models,timing=groups)
    if EASE in methods:
        snapshot['easeLambda'] = selected[EASE]
        if plan['source']==INDEPENDENT:
            snapshot['lambdas'] = {d:tests[d,'selected'][EASE][0] for d in ('ua','ub')}
    if (source/'clean.json').is_file() and json.loads((source/'clean.json').read_bytes()).get('postprocess')==POSTPROCESS:
        snapshot['postprocess']=POSTPROCESS
    return snapshot,tests,validation


def summary_script(snapshot):
    return 'window.movieLabResults = ' + json.dumps(snapshot,allow_nan=False) + ';\n'


def five_script(source):
    """从整批五模型指标生成首页摘要，历史图表和配对统计继续读原批次。"""
    verify_batch(source,required=True)
    snapshot,_,_ = study_snapshot(source,summarize(read(source/'bench.csv')))
    if 'easeLambda' not in snapshot:
        raise ValueError('需要五模型批次')
    snapshot['batch'] = source.parent.name if source.name=='stage2' else source.name
    return summary_script(snapshot).replace('window.movieLabResults = ', 'window.movieLabFive = ', 1)


def official_script():
    """生成根目录页面的离线数据。只读正式批次，核对图表和原始表的留档摘要。"""
    source = result_source()
    verify_batch(source,required=True)
    folder = source.parent
    outputs = json.loads((folder/'verification.json').read_bytes())['outputs']
    for name,digest in outputs.items():
        if name.startswith(('charts/', 'rating_weights/')) and hashlib.sha256((folder/name).read_bytes()).hexdigest()!=digest:
            raise ValueError(f'正式批次文件已变化 {name}')
    groups = summarize(read(source/'bench.csv'))
    snapshot,_,_ = study_snapshot(source,groups,official=True)
    # 仅正式页附带同批次的独立权重实验，单独导出四模型时不借用其他批次的数据。
    name = 'rating_weights/metrics.csv'
    if name in outputs:
        weights = {}
        for row in read(folder/name):
            if row['split']!='T':
                continue
            d,key = row['dataset'],row['strategy']
            if (d not in ('ua','ub') or key not in WEIGHT_LABELS or (d,key) in weights
                    or (row['method'],row['L'],row['K'])!=('ItemCF','10','10')):
                raise ValueError('正式批次评分权重方案无效')
            item = {k:int(row[k]) for k in ('hits','covered','fallback_slots')}
            item.update({k:float(row[k]) for k in ('precision','recall','ndcg')})
            ref = snapshot['models'][d+'_fixed10'][1]
            if int(row['users'])!=ref['users'] or (key=='binary' and any(
                    item[k]!=ref[k] for k in ('hits','covered','precision','recall','ndcg'))):
                raise ValueError('权重实验与四模型的 ItemCF 基线不匹配')
            weights[d,key] = dict(strategy=key,label=WEIGHT_LABELS[key],**item)
        if len(weights)!=2*len(WEIGHT_LABELS):
            raise ValueError('正式批次评分权重记录不完整')
        snapshot['weights'] = {d:[weights[d,key] for key in WEIGHT_LABELS] for d in ('ua','ub')}
    return summary_script(snapshot)


@plt.rc_context(STYLE)
def modern(source,out,groups):
    labels = [f'{n//10000} 万条' for n in benchmarks.SIZES]
    stores = benchmarks.STORES
    bars(out/'memory.png',labels,
         {s:[r[-1]/1048576 for r in groups['independent'] if r[1]==s] for s in stores})
    names = ['构建','点查 50,000 次','筛选 100 次','更新 50,000 次','热门前十 50 次']
    for mode,summary in groups.items():
        fig,axes = plt.subplots(2,3,figsize=(13,7))
        for i,(ax,name) in enumerate(zip(axes.flat,names)):
            style(ax)
            for j,store in enumerate(stores):
                ax.plot(labels,[r[2+i] for r in summary if r[1]==store],
                        marker='os^D'[j],color=COLORS[j],label=LABELS[store])
            ax.set_yscale('log')
            ax.yaxis.set_major_formatter(FuncFormatter(lambda y,_: f'{y:g}'))
            ax.set_ylabel('中位数（毫秒，对数轴）')
            ax.set_title(name)
        axes.flat[-1].axis('off')
        axes.flat[-1].legend(*axes.flat[0].get_legend_handles_labels(),loc='center',frameon=False)
        fig.suptitle('独立负载' if mode=='independent' else '混合负载')
        finish(fig,out/f'timing_{mode}.png')
    if any((source/name).is_file() for name in ('metrics.csv','validation.csv','selection.json')):
        snapshot,tests,validation = study_snapshot(source,groups)
        (out/'summary.js').write_text(summary_script(snapshot),encoding='utf8')
        for dataset,values in validation.items():
            name = 'validation_'+dataset if len(validation)>1 else 'validation'
            finish(validation_plot(values),out/(name+'.png'))
        for (dataset,profile),methods in tests.items():
            series = {}
            for m in FORMAL_METHODS if EASE in methods else METHODS:
                L,values = methods[m]
                label = LABELS.get(m,m)
                series[f'{label} λ={L}' if m==EASE else f'{label} L={L}' if L else label] = values
            title = '近邻模型固定 L=10' if profile=='fixed10' else '验证集选参'
            bars(out/f'test_{dataset}_{profile}.png',
                 ['Precision@10','Recall@10','NDCG@10','Coverage@10'],series,True,
                 f'{dataset} 测试集　{title}')


def main(out, *, source=None):
    source = source or out
    if any((out/name).exists() for name in ('memory.png','summary.js','timing.png','median.csv')):
        raise FileExistsError(f'{out} 包含已有图表或统计，请使用新的 --output 目录')
    if source!=out or (source/'run.json').exists():
        verify_batch(source)
    summary = summarize(read(source/'bench.csv'))
    if isinstance(summary,dict):
        modern(source,out,summary)
        if source!=out:
            benchmarks.summarize(source/'bench.csv',out)
        return
    sizes,stores,trials,medians = summary
    metrics = read(source/'metrics.csv')
    validations, tests = split_metrics(metrics)
    comparison = json.loads((source/'comparison.json').read_text(encoding='utf8'))
    snapshot = web_summary(medians,trials,metrics,tests,comparison)
    render(out,sizes,stores,medians,validations,tests)
    (out/'summary.js').write_text(summary_script(snapshot),encoding='utf8')


def export(source,target):
    with staged_output(target) as work:
        out = work/'results'
        main(out,source=source)
        if (out/'summary.js').exists():
            copy_page(out)
    print('PASS',target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='读取基线、四结构或多模型实验，并将统计和图表另存到新目录')
    parser.add_argument('--input',type=Path,help='批次根目录或已生成的实验目录，默认使用正式批次的 stage2')
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    source = model_source(args.input)
    print('绘图输入',source)
    export(source,args.output or new_output('charts'))
