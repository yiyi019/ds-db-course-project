"""检查计时对比的配对和统计口径，不用速度阈值判断程序正确性。"""
from pathlib import Path
import unittest
from unittest.mock import patch

from compare_performance import check, compare, SIZES, LOADS, STORES


class ComparisonTests(unittest.TestCase):
    def test_timing_only_may_differ(self):
        a = {1:{'top_ms':'1','checksum':'42','bytes':'16','crossings':'3'},
             2:{'top_ms':'2','checksum':'84','bytes':'16','crossings':'3'}}
        b = {k:dict(a[k],top_ms='5') for k in reversed(a)}
        check(a,b)
        for name in ('bytes','checksum','crossings'):
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,name):
                check(a,{**b,1:dict(b[1],**{name:'999'})})
        with self.assertRaisesRegex(ValueError,'轮次'):
            check(a,{1:b[1]})

    def test_sum_inside_trial_and_exclude_build(self):
        # 每次恰有一种慢操作，单项中位数之和不等于整轮中位数。
        def batch(slow):
            rows = {}
            for n in SIZES:
                for mode in LOADS:
                    for store in STORES:
                        for i in range(1,11):
                            row = dict(build_ms=1000,lookup_ms=1,filter_ms=1,update_ms=1,top_ms=1,bytes=8)
                            row[('lookup_ms','update_ms','top_ms')[i%3]] = slow
                            rows[n,mode,store,i] = row
            return rows
        with patch('compare_performance.load',side_effect=[batch(9),batch(9),batch(3),batch(3)]):
            result = compare(Path('.'))
        totals = [r for r in result if r['operation']=='total']
        self.assertEqual(len(totals),len(SIZES)*len(LOADS)*len(STORES))
        for r in totals:
            self.assertEqual((r['before_ms'],r['after_ms'],r['trials_per_version']),(12,6,20))
            self.assertEqual(r['reduction_pct'],50)
            self.assertTrue(r['faster_in_both'])


if __name__=='__main__':
    unittest.main()
