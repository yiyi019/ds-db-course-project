"""只读复核两个 Windows 留档。在 W 和 Q 中校验同一份输入，不连接 SQL Server。"""
from collections import Counter, defaultdict
import re
from statistics import quantiles
from xml.etree import ElementTree as ET

import labcore as lab
from labcore import require

RECORD = lab.SQL_RECORD.parent / "sqlserver_evidence_20261231"
HISTORY_SHA = "1b4c950de4b8c0bd7b65dfaa5cbae43b84c8a7ba6e6c1affbaadb840bf0fb63a"
# 只对交付的 12 个文件按相对路径和原始字节计算。忽略系统缓存等额外文件。
FILES = ("README.md", "summary.json", "04_latest_index_5m_plans.txt", "05_index_rw_raw.txt",
         "06_transactions_raw.txt", "06_transactions_results.json", "run_06_transactions.py",
         "07_filtered_topk_raw.txt", "stage3_5m/batches.csv", "stage3_5m/database.json",
         "stage3_5m/clean.json", "stage3_5m/run.json")
RECORD_SHA = "e21792be2f15adc980c64b8340e4d87d937d80c15643ebefcb669a21566817b9"


def batches(folder, db):
    stage = lab.CURRENT / "stage2"
    run = lab.load(folder/"run.json")
    require(run["status"] == run["tasks"]["database"]["status"] == "PASS"
            and run["dataset_sha256"] == lab.prepare.SHA
            and run["source"] == lab.input_path(stage)
            and lab.load(folder/"clean.json") == lab.load(stage/"clean.json"), "Windows 五模型来源不符")
    files = set(lab.load(stage/"run.json")["output_sha256"]) | {"run.json"}
    require(run["inputs"] == {f: lab.sha(stage/f) for f in files}, "Windows 输入摘要不符")
    require(db == lab.load(folder/"database.json") and db["engine"] == "SQL Server"
            and db["schema_version"] == 3 and db["rounds"] == 2 and db["latest_itemcf_checked"]
            and db["entity_filter_checked"] and db["forbidden_seen"] == 0, "数据库回读不符")
    constraints = dict.fromkeys(("duplicate","range","foreign_key","age","gender","timestamp"), "23000")
    require(db["constraints"] == dict(constraints, update_and_rollback=True), "约束或回滚不符")

    def groups(rows):
        # 保留每个批次内的五模型对应关系。仅忽略两个引擎各自生成的编号和行序。
        runs = defaultdict(list)
        for row in rows:
            runs[int(row["run_id"])].append(tuple(sorted((k,v) for k,v in row.items() if k != "run_id")))
        return Counter(tuple(sorted(group)) for group in runs.values())

    rows = lab.read(folder/"batches.csv")
    require(groups(rows) == groups(lab.read(lab.CURRENT/"stage3/batches.csv")), "两引擎批次明细不符")
    seeds = {int(r["run_id"]): (r["split_id"],r["profile"]) for r in rows}
    require(len(seeds) == db["batches"] == 8 and len(rows) == db["model_results"] == 40 and
            sum(int(r["recommendations"]) for r in rows) == db["readback_rows"] ==
            db["scores_recomputed"] * db["rounds"] == 377200, "五模型规模不符")
    return seeds


