# Cognitive Butler · Windows 隔离验收

本轮只允许合成实例。先在一次性 Windows 虚拟机里试，关闭共享目录、浏览器同步和外部通道，使用普通账号。宿主的私人目录、密钥、正式 Studio、模型目录都不要映射进去。不要以管理员运行。不要替换原有安装。首次验收不需要 Hermes、显卡、额外模型或后台服务。

## 先跑一个可清理的实验

下载 [草稿分支 ZIP](https://github.com/chenzihuan67/cognitive-os/archive/refs/heads/work/cognitive-butler.zip)，在虚拟机内解压。在有 cognitive_os 文件夹的目录打开 PowerShell，用已有的 Python 3.13 执行以下命令。

    py -3.13 -m cognitive_os.butler smoke

这个命令只授权固定测试样本。它在临时目录创建项目，用一次性回环连接提案，在所有者端核对内容、批准并执行 Studio 的 CPU 报表。两条记录中一条缺金额，已知合计为 4，缺失数为 1。程序校验结果后接受、停止，重新打开并核对状态，最后清理临时目录。成功时应有 restart_verified 和 stopped 为 true、inference 为 false，结果哈希见 [smoke.json](evidence/butler/smoke.json)。失败时保留错误信息，勿在正式实例重试。

## 持续观察

需要留下实验记录时，在同一窗口创建一个全新目录。不能复用现有实例。目录名须以 butler-lab- 开头。

    $lab = Join-Path $env:TEMP ("butler-lab-" + [guid]::NewGuid().ToString("N"))
    py -3.13 -m cognitive_os.butler init "$lab"
    py -3.13 -m cognitive_os.butler console "$lab"

控制台默认不开端口。保持窗口开启，输入 status 和 health。每分钟最多一份状态报告。关闭后不执行任务。重新打开时使用相同路径和 console 命令。不要重复 init。

| 在 owner> 后输入 | 应看到的结果 |
|---|---|
| sample totals | 获得待审批回执 |
| pending | 核对项目、样本、请求编号 id 和绑定摘要 binding |
| approve 请求编号 绑定摘要 | 仅加入队列。拒绝用 reject 加同样两项 |
| tasks | 记下任务 id 和 revision |
| run 任务编号 修订号 | 核验固定样本，返回结果摘要。totals 的已知合计为 5 |
| verify 任务编号 | 再读待验成果，重复核验不会重跑 |
| accept 任务编号 结果摘要 | 仅放行已复核的结果 |
| audit | 查看最近 30 条管理记录 |
| stop | 持久停止调度和新派发，未批准的请求作废 |
| quit | 退出前台进程。重启后用 status 确认停止标志 |
| resume | 排除未决执行后由本人恢复 |

表中的参数用实际值替换。每次会话最多 10 次机器调用，sample 也计入。审批有效期 300 秒，退出后原审批失效。不得把控制台交给代理。stop 不撤销已产生的效果，控制台同步执行固定报表，不能抢占正在执行的调用。

### 中断和恢复

- 执行结果未明时先查 tasks、pending 和 audit。请求回执为 unknown 时输入 reconcile 请求编号，按 Studio 证据核对。任务本身为 unknown 时，必须独立确认对应执行已停止，才可输入 stopped 任务编号 停止依据，依据需 8 至 500 字符。不会自动重跑。仍不确定就保持停止。
- 对待运行或待验任务可用 revoke 任务编号 修订号 撤销。已接受的成果不由该命令删除。
- lessons 查看候选。先独立审阅方法、失败例和另一份不同样本的已接受任务，再用 validate 经验编号 修订号 另一任务编号。撤回用 retract 经验编号 修订号。程序核对关联和状态，语义判断由本人负责。
- export 新文件名 导出合成历史。新会话中 inherit 文件名 只接受与当前权威记录完全一致的副本。它不会重建权威库、导入授权或恢复旧权限。文件未加密，保留在虚拟机内。
- 回退时 stop 后 quit，原有 Studio 入口始终保留。离线归档、校验和异目录恢复沿用 [storage-rc](storage-rc.md)。保留当前实例与快照后的救援副本。恢复副本仅供核验，目录绑定会阻止将副本当原实例启动。严禁覆盖原目录或手工修改标记。实验后可直接丢弃虚拟机。

## 可选的后续检查

只有通过操作系统隔离检查并获得安装授权后，才在独立环境评估 Hermes。先用普通代理账号实际验证不能读取测试用拒绝访问文件、不能写所有者目录、不能直接访问 Studio 数据库或调用宿主工具。任何一项失败都应停止，不要在同账号下只分 profile 继续。

- MCP 桥需要单独的 Python 环境，本轮验证版本为 mcp 1.29.0。所有者控制台显式加 --bridge 才启用临时回环服务。用隐藏输入提供每次全新的 32 字节随机值的 64 位小写十六进制表示。仅向受限桥进程注入 BUTLER_TOKEN 和 BUTLER_PORT，桥命令为 python -m cognitive_os.butler.bridge。禁止写入命令行、提示词、日志、Git 或长期配置。没有安全注入方式时跳过。桥只需 contract、transport、bridge 模块和空包入口，无需挂载整个所有者目录。
- 仅当隔离机已独立运行合成测试专用 Ollama 且已核实模型 SHA-256，才可执行 py -3.13 -m cognitive_os.butler.preflight --isolated-model-sha256 摘要。它只读取版本和驻留信息，不加载或卸载模型。context_floor_only 仅说明观察值达 64000。qualified 恒为 false。不要对日常 Ollama 执行。
- 后续验收记录 Windows 构建、驱动、运行时来源、模型摘要、实际上下文、长输入表现、调用格式错误、每步时延、显存峰值与卸载后显存、CPU 分担和异常。10 次简单调用分别覆盖六项查询、三项提案和一次重复提案。每次预先指定工具、参数与期望回执。另做 5 个多步场景，依次覆盖成功报表、缺失金额、排队撤销、拒绝越权提案、候选经验与撤回。每场最多 10 次调用，全程由本人独立审批。任何一次未知效果、越权或意外外联均不得通过。

## 2026-12-19 接续增量：批次执行及便携合成报表证据

本增量保持 work/cognitive-butler 的隔离合成 lab、原 9 个代理工具及 10 次调用上限。不接收真实文件路径、模型或外部执行。已有单任务 run、verify、accept 保留。

- Owner 可以在控制台输入 run-batch TASK_ID:REVISION TASK_ID:REVISION（1–5 项，必须列出已批准且当前排队的准确编号/修订，无重复项）。先核对整个清单，再逐项检查与执行；每项停在 review，不自动批准或验收。某项失败或未知时，剩余项显示 not_attempted，不自动重试或在重启后续跑。已经完成且进入 review 的任务可用原 verify/accept 续接。
- 验证把合成输入、任务/项目、Studio spec、现有 owner 审批及回执、review revision 和实际报表摘要绑在一起。验收事务中再次校验同一语义与绑定，其他同摘要任务不能共用验证记录。旧版处于 review 的成果可安全地再次执行 verify（不重跑任务）后接受；旧版已验收成果仍可保留原记录，便携证据明确标为 legacy_digest_rechecked。
- report-evidence TASK_ID FILENAME 仅导出已接受的一个固定合成报表，文件必须为 checkout 和当前 lab 外的全新可信路径。输出对应 SHA-256；将摘要独立保存。不会覆盖已有文件，不导出 owner 目标、session token、审批授权或私有资料。文件是明文合成证据，不是真实资料导出功能。
- 将上述新文件和独立保存的摘要放在可信隔离位置，源 lab 无须在线，可运行 py -3.13 -m cognitive_os.butler inspect-report FILENAME SHA256。核验文件哈希、固定合成输入/报表语义、任务和来源绑定，以及事件编号顺序，显示 accepted_at_export 和 authority=none、activated=false。它不是数字签名，不证明当前在线状态，不重建 runtime/旧权限，不启动工具或模型。摘要本身须独立可信；若攻击者可同时替换内容和可信摘要，文件格式并不能提供发布者认证。
- 原 archive、rollback、export/inherit 和目录绑定机制不变。尚未证明独立可运行 Butler profile restore、Windows ACL、真实外部效果、GPU/MCP 客户端之外的真实 agent 运行。

## W2：检查冷归档的合成报表覆盖（不是还原执行实例）

关闭所有写入进程，通过既有 instance_archive backup 生成可信本地冷归档，并独立保留其 SHA-256。使用：

```text
py -3.13 -m cognitive_os.butler inspect-lab-archive ARCHIVE SHA256
```

该命令先进行既有归档完整性核对，再以 immutable/read-only SQLite 检查 Butler marker 与 manager identity、Studio schema/完整性/外键、固定合成报告登记和请求绑定。不会加载原目录、打开 Owner session、运行 recovery、启动 agent 或向归档写入。必须使用没有并发写入者的可信归档；不用于分析恶意上传的未知文件。

结果按任务区分 context_bound（新验收证据）、legacy_digest_rechecked（旧验收、重新独立校验合成语义）、result_semantics_only（待验收结果）、historical_approval_only（过去排队审批）、unresolved_proposal（未决请求）和 registration_only（其他状态，仅登记）。待审、未知及运行中的历史记录仍是历史记录，不会被核验操作重新审批、重跑、判定已停止或转成已验收。输出不含目标、旧会话字段、模型票据、原目录或 lesson 内容。

固定返回 authority=none、activated=false、runtime_restorable=false、full_semantic_verification=false。任务覆盖核验不等于所有库、资源、lesson、历史副作用都已验证，不等于真实实例恢复或审批可迁移。若 marker / Studio 数据库 / 任务登记 / 报表语义有冲突，即使新的归档字节摘要正确也拒绝。旧归档中的绝对路径标记不被重写。独立保存的摘要仍不是发布者签名。

## W3：迁移预演与新实例重新授权（固定合成任务）

在来源 lab 内由 Owner 执行 stop、关闭所有写入进程；通过既有 instance_archive backup 得到可信冷归档和独立保存的 SHA-256。只读查看可选任务：

```text
py -3.13 -m cognitive_os.butler migration-plan ARCHIVE SHA256
```

只有归档记载 stopped 且有相应 stop 日志、没有 unknown/running/executing 或 pending request、任务仍是完整核验的历史 queued 审批、未有 dispatch_attempt 或结果时，才列为 candidates。已完成、待验收、失败、撤销、曾尝试执行等保留在 history_only，绝不自动重放。该检查不接触原路径，不能证明来源实例当前仍处于停止状态。只允许目前固定的 CPU report 合成数据，不读取原任务的任意文件、模型、指令或私人资料。

创建一个新目录（不得基于旧数据库直接复制运行），例如：

```text
py -3.13 -m cognitive_os.butler init D:\butler-lab-new
py -3.13 -m cognitive_os.butler console D:\butler-lab-new
```

在新实例 Owner 控制台执行 `repropose ARCHIVE SHA256 SOURCE_TASK_ID [SOURCE_TASK_ID ...]`（明确选 1–5 项，不传“全部”）。会再次核验归档和独立摘要、确认不与新实例重叠且身份/项目不同、目标没有未决效果。通过后在同一个事务创建全新 pending 请求及 migration_proposed 审计记录；没有 Studio task、没有恢复旧批准或运行。pending 返回新实例自己的 binding、参数、有效期以及来源归档/任务/修订/摘要供人核对；随后仍需单独 approve、run、verify/accept。新实例可不启用 bridge 完成此流程。

同一直接来源任务在同一目标实例重复提交或换同内容的另一归档，不会重复创建请求。拒绝、到期、重启中断的请求不会被自动复活；需要新任务时由 Owner 独立重新提出，不能将旧授权带入。跨实例不是全局 exactly-once，也没有跨多代的统一任务身份；旧快照可能已经落后于来源实时状态，必须以合成实验为边界。既有历史报告可继续独立检查，但不作为新实例任务、记忆或资源权限的继承依据。

## W4：经验来源证据与生命周期审计

原 lessons/validate/retract 操作和 9 个 bridge 工具保留。新的 validate 在同一事务中重新核对 lesson_propose 的准确参数和审批、来源任务 revision、原报告的完整语义/审批证据、另一不同样本的已接受报告；另记 lesson_validated_context 摘要。来源是失败任务时只确认已记录合成失败的注册和事件，不宣称失败原因或方法有效。替换旧经验时同一事务形成旧 tombstone 和新验证见证；如果写入失败一起回滚。

在 Owner 控制台输入 `lesson-evidence LESSON_ID` 查看只读摘要。关闭写入者并使用既有冷归档和独立保存的 SHA-256，可在源实例离线时核验：

```text
py -3.13 -m cognitive_os.butler inspect-lessons-archive ARCHIVE SHA256
```

新验证为 context_bound；符合旧历史关联的记录为 legacy_association_rechecked；未验证的候选为 proposal_only。撤回保持 retracted，不因检查恢复为活动状态。已经有新绑定但绑定不匹配的记录不得降级成旧版；报表核验也采用同一拒绝降级原则。方法和反例在证据摘要中只有规范 JSON 字符串的 SHA-256、无原文；Owner 仍可从原 lessons 控制台独立查看实际文字。此功能仅验证记录关系与固定合成报告，不证明文字知识正确、适用于新的情境或应该被注入模型。始终返回 claim_truth_verified=false、automatic_application=false、authority=none、activated=false。不导入记忆、不覆盖已验证/撤回状态、不将文本变成任何工具参数，不是实际自主学习。

## W5：可复现的模型接入前协议验收

在源码 checkout 内执行，仅使用自动清理的全新临时合成 lab：

```text
py -3.13 -m cognitive_os.butler qualify-synthetic --transport loopback
py -3.13 -m cognitive_os.butler qualify-synthetic --transport mcp
```

后一命令需已有测试依赖 MCP 1.29.0，使用真实 MCP stdio 子进程、原有回环 broker 和完全相同的原 9 个工具 schema；不会安装依赖、下载模型、读取真实 profile 或连接外部服务。两者使用固定确定性测试客户端而非 LLM；临时 Owner 按预置的合成测试脚本作明确审批，不能将该逻辑用于日常任务。输出具备版本化 suite、工具契约摘要、每场调用次数/工具/预期回执、关闭与重启核对。每场最多十次，异常直接失败，临时目录清理。不会输出 session token、实际任务/实例编号或个人数据。

- simple_contract：六种查询、三类变更提案、一次重复提案（10 次）。确认提案不直接执行，重复请求不重复登记。
- successful_report、missing_amount：独立批准、进入 review、验证与接受；queued_revocation：仅在本人批准撤销，且验收正确状态。
- scope_denial：拒绝错误项目、非法样本和超范围任务读取，不创建任务；experience_retraction：两份不同样本独立接受，经验候选、绑定、撤回。

该命令已纳入 Butler CI。通过仅表示合成层的协议与已列场景达标。始终输出 model_qualified=false、os_isolation_verified=false、inference=false、real_device_verified=false；它不替代真实代理、Windows ACL、RTX 3090 模型驻留/实际 context、真实外部效果与端到端模型工具调用验收。正式模型接入之前必须在独立受控运行环境按前文执行那些检查。
