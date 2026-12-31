"""正式 EASE、历史兼容和同一份 ZIP 在浏览器中的数值复核。"""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import charts
import console
import model
import prepare
import stage2

EASE = model.EASE


class EaseTests(unittest.TestCase):
    def test_solve_matches_independent_ridge_regressions(self):
        x = np.array([[1,1,0,0],[1,0,1,0],[0,1,0,0],[1,1,0,0]],dtype=float)
        original = x.copy()
        for reg in (2,300):
            w = model.fit_ease(x,reg)
            self.assertTrue(np.all(w.diagonal()==0))
            self.assertTrue(np.any(w<0))
            for i in range(x.shape[1]):
                other = np.arange(x.shape[1])!=i
                a = x[:,other]
                expected = np.linalg.solve(a.T@a+reg*np.eye(a.shape[1]),a.T@x[:,i])
                np.testing.assert_allclose(w[other,i],expected,atol=1e-14)
        np.testing.assert_array_equal(x,original)
        for reg in (0,-1,np.nan,np.inf):
            self.assertRaises(ValueError,model.fit_ease,x,reg)

    def test_dedup_fallback_and_weights(self):
        train = [(1,1,3),(1,2,1),(2,1,4),(2,3,4),(2,4,4),(2,5,4),(3,2,4),(3,6,4)]
        m = model.Recommender(train,(4,8),aliases={4:3,5:1})
        self.assertRaises(ValueError,m.recommend,EASE,10)
        with patch.object(m,'neighbors',side_effect=AssertionError('EASE 不需要近邻排序')):
            for strategy in (None,*model.WEIGHT_LABELS):
                lists,pads = m.recommend(EASE,weights=strategy)
                self.assertEqual(pads[3],6)
                self.assertEqual(len(lists[0]),4)
                self.assertEqual(sum(v==0 for _,v in lists[0]),pads[0])
                self.assertEqual({m.entity[j-1] for j,_ in lists[0]},{3,6,7,8})
                self.assertEqual(pads[0],4 if strategy in (None,'binary') else 2 if strategy=='raw' else 3)
                for u,expected in enumerate(lists,1):
                    got,_ = m.recommend(EASE,weights=strategy,user_id=u)
                    np.testing.assert_allclose(got[0],expected,atol=1e-12)
        self.assertEqual(m.recommend(EASE,weights='adaptive')[0][0][-1][1],0)

    def test_session_invalidation_and_reset(self):
        session = console.RatingSession({(1,1):3,(1,2):1,(2,1):4,(2,3):5},(2,6))
        query = lambda: session.recommend(1,EASE,300)
        with patch.object(model,'fit_ease',wraps=model.fit_ease) as fit:
            before = query()
            self.assertGreater(before[0][1],0)
            session.set_weights('binary')
            self.assertEqual(sum(score for _,score in query()),0)
            session.set_weights('adaptive')
            session.edit(1,1,2)
            self.assertNotEqual(before,query())
            self.assertEqual(fit.call_count,1)
            session.edit(1,1,4)
            query()
            self.assertEqual(fit.call_count,2)
            session.reset()
            self.assertEqual(query(),before)
            self.assertEqual(fit.call_count,3)

    def test_original_batch_and_current_menu(self):
        old = prepare.result_source()
        table = console.evaluation_table(old,'fixed10',EASE)
        self.assertIn('四模型评估',table)
        self.assertIn('本历史批次未评估',table)
        self.assertNotIn('*EASE',table)
        commands = ['6','685','11','EASE','10','binary','10','adaptive','8','0']
        with patch.object(sys,'argv',['console.py']),patch('builtins.input',side_effect=commands), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            console.main()
        text = out.getvalue()
        self.assertIn('当前模型 EASE λ=300',text)
        self.assertIn('个性化推荐 0 部，热门补位 10 部',text)
        self.assertIn('个人均分 2.05',text)
        self.assertIn('五模型评估',text)
        self.assertRegex(text,r'\*EASE\s+λ=300\s+934\s+1630')

    def test_frozen_grid_and_published_summary(self):
        script = (ROOT/'web/five.js').read_text(encoding='utf8')
        data = json.loads(script.split(' = ',1)[1].rstrip(';\n'))
        self.assertEqual(data['easeLambda'],model.EASE_REG)
        for key,rows in data['models'].items():
            self.assertEqual(tuple(r['method'] for r in rows),model.FORMAL_METHODS)
            e = rows[-1]
            self.assertEqual((e['L'],e['lambda']),(0,300))
            self.assertEqual((e['hits'],e['covered']),(1630,331) if key.startswith('ua') else (1612,338))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            src = prepare.FIVE_BATCH/'stage2'
            self.assertEqual(script,charts.five_script(src))
            stage2.reuse_plan(src,target)
            plan = json.loads((target/'selection.json').read_bytes())
            validation = charts.read(target/'validation.csv')
            stage2.validation_grids(validation,plan)
            validation = [r for r in validation if r['dataset']=='ua']
            part = stage2.split_plan(plan,'ua')
            selected = part['profiles']['selected']
            stage2.validation_grid(validation,selected)
            changed = next(v for v in model.EASE_GRID if v!=selected[EASE])
            with self.assertRaisesRegex(ValueError,'EASE'):
                stage2.validation_grid(validation,{**selected,EASE:changed})
            with self.assertRaisesRegex(ValueError,'EASE'):
                stage2.validation_grid(validation[:-1],selected)
            part['profiles']['fixed10'][EASE] = changed
            self.assertRaises(ValueError,stage2.methods_for,plan)
        for row in [{'method':EASE,'L':10,'lambda':300},{'method':EASE,'L':0},
                    {'method':model.ITEM,'L':10,'lambda':300}]:
            self.assertRaises(ValueError,stage2.row_param,row)

    def test_home_lab_and_browser_parity(self):
        if not shutil.which('node') or subprocess.run(
                ['node','-e',"require.resolve('playwright')"],cwd=ROOT/'tests',capture_output=True).returncode:
            self.skipTest('需要现有 Node 和 Playwright')
        archive = next(p/'ml-100k.zip' for p in (ROOT,ROOT.parent.parent) if (p/'ml-100k.zip').is_file())
        _,scores = console.load_scores(False)
        session = console.RatingSession(scores)
        cases = []
        for weight in model.WEIGHT_LABELS:
            session.set_weights(weight)
            for uid,k in ((1,10),(40,5),(685,20),(943,10)):
                cases.append([weight,uid,k,session.recommend(uid,EASE,300,k)])
        session.set_weights('adaptive')
        session.edit(685,269,4)
        edit = session.recommend(685,EASE,300)
        # 临时访客不参加训练，追加空行后只写入预测历史。
        guest = model.Recommender(((u,m,r) for (u,m),r in scores.items()),(944,1682),aliases=prepare.MOVIE_ALIASES)
        guest.ratings[-1,:2] = [3,1]
        guest.seen_entities[-1] = {1,2}
        expected = guest.recommend(EASE,k=5,user_id=944,weights='adaptive')[0][0]
        payload = dict(archive=str(archive),cases=cases,edit=edit,guest=expected)
        proc = subprocess.run(['node','tests/ease.cjs'],input=json.dumps(payload),text=True,
                              capture_output=True,cwd=ROOT,timeout=100)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertIn('EASE PASS',proc.stdout)


if __name__=='__main__':
    unittest.main()
