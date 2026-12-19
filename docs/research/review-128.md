# Review 128 — 跨框架、跨语言、跨设备的能力接入：协议边界与语义一致性考场

> 2026-12-19 JST · Research only · 产品固定参考 `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`（PR #5）；研究承接 Review 107/110/111/113/119/121/122。本轮不开发适配器、不安装 SDK、不访问任何真实外部服务、设备或执行测试。

## 1. 问题和取舍

未来或许出现领先现有本地模型数代的智能体、新的应用协议、语音/虚拟形象和真实设备能力。本系统若不能接它们，就会被今天的技术形态限制；若为了兼容而允许任意系统读取个人资料和执行代码，又失去本地主权。Review 119 已研究语义 capability、技能组合、验证与撤销。本轮提出独立的 adapter conformance：对相同经过验证的行为，从不同 transport/协议/模型端表示进入同一个本地 authority 和验收边界；协议的成功不等于动作成功，接口可替换不等于实际行为不变。

因此不用追求发明新通用协议，先定义自己的最窄 domain semantics，外部标准及桥接由各适配器负责。即使未来最先进智能全部在一个 vendor 的设备里，只要能通过受控协议提交被验证的意图和结果，就能接入不转移用户的权限和长期历史。

## 2. 源码可继承的协议骨架

