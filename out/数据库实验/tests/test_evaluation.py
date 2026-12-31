import unittest
from lab_support import lab, smoke
from evaluation.protocol import dataset,labels,protocols,model_for


class ProtocolTests(unittest.TestCase):
    def test_temporal_groups_never_leak(self):
        d,*_=dataset(False)
        for key in ("global","personal"):
            train,test,_=protocols(d)[key]
            self.assertCountEqual(train+test,d["u.data"])
            self.assertTrue(all(r[3]<s[3] for r in train for s in test if key=="global" or r[0]==s[0]))

    def test_entity_truth_and_missing_positive(self):
        model=model_for([(1,1,2,1)],(2,4),{2:1,4:3})
        truth,drop=labels(model,[(1,2,4,2),(1,3,5,2),(1,4,5,3),(2,3,1,3)])
        self.assertEqual(truth[1],dict(original={2,3,4},reachable={3,4},entity={3}))
        self.assertEqual(truth[2]["original"],set())
        self.assertEqual(len(drop),1)
        with self.assertRaises(ValueError):
            labels(model,[(1,1,2,2)])

    def test_leave_ten_and_fixed_profiles(self):
        p=smoke("M1")
        rows=lab.read(p/"choices.csv")
        self.assertEqual(len(rows),8)
        self.assertEqual({d:sum(r["dataset"]==d for r in rows) for d in ("ua","ub")},{"ua":4,"ub":4})
        self.assertEqual({r["k"] for r in lab.read(p/"summary.csv")},{"5","10","20"})
