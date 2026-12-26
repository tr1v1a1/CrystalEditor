# CrystalEditor

**Physics-Guided Closed-Loop Crystal Editing with Large Language Models**

## Introduction

CrystalEditor 从母体晶胞出发，由语言模型直接编写 `9 + N` 离散编辑程序，改变对称等价位点的占据、原子坐标与晶格。模型用 4 件零代理静态物理仪器诊断草稿，在同一母体的对话中修订程序，并依据多轮结构弛豫的反馈继续编辑。五个母体池共含 240 个母体（根），每轨预算为 1,000 个正式评估席（F）。闭环轨 `v5_react` 的严格命中率为 **55.5%（555 / 1,000）**，较化学替位基线提高 **29.10 个百分点（+29.10 pp）**。这些结果来自机器学习势 CHGNet、对称性拓扑代理模型 XBERT 和搜索封存后的盲评，尚未经包含自旋轨道耦合的第一性原理计算（DFT+SOC）验证。

## Agent Architecture

<p align="center"><img src="assets/architecture.svg" alt="CrystalEditor Closed-Loop Architecture" width="760"></p>

- [`llm/`](runtime/src/crystal_editor/llm/) 为每个母体维护独立对话，按固定前缀追加观测，校验结构化响应并核算请求费用。
- [`tools/`](runtime/src/crystal_editor/tools/) 执行 `sub`、`set`、`swap`、`tile`、`vac`、`add`、`shift`、`strain`、`shear` 九种原语。`N` 可从头指定晶格与全部位点，每根每波至多一席。
- [`memory/`](runtime/src/crystal_editor/memory/) 记录已试结构和骨架配额，按静态测量排序，预留约 10% 的探索席。每根每波最多 4 席，同一匿名骨架最多 5 席。
- [`agent/`](runtime/src/crystal_editor/agent/) 依次组织起草、静态测量、复审、分席与正式弛豫。复审保留符合保护条件的首稿，后续各波可从同根的多个弛豫子代继续编辑。
- [`physics/`](runtime/src/crystal_editor/physics/) 处理周期几何、Materials Project（MP）凸包、能量与力计算及三种晶胞的拓扑分类。盲评只在搜索封存后运行。
- [`baselines/`](runtime/src/crystal_editor/baselines/) 实现独立的开放启发式与化学替位对照，并利用封存数据回放双速复审策略。语言模型轨不调用规则生成器补位。

**静态诊断**由 `inspect_crystal_anatomy`、`dry_run_edit_program`、`check_physics_priors` 与 `inspect_hull_subsystem` 完成，分别检查晶体局部环境、试执行编辑、检验物理先验和求解竞争相组合。四件仪器均不调用预测模型。凸包查询仅使用冻结的 154,718 条 MP 条目。

**搜索与盲评隔离。** 搜索只读取匿名母体和本轨允许的物理反馈。审计钩子禁止读取历史答案、其他轨道结果、盲评模型与 5,000 条参考结构。封存后才判定参考库新颖性、核对历史几何并计算独立带隙评分 `G_eval`。

## Results

### 五池受控主对照（1,000 预算席 / 轨）

每池 48 根，A、B、C 三层分别为 22、3、23 根。各轨共享母体和分席规则，三波各有 96、52、52 席。实派 F 包含失败席，静态测量不占 F。**预算产率**将空席计为零命中，**T/F** 以实派席数为分母。

| 轨道 | T / 预算 | 实派 F | 空席 | T/F | 深稳 T | I | Q_rob | TI_fill | K | API 美元/千 F |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `no_llm_open` | 183/1,000 · 18.3% | 1,000 | 0 | 18.3% | 107 | 96 | 46 | 18 | 23 | 0.00 |
| `no_llm_rule` | 264/1,000 · 26.4% | 977 | 23 | 27.0% | 138 | 117 | 61 | 55 | 3 | 0.00 |
| `v5_react` | **555/1,000 · 55.5%** | 1,000 | 0 | 55.5% | 234 | 213 | 70 | 103 | 81 | 14.98 |

