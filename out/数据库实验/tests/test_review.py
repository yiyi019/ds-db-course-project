"""独立目录、结果读取和写库前校验。测试只修改临时副本。"""
import contextlib
import csv
import io
import json
from pathlib import Path
import random
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import charts
import console
import db
import prepare
import run
import stage2
import stage3

BASE = prepare.result_source(baseline=True)
MODELS = prepare.result_source()


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.target = self.folder/'new'

    def copy_models(self):
        source = self.folder/'models'
        source.mkdir()
        for name in stage2.MODEL_FILES:
            shutil.copyfile(MODELS/name,source/name)
        # 模拟只在 run.json 中记录冻结参数的 v1 清单，保留当前模型语义。
        meta = json.loads((MODELS/'run.json').read_bytes())
        stage2.write_json(source/'run.json',{k:meta[k] for k in ('models','splits','postprocess')})
        return source


class OutputTests(TempCase):
    def test_failed_baseline_does_not_publish(self):
        def fake_c(command, *, cwd, check):
            (cwd/'data').mkdir()
            (cwd/'data/c_top.csv').write_text('partial')
            (cwd/'results/bench.csv').write_text('partial')
        with patch('run.prepare'), patch('run.subprocess.run',side_effect=fake_c), \
                patch('model.baseline',side_effect=RuntimeError('model failed')):
            with self.assertRaisesRegex(RuntimeError,'model failed'):
                run.baseline('ratings',{},self.target)
        self.assertEqual(list(self.folder.iterdir()),[])

    def test_reject_existing_before_build_or_render(self):
        self.target.mkdir()
        marker = self.target/'bench.csv'
        marker.write_text('keep')
        with patch.object(sys,'argv',['run.py','--output',str(self.target)]), \
                patch('run.executable') as build:
            self.assertRaises(FileExistsError,run.main)
            build.assert_not_called()
        self.assertRaises(FileExistsError,charts.export,MODELS,self.target)
        self.assertEqual(marker.read_text(),'keep')

    def test_unique_default_and_cleaning(self):
        self.assertNotEqual(prepare.new_output('baseline'),prepare.new_output('baseline'))
        with prepare.staged_output(self.target) as work:
            prepare.prepare(work,offline=True)
            self.assertFalse(self.target.exists())
        data = json.loads((self.target/'clean.json').read_bytes())
        self.assertEqual((data['duplicate_title_groups'],data['duplicate_title_movies']),(18,36))
        self.assertEqual((data['unknown_title_ids'],data['missing_release']),([267],1))
        self.assertEqual((data['movies'],data['clean']),(1682,100000))


class StatisticsTests(TempCase):
    def test_missing_whole_scale_or_round(self):
        for source,trial in [(BASE,'5'),(MODELS,'10')]:
            rows = charts.read(source/'bench.csv')
            for column,missing in [('n','50000'),('trial',trial),('store','hash')]:
                with self.subTest(source=source,column=column):
                    with self.assertRaises(ValueError):
                        charts.summarize([r for r in rows if r[column]!=missing])

    def test_loads_and_profiles_survive_shuffle(self):
        rows = charts.read(MODELS/'bench.csv')
        expected = charts.read(MODELS/'bench_summary.csv')
        random.Random(1).shuffle(rows)
        medians = charts.summarize(rows)
        self.assertEqual(set(medians),{'independent','mixed'})
        for mode,data in medians.items():
            self.assertEqual(len(data),12)
            for n,store,*times,size in data:
                subset = [r for r in expected if (r['n'],r['workload'],r['store'])==(str(n),mode,store)]
                self.assertEqual(times,[float(r['median_ms']) for r in subset])
                self.assertEqual(size,int(subset[0]['bytes']))
        rows = charts.read(MODELS/'metrics.csv')
        groups = charts.split_metrics(rows)
        self.assertEqual(len(groups),4)
        self.assertEqual(groups['ua','selected']['ItemCF'][0],300)
        self.assertEqual(groups['ub','fixed10']['ItemCF'][0],10)
        random.Random(42).shuffle(rows)
        self.assertEqual(charts.split_metrics(rows),groups)
        for bad in [rows[1:],rows+rows[:1],[r for r in rows if r['profile']!='selected']]:
            self.assertRaises(ValueError,charts.split_metrics,bad)

    def test_console_uses_selected_profile_and_load(self):
        timing = self.folder/'chosen_timings'
        timing.mkdir()
        shutil.copyfile(MODELS/'bench.csv',timing/'bench.csv')
        args = ['console.py','--profile','selected','--method','ItemCF-IUF','--dataset','ub',
                '--workload','mixed','--input',str(MODELS),'--timings',str(timing)]
        output = io.StringIO()
        with patch.object(sys,'argv',args),patch('console.load_scores',return_value=({},{})), \
                patch('builtins.input',side_effect=['7','8','0']),contextlib.redirect_stdout(output):
            console.main()
        text = output.getvalue()
        for part in (str(timing.resolve()),'mixed','indexed','sorted','ItemCF-IUF L=150','ub','24.28%'):
            self.assertIn(part,text)
        self.assertNotIn('independent',text)
        self.assertNotIn('ua  ',text)
        self.assertIn('lookup_ms',console.timing_table(BASE))
        self.assertIn('T,ItemCF,10',console.evaluation_table(BASE,'baseline','ItemCF'))


