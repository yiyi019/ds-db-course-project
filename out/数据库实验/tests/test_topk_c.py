import unittest
from lab_support import lab, smoke


class TopKTests(unittest.TestCase):
    def test_heap_and_cutoff(self):
        p=smoke("C2")
        self.assertEqual(lab.load(p/"heap.json")[-1][3:],[10,41,30])
        for k in (5,10,20,50,100,500):
            rows=[r for r in lab.read(p/"raw.csv") if int(r["k"])==k and r["source"]=="ties"]
            self.assertEqual(len({r["algorithm"] for r in rows}),4)
            self.assertEqual(len({r["checksum"] for r in rows}),1)
            self.assertEqual({int(r["returned"]) for r in rows},{min(k,64)})
