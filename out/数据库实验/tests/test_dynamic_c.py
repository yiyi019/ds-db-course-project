import random
import tempfile
import unittest
import numpy as np
from lab_support import lab, smoke
from dynamic_c.generator import synthetic
from dynamic_c.run import replay, oracle


class DynamicTests(unittest.TestCase):
    def test_operation_trace_and_rejected_writes(self):
        rows=lab.read(smoke("C1")/"trace.csv")
        self.assertEqual(len(rows),29*6)
        for step in (2,8,11):
            self.assertEqual({r["result"] for r in rows if int(r["step"])==step},{"0"})
        self.assertTrue(all(r["active"]=="5" for r in rows if r["step"]=="28"))
        raw=lab.read(smoke("C1")/"raw.csv")
        for group in ("uniform","tail","hot"):
            self.assertEqual(len({(r["state"],r["checksum"]) for r in raw if r["distribution"]==group}),1)

    def test_growth_collisions_and_repeated_delete(self):
        rng=random.Random(1009)
        rows=[(1,1,2),(2,1,5)]
        operations=[("I",1,m,3) for m in range(2,33)]
        for _ in range(800):
            u,m=rng.randrange(1,8),rng.randrange(1,33)
            operations.extend([("D",u,m,0),("I",u,m,rng.randrange(1,6)),("U",u,m,rng.randrange(1,6)),
                               ("G",u,m,0),("F",u,1,4),("T",u,1,0)])
        expected=oracle(rows,32,operations)
        with tempfile.TemporaryDirectory() as tmp:
            root=lab.Path(tmp)
            program=lab.compile_c(root,"dynamic_c/bench.c")
            trace=replay(program,root,np.array(rows),7,32,operations,1,{},True)
        for r in trace:
            self.assertEqual((int(r["result"]),int(r["active"])),expected[int(r["step"])],r)

    def test_unique_reproducible_pairs(self):
        for profile in ("uniform","tail","hot"):
            a=synthetic(20,1000,200,profile,42)
            self.assertEqual(len(np.unique(a[:,:2],axis=0)),200)
            np.testing.assert_array_equal(a,synthetic(20,1000,200,profile,42))
        with self.assertRaises(ValueError):
            synthetic(20,1000,199,"uniform",42)
