"""配对统计的手算边界与正式批次回归测试。"""
import csv
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'experiments'))
import paired


class PairedTests(unittest.TestCase):
    def test_pair_by_id_skip_empty_truth_and_keep_empty_bands(self):
        # 两个有效用户分别多命中 1/2 和 2/4，其余两档无有效用户。
        left = {3:(200, 4, 3), 2:(50, 0, 0), 1:(49, 2, 1)}
        right = {1:(49, 2, 0), 2:(50, 0, 0), 3:(200, 4, 1)}
        out = paired.compare(left, right)
        self.assertEqual([out[k] for k in ('users', 'better', 'equal', 'worse')], [2, 2, 0, 0])
        self.assertEqual([out[k] for k in ('delta', 'lo', 'hi')], [.5, .5, .5])
        self.assertEqual([s['delta'] for s in out['segments']], [.5, None, None, .5])

    def test_macro_delta_and_sign(self):
        left = {1:(50, 1, 1), 2:(100, 4, 0), 3:(199, 3, 1)}
        right = {1:(50, 1, 0), 2:(100, 4, 1), 3:(199, 3, 1)}
        out = paired.compare(left, right)
        self.assertEqual(out['delta'], .25)
        self.assertEqual([out[k] for k in ('better', 'equal', 'worse')], [1, 1, 1])
        self.assertEqual([s['users'] for s in out['segments']], [0, 1, 2, 0])
        self.assertLess(out['lo'], 0)
        self.assertGreater(out['hi'], 0)

    def test_bad_pairs(self):
        for right in ({2:(20, 1, 0)}, {1:(21, 1, 0)}, {1:(20, 2, 0)}):
            self.assertRaises(ValueError, paired.compare, {1:(20, 1, 1)}, right)
        self.assertRaises(ValueError, paired.compare, {1:(20, 0, 0)}, {1:(20, 0, 0)})
        row = dict(dataset='ua', profile='selected', method='ItemCF', user_id=1,
                   history=20, relevant=1, hits=0)
        self.assertRaises(ValueError, paired.index_users, [row, row], 'ua')

    def test_official_snapshot_against_stage2(self):
        data = paired.snapshot()
        self.assertEqual(paired.OUTPUT.read_text(encoding='utf8'), paired.script(data))
        source = paired.result_source()
        with (source / 'groups.csv').open(encoding='utf8', newline='') as f:
            groups = {(r['dataset']+'_'+r['profile'], r['method'], r['history_band']): r
                      for r in csv.DictReader(f)}
        self.assertEqual(set(data['groups']), {'ua_fixed10', 'ua_selected', 'ub_fixed10', 'ub_selected'})
        for key, models in data['groups'].items():
            self.assertEqual(len(models), 4)
            for model in models:
                self.assertEqual(len(model['segments']), 4)
                self.assertEqual(sum(seg['users'] for seg in model['segments']), model['users'])
                for row in [model, *model['segments']]:
                    band = row.get('label', 'all')
                    left = groups[key, model['method'], band]
                    right = groups[key, model['base'], band]
                    self.assertEqual(row['users'], int(left['users']))
                    self.assertEqual(row['users'], row['better'] + row['equal'] + row['worse'])
                    self.assertAlmostEqual(row['delta'], float(left['recall']) - float(right['recall']), places=11)
                    if model['base'] == paired.POPULAR:
                        for field in ('better', 'equal', 'worse'):
                            self.assertEqual(row[field], int(left[field]))


if __name__ == '__main__':
    unittest.main()
