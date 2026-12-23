"""从项目目录运行 python -B -m unittest discover -s tests -v。

仅使用临时目录和内存库。浏览器测试还需要本机 Node.js、playwright 模块、Chrome
和官方数据包。模块不在默认搜索路径时可设置 NODE_PATH，浏览器可用 CHROME_PATH 指定。
"""
import csv
import json
import os
from pathlib import Path
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import charts
import console
import db
import model
import prepare
import run


# 11 个桶时 (1,1)、(3,3)、(4,6) 在同一条链，用户 1 的候选 3 和 4 同票。
SAMPLE = [(1,1,5),(1,2,2),(2,3,4),(2,4,5),(3,3,5),(3,5,5),(4,4,5),(4,6,3)]


class ModelTests(unittest.TestCase):
    def test_no_likes_and_no_cooccurrence(self):
        # 用户 1 只喜欢 1，用户 2 只喜欢 3，用户 3 没有高分。电影 4 没有受众。
        rows = [(1,1,4),(1,2,2),(2,3,5),(3,2,1)]
        with model.np.errstate(divide='raise', invalid='raise'):
            cf = model.predict(rows, 2, shape=(3,4), k=3)
        self.assertEqual(cf[0], [(3,0),(4,0)])
        self.assertEqual(cf[2], [(1,0),(3,0),(4,0)])
        self.assertEqual(model.predict([(1,1,1)], 2, shape=(1,1)), [[]])

    def test_partial_fallback(self):
        rows = [(1,1,4),(2,1,4),(2,3,5),(3,2,5)]
        items = model.predict(rows, 1, shape=(3,4), k=2)[0]
        self.assertEqual([m for m,_ in items], [3,2])
        self.assertAlmostEqual(items[0][1], 1/2**.5)
        self.assertEqual(items[1][1], 0)

    def test_rank_sensitive_metric(self):
        front = [(m,0) for m in range(1,11)]
        truth = [set(),{1,2,3},set()]
        a, ra = model.evaluate([front,front],truth)
        b, rb = model.evaluate([front[::-1],front],truth)
        self.assertEqual(a, b)
        self.assertEqual(a,(1,3,.3,1.))
        self.assertEqual(ra[0][-1], 1.)
        self.assertGreater(ra[0][-1], rb[0][-1])
        self.assertRaises(ValueError, model.ranking_metrics, [(1,0),(1,0)], {1})

    def test_invalid_split_and_reference(self):
        self.assertRaises(ValueError, prepare.validate_split, [], [], [], {1})
        rows = [(1,1,5,1)]*100000
        self.assertRaisesRegex(ValueError, '10 条评分',prepare.validate_split,rows,rows,[],{1})
        with tempfile.TemporaryDirectory() as temp:
            ref = Path(temp)/'ref.csv'
            for records in ('1,2\n1,2\n','2,3\n','1,9\n2,3\n'):
                ref.write_text('user_id,movies\n'+records,encoding='utf8')
                self.assertRaises(ValueError,model.check_reference,ref,[[(2,1)],[(3,1)]])


