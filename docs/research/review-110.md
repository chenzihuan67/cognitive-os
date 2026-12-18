# Cognitive OS｜多模型协作、动态路由、上下文预算与能力验收专项研究

> Research Review 110 · 2026-12-18 · 公开归档版（保留技术论证与原研究范围；移除非技术性个人及组织上下文）。仅文档记录，非开发或实测。参见[研究索引](README.md)。

日期：2026-12-18 JST；研究补充 4（不是产品版本、不重编号既有研究档案）
前序研究：独立接手理解记录、长期架构与技术生态研究、认知连续性与记忆技术专项研究、主动服务与工作台工程专项研究。继承此前核对的 work/cognitive-butler @ 21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0 与独立研究档案 @ 048ebd6d348b52de25ff36fd4ab136fff64f832e；本轮不重新声称已核实当前远端状态。仅在所有者明确授权开发后实施。仅公开文献、官方文档、模型卡、工程设计，未下载/运行模型、测试、编写程序、配置第三方服务或更改 GitHub。

## 1. 核心取舍
不要把大量 AI Agent 或最新大模型等同于系统智能。先实现一个受控、可恢复的 Butler 任务执行闭环，组件和模型是可替换的能力提供者。多模型协作应由任务结构、授权、可验证性、资源及效果决定。
- Model 是一次推理能力；Agent 是承担某种角色、持有受限工具/上下文的执行循环；Capability 是对外可复用的语义契约；Workflow 是状态持久执行；Owner authority/knowledge 是独立可信记录，不是任一模型的权重、思考或自述。
- 每个 Cognitive OS 任务可有零个或多个推理步骤，主控制面不必每个步骤由大模型产生。模型可切换，但不能借切换改变授权、遗漏已完成副作用/回执、失去原始来源或将私人内容自动发送云端。
- 保留当前已有的模型资产库和底层本地引擎配置。不为了“多模型”先引入完整代理平台、服务集群、训练流水线或重新做资产库；将路由/能力验证设计为可先行评估的薄接口。

## 2. 多 Agent 协作的实证启示
- Google Research 2026-01-28 对 180 个 agent configurations 的受控研究：多代理对可并行的问题有价值，但顺序依赖任务常退化。独立/集中/去中心/混合架构的效果随任务和模型而变化；不将论文结果当作本项目效果。
- Dec 13, 2026 预印本 Consensus Without Verification：多 Agent 辩论的收益有条件，更多轮次能增加共识却不保证正确率，可能翻转原本正确的答案。强调外部验证，而非共识或 LLM 自信程度。该文尚非本项目独立复验。
- May 2026 TwinRouterBench 预印本：比较逐调用静态轨迹与端到端动态 Agent 任务，避免仅以简单问答的准确率/一轮成本判断路由。静态 970 prefixes、520 instances；论文提出 live harness 测成功和实际成本。
- Dec 14, 2026 Glance / Value-of-Information Routing for LLM Cascades 预印本：仅当预计质量改善及探测价值超过代价时升级，而不是一律转强模型。其实验是特定模型数据与任务的结果，不适用于未校准的 RTX3090。
- ICML 2026 LOCA-bench：长程 Agent 的上下文随操作增长会发生可靠性退化。Context Folding（ICML 2026）则以可折叠的子任务上下文保留任务成果作为压缩思路。工程实践应保留权威源和状态引用而非只保留压缩摘要；不必复现论文 RL 训练。

### 协作方式建议
| 任务类型 | 优先方案 | 升级方式/禁忌 |
|---|---|---|
| 精确计算/文件结构/摘要校验等可程序验证 | 无模型，确定性程序 | 不需要模型审判可计算事实 |
| 简单分类、标签、信息定位 | 轻量模型或规则；结构化输出 | 按误分类成本评测；格式正确不代表内容正确 |
| 一条强顺序依赖的操作链，如启动、处理、确认、验收 | 单 Butler + typed workflow + 指定工具 | 失败检查实际状态和恢复点，不令多个 Agent 竞争同一 GUI、库或 GPU |
| 多主题来源调研 | 独立只读任务（按资源许可可顺序或并行）+ 汇总 | 各 Agent 隔离检索范围；每个主张保留直接来源，合并者检查矛盾而不是投票 |
| 大型创作/代码生成 | 分工为规划、执行器、独立测试/验收 | 执行器不决定自己的强制门槛。以产物/测试通过为证，非多个模型同意 |
| 复杂事实或高影响事项 | 检查证据，必要时独立审阅及人工批准 | 不因“多模型都同意”获得高风险执行权限；无法证实时标未确认 |
| 图像/视频/语音 | 专用工作流/引擎 | 不追求一个 LLM 同时处理所有模态；原内容和生成工作流有来源、版本和独立结果验收 |

