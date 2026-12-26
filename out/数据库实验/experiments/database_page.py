"""生成数据库页离线快照。运行 python -B experiments/database_page.py [--check]。"""
import argparse
import csv
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
BATCH = 'final_20261223'
SOURCE = ROOT / 'runs' / BATCH / 'stage3'
OUTPUT = ROOT / 'web/database.js'


def snapshot():
    def sql(name):
        return (ROOT / 'sql' / name).read_text(encoding='utf-8-sig').strip()

    db = json.loads((SOURCE / 'database.json').read_text(encoding='utf-8'))
    with (SOURCE / 'batches.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    # 保留 run_id 字符串，避免在 JS 中把批次号当作浮点数。
    groups = {}
    for row in rows:
        groups.setdefault(row['run_id'], []).append(row['method'])
    ddl = re.split(r'\n+(?=CREATE TABLE dbo\.)', sql('01_schema.sql'))
    queries = re.split(r'\nGO\n', sql('02_queries.sql'))
    if (db['engine'] != 'SQLite' or db['schema_version'] != 3 or
            len(groups) != db['batches'] or len(rows) != db['model_results'] or
            any(len(set(methods)) != 4 for methods in groups.values()) or
            sum(int(r['recommendations']) for r in rows) != db['readback_rows'] or
            len(ddl) != 9 or len(queries) != 8):
        raise ValueError('数据库实验版本、行数或脚本结构有变，请重新核对网页。')
    data = dict(batch=BATCH, db=db, rows=rows, ddl=ddl, queries=queries,
                indexes=[sql('03_index.sql'), sql('04_latest_index.sql')])
    return 'window.databaseSnapshot = ' + json.dumps(data, ensure_ascii=False, indent=2) + ';\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    text = snapshot()
    if args.check:
        if OUTPUT.read_text(encoding='utf-8') != text:
            raise SystemExit('数据库页面数据与实验记录不同步')
        print('数据库页与正式批次、SQL 脚本一致')
    else:
        OUTPUT.write_text(text, encoding='utf-8', newline='\n')
