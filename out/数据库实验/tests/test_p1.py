"""本机 SQLite、界面、解释与稳定性回归，状态均保存在临时目录。"""
import csv
import gzip
from http.client import HTTPConnection
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'experiments')]
import evidence
import explanations
import labcore as lab
import local_app
import local_ratings
import model


def change(action='edit',**overrides):
    return dict(action=action,user=1,movie=1,rating=2,method='ItemCF',param=10,
                weights='adaptive',k=10,revision=0) | overrides


@contextmanager
def serving(path):
    with local_app.server(path) as http:
        thread=threading.Thread(target=http.serve_forever,daemon=True)
        thread.start()
        try:
            yield http
        finally:
            http.shutdown()
            thread.join()


class PersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original=local_app.archive_data()[1]

    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path=Path(t.name)/'session.sqlite'
        self.store=local_ratings.RatingStore(self.path,self.original)

    def test_invalid_records_do_not_write(self):
        for bad in (None,{},change(user=0),change(movie=9999),change(rating=5),change(rating=True),
                    change(rating=3.5),change(user=685,movie=1),change(weights=[]),change(method='EASE'),
                    change(k=17),change(revision=True),change('reset'),change('undo'),change(param=0)):
            with self.subTest(request=bad),self.assertRaises(ValueError):
                self.store.apply(bad)
        self.assertEqual(self.store.state(),{'revision':0,'changes':[],'undo':[]})

    def test_store_never_initializes_unrelated_database(self):
        path=self.path.with_name('other.db')
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE existing(x)')
        before=path.read_bytes()
        self.assertRaises(ValueError,local_ratings.RatingStore,path,self.original)
        self.assertEqual(before,path.read_bytes())

    def test_failed_recommendation_rolls_back(self):
        with patch.object(local_ratings,'predict',side_effect=ArithmeticError('injected')):
            self.assertRaises(ArithmeticError,self.store.apply,change())
        self.assertEqual(self.store.state()['revision'],0)
        with closing(self.store.connect('ro')) as db:
            for table in ('RatingEdits','Recommendations'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)

    def test_concurrent_writers_are_serialized(self):
        barrier=threading.Barrier(2)
        def writer(rating):
            barrier.wait()
            try:
                self.store.apply(change(rating=rating))
                return 'committed'
            except local_ratings.Conflict:
                return 'stale'
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(writer,[1,3]),['committed','stale'])
        self.assertEqual(self.store.state()['revision'],1)

    def test_reopen_cross_user_undo_and_reset(self):
        first=self.store.apply(change(method='EASE',param=300))
        other=self.store.apply(change(revision=1,user=685,movie=269,rating=4,method='ItemCF-IUF'))
        self.assertIn([685,269,4],other['changes'])
        second=local_ratings.RatingStore(self.path,self.original)
        self.assertEqual(second.state()['changes'],other['changes'])
        second.apply(change(revision=2,rating=3,method='IUF-Weighted',weights='raw',k=5))
        self.assertEqual(second.apply(change('undo',revision=3))['changes'],other['changes'])
        restored=second.apply(change('reset',revision=4))
        self.assertEqual(restored['changes'],[[685,269,4]])
        self.assertEqual(restored['undo'],[685])
        self.assertEqual(self.original[685,269],3)
        with closing(self.store.connect('ro')) as db:
            row=db.execute('SELECT params,result FROM Recommendations WHERE revision=1').fetchone()
            self.assertEqual(json.loads(row[0]),{'lambda':300})
            np.testing.assert_allclose(json.loads(row[1])['items'],first['items'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM RatingEdits JOIN Recommendations USING(revision)').fetchone()[0],5)

    def test_http_scope_and_restart(self):
        def request(http,method,path,headers=None):
            with closing(HTTPConnection(http.host)) as c:
                c.request(method,path,json.dumps(change()) if method=='POST' else None,
                          {'Content-Type':'application/json','Origin':'http://'+http.host}|(headers or {}))
                response=c.getresponse()
                return response.status,response.read()
        with serving(self.path) as http:
            self.assertEqual(request(http,'POST','/api/ratings',{'Origin':'https://invalid.example'})[0],403)
            self.assertEqual(request(http,'GET','/api/state',{'Host':'invalid.example'})[0],403)
            for path in ('/../ml-100k.zip','/.local/ratings.sqlite','/web/%2e%2e/src/local_app.py'):
                self.assertEqual(request(http,'GET',path)[0],404)
            self.assertEqual(request(http,'POST','/api/ratings')[0],200)
            self.assertEqual(request(http,'POST','/api/ratings')[0],409)
        with serving(self.path) as http:
            self.assertEqual(json.loads(request(http,'GET','/api/state')[1])['changes'],[[1,1,2]])

    def test_console_and_web_share_revision(self):
        with serving(self.path) as app:
            def menu(commands):
                p=subprocess.run([sys.executable,'-B','src/console.py','--method','EASE','--sqlite',str(self.path)],
                                 input=commands,text=True,capture_output=True,timeout=30,cwd=ROOT)
                self.assertEqual(p.returncode,0,p.stderr)
                return p.stdout
            self.assertIn('SQLite 已保存 · 版本 1',menu('4\n685\n269\n4\n0\n'))
            self.assertEqual(app.store.state()['changes'],[[685,269,4]])
            app.store.apply(change(revision=1,user=685,movie=269,rating=5))
            self.assertIn('SQLite 已保存 · 版本 3',menu('6\n685\n12\n0\n'))
            self.assertEqual(app.store.state()['changes'],[[685,269,4]])
            self.assertIn('SQLite 已保存 · 版本 4',menu('6\n685\n9\n0\n'))
            self.assertEqual(app.store.state()['changes'],[])

    def test_browser(self):
        if not shutil.which('node') or subprocess.run(['node','-e',"require.resolve('playwright')"],
                cwd=ROOT/'tests',capture_output=True).returncode:
            self.skipTest('需要已安装的 Playwright')
        with serving(self.path) as http:
            p=subprocess.run(['node','tests/p1.cjs','http://'+http.host+'/'],cwd=ROOT,text=True,
                             timeout=100,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn('P1 PASS',p.stdout)
        self.assertEqual(self.store.state()['changes'],[])



class ExplanationTests(unittest.TestCase):
    def test_rbo_and_jaccard(self):
        self.assertEqual(explanations.overlap([1,2],[3,4]),(0,0))
        self.assertEqual(explanations.overlap([1,2],[1,2]),(1,1))
        self.assertEqual(explanations.overlap([1,2],[2,1]),(1,.9))
        for x,y in (([],[]),([1],[1,2]),([1,1],[1,2])):
            self.assertRaises(ValueError,explanations.overlap,x,y)

    def test_counterfactual_matches_zeroing_one_weight(self):
        train=[(1,1,4),(1,2,5),(2,1,5),(2,3,5),(2,5,5),(3,2,4),(3,3,4),(4,4,4)]
        m=model.Recommender(train,(4,8),aliases={5:1})
        for method in model.FORMAL_METHODS[1:]:
            with self.subTest(method=method):
                h,b,s=explanations.matrix(m,method)
                lists=explanations.ranked(m,s,m.seen_entities)
                row=next(explanations.interventions(m,method,lists,h,b,s,'fixture'))
                for label in ('key','control'):
                    reduced=h[0].copy()
                    reduced[row[label+'_movie']-1]=0
                    calc=reduced@b
                    self.assertAlmostEqual(row[label+'_score'],calc[row['target']-1])
                    counter=explanations.ranked(m,calc[None,:],m.seen_entities[:1])[0]
                    self.assertFalse({movie for movie,_ in counter}&{1,2,5})
                    self.assertEqual(row[label+'_rank'],next((i for i,(movie,_) in enumerate(counter,1)
                                                               if movie==row['target']),0))
                self.assertGreaterEqual(row['key_contribution'],row['control_contribution'])

    def test_non_overwrite_and_source_hashes(self):
        with tempfile.TemporaryDirectory() as folder:
            dst=Path(folder)/'evidence'
            cmd=[sys.executable,'-B','experiments/explanations.py','--output',str(dst)]
            subprocess.run(cmd,cwd=ROOT,check=True,capture_output=True)
            lab.verify(dst,mode='smoke')
            old=lab.sha(dst/'manifest.json')
            self.assertNotEqual(subprocess.run(cmd,cwd=ROOT,capture_output=True).returncode,0)
            self.assertEqual(lab.sha(dst/'manifest.json'),old)
            with (dst/'raw.csv').open('a') as stream:
                stream.write('corrupt')
            self.assertRaises(ValueError,lab.verify,dst)

    def test_full_summary_recomputed(self):
        folder=lab.prepare.FIVE_BATCH/'explanations'
        self.assertTrue(folder.is_dir())
        self.assertEqual(evidence.script(folder),(ROOT/'web/evidence.js').read_text(encoding='utf8'))
        sums={}
        with gzip.open(folder/'per_user.csv.gz','rt',encoding='utf8') as stream:
            for row in csv.DictReader(stream):
                key=tuple(row[k] for k in ('dataset','method','drop_pct','seed'))
                count,j,r=sums.get(key,(0,0,0))
                a,b=row['before'].split(),row['after'].split()
                self.assertEqual(len(a),10)
                jac=len(set(a)&set(b))/len(set(a)|set(b))
                rbo=sum(.1*.9**(i-1)*len(set(a[:i])&set(b[:i]))/i for i in range(1,11))
                rbo+=.9**10*len(set(a)&set(b))/10
                self.assertAlmostEqual(jac,float(row['jaccard']))
                self.assertAlmostEqual(rbo,float(row['rbo']))
                sums[key]=count+1,j+jac,r+rbo
        self.assertEqual(len(sums),60)
        for row in lab.read(folder/'raw.csv'):
            count,j,r=sums.pop(tuple(row[k] for k in ('dataset','method','drop_pct','seed')))
            self.assertEqual(count,943)
            self.assertAlmostEqual(j/count,float(row['jaccard']))
            self.assertAlmostEqual(r/count,float(row['rbo']))
        self.assertFalse(sums)
        raw=lab.read(folder/'counterfactual.csv')
        self.assertEqual(len(raw),7520)
        for summary in lab.read(folder/'counterfactual_summary.csv'):
            group=[r for r in raw if (r['dataset'],r['method'])==(summary['dataset'],summary['method'])]
            self.assertEqual(len(group),int(summary['paired_users']))
            for label in ('key','control'):
                self.assertTrue(all(r['key_movie']!=r['control_movie'] for r in group))
                self.assertTrue(all(abs(float(r['before'])-float(r[label+'_contribution'])-
                                        float(r[label+'_score']))<1e-9 for r in group))
                for key,criterion in [('_lost_first',lambda x:x!=1),('_exit',lambda x:x==0)]:
                    rate=sum(criterion(int(r[label+'_rank'])) for r in group)/len(group)
                    self.assertAlmostEqual(rate,float(summary[label+key]))


if __name__=='__main__':
    unittest.main()
