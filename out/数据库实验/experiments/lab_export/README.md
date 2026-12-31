# W · 离线实验页

在 `out/数据库实验` 目录运行。环境、数据和整套命令见[实验总览](../README.md)。先看[本次结果](../../runs/sql_20261231/lab/W/)、[检查记录](../../runs/sql_20261231/lab/W/checks.json)和[输入与运行参数](../../runs/sql_20261231/lab/W/run.json)。

## 如何复现

先用构造数据检查流程，或运行完整实验。下列两条命令会自动处理该任务的前置依赖，并另建输出目录。

```sh
python3 -B experiments/suite.py --mode smoke --through W
python3 -B experiments/suite.py --mode full --through W
```

已有配套输入时，可单独执行下面的命令。每次使用新的输出目录。

```sh
python3 -B experiments/lab_export/run.py --mode full --input runs/p0_20261230/lab/M1 --input runs/p0_20261230/lab/M2 --input runs/p0_20261230/lab/C1 --input runs/p0_20261230/lab/C2 --input runs/p0_20261230/lab/F1 --input runs/p0_20261230/lab/D1 --input runs/p0_20261230/lab/D2 --output runs/demo_W
```

## 怎样看结果

当前导出复用七份 P0 输入，包含 360 条指标、91 个条件热门榜场景和 29 步动态轨迹。全体用户、原电影编号、K=10 时按两套划分、两套方案和五个正式模型核对共 20 项。首页跳转到实验室会带入划分和方案。见[首页截图](../../../../docs/models.png)和[实验室截图](../../../../docs/lab.png)。

接收七个独立批次，读取每份清单和源码摘要，检查 M1 与 M2 划分以及上游来源。`raw.csv` 记录批次名与摘要，`summary.csv` 记录导出规模。`snapshot.js` 由数据生成。smoke 用于验证管线，浏览器仅展示 full 快照。另存复跑不会覆盖网页。

## 查看和预览

直接打开[独立实验室](../../web/lab/index.html)。在手算样例里试选 1995 年，再改分和删除。结构页提供两套独立轨迹。数据库页默认展示 12 月 31 日 Windows 五模型实测，下面另列 SQLite，旧四模型可展开查看。访客选择器按 1,664 部影片列出，同片最后一条评分生效，撤销可恢复上一次选择。访客 A、B 的评分只在本页有效。独立页可试用四份榜单。在首页导入原包再进入实验室，可查看访客 EASE 前五名。见[访客同片示例](../../../../docs/guest.png)。

预览新一轮完整导出时，在空目录中按以下位置放置文件。HTML 读取上一级的 `lab_snapshot.js`。另外复制一份新快照并重命名，保留原始 W 目录中的 `snapshot.js`，以免破坏清单。

```text
预览/web/lab/index.html        ← web/lab/index.html
预览/web/lab/lab.css           ← web/lab/lab.css
预览/web/lab/lab.js            ← web/lab/lab.js
预览/web/lab_snapshot.js       ← runs/demo_W/snapshot.js
```

双击预览副本中的 `index.html`，检查实验室各页数据。若要复核与首页之间的跳转，请使用完整项目及同版快照。

完整模式导出第 3 版快照。生成前核对[五模型留档](../../../../docs/sqlserver_evidence_20261231/summary.json)的 12 份文件、五模型输入、SQL 04～07 结果与四模型旧摘要。[数据核对实现](windows.py)只读文件，不启动数据库服务。
