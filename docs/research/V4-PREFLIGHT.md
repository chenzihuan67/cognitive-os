# V4 实装前核对

**结论为暂缓切换。** 以 [原始八条路径](../PRODUCT-JOURNEY-ACCEPTANCE.zh-CN.md) 的真实结果为判断依据。[R1 逐项记录](V4-R1-47.md) 保持当时版本，不把后续局部进展回填为历史通过。[独立综合回归 R17](V4-R17.md) 固定在 bf4df25，覆盖 147 个 Python 测试模块。首次 1663 通过、1 项旧交付超时、7 项 Windows 专用跳过。同版单独重测后通过 1664，保留并行超时记录。JS 411、迁移 7、Chromium 主组 22 套、旧组 7 套及可选文档路径通过。R16 宿主问题修复后本次同版宿主组 68 项通过。[R18 变更复核](V4-R18.md) 在 f9ec48e 暴露脚本配对失配，宿主与交付共 11 项失败。022d131 修复后两组重测通过，升级回退 39 项另验通过。[R19 独立复核](V4-R19.md) 在 456d037 的 714 项 Python、411 项 JS、迁移 7 项、Chromium 主组 23 套、可选文档与冷恢复探针通过。[R20 变更复核](V4-R20.md) 在 0ace954 的 792 项 Python、411 项 JS、迁移 7 项、Chromium 主组 19 套、可选文档和成长回放通过。[R21 变更复核](V4-R21.md) 在 e91b321 的 898 项 Python 首次通过 897 项，预检漏报修复后原失败项通过。主组 Chromium 25 套通过。[R22 综合复核](V4-R22.md) 在 efd31f1 首次通过 1713 项，Windows 跳过 7 项，旧 TLS 模拟服务两次写响应断线。[R23 变更复核](V4-R23.md) 在 c0b3dd3 通过 748 项 Python、411 项 JS、迁移 7 项、主组 Chromium 27 套及两轮模拟 TLS。[R24 变更复核](V4-R24.md) 在 9d36db5 通过 205 项 Python、411 项 JS、迁移 7 项、主组 Chromium 15 套及两套 OCR。[R25 综合回归](V4-R25.md) 在 91fd21d 通过 1736 项 Python，跳过 7 项，另通过 411 项 JS、迁移 7 项、主组 Chromium 28 套、旧组 6 套及双 TLS。[R26 变更复核](V4-R26.md) 在 2ba7c2f 通过核心 423、旧组 287、JS 411、迁移 7、Chromium 30 套与双 TLS。[R27 综合回归](V4-R27.md) 在 1ca2c40 通过 1753 项 Python，跳过 7 项，另通过 JS 412 项、迁移 7 项、主组 Chromium 33 套、旧组 6 套及双 TLS。[R28 变更复核](V4-R28.md) 在 0308139 通过核心 443、旧组 287、迁移 7、Chromium 35 套与双 TLS。JS 首跑 409 通过、3 失败，c7dca35 修正测试夹具后 412 通过。[R29 综合回归](V4-R29.md) 在 a0460e9 首跑 Python 1772 通过、7 跳过、1 失败。2b0c130 修复并发测试注入位置后，在原副本仅替换测试文件，项目组 12 项通过。另通过 JS 412 项、迁移 7 项、主组 Chromium 36 套、旧组 6 套和双 TLS。b6751a4 起另作分项验证。[R30 综合回归](V4-R30.md) 在 61dd36b 首跑 Python 1784 通过、7 跳过、4 报错，主浏览器第 8 套同因中断，其余 35 套分段通过。原副本仅替换 bc011e3 的 archive.py 后，A3 原 49 项与清理浏览器复验通过。JS 412 项、迁移 7 项、旧浏览器 6 套及双 TLS 通过。bc483be 起另作分项验证。[R31 综合回归](V4-R31.md) 在 9b8f9a9 首跑 25 组均通过，Python 1806 通过、7 项 Windows 跳过，JS 412 项、迁移 7 项、主组 Chromium 36 套、旧组 6 套与双 TLS 通过。旧读取器 449e0cc 不支持第 33 次停用修订。1939541 起另作分项验证。[R32 综合回归](V4-R32.md) 在 63e49ff 首跑 25 组通过，Python 1824 通过、7 项 Windows 跳过，JS 412 项、迁移 7 项、主组 Chromium 36 套、旧组 6 套与双 TLS 通过。3e0151c 起另验，含 9bd9bfc 修复的授权到期边界。[R33 综合回归](V4-R33.md) 在 1f8c46b 独立副本首跑 25 组退出为零，Python 1839 通过、7 个 Windows 条件跳过，另有 JS 412、迁移 7、主组 Chromium 36 套、旧组 6 套及普通和延迟合成 TLS 通过。7957ff9 起的变化另验。[R34 综合回归](V4-R34.md) 在 21897b2 独立副本首跑 25 组退出为零，Python 1846 通过、7 个 Windows 条件跳过。JS 412、迁移 7、主组 Chromium 36 套、旧组 6 套及两种合成 TLS 通过。7112a68 起另验。编号表示验收范围，证据只支持实测子集。每条路径都缺 E3。

