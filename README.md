# CrystalEditor

**Data-Driven Topological Crystal Discovery through Closed-Loop LLM Editing**

CrystalEditor 让大语言模型直接编写编辑程序，姐妹项目 [CrystalScout](https://github.com/tr1v1a1/CrystalScout) 则用对称性约束下的算子生成候选结构。

## Introduction

拓扑晶体的逆向设计需要在庞大的化学组成与晶体结构空间中，同时满足热力学稳定性和非平庸电子拓扑等约束。如何利用已有晶体的物理信息指导新结构的生成，是实现高效材料发现的关键问题。

我们提出 CrystalEditor，一种基于大语言模型与物理反馈的晶体设计智能体。该方法将晶体结构的修改表示为可执行的离散编辑程序，使大语言模型能够通过元素替位、晶格变形与有序扩胞等操作生成候选结构，并根据结构弛豫与性质预测结果迭代修订设计方案。

在涵盖 240 个母体晶体的对照实验中，CrystalEditor 在 1,000 次正式评估预算下获得 **555 个严格拓扑 S.U.N. 候选（55.5%）**，较基于化学规则的替位方法提高 **29.10 个百分点**。在单轮与多轮编辑的配对实验中，多轮闭环编辑增加了拓扑候选的产出，但增益主要集中在接近热力学稳定性阈值的结构。

## Architecture

<p align="center">
  <picture>
    <source media="(max-width: 1023px)" srcset="assets/architecture-mobile.svg">
    <img src="assets/architecture.svg" width="960" alt="从编辑提案、诊断和筛选到结构弛豫与跨轮反馈">
  </picture>
</p>

模型根据弛豫后的分解能、原子受力和拓扑预测，决定继续修改子代还是回到母体重新设计。

## Results

240 个母体分为 5 组。产率均按 1,000 次正式评估预算计算，化学替位实际评估了 977 次。

严格命中须满足稳定性、唯一性和新颖性（S.U.N.），且保存胞的拓扑预测为非平庸。

| 策略 | 严格拓扑 S.U.N.（产率） | 深稳候选 | 高置信候选 | 新骨架代表 |
|---|---:|---:|---:|---:|
| 开放启发式 | 183/1,000 (18.3%) | 107 | 96 | 23 |
| 化学替位 | 264/1,000 (26.4%) | 138 | 117 | 3 |
| **闭环编辑** | **555/1,000 (55.5%)** | **234** | **213** | **81** |

- **闭环编辑**相对化学替位的产率差为 **+29.10 个百分点**。按保存胞分类，555 个严格命中包括 104 个 TI/TCI（103 个填充相容）和 451 个 TSM。低磁矩命中共 540 个。
- **第 3 组母体**的配对实验中，闭环编辑比单轮编辑多获得 35 个严格命中（**101/200 → 136/200**）。浅稳区净增 34 个，深稳区仅增 1 个（51 → 52）。
- **代理评估**采用 `chgnet==0.4.2` 加载 CHGNet 0.3.0 权重，依据固定的 Materials Project（MP）相图判断稳定性，由 XBERT 完成拓扑三分类，名单冻结后使用 5,000 条参考记录核验新颖性。

## Interactive Report

[本地离线报告](report.html)包含结果与指标、系统架构、理化特征、实验对比四个页面。

下载仓库后用浏览器打开，可对比母体、编辑初态与弛豫终态，导出 CIF、JSON 或 CSV。

## Quick Start

在仓库根目录执行，前三步无需模型。

```bash
bash generate.sh --verify        # 离线核验公开结果
bash generate.sh --build-report  # 从公开记录重建报告
xdg-open report.html             # Linux 桌面打开报告
bash generate.sh --setup         # 安装搜索依赖与本地物理模型
bash generate.sh --demo          # 用一个母体试跑开放启发式搜索，无需大语言模型
```

环境要求和其他策略见[运行指南](docs/USAGE.md)。

## Documentation & Structure

- [指标定义](docs/EDITOR_V5_FINAL.md#读表口径) · [策略对照](docs/EDITOR_V5_NOLLM.md) · [单轮与闭环配对分析](docs/EDITOR_V5_FINAL.md#配对差来自哪些候选)
- [方法演进](docs/USAGE.md#方法演进) · [复现范围](docs/USAGE.md#复现范围) · [公开数据边界](docs/USAGE.md#公开数据边界)

```text
CrystalEditor/
├── runtime/        编辑程序、智能体与物理评估
├── experiments/    评估记录与配对统计
├── tables/         历史数据回放结果
├── data/           母体与候选晶胞
├── scripts/        报告生成与结果核验
└── tests/          单元测试与数据隔离检查
```

## References

- **晶体生成与搜索** · [CrystalFormer](https://arxiv.org/abs/2403.15734) · [MatLLMSearch](https://arxiv.org/abs/2502.20933) · [MatLLMSearch 源码](https://github.com/JingruG/MatLLMSearch)
- **机器学习势与相图** · [CHGNet Python 包 0.4.2](https://pypi.org/project/chgnet/0.4.2/) · [Materials Project 固定相图](https://figshare.com/ndownloader/files/48241624)
- **拓扑分类与评估** · [Kaggle 评估资源](https://www.kaggle.com/datasets/quantllm/mindnone-matgen/versions/5) · [DC-XB / XBERT](https://github.com/haosheng-21/DC-XB-model)
- **新颖性核验** · [5,000 条参考结构](https://drive.google.com/file/d/14e5p3EoKzOHqw7hKy8oDsaGPK6gwhnLV/view?usp=sharing)

## License

源码与脚本采用 [MIT License](LICENSE)。外部数据与模型的授权信息见[资源清单](runtime/resources/manifest.json)。

随附许可包括 [KaTeX](assets/vendor/katex/LICENSE)、[Lora](assets/vendor/fonts/OFL-Lora.txt) 和 [Poppins](assets/vendor/fonts/OFL-Poppins.txt)。
