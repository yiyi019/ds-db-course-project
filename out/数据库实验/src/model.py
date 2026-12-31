"""近邻相似度和 EASE 系数均只用当前训练子集构造。"""
import csv, hashlib, json, math
from pathlib import Path
import numpy as np
from integrity import verify_batch
from prepare import ROOT, SHA, MOVIE_ALIASES, result_source, save

NEIGHBORS=(10,20,40,80)

POPULAR = 'Popular'
ITEM = 'ItemCF'
IUF = 'ItemCF-IUF'
WEIGHTED = 'IUF-Weighted'
# 四模型批次和独立对照仍沿用 METHODS，新批次在其上追加 EASE。
METHODS = (POPULAR, ITEM, IUF, WEIGHTED)
EASE = 'EASE'
FORMAL_METHODS = (*METHODS, EASE)
EASE_REG = 300
EASE_GRID = (10, 50, 100, 300, 1000)


def fit_ease(x, reg):
    """二值训练矩阵按列归一化求 EASE 系数，禁止自身预测自身。"""
    if not math.isfinite(reg) or reg <= 0:
        raise ValueError('EASE 正则项必须是有限正数')
    x = np.asarray(x, dtype=np.float64)
    gram = x.T @ x
    gram.flat[::len(gram)+1] += reg
    precision = np.linalg.solve(gram, np.eye(len(gram)))
    precision /= -np.diag(precision).copy()[None, :]
    np.fill_diagonal(precision, 0)
    if not np.isfinite(precision).all():
        raise ValueError('EASE 系数异常')
    return precision


def parameters(method, value):
    """选参表存各模型的实际参数。EASE 没有近邻截断。"""
    return {'lambda': value} if method == EASE else {'L': value}


WEIGHT_LABELS = {'adaptive':'自适应加权', 'binary':'原始二值', 'raw':'全评分加权', 'centered':'均值中心化'}
DEFAULT_WEIGHTS = 'adaptive'


def rating_weights(ratings, strategy, method=ITEM):
    """只变换参与打分的历史。0 表示未评，不计入均值，也不贡献分数。"""
    if strategy == 'binary':
        return (ratings >= 4).astype(float)
    if strategy == 'raw':
        return ratings.astype(float)
    if strategy not in ('centered','adaptive'):
        raise ValueError(f'未知权重策略 {strategy}')
    seen = ratings > 0
    counts = seen.sum(axis=1, keepdims=True)
    means = ratings.sum(axis=1, keepdims=True) / np.maximum(counts, 1)
    centered = (ratings - means) * seen
    if strategy == 'centered':
        return centered
    # 有高分时沿用所选模型的规则。全低分且相同或空历史时，中心化后全为零。
    likes = ratings >= 4
    high = np.maximum(ratings.astype(float)-3, 0) if method==WEIGHTED else likes
    return np.where(likes.any(axis=1, keepdims=True), high, centered)


