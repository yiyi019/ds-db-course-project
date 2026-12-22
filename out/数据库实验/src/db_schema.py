"""只读检查第 3 版数据库的键和取值约束，兼容 SQLite 与 SQL Server。"""
from collections import defaultdict
import re
import sqlite3


PRIMARY = {
    'SchemaInfo': 'schema_version', 'Users': 'user_id', 'Movies': 'movie_id',
    'Ratings': 'user_id,movie_id', 'SplitSets': 'split_id',
    'RatingSplits': 'split_id,user_id,movie_id', 'Runs': 'run_id',
    'ModelResults': 'run_id,method', 'Recommendations': 'run_id,method,user_id,rank_no',
}
UNIQUE = ('Recommendations','run_id,method,user_id,movie_id')
FOREIGN = {
    ('Ratings','user_id','Users'), ('Ratings','movie_id','Movies'),
    ('RatingSplits','split_id','SplitSets'), ('RatingSplits','user_id,movie_id','Ratings'),
    ('Runs','split_id','SplitSets'), ('ModelResults','run_id','Runs'),
    ('Recommendations','user_id','Users'), ('Recommendations','movie_id','Movies'),
    ('Recommendations','run_id,method','ModelResults'),
}
CHECKS = {
    'SchemaInfo': ('schema_version=3',),
    'Users': ('age BETWEEN 1 AND 120', "gender IN ('M','F')"),
    'Ratings': ('rating BETWEEN 1 AND 5','rated_at>0'),
    'RatingSplits': ("part IN ('A','V','T')",),
    'Runs': ('k BETWEEN 1 AND 10','positive_at BETWEEN 1 AND 5'),
    'ModelResults': ('model_version>0','valid_users>0','hits>=0',
                     'precision_at_k BETWEEN 0 AND 1','recall_at_k BETWEEN 0 AND 1',
                     'ndcg_at_k BETWEEN 0 AND 1','coverage BETWEEN 0 AND 1'),
    'Recommendations': ('rank_no BETWEEN 1 AND 10','is_fallback IN (0,1)'),
}


def _expression(text):
    # SQL Server 会把本项目的 BETWEEN 和 IN 保存为比较式，并给常量加括号。
    text = re.sub(r'[\[\]]','',text.strip())
    bounds = re.fullmatch(r'(\w+)\s+BETWEEN\s+(\d+)\s+AND\s+(\d+)',text,re.I)
    options = re.fullmatch(r'(\w+)\s+IN\s*\(([^()]+)\)',text,re.I)
    if bounds:
        name,low,high = bounds.groups()
        text = f'{name}>={low} AND {name}<={high}'
    elif options:
        text = ' OR '.join(f'{options[1]}={v}' for v in options[2].split(','))
    text = re.sub(r'[()]','',text)
    terms = re.split(r'\s+OR\s+',text,flags=re.I)
    return tuple(sorted(re.sub(r'\s+','',t) for t in terms))


