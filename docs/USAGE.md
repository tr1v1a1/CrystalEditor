# CrystalEditor 运行指南

在仓库根目录运行 `bash generate.sh --verify` 即可离线核对公开结果表、文档和报告产物，只需 Python 标准库。在浏览器中直接打开[交互报告](../report.html)无需配置任何模型。

## 复现范围

| 任务 | 所需资源 | 是否需要模型权重 | 是否需要在线 API | 当前公开复现程度 |
|---|---|---|---|---|
| 产物核验（Artifact Verification） | 仓库跟踪文件、Python 标准库 | 否 | 否 | 可核对公开计数、配对统计和文件一致性 |
| 报告重建（Report Reproduction） | 公开表、基准摘要、已发布晶胞、模板与脚本 | 否 | 否 | 可逐字节重建报告和配套产物 |
| 工作流重跑（Workflow Re-execution） | 母体、科学依赖、MP 相图及索引、模型资源 | 是 | 仅 LLM 策略需要 | 可运行新的单策略搜索，结果可能不同 |
| 历史精确复现（Exact Historical Reproduction） | 原始请求与响应、完整轨迹、历史库、盲评划分与记录、逐请求回执 | 重新计算物理量时需要 | 读取历史记录无需在线调用 | 原始材料未完整公开，无法逐步重建 |

## 公开数据边界

- **产物核验**。两套 v5 表保留正式评估记录及按母体汇总的计数，三张 v6 表保留回放结果。可以从逐条记录复核 v5 产率、分层配对差异及费用汇总。历史阶段的部分比较只提供[基准摘要](../data/baseline.json)，无法从摘要恢复原始配对观测。
- **报告重建**。[构建脚本](../scripts/build_report.py)读取已发布的 [`data/crystals.js`](../data/crystals.js) 作为晶胞来源，按终轮评估编号核对并写回组别。重新生成网页不会从结果表推断缺失的原子坐标。请保留这份输入及本地脚本、样式、字体和 KaTeX。
- **工作流重跑**。命令行从 [240 个母体](../data/roots.json)中选择一组，启动一次新的单策略搜索。无 LLM 策略仍需要本地物理模型。搜索结束时，`runs/` 下的 `sealed.json` 记录各轮预算、实际评估数、空缺和模型费用。独立盲评需要额外材料。运行 `v6_fusion` 会执行新搜索，不能用它重放已发表的 v6 结果。
- **历史精确复现**。仓库未分发原始模型请求与响应、完整冻结轨迹、候选筛选及物理计算的逐项回执、完整历史晶体库、去污染后的数据划分、原始盲评记录和逐请求费用回执。公开结果支持核对已记录的标签、计数及汇总关系，无法独立重做历史结构匹配、盲评拟合、缺测候选的逐项插补或服务端对账。重新调用同名模型也不能补回这些记录。

## 方法演进

| 阶段 | 实验设计 | 主要结果 |
|---|---|---|
| v2 | 63 个母体，比较自审与工具辅助 | 填充相容候选 6 对 2，p = 0.50 |
| v3.1 | 126 个稳定母体，考察静态诊断与骨架约束 | 严格命中 415/1,824（22.75%） |
| v4 | 固定第二轮候选，依据静态测量重新分配评估名额 | 严格命中率 25.31% → 30.56% |
| v5 | 保护合格首稿，沿多个历史子代继续编辑 | 5 组母体严格命中 555/1,000（55.5%） |
| v6 | 对历史记录分别模拟自适应复审和仅第二轮复审 | 估计产率为 49.65% 和 48.45%，分别插补 185 和 286 条缺测记录 |

