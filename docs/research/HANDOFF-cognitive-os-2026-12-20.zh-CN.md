# Cognitive OS · GPT 接手入口（2026-12-20 JST）

**2026-12-21 用户最新决定：公共通用难点继续由本会话开发，暂不交给私人 GPT。** 新的[公共后续开发入口](advanced-public-capabilities-2026-12-21.md)记录复杂版式、模型可靠性、持久知识索引、长程代理的实际代码与实验；以 PR #6 最新精确提交及 CI 为准。私人本地实装仍独立，但不能把可在合成公共环境推进的难点误列为仅私人可做。

面向下一位接手的 GPT/Codex。不是产品宣传或生产许可。先读取本文件和 PR #6 最后验收评论，再核对实际分支 SHA、CI 和工作树。若已有后续提交，以最新可验证代码和记录为准；不要依赖聊天摘要推定未验证的能力已经完成。

## 1. 用户目标 / 协作原则

- 私人项目 chenzihuan67/cognitive-os。长期愿景：从可靠处理文件的小型私人 AI 出发，逐步发展为可更换部件、扩展感知、知识和执行能力的长期智能代理（“小木板→特修斯之船→诺亚方舟”）。不要让现阶段单一框架锁死未来。
- 2026-12-20 用户明确授权持续开发和研究、深入现有开源源码、尽量复用、实际集成和全面验收；全程记录个人 GitHub，供用户的私人 GPT 接手并继续推进整个项目。本账号不负责进入用户私人电脑、真实文件、凭证或 AI 实例；真实本地实施由用户授权的私人 GPT 接续。无需用户重新提供目前的技术背景。继承既有用户约束，不因阶段成果要求再次发送“继续”，仅在缺权限、确需本人现场、不可逆风险、重大方向决策或平台硬限制时暂停。不假称后台继续运行。
- 这是个人项目；不扩大到公司、真实私人数据、宿主设备、付费服务或线上环境。保留现有功能、权限、证据和可退出路径。操作前核对最新 head/PR，避免两个对话并行写入，用 expected SHA 推进，不强推。
- 独立候选而非默认替换；不合并 main 或 PR #5，不迁移真实实例；不移植整个 Hermes/OpenClaw 宿主或继承其权限。不让 AI 自己批准写入或外部动作。无实际私人数据/凭证/账号/个人硬件使用。

## 2. 继续开发的唯一基线与证据索引

