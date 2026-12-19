# Cognitive OS｜长期架构、技术生态与演进决策研究

> Research Review 107 · 2026-12-18 · 公开归档版（保留技术论证与原研究范围；移除非技术性个人及组织上下文）。仅文档记录，非开发或实测。参见[研究索引](README.md)。

日期：2026-12-18 JST · Research addendum v1.0（提案，不是产品版本、不修改 Review 官方编号）  
基线：Cognitive OS work/cognitive-butler @ 21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0；独立研究档案 docs/research-history-01-50 @ 048ebd6d348b52de25ff36fd4ab136fff64f832e；此前接手续航记录。  
约束：个人 AI 创新探索项目；仅当所有者明确批准开发后实施。**本轮只有文献、官方文档/发布和源码静态研究，无安装、运行、测试、远端修改、合并、迁移或硬件实测。** 本文是选型与验收建议，不是已批准架构改动。

## 摘要与决策
1. 长期目标应保持“所有者掌控的认知与生产基础设施”，而非复制某个 Agent 产品、训练一个代表主人的大模型或开发完整的操作系统内核。这里的 OS 是逻辑控制面：授权、资源、身份、状态、生命周期、证据和退出。
2. 现成轮子很多，尤其在 Agent runtime、持久工作流、检索、图谱、模型引擎、评测、备份与工具协议。价值不在重复底层技术，而在**统一所有权、可验证的状态与方法传承、数据授权和可替换适配器**。不存在本轮已经验证能够完整替代 Cognitive OS 的单一产品；也不能据此宣称没有类似项目。
3. 最接近的体系：AIOS（Agent 资源抽象）、LifeOS/原 PAI（个人意图、持久思考与工作机制）、OpenDAN（个人 Agent 与工作流）、Hermes/OpenClaw（现成个人 Agent）、Letta（版本化记忆）。重叠很大，不应以功能组合宣称首创。Cognitive OS 应用实际验收展示差异，尤其由独立所有者控制的事实、经验、授权、分支、恢复和本地多媒体执行。
4. 优先级：P0 权威状态、隔离、可恢复、回执；P1 可替换的 Butler 和可用生产薄切片；P2 可评测长期知识/技能；P3 多主体、多设备、主动服务；P4 更激进的认知研究。优先验证再引入依赖，不推倒现有代码。
5. 三项首选研究 PoC 候选（尚不启动）：(a) DBOS SQLite 持久工作流 + 现有业务控制面，(b) Agent Skills + Letta/Graphiti 设计方法 + 独立评测，(c) restic + 应用一致快照。Hermes 保留首选比较对象，但最新 v1.0.6 的 Windows 安装更新 E2E 仍有失败被放行，不升级生产。OpenClaw 对照复核。具体选型必须接受合成验证和现实硬件测试。

## 1. 长期目标分层（拟议）
- L0 所有者/授权权威：明确主体、意图、任务委托、例外、撤回；独立于 prompt 和 model。规则不是人格权重。
- L1 认知权威：原始来源与授权；事实/推断/意见/偏好/矛盾/未决；记录时间和有效时间；候选方法与验证证据；身份/分支/合并决定。只有获授权规则可发布。
- L2 管理与执行控制面：任务和 attempt 契约、审批、资源租约、事件、结果、对账、幂等、恢复；对 GUI/CLI/API 提供同一授权接口，不把每个 UI 做成独立真相。
- L3 Butler harness：可替换的解读、拆解、委派、观察和候选学习组件，不拥有长期权威、真实宿主目录或自行增权。可按需唤醒。首阶段每任务 worker，不假设一个大模型常驻。
- L4 能力层：专用 LLM、OCR/音频/图像/视频、报告、开发、浏览器、数据库等执行器；统一协议，能力声明与实际授权分离。独立安装用于接入而非统治主库。
- L5 运行基础：CPU、GPU、文件、网络、账户、VM；把真正系统隔离、GPU 资源与执行器 lifecycle 当基础设施。故障不能等同于任务停止。
- UI 是上述状态投影与交互：保留旧 CLI、Dashboard、Studio/Vault 的入口；最终收敛到一个所有者工作台，同时保留脚本可操作性。开发新 UI 时并非默认抛弃旧数据或引入复杂框架。
这一结构允许模型/Agent/数据库/模型资产适配替换而不丢失权威记录；一个生产项目在认知研究关闭时仍可交付。

