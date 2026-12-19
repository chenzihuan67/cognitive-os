# Review 130 — 轮子采购清单的收敛：可替换候选、同一考场、集成与退出门

> 2026-12-19 JST · Research only · 固定产品 `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0` / PR #5；承接 Review 107 的生态清单及 Review 110/111/119–129 的各能力、恢复、安全和持续运行标准。本轮核对公开版本/文档，**没有下载安装、创建测试账号、执行模型、联网接入外部服务或改变产品代码**。

## 1. 纠正长期研发中的“造轮子”误区

早期研究已经列出 AIOS、LifeOS、OpenDAN、Hermes、OpenClaw、Letta、Open WebUI、n8n、OpenHands、DBOS、LangGraph、PydanticAI、Temporal、Ollama、Qdrant、Graphiti、Mem0 等大量可复用轮子（见 [Review 107](review-107.md)）。本轮不重复罗列全市场，而是将候选筛成三类：应长期保留的自有语义和治理；适合复用的专业实现；尚无必要、应延迟决策的基础设施。真正要开发的是可验证的协作及可替换边界，而不是自研底模、向量 DB、容器、编排器、图像生成器或数据库。也不应为避免造轮子反而把全部权威数据与权限移植到某个庞大 agent 产品。

**保留自有权威**：owner/instance/domain、当前 policy/data use、任务/意图及 effect receipts、工件/知识 revision、stable semantic capability、验证决定、独立归档及撤销。这些可以复用成熟库和存储，不意味着必须自写所有底层模块。**可替换的实现**：模型、agent harness、调度器、检索、前端、终端语音、工具传输、模型资产解析、存储引擎、日志观察。采用轮子必须证明能接入、能约束、能退出，而非只证明能调用。

## 2. 12 月 19 日版本复核：不要追逐每次发布

