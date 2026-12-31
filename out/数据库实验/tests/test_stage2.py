"""第二阶段单元测试和全量产物复核。T1_STAGE2_DIR 可指定另一次实验的输出目录。"""
import csv
import hashlib
from itertools import groupby
import json
import math
import os
import random
from pathlib import Path
from statistics import mean, median
import sys
import tempfile
import unittest
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
sys.path.insert(0,str(ROOT/'experiments'))
import benchmarks
import rating_weights
from prepare import prepare, model_source, result_source, POSTPROCESS, MOVIE_ALIASES, movie_aliases
from model import POPULAR, ITEM, IUF, WEIGHTED, METHODS, EASE, EASE_GRID, Recommender
import stage2


class RecommendationTests(unittest.TestCase):
    def test_alias_identity_uses_complete_metadata(self):
        items = [['4','Title','1999','url','1'],['1','Title','1999','url','1'],
                 ['2','Title','1999','url','0'],['3','Title','1999','other','1']]
        self.assertEqual(movie_aliases(items),{4:1})
        self.assertRaises(ValueError,Recommender,[],(2,3),aliases={2:1,3:2})
        self.assertRaises(ValueError,Recommender,[],(2,3),aliases={4:1})

    def test_rerank_before_truncation_and_popular_fill(self):
        # 2、3 是同一部电影，3 的相似度高，2 的热度高。6 是已评影片 5 的别名。
        train = [(1,1,5),(1,5,2),(2,1,5),(2,2,5),(2,3,5),(2,4,5),(2,6,5),
                 (3,2,5),(4,2,4),(3,4,4),(4,6,5),(4,7,5)]
        model = Recommender(train,(4,8),aliases={3:2,6:5})
        old = Recommender(train,(4,8))
        np.testing.assert_array_equal(model.ratings,old.ratings)
        np.testing.assert_array_equal(model.neighbors(False)[0],old.neighbors(False)[0])
        self.assertEqual(model.recommend(POPULAR,0,4,user_id=1)[0][0],[(2,3),(4,2),(7,1),(8,0)])
        for method in METHODS[1:]:
            for key in (None,'adaptive','binary','raw','centered'):
                with self.subTest(method=method,key=key):
                    full,fp = model.recommend(method,7,10,weights=key)
                    single,pads = model.recommend(method,7,10,user_id=1,weights=key)
                    self.assertEqual((full[0],fp[0]),(single[0],pads[0]))
                    self.assertEqual([m for m,_ in single[0]],[3,4,7,8])
                    self.assertEqual(pads,[2])
                    top,pads=model.recommend(method,7,2,user_id=1,weights=key)
                    self.assertEqual(top[0],single[0][:2])
                    self.assertEqual(pads,[0])
        empty = Recommender([(1,1,4),(1,3,1)],(1,3),aliases={2:1})
        self.assertEqual(empty.recommend(ITEM,2),([[]],[0]))

    def test_iuf_high_scores_only_and_original_denominator(self):
        # 用户 1、2 都喜欢电影 1、2，另有一次低分仅影响已评过滤。
        rows = [(1,1,4),(1,2,5),(1,3,1),(2,1,5),(2,2,4),(2,3,5),(3,1,4)]
        m = Recommender(rows,(4,4))
        with np.errstate(divide='raise',invalid='raise'):
            classic,_ = m.neighbors(False)
            weighted,_ = m.neighbors(True)
        self.assertAlmostEqual(classic[0,1],2/math.sqrt(6))
        self.assertAlmostEqual(weighted[0,1],(1/math.log(3)+1/math.log(4))/math.sqrt(6))
        self.assertTrue(np.isfinite(weighted).all())
        self.assertFalse(weighted[3].any())
        self.assertFalse(weighted.diagonal().any())

    def test_rating_weight_changes_ranking_only(self):
        rows = [(1,1,4),(1,2,5),(2,1,5),(2,3,5),(3,2,4),(3,4,5)]
        m = Recommender(rows,(3,5))
        normal,_ = m.recommend(IUF,2,k=2)
        weighted,_ = m.recommend(WEIGHTED,2,k=2)
        self.assertEqual([i for i,_ in normal[0]],[3,4])
        self.assertEqual([i for i,_ in weighted[0]],[4,3])
        self.assertAlmostEqual(weighted[0][0][1],2*normal[0][1][1])
        for method in METHODS:
            L = 0 if method==POPULAR else 2
            original = m.recommend(method,L)
            self.assertEqual(m.recommend(method,L,weights='adaptive'),original)
            for key in ('raw','centered','binary'):
                m.recommend(method,L,weights=key)
            self.assertEqual(m.recommend(method,L),original)
        self.assertEqual(m.recommend(WEIGHTED,2,k=2,weights='binary')[0],normal)
        self.assertRaises(ValueError,m.recommend,ITEM,2,weights='bad')

    def test_centered_cancellation_and_fallback_scores(self):
        # 电影 3 获得大小相等的正负贡献，电影 4 只有负贡献。
        m = Recommender([(1,1,3),(1,2,1),(2,1,5),(2,2,5),(2,3,5),
                         (3,1,5),(3,5,5),(4,2,5),(4,4,5)],(4,5))
        for strategy in ('adaptive','centered'):
            items,pads = m.recommend(ITEM,4,user_id=1,weights=strategy)
            self.assertEqual(pads,[2])
            self.assertEqual(items[0][0][0],5)
            self.assertEqual(items[0][1:],[(3,0.),(4,0.)])

    def test_fallback_and_empty_truth(self):
        m = Recommender([(1,1,2),(2,2,4),(2,3,4)],(2,5))
        for method in METHODS:
            stats,lists,pads,details = stage2.score(m,method,0 if method==POPULAR else 2,
                                                   [set(),{3},set()],1)
            self.assertEqual(stats['users'],1)
            self.assertEqual(stats['covered'],5)
            self.assertEqual(stats['coverage'],1.)
            self.assertEqual(set(details),{1})
            self.assertEqual(pads[0],0 if method==POPULAR else 4)
            self.assertEqual([i for i,s in lists[0]],[2,3,4,5])

    def test_selection_order_and_incomplete_grid(self):
        rows = [dict(method=ITEM,L=l,recall=r,precision=p) for l,r,p in
                [(40,.1,.9),(20,.2,.4),(10,.2,.4),(5,.2,.3)]]
        self.assertEqual(stage2.select(rows,ITEM,(5,10,20,40)),10)
        self.assertRaises(ValueError,stage2.select,rows,ITEM,(5,10,20,40,80))

    def test_existing_results_protected(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertRaises(FileExistsError,stage2.run,None,None,Path(directory))


def read_csv(path):
    with path.open(encoding='utf8',newline='') as f:
        return list(csv.DictReader(f))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RatingWeightTests(unittest.TestCase):
    def test_weights_use_only_observed_ratings(self):
        ratings = np.array([[0,0,0],[1,3,0],[3,3,0],[4,4,0],[1,4,5]],dtype=np.uint8)
        with np.errstate(all='raise'):
            for strategy,expected in [
                ('binary',[[0,0,0],[0,0,0],[0,0,0],[1,1,0],[0,1,1]]),
                ('raw',ratings),
                ('centered',[[0,0,0],[-1,1,0],[0,0,0],[0,0,0],[-7/3,2/3,5/3]]),
                ('adaptive',[[0,0,0],[-1,1,0],[0,0,0],[1,1,0],[0,1,1]])]:
                np.testing.assert_allclose(rating_weights.weights(ratings,strategy),expected)
        self.assertRaises(ValueError,rating_weights.weights,ratings,'unknown')

    def test_fixed_neighbors_and_holdout_isolation(self):
        train = [(1,1,1,1),(1,2,3,2),(2,1,5,3),(2,3,4,4),(3,2,4,5),(3,4,5,6)]
        def rankings(movie):
            return {key:(users[0]['top10'],users[0]['fallback_slots'])
                    for key,_,users,_ in rating_weights.compare(train,[(1,movie,4,7)],(3,5))}
        expected = {'binary':('3 4 5',3),'raw':('4 3 5',1),
                    'centered':('4 3 5',2),'adaptive':('4 3 5',2)}
        self.assertEqual(rankings(4),expected)
        self.assertEqual(rankings(3),expected)
        self.assertRaisesRegex(ValueError,'重叠',rankings,1)
        self.assertEqual(METHODS,(POPULAR,ITEM,IUF,WEIGHTED))

    def test_weight_output_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp)/'users.csv'
            marker.write_bytes(b'keep')
            self.assertRaises(FileExistsError,rating_weights.run,Path(tmp))
            self.assertEqual(marker.read_bytes(),b'keep')

    def test_weight_results_and_formal_baselines(self):
        self.verify_run(by_id=True)

    def test_weight_results_with_entity_filter(self):
        self.verify_run(by_id=False)

    def verify_run(self,by_id):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/'weights'
            rating_weights.run(out,by_id=by_id)
            # 用官方原包现算未指定策略的 ItemCF，对照显式二值策略的全部榜单。
            inputs = Path(tmp)/'inputs'
            archive = prepare(inputs,offline=True)
            controls = {}
            for d,s,train,test in rating_weights.partitions(inputs/'data',archive):
                base = Recommender((r[:3] for r in train),aliases={} if by_id else None)
                ref,lists,_,_ = stage2.score(base,ITEM,10,stage2.holdout(test,943),len(test))
                controls[d,s] = ref,[' '.join(str(m) for m,_ in items) for items in lists]
            summary = json.loads((out/'summary.json').read_bytes())
            self.assertEqual(summary['postprocess'],'movie_id' if by_id else POSTPROCESS)
            for name,sha in summary['output_sha256'].items():
                self.assertEqual(digest(out/name),sha)
            metrics = read_csv(out/'metrics.csv')
            timings = read_csv(out/'timings.csv')
            users = read_csv(out/'users.csv')
        self.assertEqual((len(metrics),len(timings),len(users)),(12,48,12*943))
        self.assertEqual(len(summary['example_685']),12)
        def index(r):
            return r['dataset'],r['split'],r['strategy']
        groups = {key:list(rows) for key,rows in groupby(users,index)}
        self.assertEqual(set(groups),{(d,s,k) for d,s in [('ua','V'),('ua','T'),('ub','T')]
                                      for k in rating_weights.STRATEGIES})
        for row in metrics:
            d,s,k = key = index(row)
            records = groups[key]
            self.assertEqual([int(r['user_id']) for r in records],list(range(1,944)))
            valid = [r for r in records if int(r['relevant'])]
            self.assertEqual(len(valid),int(row['users']))
            self.assertEqual(sum(int(r['hits']) for r in valid),int(row['hits']))
            for metric in ('precision','recall','ndcg'):
                self.assertAlmostEqual(mean(float(r[metric]) for r in valid),float(row[metric]))
                self.assertEqual(records[684][metric],'')
            self.assertEqual(int(records[684]['fallback_slots']),10 if k=='binary' else 0)
            self.assertEqual(sum(int(r['fallback_slots']) for r in records),int(row['fallback_slots']))
            covered = set()
            for r in records:
                ids = r['top10'].split()
                self.assertEqual(len(ids),10)
                self.assertEqual(len(set(ids)),10)
                if not by_id:
                    self.assertEqual(len({MOVIE_ALIASES.get(int(m),int(m)) for m in ids}),10)
                self.assertEqual(int(r['fallback_slots'])+int(r['personalized']),10)
                covered.update(ids)
            self.assertEqual(len(covered),int(row['covered']))
            samples = [float(r['ms']) for r in timings if index(r)==key]
            self.assertEqual(len(samples),4)
            self.assertEqual(median(samples),float(row['median_ms']))
            if k=='adaptive':
                for b,a,c in zip(groups[d,s,'binary'],records,groups[d,s,'centered']):
                    ref = b if int(b['likes']) else c
                    self.assertEqual(a['top10'],ref['top10'])
                    self.assertEqual(a['fallback_slots'],ref['fallback_slots'])
            if k=='binary':
                ref,expected = controls[d,s]
                self.assertEqual([r['top10'] for r in records],expected)
                for field in ('hits','users','covered','fallback_slots','precision','recall','ndcg'):
                    self.assertAlmostEqual(float(ref[field]),float(row[field]))
            if k=='binary' and not by_id and s=='T':
                self.assertEqual(int(row['hits']),{'ua':1158,'ub':1153}[d])


class ExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = model_source(os.environ.get('T1_STAGE2_DIR'))
        cls.plan = json.loads((cls.out/'selection.json').read_text(encoding='utf8'))
        cls.dedup = json.loads((cls.out/'clean.json').read_bytes()).get('postprocess')==POSTPROCESS
        cls.metrics = read_csv(cls.out/'metrics.csv')
        cls.methods = stage2.methods_for(cls.plan)

    def test_reuse_frozen_plan_only_from_verified_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            stage2.reuse_plan(self.out,dest)
            for name in ('validation.csv','selection.json'):
                self.assertEqual((dest/name).read_bytes(),(self.out/name).read_bytes())
            # 只有两张选参表的目录不足以证明其来源。
            target = dest/'output'
            target.mkdir()
            with self.assertRaisesRegex(ValueError,'缺少实验摘要清单'):
                stage2.reuse_plan(dest,target)
            self.assertEqual(list(target.iterdir()),[])

    def test_benchmark_completeness(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            self.assertEqual(benchmarks.summarize(self.out/'bench.csv',dest),240)
            for name in ('hash_stats.csv','bench_summary.csv'):
                self.assertEqual(read_csv(dest/name),read_csv(self.out/name))
            rows = read_csv(dest/'bench_summary.csv')
            self.assertEqual(len(rows),120)
            self.assertTrue(all(int(r['trials'])==10 and float(r['iqr_ms'])>=0 for r in rows))
            space = {r['store']:int(r['bytes']) for r in rows if r['n']=='100000'}
            self.assertGreater(space['indexed'],space['hash'])
            self.assertEqual(space['sorted'],space['array'])
            for r in read_csv(dest/'hash_stats.csv'):
                if r['n']=='100000':
                    self.assertEqual((r['occupied'],r['max_chain']),('70249','7'))

    def test_validation_frozen_before_reuse(self):
        rows = read_csv(self.out/'validation.csv')
        plan = self.plan
        run = json.loads((self.out/'run.json').read_text(encoding='utf8'))
        self.assertEqual(plan['validation_sha256'],digest(self.out/'validation.csv'))
        self.assertEqual(run['splits']['selection_sha256'],digest(self.out/'selection.json'))
        grids = stage2.validation_grids(rows,plan)
        independent = plan['source']==stage2.INDEPENDENT
        self.assertEqual(set(grids),{'ua','ub'} if independent else {'ua'})
        if EASE in self.methods:
            self.assertEqual(plan['validation_postprocess'],POSTPROCESS)
        for ds in grids:
            part = stage2.split_plan(plan,ds)
            profiles = part['profiles']
            group = [r for r in rows if r['dataset']==ds]
            self.assertEqual(len(group),34+(len(EASE_GRID) if EASE in self.methods else 0))
            self.assertEqual(part['original_itemcf'],10 if ds=='ua' else 80)
            users = '912' if ds=='ua' else '910'
            self.assertTrue(all((r['split'],r['train_rows'],r['eval_rows'],r['users'])
                                ==('V','72456','18114',users) for r in group))
            for m in self.methods[1:]:
                subset = [r for r in group if r['method']==m]
                params = EASE_GRID if m==EASE else stage2.GRID
                self.assertEqual(sorted(map(stage2.row_param,subset)),list(params))
                winner = max(subset,key=lambda r:(float(r['recall']),float(r['precision']),-stage2.row_param(r)))
                self.assertEqual(profiles['selected'][m],stage2.row_param(winner))
                if m==EASE:
                    self.assertEqual(profiles['fixed10'][m],300)
        self.assertEqual(len(self.metrics),4*len(self.methods))
        for r in self.metrics:
            profiles = stage2.split_plan(plan,r['dataset'])['profiles']
            self.assertEqual(stage2.row_param(r),profiles[r['profile']][r['method']])

    def test_independent_splits_from_original_and_wrong_plan_rejected(self):
        source = model_source()
        plan = json.loads((source/'selection.json').read_bytes())
        self.assertEqual(plan['source'],stage2.INDEPENDENT)
        archive = next(p/'ml-100k.zip' for p in (ROOT,ROOT.parent.parent) if (p/'ml-100k.zip').is_file())
        with zipfile.ZipFile(archive) as z:
            for ds in ('ua','ub'):
                def pairs(role):
                    return {tuple(map(int,r.split()[:2])) for r in z.read(f'ml-100k/{ds}.{role}').splitlines()}
                base,test = pairs('base'),pairs('test')
                rng = random.Random(42)
                val = set()
                for _,items in groupby(sorted(base),lambda k:k[0]):
                    group = list(items)
                    val.update(rng.sample(group,round(.2*len(group))))
                self.assertFalse(base & test)
                self.assertEqual([len(base-val),len(val),len(test)],[72456,18114,9430])
                record = stage2.partition_record(base-val,val,test)
                self.assertEqual(record,plan['datasets'][ds]['partition'])
        rows = read_csv(source/'validation.csv')
        self.assertRaises(ValueError,stage2.validation_grids,[r for r in rows if r['dataset']=='ua'],plan)
        ua,ub = plan['datasets']['ua'],plan['datasets']['ub']
        ub['profiles'] = ua['profiles']
        self.assertRaisesRegex(ValueError,'选参结果',stage2.validation_grids,rows,plan)
        plan['datasets']['ub'] = ua
        self.assertRaisesRegex(ValueError,'来源',stage2.methods_for,plan)

    def test_fixed_baselines_and_counterexamples(self):
        expected = {POPULAR:(696,90), ITEM:(1160,394), IUF:(1296,371), WEIGHTED:(1264,407)}
        if self.dedup:
            expected = {POPULAR:(696,90), ITEM:(1158,398), IUF:(1296,367), WEIGHTED:(1260,403)}
        if EASE in self.methods:
            expected[EASE]=(1630,331)
        actual = {r['method']:(int(r['hits']),int(r['covered'])) for r in self.metrics
                  if r['dataset']=='ua' and r['profile']=='fixed10'}
        self.assertEqual(actual,expected)
        examples = json.loads((self.out/'counterexamples.json').read_text(encoding='utf8'))
        worst = next(r['cases'] for r in examples if r['dataset']=='ua'
                     and r['profile']=='fixed10' and r['method']==ITEM)
        self.assertEqual({u['user_id'] for u in worst},{369,613})
        user_rows = read_csv(self.out/'ua_users.csv')
        user685 = next(r for r in user_rows if r['method']==ITEM and
                       r['profile']=='fixed10' and r['user_id']=='685')
        self.assertEqual(user685['fallback_slots'],'10')

    def test_group_totals_and_tied_losses(self):
        groups = read_csv(self.out/'groups.csv')
        examples = json.loads((self.out/'counterexamples.json').read_text(encoding='utf8'))
        self.assertEqual(len(groups),20*len(self.methods))
        for name in ('ua','ub'):
            users = read_csv(self.out/f'{name}_users.csv')
            for summary in [r for r in examples if r['dataset']==name]:
                def same(r):
                    return all(r[k]==summary[k] for k in ('dataset','method','profile'))
                valid = [r for r in users if same(r) and int(r['relevant'])]
                worst = min(int(r['delta_hits']) for r in valid)
                worst_ids = {int(r['user_id']) for r in valid if int(r['delta_hits'])==worst<0}
                self.assertEqual(worst_ids,{r['user_id'] for r in summary['cases']})
                bands = [r for r in groups if same(r) and r['history_band']!='all']
                self.assertEqual(sum(int(r['users']) for r in bands),len(valid))
                for band in bands:
                    self.assertEqual(sum(int(band[k]) for k in ('better','equal','worse')),int(band['users']))
                self.assertEqual(sum(int(b['hits']) for b in bands),sum(int(x['hits']) for x in valid))

    def test_exports_against_original_holdouts(self):
        # 独立从原包逐行检查，避免把模型自己的评分数组当成真值。
        archive = ROOT/'ml-100k.zip'
        if not archive.exists():
            archive = ROOT.parent.parent/'ml-100k.zip'
        tests = []
        with zipfile.ZipFile(archive) as z:
            for name in ('ua','ub'):
                base = {tuple(map(int,r.split()[:2])) for r in z.read('ml-100k/'+name+'.base').splitlines()}
                held = {tuple(map(int,r.split()[:2])):int(r.split()[2])
                        for r in z.read('ml-100k/'+name+'.test').splitlines()}
                self.assertEqual((len(base),len(held)),(90570,9430))
                self.assertFalse(base.intersection(held))
                tests.append(set(held))
                self.verify_lists(name,base,held)
        self.assertFalse(tests[0] & tests[1])

    def verify_lists(self,name,base,held):
        entity = lambda m: MOVIE_ALIASES.get(m,m)
        rated = {(u,entity(m)) for u,m in base} if self.dedup else set()
        relevant = [0]*944
        for (u,m),r in held.items():
            relevant[u] += int(r>=4)
        totals = { (r['profile'],r['method']):r for r in self.metrics if r['dataset']==name }
        user_info = {(r['profile'],r['method'],int(r['user_id'])):r
                     for r in read_csv(self.out/f'{name}_users.csv')}
        self.assertEqual(len(user_info),2*len(self.methods)*943)
        weights = [1/math.log2(i+2) for i in range(10)]
        with (self.out/f'{name}_recommendations.csv').open(encoding='utf8') as f:
            for key,records in groupby(csv.DictReader(f),lambda r:(r['profile'],r['method'])):
                metric = totals.pop(key)
                coverage, evaluated, pads = set(), [], []
                for u,items in groupby(records,lambda r:int(r['user_id'])):
                    user = user_info.pop((*key,u))
                    row = list(items)
                    self.assertEqual({stage2.row_param(r) for r in row+[user]}, {stage2.row_param(metric)})
                    ids = [int(r['movie_id']) for r in row]
                    self.assertEqual([int(r['rank']) for r in row],list(range(1,11)))
                    self.assertEqual(len(set(ids)),10)
                    self.assertTrue(all(1<=m<=1682 and (u,m) not in base for m in ids))
                    if self.dedup:
                        self.assertEqual(len({entity(m) for m in ids}),10)
                        self.assertFalse(any((u,entity(m)) in rated for m in ids))
                    coverage.update(ids)
                    pad = [int(r['is_fallback']) for r in row]
                    self.assertEqual(pad,sorted(pad))
                    self.assertEqual(pad,[int(key[1]!=POPULAR and float(r['score'])==0) for r in row])
                    self.assertEqual(sum(pad),int(user['fallback_slots']))
                    pads.append(sum(pad))
                    flags = [int(held.get((u,m),0)>=4) for m in ids]
                    self.assertEqual(flags,[int(r['hit']) for r in row])
                    hits = sum(flags)
                    self.assertEqual(hits,int(user['hits']))
                    if relevant[u]:
                        ndcg = sum(w*h for w,h in zip(weights,flags))/sum(weights[:relevant[u]])
                        self.assertAlmostEqual(ndcg,float(user['ndcg']))
                        self.assertAlmostEqual(hits/relevant[u],float(user['recall']))
                        self.assertAlmostEqual(hits/10,float(user['precision']))
                        evaluated.append((hits,hits/10,hits/relevant[u],ndcg))
                    else:
                        self.assertEqual(user['ndcg'],'')
                self.assertEqual(len(pads),943)
                self.assertEqual(sum(pads),int(metric['fallback_slots']))
                self.assertEqual(sum(n>0 for n in pads),int(metric['fallback_users']))
                self.assertEqual(len(evaluated),int(metric['users']))
                self.assertEqual(len(coverage),int(metric['covered']))
                self.assertAlmostEqual(len(coverage)/1682,float(metric['coverage']))
                self.assertEqual(sum(x[0] for x in evaluated),int(metric['hits']))
                for i,field in enumerate(('precision','recall','ndcg'),1):
                    self.assertAlmostEqual(mean(x[i] for x in evaluated),float(metric[field]))
        self.assertFalse(totals)
        self.assertFalse(user_info)


if __name__ == '__main__':
    unittest.main()
