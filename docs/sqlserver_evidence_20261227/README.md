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

以上为当时的执行命令。`03` 和 `04` 各运行 3 轮，下表采用三轮中位数。原始命令中的 `-W` 没有解除 XML 的显示长度限制。新采集请使用第 5 节的方法，并另存到新目录。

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

以上计数和[正式 SQLite 批次](../../out/数据库实验/runs/final_20261223/stage3/database.json)一致。两者均检查了同片过滤（`entity_filter_checked=true`）。回读程序的 `index_benchmark_run=false` 仅表示这一环节没有计时，下面两项索引实验由独立 SQL 脚本完成。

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

[生成脚本](../../out/数据库实验/sql/04_latest_index.sql)用 ItemCF 确定批次号，再按该批次号复制全部模型。单个模型有 943 × 10 = 9,430 行，一批有 **4 × 9,430 = 37,720 行**。原始输出 18 条计时记录的 `insert_rows` 均为 37,720。下表行数是追加前的表规模。

| 批次 | 已有行数 | 无索引逻辑读（3 轮） | 建 IX_latest 后逻辑读 | 建索引 build_us（3 轮） | 中位数 build_us |
| ---: | ---: | --- | ---: | --- | ---: |
| 1 | 37,720 | 187 / 187 / 187 | 5 | 43,074 / 29,382 / 27,527 | 29,382 |
| 10 | 377,200 | 259 / 264 / 254 | 6 | 431,210 / 396,466 / 410,944 | 410,944 |
| 100 | 3,772,000 | 260 / 265 / 256 | 7 | 4,937,705 / 5,043,694 / 4,917,648 | 4,937,705 |

表中只统计 `#BatchRecs`。每次联查的 `Movies` 另有 20 页逻辑读。索引前后的名次、片名和得分通过脚本内的双向集合差检查。

### 追加一批的写入成本

[原始输出](index_04_raw.txt)每轮末尾的 `#Costs` 都记录了追加 37,720 行所用的时间。下表单位为毫秒，倍数按两组中位数相除计算。

| 已有批次 | 无新增索引（三轮） | 有 IX_latest（三轮） | 无索引中位数 | 有索引中位数 | 耗时倍数 |
| ---: | --- | --- | ---: | ---: | ---: |
| 1 | 247.557 / 200.265 / 162.165 | 318.571 / 251.658 / 240.757 | 200.265 | 251.658 | 1.26 |
| 10 | 196.800 / 145.568 / 161.101 | 252.278 / 252.931 / 255.770 | 161.101 | 252.931 | 1.57 |
| 100 | 150.643 / 147.562 / 141.190 | 320.519 / 373.295 / 317.507 | 147.562 | 320.519 | 2.17 |

脚本计时到插入完成，随后回滚。未计入提交或回滚时间。读查询有预热，写入没有单独预热，每轮先测无新增索引再测有索引。三轮均观察到写入耗时增加，具体倍数只适用于本次环境与顺序。

## 5. 执行计划的留档限制

`index_04_raw.txt` 中 18 段 `ShowPlanXML` 都只有开头 256 个字符，缺少闭合标签，完整计划为 0 份。不能据此推断索引层数或访问算子。逻辑读来自独立的 `STATISTICS IO` 消息，耗时和行数来自 `#Costs`，两者仍可核对。

已有数据足以复核表格。若后续实验需要分析算子，优先在 SSMS 另存实际计划。通过 ODBC 版 sqlcmd 导出时，针对本实验移除 `-W`，用 `-y 0` 解除 XML 输出长度限制，详见 [Microsoft 的参数说明](https://learn.microsoft.com/en-us/sql/tools/sqlcmd/sqlcmd-utility?view=sql-server-ver17#-y-variable_length_type_display_width)。下例只在已经授权、已写入四模型批次的独立实验库中运行，沿用上面的环境变量。

```powershell
$dest = Join-Path "runs" ("plans_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $dest -ErrorAction Stop | Out-Null
$outFile = Join-Path $dest "index_04.txt"
sqlcmd -S $env:T1_SERVER -E -C -d $env:T1_DB -i sql/04_latest_index.sql -y 0 -w 65535 -f 65001 -o $outFile -b
if ($LASTEXITCODE -ne 0) { throw "sqlcmd 执行失败" }
$text = Get-Content $outFile -Raw -Encoding UTF8
$plans = [regex]::Matches($text, '(?s)<ShowPlanXML\b.*?</ShowPlanXML>')
if ($plans.Count -ne 6) { throw "单轮应有 6 份完整计划" }
foreach ($plan in $plans) { [void]([xml]$plan.Value) }
```

新采集的计划应标明日期、引擎和对应轮次，不能用它们填补本次缺失的 XML。

## 6. 留档文件

- [stage3_database.json](stage3_database.json) 保存去重版 SQL Server 回读结果。
- [index_03_raw.txt](index_03_raw.txt) 和 [index_04_raw.txt](index_04_raw.txt) 保留三轮 sqlcmd 原始输出，后者的 XML 仅为片段。
- [summary.json](summary.json) 包含各轮读写数据及中位数，耗时以微秒计。`rows` 表示已有行数，`insert_rows` 表示本次追加行数。
