"""交互菜单，与实验代码共用推荐函数。"""
import argparse,csv,hashlib,io,json,tempfile
from collections import defaultdict
from contextlib import closing,redirect_stdout
from pathlib import Path
import benchmarks
from integrity import verify_batch
from model import ITEM, POPULAR, IUF, WEIGHTED, METHODS, EASE, EASE_REG, FORMAL_METHODS, DEFAULT_WEIGHTS, WEIGHT_LABELS, Recommender
from stage2 import row_param, methods_for, split_plan
from local_ratings import DEFAULT_DB, RatingStore, Conflict
import sqlite3
from prepare import model_source, DATA, prepare, result_source


class RatingSession:
    def __init__(self,scores,shape=(943,1682),*,weights=DEFAULT_WEIGHTS,aliases=None):
        self.original = dict(scores)
        self.shape = shape
        self.aliases = aliases
        self.set_weights(weights)
        self.reset()

    def set_weights(self,weights):
        if weights not in WEIGHT_LABELS:
            raise ValueError('未知评分策略')
        self.weights = weights

    def reset(self):
        self.by_user = defaultdict(dict)
        self.totals = defaultdict(int)
        self.counts = defaultdict(int)
        for (u,m),r in self.original.items():
            self.by_user[u][m] = r
            self.totals[m] += r
            self.counts[m] += 1
        self.model = None

    def history(self,u,threshold=1):
        return sorted((m,r) for m,r in self.by_user[u].items() if r>=threshold)

    def movie(self,m):
        count = self.counts[m]
        return count,self.totals[m]/count if count else None

    def edit(self,u,m,r):
        if not isinstance(r,int) or not 1<=r<=5 or (u,m) not in self.original:
            raise ValueError()
        old = self.by_user[u][m]
        self.by_user[u][m] = r
        self.totals[m] += r-old
        if (old>=4)!=(r>=4):
            self.model = None
        elif self.model is not None:
            # 未跨阈值时相似度不变，但低分互改也会影响个人均分。
            self.model.ratings[u-1,m-1] = r
            self.model.strength[u-1,m-1] = max(0,r-3)

    def recommend(self,u,method,L,k=10):
        """L 为当前方案的参数值，在 EASE 下传入正则项 λ。"""
        if self.model is None:
            rows = ((uid,m,r) for uid,h in self.by_user.items() for m,r in h.items())
            self.model = Recommender(rows,self.shape,aliases=self.aliases)
        return self.model.recommend_at(method,L,k,user_id=u,weights=self.weights)[0][0]


def describe_recommendations(ratings, personalized, total, weights, method):
    """用完整历史解释当前榜单，筛选和显示精度均不影响统计。"""
    likes = sum(r>=4 for r in ratings)
    counts = (f'历史评分 {len(ratings)} 条，其中 4～5 分 {likes} 条。'
              f'个性化推荐 {personalized} 部，热门补位 {total-personalized} 部。')
    centered = weights=='centered' or (weights=='adaptive' and not likes)
    prefix = WEIGHT_LABELS[weights]+' · '
    if not total:
        reason = '暂无未评分的电影。'
    elif not ratings:
        reason = '暂无评分，按全站热度推荐。'
    elif centered and len(set(ratings))==1:
        reason = '所有评分相同，无法区分相对偏好，按热度推荐未评电影。'
    elif weights=='binary' and not likes:
        reason = '没有 4～5 分记录，按热度推荐未评电影。'
    else:
        if centered:
            mean = sum(ratings)/len(ratings)
            reason = ('没有 4～5 分记录，' if not likes else '')+f'按相对偏好推荐，个人均分 {mean:.2f}。'
            if method==EASE:
                reason += '评分减去均分得到权重，贡献的正负由权重与学习系数的乘积决定。'
        elif weights=='raw':
            reason = '按原始评分加权，1～5 分都参与推荐。'
        elif weights=='adaptive' and method==WEIGHTED:
            reason = '4 分权重为 1，5 分权重为 2。'
        else:
            reason = '4～5 分等权参与推荐。'
        if not personalized:
            reason += '没有可推荐的未评电影获得正分，按热度补位。'
        elif personalized<total:
            reason += ('正分的未评电影不足' if method==EASE else '正分的未评近邻不足')+'，其余按热度补位。'
    return prefix+counts+reason


