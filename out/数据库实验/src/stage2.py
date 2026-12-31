"""第二阶段实验。ua 和 ub 各自从训练集选参，冻结后再分别评测。"""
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
from model import METHODS, FORMAL_METHODS, EASE, EASE_GRID, POPULAR, ITEM, NEIGHBORS, Recommender, check_reference, evaluate
from prepare import ROOT, SHA, POSTPROCESS, prepare, validate_split, validation_split, staged_output, result_source

SPLITS = ("ua", "ub")
INDEPENDENT = "per_split.validation"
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


def score(model, method, param, truth, n_eval, *, weights=None):
    lists, fallback = model.recommend_at(method, param, K, weights=weights)
    stats, details = evaluate(lists, truth, K)
    movies = {m for items in lists for m,_ in items}
    summary = dict(method=method, L=0 if method==EASE else param, K=K, train_rows=int(model.seen.sum()),
                   eval_rows=n_eval, total_users=len(lists), users=stats[0], hits=stats[1],
                   precision=stats[2], recall=stats[3], ndcg=mean(d[5] for d in details),
                   covered=len(movies), coverage=len(movies)/model.seen.shape[1],
                   fallback_users=sum(n>0 for n in fallback), fallback_slots=sum(fallback))
    return summary, lists, fallback, {d[0]:d[1:] for d in details}


def select(rows, method, grid):
    key = 'lambda' if method==EASE else 'L'
    candidates = [row for row in rows if row['method']==method and row[key] in grid]
    if sorted(row[key] for row in candidates) != sorted(grid):
        raise ValueError(f'{method} 验证记录缺项或重复')
    return max(candidates,key=lambda row:(row['recall'],row['precision'],-row[key]))[key]


def split_plan(plan, dataset):
    """仅显式复用历史批次时，两个划分才共享 ua 的冻结参数。"""
    if dataset not in SPLITS:
        raise ValueError('未知划分')
    if plan.get('source') == INDEPENDENT:
        if set(plan.get('datasets',{}))!=set(SPLITS) or 'profiles' in plan:
            raise ValueError('独立选参必须分别提供 ua 和 ub 的方案')
        part = plan['datasets'][dataset]
        if part.get('source') != dataset+'.validation':
            raise ValueError(f'{dataset} 选参来源不匹配')
        return part
    if plan.get('source')!='ua.validation' or 'datasets' in plan:
        raise ValueError('选参来源错误')
    return plan


def methods_for(plan):
    if (plan['seed'],plan['K'],plan['positive_at'])!=(42,K,4):
        raise ValueError('选参文件的种子、榜长或阈值无效')
    methods = FORMAL_METHODS if 'ease_grid' in plan else METHODS
    if plan['source']==INDEPENDENT and (EASE not in methods or tuple(plan.get('grid',()))!=GRID):
        raise ValueError('独立方案缺少 EASE 或近邻网格不匹配')
    if EASE in methods and (plan['ease_grid']!=list(EASE_GRID)
                            or plan.get('validation_postprocess')!=POSTPROCESS):
        raise ValueError('EASE 网格或验证口径错误')
    for ds in SPLITS:
        profiles = split_plan(plan,ds)['profiles']
        if set(profiles)!={'fixed10','selected'} or set(profiles['selected'])!=set(methods):
            raise ValueError(f'{ds} 选参文件模型缺项')
        fixed = {m:0 if m==POPULAR else 10 for m in METHODS}
        if EASE in methods:
            fixed[EASE] = profiles['selected'][EASE]
            if fixed[EASE] not in EASE_GRID:
                raise ValueError('EASE 参数错误')
        selected = profiles['selected']
        if selected[POPULAR]!=0 or any(selected[m] not in GRID for m in METHODS[1:]):
            raise ValueError(f'{ds} 选参文件的参数不在网格内')
        if profiles['fixed10']!=fixed:
            raise ValueError(f'{ds} 选参文件的固定方案不匹配')
    return methods


def row_param(row):
    if row['method']==EASE:
        if int(row['L'])!=0 or not row.get('lambda') or int(row['lambda']) not in EASE_GRID:
            raise ValueError('EASE 需要独立的 λ 参数，不能指定近邻')
        return int(row['lambda'])
    if row.get('lambda'):
        raise ValueError('非 EASE 模型不使用 λ')
    return int(row['L'])


