import unittest
import numpy as np
from lab_support import lab, smoke
from alternatives.run import bpr,ease,rank
from evaluation.protocol import model_for


class AlternativeTests(unittest.TestCase):
    def test_tiny_solve_and_seed(self):
        model=model_for([(1,1,5,1),(1,2,5,2),(2,2,2,3)],(2,4),{})
        w=ease(model.fav,2)
        np.testing.assert_allclose(w.diagonal(),0)
        self.assertAlmostEqual(w[0,1],1/3)
        with self.assertRaises(ValueError):
            ease(model.fav,0)
        for a,b in zip(bpr(model,2,2,42),bpr(model,2,2,42)):
            np.testing.assert_array_equal(a,b)
        _,pads=rank(model,np.full((2,4),-1.),2,True)
        self.assertEqual(pads,[2,2])

    def test_identical_splits(self):
        p=smoke("M2")
        self.assertEqual(lab.load(p/"splits.json"),lab.load(smoke("M1")/"splits.json"))
        self.assertEqual(len(lab.read(p/"seed_stats.csv")),4)
        for ds,chosen in lab.load(p/"frozen.json")["datasets"].items():
            for method,param in chosen.items():
                records=[r for r in lab.read(p/"validation.csv") if r["dataset"]==ds and r["method"]==method]
                best=max(records,key=lambda r:(float(r["recall"]),float(r["precision"]),-int(r["param"])))
                self.assertEqual(param,int(best["param"]))