def print_recommendations(session,u,method,L,titles):
    items = session.recommend(u,method,L)
    if method==POPULAR:
        for rank,(i,votes) in enumerate(items,1):
            print(rank,titles[i],int(votes),'次高分')
        if not items:
            print('暂无未评分的电影。')
        return
    # 正式协同过滤模型只选正分候选，末尾的热门补位得分为零。
    personalized = sum(score>0 for _,score in items)
    if method==EASE:
        print(f'EASE λ={L} · 逐片累加历史权重 × 学习系数，负贡献会抵消正贡献。')
    print(describe_recommendations(session.by_user[u].values(),personalized,len(items),session.weights,method))
    for rank,(i,score) in enumerate(items,1):
        print(rank,titles[i],f'个性化 · 得分 {score:.3f}' if score>0 else '热门补位')


def parameter_label(method, value):
    return f'λ={value}' if method==EASE else f'L={value}'


def neighbors(method,profile,source=None,dataset='ua'):
    """兼容原来的入口。近邻模型返回 L，EASE 返回正则项 λ。"""
    if source is None:
        source = model_source(baseline=profile=='baseline')
    verify_batch(source)
    if profile=='baseline':
        if method!=ITEM:
            raise ValueError('扩展模型需要指定 --profile fixed10 或 selected')
        return json.loads((source/'comparison.json').read_bytes())['best']
    config = json.loads((source/'selection.json').read_bytes())
    params = split_plan(config,dataset)['profiles'][profile]
    if method==EASE and method not in params:
        # 旧批次只有历史评估。交互仍能用当前默认正则项，不能向旧表补造一行。
        return EASE_REG
    if method==EASE:
        methods_for(config)
    return params[method]


def timing_table(folder,workload=None):
    verify_batch(folder)
    with (folder/'bench.csv').open(encoding='utf-8-sig',newline='') as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError('计时表为空')
    if 'workload' not in rows[0]:
        if workload:
            raise ValueError('基线计时没有独立与混合负载划分')
        return f'基线计时  {folder}\n'+(folder/'median.csv').read_text(encoding='utf8')
    records,_ = benchmarks.aggregate(rows)
    lines = [f'四结构计时  {folder}  每批中位数（毫秒）',
             '负载          规模    结构       构建       点查       筛选       更新       前十       字节']
    for mode,group in benchmarks.medians(records).items():
        if workload and workload!=mode:
            continue
        for n,store,*values,size in group:
            times = ' '.join(f'{ms:10.4f}' for ms in values)
            lines.append(f'{mode:11} {n:6} {store:8} {times} {size:9}')
    return '\n'.join(lines)


def evaluation_table(folder,profile,method,dataset=None):
    verify_batch(folder)
    path = folder/'metrics.csv'
    if profile=='baseline':
        return f'基线评估  {folder}\n'+path.read_text(encoding='utf8')
    with path.open(encoding='utf-8-sig',newline='') as f:
        rows = list(csv.DictReader(f))
    plan = json.loads((folder/'selection.json').read_bytes())
    config = split_plan(plan,dataset or 'ua')['profiles'][profile]
    methods = methods_for(plan)
    caption = '五模型评估' if EASE in methods else '四模型评估'
    active = (method+' '+parameter_label(method,config[method]) if method in config
              else f'{method} 仅交互可用，本历史批次未评估')
    lines = [f"{caption}  {folder}  {profile}  当前 {active}（交互参数取自 {dataset or 'ua'}）",
             '划分 模型              参数     用户   命中  Precision@10  Recall@10   NDCG@10  Coverage@10']
    for split in ([dataset] if dataset else ['ua','ub']):
        config = split_plan(plan,split)['profiles'][profile]
        subset = [r for r in rows if r['profile']==profile and r['dataset']==split]
        if sorted(r['method'] for r in subset)!=sorted(methods):
            raise ValueError(f'{split} {profile} 缺少模型或有重复记录')
        for r in sorted(subset,key=lambda r:methods.index(r['method'])):
            name = r['method']
            if row_param(r)!=config[name] or int(r['K'])!=10:
                raise ValueError(f'{name} 评估参数与当前方案不一致')
            metrics = ' '.join(f'{float(r[k]):10.2%}' for k in ('precision','recall','ndcg','coverage'))
            marker = '*' if name==method else ' '
            lines.append(f"{split}  {marker}{name:14} {parameter_label(name,config[name]) if name!=POPULAR else '—':>5} {r['users']:>6} {r['hits']:>6}  {metrics}")
    return '\n'.join(lines)