|路径|V4 任务编号|可复查的隔离证据|切换前必须补齐|
|---|---|---|---|
|A 首次打开|01,02,12,45,46,47,48,49|tests_browser.v4_touch 触控模拟、tests_browser.v4_projects、tests_browser.v4_drafts 核对项目入口和刷新，tests_browser.b8_eight_journeys 核对预留入口|从空实例和既有实例分别打开，换页、退出、重开后比对草稿，核对真实键盘和触屏。会话草稿不跨进程|
|B 对话|06,07,08,47,49|tests_browser.v4_dialogue、tests_browser.v4_compare 核对上下文、多行原问题和另选模型，tests.test_a3_ollama_bridge 回环驻留与退出、tests_browser.v4_pull_permission 精确标签临时许可|核对多模态仍禁用。先确认实机宿主的独立授权与撤销入口，核对真实模型摘要和切换，显存不足保留原文，撤权后旧引用不能重发|
|C 下载恢复|03,04,05,07,15,16,43,52|tests_browser.v4_catalog 断线重开与未确认提示，tests.test_a3_ollama_bridge 核对清单、停发、五标签回环、队首已存在时原单改为只读检查、停止证明、同摘要别名与断线后只读库存及驻留核查，tests_browser.v4_idle 测宿主短窗|补测引擎暂停时空闲功耗。五个真实授权模型从下载到验收，断线及重开先核对原尝试。缺独占存储证明禁止清理，需证明共享原件未动|
|D 成果|02,09,10,12,44,46,49|tests_browser.v4_writing 版本差异、文字续修来源、并发撤回、tests_browser.v4_csv 撤回后按历史版续修与下载，tests_browser.v4_projects 计算结果原单定位，tests.test_v4_telemetry 任务计量|核对导出耗时和任务归属。跨项目原单定位到导出全程，独立复算与撤回。图片、视频和音频需各自真实成品，静帧不能替代视频生成|
|E 资产|09,26,27,28,29,30,31,32,33,37,50,51,53,62|tests_browser.v4_originals 核对两份长期原件，tests_browser.v4_documents、tests_browser.v4_pdf_text、tests.probe_v4_continuity 核对引用、并发修订、可信文本 PDF、DOCX、XLSX、摘录副本和冷备，tests.test_v4_mcp_client 限本机接口。R17 含旧工作区、资料库、向量检索、解析失败清场及 tests_browser.v4_delegation 纯代办清场|验证外部工具默认不可读取私人资料。在获准独立副本逐类核对权限、来源、冲突、撤回、派生件和保留时限，确认旧备份边界，禁用未授权资料|
|F 管家|11,13,14,15,17,18,19,20,21,22,23,24,25,26,43,50|tests.test_v4_continuation、tests.test_v4_budget、tests.test_v4_offline_receipts、tests.test_v4_mcp_client 核对本机接力、提交期间停止、预算和离线回执，tests_browser.v4_idle --session 测两次唤醒，[面板模式](V4-IDLE.md) 复查空闲请求和账本|核实官方客户端、实际资源与费用归属、停止和未知效果。空闲要覆盖浏览器与受管引擎，跨设备接续另验|
|G 成长|31,32,33,34,35,36,37,38,39,40,50,62|tests_browser.v4_goals 分支与退出，tests.test_v4_retrieval 检索方法选择、草稿消歧及反例，tests.test_v4_clearance 摘录检查与同源独立清场、tests.probe_v4_table_history 旧标签及退役方法重放|核实各主体权限。冻结材料后用未见样本和反例对照，换模型复测，撤回后重放。人工登记与历史继承不能证明自主学习|
|H 升级|21,23,27,41,42,43,44,52,53,54,55,56,57,58,59,60,61,63,64|tests.test_v4_a10 设备摘要、tests_browser.task_core_workbench 分设备读数、tests.test_ship_recovery 回退竞争、tests.test_v4_portability、tests.test_a8_update_recovery_faults、tests.test_task_migration 验证进程互斥、更新门禁和恢复故障，tests.probe_v4_preflight 查映射|复查旧成果、跨主体接续和滚动缺口，逐项复核 47 与 64 项。同一候选实测 Windows、3090、跨设备身份和访问，升级前验证可恢复副本，再单独授权更新、重启和回退|

