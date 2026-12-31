# 映单实验室 · 从五模型结果到九个复现实验

双击[首页](../01_双击演示.html)，在“实验结果”选择 ub 和“验证集选参”，再点“前往实验室对照”。保持 K=10、原电影编号，可逐项与首页比较。也可直接打开[独立实验室](../web/lab/index.html)。两处读取同一个 [web/lab_snapshot.js](../web/lab_snapshot.js)，无需启动服务器。

![实验室的 ub 选参对照，含五个正式模型与 BPR-MF](../../../docs/lab.png)

## 数据从哪里来

| 目录 | 本次使用的内容 | 如何检查 |
| --- | --- | --- |
| [independent_20261229](../runs/independent_20261229/verification.json) | ua、ub 各自选参，五模型、两种方案共 20 行正式指标 | [metrics.csv](../runs/independent_20261229/stage2/metrics.csv) 与实验室 K=10、原编号、全体用户的对应行 |
| [p0_20261230](../runs/p0_20261230/verification.json) | M1 至 D2 七个实测模块 | [任务命令](../runs/p0_20261230/replay.json)，按任务编号查看数据和来源 |
| [sql_20261231](../runs/sql_20261231/verification.json) | 当前网页，复用 P0 七项输入并核对两次 SQL Server 留档 | [导出规模](../runs/sql_20261231/lab/W/summary.csv)、[验收结果](../runs/sql_20261231/lab/Q/checks.json) |
| [p1_20261230](../runs/p1_20261230/verification.json) | 接入五模型真机数据前的网页 | [历史验收](../runs/p1_20261230/lab/Q/checks.json) |
| [final_20261223](../runs/final_20261223/verification.json) | 四模型历史依据、两模型基线、评分权重对照、原 ua 验证网格 | 旧版 ub 沿用 ua 参数。旧指标单独保留 |

正式模型为 Popular、ItemCF、ItemCF-IUF、IUF-Weighted、EASE。实验室另列 BPR-MF。表中“固定”只对近邻模型指定 L=10。EASE 在 ua、ub 均为 λ=300，同一划分的两种方案复用同一行模型结果。时间切分使用预先固定的参数，不能切到验证集选参。

## 按问题定位实验

| 模块 | 可以回答的问题 | 输入或范围 |
| --- | --- | --- |
| [M1 评估](evaluation/README.md) | 换 K、换留出方式或改变同片判断，召回率怎样变？ | 旧网格复核、当前近邻模型和热门榜 |
| [M2 模型](alternatives/README.md) | EASE 和 BPR-MF 的收益与计算代价各是多少？ | 复用 M1 的四个划分 |
| [C1 动态存储](dynamic_c/README.md) | 插入和删除后如何维护分段索引？ | C11、手算轨迹、真实及模拟负载 |
| [C2 前 K 项](topk_c/README.md) | 同一候选流上，堆、排序、快速选择与计数桶是否等价？ | C1 生成器 |
| [F1 条件热门榜](filtered_topk/README.md) | 筛选条件越来越严时，预排早停要检查多少部影片？ | 电影目录和同片映射，Python、C11、SQLite、浏览器 |
| [D1 索引](db_index/README.md) | 读收益能否抵消索引维护和提交成本？ | 五模型 ua 固定方案，首批 47,150 行 |
| [D2 事务](db_tx/README.md) | 两个窗口同时改分或写入中断，会留下哪些数据？ | 两个 SQLite 连接，单独构造样例 |
| [W 导出](lab_export/README.md) | 怎样从七份实测生成网页快照？ | 七个同模式输入，完整模式另读 Windows 留档 |
| [Q 验收](acceptance/README.md) | 页面、原始明细与汇总能否对上？ | 上述七个模块及对应的 W |

## 在本机运行

从项目根目录进入 `out/数据库实验`。使用 Python 3.12 或以上、NumPy、SQLite、支持 C11 的 GCC 或 Clang。完整模式还需要官方 `ml-100k.zip`，放在项目根目录或实验目录，程序会核对摘要。全量验收请准备[项目依赖](../requirements.txt)、Node.js 20 或以上、Playwright 和本机 Chrome，其他 Chromium 路径可通过 `CHROME_PATH` 指定。环境步骤见[使用说明](../使用说明.txt)。

