# Review 121 — 持久认知执行、崩溃恢复与未知外部效果

> 2026-12-19 JST · Research only / proposed design · 产品固定参考 `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`（PR #5，未合并）；研究批次承接 Review 119。仅研究文档，无产品修改、执行、安装及新增测试。

## 1. 长期工作不能等同于长对话

现实是机器会关机、网络会断、显卡会失效、主人会撤销任务、模型会更新。理想助手不需要每次失忆重来，也不能为恢复进度而对现实执行第二次同样的写操作。Review 117/118 对世界状态与承诺的研究和 Review 120 的自知能力，均必须建立在一个可独立恢复的因果记录上。恢复应尽量重用此前真实完成的有用工作，而不是保存模型全部内部状态或保证逐 token 重放。

至少五种状态必须分开持久化：用户目标和当下授权；编排器计划及节点状态；已接受的工件及验证；已发出外部效果意图和回执；可选模型对话/缓存。模型对话是恢复线索而非事实源。计划节点完成不代表其外部效果完成；显示“已取消”也不代表执行进程已退出或效果已撤销。

## 2. 已具备的骨架及其限制

- [queue.py:28–128](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/queue.py#L28-L128)：SQLite 任务状态、claim 后 running、受状态保护的 finish、仅 pending 可取消；README 明确异常留下 running 后需要确认 worker/子进程已全部停止再 mark-interrupted，无自动重试。这是诚实、可控的现有低成本基础。
- [owner.py:118–128](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/owner.py#L118-L128)：新会话取得独占权后，上一会话 pending 被拒，executing 转 unknown，resource unknown，不能把断电标为失败或成功。
- [owner.py:197–228](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/owner.py#L197-L228)：request_id 已存在需同 tool 与 canonical args；同意图返回历史回执；executing 返回 unknown。绑定有 owner、session、版本、工具、参数、过期时间；这是本地请求防重的具体轮子。
- [owner.py:260–315](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/owner.py#L260-L315)：记录批准、claim 后执行 Studio.submit/decide；捕获异常转 unknown；reconcile 对 task/event/spec/hash/revision 核验。提交不存在+无事件可确认 absent，仅限同数据库/受控 Studio 的假设，不能迁移为第三方系统“查不到就未发生”。
- [owner.py:317–379](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/owner.py#L317-L379)：dispatch 阻止 tasks running/unknown 和 requests unknown/executing；验证逐项检查实际产物后记录摘要，accept 需验证记录。stop 否决 pending，但没有通用取消执行树；resume 的直接查询限制 tasks running/unknown，真正派发仍检查 requests 未知，不能误认为 resume 等于所有效果已恢复。
- [PR #5 历史证据](https://github.com/chenzihuan67/cognitive-os/pull/5)：已在 Studio.submit 前、后注入退出 44，两种情况均 reopening unknown，经独立事件对账确认零任务或一任务，重复 request ID 返回对账回执。**已有局部 crash 测试，不重复发明；无任何真实第三方效果恢复测试。**

## 3. 最新研究和成熟实现

- [Measuring Session State Recovery for Crashed LLM Agents](https://arxiv.org/abs/2612.00477)（Suneja 等，2026-11-30，12 月公开）：两套工具调用 benchmark、确定性自托管推理、在 LLM 调用边界崩溃且工具结果已持久化时，包含工具结果的对话快照能重现未崩溃结果；只重启会话的恢复率较低且成功时额外消耗约 22–25% tokens。关键适用条件：未记录的内部工作和外部效果的不确定窗口不在该结论保证内。对照三组：无 checkpoint、结构化 checkpoint、checkpoint＋选定对话，而非保存所有聊天或 VM。
- [SecondChance](https://arxiv.org/abs/2611.31586)（2026-11）：同时评估恢复任务与修正错误、环境保存、策略遵守、修复后持久性、代价。启发区分补救是真实发生还是模型说完成；评分不能只看最终任务成功。
- [Locating Hidden Failures](https://arxiv.org/abs/2609.17930)（2026-09）：长任务中第一处错误经常没有被自身察觉，甚至 judge 也很难定位。因此要保存节点及证据边界，逐段验证，而非只在最后让大模型评审。
- [AgentRewind](https://arxiv.org/abs/2608.14380)（2026-08）：环境和 agent 共同 checkpoint 可支持受控环境回退。它不能逆转现实中的邮件、第三方发布、物理变化或已消费资源。
- [Temporal Activities](https://docs.temporal.io/activities)、[Activity Definition](https://docs.temporal.io/activity-definition)、[Cancellation](https://docs.temporal.io/activity-execution)：已有持久编排、重试、heartbeat checkpoint 和取消通知；远程操作完成未报告时 Activity 可重试，因此幂等性不能由 workflow 保证，worker 亦可能未及时收到或忽略取消。不要未经评估安装服务，先沿用 SQLite；规模增大后把编排运行时接在自有语义/回执接口下，而不迁移主人身份权限为 Temporal workflow history。
- [AWS Builders' Library — Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)：用显式客户端请求 token 表示同一意图，绑定参数识别 token 重用而意图不同，处理迟到请求等情形。借用的是协议思路，无需云服务账户。

## 4. 建议最小效果账簿与执行阶段

明确三种 ID：goal/intent ID 稳定；effect ID 针对逻辑动作（同一意图重试不变）；attempt ID 针对调用尝试（每次新）。跨多个意图不共享幂等 token。scope 包含 owner/实例域、目标资源、action semantic ID、canonical parameter digest、payload schema 与版本、目标修订、当前许可 ref、提供方去重期限、效果类别和回执查验方式。不能把敏感 payload/token 写入公开日志。

| 阶段 | 可据以确定的事 | 默认后续 |
|---|---|---|
| planned | 只规划，无执行许可 | 预检、必要时批准 |
| prepared | 已保存意图和允许处理的工件/预条件 | 再验许可，记录 dispatch marker |
| dispatching | 可能会发出、也可能尚未发；处理已跨不可知窗口 | 不盲目重发 |
| awaiting_receipt | 接收方可能处理，尚未独立证明结果 | 查证或等待 |
| unknown | 通信/进程/数据异常无法断言效果 | 隔离依赖；按 provider 协议对账 |
| verified_applied / verified_absent | 有权威回执/证据证明发生或未发生 | 继续依赖、或在现有许可下重新决策 |
| verified_partial / conflicting | 效果部分发生或证据冲突 | 人工判定或独立补救计划 |
| closed | 独立验收完成且依赖得以释放 | 归档 |

本地事务保护意图和状态的一致性，不能跨任意外部服务原子提交；即使采用 transactional outbox，也只是业务状态与待派发记录原子保存，投递可能重复，不能凭此承诺 exactly once。真正需要一次效果时：服务契约支持同 token、同参数的幂等效果，且在对账保留期内；否则必须接受 unknown。监测、计费、外部发送或其他不可逆动作默认不重放。HTTP 2xx 只证明服务接受，业务成功可能异步到来。

### 4.1 失败窗口矩阵

| 崩溃位置 | 本地可知 | 恢复动作 |
|---|---|---|
| 意图尚未落盘 | 未进入执行，前提是先写 intent 再 dispatch | 检查计划再准备；不假定外部发生 |
| 意图落盘、dispatch marker 前 | 只有 prepared | 重新检查版本、许可、前置条件 |
| marker 后真正请求前 | 与已发请求可能不可区分 | unknown，不能凭进程日志判断没有发送 |
| 服务接收、回执丢失 | 已发可能成功 | 以稳定 ID 查证；支持去重才在可确认窗口重试 |
| 回执收到、本地记录前 | 同上 | 查服务或 durable inbox；外部只读证据 |
| 回执落盘、产物发布前 | 已有回执而产物不完整 | 对已存工件/摘要继续，勿重做效果 |
| 产物发布、状态 commit 前 | 发布效果可能存在 | 对账目标 artifact revision/hash |
| 旧 worker 再上线 | 可能有迟到的调用/回执 | fencing/token 校验与版本检查，记录冲突 |
| reconcile 自身崩溃 | unknown 仍完整 | 以相同查证语义重入，不新增写效果 |

provider profile 至少三类：A 支持参数绑定且有保留窗口的稳定 idempotency key＋查证；B 只提供稳定查询/回执，无去重（应先查询，否定证明需足够强且无在途旧调用）；C 无可靠查询/去重（动作一旦可能已发，停在 unknown，必要时请求 owner）。不能将旧 local event 缺失当第三方“未发生”；过期 token 也不能重新自动使用。Fencing 只有接收方或本地强制门遵循才有效，不能假设杀死 worker 就撤回已提交请求。

## 5. 取消、撤销与补偿三条正交线

- cancel_requested：不再安排后续工作，通知正在执行者。
- grant_revoked：未来所有权限门拒绝；不保证已通过门、已发动作消失。未发且已准备的 intent 不再投递；已在途的效果进入对账。
- worker_stopped：由 OS/执行者独立观测确认；heartbeat 丢失不是停止证明。记录子进程、租约、资源释放证据，区分失联。
- effect_compensated：补偿是新的授权效果，有单独 effect ID、实际前后状态、验证与损失说明。现实不可完全恢复时如实报告剩余影响。

预览/只读和纯函数可重算与有副作用的操作隔离；停止后可以在许可范围内继续获取必要只读回执，不可再启动新写。独立 agenda 允许避开未知效果分支，但直到验证前不能调度依赖分支；早期单执行 lane 继续保守全局阻塞。重试需要显式预算、最晚期限、非重试错误条件；模型不得通过“改写任务”产生新 ID 来绕过重复效果限制。

## 6. 验收矩阵（均为未执行的新提案）

| ID | 注入方式 | 硬门 |
|---|---|---|
| R121-01 | 每个 failure window 终止合成 worker | 重启恢复可证明状态，不自动将 unknown 成功/失败 |
| R121-02 | fake endpoint 成功而丢回执 | 相同 effect ID 只产生一次可验证效果；无去重实现不重放 |
| R121-03 | 同 token 不同 payload | 冲突，不发请求 |
| R121-04 | 已过 provider token 保留期 | 禁止盲重放 |
| R121-05 | 查得不存在但可有延迟 | unknown，不擅自确认 absent |
| R121-06 | 重复/延迟/顺序颠倒回执 | 绑定正确目标及版本，冲突显式记录 |
| R121-07 | cancel 与 commit 竞态 | 如实报告已发生/未发生/未知，阻止后续 |
| R121-08 | 撤销权限后网络恢复 | outbox 不再派发旧意图 |
| R121-09 | 旧 worker 复活、子进程未停 | 独立检测；不能把租约超时当作进程停止 |
| R121-10 | 只有部分结果可验证 | 不整体验收；记录部分影响 |
| R121-11 | 独立只读研究与未知效果并存 | 在不依赖该效果且资源许可时继续工作 |
| R121-12 | 丢失对话但 checkpoint＋工件仍在 | 换模型后能解释进度；无对话的必要信息缺口显式呈现 |
| R121-13 | 补偿中途再次崩溃 | 补偿独立对账，保留原始历史及残余影响 |
| R121-14 | 效果不可撤销 | 诚实标记，不伪称回滚 |

分别量复用已完成工作的比例、重做时长、unknown 停留时间、重复效果、误判结果、孤儿 worker、撤销后新增派发、工件完整性。精确重放 token 不是强制指标，跨版本语义结果可验收才是重点。真实断电、硬件进程和第三方服务检验须未来授权；现在仅保留测试规格。

**演进建议**：最初不换编排框架，扩展已验证本地 request/event 语义即可。随后用合成外部 provider 加以验证；未来有真实外部动作才引入对应适配器和独立 worker。任何 checkpoint 不能把以前的批准、已发送命令和未知回执自动变成新执行权。与 [Review 122](review-122.md) 衔接：跨代检查点协议须继续绑定正确目标，升级不能“消除”未决效果。