def plans(lines, summary, seed):
    """04 的最新批次查找算子与整张临时表的逻辑读分开核对。"""
    entries = summary["plans"]
    xml = [i for i,line in enumerate(lines) if line.startswith("<ShowPlanXML")]
    require(len(xml) == len(entries) == summary["showplan_xml_count"] == 6 and
            summary["all_6_xml_complete_and_valid"], "04 计划数量不符")
    paired = {}
    for pos, record in zip(xml, entries):
        scale, idx = record["batches"], record["indexed"]
        require(lines[pos-13] == f"{scale} {idx} {seed}", "04 计划来源不符")
        ranks = lines[pos-12:pos-2]
        require(paired.setdefault(scale,ranks) == ranks, "04 加索引前后推荐变化")
        root = ET.fromstring(lines[pos])
        reads = 0
        operations = []
        for op in root.findall(".//{*}RelOp"):
            obj = op.find("{*}IndexScan/{*}Object")
            if obj is None or obj.get("Table") != "[#BatchRecs]":
                continue
            counter = op.find("{*}RunTimeInformation/{*}RunTimeCountersPerThread")
            reads += int(counter.get("ActualLogicalReads"))
            operations.append((op.get("PhysicalOp"), int(counter.get("ActualRowsRead")), obj.get("Index")))
        first = record["access_operators"][0]
        require(operations[0] == (first["physical_op"],first["actual_rows_read"],first["index"]) and
                (operations[0] == ("Index Seek",1,"[IX_latest]") if idx else
                 operations[0][0].endswith("Scan") and operations[0][1] == 37711)
                and reads == record["io"]["#BatchRecs"]["logical_reads"], "04 实际计划与汇总不符")
    require([(p["batches"],p["indexed"]) for p in entries] ==
            [(n,v) for n in (1,10,100) for v in (0,1)], "04 规模或索引分组不符")
    return [dict(batches=p["batches"], before=p["io"]["#BatchRecs"]["logical_reads"],
                 after=q["io"]["#BatchRecs"]["logical_reads"],
                 scan=p["access_operators"][0]["actual_rows_read"],
                 seek=q["access_operators"][0]["actual_rows_read"])
            for p,q in zip(entries[::2],entries[1::2])]


def benchmark(lines, summary, seed):
    """从指定语言版本的 sqlcmd 输出复算 SQL 05 的 80 组统计，预热轮除外。"""
    info = summary["seed_info"]
    require(info == dict(seed_run=seed, users_in_batch=943, model_count=5, k=10, seed_rows=47150)
            and lines[0] == f"{seed} 943 5 10 47150", "05 种子批不符")
    samples = defaultdict(dict)
    legs = []
    scenarios = ("r_movie50", "b_u1", "b_u2", "b_u999")
    for i,line in enumerate(lines):
        if re.fullmatch(r"\d+ [01] 471050", line):
            trial, variant, base = map(int,line.split())
            legs.append((trial,variant))
            queries = iter(scenarios)
        elif line.startswith(("表“#R_", "表“#B_")):
            key = next(queries)
            scans, reads = re.search(r"扫描计数 (\d+)，逻辑读取次数 (\d+)",line).groups()
            cpu, elapsed = re.search(r"CPU 时间 = (\d+) 毫秒，占用时间 = (\d+) 毫秒",lines[i+3]).groups()
            for field,value in dict(scans=scans,logical_reads=reads,cpu_ms=cpu,elapsed_ms=elapsed).items():
                samples["reads",key,variant,field][trial] = int(value)
        elif re.match(r"\d+ [01] (insert|delete|update|append) ",line):
            t,v,op,count,statement,commit,pages,index,build = line.split()
            require(int(count) == summary["writes"][op]["indexed_"+v]["rows_written"]
                    == (47150 if op == "append" else 500), "05 写入规模不符")
            for field,value in dict(statement_us=statement,commit_us=commit,allocated_pages=pages,
                                    index_pages=index,build_us=build,
                                    total_with_commit_us=int(statement)+int(commit)).items():
                samples["writes",op,int(v),field][int(t)] = int(value)
    require(len(samples) == 80 and base == summary["rows_before_per_leg"] and
            legs == [(i,(i+j)%2) for i in range(11) for j in range(2)], "05 预热或交替轮次不符")
    for (group,key,variant,field),values in samples.items():
        require(set(values) == set(range(11)), "05 缺少测量轮次")
        series = [values[t] for t in range(1,11)]
        lo,med,hi = quantiles(series,n=4,method="inclusive")
        require(summary[group][key][f"indexed_{variant}"][field] ==
                dict(n=10,median=med,q25=lo,q75=hi,iqr=hi-lo,min=min(series),max=max(series)),
                f"05 {key} {field} 复算不符")
    def pair(section, key, field, divisor=1):
        return [summary[section][key][f"indexed_{v}"][field]["median"]/divisor for v in (0,1)]
    return dict(trials=10, seed_rows=info["seed_rows"], rows_before=base,
                reads={k:pair("reads",k,"logical_reads") for k in scenarios},
                writes={k:pair("writes",k,"total_with_commit_us",1000) for k in summary["writes"]})


