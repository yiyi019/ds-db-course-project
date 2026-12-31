"""独立 SQLite 演示库。原始评分和正式实验只读，每次提交保存变更与当时的榜单。"""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from model import EASE, EASE_REG, FORMAL_METHODS, POPULAR, Recommender, WEIGHT_LABELS, parameters
from prepare import ROOT, SHA

DEFAULT_DB = ROOT/'.local'/'ratings.sqlite'


class Conflict(ValueError):
    """另一窗口已提交，调用方必须重新读取版本。"""


def integer(value):
    return type(value) is int


def predict(scores, u, method, param, k, weights):
    model = Recommender((uid,m,r) for (uid,m),r in scores.items())
    lists,pads = model.recommend_at(method,param,k,user_id=u,weights=weights)
    return dict(items=lists[0],fallback=pads[0])


class RatingStore:
    def __init__(self, path, original):
        self.path = Path(path).absolute()
        self.base = dict(original)
        if self.path.suffix not in ('.sqlite','.sqlite3','.db') or self.path.is_symlink():
            raise ValueError('需要独立 SQLite 演示库路径')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        try:
            fd = os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        except FileExistsError:
            # 先用只读连接识别本应用自己的库，绝不初始化已有的未知文件。
            with closing(self.connect('ro')) as db:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
                if tables!={'AppInfo','RatingEdits','Recommendations'} or db.execute(
                        'SELECT * FROM AppInfo').fetchall()!=[(1,SHA)]:
                    raise ValueError('现有文件不是匹配的映单演示库，请指定新路径')
            return
        os.close(fd)
        with closing(self.connect()) as db, db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE AppInfo(version INTEGER PRIMARY KEY, dataset TEXT NOT NULL);
                CREATE TABLE RatingEdits(
                    revision INTEGER PRIMARY KEY, user_id INTEGER NOT NULL CHECK(user_id BETWEEN 1 AND 943),
                    action TEXT NOT NULL CHECK(action IN ('edit','undo','reset')),
                    movie_id INTEGER, old_score INTEGER, new_score INTEGER,
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CHECK((action='reset' AND movie_id IS NULL AND old_score IS NULL AND new_score IS NULL)
                       OR (action!='reset' AND movie_id IS NOT NULL AND movie_id BETWEEN 1 AND 1682
                           AND old_score IS NOT NULL AND new_score IS NOT NULL
                           AND old_score BETWEEN 1 AND 5 AND new_score BETWEEN 1 AND 5 AND old_score!=new_score))
                );
                CREATE TABLE Recommendations(
                    revision INTEGER PRIMARY KEY REFERENCES RatingEdits(revision),
                    method TEXT NOT NULL, params TEXT NOT NULL, weights TEXT NOT NULL,
                    k INTEGER NOT NULL CHECK(k IN (5,10,20)), result TEXT NOT NULL
                );
            """)
            db.execute('INSERT INTO AppInfo VALUES(1,?)',(SHA,))

    def connect(self,mode='rw'):
        db = sqlite3.connect(self.path.as_uri()+'?mode='+mode,uri=True,timeout=5)
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def replay(self,db):
        # 事件只追加。撤销按用户取栈顶，重置仅清空该用户栈，历史版本仍可审计。
        stacks = {}
        rev = 0
        for n,u,action,m,old,new in db.execute(
                'SELECT revision,user_id,action,movie_id,old_score,new_score FROM RatingEdits ORDER BY revision'):
            if n!=rev+1:
                raise ValueError('演示库的版本不连续')
            rev = n
            stack = stacks.setdefault(u,[])
            if action=='edit':
                stack.append((m,old,new))
            elif action=='undo':
                if not stack or stack.pop()!=(m,new,old):
                    raise ValueError('演示库撤销记录不一致')
            else:
                stack.clear()
        return rev,stacks

    def state(self,db=None):
        if db is None:
            with closing(self.connect('ro')) as con:
                return self.state(con)
        rev,stacks = self.replay(db)
        changes = {}
        for uid,rows in stacks.items():
            for m,old,r in rows:
                if changes.get((uid,m),self.base[uid,m])!=old:
                    raise ValueError('改分前值不一致')
                changes[uid,m] = r
        return dict(revision=rev,changes=[[u,m,r] for (u,m),r in changes.items() if self.base[u,m]!=r],
                    undo=[u for u,stack in stacks.items() if stack])

    def scores(self,state):
        return self.base | {(u,m):r for u,m,r in state['changes']}

    def apply(self,request):
        if not isinstance(request,dict):
            raise ValueError('无效请求')
        action,u,version = (request.get(k) for k in ('action','user','revision'))
        method,param,weights,k = (request.get(f) for f in ('method','param','weights','k'))
        if (not integer(u) or not 1<=u<=943 or not integer(version) or action not in ('edit','undo','reset')
                or method not in FORMAL_METHODS or method==POPULAR or not integer(param)
                or (param!=EASE_REG if method==EASE else param not in (5,10,20,40,80,150,300))
                or not isinstance(weights,str) or weights not in WEIGHT_LABELS or not integer(k) or k not in (5,10,20)):
            raise ValueError('用户、模型、参数或操作无效')
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            rev,stacks = self.replay(db)
            if version!=rev:
                raise Conflict('已有其他窗口改分，已重新读取，请核对后再修改')
            stack = stacks.get(u,[])
            if action=='edit':
                m,new = request.get('movie'),request.get('rating')
                if not integer(m) or (u,m) not in self.base or not integer(new) or not 1<=new<=5:
                    raise ValueError('只能修改已有评分，分值为 1～5 的整数')
                old = next((r for movie,_,r in reversed(stack) if movie==m),self.base[u,m])
                if old==new:
                    raise ValueError('评分没有变化')
            elif not stack:
                raise ValueError('当前用户暂无改分')
            elif action=='undo':
                m,new,old = stack[-1]
            else:
                m=old=new=None
            db.execute('INSERT INTO RatingEdits(revision,user_id,action,movie_id,old_score,new_score) VALUES(?,?,?,?,?,?)',
                       (rev+1,u,action,m,old,new))
            state = self.state(db)
            # 事务内从已写入记录重建评分。计算失败或榜单写入失败会一并回滚。
            result = predict(self.scores(state),u,method,param,k,weights)
            db.execute('INSERT INTO Recommendations VALUES(?,?,?,?,?,?)',
                       (rev+1,method,json.dumps(parameters(method,param)),weights,k,json.dumps(result,allow_nan=False)))
            return dict(**state,**result)
