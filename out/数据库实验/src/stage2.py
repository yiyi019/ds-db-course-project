"""第二阶段实验。仅用 ua 的验证记录选参，冻结参数后在 ua 和 ub 上复核。"""
import csv
import hashlib
import json
import platform
import subprocess
import zipfile
from statistics import mean

import numpy as np

import benchmarks
from integrity import MODEL_FILES, manifest, model_hashes, verify_batch
from model import METHODS, POPULAR, ITEM, NEIGHBORS, Recommender, check_reference, evaluate
from prepare import ROOT, SHA, POSTPROCESS, prepare, validate_split, staged_output, result_source

GRID = (1,3,5,7,10,15,20,40,80,150,300)
K = 10
BANDS = ((0,50,'<50'), (50,100,'50-99'), (100,200,'100-199'), (200,None,'200+'))


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+'\n',encoding='utf8')


def write_rows(path, rows):
    with path.open('w', encoding='utf8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def holdout(rows, users):
    truth = [set() for _ in range(users+1)]
    for u,m,r,_ in rows:
        if r >= 4:
            truth[u].add(m)
    return truth


def score(model, method, neighbors, truth, n_eval, *, weights=None):
    lists, fallback = model.recommend(method, neighbors, K, weights=weights)
    stats, details = evaluate(lists, truth, K)
    movies = {m for items in lists for m,_ in items}
    summary = dict(method=method, L=neighbors, K=K, train_rows=int(model.seen.sum()),
                   eval_rows=n_eval, total_users=len(lists), users=stats[0], hits=stats[1],
                   precision=stats[2], recall=stats[3], ndcg=mean(d[5] for d in details),
                   covered=len(movies), coverage=len(movies)/model.seen.shape[1],
                   fallback_users=sum(n>0 for n in fallback), fallback_slots=sum(fallback))
    return summary, lists, fallback, {d[0]:d[1:] for d in details}


def select(rows, method, grid):
    candidates = [row for row in rows if row['method']==method and row['L'] in grid]
    if sorted(row['L'] for row in candidates) != sorted(grid):
        raise ValueError(f'{method} 验证记录缺项或重复')
    return max(candidates,key=lambda row:(row['recall'],row['precision'],-row['L']))['L']


def validation_grid(rows,selected):
    grid = {m:{} for m in METHODS}
    for r in rows:
        m,L = r['method'],int(r['L'])
        pair = float(r['precision']),float(r['recall'])
        if (r['dataset']!='ua' or r['split']!='V' or m not in METHODS or L in grid[m]
                or not all(0<=x<=1 for x in pair)):
            raise ValueError(f'验证指标重复或无效 {m} {L}')
        grid[m][L] = pair
    for m in METHODS:
        choices = (0,) if m==POPULAR else GRID
        if set(grid[m])!=set(choices):
            raise ValueError(f'{m} 验证参数缺项')
        candidates = [dict(method=m,L=l,precision=p,recall=r) for l,(p,r) in grid[m].items()]
        if select(candidates,m,choices)!=selected[m]:
            raise ValueError(f'{m} 选参结果与验证集不一致')
    return grid


def tune(train, validation, shape, out):
    # 选参仍按原编号进行，去重仅改变冻结方案的最终榜单。
    model = Recommender((r[:3] for r in train),shape,aliases={})
    truth = holdout(validation,shape[0])
    rows = []
    for method in METHODS:
        for neighbors in ((0,) if method==POPULAR else GRID):
            summary, *_ = score(model,method,neighbors,truth,len(validation))
            rows.append(dict(dataset='ua',split='V',**summary))
    write_rows(out/'validation.csv',rows)
    fixed = {m:(0 if m==POPULAR else 10) for m in METHODS}
    selected = {POPULAR:0}
    for method in METHODS[1:]:
        selected[method] = select(rows,method,GRID)
    plan = dict(source='ua.validation', seed=42, K=K, positive_at=4,
                rule=['recall desc','precision desc','L asc'],
                original_grid=NEIGHBORS, original_itemcf=select(rows,ITEM,NEIGHBORS), grid=GRID,
                profiles={'fixed10':fixed,'selected':selected},
                validation_sha256=hashlib.sha256((out/'validation.csv').read_bytes()).hexdigest())
    write_json(out/'selection.json',plan)
    print('已冻结验证集参数', selected, flush=True)


def breakdown(records):
    # 无留出高分的用户仍有完整推荐，但不计入逐人均值和命中胜负。
    valid = [r for r in records if r['relevant']]
    def aggregate(group):
        return dict(users=len(group),hits=sum(x['hits'] for x in group),
                    precision=mean(x['precision'] for x in group),
                    recall=mean(x['recall'] for x in group),ndcg=mean(x['ndcg'] for x in group),
                    better=sum(x['delta_hits']>0 for x in group),
                    equal=sum(x['delta_hits']==0 for x in group),
                    worse=sum(x['delta_hits']<0 for x in group))
    groups = [dict(history_band='all',**aggregate(valid))]
    for low,high,label in BANDS:
        subset = [r for r in valid if low<=r['history'] and (high is None or r['history']<high)]
        if subset:
            groups.append(dict(history_band=label,**aggregate(subset)))
    worst = min(r['delta_hits'] for r in valid)
    examples = [r for r in valid if r['delta_hits']==worst and worst<0]
    return groups, examples


def test_split(name, train, test, shape, plan, out, reference=None):
    model = Recommender((r[:3] for r in train),shape)
    truth = holdout(test,shape[0])
    lengths = model.seen.sum(axis=1)
    likes = model.fav.sum(axis=1)
    cache = {}
    summaries, groups, examples = [], [], []
    with (out/f'{name}_recommendations.csv').open('w',encoding='utf8',newline='') as rec_file, \
         (out/f'{name}_users.csv').open('w',encoding='utf8',newline='') as user_file:
        rec = csv.writer(rec_file)
        rec.writerow(['profile','method','L','user_id','rank','movie_id','score','is_fallback','hit'])
        writer = None
        for profile,params in plan['profiles'].items():
            for method in METHODS:
                L = params[method]
                if (method,L) not in cache:
                    cache[method,L] = score(model,method,L,truth,len(test))
                stats, lists, pads, details = cache[method,L]
                if method == POPULAR and reference and profile=='fixed10':
                    check_reference(reference,lists)
                baseline = cache[POPULAR,0][3]
                key = dict(dataset=name, profile=profile, method=method, L=L)
                summaries.append(dict(dataset=name,profile=profile,**stats))
                records = []
                for u,items in enumerate(lists,1):
                    for rank,(movie,value) in enumerate(items,1):
                        is_pad = rank > len(items)-pads[u-1]
                        rec.writerow((profile,method,L,u,rank,movie,value,int(is_pad),int(movie in truth[u])))
                    relevant,hits,p,r,ndcg = details.get(u,(0,0,None,None,None))
                    base_hits = baseline[u][1] if relevant else 0
                    row = dict(**key,user_id=u,history=int(lengths[u-1]),likes=int(likes[u-1]),
                               relevant=relevant,hits=hits,precision=p,recall=r,ndcg=ndcg,
                               fallback_slots=pads[u-1],popular_hits=base_hits,delta_hits=hits-base_hits)
                    if writer is None:
                        writer = csv.DictWriter(user_file,fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    records.append(row)
                bands, worst = breakdown(records)
                groups.extend(dict(**key,**band) for band in bands)
                examples.append(dict(**key,vs=POPULAR,cases=worst))
    return summaries, groups, examples


def reuse_plan(source, out):
    folder = result_source(source)
    meta = verify_batch(folder,required=True)
    if 'models' not in meta or 'splits' not in meta:
        raise ValueError('复用参数需要完整的四模型批次')
    selection = (folder/'selection.json').read_bytes()
    validation = (folder/'validation.csv').read_bytes()
    plan = json.loads(selection)
    if (json.loads((folder/'clean.json').read_bytes())['sha256']!=SHA
            or hashlib.sha256(selection).hexdigest()!=meta['splits']['selection_sha256']
            or hashlib.sha256(validation).hexdigest()!=plan['validation_sha256']
            or (plan['source'],plan['seed'],plan['K'],plan['positive_at'])!=('ua.validation',42,K,4)
            or set(plan['profiles'])!={'fixed10','selected'}
            or plan['profiles']['fixed10']!={m:0 if m==POPULAR else 10 for m in METHODS}):
        raise ValueError('原批次的数据或冻结参数不匹配')
    validation_grid(csv.DictReader(validation.decode('utf8').splitlines()),plan['profiles']['selected'])
    (out/'selection.json').write_bytes(selection)
    (out/'validation.csv').write_bytes(validation)
    print('沿用原验证集与冻结参数',folder,flush=True)


def evaluate_models(work, archive, *, reuse=False):
    data, out = work/'data', work/'results'
    clean = json.loads((out/'clean.json').read_text())
    shape = (clean['users'],clean['movies'])
    with (data/'ratings.csv').open(encoding='utf8') as f:
        reader = csv.reader(f)
        next(reader)
        rows = [tuple(map(int,r)) for r in reader]
    with (data/'split.csv').open(encoding='utf8') as f:
        parts = {(int(r['user_id']),int(r['movie_id'])):r['part'] for r in csv.DictReader(f)}
    a,v,t = ([r for r in rows if parts[r[:2]]==part] for part in 'AVT')
    if not reuse:
        tune(a,v,shape,out)
    plan_path = out/'selection.json'
    frozen = plan_path.read_bytes()
    plan = json.loads(frozen)
    results, groups, examples = test_split('ua',a+v,t,shape,plan,out,data/'c_top.csv')

    # 仅在方案冻结后读取第二套划分，ub 不触发调参。
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=SHA:
        raise ValueError('复核前源数据摘要发生变化')
    with zipfile.ZipFile(archive) as z:
        ub_base, ub_test = ([tuple(map(int,r.split())) for r in z.read('ml-100k/ub.'+suffix).splitlines()]
                            for suffix in ('base','test'))
    validate_split(rows,ub_base,ub_test,set(range(1,shape[0]+1)),label='ub')
    if {r[:2] for r in t}.intersection(r[:2] for r in ub_test):
        raise ValueError('ua 与 ub 测试记录重叠')
    if plan_path.read_bytes()!=frozen:
        raise RuntimeError('选参记录发生变化，终止复核')
    second, bands, losses = test_split('ub',ub_base,ub_test,shape,json.loads(frozen),out)
    write_rows(out/'metrics.csv',results+second)
    write_rows(out/'groups.csv',groups+bands)
    write_json(out/'counterexamples.json',examples+losses)
    return dict(validation_train=len(a), validation=len(v), ua_base=len(a)+len(v), ua_test=len(t),
                ub_base=len(ub_base), ub_test=len(ub_test), test_overlap=0,
                selection_sha256=hashlib.sha256(frozen).hexdigest())


def run(program, build, destination, *, structures_only=False, frozen_from=None):
    """隔离输入和输出，所有实验通过后再发布到新目录。"""
    with staged_output(destination) as work:
        archive = prepare(work, offline=True)
        out = work/'results'
        if frozen_from is not None:
            reuse_plan(frozen_from,out)
        subprocess.run([str(program),'--stage2'],cwd=work,check=True)
        (out/'bench_stage2.csv').rename(out/'bench.csv')
        n = benchmarks.summarize(out/'bench.csv',out)
        info = dict(build=build, python=platform.python_version(), numpy=np.__version__,
                    seed=42, benchmark_rows=n, warmup_rounds=1, measured_rounds=10,
                    lookup_hit_fraction=0.5, mixed_chunks=50, reference_users=943,
                    order={'independent':['lookup','filter','top','update'],
                           'mixed':['lookup','filter','update','top']},
                    postprocess=POSTPROCESS, bytes='Per-store arrays, excluding shared catalog and temporary buffers',
                    collisions='rows - occupied buckets', iqr='inclusive Q3 - Q1',
                    source_sha256={
                        p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in sorted((ROOT/'src').glob('*')) if p.suffix in ('.c','.h','.py')})
        if structures_only:
            with (work/'data/base.csv').open(encoding='utf8') as f:
                rows = csv.reader(f)
                next(rows)
                model = Recommender(tuple(map(int,row[:3])) for row in rows)
            lists,_ = model.recommend(POPULAR,0,K)
            check_reference(work/'data/c_top.csv',lists)
        else:
            info.update(models={m:2 for m in METHODS},selection_reused=frozen_from is not None,
                        splits=evaluate_models(work,archive,reuse=frozen_from is not None))
        # 保留已核验的榜单，独立模型可以直接复用这个批次，无需保留原始评分。
        reference = (work/'data/c_top.csv').read_bytes()
        (out/'data').mkdir()
        (out/'data/c_top.csv').write_bytes(reference)
        info.update(manifest(out,'structures' if structures_only else 'stage2'))
        write_json(out/'run.json',info)
    print('PASS', destination)