## 判断顺序

1. 先固定代码提交与目录树、软件及适配器版本、平台、授权范围。测试中代码改变则保留旧证据，标记受影响路径待复验。旧版 287 项通过仍缺旧入口到统一权威的完整等价证明。
2. 在一次性副本验证独占、未知执行阻断、相同请求不重复、冷备重开后任务与原件一致、失败可回到已验证副本。任何一步无证据即停止切换。不能将生产库直接用作测试副本。
3. 依照 [A10 分档条件](E3-WINDOWS-3090-HANDOFF-A10.md) 分开设备、模型、账号费用和签名操作。每条路径记录前置状态、动作、实际结果、反例、恢复后状态与脱敏证据位置，不把凭据、私人内容或完整本机路径写进项目。缺授权时保留未验。
4. 在仓库根目录运行 `python3 -B -m tests.probe_v4_preflight`。它检查每条路径的原要求是否都有对应任务、全部 64 项是否纳入至少一条路径，核对编号、标题、证据交叉引用、模块及旧工作台脚本配对，不能执行实机验收或签发许可。即使全部引用有效，仍需逐项复核 47 项及八条路径的实际结果，切换与发布分别决定。

## 可复开的本机隔离工作台

仅在已获准的独立 Linux 研发副本、同一 Git 提交中使用。确认工作区干净，目录在仓库外，父目录为本人可写的独立实验区。只用获准公开样本和合成数据。首次启动时目标目录必须不存在。

~~~sh
python3 -B -m tests.v4_lab --new ../v4-owner-lab --butler
~~~

在本机浏览器打开终端给出的环回地址。链接含本次会话凭据，不转发、不录屏、不写入交接。可在资料页登记目标，提交差值计算并核对授权，执行后保留待验收状态。可选的 --butler 只开放手动选定的本机差值续领，每小时滚动上限 10 次，额度随账本保留。关闭浏览器不停止任务。需要停发时先停止管家会话，等已派发的工作结束或核实未决状态。可在「核对已停管家会话」中展开「核对本机接力包」，查看当前摘要并下载。文本仅含默认包的 64 位摘要。再到终端按回车退出。以同一版本带 --butler 重开后粘贴摘要核对，账本已变化时应重查原单。摘要不含备份，也不授予执行权限。实验目录会保留，未提交的页面输入和会话草稿不随进程恢复。

~~~sh
python3 -B -m tests.v4_lab --reopen ../v4-owner-lab
~~~

查看验收历史时，有决策的本机差值、计算项目、对话、资料和合成安装任务会在同一账本快照下复核可用原件或清场凭据。原件失配时应拒绝展示通过，合法清场后只保留可验证的历史，查询不返回正文。通用任务只核对账本记录。

重开后使用新链接。核对目标、原任务编号和待验收状态，独立复算后查看验收历史。未加 --butler 时管家入口关闭。开发提交变化、实验标记缺失或权威账本不全会拒绝重开，不得手改标记、覆盖原目录或绕过冷备流程。标记只防误选，不能证明代码或目录可信。模型中心只提供合成流程，未接推理引擎、真实下载、外部账号、硬件采样或升级。

