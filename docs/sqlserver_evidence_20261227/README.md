# SQL Server 真机复核记录（2026-12-27）

这是对 README“SQL Server 真机复核”一节的实测补充：仓库原有的 9 表建模、8 条查询、两组索引对比脚本在本机 SQL Server 上实际跑过一遍。默认展示口径仍是 SQLite 的离线批次；本文件只证明这些 SQL 脚本在真机上可执行，并给出这台机器上的耗时/逻辑读量级。

## 环境与数据

| 项 | 值 |
| --- | --- |
| 数据库引擎 | Microsoft SQL Server 2025 (RTM) 17.0.1000.7 (X64) Developer Edition |
| 系统 | Windows 10 Home China 10.0 (Build 26300) |
| 客户端 | sqlcmd (Client SDK ODBC 180)、ODBC Driver 18 for SQL Server、pyodbc 5.5.0 |
| Python | 3.14.7 (64 位) |
| 实验库 | `T1_MovieLab_Demo`（独立新建，未动其它库） |
| 数据 | 官方 ml-100k.zip，SHA-256 `50d2a982…`（与 prepare.py 中锁定值相同） |

## 复跑命令

```powershell
$env:T1_SERVER = 'localhost'
$env:T1_DB = 'T1_MovieLab_Demo'
python -B src/run.py --sql --output runs/demo_sql
python -B src/run.py --stage3 --sql --task database --output runs/demo_sql_check
sqlcmd -S localhost -E -C -d T1_MovieLab_Demo -i sql/03_index.sql -W -f 65001 -o runs/sql_index_03.txt -b
sqlcmd -S localhost -E -C -d T1_MovieLab_Demo -i sql/04_latest_index.sql -W -f 65001 -o runs/sql_index_04.txt -b
```

`03`、`04` 除第 1 轮外又各重复 2 轮，共 3 轮；下表耗时与逻辑读取中位数。

## 1. 基线：建库、导入、约束

`run.py --sql --output runs/demo_sql` → PASS。日志中的关键输出：

- 6 个约束检查都被数据库拒绝，SQLSTATE `23000`：duplicate（主键）、range（评分范围）、foreign_key、age、gender、timestamp；`update_and_rollback = True`。
- `C11 vs Python PASS 943/943`：两种实现在全部用户上的榜单一致。
- 8 条查询全部执行成功（返回行数依次为 272、1、272、10、92、10、20、2）。

## 2. 真实 SQL Server 写入与回读（`--stage3 --sql`）

`database.json` 的完整副本见同目录 `stage3_database.json`，关键值：

| 项 | 值 |
| --- | ---: |
| engine | SQL Server |
| schema_version | 3 |
| rounds / batches / model_results | 2 / 8 / 32 |
| readback_rows | 301,760 |
| forbidden_seen（训练集泄漏） | 0 |
| scores_recomputed | 150,880 |
| latest_itemcf_checked | true |

与仓库里的 SQLite 版本对比，除 `engine` 外这些数字完全一致。

## 3. `03_index.sql`：单片均分（事务内建索引，跑完回滚）

查询：`SELECT AVG(CAST(rating AS float)) FROM dbo.Ratings WHERE movie_id=50`。

| 轮次 | 无索引 逻辑读 | 建索引后 逻辑读 | 建索引 build_us |
| ---: | ---: | ---: | ---: |
| 1 | 323 | 3 | 59,286 |
| 2 | 323 | 3 | 59,881 |
| 3 | 323 | 3 | 46,535 |
| **中位数** | **323** | **3** | **59,286** |

索引前后查询结果都是 `4.3584905660377355`。逻辑读下降 99.1%。

## 4. `04_latest_index.sql`：最新榜单（临时表 `#BatchRecs`）

一份 seed 推荐列表 9,430 行（943 用户 × 10）；批次数 1 / 10 / 100 对应 9,430 / 94,300 / 943,000 行。

| 批次 | 无索引逻辑读（3 轮） | 建 IX_latest 后逻辑读 | 建索引 build_us（3 轮） | 中位数 build_us |
| ---: | --- | ---: | --- | ---: |
| 1 | 187 / 187 / 187 | 5 | 43,074 / 29,382 / 27,527 | 29,382 |
| 10 | 259 / 264 / 254 | 6 | 431,210 / 396,466 / 410,944 | 410,944 |
| 100 | 260 / 265 / 256 | 7 | 4,937,705 / 5,043,694 / 4,917,648 | 4,937,705 |

每轮查询的 Movies 表逻辑读恒为 20；`#BatchRecs` 的逻辑读从 187–260 降到 5–7（约 −97.3%～−97.7%）。索引没有改变结果：脚本自带断言，每轮都通过了 `BeforeRecs` 与 `AfterRecs` 的集合比较。建索引本身要花 0.03 / 0.41 / 4.94 s（随行数增长）。

第 1 轮 `#Costs` 还记录了单批插入耗时：无索引 150,643–247,557 µs，有索引 252,278–320,519 µs（每格只有 1 次采样，波动大）。只能说索引带来写入维护成本，不宜当作精确结论；原始输出见 `index_04_raw.txt`。

## 5. 怎么读这些数字

- 以上是**这台 Windows 机器、这一次复跑**的量级记录，不是标准答案。CPU、SQL Server 版本、内存、统计信息都会影响绝对数。
- 对数据库来说比时间更稳的是**逻辑读**：`03` 的 323→3 和 `04` 的约 260→约 6，来自覆盖索引把扫描变成查找，方向和量级基本可复现。
- 本记录不改变 README 里的正式展示口径（仍以 SQLite 离线批次 `runs/final_20261223` 为准）；它只补上“SQL 脚本能在真 SQL Server 上跑”和索引有没有用的证据。

## 文件

- `stage3_database.json` — `--stage3 --sql` 的 database.json 副本
- `index_03_raw.txt` / `index_04_raw.txt` — 3 轮 sqlcmd 原始输出拼接（含中文本地化的 STATISTICS IO 消息与执行计划 XML）
- `summary.json` — 本文表格的机读版本
