"""用标准库核对讲义、源码、留档和相对链接，不依赖 Word 或在线服务。"""
import base64
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def norm(text):
    return ''.join(text.split())


def word_text(element):
    return ''.join(''.join(n.text or '' for n in element.iter(W + 't')).split())


class _GuideHTMLParser(HTMLParser):
    """提取新版单页技术导读的正文段落、标题、表格、代码块、源码按钮与内嵌图片。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_main = False
        self.depth = 0
        self.main_depth = None
        self.buttons = []
        self.images = []
        self.tables = []
        self.texts = []
        self.code_blocks = []

        self._cur_tag = None
        self._buf = []
        self._in_table = False
        self._cur_table = None
        self._cur_row = None
        self._in_cell = False
        self._cell_buf = []
        self._in_code_card = False
        self._code_card_depth = None
        self._cur_code = None
        self._in_lc = False
        self._lc_depth = None
        self._lc_buf = []
        self._in_btn = False
        self._btn_meta = None
        self._btn_buf = []

    def handle_starttag(self, tag, attrs):
        self.depth += 1
        ad = dict(attrs)
        cls = set((ad.get('class') or '').split())

        if tag == 'main':
            self.in_main = True
            self.main_depth = self.depth
            return
        if not self.in_main:
            return

        if 'data-code' in ad:
            self._in_btn = True
            self._btn_meta = (ad['data-code'], cls)
            self._btn_buf = []

        if tag == 'div' and 'code-card' in cls:
            self._in_code_card = True
            self._code_card_depth = self.depth
            self._cur_code = {'data_code': None, 'lines': []}
        elif self._in_code_card and 'data-code' in ad:
            self._cur_code['data_code'] = ad['data-code']
        elif self._in_code_card and tag == 'span' and 'lc' in cls:
            self._in_lc = True
            self._lc_depth = self.depth
            self._lc_buf = []

        if tag == 'img':
            src = ad.get('src', '')
            if src.startswith('data:image/'):
                self.images.append(base64.b64decode(src.split(',', 1)[1], validate=True))
        elif tag == 'table':
            self._in_table = True
            self._cur_table = []
        elif self._in_table and tag == 'tr':
            self._cur_row = []
        elif self._in_table and tag in ('th', 'td'):
            self._in_cell = True
            self._cell_buf = []
        elif not self._in_table and tag in ('h1', 'h2', 'h3', 'p', 'figcaption'):
            self._cur_tag = tag
            self._buf = []

    def handle_endtag(self, tag):
        if self.in_main:
            if self._in_btn and tag == 'button':
                data_code, cls = self._btn_meta
                self.buttons.append((data_code, ''.join(self._btn_buf).strip(), cls))
                self._in_btn = False
            if self._in_lc and tag == 'span' and self.depth == self._lc_depth:
                self._cur_code['lines'].append(''.join(self._lc_buf))
                self._in_lc = False
                self._lc_depth = None
            if self._in_code_card and tag == 'div' and self.depth == self._code_card_depth:
                self.code_blocks.append(self._cur_code)
                self._in_code_card = False
                self._cur_code = None
            if self._in_cell and tag in ('th', 'td'):
                self._cur_row.append(norm(''.join(self._cell_buf)))
                self._in_cell = False
            elif self._in_table and tag == 'tr':
                self._cur_table.append(self._cur_row)
                self._cur_row = None
            elif self._in_table and tag == 'table':
                self.tables.append(self._cur_table)
                self._in_table = False
                self._cur_table = None
            elif self._cur_tag == tag:
                self.texts.append((tag, norm(''.join(self._buf))))
                self._cur_tag = None
                self._buf = []
            if tag == 'main' and self.depth == self.main_depth:
                self.in_main = False
        self.depth -= 1

    def handle_data(self, data):
        if not self.in_main:
            return
        if self._in_btn:
            self._btn_buf.append(data)
        if self._in_lc:
            self._lc_buf.append(data)
        if self._in_cell:
            self._cell_buf.append(data)
        elif self._cur_tag is not None:
            self._buf.append(data)


class GuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = OUT / '05_项目解析与源码导读.html'
        cls.word = OUT / '06_项目解析与源码导读.docx'
        if not cls.web.exists() and not cls.word.exists() and not (OUT / '07_初版与当前版变化说明.docx').exists():
            raise unittest.SkipTest('仅有源码目录，需保留上一级的 05、06、07 才能检查配套讲义')
        html_text = cls.web.read_text(encoding='utf8')
        raw = html_text.split('const GUIDE_DATA = ', 1)[1]
        cls.data = json.JSONDecoder().raw_decode(raw)[0]
        cls.parsed = _GuideHTMLParser()
        cls.parsed.feed(html_text)

    def test_every_source_and_jump(self):
        d = self.data
        self.assertEqual(d.get('format'), 'design-doc-v3')
        self.assertEqual(len(d['sections']), 7)
        expected = {'01_双击演示.html', 'web/official.js'}
        for folder, suffixes in [('src', {'.py', '.c', '.h'}), ('sql', {'.sql'})]:
            expected.update(
                p.relative_to(ROOT).as_posix()
                for p in (ROOT / folder).iterdir()
                if p.is_file() and p.suffix in suffixes
            )
        self.assertCountEqual(d['names'].values(), expected)
        self.assertEqual(set(d['src']), set(d['names']))
        for key, file in d['names'].items():
            self.assertEqual(d['src'][key], (ROOT / file).read_text(encoding='utf-8-sig').splitlines(), file)

        self.assertTrue(self.parsed.buttons)
        for data_code, label, cls in self.parsed.buttons:
            key, first, last = data_code.split()
            self.assertIn(key, d['src'], label)
            self.assertTrue(1 <= int(first) <= int(last) <= len(d['src'][key]), label)
            if 'src-btn' in cls:
                self.assertIn(f"{d['names'][key]} 第 {first}～{last} 行", label)

        self.assertTrue(self.parsed.code_blocks)
        for blk in self.parsed.code_blocks:
            key, first, last = blk['data_code'].split()
            want = d['src'][key][int(first) - 1 : int(last)]
            self.assertEqual(blk['lines'], want, blk['data_code'])

    def test_word_paragraphs_tables_and_images(self):
        with ZipFile(self.word) as doc:
            body = ET.fromstring(doc.read('word/document.xml')).find(W + 'body')
            images = [doc.read(n) for n in doc.namelist() if n.startswith('word/media/')]

        word_paras = []
        word_tables = []
        for item in body:
            if item.tag == W + 'p':
                t = word_text(item)
                if t:
                    word_paras.append(t)
            elif item.tag == W + 'tbl':
                word_tables.append([[word_text(c) for c in r.findall(W + 'tc')] for r in item.findall(W + 'tr')])

        self.assertEqual(word_tables, self.parsed.tables)
        self.assertCountEqual(images, self.parsed.images)
        word_blob = ''.join(word_paras)
        for tag, txt in self.parsed.texts:
            self.assertIn(txt, word_blob, (tag, txt[:40]))
        for blk in self.parsed.code_blocks:
            key, first, last = blk['data_code'].split()
            for ln, line in enumerate(self.data['src'][key][int(first) - 1 : int(last)], start=int(first)):
                if line.strip():
                    self.assertIn(norm(line), word_blob, (key, ln))

    def test_local_links(self):
        for path in (self.word, OUT / '07_初版与当前版变化说明.docx', ROOT / '02_使用说明.docx'):
            with ZipFile(path) as doc:
                for rel in ET.fromstring(doc.read('word/_rels/document.xml.rels')):
                    if rel.get('TargetMode') == 'External':
                        link = urlsplit(rel.get('Target'))
                        if link.scheme not in ('http', 'https'):
                            self.assertFalse(link.scheme, rel.get('Target'))
                            self.assertTrue((path.parent / unquote(link.path)).is_file(), link.path)
        review = OUT.parent / '代码评审与改进建议.md'
        if review.exists():
            for link in re.findall(r'\]\(([^\s)]+)', review.read_text(encoding='utf8')):
                if not link.startswith(('#', 'http:', 'https:')):
                    self.assertTrue((review.parent / unquote(link.split('#')[0])).exists(), link)


class ArchiveTests(unittest.TestCase):
    def test_pinned_outputs_match_archive(self):
        batch = ROOT / 'runs' / 'review6_20261219_174154'
        files = json.loads((batch / 'verification.json').read_bytes())['outputs']
        for name in ('stage2/metrics.csv', 'stage2/bench.csv', 'baseline/data/c_top.csv', 'stage3/database.json'):
            self.assertIn(name, files)
        for name, digest in files.items():
            self.assertEqual(hashlib.sha256((batch / name).read_bytes()).hexdigest(), digest, name)
