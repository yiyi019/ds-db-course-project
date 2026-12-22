"""各读取入口共用的实验文件清单。只校验产物，不要求历史源码与当前版本相同。"""
import hashlib
import json
from pathlib import Path

from prepare import SHA

MODEL_FILES = ('clean.json','selection.json','validation.csv','metrics.csv',
               'ua_recommendations.csv','ub_recommendations.csv')
TIMING_FILES = ('bench.csv','bench_summary.csv','hash_stats.csv')
DETAIL_FILES = ('ua_users.csv','ub_users.csv','groups.csv','counterexamples.json')
REFERENCE = 'data/c_top.csv'
OUTPUTS = {
    'stage2': (*MODEL_FILES,*TIMING_FILES,*DETAIL_FILES,REFERENCE),
    'structures': ('clean.json',*TIMING_FILES,REFERENCE),
}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def model_hashes(folder):
    """版本 2 的六个文件，兼用于第三阶段记录模型输入。"""
    return {name:digest(folder/name) for name in MODEL_FILES}


def manifest(folder, kind):
    hashes = {name:digest(folder/name) for name in OUTPUTS[kind]}
    return dict(format_version=3,kind=kind,output_sha256=hashes,
                reference_sha256=hashes[REFERENCE])


def _read(path):
    data = json.loads(path.read_bytes())
    if not isinstance(data,dict):
        raise ValueError(f'实验清单格式错误 {path.name}')
    return data


def _check(folder, hashes, required):
    if not isinstance(hashes,dict):
        raise ValueError('实验摘要清单缺失或格式错误')
    root = folder.resolve()
    for name in required:
        if name not in hashes:
            raise ValueError(f'实验摘要清单缺项 {name}')
        path = folder/name
        if not path.resolve().is_relative_to(root) or not path.is_file():
            raise ValueError(f'实验文件缺失或路径越界 {name}')
        if digest(path)!=hashes[name]:
            raise ValueError(f'实验文件摘要不一致 {name}')


def _check_archive(folder):
    """旧批次有些摘要保存在同批的验收记录中。只取与当前输入对应的部分。"""
    outer = folder.parent/'verification.json'
    if folder.name in ('stage2','baseline') and outer.is_file():
        outputs = _read(outer).get('outputs')
        if not isinstance(outputs,dict):
            raise ValueError('正式批次摘要清单缺失')
        prefix = folder.name+'/'
        hashes = {k[len(prefix):]:v for k,v in outputs.items() if k.startswith(prefix)}
        required = {'run.json',*hashes}
        if folder.name=='stage2':
            required.update((*MODEL_FILES,*TIMING_FILES,*DETAIL_FILES))
        _check(folder,hashes,sorted(required))
    elif folder.name=='results_stage2' and (folder.parent/'results_stage3/run.json').is_file():
        inputs = _read(folder.parent/'results_stage3/run.json').get('inputs')
        _check(folder,inputs,(*MODEL_FILES,'run.json'))
    elif (folder/'verification.json').is_file():
        archive = _read(folder/'verification.json')
        if 'raw_sha256' in archive:
            _check(folder,archive['raw_sha256'],('bench.csv',))


def verify_batch(folder, *, required=False):
    """先核对成套批次的外层记录，再按生成时的版本检查本目录。"""
    folder = Path(folder)
    _check_archive(folder)
    path = folder/'run.json'
    if not path.is_file():
        # 初版两模型结果、单独的旧计时表和独立选参文件没有清单。
        if required or path.exists() or (folder/REFERENCE).exists() or (
                (folder/'selection.json').exists() and (folder/'metrics.csv').exists()):
            raise ValueError(f'缺少实验摘要清单 {path}')
        return {}
    meta = _read(path)
    if meta.get('dataset_sha256',SHA)!=SHA:
        raise ValueError('数据集与批次清单不一致')
    if 'format_version' in meta or 'output_sha256' in meta or 'kind' in meta:
        version = meta.get('format_version')
        hashes = meta.get('output_sha256')
        if version==2:
            names = MODEL_FILES
        elif version==3 and isinstance(meta.get('kind'),str) and meta['kind'] in OUTPUTS:
            kind = meta['kind']
            if (kind=='stage2') != ('models' in meta) or (
                    kind=='structures' and (folder/'selection.json').exists()):
                raise ValueError('实验类型与模型记录不一致')
            names = OUTPUTS[kind]
        else:
            raise ValueError('实验摘要清单缺失或版本不支持')
        _check(folder,hashes,names)
        if set(hashes)!=set(names):
            raise ValueError('实验摘要清单与版本不一致')
        if version==3 and meta.get('reference_sha256')!=hashes[REFERENCE]:
            raise ValueError('C11 对照榜单摘要不一致')
    elif 'outputs' in meta:
        # 基线的 run.json 直接记录相对路径，旧对照包可能只有榜单。
        hashes = meta['outputs']
        if not isinstance(hashes,dict) or not hashes:
            raise ValueError('基线摘要清单缺失')
        needed = [n for n in ('comparison.json','metrics.csv','median.csv','bench.csv',REFERENCE)
                  if (folder/n).is_file()]
        _check(folder,hashes,set(hashes).union(needed))
    elif 'splits' in meta:
        # 版本 1 仅记录冻结选参和验证表摘要，数据库入口还会逐条复算。
        if 'reference_sha256' in meta or not isinstance(meta['splits'],dict):
            raise ValueError('第二阶段摘要清单缺失')
        plan = folder/'selection.json'
        if (digest(plan)!=meta['splits'].get('selection_sha256') or
                digest(folder/'validation.csv')!=_read(plan).get('validation_sha256')):
            raise ValueError('历史批次选参或验证记录不一致')
    elif 'reference_sha256' not in meta or (folder/'selection.json').exists():
        raise ValueError('无法识别实验摘要清单')
    return meta