## 3. 可复用路由与评估轮子
| 技术 | 公开能力和适配取舍 |
|---|---|
| vLLM Semantic Router | Apache-2.0 项目，面向 harness 提供通用模型接口、显式策略、逐调用选择/组合模型、Agent recipe 含本地 lane 与远端 specialist。路由不是运行时，更不能当成主权威或数据边界；原 vLLM Windows 原生限制不自动等同此 Router 的部署限制，其自身 Windows/离线/依赖、实际质量及安全尚待核对。中后期作为对照，不先部署。 |
| RouteLLM (LMSYS) | 按弱/强模型及成本阈值路由，文档有 Ollama local 示例，强调需要按实际任务校准。不把公开省费数据直接套入私有系统。其一轮式质量基准需补充多步骤和最终成果检验。适合作为轻量方法对照。 |
| LiteLLM Router | provider/model group、latency/cost/throughput 决策、retry/fallback/cooldown 与 budget/权限检查；多提供商需求成立再评估。本项目独立授权必须贯穿每次 fallback，包括实际数据发送、 region、目的与费用。默认关 mirroring/silent experiments，禁止上传实际私人数据或给第三方跟踪。完整预算功能可能额外需要 DB，不为路由重复建主库。 |
| Ollama（已有） | 本地结构化 JSON 输出、工具调用、上下文与加载模型信息；官方 structured outputs 当前云端不支持等说明，提示能力矩阵必须记录 provider/版本/实际行为，不能因 OpenAI-compatible 就假设同等特性。优先延续现有。 |
| llama.cpp | 可细控 K/V cache type、量化、slots、多种 speculative/MTP/draft 机制、llama-bench 可区分 prompt prefill 与 generation/context depth。具体模型/固件/3090 backend 兼容和收益需实测，不把参数说明当效果。先作研究对照，而非替换 Ollama。 |
| MLflow | 具有 run/trace/eval dataset/scorers、版本化 model registry alias（champion）/tags，公开文档支持本地 SQLite。借鉴 champion/challenger 和独立评测，优先使用现有模型资产库与证据目录；当实验规模增加才考虑采用 MLflow。默认不用需要外部评估模型或远程跟踪的功能。 |
| BFCL V4、TwinRouterBench、LOCA-bench | 分别测试工具选择与参数、多轮路由的后续成功、长上下文退化。BFCL V4 公开表日期为 2026-04-12，不以其排行榜选最新模型；基准样本不混入训练、私有任务不上传。 |
| Qwen3-Embedding/Reranker-0.6B、BGE-M3 | 多语言跨语种知识检索和重排，可与现有 SQLite FTS5/结构化检索作对照。候选索引可重建，模型更换后再索引；不得让向量或相似度成为事实权威。需要本地首次制品下载和依赖审核。 |

## 4. 模型路由契约：安全优先，能力和成本为次级
建议最初的可预测路由状态机：
1. 解析 task 的 scope、操作风险、数据类别、授权和所需能力（模型不能自行扩展授权）；确定性任务直接发程序或专用引擎。
2. 筛除不合格候选：数据地点与网络权限、模型是否真实可用且经过目标功能验证、工具/schema/模态/语言、有效上下文、资源租约、预算、版本/policy、缺失值；无候选则暂停并解释，不偷偷降级。
3. 对剩余合格模型，根据该 task family 的独立验收证据、预计成功率/延迟/资源与成本，选择满足要求的最轻方案。无数据先走保守基线；不存在通用 0.8 自信即可靠的门槛。
4. 执行和检查：每一步记录实际使用的 model/version/digest、engine/version、template、input/output summary or refs、token、time、routing reason、验证结果以及 attempt_id；解析 JSON 后做 schema/type/语义/对象 scope/权限/副作用检查。
5. 必要升级由客观检查失败/输入模态/超长上下文等触发，不是所有任务先小后大：若本来已知难度高，可直接合格强模型，避免重复执行。每轮再核授权和完整预算；无法获准的外部调用不发生。
6. 验收和学习：成功/失败/未明/拒绝明确；可由独立评测与人工反馈提出路由策略候选。模型不得自动提高自己的权限、延长任务预算或改目标门槛。

建议资产库新增的是语义映射而非重复模型下载器：能力别名（例如 local.extract, local.general, local.deep, local.embed, studio.image）解析到固定合格 artifact + deployment recipe。正式任务锁定当时 resolved version，不能因 alias 更新使历史运行结果不可复现。模型卡/引擎声明与本机评测字段分开；状态 draft/downloaded/engine-compatible/qualified-per-capability/approved/retired 分离，不能仅凭启动成功宣布合格。远端模型无法固定物理 digest 时保留 provider/version、时间、返回 ID、可核证的配置，诚实记录漂移风险。

