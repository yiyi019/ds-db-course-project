# SQL Server 五模型实测验收证据包（2026-12-31）

本目录保存 Windows SQL Server 真机环境下的五模型阶段三数据库验收、D1 索引读写实测、F1 条件热门榜对照、D2 双会话并发与故障回滚实测，以及无截断 `ShowPlanXML` 执行计划采集结果。全部测试均在全新独立临时库 `T1_MovieLab_FiveModel` 中完成，确认落盘后已删除该临时库，未改动任何源码、已有实验数据或已有数据库。

## 测试环境（已脱敏）

- **数据库引擎**：Microsoft SQL Server 2025 (RTM) - 17.0.1000.7 (X64) Express Edition (64-bit)
- **客户端工具**：`sqlcmd` 17.0.1000.7 NT / ODBC Driver 18 for SQL Server (64-bit)
- **Python 环境**：Python 3.14.2、`pyodbc` 5.5.0、`numpy` 2.4.1
- **隔离状态**：临时库 `T1_MovieLab_FiveModel` 测试完毕已删除；全部产物已做脱敏检查（不含账号名、主机名、本机绝对路径、原始评分 CSV 或数据库文件）。

## 5 项实测结果总览（全部 PASS）

### 1. 五模型 SQL Server 入库、约束校验与 377,200 行回读（`stage3_5m/`）
- `engine = "SQL Server"`、`schema_version = 3`、`rounds = 2`、`batches = 8`、`model_results = 40`
- `readback_rows = 377,200`、`forbidden_seen = 0`、`scores_recomputed = 188,600`、`entity_filter_checked = true`
- 6 项约束（`duplicate`、`range`、`foreign_key`、`age`、`gender`、`timestamp`）均以 SQLSTATE `23000` 拒绝，且 `update_and_rollback = true`

### 2. D1 · 五模型索引读写实测（`05_index_rw_raw.txt`）
- 退出码 `0`，五模型种子批 `seed_rows = 47,150`（943 用户 × 5 模型 × Top-10），历史基线 `471,050` 行。
- **读性能（`trial = 1..10` 中位数，剔除 `trial = 0` 预热）**：
  - `#R`（`m=50`）：无索引 `223` 逻辑读（5.0 ms） -> 加 `IX_movie` `3` 逻辑读（0.0 ms）
  - `#B`（`u=1` 仅首批）：无索引 `1,958` 逻辑读（34.5 ms） -> 加 `IX_latest` `6` 逻辑读（0.0 ms）
  - `#B`（`u=2` 末批）：无索引 `173.5` 逻辑读（3.0 ms） -> 加 `IX_latest` `6` 逻辑读（0.0 ms）
  - `#B`（`u=999` 缺失）：无索引 `1,990` 逻辑读（32.0 ms） -> 加 `IX_latest` `3` 逻辑读（0.0 ms）
- **写代价（`trial = 1..10` 含提交总耗时中位数 / IQR）与空间**：
  - `insert`（500 行）：`1,484.5 µs`（IQR `1,527.5`） -> `7,238.5 µs`（IQR `1,137.25`），`IX_movie` 占 `287` 页，建索引中位 `76,648 µs`
  - `update`（500 行）：`6,277.0 µs`（IQR `7,839.0`） -> `8,645.0 µs`（IQR `9,151.0`）
  - `delete`（500 行）：`5,229.0 µs`（IQR `6,253.75`） -> `6,601.0 µs`（IQR `8,060.75`）
  - `append`（47,150 行）：`390,632.0 µs`（IQR `12,320.75`） -> `692,545.5 µs`（IQR `20,264.0`），`IX_latest` 占 `3,493` 页，建索引中位 `1,367,802 µs`

### 3. F1 · 条件热门榜 SQL Server 对照（`07_filtered_topk_raw.txt`）
- 无索引与加 `IX_candidates` 两版结果完全一致，精确匹配 F1 Case 2 前十：
  `#286(298), #313(284), #300(252), #288(246), #302(239), #275(208), #294(197), #276(190), #475(180), #515(168)`
