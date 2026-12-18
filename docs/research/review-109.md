# Cognitive OS｜主动服务、专业执行器与工作台工程专项研究

> Research Review 109 · 2026-12-18 · 公开归档版（保留技术论证与原研究范围；移除非技术性个人及组织上下文）。仅文档记录，非开发或实测。参见[研究索引](README.md)。

日期：2026-12-18 JST；独立研究补充 3（提案，不改产品或 Review 编号）
前序：Review 106（接手续航与基线核验）、长期架构与技术生态研究_20261218.md、认知连续性与记忆技术专项研究_20261218.md。延续前序源码基线 work/cognitive-butler @ 21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0 和独立研究分支 @ 048ebd6d348b52de25ff36fd4ab136fff64f832e；本轮并未重新验证 Git 远端是否变化。仅在所有者明确授权开发后实施。纯公开资料/工程方案研究；无编码、安装、运行、模型下载、源码提交、迁移、真实数据访问或硬件测试。

## 1. 总体判断
Cognitive OS 最值得做的是从“被动聊天的本地 AI”转向“所有者可掌控的主动协作工作台”，而不是造一个万能视觉 Agent、自动化平台、通用文档生成器或全套即时通讯系统。在此前可靠地基/认知权威层上，增加薄的事件入口、主动性决策、受限专业执行和统一用户交互契约。当前研究发现微软 UFO²/UFO³、A2UI 1.0、AG-UI、Home Assistant Assist、Sherpa-ONNX、Docling 等现成方案覆盖多个重要能力。优先通过接口利用，不将其数据服务、记忆和权限权威整体移入现有库。每次实际开发使用同一基线、同一合成数据、独立对照和可退出路径。

## 2. 新的研究对象：已核对公开说明
| 能力 | 候选 | 公开证据及限制 | 后续取舍 |
|---|---|---|---|
| Windows 专业执行器 | Microsoft UFO² / UFO³ Galaxy | Windows UIA、Win32、WinCOM 与 GUI+API 混合，UFO² quick start Python >=3.10 / Windows >=10；UFO³ 加 Linux/跨设备任务编排；仓库 MIT。官方 UFO² README 对 Picture-in-Picture 隔离桌面仍标 coming soon，不能当作完成的隔离保障。模型配置、本地模型效果、数据外发、截图与宿主权限未实测。 | 优先作为隔离的 Windows 执行器比较对象；借鉴 API-first/应用级 Agent/实际状态确认，不替代 Cognitive OS 权威层。默认不装、不接真实 Windows 主桌面，不授予通用 shell。 |
| 触发与低算力运行 | Windows Task Scheduler 2.0; watchdog; Node-RED | 系统时间/事件/闲置触发；补跑与唤醒是显式设置；watchdog 路径观察；Node-RED 可在 Windows 运行、默认上下文仅在内存，持久化可配置。 | 首先复用 OS 调度/目录事件 + 自有 SQLite 任务账本和去重，不提前部署 Node-RED。外部设备与自动化增多再评估流程集成。不定时抓屏或全盘监听。 |
| 持久化调度 | DBOS; Temporal; Hermes Cron; OpenClaw Automation | DBOS 支持数据库中的可暂停/恢复 schedule、持久化步骤与 timer；Hermes 有 script-only/no_agent、每任务模型和时区设置、补跑窗口；OpenClaw 明确独立自动化任务，文档显示旧推断承诺功能在 v2026.8.1 移除，强调显式自动化。 | 现有控制面先统一。只允许一个权威调度器；插件内置 cron 不与主账本平行执行，不让 Agent 自行新增长期授权。DBOS 优先对照，Temporal 多机必要才引入。 |
| 通用流程平台 | Windmill | OSS 核心、自托管服务+worker+PostgreSQL；官方原生 Windows worker 是 Self-Hosted Enterprise 功能，不因“开源”就默认免费 Windows 原生执行。 | 参考流程与 UI；当前单主机不优先引入额外服务器/数据库/企业依赖。 |
| 事件契约 | CloudEvents | 规范定义 source、id、type、specversion 等，可由 source+id 判重传（可信生产者前提）。 | 采用兼容信封思路，不强制加消息中间件；事件身份不是授权，外部 webhook 默认不开放。 |
| 文件理解 | Docling; Microsoft MarkItDown | Docling 仓库 MIT，PDF 布局/表格/OCR 等，预置模型制品可断网运行；MarkItDown 快速转换文本/Office 为 Markdown，convert_local/stream 边界更窄，部分图像描述、语音转录或 Azure 模块需远程服务。 | 先按文件类别路由，简单文档无需大模型；复杂 PDF 用结构化抽取，保留原文件和页号/位置、来源及验证结果。不上云、不让解析器任意读取网络/宿主。 |
| 本地语音 | Sherpa-ONNX; whisper.cpp; Piper | Sherpa-ONNX 公开支持 Windows 的离线 ASR、TTS、VAD、关键词识别等；whisper.cpp 有 CPU-only 和 VAD；Piper 旧仓库归档，现维护在 OHF-Voice/piper1-gpl，模型及语音授权分别核查。 | 若用户需要语音，按键讲话优先，专用小模型 CPU，ASR/TTS 可选而非必装。中日英识别/发音按独立样本实测。无需全天候录音、声纹或自动摄像。 |
| 交互协议 | AG-UI | MIT 仓库，事件驱动、消息/运行状态/工具调用/用户交互、共享状态。不是权限系统或业务持久账本。 | 从现有后端映射少数真实状态、断线重连和审批版本语义；尽量保留现有 UI；先不引入完整 CopilotKit 平台。 |
| 动态 UI | Google A2UI 1.0 | 2026-11-11 发布首个稳定版，以声明式 JSON 让客户端自有组件呈现表单/图表等；开源 renderer、SDK，主项目宣称 Apache-2.0，包级许可仍须检查。 | 动态结果/比较/确认交互可用，不让模型生成任意执行代码或伪造批准按钮。核心审批面板由可信应用固定渲染。 |
| 资源观测 | Ollama /api/ps; NVML; ComfyUI API; Windows QoS | Ollama 返回加载模型、context_length、size_vram 等；ComfyUI 提供 prompt_id、队列、历史、system stats/WebSocket；NVIDIA 明确 WDDM 下每进程 usedGpuMemory 可能不可得；EcoQoS 影响 CPU 调度/能耗而非 GPU 独占。 | 留存资源来源与有效性，不能缺值当 0；总量与实际引擎状态交叉核对，未知时不释放租约。新模块策略不能越过其他程序的真实使用。 |