# 官方原包经 prepare 生成的两份完整 CSV，与正式基线 run.json 中的摘要一致。
CSV_SHA = {
    'movies.csv':'ead602dad7cfa92f160fa5990a8114b59e6129b2d1da066e040afcc768b4deba',
    'ratings.csv':'6a301fed77cfea36002d2f52fc22b05fa8284d84c58336cf26b616252d062748',
}


def read_files(folder):
    def rows(name):
        path = folder/name
        if not path.is_file():
            raise ValueError(f'本地评分数据不完整，缺少 {name}。只看结果可用 --results-only')
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest()!=CSV_SHA[name]:
            raise ValueError(f'{name} 与官方数据不一致。请核对 data 目录，或用 --results-only 只看结果')
        return csv.DictReader(io.StringIO(content.decode('utf8'),newline=''))
    titles={int(r['movie_id']):r['title'] for r in rows('movies.csv')}
    scores={(int(x['user_id']),int(x['movie_id'])):int(x['rating']) for x in rows('ratings.csv')}
    return titles,scores


def load_scores(use_sql):
    if use_sql:
        from db import connect
        with closing(connect()) as c:
            titles={m:t for m,t in c.execute('SELECT movie_id,title FROM dbo.Movies')}
            scores={(u,m):r for u,m,r in c.execute('SELECT user_id,movie_id,rating FROM dbo.Ratings')}
            return titles,scores
    if any((DATA/name).exists() for name in CSV_SHA):
        return read_files(DATA)
    # 分发包没有 data 目录时，从本地已校验的压缩包临时读取，不改写实验记录。
    with tempfile.TemporaryDirectory() as temp:
        try:
            with redirect_stdout(None):
                prepare(Path(temp),offline=True)
        except FileNotFoundError:
            return None
        return read_files(Path(temp)/'data')


