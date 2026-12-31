import unittest
from lab_support import lab, smoke
from filtered_topk.run import answer


class FilterTests(unittest.TestCase):
    def test_all_five_paths_and_edits(self):
        p=smoke("F1")
        rows=lab.read(p/"raw.csv")
        ranks=lab.read(p/"rankings.csv")
        cases=lab.read(p/"cases.csv")
        self.assertEqual(len(rows),len(cases)*5*2)
        def movies(case):
            return [int(r["movie"]) for r in ranks if r["case"]==case["case"]]
        self.assertEqual(movies(cases[2]),[41,10,11])
        self.assertEqual(movies(cases[3]),[41,10,11])
        self.assertEqual(movies(cases[-2]),[30,41,10])
        self.assertEqual(movies(cases[-1])[0],20)
        self.assertTrue(all(not movies(c) for c in cases if c["scenario"]=="empty"))

    def test_zero_votes_unknown_year_and_alias(self):
        movies=[(1,1,0,2,1,0),(2,2,1998,4,5,1),(3,2,1990,2,8,4)]
        q=dict(year=0,minimum=0,mask=6,k=5)
        self.assertEqual(answer(movies,set(),q)[0],[(3,4),(1,0)])
        self.assertEqual(answer(movies,set(),dict(q,year=1995))[0],[(2,1)])
        self.assertEqual(answer(movies,{2},dict(q,year=1995))[0],[])