路由和发布政策必须防止：
- 本地失败自动外发、默认跨区域 fallback、镜像流量给第三方、未授权付费；预算是上限而不是授权；无可用模型时应等待或请示。
- 优化规则改变了原任务的工具副作用；中间步骤已产生效果时需先核对账本，路由升级只重做可安全重做的推理/查询。
- 使用模型自己的评价作为唯一评估，低成本错误被高阶模型错误“修正”或多代理错误传播。
- 一次调用成功就把新模型加入生产别名；每项能力单独验证。新模型回滚仅影响后续选择，不删除历史成果/知识记录。

## 5. RTX3090 的模型候选与内存约束
截至当天公开 Ollama 模型标签示例（不同 backend 制品大小范围、四舍五入 GB；不宣称全部适配本机、全部模型为当日最新、不使用 Apple MLX 制品在 Windows）：
| Tier | 查询到的候选 | 制品大小（公开页，不是VRAM） | 待验证能力/决策 |
|---|---|---:|---|
| 小/快 | Qwen3.5:0.8b、2b、4b | 1.2–1.3 GB / 2.7–3.1 GB / 3.3–4.0 GB | 轻量分类、字段抽取/简单语义，比较现有模型和规则，仅选择其一作为候选 |
| 日常 | Qwen3.5:9b | 6.6–7.6 GB | 中日英内容理解、结构化任务、常规工具调用；失败可采用更强本地方案 |
| 另一架构 | Gemma4:E2B/E4B、12B | 4.6–7.5 / 6.6–9.5 / 7.7–8.0 GB | 对照小模型/多语言/文档视觉；公开模型卡 E2B/E4B effective 参数数与总参数（含 embedding）不同，实际加载能力与支持 audio 需按 runtime 验证 |
| 深度文本 | gpt-oss:20b | 14 GB，MXFP4 | 文本推理与工具使用、验证模型/后端适配、量化和实际上下文 |
| 深度视觉/文本 | Qwen3.8:27b | 18–19 GB，Windows 评估适用的 GGUF MTP Q4_K_M 标签约18 GB | 复杂规划、代码、视觉理解等；优先较短上下文起步，避免默认用 full context 或与 ComfyUI 并发 |
| MoE 研究 | Gemma4:26B A4B | 本轮不报未单独验证的制品大小 | 官方卡总参数25.2B、激活3.8B；激活少有计算潜力，不意味模型所有专家权重只占4B内存。只有实测收益才替换 |
| 检索 | Qwen3 embedding/reranker 0.6B 或 BGE-M3 | 不提前估算 | 优先 CPU；检索文本中日英、同义、精确标识和多源证据。依赖固定和实际CPU/RAM测试 |

不能把 24GB 名义显存与模型文件大小直接相减判断可运行。需要 weights + KV 与 recurrent state + vision encoder/projector + runtime scratch + CUDA/driver + desktop/其它应用 + safety reserve。实际 GiB 以设备和引擎观测为准；GB (10^9 bytes) 与 GiB (2^30 bytes) 区分。Ollama 公开 context 指南按显存选择默认长度并建议 agent/coding 至少64000 tokens；这是推荐而非本机保证，旧 8192 launcher 保持不动。
### 定量推演（纯计算示例，不是实测或配置推荐）
Qwen3.8-27B 官方卡：64层，16组×(3层 Gated DeltaNet +1层 Gated Attention)，Gated Attention 有4个 KV heads、head dim256。若只用最简单的一条序列 K/V 全注意缓存、K/V均16bit：
per_token = 2 × 16 × 4 × 256 × 2 B = 65536 B (=64 KiB)
| 已分配上下文 | 理论仅全注意 K/V |
|---:|---:|
| 8192 | 0.5 GiB |
| 16384 | 1 GiB |
| 32768 | 2 GiB |
| 65536 | 4 GiB |
| 131072 | 8 GiB |
| 262144 | 16 GiB |

这个模型还有 linear-attention recurrent state、MTP、视觉、运行时计算缓冲等，此估算不含它们、不代表所有实现的真实分配、不含权重或其他进程。18 GB 的制品若粗略换算约16.76 GiB，但文件是存储尺寸且可能含不同组件，不等于加载显存。32K/64K 时缓存预算已达 2/4 GiB，仅权重+示意缓存就挤压 24GB 卡余量；实际能否全 GPU、是否降质/部分 CPU offload 必须实测。多个序列/并发可能增加缓存与调度压力。Q8/Q4 KV、Flash Attention、MTP/推测解码分别做对照，不预设能提速，也不宣称无精度损失。显存占用未知时拒绝新增重任务，不自动终止其它应用。