def validation_grid(rows,selected,dataset='ua'):
    methods = FORMAL_METHODS if EASE in selected else METHODS
    grid = {m:{} for m in methods}
    for r in rows:
        m,L = r['method'],row_param(r)
        pair = float(r['precision']),float(r['recall'])
        if (r['dataset']!=dataset or r['split']!='V' or m not in methods or L in grid[m]
                or not all(0<=x<=1 for x in pair)):
            raise ValueError(f'验证指标重复或无效 {m} {L}')
        grid[m][L] = pair
    for m in methods:
        choices = (0,) if m==POPULAR else EASE_GRID if m==EASE else GRID
        if set(grid[m])!=set(choices):
            raise ValueError(f'{m} 验证参数缺项')
        key = 'lambda' if m==EASE else 'L'
        candidates = [dict(method=m,precision=p,recall=r,**{key:v}) for v,(p,r) in grid[m].items()]
        if select(candidates,m,choices)!=selected[m]:
            raise ValueError(f'{m} 选参结果与验证集不一致')
    return grid


def validation_grids(rows, plan):
    methods_for(plan)
    names = SPLITS if plan['source']==INDEPENDENT else ('ua',)
    groups = {ds:[] for ds in names}
    for row in rows:
        if row['dataset'] not in groups:
            raise ValueError('验证表出现未知划分')
        groups[row['dataset']].append(row)
    return {ds:validation_grid(group,split_plan(plan,ds)['profiles']['selected'],ds)
            for ds,group in groups.items()}


def partition_record(train,validation,test):
    """按用户、影片键检查三者互斥。记录摘要供原包复算，不分发评分。"""
    used = set()
    record = {}
    for key,rows in [('train',train),('validation',validation),('test',test)]:
        pairs = {r[:2] for r in rows}
        if not pairs or len(pairs)!=len(rows) or used.intersection(pairs):
            raise ValueError('选参训练、验证、测试记录重复、重叠或为空')
        used.update(pairs)
        payload = ''.join(f'{u},{m}\n' for u,m in sorted(pairs))
        record[key] = dict(rows=len(pairs),keys_sha256=hashlib.sha256(payload.encode()).hexdigest())
    return record


def tune(dataset, train, validation, shape):
    # 新批次验证和测试统一按电影实体过滤，旧批次复用冻结方案时不重选。
    model = Recommender((r[:3] for r in train),shape)
    truth = holdout(validation,shape[0])
    rows = []
    for method in METHODS:
        for neighbors in ((0,) if method==POPULAR else GRID):
            summary, *_ = score(model,method,neighbors,truth,len(validation))
            rows.append(dict(dataset=dataset,split='V',**summary,**{'lambda':''}))
    for reg in EASE_GRID:
        summary, *_ = score(model,EASE,reg,truth,len(validation))
        rows.append(dict(dataset=dataset,split='V',**summary,**{'lambda':reg}))
    fixed = {m:(0 if m==POPULAR else 10) for m in METHODS}
    selected = {POPULAR:0}
    for method in METHODS[1:]:
        selected[method] = select(rows,method,GRID)
    fixed[EASE] = selected[EASE] = select(rows,EASE,EASE_GRID)
    return rows,dict(source=dataset+'.validation',original_itemcf=select(rows,ITEM,NEIGHBORS),
                     profiles={'fixed10':fixed,'selected':selected})


