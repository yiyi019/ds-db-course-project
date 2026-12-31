# M1 · 选参、时间切分与多 K 评价

在 `out/数据库实验` 目录运行。环境、数据和整套命令见[实验总览](../README.md)。先看[本次结果](../../runs/p0_20261230/lab/M1/)、[检查记录](../../runs/p0_20261230/lab/M1/checks.json)和[输入与运行参数](../../runs/p0_20261230/lab/M1/run.json)。

## 如何复现

先用构造数据检查流程，或运行完整实验。下列两条命令会自动处理该任务的前置依赖，并另建输出目录。

```sh
python3 -B experiments/suite.py --mode smoke --through M1
python3 -B experiments/suite.py --mode full --through M1
```

## 读选参记录

1. 先用 12 月 23 日的 ua 原验证划分、按编号过滤的旧规则复算 34 行召回率。`raw.csv` 中只有有历史参照的行才有 `old_recall` 和 `change`。
2. 现行 `ratio20` 在 ua、ub 各自的 90,570 条训练记录内按种子 42 划出 18,114 条验证数据。验证和出榜都按同片过滤。按 ItemCF、ItemCF-IUF、IUF-Weighted 的顺序，ua 选出 L=300、150、150，ub 选出 300、300、300。
3. `leave10` 另在两边各按人留 10 条，种子 42、43、44。先比较三次平均 Recall，再比较平均 Precision，仍相同取较小 L。两边三种近邻模型的 `repeated` 都选出 300。这组结果只作敏感性分析，首页选参使用 `ratio20`。

[时间划分](../../runs/p0_20261230/lab/M1/splits.json)把跨界的整秒都放进测试集。个人最后 10 条的切点有 422 人遇到同秒记录，实际留出 10,284 条。个人切分仍可能用到其他用户更晚的评分。全局时间切分训练 79,999 条、测试 20,001 条，301 名测试用户中有 192 人在训练期无历史。两种时间实验都固定 L=10。已查看过的测试结果用于诊断，不作新的盲测结论。

- `raw.csv` 为验证网格，`old_recall` 和 `change` 对应原网格。`choices.csv` 保留各次选值，`frozen.json` 固定复核前的参数，`splits.json` 列划分摘要与跨界平局数。
- `rankings.csv.gz` 保存每人最长 20 条，K=5/10 都从相同顺序取前缀。`users.csv.gz` 中 `relevant=0` 的用户保留补位和覆盖记录，准确率为空。
- `summary.csv` 的 `original` 保留原编号真值，`reachable` 去掉训练已评同片，`entity` 把两端都映射为实体。前两者覆盖率按编号算，后一种按实体算。`excluded.json` 逐条记录排除原因。
- `paired.csv` 比较同一用户上相对固定 ItemCF-IUF 的 Recall@10 差值。按用户重抽 2,000 次得到百分位区间，条件为这份训练集与本次训练好的模型，不包含重新训练造成的波动。`cases.csv` 保留反例。
