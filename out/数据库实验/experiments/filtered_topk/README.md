# F1 · 条件热门榜

在 `out/数据库实验` 目录运行。环境、数据和整套命令见[实验总览](../README.md)。先看[本次结果](../../runs/p0_20261230/lab/F1/)、[检查记录](../../runs/p0_20261230/lab/F1/checks.json)和[输入与运行参数](../../runs/p0_20261230/lab/F1/run.json)。

## 如何复现

先用构造数据检查流程，或运行完整实验。下列两条命令会自动处理该任务的前置依赖，并另建输出目录。

```sh
python3 -B experiments/suite.py --mode smoke --through F1
python3 -B experiments/suite.py --mode full --through F1
```

## 怎样看结果

先从 [cases.csv](../../runs/p0_20261230/lab/F1/cases.csv) 找到同一用户和 K、筛选强度不同的场景。比较提前停止时检查的电影数量，再看能否抵消维护预排顺序的成本。完整运行覆盖 91 个场景、4,550 次对照。浏览器在 [Q 验收](../../runs/sql_20261231/lab/Q/checks.json)中再核对这 91 个场景。

按全量评分统计票数和人数，原编号各自计票。最低人数含全部评分，票数只计 4、5 分。年份 0 表示不限，缺失日期只允许在不限时进入。题材按 u.item 位序映射，掩码为 0 表示不限，否则任一匹配。先应用条件与整组已评禁入，再按高分票数和编号为实体选代表，禁止条件外补位。

`cases.csv` 按目录编号统计 `matched`，按未评实体统计 `eligible`。`rankings.csv` 是逐位期望值。`catalog.json` 存聚合值和演示用户已评实体，不保存评分原表。`raw.csv` 中 `inspected` 为 C 检查的目录项，非评分扫描次数。scan 每次另扫全部评分，heap 预聚合后过滤，early 按预排顺序找够 K 个为止。计时含结果校验和，scan 每轮重复 5 次，另两种重复 100 次，CSV 写单次均值。`setup.json` 单列建立及跨阈值改分的维护成本。SQLite 使用内存副本，`plans.json` 保留查询计划。

[Windows 实测](../../../../docs/sqlserver_evidence_20261231/07_filtered_topk_raw.txt)仅覆盖用例 2，用户 1 从 1995 年起取前十，加 IX_candidates 前后的名次、电影编号和票数均吻合。每版各测一次，不据此推断普遍加速。若要复跑，请在隔离的九表实验库新会话先运行本批 `film_map.sql`，再在同一连接中运行 [07_filtered_topk.sql](../../sql/07_filtered_topk.sql)。按用例改脚本变量，在原始状态对照名次。脚本以临时表计算，不对正式评分执行编辑。
