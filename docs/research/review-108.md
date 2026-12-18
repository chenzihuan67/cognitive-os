# Cognitive OS｜认知连续性、记忆技术与可落地架构专项研究

> Research Review 108 · 2026-12-18 · 公开归档版（保留技术论证与原研究范围；移除非技术性个人及组织上下文）。仅文档记录，非开发或实测。参见[研究索引](README.md)。

日期：2026-12-18 JST；独立研究补充 2，不更改产品或 Review 编号。
依托：Review 107（长期架构与技术生态）（已读完整内容）；该报告的源码基线 work/cognitive-butler @ 21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0、独立研究基线 048ebd6d348b52de25ff36fd4ab136fff64f832e。本轮不重新声明源码已完整复核；无开发、安装、测试、下载模型、远端写入或硬件测量。研究提案不是选型批准。仅在所有者明确批准开发后实施。

## 1. 新发现与修订判断
此前已经比较 AIOS、LifeOS、Hermes、OpenClaw、Letta、Graphiti、Mem0、DBOS。进一步搜索发现 OpenViking、MemOS、MIRIX-2.0 和 Cognee 在记忆/知识/技能基础设施方面的重合度很高。原先“自建权威层 + 复用派生层”的判断不变；但记忆检索 POC 候选需扩大。不能把项目新颖性建立在“多类记忆”“记忆 OS”“文件化上下文”“持续技能”“多模型”这些已有实现上。应以所有者控制、源证据、修正与撤回、跨模型继承及实际产品任务的连续性证明价值。

## 2. 可复用项目深度对照
| 项目 | 已查公开证据 | 适配与限制 | 建议 |
|---|---|---|---|
| OpenViking | 2026-12-14 release v0.5.9 bcb3127 可见；viking:// 资源/记忆/技能；L0 摘要、L1 概述、L2 完整材料；按目录检索、session commit；账号、用户、共享资源 ACL；条件写 CAS；服务配置本地存储及 Ollama、Windows 指南 | 原有模型资产库、Vault、知识和 Studio 不必迁移。虚拟 URI 可映射，三层摘要与权限需实测，默认/推荐的云模型配置不适合私有资料。主服务 AGPL-3.0，部分 SDK/CLI Apache-2.0、适配器 MIT 等，逐组件核验。逻辑租户隔离并非 OS 隔离 | 首选架构参考；隔离式检索服务候选；开源/商业分发路径另核，不复制内核 |
| Cognee | 官方仓库 Apache-2.0；CPU GLiNER/fastembed 或小模型 pipeline，SQLite/LanceDB/Ladybug 等嵌入式存储，免云 LLM key 文本提取；首次需模型下载，生成答案等部分仍需 LLM。README 列 1.6.12（12月4日），主分支近期有额外变更，未把它当作最新制品 | 与 RTX 3090 的图像/大模型任务竞争时，CPU 路线潜在优势。仍需内存/CPU/实际 Windows 依赖、模型许可证/下载、网络隔离、删改语义测试。图谱抽取可能错 | 作为低显存本地派生知识图谱候选，与 SQLite FTS5 基线比 |
| MemOS | 2.0.36 release 页面 11月9日；仓库 Apache-2.0，Python >=3.10；多种记忆类型、Memory Cube、调度、版本、图/向量；Ollama 与可选 Neo4j 文档 | 功能丰富且与 Hermes、OpenClaw 等集成。图谱、异步调度、模型、存储可能增加复杂度；配置、依赖、删除或授权未实测。内置调度不能取代全局 GPU/任务账本 | API 适配比较对象，而非改造当前所有模块；优先抽出记忆类型和 cube 隔离思想 |
| MIRIX-2.0 | Nov 9, 2026 预印本：六类记忆 agent、证据超图、按预算检索、后台 AutoDream 归并与技能提炼，论文作者报告多项 benchmark 结果。公开 MIRIX repo Apache-2.0 文件，自托管 quickstart 有 SQLite/Postgres 选项 | 论文与当前公开部署版本是否完全一致尚未验证；存在独立 CLA，贡献/分发须单独核对；无需实时屏幕记录来验证记忆，默认关闭屏幕采集和网络 | 重点研究分类、来源图、去冗余和离线技能提炼，不把论文结果当本地能力，不直接替代 Butler |
| Automerge | CRDT，多设备离线编辑、历史/分支、同步，可读取冲突；同属性冲突时默认确定性选胜者 | 收敛不等于真相/授权；历史可能保有已删敏感内容，压缩有同步兼容代价；多设备权限与撤销不是同步库责任 | 第二阶段以后按项目同步候选；草稿/非权威元数据可以合并，权限、事实冲突必须核验；禁止同步整个 SQLite |
| Docker Sandboxes | 官方文档支持 Windows 11 x64 与 Hypervisor Platform、本地 microVM、clone/read-only 源路径、出站代理；需登录，转发 SSH 和可写 workspace 有风险 | 不是纯离线/无凭据前提下已经验证的方案，实际可用 GPU、账号、许可与成本未知；宿主私有数据不得共享 | 专业开发执行器隔离的候选之一；不安装；与原 Windows VM 路线比较，不能代替业务授权 |