## 2. 当前源码中的架构不足与具体证据
证据来自精确 SHA 的源文件（不是仅凭 README）。下表的不足是静态架构风险/功能缺口，并非已用实机复现的安全漏洞。P0/P1/P2 为建议排序。
| 编号 | 现状（源码点） | 长期问题 | 对策与验收 |
|---|---|---|---|
| A01 P0 | queue.py 的传统 FIFO 与 studio.py 17–25, 177–243 的独立 tasks/events 和 lane 互斥；butler/resource.py 有独立合成观测状态 | 同一机器存在三个语义不同的控制面。unknown 保护只在自身范围，不能全机抢占或全局 GPU 锁 | 定义唯一跨执行器 admission/lease 契约，同一任务/尝试 ID 映射；老队列只读迁移索引，禁止自动重放；先一个 GPU 独占名额、CPU可限额并行。外部执行器必须声明可核实资源 |
| A02 P0 | studio.py 189–224 先事务领取再发外部调用；240 以 sent/engine-finished 推断异常；owner.py 260–316 分开写审批和 Studio 状态并对账 | 本地提交、HTTP/进程副作用与回执不是同一事务，进程崩溃/超时需区分未知，不宜盲目自动重试所有操作 | durable workflow + transactional outbox/inbox（同一 DB 内事务），每个外部 effect 带 ID/适配器支持去重/查询/补偿；未知隔离，需可信停机证据；禁止承诺端到端 exactly-once |
| A03 P0 | instance_archive.py 20–24、58–90 仅为 jobs、knowledge、vault 显式语义验证；128–159 对文件做完整摘要 | 后续 Studio/资产库/Butler 数据库即使在同一实例中被归档和哈希，当前通用 validator 并未对其全部业务约束/资产引用进行专用验证；外部权重、凭据与软件不属于这个快照 | 统一扩展模块 schema/validator/restore manifest；实际隔离恢复后逐类回读，检查所有引用和撤销；多库一致恢复点，先 offline 之后再设计协调 online snapshot。测试旧快照不能复活已撤销权力 |
| A04 P0 | studio_server.py 111–129 本机单会话 token；butler/transport.py 受限帧与密钥；owner_control.py 配置策略；协议并非内核沙箱 | 同账户的 Agent 若具有通用 shell/files/network，则禁用工具不等于无法越权读取或执行；loopback 也不自动提供信任 | 分普通用户/VM、只读或最小项目副本、无主机真实目录、无出站网络默认；owner broker 是唯一逻辑出口；命令/文件/网络/真实审批由不同安全层执行。验证 direct file/process/egress refusal；job object 只用于受管进程树，不能充当 ACL 或 GPU 隔离 |
| A05 P0 | 知识库 knowledge.py 27–33, 56–79 为 sources + revisions，按单个 source 找原文引用，kind/status 版本化 | 已有来源 + 纠错，这是好的基础；缺少多来源关系、主体与来源角色、事件时间与有效期、跨记录反证/冲突关系、完整知识分支与撤回语义。restore 新增旧版本不自动撤销证据 | 主体、陈述、支持/反驳证据、时点、状态、policy scope 与撤回记录；明确恢复与再验证；旧生效判断和新判断共存，非覆盖。禁止把 Graphiti/Mem0 推断直接视为事实 |
| A06 P1 | butler/owner.py 197–224 10 calls、300 秒 pending；381–400 以不同固定样本已接受任务作为 lesson 验证；402–419 只对比快照与当期权威导出 | 合成试验不代表语义能力提升、跨实例或 Agent 换代真实继承；严格 lab 限额不是生产 scheduler；journal 不可编辑/删除触发器不是系统级防篡改且无保留策略 | 经验包版本化/范围/反例/指标/失效；独立验收与多模型迁移，先候选后发布；按风险分层审批、可撤销 budget，journal 加密和保留策略、hash 检验/独立锚点 |
| A07 P1 | studio.py 小型产物 BLOB 和验收回执同库；studio_server.py 67–70 base64 结果；Studio 独立管理 | 大型视频/音频资产、日志、长期产物增长将给 DB 和传输带来压力；跨实体重用及清场困难 | 延续小型原子结果；较大资产用临时文件→sha256→内容存储→短事务发布和附件 manifest；读取流式 + 范围受限；权威目录与可再生缓存不同；故障注入 |
| A08 P1 | start-ollama.cmd OLLAMA_CONTEXT_LENGTH=8192、单并行/单 resident/no cloud；butler/preflight.py 只 GET /api/ps，context_floor_only、qualified 恒 false | 适合保守试用但长任务上下文可能不足；模型规格不等于可用上下文，24GB 本地 GPU不一定能同时容纳大权重+KV cache+桌面和其他引擎 | 不改全局旧 launcher。先短上下文小模型路由，长任务分段+检索；候选隔离服务依据模型消耗测试 8K/16K/32K/64K，记录实际 context、p50/p95、峰值、停止残留与任务成功率 |
| A09 P1 | 模型资产库有 digest/source/license、引擎固定 workflow、外部下载与部署路径 | 权重版本可追溯不等于引擎、依赖、custom node、模型 template、 tokenizer、后处理均被锁定；公有仓库第三方资产许可和执行代码风险 | 统一 manifest：模型/格式/量化/引擎/工具版本+SHA、许可证和来源、能力、验收、已弃用；禁止自动运行不可信扩展；验证 artifact provenance、SBOM/更新签名 |
| A10 P1 | Butler 健康记录前台、固定报表；Studio 请求 API 直接执行；旧工作台与新 UI 并存 | 用户需观察不同入口，长任务无法稳定跨重启调度；UI 将失败、排队、运行、待验收等状态表示不足时可能重复提交 | 按需事件/通知而非常驻推理；统一状态投影和恢复入口，任务预算、取消/未知/待验、成本、所用版本、回退/停止可操作；无需先重写前端 |
| A11 P2 | 两历史 Git 分支分叉，当前产品未包含研究档案的 14 个独立提交；原始早期实验附件未完整上传 | 开发代理可能从 main 开始、错把研究草案当现有事实、遗漏失败经验；依赖快速变化 | 保留双基线。追加 ADR/来源/证据索引/版本矩阵；不合并产品和研究分支除非逐差异核验；将新报告作为独立研究补充 |
| A12 P2 | 当前没有全量真实目标硬件验收，217 项历史 CI 的通过范围明确 | 不能据绿灯宣布私有数据可迁移、真实模型/媒体效果、端到端自主协作可用 | 产品测试、模型语义评测、OS 隔离、实际成果验收四道独立门，生产以真实恢复/实际输入副本等证据批准 |