def main():
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--sql',action='store_true')
    mode.add_argument('--sqlite',nargs='?',type=Path,const=DEFAULT_DB,metavar='FILE',
                      help='使用本地演示库，省略文件名时与 local_app.py 共享评分和版本')
    mode.add_argument('--results-only',action='store_true',help='只查看计时和评估，不加载原始评分')
    parser.add_argument('--method',choices=FORMAL_METHODS[1:],default=ITEM)
    parser.add_argument('--weights',choices=tuple(WEIGHT_LABELS),default=DEFAULT_WEIGHTS,
                        help='交互评分策略，默认 adaptive。热门榜和离线评估不受影响')
    parser.add_argument('--profile',choices=('baseline','fixed10','selected'),
                        help='默认近邻模型固定 L=10，EASE 使用验证集 λ，selected 使用验证集选参，baseline 读取两模型基线')
    parser.add_argument('--input',type=Path,help='批次根目录或实验目录，默认正式批次的 stage2')
    parser.add_argument('--dataset',choices=('ua','ub'),help='选择评估划分及交互参数来源。省略时显示两组，交互使用 ua 参数')
    parser.add_argument('--timings',type=Path,help='仅在需要单独对照时指定计时目录，默认与评估同批')
    parser.add_argument('--workload',choices=benchmarks.LOADS,help='仅显示指定负载的计时')
    args=parser.parse_args()
    try:
        source = model_source(args.input,baseline=args.profile=='baseline')
    except FileNotFoundError as exc:
        parser.error(str(exc))
    if args.profile is None:
        base = (source/'comparison.json').is_file() and not (source/'selection.json').exists()
        args.profile = 'baseline' if base else 'fixed10'
    if args.dataset and args.profile=='baseline':
        parser.error('--dataset 需要 fixed10 或 selected 方案')
    timings = result_source(args.timings) if args.timings else source
    try:
        L=neighbors(args.method,args.profile,source,args.dataset or 'ua')
        loaded=None if args.results_only else load_scores(args.sql)
    except (ValueError,OSError,KeyError) as exc:
        parser.error(str(exc))
    print('实验记录',source,args.profile,args.method,parameter_label(args.method,L))
    session=None
    store=None
    last_user=None
    if args.sqlite and loaded is None:
        parser.error('SQLite 持久化需要本地评分数据')
    def persist(action,u,movie=None,rating=None):
        nonlocal session,state
        try:
            state=store.apply(dict(revision=state['revision'],action=action,user=u,movie=movie,rating=rating,
                                   method=args.method,param=L,weights=session.weights,k=10))
        except Conflict as exc:
            state=store.state()
            print(exc)
        else:
            print('SQLite 已保存 · 版本',state['revision'])
        session=RatingSession(store.scores(state),weights=session.weights)
        print_recommendations(session,u,args.method,L,titles)
    if loaded is None:
        if not args.results_only:
            print('未找到评分数据，已切换到只读模式。完整交互需要本地 ml-100k.zip。')
        menu='7 计时  8 评估  0 退出'
    else:
        titles,scores=loaded
        if args.sqlite:
            try:
                store=RatingStore(args.sqlite,scores)
                state=store.state()
            except (OSError,sqlite3.Error,ValueError) as exc:
                parser.error(str(exc))
            scores=store.scores(state)
            print('SQLite 演示库',store.path,'版本',state['revision'])
        session=RatingSession(scores,weights=args.weights)
        menu='1 历史  2 电影  3 高分  4 改分  5 热门  6 个性推荐  7 计时  8 评估  9 重置  10 评分策略  11 切换模型  0 退出'
    if store:
        menu+='\n12 撤销改分 · SQLite 模式下 9 和 12 只作用于最近查询的用户'
    while True:
        try:
            current=f'当前评分策略 · {WEIGHT_LABELS[session.weights]}\n' if session else ''
            op=input(f'\n{menu}\n{current}选择 > ').strip()
            if op=='0':break
            if session is None and op not in ('7','8'):
                print('只读模式可选择 7、8 或 0。');continue
            if op=='11':
                if args.profile=='baseline':
                    print('基线模式只提供 ItemCF。切换模型请使用 fixed10 或 selected。')
                    continue
                choices={str(i):m for i,m in enumerate(FORMAL_METHODS[1:],1)}
                print('  '.join(f'{i} {m}' for i,m in choices.items()))
                choice=input('模型编号或名称，回车取消 > ').strip()
                if not choice:continue
                method=choices.get(choice,choice)
                if method not in FORMAL_METHODS[1:]:
                    print('模型无效，已保留当前选择。');continue
                L=neighbors(method,args.profile,source,args.dataset or 'ua')
                args.method=method
                print('当前模型',method,parameter_label(method,L))
                if last_user is not None:
                    print_recommendations(session,last_user,method,L,titles)
                continue
            if op=='10':
                choices={str(i):key for i,key in enumerate(WEIGHT_LABELS,1)}
                print('  '.join(f'{i} {WEIGHT_LABELS[k]} ({k})' for i,k in choices.items()))
                choices.update({label:key for key,label in WEIGHT_LABELS.items()})
                choice=input('策略编号或名称，回车取消 > ').strip().lower()
                if not choice:continue
                key=choices.get(choice,choice)
                if key not in WEIGHT_LABELS:
                    print('策略无效，已保留当前选择。');continue
                session.set_weights(key)
                print('当前评分策略',WEIGHT_LABELS[key])
                if last_user is not None:
                    print('重新推荐 · 用户',last_user)
                    print_recommendations(session,last_user,args.method,L,titles)
                continue
            if store and op in ('9','12'):
                if last_user is None:
                    print('请先查询用户。')
                elif last_user not in state['undo']:
                    print('当前用户暂无改分。')
                else:
                    persist('reset' if op=='9' else 'undo',last_user)
                continue
            if op=='9':
                session.reset();print('已重置评分');continue
            if op in ('7','8'):
                try:
                    print(timing_table(timings,args.workload) if op=='7' else
                          evaluation_table(source,args.profile,args.method,args.dataset))
                except (OSError,KeyError,ValueError) as exc:
                    print('实验记录读取失败',exc)
                continue
            if op=='2':
                m=int(input('电影编号 > '))
                count,avg=session.movie(m)
                if count:print(titles[m],count,'次评分，均分',round(avg,3))
                else:print(titles[m],'暂无评分')
                continue
            if op not in ('1','3','4','5','6'):raise ValueError()
            u=int(input('用户编号 1～943 > '))
            if not 1<=u<=943:raise ValueError()
            last_user=u
            if op in ('1','3'):
                history=session.history(u,1 if op=='1' else 4)
                if not history:
                    print('没有 4～5 分记录。' if session.by_user[u] else '暂无评分。')
                for i,r in history:print(i,titles[i],r)
            elif op=='4':
                m=int(input('电影编号 > '));r=int(input('新分数 > '))
                if store:
                    persist('edit',u,m,r)
                else:
                    session.edit(u,m,r);print('已修改内存副本')
            else:
                print_recommendations(session,u,args.method if op=='6' else POPULAR,L if op=='6' else 0,titles)
        except sqlite3.Error as exc:print('数据库操作失败',exc)
        except (KeyError,ValueError):print('输入无效或没有该评分')
        except (KeyboardInterrupt,EOFError):break
if __name__=='__main__':main()
