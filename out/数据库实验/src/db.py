"""SQL Server 实验库和离线 SQLite 回归测试共用写回与校验逻辑。"""
import csv
import datetime
import json
import math
import os
import re
import sqlite3
import time
from collections import defaultdict
from statistics import mean

import db_schema
from prepare import ROOT, SHA, MOVIE_ALIASES, save
from model import evaluate, POPULAR, ITEM, EASE, parameters

SERVER = os.environ.get('T1_SERVER', r'.\SQLEXPRESS')
NAME = os.environ.get('T1_DB', 'T1_MovieLab')
if not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]{0,80}', NAME):
    raise ValueError(NAME)


def connect(db=NAME, auto=False):
    try:
        import pyodbc
    except ImportError as exc:
        raise RuntimeError('SQL Server 模式需要 pyodbc 和 ODBC 驱动') from exc
    driver = next((x for x in ['ODBC Driver 18 for SQL Server','ODBC Driver 17 for SQL Server']
                   if x in pyodbc.drivers()), None)
    if not driver:
        raise RuntimeError('没有找到 SQL Server ODBC Driver 17 或 18')
    return pyodbc.connect(f'DRIVER={{{driver}}};SERVER={SERVER};DATABASE={db};'
                          'Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes',
                          autocommit=auto, timeout=10)


def sql(name):
    return (ROOT/'sql'/name).read_text(encoding='utf8')


def offline():
    con = sqlite3.connect(':memory:')
    con.execute('PRAGMA foreign_keys=ON')
    con.execute("ATTACH DATABASE ':memory:' AS dbo")
    return con


COLUMNS = {
    'SchemaInfo':'schema_version',
    'Users':'user_id,age,gender,occupation',
    'Movies':'movie_id,title,release_date',
    'Ratings':'user_id,movie_id,rating,rated_at',
    'SplitSets':'split_id',
    'RatingSplits':'split_id,user_id,movie_id,part',
    'Runs':'run_id,created_at,dataset_sha256,split_id,profile,seed,k,positive_at',
    'ModelResults':'run_id,method,model_version,params,valid_users,hits,precision_at_k,recall_at_k,ndcg_at_k,coverage',
    'Recommendations':'run_id,method,user_id,rank_no,movie_id,score,is_fallback',
}


def batch(c, table, rows):
    cols = COLUMNS[table]
    q = f"INSERT INTO dbo.{table} ({cols}) VALUES ({','.join('?' for _ in cols.split(','))})"
    fast = hasattr(c,'fast_executemany')
    if fast:
        c.fast_executemany = True
    try:
        for start in range(0,len(rows),3000):
            c.executemany(q, rows[start:start+3000])
    finally:
        if fast:
            c.fast_executemany = False


