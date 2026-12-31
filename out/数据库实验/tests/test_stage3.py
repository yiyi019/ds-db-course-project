"""第三阶段内存库、控制台回归。完整浏览器和计时由 run.py --stage3 运行。"""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import console
import db
import db_schema
from model import Recommender, METHODS, POPULAR, ITEM, WEIGHTED, WEIGHT_LABELS
from prepare import model_source
import stage3


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.con = db.offline()
        self.addCleanup(self.con.close)

    def test_foreign_schema_not_reinitialized(self):
        self.con.executescript('CREATE TABLE dbo.Lab(x int); INSERT INTO dbo.Lab VALUES(8);')
        with self.assertRaisesRegex(RuntimeError,'缺少表'):
            db.schema(self.con,create=True)
        self.assertEqual(self.con.execute('SELECT * FROM dbo.Lab').fetchall(),[(8,)])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM dbo.sqlite_master").fetchone(),(1,))

    def test_required_index_column_version(self):
        db.schema(self.con,create=True)
        for statement,problem in [('DROP INDEX dbo.IX_movie','IX_movie'),
                                  ('ALTER TABLE dbo.Runs RENAME COLUMN seed TO missing','列名'),
                                  ('DELETE FROM dbo.SchemaInfo','版本')]:
            with self.subTest(statement=statement):
                self.con.execute('SAVEPOINT changed')
                self.con.execute(statement)
                with self.assertRaisesRegex(RuntimeError,problem):
                    db.schema(self.con,create=True)
                self.con.execute('ROLLBACK TO changed')
                self.con.execute('RELEASE changed')
                self.assertFalse(db.schema(self.con,create=True))

    def test_incomplete_schema_is_rejected_before_reuse(self):
        original = db.sql('01_schema.sql')
        cases = [
            ('UNIQUE(run_id,method,user_id,movie_id),','', 'Recommendations UNIQUE'),
            ('PRIMARY KEY(run_id,method,user_id,rank_no),',
             'PRIMARY KEY(run_id,method,user_id,movie_id,rank_no),','Recommendations PK'),
            ('PRIMARY KEY(split_id,user_id,movie_id),','PRIMARY KEY(split_id,user_id),','RatingSplits PK'),
            ('PRIMARY KEY(run_id,method)','UNIQUE(run_id,method)','ModelResults PK'),
            (', FOREIGN KEY(user_id,movie_id) REFERENCES dbo.Ratings(user_id,movie_id)','',
             'RatingSplits FK'),
            ('FOREIGN KEY(run_id,method) REFERENCES dbo.ModelResults(run_id,method)',
             'FOREIGN KEY(method,run_id) REFERENCES dbo.ModelResults(run_id,method)','Recommendations FK'),
            ('bigint NOT NULL REFERENCES dbo.Runs(run_id)','bigint NOT NULL','ModelResults FK'),
            ('CHECK(rank_no BETWEEN 1 AND 10)','CHECK(rank_no BETWEEN 1 AND 11)','Recommendations CHECK'),
            ('CHECK(is_fallback IN (0,1))','','Recommendations CHECK'),
            ('CHECK(recall_at_k BETWEEN 0 AND 1)','','ModelResults CHECK'),
            ("CHECK(part IN ('A','V','T'))",'','RatingSplits CHECK'),
            ('CHECK(k BETWEEN 1 AND 10)','','Runs CHECK'),
            ('score float NOT NULL','score float NULL','Recommendations NOT NULL'),
        ]
        for token,replacement,problem in cases:
            with self.subTest(token=token),contextlib.closing(db.offline()) as con:
                self.assertEqual(original.count(token),1)
                # 构造同版本、同列名但约束有误的已有库，验证拒绝写入且不重建。
                with patch('db.sql',return_value=original.replace(token,replacement)), \
                        patch('db_schema.verify'):
                    db.schema(con,create=True)
                con.commit()
                before = con.total_changes
                with self.assertRaisesRegex(RuntimeError,problem):
                    db.schema(con,create=True)
                self.assertEqual(con.total_changes,before)
                self.assertEqual(con.execute('SELECT * FROM dbo.SchemaInfo').fetchall(),[(3,)])

    def test_disabled_checks_and_partial_unique_do_not_qualify(self):
        db.schema(self.con,create=True)
        self.con.commit()
        for pragma,disabled,enabled in [('foreign_keys',0,1),('ignore_check_constraints',1,0)]:
            self.con.execute(f'PRAGMA {pragma}={disabled}')
            self.assertRaisesRegex(RuntimeError,'未启用',db.schema,self.con)
            self.con.execute(f'PRAGMA {pragma}={enabled}')
        with contextlib.closing(db.offline()) as con:
            ddl = db.sql('01_schema.sql').replace('UNIQUE(run_id,method,user_id,movie_id),','')
            ddl += '''CREATE UNIQUE INDEX dbo.partial_movie ON Recommendations
                      (run_id,method,user_id,movie_id) WHERE is_fallback=0;'''
            with patch('db.sql',return_value=ddl):
                self.assertRaisesRegex(RuntimeError,'Recommendations UNIQUE',db.schema,con,create=True)

    def test_sql_server_check_expression_forms(self):
        for rule,expanded in [
                ('rank_no BETWEEN 1 AND 10','([rank_no]>=(1) AND [rank_no]<=(10))'),
                ("part IN ('A','V','T')","([part]='T' OR [part]='V' OR [part]='A')"),
                ('is_fallback IN (0,1)','([is_fallback]=(1) OR [is_fallback]=(0))'),
                ('valid_users>0','([valid_users]>(0))')]:
            self.assertEqual(db_schema._expression(rule),db_schema._expression(expanded))
        self.assertNotEqual(db_schema._expression('hits>=0'),db_schema._expression('hits>=-1'))

    def test_existing_output_refused_before_database_access(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(db,'offline') as opened:
            with self.assertRaises(FileExistsError):
                stage3.run(Path(tmp))
            opened.assert_not_called()


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.con = db.offline()
        self.addCleanup(self.con.close)
        db.schema(self.con,create=True)
        self.con.executescript("""
            INSERT INTO dbo.Users VALUES(1,23,'F','a');
            INSERT INTO dbo.Movies VALUES(1,'A',NULL),(2,'B',NULL),(3,'C',NULL);
            INSERT INTO dbo.Ratings VALUES(1,1,5,1),(1,2,5,2);
        """)
        db.ensure_split(self.con,'ua',[(1,1,'T'),(1,2,'V')],create=True)
        db.ensure_split(self.con,'ub',[(1,1,'A'),(1,2,'T')],create=True)
        self.con.commit()
        self.write(1,'ua',1)

    def write(self,run,split,m):
        lists = {ITEM:[[(m,1),(3,0)]]}
        return db.write_recommendations(self.con,lists,run,methods=(ITEM,),k=2,split=split,params={ITEM:2})

    def counts(self):
        return [self.con.execute(f'SELECT COUNT(*) FROM dbo.{t}').fetchone()[0]
                for t in ('Runs','ModelResults','Recommendations')]

    def test_split_specific_filter_and_history(self):
        self.assertEqual(self.write(2,'ub',2),2)
        with self.assertRaisesRegex(ValueError,'训练电影'):
            self.write(3,'ub',1)
        with self.assertRaisesRegex(ValueError,'训练电影'):
            self.write(3,'ua',2)
        self.assertEqual(self.counts(),[2,2,4])
        self.assertEqual(self.con.execute('''SELECT b.split_id,r.movie_id,r.is_fallback
            FROM dbo.Recommendations r JOIN dbo.Runs b ON b.run_id=r.run_id
            ORDER BY b.run_id,r.rank_no''').fetchall(),[('ua',1,0),('ua',3,1),('ub',2,0),('ub',3,1)])

    def test_split_mutation_and_missing_rows(self):
        with self.assertRaisesRegex(ValueError,'拒绝覆盖'):
            db.ensure_split(self.con,'ua',[(1,1,'A'),(1,2,'T')],create=True)
        self.con.execute("DELETE FROM dbo.RatingSplits WHERE split_id='ub' AND part='A'")
        with self.assertRaisesRegex(ValueError,'不完整'):
            self.write(2,'ub',1)
        self.assertEqual(self.counts(),[1,1,2])
        db.ensure_split(self.con,'ub',[(1,1,'A'),(1,2,'T')])

    def test_version_two_rejects_aliases_and_rolls_back(self):
        before = self.counts()
        # 2 是 ua 训练电影，1 是测试电影。分别验证跨历史和榜单内部的同片异号。
        for aliases in ({3:2},{3:1}):
            with patch.object(db,'MOVIE_ALIASES',aliases),self.assertRaisesRegex(ValueError,'重复影片'):
                db.write_recommendations(self.con,{ITEM:[[(1,1.),(3,0.)]]},2,params={ITEM:2},
                                         k=2,methods=(ITEM,),versions={ITEM:2})
            self.assertEqual(self.counts(),before)

    def test_corrupted_header_metric_and_fallback_rollback(self):
        for table,column,value in [('Runs','seed',1),('ModelResults','hits',5),
                                   ('ModelResults','params',"'{}'"),('Recommendations','is_fallback',0)]:
            with self.subTest(table=table,column=column):
                self.con.execute(f'''CREATE TRIGGER dbo.corrupt AFTER INSERT ON {table}
                    BEGIN UPDATE {table} SET {column}={value} WHERE run_id=NEW.run_id; END''')
                with self.assertRaisesRegex(ValueError,'回读不一致'):
                    self.write(2,'ub',2)
                self.assertEqual(self.counts(),[1,1,2])
                self.con.execute('DROP TRIGGER dbo.corrupt')

    def test_foreign_key_and_uniqueness(self):
        for values in ["2,'ItemCF',1,1,3,0,1","1,'Other',1,1,3,0,1",
                       "1,'ItemCF',1,3,1,1,0","1,'ItemCF',1,11,2,1,0",
                       "1,'ItemCF',1,3,2,1,2"]:
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute('INSERT INTO dbo.Recommendations VALUES('+values+')')
            self.con.rollback()
        self.assertEqual(self.counts(),[1,1,2])

    def test_changed_catalog_content_rejected(self):
        expected = ([(1,23,'F','a')],[(1,'A',None),(2,'B',None),(3,'C',None)],
                    [(1,1,5,1),(1,2,5,2)],[(1,1,'T'),(1,2,'V')])
        for table,field in [('Users','age=24'),('Movies',"title='D'")]:
            self.con.execute(f'UPDATE dbo.{table} SET {field}')
            with self.assertRaisesRegex(ValueError,table):
                db.check_source(self.con,expected)
            self.con.rollback()


class InteractionTests(unittest.TestCase):
    def test_alias_edit_and_reset_leave_original_history_intact(self):
        session = console.RatingSession({(1,1):1,(2,1):5,(3,2):4,(4,2):5},(4,5),aliases={2:1})
        self.assertEqual(session.recommend(1,POPULAR,0),[(3,0),(4,0),(5,0)])
        self.assertEqual(session.recommend(2,POPULAR,0),[(3,0),(4,0),(5,0)])
        self.assertEqual(session.recommend(3,POPULAR,0),[(3,0),(4,0),(5,0)])
        session.edit(1,1,5)
        self.assertEqual(session.history(1),[(1,5)])
        self.assertEqual(session.movie(2),(2,4.5))
        session.reset()
        self.assertEqual(session.history(1),[(1,1)])
        self.assertEqual(session.recommend(1,ITEM,2),[(3,0),(4,0),(5,0)])

    def setUp(self):
        self.scores = {(1,1):5,(1,2):3,(2,1):4,(2,3):5,(3,2):4,(3,4):5}
        self.session = console.RatingSession(self.scores,(3,5))

    def test_index_edits_and_reset(self):
        s = self.session
        self.assertEqual(s.movie(5),(0,None))
        self.assertEqual(s.history(1,4),[(1,5)])
        self.assertEqual(s.movie(1),(2,4.5))
        for r in (0,6,4.5):
            self.assertRaises(ValueError,s.edit,1,1,r)
        self.assertRaises(ValueError,s.edit,1,3,4)
        s.edit(1,1,2)
        self.assertEqual(s.movie(1),(2,3))
        self.assertEqual(s.history(1,4),[])
        s.reset()
        self.assertEqual(s.history(1),[(1,5),(2,3)])
        self.assertEqual(s.movie(1),(2,4.5))

    def test_weighted_cache_and_other_users(self):
        s = self.session
        scores = self.scores.copy()
        for value in (5,4,2,3,5):
            old = s.model
            crossing = (scores[1,1]>=4)!=(value>=4)
            scores[1,1] = value
            s.edit(1,1,value)
            self.assertIs(s.model,None if crossing else old)
            ref = Recommender(((u,m,r) for (u,m),r in scores.items()),(3,5))
            for weights in WEIGHT_LABELS:
                s.set_weights(weights)
                for method in METHODS:
                    L = 0 if method==POPULAR else 2
                    full,_ = ref.recommend(method,L,weights=weights)
                    self.assertEqual([s.recommend(u,method,L) for u in (1,2,3)],full)

    def test_low_edits_change_relative_preferences_without_rebuilding(self):
        s = console.RatingSession({(1,1):3,(1,2):2,(2,1):5,(2,3):5,(3,2):4,(3,4):5},(3,6))
        self.assertEqual(s.weights,'adaptive')
        before = s.recommend(1,ITEM,2)
        self.assertEqual(before[0][0],3)
        self.assertGreater(before[0][1],0)
        cached = s.model
        sim = cached.neighbors(False)
        popular = s.recommend(1,POPULAR,0)
        s.edit(1,1,1)
        self.assertEqual(s.recommend(1,ITEM,2)[0][0],4)
        self.assertIs(s.model,cached)
        self.assertIs(s.model.neighbors(False),sim)
        for weights in WEIGHT_LABELS:
            s.set_weights(weights)
            self.assertEqual(s.recommend(1,POPULAR,0),popular)
            self.assertIs(s.model,cached)
        s.set_weights('centered')
        self.assertRaises(ValueError,s.set_weights,'missing')
        s.reset()
        self.assertEqual(s.weights,'centered')
        self.assertEqual(s.recommend(1,ITEM,2),before)

    def test_console_menu_and_frozen_parameters(self):
        self.assertEqual(console.neighbors(ITEM,'selected'),300)
        self.assertEqual(console.neighbors(WEIGHTED,'selected'),150)
        commands = ['2','5','4','1','1','2','1','1','9','1','1','0']
        output = io.StringIO()
        with patch.object(sys,'argv',['console.py']),patch.object(console,'load_scores',
                return_value=({1:'A',2:'B',5:'Z'},self.scores)),patch('builtins.input',side_effect=commands),\
                contextlib.redirect_stdout(output):
            console.main()
        self.assertIn('暂无评分',output.getvalue())
        self.assertRegex(output.getvalue(),r'(?s)1 A 2.*已重置评分.*1 A 5')

    def test_preference_boundaries_and_sources(self):
        # 用户 2 喜欢电影 1、3。用户 1 的电影 1 达到 4 分时才有未评近邻。
        titles = {m:str(m) for m in range(1,7)}
        for ratings,personal,reason in [
            ([],0,'暂无评分'),([1,3],0,'没有 4～5 分记录'),([3,1],1,'相对偏好'),
            ([1,1],0,'所有评分相同'),([2,2],0,'所有评分相同'),([3,3],0,'所有评分相同'),
            ([4,4],1,'未评近邻不足'),([5,5],1,'未评近邻不足'),([4,1],1,'未评近邻不足'),
            ([1,4],0,'没有可推荐的未评电影'),([5]*6,0,'暂无未评分的电影')]:
            scores = {(2,1):5,(2,3):4}
            scores.update({(1,m):r for m,r in enumerate(ratings,1)})
            session = console.RatingSession(scores,(2,6))
            for method in METHODS[1:]:
                with self.subTest(ratings=ratings,method=method):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        console.print_recommendations(session,1,method,10,titles)
                    first,*items = out.getvalue().splitlines()
                    pads = 6-len(ratings)-personal
                    self.assertIn(f'个性化推荐 {personal} 部，热门补位 {pads} 部',first)
                    self.assertIn(reason,first)
                    self.assertEqual(['热门补位' in line for line in items],[False]*personal+[True]*pads)
                    self.assertCountEqual([int(line.split()[1]) for line in items],range(len(ratings)+1,7))

    def test_menu_685_edit_and_reset(self):
        titles,scores = console.load_scores(False)
        self.assertEqual(scores[685,269],3)
        commands = ['3','685','5','685','6','685','10','2','10','raw','10','均值中心化',
                    '10','bad','10','1','4','685','269','4','6','685','9','6','685','0']
        out = io.StringIO()
        with patch.object(sys,'argv',['console.py']),patch('console.load_scores',return_value=(titles,scores)), \
                patch('builtins.input',side_effect=commands),contextlib.redirect_stdout(out):
            console.main()
        popular,before,binary,raw,centered,again,edited,restored = out.getvalue().split('历史评分 ')
        self.assertIn('没有 4～5 分记录',popular)
        self.assertEqual(popular.count('次高分'),10)
        self.assertNotIn('热门补位',popular)
        self.assertIn('20 条，其中 4～5 分 0 条。个性化推荐 10 部，热门补位 0 部',before)
        self.assertIn('个人均分 2.05',before)
        self.assertIn('个性化推荐 0 部，热门补位 10 部',binary)
        self.assertIn('1～5 分都参与推荐',raw)
        self.assertIn('策略无效',centered)
        self.assertEqual(before.splitlines()[:11],centered.splitlines()[:11])
        self.assertEqual(before.splitlines()[:11],again.splitlines()[:11])
        self.assertNotEqual(before.splitlines()[1:11],raw.splitlines()[1:11])
        self.assertIn('20 条，其中 4～5 分 1 条。个性化推荐 7 部，热门补位 3 部',edited)
        self.assertEqual(edited.count('个性化 · 得分'),7)
        self.assertEqual(before.splitlines()[:11],restored.splitlines()[:11])
        for page in [before,binary,raw,centered,again,edited,restored]:
            self.assertEqual(sum(line.endswith('热门补位') or '个性化 · 得分' in line
                                 for line in page.splitlines()),10)
            self.assertNotIn(titles[269],page)
        self.assertEqual(scores[685,269],3)

    def test_weights_startup_flag(self):
        titles = {m:str(m) for m in range(1,1683)}
        scores = {(1,1):3,(1,2):1,(2,1):4,(2,3):5}
        with patch.object(sys,'argv',['console.py','--weights','binary']), \
                patch('console.load_scores',return_value=(titles,scores)), \
                patch('builtins.input',side_effect=['6','1','10','adaptive','0']), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            console.main()
        self.assertIn('个性化推荐 0 部，热门补位 10 部',output.getvalue())
        self.assertIn('个性化推荐 1 部，热门补位 9 部',output.getvalue())


class FullImportTests(unittest.TestCase):
    def test_two_full_rounds(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.closing(db.offline()) as con:
            work = Path(tmp)
            archive = stage3.prepare(work,offline=True)
            source = model_source(os.environ.get('T1_STAGE2_DIR'))
            report,rows = stage3.verify_runs(con,work/'data',archive,source)
            five = 'EASE' in json.loads((source/'run.json').read_bytes())['models']
            independent = 'datasets' in json.loads((source/'selection.json').read_bytes())
            for ds,n in [('ua',18114),('ub',18114 if independent else 0)]:
                count = con.execute("SELECT COUNT(*) FROM RatingSplits WHERE part='V' AND split_id=?",(ds,))
                self.assertEqual(count.fetchone()[0],n)
            expected = (8,40,377200) if five else (8,32,301760)
            self.assertEqual((report['batches'],report['model_results'],report['readback_rows']),expected)
            if five:
                self.assertEqual(report['scores_recomputed'],188600)
                self.assertEqual([r['lambda'] for r in rows if r['method']=='EASE'],[300]*8)
                self.assertTrue(all(not r['lambda'] for r in rows if r['method']!='EASE'))
            self.assertEqual(report['forbidden_seen'],0)
            self.assertEqual(report['entity_filter_checked'],bool(json.loads((source/'clean.json').read_bytes()).get('postprocess')))
            self.assertTrue(report['latest_itemcf_checked'])
            self.assertEqual({r['split_id'] for r in rows},{'ua','ub'})
            self.assertEqual({r['profile'] for r in rows},{'fixed10','selected'})


if __name__=='__main__':
    unittest.main()