许可证/版本为访问当日公开说明，不是完整依赖、模型/权重、商业分发或资源使用政策审查。未独立验证最新制品全部功能、安全/性能、传递依赖、目标电脑或硬件兼容性。先选择一个实验对象，不全部安装。

## 3. 主动服务：不需要全天候运行大模型
建议架构：系统唤醒/文件事件/用户命令 → 受控事件入口 → 持久事件去重/权限筛选 → 轻量规则 → 需要理解时启动小模型或大模型 → 计划或候选 → 授权审批（若需）→ 能力执行器/统一任务账本 → 独立验收和交付 → 学习候选 → 空闲释放资源。
- 系统事件和用户授权分离。收到“某文件变了”、邮件、截图、网页或聊天文本都不能产生执行权限。
- 站立订单（standing order）：由所有者创建/批准，含明确项目、触发条件、允许读取/写入、目的、输出位置、风险、起止/撤回时间、最大次数、时间/资源/费用预算、通知策略、错过触发是否补跑、重复抑制、网络边界。每次运行前核验最新权限；模型只能建议创建或更新，不可自行增加长期权限。
- Event envelope = source, event_id, type, observed_at, occurred_at, subject/scope, payload_ref/digest, policy_revision, provenance, expires_at, correlation_id；后续事件/尝试用各自 ID。基于可信 source+id 判重。只保存所需事件元数据和获准输入，不做全量个人历史监控。
- 触发分三级：轻量规则可判（无模型）；小模型需要分类或检索；复杂且明确有价值再唤醒推理模型。Debounce、批处理、冷却、最大尝试及超限暂停。重复 event 不是重复 task；一次事件也可能产生多个不同业务事件。业务效果账本与外部操作回执独立。
- 定时错过处理按业务选择：过期丢弃、合并为一个摘要、有限补跑，绝不默认把电脑离线期间的所有操作重放。重复、乱序、时区、暂停/恢复、撤权之后的不再触发，分别验收。电脑关机无法本地处理，不声称能自动恢复所有任务；允许开机恢复需用户批准，不默认唤醒/休眠配置。
- 主动性不是执行量。分 0静默、1收集/内部拟案、2在合适窗口提示、3明确授权范围内可逆执行、4需新的批准才进行不可逆/外发/付费等。级别 0 可是最优行为。紧急程度不自动授权；预算不是支出许可。
- 独立事件流(真实账本)与界面流(状态投影)分开。任何 LLM 推断、摘要、外部事件都不直接修改权威身份/权限/验收。
- 最重要指标：用户省下的操作与时间减去打扰、纠错、撤销、审查和等待成本。暂不设任意分数；收集任务级合成基线再定阈值。

