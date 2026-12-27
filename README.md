# CrystalEditor

**Physics-Guided Closed-Loop Crystal Editing with Large Language Models**

## Introduction

CrystalEditor 用语言模型编写晶体编辑程序，再依据结构弛豫等物理反馈逐轮修订，寻找拓扑材料候选。五个池共含 240 个母体，每种方法的正式评估预算为 1,000 次。闭环编辑的严格命中率为 **55.5%**，比化学替位高 **29.10 个百分点**。结果基于 CHGNet 和 XBERT 的代理预测及搜索封存后的盲评，尚未经 DFT+SOC 验证。

## Agent Architecture

<p align="center"><img src="assets/architecture.svg" alt="CrystalEditor Closed-Loop Architecture" width="760"></p>

## Results

### 五池对照

| 轨道 | 严格命中（预算产率） | 深稳命中 | Q_rob | 新骨架 K | API 美元/千次评估 |
|---|---:|---:|---:|---:|---:|
| 开放启发式 `no_llm_open` | 183/1,000（18.3%） | 107 | 46 | 23 | 0.00 |
| 化学替位 `no_llm_rule` | 264/1,000（26.4%） | 138 | 61 | 3 | 0.00 |
| 闭环编辑 `v5_react` | **555/1,000（55.5%）** | 234 | 70 | 81 | 14.98 |

按实际派发次数计算，化学替位的命中率为 264/977（27.0%）。

深稳要求预测分解能 ≤ −25 meV/atom，Q_rob 为[单轨竞争](docs/EDITOR_V5_NOLLM.md#逐池及合计)下对能量扰动稳健的候选数，K 为各池新骨架代表数之和。[指标定义](docs/EDITOR_V5_FINAL.md)

闭环编辑相对化学替位的严格命中率差为 **+29.10 pp**（95% CI [+22.50, +35.70] pp，母体配对双侧检验 p = 2.72 × 10⁻¹⁵）。按整池翻转符号时，最小双侧 p = 0.0625。Q_rob 等部分次要指标的差异不显著。

### 池 3 四轨对照

| 轨道 | 严格命中 / 200 | 深稳命中 | API 美元/千次评估 |
|---|---:|---:|---:|
| 开放启发式 `no_llm_open` | 34/200（17.0%） | 16 | 0.00 |
| 化学替位 `no_llm_rule` | 58/200（29.0%） | 24 | 0.00 |
| 单轮编辑 `v4_clean` | 101/200（50.5%） | 51 | 5.33 |
| 闭环编辑 `v5_react` | **136/200（68.0%）** | 52 | 15.03 |

只有池 3 具备四轨配对数据，闭环编辑比单轮编辑仅多 1 个深稳命中（51 → 52），这一结果不能外推至其他池。

### 方法演进

| 阶段 | 方法 | 主要结果 |
|---|---|---|
| v2 | 63 个母体，比较自审和工具辅助的填充相容候选数 | 6 vs 2，差异不显著（p = 0.50） |
| v3.1 | 126 个稳定母体，骨架与参考及历史结构均不匹配 | 严格命中 415/1,824（22.75%） |
| v4 | 固定第二波候选，按静态测量重新分配预算 | 命中率 25.31% → 30.56% |
| v5 | 保护合格首稿，沿多个分支迭代 | 五池严格命中率 55.5% |
| v6 · `C` | 自适应复审，缺测 185 次（离线回放估计） | 命中率 49.65%，13.76 美元/千次评估 |
| v6 · `wave_w2` | 仅第二波复审，缺测 286 次（离线回放估计） | 命中率 48.45%，11.37 美元/千次评估 |

各阶段的母体筛选条件、任务和预算密度不同，表中结果仅说明方法演进，不能直接比较命中率。v6 未经新实验验证，详见[回放方法](docs/EDITOR_V6_FUSION_SIM.md#如何重排与处理未测席)。

[v5 终轮](docs/EDITOR_V5_FINAL.md) · [无模型对照](docs/EDITOR_V5_NOLLM.md) · [v6 回放](docs/EDITOR_V6_FUSION_SIM.md)

## Quick Start

| 任务 | 在仓库根目录执行 |
|---|---|
| 离线核验（仅需 Python 标准库） | `bash generate.sh --verify` |
| 安装依赖与资源 | `bash generate.sh --setup` |
| 冒烟测试 | `bash generate.sh --smoke-test` |
| 无 LLM 试跑 | `bash generate.sh --run --track no_llm_open` |
| 配置模型与密钥 | `bash generate.sh --API setup` |
| v5 闭环试跑（计费） | `bash generate.sh --run --track v5_react --allow-paid --budget-usd 1` |
| 单元测试 | `bash generate.sh --test` |

推荐 Python 3.11/3.12，首次建立 MP 索引约需 10 GiB 内存。试跑命令默认只在池 1 对 1 个母体运行 1 波。LLM 试跑须加 `--allow-paid`，可用 `--budget-usd` 设置本地预算，详见[运行指南](docs/USAGE.md#凭据与计费)。

## Repository Structure

```text
CrystalEditor/
├── runtime/src/crystal_editor/
│   ├── agent/           # 闭环调度
│   ├── llm/             # 对话与计费
│   ├── memory/          # 谱系与配额
│   ├── tools/           # 编辑与静态诊断
│   ├── physics/         # 物理评估与盲评
│   └── baselines/       # 对照与回放
├── runtime/resources/   # 资源清单与本地索引
├── experiments/         # v5 结果表
├── tables/              # v6 回放表
├── data/                # 母体与候选结构
├── scripts/             # 安装、核验与报告生成
├── tests/               # 单元与隔离测试
├── assets/              # 图表与交互资源
├── docs/                # 运行指南与实验方法
└── generate.sh          # 命令入口
```

## References

- **晶体生成与搜索** · [CrystalFormer](https://arxiv.org/abs/2403.15734) · [MatLLMSearch](https://arxiv.org/abs/2502.20933) · [MatLLMSearch 源码](https://github.com/JingruG/MatLLMSearch)
- **机器学习势与相图** · [CHGNet 0.4.2](https://pypi.org/project/chgnet/0.4.2/) · [Materials Project 固定相图](https://figshare.com/ndownloader/files/48241624)
- **拓扑分类与评估** · [Kaggle V5 评估器与 XBERT](https://www.kaggle.com/datasets/quantllm/mindnone-matgen/versions/5) · [DC-XB / XBERT](https://github.com/haosheng-21/DC-XB-model)
- **封存后新颖性对照** · [5,000 条参考结构](https://drive.google.com/file/d/14e5p3EoKzOHqw7hKy8oDsaGPK6gwhnLV/view?usp=sharing)仅供搜索封存后评估。

## License

本仓库源码与脚本采用 [MIT License](LICENSE)。`assets/vendor/` 中的字体和 KaTeX 遵循随包许可。外部数据、模型权重与上游代码遵循各自的许可条款，来源见[资源清单](runtime/resources/manifest.json)。