class DatabaseTests(unittest.TestCase):
    """用 SQLite 的 dbo 附加库执行生产写入与回读 SQL，检查事务边界。"""
    def setUp(self):
        self.con = db.offline()
        self.addCleanup(self.con.close)
        db.schema(self.con,create=True)
        self.con.executescript("""
            INSERT INTO dbo.Users VALUES (1,20,'M','a'),(2,25,'F','b');
            INSERT INTO dbo.Movies VALUES (1,'a',NULL),(2,'b',NULL),(3,'c',NULL),(4,'d',NULL);
            INSERT INTO dbo.Ratings VALUES (1,1,5,1),(1,2,4,2),(1,3,5,3);
            INSERT INTO dbo.SplitSets VALUES ('ua');
            INSERT INTO dbo.RatingSplits VALUES ('ua',1,1,'A'),('ua',1,2,'V'),('ua',1,3,'T');
        """)
        self.config = dict(k=2,params={'Popular':0,'ItemCF':10})
        self.lists = {'ItemCF':[[(3,.9),(4,.4)],[(1,.8),(2,.1)]],
                      'Popular':[[(3,0),(4,0)],[(1,1),(2,1)]]}
        self.assertEqual(db.write_recommendations(self.con,self.lists,10,**self.config),8)
        self.old = self.dump()

    def dump(self):
        return self.con.execute('SELECT * FROM dbo.Recommendations ORDER BY 1,2,3,4').fetchall()

    def rejected(self, message):
        with self.assertRaisesRegex(ValueError,message):
            db.write_recommendations(self.con,self.lists,11,**self.config)
        self.assertFalse(self.con.in_transaction)
        self.assertEqual(self.dump(),self.old)

    def test_repeated_success_and_test_movie(self):
        self.assertEqual(db.write_recommendations(self.con,self.lists,11,**self.config),8)
        self.assertEqual(len(self.dump()),16)

    def test_popular_votes_exclude_test_and_reject_wrong_score(self):
        self.lists['Popular'][0][0] = (3,1)
        self.rejected('票数与训练集')
        self.lists['Popular'][1][0] = (1,9999)
        self.lists['Popular'][0][0] = (3,0)
        self.rejected('票数与训练集')

    def test_missing_model_user_rank_or_duplicate(self):
        cf = self.lists.pop('ItemCF')
        self.rejected('模型')
        self.lists['ItemCF'] = cf[:1]
        self.rejected('用户')
        self.lists['ItemCF'] = cf
        cf[0] = [(3,.1)]
        self.rejected('不同的电影')
        cf[0].append((3,.2))
        self.rejected('不同的电影')

    def test_train_and_validation_movies_rollback(self):
        for film in (1,2):
            self.lists['ItemCF'][0][0] = (film,.9)
            self.rejected('训练电影')

    def test_missing_row_after_insert_rolls_back(self):
        self.con.execute("""CREATE TRIGGER dbo.skip_one BEFORE INSERT ON Recommendations
            WHEN NEW.user_id=2 AND NEW.rank_no=2 AND NEW.method='Popular'
            BEGIN SELECT RAISE(IGNORE); END""")
        self.rejected('缺行')

    def test_changed_score_after_insert_rolls_back(self):
        self.con.execute("""CREATE TRIGGER dbo.change_one AFTER INSERT ON Recommendations
            BEGIN UPDATE Recommendations SET score=42 WHERE run_id=NEW.run_id; END""")
        self.rejected('回读不一致')

    def test_reject_autocommit(self):
        if not hasattr(self.con,'autocommit'):
            self.skipTest('当前 sqlite3 无 autocommit 属性')
        self.con.autocommit=True
        self.rejected('自动提交')


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.baseline = prepare.result_source(baseline=True)
        self.bench = charts.read(self.baseline/'bench.csv')
        self.metrics = charts.read(self.baseline/'metrics.csv')

    def test_shuffled_rows_and_new_store(self):
        rows = self.bench + [dict(r,store='extra') for r in self.bench if r['store']=='array']
        baseline = charts.summarize(rows)
        random.Random(42).shuffle(rows)
        self.assertEqual(charts.summarize(rows),baseline)
        self.assertIn('extra',baseline[1])
        self.assertRaises(ValueError,charts.summarize,rows[1:])
        self.assertRaises(ValueError,charts.summarize,rows+rows[:1])

    def test_new_method_and_range(self):
        rows = self.metrics + [
            dict(split='V',method='ItemCF',L=1,precision=.12,recall=.1260),
            dict(split='V',method='New',L=150,precision=.17,recall=.2066),
            dict(split='T',method='New',L=150,precision=.17,recall=.20,users=934)]
        before = charts.split_metrics(rows)
        random.Random(42).shuffle(rows)
        validations,tests = charts.split_metrics(rows)
        self.assertEqual((validations,tests),before)
        self.assertEqual(tests['New'],(150,(.17,.20)))
        figure = charts.validation_plot(validations)
        self.addCleanup(charts.plt.close,figure)
        self.assertEqual(len(figure.axes),2)
        for ax,value in zip(figure.axes,(.1260,.2066)):
            self.assertIn(value,ax.lines[1].get_ydata())
            low,high = ax.get_ylim()
            self.assertLess(low,value)
            self.assertGreater(high,value)

    def test_incomplete_and_duplicate_metrics(self):
        for rows in (self.metrics[:-1],self.metrics[:2]+self.metrics[3:],self.metrics+self.metrics[:1]):
            self.assertRaises(ValueError,charts.split_metrics,rows)

    def test_generated_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            for name in ['metrics.csv','bench.csv','comparison.json']:
                shutil.copyfile(self.baseline/name,out/name)
            charts.main(out)
            script = (out/'summary.js').read_text(encoding='utf8')
            summary = json.loads(script.split('=',1)[1].strip().rstrip(';'))
            self.assertEqual(summary['better']+summary['worse']+summary['equal'],summary['users'])
            self.assertTrue(summary['batch'])
            self.assertTrue(all((out/(name+'.png')).is_file() for name in ('test','memory','timing','validation')))

    def test_changed_values_and_mismatched_summary(self):
        _,_,trials,medians = charts.summarize(self.bench)
        _,tests = charts.split_metrics(self.metrics)
        comparison = dict(best=10,better=420,equal=400,worse=114)
        tests['ItemCF'] = (10,(.2,tests['Popular'][1][1]+.05))
        result = charts.web_summary(medians,trials,self.metrics,tests,comparison)
        self.assertAlmostEqual(result['recall'],5.)
        self.assertEqual(result['better'],420)
        comparison['better'] = 100
        self.assertRaises(ValueError,charts.web_summary,medians,trials,self.metrics,tests,comparison)


class BuildAndRankingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        (cls.root/'src').mkdir()
        (cls.root/'data').mkdir()
        for name in run.C_FILES:
            shutil.copyfile(ROOT/'src'/name,cls.root/'src'/name)
        with (cls.root/'data/ratings.csv').open('w',newline='') as f:
            w = csv.writer(f)
            w.writerow(['user_id','movie_id','rating','timestamp'])
            w.writerows([(*r,1) for r in SAMPLE])
        cls.binary,cls.info = run.executable(cls.root)

    def console(self,store,commands):
        result = subprocess.run([str(self.binary),store],cwd=self.root,input=commands+'\nquit\n',
                                text=True,capture_output=True,check=True)
        return [line[2:] for line in result.stdout.splitlines()[1:-1]]

    def test_collision_rejection_and_ties(self):
        def bucket(u,m):
            return ((u*2654435761 ^ m*2246822519)&0xffffffff) % (len(SAMPLE)*4//3+1)
        self.assertEqual(len({bucket(1,1),bucket(3,3),bucket(4,6)}),1)
        commands = 'get 1 1\nget 3 3\nget 4 6\nget 1 5\nset 1 1 6\nset 1 1 0\nset 1 5 3\nget 1 1\ntop 1 1\ntop 1 1682'
        for store in ['hash','array','sorted','indexed']:
            lines = self.console(store,commands)
            self.assertEqual([s.split()[0] for s in lines[:4]],['5','5','3','0'])
            self.assertEqual(lines[4:7],['invalid or missing']*3)
            self.assertEqual(lines[7].split()[0],'5')
            self.assertEqual(lines[8].strip(),'3:2')
            self.assertEqual(len(lines[9].split()),1680)

    def test_popular_rankings(self):
        rankings = model.predict(SAMPLE,0,shape=(4,1682))
        expected = [[[m,int(score)] for m,score in row] for row in rankings]
        for store in ('array','hash','sorted','indexed'):
            lines = self.console(store,'\n'.join(f'top {u} 10' for u in range(1,5)))
            actual = [[[int(m),int(score)] for m,score in re.findall(r'(\d+):(\d+)',line)] for line in lines]
            self.assertEqual(actual,expected)

    def test_incremental_updates_match_full_scan(self):
        commands = []
        # 用户 1 未评过电影 6，因而能观察用户 4 改分对票数的影响。
        for r in [3,4,3,4,5,5,4,0,6]:
            commands.extend([f'set 4 6 {r}', 'get 4 6', 'filter 4 4', 'top 1 10'])
        commands = '\n'.join(commands)
        baseline = self.console('array',commands)
        for store in ('sorted','hash','indexed'):
            actual = self.console(store,commands)
            self.assertEqual(actual,baseline)
        for step,count in enumerate([0,1,0,1,1,1,1,1,1]):
            self.assertIn(f'6:{count}',baseline[step*4+3].split())

    def test_browser_and_js_ranking(self):
        if not shutil.which('node') or subprocess.run(
            ['node','-e',"require.resolve('playwright')"], cwd=ROOT/'tests',capture_output=True
        ).returncode:
            self.skipTest('网页测试需要 Node.js 和 Playwright，请检查 NODE_PATH')
        expected = [[[m,int(score)] for m,score in row]
                    for row in model.predict(SAMPLE,0,shape=(4,1682))]
        _,scores = console.load_scores(False)
        session = console.RatingSession(scores)
        weighted = {}
        for key in model.WEIGHT_LABELS:
            session.set_weights(key)
            weighted[key] = {u:session.recommend(u,model.ITEM,10) for u in (1,40,42,656,685,943)}
        payload = dict(sample=SAMPLE,weighted=weighted)
        proc = subprocess.run(['node',str(ROOT/'tests/browser.cjs')],input=json.dumps(payload),
                              text=True,capture_output=True,timeout=60)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(json.loads(proc.stdout),expected)

    def test_cache_and_changed_source(self):
        with patch('run.subprocess.run',side_effect=AssertionError('不应重复编译')):
            self.assertEqual(run.executable(self.root)[1],self.info)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copytree(self.root,root,dirs_exist_ok=True)
            src = root/'src/ratings.c'
            orig = src.stat()
            src.write_bytes(src.read_bytes()+b'\n// changed\n')
            os.utime(src,(orig.st_atime,orig.st_mtime))
            with patch('run.subprocess.run',side_effect=subprocess.CalledProcessError(1,'cc')):
                self.assertRaises(subprocess.CalledProcessError,run.executable,root)
            with patch.dict(os.environ,CC='no-such-t1-compiler'):
                self.assertRaises(RuntimeError,run.executable,root)
            binary,info = run.executable(root)
            self.assertNotEqual(info['source_sha256'],self.info['source_sha256'])
            self.assertEqual(info['binary_sha256'],run.digest(binary))


if __name__ == '__main__':
    unittest.main()