def schema(con, *, create=False):
    local = isinstance(con,sqlite3.Connection)
    c = con.cursor()
    if local:
        names = {r[0] for r in c.execute("SELECT name FROM dbo.sqlite_master WHERE type='table'")}
    else:
        names = {r[0] for r in c.execute("""SELECT CASE WHEN schema_id=SCHEMA_ID('dbo')
                    THEN name ELSE '' END FROM sys.tables WHERE is_ms_shipped=0""")}
    if not names and create:
        ddl = sql('01_schema.sql')
        if local:
            ddl = ddl.replace('REFERENCES dbo.', 'REFERENCES ').replace(
                'IX_movie ON dbo.Ratings(movie_id) INCLUDE(rating)', 'dbo.IX_movie ON Ratings(movie_id,rating)')
            # executescript 会先提交隐式事务，只在空的临时库使用。
            c.executescript('BEGIN;\n'+ddl)
        else:
            c.execute('SET NOCOUNT ON;\n'+ddl)
            while c.nextset():
                pass
        schema(con)
        return True
    problem = '数据库结构不兼容，请指定新的 T1_DB，原库未清空'
    for table, columns in COLUMNS.items():
        if table not in names:
            raise RuntimeError(f'{problem}，缺少表 {table}')
        c.execute(f'SELECT * FROM dbo.{table} WHERE 1=0')
        if not set(columns.split(',')) <= {v[0] for v in c.description}:
            raise RuntimeError(f'{problem}，请检查 {table} 列名')
    if [r[0] for r in c.execute('SELECT schema_version FROM dbo.SchemaInfo')] != [3]:
        raise RuntimeError(f'{problem}，需要版本 3')
    if local:
        index = [r[2] for r in c.execute("PRAGMA dbo.index_info('IX_movie')")]
    else:
        index = [r[0] for r in c.execute("""SELECT COL_NAME(i.object_id,x.column_id)
            FROM sys.indexes i JOIN sys.index_columns x
            ON i.index_id=x.index_id AND i.object_id=x.object_id
            WHERE i.object_id=OBJECT_ID('dbo.Ratings') AND i.name='IX_movie'
            AND i.is_disabled=0 AND i.has_filter=0 ORDER BY x.index_column_id""")]
    if index != ['movie_id','rating']:
        raise RuntimeError(f'{problem}，检查 IX_movie')
    db_schema.verify(con,COLUMNS)
    return False


def source(folder):
    def read(file):
        with (folder/file).open(encoding='utf8') as f:
            reader = csv.reader(f)
            next(reader)
            yield from reader
    users = sorted((int(u),int(a),g,j) for u,a,g,j in read('users.csv'))
    movies = sorted((int(m),t,datetime.date.fromisoformat(d) if d else None)
                    for m,t,d in read('movies.csv'))
    ratings = sorted(tuple(map(int,r)) for r in read('ratings.csv'))
    parts = sorted((int(u),int(m),p) for u,m,p in read('split.csv'))
    if (len(users),len(movies),len(ratings)) != (943,1682,100000):
        raise ValueError('用户、电影或评分数量不符合 MovieLens 100K')
    return users,movies,ratings,parts


def ensure_split(con, split, parts, *, create=False):
    c = con.cursor()
    if create and not c.execute('SELECT split_id FROM dbo.SplitSets WHERE split_id=?',(split,)).fetchone():
        batch(c,'SplitSets',[(split,)])
        batch(c,'RatingSplits',[(split,*r) for r in parts])
    actual = [tuple(x) for x in c.execute("""SELECT user_id,movie_id,part FROM dbo.RatingSplits
               WHERE split_id=? ORDER BY user_id,movie_id""",(split,))]
    if actual != sorted(parts) or len(actual) != c.execute('SELECT COUNT(*) FROM dbo.Ratings').fetchone()[0]:
        raise ValueError(f'{split} 划分与原始记录不一致，拒绝覆盖')


def check_source(con, expected):
    users,movies,ratings,parts = expected
    c = con.cursor()
    for table,want in [('Users',users),('Movies',movies),('Ratings',ratings)]:
        order = 'user_id,movie_id' if table=='Ratings' else COLUMNS[table].split(',')[0]
        actual = [tuple(x) for x in c.execute(f'SELECT {COLUMNS[table]} FROM dbo.{table} ORDER BY {order}')]
        if table=='Movies':
            actual = [(m,t,str(d) if d else None) for m,t,d in actual]
            want = [(m,t,str(d) if d else None) for m,t,d in want]
        if actual != want:
            raise ValueError(f'{table} 与清洗数据不一致，请使用新的 T1_DB 名称')
    ensure_split(con,'ua',parts)
    return [(*r,p) for r,(_,_,p) in zip(ratings,parts,strict=True)]


