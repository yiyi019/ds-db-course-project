# C2 · 四种 Top-K 选择算法

在 `out/数据库实验` 目录运行。环境、数据和整套命令见[实验总览](../README.md)。先看[本次结果](../../runs/p0_20261230/lab/C2/)、[检查记录](../../runs/p0_20261230/lab/C2/checks.json)和[输入与运行参数](../../runs/p0_20261230/lab/C2/run.json)。

## 如何复现

先用构造数据检查流程，或运行完整实验。下列两条命令会自动处理该任务的前置依赖，并另建输出目录。

```sh
python3 -B experiments/suite.py --mode smoke --through C2
python3 -B experiments/suite.py --mode full --through C2
```

已有配套输入时，可单独执行下面的命令。每次使用新的输出目录。

```sh
python3 -B experiments/topk_c/run.py --mode full --input runs/p0_20261230/lab/C1 --output runs/demo_C2
```

## 怎样看结果

完整实验对照 5,040 次。先查看 [heap.json](../../runs/p0_20261230/lab/C2/heap.json) 的堆变化，再按相同输入规模、票数分布和 K 对比。只比较选择算法看 `select_ms`，想计入恢复候选和准备工作看 `combined_ms`。

依赖 C1 的生成器版本。真实流读取用户 1 的历史，在 Python 分别计票、排除已评实体和去重。C11 在同一份未按票数排序的数组上选择，逐位比对全排序的编号及票数。候选按原编号升序输入，票数相等时计数桶利用这一顺序。K≤0 返回空，K 超出候选数则全部返回。500 只作压力对照。

| 方法 | 时间 | 附加工作区 |
|---|---|---|
| 全排序 | 常规比较排序 O(M log M)，C 库实现可不同 | 由 qsort 实现决定 |
| 小根堆 | O(M log K + K log K) | O(K) |
| Quickselect 再排前缀 | 平均 O(M + K log K)，极端划分 O(M² + K log K) | 原地划分，另有前缀排序 |
| 稳定计数桶 | O(M + R) | O(R) 加输出 |

M 为候选数，R 为最大票数加一。`raw.csv` 的 `copy_ms` 记录每次恢复输入的成本，`select_ms` 不含复制，`combined_ms` 为 Python 准备、复制、选择之和，排除进程传输。模拟输入无需 Python 预处理。`heap.json` 是 6 个独立候选与容量 3 的教学轨迹，每行依次为步号、新电影、票数、当前堆内编号。
