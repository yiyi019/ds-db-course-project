# 电影评分检索与推荐

数据结构与数据库课程项目。代码位于 [out/数据库实验](out/数据库实验/)，包括 C11 评分检索、Python 推荐与评估、SQL Server 脚本、离线网页和自动化测试。

## 快速运行

下载或克隆仓库后，在本地打开 [01_双击演示.html](out/数据库实验/01_双击演示.html) 即可使用教学样例、查看推荐来源及实验图表。

在已有 Python 环境中，按 [依赖清单](out/数据库实验/requirements.txt) 准备依赖后，可从仓库根目录运行以下命令查看四种模型的结果。

```sh
cd out/数据库实验
python3 -B src/console.py --results-only
```

菜单 7 查看计时，8 查看评估，0 退出。更多命令见 [使用说明](out/数据库实验/使用说明.txt)。

## 评分权重对照

将 [MovieLens 100K](https://grouplens.org/datasets/movielens/100k/) 原包 `ml-100k.zip` 放在仓库根目录或演示网页旁，在 `out/数据库实验` 下运行以下命令。

```sh
python3 -B experiments/rating_weights.py
```

实验固定普通 ItemCF 的电影近邻，比较二值、全评分、个人均值中心化和自适应四种策略。自适应策略会单独处理训练历史中没有 4～5 分的用户。新结果另存至 `runs/`，正式模型与演示使用的评分规则保持不变。

## 仓库范围

仓库保留演示资源和默认四模型控制台所需的固定批次。原始评分、完整历史实验档案和课程提交材料留在本地。涉及历史批次、讲义或原始数据的测试需要相应的本地文件。仅检查 C11 实现时，可以在有 C11 编译器的环境中运行 `python3 -B -m unittest discover -s tests -p test_c11.py -v`。
