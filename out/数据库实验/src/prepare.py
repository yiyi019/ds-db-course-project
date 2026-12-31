"""从 GroupLens 官方 ZIP 构建 CSV 与固定划分，不执行压缩包中的任何脚本。"""
import csv, hashlib, json, random, tempfile, uuid, zipfile
from contextlib import contextmanager
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'

# DEFAULT_BATCH 供四模型历史对照和两模型基线使用，当前模型入口固定读取 FIVE_BATCH。
DEFAULT_BATCH=ROOT/'runs'/'final_20261223'
FIVE_BATCH=ROOT/'runs'/'independent_20261229'
URL='https://files.grouplens.org/datasets/movielens/ml-100k.zip'
SHA='50d2a982c66986937beb9ffb3aa76efe955bf3d5c6b761f4e3a7cd717c6a3229'


# 由上述 SHA 锁定的 u.item 生成，供只有已校验 CSV 或 SQL 的会话使用。
# 代表编号仅用于判断是否为同一部电影，实际得分、展示和命中仍用候选原编号。
MOVIE_ALIASES = {
    268: 246, 303: 297, 348: 329, 500: 304, 670: 573, 680: 266,
    865: 305, 881: 876, 1003: 878, 1257: 1256, 1606: 309, 1607: 1395,
    1617: 1175, 1625: 1477, 1650: 1645, 1654: 1234, 1658: 711, 1680: 1429,
}
POSTPROCESS = 'exact-metadata-v1'


def movie_aliases(items):
    """按编号之外的所有原始字段精确匹配，最小编号作为组标识。"""
    primary,aliases = {},{}
    for row in sorted(items,key=lambda r:int(r[0])):
        mid = int(row[0])
        representative = primary.setdefault(tuple(row[1:]),mid)
        if representative!=mid:
            aliases[mid] = representative
    return aliases


def result_source(source=None, *, baseline=False):
    """接受成套批次的根目录或单次实验目录，显式指定的输入不回退到其他批次。"""
    folder = Path(source).resolve() if source is not None else DEFAULT_BATCH
    part = 'baseline' if baseline else 'stage2'
    if source is None or (folder/part).is_dir():
        return folder/part
    return folder


def model_source(source=None, *, baseline=False):
    """当前模型缺失时明确报错，只有显式输入或基线模式才读取历史数据。"""
    if source is None and not baseline:
        path = FIVE_BATCH/'stage2'
        if not (path/'run.json').is_file() or not (FIVE_BATCH/'verification.json').is_file():
            raise FileNotFoundError(f'五模型批次不完整，请补齐 {FIVE_BATCH} 或用 --input 指定历史批次')
        return path
    return result_source(source,baseline=baseline)


def new_output(label):
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    return ROOT/'runs'/f'{label}_{stamp}_{uuid.uuid4().hex[:8]}'


def unused_path(destination):
    target = Path(destination).absolute()
    if target.exists() or target.is_symlink():
        raise FileExistsError(f'{target} 已存在，请用 --output 指定新目录')
    return target


@contextmanager
def staged_output(destination):
    """同一文件系统内暂存，只有正常退出时才发布 results 目录。"""
    target = unused_path(destination)
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        work = Path(tmp)
        (work/'results').mkdir()
        yield work
        (work/'results').rename(unused_path(target))