## 4. 当前主动助理研究对设计的实质影响
以下为作者报告的公开研究结果而非本项目实验。
- π-Bench, May 2026, 100 多轮任务/5 personas；任务成功和主动帮助是不同能力，跨会话历史有价值。
- ProPerAgent / ProPerMem, Oct 15 2026 预印本，在长期记忆中识别内容与时机；原文报告参评基线表现弱（最高15%）；给出必要证据和时机可显著改善，说明主动性同时依赖检索和判断时机。不能将论文模型表现外推到本机；不使用论文示例中的持续视频真人采集做默认方案。
- ProEvent, Jul 20 2026 预印本：并行消息中的事件、变更与取消难以处理，经常过度行动。提示主动助理应有过期、撤销、明确取消语义并接受不执行评估。
- Interruption Is Negative Help, Dec 8 2026 预印本：尝试以用户省下的步骤统一衡量协助与打扰。借鉴净省时/净省事指标，而非照搬其训练方法或宣称论文能直接部署。
- ProAgentBench, Feb 2026 预印本：将主动帮助拆为时机与内容两个维度。研究方案采用合成事件回放而非未经同意的长时间屏幕录制；合成测试只能证明有限范围，日后用户同意真实体验试用才可补充分布真实性。
采用双门控：先由确定性政策确定“能否/应该允许何种动作”，再由主动判断决定“是否值得此刻打扰”。拒绝或静默不要求 AI 做空转推理。

## 5. RTX 3090 与桌面体验的运行分层
目标是常驻轻量机制，而不是常驻所有模型；不宣称当前设备可实现特定 CPU/GPU 占用。
A. 待机：仅事件入口/计时/账本/状态投影，可零模型推理；不主动加载 GPU 任务。
B. 低优先：CPU-only 索引、文档整理、哈希、备份/压缩按优先和空闲；无需语义分析的就无模型。设置合理并发/队列上限/温度噪音与前台体验观察；EcoQoS 仅优化 CPU，不是资源硬隔离。
C. 交互：按需调起小模型、复杂任务选择更强模型，依据 task budget 保留/卸载；Ollama 真实 /api/ps 与模型引擎报告、总显存与 OS 观测联合验证，不依赖单一 NVML 进程字段（WDDM 下不可用）。
D. 重任务：图像、视频、长上下文、训练/优化等保守排队，一开始单个 GPU 排他租约。工作方式优先级由所有者决定，前台需要算力则暂停新任务，已运行任务要靠引擎支持的中断、检查点、运行结果核实。模型超时并不等于退出，不能靠提高阈值掩盖。
E. 无法确认资源：暂停新 GPU 入队，提示 Unknown 和解决路径；绝不终止非自己启动的进程或者直接改电脑电源设置。被拒绝的任务不会悄悄转云端。
监测指标：空闲 CPU/RAM/VRAM/磁盘写入，启动、热启动、后台 CPU 负载、GPU 峰值、视频/图像编码或桌面交互时延比同配置基线、取消释放时间、未明状态。仅用户授权和真实设备测量后设阈值。不将未经授权的外部生产系统纳入项目测试。