```sh
cd "out/数据库实验"
python3 -B experiments/suite.py --mode smoke --output runs/demo_smoke
python3 -B experiments/suite.py --mode full --output runs/demo_lab
```

`smoke` 用构造样例检查流程，页面不展示模拟快照。`full` 包含真实数据、规模压力、事务构造场景和离线浏览器检查。每次选择未使用的目录名。加 `--through F1` 可只运行 F1，`--through M2` 则先运行 M1 再运行 M2。省略 `--output` 时各任务自动另存到新目录。

## 复用已有结果

只想复核网页时，无需重测性能。下列两条命令可独立执行，第一条用 P0 七份实测另存 W，第二条用相同的七份实测和已发布的 12 月 31 日快照另存 Q。

```sh
python3 -B experiments/lab_export/run.py --mode full --input runs/p0_20261230/lab/M1 --input runs/p0_20261230/lab/M2 --input runs/p0_20261230/lab/C1 --input runs/p0_20261230/lab/C2 --input runs/p0_20261230/lab/F1 --input runs/p0_20261230/lab/D1 --input runs/p0_20261230/lab/D2 --output runs/demo_W
python3 -B experiments/acceptance/run.py --mode full --input runs/p0_20261230/lab/M1 --input runs/p0_20261230/lab/M2 --input runs/p0_20261230/lab/C1 --input runs/p0_20261230/lab/C2 --input runs/p0_20261230/lab/F1 --input runs/p0_20261230/lab/D1 --input runs/p0_20261230/lab/D2 --input runs/sql_20261231/lab/W --output runs/demo_Q
```

要检验刚导出的 W，把第二条最后一个 `--input` 的值改为 `runs/demo_W`。若七个模块也已重测，须一起改为配套的七个新目录。`independent_20261229/lab` 和 `p0_20261230/lab` 中的旧版 W、Q 保留当时记录。当前网页使用 sql_20261231 的导出和验收。P1 旧版保留在原目录。`web/lab/snapshot.js` 对应 12 月 29 日留档，`web/lab/current_snapshot.js` 对应 P0 留档，两者都参与历史一致性测试，请保留原件。

每个任务的 `run.json` 记录环境、命令参数、源码和上游路径。Git 提交号只表示起点。核对源码摘要时统一 CRLF 与 LF，`manifest.json` 内的实验文件摘要仍按原始字节检查。`checks.json` 给出各项状态，最外层发布目录用 `verification.json` 列出文件摘要。计时单位以各模块表头为准。C 和 SQLite 性能对照采用预热、交替或轮换顺序，完整模式记录 10 轮，报告中位数和四分位距。模型训练和一次性建索引单列。

```sh
python3 -B experiments/paired.py --check
python3 -B experiments/database_page.py --check
python3 -B experiments/evidence.py --input runs/independent_20261229/explanations
python3 -B -m unittest discover -s tests -v
```

## Windows 实测如何验收

[SQL Server 2025 Express 五模型记录](../../../docs/sqlserver_evidence_20261231/README.md)与 [12 月 27 日四模型记录](../../../docs/sqlserver_evidence_20261227/README.md)分开保存。网页的数据库页默认展示五模型，旧记录可展开查看。五模型回读 377,200 行，训练交集为 0。SQL 04 有 6 份完整计划，05 有预热后的 10 轮读写对照，06 覆盖双会话冲突与故障回滚，07 只复核 F1 用例 2。

本地 D1、D2、F1 任务本身不连接 Windows，各自检查表里的 Windows 状态只指该次执行。完整模式下，W、Q 另读真机留档并核对原始输出。新 Q 的 `windows=PASS` 表示留档通过核验，`windows_live_run=false` 表示本机没有再次执行 SQL Server 测试。旧批次的状态保留不变。只复核留档与网页时运行 `python3 -B -m unittest discover -s tests -p test_windows.py -v`。