## 3. 同类项目——哪些已存在，哪些是需要保留的自有层
以下为截至研究日期官方描述/公开仓库侧证据，未安装或审计其全部实现，不能用竞品宣传代替能力验收。
| 项目 | 相关性 | 可以借鉴与复用 | 不宜直接替代原因 |
|---|---|---|---|
| AIOS + Cerebrum (agiresearch) | 很高，Agent kernel/SDK 调度、内存、上下文、工具、存储；计算机使用 VM/MCP | 资源与系统调用抽象、Agent 与宿主接口、上下文切换 | 文档所列私有持久多设备 kernel 仍含进行中目标；Python 支持 3.10–3.11；与现有 Windows/Studio/数据权限、跨库恢复契约不等价；单独隔离研究，不整合整个 kernel |
| LifeOS（原 Personal_AI_Infrastructure/PAI） | 很高，个人目标/信念/技能/学习/可验证验收/运行监控 | TELOS 的意图结构、ISA 可验标准、Cortex 记忆分类、typed workflow、统一监测和验收证据 | README 宣告 10.0.311.1，最充分路径 Claude Code + macOS/Linux，当前 Windows 未支持。允许访问文件/shell/账户；仅参照机制，不复制 UI，不安装宿主。不能推断其权威、恢复或授权完全符合本项目 |
| OpenDAN | 高，个人 AI OS、Jarvis、知识接入、多 agent workflow | 职责分层、用现有工具构建创作流程 | README 仍称早期、0.5.1 MVP，后面 kernel 有计划；不把旧计划视为当前成熟。暂参考而非集成 |
| Hermes Agent | 高，个人管家、记忆/技能形成、工具和沟通渠道 | 用现成 runtime 接入既有 typed MCP broker；比较技能形成和上下文裁剪 | 当前 GitHub latest v1.0.6 (16 Dec)，发布时放行一个未通过的 Windows install/update E2E。上轮研究 pinned v1.0.3 不是现在最新。暂禁其自主升级、plugins、host shell、外发、自写 profile 权威 |
| OpenClaw | 高，工具、渠道、gateway 和 runtime | 与 Hermes 在同一 fixture + budget 比较；吸收安全、更新与版本状态实践 | 最新 stable 2026.12.14 (17 Dec)，tag/commit verified，release note 有 package integrity；未独立验证制品和目标平台。默认不接第三方通信/宿主目录，不同时启用两个写执行主机的代理 |
| Letta | 高，长程记忆与上下文 | MemFS/Context Repositories、git 分支与文件化分层加载；自托管 App Server 可比较 | 自治写记忆不是所有者权威发布，git merge 也不等于语义合并；日志、同步点和 API 可能含私有信息。只能消费和提交候选，明确实际本地部署/模型支持、留存、网络规则 |
| Open WebUI / n8n / OpenHands | 具体应用/体验参考 | 既有本地模型 UI、知识检索、可视化工作流、受控代码代理 | 功能并不等价。n8n 是 fair-code 授权，具体许可要核对；Open WebUI 角色控制不能代替 Cognitive OS 的真数据隔离；OpenHands 适合作为专用 executor。不可用它们覆盖正式数据控制面 |