class Recommender:
    """每个训练划分单独构建。不同 L 共用相似度排序，测试数据不进入构造函数。"""

    def __init__(self, train, shape=(943,1682), *, aliases=None):
        ratings = np.zeros(shape, dtype=np.uint8)
        for u,m,r in train:
            if not (1 <= u <= shape[0] and 1 <= m <= shape[1] and 1 <= r <= 5):
                raise ValueError(f'训练记录越界 {(u,m,r)}')
            if ratings[u-1,m-1]:
                raise ValueError(f'重复的训练记录 {(u,m)}')
            ratings[u-1,m-1] = r
        self.ratings = ratings
        self.seen = ratings > 0
        self.fav = (ratings >= 4).astype(np.float64)
        self.strength = np.maximum(ratings.astype(np.float64)-3, 0)
        self.votes = self.fav.sum(axis=0)
        self.pop = np.argsort(-self.votes, kind='stable')
        self._neighbors = {}
        self._ease = None
        # 只在选取候选时按实体去重。传入空映射可以复算按原编号发布的旧批次。
        if aliases is None:
            aliases = MOVIE_ALIASES if shape==(943,1682) else {}
        if any(not 1<=a<=shape[1] or not 1<=b<=shape[1] or b in aliases
               for a,b in aliases.items()):
            raise ValueError('电影映射越界或含有多级映射')
        self.entity = tuple(aliases.get(m,m) for m in range(1,shape[1]+1))
        self.entity_count = len(set(self.entity))
        self.seen_entities = [{self.entity[j] for j in np.flatnonzero(row)} for row in self.seen]

    def neighbors(self, iuf):
        if iuf not in self._neighbors:
            if iuf:
                # 只对高分共现加权。分母仍按原始高分人数计算。
                counts = self.fav.sum(axis=1)
                weights = np.divide(1, np.log1p(counts), out=np.zeros_like(counts), where=counts>0)
                co = self.fav.T @ (self.fav * weights[:,None])
            else:
                co = self.fav.T @ self.fav
            norm = np.sqrt(np.outer(self.votes, self.votes))
            sim = np.divide(co, norm, out=np.zeros_like(co), where=norm>0)
            np.fill_diagonal(sim, 0)
            order = np.argsort(-sim, axis=1, kind='stable')
            self._neighbors[iuf] = sim, order
        return self._neighbors[iuf]

    def coefficients(self, method, param):
        """返回历史电影到候选电影的实际系数，便于按行核验预测贡献。"""
        if method == EASE:
            if self._ease is None or self._ease[0] != param:
                self._ease = param, fit_ease(self.fav, param)
            return self._ease[1]
        if method not in (ITEM, IUF, WEIGHTED) or param < 1:
            raise ValueError('需要个性化模型及有效参数')
        sim, order = self.neighbors(method in (IUF, WEIGHTED))
        index = order[:, :param]
        rows = np.arange(len(sim))[:, None]
        truncated = np.zeros_like(sim)
        truncated[rows, index] = sim[rows, index]
        return truncated

    def recommend_at(self, method, value, k=10, **kwargs):
        """按冻结方案中的模型参数评分。"""
        if method == EASE:
            return self.recommend(method, 0, k, regularization=value, **kwargs)
        return self.recommend(method, value, k, **kwargs)

    def recommend(self, method, L=0, k=10, *, user_id=None, weights=None, regularization=EASE_REG):
        """返回榜单和末尾补位数。正式评估不传 weights，采用各模型的训练口径。"""
        if method not in FORMAL_METHODS or k < 1 or L < 0 or (method in (POPULAR,EASE)) != (L == 0):
            raise ValueError('热门榜和 EASE 要求 L=0，近邻模型要求 L>0，K 必须为正数')
        if user_id is not None and not 1<=user_id<=len(self.seen):
            raise ValueError('用户编号越界')
        if weights is not None and weights not in WEIGHT_LABELS:
            raise ValueError(f'未知权重策略 {weights}')
        subset = slice(None) if user_id is None else slice(user_id-1,user_id)
        if method != POPULAR:
            if weights is None:
                history = (self.strength if method == WEIGHTED else self.fav)[subset]
            else:
                history = rating_weights(self.ratings[subset], weights, method)
            if method == EASE:
                coefficients = self.coefficients(EASE, regularization)
                if user_id is None:
                    scores = history @ coefficients
                else:
                    active = np.flatnonzero(history[0])
                    scores = history[:,active] @ coefficients[active]
            elif user_id is None:
                scores = history @ self.coefficients(method, L)
            else:
                # 负权可以抵消相似电影的正贡献。
                sim, order = self.neighbors(method in (IUF, WEIGHTED))
                scores = np.zeros((1,len(sim)))
                for movie in np.flatnonzero(history[0]):
                    ids = order[movie,:L]
                    scores[0,ids] += history[0,movie]*sim[movie,ids]
            # 抵消后的微小舍入误差和负分都不能成为个性化依据。
            if method == EASE or weights in ('centered','adaptive'):
                scores[scores <= 1e-12] = 0

        return self.rank_scores(None if method == POPULAR else scores, self.seen_entities[subset], k)

    def rank_scores(self, scores, exclusions, k):
        """排序和热门补位共享一个入口。反事实试验可固定原始已评实体集合。"""
        popular = scores is None
        lists, fallback = [], []
        for i, rated in enumerate(exclusions):
            blocked = rated.copy()
            expected = min(k, self.entity_count-len(rated))
            ids = []
            if not popular:
                for j in np.argsort(-scores[i], kind='stable'):
                    if len(ids) == expected or scores[i,j] <= 0:
                        break
                    if self.entity[j] not in blocked:
                        ids.append(j)
                        blocked.add(self.entity[j])
            scored = len(ids)
            if scored < expected:
                for j in self.pop:
                    if self.entity[j] not in blocked:
                        ids.append(j)
                        blocked.add(self.entity[j])
                    if len(ids) == expected:
                        break
            entities = {self.entity[j] for j in ids}
            if len(ids)!=expected or len(entities)!=expected or not entities.isdisjoint(rated):
                raise ValueError(f'用户 {i+1} 的榜单长度、去重或已评过滤校验失败')
            fallback.append(0 if popular else len(ids)-scored)
            values = self.votes if popular else scores[i]
            lists.append([(int(j)+1, float(values[j])) for j in ids])
        return lists, fallback


