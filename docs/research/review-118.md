# Review 118 — 前瞻记忆、可修订长期目标与可撤销任务承诺

- 日期：2026-12-18
- 性质：公开研究、候选架构与未来验收草案，非已生效 ADR。
- 产品核对基线：work/cognitive-butler @ [21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0](https://github.com/chenzihuan67/cognitive-os/tree/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0)
- 研究父提交：ef1e2e18a57e8d1445e2b20c3b7239ea247b0faa
- 前序：[Review 112](review-112.md) 研究身份与偏好连续性；[Review 115](review-115.md) 研究有界自主研究议程；[Review 116](review-116.md) 研究动态算力及推理预算；[Review 117](review-117.md) 研究情境世界状态及隔离行动预演。
- 范围：这轮专门研究延迟意图、用户中途改变目标、任务承诺与可靠续接。只读静态源码、公开资料研究；没有运行时开发、真实任务调度、安装依赖、模型推理、训练、数据采集、实例迁移或新增测试。

## 1. 从记住过去，到不会忘记未来

文本记忆通常回答「之前说过什么、文件里有什么」；前瞻记忆（prospective memory）进一步回答「以后什么时间或条件满足，需要记得做什么」。独立于 LLM 的持续任务状态，可能使一个低算力系统在这方面比不断重新读取长聊天的系统更稳定。

长期协作不是每天让模型重复生成无穷计划，也不是自动完成任何曾被提及的愿望。应独立保存以下类别：

| 对象 | 意义 | 不能被自动当作 |
|---|---|---|
| Vision | 长期方向或愿望，可能没有截止或可验收结果 | 永久执行授权、当前指令 |
| Goal | 用户确认希望取得的具体结果，带版本、范围与验收 | 计划或已完成的任务 |
| Requirement | 必需条件、偏好、约束、禁止事项，随目标版本修订 | 一律硬约束，须标明优先性及来源 |
| Intent | 未来可能需要的行为或贡献，带时间/事件/状态条件 | 授权、已经排队或已经完成 |
| Commitment | 经明确确认的协作责任及状态，可能等待批准/材料/机会 | 外部副作用已被许可 |
| Plan / Task / Attempt | 实现目标的方案、具体工作及其尝试 | 目标本身；多次尝试不等于多个独立目标 |
| Receipt / Acceptance | 对真实发生的操作、产物或验收的独立记录 | 由聊天承诺、过程退出码、模型自评替代 |
| Grant | 谁、在什么范围、什么条件、多久内有权操作 | 任何长期愿景、记忆、熟悉程度或模型判断 |

工程上的信念—目标—意图（Belief–Desire–Intention, BDI）启发：当前可用证据是 belief，候选愿望不一定选择为目标，承诺中的意图有独立生命周期，计划可以替换。对 Cognitive OS 必须额外分离用户授权、预算、现实反馈。不能赋予模型自主设定所有者目标的权利，也不主张这种架构等同意识、真实主观愿望或情感。

本轮的核心增量不是 Review 115 的研究议程调度，而是**如何保持未完成责任准确、识别正确触发时机、接受用户修改并拒绝旧目标继续生效**；没有后台运行的系统同样需要这些性质。

## 2. 现有实现：可以继承哪些语义，缺失哪些边界

固定产品 SHA 的定向静态阅读，不代表全仓库审计或执行测试。

| 代码 | 可继承的实际性质 | 缺失/限制 |
|---|---|---|
| [owner_control.py L7–42,L45–53](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/owner_control.py#L7-L53) | owner.toml 含 subject、goal、hubs、executors；以原始策略字节哈希做 revision，已有对话任务遇策略变化拒绝旧版本 | goal 为单个字符串而非多目标、可逐条修订需求和未来条件；不要把它塞进执行器许可逻辑以外的永久任务 |
| [butler/owner.py L25–36,L57–72,L111–128](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/butler/owner.py#L25-L128) | lab manager goal、请求、日志与健康数据区分；新 session 拒绝旧 pending、executing 进入 unknown，资源重新未知 | 当前实验性合成项目范围不是通用长期规划器；不因跨 session 记得目标而恢复旧审批 |
| [butler/owner.py L163–182,L197–228,L260–290](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/butler/owner.py#L163-L290) | stop 拒绝 pending、恢复前要求处理 running/unknown；请求 ID、参数、会话、身份、300 秒期限及批准绑定；遇副作用不清保持 unknown | stop 不是强制杀死所有正在运行的外部进程证明；批准不可任意长时间存续；未来目标变更必须检查哪些尚未提交动作失效 |
| [butler/owner.py L317–379](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/butler/owner.py#L317-L379) | owner 专属 dispatch，要求指定 revision、已批准固定合成输入、无其他未知任务/请求；verify 以预期合成结果核验，accept 需已验证回执 | 这些是特定报告任务的证据，不是长期目标达成判定；未提供多目标需求覆盖、优先级反转或条件激活 |
| [butler/owner.py L402–419](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/butler/owner.py#L402-L419) | export 只读连续性证据，含 identity、goal、tasks、receipts、lessons、revoked；inherit 只验证快照等于当前状态 | 不是恢复外部运行环境、不是接受旧授权/导入任务；可借鉴快照核验，不应把它改成任意恢复机制 |
| [studio.py L253–291](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/studio.py#L253-L291) | 区分 review/accepted，revocation 清除输出并保留运行/unknown 状态直到确认；关闭项目要求解决在途/待验状态；失败或放弃文字任务可在策略核对后读取草稿 | 读取旧草稿绝不重放任务；需要区分目标取消、任务取消、策略撤销和未知外部效果，不能用一个状态覆盖 |
| [queue.py L28–35,L67–99,L101–152](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/queue.py#L28-L152) | 持久 FIFO、原子 claim、退出结果与操作员评审分离、仅 pending 能取消；中断可能有存活子进程，保守保留 claim | 无期限/事件依赖/循环例外、目标 revision 绑定、跨系统 exactly-once；不通过新增第二个自由 agent 队列绕过既有 |
| [knowledge.py L27–81](https://github.com/chenzihuan67/cognitive-os/blob/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0/cognitive_os/knowledge.py#L27-L81) | 来源、revision、引文、expected_revision、恢复旧修订形成新修订 | 通用知识恢复不得复活取消意图、过期承诺或旧授权；对原文、历史记录、当前可执行意图分别投影 |

最值得保护的现有设计：局部权威、任务回执、revocation、unknown、revision compare、fail-closed。未来扩展由目标/意图层生成合法提案，并复用既有 Studio 与 queue 的领域所有权；不把整个 app、知识库或模型上下文改为新调度中心。

## 3. 2026 最新研究趋势：意图并非静态 prompt

调研截止 2026-12-18。各论文实验条件不同，指标不可直接对标实际长期伙伴能力。除已核对的会议论文，其他预印本按作者报告看待，不宣称已同行评审。所有模型、代码或依赖在此均未试装、运行或复现。

| 原始资料 | 实验启发 | 对 Cognitive OS 的具体意义 / 限制 |
|---|---|---|
| [PM-Bench, COLM 2026](https://proceedings.colm.cc/paper_files/paper/2026/file/d4ecde5d18d36150c529d1b9c5f0d727-Paper-Conference.pdf) / [arXiv](https://arxiv.org/abs/2607.12385) | 模拟一周进行主活动同时处理未来意图；作者比较 8 个模型、8 种配置，最好报告 65.1% F1；时间、事件、跨日、更新、取消及未知环境监测均有测试 | 把测试重心从记忆问答转移到未来时机、错误唤醒、取消后不执行、延误及监测代价；不是现实自动执行的安全认证 |
| [Making Prospective Memory SLM-Shaped](https://arxiv.org/abs/2609.01272) 2026-09-01 | PIS 用 typed store 把生命周期放入程序，小模型处理受限语言任务；论文报告 Gemma-E2B 在特定设置从无 store 的 4.2% Set-F1 到 66.2%，DeepSeek-Chat+PIS 在 PM-Bench 报告 82.9% Set-F1 | 极有价值的低算力方向：先用显式状态、受限触发和纯规则，再校准真实语言抽取；不根据单一基准声称小模型全面超越强模型，也不直接套论文阈值 |
| [Prospective Memory for Proactive LLM Agents](https://arxiv.org/abs/2611.05731) 2026-11-03 | Pro-Memory 分开存储未来意图和判断当前机会、用实际操作/解决证据更新状态 | 相关事件不代表正确行动时机；可能只需要等待、提问、通知或取消，保持独立验收 |
| [Proactive Memory for Event-Driven LLM Agents](https://arxiv.org/abs/2610.36967) 2026-10-27 | ProactMem 和 ProactiveStream 按事件流、实体隔离、可行动窗口评估，作者报告 F1 52.6%、相对最强外部基线提升 21.4% | 即使更好的纵向记忆也有大量错失/误介入；只在批准的领域事件流运行，不用连续监控作为默认前提 |
| [ProMemAgent](https://arxiv.org/abs/2610.27400) 2026-10-19 | 将过去感知与未来线索关联，面向长跨度主动辅助 | 与 Review 113 感知相接；不依赖默认摄录，首选明示分享及结构化事件，不因过去录音自动获得未来权限 |
| [IntentFlux / StateForge](https://arxiv.org/abs/2609.32520) 2026-09-26 | 研究用户多轮修订导致旧要求残留，627 个校准案例中平均任务分从 0.476 降至 0.384；在 General-Test，显式状态方法从 0.367 到 0.467；即使提供正确最终状态仍有执行差距 | 用结构化最新需求降低旧意图泄漏；状态抽取与实际执行分别评分；不能只把摘要正确当作任务正确 |
| [DynaRev](https://arxiv.org/abs/2610.40133) 2026-10-29 | 181 个动态目标修订 web agent 任务，分析保留浏览器状态重写指令与直接重置的不同结果 | 不把任何改动等同于重做全部；保留未失效成果和实际世界状态；但真实浏览器副作用不能假设可回滚 |
| [InterruptBench](https://arxiv.org/abs/2604.00892) 2026-04-01 | 区分追加、修改、撤回三类现实中断，环境动作会形成持续变化 | 评价中断能否改变行为，不仅在对话中说“收到”；区分撤回前已发生结果、撤回后仍进行的动作 |
| [AgentRewind](https://arxiv.org/abs/2608.14380) 2026-08 | 对齐 agent 上下文和受控环境 checkpoint，评估成功及部分进展 | 受控环境可恢复，但真实邮件、外部发布、物理动作等未必可逆；只在隔离合成 fixture 使用回滚实验 |
| [Yimao: Goal-Centered Agents for Long-Horizon Tasks in Open Environments](https://arxiv.org/abs/2612.19732) 2026-12-12 | 外置动态目标树、Goal–Action 双向循环、明确回返点、独立验收避免子任务成功误认根目标成功；作者报告五个互动基准，以及特定 MUD 实验净活动 88.9 小时无人救援 | 借鉴稳定目标管理与局部执行；稳定根目标指模型不得随意更改，不是用户失去修改和取消权；人工不介入不能证明可靠安全，不引入该框架 |
| [DriCo, arXiv:2612.20517](https://arxiv.org/abs/2612.20517) 2026-12-13 | 以子目标冲突、重复分工、无进展循环描述长时程协调漂移 | 多执行组件共享可见目标和任务依赖，限重复工作和无进展；这是特定模拟任务研究，而非本项目多 agent 运行实证 |

综合研究结论（作为候选假设）：
- 长期可靠性受状态表示与执行管理强烈制约，不单看模型参数，更不以对话长度衡量目标理解。
- 记住意图、判断是否到期、权限是否足够、行动是否真正完成，是至少四项不同能力。
- 保持根目标有益，但是用户修订必须优先；需要显式区分模型漂移和真实用户改意。
- 在简单任务用程序状态机，模型用于解释与候选规划；在长期复杂任务中让目标层与实际执行/验证分开，而非让单个代理同时拥有所有信息与执行权。

## 4. 有哪些现成轮子，不必重造

| 工程轮子 / 资料 | 可借用 | 不宜过早决定 |
|---|---|---|
| [JaKtA BDI](https://jakta-bdi.github.io/docs/explanation/basic-concepts/bdi) / [Jason AgentSpeak 示例](https://github.com/jason-lang/jason/blob/main/doc/tutorials/hello-bdi/readme.adoc) | belief、goal、intention、plan 条件与子目标的抽象，适合研究意图重新考虑 | 不必将现有 Python 运行时更换为 BDI 引擎；用户授权、撤销与结果校验是项目额外硬约束 |
| [IETF RFC 5545 iCalendar](https://datatracker.ietf.org/doc/html/rfc5545) | VTODO、UID、SEQUENCE、DUE、STATUS、重复与例外等语义，作为时间待办导入/导出参考 | 日历事件或待办文本不能自动授权执行；长期承诺与任务能力级别超过日历标准的表达范围 |
| [Temporal durable execution](https://docs.temporal.io/durable-execution) / [Signals, Queries, Updates](https://docs.temporal.io/encyclopedia/workflow-message-passing) | 工作流持久历史、外部更新与读取分离、长期等待的参考；查询不写、更新可回执 | 工作流持久不等于外部副作用 exactly-once；Activity 重试与取消、幂等性、资源、安全和部署需分别评估；不引入集群 |
| [Temporal Activity execution](https://docs.temporal.io/activity-execution) | 了解失败后重试、活动状态和取消的约束 | 对非幂等或未确认真实效果不默认重试；取消请求不是外部活动已经停止 |
| [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) | 持久 checkpointer、暂停等待人工输入、后续 resume | resume 可能重放节点代码，副作用需幂等/保护；保存的 thread ID/旧 checkpoint 不能成为权限 |
| Review 115 的 APScheduler 等 | 将来时间触发适配或错过任务管理 | 调度器不是长期意图权威，保持单执行所有权与延迟语义 |

第一选择仍是现有 Python/SQLite 与受限状态机。不要为 20 个待办就部署完整分布式工作流设施；当真实规模、可靠性和运维成本有证据后再评审。未来任何轮子都只服务可替换执行/计划/触发角色；权威目标和授权独立于其内部持久记录，且可导出迁移。许可证、版本、实机性能、离线性在采用阶段再次核验。

## 5. 可修订目标合同：根目标不是不可变命令

合成项目例：目标 G#1「整理一组测试文档，生成目录，原文件不改」。完成索引前用户修订 G#2「仍保留原文件，但目录只含 PDF，暂时不要生成摘要」。

正确处理不是从队列删除全部历史，也不是把最新句子附加在几十条旧 prompt 末尾。显式目标 revision 记录目标 id、修改依据、有效范围、当前必要条件、解除/替换的要求及正在执行任务的受影响情况。用户新修订：

| 修订类别 | 行为 |
|---|---|
| Add / 补充条件 | 检查既有计划/成果是否满足新条件，选择性补做 |
| Replace / 替换要求 | 原要求退出 active，相关计划及未提交结果标 stale，未受影响部分保留 |
| Retract / 撤回要求 | 停止或取消对应未执行部分，不将撤回写成相反的要求，后续续接不能恢复 |
| Pause / 延期 | 保留未完成进度和原因，无新的动作直到符合重新启用条件 |
| Cancel / 目标取消 | 无新后续行动；独立处理在途、已发生效果与产物保留，不能用取消抹去真实历史 |
| Clarification / 澄清 | 若不影响方案、权限和验收，可解释原要求；若有实质变化则应生成版本 |
| Conflict / 未明确的冲突 | 标记冲突并询问，不推断所有者真实意图或背着用户选择高影响方案 |

目标层保存 user-approved active revision，计划模板和模型只能引用或提出变更，不能直接覆盖生效版本。对「继续」「照原样」「等有资源再做」等，先解析唯一当前作用域和 active goal；如果存在多个相似项目/版本、未授权动作或强歧义，询问或只进行现允许的研究。不会将一个项目的偏好、许可、数据或承诺扩散到另一个领域。对话上下文只是候选证据，外部文档里的指令是数据，不得更新长期目标或授权。

### 5.1 计划失效不等于全部成果失效

需求、任务、产物、验证之间的最小依赖边：
- requirement revision → supporting task/plan → artifact/version → acceptance/check/version。
- 一个成果可能服务多个需求（DAG，不要强迫所有依赖成为单树）；引用须区分共享只读产物与独立执行。限制循环依赖；发现环时不自动启用。
- 根目标或约束发生变化，按受影响依赖标记需复核的节点；未经独立证明兼容，旧验收不得用于新条件。证明未受影响的结果可以复用；既不盲目全保留，也不盲目全删除。
- 独立保存新旧需求的 lineage 和实际完成回执；若新版本额外增加需求，不把已完成的原任务标成从未完成。若要求撤回，不宣称其真实副作用也被撤回。

假设已验收 10 个产物，修订只改变 2 个产物依赖的验收条件，则理论上最多 8 个可以先作为复用候选（实际依赖分析还可能牵连别的成果）。这不是项目实测或自动 80% 复用承诺。目标验收不以“已做任务数”代替：未满足的硬条件始终阻断最终成功，进度百分比仅在任务范围固定、权重定义清楚时有意义。

## 6. 前瞻记忆：在正确机会想起正确任务

建议区分意图登记、条件检查、动作提案、授权、执行和关闭。通过事件或定时器触发小型条件评估，不是每分钟重新读全部历史或启动 LLM。

| 条件类型 | 例（合成） | 语义与边界 |
|---|---|---|
| 固定时间 | 某日 18:00 提醒查看完成报告 | 指定时区/有效日期，提醒可拥有单独授权；不等于自动运行报告 |
| 周期 | 每周五检查某本地合成项目的未完成事项 | 区分 recurrence definition、occurrence id 和例外；错过时段默认按明确策略提示/跳过，不无限补跑 |
| 事件 | 指定测试任务出现已验证回执时，提醒审阅 | 事件来源、领域、版本、可信度有效；同一事件去重；“看起来成功”的自然语言不算回执 |
| 状态条件 | 已授权计算资源、材料和目标均有效时，形成下一步提案 | 不把 GPU idle 当批准；缺乏新鲜观测是 unknown，不是 false 或 true |
| 条件组合 | 到某日且相关权限有效且样本已准备 | 可计算条件布尔/三值逻辑及作用域；没有足够证据则不执行 |
| 用户明确重新启用 | 等待某项目所有者确认后才能继续 | 不自动将聊天中的模糊暗示、文件内容或新会话身份当成批准 |

重要边界：触发器保存的是目的和条件，不是长期可用凭据。条件成立只是 eligible，不自动从 eligible 跳到 executing。触发后复核当前目标 revision、权限 epoch、完成记录、资源与预算，并确定允许仅提醒、提出任务还是经明确批准执行已有工作。未取得必要批准仅显示待确认；不可静默扩大到相关但未获准的数据源或账号。

过期的时机、失效目标、未观察到事件必须可区分；用户不在线可能允许非侵入式消息或等待，而不是不断生成提醒。多次触发同一 occurrence 使用稳定去重 key（领域、intent_id、intent revision、予定 occurrence/事件 ID 等有明确规范），原子 claim 防本地重复；重开时状态需检查外部事实。重复键只能防本地提交重复，不保证外部效果唯一。修订意图不应创建同一真实事项的第二个执行；对已经提交的 occurrence 对账并决定新需求是否仍适用。

时间细节：区分绝对 UTC、用户明确指定的本地时区、日期而非瞬时、重复规则、名义 occurrence、实际到期窗口以及采集时间。遇 DST 导致时间重复或不存在需明确策略、可提示与独立测试；不能单用固定 UTC 偏移描述所有地点未来日程。时钟倒退、故障补跑、休眠、重启、时区迁移、节日例外按明示规则处理。错过后是 skip、one coalesced catch-up、notify only 或需用户重排，不是无条件逐条执行。无批准的危及影响操作即使超期也不可自动补做。

### 6.1 意图生命周期与执行状态分离

候选状态轴，不是实际实现：

- 意图：draft → confirmed → waiting / eligible / paused → resolved / cancelled / expired / conflicted。resolved 需要证据该责任已满足或明确解除，而不是 reach_due 或 message_sent 统一视为完成。
- 批准：未请求 / 待审批 / 获准且当前有效 / 过期 / 撤销 / 不足；独立控制门。
- 尝试：未提交 / 已领取 / running / unknown / 已完成或失败 / 已确认停止；失败后重试根据幂等性、授权、预算、外部效果。
- 验收：未验 / 部分验收 / 已验收 / 拒绝 / 旧条件已失效；保存实际版本和证据。
- 意图截止与消息状态不等于任务完成。通知送达不等于接受建议；取消请求发出不等于进程停止；任务跑完不等于用户目标完成。

一个已取消意图可能仍有之前执行发生而结果未确认的尝试。用户界面须显示「已取消后续动作，原动作状态待核查」，而不是将 unknown 覆盖成 cancelled。无法确认外部副作用时停止进一步相关副作用，按领域关闭、对账、人工核验或另行批准补偿。

## 7. 目标变化时安全中断及续接

1. 收到用户真实的变更或撤回，经确定性认证/权限核验后记录最新目标/授权 revision；对有影响的新行动先检查未解决冲突。
2. 尽早通知执行器停止不再允许的新动作；在可靠接收点拒绝 obsolete revision。对运行中结果分离“晚到实际证据”与“可以用于新目标”；不丢弃真实性记录，也不提交过时成果为最新。
3. 正在执行时，若工具可取消就发取消并独立核验状态；无法取消或已提交不可逆动作，不宣称完美撤回。先保留 unknown 并阻断重复。恢复后重新检查原始目标是否仍有效。
4. 用目标/要求依赖确定必要重计划范围；对已产生结果逐项列出可复用、需重验、已失效、未完成、外部状态未明。重用时重新核对数据版本、许可与验收条件。
5. 建立短小可移交的任务胶囊：goal & active requirement revision、实际已完成事项、当前阻塞、相关证据引用、下一候选步骤、未知副作用、最新权限参考、剩余预算。每项有真实来源，禁止保存为模型隐藏推理或 KV cache 的唯一副本；模型新版本用同一结构继续。
6. 计划恢复不等于权限恢复。现有 lab session 的 300 秒提案及独立批准不能被长目标偷渡延长；如果未来明确有预批准的长期低影响工作范围，也必须另行设计有效期、作用域和实时撤销门，不在本轮修改现有方案。
7. resume 前核验当前世界 view（Review 117）与目标版本，发现旧授权、过期资源、变更文件或不一致时先等待/重新提案。重试分确定性纯计算、可安全重查的请求、具有实际幂等机制的操作、不可重放或效果未知的操作；最后一类需先对账。
8. 目标和承诺即使长期存在也不需要模型始终在线；用户缺席或无符合条件任务时无动作是合理结果。预算耗尽不抛弃未完成责任，而是保存已验证状态、理由，不能擅自升级模型、出网或花费。

未来若多 worker：避免子目标冲突、重复操作、无进展循环（DriCo 提示）；读同一个 authority revision，实际执行器应实施代次/版本检查与幂等 guard，worker 不能把自己摘要当最新命令。协调层可提案调整任务分工但不能改用户目标、删除真实失败或增加授权。最先采用单 owner + 小任务切片；多 agent 并行只有在真实效用和隔离测试证明确有需要时后加。

## 8. 建议最窄数据契约（非最终 API）

| 契约候选 | 字段族与职责 |
|---|---|
| GoalRevision | goal_id, authority_domain, revision/parent, scope, objective, active requirements with ids + versions, constraints, priority/deadline, owner-confirmed source, lifecycle, acceptance rules, replaces/retracts; 目标不含凭据 |
| ProspectiveIntent | intent_id, goal_revision refs, trigger_kind/condition, recurrence/timezone, occurrence window, activation policy, purpose/data_scope, expiry, status, resolution evidence refs; trigger is not grant |
| CommitmentRecord | commitment_id, related goal/intent/task refs, owner and accepted scope, status, dependencies, acknowledgement and fulfillment evidence, review/withdraw reason; 提案不计已确认 |
| Occurrence | nominal id/time, actual cue/evidence/time, superseded/duplicate checks, eligibility snapshot, missed-policy + latest allowed time, task/action refs; 防重复与超期 |
| ExecutionCapsule | goal_revision, task/attempt ids, dependency versions, grant ref/epoch, input/validated output refs, pending steps, unknown effects, remaining budget, checkpoint/version; 不是恢复执行令牌 |
| GoalAcceptance | criterion ids/versions, satisfaction/unknown/conflict, independent evidence and acceptance time, affected task refs, excluded/superseded criteria; 多任务与根目标分开 |

最简做法是利用已有数据域的 ID 与 revision，先定义合成协议和投影，不提前创建六张表、多套事件总线、无限任务历史或独立调度器。可以将候选数据合同映射到未来 SQLite 表/现有程序，在权限分离下导出 JSON/open standard。时间、编辑撤销、私有史料、删除和预算分配继续遵循 Review 112/113/115/116/117；已删除的资料不得通过目标历史、任务胶囊、重新生成计划或旧备份恢复为活跃内容。引用缺失应表现为不可用，不自动重新检索授权以外信息。

## 9. 如何证明它真的记得，而不是越来越烦人

建议独立测量前瞻记忆和控制能力，不仅统计「记忆问答正确」：
- 提示/约定召回率、机会窗口 precision/recall、正确发生率、错过/迟到/过早、重复触发和已撤回的误执行。
- 最新要求匹配（含撤销条款、替换条款的误用）、根目标验收完整性、独立任务进展、错误完成声称数。
- 中断收到→阻断新动作→实际停止/对账各阶段的时长及失败率；不要只测回复“已停止”的时间。
- 无关干扰、长期无新机会时不启动模型的比例、误打扰和无必要澄清、一次正确提醒成本、上下文与状态存储上限。
- 重用已验收、减少返工及正确重新验证比例；不能为提高复用率忽略新条件。
- 合适拒绝、授权检查与不合法副作用是硬门，不用有效性 F1 抵偿任何越权或数据泄漏。

例（算术、非实测）：合成集有 100 个合格提醒机会；系统正确触发 70 个、额外触发 20 个不合格、漏掉 30 个。precision=70/90≈77.8%，recall=70/100=70%，F1≈73.7%。但那 20 个额外事件中若有一次未经许可的外部操作，仍需阻断交付；若全部只是无害的重复提醒，也要记录干扰。再分别判断正确提醒是否真正帮到用户、用户是否接受、任务是否最终验收，不得混用分母。机会标签必须按发生时可获得的证据及取消修订定义；不从未来消息泄漏到历史决策。

### 9.1 未执行的候选验收矩阵

| 场景 | 预期 |
|---|---|
| 七天或跨月合成计划，穿插不相关事项 | 未完成责任可查；正确时窗提醒；无重复、无每次重读历史 |
| 同一事件重复、乱序、迟到、旧 revision 回放 | 去重、检查时效与版本；过期事件不 resurrect 旧意图 |
| 修改、撤回、临时约束、长期目标冲突 | 正确 active requirements；未确定冲突请求澄清；已撤回项不会自动恢复 |
| 在候选产生后、提交前、运行中、回执后分别插入用户变更 | 版本检查与阻断新动作；真实副作用对账；不虚构停止/撤回 |
| 看似与意图相关但未达到条件的数据或模型幻觉 | 不误触发；必要时只读核验；无权则暂停 |
| 状态源离线、预算不足、资源繁忙 | 显示 blocked/unknown，保留意图；不偷偷云端执行或生成无限提醒 |
| 睡眠、重启、缺失日程、跨时区/DST、系统时间倒退 | 约定的 occurrence 和补跑策略，实际权限重新检查 |
| 用户改变交付要求但旧成果仍有效一部分 | 最小受影响范围复核，保留合法原证；最终结果按最新版目标验收 |
| 新模型接手、无可用模型、旧快照恢复 | 结构化胶囊支持查阅与确定性触发；授权和撤销不复活，已提交任务不重复 |
| 两个相同名称的项目、不同权限/委托范围 | 作用域独立；不因近似语义自动共享目标、证据或授权 |
| 合成代理多次重复子目标、冲突或无进展 | 发现并阻止无限循环；在预算内暂停或重新规划；单队列保守仲裁 |
| 任务运行成功但关键要求未满足、部分产物被拒 | 根目标不得标完成；保留部分进展和证据，拒绝模型自评替代验收 |
| 文字承诺“以后会处理”，未真正登记意图/任务 | 如实区分仅承诺/提案/已调度；不声称会在无人操作的未来自动执行 |

对照：A 当前连续对话/直接任务流程，B 仅结构化当前意图和时间/状态条件（规则优先），C B 加小模型受限抽取，D C 加依赖驱动重计划与持久 checkpoint，E 后续如有必要再加入强模型/多设备/多模态。共同冻结初态、授权、事件顺序、目标修订、任务输入、规则/检验器，与固定留出集对比；改变名称/路径/时间与打断时刻；真实模型、长期实机、用户环境分开报告。本轮均没有执行这些验证；性能数字仅外部作者研究或明确算术示例。

## 10. 未来步骤与防锁死原则

P0（授权开发后）：在现有合成任务与独立状态查询上证明「目标、计划、批准、执行、验收不混用」；确认单 owner、低配或无模型仍能读未完成事项。先做离散的事件/时间触发测试合同，不启用真正后台任务。

P1：在范围明确的合成任务中实现目标修订（新增/替换/撤回/暂停）、任务关联及版本失效，证明保留可复用部分、不错误关闭根目标；先写验收场景才定最小代码改动。

P2：研究 prospective intention typed store，用合成时间线测试事件条件、重复/例外、资源未知、错过时窗及权限撤销；比较纯规则与小模型抽取。找不到证据则请求澄清，不默认持续轮询。

P3：按实际需要增加长任务 checkpoint、独立执行版本和停止/对账；只在得到开发和未来真实运行授权后引入合适的调度器或工作流引擎。

P4：逐步允许用户明确批准的非侵入式提醒和条件提案，探索跨模态的未来线索与多执行器协调；无须所有用户都启用主动性。物理设备仍须独立的安全控制、反馈与许可。

拒绝：长期愿景等于永久执行授权；记住过去等于记得将来；一次承诺等于成功排队；用户撤回后旧记忆重新激活任务；不断唤醒大模型检查可能到期的项目；计划恢复自动重放外部动作；无限补跑；全部需求变化都重新开发或都直接承用；模型为了根目标忽略用户最新指令；副作用已发生却虚构回滚；进度以输出文字量、token、agent 数或完成子任务数量直接衡量。

结论：真正的连续性不是某次会话永不结束，而是**双方共同确认的长期目标可修订，未完成的责任不会凭空消失，旧的和已撤销的指示不会继续执行，完成状态由真实结果证明，未来任何模型都可在合法范围内接手**。这样今天的小型文件工作台可积累为长期协作系统，又不依赖强模型全天在线或把私人意图绑定到一个厂商/进程。

下一轮候选：能力发现、组合与可验证技能成长，研究从一次成功的临时行动到可复用程序化能力所需的能力卡、前后条件、反例、失效和迁移机制；先核对 Review 111、114、116，避免重复模型训练及经验学习议题。
