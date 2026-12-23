"""只改写临时批次，验证各个读入口都拒绝损坏的产物。"""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import charts
import console
import integrity
import model
import prepare
import stage2
import stage3


class ManifestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.source = self.work/'experiment'
        self.target = self.work/'export'
        # 只在临时副本中构造旧清单。清单版本与模型的去重规则相互独立。
        shutil.copytree(prepare.result_source(),self.source)
        self.path = self.source/'run.json'
        self.meta = json.loads(self.path.read_bytes())

    def write_version(self,version):
        for key in ('format_version','kind','output_sha256','reference_sha256'):
            self.meta.pop(key,None)
        if version==2:
            self.meta.update(format_version=2,output_sha256=integrity.model_hashes(self.source))
        elif version==3:
            self.meta.update(integrity.manifest(self.source,'stage2'))
        else:
            self.assertEqual(version,1)
        stage2.write_json(self.path,self.meta)
        self.assertEqual(stage3.verify_manifest(self.source),self.meta)

    def test_altered_recall_rejected_by_every_reader_in_v2_and_v3(self):
        path = self.source/'metrics.csv'
        original = path.read_bytes()
        for version in (2,3):
            self.write_version(version)
            rows = charts.read(path)
            item = next(r for r in rows if (r['dataset'],r['profile'],r['method'])==
                        ('ua','fixed10','ItemCF'))
            item['recall'] = '0.99'
            stage2.write_rows(path,rows)
            for func,args in [(console.neighbors,('ItemCF','fixed10',self.source)),
                              (console.evaluation_table,(self.source,'fixed10','ItemCF')),
                              (console.timing_table,(self.source,)),
                              (charts.export,(self.source,self.target)),
                              (stage3.verify_manifest,(self.source,))]:
                with self.subTest(version=version,reader=func.__name__):
                    self.assertRaisesRegex(ValueError,'metrics.csv',func,*args)
            self.assertFalse(self.target.exists())
            path.write_bytes(original)

    def test_full_file_list_including_details_timings_and_reference(self):
        self.write_version(3)
        expected = {*stage2.MODEL_FILES,'bench.csv','bench_summary.csv','hash_stats.csv',
                    'ua_users.csv','ub_users.csv','counterexamples.json','groups.csv','data/c_top.csv'}
        self.assertEqual(set(stage3.verify_manifest(self.source)['output_sha256']),expected)
        for name in sorted(expected):
            with self.subTest(name=name):
                path = self.source/name
                content = path.read_bytes()
                path.write_bytes(b'broken')
                self.assertRaisesRegex(ValueError,name,stage3.verify_manifest,self.source)
                path.unlink()
                self.assertRaisesRegex(ValueError,name,console.timing_table,self.source)
                path.write_bytes(content)
                partial = self.meta['output_sha256'].copy()
                del partial[name]
                stage2.write_json(self.path,dict(self.meta,output_sha256=partial))
                self.assertRaisesRegex(ValueError,name,integrity.verify_batch,self.source)
                stage2.write_json(self.path,self.meta)

    def test_no_downgrade_on_missing_or_invalid_metadata(self):
        self.write_version(3)
        self.path.unlink()
        self.assertRaisesRegex(ValueError,'清单',charts.export,self.source,self.target)
        self.assertRaisesRegex(ValueError,'清单',model.copy_reference,self.work,self.source)
        for change in ({'format_version':100},{'output_sha256':None},{'reference_sha256':'wrong'},
                       {'kind':'structures'},{'dataset_sha256':'wrong'}):
            with self.subTest(change=change):
                stage2.write_json(self.path,dict(self.meta,**change))
                self.assertRaises(ValueError,console.timing_table,self.source)
        self.assertFalse(self.target.exists())

    def test_corrupted_user_file_blocks_database_and_console_before_access(self):
        self.write_version(3)
        (self.source/'ua_users.csv').write_text('user_id\n1\n')
        with patch('stage3.prepare'),patch('db.offline') as db,patch('interaction.benchmark') as bench:
            self.assertRaises(RuntimeError,stage3.run,self.target,source=self.source,
                              tasks=['database','console'])
        db.assert_not_called()
        bench.assert_not_called()
        tasks = json.loads((self.target/'run.json').read_bytes())['tasks']
        for task in ('database','console'):
            self.assertEqual(tasks[task]['status'],'FAIL')
            self.assertIn('ua_users.csv',tasks[task]['error'])
        self.assertRaisesRegex(ValueError,'ua_users.csv',model.copy_reference,self.work,self.source)
        self.assertFalse((self.work/'c_top.csv').exists())

    def test_archived_v2_uses_parent_checksums_for_additional_files(self):
        self.write_version(2)
        folder = self.source.rename(self.work/'stage2')
        outputs = {'stage2/'+name:integrity.digest(folder/name) for name in
                   (*integrity.MODEL_FILES,*integrity.TIMING_FILES,*integrity.DETAIL_FILES,'run.json')}
        stage2.write_json(self.work/'verification.json',dict(outputs=outputs))
        self.assertEqual(stage3.verify_manifest(folder),self.meta)
        (folder/'groups.csv').write_bytes(b'broken')
        self.assertRaisesRegex(ValueError,'groups.csv',console.timing_table,folder)
        self.assertRaisesRegex(ValueError,'groups.csv',charts.export,folder,self.target)
        self.assertFalse(self.target.exists())
        archive = self.work/'verification.json'
        meta = json.loads(archive.read_bytes())
        del meta['outputs']['stage2/groups.csv']
        stage2.write_json(archive,meta)
        self.assertRaisesRegex(ValueError,'groups.csv',stage3.verify_manifest,folder)

    def test_legacy_companion_records_detect_changes(self):
        self.write_version(1)
        source = self.source.rename(self.work/'results_stage2')
        (self.work/'results_stage3').mkdir()
        inputs = integrity.model_hashes(source)
        inputs['run.json'] = integrity.digest(source/'run.json')
        stage2.write_json(self.work/'results_stage3/run.json',dict(inputs=inputs))
        self.assertTrue(stage3.verify_manifest(source))
        (source/'metrics.csv').write_bytes(b'changed')
        self.assertRaisesRegex(ValueError,'metrics.csv',console.timing_table,source)
        timed = self.work/'timed'
        timed.mkdir()
        shutil.copyfile(source/'bench.csv',timed/'bench.csv')
        stage2.write_json(timed/'verification.json',{'raw_sha256':{'bench.csv':integrity.digest(timed/'bench.csv')}})
        self.assertIn('indexed',console.timing_table(timed))
        (timed/'bench.csv').write_bytes(b'changed')
        self.assertRaisesRegex(ValueError,'bench.csv',integrity.verify_batch,timed)

    def test_structure_only_batch_has_its_own_contract(self):
        folder = self.work/'structures'
        self.write_version(3)
        for name in integrity.OUTPUTS['structures']:
            (folder/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(self.source/name,folder/name)
        stage2.write_json(folder/'run.json',integrity.manifest(folder,'structures'))
        self.assertIn('indexed',console.timing_table(folder))
        self.assertRaisesRegex(ValueError,'四模型',stage3.verify_manifest,folder)
        (folder/'bench.csv').write_bytes(b'bad')
        self.assertRaisesRegex(ValueError,'bench.csv',console.timing_table,folder)

    def test_baseline_and_unversioned_history(self):
        self.write_version(1)
        self.assertIn('indexed',console.timing_table(self.source))
        old = self.work/'unversioned'
        old.mkdir()
        for name in ('bench.csv','median.csv'):
            shutil.copyfile(prepare.result_source(baseline=True)/name,old/name)
        self.assertIn('lookup_ms',console.timing_table(old))
        shutil.copyfile(self.source/'bench.csv',old/'bench.csv')
        self.assertIn('mixed',console.timing_table(old))
        baseline = self.work/'old'
        shutil.copytree(prepare.result_source(baseline=True),baseline)
        self.assertTrue(console.evaluation_table(baseline,'baseline','ItemCF'))
        (baseline/'metrics.csv').write_bytes(b'broken')
        self.assertRaisesRegex(ValueError,'metrics.csv',console.evaluation_table,baseline,'baseline','ItemCF')


if __name__=='__main__':
    unittest.main()
