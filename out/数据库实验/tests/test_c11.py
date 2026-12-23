"""纯 C11 路径的独立回归，不需要 C++ 编译器或现成实验结果。"""
import csv
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
import run
from benchmarks import STORES


class C11Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        (cls.root/'src').mkdir()
        for name in run.C_FILES:
            shutil.copyfile(ROOT/'src'/name,cls.root/'src'/name)
        (cls.root/'data').mkdir()
        cls.file = cls.root/'data/ratings.csv'
        with patch.dict(os.environ,CXX='deliberately-unavailable'):
            cls.program,cls.info = run.executable(cls.root)

    def write(self,rows):
        with self.file.open('w',newline='') as f:
            writer = csv.writer(f)
            writer.writerow(('user_id','movie_id','rating','timestamp'))
            writer.writerows(rows)

    def invoke(self,store,*commands,success=True):
        p = subprocess.run([str(self.program),store],cwd=self.root,
                           input='\n'.join([*commands,'quit','']),capture_output=True,text=True,timeout=20)
        if not success:
            self.assertNotEqual(p.returncode,0)
            return p.stderr
        self.assertEqual(p.returncode,0,p.stderr)
        if store=='--selftest':
            return p.stdout.strip()
        return [row[2:].strip() for row in p.stdout.splitlines()[1:-1]]

    def test_build_uses_only_c_and_tracks_header(self):
        self.assertEqual(self.info['language'],'C11')
        self.assertIn('-std=c11',self.info['flags'])
        self.assertEqual(set(self.info['source_sha256']),{'ratings.c','stores.c','stores.h'})
        self.assertEqual(self.invoke('--selftest'),'selftest PASS')
        with tempfile.TemporaryDirectory() as tmp:
            clone = Path(tmp)
            shutil.copytree(self.root,clone,dirs_exist_ok=True)
            for name in ('stores.h','stores.c'):
                path = clone/'src'/name
                with path.open('ab') as f:
                    f.write(b'\n/* changed */\n')
                _,info = run.executable(clone)
                self.assertEqual(info['source_sha256'][name],run.digest(path))
                self.assertNotEqual(info['source_sha256'][name],self.info['source_sha256'][name])

    def test_rejects_bad_and_duplicate_rows(self):
        bad = [(0,1,3,1),(944,1,3,1),(1,1683,3,1),(1,1,6,1),(1,1,3,0),
               ('9'*60,1,3,1),(1,1,3,'1x'),(1,1,3,1,'extra'),(1,1,3,'9'*500)]
        for row in bad:
            with self.subTest(row=row):
                self.write([row])
                self.assertIn('Invalid CSV',self.invoke('indexed',success=False))
        self.write([(1,2,3,1),(1,2,4,2)])
        self.assertIn('Duplicate',self.invoke('hash',success=False))
        self.write([])
        self.assertIn('No valid',self.invoke('array',success=False))

    def test_direct_experiment_never_truncates_either_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            run.prepare(work,offline=True)
            for args,filename in [((), 'bench.csv'),(('--stage2',),'bench_stage2.csv')]:
                bench,top = work/'results'/filename, work/'data/c_top.csv'
                for existing,other in [(bench,top),(top,bench)]:
                    with self.subTest(mode=filename,existing=existing.name):
                        existing.write_bytes(b'keep')
                        before = set(work.rglob('*'))
                        result = subprocess.run([self.program,*args],cwd=work,capture_output=True,
                                                text=True,timeout=10)
                        self.assertNotEqual(result.returncode,0)
                        self.assertIn('Refusing to overwrite',result.stderr)
                        self.assertNotIn('verified',result.stdout)
                        self.assertEqual(existing.read_bytes(),b'keep')
                        self.assertFalse(other.exists())
                        self.assertEqual(set(work.rglob('*')),before)
                        existing.unlink()

    def test_direct_experiment_validates_training_input_before_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            run.prepare(work,offline=True)
            base = work/'data/base.csv'
            base.unlink()
            for missing in (True,False):
                if not missing:
                    base.write_text('user_id,movie_id,rating,timestamp\n1,1,3,1\n')
                before = set(work.rglob('*'))
                result = subprocess.run([self.program],cwd=work,capture_output=True,text=True,timeout=10)
                self.assertNotEqual(result.returncode,0)
                self.assertNotIn('verified',result.stdout)
                self.assertEqual(set(work.rglob('*')),before)

    def test_offline_console_preserves_original_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work/'src').mkdir()
            for name in (*run.C_FILES,'run.py','prepare.py'):
                shutil.copyfile(ROOT/'src'/name,work/'src'/name)
            archive = next(p for p in (ROOT/'ml-100k.zip',ROOT.parent.parent/'ml-100k.zip') if p.is_file())
            shutil.copyfile(archive,work/'ml-100k.zip')
            for mode in ('indexed','array'):
                result = subprocess.run([sys.executable,'-B','src/run.py','--console',mode],cwd=work,
                    input='get 1 1\nset 1 1 2\nget 1 1\nquit\n',capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn('> 5 (0 = missing)\n> ok\n> 2 (0 = missing)',result.stdout)
                self.assertFalse((work/'data').exists())
                self.assertFalse((work/'results').exists())

    def test_invalid_commands_do_not_modify_store(self):
        self.write([(943,1682,3,1)])
        commands = ['get 944 1','top 1 0','top 1 1683','filter 2 6','set 943 1682 5 extra',
                    'set 943 1682 '+'9'*500,'set 943 1682 2147483648','get 943 1682']
        for name in STORES:
            self.assertEqual(self.invoke(name,*commands),['invalid']*7+['3 (0 = missing)'])

    def test_separators_and_invalid_movie_ids(self):
        self.write([(1,1,5,1)])
        commands = ['set 1+1+2','set 1 1+2','get 1+1','get 1 0','get 1 1683',
                    'set 1 0 2','quit extra','get 1 1','get 1 2','set 1\t1  3','get 1 1']
        for kind in STORES:
            self.assertEqual(self.invoke(kind,*commands),
                ['invalid']*7+['5 (0 = missing)','0 (0 = missing)','ok','3 (0 = missing)'])

    def test_empty_and_short_top_k(self):
        self.write([(943,m,4,1) for m in range(1,1683)] + [(1,m,1,1) for m in range(1,1681)])
        for name in STORES:
            self.assertEqual(self.invoke(name,'top 943 10','top 1 10','top 2 3'),
                             ['', '1681:1 1682:1', '1:1 2:1 3:1'])

    def test_entity_top_keeps_original_votes_and_respects_edits(self):
        path = self.root/'data/aliases.csv'
        self.addCleanup(path.unlink,missing_ok=True)
        self.write([(1,1,1,1),(2,2,5,1),(2,3,5,1),(3,2,4,1),(3,1,4,1)])
        path.write_text('movie_id,entity_id\n2,1\n')
        for name in STORES:
            self.assertEqual(self.invoke(name,'top 1 2','top 4 2','set 3 2 1','top 4 2',
                                         'get 1 1','get 1 2','top 3 2'),
                             ['3:1 4:0','2:2 3:1','ok','1:1 3:1','1 (0 = missing)',
                              '0 (0 = missing)','3:1 4:0'])
        for invalid in ['2,1\n3,2','1,1','1683,1','2,0','2,1\n2,1']:
            path.write_text('movie_id,entity_id\n'+invalid+'\n')
            self.assertIn('Invalid movie alias',self.invoke('hash',success=False))

    def test_scan_remainders_and_binary_search_boundaries(self):
        # 包含 1 至 3 条尾记录、连续同一用户、首尾键及空用户区间。
        sample = [(943,1682,5,1),(2,8,4,1),(2,6,5,1),(1,1,2,1),
                  (2,1,3,1),(2,2,4,1),(2,3,5,1),(2,4,4,1),
                  (1,1682,5,1),(943,1,1,1),(2,1682,5,1),(1,3,4,1),(943,2,5,1)]
        for n in range(1,len(sample)+1):
            data = sample[:n]
            self.write(data)
            scores = {(u,m):r for u,m,r,_ in data}
            queries = [(u,m) for u in (1,2,3,942,943) for m in (1,2,3,4,5,6,7,8,1681,1682)]
            commands = [f'get {u} {m}' for u,m in queries]
            expected = [f'{scores.get(pair,0)} (0 = missing)' for pair in queries]
            u,m,r,_ = data[-1]
            commands.extend([f'set {u} {m} {r%5+1}',f'get {u} {m}'])
            scores[u,m] = r%5+1
            expected.extend(['ok',f'{r%5+1} (0 = missing)'])
            for name in STORES:
                filters,items = [],[]
                ordered = sorted(scores) if name=='sorted' else scores
                for uid in (1,2,3,943):
                    for threshold in (1,4,5):
                        filters.append(f'filter {uid} {threshold}')
                        items.append(' '.join(f'{movie}:{scores[user,movie]}' for user,movie in ordered
                                             if user==uid and scores[user,movie]>=threshold))
                self.assertEqual(self.invoke(name,*commands,*filters),expected+items,(name,n))

    def test_random_operations_against_full_recount(self):
        rng = random.Random(42)
        # 插入顺序和电影编号顺序不同，筛选按集合比较，排名逐个位置核对。
        users = [1,2,3,4,5,943]
        scores = {(u,m):rng.randint(1,5) for u in users for m in rng.sample(range(1,1683),230)}
        self.write([(*key,value,1) for key,value in scores.items()])
        keys = list(scores)
        commands,expected = [],[]
        for _ in range(90):
            u,m = rng.choice(keys)
            rating = rng.randint(1,5)
            scores[u,m] = rating
            viewer = rng.choice(users)
            low = rng.randint(1,5)
            k = rng.choice((1,3,10,100))
            votes = [0]*1683
            for (_,film),value in scores.items():
                votes[film] += value>=4
            order = sorted((film for film in range(1,1683) if (viewer,film) not in scores),
                           key=lambda film:(-votes[film],film))
            commands.extend((f'set {u} {m} {rating}',f'get {u} {m}',f'filter {viewer} {low}',
                             f'top {viewer} {k}'))
            expected.extend(('ok',f'{rating} (0 = missing)',
                sorted(f'{film}:{r}' for (uid,film),r in scores.items() if uid==viewer and r>=low),
                ' '.join(f'{film}:{votes[film]}' for film in order[:k])))
        for name in STORES:
            actual = self.invoke(name,*commands)
            self.assertEqual(len(actual),len(expected))
            for i,(line,want) in enumerate(zip(actual,expected)):
                self.assertEqual(sorted(line.split()) if i%4==2 else line,want,(name,i))


if __name__=='__main__':
    unittest.main()