## 4. 现成轮子选择矩阵
状态：复用 = 建议下一次授权后优先实验；借鉴 = 优先研究模式；暂缓 = 达到门槛才引入。缺乏实测不宣称许可、适配、安全、性能已通过，依赖选择按组件固定版本、审查 LICENSE、transitive deps、Windows 兼容、离线运行和更新风险。
| 子系统 | 候选 | 取舍 |
|---|---|---|
| durable workflow | DBOS（官方 Python 集成指默认使用 SQLite，生产建议 Postgres）；Temporal（服务化）；LangGraph checkpoint/interrupt；Pydantic AI typed agent + durable backend | 优先 DBOS 单机实验并与现有小状态机对比；需验证 SQLite 功能限制、历史、崩溃与外部效果幂等。LangGraph/Pydantic AI 只作可换 orchestration；Temporal 等真正多 worker/多机再评估。不要同时引入三套 |
| 通用 Agent | Hermes/OpenClaw；Pydantic AI / LangGraph / Microsoft Agent Framework / Google ADK | 首选 Hermes 已有实验计划；用同一受限 broker 比较。若大框架太重或权限无法约束，用小型 typed harness 执行少数任务而非再写全能聊天 |
| 工具协议 | MCP 2026-07-28；Agent Skills；A2A 1.0；MCP Tasks 扩展草案 | MCP 是能力契约不是策略/沙箱，保留当前安全 broker。SDK/客户端协议 negotiate；对新版 stateless 兼容性重新测，不强行升级 1.29.0。Agent Skills 标准格式作为可移植技能；A2A 尽量晚于单机 Agent，状态任务接口成熟才用；MCP Tasks 草案不作权威持久账本 |
| 授权 | 本地简洁决策层→OPA/Rego 或 Cedar；Windows 标准账户、VM、NTFS ACL、网络出站约束、Job Objects | 优先独立 enforcement。OPA 有针对 Agent 工具调用的决策文档；Cedar 适合 principal-action-resource-context。两者均不是执行沙箱。现有小规则先保留与迁移，复杂策略才需要通用引擎 |
| LLM 接口 | Ollama 已有；llama.cpp HTTP server；LiteLLM（跨 provider API proxy）；vLLM/WSL | 优先复用 Ollama；llama.cpp 是细控量化/缓存/slots 备选；LiteLLM 仅多提供商需求明确再加，禁自动外发/云降级；vLLM 不原生支持 Windows，不提前引入服务器重运维 |
| 图像与媒体 | 现有 ComfyUI、FFmpeg；专业工具适配器 | 固定 workflow、受控参数、模型版本、节点依赖与输出回执；利用原引擎而非写生成器。现有 Studio 不是生成式视频全能工具；网络/自定义节点需审查 |
| 模型资产 | Hugging Face Hub model card/固定 revision；safetensors/GGUF；SLSA provenance | 现有模型库保留 owner 来源和许可；新增供应链可核验证据。model card 来源与 License 字段非完整法律证明，必须核验具体版本及使用情景 |
| 检索 | SQLite FTS5（默认先试）、Qdrant Edge embedded、Qdrant Server | 起步能全文检索就不引入大服务；需要向量/语义时做可删除重建的索引。Qdrant Edge 进程内小足迹适合备选；核对 Python/Windows、索引范围、模型和查询权限 |
| 记忆提取 | Mem0 OSS 可自托管，本地配置组件；Letta；Graphiti | 三者不同：Mem0 提取/搜索、Letta 可管理上下文、Graphiti 时序图谱。按实际评测选一或分域，不把它们作为独立权威事实库。禁止自动使用默认云 LLM/embedding；模型推断保留未确认 |
| 知识表达 | W3C PROV-DM；来源/关系图；Graphiti 1.0.1 | PROV 实体/活动/代理概念映射实际受控证据数据。Graphiti 新版本支持时序、来源、非空 group scope；需要数据库、LLM、embedding 和自己的访问控制。1.0.1 于 17 Dec 发布且有破坏性 API 迁移，不立即采用 |
| 备份 | SQLite Backup API；restic（Windows/Linux/macOS、加密/去重/恢复检查）；独立介质 | 先现有 archive validator + 协调停写/单库一致快照，再 restic 做独立备份传输、核验与保留。restic 不提供业务语义快照，不自动解决全部数据库与已撤权数据恢复 |
| 观察 | OpenTelemetry GenAI conventions（harness 语义）；现有健康/journal | 统一 task/attempt/trace/engine/skill/system IDs、时延/预算/状态。OTel 是观察通道不是审计权威。默认局部输出，不记录完整私人 prompt、token、文件内容；导出前筛选 |
| 评测 | Inspect AI sandbox＋dataset/solver/scorer；Promptfoo 安全/功能测试；SkillFlow、LongMemEval-V2、ContinualSkillBench | 建立合成、可复跑、可精确确认的评测套件，保留旧回归真实身份。Promptfoo 攻击生成 provider 默认可能另用云端，必须改离线/合成；Inspect sandbox 工具只在经规范授权路径隔离。无真实业务和个人数据进入公共基准 |
| 迭代学习 | Agent Skills＋DSPy/GEPA（评价驱动 prompt 候选优化） | 可复用搜索/反思优化，不让优化器改验收或自授权限。用固定预算、盲测、对照组和回滚发布。不要一开始做连续模型微调或永久权重改写 |

