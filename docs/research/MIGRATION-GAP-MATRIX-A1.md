# A1 全域迁入缺口与 47 项需求代码证据矩阵

基线：`dev/unified-task-core-20270101-t0b` @ `48a7db1434f8e5abac1ef8fda92875bbc0e26b58`（研究基线 `912afec1728c262d11d875e6127d957103fffc4e`）。

## 1. 既有入口与旧账本依赖核查

| 入口/模块 | 旧账本或调度依赖 | 新内核实例防护现状 | 实际代码缺口 |
|---|---|---|---|
| `cognitive_os/cli.py` + `queue.py` | `JobQueue` (`jobs.sqlite3`) | `JobQueue.__init__` 经 `selecting()` 拒绝混用（`MixedAuthority`）；`cli jobs` 与 `cli cpu-task` 读取/操作 `tasks.sqlite3` | 缺少统一任务恢复（`recover`）、停机核实（`confirm-stopped`）、尝试/事件只读查询及合成安装/许可 CLI 入口（纳入 A2） |
| `cognitive_os/studio.py` + `studio_server.py` | `LocalStudio` (`studio.sqlite3`) | `LocalStudio` 经 `selecting()` 拒绝混用；`ship.workspaces` 对新内核实例改启 `CoreWorkspace` + `overview.js` | `CoreWorkspace` 仅路由 `snapshot`、`cpuTask`、`remoteOwner(personalModelQueueStatus)`，缺少 `taskControl`（恢复/停机核实/事件）与合成安装复核/许可/清理路由（纳入 A2/A7） |
| `cognitive_os/remote_access.py` + `model_install_queue.py` | `RemoteAccess` (`remote-access.sqlite3`) + `ModelInstallQueue` | `RemoteAccess` 经 `selecting()` 拒绝混用；新内核实例由 `LocalOwner` 仅开放只读 `personalModelQueueStatus` | 缺少对接真实 Ollama 流式拉取/校验/清理的最薄适配层（纳入 A3）；远端隧道/账号仅做契约准备（A6） |
| `cognitive_os/demand_runtime.py` + `services.py` | `studio_busy` 回调与 `Ollama` 生命周期 | `ship.py` 在新内核实例不挂旧 `studio_busy` | 缺少基于 `tasks.sqlite3` 活动 GPU/引擎租约的只读忙状态桥接（纳入 A3） |
| `cognitive_os/ship_update.py` + `instance_archive.py` | 升级阻止与冷备校验 | `ship_update.unresolved` 与 `instance_archive.validate` 已接入 `task_core` | 需在独立临时实例补齐进程崩溃、残留、篡改、恢复失败与回退故障注入全覆盖（纳入 A8） |
| `cognitive_os/task_core/mcp_server.py` | 本机 stdio JSON-RPC | 4 个基础工具已通过 CLI 验 | 缺少有界事件/回执/尝试查询、取消与未知态核查、协议一致性复核（纳入 A6） |
| `cognitive_os/task_core/overview.js` | 复用 `studio.html` 最小列表 | 支持只读列表、固定 CPU 控件、T4 摘要卡 | 缺少产品级多分区导航、各状态明确下一步与 Chromium 多视口交互验收（纳入 A7） |
| 已有研究与领域模块（`file_parsers.py`、`file_retrieval.py`、`compute_lab/local.py` 等） | 独立模块，未接入 `task_core` | 原能力完整保留 | 缺少经真实非敏感样本对照复验并接入统一任务/成果接口的受控领域适配器（纳入 A9） |

## 2. 47 项累计需求当前代码证据与本轮可执行缺口映射

- **已在 E1/E2 具备直接代码与测试证据（保留原基线状态，不宣称 E3 满足）**：
  - 核心与隔离（#01, #02, #08, #16, #24, #30, #32, #39, #40, #41, #43, #44, #46, #47）：`cognitive_os/task_core/{__init__.py,inspection.py,cpu.py,installation.py,archive.py,workspace.py,overview.js,mcp_server.py}`、`ship_update.py`、`instance_archive.py`、`tests/test_task_*.py`、`tests/test_t1b_isolated_verification.py`、`tests/test_t4_workbench.py`。
  - 既有产品回归保留（#05–#07, #09, #10, #15, #19, #21, #22, #26, #29, #34–#37, #42）：冻结回归 246 项、Node 411 项、Linux Chromium 4 套件完整保留未退化。
- **本轮 A2–A10 可执行关键缺口**：
  1. **A2**：统一任务内核补齐恢复/停机核实/事件/尝试/安装控制路由（CLI + `CoreWorkspace` 共享唯一 `tasks.sqlite3`）。
  2. **A3**：复用 `ollama_adapter.py` / `studio_install.py` / `model_cleanup.py` 思路，实现真实 Ollama 安装与推理最薄适配层，并以本地确定 HTTP 测试服务验证流式进度、中断、异常、核对、重复申请、清理与租约。
  3. **A4**：新增 `NodeDriver`、能力登记、账号/计费主体隔离、额度窗口、预算与 ACP 协议适配器（离线协议契约与进程生命周期实测）。
  4. **A5**：新增中立跨账号断点交接包与双模拟节点接续/断线/额度耗尽/迟到回执/并发冲突/证据篡改验证。
  5. **A6**：完善 stdio MCP 协议兼容性、有界事件/回执/权限隔离与真实客户端进程联调及远端隧道准备契约。
  6. **A7**：升级隔离工作台信息架构与多状态交互，并用真实 Chromium 完成桌面/窄屏/平板尺寸操作验收。
  7. **A8**：独立临时实例冷备/升级阻止/回退/冷启动/故障注入全覆盖。
  8. **A9**：盘活已有可验证研究能力（文件解析/检索/确定性 CPU 工具），以仓库内非敏感公开样本对照复验后接入统一任务/成果接口。
  9. **A10**：全新空实例端到端复验八条产品路径、旧回归、47 项矩阵、Chromium 验收，并产出 Windows/3090 实机分权交接清单。
- **真实硬件/账号 E3 阻塞（保留原状、不伪装）**：#03/#04/#11–#14/#17（长期认知/真实学习需真实模型与长期验证）、#18/#25/#31/#38（真实外部付费/授权账号、3090 GPU、Mac/iPad/Windows 实机访问）。
