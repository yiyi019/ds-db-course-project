"""核对实验留档和交付文档。仅本地定版时检查 Word 导读与源码。"""
import csv
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent
PROJECT = OUT.parent
MANIFEST = PROJECT / '文件清单.json'
CHECK_GUIDES = os.environ.get('T1_CHECK_GUIDES') == '1' and not MANIFEST.is_file()
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def default_batch():
    spec = spec_from_file_location('release_prepare', ROOT / 'src/prepare.py')
    config = module_from_spec(spec)
    spec.loader.exec_module(config)
    return config.DEFAULT_BATCH


class DocumentTests(unittest.TestCase):
    def test_markdown_links(self):
        names = ['README.md']
        if CHECK_GUIDES:
            names.append('代码评审与改进建议.md')
        for name in names:
            path = PROJECT / name
            if not path.exists() and not MANIFEST.exists() and not CHECK_GUIDES:
                continue
            for target in re.findall(r'\]\(([^\s)]+)', path.read_text(encoding='utf8')):
                link = urlsplit(target)
                if not link.scheme and link.path:
                    self.assertTrue((PROJECT / unquote(link.path)).exists(), target)

    if MANIFEST.is_file():
        def test_release_documents(self):
            files = json.loads(MANIFEST.read_bytes())
            for name in ('README.md', 'out/数据库实验/使用说明.txt'):
                self.assertEqual(hashlib.sha256((PROJECT / name).read_bytes()).hexdigest(), files[name])
            for name in files:
                self.assertNotRegex(Path(name).name, r'请先阅读|使用说明\.docx|源码导读|变化说明|代码评审')

        def test_release_only_contains_current_results_and_sql_evidence(self):
            files = json.loads(MANIFEST.read_bytes())
            batch = default_batch().relative_to(PROJECT).as_posix()
            self.assertIn(batch + '/verification.json', files)
            self.assertIn('out/数据库实验/results_stage3_sqlserver/summary.json', files)
            for name in files:
                if name.startswith('out/数据库实验/runs/'):
                    self.assertTrue(name.startswith(batch + '/'), name)
                if name.startswith('out/数据库实验/results'):
                    self.assertTrue(name.startswith('out/数据库实验/results_stage3_sqlserver/'), name)
                self.assertFalse(name.endswith(('.zip', '.log', '.pyc')), name)


if CHECK_GUIDES:
    class GuideTests(unittest.TestCase):
        @classmethod
        def setUpClass(cls):
            cls.guide = OUT / '06_项目解析与源码导读.docx'
            with ZipFile(cls.guide) as doc:
                cls.body = ET.fromstring(doc.read('word/document.xml')).find(W + 'body')
                cls.images = [doc.read(n) for n in doc.namelist() if n.startswith('word/media/')]

        def test_word_source_excerpts(self):
            paras = [''.join('\n' if n.tag == W + 'br' else n.text or ''
                             for n in p.iter() if n.tag in (W + 't', W + 'br'))
                     for p in self.body.findall(W + 'p')]
            self.assertEqual(sum(bool(re.match(r'^\d+　', p)) for p in paras), 7)
            locations = [i for i, p in enumerate(paras) if p.startswith('源码定位')]
            self.assertEqual(len(locations), 19)
            for i in locations:
                match = re.search(r'（(\S+) 第 (\d+)～(\d+) 行）$', paras[i])
                self.assertIsNotNone(match, paras[i])
                filename, first, last = match.groups()
                first, last = int(first), int(last)
                lines = (ROOT / filename).read_text(encoding='utf-8-sig').splitlines()
                self.assertTrue(1 <= first <= last <= len(lines), paras[i])
                expected = '\n'.join(f'{j:3d} | {lines[j-1]}' for j in range(first, last+1))
                self.assertEqual(paras[i+1], expected, paras[i])

        def test_word_tables_images_and_links(self):
            tables = self.body.findall(W + 'tbl')
            self.assertEqual(len(tables), 8)
            self.assertEqual(len(self.images), 2)
            self.assertTrue(all(self.images))
            for path in (self.guide, OUT / '07_初版与当前版变化说明.docx'):
                with ZipFile(path) as doc:
                    for rel in ET.fromstring(doc.read('word/_rels/document.xml.rels')):
                        if rel.get('TargetMode') == 'External':
                            link = urlsplit(rel.get('Target'))
                            if link.scheme not in ('http', 'https'):
                                self.assertFalse(link.scheme, rel.get('Target'))
                                self.assertTrue((path.parent / unquote(link.path)).is_file(), link.path)

            # 直接用正式批次复核导读中的模型指标。
            with (default_batch() / 'stage2/metrics.csv').open(encoding='utf-8-sig') as stream:
                metrics = {(r['dataset'], r['profile'], r['method']): r for r in csv.DictReader(stream)}
            rows = tables[3].findall(W + 'tr')[1:]
            self.assertEqual(len(rows), 8)
            for row in rows:
                cells = [''.join(t.text or '' for t in c.iter(W + 't')) for c in row.findall(W + 'tc')]
                dataset, profile = cells[0].split(' · ')
                metric = metrics[dataset, profile, cells[1]]
                expected = [metric['L'], f"{int(metric['hits']):,}"]
                expected.extend(f"{float(metric[k]):.2%}" for k in ('precision', 'recall', 'ndcg'))
                self.assertEqual(cells[2:], expected + [metric['covered'] + ' 部'])


class ArchiveTests(unittest.TestCase):
    def test_current_results_match_delivery_manifest(self):
        folder = default_batch()
        outputs = json.loads((folder/'verification.json').read_bytes())['outputs']
        self.assertTrue({'stage2/metrics.csv','stage2/bench.csv','stage3/database.json',
                         'baseline/data/c_top.csv','rating_weights/metrics.csv'} <= outputs.keys())
        for name, digest in outputs.items():
            self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),digest,name)

    def test_database_inputs_match_current_measurements(self):
        batch = default_batch()
        manifest = json.loads((batch/'stage2/run.json').read_bytes())
        audit = json.loads((batch/'stage3/run.json').read_bytes())
        self.assertEqual(audit['tasks']['database']['status'], 'PASS')
        expected = dict(manifest['output_sha256'])
        expected['run.json'] = hashlib.sha256((batch/'stage2/run.json').read_bytes()).hexdigest()
        self.assertEqual(audit['inputs'], expected)
        for name, digest in expected.items():
            self.assertEqual(hashlib.sha256((batch/'stage2'/name).read_bytes()).hexdigest(), digest, name)