## 5. 最新趋势与 Cognitive OS 的合理创新点
### 5.1 Harness 与协议逐渐标准化
今天需要区分 Model（能力）/Harness（工具循环与上下文）/Durable execution（恢复）/Owner authority（真实许可）。MCP 2026-07-28 规定 HTTP 授权与安全约束；官方 TypeScript SDK v2 指向该版；stdio 凭证路径不同。MCP Tasks 扩展仍有 draft，A2A 1.0 适合跨 agent 任务协商；都不能传递未经 owner 授权的私有资料或替代权限判定。优先保持已有 MCP 九项工具面，不为多代理炫技而开放通用 shell。

### 5.2 长期记忆不是更大的聊天上下文
- 原始经历/材料、结构化陈述、工作中临时记忆、学习成果、执行记录分别存。知识不能仅为 vector chunk，出处、冲突、撤销、失效、主体角色和时间都要能表达。
- Letta Git-backed context repositories的可分支版本化设计和渐进披露适合把工作记忆变成可阅读可导出的文件。Automated merge 比较值得吸收，Cognitive OS 的长期权威仍需审批和冲突解决，禁止把分支自动合并成年份不同的同一个事实。
- Graphiti 时序图支持有效时间、关系、来源和查询；若接入，应该是从权威记录可重建的派生图谱 or 候选提取器，必须履行撤回、隔离和引用追溯。
- 概念数据格式建议：Entity(id,type,owner_scope,validity), Assertion(id,subject,predicate,object,kind,status,confidence/uncertainty,claimed_at,valid_from/to,source_ids,revision,parent), Event(actor/role,action,target,input_digest,policy_revision,result,stamp), Decision(owner,scope,criteria,reason,revision,expiry), Skill(id,version,scope,inputs/outputs,dependencies,test_refs,negative_cases,status,parent), Artifact(ref,digest,source,license,linkage). 字段只是设计草案，必须保持旧条目的可读/双向映射，不强制现在全部实现。
- 撤回和清除不是把不同记录粗暴删掉：对活跃索引和授权立即阻断，备份保留需如实列示；受限数据隔离/删除与痕迹保持要由所有者政策决定。
- 不承诺“复刻某人”“强人工意识”“永远正确”。本项目真正可量化的连续性为迁移资产、方法、约束、偏好、决策依据、纠错可追溯和跨模型表现差异。