def initialize(con, folder, *, ub=None):
    try:
        expected = source(folder)
        if schema(con,create=True):
            for name,rows in zip(('Users','Movies','Ratings'),expected[:3]):
                if name=='Movies' and isinstance(con,sqlite3.Connection):
                    rows = [(m,t,d.isoformat() if d else None) for m,t,d in rows]
                batch(con.cursor(),name,rows)
            ensure_split(con,'ua',expected[3],create=True)
        rows = check_source(con,expected)
        if ub is not None:
            ensure_split(con,'ub',ub,create=True)
        con.commit()
        return rows
    except Exception:
        con.rollback()
        raise


def constraints(con):
    if isinstance(con,sqlite3.Connection):
        integrity_error = sqlite3.IntegrityError
    else:
        import pyodbc
        integrity_error = pyodbc.IntegrityError
    c = con.cursor()
    audit = {}
    u,m,r = c.execute('SELECT user_id,movie_id,rating FROM dbo.Ratings ORDER BY user_id,movie_id').fetchone()
    for name,stmt in [
        ('duplicate',f'INSERT INTO dbo.Ratings VALUES({u},{m},1,1)'),
        ('range',f'UPDATE dbo.Ratings SET rating=6 WHERE user_id={u} AND movie_id={m}'),
        ('foreign_key',f'INSERT INTO dbo.Ratings VALUES(99999,{m},1,1)'),
        ('age',f'UPDATE dbo.Users SET age=0 WHERE user_id={u}'),
        ('gender',f"UPDATE dbo.Users SET gender='X' WHERE user_id={u}"),
        ('timestamp',f'UPDATE dbo.Ratings SET rated_at=0 WHERE user_id={u} AND movie_id={m}')]:
        try:
            c.execute(stmt)
        except integrity_error as e:
            audit[name] = str(e.args[0])
        else:
            raise ValueError(f'约束失效 {name}')
        finally:
            con.rollback()
    def rating():
        return c.execute('SELECT rating FROM dbo.Ratings WHERE user_id=? AND movie_id=?',(u,m)).fetchone()[0]
    try:
        c.execute('UPDATE dbo.Ratings SET rating=? WHERE user_id=? AND movie_id=?',(r%5+1,u,m))
        if rating()!=r%5+1:
            raise ValueError('合法评分更新后回读不一致')
    finally:
        con.rollback()
    if rating()!=r:
        raise ValueError('评分回滚后与原值不一致')
    audit['update_and_rollback'] = True
    return audit


def open_database():
    master = connect('master',True)
    try:
        if master.execute('SELECT DB_ID(?)',NAME).fetchone()[0] is None:
            master.execute('CREATE DATABASE ['+NAME+']')
    finally:
        master.close()
    return connect()


def setup(data, out):
    con = open_database()
    try:
        initialize(con,data)
        verify(con,data,out)
    finally:
        con.close()


def verify(con,data,out):
    schema(con)
    expected = source(data)
    rows = check_source(con,expected)
    audit = dict(ratings=len(rows),users=len(expected[0]),movies=len(expected[1]),**constraints(con))
    print(audit)
    (out/'db_checks.json').write_text(json.dumps(audit,indent=2))
    return rows


def close_score(actual, wanted):
    return math.isfinite(actual) and math.isclose(actual,wanted,rel_tol=1e-9,abs_tol=1e-12)


def summarize(con, lists, split, k):
    """从当前划分的留出高分复算。训练集过滤另在数据库内检查。"""
    c = con.cursor()
    truth = defaultdict(set)
    for u,m in c.execute("""SELECT s.user_id,s.movie_id FROM dbo.RatingSplits s
             JOIN dbo.Ratings t ON t.user_id=s.user_id AND t.movie_id=s.movie_id
             WHERE s.split_id=? AND s.part='T' AND t.rating>=4""",(split,)):
        truth[u].add(m)
    catalog = c.execute('SELECT COUNT(*) FROM dbo.Movies').fetchone()[0]
    metrics = {}
    for method,groups in lists.items():
        stats,details = evaluate(groups,truth,k)
        covered = len({m for items in groups for m,_ in items})
        metrics[method] = (*stats,mean(d[5] for d in details),covered/catalog)
    return metrics