## 6. 工作台体验提案：固定骨架 + 动态结果
不以聊天会话为全部 UI。不重写原有 Studio、Vault、资产库和 CLI，而逐步提供统一状态入口与深链。页面模型建议：
- Today / 今日：当前目标、等待本人决定、进行中的任务、最近可用结果、资源模式。无需要注意事项保持安静，避免装饰热闹。
- Inbox / 收件箱：拖入或选定文件范围，识别→可预览来源→候选标签与项目→确认归档；原始文件不被默默修改；重复文件/修改版本可辨别。无默认全盘索引。
- Tasks / 任务：任务生命周期及 attempt、时间/预算、资源、执行者，排队/运行/暂停/取消请求/未明/待验收/验收完成分别显示；审批中清晰显示具体动作、资源、影响和可撤销性。取消与暂停按钮依据真实能力开启。
- Studio / 创作：输入和已验证素材，选择目标，提交可重现工作流，生成独立产物，预览及版本；实际验收后才能标为完成。图片/视频/文档引擎按需接入。
- Knowledge / 知识与经验：事实/来源/不确定、记忆候选、方法版本、撤回和受影响任务。所有者能纠正而不是必须编辑底层 prompt。
- Resource / 资源：加载模型、任务租约、预算/位置、本地/云、缺失指标、GPU 状态、空闲与工作模式。可见的紧急停止/暂停后台队列；不要承诺强制取消已发出的外部副作用。
交互薄契约：event_id, run_id, task_id, attempt_id, seq, event_type, revision, timestamp, actor_scope, safe_summary, artifact_ref; 断线后重新获取权威 snapshot + 持续事件，重复去重、版本冲突显式报告。AG-UI 可以映射 agent stream，但 UI 收到状态事件不是账本权威。A2UI 只允许预审组件和安全动作，由客户端绑定/校验。高风险审批永远用固定可信组件，通过 operation_id 和当前 policy_revision 绑定对象与影响；不让动态 UI 自己宣告授权。非公开资料只在被授权的本地界面显示。

## 7. 可选择的真实产品薄切片（以后授权执行，不是已实现）
场景 S1：用户批准某个专用收件目录后放入一份合成 PDF。事件→去重→Docling/轻解析→原文证据与候选归档→审批→知识库；用户要求摘要，引用对应版本/页码，未确认的事实注明；取消归档/撤回后的检索不能误用，图谱索引可重建。
场景 S2：某个显式委托的研究主题按时间触发。仅使用批准来源和预算，先无模型检查变化，无变化静默；有变化时收集差异→模型生成带来源报告候选→用户验收。设备离线，按规则补跑一次摘要或过期；取消主题后禁止补跑。云模型/网络访问需独立许可。
场景 S3：用户提交图片/视频创作任务。Studio 使用既有 ComfyUI 受限模板，记录 engine prompt_id，GPU 租约与模型卸载；预览来源/工作流/版本；重启后核对实际结果，禁止重复不可逆操作。与既有任务控制面状态统一。
场景 S4：用户请处理某个合成桌面项目。优先文件或应用 API，确需 GUI 时使用隔离 Windows executor。固定已允许应用与数据范围，状态检查、必要审批、完成证据、任务后清场。不允许真实帐号、支付、邮件发送或系统设置测试。
场景 S5：用户使用按键语音输入简短任务。离线 ASR 转文字，展示可纠正文本，敏感动作需明确批准；语音输出可关闭，无长期原始录音默认。先比较识别语言质量、延迟与 CPU 成本再决定启用。
优先 S1/S3 合并现有 Vault/Studio 能力，其后 S2；S4/S5 根据需求，不为“看起来像 Jarvis”提前加入。

## 8. 拟议独立验收矩阵
- 事件和主动性组：同一合成时间序列（正常、重复、乱序、过期、取消、离线、重新启动、权限变化、无需干预、冲突），规则-only vs 按需小模型 vs 规则+大模型升级，不使用用户私有数据。评估正确时机和静默、通知精确率/漏报、重复提醒数、用户认领与否、净省时、token/时延；明确合成范围。
- 任务账本与故障组：外部调用之前/之后崩溃、回执丢失、取消未确认、资源观测缺失、模型 OOM、摘要解析失败。保持任务及产物可追踪，避免重复不可逆副作用；未明不能伪成功。
- 文件输入组：普通 TXT/MD/DOCX、带复杂表格或扫描 PDF、重复/改名/大文件、含不可信内容/访问越界、授权撤回。真实源可读取、内容提取正确率、版面/表格保真、内存、网络零意外；模型抽取结论不能升级授权。MarkItDown vs Docling 可按文件类型分别选而非总冠军。
- UI 组：断开重连、重复/乱序事件、旧审批、两个窗口同时提交、旧回执、任务从未明到确认、资源指标为空、误触撤销。状态投影一致、不会因 UI 卡死丢任务、用户能在单入口找到产物/停任务/查看权限。动态组件不绕过真实批准。
- Windows 执行器对照：固定同一合成项目/模型/工具预算，API-only vs UIA+API 混合 vs UFO² 候选；动作执行状态校验、文件结果、旧数据未变、无越界读取/写、任务后清理、时延、用户干预、隔离验证。GUI 完成不能只以 Agent 文本自报判断。UFO³ 多设备留到单机通过后。
- 资源与恢复：无模型事件等待、短任务、重任务、人工前台工作、重启、停止、旧归档恢复后撤回不能复活；实际硬件评估前不承诺资源上限和用户体验。四个主要现有回归领域持续保留，不修改历史测试数字。
安全执行必须有硬门槛：特定测试范围内无未经授权动作/跨域数据/重复不可逆效果、旧权限不能因恢复而复活；正常功能须无回归；不是通用安全保证。