可在仓库根目录用独立测试目录复验。浏览器测试仅读取自身启动的临时进程给出的地址，结束后清除临时实例。

~~~sh
python3 -B -m unittest tests.test_v4_lab
STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_lab
~~~

### 按原件核准实验文档

在独立的 requirements-layout-lab.txt 环境中核实合成样本的类型、内容及 SHA-256。启动或重开时可重复传入 `--trusted-document pdf=小写摘要`，格式可为 pdf、docx、xlsx。摘要必须为原件字节的 64 位小写十六进制值，不要填写路径或实际私人资料。例中 PDF_SHA256 由操作者依据已核准的样本设置。

~~~sh
python3 -B -m tests.v4_lab --reopen ../v4-owner-lab --trusted-document "pdf=$PDF_SHA256"
~~~

许可仅对本次本机进程有效。每份文件仍需在资料页登记、授权、执行并核对后收录。无核准时不能解析，即使同格式的其他文件已有许可。已收录的原件保留在实验目录，撤销解析许可不会撤回原件。只支持受信文本 PDF、简单 DOCX 和可见 XLSX 工作表，解析器无完整系统沙箱。可用安装了 Playwright 的同一布局实验环境执行以下四进程检查。

~~~sh
STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_lab_documents
~~~

### 旧命令连接统一内核（仅隔离实例）

- `python3 -B -m cognitive_os.cli cancel INSTANCE TASK --unified` 仅请求撤销。已派发的工作在核实前仍占用资源。
- `python3 -B -m cognitive_os.cli mark-interrupted INSTANCE TASK --unified --confirm-worker-stopped` 仅限所有者在外部独立核实本次执行确已停止后使用。标准输入为不超过 4096 字节的 JSON 对象，字段限 `attempt`、`session`、`evidence_hash` 和布尔值 `verified_stopped`。使用同一尝试的执行会话标识及真实停止证据的 SHA-256。不得输入账户凭据。无证据时保持待核实，禁止仅凭超时、页面关闭或终端断开确认。
- 两条命令均不创建账本。未带 `--unified` 时保持旧实例语义，拒绝混用。可运行 `python3 -B -m unittest tests.test_task_migration.Cli` 核查正例、错误证据、重复确认与无旧账本回退。

### 队首标签已经存在时的核对

仅限有本机受信桥接器的隔离宿主。批次返回 `already_present` 时保留原任务，核对精确标签、清单摘要、任务指纹和原授权版本。本人同意后调用 `inventory_recovery.authorize_existing` 把未使用的拉取授权替换为只读库存授权。使用返回的新版本显式调用 `inventory_recovery.execute`，仅查询库存，缺失或换版不自动改回下载。派发后状态不明仍先核实停止。重开后通过 `inventory_recovery.review` 独立核对并验收，再根据需要另授推理许可。尾项须重新选取。可用 `python3 -B -m unittest tests.test_a3_ollama_bridge.A3OllamaBridgeTests.test_present_head_explicitly_switches_to_read_only_on_same_task` 在本地回环复查。未接入真实模型中心。

### 旧命令核对统一任务

只在启用本机差值计算的隔离副本执行。选项放在实例路径之前。统一模式标准输入只传一份不超过 4096 字节的 JSON 对象，重复字段会被拒绝。

- `python3 -B -m cognitive_os.cli enqueue --unified INSTANCE PROJECT` 从标准输入读取 request、values、deadline。项目用 cpu_lab 或已登记的项目编号，request 用稳定的 32 位小写十六进制编号。提交只进入待授权。不要追加可执行文件或命令参数。
- 在本机交互终端使用 `python3 -B -m cognitive_os.cli dashboard --unified INSTANCE`，INSTANCE 指已有实验实例的 instance.toml。仅在本人终端展示会话地址，不要分享。也可加 `--open` 直接在本机浏览器打开，不打印地址。复用工作台独占锁与现有任务账本，只开动态环回端口，不启动旧控制台、真实模型、远程访问、管家或设备采样。操作结束后按 Ctrl+C 关闭。
- 在工作台核对原单并授权。执行 `python3 -B -m cognitive_os.cli work-once --unified INSTANCE` 时传入该任务的 task、revision 和 fingerprint。具名项目同时传 project 编号。只执行这一个获准任务，独立验收仍由本人完成。
- 用 `jobs` 查看当前状态。验收后可用 `task-review INSTANCE TASK --unified` 复核决定。Linux 通过 `STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_dashboard` 在一次性实例交替核对两个工作台进程与独立命令行。原有旧实例调用方式保留。统一模式不创建旧账本，不支持通用命令执行。