def details(lists, users, k):
    expected = {}
    for method,groups in lists.items():
        if set(range(1,len(groups)+1))!=users:
            raise ValueError(f'{method} 的用户集合与数据库不一致')
        for u,items in enumerate(groups,1):
            if len(items)!=k or len({m for m,_ in items})!=k:
                raise ValueError(f'{method} 用户 {u} 需要 {k} 部不同的电影')
            for rank,(m,score) in enumerate(items,1):
                if not math.isfinite(score) or score<0:
                    raise ValueError(f'{method} 用户 {u} 得分异常')
                expected[method,u,rank] = (int(m),float(score),int(method!=POPULAR and score==0))
    return expected


def readback(con, run, header, models, expected):
    """提交前和连续写入后均按原批次核对。"""
    c = con.cursor()
    actual = c.execute("""SELECT dataset_sha256,split_id,profile,seed,k,positive_at
                          FROM dbo.Runs WHERE run_id=?""",(run,)).fetchone()
    if not actual or tuple(actual)!=header:
        raise ValueError(f'批次信息回读不一致 {run}')
    found = {row[0]:tuple(row[1:]) for row in c.execute("""SELECT method,model_version,params,
             valid_users,hits,precision_at_k,recall_at_k,ndcg_at_k,coverage
             FROM dbo.ModelResults WHERE run_id=?""",(run,))}
    if found.keys()!=models.keys():
        raise ValueError('模型集合回读不一致')
    for method,want in models.items():
        got = found[method]
        if got[:4]!=want[:4] or any(not close_score(x,y) for x,y in zip(got[4:],want[4:])):
            raise ValueError(f'{method} 参数或指标回读不一致')
    seen = c.execute("""SELECT r.method,r.user_id,r.movie_id FROM dbo.Recommendations r
        JOIN dbo.Runs b ON b.run_id=r.run_id
        JOIN dbo.RatingSplits t ON t.split_id=b.split_id AND t.user_id=r.user_id AND t.movie_id=r.movie_id
        WHERE r.run_id=? AND t.part IN ('A','V')""",(run,)).fetchone()
    if seen:
        raise ValueError(f'{seen[0]} 用户 {seen[1]} 的推荐包含训练电影 {seen[2]}')
    # 旧版按编号复核。新版另外核对同一实体的其他编号，避免只用原始主键漏检。
    dedup = {method for method,meta in models.items() if meta[0]==2}
    rated,chosen = set(),set()
    if dedup:
        ids = sorted(set(MOVIE_ALIASES) | set(MOVIE_ALIASES.values()))
        query = ("SELECT user_id,movie_id FROM dbo.RatingSplits WHERE split_id=? "
                 "AND part IN ('A','V') AND movie_id IN ("+','.join('?' for _ in ids)+")")
        rated = {(u,MOVIE_ALIASES.get(m,m)) for u,m in c.execute(query,(header[1],*ids))}
    remaining = expected.copy()
    for method,u,rank,m,score,pad in c.execute("""SELECT method,user_id,rank_no,movie_id,score,is_fallback
                    FROM dbo.Recommendations WHERE run_id=?""",(run,)):
        key = (method,u,rank)
        want = remaining.pop(key,None)
        if want is None or m!=want[0] or pad!=want[2] or not close_score(score,want[1]):
            raise ValueError(f'推荐回读不一致 {key}')
        if method in dedup:
            entity = MOVIE_ALIASES.get(m,m)
            if (u,entity) in rated or (method,u,entity) in chosen:
                raise ValueError(f'{method} 用户 {u} 的榜单含已评或重复影片 {m}')
            chosen.add((method,u,entity))
    if remaining:
        raise ValueError(f'推荐缺行 {next(iter(remaining))}')
    return len(expected)