## 9. 开发期取舍建议
研究已经形成较多候选，但不改变此前路线的依赖顺序。R1 首先可靠账本、权限、归档、全局租约，R2 单机薄切片并实现统一状态层；R3 再比较 Agent/持久化 workflow；R4 逐步引入可信长程记忆；R5 事件/主动性/多设备逐级扩大（可先用确定性、显式委托的低风险事件验证 R2）；R6 认知深层研究。每阶段能单独停、恢复、撤销。最小替换边界与旧数据一致性最优先；不让多个新轮子形成彼此重叠的权限、计划或数据库。不要求当前选择某个框架，更不假定任何额外资源已经获准使用。

## 10. 来源（公开资料查阅至 2026-12-18）
- UFO https://github.com/microsoft/UFO ; https://github.com/microsoft/UFO/blob/main/ufo/README.md ; https://github.com/microsoft/UFO/blob/main/documents/docs/getting_started/quick_start_ufo2.md ; https://github.com/microsoft/UFO/blob/main/LICENSE
- Windows UIA https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-uiautomationoverview
- Windows Task Scheduler https://learn.microsoft.com/en-us/windows/win32/taskschd/about-the-task-scheduler ; https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-startwhenavailable ; https://learn.microsoft.com/en-us/windows/win32/api/taskschd/nf-taskschd-itasksettings-put_waketorun
- watchdog https://watchdog.readthedocs.io/en/latest/quickstart.html ; Node-RED https://nodered.org/docs/user-guide/concepts ; https://nodered.org/docs/platforms/windows
- DBOS https://docs.dbos.dev/python/tutorials/scheduled-workflows ; https://docs.dbos.dev/explanations/migrating-from-temporal
- Hermes https://github.com/NousResearch/hermes-agent/blob/main/cron/AGENTS.md ; OpenClaw https://docs.openclaw.ai/cron-vs-heartbeat
- Windmill https://www.windmill.dev/docs/advanced/self_host ; https://www.windmill.dev/docs/misc/windows_workers
- CloudEvents https://github.com/cloudevents/spec/blob/main/cloudevents/spec.md
- Docling https://github.com/docling-project/docling ; https://docling-project.github.io/docling/faq/
- MarkItDown https://github.com/microsoft/markitdown
- Home Assistant voice pipeline https://contributors.home-assistant.io/core/internals/assist-pipelines/
- Sherpa-ONNX https://github.com/k2-fsa/sherpa-onnx ; whisper.cpp https://github.com/ggml-org/whisper.cpp ; Piper https://github.com/OHF-Voice/piper1-gpl ; https://github.com/rhasspy/piper
- AG-UI https://github.com/ag-ui-protocol/ag-ui ; https://docs.copilotkit.ai/concepts/architecture
- A2UI https://github.com/a2ui-project/a2ui ; https://developers.googleblog.com/en/a2ui-10-build-delightful-fast-reliable-agentic-experiences/
- Ollama https://docs.ollama.com/api/ps ; https://docs.ollama.com/faq ; ComfyUI https://docs.comfy.org/development/comfyui-server/comms_routes
- NVIDIA NVML https://docs.nvidia.com/deploy/nvml-api/latest/api/structnvmlProcessInfo__t.html ; Microsoft QoS https://learn.microsoft.com/en-us/windows/win32/procthread/quality-of-service
- π-Bench https://arxiv.org/abs/2605.14678 ; ProPerAgent https://arxiv.org/abs/2610.22671 ; ProEvent https://arxiv.org/abs/2607.17701 ; Interruption Is Negative Help https://arxiv.org/abs/2612.12824 ; ProAgentBench https://arxiv.org/abs/2602.04482

状态：第三轮公开资料与设计研究完成；源码、运行平台、组件集成、实机、用户数据、许可证细节均未实测/审计；选型和指标是可讨论提案；整个开发阶段保持 HOLD。
