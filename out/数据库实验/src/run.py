"""校验构建来源后运行第一题的完整实验。"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from prepare import prepare, ROOT, SHA, new_output, staged_output, unused_path

C_FILES = ('ratings.c','stores.c','stores.h')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def executable(root):
    """C11 单独缓存。实现或头文件变化时都必须重编，绝不回退到旧版程序。"""
    sources = [root / 'src' / name for name in C_FILES]
    hashes = {p.name:digest(p) for p in sources}
    build = root / '.build' / 'c11'
    program = build / ('ratings.exe' if os.name == 'nt' else 'ratings')
    manifest = build / 'build.json'
    flags = ['-std=c11', '-O2', '-Wall', '-Wextra', '-pedantic-errors']
    expected = dict(language='C11',source_sha256=hashes, platform=sys.platform,
                    machine=platform.machine(), flags=flags)
    requested = os.environ.get('CC')
    if program.is_file() and os.access(program, os.X_OK) and manifest.is_file():
        try:
            info = json.loads(manifest.read_text(encoding='utf8'))
        except (ValueError, OSError):
            info = {}
        if (isinstance(info, dict) and all(info.get(k) == v for k,v in expected.items())
                and info.get('binary_sha256') == digest(program)
                and info.get('compiler_version') and info.get('compiler')
                and (not requested or shutil.which(requested) == info['compiler'])):
            return program, info

    print('未找到匹配当前源码的本机构建，重新编译 C11 数据结构程序')
    compiler = (shutil.which(requested) if requested else
                shutil.which('cc') or shutil.which('clang') or shutil.which('gcc'))
    if not compiler:
        raise RuntimeError('未找到可用的 C11 编译器，请检查 CC 或 PATH。已停止，未运行旧程序。')
    build.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build) as temp:
        candidate = Path(temp) / program.name
        units = [str(p) for p in sources if p.suffix=='.c']
        subprocess.run([compiler, *flags, *units, '-o', str(candidate)], check=True)
        if {p.name:digest(p) for p in sources} != hashes:
            raise RuntimeError('编译期间源码已变化，请重新运行')
        version = subprocess.check_output([compiler,'--version'],text=True).splitlines()[0]
        info = dict(expected, compiler=compiler, compiler_version=version, binary_sha256=digest(candidate))
        candidate.replace(program)
        manifest.write_text(json.dumps(info, indent=2), encoding='utf8')
    return program, info


def baseline(program, info, destination, *, use_sql=False):
    import charts
    import model
    with staged_output(destination) as work:
        data, out = work/'data', work/'results'
        prepare(work)
        subprocess.run([str(program)], cwd=work, check=True)
        for path in (out/'bench.csv',data/'c_top.csv'):
            if not path.is_file() or not path.stat().st_size:
                raise RuntimeError(f'C11 输出缺失或为空 {path.name}')
        model.baseline(data,out,use_sql=use_sql,require_reference=True)
        charts.main(out)
        (out/'build.json').write_text(json.dumps(info,indent=2),encoding='utf8')
        data.rename(out/'data')
        # 原网页保留历史结果。新网页只引用本批次目录内的摘要和图表。
        charts.copy_page(out)
        record = dict(dataset_sha256=SHA,build=info,sql=use_sql,
                      outputs={p.relative_to(out).as_posix():digest(p)
                               for p in sorted(out.rglob('*')) if p.is_file()})
        (out/'run.json').write_text(json.dumps(record, indent=2),encoding='utf8')
    print('PASS',destination)


def main():
    parser = argparse.ArgumentParser(description='电影评分检索与推荐实验')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--console', choices=('array','hash','sorted','indexed'),
                      help='在临时数据副本上运行 C11 的 get、filter、set、top 命令')
    mode.add_argument('--structures', action='store_true', help='只运行 C11 四结构实验及热门榜校验')
    mode.add_argument('--stage2', action='store_true', help='单独运行四结构、五模型与 ub 复核（复用旧方案时保持四模型）')
    mode.add_argument('--stage3', action='store_true', help='复核第二阶段批次和交互，默认使用内存 SQLite')
    parser.add_argument('--sql', action='store_true', help='基线或第三阶段使用 SQL Server')
    parser.add_argument('--output', type=Path, help='新输出目录，省略时在 runs 下创建独立批次')
    parser.add_argument('--input', type=Path, help='--stage2 复用已有批次的冻结参数，--stage3 复核指定批次')
    parser.add_argument('--task', choices=('database','console','browser'),action='append',
                        help='第三阶段可重复选择任务，默认全部执行')
    args = parser.parse_args()
    if (args.stage2 or args.structures or args.console) and args.sql:
        parser.error('--console、--structures 或 --stage2 不能与 --sql 同时使用')
    if args.console and args.output:
        parser.error('--console 不产生实验结果，不能配合 --output')
    if args.input and not (args.stage2 or args.stage3):
        parser.error('--input 仅适用于 --stage2 或 --stage3')
    if args.task and not args.stage3:
        parser.error('--task 仅适用于 --stage3')
    if args.sql and args.task and 'database' not in args.task:
        parser.error('--sql 需要 database 任务')
    label = ('stage3' if args.stage3 else 'stage2' if args.stage2 else
             'c11' if args.structures else 'baseline')
    output = unused_path(args.output or new_output(label)) if not args.console else None
    if args.stage3:
        import stage3
        stage3.run(output,use_sql=args.sql,source=args.input,tasks=args.task)
        return
    program, info = executable(ROOT)
    subprocess.run([str(program), '--selftest'], cwd=ROOT, check=True)
    if args.console:
        # 直接使用解压后的评分副本，不要求用户先运行会更新基线结果的完整实验。
        with tempfile.TemporaryDirectory() as tmp:
            prepare(Path(tmp), offline=True)
            subprocess.run([str(program),args.console],cwd=tmp,check=True)
        return
    if args.stage2 or args.structures:
        import stage2
        stage2.run(program, info, output, structures_only=args.structures, frozen_from=args.input)
    else:
        baseline(program,info,output,use_sql=args.sql)


if __name__ == '__main__':
    main()
