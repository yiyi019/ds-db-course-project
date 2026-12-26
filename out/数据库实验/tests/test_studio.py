"""离线资源、独立导出页以及浏览器与 Python 的排名一致性。"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
sys.path.insert(0, str(ROOT/'experiments'))
import charts
import console
import database_page
import model


class StudioTests(unittest.TestCase):
    def test_database_snapshot(self):
        self.assertEqual(database_page.OUTPUT.read_text(encoding='utf8'), database_page.snapshot())

    def test_export_has_no_dependency_on_official_web_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            charts.copy_page(Path(temp))
            page = (Path(temp)/'01_双击演示.html').read_text(encoding='utf8')
        self.assertNotIn('src="web/', page)
        self.assertNotIn('href="web/', page)
        self.assertIn('src="./summary.js"', page)
        self.assertIn('function setupStudio()', page)

    def test_browser(self):
        if not shutil.which('node') or subprocess.run(
                ['node', '-e', "require.resolve('playwright')"],
                cwd=ROOT/'tests', capture_output=True).returncode:
            self.skipTest('需要 Node.js 和 Playwright')
        archive = next((p/'ml-100k.zip' for p in (ROOT, ROOT.parent.parent)
                        if (p/'ml-100k.zip').exists()), None)
        cases = []
        if archive:
            _, scores = console.load_scores(False)
            session = console.RatingSession(scores)
            for method in (model.ITEM, model.IUF, model.WEIGHTED):
                for weights in model.WEIGHT_LABELS:
                    session.set_weights(weights)
                    for u, length, k in [(1, 10, 10), (40, 5, 5), (685, 150, 20)]:
                        cases.append([method, weights, u, length, k,
                                      session.recommend(u, method, length, k)])
        payload = dict(archive=str(archive) if archive else None, cases=cases)
        proc = subprocess.run(['node', str(ROOT/'tests/studio.cjs')], input=json.dumps(payload),
                              text=True, capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == '__main__':
    unittest.main()