def _sqlite(c):
    if not c.execute('PRAGMA foreign_keys').fetchone()[0] or c.execute(
            'PRAGMA ignore_check_constraints').fetchone()[0]:
        raise RuntimeError('SQLite 未启用外键或 CHECK 约束')
    for table in PRIMARY:
        columns = c.execute(f'PRAGMA dbo.table_info({table})').fetchall()
        yield table,'PK',','.join(r[1] for r in sorted(columns,key=lambda r:r[5]) if r[5])
        for r in columns:
            if r[3]:
                yield table,'NOT NULL',r[1]
        for _,name,unique,origin,partial in c.execute(f'PRAGMA dbo.index_list({table})').fetchall():
            if unique and not partial and origin!='pk':
                rows = c.execute('SELECT name FROM pragma_index_info(?,?) ORDER BY seqno',(name,'dbo'))
                yield table,'UNIQUE',','.join(r[0] or '' for r in rows)
        for i,seq,parent,child,ref,*_ in c.execute(f'PRAGMA dbo.foreign_key_list({table})'):
            yield table,'FK',(i,seq,child,parent,ref)
        # SQLite 没有 CHECK 目录视图。仅识别本项目 DDL 使用的简单表达式和 IN 列表。
        ddl = c.execute("SELECT sql FROM dbo.sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()[0]
        ddl = re.sub(r'/\*.*?\*/|--[^\n]*','',ddl,flags=re.S)
        for expr in re.findall(r'\bCHECK\s*\(((?:[^()]|\([^()]*\))*)\)',ddl,re.I):
            yield table,'CHECK',_expression(expr)


def _sql_server(c):
    for table,column in c.execute("""SELECT t.name,x.name FROM sys.tables t
            JOIN sys.columns x ON x.object_id=t.object_id
            WHERE t.schema_id=SCHEMA_ID('dbo') AND x.is_nullable=0"""):
        yield table,'NOT NULL',column
    keys = defaultdict(list)
    for table,index,pk,column in c.execute("""SELECT t.name,i.index_id,i.is_primary_key,col.name
            FROM sys.tables t JOIN sys.indexes i ON i.object_id=t.object_id
            JOIN sys.index_columns x ON x.object_id=i.object_id AND x.index_id=i.index_id
            JOIN sys.columns col ON col.object_id=x.object_id AND col.column_id=x.column_id
            WHERE t.schema_id=SCHEMA_ID('dbo') AND i.is_unique=1 AND x.key_ordinal>0
            AND i.is_disabled=0 AND i.has_filter=0 AND i.is_hypothetical=0
            ORDER BY t.name,i.index_id,x.key_ordinal"""):
        keys[table,index,pk].append(column)
    for (table,_,pk),columns in keys.items():
        yield table,'PK' if pk else 'UNIQUE',','.join(columns)
    for table,i,seq,child,parent,ref in c.execute("""SELECT t.name,f.object_id,x.constraint_column_id,
            COL_NAME(t.object_id,x.parent_column_id),p.name,COL_NAME(p.object_id,x.referenced_column_id)
            FROM sys.foreign_keys f JOIN sys.foreign_key_columns x ON x.constraint_object_id=f.object_id
            JOIN sys.tables t ON t.object_id=f.parent_object_id
            JOIN sys.tables p ON p.object_id=f.referenced_object_id
            WHERE t.schema_id=SCHEMA_ID('dbo') AND p.schema_id=t.schema_id
            AND f.is_disabled=0 AND f.is_not_trusted=0"""):
        yield table,'FK',(i,seq,child,parent,ref)
    for table,expr in c.execute("""SELECT t.name,x.definition FROM sys.check_constraints x
            JOIN sys.tables t ON t.object_id=x.parent_object_id
            WHERE t.schema_id=SCHEMA_ID('dbo') AND x.is_disabled=0 AND x.is_not_trusted=0"""):
        yield table,'CHECK',_expression(expr)


def verify(con, columns):
    read = _sqlite if isinstance(con,sqlite3.Connection) else _sql_server
    actual,foreign = set(),defaultdict(list)
    for table,kind,value in read(con.cursor()):
        if kind=='FK':
            i,seq,child,parent,ref = value
            foreign[table,i,parent].append((seq,child,ref))
        else:
            actual.add((table,kind,value))
    for (table,_,parent),members in foreign.items():
        _,children,refs = zip(*sorted(members))
        actual.add((table,'FK',(','.join(children),parent,','.join(refs))))

    def expect(table,kind,value):
        if (table,kind,value) not in actual:
            raise RuntimeError(f'数据库结构不兼容，缺失或失效的约束 {table} {kind} {value}')

    for table,pk in PRIMARY.items():
        expect(table,'PK',pk)
        for column in columns[table].split(','):
            if (table,column)!=('Movies','release_date'):
                expect(table,'NOT NULL',column)
    expect(UNIQUE[0],'UNIQUE',UNIQUE[1])
    for table,child,parent in sorted(FOREIGN):
        expect(table,'FK',(child,parent,PRIMARY[parent]))
    for table,rules in CHECKS.items():
        for rule in rules:
            expect(table,'CHECK',_expression(rule))