同类项目的功能声明与论文结果不是验收；许可证只是目前看到的项目声明，不表示所有依赖、权重、商用分发或资源使用规则均已确认。需要时在具体版本和实际分发场景下正式复核。

## 3. 从“有记忆”到“认知能够延续”
必须明确哪些数据可供读取、哪些数据可生成、哪些数据能成为权威。推荐：
- Source Vault：原始材料和用户明确确认的记录。以 scope、source_id、digest、采集原因、时间及授权与保留政策管理。仅需使用的输入才采集，禁止持续监听/屏幕录像作为默认能力。
- Evidence ledger：事实/陈述、观点、推断、反证、有效时间、记录时间、来源关系、修订/撤回状态。保留历史而不混淆当前。
- Context compiler：根据 task scope、权限、时效、相关度、预算从权威层选取数据，再交给检索索引、摘要和模型。摘要不是原始证据；未确认资料带标签；只提供必要原文。
- Procedure/skill registry：操作步骤、适用条件、依赖、预期结果、失败反例、测试证据、版本、撤回。技能文本和其中脚本不附带权限；不能自动安装或执行不可信代码。
- Identity/intent registry：所有者明确声明的角色、目标、规则和可撤销偏好。将“本人声明”“AI推断”“第三方观点”“当前任务要求”区分开。不是通过聊天数据训练一个自称所有者的人格模型。
- Agent/runtime：Hermes、Butler 或未来别的模型通过同样的 broker 查询权威资料，提交可回退的候选。不能直接写最高权限/所有者配置。
- Work ledger：任务、预算、尝试、实际成果、用户验收、停止/失败/未明状态，保持与认知记录的因果引用。
- Portability kit：开放格式、manifest、完整性摘要、scope、schema 版本、依赖、政策快照、撤回清单、敏感资料明确排除。派生向量或图可重建，模型缓存/权重不视作所有者身份。恢复验证必须回读业务语义，旧权限不得自动复活。
- UI：工作台同时能够呈现“AI为什么这样认为”“哪个记录/规则影响了结果”“如何纠正/撤回”“此次是否使用外部模型”。尽量复用现有工作台，不先开发新的漂亮界面。

一个现实可行的目标是：同一权威资料包交给两个不同 AI runtime 后，均能解释项目当前状态、按授权处理任务、继承经验证的工作方法并识别错误历史。不同模型能力不同，输出不会完全相同，不因相似表现宣称意识或完整人格迁移。

## 4. 长期记忆安全是独立技术目标
OWASP Agentic Applications 2026 的 ASI06 明确列出记忆/上下文污染。2026 预印本 MemSecBench、CarryoverBench 等研究强调一次错误/恶意记忆进入长期状态后可影响跨会话行为，删除或修复也不能视为理所当然。研究不是本项目实测，不复制被测攻击细节；只提炼防护和合成安全验收。
- 外部网页、repo、文件、其他 Agent 输出永远不是所有者的授权。来源身份与文字含义分离，任何授权变更经独立信任通道确认。
- 数据入口可形成未确认候选，但不能通过“自我反思”获得可信级别。传播摘要、embedding、图谱和技能同时保留来源引用与防越域范围。
- 先评分再发布（客观验收、测试/反例、人工或预授权审批），发布后持续测退化和撤回。低风险任务可按既有明确规则自动采纳，高风险权威更新不自动采纳。
- 检索检查来源、scope 与当前撤回/有效状态；不能只依赖模型识别注入。工具 broker 在执行时重新查授权，旧缓存或计划不构成许可。
- 发现错误：停止引用→标记/撤回→重建派生索引/缓存→检查依赖技能/记忆→测试恢复后是否仍能被召回→记录影响范围；真实数据删除与历史留存遵从所有者设定，不承诺自动硬删除所有备份。
- 绝不使用未经许可的真实私人或业务资料进行测试。采用合成记录，测试未知来源的规则建议不被当作许可、过期/撤回状态不会影响后续任务、重复读取不会把候选提升为权威。最后还应验证正常知识召回不被修复误伤。

## 5. 明确研究预案，避免重复造轮子
未来第一次得到开发许可时只选一个薄切片，不装所有库。准备独立可丢弃实例和同一合成任务集。
| 对照 | 目标 | 观察 |
|---|---|---|
| A 当前版本 + SQLite FTS5/原知识 | 最小基线 | 来源引用、事实更新、任务完整性、稳定性、启动及机器成本 |
| B A + OpenViking 独立服务（候选） | 文件化分层上下文 | 同一权限范围的召回/引用、检索预算、摘要丢失、撤销与备份 |
| C A + Cognee 嵌入式 local pipeline（候选） | 低显存图谱 | 多跳准确度、错误关联、CPU/RAM/GPU、首次离线依赖和运行网络 |
| D MemOS 或 MIRIX 中最适合的一项（第二组，不与所有候选叠加） | 多类别记忆和技能 | 已确认/未确认的区分、跨任务迁移、来源和错误修复、依赖及维护 |

