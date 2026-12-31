import unittest
from lab_support import lab, smoke
from db_index.run import seed_spec, validate_seed, payload
from acceptance.run import audit_index
from model import FORMAL_METHODS, METHODS


class IndexTests(unittest.TestCase):
    def test_actual_four_and_five_model_input(self):
        for root,methods,size in [(lab.HISTORICAL,METHODS,37720),(lab.CURRENT,FORMAL_METHODS,47150)]:
            spec=seed_spec(root)
            self.assertEqual(tuple(spec['methods']),methods)
            self.assertEqual(spec['seed_rows'],size)
            self.assertEqual(size,spec['users']*len(methods)*spec['k'])
        _,recs,spec=payload(True)
        self.assertEqual(spec,seed_spec(lab.CURRENT))
        self.assertEqual({m for m,*_ in recs},set(FORMAL_METHODS))
        self.assertEqual(len(recs),47150)
        self.assertEqual(audit_index(lab.LAB_RELEASE/'lab/D1'),len(recs))

    def test_invalid_seed_refused_even_with_correct_total(self):
        _,rows,spec=payload(False)
        for bad in [rows[:-1],rows[1:]+[rows[1]],
                    [("bad",*rows[0][1:]),*rows[1:]],
                    [("ItemCF",1,4,10,0.5,0),*rows[1:]]]:
            with self.assertRaises(ValueError):
                validate_seed(bad,spec)

    def test_sql_script_uses_the_same_profile_and_dynamic_scale(self):
        # 静态检查；SQL Server 实测另计。
        sql=(lab.ROOT/'sql/05_index_rw.sql').read_text(encoding='utf8')
        self.assertIn("FROM dbo.Runs WHERE split_id='ua' AND profile='fixed10'",sql)
        self.assertIn('@models NOT IN (4,5)',sql)
        self.assertIn('@expected int=@models*@users*@k',sql)
        self.assertIn('FROM #Seed)<>@expected',sql)
        self.assertIn('THEN @expected ELSE 500',sql)
        self.assertIn('WHERE b=11+@trial)<>@expected',sql)
        self.assertIn('variant=@idx)<>2*@k',sql)
        self.assertNotRegex(sql,r'37720|47150')

    def test_results_and_write_totals(self):
        p=smoke("D1")
        plans=lab.load(p/"plans.json")
        for variant in ("base","index"):
            self.assertEqual(plans[variant+"_absent"]["expected"],[])
            self.assertEqual(plans[variant+"_early"]["expected"][0][0],1)
            self.assertEqual(plans[variant+"_recent"]["expected"][0][0],3)
        for r in lab.read(p/"raw.csv"):
            self.assertAlmostEqual(float(r["statement_ms"])+float(r["commit_ms"]),float(r["total_ms"]))
            if r["op"]=="append":
                self.assertEqual(int(r["rows_after"])-int(r["initial"]),9)
        for r in lab.read(p/"tradeoff.csv"):
            self.assertEqual(bool(r["reads_per_write"]),float(r["gain_ms"])>0 and float(r["extra_ms"])>0)
