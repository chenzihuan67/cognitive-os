# A10 独立验收与 Windows / RTX 3090 实机交接手册（E3）

基线分支：`dev/unified-task-core-20270101-t0b`（研究基线 `912afec1728c262d11d875e6127d957103fffc4e`）。  
证据分级严格区分：`E1`（单元/合成）、`E2`（隔离真实应用与 Linux Chromium）、`E3`（所有者实机 Windows + RTX 3090 + 真实账号/模型/跨设备）。**E1/E2 绝不替代 E3。**

## 1. 八条日常产品路径当前证据边界（对照 `PRODUCT-JOURNEY-ACCEPTANCE.zh-CN.md`）

| 路径 | 累计需求 | 当前已验证（E1/E2） | 仍须实机完成（E3） |
|---|---|---|---|
| A 首次打开与任务中心 | 05,15,16,32–34,45,47 | `tests_browser.unified_workspace` + `tests_browser.task_core_workbench`（1280/820/390 无溢出、空态、置灰未来房间） | Windows 原生浏览器、真实 Mac/iPad 触屏可发现性 |
| B 对话与模型选择 | 15,19–22,24,34,36 | `tests_browser.unified_chat` + `tests.test_a3_ollama_bridge`（环回协议与摘要 pin） | 真实 RTX 3090 + 多模型安装/切换/显存不足留草稿 |
| C 模型下载与干净恢复 | 20,21,24,29,30,35–37 | `tests.test_task_install_writes` + `tests.test_a3_ollama_bridge` + `tests_browser.download_queue_interaction` | 真实 Ollama 五模型队列、真实断网中断、核实停机与清理 |
| D 创作、解析与成果库 | 05,15,16,19,26,32–34 | `tests.test_task_writes` + `tests.test_a9_research_domain`（`docs/architecture.md` 隔离解析） | 真实 SDXL/ComfyUI 图像、实机文档导出 |
| E 私人资产与冷备 | 06–10,17,18,41 | `tests.test_instance_archive` + `tests.test_a8_update_recovery_faults` | 实机私人文档迁移、Windows 文件锁与冷备还原 |
| F 多节点、MCP 与接力 | 18,23,25,27–31 | `tests.test_a4_nodes_acp` + `tests.test_a5_handoff` + `tests.test_task_mcp` | 真实原生 Codex/Antigravity 节点、私有 Secure MCP Tunnel、跨账号实机接力 |
| G 学习与持续成长 | 01–04,09,11–14,17 | 保留既有研究与独立失败案例，不假接入 | 真实模型长期未见样本对照与清场边界 |
| H 性能、升级与回退 | 01,02,24–26,29,38–46 | `tests.test_ship_studio_hold` + `tests.test_a8_update_recovery_faults` + 246 项冻结回归 | 真实 3090 `nvidia-smi` 功耗/吞吐采样、Windows 签名更新与回退 |

## 2. Windows / RTX 3090 分权限、分风险可执行实机任务链

执行前通用前置：确认 `coordination/cognitive-os-writer/COGNITIVE-OS-WRITER-CLAIM.json` 为 `RELEASED`；所有实机试验均在**全新独立临时实例目录**进行，禁止直接操作生产或旧私人实例。

### 第一档（零费用 / 只读与本机基础，低风险）
- **前提条件**：Windows 10/11 + Python 3.12 + Node 22 + NVIDIA RTX 3090 驱动（`nvidia-smi` 可用）。
- **执行命令**：
  ```powershell
  python -B -m unittest tests.test_studio_launch tests.test_task_core tests.test_t1b_isolated_verification tests.test_a8_update_recovery_faults
  python -B -m cognitive_os.cli inventory
  ```
- **通过标准**：原 Linux 跳过的 Windows 控制台集成用例实际通过；`inventory` 真实读出 RTX 3090 显存与温度；`tasks.sqlite3` Windows `msvcrt.locking` 并发建库无冲突。

### 第二档（本机免费引擎 / Loopback Ollama + RTX 3090，中低风险）
- **前提条件**：本机 Ollama 仅监听 `127.0.0.1:11434`，网络可访问官方 `registry.ollama.ai`，RTX 3090 空闲。
- **执行步骤**：
  1. 在新空临时实例启用 `ollama_install_v1` / `ollama_infer_v1`，通过 `cognitive_os.task_core.ollama_bridge.OllamaBridge("127.0.0.1", 11434)` 拉取一个官方固定小模型并核验 `/api/show` SHA-256 摘要。
  2. 拉取途中人为断网或中止 Ollama，核验任务转 `unknown`、三把租约保持、`ship_update.update_hold == "unresolved_tasks"`；确认进程停止后通过 `cli task-control` 执行 `confirm_stopped` 并调用 `delete_stopped_model` 清理。
  3. 重新拉取成功并经独立 `review` + 显式许可后，执行一次 `infer_task`（`gpu.text.v1`），核验并发 ComfyUI/另一模型请求被 `gpu:0` 互斥阻塞。
- **通过标准**：完整留存 `tasks.sqlite3` 事件链、真实 `nvidia-smi` 采样与无残留清理证据。

### 第三档（已授权外部账号 / 订阅或按量计费，中风险 — 需所有者显式授权）
- **前提条件**：所有者本机已原生登录的 Codex / Antigravity 客户端，或具备组织资格的私有 Secure MCP Tunnel 账号（禁止复制凭据或自动切号）。
- **执行步骤**：
  1. 使用 `cognitive_os.task_core.nodes.ACPStdioDriver` 挂载本机原生 ACP 代理执行一个公开/合成小任务，核验额度读数、费用记录与零凭据环境变量隔离。
  2. 启动 `python -B -m cognitive_os.task_core.mcp_server --instance <disposable>\instance.toml`（保持默认只读），先通过 `tunnel_readiness_check(bind_host="127.0.0.1")` 再接入私有 Secure MCP Tunnel，验证 ChatGPT 自定义 MCP / Dot 仅可只读查询 `task_core_list_jobs` / `task_core_status` / `task_core_handoff`。
  3. 导出 `handoff.build_package`，由第二个已授权实机账号在无上一账号末条回复条件下 `verify_package` 并接续未完成任务。
- **通过标准**：独立账单/额度截图与 `handoff.verify_package` 摘要一致，拒绝任何未授权写入或公网暴露。

### 第四档（受控签名更新与实机跨设备验收，高风险 — 严禁自动发布）
- **前提条件**：所有者明确书面授权；保留上一签名候选 `work/oss-adoption-20261220`（`1a31a274f983b6ca3d4efb1be235dd1a3f24e91a`）可随时回退。
- **执行步骤**：在独立临时 Windows Ship 实例验证签名更新、未知任务阻止切换、故障回退与真实 Mac/iPad 局域网会话重连。未获明确授权不得修改 `main`、候选分支、CI 或触发正式签名发布。