def predict(train, L, *, shape=(943,1682), k=10, method=None, aliases=None):
    """保留原有控制台和基线实验的调用方式。"""
    if method is None:
        method = ITEM if L else POPULAR
    return Recommender(train,shape,aliases=aliases).recommend(method,L,k)[0]


def ranking_metrics(items,relevant,k=10):
    """二值相关性。由调用者排除留出集中没有高分电影的用户。"""
    if not relevant or k<1:
        raise ValueError('评价需要非空真值集和正整数 K')
    ids=[m for m,_ in items[:k]]
    if len(set(ids))!=len(ids):
        raise ValueError('榜单含重复电影')
    ranks=[rank for rank,m in enumerate(ids,1) if m in relevant]
    dcg=sum(1/math.log2(r+1) for r in ranks)
    ideal=sum(1/math.log2(r+1) for r in range(1,min(len(relevant),k)+1))
    hits=len(ranks)
    return hits,hits/k,hits/len(relevant),dcg/ideal

def evaluate(lists,truth,k=10):
    rows=[]
    for u,items in enumerate(lists,1):
        relevant=truth[u]
        if not relevant:continue
        rows.append((u,len(relevant),*ranking_metrics(items,relevant,k)))
    if not rows:
        raise ValueError('没有可评价的高分记录')
    # 保留原始实验汇总格式和选参规则，逐人结果末列附带 NDCG。
    p,r=np.mean(np.array(rows)[:,3:5],axis=0)
    return (len(rows),sum(x[2] for x in rows),float(p),float(r)),rows

def check_reference(ref,pop):
    checked=set()
    with ref.open(encoding='utf8') as f:
        for rec in csv.DictReader(f):
            u=int(rec['user_id'])
            if not 1<=u<=len(pop) or u in checked:
                raise ValueError(f'C11 热门榜用户编号无效或重复 {u}')
            if [m for m,_ in pop[u-1]]!=list(map(int,rec['movies'].split())):
                raise ValueError(f'C11 与 Python 热门榜不一致，用户 {u}')
            checked.add(u)
    if len(checked)!=len(pop):
        raise ValueError(f'C11 热门榜缺少 {len(pop)-len(checked)} 位用户')
    print(f'C11 vs Python PASS {len(checked)}/{len(pop)}')

def experiment(rows,con=None,*,data,out,require_reference=False):
    logs=[]
    def stage(split,L):
        train=[];truth=[set() for _ in range(944)]
        for u,m,r,t,part in rows:
            if part=='A' or (part=='V' and split=='T'):train.append((u,m,r))
            elif part==split and r>=4:truth[u].add(m)
        # 原验证集按编号选 L，测试集才应用新的榜单后处理。
        lists=predict(train,L,aliases={} if split=='V' else None)
        stats,details=evaluate(lists,truth)
        logs.append((split,'ItemCF' if L else 'Popular',L,*stats))
        print(logs[-1])
        return lists,stats,details
    stage('V',0)
    choices=[]
    for L in NEIGHBORS:
        _,(_,_,p,r),_=stage('V',L)
        choices.append((r,p,-L))
    best=-max(choices)[2]
    pop,_,a=stage('T',0)
    cf,_,b=stage('T',best)
    ref=data/'c_top.csv'
    if ref.exists():
        check_reference(ref,pop)
    elif require_reference:
        raise FileNotFoundError('本次运行未生成 C11 热门榜')
    else: print('未校验 C11 热门榜。可用 --input 指定基线批次，并加 --require-reference 强制校验。')
    save(out/'metrics.csv','split,method,L,users,hits,precision,recall',logs)
    save(data/'user_metrics.csv','user_id,relevant,pop_hits,cf_hits',[(x[0],x[1],x[2],y[2]) for x,y in zip(a,b)])
    summary=dict(best=best,better=sum(y[2]>x[2] for x,y in zip(a,b)),
                 equal=sum(y[2]==x[2] for x,y in zip(a,b)),worse=sum(y[2]<x[2] for x,y in zip(a,b)))
    x,y=max(zip(a,b),key=lambda z:z[0][2]-z[1][2])
    summary['counterexample']={'relevant':x[1],'popular_hits':x[2],'cf_hits':y[2]}
    print(summary)
    (out/'comparison.json').write_text(json.dumps(summary,indent=2))
    lists={'Popular':pop,'ItemCF':cf}
    save(data/'recommendations.csv','method,user_id,rank,movie_id,score',
         ((name,i,j,m,s) for name,recs in lists.items() for i,items in enumerate(recs,1) for j,(m,s) in enumerate(items,1)))
    if con is not None:
        from db import persist
        persist(con,lists,best,data)


