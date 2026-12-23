# 电影评分检索与推荐

数据结构与数据库课程项目。代码位于 [out/数据库实验](out/数据库实验/)。C11 实现四种评分存储结构，Python 负责推荐与评估，SQL Server 脚本负责建表、查询和索引实验。网页可离线演示。

## 快速运行

完整解压后，用 Chrome 或 Edge 打开 [01_双击演示.html](out/数据库实验/01_双击演示.html)。在“评分与推荐”中修改用户 1 对《夜航》的评分，观察推荐依据和榜单变化。点“恢复评分”即可撤销改动。在“实验结果”中切换 ua、ub，查看四个模型、评分权重对照和 C11 计时。

按 [依赖清单](out/数据库实验/requirements.txt) 准备好 Python 环境后，可在项目根目录运行以下命令。只看结果无需原始评分、编译器或数据库。

```sh
cd out/数据库实验
python3 -B src/console.py --results-only
```

菜单 7 查看计时，8 查看评估，0 退出。追加 `--profile baseline` 可查两模型基线。完整交互支持菜单 9 重置评分、10 切换策略。运行环境、复现实验和 SQL Server 步骤见[使用说明](out/数据库实验/使用说明.txt)。

## 正式结果

网页和控制台默认读取 [final_20261223](out/数据库实验/runs/final_20261223/)。它汇集 12 月 23 日的去重实验和同规则补跑的两模型基线。[校验清单](out/数据库实验/runs/final_20261223/verification.json)记录实验来源、当时的源码摘要及结果文件摘要。去重前后的差异见[四模型对照](out/数据库实验/runs/final_20261223/comparison.csv)和[评分权重对照](out/数据库实验/runs/final_20261223/weight_comparison.csv)。SQL Server 索引数据沿用此前 Windows 真机记录，本批数据库回读使用 SQLite。

- **同片去重**　训练保留全部 100,000 条评分和 1,682 个原始电影编号。按编号以外的所有字段精确匹配，得到 18 组重复记录、1,664 部影片。出榜时排除已评影片的全部编号，同片只保留排名最高的候选，正分不足时用热门影片补齐。命中与覆盖仍按原编号统计。
- **四个正式模型**　[测试指标](out/数据库实验/runs/final_20261223/stage2/metrics.csv)分别比较 Popular、ItemCF、ItemCF-IUF 和 IUF-Weighted。固定 10 个近邻时，ua 上 ItemCF-IUF 的召回率为 24.72%，比 ItemCF 高 2.89 个百分点，少覆盖 31 个电影编号。
- **评分权重**　交互默认自适应加权。有 4、5 分时沿用所选模型的高分规则，否则用评分减去个人均分。无评分、低分完全相同或缺少正分候选时按热度补位。[独立对照](out/数据库实验/runs/final_20261223/rating_weights/metrics.csv)固定普通 ItemCF 和 10 个近邻。ua 测试集上，自适应与二值都命中 1,158 次，热门补位从 11 个降至 1 个。切换交互策略不改变离线结果。

## 复现与测试

将官方 [MovieLens 100K](https://grouplens.org/datasets/movielens/100k/) 原包 `ml-100k.zip` 放在项目根目录或演示网页旁。以下命令在 `out/数据库实验` 中执行。新实验另存至 `runs/`，不会切换默认展示批次。

```sh
python3 -B src/console.py
python3 -B experiments/rating_weights.py
python3 -B src/run.py --stage2 --input runs/final_20261223
python3 -B -m unittest discover -s tests -v
```

第三条命令复用正式批次的验证集选参结果。仅复算按原编号出榜的旧权重实验时，给第二条命令追加 `--by-id`。第四条命令运行项目回归测试。旧格式兼容用例在临时目录中构造样本，无需历史实验目录。完整环境要求见使用说明第六节。

## 提交包内容

演示、数据导入、实验复现与 SQL Server 复核步骤统一见[使用说明.txt](out/数据库实验/使用说明.txt)。四模型指标、评分权重对照及 SQLite 回读记录分别在正式批次的 `stage2/`、`rating_weights/` 和 `stage3/` 下。此前的 Windows 真机索引实验保存在 `out/数据库实验/results_stage3_sqlserver/`。

提交包根目录的 `文件清单.json` 列出除清单自身外每个文件的 SHA-256，可据此核对本版源码和结果。历史实验与验证记录另存于本地归档。提交包不含历史归档、评审清单、学习材料、官方数据原包、编译缓存、工程实践报告或答辩 PPT。