def check_votes(cursor, groups, split):
    """逐张榜核对高分票数，不能把测试集评分计入热门度。"""
    votes = dict(cursor.execute("""SELECT r.movie_id,COUNT(*) FROM dbo.Ratings r
        JOIN dbo.RatingSplits s ON s.user_id=r.user_id AND s.movie_id=r.movie_id
        WHERE s.split_id=? AND s.part IN ('A','V') AND r.rating>=4
        GROUP BY r.movie_id""",(split,)).fetchall())
    for u,items in enumerate(groups,1):
        for movie,score in items:
            if score!=votes.get(movie,0):
                raise ValueError(f'{split} Popular 用户 {u} 电影 {movie} 票数与训练集不一致')


def write_recommendations(con, lists, run, *, params, split='ua', profile='baseline',
                          methods=(POPULAR,ITEM), k=10, versions=None, metrics=None):
    if getattr(con,'autocommit',False) is True or (
            isinstance(con,sqlite3.Connection) and con.isolation_level is None):
        raise ValueError('推荐写回必须关闭自动提交')
    c = con.cursor()
    try:
        users = {r[0] for r in c.execute('SELECT user_id FROM dbo.Users')}
        if not 1<=k<=10 or not users or not lists or set(lists)!=set(methods) or set(params)!=set(methods):
            raise ValueError('批次模型集合不匹配或用户为空')
        counts = c.execute("""SELECT (SELECT COUNT(*) FROM dbo.Ratings),
                  (SELECT COUNT(*) FROM dbo.RatingSplits WHERE split_id=?)""",(split,)).fetchone()
        if not counts[0] or counts[0]!=counts[1]:
            raise ValueError(f'{split} 划分缺失或不完整')
        expected = details(lists,users,k)
        if POPULAR in lists:
            check_votes(c,lists[POPULAR],split)
        actual = summarize(con,lists,split,k)
        header = (SHA,split,profile,42,k,4)
        created = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        if isinstance(con,sqlite3.Connection):
            created = created.isoformat()
        batch(c,'Runs',[(run,created,*header)])
        models = {}
        for method,stats in actual.items():
            if metrics is not None:
                ref = metrics[method]
                if ref[:2]!=stats[:2] or any(not close_score(x,y) for x,y in zip(stats[2:],ref[2:],strict=True)):
                    raise ValueError(f'{split} {profile} {method} 与原指标不一致')
            version = versions[method] if versions is not None else 1
            L = params[method]
            if type(L) is not int or L<0 or (L==0)!=(method==POPULAR):
                raise ValueError('EASE 的正则参数非法' if method==EASE else f'{method} 的邻居参数非法')
            models[method] = (version,json.dumps(parameters(method,L)),*stats)
        batch(c,'ModelResults',[(run,m,*v) for m,v in models.items()])
        batch(c,'Recommendations',[(run,*key,*value) for key,value in expected.items()])
        count = readback(con,run,header,models,expected)
        con.commit()
        return count
    except Exception:
        con.rollback()
        raise
    finally:
        c.close()


def queries():
    return re.split(r'(?im)^[ \t]*GO[ \t]*$',sql('02_queries.sql').strip())


def persist(con, lists, best, data):
    run = time.time_ns()//1000
    count = write_recommendations(con,lists,run,params={POPULAR:0,ITEM:best},
                                  versions={POPULAR:2,ITEM:2})
    c = con.cursor()
    for i,statement in enumerate(queries(),1):
        c.execute(statement)
        output = [tuple(r) for r in c.fetchall()]
        if c.description[0][0]=='rank_no' and len(output)!=10:
            raise ValueError('最新 ItemCF 榜单不完整')
        save(data/('query%d.csv'%i),','.join(v[0] for v in c.description),output)
        print('query',i,'rows',len(output))
    print('saved',run,count)


if __name__=='__main__':
    from prepare import new_output, staged_output, prepare
    target = new_output('database')
    with staged_output(target) as work:
        prepare(work,offline=True)
        setup(work/'data',work/'results')
    print('PASS',target)
