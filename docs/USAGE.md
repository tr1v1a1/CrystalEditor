# CrystalEditor 运行指南

在仓库根目录运行 `bash generate.sh --verify` 即可离线核对公开结果表、文档和报告产物，只需 Python 标准库。

## 环境与资源

推荐 Linux 和 Python 3.11 或 3.12。安装脚本优先使用 uv，也可用 venv 和 pip。首次建立 Materials Project（MP）索引约需 10 GiB 可用内存，建议单进程执行。

| 任务 | 命令 |
|---|---|
| 安装依赖与资源，建立 MP 索引并检查环境 | `bash generate.sh --setup`（同 `--init`） |
| 安装时复用已有资源 | `bash generate.sh --setup --link-from DIR` |
| 仅校验并链接已有资源 | `bash generate.sh --setup-resources --link-from DIR` |
| 离线检查环境、模型和索引 | `bash generate.sh --check-env` |
| 用一个母体检查凸包、CHGNet 和 XBERT | `bash generate.sh --smoke-test` |

`DIR` 需包含 `kaggle_v5/` 和参考 CSV。仪器检查和无 LLM 搜索都会执行实际的 CPU 计算。

## 凭据与计费

运行 `bash generate.sh --API setup` 交互配置模型端点与密钥。可通过环境变量或本地 `.api.env`（权限 `0600`）提供 `API_BASE_URL`、`MODEL`、`API_KEY` 和 `REASONING_EFFORT`，环境变量优先。网关默认直连，使用代理时设置 `CRYSTAL_HTTPS_PROXY`。

- `bash generate.sh --API setup --show` 脱敏显示配置。
- `bash generate.sh --API setup --test` 会发送一次可能计费的请求。

LLM 搜索须用 `--allow-paid` 显式授权。`--budget-usd` 按项目记录的历史费率限制本地预留费用，实际账单以服务端为准。基线使用 `gpt-6.3-astra` 和 `low` 推理强度，计费表仅支持该模型及其有效日期快照。

## 试跑与复现范围

| 轨道 | 命令 |
|---|---|
| 开放启发式 | `bash generate.sh --run --track no_llm_open --pool 1 --roots 1 --waves 1` |
| 化学替位 | `bash generate.sh --run --track no_llm_rule --pool 1 --roots 1 --waves 1` |
| v5 闭环（计费） | `bash generate.sh --run --track v5_react --roots 1 --waves 1 --allow-paid --budget-usd 1` |
| v6 双速（计费） | `bash generate.sh --run --track v6_fusion --gear wave_w2 --roots 2 --waves 3 --allow-paid --budget-usd 1` |

`--pool 1` 至 `--pool 5` 分别选择五个独立的母体池。`--roots 48 --waves 3` 对应单池 200 次正式评估的预算。小规模运行可能因配额不足提前结束。v6 默认采用自适应策略 `C`，示例选择仅在第二波复审的 `wave_w2`。

运行记录保存在 `runs/`。单次搜索无法给出跨轨盲评结论。完整复算历史新颖性、联合去污染与逐请求回放还需未随仓分发的历史结构、数据划分和原始回执。

## 离线报告与测试

仅安装测试依赖可运行 `bash scripts/setup_env.sh`。浏览器验收另需运行 `.venv/bin/python -m playwright install chromium`。

| 任务 | 命令 |
|---|---|
| 运行单元测试与隔离测试 | `bash generate.sh --test` |
| 离线生成本地报告 | `bash generate.sh --build-report` |
| 用离线 Chromium 验收 11 种视口宽度 | `bash generate.sh --test-report` |
