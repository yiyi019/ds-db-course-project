"""读入已有第二阶段输出，复核批次和演示。默认使用进程内 SQLite。"""
import csv
import hashlib
import json
import os
import platform
import sqlite3
import subprocess
import time
import zipfile
from contextlib import closing

import db
from integrity import verify_batch
from model import EASE, parameters, POPULAR, ITEM, Recommender
from prepare import ROOT, SHA, POSTPROCESS, prepare, validate_split, validation_split, staged_output, unused_path, model_source
from stage2 import (INDEPENDENT, SPLITS, methods_for, split_plan, partition_record, row_param,
                    model_hashes, validation_grids, score, write_json, write_rows)


def records(path):
    with path.open(encoding='utf8',newline='') as f:
        yield from csv.DictReader(f)


def verify_manifest(folder):
    meta = verify_batch(folder, required=True)
    if 'models' not in meta or 'splits' not in meta:
        raise ValueError('数据库复核需要第二阶段四模型或五模型批次')
    return meta


def load_batches(folder, held_out):
    meta = verify_manifest(folder)
    clean = json.loads((folder/'clean.json').read_bytes())
    version = 2 if clean.get('postprocess')==POSTPROCESS else 1
    if clean.get('postprocess')!=meta.get('postprocess') or clean.get('postprocess') not in (None,POSTPROCESS):
        raise ValueError('批次去重规则与清洗记录不一致')
    plan_data = (folder/'selection.json').read_bytes()
    plan = json.loads(plan_data)
    methods = methods_for(plan)
    if (clean['sha256']!=SHA or hashlib.sha256(plan_data).hexdigest()!=meta['splits']['selection_sha256']
            or plan['validation_sha256']!=hashlib.sha256((folder/'validation.csv').read_bytes()).hexdigest()
            or meta['models']!={m:version for m in methods}
            or (EASE in methods and version!=2)):
        raise ValueError('第二阶段数据、模型版本或选参记录不匹配')
    validation_grids(records(folder/'validation.csv'),plan)
    profiles = {ds:split_plan(plan,ds)['profiles'] for ds in SPLITS}
    metrics = {}
    for r in records(folder/'metrics.csv'):
        key = r['dataset'],r['profile'],r['method']
        if (key in metrics or key[0] not in ('ua','ub') or key[1] not in profiles[key[0]]
                or key[2] not in methods or row_param(r)!=profiles[key[0]][key[1]][key[2]]
                or tuple(int(r[k]) for k in ('K','train_rows','eval_rows','total_users'))!=(10,90570,9430,943)):
            raise ValueError(f'指标表重复或参数不匹配 {key}')
        metrics[key] = r
    if len(metrics)!=4*len(methods):
        raise ValueError('需要两套划分、两组参数和完整的模型集合')
    batches = {}
    for split in ('ua','ub'):
        details = {}
        for r in records(folder/f'{split}_recommendations.csv'):
            profile,method = r['profile'],r['method']
            u,rank,m = (int(r[k]) for k in ('user_id','rank','movie_id'))
            key = profile,method,u,rank
            score = float(r['score'])
            if (key in details or profile not in profiles[split] or method not in methods
                    or not (1<=u<=943 and 1<=rank<=10 and 1<=m<=1682)
                    or row_param(r)!=profiles[split][profile][method]
                    or int(r['is_fallback'])!=int(method!=POPULAR and score==0)
                    or int(r['hit'])!=int((u,m) in held_out[split])):
                raise ValueError(f'{split} 推荐明细错误 {key}')
            details[key] = (m,score)
        if len(details)!=len(methods)*2*943*10:
            raise ValueError(f'{split} 推荐明细缺行')
        for profile,params in profiles[split].items():
            lists,stats,pads = {},{},{}
            for method in methods:
                r = metrics[split,profile,method]
                stats[method] = (int(r['users']),int(r['hits']),
                    *(float(r[k]) for k in ('precision','recall','ndcg','coverage')))
                pads[method] = int(r['fallback_slots'])
                lists[method] = [[details.pop((profile,method,u,i)) for i in range(1,11)]
                                 for u in range(1,944)]
                movies = {m for items in lists[method] for m,_ in items}
                users = sum(any(v==0 for _,v in items) for items in lists[method]) if method!=POPULAR else 0
                if int(r['covered'])!=len(movies) or int(r['fallback_users'])!=users:
                    raise ValueError(f'{split} {profile} {method} 覆盖数或补位人数不一致')
            batches[split,profile] = dict(lists=lists,params=params,methods=methods,versions=meta['models'],
                                          split=split,profile=profile,metrics=stats),pads
        if details:
            raise ValueError(f'{split} 含额外推荐行')
    return batches


