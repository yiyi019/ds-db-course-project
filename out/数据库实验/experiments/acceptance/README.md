# Q · 集成验收

在 `out/数据库实验` 目录运行。环境、数据和整套命令见[实验总览](../README.md)。先看[本次结果](../../runs/sql_20261231/lab/Q/)、[检查记录](../../runs/sql_20261231/lab/Q/checks.json)和[输入与运行参数](../../runs/sql_20261231/lab/Q/run.json)。

## 如何复现

先用构造数据检查流程，或运行完整实验。下列两条命令会自动处理该任务的前置依赖，并另建输出目录。

```sh
python3 -B experiments/suite.py --mode smoke --through Q
python3 -B experiments/suite.py --mode full --through Q
```

已有配套输入时，可单独执行下面的命令。每次使用新的输出目录。

```sh
python3 -B experiments/acceptance/run.py --mode full --input runs/p0_20261230/lab/M1 --input runs/p0_20261230/lab/M2 --input runs/p0_20261230/lab/C1 --input runs/p0_20261230/lab/C2 --input runs/p0_20261230/lab/F1 --input runs/p0_20261230/lab/D1 --input runs/p0_20261230/lab/D2 --input runs/sql_20261231/lab/W --output runs/demo_Q
```

## 怎样看结果

[本次汇总](../../runs/sql_20261231/lab/Q/summary.csv)核对 8 份输入，共核对 1,258 组计时、指标和来源记录，8 份被改动的临时副本均遭拒绝。另核对正式批次 124 份、历史批次 55 份产物及浏览器 91 个条件榜。`installed_snapshot_matches=true` 表示网页所用快照与所验 W 字节一致。`windows=PASS` 表示完整模式已离线复核[五模型 Windows 实测](../../../../docs/sqlserver_evidence_20261231/README.md)，`windows_live_run=false` 表示本次未连接真机。smoke 模式明确跳过。P0、P1 的旧检查表仍反映当时状态。

复核包括 15 份输入摘要、40 组数据库结果、SQL 04 六份 XML、SQL 05 预热后的 80 组统计、SQL 06 两个会话的读值与回滚，以及 SQL 07 对 F1 用例 2 的两套榜单。另验四模型历史摘要。用 `python3 -B -m unittest discover -s tests -p test_windows.py -v` 检查缺件和篡改能否被拒绝。

接收 W 以及与之完全匹配的七个批次。按各模块的原始计时复算中位数，按两组模型逐人明细复算所有全体用户汇总的命中数、补位、服务人数和召回率。逐份篡改临时副本，要求摘要检查拒绝。`raw.csv` 每个模块一行，`summary.csv` 的 `recomputed` 同时含核对过的 W 来源条数。

full 另检查正式清单，通过本机已安装的 Node、Playwright 和 Chrome 离线打开本次 W 快照。浏览器对照 F1 每组结果、扫描数和 Python 的访客推荐，检查移动端、键盘与数据缺失。`previews/` 为实跑截图。`installed_snapshot_matches` 仅表示现有网页与本次导出字节相同，更换来源批次后此项可能为 false。

默认回归应先单独执行。可用 `T1_LAB_REGRESSION` 指向本次无跳过的 unittest 文本日志，以便同时归档。可选的本地 Word 导读核对另算，不以本模块替代。