**严格命中 T** 要求结构有效交付、通过质量检查、组成和结构相对参考库均新颖、预测分解能相对冻结 MP 凸包小于零，且 XBERT 对保存胞的分类为 `TI_or_TCI` 或 `TSM`。深稳 T 另要求分解能 ≤ −25 meV/atom。I 进一步约束最大力及原胞、常规胞预测，Q_rob 再检验三视图一致性、物理条件和竞争相扰动下的稳定性。TI_fill 指填充相容的绝缘体类 T，K 为逐池累计的新骨架代表数。详见[终点定义](docs/EDITOR_V5_FINAL.md)。

- **配对效应。** 相对化学替位 `no_llm_rule`，闭环轨每千个预算席多得到 291 个 T。按池及 A/B/C 层对根配对重采样 20,000 次，差值为 **+29.10 pp**，95% CI 为 **[+22.50, +35.70] pp**，根级双侧精确符号翻转检验 p = 2.72 × 10⁻¹⁵。改用各轨固定的实派分母，差值为 +28.48 pp。
- **池间变异。** 五个池的差值均为正。同一波内各根竞争席位，根间结果相关。按整池翻转符号，五池可达的最小双侧 p = 0.0625，尚未达到 5% 显著性水平。
- **竞争相口径。** 表中 Q_rob 在每池内按单轨计算，闭环轨合计 70 个。原终轮将同池两轨的候选合并竞争，得到 69 个。闭环轨的 555 个 T 中，537 个在可核对的历史几何中未见。Q_rob 与两档带隙评分达标率的根级差值区间均含零。
- **联合盲评。** 四轨共实派 3,177 席，开放启发式轨有一席因资源限制失败。对 3,176 个有效终态和 240 个母体联合去污染后，五项交集均为零。`G_eval` 验证集 AUROC 为 **0.9518**，原终轮 1,200 席单独拟合为 **0.9514**。该指标衡量带隙标签的排序能力，无法证实拓扑性质。

### 同池四轨受控阶梯（仅池 3，200 预算席 / 轨）

| 轨道 | T / 预算 | 实派 F | 空席 | T/F | 深稳 T | I | Q_rob | TI_fill | K | API 美元/千 F |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `no_llm_open` | 34/200 · 17.0% | 200 | 0 | 17.0% | 16 | 16 | 8 | 3 | 3 | 0.00 |
| `no_llm_rule` | 58/200 · 29.0% | 194 | 6 | 29.9% | 24 | 21 | 9 | 8 | 0 | 0.00 |
| `v4_clean` | 101/200 · 50.5% | 200 | 0 | 50.5% | 51 | 48 | 24 | 25 | 12 | 5.33 |
| `v5_react` | **136/200 · 68.0%** | 200 | 0 | 68.0% | 52 | 49 | 13 | 25 | 21 | 15.03 |

池 3 的预算产率依次为 **17.0% → 29.0% → 50.5% → 68.0%**。化学替位至单轮 `v4_clean` 提高 21.50 pp，单轮至闭环提高 17.50 pp。后一步净增 35 个 T，深稳 T 仅从 51 增至 52，TI_fill 均为 25。池 3 恰为 v5 产率最高的一池，其余四池未运行 `v4_clean`。这些差值仅适用于池 3，也无法单独归因于复审、子代选择或新建晶胞。

两表的计数来自[联合盲评汇总](experiments/editor_v5_nollm_1000f/tables/summary.csv)，区间与检验见[配对统计](experiments/editor_v5_nollm_1000f/tables/paired.csv)。[API 费用](experiments/editor_v5_final_1000f/tables/resources.csv)按每千个实派 F 折算，不含物理计算成本。池 3 已计入五池合计。

### 方法演进与双速离线回放

