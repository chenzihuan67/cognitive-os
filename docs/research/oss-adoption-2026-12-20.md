# 2026-12-20 · 开源源码复用与同场验收（第一阶段）

产品父提交 `ef28763a90ad20f9010d6bf2ab16f32424b80f45`。独立工作分支，不合并 main 或 PR #5，不访问真实实例、账号、私人文件、模型或设备。根据 Review 128/130/131 的能力语义、采用/退出门，从「查资料」推进到源码、安装制品核对和真实框架执行。所有资料均为合成数据。

## 1. 源码级比较和选择

| 候选 | 已读取精确源码 / 证据 | 可复用功能 | 取舍 |
|---|---|---|---|
| Hermes Agent | [37ed0a6](https://github.com/NousResearch/hermes-agent/tree/37ed0a66f956e69c7d05689d7cdaa23feedd1cee)，MIT；[工具发现](https://github.com/NousResearch/hermes-agent/blob/37ed0a66f956e69c7d05689d7cdaa23feedd1cee/tools/mcp/manager.py#L624)，[stdio 生命周期](https://github.com/NousResearch/hermes-agent/blob/37ed0a66f956e69c7d05689d7cdaa23feedd1cee/tools/mcp/connection.py#L1235)，[agent 工具快照](https://github.com/NousResearch/hermes-agent/blob/37ed0a66f956e69c7d05689d7cdaa23feedd1cee/agent/agent_init.py#L968) | MCP 工具发现和 profile 作用域快照，子进程追踪/Windows Job Object、重连与清理，成熟 agent 生命周期 | 完整宿主初始化涉及 plugin、迁移、运行凭证。工具集过滤不代表 OS 沙箱。本轮不运行 Hermes，不复制其 host 或策略；未来在独立受控账户以相同 MCP 测试准入。 |
| OpenClaw | [6df0c28](https://github.com/openclaw/openclaw/tree/6df0c287c3e40661207a2ac22eecb63d5957859b)，MIT；[MCP tool filter](https://github.com/openclaw/openclaw/blob/6df0c287c3e40661207a2ac22eecb63d5957859b/src/agents/mcp-tool-filter.ts#L76)，[stdio client](https://github.com/openclaw/openclaw/blob/6df0c287c3e40661207a2ac22eecb63d5957859b/src/agents/mcp-stdio-client.ts#L50)，[tool call response schema](https://github.com/openclaw/openclaw/blob/6df0c287c3e40661207a2ac22eecb63d5957859b/src/agents/mcp-tool-call.ts#L30) | 精确子进程环境、握手期限、协议版本、响应 schema、确认清理和工具名映射 | 完整多渠道网关和 Node/插件体系超出当前本地文件场景，标准 MCP 接入价值高于移植整个运行时。不安装、不启动。 |
| PydanticAI | [v2.83.0 / 673c8b2](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7)，MIT；[AbstractToolset](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/abstract.py)，[FunctionModel](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/models/function.py)，[UsageLimits](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/usage.py) | 现成 agent loop、tool definitions、SDK 调度、调用预算、模型替换接口 | 本批选择实际复用精简 SDK，不自己开发 agent loop。不引入 provider extra；通过原 MCP SDK 1.29.0 而不是升级协议。仍然保留原 direct 通道。 |

三个完整源码 checkout 均在隔离开发目录，仅阅读；没有复制大段上游源码、把整个项目塞进代码库或执行它们的安装脚本。PydanticAI 精简包在新 venv 从 PyPI 实际安装，`pip check` 无冲突；源 tag 与已安装的 5 个关键文件（toolsets/abstract.py、models/function.py、agent/__init__.py、usage.py、_version_check.py）逐字节一致。

- pydantic-ai-slim 2.83.0 wheel SHA-256 `eed91e7a3efc14ca4a47ad26aa6b25f7b6eab0da61af93612b74e725f37061e2`
- pydantic-graph 2.83.0 wheel SHA-256 `0aad286bf8acb926683ae4b66dd0b2a4ea689e9de43bf713a30c5d6df22910d3`
- MCP 1.29.0 wheel SHA-256 `f5a075bb611f23d6f4d080c6a1699fa62772eebc562ba9e66b306ddde1c755f7`

安装的 Python 包版本见 [清单](../evidence/oss/pydanticai-linux-packages.txt)。顶层依赖固定；此 Linux 清单不是 Windows 哈希锁或完整供应链审计，不代表所有传递依赖获生产批准。

## 2. 实际薄集成

- `framework_candidate.py` 使用真正的 PydanticAI Agent / AbstractToolset / FunctionModel / UsageLimits；模型响应由测试程序确定，不是 LLM 推理。转接原有九项 schema，原始 Owner/Studio、MCP stdio 子进程、审批证据、scope 和 task revision 不改。SDK 参数 dict 验证无隐式领域类型转换，实际业务参数由原 broker 严格验证。
- 不暴露文件系统、shell、联网或通用代码执行；不引入额外权限。SDK 限制模型轮次、工具调用数；独立 adapter 预算与 owner 总调用上限仍然存在。外部调用失败时保守报 unknown，不重试、不将模型输出当真实回执。
- 源码发现 SDK 的启动 banner 可记录版本检查提示并在以后进行 PyPI 更新检查：首次原型运行显示提示（上游实现只记录提示，不启动检查）。正式候选先禁用 banner/版本检查并显式关闭 instrumentation，新增父进程 loopback-only Python 审计检查（不代表子进程或 OS 网络隔离）。不启用遥测。
- `qualification.py` 仅增加 client_factory 注入点，以原 W5 的六个场景作为相同考场；原 CLI 未更改行为。SDK 每次真实运行工具循环并观察回执；另有一个连续多步对话，先从回执取得 project ID，再提案、重复请求、拒绝异域、核对空任务列表。最终由独立 owner fixture 批准和验证报告，重启复核 accepted。模型不能自行批准。
- 新入口 `qualify-framework`；普通启动不导入该框架；精确版本不符直接拒绝。候选可整块拆除，原 direct 路径无需新依赖。

## 3. 本地实际同场验收

Python 3.12.16 / Linux。原基线 279 项，278 pass / 1 Windows-only skip。真实 PydanticAI 对照输出：[JSON](../evidence/oss/pydanticai-differential-linux.json)。

| transport | 直接 | PydanticAI | 结果 |
|---|---:|---:|---|
| loopback | 444ms | 1350ms | 6/6 匹配，23 次调用，9/9 tools |
| MCP stdio | 3184ms | 3865ms | 6/6 匹配，23 次调用，9/9 tools |

另每个 transport 通过一个真实框架多步场景（6 次框架请求、5 次 broker 调用），含重放同一回执、异域拒绝、owner 独立批准、重启。单次测量仅说明完整测试运行时间（含临时目录、启动 SDK 子进程等），不是推理效率或普遍成本结论。原 direct 路径更简单、更快，应继续用于确定性任务；框架作为多步模型调度候选。

新增专项：两个正常对照/父进程网络 guard、未知工具无法到 broker、预算拒绝第二次调用、未知回执不重试、无回执的 model 文本不计为完成、普通启动不加载 SDK、未验证版本拒绝。共 8 项，本地专测 8/8。安装候选后的完整回归 287 项，286 pass / 1 Windows-only skip，32.631 秒（原 279 项全部保留）。Windows 与 Linux 的候选 CI 已布置，实际远端结果在 PR 更新。通过 S1 不等于 S2/S3。

## 4. 复现与退出

```sh
python -m venv .oss-lab-venv
# 激活隔离 venv，仅装合成验收所需依赖（不装到现有私有实例）
python -m pip install -r requirements-oss-lab.txt
python -m pip check
python -m unittest discover -s tests -v
python -m cognitive_os.butler qualify-framework --transport both
python -m cognitive_os.butler qualify-synthetic --transport mcp
```

不使用候选时仍使用原 `qualify-synthetic` / `smoke`；移除隔离 venv 即可，不迁移业务数据，不改变能力契约。在实际无模型路径的省资源优势未被推翻前不将 SDK 设为默认依赖。下一阶段继续选择另一受限 agent 框架做同场比较，并在隔离账户/环境下以真实本地模型验证实际规划质量、GPU 资源和越权负例；真实账户、设备、数据不在本批范围内。
