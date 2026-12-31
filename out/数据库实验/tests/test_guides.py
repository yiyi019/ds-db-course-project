"""核对实验留档和交付文档。仅本地定版时检查 Word 导读与源码。"""
import csv
import hashlib
import sys
import json
import os
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'experiments'))
import labcore
from lab_export.run import P1_RELEASE, WEB_RELEASE
from lab_export import windows
OUT = ROOT.parent
PROJECT = OUT.parent
MANIFEST = PROJECT / '文件清单.json'
CHECK_GUIDES = os.environ.get('T1_CHECK_GUIDES') == '1' and not MANIFEST.is_file()
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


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
            batches = tuple(p.relative_to(PROJECT).as_posix()+'/' for p in
                       (labcore.HISTORICAL,labcore.CURRENT,labcore.LAB_RELEASE,P1_RELEASE,WEB_RELEASE))
            for batch in batches:
                self.assertIn(batch+'verification.json',files)
                manifest = json.loads((PROJECT/batch/'verification.json').read_bytes())
                for rel,digest in manifest['outputs'].items():
                    self.assertEqual(files[batch+rel],digest,rel)
            for path in [labcore.SQL_RECORD/'summary.json',
                         *(windows.RECORD/name for name in windows.FILES)]:
                self.assertEqual(files[path.relative_to(PROJECT).as_posix()],labcore.sha(path))
            for name in files:
                if name.startswith('out/数据库实验/runs/'):
                    self.assertTrue(name.startswith(batches), name)
                if name.startswith('out/数据库实验/results'):
                    self.fail('提交副本应使用 docs 中脱敏的 Windows 记录，发现 '+name)
                self.assertFalse(name.endswith(('.zip', '.log', '.pyc')), name)