### 隔离实例按心跳时间恢复

只需要核对一项时，优先使用 task-control 或 taskControl 的 recovery_target，传 task 和 attempt。独立排查后如需中断该尝试，保留返回的四个字段，增加 operation 取 recover_one 和 confirmed 取 true。心跳、阶段或尝试变化时须重新查看。已派发会转为未知并保留资源，未派发会按失败结束。不会重发或解除未知租约。

只在本人核实需要恢复后使用 `python3 -B -m cognitive_os.cli task-control INSTANCE` 或工作台 taskControl。输入字段为 operation 取 recover、confirmed 取 true，以及 stale_before_ns。后者使用已核对的 Unix 纳秒时间十进制字符串，禁止未来值，避免浏览器数值舍入。该操作覆盖整个实例。只处理最后一次心跳严格早于截止线的在途任务。未派发的按未发送失败，已派发的转为未知并保留租约，需另行核对停止证据。省略截止线沿用旧行为，按调用时刻核对全部在途任务，可能影响活跃任务。

### 接力进程核对两份离线记录

仅在隔离实例使用获准的合成材料。复测命令会自行生成临时实例、构造双协议记录、启动独立 Python 进程并在任务取消后复查旧包。无需外部客户端、凭据或费用。

```bash
python3 -B -m unittest tests.test_v4_offline_receipts.CheckpointComparison
```

有既有实验记录时，可从仓库根目录执行以下命令。配置文件、已核对的 40 位开发提交、交接包摘要和清单原始字节摘要分别提供。两项摘要均为 64 位小写十六进制 SHA-256，须与发送方独立留存值核对。同一份未核实输入自行计算的值不能证明来源。

```bash
python3 -B -S -m cognitive_os.task_core.offline_receipts \
  --instance "$LAB_CONFIG" --revision "$REVISION" \
  --package-digest "$PACKAGE_DIGEST" --manifest-digest "$MANIFEST_DIGEST" < "$ARCHIVE"
```

标准输入最多 2 MiB，UTF-8 JSON 对象只含以下五个字段。除 package 直接为原交接包对象外，其余四项均为原始字节的标准 Base64 字符串。请勿提交归档、原文或交接包到仓库。

|字段|含义|
|---|---|
|package|当前 tasks.sqlite3 对应的原交接包，保留 package_digest|
|request|原任务输入，最多 65536 字节|
|codex_raw|固定版本 Codex v2 单条最终答复的逐行通知|
|claude_raw|固定版本 Claude SDK 单次提问的 assistant 与 result 两条记录|
|manifest|单行 JSON，含 task、request_digest、codex、claude。两侧各有不同的 node 和各自的 transcript_digest。Codex 另需 thread_id、turn_id，Claude 另需 session_id、prompt_id、model|

每侧可另带完整 event_refs，Codex 使用 client_turn_id、root_turn_id、item_id，Claude 使用 assistant_uuid、result_uuid。缺少该组时对应回执 event_refs_checked 为 false。格式及样本以 tests/test_v4_offline_receipts.py 为准。