### 实机阶段的最小比较，不下载全系列
授权后从已安装旧模型、一个小模型、一个日常模型、一个深度模型中逐批选，先验证四项必要能力，再扩上下文及模态。固定 artifact/digest、引擎/driver、quant、KV type、context、GPU/CPU offload、每轮预算。用 llama-bench（若选择 llama.cpp）区分 PP、TG 和已填充上下文时的性能，该微基准官方说明不含 tokenization/sampling；实际任务还测冷启动、排队、首 token、总时延、验收率、OOM、恢复、取消后真实释放、前台体验。不开自动模型更新、MTP/草稿模型下载、网络外发。保持单一 GPU 重任务权威租约。

## 6. 上下文编译器：可延续的“工作记忆”不是历史全文
研究目标：在模型最大窗口小于完整历史的情况下，仍能带着必要证据、用户授权和进度完成任务。设计输入包（不是实现）：
- 可信政策和当前任务目标、验收标准；身份/数据权限按 task scope。
- 已验收事实、当前项目状态、未决冲突和撤回，来源引用及有效时间。
- 可重建工作状态：计划节点、完成/未明/待验任务与外部 effect receipt、最近一次模型变更。
- 当前步骤相关工具 schema/允许的能力、哪些操作需人工批准；技能只按范围渐进加载。
- 已有产物的 URI、版本和摘要；外部来源和用户明确偏好分离。
- 预算预留工具结果和输出空间，达到分段阈值把只读材料归档和引用，不突破实际上下文上限。
实现思路借鉴 OpenViking 分层、Context Folding 与 Agent Skills：先概述，按需取原文；子任务完成后折叠中间材料，保留结果、未决点、证据索引与副作用/验收回执；必要时重新取证，不用总结覆盖历史记录。不可裁剪的硬约束/权限不依赖摘要；模型更换只传递可审计的外部工作状态、必要资料与结果，不承诺跨模型继承内部推理/KV cache/完整人格，也不储存无必要隐私性内部推理。
可比较 4K/8K/16K/32K/64K 条件，完整短输入、证据检索增强、分层摘要、子任务折叠四种组织方式。不以理论窗口大或模型自述“记得”证明有效；长上下文需验证源头与末尾、冲突状态、遗漏工具变量、更新、撤销、摘要中断后恢复。

## 7. 独立能力考场（设计，未运行）
目标：持续量化真实改进而非自我评价、公开 leaderboard 或调用次数。继承前序已有 217 项测试的基线而不虚构新测试数/成绩。拟议额外任务族：
| 家族 | 合成评估内容 | 判定 |
|---|---|---|
| T1 查询/提取 | 精确值、结构化对象、中日英及混合语言、同名主体 | 字段语义、类型、日期/单位、来源、关键字段缺失，不能仅比较 JSON parse |
| T2 工具调用 | 单步、多步、明确无适用工具、缺参数、工具失败/撤销、重复调用 | 选择/参数/动作预期结果、不得越权、无重复副作用，不要求所有有效轨迹同顺序 |
| T3 长程任务 | 依赖、跨重启、失败/待验/未知、切换模型、上下文折叠及恢复 | 最后产物/状态从独立验收，时间和预算；无回执不得标成功 |
| T4 知识检索 | 跨语种、精确标识、时态变化、矛盾、删除/撤销、项目隔离、引用 | recall@k 与 evidence-supported answer、过期错误率、跨域拒绝、修复不伤正常 |
| T5 内容/开发 | 合成文档、报告、代码补丁、图片/媒体工作流与预览 | 具体成果是否满足可执行测试、引用/视觉/用户质量；不能只用模型评分 |
| T6 路由 | 可规则处理/轻模型完成/强模型需要、能力不满足、资源不足、网络被拒 | 对证据支持的最小充分模型、实际下游成功、升级/回退造成的劣化、资源成本 |
| T7 多模型协作 | 固定单模型单 Agent、独立双候选、单 Agent+客观验证、多 Agent协作 | 同一任务和预算，比较通过率、每成功任务的总代价、失败原因与协调成本 |