class IntegrityTests(TempCase):
    def test_new_manifest_requires_every_digest(self):
        source = self.copy_models()
        meta = json.loads((source/'run.json').read_bytes())
        meta.update(format_version=2,output_sha256=stage2.model_hashes(source))
        stage2.write_json(source/'run.json',meta)
        self.assertEqual(stage3.verify_manifest(source),meta)
        for name in ('metrics.csv','ua_recommendations.csv','ub_recommendations.csv'):
            with self.subTest(name=name):
                original = (source/name).read_bytes()
                (source/name).write_bytes(original+b'\n')
                with self.assertRaisesRegex(ValueError,name):
                    stage3.verify_manifest(source)
                (source/name).write_bytes(original)
        del meta['output_sha256']
        stage2.write_json(source/'run.json',meta)
        self.assertRaisesRegex(ValueError,'摘要清单',stage3.verify_manifest,source)

    def test_corrupt_scores_rejected_before_any_write(self):
        source = self.copy_models()
        archive = prepare.prepare(self.folder,offline=True)
        path = source/'ua_recommendations.csv'
        with path.open(encoding='utf8',newline='') as f:
            original = list(csv.DictReader(f))
        for method in stage2.METHODS:
            with self.subTest(method=method):
                rows = original.copy()
                idx = next(i for i,r in enumerate(rows) if r['method']==method)
                rows[idx] = dict(rows[idx],score='9999.0')
                stage2.write_rows(path,rows)
                # 同时覆盖无摘要的历史格式和更新过摘要但内容错误的新版格式。
                if method!=stage2.POPULAR:
                    meta = json.loads((source/'run.json').read_bytes())
                    meta.update(format_version=2,output_sha256=stage2.model_hashes(source))
                    stage2.write_json(source/'run.json',meta)
                with patch('db.initialize') as initialize:
                    with self.assertRaisesRegex(ValueError,method+' 用户 1 第 1 名'):
                        stage3.verify_runs(None,self.folder/'data',archive,source)
                    initialize.assert_not_called()


class TaskTests(TempCase):
    def test_browser_needs_no_database_or_model_files(self):
        with patch('stage3.prepare',return_value=self.folder/'archive'), \
                patch('stage3.browser',return_value={'states_checked':10}),patch('db.offline') as database:
            stage3.run(self.target,source=self.folder/'missing',tasks=['browser'])
        database.assert_not_called()
        self.assertEqual(json.loads((self.target/'run.json').read_bytes())['tasks'],
                         {'browser':{'status':'PASS'}})

    def test_console_uses_custom_source(self):
        source = self.folder/'chosen'
        source.mkdir()
        shutil.copyfile(MODELS/'selection.json',source/'selection.json')
        with patch('stage3.prepare'),patch('interaction.benchmark',return_value={'ok':True}) as bench, \
                patch('db.offline') as database,patch('stage3.browser') as web:
            stage3.run(self.target,source=source,tasks=['console'])
        self.assertEqual(bench.call_args.kwargs['source'],source.resolve())
        database.assert_not_called()
        web.assert_not_called()

    def test_failing_browser_preserves_database_outputs(self):
        source = self.copy_models()
        with patch('stage3.prepare'),patch('stage3.browser',side_effect=FileNotFoundError('node')), \
                patch('stage3.verify_runs',return_value=({'batches':8},[{'run_id':123}])) as verify:
            with self.assertRaisesRegex(RuntimeError,'browser'):
                stage3.run(self.target,source=source,tasks=['database','browser'])
        self.assertEqual(verify.call_args.args[-1],source.resolve())
        report = json.loads((self.target/'run.json').read_bytes())
        self.assertEqual(report['status'],'FAIL')
        self.assertEqual(report['tasks']['database']['status'],'PASS')
        self.assertIn('node',report['tasks']['browser']['error'])
        self.assertTrue((self.target/'batches.csv').is_file())
        self.assertTrue((self.target/'database.json').is_file())
        self.assertFalse((self.target/'browser.json').exists())


if __name__=='__main__':
    unittest.main()