各阶段的母体、任务与评估预算不同，不能把跨阶段的产率差异归因于版本变化。早期结果见[基准摘要](../data/baseline.json)。v5 的[配对实验](EDITOR_V5_FINAL.md#配对差来自哪些候选)和[无模型对照](EDITOR_V5_NOLLM.md#逐池及合计)为实测结果。v6 的[离线回放](EDITOR_V6_FUSION_SIM.md#如何重排与处理未测席)含插补估计，未经完整重跑验证。

## 环境与资源

推荐 Linux 和 Python 3.11 或 3.12。安装脚本优先使用 uv，也可用 venv 和 pip。首次建立 Materials Project（MP）索引约需 10 GiB 可用内存，建议单进程执行。

| 任务 | 命令 |
|---|---|
| 安装依赖与资源，建立 MP 索引并检查环境 | `bash generate.sh --setup`（同 `--init`） |
| 安装时复用已有资源 | `bash generate.sh --setup --link-from DIR` |
| 链接并校验已有资源，按需建立 MP 索引 | `bash generate.sh --setup-resources --link-from DIR` |
| 离线检查环境、模型和索引 | `bash generate.sh --check-env` |
| 用一个母体检查凸包、CHGNet 和 XBERT | `bash generate.sh --smoke-test` |

`DIR` 需包含 `kaggle_v5/` 和参考 CSV。静态测量、弛豫和无 LLM 搜索都会执行实际的 CPU 计算。[资源清单](../runtime/resources/manifest.json)记录外部文件的来源、版本和校验值。

[依赖清单](../requirements.txt)固定的 Python 包是 `chgnet==0.4.2`。[本地计算模块](../runtime/src/crystal_editor/physics/local_physics.py)调用 `CHGNet.load(model_name="0.3.0", use_device="cpu")`，加载在 MPtrj 上预训练的 **CHGNet 0.3.0** 权重。权重位于已安装包的 `pretrained/0.3.0/chgnet_0.3.0_e29f68s314m37.pth.tar`，由[环境检查脚本](../scripts/check_env.py)核验。XBERT 分类器、特征文件和固定 MP 相图另行安装。5,000 条参考记录用于名单冻结后的盲评，搜索期间禁止读取。

## 凭据与计费

运行 `bash generate.sh --API setup` 交互配置模型端点与密钥。可通过环境变量或本地 `.api.env`（权限 `0600`）提供 `API_BASE_URL`、`MODEL`、`API_KEY` 和 `REASONING_EFFORT`，环境变量优先。网关默认直连，使用代理时设置 `CRYSTAL_HTTPS_PROXY`。

- `bash generate.sh --API setup --show` 脱敏显示配置。
- `bash generate.sh --API setup --test` 会发送一次可能计费的请求。交互配置结束时也会询问是否发送测试请求。

在线搜索要求服务同时符合[请求协议](../runtime/src/crystal_editor/llm/gateway.py)与[用量核算规则](../runtime/src/crystal_editor/llm/editor_budget.py)。支持一般文本生成或仅支持 Chat Completions 的端点不能满足这些要求。

| 项目 | 客户端要求 |
|---|---|
| 模型和推理 | 历史配置为 `gpt-6.3-astra` 和 `low`。计费表只接受该名称或带有效 `-YYYY-MM-DD` 后缀的同名快照。指定快照时返回的模型名必须一致。`REASONING_EFFORT` 支持 `low`（默认）和 `medium`。 |
| 端点和响应 | HTTPS 基址，使用 Bearer 认证，向 `/responses` 提交请求。客户端会去掉基址末尾已有的 `/responses` 后再拼接。请求含 `input`、`reasoning.effort`、`text.format`（严格 `json_schema`）、`max_output_tokens`、`store=false` 和 `service_tier=default`。成功响应需含实际模型名、完成状态、`output_text` 内容及 `usage`。 |
| 显式缓存 | 消息使用 `prompt_cache_breakpoint`，请求使用 `prompt_cache_options`，模式为 `explicit`，有效期为 `30m`。探测请求必须报告一次缓存写入或读取。 |
| 用量回执 | `usage` 需含 `input_tokens`、`output_tokens`、`total_tokens` 和 `output_tokens_details.reasoning_tokens`。其中 `input_tokens_details` 需含 `cached_tokens`、`cache_write_tokens` 以及 `cache_write_tokens_details` 下的 `ttl_30m_tokens`、`ttl_12h_tokens`。 |

在线核算要求写入分项之和等于总写入量，12 小时写入量为零，输入与输出之和等于总用量。普通输入量为总输入减去缓存读取和写入。按项目冻结费率，每百万 token 的普通输入、30 分钟写入、缓存读取、输出分别为 8、10、0.40、40 美元。推理 token 已包含在输出中，不重复计费。

LLM 搜索须用 `--allow-paid` 显式授权。`--budget-usd` 默认 1 美元，按上述历史费率限制本地费用预留。实际费用以服务端账单为准。服务是否提供相同模型、缓存行为及字段需由运行者确认，回执不兼容时即使本地核算失败，已发送的请求仍可能产生费用。

## 单策略试跑

安装资源后，运行 `bash generate.sh --demo` 即可试跑下表的开放启发式搜索。示例固定使用第一组的一个母体和一轮评估，仅调用本地物理模型。自定义参数请用 `--run`。

| 轨道 | 命令 |
|---|---|
| 开放启发式 | `bash generate.sh --run --track no_llm_open --pool 1 --roots 1 --waves 1` |
| 化学替位 | `bash generate.sh --run --track no_llm_rule --pool 1 --roots 1 --waves 1` |
| v5 闭环（计费） | `bash generate.sh --run --track v5_react --roots 1 --waves 1 --allow-paid --budget-usd 1` |
| v6 双速（计费） | `bash generate.sh --run --track v6_fusion --gear wave_w2 --roots 2 --waves 3 --allow-paid --budget-usd 1` |

`--pool 1` 至 `--pool 5` 分别选择五个独立的母体池。`--roots 48 --waves 3` 对应单池 200 次正式评估的预算。小规模运行可能因配额不足提前结束。v6 默认采用自适应策略 `C`，示例选择仅在第二波复审的 `wave_w2`。

用 `bash generate.sh --help` 查看命令入口，用 `bash generate.sh --run --help` 查看策略、母体数量和预算参数。`--gear` 仅适用于 `v6_fusion`。

## 离线报告与测试

[项目概览](../README.md#interactive-report)链接的晶胞检视器默认展示闭环编辑的 1,000 条评估记录，其中 980 条通过交付检查，覆盖 978 种约化化学式。选择“全部记录”可检索跨实验的 1,496 条记录。同一化学式可以有多条记录。导出 CSV 时，`T_fresh` 留空表示缺少历史新颖性标记，`0` 表示未满足该指标。

`bash scripts/setup_env.sh` 会安装 `requirements.txt` 中的全部依赖，包括科学计算和测试依赖。离线报告测试只需另备 html5lib、Playwright 及其匹配的 Chromium。若使用上述环境，可运行 `.venv/bin/python -m playwright install chromium` 安装浏览器。核验和重建报告均无需执行资源安装。

| 任务 | 命令 |
|---|---|
| 运行单元测试与隔离测试 | `bash generate.sh --test` |
| 离线生成本地报告 | `bash generate.sh --build-report` |
| 逐字节核对已生成的报告及配套文件 | `bash generate.sh --build-report --check` |
| 用离线 Chromium 验收 11 种视口宽度 | `bash generate.sh --test-report` |