def check_scores(batches, split, train, truth):
    """从评分原始记录重算每个用户的名次和得分，写入首个批次前完成。"""
    version = batches[split,'fixed10'][0]['versions'][ITEM]
    model = Recommender(train,aliases={} if version==1 else None)
    by_user = [set() for _ in range(944)]
    for u,m in truth:
        by_user[u].add(m)
    actual = {}
    for (dataset,profile),(config,pads) in batches.items():
        if dataset!=split:
            continue
        for method,L in config['params'].items():
            if (method,L) not in actual:
                stats,lists,_,_ = score(model,method,L,by_user,9430)
                actual[method,L] = stats,lists
            stats,lists = actual[method,L]
            label = f'{split} {profile} {method}'
            for u,(got,want) in enumerate(zip(config['lists'][method],lists,strict=True),1):
                for rank,((m,value),(movie,expected)) in enumerate(zip(got,want,strict=True),1):
                    if m!=movie or not db.close_score(value,expected):
                        raise ValueError(f'{label} 用户 {u} 第 {rank} 名电影或得分与训练集不一致')
            keys = ('users','hits','precision','recall','ndcg','coverage')
            if (stats['fallback_slots']!=pads[method] or
                    any(not db.close_score(stats[k],v) for k,v in zip(keys,config['metrics'][method],strict=True))):
                raise ValueError(f'{label} 汇总指标与复算结果不一致')


def check_queries(con, runs, batches):
    latest,joined,audits = [],[],[]
    c = con.cursor()
    for query in db.queries():
        if isinstance(con,sqlite3.Connection):
            query = query.replace('SET NOCOUNT ON;','')
            if 'TOP (10)' in query:
                query = query.replace('TOP (10)','').rstrip('; \n')+' LIMIT 10'
        c.execute(query)
        cols = [col[0] for col in c.description]
        rows = [dict(zip(cols,r)) for r in c.fetchall()]
        if 'forbidden_seen' in cols:
            audits = [r for r in rows if r['run_id'] in runs]
        elif 'params' in cols:
            joined = [r for r in rows if r['run_id'] in runs]
        elif cols[0]=='rank_no':
            latest = rows
    expected = {(run,m) for run,key in runs.items() for m in batches[key][0]['methods']}
    if len(audits)!=len(expected) or len(joined)!=len(expected)*10 or len(latest)!=10:
        raise ValueError('汇总、关联查询或最新推荐的返回行数不符')
    seen = set()
    for r in audits:
        key = runs[r['run_id']]
        config,pads = batches[key]
        method = r['method']
        if (r['split_id']!=key[0] or r['recommendations']!=9430 or r['forbidden_seen']
                or r['actual_hits']!=config['metrics'][method][1] or pads[method]!=r['fallback_slots']):
            raise ValueError(f'{key} {method} 训练交集、命中或补位数不一致')
        seen.add((r['run_id'],method))
        param = parameters(method,config['params'][method])
        r.update(profile=key[1],L=param.get('L',0),model_version=config['versions'][method])
        if EASE in config['methods']:
            r['lambda'] = param.get('lambda','')
        r.update(zip(('valid_users','hits','precision','recall','ndcg','coverage'),config['metrics'][method]))
    if seen!=expected:
        raise ValueError('跨批次模型集合不符')
    for r in joined:
        key = runs[r['run_id']]
        config,_ = batches[key]
        method = r['method']
        m,score = config['lists'][method][0][r['rank_no']-1]
        if ((r['split_id'],r['profile'])!=key or r['user_id']!=1 or r['movie_id']!=m
                or not db.close_score(r['score'],score) or json.loads(r['params'])!=parameters(method,config['params'][method])):
            raise ValueError('用户 1 的批次关联不一致')
    titles = dict(con.cursor().execute('SELECT movie_id,title FROM dbo.Movies').fetchall())
    ref = batches[runs[max(runs)]][0]['lists'][ITEM][0]
    for rank,(r,(m,score)) in enumerate(zip(latest,ref,strict=True),1):
        if r['rank_no']!=rank or r['title']!=titles[m] or not db.close_score(r['score'],score):
            raise ValueError(f'最新 ItemCF 榜单第 {rank} 名不一致')
    return audits


