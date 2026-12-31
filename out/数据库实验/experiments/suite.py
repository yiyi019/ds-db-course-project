"""Local single-process driver. Each module publishes to a fresh directory."""
import argparse
import shlex
from pathlib import Path
import subprocess
import sys

import labcore as lab

MEASURED=("M1","M2","C1","C2","F1","D1","D2")
UPSTREAM={"M2":("M1",),"C2":("C1",),"W":MEASURED,"Q":(*MEASURED,"W")}


def replay_commands(folder, *, historical=False):
    """按任务和上游清单定位依赖，生成从数据库实验目录运行的命令，不执行清单里的文本。"""
    commands={}
    for task in (*MEASURED,"W","Q"):
        meta=lab.verify(folder/task,task,"full")
        upstream={name:folder/name for name in UPSTREAM.get(task,())}
        lab.require(set(meta["inputs"])==set(upstream),task+" 上游集合不匹配")
        for name,path in upstream.items():
            entry=meta["inputs"][name]
            lab.require(entry["sha"]==lab.sha(path/"manifest.json"),task+" 上游摘要不匹配")
            if not historical:
                lab.require(entry["path"]==lab.input_path(path),task+" 复现路径不匹配")
        args=lab.command_args(task,"full",upstream)
        if not historical:
            lab.require(meta["argv"]==args and shlex.split(meta["command"])==args,
                        task+" 复现命令不匹配")
        commands[task]=shlex.join(args)
    return commands


def execute(task,mode,outputs,temporary=None):
    if task in outputs:
        return outputs[task]
    target=Path(temporary)/task if temporary else lab.prepare.new_output("upgrade_"+task)
    cmd=[sys.executable,"-B",str(lab.EXP/lab.MODULES[task]/"run.py"),
         "--mode",mode,"--output",str(target)]
    for parent in UPSTREAM.get(task,()):
        cmd.extend(["--input",str(execute(parent,mode,outputs,temporary))])
    result=subprocess.run(cmd,cwd=lab.ROOT,text=True,capture_output=bool(temporary))
    if result.returncode:
        raise RuntimeError(f"{task} failed\n{result.stdout or ''}\n{result.stderr or ''}")
    lab.verify(target,task,mode)
    outputs[task]=target
    return target


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=("smoke","full"),default="smoke")
    parser.add_argument("--through",choices=(*MEASURED,"W","Q"),default="Q")
    parser.add_argument("--output",type=Path,help="新建实验室目录，子目录按任务编号命名")
    args=parser.parse_args()
    if args.output is not None:
        args.output.mkdir(parents=True,exist_ok=False)
        print("实验室目录",args.output,flush=True)
    execute(args.through,args.mode,{},args.output)
