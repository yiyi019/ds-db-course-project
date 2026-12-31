"""Local, additive experiment runs. No network access or latest-directory lookup."""
import argparse
import csv
import hashlib
import json
import os
import platform
import shlex
import shutil
import sqlite3
import statistics
import subprocess
import sys
import zipfile
from pathlib import Path
from time import perf_counter

EXP = Path(__file__).resolve().parent
ROOT = EXP.parent
sys.path.insert(0, str(ROOT / "src"))
import prepare

CURRENT = prepare.FIVE_BATCH
HISTORICAL = prepare.DEFAULT_BATCH
BASELINE = HISTORICAL/"baseline"
LAB_RELEASE = ROOT/"runs"/"p0_20261230"
WEB_SNAPSHOT = ROOT/"web"/"lab"/"current_snapshot.js"
SQL_RECORD = ROOT.parents[1] / "docs/sqlserver_evidence_20261227"
FLAGS = ["-O2", "-std=c11", "-Wall", "-Wextra", "-pedantic-errors"]
MODULES = dict(C1="dynamic_c", C2="topk_c", F1="filtered_topk", M1="evaluation",
               M2="alternatives", D1="db_index", D2="db_tx", W="lab_export", Q="acceptance")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(p):
    with Path(p).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def source_sha(path):
    """只对源码统一 CRLF，清单、数据和实验产物仍由 sha 按字节核对。"""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def input_path(folder):
    # 复现命令从数据库实验目录运行，保留嵌套目录与同名输入的区别。
    folder = Path(folder).resolve()
    try:
        return Path(os.path.relpath(folder,ROOT)).as_posix()
    except ValueError:  # Windows 跨盘符无法构造相对路径
        return folder.as_posix()


def command_args(task,mode,inputs):
    args = ["python3","-B",f"experiments/{MODULES[task]}/run.py","--mode",mode]
    for folder in inputs.values():
        args.extend(["--input",input_path(folder)])
    return args


def key(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def dump(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                          encoding="utf8")


def load(path):
    return json.loads(Path(path).read_bytes())


def save(path, rows):
    require(len(rows), f"empty table {path.name}")
    with path.open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def data():
    path = next((d/"ml-100k.zip" for d in (ROOT, ROOT.parents[1])
                 if (d/"ml-100k.zip").is_file()), None)
    require(path and sha(path) == prepare.SHA, "需要本地官方 ml-100k.zip，或原包摘要不符")
    with zipfile.ZipFile(path) as z:
        files = {}
        for name in ("u.data", "ua.base", "ua.test", "ub.base", "ub.test"):
            files[name] = [tuple(map(int, s.split())) for s in z.read("ml-100k/"+name).splitlines()]
        movies = [s.split("|") for s in z.read("ml-100k/u.item").decode("latin1").splitlines()]
        require(prepare.movie_aliases(movies) == prepare.MOVIE_ALIASES, "影片实体映射变化")
        files["items"] = movies
    return files


def compile_c(work, name):
    binary = work / ("bench.exe" if os.name == "nt" else "bench")
    cc = os.getenv("CC", "cc")
    subprocess.run([cc, *FLAGS, str(EXP/name), "-o", str(binary), "-lm"], check=True)
    return binary


def summarize(rows, by, values):
    groups = {}
    for row in rows:
        groups.setdefault(tuple(row[k] for k in by), []).append(row)
    out = []
    for group, rr in groups.items():
        stats = dict(zip(by, group), trials=len(rr))
        for col in values:
            nums = [float(r[col]) for r in rr]
            q = statistics.quantiles(nums, n=4, method="inclusive") if len(nums)>1 else [0]*3
            stats[col] = statistics.median(nums)
            stats[col+"_iqr"] = q[2]-q[0]
        out.append(stats)
    return out


def verify(path, task=None, mode=None):
    folder = Path(path).resolve()
    entries = load(folder/"manifest.json")
    required = {"run.json", "checks.json", "summary.csv", "raw.csv"}
    files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    require(required <= entries.keys() and files == set(entries) | {"manifest.json"}, "清单缺项或多余文件")
    for rel, digest in entries.items():
        p = folder/rel
        require(not p.is_symlink() and p.resolve().is_relative_to(folder) and sha(p)==digest, rel)
    meta = load(folder/"run.json")
    require(meta["status"] == "PASS" and (task is None or meta["task"] == task)
            and (mode is None or meta["mode"] == mode), "任务类型、模式或状态不匹配")
    return meta


def sources(task):
    names = [task] + {"M2":["M1"], "C2":["C1"], "D2":["D1"]}.get(task, [])
    paths = [Path(__file__), *list((ROOT/"src").glob("*.py"))]
    for t in names:
        paths.extend(p for p in (EXP/MODULES[t]).rglob("*") if p.suffix in (".c",".h",".py",".sql"))
    if task in ("C1","F1"):
        paths.append(EXP/"topk_c/selection.h")
    for code,pattern in {"D1":"05_*","D2":"06_*","F1":"07_*"}.items():
        if task==code:
            paths.extend((ROOT/"sql").glob(pattern))
    if task=="W":
        paths.extend(p for p in (ROOT/"web/lab").glob("*") if p.suffix in (".js",".html",".css") and p.name not in ("snapshot.js",WEB_SNAPSHOT.name))
    return {p.relative_to(ROOT).as_posix():source_sha(p) for p in sorted(paths)}


def run(task, fn):
    parser = argparse.ArgumentParser(description=fn.__doc__)
    parser.add_argument("--mode", choices=["smoke","full"], default="smoke")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--input", type=Path, action="append", default=[])
    a = parser.parse_args()
    target = a.output or prepare.new_output("upgrade_"+task)
    inputs = {}
    for p in a.input:
        code = verify(p, mode=a.mode)["task"]
        require(code not in inputs, "重复输入 "+code)
        inputs[code] = p.resolve()
    a.inputs = inputs
    a.full = a.mode == "full"
    a.trials = 10 if a.full else 2
    a.checks = {}
    start = perf_counter()
    source = sources(task)
    with prepare.staged_output(target) as work:
        out = work/"results"
        params = fn(a, out, work)
        require(source==sources(task), "实验期间源码变化，请另存重跑")
        rev = subprocess.run(["git","rev-parse","HEAD"],cwd=ROOT,capture_output=True,text=True).stdout.strip() if shutil.which("git") else ""
        args = command_args(task,a.mode,inputs)
        meta = dict(task=task, mode=a.mode, status="PASS", git=rev, sources=source,
                    dataset=prepare.SHA if a.full else "fixture", params=params,
                    python=platform.python_version(), machine=platform.machine(), system=platform.system(),
                    sqlite=sqlite3.sqlite_version, inputs={k:dict(name=p.name,path=input_path(p),sha=sha(p/"manifest.json"))
                        for k,p in inputs.items()}, elapsed_s=perf_counter()-start,
                    argv=args, command=shlex.join(args))
        if task in ("C1","C2","F1"):
            meta.update(flags=FLAGS,cc=subprocess.check_output([os.getenv("CC","cc"),"--version"],text=True).splitlines()[0])
        require(a.checks and (out/"raw.csv").is_file() and (out/"summary.csv").is_file(), "结果不完整")
        dump(out/"checks.json", a.checks)
        dump(out/"run.json", meta)
        dump(out/"manifest.json", {p.relative_to(out).as_posix():sha(p)
                                   for p in sorted(out.rglob("*")) if p.is_file()})
        verify(out, task, a.mode)
    print("PASS", task, target, round(perf_counter()-start, 2), "s")
