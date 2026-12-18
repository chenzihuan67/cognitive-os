# 2026-12-19 W5：真实 MCP / 回环上的合成能力契约

基线：`2e0d384224119bb7fe18837f57c074de1ae8dfc7`，tree `0b9dd62284f5ed19dc0ea4efc6bb1e4a1d399084`。保留原任务迁移、经验验证层和运行隔离边界。

## 实现

- 复用原有 Owner/Studio、回环 broker、MCP SDK stdio client。新增可直接运行的版本化确定性合成验收 `qualify-synthetic --transport loopback|mcp`。不依赖模型，不新增代理工具，不连接任何外部服务。
- 每个场景独立临时 lab，实际调用原有九个工具、审核回执和任务状态。十次简单调用场覆盖六项查询、三种不同 mutation 和重复请求。五个多步场景：正常报表、缺项报表、撤销排队、越界拒绝、证据经验候选与撤回。
- Owner 决策仅为固定测试脚本内明确授权的合成审批，不是自动批准生产任务。失败 fail closed，关闭并核对重启时持久 stop、临时目录清理。输出仅工具名/枚举回执/契约 SHA-256，隐去临时会话、任务 id、数据路径和 token。
- MCP 模式验证真实 list_tools 完全匹配 SCHEMAS，真实调用 stdio 子进程及回环，确认无 token 进入返回文本；加入已有 Windows/Linux Butler workflow。
- 只证明固定协议与固定合成场景。确定性脚本不是模型；没有安装 Hermes、加载 Ollama、调用真实模型或进行 GPU/OS 隔离验收。标记 model_qualified=false、os_isolation_verified=false、real_device_verified=false、inference=false。未来用同一套场景替换为受控真实模型客户端时必须另行验收。

## 验收（合成）
本地 CPython 3.12.16 / MCP 1.29.0，loopback 与实际 MCP stdio 两组都执行 6/6 场景，共分别 23 次机器调用，9/9 工具；规模 10+2+2+3+3+3。两组案例的安全状态及重启核对全部达标。真实模型与家庭机器仍未连接。

| 环境 | 总数 | 通过 | 跳过 | 失败 |
|---|---:|---:|---:|---:|
| Linux Python 3.12 完整回归 | 279 | 278 | 1 | 0 |
| Linux Python 3.13 完整回归 | 279 | 277 | 2 | 0 |
| Python 3.12 Butler 专项 | 84 | 84 | 0 | 0 |
| 新协议专项（包含于上行） | 4 | 4 | 0 | 0 |

较 W4 的 275 项，新增 4 项，无删除；原始 217 项全部保留，累计新增 62。3.12 跳过 Windows console，3.13 另缺本地 MCP SDK。两式协议验收为实际执行而非模拟返回；MCP 3.12 已安装，本地浏览器缺 Chromium 的限制维持，远端 workflow 单独核验。