def verify_runs(con, folder, archive, source):
    with zipfile.ZipFile(archive) as z:
        base,test = ([tuple(map(int,r.split())) for r in z.read('ml-100k/ub.'+suffix).splitlines()]
                     for suffix in ('base','test'))
    _,_,raw,parts = db.source(folder)
    validate_split(raw,base,test,set(range(1,944)),label='ub')
    ub = [(r[0],r[1],part) for part,rows in [('A',base),('T',test)] for r in rows]
    ua = [(*r,p) for r,(_,_,p) in zip(raw,parts,strict=True)]
    truth = {'ua':{(u,m) for u,m,r,_,p in ua if p=='T' and r>=4},
             'ub':{(u,m) for u,m,r,_ in test if r>=4}}
    batches = load_batches(source,truth)
    check_scores(batches,'ua',((u,m,r) for u,m,r,_,p in ua if p in ('A','V')),truth['ua'])
    check_scores(batches,'ub',((u,m,r) for u,m,r,_ in base),truth['ub'])
    plan = json.loads((source/'selection.json').read_bytes())
    if plan['source']==INDEPENDENT:
        a,v = validation_split(base)
        ub = [(u,m,p) for p,group in [('A',a),('V',v),('T',test)] for u,m,_,_ in group]
        ua_parts = [[r[:4] for r in ua if r[4]==p] for p in 'AVT']
        for ds,parts_for_split in [('ua',ua_parts),('ub',(a,v,test))]:
            if partition_record(*parts_for_split)!=split_plan(plan,ds)['partition']:
                raise ValueError(f'{ds} 训练、验证或测试划分与选参记录不一致')
    db.initialize(con,folder,ub=ub)
    checks = db.constraints(con)
    runs = {}
    last = con.cursor().execute('SELECT MAX(run_id) FROM dbo.Runs').fetchone()[0] or 0
    for _ in range(2):
        for key,(config,_) in batches.items():
            last = max(last+1,time.time_ns()//1000)
            db.write_recommendations(con,run=last,**config)
            runs[last] = key
    # 两轮全部完成后，再按原始 CSV 和各自的训练划分逐条回读历史批次。
    db.check_source(con,db.source(folder))
    db.ensure_split(con,'ub',ub)
    count = 0
    for run,key in runs.items():
        config,_ = batches[key]
        models = {m:(config['versions'][m],json.dumps(parameters(m,config['params'][m])),*config['metrics'][m])
                  for m in config['methods']}
        expected = db.details(config['lists'],set(range(1,944)),10)
        count += db.readback(con,run,(SHA,*key,42,10,4),models,expected)
    audits = check_queries(con,runs,batches)
    return dict(engine='SQLite' if isinstance(con,sqlite3.Connection) else 'SQL Server',
                entity_filter_checked=batches['ua','fixed10'][0]['versions'][ITEM]==2,
                schema_version=3,rounds=2,batches=len(runs),model_results=len(audits),readback_rows=count,
                forbidden_seen=sum(r['forbidden_seen'] for r in audits),constraints=checks,
                scores_recomputed=sum(len(row) for config,_ in batches.values()
                                      for group in config['lists'].values() for row in group),
                latest_itemcf_checked=True,index_benchmark_run=False),audits


TASKS = ('database','console','browser')


def browser(archive):
    result = subprocess.check_output(['node',str(ROOT/'tests'/'interaction.cjs'),str(archive)],
                                     cwd=ROOT,text=True,timeout=180)
    return json.loads(result)


def run(destination, *, use_sql=False, source=None, tasks=None):
    target = unused_path(destination)
    selected = set(TASKS if tasks is None else tasks)
    if not selected or not selected.issubset(TASKS):
        raise ValueError('第三阶段任务无效')
    if use_sql and ('database' not in selected or not os.environ.get('T1_DB')):
        raise ValueError('SQL Server 实验需选择 database 并用 T1_DB 显式指定独立测试库')
    source = model_source(source) if selected-{'browser'} else None
    if source is not None:
        print('第二阶段输入',source,flush=True)
    status,inputs = {},{}
    with staged_output(target) as work:
        archive = prepare(work,offline=True)
        out = work/'results'
        for task in TASKS:
            if task not in selected:
                continue
            print('开始', task, flush=True)
            try:
                if task=='database':
                    meta = verify_manifest(source)
                    inputs.update(meta.get('output_sha256') or model_hashes(source))
                    inputs['run.json'] = hashlib.sha256((source/'run.json').read_bytes()).hexdigest()
                    with closing(db.open_database() if use_sql else db.offline()) as con:
                        report,rows = verify_runs(con,work/'data',archive,source)
                    write_json(out/'database.json',report)
                    write_rows(out/'batches.csv',rows)
                elif task=='console':
                    from interaction import benchmark
                    verify_batch(source)
                    inputs['selection.json'] = hashlib.sha256((source/'selection.json').read_bytes()).hexdigest()
                    write_json(out/'console.json',benchmark(work/'data',source=source))
                else:
                    write_json(out/'browser.json',browser(archive))
                status[task] = {'status':'PASS'}
            except Exception as exc:
                # 单项失败仍保留其余结果。调用方会在发布记录后收到非零退出码。
                status[task] = {'status':'FAIL','error':f'{type(exc).__name__}: {exc}'}
                print(task,status[task]['error'],flush=True)
        failed = [name for name,result in status.items() if result['status']=='FAIL']
        write_json(out/'run.json',dict(status='FAIL' if failed else 'PASS',tasks=status,
                   python=platform.python_version(),platform=platform.platform(),dataset_sha256=SHA,
                   sqlite=sqlite3.sqlite_version if 'database' in selected and not use_sql else None,
                   source='../stage2' if source==target.parent/'stage2' else str(source) if source else None,
                   inputs=inputs))
    if failed:
        raise RuntimeError(f'任务失败 {", ".join(failed)}，已保存各项状态和可用结果到 {target}')
    print('PASS',target)
