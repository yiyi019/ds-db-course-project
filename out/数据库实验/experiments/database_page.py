"""生成数据库页离线快照。运行 python -B experiments/database_page.py [--check]。"""
import argparse
import csv
import json
from pathlib import Path
import re
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from prepare import FIVE_BATCH
from lab_export import windows
import labcore as lab
from integrity import digest, verify_batch
from stage2 import methods_for, split_plan, row_param

BATCH = FIVE_BATCH.name
SOURCE = ROOT / 'runs' / BATCH / 'stage3'
OUTPUT = ROOT / 'web/database.js'


def snapshot():
    def sql(name):
        return (ROOT / 'sql' / name).read_text(encoding='utf-8-sig').strip()

    db = json.loads((SOURCE / 'database.json').read_text(encoding='utf-8'))
    with (SOURCE / 'batches.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    stage = SOURCE.parent/'stage2'
    meta = verify_batch(stage,required=True)
    audit = json.loads((SOURCE/'run.json').read_bytes())
    inputs = {**meta['output_sha256'],'run.json':digest(stage/'run.json')}
    if audit['inputs']!=inputs or audit['tasks']['database']['status']!='PASS':
        raise ValueError('数据库批次未通过验收或输入与模型不一致')
    plan = json.loads((stage/'selection.json').read_bytes())
    methods = methods_for(plan)
    with (stage/'metrics.csv').open(encoding='utf8') as f:
        metrics = {(r['dataset'],r['profile'],r['method']):r for r in csv.DictReader(f)}
    # 保留原始 run_id 字符串，同时检查每次写入的划分、方案和模型集合。
    groups,keys = {},{}
    for row in rows:
        run,ds,profile,method = (row[k] for k in ('run_id','split_id','profile','method'))
        expected = metrics.get((ds,profile,method))
        if (keys.setdefault(run,(ds,profile))!=(ds,profile) or expected is None
                or row_param(row)!=split_plan(plan,ds)['profiles'][profile][method]
                or row_param(row)!=row_param(expected) or row['actual_hits']!=expected['hits']
                or row['forbidden_seen']!='0' or int(row['recommendations'])!=9430
                or any(row[k]!=expected[k] for k in ('hits','fallback_slots','precision','recall','ndcg','coverage'))):
            raise ValueError('数据库回读与模型评估不符')
        groups.setdefault(run, []).append(method)
    ddl = re.split(r'\n+(?=CREATE TABLE dbo\.)', sql('01_schema.sql'))
    queries = re.split(r'\nGO\n', sql('02_queries.sql'))
    if (db['engine'] != 'SQLite' or db['schema_version'] != 3 or
            len(groups) != db['batches'] or len(rows) != db['model_results'] or
            db['rounds']!=2 or db['forbidden_seen']!=0 or
            Counter(keys.values())!={(d,p):2 for d in ('ua','ub') for p in ('fixed10','selected')} or
            any(sorted(group)!=sorted(methods) for group in groups.values()) or
            sum(int(r['recommendations']) for r in rows) != db['readback_rows'] or
            len(ddl) != 9 or len(queries) != 8):
        raise ValueError('数据库实验版本、行数或脚本结构有变，请重新核对网页。')
    current = windows.verify(lab.LAB_RELEASE/"lab/F1")
    archive = windows.RECORD / "stage3_5m"
    server = dict(batch=windows.RECORD.name, db=current["database"],
                  rows=lab.read(archive/"batches.csv"),
                  downloads=[(archive/name).read_bytes().decode("utf8") for name in ("database.json","batches.csv")])
    data = dict(batch=BATCH, windows=server, db=db, rows=rows, ddl=ddl, queries=queries,
                indexes=[sql('03_index.sql'), sql('04_latest_index.sql'), sql('05_index_rw.sql')],
                scenarios=[sql('06_transactions.sql'), sql('07_filtered_topk.sql')])
    return 'window.databaseSnapshot = ' + json.dumps(data, ensure_ascii=False, indent=2) + ';\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    text = snapshot()
    if args.check:
        if OUTPUT.read_text(encoding='utf-8') != text:
            raise SystemExit('数据库页面数据与实验记录不同步')
        print('数据库页与五模型 SQLite、SQL Server 留档及 SQL 脚本一致')
    else:
        OUTPUT.write_text(text, encoding='utf-8', newline='\n')