### 5.3 技能的持续演化与独立评测才是正确的学习路线
2026 预印本三份很贴合：
- ContinualSkillBench (2026-08, arXiv:2608.03874)：5 个领域依序各100子任务；共享前文/反馈平均可与显式技能管理相当，强弱模型/领域差异明显，弱模型容易产生碎片。不是技能越多越聪明。
- SkillFlow (2026-04, arXiv:2604.17308)：166 个任务/20 族；部分模型从显式跨任务技能获益，部分几乎无改善甚至退化。失败模式包括错误强化、碎片堆积、不会修复。不可外推到其他本地模型或个人认知。
- LongMemEval-V2 (2026-05, arXiv:2605.12493)：451 条问题，静态信息、动态状态、方法流程、环境陷阱、前提意识五类；适合设计环境经验测试，而不仅用户偏好回忆。

推荐学习流程（提案）：获授权任务→执行轨迹→独立验收→反思失败与证据→候选 skill/memory→从不同任务与未见反例做验证→owner review/规则批准→版本发布→择期重测与失效。任何被拒绝/撤回的内容不得自动复活。区分自动候选与自动采用：低风险、可回退、客观验证、明确授权者才允许自动执行/发布，其余保持候选。
Agent Skills 标准只提供可携带的文件结构，不能附带执行许可。技能包要有 source/evidence, expected input/output, dependencies, compatibility, known failure, owner_scope, verification, provenance 和 revision；脚本需单独审查和隔离。DSPy/GEPA 可生成优化候选，但不能决定评价标准。评价固定 holdout，不让优化器看到答案，不依赖单个 LLM 主观评分。

拟定实验（不执行）：同一个任务集与预算，A无历史/B历史文本/C冻结专家技能/D持续更新可审核技能；训练/开发集和未见测试集隔离，比较成功率、权限违规、人工修改、时间、token/显存、复用率和退化。在模型换代/压缩/撤销/长间隔恢复后重复。验收阈值由初始基线和所有者风险决定，不用累计日志条数或 agent 自评做成功标准。

### 5.4 本地多模型与 RTX 3090 的现实
当前公开技术示例：Qwen3.8-27B 的官方卡支持 native vision-language 多模态，原生 context 262144；Ollama catalog 2026-12-18 观察到同一模型标签不同后端 artifact 约18/19GB，Q4_K_M 路径可见。Gemma 4 家族含 E2B/E4B/12B/26B A4B/31B，适合比较不同任务层级。不能将 artifact 文件大小当 VRAM 精确占用。按 RTX 3090 24GB 的名义配置（实际设备/可用显存未盘点），大模型权重＋KV/cache＋runtime＋桌面＋安全余量可能超限；官方 Ollama 建议 Agent 工具上下文至少 64K，但硬件是否做到必须实测。Ollama 并行请求放大上下文缓存，Flash Attention / KV quantization 可降低开销但可能损质；先单并发、保守独占，别为“多代理”强行常驻多模型。
- 体验策略：小模型/规则分拣、短文本/检索，按需强模型推理；图像和视频独立引擎；在更长任务中摘要/检索/状态机而非把全人生历史输入 prompt。
- 测试矩阵：当前模型基线 vs 一个小模型 vs 一个 12–27B 量化候选；8K/16K/32K/64K 适配有效 context（若显存不足标不能运行，不调整阈值掩盖），工具 schema 正确率、任务完成率、首 token/总时延、峰值 GPU/CPU/RAM、恢复和释放。记录模型 revision/digest、量化、模板、引擎、driver、指令、测试集及预算。多模态输入单独评测。
- 绝不默认新模型下载、替换原模型、外发私有资料或付费 cloud。未来本地/远程混合策略必须逐任务显示位置、数据类别、预计成本和授权；数据清除、缓存及日志留存纳入约束。
- 单机足够就保留单机；大规模并发、跨机器或性能瓶颈实测再引入 vLLM/Temporal/多 GPU。MCP 工具 API 不直接暴露所有资源管理接口。

