# Cognitive OS — 统一任务内核与双向算力协作：架构决策及开发交接
2027-01-01 JST · 研究候选，非已发布软件

固定基线：`1a31a274f983b6ca3d4efb1be235dd1a3f24e91a`，签名发布记录保持不变。以下所有变更属于待实现方案；本轮只做源码审查与独立合成架构实验，不改已安装产品。既有 [47项累计需求](https://github.com/chenzihuan67/cognitive-os/blob/1a31a274f983b6ca3d4efb1be235dd1a3f24e91a/docs/PRODUCT-CAPABILITY-REGISTER.zh-CN.md) 取并集，无隐含取消。以 [产品八条任务路径](https://github.com/chenzihuan67/cognitive-os/blob/1a31a274f983b6ca3d4efb1be235dd1a3f24e91a/docs/PRODUCT-JOURNEY-ACCEPTANCE.zh-CN.md) 验收。

## 1. 架构决策
Cognitive OS 是私人长期认知及生产系统，不是单纯代码代理调度器。核心资产包括原始资料、出处、修订、知识、经验、任务、成果、用户目标及明确确认。任务与算力调度是可替换的基础设施，不拥有长期认知身份。模型和各厂商会话是执行节点，不成为权威持久化源；不把模型输出自动当事实或长期学习。

当前旧 `JobQueue`（jobs.sqlite3）负责可信本地程序、CLI、旧控制台；Studio（studio.sqlite3）负责项目、任务、输入及结果摘要、授权、GPU/CPU lane、复核与结项。ship.workspaces 同时启动二者，通过 DemandRuntime.studio_busy 及读取另一账本来协调；模型安装 personal_model_queue 又有独立排队和恢复状态。仅做统一外观或新增第三套调度库会扩大故障面。

三种方案：
- 旧任务全部硬塞入 Studio 页面/应用类：短期改动少，继续耦合权限、模型、UI 与执行。
- 在两套旧权威外再包一层调度器：拒绝。造成多重真实状态，无法原子领取或清晰恢复。
- **选定：提取独立、唯一的任务内核；两套旧任务权威在最终产品中退役**。继承 Studio 的项目/摘要/授权/结果/验收与旧队列的原子领取、可信程序生命周期及人工复核；模型安装保留下载、校验、授权、恢复及清理的领域能力，但任务归属和引擎租约由同一内核控制。暂时可以通过兼容适配器复用接口，但适配器不创建第二个可执行账本。旧任务代码与历史实验保留在固定版本及独立研究分支，不把旧空实例兼容列为硬门槛。

不要求把资料、知识、模型资产、角色许可、性能采样与任务放在一张表。它们保持明确的数据域和稳定引用；任务权威只有一个。更新保护和备份必须理解新账本。允许在**另一个明确的新空实例**验收；实际设备的删除、迁移、安装及发布仍需准确范围和授权；不触碰无关模型、凭据和文件。

## 2. 最小可替换核心（拟议协议 v1）
一个 owner scope 内的 SQLite 权威服务。事务化领取与所有同步约束；不锁住整个长任务执行。选择在独立包中实现，Studio、CLI、远程、MCP 均是客户端。老模块接口暂时成为薄委托，不能自行调度。任何引擎 I/O 前必须经统一内核的申请/领取/授权复核。

- workflows: workflow_id、owner_scope/project、goal_ref、graph_version、state。
- tasks: task_id、workflow_id、parent/dependency IDs、versioned typed capability+input_ref+digest、priority、policy_revision、预算类型与上限、截止时间、任务状态。任务提交权由本机所有者或实际授权客户端决定，外部文档和模型输出不能赋权。
- attempts: attempt_id、task_id、node_id、实际模型/版本或执行软件身份、input_hash、workspace_ref、provider_session_ref、阶段、开始/结束时间、结果及错误分类。一个活动尝试；请求已发但结果不明不得自动重试。新尝试仅在旧尝试已确定结束及许可允许时创建。
- leases: resource_key、attempt_id、状态、心跳、代际。新任务同一交易原子占用所有所需独占资源；GPU 初期一张卡一个资源锁，另有引擎/安装操作锁。CPU 按显式并发槽分配。心跳过期只表示不确定，不能本身证明进程结束。未知任务继续占用保护。
- events：seq、task_id、attempt_id、timestamp、typed event、receipt reference，按角色裁剪；不含凭据和私人原文。
- artifacts：artifact_id、task_id/attempt_id、project、origin、digest、版本、不可变输出引用，原件不复制到其他账号。
- reviews：独立 reviewer、task/attempt、artifact_digest、验收标准/实际证据、结论和时间。取消/撤权后不得把迟到成果提交为已验收。
- NodeRegistry（独立配置域）：能力、授权主体/计费账户、认证状态、版本、健康、额度窗口/采样时间、支持的能力和审批方式，不保存明文令牌。预算根据不同厂商原单位处理；订阅百分比、API金额、GPU时长没有互相可换算的通用单位。

状态：queued → admitted/running → review → accepted。允许 waiting_authorization、waiting_resource、cancel_requested、cancelled、failed、unknown。至少区分“在发送前拒绝”与“发送结果未知”；后者只凭绑定当前 attempt 的可信进程/服务证据或所有者明确核实解除。取消请求不是终止确认。已接受成果摘要不变，修订产生新记录。租约/任务/尝试的取得或释放是事务性的；真实外部事件需先持久占位，无法跨厂商做分布式原子事务，因此必须保留不确定状态。

对外的最小操作（建议名称，不是已实现 API）：
- capability_list / resource_status：只返回权限范围内的能力和观测。
- submit_task(request_id, typed_capability, input_ref, constrained_budget)：快速返回稳定 task_id，不接受任意 shell、网址、路径或凭据。
- task_status / list_events(cursor)：有界读取，不模糊返回别人的记录。
- cancel_task：仅发取消请求，明示实际停止状态。
- result_ref / review_result：分别返回允许的成果和经过授权的验收。
- owner_resolve_unknown：只允许所有者或经授权的可信核对路径，不接受模型自行宣称停止。明确证据产生终态、释放租约，再视许可创建新尝试。

MCP 工具输入严格 schema；本机 stdio/loopback；远程必要时 OAuth/官方私有隧道。隧道单次请求默认120秒、序列化10MiB，长任务采用提交回执+轮询/事件，不能一直阻塞单次调用。网络连接不等于资料上传许可。默认无人值守仅允许已经登记、预算确定、可回收的任务。对任何额外费用、外部写入或不可逆操作使用原授权政策。

## 3. 执行节点及工具桥
一层可测试适配器（NodeDriver），建议统一 `probe / start / events / cancel / reconcile / fetch_artifact`；并不要求所有厂商支持同一会话恢复能力。跨模型交接传递中立化的任务清单、当前提交、输入摘要、产物和已证实失败，而非复制厂商内部上下文、密码或 token。
- 本地 CPU：确定性计算、测试、日志、文件工作；旧 compute_lab/local.py 的可复用固定工具。
- 本地 Ollama GPU：复用 model_details、generate_text、版本 pin、许可及生命周期；不直接暴露 Ollama 到公网。显存是观测，不是租约；WDDM 每进程显存可能缺失，显示未知。设备总利用率、功耗或估算能耗不得伪作单任务精确归因。
- Codex：优先原生 app-server / 官方 SDK，短任务可用 exec 结构化输出。原生订阅认证和 API 计费是独立连接，遵从实际资格；另评估官方开源 Sign in with ChatGPT，不能声称任意账户已获授权。
- Google：原生 Antigravity ACP（agy acp）/官方 print 模式；App/CLI共享认证，两个窗口不能证明独立账号。只有经支持的身份隔离和明确授权才登记多节点。不复制 OAuth、规避额度/限额或擅自打开额外付费。
- Claude：原生 Claude Code / Agent SDK，按实际支持的订阅或 API 方式。先单节点验证。
- API：官方 SDK/HTTP; 带独立预算的 API key 只在本机秘密存储中。LiteLLM 可作为后续 API 路由插件，并不转换订阅。默认不得付费回退。
- 反向工具：任何合法授权的外部 AI 可通过 MCP 申请 CPU、GPU、模型评测及限定资料查询、提交任务、读状态与回执。现有 compute_lab 的固定提示、只读/禁止命令保障不能简单放宽；新真实研发任务使用独立工作区、明确 scope、工具许可、验证收敛。不得允许从 GitHub 自动执行任意指令。

复用优先级：
1. 官方 ACP Python SDK + Codex 原生 app-server；AgentPool 作为独立验证与备选 adapter，不作为数据/权限权威。
2. MCP SDK 已在 compute_lab 验过固定 CPU 工具，扩展独立工具桥而非重新实现协议。
3. Vibe Kanban / Zed 作为工作区、状态流、界面与分支审查参考；不替换 Cognitive OS 主界面。
4. LangGraph/Temporal 检查点与恢复思想；先由已有 SQLite 核心实现最小持久任务，不部署重型服务器。以后需要复杂 DAG 时可换引擎；保留协议。
5. A2A 面向未来跨机协作，初期不部署全套服务。

## 4. 依赖审查与迁入清单
冻结源码扫描：649 份 Python 文件（cognitive_os、compute_lab、project_lab、media_lab、mini_center、studio_kit、tests）；正则匹配17个生产文件，包含独立 OCR 的名称匹配（不是同一架构权威），33个 tests/ Python 文件直接匹配；这只是直接引用清单，另有间接使用的领域测试及浏览器验收。
- queue.py、worker.py、cli.py、dashboard.py、dashboard_actions.py、chat_page.py、model_lab.py：迁移旧指令入口、报告、CPU 及文本/图片程序；不保留对旧数据库的运行时写入。
- studio.py、studio_server.py、remote_access.py、studio_tools.py、model_router.py、ollama_adapter.py、studio_comfy.py：保留原授权、结果摘要、连续聊天、版本 pin、角色与有效期审查，真实执行经新内核。
- model_install_queue.py、studio_install.py、model_cleanup.py、services.py、demand_runtime.py：保留下载排队、真实进度、断点核对、授权、清理，使用同一资源权威和任务编号；旧共享忙判断退出活动执行控制。
- ship.py、ship_update.py、existing_ship.py、instance_archive.py、host_check.py：启动时只启动一套调度；升级需检查新的未知/活动任务记录及领域恢复标记，冷备/恢复校验新 schema。保留签名、信任、回退与健康检查原规则。
- butler/owner.py、butler/archive_evidence.py、compute_lab/jobs.py、project_lab、mini_center/workspace.py、mini_center/__init__.py：独立实验的入口/快照/结果不被删；将需要产品执行的协议接到统一内核，仍独立样本/范围。旧实验目录保留不可变来源及失败案例，迁入前独立资格验收。
- OCR 处理是领域批处理，不与主任务权威混淆；使用主任务身份和资源授权，领域记录可保留。
- knowledge.py、Vault、model_assets、remote_identity、performance：独立业务域，保持原数据合同；新任务结果用稳定引用连接，不把原件或凭据搬进调度库。

## 5. 有证据才推进的实现顺序
T0a：冻结代码、明确所有可写入口、状态映射和现有许可边界；完成每个 ID 的责任与验证映射。本阶段只读研究/合成原型。
T0b：独立开发分支做统一内核和最小执行接口。先全新合成实例、真实 SQLite 并发、故障注入；不得改生产入口。
T1a：把原 CLI 与 Studio/模型安装按一个领域一个领域接入；每次跑旧基线与新内核对照。只有可执行任务权威不再分别存在时才允许删除旧启动路径；旧研究/代码通过固定版本保留。
T1b：新空合成实例验证：同一用户、相同任务种类经 GUI/CLI 并发，只一份权威任务；资源保护、安装恢复、用户权限、备份与升级回退正常。旧实例的不可逆清理与实装另需真实范围。
T2：原生 Codex / Antigravity 各真实参与一个独立、可核对的公开/合成开发任务，CPU 测试，3090 空闲时做许可模型评估；跨断线恢复，拒绝未知重复。账户/额度真实读数与费用独立校验。未获得连接不得声称完成。
T3：Cognitive OS MCP 服务，从本机 CLI 验证；再验证私有 Secure MCP Tunnel + ChatGPT 自定义 MCP（实际账户资格、组织权限）。再单独验证个人 Dot 是否具备调用；不具备时尝试授权连接的本机 Codex 任务。当前环境无真实 Windows；不从公网绕过身份。
T4：统一工作台任务池、执行节点、真实进度、暂停原因、成本/GPU指标、独立验收、任务接力。已有界面/来源/结果保留。
T5：逐个接入已有学习、视听、资料和未来领域能力；仍须独立样本和真实用途验收，禁止为显示功能假接入。

每阶段冻结提交、基线对照、通过与跳过明确记录。至少:
- 并发同一 GPU、同一 task_id、多个资源占用；已完成回执重复、未知及迟到结果、撤权、身份不符、错误 pin；CPU独立。
- 安装的 queued/downloading/verifying/needs_review/retry/cancel；一次任务只进入一个账本；进程未确认停止不释放；清理不影响其他受保护文件。
- 真实浏览器模式正常、无模型、重连、对话恢复，UI不出现两套任务入口；远程测试角色看不到私人内容。
- 合成/隔离浏览器/E3目标Windows真实应用证据分开。不得把通过合成测试当成装好实际机器。
- 已验证签名更新流程、版本信任、崩溃恢复/回滚、备份新账本，以及从旧代码成果到新核心功能等价。只允许经明确授权发布；保持上个签名候选可恢复，不创建额外 Actions，不修改 main。

## 6. 研发分工和持续执行
总架构及独立验收者维护全部47项累计需求与变更合同。开发者从冻结基线、独占写锁和独立工作区领取有限任务，依赖未就绪先做只读审计/独立测试。最终只有一个集成者可按CAS更新候选。所有账号及费用必须有合法授权，遵守既有项目边界。持续执行预先授权任务池，完成一项并验收后一项；阻塞换独立任务，预算/权限/平台限时/任务池完成才停止。连续没有新增证据不继续堆报告。待续任务记录版本、失败、下一步和准确的未验证项。

## 7. 直接来源（官方接口与真实开源实现）
- [原始 Cognitive OS 架构](https://github.com/chenzihuan67/cognitive-os/blob/1a31a274f983b6ca3d4efb1be235dd1a3f24e91a/docs/architecture.md)、[compute_lab](https://github.com/chenzihuan67/cognitive-os/blob/1a31a274f983b6ca3d4efb1be235dd1a3f24e91a/compute_lab/README.md)。
- [ACP 协议初始化与能力协商](https://agentclientprotocol.com/protocol/v1/initialization)、[ACP Python SDK](https://github.com/agentclientprotocol/python-sdk)、[Antigravity ACP](https://antigravity.google/docs/ide/extensions/acp/)、[Antigravity 正式登录](https://antigravity.google/docs/install/)、[Google 订阅与计费](https://antigravity.google/docs/plans/)。
- [Codex 官方程序化接入](https://developers.openai.com/blog/codex-as-a-platform)、[Sign in with ChatGPT](https://developers.openai.com/siwc/quickstart)、[该方式的预览限制](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)、[Claude Code](https://code.claude.com/docs/en/overview)、[Ollama本机接口](https://docs.ollama.com/quickstart)。
- [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)、[自定义MCP插件](https://developers.openai.com/api/docs/guides/custom-mcp-server)、[Dot电脑和插件](https://learn.chatgpt.com/docs/dots/computers-and-apps)。账号实际可用性未验证。
- [AgentPool ACP桥接](https://phil65.github.io/agentpool/advanced/acp-integration/)、[Vibe Kanban](https://github.com/BloopAI/vibe-kanban)、[Zed外部代理](https://zed.dev/docs/ai/external-agents)、[LiteLLM API路由](https://docs.litellm.ai/docs/routing)、[LangGraph持久化](https://docs.langchain.com/oss/python/langgraph/overview)、[A2A 任务生命周期](https://a2a-protocol.org/latest/topics/life-of-a-task/)、[NVML Windows进程显存局限](https://docs.nvidia.com/deploy/nvml-api/latest/api/structnvmlProcessInfo__t.html)。