def save(path, head, rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',encoding='utf8',newline='') as f:
        c=csv.writer(f)
        c.writerow(head.split(','))
        c.writerows(rows)

def validate_split(allrows,base,test,users,label='ua'):
    if len(allrows)!=100000 or sorted(base+test)!=sorted(allrows):
        raise ValueError(f'{label}.base 与 {label}.test 未完整且互斥地覆盖原始评分')
    counts=Counter(row[0] for row in test)
    if counts!={u:10 for u in users}:
        raise ValueError(f'{label}.test 必须为每位用户保留 10 条评分')

def validation_split(base, seed=42):
    """只从当前官方训练子集按用户抽取 20%，顺序与历史 ua 规则一致。"""
    rng = random.Random(seed)
    by_user = defaultdict(list)
    for row in sorted(base):
        by_user[row[0]].append(row)
    held = set()
    for rows in by_user.values():
        held.update(rng.sample(rows,round(len(rows)*.2)))
    return [r for r in base if r not in held], sorted(held)


def prepare(destination=ROOT,*,offline=False):
    data=destination/'data'
    out=destination/'results'
    archive=ROOT/'ml-100k.zip'
    # 在课程项目目录内运行时，优先使用已有原包。
    if not archive.exists() and (ROOT.parent.parent/'ml-100k.zip').is_file():
        archive=ROOT.parent.parent/'ml-100k.zip'
    if offline and not archive.is_file():
        raise FileNotFoundError('需要本地 MovieLens 官方 ml-100k.zip')
    raw=archive.read_bytes() if archive.exists() else urlopen(URL,timeout=60).read()
    if hashlib.sha256(raw).hexdigest()!=SHA:
        raise ValueError('请下载官方 ml-100k.zip 并保留原名，文件摘要不匹配')
    if not archive.exists(): archive.write_bytes(raw)
    with zipfile.ZipFile(archive) as z:
        def read(file,sep='|'):
            return [x.split(sep) for x in z.read('ml-100k/'+file).decode('latin1').splitlines() if x]
        users=[(int(u),int(a),s,j) for u,a,s,j,_ in read('u.user')]
        items=read('u.item')
        aliases=movie_aliases(items)
        if aliases!=MOVIE_ALIASES:
            raise ValueError('原始电影元数据与离线映射不一致')
        movies=[(int(r[0]),r[1],datetime.strptime(r[2],'%d-%b-%Y').date().isoformat() if r[2] else '') for r in items]
        def ratings(name): return [tuple(map(int,r)) for r in read(name,'\t')]
        allrows,base,test=map(ratings,('u.data','ua.base','ua.test'))
    uid={r[0] for r in users}
    mid={r[0] for r in movies}
    if len(users)!=943 or uid!=set(range(1,944)) or len(movies)!=1682 or mid!=set(range(1,1683)):
        raise ValueError('用户或电影主键异常')
    seen=set()
    for u,m,r,t in allrows:
        if (u,m) in seen or u not in uid or m not in mid or not 1<=r<=5 or t<=0:
            raise ValueError('重复或非法记录',u,m)
        seen.add((u,m))
    validate_split(allrows,base,test,uid)
    _,validation=validation_split(base)
    val=set(validation)
    test=set(test)
    save(data/'users.csv','user_id,age,gender,occupation',users)
    save(data/'aliases.csv','movie_id,entity_id',aliases.items())
    save(data/'movies.csv','movie_id,title,release_date',movies)
    head='user_id,movie_id,rating,timestamp'
    save(data/'ratings.csv',head,allrows)
    save(data/'base.csv',head,base)
    save(data/'split.csv','user_id,movie_id,part',[(r[0],r[1],'T' if r in test else 'V' if r in val else 'A') for r in allrows])
    titles = Counter(t for _,t,_ in movies)
    stats=dict(sha256=SHA,users=len(users),movies=len(movies),raw=len(allrows),clean=len(seen),
               entities=len(movies)-len(aliases),postprocess=POSTPROCESS,
               duplicate_title_groups=sum(count>1 for count in titles.values()),
               duplicate_title_movies=sum(count for count in titles.values() if count>1),
               unknown_title_ids=[m for m,t,_ in movies if t.strip().casefold()=='unknown'],
               missing_release=sum(not r[-1] for r in movies),train=len(base)-len(val),validation=len(val),test=len(test),seed=42)
    out.mkdir(exist_ok=True)
    (out/'clean.json').write_text(json.dumps(stats,indent=2))
    print(stats)
    return archive
if __name__=='__main__':
    target = new_output('prepare')
    with staged_output(target) as work:
        prepare(work)
        (work/'data').rename(work/'results'/'data')
    print('PASS',target)