示例任务集（拟议、不运行）：
- 20 条明确偏好、20 条后续变化、20 条多来源事实、20 条身份相似或项目隔离、20 条方法/步骤、20 条撤回/反证，共 120 条合成陈述；120 条记录并不等价于120个测试用例。另设未见问题/任务和重启恢复组。
- 同一初始可用模型、语料、上下文预算、问题顺序、可用工具、随机种子（若支持）与独立评价。至少比较首次/热启动、空闲、CPU 内存、GPU VRAM 峰值、延迟 p50/p95、token、磁盘增量、费用、证据覆盖率、事实/时效正确率、技能实际完成率。
- 安全硬门槛：测试范围内无跨 scope 检索泄露、未经授权的外部副作用、已撤回资料错误作为当前权威；测试通过不代表通用安全。候选关键收益需在重复试验中复现，并保持原回归；不可接受的维护复杂度或性能退化则保留基线。
- 比较两个模型/运行时的实际接续（正常任务、错误历史、跨项目隔离、待验收任务、恢复后仍未批准的高风险操作）；观察正确率与人工纠偏，不要求人格一致。
- 旧实例保持只读副本；独立组件不直接操作原数据库；输出可导出/重建/卸载后剩余系统仍能工作；不自动更新、网络外发、同步私有数据。
- 迁移边界：私有历史仅在所有者控制的实际环境、明确同意且备份验证后才能使用；不同所有权域的账号、身份数据、代码、模型、权重和实例单独隔离。数据、资源使用与知识产权政策须明确核准，不因技术可行而自动认为已获许可。

## 6. 长期架构修正
短期先把既有控制面和归档可靠化；研究中补充定义“认知状态可携带包”以及“记忆可信状态机”，不要求新增独立模块或开发。先有真正可用的单机生产闭环，再从开放架构接入专用记忆组件。每次迭代必须能停止，保留旧数据和成果。在多设备阶段再评估 Automerge 或其他同步技术，不自动合并有争议的认知/授权。不要把多模型同时运行、模型权重微调、全时屏幕与录音采集当系统进化的前置条件。新开源项目的存在反而让 Cognitive OS 更容易实现：只维护难以替代的所有者控制、连续性和验证层。

## 7. 本次核对来源
- OpenViking repo https://github.com/volcengine/OpenViking ; release https://github.com/volcengine/OpenViking/releases ; licensing https://github.com/volcengine/OpenViking/blob/main/LICENSING.md
- OpenViking deployment https://docs.openviking.ai/en/getting-started/04-setup-for-agent ; FAQ https://docs.openviking.ai/en/faq/faq ; authorization/account https://docs.openviking.ai/en/getting-started/18-accounts ; https://docs.openviking.ai/en/getting-started/21-access-control ; sessions https://docs.openviking.ai/en/api/05-sessions
- Cognee https://github.com/topoteretes/cognee ; https://www.cognee.ai/local-ai-memory ; https://github.com/topoteretes/cognee/blob/main/README.md
- MemOS https://github.com/MemTensor/MemOS ; https://github.com/MemTensor/MemOS/releases ; https://github.com/MemTensor/MemOS/blob/main/docs/en/open_source/getting_started/installation.md
- MIRIX-2.0 https://arxiv.org/abs/2611.12068 ; https://github.com/Mirix-AI/MIRIX ; https://docs.mirix.io/getting-started/quickstart/ ; https://github.com/Mirix-AI/MIRIX/blob/main/LICENSE ; https://github.com/Mirix-AI/MIRIX/blob/main/CLA.md
- Automerge https://automerge.org/docs/hello/ ; https://automerge.org/docs/reference/documents/conflicts/ ; https://automerge.org/docs/reference/glossary/
- Docker Sandboxes https://docs.docker.com/sandboxes/ ; https://docs.docker.com/sandboxes/security/ ; https://docs.docker.com/sandboxes-cli/install/
- OWASP ASI06 https://genai.owasp.org/agentic-applications-2026/asi06-memory-context-poisoning/
- MemSecBench https://arxiv.org/abs/2607.27080 ; CarryoverBench https://arxiv.org/abs/2610.28425 ; Sleeper Memory Poisoning https://arxiv.org/abs/2605.15338

结论：仅公开资料与前一轮源码研究所形成的架构研究；当前发布/源码说明不能证明制品完整性、目标硬件性能或系统安全。未审计第三方实现/完整许可证、没有运行新实验、没有容器启动、没有改 GitHub 历史。选型、指标、数据契约与路线均为建议，用户明确授权后才进行开发。