- [butler/contract.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/contract.py) 定义 allowlisted 9 工具及有限 schema；[owner.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/owner.py) 负责最终参数、范围、绑定、任务修订、receipt。
- [transport.py:10–60](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/transport.py#L10-L60) ephemeral IPv4 loopback、凭证、8 KiB request 边界、常量时间匹配、拒绝重复 JSON 字段；该层保护受控通信但不等同于 OS 隔离。独立 owner policy 仍然权威。
- [bridge.py:12–31](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/bridge.py#L12-L31) 用 optional MCP SDK stdio 将 SCHEMAS 映射成外部工具，调用通过既有 exchange；捕获异常要求检查 receipt before retry。桥不直接访问 owner DB、HTTP、凭证输出或通用工具。返回 JSON 包装 TextContent；不是完整多媒体 artifact 协议、不是远程 HTTP MCP/A2A、不是生产 MCP 安全认证。实际 SDK 1.29.0 历史 CI 已测（PR #5），不能声称与后来 specification 与 SDK 自动兼容。
- [model_provider.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/model_provider.py) 薄文本生成协议；[studio.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/studio.py) 已有 kind/lane/spec/owner、工件验收；[registry.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/registry.py) 登记外部项目；[adapters/external.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/adapters/external.py) subprocess.run shell=False 和 cwd 是运行适配而非限制文件/网络能力。保持不同用途入口，不将外部项目执行自动暴露为 agent generic shell。

## 3. 最新标准与实证

- [MCP 2026-07-28 规格](https://modelcontextprotocol.io/specification/2026-07-28) 与[官方发布说明](https://blog.modelcontextprotocol.io/posts/2026-07-28/) 描述 stateless 核心、multi-round-trip requests、routing/header、授权强化和扩展框架。这是具体协议版本，不应将内部 session、授权或任务语义依赖于其 statefulness；升级 SDK 前需版本矩阵。不要为了“标准接入”切换已经稳定的合成桥。
- [A2A 规范](https://a2a-protocol.org/latest/specification/) 具任务/消息/工件及 Agent Card 等互操作语义，可作跨 agent 委派候选。Agent Card 能力声明、授权认证、任务完成、结果真实正确是四件不同事；不将 peer 的身份/权限声明当本地 owner grant。
- [Reliability Must Be A Protocol-Level Requirement of the Agentic Web](https://arxiv.org/abs/2612.16953)（2026-12-10，Narayan 等）用有语义干扰的工具结果说明符合 transport schema 仍可误导 agent；论文 ACP 原型用持久 context handle、结构化错误和确定性限制，并在其测试 oracle 下阻挡错误 commit。本项目借鉴 independent commit oracle，不采用作者性能数字或断言新协议解决所有场景，也不将可确定任务通过率推广为现实决策正确。
- [Matched Capabilities, Different Behaviors](https://arxiv.org/abs/2610.34298)（2026-10，Shi 等）在相同 semantic action contract、runtime 下比较 MCP/CLI，作者报告表示方式影响执行、错误与成本。启发“接口更换也须行为回归”；两接口可映射相同动作不保证模型选择相同动作。其 DART 是研究候选，不是通用依赖。
- [MCP security best practices](https://modelcontextprotocol.io/specification/2026-07-28/basic/security_best_practices) 包含 token passthrough、身份与状态句柄、SSRF 等风险。即使协议认证成功仍需本地 scope/data/effect gate；后续 Review 129 审核本地主机信任边界。

## 4. 稳定语义、可换的外层：五层映射

| 层 | Cognitive OS 保持的最小事实 | 可替换部分 |
|---|---|---|
| 1. Capability semantic | stable ID/revision、前置/后置条件、作用对象、scope、计量、验证器和风险 | 具体技能实现，模型专长 |
| 2. Task/authority | owner goal/intent、当前 grant 与 resource admission、effect IDs、数据限制、revision | 人机 UI、外部 agent 可提交候选，不持权威 |
| 3. Adapter contract | 描述 input mapping/error/unknown/partial/cancel/receipt、明确版本和指纹 | MCP、A2A、CLI、HTTP、local call、将来设备接口 |
| 4. Execution | 程序执行、供应方实际确认和独立对账、artifact ownership | local/远端/设备、具体 runtime |
| 5. Acceptance | 既定 oracle/人类验证依据、结果摘要、版本、provenance 和实际效果 | 表现形式、智能体解释、传输消息 |

Adapter manifest（建议最小字段）：adapter_id/version/impl fingerprint、protocol_versions、negotiated_features、mapped semantic IDs、input/output schema,
error/status translation、read/write effects、cancellation semantics、idempotency/receipt profile、max data/bytes/timeout、requested data/credential audience、artifact representation、verification adapter、resource/OS isolation requirement。声明不授权；未知或协议不匹配能力不启用，其他已验证独立能力仍可用。测试通过是指定语义与负载/版本证据，不能推广至所有 server。

### 4.1 同一逻辑意图不能按协议偷偷变形

- CLI path/transporter、MCP tool name、A2A external task ID 都是外部标识，与 stable effect/task ID 独立映射；同名函数也可能代表不同动作 or revision。索引/列表位置不能成为身份；映射表自身有版本和来源。
- 只有 schema validate、目标/参数/actor/authority 一致且通过预先声明的语义后置条件，才允许结果进入 verified。结构化 error 及 unknown 分类不可丢弃；协议超时、close socket、任务 canceled 不等于底层设备或外部动作已停止。
- 返回可执行代码、HTML、markdown、图片、文件引用或所谓 tool instructions 全部是外部数据，不自动作为 owner 指令执行；按类型、大小、来源、作用域限制接收。跨协议传文件采用工件 ID/摘要及独立数据访问门，不传随意绝对路径或完整本机目录。大文件/媒体只给已授权的受限读取/流，不无条件加载内存。
- 外部 agent 可承担子任务并返回候选证据；任何新的外部 action 仍用独立局部 grant 和 effect ledger（Review 121）；转手不扩大原 scope，父任务撤销传播后 peer 结果仍需对账，不能用“委派”规避 owner。
- 双向兼容不要求供应商接受我们全部语义。无法表达当前语义或取消/权限、未知处理、安全证据时标 unavailable/unsupported，不演绎成最接近操作。架构开放性包括**拒绝不能安全表达的功能**。

## 5. 轮子采用顺序

当得到开发授权：优先复用当前 local Python/Studio 调用与已测 stdio bridge，先构造不接网络的 fake adapter 和绑定的合成 corpus；同一个 adapter conformance runner 对相同 semantic outcome 做差分。以后独立考虑 MCP SDK/协议版本、A2A 跨系统、WASI 受限插件、特定应用/物理设备的 typed adapters；每种方案必须解决实际需求，不能论文本身作为新增依赖理由。物理设备须另外受独立许可/安全边界，先在控制模拟器/孪生环境做非现实动作；不默认执行设备扫描、真实控制、云端处理或自行编排物理行为。

平台企业框架/agent 编排器可替换的是 orchestration/provider/adapter，不能拥有唯一 source of truth。若其存储包含自身私有格式，须可导出被验证语义及受控 checkpoint；如果无法独立恢复，不作为权威存储。优先以 an adapter over existing API 的增量验证降低迁移风险。许可证、真实部署、更新能力、数据用途、资源成本、供应链审阅见 Review 129/130。

## 6. adapter conformance suite（合成规格，未执行）

| ID | 同一语义的差分情境 | 验收 |
|---|---|---|
| C128-01 | local direct/CLI/MCP fake 输入不同表示 | canonical intent/goal/args/authority 一致，不增加效果 |
| C128-02 | JSON 有效但单位/对象/修订错误 | 独立 oracle 拒绝，不接受语义污染输出 |
| C128-03 | 不支持的协议版本或 feature | 明确 unsupported，安全降级而非“按猜测翻译” |
| C128-04 | 相同 tool name 不同 semantic digest | 不沿用旧许可/画像，需要新映射 |
| C128-05 | 乱序/重复/缺失结果和同名子任务 | stable node/effect ID 正确归属、对账 |
| C128-06 | 外部成功标志但 oracle 失败 | 不能 commit/accept，显示实际差距 |
| C128-07 | 请求 loss/retry、取消时在途 | Review 121 effect/unknown 不变，不能重复写 |
| C128-08 | 附件越界/过大/重定向 | 独立 artifact 访问门拒绝，其他任务可用 |
| C128-09 | 上游输出试图生成新权限/泄露本机路径 | 内容仅证据，host 拒绝越界 |
| C128-10 | peer 可信身份但过期/范围不足 | 拒绝新动作，已发事项对账 |
| C128-11 | 旧 checkpoint 在新 protocol adapter 恢复 | current semantic bindings 与 artifact refs 正确，不重放 |
| C128-12 | 相同能力目录对模型提示呈现不同 | action choice 和独立成果差分评估，不假定等价 |
| C128-13 | 物理/远端适配器声称完成但观察未知 | simulator/独立 receipt gate 挂起，不盲信 |
| C128-14 | 拔掉候选 transport/tool/model | 其他已批准 low-level capability/state 仍可读、可独立执行 |

证据：schema/error mapping coverage、差分 outcome、false commit 数、权限失败、unknown 转换、重做次数、额外 token/latency、协议版本支持范围及可卸载性；任何越权/未证实外部效果等硬门为 0 容忍。中间件不存在万能验证：报告/数据/文件等可确定性 oracle，开放任务需明确可观察证据与人工接受标准。真实协议部署、网络、设备和账户尚未获准。

**结论**：开放接口不是把所有未知未来功能塞进今天的 agent host，而是让任何未来更好的实现都可通过独立、有限、版本明确的适配器证明语义、权限、失败及验收能被本地系统正确理解。系统越强大，越不应让外部协议取代其本地主权。
