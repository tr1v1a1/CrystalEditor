# CrystalEditor

**Data-Driven Topological Crystal Discovery through Closed-Loop LLM Editing**

## Introduction

拓扑晶体的逆向设计需要在庞大的化学组成与晶体结构空间中，同时满足热力学稳定性和非平庸电子拓扑等约束。如何利用已有晶体的物理信息指导新结构的生成，是实现高效材料发现的关键问题。

我们提出 CrystalEditor，一种基于大语言模型与物理反馈的晶体设计智能体。该方法将晶体结构的修改表示为可执行的离散编辑程序，使大语言模型能够通过元素替位、晶格变形与有序扩胞等操作生成候选结构，并根据结构弛豫与性质预测结果迭代修订设计方案。

在涵盖 240 个母体晶体的对照实验中，CrystalEditor 在 1,000 次正式评估预算下获得 **555 个严格拓扑 S.U.N. 候选（55.5%）**，较基于化学规则的替位方法提高 **29.10 个百分点**。在单轮与多轮编辑的配对实验中，多轮闭环编辑增加了拓扑候选的产出，但增益主要集中在接近热力学稳定性阈值的结构。

## Companion Project

[CrystalScout](https://github.com/tr1v1a1/CrystalScout) 是面向同一任务的姐妹项目。

| 项目 | 晶体编辑主体 | 智能体职责 |
|---|---|---|
| **CrystalEditor** | LLM 编写并修订离散编辑程序 | 结构提案、诊断修订与跨波续编 |
| [CrystalScout](https://github.com/tr1v1a1/CrystalScout) | 对称性约束下的晶体编辑算子 | 路由分配、代理预筛后的规划与选优 |

两个项目共享代理评估体系。CrystalEditor 按正式评估预算统计产率，CrystalScout 按有效导出数统计产率。母体面板和搜索空间也有所不同，绝对命中率不宜直接用于项目排名。

## Agent Architecture

<p align="center"><img src="assets/architecture.svg" alt="CrystalEditor 的编辑程序生成、静态诊断、结构弛豫与跨波修订流程" width="960"></p>

1. **编辑程序提案**。模型选择母体或已有子代，编写包含替位、扩胞、位点调整和晶格变换的操作序列。
2. **程序执行与修订**。解释器执行编辑，四项诊断检查局部几何、化学约束、电子填充与竞争相。模型据此修订首稿。
3. **静态预判分席**。CHGNet 和 XBERT 对未弛豫结构进行静态预测，调度器结合探索名额与骨架配额分配正式评估席。
4. **弛豫与终评**。结构弛豫后的物理反馈进入同一母体的后续编辑。正式结果封存后，独立核验新颖性与各项评价指标。

## Results

### 核心指标

五池闭环编辑轨 `v5_react` 共分配 1,000 个正式评估预算席，实际派发 1,000 席。主命中率以预算席数为分母。

| 指标 | 结果 | 统计口径 |
|---|---:|---|
| 有效交付结构 E | 980 / 1,000 | 覆盖 978 种约化化学式 |
| **严格拓扑 S.U.N. T** | **555 / 1,000（55.5%）** | TI/TCI 104，TSM 451 |
| 深稳拓扑候选 T_deep | 234 | 浅稳候选 321 |
| 高置信候选 I | 213 | 其中 28 个在原胞与惯用胞下均判为 TI/TCI |
| 填充相容绝缘体候选 TI_fill | 103 | 来自 104 个严格 TI/TCI 命中 |
| 低磁矩严格拓扑 T_low-μ | 540 | 最大绝对位点磁矩 < 0.10 μB |

S.U.N. 表示稳定性、唯一性和新颖性。严格拓扑命中要求结构有效、通过质量与去重检查、组成与结构均新颖、有符号分解能 E_d < 0，且保存胞预测为 TI/TCI 或 TSM。

深稳候选要求 E_d ≤ −25 meV/atom。高置信候选进一步要求最大原子力 ≤ 0.05 eV/Å，原胞与惯用胞均判为非平庸，且惯用胞非平庸概率 ≥ 0.80。

各指标的子集可以重叠。电子填充相容不能单独确定绝缘态或实际带隙。详见[指标定义与统计口径](docs/EDITOR_V5_FINAL.md#读表口径)。

所有稳定性与拓扑分类结果均基于 CHGNet 和 XBERT 的代理预测。结构弛豫与能量预测使用 `chgnet==0.4.2` Python 包加载 **CHGNet 0.3.0** 预训练权重（MPtrj），热力学参考为固定的 Materials Project 相图。候选名单冻结后使用 5,000 条参考记录核验组成与结构新颖性。

### 保存胞分类

XBERT 将拓扑绝缘体与拓扑晶体绝缘体合并为 TI/TCI，另两类为拓扑半金属（TSM）和平庸类（Trivial）。

| 保存胞预测类别 | 全部 1,000 个评估结构 | 严格拓扑命中 |
|---|---:|---:|
| TI/TCI | 156 | 104 |
| TSM | 633 | 451 |
| Trivial | 211 | 0 |

全部正式派发结构覆盖 997 种约化化学式，其中 734 个结构满足 E_d < 0。有效交付结构中有 718 个满足这一条件。

### 五池对照

| 轨道 | 严格命中（预算产率） | 深稳命中 | Q_rob | 新骨架 K | API 美元/千次评估 |
|---|---:|---:|---:|---:|---:|
| 开放启发式 `no_llm_open` | 183/1,000（18.3%） | 107 | 46 | 23 | 0.00 |
| 化学替位 `no_llm_rule` | 264/1,000（26.4%） | 138 | 61 | 3 | 0.00 |
| 闭环编辑 `v5_react` | **555/1,000（55.5%）** | 234 | 70 | 81 | 14.98 |

三种策略共用母体面板、评估预算和骨架配额。化学替位有 23 次预算未用，按预算计算的命中率为 26.4%，按实际评估次数计算则为 264/977（27.0%）。模型费用按每千次实际评估折算。

闭环编辑相对化学替位的严格命中率差为 **+29.10 pp**（95% CI [+22.50, +35.70] pp，母体分层配对双侧精确符号翻转检验 p = 2.72 × 10⁻¹⁵）。同组母体会竞争评估名额。以整组为翻转单位时，五组差值均为正，双侧 p = 0.0625，已是五组可达到的最小值。

Q_rob 衡量能量扰动下的竞争相稳健性。表中采用[单轨独立竞争](docs/EDITOR_V5_NOLLM.md#逐池及合计)，闭环编辑保留 70 个候选。原终轮采用同池联合竞争，保留 69 个。闭环编辑与化学替位的 Q_rob 差异未达到显著水平。

闭环编辑得到 81 个按池累计的新骨架代表 K，另有 537 个严格命中在可核对的历史几何中未见（T_fresh）。

### 池 3 四轨对照

| 轨道 | 严格命中 / 200 | 深稳命中 | API 美元/千次评估 |
|---|---:|---:|---:|
| 开放启发式 `no_llm_open` | 34/200（17.0%） | 16 | 0.00 |
| 化学替位 `no_llm_rule` | 58/200（29.0%） | 24 | 0.00 |
| 单轮编辑 `v4_clean` | 101/200（50.5%） | 51 | 5.33 |
| 闭环编辑 `v5_react` | **136/200（68.0%）** | 52 | 15.03 |

池 3 是唯一具备四轨配对数据的母体池。闭环编辑比单轮编辑多获得 35 个严格命中，其中浅稳区净增 34 个。深稳命中从 51 增至 52，高置信候选从 48 增至 49，两项差异均未达到显著水平。

按保存胞分类，净增的 35 个命中均来自 TSM。按编辑起点统计，续编历史子代、从母体编辑和新建晶胞分别净增 32、1 和 2 个。这些分组描述同一批候选，不能跨维度相加。闭环修订稿命中 39 个，因被替换的首稿未逐一配对弛豫，无法据此估算复审的独立贡献。

池 3 的闭环产率在五池中最高，该池的单轮与闭环差值不能直接外推至其他母体池。

### 方法演进

| 阶段 | 实验设计 | 主要结果 |
|---|---|---|
| v2 | 63 个母体，比较自审与工具辅助 | 填充相容候选 6 对 2，p = 0.50 |
| v3.1 | 126 个稳定母体，考察静态诊断与骨架约束 | 严格命中 415/1,824（22.75%） |
| v4 | 固定第二波候选，依据静态测量重新分席 | 严格命中率 25.31% → 30.56% |
| v5 | 保护合格首稿，沿多个历史子代续编 | 五池严格命中率 55.5% |
| v6 · `C` | 自适应复审，缺测 185 席 | 回放估计 49.65%，13.76 美元/千次评估 |
| v6 · `wave_w2` | 仅第二波复审，缺测 286 席 | 回放估计 48.45%，11.37 美元/千次评估 |

各阶段的母体、任务与评估预算密度不同，不能将跨阶段产率差异归因于版本变化。v6 使用历史轨迹离线回放，产率包含缺测记录的插补值，费用保留首稿开销、扣除省去的复审并补估新增复审。两者均未经新一轮完整运行验证。

[v5 终轮实验](docs/EDITOR_V5_FINAL.md) · [无模型对照](docs/EDITOR_V5_NOLLM.md) · [v6 回放方法](docs/EDITOR_V6_FUSION_SIM.md#如何重排与处理未测席)

## Interactive Report

下载完整仓库后，用浏览器打开[本地离线报告](report.html)。

报告包含结果与指标、系统架构、理化特征、实验对比四个页面。可切换累计命中曲线、查看配对统计，并检视具体编辑程序及其物理反馈。

晶胞检视器默认展示终轮闭环编辑的 1,000 条评估记录，其中 980 条通过交付检查，覆盖 978 种约化化学式。选择“全部记录”可检索跨实验的 1,496 条评估记录。记录数不代表不同晶体或化学式的数量。可比较母体、编辑初态与弛豫终态，下载所选晶胞的 CIF 或 JSON 文件，或将筛选结果导出为 CSV。CSV 中 `T_fresh` 留空表示该记录未提供历史新颖性标记，`0` 表示未满足该指标。

## Verification & Artifacts

在仓库根目录执行 `bash generate.sh --verify`，可使用 Python 标准库离线核对公开结果表、统计比较、文档与报告产物。

| 文件与目录 | 内容 |
|---|---|
| [experiments/editor_v5_final_1000f/](experiments/editor_v5_final_1000f/) | 终轮结构记录、分池结果与配对统计 |
| [experiments/editor_v5_nollm_1000f/](experiments/editor_v5_nollm_1000f/) | 五池无模型对照、分席记录与统计检验 |
| [tables/](tables/) | v6 回放的科学指标、费用与时序 |
| [data/](data/) | 母体、候选晶胞、报告数据与基准摘要 |
| [scripts/](scripts/) | 报告构建、离线核验及浏览器回归测试 |
| [docs/](docs/) | 实验方法、评价口径与运行说明 |

### 复现范围

| 任务 | 所需资源 | 是否需要模型权重 | 是否需要在线 API | 当前公开复现程度 |
|---|---|---|---|---|
| 产物核验（Artifact Verification） | 仓库跟踪文件、Python 标准库 | 否 | 否 | 可核对公开计数、配对统计和文件一致性 |
| 报告重建（Report Reproduction） | 公开表、基准摘要、已发布晶胞、模板与脚本 | 否 | 否 | 可逐字节重建报告和配套产物 |
| 工作流重跑（Workflow Re-execution） | 母体、科学依赖、MP 相图及索引、模型资源 | 是 | 仅 LLM 策略需要 | 可运行新的单策略搜索，结果可能不同 |
| 历史精确复现（Exact Historical Reproduction） | 原始请求与响应、完整轨迹、历史库、盲评划分与记录、逐请求回执 | 重新计算物理量时需要 | 读取历史记录无需在线调用 | 原始材料未完整公开，无法逐步重建 |

在线策略依赖支持严格 JSON Schema、显式缓存与分项用量回执的 Responses 服务。历史配置为 `gpt-6.3-astra`、`low` 推理强度。详见[服务与计费要求](docs/USAGE.md#凭据与计费)及[公开数据边界](docs/USAGE.md#公开数据边界)。

## Quick Start

推荐使用 Python 3.11 或 3.12。首次建立 MP 索引约需 10 GiB 可用内存。以下命令均在仓库根目录执行。

| 任务 | 命令 | 说明 |
|---|---|---|
| 离线核验 | `bash generate.sh --verify` | 无需模型权重或 API 凭据 |
| 重建报告 | `bash generate.sh --build-report` | 从公开表格及结构记录生成离线报告 |
| 安装环境与资源 | `bash generate.sh --setup` | 安装科学依赖并建立本地索引 |
| 冒烟测试 | `bash generate.sh --smoke-test` | 检查单个母体及物理计算工具 |
| 无模型试跑 | `bash generate.sh --run --track no_llm_open` | 使用开放启发式生成候选 |
| 配置模型 | `bash generate.sh --API setup` | 配置模型端点与本地凭据 |
| 闭环编辑试跑 | `bash generate.sh --run --track v5_react --allow-paid --budget-usd 1` | 调用在线模型，可能计费 |
| 单元测试 | `bash generate.sh --test` | 检查核心逻辑、隔离机制与资源配置 |
| 报告测试 | `bash generate.sh --test-report` | 需要 Playwright 和 Chromium |

默认试跑使用池 1 的一个母体和一波预算。在线调用须显式启用 `--allow-paid`。本地预算限制按项目记录的费率估算，实际费用以服务端账单为准。

详见[运行指南](docs/USAGE.md)。

## Repository Structure

| 路径 | 职责 |
|---|---|
| `runtime/src/crystal_editor/agent/` | 闭环编辑、批次调度与双速复审 |
| `runtime/src/crystal_editor/llm/` | 模型通信、上下文缓存与费用记录 |
| `runtime/src/crystal_editor/memory/` | 母体谱系、历史子代与骨架配额 |
| `runtime/src/crystal_editor/tools/` | 编辑程序执行与静态诊断 |
| `runtime/src/crystal_editor/physics/` | 结构弛豫、拓扑预测与封存后评价 |
| `runtime/src/crystal_editor/baselines/` | 无模型对照与历史轨迹回放 |
| `runtime/resources/` | 科学资源清单与本地索引 |
| `experiments/` | v5 封存结果表 |
| `tables/` | v6 离线回放结果表 |
| `data/` | 母体、候选结构与报告数据 |
| `scripts/` | 安装、核验、报告生成与前端测试 |
| `tests/` | 核心逻辑与隔离测试 |
| `assets/` | 架构图、图表、样式与本地依赖 |
| `docs/` | 方法说明与运行指南 |
| `generate.sh` | 统一命令入口 |
| `report.html` | 离线交互报告 |

## References

- **晶体生成与搜索** · [CrystalFormer](https://arxiv.org/abs/2403.15734) · [MatLLMSearch](https://arxiv.org/abs/2502.20933) · [MatLLMSearch 源码](https://github.com/JingruG/MatLLMSearch)
- **机器学习势与相图** · [CHGNet Python 包 0.4.2](https://pypi.org/project/chgnet/0.4.2/) · [Materials Project 固定相图](https://figshare.com/ndownloader/files/48241624)
- **拓扑分类与评估** · [Kaggle V5 评估资源](https://www.kaggle.com/datasets/quantllm/mindnone-matgen/versions/5) · [DC-XB / XBERT](https://github.com/haosheng-21/DC-XB-model)
- **封存后新颖性评价** · [5,000 条参考结构](https://drive.google.com/file/d/14e5p3EoKzOHqw7hKy8oDsaGPK6gwhnLV/view?usp=sharing)

## License

本仓库源码与脚本采用 [MIT License](LICENSE)。随仓提供 [KaTeX](assets/vendor/katex/LICENSE)、[Lora](assets/vendor/fonts/OFL-Lora.txt) 和 [Poppins](assets/vendor/fonts/OFL-Poppins.txt) 的许可文本。外部数据、模型权重与上游代码的来源和已知授权信息见[资源清单](runtime/resources/manifest.json)。
