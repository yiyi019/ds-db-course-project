"""从已校验的反事实和稳定性实测生成离线页面数据。"""
import argparse
import json
from pathlib import Path

import labcore as lab


def script(path):
    meta=lab.verify(path,mode='full')
    lab.require(meta['k']==10 and meta['seeds']==[42,43,44] and meta['rbo_p']==0.9,'实验参数不符')
    def index(file,keys,fields):
        rows=lab.read(path/file)
        data={'_'.join(r[k] for k in keys):[float(r[f]) for f in fields] for r in rows}
        lab.require(len(data)==len(rows) and all(0<=v<=1 for a in data.values() for v in a),'无效摘要')
        return data
    stable=index('summary.csv',['dataset','method','drop_pct'],['jaccard','rbo'])
    impact=index('counterfactual_summary.csv',['dataset','method'],['key_lost_first','control_lost_first'])
    expected={d+'_'+m for m in meta['params'] for d in ('ua','ub')}
    lab.require(set(stable)=={v+'_'+p for v in expected for p in ('5','10')} and
                set(impact)=={v for v in expected if not v.endswith('_Popular')},'缺少实验组')
    data=dict(source=path.parent.name,manifest=lab.sha(path/'manifest.json'),stable=stable,impact=impact)
    return 'window.movieEvidence = '+json.dumps(data,allow_nan=False)+';\n'


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output',type=Path)
    a=p.parse_args()
    text=script(a.input)
    if a.output:
        with a.output.open('x',encoding='utf8') as stream:
            stream.write(text)
    else:
        lab.require((lab.ROOT/'web/evidence.js').read_text(encoding='utf8')==text,'页面数据不一致')
        print('PASS')