def transactions(record, summary):
    b = record["blocks"]
    sessions = b["block_0"]
    require(record["status"] == "PASS" and record["checks"] == summary["checks"] and
            all(record["checks"].values()) and len({s["session_id"] for s in sessions.values()}) == 2
            and all(s["tempdb_rcsi"] == s["is_read_committed_snapshot_on"] == 0 for s in sessions.values())
            and b["block_4"]["after_b_write_r"] == 5 and b["block_5"]["conditional_update_b"] ==
            dict(rowcount_affected=0,preserved_r=4), "06 双会话或冲突检测不符")
    for step,action,r,v in zip(b["blocks_6_8"],("ROLLBACK","COMMIT"),(3,5),(1,2),strict=True):
        require(step["action"] == action and step["block7_b_during"]["err"] == 1222
                and step["block7_b_after"]["s_row"] == dict(r=r,votes=v), "06 读写隔离不符")
    faults = b["blocks_9_10"]
    for step,i in zip(faults,(1,2,3),strict=True):
        require(step["stop_after_inserts"] == i and step["block7_b_during"]["err"] == 1222 and
                step["block10_a"] == dict(caught_err=2627,tx=0,b2_rows=0,m2_rows=0,d2_rows=0) and
                step["block7_b_after_rollback"]["d_rows"] ==
                [dict(b=1,pos=1,m=10),dict(b=1,pos=2,m=20)], "06 失败后存在残留")
    require(b["block_11"]["block7_b_during_uncommitted"]["err"] == 1222 and
            b["block_11"]["block7_b_after_commit"]["d_rows"] == b["block_12"]["session_a_select"]
            == b["block_12"]["session_b_select"] == [dict(b=2,pos=1,m=20),dict(b=2,pos=2,m=10)]
            and all(v["remaining"] == 0 for v in b["block_13"].values()), "06 提交或会话清理不符")
    return dict(faults=len(faults), lock=1222, conflict=2627)


def filtered(lines, summary, f1):
    rows = [tuple(map(int,s.split())) for s in lines if re.fullmatch(r"\d+ \d+ \d+ \d+",s)]
    expected = [(int(r["rank"]),int(r["movie"]),int(r["votes"]))
                for r in lab.read(f1/"rankings.csv") if r["case"]=="2"]
    require(len(expected) == 10 and rows == [(v,*r) for v in (0,1) for r in expected] and
            expected == [(r["rank"],r["movie_id"],r["votes"]) for r in summary["top10"]],
            "07 两版榜单与 F1 用例 2 不符")
    return [[m,v] for _,m,v in expected]


def verify(f1, root=RECORD):
    for name in FILES:
        p = root/name
        require(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root.resolve()),
                "Windows 留档缺失或路径异常 "+name)
    require(lab.key({name:lab.sha(root/name) for name in FILES}) == RECORD_SHA, "Windows 留档摘要不符")
    require(lab.sha(lab.SQL_RECORD/"summary.json") == HISTORY_SHA, "四模型历史留档摘要不符")
    summary = lab.load(root/"summary.json")
    require(summary["run_date"] == "2026-12-31" and summary["overall_status"] == "PASS" and
            all(v["status"]=="PASS" for k,v in summary.items() if k.startswith("step")), "真机测试状态异常")
    db = summary["step1_stage3_5m"]["database"]
    seeds = batches(root/"stage3_5m",db)
    def raw(name):
        return (root/name).read_text(encoding="utf-8-sig").splitlines()
    rows = plans(raw("04_latest_index_5m_plans.txt"),summary["step5_04_latest_index_plans"],max(seeds))
    stats = benchmark(raw("05_index_rw_raw.txt"),summary["step2_05_index_rw"],
                      max(k for k,v in seeds.items() if v == ("ua","fixed10")))
    tx = transactions(lab.load(root/"06_transactions_results.json"),summary["step4_06_transactions"])
    top = filtered(raw("07_filtered_topk_raw.txt"),summary["step3_07_filtered_topk"],f1)
    return dict(date=summary["run_date"],engine=summary["environment"]["engine"],database=db,
                plans=rows, benchmark=stats, tx=tx, case2=top, digest=RECORD_SHA)


def historical():
    report = lab.load(lab.SQL_RECORD/"summary.json")
    require(report["dataset_sha256"] == lab.prepare.SHA and report["stage3_sql"]["forbidden_seen"] == 0,
            "四模型历史来源不符")
    keys = ("engine","date","index_03","index_04","index_04_plan_capture")
    return dict(readback=report["stage3_sql"]["readback_rows"], **{k:report[k] for k in keys})