def baseline(data, out, *, use_sql=False, require_reference=False):
    if use_sql:
        from contextlib import closing
        import db
        with closing(db.open_database()) as con:
            db.initialize(con,data)
            experiment(db.verify(con,data,out),con,data=data,out=out,require_reference=require_reference)
        return
    with (data/'split.csv').open(encoding='utf8') as f:
        parts={(r['user_id'],r['movie_id']):r['part'] for r in csv.DictReader(f)}
    with (data/'ratings.csv').open(encoding='utf8') as f:
        reader=csv.reader(f)
        next(reader)
        rows=[(int(u),int(m),int(s),int(t),parts[u,m]) for u,m,s,t in reader]
    experiment(rows,data=data,out=out,require_reference=require_reference)


def copy_reference(data, source=None, *, required=False):
    """只复制对照榜单。评分和 ua 划分仍从本地 MovieLens 压缩包独立构造。"""
    folder = result_source(source,baseline=True)
    if source is None and not folder.is_dir():
        # 只分发源码的环境也支持先运行 run.py，再运行 model.py。
        candidates = [p.parent.parent for p in (ROOT/'runs').glob('*/data/c_top.csv')
                      if (p.parent.parent/'run.json').is_file()]
        if len(candidates)==1:
            folder = candidates[0]
        elif len(candidates)>1:
            raise ValueError('发现多个可用批次，请用 --input 明确指定其中一个')
    if folder.is_file():
        ref = folder
    elif (folder/'c_top.csv').is_file():
        ref = folder/'c_top.csv'
    else:
        ref = folder/'data/c_top.csv'
    batch = ref.parent.parent if ref.parent.name=='data' else ref.parent
    manifest = batch/'run.json'
    # 早期成套批次的 stage2 只有摘要。只允许借用同批 baseline 且摘要必须匹配。
    if not ref.exists() and folder==batch and batch.name=='stage2' and manifest.is_file():
        ref = batch.parent/'baseline/data/c_top.csv'
    if source is None and not required and not ref.exists():
        return
    if not ref.is_file():
        raise FileNotFoundError(f'找不到 C11 热门榜 {ref}，请用 --input 指定含 data/c_top.csv 的批次')
    content = ref.read_bytes()
    if manifest.is_file() or (batch/'bench.csv').exists() or (batch/'selection.json').exists():
        meta = verify_batch(batch,required=True)
        expected = meta.get('reference_sha256') or meta.get('outputs',{}).get('data/c_top.csv')
        if meta.get('dataset_sha256',SHA)!=SHA or hashlib.sha256(content).hexdigest()!=expected:
            raise ValueError(f'C11 热门榜或数据集与批次清单不一致 {manifest}')
    if content.partition(b'\n')[0].rstrip(b'\r')!=b'user_id,movies':
        raise ValueError(f'C11 热门榜格式不正确 {ref}')
    (data/'c_top.csv').write_bytes(content)
    print('C11 热门榜来源',ref)


def main():
    import argparse
    from prepare import new_output, staged_output, prepare
    parser = argparse.ArgumentParser(description='单独运行推荐基线')
    parser.add_argument('--input',type=Path,help='提供 C11 热门榜的批次目录或 c_top.csv 路径，默认正式批次的 baseline')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--sql',action='store_true')
    parser.add_argument('--require-reference',action='store_true',help='缺少 C11 热门榜时停止，不跳过核对')
    args = parser.parse_args()
    target = args.output or new_output('model')
    with staged_output(target) as work:
        data,out = work/'data',work/'results'
        prepare(work,offline=True)
        try:
            copy_reference(data,args.input,required=args.require_reference)
        except (OSError,ValueError) as exc:
            parser.error(str(exc))
        baseline(data,out,use_sql=args.sql,require_reference=args.require_reference)
        data.rename(out/'data')
    print('PASS',target)


if __name__=='__main__':
    main()