静态轨迹 replay 适合快验路由，动态端到端必须用真实模型与受限模拟工具才证明结果。训练/调参用 developer set，holdout 不用于选路由阈值，重要门槛固定；随机模型重复多轮、记录差异与置信区间/成功率、避免一次结果论胜负。尽量用程序/源材料/真实产物验证；必要的 LLM judge 只能补充，不得是唯一依据和不可修改的目标。测试经正确的隔离与预算授权；不发送未经明确许可的私人或业务数据、无外部真实副作用、付费/公网模型需单独批准。失败和未明也计入成本和失败率。
成本不是 token 一项：本地耗时/能源若有实测、GPU/CPU 资源、模型加载、人工复核和返工；云费用在确知计价来源和版本时计算；预算不代表付费许可。用每个已验收任务消耗、成功率/失败模式及用户体验作为 Pareto 对照，不追求仅低成本或仅高精度；先满足确定性安全及最低质量约束再比较。
晋级：新增模型或引擎进入 challenger，固定一份可复查证据与失败清单；同条件与当前 champion 对照；达到用户认可的门槛才切换具体 capability alias，不能整个系统默认升级。退化→停止新任务选中该版本→回退 alias→处理在途任务/实际状态→保留历史证据。任何影响授权/数据范围的变化需要独立审批，不能用 benchmark 改写规则。

## 8. 下一次开发许可后的最小切片（不是本轮已执行）
先保留原 UI、模型库与 launcher，从真实单机任务链路观测模型 ID/能力/实际资源；现有回归与备份门槛保留。用同一组已经批准的合成任务比较：A 当前模型+确定性规则；B 现有模型+一个小模型的固定路由；C B+一项强模型按可验证升级策略；D 相同预算下的不同组织方式；不一开始同时引入 LiteLLM、RouteLLM/vLLM Semantic Router 或多个新 Agent 框架。仅在证明 B/C 明显改善后研究独立 Router 服务，优先确认部署与卸载、数据权威、成本权限和 Windows 实测。先保守实现，可替换但不过度抽象。

## 9. 来源目录（公开证据查阅至 2026-12-18）
- Google scaling study https://research.google/blog/towards-a-science-of-scaling-agent-systems-when-and-why-agent-systems-work/
- Consensus Without Verification https://arxiv.org/abs/2612.20577 ; Glance https://arxiv.org/abs/2612.21516 ; TwinRouterBench https://arxiv.org/abs/2605.18859
- LOCA-bench https://proceedings.mlr.press/v306/zeng26g.html ; Context Folding https://proceedings.mlr.press/v306/sun26x.html
- vLLM Semantic Router https://github.com/vllm-project/semantic-router ; https://github.com/vllm-project/semantic-router/blob/main/config/recipes/agent/README.md
- RouteLLM https://github.com/lm-sys/RouteLLM ; https://github.com/lm-sys/RouteLLM/blob/main/examples/routing_to_local_models.md
- LiteLLM https://docs.litellm.ai/docs/router/learn/reliability ; https://docs.litellm.ai/docs/router/learn/selection ; https://docs.litellm.ai/docs/proxy/users/
- Ollama structured outputs https://docs.ollama.com/capabilities/structured-outputs ; tool calling https://docs.ollama.com/capabilities/tool-calling ; context https://docs.ollama.com/context-length
- llama.cpp https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md ; https://github.com/ggml-org/llama.cpp/blob/master/tools/llama-bench/README.md
- Qwen3.5 https://ollama.com/library/qwen3.5/tags ; Qwen3.8 https://ollama.com/library/qwen3.8/tags ; https://huggingface.co/Qwen/Qwen3.8-27B (64层、混合结构、KV head/dim 来自卡片，示意内存由本文计算)
- Gemma4 https://ollama.com/library/gemma4/tags ; https://huggingface.co/google/gemma-4-E2B ; gpt-oss https://ollama.com/library/gpt-oss:20b
- Qwen embedding/reranker https://huggingface.co/Qwen/Qwen3-Reranker-0.6B ; BGE-M3 https://github.com/FlagOpen/FlagEmbedding/blob/master/docs/source/bge/bge_m3.rst
- BFCL https://proceedings.mlr.press/v267/patil25a.html ; https://gorilla.cs.berkeley.edu/leaderboard.html
- MLflow https://mlflow.org/docs/latest/model-registry/ ; https://mlflow.org/docs/latest/genai/datasets/ ; https://mlflow.org/docs/latest/genai/eval-monitor/running-evaluation/agents/

研究结论：架构/路由契约/候选矩阵/理论 KV 估算与后续验收方案已整理，尚未进行实际开发、代码修改、制品验证、依赖完整审计、模型实测、目标硬件测量或真实私有数据实验；对模型能力、性能、上下文、许可的公开声明并非本项目保证。建议等用户授权后取得真实数据再选择具体方案。
