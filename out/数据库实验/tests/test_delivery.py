"""当前默认批次要能脱离本机旧实验独立分发。"""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'),str(ROOT/'experiments')]
import labcore
import prepare
import suite
from acceptance.run import audit_releases, audit_index, audit_profiles, web_audit
from lab_export.run import WEB_RELEASE, SITE_SNAPSHOT
from integrity import digest, verify_batch


class DeliveryTests(unittest.TestCase):
    def test_current_bundle_and_input_lineage(self):
        root = prepare.FIVE_BATCH
        checks = labcore.load(labcore.LAB_RELEASE/'lab/Q/checks.json')
        for key,value in audit_releases().items():
            self.assertEqual(checks[key],value)
        self.assertEqual(prepare.model_source(),root/'stage2')
        info = json.loads((root/'verification.json').read_bytes())
        self.assertEqual(info['batch'],root.name)
        self.assertEqual(info['dataset_sha256'],prepare.SHA)
        required = {'stage2/selection.json','stage2/validation.csv','stage3/batches.csv',
                    'stage3/database.json','explanations/per_user.csv.gz',
                    'explanations/counterfactual.csv','lab/M1/frozen.json','lab/M2/frozen.json',
                    'charts/validation_ua.png','charts/validation_ub.png'}
        self.assertTrue(required <= info['outputs'].keys())
        for rel,expected in info['outputs'].items():
            path = root/rel
            self.assertTrue(path.resolve().is_relative_to(root.resolve()) and not path.is_symlink())
            self.assertEqual(digest(path),expected,rel)
        meta = verify_batch(root/'stage2',required=True)
        audit = json.loads((root/'stage3/run.json').read_bytes())
        self.assertEqual(audit['status'],'PASS')
        self.assertEqual(audit['inputs'],{**meta['output_sha256'],'run.json':digest(root/'stage2/run.json')})
        for part in ('M1','M2','C1','C2','D1','D2','F1','W','Q'):
            labcore.verify(root/'lab'/part,task=part,mode='full')
        labcore.verify(root/'explanations',mode='full')
        self.assertEqual((root/'lab/W/snapshot.js').read_text(encoding='utf8'),
                         (ROOT/'web/lab/snapshot.js').read_text(encoding='utf8'))

    def test_active_lab_and_replay_paths(self):
        folder = labcore.LAB_RELEASE/'lab'
        manifest = labcore.load(labcore.LAB_RELEASE/'verification.json')
        self.assertEqual(manifest['batch'],labcore.LAB_RELEASE.name)
        self.assertEqual(manifest['official_batch'],prepare.FIVE_BATCH.name)
        expected = {f.relative_to(labcore.LAB_RELEASE).as_posix():digest(f)
                    for f in labcore.LAB_RELEASE.rglob('*') if f.is_file()
                    and f.name not in ('verification.json','.DS_Store')}
        self.assertEqual(manifest['outputs'],expected)
        for task in labcore.MODULES:
            labcore.verify(folder/task,task=task,mode='full')
        checks = labcore.load(folder/'Q/checks.json')
        self.assertEqual(checks['index_seed_rows'],audit_index(folder/'D1'))
        self.assertTrue(checks['installed_snapshot_matches'])
        self.assertEqual(digest(folder/'W/snapshot.js'),digest(labcore.WEB_SNAPSHOT))
        replay = labcore.load(labcore.LAB_RELEASE/'replay.json')
        self.assertEqual(suite.replay_commands(folder),replay['current'])
        self.assertEqual(suite.replay_commands(prepare.FIVE_BATCH/'lab',historical=True),
                         replay['historical_paths'])

    def test_web_release_uses_measured_inputs_without_replacing_archives(self):
        folder=WEB_RELEASE/'lab'
        manifest=labcore.load(WEB_RELEASE/'verification.json')
        self.assertEqual(manifest['batch'],WEB_RELEASE.name)
        self.assertEqual(manifest['measured_batch'],labcore.LAB_RELEASE.name)
        files={p.relative_to(WEB_RELEASE).as_posix():digest(p) for p in WEB_RELEASE.rglob('*')
               if p.is_file() and p.name not in ('verification.json','.DS_Store')}
        self.assertEqual(files,manifest['outputs'])
        inputs={t:labcore.LAB_RELEASE/'lab'/t for t in suite.MEASURED}
        for task in ('W','Q'):
            meta=labcore.verify(folder/task,task,'full')
            self.assertEqual(meta['argv'],labcore.command_args(task,'full',inputs))
            self.assertEqual(set(meta['inputs']),set(inputs))
            for name,path in inputs.items():
                self.assertEqual(meta['inputs'][name]['sha'],digest(path/'manifest.json'))
            if task=='W':
                inputs[task]=folder/task
        self.assertEqual(web_audit(inputs),len(suite.MEASURED))
        self.assertTrue(labcore.load(folder/'Q/checks.json')['installed_snapshot_matches'])
        self.assertEqual(digest(folder/'W/snapshot.js'),digest(SITE_SNAPSHOT))
        self.assertIn('src="../'+SITE_SNAPSHOT.name+'"',(ROOT/'web/lab/index.html').read_text(encoding='utf8'))

    def test_profiles_match_all_official_metrics_and_reject_mixing(self):
        data=json.loads(SITE_SNAPSHOT.read_text(encoding='utf8').strip().split('=',1)[1][:-1])
        metrics=data['metrics']
        self.assertEqual(audit_profiles(metrics),20)
        key=lambda r:(r['dataset'],r['profile'],r['method'],r['seed'],r['k'],r['truth'])
        records={key(r):r for r in metrics}
        self.assertEqual(len(records),len(metrics))
        for part in ('M1','M2'):
            for row in labcore.read(labcore.LAB_RELEASE/'lab'/part/'summary.csv'):
                if row['group']=='all' and row['profile'] in ('fixed10','selected','extension'):
                    published=records.pop(key(row))
                    for field,value in published.items():
                        if field!='param':
                            self.assertEqual(value,row[field],key(row))
        self.assertFalse(records)
        row=next(r for r in metrics if key(r)==('ub','selected','ItemCF-IUF','0','10','original'))
        row['param']=10
        self.assertRaisesRegex(ValueError,'网页参数不符',audit_profiles,metrics)
        row['param']=300
        row['recall']='0.248'
        self.assertRaisesRegex(ValueError,'网页指标不符',audit_profiles,metrics)

    def test_lab_and_current_share_parameters_and_metrics(self):
        for root in (prepare.FIVE_BATCH,labcore.LAB_RELEASE):
            with self.subTest(root=root.name):
                self.check_lab_metrics(root/'lab')

    def check_lab_metrics(self,folder):
        root = prepare.FIVE_BATCH
        plan = json.loads((root/'stage2/selection.json').read_bytes())
        params = json.loads((folder/'M2/frozen.json').read_bytes())
        cf = json.loads((folder/'M1/frozen.json').read_bytes())
        for ds in ('ua','ub'):
            selected = plan['datasets'][ds]['profiles']['selected']
            self.assertEqual(selected['EASE'],params['datasets'][ds]['EASE'])
            for method in ('ItemCF','ItemCF-IUF','IUF-Weighted'):
                self.assertEqual(selected[method],cf['datasets'][ds]['ratio'][method])
        metrics = labcore.read(root/'stage2/metrics.csv')
        self.assertEqual(len(metrics),20)
        lookup = {}
        for part in ('M1','M2'):
            for row in labcore.read(folder/part/'summary.csv'):
                if (row['group'],row['truth'],row['k']) == ('all','original','10'):
                    lookup[row['dataset'],row['profile'],row['method']] = row
        for row in metrics:
            profile = 'extension' if row['method']=='EASE' else row['profile']
            observed = lookup[row['dataset'],profile,row['method']]
            for k in ('hits','precision','recall','ndcg','coverage'):
                self.assertAlmostEqual(float(row[k]),float(observed[k]),places=11)