if CHECK_GUIDES:
    # Word 仅在本地定版时核对。直接读 OOXML，不要求用户安装 Word 或 python-docx。
    R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
    DRAW = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
    SQL_HISTORY = PROJECT / 'docs/sqlserver_evidence_20261227'

    def word_text(element):
        return ''.join('\n' if node.tag == W + 'br' else node.text or ''
                       for node in element.iter() if node.tag in (W + 't', W + 'br'))

    def read_rows(path):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            return list(csv.DictReader(stream))

    def read_word(name):
        with ZipFile(OUT / name) as doc:
            body = ET.fromstring(doc.read('word/document.xml')).find(W + 'body')
        paragraphs = [word_text(p) for p in body.findall(W + 'p')]
        tables = [[[word_text(c) for c in row.findall(W + 'tc')] for row in table.findall(W + 'tr')]
                  for table in body.findall(W + 'tbl')]
        # 首列标题唯一，新增表格或调整章节顺序时不依赖表序号。
        return paragraphs, {table[0][0]: table for table in tables}

    class GuideTests(unittest.TestCase):
        guide = '06_项目解析与源码导读.docx'
        changes = '07_初版与当前版变化说明.docx'

        @classmethod
        def setUpClass(cls):
            cls.paras, cls.tables = read_word(cls.guide)
            cls.notes, cls.comparison = read_word(cls.changes)
            cls.stage2 = labcore.CURRENT / 'stage2'
            cls.stage3 = labcore.CURRENT / 'stage3'

        def test_word_source_excerpts(self):
            self.assertEqual([p[0] for p in self.paras if re.match(r'^\d　', p)], list('1234567'))
            excerpts = set()
            for i, label in enumerate(self.paras):
                if not label.startswith('源码定位'):
                    continue
                with self.subTest(label=label):
                    match = re.search(r'（(\S+) 第 (\d+)～(\d+) 行）$', label)
                    self.assertIsNotNone(match)
                    filename, first, last = match.groups()
                    first, last = int(first), int(last)
                    src = (ROOT / filename).resolve()
                    self.assertTrue(src.is_relative_to(ROOT))
                    lines = src.read_text(encoding='utf-8-sig').splitlines()
                    self.assertTrue(1 <= first <= last <= len(lines))
                    expected = '\n'.join(f'{j:3d} | {lines[j-1]}' for j in range(first, last+1))
                    self.assertEqual(self.paras[i+1], expected)
                    excerpts.add((filename, first, last))
            self.assertEqual(len(excerpts), 21)
            self.assertIn('def fit_ease(', '\n'.join(self.paras))
            self.assertTrue(any(name == 'src/local_ratings.py' for name, _, _ in excerpts))

        def test_models_and_split_specific_parameters(self):
            plan = json.loads((self.stage2 / 'selection.json').read_bytes())
            rows = read_rows(self.stage2 / 'metrics.csv')
            methods = ('Popular', 'ItemCF', 'ItemCF-IUF', 'IUF-Weighted', 'EASE')
            data = {(r['dataset'], r['profile'], r['method']): r for r in rows}
            self.assertEqual(len(rows), 20)
            expected, summary = [], []
            for ds in ('ua', 'ub'):
                for profile, label in (('fixed10', '固定'), ('selected', '选参')):
                    params = plan['datasets'][ds]['profiles'][profile]
                    for method in methods:
                        row = data[ds, profile, method]
                        key = 'lambda' if method == 'EASE' else 'L'
                        value = params[method]
                        self.assertEqual(int(row[key]), value)
                        param = ('λ=' if key == 'lambda' else 'L=') + str(value)
                        fields = [f"{int(row['hits']):,}"]
                        fields.extend(f"{float(row[k]):.2%}" for k in ('precision', 'recall', 'ndcg'))
                        fields.append(row['covered'])
                        expected.append([ds+' '+label, method, '—' if method == 'Popular' else param, *fields])
                        if ds == 'ua' and profile == 'fixed10':
                            summary.append([method, *fields])
            self.assertEqual(self.tables['划分与方案'][1:], expected)
            self.assertEqual(self.comparison['模型'][1:], summary)

        def test_c11_independent_timings(self):
            rows = read_rows(self.stage2 / 'bench_summary.csv')
            samples = {(r['store'], r['operation']): r for r in rows
                       if r['n'] == '100000' and r['workload'] == 'independent'}
            expected = []
            for key, name in zip(('array', 'sorted', 'hash', 'indexed'),
                                 ('顺序表', '有序表', '普通哈希表', '带索引哈希表')):
                cells = [name]
                for op in ('build', 'lookup', 'update', 'filter', 'top'):
                    cells.append(f"{float(samples[key, op]['median_ms']):.4f}")
                cells.append(f"{int(samples[key, 'top']['bytes']) / (1024**2):.2f}")
                expected.append(cells)
            for tables in (self.tables, self.comparison):
                self.assertEqual(tables['结构'][1:], expected)

        def test_sqlite_and_historical_windows_are_separate(self):
            current = json.loads((self.stage3 / 'database.json').read_bytes())
            old = json.loads((SQL_HISTORY / 'summary.json').read_bytes())
            self.assertEqual(current['engine'], 'SQLite')
            self.assertEqual(current['model_results'], current['batches'] * 5)
            self.assertEqual(old['stage3_sql']['model_results'], old['stage3_sql']['batches'] * 4)
            historical = []
            for index in old['index_04']:
                median = index['median']
                historical.append([str(index['batches']), f"{median['before_io']} 页",
                                   f"{median['after_io']} 页", f"{median['before_insert_us']/1000:.3f} ms",
                                   f"{median['after_insert_us']/1000:.3f} ms"])
            for tables in (self.tables, self.comparison):
                self.assertEqual(tables['批次数'][1:], historical)
            for paragraphs in (self.paras, self.notes):
                prose = '\n'.join(paragraphs)
                for key in ('scores_recomputed', 'readback_rows'):
                    self.assertIn(f'{current[key]:,}', prose)
                self.assertIn(f"{old['stage3_sql']['readback_rows']:,}", prose)
                self.assertNotIn('尚未在 SQL Server 真机复测', prose)
                self.assertNotIn('BLOCKED', prose)
            rows = read_rows(labcore.LAB_RELEASE / 'lab/D1/summary.csv')
            times = {(r['family'], r['op'], r['variant']): float(r['total_ms']) for r in rows}
            operations = [('movie', 'movie')] + [('latest', k) for k in ('early', 'recent', 'absent', 'append')]
            self.assertEqual([row[1:3] for row in self.tables['SQLite 操作'][1:]],
                             [[f'{times[family, op, v]:.4f} ms' for v in ('base', 'index')]
                              for family, op in operations])

        def test_windows_measurements_and_scope(self):
            data = windows.verify(labcore.LAB_RELEASE/'lab/F1')
            bench = data['benchmark']
            expected = []
            for field,ops,unit in (
                ('reads', [('r_movie50','电影 50 均分'),('b_u1','仅首批出现'),
                           ('b_u2','最近一批出现'),('b_u999','无记录用户')], '逻辑读 / 页'),
                ('writes',[('insert','新增 500 条'),('update','修改 500 条'),
                           ('delete','删除 500 条'),('append','追加 47,150 条')], '整批 / ms')):
                for key,label in ops:
                    index = 'IX_latest' if key in ('b_u1','b_u2','b_u999','append') else 'IX_movie'
                    values = [f'{v:,.4f}'.rstrip('0').rstrip('.') for v in bench[field][key]]
                    expected.append([label,*values,unit,index])
            before,after = bench['writes']['append']
            for paragraphs,tables in ((self.paras,self.tables),(self.notes,self.comparison)):
                prose = '\n'.join(paragraphs)
                self.assertEqual(tables['SQL 05 操作'][1:], expected)
                for text in (P1_RELEASE.name,'SQL Server 2025 Express','tempdb','10 轮',
                             f'{after/before-1:.2%}','6 份完整 XML','37,711 行','1222','2627','仅验证 F1 用例 2'):
                    self.assertIn(text,prose)
                for key in ('before','after'):
                    self.assertIn('、'.join(str(p[key]) for p in data['plans'])+' 页',prose)

        def test_interaction_and_lab_results(self):
            console = json.loads((self.stage3 / 'console.json').read_bytes())
            browser = json.loads((self.stage3 / 'browser.json').read_bytes())
            export, = read_rows(WEB_RELEASE / 'lab/W/summary.csv')
            check, = read_rows(WEB_RELEASE / 'lab/Q/summary.csv')
            for paragraphs in (self.paras, self.notes):
                prose = '\n'.join(paragraphs)
                for batch in (labcore.CURRENT, labcore.HISTORICAL, labcore.LAB_RELEASE, WEB_RELEASE):
                    self.assertIn(batch.name, prose)
                self.assertIn(f"{console['lists_checked']:,}", prose)
                for k in ('full', 'cached'):
                    self.assertIn(f"{browser['medians'][k]:.1f} 毫秒", prose)
                self.assertIn(export['cases'] + ' 个条件热门榜场景', prose)
            text = '\n'.join(self.paras)
            self.assertIn(export['metrics'] + ' 条指标', text)
            self.assertIn(f"{int(check['recomputed']):,} 组记录", text)
            self.assertIn(check['rejected'] + ' 份篡改副本', text)

        def test_embedded_figures_and_relative_links(self):
            for name in (self.guide, self.changes):
                with self.subTest(name=name), ZipFile(OUT / name) as doc:
                    self.assertIsNone(doc.testzip())
                    body = ET.fromstring(doc.read('word/document.xml'))
                    rels = {r.get('Id'): r for r in ET.fromstring(doc.read('word/_rels/document.xml.rels'))}
                    targets = set()
                    for link in body.iter(W + 'hyperlink'):
                        rel = rels[link.get(R + 'id')]
                        target = urlsplit(rel.get('Target'))
                        self.assertFalse(target.scheme or target.netloc or Path(target.path).is_absolute())
                        file = (OUT / unquote(target.path)).resolve()
                        self.assertTrue(file.is_relative_to(PROJECT) and file.is_file(), file)
                        targets.add(file)
                        tip = link.get(W + 'tooltip', '')
                        if tip.startswith('归档内路径：'):
                            with ZipFile(file) as archive:
                                self.assertIn(tip.split('：', 1)[1], archive.namelist())
                    for file in (self.stage2 / 'metrics.csv', self.stage2 / 'selection.json',
                                 self.stage2 / 'bench_summary.csv', self.stage3 / 'database.json',
                                 labcore.LAB_RELEASE / 'lab/D1/summary.csv', WEB_RELEASE / 'lab/Q/checks.json',
                                 SQL_HISTORY / 'summary.json', windows.RECORD / 'summary.json',
                                 windows.RECORD / 'stage3_5m/batches.csv', windows.RECORD / '04_latest_index_5m_plans.txt',
                                 windows.RECORD / '05_index_rw_raw.txt', windows.RECORD / '06_transactions_results.json',
                                 windows.RECORD / '07_filtered_topk_raw.txt', labcore.HISTORICAL / 'rating_weights/metrics.csv'):
                        self.assertIn(file, targets)
                    if name == self.guide:
                        images = [doc.read('word/' + rels[img.get(R + 'embed')].get('Target'))
                                  for img in body.iter(DRAW + 'blip')]
                        self.assertEqual(len(images), 4)
                        self.assertEqual(len(set(images)), 4)
                        for i, chart in enumerate(('timing_independent.png', 'test_ua_fixed10.png')):
                            self.assertEqual(hashlib.sha256(images[i]).digest(),
                                             hashlib.sha256((labcore.CURRENT / 'charts' / chart).read_bytes()).digest())
                        self.assertTrue(images[2].startswith(b'\x89PNG\r\n\x1a\n'))
                        self.assertIn(ROOT / 'sql/04_ER.svg', targets)
                        self.assertEqual(hashlib.sha256(images[3]).digest(),
                                         hashlib.sha256((PROJECT / 'docs/lab.png').read_bytes()).digest())


class ArchiveTests(unittest.TestCase):
    def test_historical_results_match_delivery_manifest(self):
        folder = labcore.HISTORICAL
        outputs = json.loads((folder/'verification.json').read_bytes())['outputs']
        self.assertTrue({'stage2/metrics.csv','stage2/bench.csv','stage3/database.json',
                         'baseline/data/c_top.csv','rating_weights/metrics.csv'} <= outputs.keys())
        for name, digest in outputs.items():
            self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),digest,name)

    def test_database_inputs_match_historical_measurements(self):
        batch = labcore.HISTORICAL
        manifest = json.loads((batch/'stage2/run.json').read_bytes())
        audit = json.loads((batch/'stage3/run.json').read_bytes())
        self.assertEqual(audit['tasks']['database']['status'], 'PASS')
        expected = dict(manifest['output_sha256'])
        expected['run.json'] = hashlib.sha256((batch/'stage2/run.json').read_bytes()).hexdigest()
        self.assertEqual(audit['inputs'], expected)
        for name, digest in expected.items():
            self.assertEqual(hashlib.sha256((batch/'stage2'/name).read_bytes()).hexdigest(), digest, name)