## 6. 未来目标及分批路线图
不承诺具体日期/周数；按可验证交付拆分，每一周可单独停止，维持产品完整性与历史可追溯。
| 阶段 | 范围 | 放行/退出条件 |
|---|---|---|
| R0 研究基线（本次） | 结论、双基线、组件候选、门槛、源码风险 | 已完成文档；不执行 |
| R1 可靠地基 | 维持旧代码，统一 task/attempt ID 与分域状态术语、外部效果 ledger、归档 adapter 验证注册表、恢复/撤销/OS 信任边界 | 新旧数据对照、独立副本恢复、断点/未知状态、禁止盲重试、越权拒绝，原 217 回归不丢；未过退回旧版 |
| R2 单机可用生产切片 | Studio/Vault/Butler 同一任务的薄链路、模型注册和一条真实生成/报告/交付验收，任务状态不靠 owner 手动拼接 | Windows 真实合成数据、最小权限、无不期望出站、正确成果摘要、取消/回执/回退；上轮 Windows 未验证不可宣传完成 |
| R3 Runtime 选型 | Hermes 与备选比较，现有九项 broker→有限真实工具；DBOS SQLite/原 state machine 小实验；协议与 schema 版本适配 | 相同输入/结果/权限/预算；10 simple + 5 multistep 的已有试验规格，加重启/超时/拒绝/缓存检验；不能绕过独立审批和真实隔离。未过不采用 |
| R4 长程记忆与技能学习 | 来源权威、候选提取、FTS/向量/图谱按需求、版本化技能、跨模型持出 | 独立 holdout/退化检测、删除撤销失效、跨模型导出复验、反证上下文；可关闭学习不影响工作 |
| R5 多操作者与多设备 | 项目委托权限/全局资源、其他机器和远程 agent、主动日程/健康 | 撤权生效、隔离、配额、回执、恢复点和外发符合授权，不将用户同意一次视为无限委托；无必要不接外部渠道 |
| R6 认知深层探索 | 主体连续性、分身、长期改变与更细学习迁移实验 | 控制自身身份/权威边界；量化效果、保留不同主体视角、明确不可迁移或无法确定；不承诺意识或人格复制 |

每轮必须有：具体目标、源/研究 SHA、回归清单、已知差异、对照数据、技术决定、未验收项、停止点。研发可间断，但不得让权威数据只存在某个 Agent 的会话中。新 wheel 接入前固定版本与 license/依赖、发布签名/校验、模型来源、独立输出副本、移除/回退路径和无联网默认；安装、许可证法律适用性/付费 API/实际迁移由明确批准另行处理。

## 7. 首轮开发获授权时的比较实验（不是本轮执行）
最小 4 个对照 PoC：
1. Workflow: 旧 state machine vs DBOS+SQLite，合成任务 3 步（入库、执行、回执），注入 crash 前后、重复请求、取消/授权撤回、重启、上一版回读。验收：无重复不可逆副作用；未知明确；状态不丢；证据完整；安装依赖/回退足够轻。若 DBOS 增益不足继续旧方案。
2. Memory: SQLite FTS5/结构化来源 vs Mem0 or Graphiti local optional（选择一项）；合成 100+ 条跨日期矛盾/修订/撤回/同名/多项目陈述，版本化真相与 query holdout；对比证据支持率、漏检、错误跨范围读取、删除生效、资源占用。结果不是人格复制。
3. Agent: 固定九项 MCP tool contract、同一 10+5 case 与相同可用模型/资源；Hermes/独立小 harness/OpenClaw 不同时写同一库；记录工具参数准确率、无权限异常、重启后 receipt、真实 Windows 环境的回退/封包验证。若最新 Hermes 的 Windows 更新失败不能独立说明，不准替换旧运行版本。
4. Backup: 独立 synthetic instance 覆盖 vault/jobs/knowledge/Studio/asset/Butler/owner policy；manifest+application validator，再用 restic 加密外部副本；模拟一写者漏停、摘要损坏、旧权限复活、磁盘空间不足、加密 key 丢失等故障路径（只在可丢弃副本）。不以 ZIP/文件哈希通过替代真实可读成果。