| 阶段 | 设计与比较范围 | 结果 |
|---|---|---|
| v2 | 63 根配对，TI 任务每轨 504 F | 自审与工具轨分别得到 6、2 个 TI_fill，双侧 p = 0.50 |
| v3.1 | 126 根，稳定母体与双向骨架隔离 | 415/1,824 个 T，T/F 为 22.75% |
| v4 | 冻结第二波候选，按静态测量重新分配 36 席 | T/F 从 25.31% 增至 30.56%。新面板上 v3.1 单轮、v4 单轮和 v4 工具轨各 96 F，T 分别为 11、17、20 |
| v5 | 同根多轮修订、首稿保护和多支系续编 | 五池 T/F 依次为 39.0%、52.5%、68.0%、55.5%、62.5%，合计 55.5% |
| v6 · `C` | 默认自适应策略，按首稿静态结果与骨架配额决定复审 | T/F 点估计 49.65%，185 席缺测，估计 13.76 美元/千 F |
| v6 · `wave_w2` | 仅第二波复审 | T/F 点估计 48.45%，286 席缺测，估计 11.37 美元/千 F |

各阶段母体、任务与预算密度不同，[早期实验汇总](data/baseline.json)仅用于说明方法演进。v6 固定各波实际进入的母体和首稿，重排评估席位。缺测席按同池实测首稿在对应分层和静态档位的命中频率估算。两项费用均保留原首稿账单并补计新增复审。若改用压缩前缀，`C` 估计为 13.71 美元/千 F。若省去快波的解释文本，`wave_w2` 理论上为 9.79 美元/千 F。这些回放结果尚无独立新实验验证。

公开材料包括 [v5 终轮说明](docs/EDITOR_V5_FINAL.md)与 [13 张表](experiments/editor_v5_final_1000f/tables/)、[无模型对照说明](docs/EDITOR_V5_NOLLM.md)与 [6 张表](experiments/editor_v5_nollm_1000f/tables/)，以及 [v6 回放说明](docs/EDITOR_V6_FUSION_SIM.md)与[成本](tables/editor_v6_resources.csv)、[终点](tables/editor_v6_science.csv)、[逐波时序](tables/editor_v6_waves.csv)三张表。

## Quick Start

在仓库根目录执行下列命令。仅核对公开结果可直接运行第一项，无需安装模型或下载物理资源。

| 任务 | 命令 |
|---|---|
| 用 Python 标准库离线核验公开表、文档及报告产物 | `bash generate.sh --verify` |
| 安装依赖和资源，建立 MP 索引并验收环境 | `bash generate.sh --setup`（同 `--init`） |
| 从已有目录校验并链接资源 | `bash generate.sh --setup-resources --link-from DIR` |
| 离线检查环境、模型与索引 | `bash generate.sh --check-env` |
| 用一个母体检查凸包、CHGNet 与 XBERT | `bash generate.sh --smoke-test` |
| 运行开放启发式 | `bash generate.sh --run --track no_llm_open --pool 1 --roots 1 --waves 1` |
| 运行化学替位 | `bash generate.sh --run --track no_llm_rule --pool 1 --roots 1 --waves 1` |
| 交互配置模型端点与密钥 | `bash generate.sh --API setup` |
| 运行 v5 闭环（计费） | `bash generate.sh --run --track v5_react --roots 1 --waves 1 --allow-paid --budget-usd 1` |
| 运行 v6 双速策略（计费） | `bash generate.sh --run --track v6_fusion --gear wave_w2 --roots 2 --waves 3 --allow-paid --budget-usd 1` |
| 运行单元测试与隔离测试 | `bash generate.sh --test` |
| 离线生成本地报告 | `bash generate.sh --build-report` |
| 用离线 Chromium 验收 11 种视口宽度 | `bash generate.sh --test-report` |

**运行环境。** 推荐 Linux 和 Python 3.12 或 3.11。初始化优先使用 uv，也可用 venv 与 pip。首次建立 MP 索引约需 10 GiB 可用内存，建议单进程执行。已有资源可用 `bash generate.sh --setup --link-from DIR`，目录需包含 `kaggle_v5/` 和参考 CSV。仅安装测试依赖可运行 `bash scripts/setup_env.sh`，浏览器验收另需 `.venv/bin/python -m playwright install chromium`。