| 项目 | 确切位置 |
|---|---|
| GitHub | https://github.com/chenzihuan67/cognitive-os |
| 独立候选 | [PR #6](https://github.com/chenzihuan67/cognitive-os/pull/6)，base work/cognitive-butler，head work/oss-adoption-20261220，draft |
| 产品父基线 | ef28763a90ad20f9010d6bf2ab16f32424b80f45，原 279 项回归，不误用较早 21bc154 |
| 两种真实 SDK | 0d352d9、6042909；[PydanticAI](oss-adoption-2026-12-20.md)、[Agents SDK](oss-adoption-agents-sdk-2026-12-20.md) |
| 本地模型/最小能力表面 | 0a499a9、fcab590ce9550818af4ad8a4385433ade7a94a24；[真实模型实验和失败](oss-local-model-2026-12-20.md)、docs/evidence/oss/ |
| 实际文件检索 | 6d199dd9d4b38815a09eb13fbcf610747569d810；[文件源码与对照](file-candidate-2026-12-20.md)、docs/evidence/files/ |
| 实际持久任务 | 59e3aa2a904ef620b452173df10ec1c101204281，tree 33e9e42a6869661d3d02ab7b2007c07f110ca748；[工作流源码与复现](file-workflow-2026-12-20.md)、docs/evidence/workflow/ |
| 原有 Butler 设计与证据 | [continuation](butler-continuation-2026-12-19.md)、[protocol](butler-protocol-qualification-2026-12-19.md)、[lesson](butler-lesson-evidence-2026-12-19.md)、[re-proposal](butler-reproposal-2026-12-19.md) |

每轮 commit 与验收细节在 PR #6 最后评论。文件代码固定 commit 6d199dd：远端 CI [SDK 4/4](https://github.com/chenzihuan67/cognitive-os/actions/runs/50624089775)、[文件 2/2](https://github.com/chenzihuan67/cognitive-os/actions/runs/50624089853)；文件 Windows 319 pass/7 skip，Linux 318 pass/8 skip，零失败。工作流代码固定 commit 59e3aa2：本地 336 项，workflow lab 321 pass/15 skip、file+SDK 320 pass/16 skip、Pydantic 315 pass/21 skip，零失败；专用 10/10。远端 [SDK](https://github.com/chenzihuan67/cognitive-os/actions/runs/50625126904)、[文件](https://github.com/chenzihuan67/cognitive-os/actions/runs/50625127031)、[工作流](https://github.com/chenzihuan67/cognitive-os/actions/runs/50625126964) 共八组合；该 SHA 实际 7/8 通过，Windows 专用工作流在锁测试清理临时目录时发生 WinError 32：测试连接事务退出但未 close；已在本接手提交改成 contextlib.closing + transaction context，未跳过测试，需新 head 重新通过。以 Actions 和 PR 最终评论为准。若仅新增文档，也要核对新 head 而非假定旧 SHA 的 CI 等同新 SHA。

## 3. 已完成、实测失败及边界

**已完成且合成验收：** 保留原 owner/broker/ledger，PydanticAI 2.83.0、OpenAI Agents SDK 0.28.0 实际工具循环、同一 oracle 对照，MCP stdio/loopback；pypdf 6.21.4、python-docx 1.2.0、openpyxl 3.1.5、defusedxml 0.7.1、SQLite FTS5 实际解析检索。直接/FTS5/SDK 三方 10/10 证据一致；CSV/XLSX 唯一 row key × column 查值，不依赖 LLM，不计算公式或访问隐藏 sheet。只允许 owner 选中的 occurrence 和前两个只读工具；withdraw 后拒绝下一次查询。LangGraph 1.3.5 + checkpoint 4.4.1 + SQLite saver 3.2.0 精确源码七文件与安装包字节一致，实际 checkpoint、同步写盘、中断、复核绑定、错绑定和撤回拒绝。13 独立进程中硬退出 77 后从 cursor 1 恢复到 3 条、明确复核；Vault 在撤回之前字节 hash 不变，checkpoint 不含源文本 canary。Checkpoint 是进度而非授权；reviewed/rejected 不代表执行效果。每一模块可卸除。

**实测但未达到模型产品质量门：** llama.cpp b13541 + Qwen3-0.6B-Q8_0 官方制品验 hash，真实 CPU 4 threads、0 GPU、合成题，九工具两个 SDK 各 5/8；384 token 改善重放未修复动态 ID 失败；短参数 facade 改善特定动态/重放。文件模型自动工具 0/10、显式工具证据 4/10 严格答 0/10、预取短值 8/10 严格、新提示 7/10，新四题 holdout 3/4 严格且一个错误答案通过字面 gate。54 场真实 file completion，Vault DB 无改变。证据命中不等于语义正确，模型自述不能当事实或批准。确定性 direct 保留默认，模型仍为可选候选。

**研究但未接入：** Hermes Agent、OpenClaw 精确源码/许可已记录，学习 MCP 生命周期、工具快照、Windows Job Object 等；不宣称完整宿主集成或拥有其安全边界。OCR、向量语义检索、通用长期记忆索引、主动规划、真实文件执行、真实设备/GPU、长期真数据耐久、OS 安全皆未验收。

**宿主隔离实测限制：** unshare --user --map-root-user --net true 返回 0。已装 Bubblewrap 0.12.0，尝试 --unshare-all、最小只读 Python/代码挂载、临时目录、无继承环境跑真实工作流，在 NETLINK_ROUTE socket 阶段 Operation not permitted、exit 1，未进入实际工作流；随后以标准 unshare 用户/网络 namespace 配合 Bubblewrap 独立其它 namespace（无需它配置 loopback），完整 13 进程工作流与四个独立边界 canary 均实际通过；见 [可复现实验](experiments/workflow_linux_isolation_probe.py) 和 [证据](../evidence/workflow/linux-isolation-probe.json)。该探针无模型、无真实私人内容、不声明全 OS 或生产隔离通过，不禁用/越过现有宿主保护。Python audit、parser 子进程和能力路由不等于 OS ACL；Windows parser 没有等价的硬 CPU/内存限额。需要合规的实际隔离宿主继续资格验收。未读取宿主真实私密文件。

## 4. 下一位 GPT 的实际执行顺序

1. **恢复核验**：取得 PR #6 最新 head、最后验收评论及 Actions；确认产品基线和 main 无变动、不存在其他写入者；隔离 venv，按各研究文档 pinned requirements 安装并 pip check，先全回归再改代码。原 279 项已增至 336 项，明确 pass/skip/fail。不要启动真实实例。
2. **OS 执行隔离**：优先复用成熟宿主机制，Windows Job Object/restricted token、Linux namespace/容器按环境真实可用决定；同一合成 oracle 实测可见路径、不可见 canary、网络、CPU/内存、子进程清理和撤回。真实 OS 验收不用 mock 冒充，不绕过保护；通过后才考虑真实个人文件。当前 Linux 标准 namespace + bwrap 合成探针已通过；下一步扩大实际负例、限制资源并复测 Windows/真实隔离环境。
3. **记忆/知识**：先研究现有 cognitive_os/knowledge.py（原始 source、append-only claim revision，kind/status/evidence/owner_revision）、Vault/history、lesson_evidence.py 和开源 source-index/memory 实现。最小下一候选：owner-reviewed、source/occurrence 显式绑定、可撤回的只读知识投影，区分事实/推断/意见，继续复用索引，不重复建立权威数据库，不发全部聊天给外部向量 API，不让模型自述升格为事实。专项测旧版、撤回、冲突、错身份、重启和无副作用。
4. **可替换模型**：同一合成 oracle、独立 holdout、相同资源预算，真实做合适小模型阶梯；保留 CPU fallback，不择最好一次宣称通过。记录精确上游 rev、许可、制品 hashes、实际 tokens、延迟和失误。实际 Windows/GPU 推理需要可用独立宿主，不能靠 Linux CPU 冒充。先自动化全部可做测试，确实必须本人操作才要求。
5. **长期代办**：持久 graph 只读；任何 write/effect 必须走既有 owner/broker/ledger，另做授权绑定、幂等、unknown receipt、断电重放实验，未经效应原子性/撤权/ACL 证明不升级 graph 或模型为默认 authority，永远保留 direct 路径和可拆卸配置。
6. **持续记录**：在独立分支每个真实增量提交；文档包含原/新 SHA、上游 source/version/LICENSE、复用/放弃取舍、安装复现、实际失败、验收数/skip 原因、CI 链接、权限及生产边界；PR 记录最新接续位置，更新本入口或后续接续文件。失败也保留证据，不能用研究数量或待办冒充完成。继续到真实阻塞，不让用户重复提供本文件载明背景或重复说继续。

## 5. 最短复现

分别独立 venv，不混装互斥 SDK。第一套：
```sh
python -m pip install -r requirements-file-agent-lab.txt
python -m pip check
python -m unittest discover -s tests -v
python -m cognitive_os.butler qualify-file-agent
```
另一套：
```sh
python -m pip install -r requirements-workflow-lab.txt
python -m pip check
python -m unittest discover -s tests -v
python docs/research/experiments/file_workflow_probe.py
```

真实 CPU 模型的官方制品 hashes / 复现参数见 [模型研究](oss-local-model-2026-12-20.md) 和 [文件研究](file-candidate-2026-12-20.md)；禁止提交权重、凭证、真人数据、私人文件或测试机绝对路径。全部为一次性合成测试，不证明商业化或真实实例验收。下一位 GPT 从第 4 节继续。

## 追加接续：来源绑定记忆与进程资源（2026-12-20 JST）

在 0a3f9b7 已全绿基线之后，新增 [来源绑定知识/实际 SDK/宿主资源研究](file-memory-2026-12-20.md)（精确提交与最新 CI 看 PR #6 最终评论）。继续复用既有知识修订表、Vault、LangGraph、SQLite FTS5 和真实 Agents SDK。深化了 Mem0、Graphiti 源码比较，没有把整套外部向量/图服务或自动模型写入搬进本项目。实际实现：由 owner 显式选择已复核的 hit、绑定最新修订和分类、保存引用不复制原文、受限检索、CAS 并发、撤回与纠正、误删尾部撤回则拒绝、来源撤回后拒绝；模型只读一项 search_memory 工具，仅允许固定选中 entry:revision。合成对照 6/6，Linux 额外实际 prlimit 单进程 CPU/虚拟内存/文件大小/FD 限制及取消后观察到的子进程管道关闭；没有 cgroup aggregate 保证或实际 Windows Job Object 证明。全量集合 350 项。0.6B 的新实验 30 次真实生成，自动/强制工具均 0/6；最佳宿主预取任务专用提示仅 2/6，不能作为可靠推理模型；确定性引用和分类保留权威。不进入真实实例。下一步优先 Windows 资源、聚合隔离、较强公开模型阶梯与同一独立 holdout，再做更加丰富的知识语义。项目技术继续在此账号开发，私人运行细节仍由获得授权的私人 GPT 处理。

## 追加接续：固定资源档位与 Windows（2026-12-20 JST）

用户明确软件持续发展但数年不依赖硬件升级。通用目标档位是 24 GiB 显存 / 32 GiB 系统内存，不发布实际私人设备资料或模型/服务。见 [固定资源 envelope 与 Windows 原生候选](fixed-resource-envelope-2026-12-20.md)。已接入现有只读库存探针和 Butler 单一 reservation 的 advisory 预检、准确负载绑定、动态余量、历史完整多次峰值、CPU fallback、未知/过期/占用/压力拒绝；不会启动模型、授予权限或驱逐资源。预设余量 8 GiB RAM、3 GiB GPU、20% 峰值安全增量是待实测参数。明确定量/上下文阶梯、真实设备/模型私下验收协议，云端不能代替 CUDA 现场验收。Windows 解析器使用原生 Job Object 限制单解析进程、commit、CPU 并验证限制；没有 ACL/网络隔离或并发树总预算资格。上一提交 ace7fed 实际 CI 9/10：Windows 完整 350 单测成功，CLI 因 asyncio 内部 wakeup socket 在 audit guard 后建立而失败；本轮先初始化 event loop，再装永久 guard，并实际探测后续 loopback connect/DNS 拒绝，然后执行 SDK 六例。最新远端完整验收情况以 PR #6 最后评论和 Actions 为准。未修改真实实例、不合并原分支。继续方向：更强公开小模型、资源实测与语义 holdout；完善 CPU/GPU 真实高水位和可撤销独立任务生命周期；任意 write/effect 仍走既有 owner/broker/ledger。不要再次向用户索取已明确的硬件约束；真实私人模型/GPU 实测只在已获授权的本地执行环境。

### 已验证固定资源基线及新增回收研究

`a990c230a08574885eec464c26b6c7ea9c417951` 实际 10/10 CI 全绿，361 项；五组 Windows 原生 Job Object 权限限制和原生 RAM 探针通过、Windows/Linux 真实 SDK memory CLI 六例以及 connect/DNS 禁止通过。见 PR #6 2026-12-20 验收评论。
[进一步 Ollama 真实源码、llama.cpp 资源回收与公开模型阶梯](resource-recovery-and-public-model-ladder-2026-12-20.md)：复用原 engine/owner reservation，新增独立、稳定、签名 delta 回收证据的 advisory，不自动卸载、授予 release 或降低上下文。实际公开 0.6B CPU 资源 profile 三次×两长度，1.7B 公开制品权重实际校验、六例同方案 strict 3/6，仍非合格可靠模型。确认独立本地 GPU/实际私人模型 profile 留给获授权私人本地 GPT，公开仅通用档位、合成证据。新增文档的后续实际结果、最新 SHA、CI 以 PR #6 最后评论为准。

### Dashboard 偶发状态读取故障（需保留失败证据）

`816a41926e8fe7ff620903bb954e989a4a525fc8` 本地三套完整 365 项回归均通过，公开 1.7B 自动/强制工具十二例及上下文估算四例已在 PR #6 评论完整记录。远端 Windows combined job [156227708039](https://github.com/chenzihuan67/cognitive-os/actions/runs/50630413080/job/156227708039) 原有 Dashboard 状态轮询在启动已批准的 smoke 任务后非 JSON，盲目 json.loads 导致 JSONDecodeError；原日志没有状态和异常类别，不能断定根因。旧 SHA 保留失败及复跑记录。修正限定 read-only status snapshot：仅明确 SQLite BUSY/LOCKED（扩展错误码也归一）和 Windows sharing/lock error 32/33 有界三次只读尝试；其他失败不重试。状态读取失败返回 HTTP 503 结构化 JSON，区分可重试和永久，不输出私人路径、配置、原错误；避免客户端断开时重复发送响应。未重跑、隐式批准或修改 POST/worker。实际 HTTP 故障注入覆盖 transient -> success、持续 transient 503、永久 I/O 和无效配置拒绝、不泄漏。原轮询仅在确切 retryable 情况下在原期限内继续，否则明确失败，仍须观测成功状态和实际产物。完整 CI 及最新 SHA 见 PR #6 最终评论；不将修正等同于已证明原异常类型。

### 固定空间、流式检索与 SDK 第三路径（2026-12-21 JST）

在已验收的 `da793a6a9d9764eddb1728739c42dc1e6c1c283a` 后，继续 [固定硬件下资产及流式文本](fixed-storage-and-streaming-2026-12-21.md)：实际 restic/ripgrep 精确源码比较，复用现有 SQLite、SHA-256、Vault、SDK；模型资产按内容校验免二次暂存、磁盘余量拒绝、UI 显示逻辑暂存与复用；独立 owner-selected TXT 流式只读 64 MiB/文件、128 MiB/批，完整 hash、最多 5 证据，默认普通 Agent/文件/工作流不扩权。实际合成 64 MiB 重导三次，暂存从 192 MiB 到 0；增加重校验读，重复耗时不宣称更快。8,380,416 bytes 8192 行流式实际验收，Python tracemalloc 43,203 bytes（非 RSS），旧入口拒绝，新入口直接/SDK 一致。最后 CI/最新 SHA 看 PR #6 验收评论。继续保留原始数据、未合并产品和 main、真实设备及私有运行配置不出本地。

### 实际多语语义记忆候选（2026-12-21 JST）

`134ba1f6bca46e230f142077d9914f7c26eeb509` 固定空间/流式检索已过 10/10 Windows/Linux CI。继续 [FastEmbed/ONNX CPU 语义候选](semantic-memory-cpu-2026-12-21.md)：真实公开多语量化制品、全部 hash 固定；2 CPU 线程、384 维、8 条显式已审阅来源，0 GPU；两次校验来源、纯临时 top 3 排序、不写数据库、不自动应用、不启用代理权限。独立合成中英日 14/14 top1 与近邻混淆 9/12 top1、10/12 top3；10/10 矛盾/不相关问题仍产生候选，错误精确时间高相似度，完整负面结果保留。Linux 全进程约 974 MiB 峰值 RSS、单 rank 含来源重验中位约 0.21–0.22 s，非真实设备/全局资源预算。不能把语义相似度当 truth/置信度，原精确引用及表格独立查值不变。新增可选 pinned requirements、真实 CLI、本地公开制品显式下载及 Windows/Linux CPU CI；最后实际结果及 SHA 查看 PR #6。真实用户设备/私人配置/GPU 不出本地。

### CPU OCR 图像文件候选（2026-12-21 JST）

语义版本 `0f9f0515b9308aaeeb454550be13d75f1c8f00d1` 已通过实际 12/12 CI；专门的 Windows/Linux 公开模型 CPU 测试复现相同正确/错误计数，Windows 约 896 MiB 全进程峰值工作集，原始 CI 合成 JSON 已补存，见 [语义报告](semantic-memory-cpu-2026-12-21.md)。继续 [Tesseract 原生图像 OCR](raster-ocr-cpu-2026-12-21.md)：真实 tesserocr 2.13.0 / Pillow 13.0.0、Tesseract 5.5.4、公开 eng/jpn/chi_sim 语言档案逐个 hash，进现有 Windows Job Object / Linux worker 资源模式，不启动外部引擎或占 GPU。显式选择 Vault PNG/JPEG，4 MiB / 800 万像素，只读返回候选文字、像素框/引擎置信度和原文件/清单摘要，非核实原文，默认解析、语义权威不变。实际合成清晰图像 3/3 去除空格后正确（仅英文 raw exact）；严重模糊 3/3 未恢复，保留空结果失败证据。Linux 实际 0.24–0.36 s/页，waited child RSS 高水 ~78 MiB（实验环境）。实际 OCR Windows/Linux CI、最新 SHA、下一步由 PR #6 交接。尚未接入扫描 PDF 光栅化、复杂版式、真实本地资源/模型，不发布任何私人配置。

### 扫描 PDF 指定页与本地实装接手（2026-12-21 JST）

`99b07e1f0c7c4fa5d14502ec8c9098c068c72eee` 的真实 native OCR Windows/Linux 作业均成功，原始两平台 OCR 合成结果补入 git。继续真实复用 PDFium/pypdfium2 5.15.2（精确 tag a618c90），同一受限 worker 渲染显式 PDF 页，不启动外部转换程序，不自动整份处理。4 MiB 文件 / 32 页目录上限 / 800 万像素 / 默认 scale 2；空密码加密也拒绝，bbox 是栅格像素，不是 PDF 点或核实原文。真实三页无文本层 PDF 3/3 规范化测试通过、CJK 空格保留，7 个无效/超限/受保护 PDF 请求拒绝、撤回后拒绝、实际 CLI。详见 OCR 报告，最新 exact SHA/CI 看 PR #6。[私人本地 GPT 实装验收步骤](LOCAL-ACCEPTANCE-GPT-2026-12-21.zh-CN.md) 已建立：本云端无 NVIDIA，Landlock ABI 版本探针 ENOSYS，Windows Job Object 不等于完整 ACL/网络隔离；不得假验收。技术进度公开、真实私人数据/模型/配置不公开。主分支/产品不自动合并，实际私有设备和模型验收由私人本地 GPT 执行。

## 追加接续：文档进程传输与 Linux syscall（2026-12-21 JST）

在 2e96188 的 395 项/14 CI jobs 基线完成真实 CPython transport 与 libseccomp 原始源码研究及实际集成，见 [进程边界](worker-process-boundary-2026-12-21.md)。解析/OCR 共用有界输入/输出/诊断、deadline、退出清理。32 MiB 合成 stdout 的实际父 Python 堆峰值由 67,236,480 B 降至 2,211,993 B，拒绝而非截断后误接受。Linux native libseccomp 在读取文档前 fail-closed 加载 actual filter，11 个 native 差分 check 通过；新/已有线程均受限，三语/扫描 PDF 真实引擎仍通过。Windows Job 保持原资格，Windows 网络/ACL 不因 Linux 通过而升级。Linux 合成外部文件仍可读，不得声称 hostile-document 或全 OS sandbox。基础集合 407 项；具体通过/跳过、精确 SHA/CI 以 PR #6 最新验收为准。

## 追加接续：可恢复多页 OCR（2026-12-21 JST）

[PDF 持久任务候选](durable-pdf-ocr-2026-12-21.md)：复用 Vault 精确来源、已有 native worker、SQLite 事务与单页 validator，owner 明确选择最多 32 页；按页单写者 lease/commit、progress、重复 plan reuse、after-withdrawal 显式 discard。实际 scanned 三页在 native OCR 后 commit 前 exit 77 / commit 后 exit 78，恢复 cursor 0/1，仅续跑 2/3，三页 direct differential 完全一致；32 页真实上限压力全部提交，32 distinct receipts/32 progress，合成 Linux 7.283 s、DB 65,536 B，Vault hash 不变。候选不等于真值；持久 derivative 在私人 lab，不上传原文/清单/路径；撤回后读/运行拒绝，清理需显式 discard。完整 CI 精确 SHA 与日志在 PR #6 最新评论。不得自动启动真实项目或合并 main。

## 追加接续：Windows AppContainer 原生资格探针（2026-12-21 JST）

真实 Microsoft SandboxSecurityTools commit 8102bfc8dc3e244ec08e8204bd7d989e26a016e4 源码研究，见 [AppContainer qualification](windows-appcontainer-qualification-2026-12-21.md)。不直接运行 upstream 写 HKCU 的 CLI，使用其采用的原生 security capabilities + Job 路径做独立合成 Windows hosted runner probe，no capability、无继承环境/句柄、可读/拒绝 ACL、loopback、job child denial、profile/scratch cleanup。仅在实际 CI 成功后算 native synthetic 机制资格，**不等于生产解析器已经在 AppContainer 中**。实际结果、失败和接续以 PR #6 最新评论为准；私人本地 ACL/文件/GPU 仍由有权限的私人 GPT 验收。