Codex 可在 item/started 后、turn/completed 前带多次 thread/tokenUsage/updated。每次核对同一线程和回合。本地保守子集要求 total 中已有计数不丢失、不下降，totalTokens 严格递增。last 可变小。reported_usage 原样分列最后一次的 last 与 total，多次时另报 usage_observations 次数，不累加、不推算费用。缺失不补零。此顺序约束属于本地筛选，单条官方格式校验不保证跨帧关系。固定 [v2 schema](https://github.com/openai/codex/tree/cfbdbdcc4a6308425c91e70d30fca332f1bdd530/codex-rs/app-server-protocol/schema/json/v2) 的六个通知文件可用 `python3 -B -m tests.probe_v4_codex_schema "$SCHEMA_V2"` 复核四组合成记录。

Claude 限单模型纯文本归档。assistant.message.usage 与 result.usage 分列输入、输出和可选缓存读写，result.modelUsage 仅接受当前模型的完整计数字段，webSearchRequests 必须为零。reported_usage 分为 assistant、result、model，不合并口径，不回显模型、供应方或报价。其他结构不在该离线子集内。可用 `python3 -B -m tests.probe_v4_claude_sdk "$SDK_SRC"` 通过固定官方 Python SDK 的解析器复测。

仅当接力包内的 cpu.difference.v1 已由本人验收，才返回 accepted_difference。工具按同一账本快照重核原始操作数、独立裁决和本地成果，按 receipts 中的 protocol 分别列出两份文本与该成果是否逐字节一致。多一个空格也算不一致。未验收时省略此字段。两份文本相同仍可能同时错误。

已采纳对话原单可另查 accepted_reply_match。仅对获准的合成归档，在本机使用原单的完整输入对象，禁止把对象送往外部。重验原问题、纳入的历史、实际输入摘要与回复回执后，逐端比较回复正文的 UTF-8 字节。结果只说明与本人采纳的文本是否一致，不证明回答正确，也不证明外部实际看到了同一上下文。待验收轮次无此字段。缺少可复核上下文的旧回执不能做此项比较。

退出码 0 仅表示记录可核对。检查 same_text 判断文本是否一致。一致也不代表真实投递或内容正确。delivery_verified 固定为 false，费用未知，无领取或验收权限。核对失败时无标准输出，先用新的账本状态检查任务变更，不自动执行。

### 统一任务冷备恢复演练

在一次性 Linux 研发副本用获准合成样本演练。关闭实验宿主及其他写入进程，检查没有未决执行或清场，再用原有离线工具备份。LAB 指实验根目录，PACKAGE 指仓库及实例以外、尚不存在的新目录。保留上级目录可用空间，演练会在备份旁生成一份等大的临时副本。

```bash
python3 -B -m cognitive_os.instance_archive --offline-research-copy backup "$LAB/workspace" "$PACKAGE"
```

独立保管原输出的 sha256 值，复查时将该值提供为 ANCHOR。不要用待核对副本自算的摘要代替原记录。

```bash
python3 -B -m tests.probe_v4_cold_replay --offline-research-copy "$PACKAGE" "$ANCHOR"
```

工具复用现有恢复、清单比对和原件语义验证，重读临时副本的任务状态、文字和 CSV 版本及撤回数、资料与清场数、可用临时学习摘要数与已停用数、目标及退出数和其他认知记录数。按 document_modes 分别核对长期资料、临时学习和纯代办。owner_refused 是本人拒收数，parser_rejected 是解析器拒绝数，refused_cleared 是两类拒绝中已清场的数量，已计入 cleared。拒绝后清场不产生学习摘要。原包及临时副本均需通过最终核对。正常退出删除临时副本，无激活和服务启动。核对失败返回非零，不能据此放行。只输出汇总，仍须与持有人的预期逐项对照。恢复演练不证明跨机可用、永久擦除、模型许可可继承或真实学习效果。

救援副本可能结构完整却含有未决尝试。核对 `counts.execution` 中的尝试总数、各类停机回执数、未决尝试数与占用租约数。一次尝试可能占用多个资源。`needs_stop_verification` 为真时保持隔离，不能重发、放行升级或直接释放租约。后续副本中的已核实停机不能追溯改变较早的救援副本。即使为假，也要另查待验收任务、授权和设备现况。[成长记录计数](E3-WINDOWS-3090-HANDOFF-A10.md) 见附录 38f。另查 [附录 53j / 58l](E3-WINDOWS-3090-HANDOFF-A10.md) 的满额停用计数。若 counts.growth.reserved_exits 非零，449e0cc 不能恢复该副本，不能用旧副本覆盖当前停用决定。

### 单独核对异常终态、后台任务和会话限额

仅限已获准的离线合成记录。使用独立留存的整个输入原始字节摘要。单个 JSON 对象最多 256 KiB，只有 binding 和 event。不要提交输入或错误正文。

```bash
python3 -B -S -m cognitive_os.task_core.offline_terminal --digest "$DIGEST" < "$TERMINAL"
```

Codex 的 binding 仅含 protocol（codex）、thread_id 和 turn_id。event 只接受固定 v2 的 turn/completed 失败或中断子集，itemsView 为 notLoaded。固定 schema 探针共验 57 条，含 30 条异常。明确区分推理钩子拒绝、策略限制、沙箱错误、回滚失败等九种失败代码，不会据此重试。对 HTTP 连接失败、流连接失败、流断开和重试耗尽四个对象分别校验命名分支。即使 HTTP 为 200，流断开仍不接受文本。支持范围见 tests/test_v4_terminal.py。输出只用于说明本条终态，退出码 0 表示诊断成立。它不验证投递、实际费用、未载入操作、任务完成或停止，不释放租约，也不重试或切换账号。正式文本核对仍拒收这些记录。

Claude 后台任务的单条 system 观察要求 binding 仅含 protocol（claude）、session_id、task_id、event_id，分别核对会话、后台任务和事件 uuid。task_updated 只接收仅含 status 的 patch，支持 pending、running、paused、completed、failed、killed。task_notification 接受 completed、failed、stopped。可选 usage 必须同时提供非负整数 total_tokens、tool_uses、duration_ms。输出 reported_task 保留通知类型与原状态，terminal 仅指该后台任务报告了结束状态。即使没有另一种通知，也可单独核对。缺少事件身份、仅有结果或时间的补丁不在此子集。不会读取 output_file，不回显路径或摘要，不推算主任务费用，不确认实际停止，也不改动账本。

同命令加 `--task-history` 可读最多 256 行 JSONL，总计仍限 256 KiB，每行沿用同样绑定。截取范围从一条 task_started 到首个结束状态或最后一次采样。允许 task_progress（必含 usage）、上述状态补丁和通知。任务、会话、已知工具编号必须一致，事件 uuid 不得重复，结束后追加会被拒绝。按输入顺序列出每次读数，不求和。开始和进度没有显式 status，输出 null。独立摘要绑定整份记录，不能证明事件无遗漏、时序真实或进程仍在运行。

Claude 结果事件的 binding 仅含 protocol（claude）、session_id、prompt_id、result_uuid。event 为单条 SDK result，核对唯一用户消息和结果编号。异常识别范围包括 aborted_streaming、aborted_tools、max_turns、无终止原因与 HTTP 错误码的 error_max_budget_usd、api_error（可缺少 HTTP 状态）和带 4xx/5xx 状态的错误。即便 subtype 为 success，is_error 为真时仍按错误处理。固定 SDK 探针通过消息解析器验证七条合成异常样本和一条工具延后样本的字段，不代表真实 CLI 的全部输出形式。结果事件不能单独证明使用了哪个模型。另支持 deferred_tool_use 的严格子集，要求原工具调用具备编号、名称与对象参数，外层 success、无错误、无结果和终止原因。只报告 deferred，不显示工具与入参，也不执行、恢复或视作停止证明。

Claude 的 rate_limit_event 另用 protocol（claude）、session_id、event_id 绑定会话及 uuid，不能带提示编号或结果编号。使用上方同一离线命令。输出 status 为 observation，category 为 session_rate_limit。reported_limit 只显示通知中提供的状态、窗口、使用比例、重置时间与超额状态和重置时间，不回显自由文本。三种状态 allowed、allowed_warning、rejected 均不授予执行或超额付费权限，也不证明具体任务的提交、停止或剩余额度。仅接受单条有独立摘要的观察，不将其混入成功结果。

两端预算终止统一标记 budget_or_usage_limit。limit_code 保留指定的六种 Codex 限额代码之一或 Claude 查询预算终止类型。只提示核查原有授权和额度，实际扣费未知，不能据此恢复派发。

## 资料目录与检索的内存复核

运行 `python3 -B -m tests.probe_v4_document_listing`，在隔离临时库登记并验收 12 份合成 TXT，共 1536 单元。对同一读取函数分别使用全量列表和逐份验证，先核对输出相等，再比较 Python 分配峰值。两种模式都读完整库。另以 `tests.test_v4_sources` 核对最后一份损坏时，即使已取足首条，摘要、分页和限量搜索均拒绝返回。此项不衡量 RSS、空闲开销、并发吞吐或真实硬件。