- `STATISTICS IO / TIME`：
  - 无索引：`#F` 逻辑读 `9`，`#Seen` 逻辑读 `2`，`#Answers` 逻辑读 `21`；编译 `94/100 ms`，执行 CPU `0 ms` / 占用 `3 ms`
  - 加 `IX_candidates`：`#F` 逻辑读 `8`，`#Seen` 逻辑读 `2`，`#Answers` 逻辑读 `20`；编译 `6/6 ms`，执行 CPU `0 ms` / 占用 `2 ms`

### 4. D2 · 双会话并发与故障回滚（`run_06_transactions.py`、`06_transactions_results.json`、`06_transactions_raw.txt`）
- 使用独立 `pyodbc` 双会话（A / B）与全局临时表前缀 `T1Tx_20261231`，实测 `is_read_committed_snapshot_on = 0`、`tempdb_rcsi = 0`（锁式 READ COMMITTED）。
- 块 2～4 复现盲覆盖（`overwritten = 1, r = 5`）并复位；块 5 条件更新 `WHERE u=1 AND r=3` 精确检出冲突（`@@ROWCOUNT = 0`，保留 `r = 4`）。
- 块 6～8 两轮（A 先 `ROLLBACK` 后 `COMMIT`）：事务中 B 执行块 7 均触发锁超时 `1222`（约 `1,019 ms`、`1,003 ms`），无脏读；事务结束后分别读到 `r=3, votes=1` 与 `r=5, votes=2`。
- 块 9～10 分 3 轮停在第 1、2、3 条 INSERT 后由 B 执行块 7，均触发 `1222` 未见半批次；A 注入主键冲突 `2627` 后完整回滚，残留 `b=2` 行为 `0`，B 随后读到干净的 `b=1`。
- 块 11～13 A 完整提交 `b=2` 后 B 立即看到 `[(2,1,20), (2,2,10)]`；双会话并发开事务读 `b=2` 互不阻塞，提交后两会话 `@@TRANCOUNT = 0`，全局临时表自动释放。

### 5. 无截断实际执行计划 XML（`04_latest_index_5m_plans.txt`）
- 使用 `sqlcmd -y 0 -w 65535 -f 65001`（不加 `-W`）采集五模型 1 轮（每批 `47,150` 行，规模 1 / 10 / 100 批共 6 组）。
- 正则与 `xml.etree.ElementTree` 核验包含 **6 份完整闭合、可正常解析的 `<ShowPlanXML>`**（每份约 `14.1–14.6 KB`）：
  - 无索引（`idx=0`）：查找最新 `run_id` 使用 `BACKWARD` 方向的 `Index Scan`（`UQ`）或 `Clustered Index Scan`（`PK`），每次读取 `37,711` 行，`#BatchRecs` 逻辑读 `189 / 249 / 195`；单批写回耗时 `459,511 / 318,744 / 340,889 µs`。
  - 加 `IX_latest`（`idx=1`）：切换为 `FORWARD` 方向的 `Index Seek(IX_latest)`，仅读 `1` 行（`ActualRowsRead = 1`），`#BatchRecs` 总逻辑读降至 `5 / 6 / 8`；建索引耗时 `49,400 / 741,256 / 16,529,732 µs`，单批写回耗时 `579,009 / 797,585 / 822,947 µs`。

## 目录清单

- `summary.json`：5 项实测结构化汇总与通过状态
- `README.md`：本说明文档
- `stage3_5m/`：`database.json`、`batches.csv`、`clean.json`、`run.json`（已脱敏）
- `05_index_rw_raw.txt`：`sql/05_index_rw.sql` 原始输出
- `07_filtered_topk_raw.txt`：`film_map.sql + sql/07_filtered_topk.sql` 同会话原始输出
- `run_06_transactions.py`、`06_transactions_results.json`、`06_transactions_raw.txt`：D2 双会话并发脚本、结构化结果与可读日志
- `04_latest_index_5m_plans.txt`：`sql/04_latest_index.sql` 五模型无截断 6 份 `ShowPlanXML` 原始输出