**计算与计费。** 仪器检查和无模型搜索会执行真实 CPU 计算。LLM 轨要求显式授权 `--allow-paid`。`--budget-usd` 按项目记录的历史费率预留费用，实际账单以服务端为准。基线使用 `gpt-6.3-astra` 和 `low` 推理强度，计费表仅支持该模型及其有效日期快照。`--API setup --test` 会发送一次可能计费的请求。

**凭据管理。** `API_BASE_URL`、`MODEL`、`API_KEY` 和 `REASONING_EFFORT` 可通过环境变量或本地 `.api.env`（权限 `0600`）提供，环境变量优先。`--API setup --show` 脱敏显示配置。网关默认直连，显式代理使用 `CRYSTAL_HTTPS_PROXY`。

**复现范围。** `--pool 1` 至 `--pool 5` 各自独立，`--roots 48 --waves 3` 对应一池 200 席预算。v6 默认使用 `C`，示例显式选择 `wave_w2`。小规模运行可能因配额不足提前结束。运行记录保存在 `runs/`，单次搜索无法给出跨轨盲评结论。完整复算历史新颖性、联合去污染与逐请求回放还需未随仓分发的历史结构、数据划分与原始回执。

## Repository Structure

```text
CrystalEditor/
├── runtime/                      # 运行代码与本地资源
│   ├── src/crystal_editor/       # 晶体编辑智能体
│   │   ├── agent/                # 闭环控制与波次调度
│   │   ├── llm/                  # 对话协议、模型请求与计费
│   │   ├── memory/               # 结构去重、排序与分席
│   │   ├── tools/                # 编辑语法与静态诊断
│   │   ├── physics/              # 物理计算、搜索隔离与盲评
│   │   ├── baselines/            # 无模型基线与离线回放
│   │   ├── cli.py                # 搜索参数与单池执行
│   │   └── __main__.py           # Python 包入口
│   └── resources/                # 资源清单、外部模型与本地索引
├── scripts/                      # 环境配置、数据核验与报告生成
├── tests/                        # 单元测试与冷启动隔离测试
├── experiments/                  # v5 终轮与无模型对照的公开结果表
├── tables/                       # v6 双速回放表
├── data/                         # 匿名母体、基线统计与示例结构
├── assets/                       # 架构图、交互脚本、样式与字体
├── docs/                         # 实验设计、统计方法与结果说明
├── requirements.txt              # Python 依赖
├── generate.sh                   # 安装、验证与运行入口
└── editor.sh                     # 兼容命令入口
```

## References

- **晶体生成与搜索** · [CrystalFormer](https://arxiv.org/abs/2403.15734) · [MatLLMSearch](https://arxiv.org/abs/2502.20933) · [MatLLMSearch 源码](https://github.com/JingruG/MatLLMSearch)
- **机器学习势与相图** · [CHGNet 0.4.2](https://pypi.org/project/chgnet/0.4.2/) · [Materials Project 固定相图](https://figshare.com/ndownloader/files/48241624)
- **拓扑分类与评估** · [Kaggle V5 评估器与 XBERT](https://www.kaggle.com/datasets/quantllm/mindnone-matgen/versions/5) · [DC-XB / XBERT](https://github.com/haosheng-21/DC-XB-model)
- **封存后新颖性对照** · [5,000 条参考结构](https://drive.google.com/file/d/14e5p3EoKzOHqw7hKy8oDsaGPK6gwhnLV/view?usp=sharing)仅供搜索封存后评估。

## License

本仓库源码与脚本采用 [MIT License](LICENSE)。`assets/vendor/` 中的字体和 KaTeX 遵循随包许可。外部数据、模型权重与上游代码遵循各自的许可条款，来源见[资源清单](runtime/resources/manifest.json)。
