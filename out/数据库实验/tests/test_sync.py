"""离线网页、正式批次及建表脚本的一致性检查。"""
from contextlib import closing
import csv
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
import charts
import db
from prepare import result_source


class SyncTests(unittest.TestCase):
    def test_published_results_use_dedup_and_consistent_controls(self):
        folder = result_source().parent
        data = json.loads(charts.official_script().split(' = ',1)[1].rstrip(';\n'))
        self.assertEqual(data['postprocess'],'exact-metadata-v1')
        self.assertEqual(len(data['weights']),2)
        for r in charts.read(folder/'rating_weights/metrics.csv'):
            if r['split']=='T':
                item, = [x for x in data['weights'][r['dataset']] if x['strategy']==r['strategy']]
                for k in ('hits','precision','recall','ndcg','covered','fallback_slots'):
                    self.assertEqual(item[k],float(r[k]))
        base = result_source(baseline=True)
        charts.verify_batch(base,required=True)
        self.assertEqual((base/'data/c_top.csv').read_bytes(),(folder/'stage2/data/c_top.csv').read_bytes())
        for r in charts.read(base/'metrics.csv'):
            if r['split']=='T':
                item, = [x for x in data['models']['ua_fixed10'] if x['method']==r['method']]
                for k in ('L','users','hits','precision','recall'):
                    self.assertEqual(item[k],float(r[k]))

    def test_official_page_matches_archived_metrics_and_timings(self):
        source = result_source()
        script = (ROOT/'web/official.js').read_text(encoding='utf8')
        self.assertEqual(script, charts.official_script())
        data = json.loads(script.split(' = ',1)[1].rstrip(';\n'))
        self.assertEqual(data['batch'], source.parent.name)
        models = {(key,r['method']):r for key,group in data['models'].items() for r in group}
        self.assertEqual(len(models),16)
        for r in charts.read(source/'metrics.csv'):
            item = models.pop((r['dataset']+'_'+r['profile'],r['method']))
            for k in ('L','users','hits','covered','precision','recall','ndcg','coverage'):
                self.assertEqual(item[k],float(r[k]))
            self.assertEqual(item['total'],int(r['total_users']))
        self.assertFalse(models)
        timings = {(mode,n,store,op):(t,space) for mode,group in data['timing'].items()
                   for n,store,*times,space in group
                   for op,t in zip(('build','lookup','filter','update','top'),times)}
        self.assertEqual(len(timings),120)
        for r in charts.read(source/'bench_summary.csv'):
            t,space = timings.pop((r['workload'],int(r['n']),r['store'],r['operation']))
            self.assertEqual((t,space),(float(r['median_ms']),int(r['bytes'])))
            self.assertEqual(int(r['trials']),10)
        self.assertFalse(timings)

    def test_inconsistent_summary_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            for name in ('metrics.csv','selection.json','validation.csv'):
                shutil.copyfile(result_source()/name,source/name)
            path = source/'selection.json'
            original = path.read_bytes()
            plan = json.loads(original)
            plan['profiles']['fixed10']['ItemCF'] = 20
            path.write_text(json.dumps(plan),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'选参文件'):
                charts.study_snapshot(source,{})
            path.write_bytes(original)
            path = source/'metrics.csv'
            rows = charts.read(path)
            rows[0]['hits'] = str(int(rows[0]['hits'])+1)
            with path.open('w',newline='',encoding='utf8') as stream:
                writer = csv.DictWriter(stream,fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError,'命中数'):
                charts.study_snapshot(source,{})

    def test_er_matches_schema(self):
        svg = ET.parse(ROOT/'sql/04_ER.svg')
        tables = svg.findall('.//*[@data-table]')
        self.assertCountEqual([g.get('data-table') for g in tables],db.COLUMNS)
        edges = []
        with closing(db.offline()) as con:
            db.schema(con,create=True)
            for group in tables:
                name = group.get('data-table')
                columns = list(con.execute(f'PRAGMA dbo.table_info({name})'))
                refs = list(con.execute(f'PRAGMA dbo.foreign_key_list({name})'))
                edges.extend((r[2],name) for r in refs if r[1]==0)
                foreign = {r[3] for r in refs}
                self.assertEqual(group.find('./*[@class="name"]').text,name)
                fields = [e.text for e in group.findall('./*[@class="field"]')]
                keys = [(e.text or '').split() for e in group.findall('./*[@class="key"]')]
                self.assertEqual(fields,[r[1] for r in columns])
                self.assertEqual(keys,[(['PK'] if r[5] else []) + (['FK'] if r[1] in foreign else [])
                                       for r in columns],name)
        links = svg.findall('.//*[@data-parent]')
        self.assertCountEqual([(g.get('data-parent'),g.get('data-child')) for g in links],edges)
        for g in links:
            self.assertEqual([e.text for e in g.findall('./*[@class="mark"]')],['1','N'])