def freeze(partitions, shape, out):
    rows,plans = [],{}
    for ds in SPLITS:
        train,validation,test = partitions[ds]
        record = partition_record(train,validation,test)
        grid,part = tune(ds,train,validation,shape)
        rows.extend(grid)
        plans[ds] = dict(**part,partition=record)
        print('已冻结验证集参数',ds,part['profiles']['selected'],flush=True)
    write_rows(out/'validation.csv',rows)
    plan = dict(source=INDEPENDENT,datasets=plans,seed=42,K=K,positive_at=4,
                ease_grid=list(EASE_GRID),validation_postprocess=POSTPROCESS,
                rule=['recall desc','precision desc','parameter asc'],
                original_grid=NEIGHBORS,grid=GRID,
                validation_sha256=hashlib.sha256((out/'validation.csv').read_bytes()).hexdigest())
    validation_grids(rows,plan)
    write_json(out/'selection.json',plan)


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
        methods = methods_for(plan)
        extra = ['lambda'] if EASE in methods else []
        rec.writerow(['profile','method','L','user_id','rank','movie_id','score','is_fallback','hit',*extra])
        writer = None
        for profile,params in split_plan(plan,name)['profiles'].items():
            for method in methods:
                value = params[method]
                param = {'lambda':value if method==EASE else ''} if extra else {}
                L = 0 if method==EASE else value
                if (method,value) not in cache:
                    cache[method,value] = score(model,method,value,truth,len(test))
                stats, lists, pads, details = cache[method,value]
                if method == POPULAR and reference and profile=='fixed10':
                    check_reference(reference,lists)
                baseline = cache[POPULAR,0][3]
                key = dict(dataset=name, profile=profile, method=method, L=L, **param)
                summaries.append(dict(dataset=name,profile=profile,**stats,**param))
                records = []
                for u,items in enumerate(lists,1):
                    for rank,(movie,value) in enumerate(items,1):
                        is_pad = rank > len(items)-pads[u-1]
                        rec.writerow((profile,method,L,u,rank,movie,value,int(is_pad),int(movie in truth[u]),*param.values()))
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
        raise ValueError('复用参数需要完整的模型批次')
    selection = (folder/'selection.json').read_bytes()
    validation = (folder/'validation.csv').read_bytes()
    plan = json.loads(selection)
    if (json.loads((folder/'clean.json').read_bytes())['sha256']!=SHA
            or hashlib.sha256(selection).hexdigest()!=meta['splits']['selection_sha256']
            or hashlib.sha256(validation).hexdigest()!=plan['validation_sha256']
            or set(meta['models'])!=set(methods_for(plan))):
        raise ValueError('原批次的数据或冻结参数不匹配')
    validation_grids(csv.DictReader(validation.decode('utf8').splitlines()),plan)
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
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=SHA:
        raise ValueError('复核前源数据摘要发生变化')
    with zipfile.ZipFile(archive) as z:
        ub_base, ub_test = ([tuple(map(int,r.split())) for r in z.read('ml-100k/ub.'+suffix).splitlines()]
                            for suffix in ('base','test'))
    validate_split(rows,ub_base,ub_test,set(range(1,shape[0]+1)),label='ub')
    if {r[:2] for r in t}.intersection(r[:2] for r in ub_test):
        raise ValueError('ua 与 ub 测试记录重叠')
    partitions = {'ua':(a,v,t),'ub':(*validation_split(ub_base),ub_test)}
    if not reuse:
        freeze(partitions,shape,out)
    plan_path = out/'selection.json'
    frozen = plan_path.read_bytes()
    plan = json.loads(frozen)
    for name,parts_for_split in partitions.items():
        record = partition_record(*parts_for_split)
        if plan['source']==INDEPENDENT and split_plan(plan,name)['partition']!=record:
            raise ValueError(f'{name} 的选参划分与原始记录不一致')
    results, groups, examples = test_split('ua',a+v,t,shape,plan,out,data/'c_top.csv')
    if plan_path.read_bytes()!=frozen:
        raise RuntimeError('选参记录发生变化，终止复核')
    second, bands, losses = test_split('ub',ub_base,ub_test,shape,plan,out)
    write_rows(out/'metrics.csv',results+second)
    write_rows(out/'groups.csv',groups+bands)
    write_json(out/'counterexamples.json',examples+losses)
    return dict(selection_source=plan['source'],validation_train=len(a), validation=len(v), ua_base=len(a)+len(v), ua_test=len(t),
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
            splits = evaluate_models(work,archive,reuse=frozen_from is not None)
            methods = methods_for(json.loads((out/'selection.json').read_bytes()))
            info.update(models={m:2 for m in methods},selection_reused=frozen_from is not None,splits=splits)
        # 保留已核验的榜单，独立模型可以直接复用这个批次，无需保留原始评分。
        reference = (work/'data/c_top.csv').read_bytes()
        (out/'data').mkdir()
        (out/'data/c_top.csv').write_bytes(reference)
        info.update(manifest(out,'structures' if structures_only else 'stage2'))
        write_json(out/'run.json',info)
    print('PASS', destination)