| 候选 | 本轮核对的公开现状 | 当前决定 |
|---|---|---|
| [Hermes Agent release](https://github.com/NousResearch/hermes-agent/releases) | v1.0.7 标记 Latest，发布页面显示 12 月 18 日、说明内 Release Date 12 月 17 日；关联短 commit 364f658（notes 的完整前缀 364f6582025d）。自 v1.0.6 合入大量 PR，完整整理说明延至 v1.1.0；有 Windows 等下载，说明提及 credentialed provider request | 更新前一轮 v1.0.6 公开版本信息，不安装不下载，不推断 Windows ACL 或依赖安全已解决。现有 prior lab 计划仍为**独立可选候选**，实际授权时重核精确 tag/制品/许可证和隔离条件。 |
| [OpenClaw releases](https://github.com/openclaw/openclaw/releases/) | 列出 2026.12.18-beta.1 为 pre-release，列表另有 2026.12.15 及前期 tag；可见版本前进，不把 beta 当正式稳定。 | 同一 typed broker 的对照候选，而非安装另一个宿主写执行者并行。精确稳定版本、签名/包、目标平台另行核验。 |
| [MCP 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) | 目前可核对的版本化规范，与产品历史验收 MCP SDK 1.29.0 属不同版本层 | protocol pinned，不为了最新版主动打破已验证桥。 |
| 其他 Review 107 轮子 | 前轮已有候选来源和差距。本轮未对每个版本/许可证及漏洞重新尽调 | 非必要不更新，不声称全面最新、安全或兼容。本轮不选择依赖。 |

官方发行页面不等于制品经过本项目验证，有签名也不证明其符合用户许可、数据和效果要求。将来即便选用 Hermes 或比它更先进的 agent，仍只是可受限调用现有 Cognitive OS 工具的客体。不要迁移主导权或给其真实资料库和 host shell；Windows installer 存在不等于平台功能/权限通过。版本 pin 不是永远不升级，而是更新前有证据和退路。

## 3. 分层采用矩阵及具体触发条件

| 需要 | 现有轮子、首选实验 | 真正达到什么才考虑扩大 |
|---|---|---|
| 本地模型、图像、报告 | 现有 Ollama、Studio、ComfyUI adapters、CPU report、资产库 | 有清楚任务需要原 engine 无法满足，再试 llama.cpp、新 provider/媒体引擎；不自动外发。模型/引擎换代保留 semantic acceptance。 |
| 本地队列、恢复、意图账本 | SQLite / JobQueue / Studio / Butler，先复用已有 crash/reconcile | [DBOS Python](https://docs.dbos.dev/python/integrating-dbos)（默认 SQLite）可作需要更多可靠 workflow 时的同任务候选；[LangGraph](https://docs.langchain.com/oss/python/langgraph/durable-execution) 有 checkpoint 等机制，仍需自己的副作用语义；只有经过多 worker 服务需求证明才对比 Temporal 等。三个框架不要同时引入。 |
| Agent planner | 已有 schema/MCP bridge、确定性路径与本地模型 provider | 真实合成任务需要多步规划时比较 Hermes/OpenClaw 或小 harness；选择只需受限 broker、不能读 owner DB/凭证、实机隔离证明之后才 install。 |
| 搜索/记忆 | 现有 Vault、knowledge revisions、普通索引；先能用确定性 metadata/全文做任务 | 任务证明确有语义检索收益，再对比 FTS/向量/时序图。必须满足 Review 126 来源/删除/用途闭包，重建索引不改变权威。 |
| 备份传输/保留 | 已有冷归档+独立摘要与 restore | [restic 文档](https://restic.readthedocs.io/en/latest/060_forget.html) 区分快照 forget 和未引用数据 prune；未来确有备份传输/保留需求才评估；不是应用级一致性或数据清除凭证。 |
| 观测 | 现有 health/journal/receipt、metrics unknown | [OpenTelemetry GenAI](https://opentelemetry.io/blog/2026/genai-observability/) 定义统一模型调用和 token/时延等观测；可选内容采集要关闭，不默认 exporter/collector 外传，审计权威不转移。达到多 runtime trace 需求才引入 |
| 评测 | 原 unittest + browser/fixture、确定性验证器 | [Inspect AI sandbox](https://inspect.aisi.org.uk/sandboxing.html) 可在评估任务隔离工具；评估框架主进程及 tool 仍须实际配置安全边界、证据 scope。真正需要跨模型 benchmark 时才考虑；不能因评估安装新服务或用私密数据。 |
| 桌面/语音/跨端 | 现有 Studio 本地浏览器 UI，固定权限/语义投影 | 有具体互动需求、可验证功能/数据域才接既有开源 UI 或语音组件；不可换掉实例/owner/知识。 |
| 外部应用、设备、代理协作 | typed capability+fake adapter，现有 explicit external program 不暴露给通用代理 | MCP/A2A、专业工具、设备 adapter 按 Review 128/129 分别审查。只有真实授权且隔离/效果验收具备才进入真实接入。 |

成熟工具可以替换自己维护的代码，但不能删除既有验收项。例如 durable runtime 能保存流程进度不等于处理未知外部效果，追求恢复速度不能把本来保守的 unknown 改成 failed 后自动重试。向量引擎快不代表当前事实更准确，工具目录大不代表多了已合格能力。优先选择可被现有接口调用而不接管权威状态的最小方式。

## 4. 同一考场：为每项候选建立替换成本和实际收益证据

建议每项技术评估使用 CandidateRecord（非最终格式）：具体问题/现有痛点指标、当前 baseline 及 corpus、候选来源/精确版本/许可证/制品摘要/依赖、实际接入边界、所需主机/网络/权限、迁移路径、退出步骤、成本测量、已知未验证、试验预算和结束条件。开放源代码不等于可无条件商业使用或免运维；需要核对具体授权和依赖。任何真实安装、网络/账号、费用或 license 法律决策单独授权，本轮没有决策商业分发。

三组基线：A 现有实现、B 朴素替代（确定性流程/普通工具/无模型或无技能）、C 受控候选。在相同语义 spec、合成源资料、预算、验证器、真实允许的资源条件下比较；候选不能通过偷偷扩大权限、用远端模型、删除测试项、改变问题来获得更高成功率。比较时固定模型/适配器版本，单改变量；若实际模型不一致明确配对条件。先做最小值任务：已有报表缺失值样本，提交/验证/接受/撤回/恢复，原测试仍通过；故障及部分执行包含 Review 121/122。随后扩展到经批准而能实用的低风险文件/资料工作流。每次只引入一个实际解决目标的依赖，保留旧 fallback。

### 4.1 不先写死数字化评分权重

硬门：没有未批准动作/跨域访问/secret 泄露/错误 commit/未知效果重试/权限复活；恢复、来源、版本、可撤回、已保留原测试。若硬门失败则候选不激活，即使速度更快。软指标在满足硬门及最低真实质量后比较：完成率及保留旧成功数、用户注意力、首次可用结果、最终验收耗时、startup+idle+work+retry 成本、磁盘/依赖增长、实际维护/升级步骤、脱离候选重新还原语义状态的时间、Windows/Linux 支持范围。未知显示未知、不用估计替代实测。统计分层表，不把平均分伪装成全局结论。目标硬件、预算和实际可接受阈值尚需实机阶段确定，不承诺费用节省。

### 4.2 退出门比安装向导更重要

- 候选读/写的数据与原权威分开，记录必要映射及源码/许可证/版本；依赖自有数据库可丢弃重建，但已验收工件、目标、receipt、知识/修订、权限/限制必须独立可读。
- 拔掉候选或旧版不可获得，至少仍能展示资料、状态、未决事项、已经验收结果，并用另一允许实现处理可替换能力（无实现就明确功能暂不可用）。不承诺任何候选能实现所有动作。
- 更新前冻结 baseline 和独立副本，评估同任务 fresh/partial/restore/long-term aging；升级代码和新的权限是不同审批；禁止云默认回退/静默重新认证。
- 退出不覆盖 live data、不破坏真实工作成果、不删除用户原有程序。验证产物/记录仍可读，作业未知仍 unknown；第三方在途效果分别对账。

## 5. 候选准入证明（未执行）

| ID | 合成反例 | 判据 |
|---|---|---|
| W130-01 | 新 runtime 声称 durable，但丢失实际效果回执 | 保留 unknown、不重放；对照现有实现 |
| W130-02 | 新 agent 接入同一 broker 需要额外 host 权限 | 未批准或不能约束则停止候选，而非扩大 scope |
| W130-03 | 新记忆工具摘要更强、无法追踪来源或撤回 | 不作为权威；隐私/派生硬门 |
| W130-04 | 新评测框架保留少量正例、漏旧 negative tests | 不允许减少历史回归/真实证据 |
| W130-05 | 新编排器不可用/依赖升级 | 独立读回状态与工件，恢复流程明确 |
| W130-06 | 新 provider 默认云端或联网拉依赖 | 无现有许可不启用；本地路径仍可用 |
| W130-07 | 新备份工具恢复旧记录和权限 | 先检验 current restrictions，不激活旧 scope |
| W130-08 | 候选 release 变动而 API 名称未变 | fingerprint/contract/behavior/fixture 重验 |
| W130-09 | 新 UI 只显示“成功”，隐藏 partial/unknown | 投影忠实、独立回执可查 |
| W130-10 | 卸掉所有新轮子，但原报告工作仍需运行 | 原路径可独立使用；不依赖某 agent 启动 |
| W130-11 | 候选平均分更好，但曾验收的任务退化 | 保留旧 baseline、精确报告回归及决定理由 |
| W130-12 | 真实平台支持声明 vs 实机权限/GPU/driver | 分开记录静态、合成与实机；不能提前宣称通过 |

## 6. 收敛决定（设计建议，不是采用批准）

当前最值得保留的是已有 Python、SQLite、Studio、Vault、本地 provider 和 owner/bridge 的合成闭环。最值得将来尝试的新轮子是**精准解决已验证不足**的独立实现：durable 工作流若证实需求、受限现成 agent、可重建检索及独立评测；先用小规模隔离对照再取舍。Hermes、OpenClaw 均快速更新恰好说明不宜现在押注具体产品版本。未来更强的新范式出现时只需替换合适层，而不是把私人系统迁往每个热点工具。项目研究无需等一款完美软件才能继续，但开发只有在 owner 允许的真实用途、资源和风险范围下启动。

本轮给出轮子采用和退出判据，下一篇 [Review 131](review-131.md) 汇总长期愿景、不可妥协架构不变量与启动边界。保持未开发状态。