## 8. 来源目录（公开查阅截至 2026-12-18；第三方官方主张并非本项目实测）
项目源码：
- https://github.com/chenzihuan67/cognitive-os/tree/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0
- https://github.com/chenzihuan67/cognitive-os/blob/048ebd6d348b52de25ff36fd4ab136fff64f832e/docs/research/review-46-50-architecture-v1.0.md
- https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/instance_archive.py#L20-L90
- https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/studio.py#L177-L248
- https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/butler/owner.py#L195-L419
- https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/knowledge.py#L27-L81
现成体系/运行：
- AIOS https://github.com/agiresearch/AIOS
- LifeOS https://github.com/danielmiessler/LifeOS （PAI URL actual redirect；README version 10.0.311.1，latest release endpoint unavailable，本轮不声称独立验证发布）
- OpenDAN https://github.com/fiatrete/OpenDAN-Personal-AI-OS
- Hermes latest https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.6 （本轮未下载制品；Windows E2E waived）
- OpenClaw latest https://github.com/openclaw/openclaw/releases/tag/v2026.12.14 ; security https://docs.openclaw.ai/gateway/security
- Letta https://letta.one/blog/context-repositories/ ; https://docs.letta.com/self-hosting
- DBOS https://docs.dbos.dev/python/integrating-dbos ; https://docs.dbos.dev/explanations/migrating-from-temporal 
- Pydantic AI https://pydantic.dev/docs/ai/capabilities/durable_execution/overview/
- LangGraph https://langchain-ai.github.io/langgraph/concepts/human_in_the_loop/
- Microsoft Agent Framework https://learn.microsoft.com/en-us/agent-framework/overview/
- Google ADK https://github.com/google/adk-python
- Open WebUI https://docs.openwebui.com/features/authentication-access/rbac/
- n8n https://docs.n8n.io/
- OpenHands https://docs.openhands.dev/openhands/usage/agent-canvas/overview
- MCP https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/basic/authorization/index.mdx ; https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/basic/authorization/security-considerations.mdx ; https://tasks.extensions.modelcontextprotocol.io/specification/draft/tasks
- A2A https://a2a-protocol.org/latest/blog/2026/03/12/a2a-protocol-ships-v10-production-ready-standard-for-agent-to-agent-communication/
- OPA https://www.openpolicyagent.org/docs/agent-tool-calling ; Cedar https://docs.cedarpolicy.com/auth/authorization.html 
- Microsoft sandbox https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file ; Job Objects https://learn.microsoft.com/windows/win32/procthread/job-objects
模型和资产：
- Ollama https://docs.ollama.com/context-length ; https://docs.ollama.com/faq
- Qwen https://huggingface.co/Qwen/Qwen3.8-27B ; https://ollama.com/library/qwen3.8:latest
- Gemma https://huggingface.co/google/gemma-4-31B
- llama.cpp https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- vLLM https://docs.vllm.ai/en/stable/getting_started/installation/gpu/
- LiteLLM https://docs.litellm.ai/docs/ ; ComfyUI https://docs.comfy.org/
- HF model cards https://huggingface.co/docs/hub/main/model-cards ; SLSA https://slsa.dev/spec/v1.2/provenance ; NVIDIA monitor https://docs.nvidia.com/deploy/nvidia-smi/
数据、学习和评测：
- SQLite backup https://sqlite.org/backup.html ; FTS5 https://www.sqlite.org/fts5.html
- restic https://github.com/restic/restic ; https://restic.readthedocs.io/en/stable/050_restore.html
- PROV https://www.w3.org/TR/prov-dm/
- Mem0 https://docs.mem0.ai/open-source/overview
- Graphiti https://github.com/getzep/graphiti/blob/main/README.md ; https://github.com/getzep/graphiti/releases/tag/v1.0.1
- Qdrant Edge https://qdrant.tech/documentation/edge/
- Agent Skills https://agentskills.io/specification
- DSPy GEPA https://dspy.ai/current/tutorials/gepa_ai_program/
- OpenTelemetry https://opentelemetry.io/blog/2026/agent-harness-genai-instrumentation/
- Inspect AI https://inspect.aisi.org.uk/ ; https://inspect.aisi.org.uk/sandboxing.html
- Promptfoo https://www.promptfoo.dev/docs/red-team/quickstart/
- ContinualSkillBench https://arxiv.org/abs/2608.03874
- SkillFlow https://arxiv.org/abs/2604.17308
- LongMemEval-V2 https://arxiv.org/abs/2605.12493
- OSWorld https://os-world.github.io/

**结论**：Research = COMPLETE AT AVAILABLE SOURCES；Candidate components = SHORTLIST ONLY；DEVELOPMENT / INSTALL / TEST / DEPLOY = HOLD. 最新公开版本状态为当日查询结果，开发前重新核查。未实测 target hardware、版本制品、网络隔离、外部工具、benchmark 或性能，未穷尽每个新项目、许可证/供应链。以上架构排序、PoC 和门槛为研究建议，未经所有者批准不得视为实施要求。

