# A10 独立验收与 Windows / RTX 3090 实机交接手册（E3）

基线分支：`dev/unified-task-core-20270101-t0b`（研究基线 `912afec1728c262d11d875e6127d957103fffc4e`）。  
证据分级严格区分：`E1`（单元/合成）、`E2`（隔离真实应用与 Linux Chromium）、`E3`（所有者实机 Windows + RTX 3090 + 真实账号/模型/跨设备）。**E1/E2 绝不替代 E3。**

## 1. 八条日常产品路径当前证据边界（对照 `PRODUCT-JOURNEY-ACCEPTANCE.zh-CN.md`）

| 路径 | 累计需求 | 当前已验证（E1/E2） | 仍须实机完成（E3） |
|---|---|---|---|
| A 首次打开与任务中心 | 05,15,16,32–34,45,47 | `tests_browser.unified_workspace` + `tests_browser.task_core_workbench`（1280/820/390 无溢出、空态、置灰未来房间） | Windows 原生浏览器、真实 Mac/iPad 触屏可发现性 |
| B 对话与模型选择 | 15,19–22,24,34,36 | `tests_browser.unified_chat` + `tests.test_a3_ollama_bridge`（环回协议与摘要 pin） | 真实 RTX 3090 + 多模型安装/切换/显存不足留草稿 |
| C 模型下载与干净恢复 | 20,21,24,29,30,35–37 | `tests.test_task_install_writes` + `tests.test_a3_ollama_bridge` + `tests_browser.download_queue_interaction` | 真实 Ollama 五模型队列、真实断网中断、核实停机与清理 |
| D 创作、解析与成果库 | 05,15,16,19,26,32–34 | `tests.test_task_writes` + `tests.test_a9_research_domain`（`docs/architecture.md` 隔离解析） | 真实 SDXL/ComfyUI 图像、实机文档导出 |
| E 私人资产与冷备 | 06–10,17,18,41 | `tests.test_instance_archive` + `tests.test_a8_update_recovery_faults` | 实机私人文档迁移、Windows 文件锁与冷备还原 |
| F 多节点、MCP 与接力 | 18,23,25,27–31 | `tests.test_a4_nodes_acp` + `tests.test_a5_handoff` + `tests.test_task_mcp` | 真实原生 Codex/Antigravity 节点、私有 Secure MCP Tunnel、跨账号实机接力 |
| G 学习与持续成长 | 01–04,09,11–14,17 | 保留既有研究与独立失败案例，不假接入 | 真实模型长期未见样本对照与清场边界 |
| H 性能、升级与回退 | 01,02,24–26,29,38–46 | `tests.test_ship_studio_hold` + `tests.test_a8_update_recovery_faults` + [R11 隔离回归](V4-R11.md) 与 tests.test_ship_recovery 回退竞争 | 真实 3090 `nvidia-smi` 功耗/吞吐采样、Windows 签名更新与回退 |

## 2. Windows / RTX 3090 分权限验收条件

**当前无实机执行授权。** 以下供未来单独授权后核对。先核对 [HANDOFF](../../HANDOFF.md)、开发提交、前任停止和协调锁。工程写入须从 RELEASED 按 CAS 认领并回读。设备、实例、模型存储、许可、风险和停止条件均需在当次授权内。只用全新隔离临时实例与获准公开样本。禁止触碰生产或旧私人实例。

### 第一档（隔离临时文件与只读硬件查询）

Windows 10/11、Node 22 或相容版本、RTX 3090 驱动和 nvidia-smi。Python 3.12 可用于隔离测试。Windows 集成工作室更新要求管理进程使用 Python 3.13 或更高版本，见 ship_update.needs_newer_windows_python。版本不足时保留当前选择，不尝试切换。记录实际版本、提交、退出码、失败及跳过，保留脱敏证据。

~~~powershell
python -B -m tests.probe_v4_a10
python -B -m unittest -v tests.test_v4_a10 tests.test_v4_portability tests.test_inventory tests.test_task_migration.Cli.test_simultaneous_initialization_chooses_one_authority tests.test_studio_launch tests.test_task_core tests.test_t1b_isolated_verification tests.test_a8_update_recovery_faults
~~~

无参数预检只回报平台和当前解释器版本，不打开实例或调用硬件工具。另获硬件查询授权后，在可信环境执行下列命令。先核对本地 nvidia-smi 的来源，不把含本机路径的完整 inventory 输出放入项目。

~~~powershell
python -B -m tests.probe_v4_a10 --probe-nvidia
~~~

仅列出符合 RTX 3090 名称的设备序号、标准型号、驱动版本、总显存、空闲显存和温度。未找到目标或采样失败时退出码为 1。存在匹配设备仍可能缺字段，null 记未知。多卡逐一核实，需独立确认引擎实际使用的设备。version_only 只表示当前解释器通过版本条件，不能替代管理进程版本核对。退出码 0 不代表实机通过，输出始终保留 E3 未验。

Windows 控制台用例须实际运行。在含中文及空格目录中通过 msvcrt.locking 只允许一个任务权威建库。锁持有进程退出后同一内核能重开，旧队列不能共存，冷备恢复后能读到原工作流。Linux spawn 仅为排练。硬件查询需实际核对 RTX 3090 型号、显存与温度，缺测值写未知。模拟 CSV 仅验证解析。

#### 57c / 58n · R32 七项 Windows 跳过逐项复核

先在开发副本运行 `python -B -m tests.probe_v4_a10 --windows-plan`。只列出六个测试标识和单独的发布环境专属项，不执行测试、不查询硬件。当前接力禁止操作真实 Windows。以下命令仅供未来获得对应授权的隔离 Windows 验收使用。按组核对条件，独立保存每次的提交号、输出和退出码。

|范围|独立命令|执行条件|
|---|---|---|
|路径、托管只读入口、临时控制台| `python -B -m tests.probe_v4_a10 --windows-check entry` |允许临时目录、命令解释器与控制台。大小写敏感目录可能跳过路径测试。|
|DPAPI| `python -B -m tests.probe_v4_a10 --windows-check protection` |仅系统保护接口与测试常量，不读真实凭据。|
|Windows Job Object| `python -B -m tests.probe_v4_a10 --windows-check jobs` |单独允许在隔离进程验证内存、创建子进程与 CPU 上限，勿在生产机运行。|

只有单组全部实际通过才返回 0。非 Windows、缺失、跳过和失败分别看 not_run、unavailable、skipped 和 failed。没有结果或进程异常中断一律记未核实。只归档脱敏状态，逐组通过也不代表 E3。

第七项 `tests.test_ship.ShipTests.test_native_offline_preparation_stops_before_connector` 仅限原有专用发布验收环境，还涉及下载锁定依赖。此工具不执行它。保留阻塞，禁止通过改环境变量、触发发布或新增 CI 补数。

### 第二档（本机 Ollama 与 RTX 3090，当前阻塞）

1. 新实例目录不能证明模型存储独占。先核实专用引擎、模型目录、环回端口、远端来源、标签、预期清单摘要、容量和网络授权。共享存储或存在同名未核对版本时停止。以下是待验结果，尚无一键执行链。
2. [07a 桥接代码](../../cognitive_os/task_core/ollama_bridge.py) 使用 [GET /api/tags](https://docs.ollama.com/api/tags) 核验本地精确标签。拉取前允许不存在，成功后必须唯一且摘要相符。推理前后均核验，重复、别名冲突、远端模型或错版不采信。两次读数不能证明期间未换版。另需核对实际加载、卸载与显存。
3. 仅在明确授权的隔离故障试验中，检查发送后失联进入 unknown，保留 gpu:0、engine:ollama 和 installer:0，升级检查返回 unresolved_tasks。对照原任务、尝试、会话、引擎和外部停机证据。只有所有者确认停止后才可按 [task-control](../../cognitive_os/task_core/control.py) 的 confirm_stopped 契约解除保护。进度 100%、超时与客户端退出均不证明引擎已停。
4. **停止证明不授权删除。** delete_stopped_model 还要求可信宿主在整个操作期间持有绑定本次尝试的 exclusive_store，排除预存、共享和引用中的资产。当前默认没有此提供方，缺证时禁止清理或自动重拉，保留证据。合成安装目录的清理不能替代该证明。
   - 05m / 58o 隔离演练用 `python -B -m unittest tests.test_a3_ollama_bridge -k veto -k cleanup_inventory_must -k new_reference`。单独登记库存、已有模型复核、常见默认标签及限定名称、对旧尝试的恢复引用都可能阻止清理。核对期间新增有效引用也须停下。账本只存摘要，无法枚举任意名称变体或外部程序的引用，宿主仍须独立证明独占。
   - 统一桥将请求意图先写入账本。只在独占范围内对同一次尝试发送一次删除并复读标签。失联、回执不完整或标签仍在时，保持升级和 GPU 保护。
   - 宿主独立核实清理已停止后，在同一独占存储契约下用 `reconcile_cleanup` 只读核对原任务、尝试、标签及版本。核对后记录标签已不在或原版本仍在，后者不得记作清理成功。驻留查询前后两次库存须一致。标签重现、消失、同摘要别名、重复或换版冲突仍阻塞。此路径未接真实独占提供方。
5. 真实拉取、独立验收、许可、推理和退出需分别取证。A3 适配器返回 review 不会自动登记为工作台可用模型，07d 已用合成回环服务验证独立的临时许可。实机宿主的授权入口与撤销操作仍未验。GPU 互斥仅覆盖同一内核登记的使用方，外部进程需独立观测。

#### 07r / 58m 旧版固定来源推理回执

开发分支离线复验可运行 `python3 -B -m unittest tests.test_remote_official_setup.OfficialSetupFiles.test_real_receipt_requires_completed_exact_answer_and_gpu`。该测试替换引擎、显卡和驻留查询，不安装软件。旧入口要求指定模型、完成标记、固定算题正确回答、正整数输出计数及同摘要的正整数驻留显存字节数。显式截断或未知结束原因拒收。保留旧引擎缺少结束原因字段的兼容路径，缺项另记，不能宣称看到了正常停止原因。无效推理时长保留未知。

后续获准的实机核验需另存引擎版本、模型清单摘要、结束原因是否返回、加载前后驻留变化及释放后读数。显存驻留本身不能证明全部算子在 3090 执行。旧入口回执不替代统一桥的拉取验收和独立推理许可。

#### 07s / 05k 旧版固定来源推理与释放

离线复验用 `python3 -B -m unittest tests.test_remote_official_setup -k inference`。显卡探测与目录核对完成后，在实际发送前再验授权。回执中断、未完成、模型不符或同名换版时，不追加按名称卸载请求。若存在多个驻留对象也停止。只有收到对应完成回执、目录仍为原版且单独驻留的模型摘要相符时，才发送一次释放请求。延迟释放只轮询驻留状态，超时不授予可用状态。

实机仍要求独占受控引擎。目录和驻留查询有时间差，无法排除外部进程在查询之间替换同名模型。遇到中断需单独核实引擎、驻留与任务状态，不能用限时保留参数推断已经停止。

#### 03k / 04q 中断后复核原选择

在隔离实验中运行 `python3 -B -m unittest tests.test_a3_ollama_bridge -k batch_disconnect -k reopen_selection`。受信宿主可用 [inspect_pull_selection(core, selected)](../../cognitive_os/task_core/ollama_bridge.py) 只读复核原选择。需要原顺序的 1 到 5 项 task、model、digest、revision 和 fingerprint。不能从现状猜测丢失的勾选或授权版本。

- 核对 items 中原授权与当前版本、任务状态、尝试和上次进度。changed 须重新核对，attempted 不得按原选择重放。进度不证明文件可续传。
- 合成第二项断流时应保留第一项待验收、第二项待核实、后三项未动。仍有引擎占用、未决清理、授权变化、过期、或已尝试项夹在未动项之后时，不提供候选队尾。
- 独立确认停止后再次查看 candidate_tail。它仅列任务编号，不检查引擎清单、容量和网络，不构成执行许可。由本人另行确认选择并经宿主重新核对，不能自动跳过或重发。此方法不创建新队列，不保存选择副本。

本机宿主可在工作台启动后调用 `CoreWorkspace.bind_pull_selection(selected)`，仅保留在该实例内存。点击「拉取原单核对」，核对原授权版和当前版、状态及候选，再用「定位任务」和「返回拉取原单」往返。刷新重新查同一任务库。传入 None 或替换失败后刷新应不再显示。重启由宿主重新提供原选择，网页不能绑定。隔离预演用 `STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_pull_selection`，只使用合成回环。

#### 04e 断线后已有目标标签的核查

用 `tests.test_a3_ollama_bridge` 中的 `test_rediscover_after_disconnect_is_not_another_pull` 与 `test_changed_inventory_inside_lease_blocks_without_post` 做隔离预演。原尝试必须有所有者独立确认停止的证据且处于失败状态。由宿主另行登记 `inventory_recovery.submit`，核对旧尝试、原标签及摘要，再独立授权库存核查节点。授权不触发下载。

若查不到目标版本，保留待处理项，禁止自动补拉。首次核对相符才领取资源，在租约内再次核对。若此时出现变化须先核实未知状态。验收时第三次读取清单，验收凭证标识库存核查，原下载仍记失败。此后仍须单独授予对话许可。该证据只说明检查时清单相符，不能证明由本次下载产生、权重文件逐字节完整或断点续传。

### 第三档（已授权外部账号 / 订阅或按量计费，中风险 — 需所有者显式授权）
- **前提条件**：所有者本机已原生登录的 Codex / Antigravity 客户端，或具备组织资格的私有 Secure MCP Tunnel 账号（禁止复制凭据或自动切号）。
- **执行步骤**：
  1. 使用 `cognitive_os.task_core.nodes.ACPStdioDriver` 挂载本机原生 ACP 代理执行一个公开/合成小任务，先核实协议兼容性与进程隔离。临时目录不等于系统沙箱。V4-22a 只记录宿主预算单位，实际费用和订阅余量需另取可信读数，未获费用授权不得调用。
  2. 启动 `python -B -m cognitive_os.task_core.mcp_server --instance <disposable>\instance.toml`（保持默认只读），此入口仅提供 stdio。`tunnel_readiness_check` 只检查参数，未建立隧道或验证身份。远程接入需另行授权、实现和验证。可先在本机检查只读查询 `task_core_list_jobs` / `task_core_status` / `task_core_handoff`。
     - 本机 stdio 逐行接收 UTF-8 JSON，每行含换行最多 1 MiB。请求编号使用字符串或整数。通知不调用工具，断行和重复字段不提交任务。
     - 只读复查可先独立进行，不要求外部代理登录。用独立取得的 40 位小写开发提交号作为 `revision_ref` 调用 `task_core_handoff`，本机保留返回的 `package_digest`。再向同一工具提交这两个字段，确认 `verified`、`read_only` 为真，核对待授权、待验收、需确认停止和可续领的编号。省略摘要只会生成包。
     - 所有者另行改变隔离样本任务状态后，旧摘要应报错。重新生成并核对新状态。仅授权到期或本机差值程序换版时，摘要可以不变，须重新读取实时分类。此方式仅用于没有自定义阻塞说明和后续文字的默认包，不能证明 Git 来源、委托权限或程序可执行。
  3. 导出 `handoff.build_package`，由第二个已授权实机账号在无上一账号末条回复条件下 `verify_package` 并接续未完成任务。
- **通过标准**：使用独立取得的 expected_revision 核对接力包及本地权威快照。账单和额度独立核验，包摘要不证明账号身份或费用。仅留脱敏结论，禁止公开凭据、私人记录或账单截图。

### 第四档（受控签名更新与实机跨设备验收，高风险 — 严禁自动发布）
- **前提条件**：所有者明确书面授权；保留上一签名候选 `work/oss-adoption-20261220`（`1a31a274f983b6ca3d4efb1be235dd1a3f24e91a`）可随时回退。
- **执行步骤**：在独立临时 Windows Ship 实例验证签名更新、未知任务阻止切换、故障回退与真实 Mac/iPad 局域网会话重连。未获明确授权不得修改 `main`、候选分支、CI 或触发正式签名发布。

### 07d 对话许可的隔离预检

仅在一次性实验实例运行 `python3 -B -m unittest tests.test_a3_ollama_bridge`。Linux 指定测试 Chromium 后运行 `python3 -B -m tests_browser.v4_pull_permission`。两者使用进程内合成服务，无须安装或启动 Ollama。

1. 单独登记拉取和对话流程。拉取回执经独立核验后仍不能选模。宿主核对明确的本机名称和标签、预期摘要、任务、尝试、验收凭证与最近许可决定。
2. 仅受信宿主能调用 `task_core.pull_permission.decide`。新许可须复查本机清单，提交前再次核对决定版本，工作台仅手动选择。每轮单独确认。禁止把浏览器请求直接转发为宿主许可。
3. 在核验期间撤销许可，旧请求不得覆盖撤销。撤权不需要引擎在线。重建连接或从冷备重开不得继承许可。历史回执仍可阅读，旧链不可自动继续。
4. 此测试只覆盖简单的显式本地标签、同一账本及同一宿主连接对象。引擎进程身份、真实模型摘要来源、费用和显存仍需独立取证，未授权不得进入实机操作。

## 附录 · 07m 只读库存演练（Linux 隔离，非 Windows 实机验收）

仅在同一提交的干净副本，用已获准的隔离回环模拟服务和合成数据。先用 `python3 -B -m tests.v4_lab --new "$LAB"` 建仓库外空白实例，按回车关闭。独立记录准确的本地标签 TAG、预期清单小写 SHA256、模拟服务 PORT 和未来的 Unix 秒 DEADLINE。不能从本次待验响应反推预期摘要。每步读输出后手工填写下一步，保留同一请求号与截止时刻用于复开。

```bash
inventory=(python3 -B -m tests.v4_local_model --lab "$LAB" --model "$TAG" --manifest "$SHA256")
"${inventory[@]}" register --request example01 --deadline "$DEADLINE"
"${inventory[@]}" status --task "$TASK"
"${inventory[@]}" observe --task "$TASK" --port "$PORT" --fingerprint "$FINGERPRINT" --revision "$REVISION" --until "$DEADLINE"
```

登记及查询不访问引擎。核验只读 127.0.0.1 的 /api/tags，派发前后分别核对，必须看到 review 和本次 attempt、receipt 才进入验收。缺失或漂移时先查 status，授权修订号可能已增加。仅在尚无尝试且明确重新授权时再核验。引擎忙时可能仍排队。未知结果不得自动重发。人工核对后只选一条，接受时再核版，拒收离线完成。

```bash
"${inventory[@]}" accept --task "$TASK" --port "$PORT" --attempt "$ATTEMPT" --receipt "$RECEIPT"
"${inventory[@]}" reject --task "$TASK" --attempt "$ATTEMPT" --receipt "$RECEIPT"
```

回执只说明该标签和摘要在检查时匹配，不证明服务身份或权重真实性。端口由操作者每次指定。此流程不下载、不删除、不授予推理许可。自动演练命令为 `python3 -B -m unittest tests.test_v4_local_model`。

### 06r / 07n / 50p · 单独授权本次手选对话

同一 Linux 合成实验中，先查 status 确认为 accepted。PREVIOUS 取该标签当前 decision 摘要，只有值为 null 才用字面量 none。关闭其他工作台后，由操作者再次核对回环服务、端口、标签、摘要及回执。

```bash
selection=(--task "$TASK" --port "$PORT" --attempt "$ATTEMPT" --receipt "$RECEIPT")
"${inventory[@]}" chat "${selection[@]}" --previous "$PREVIOUS"
```

本进程只接入这个标签，启动时重新只读核版。打开终端给出的私有链接，手选模型，使用公开合成文字，每轮分别登记、授权、执行、验收，再点引用追问。不要记录会话链接。按回车关闭后许可不能复用，账本保留决定摘要及对话历史。新决定会改变授权代次，不能沿用旧代次直接追问。

另一终端如需撤权，用同一实例和标签重新定义上面的命令数组，核对当前 decision 与启动时显示的决定摘要一致，将它填入 CURRENT。执行 `"${inventory[@]}" revoke "${selection[@]}" --previous "$CURRENT"`。撤权无需引擎响应，不能中止已发请求。刷新确认无可选标签。此命令只作实验演练，不启用远程访问、真实模型或付费服务。自动复验用 `STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_local_model`。

## 附录 · 30j / 58g 已核准合成 PNG 的识别与原件核对

仅用于 Linux 隔离实验。使用仓库的 requirements-ocr-lab.txt 与 Playwright 测试环境。按 28g 准备固定版本的三语公开 traineddata，DATA 指向只含该三份数据的绝对目录。进程限制不能隔离恶意输入，只允许事先核准的合成 PNG。限定 256 KiB、800 万像素及长期留存。图片及结果留在实验目录，拒收也不会自动删除原件。

启动前独立取得原件的 SHA-256 和已知正确转录的 SHA-256。文字按行使用 UTF-8，无 BOM，行间 LF，末尾不加换行。禁止用待核验输出制作参考。LANGUAGE 只接受 eng、chi_sim 或 jpn。本次新增路径实际核过英文单行，不推断中文、日文及其他版式精度。

```bash
python -B -m tests.v4_lab --new "$LAB" --ocr-data "$DATA" --trusted-png "$IMAGE_SHA" "$LANGUAGE" "$TEXT_SHA"
```

在资料与引用里登记样本，分别授权、执行、预览。核对参考摘要、原图像素框、每行文字及总条数后再收录。参考不符只能拒收。该检查不证明参考本身可靠或句中主张属实。关闭后以同一提交运行 `python -B -m tests.v4_lab --reopen "$LAB"`，不得出现 PNG 输入许可。检索已采纳文字，核对原件摘要并下载比对原件。图像创作入口仍为预留。

自动演练使用 DejaVu Sans 合成样本。设置 V4_TEST_TESSDATA 和 STUDIO_CHROMIUM_EXECUTABLE 后分别运行 `python -B -m unittest tests.test_v4_png_text` 和 `python -B -m tests_browser.v4_png_text`。需要浏览器依赖时，应与原生 OCR 环境隔离核对依赖版本。缺少可选依赖而跳过的测试不能计为通过。

### 30m / 58h · 中日文半角空格候选

默认严格模式下，旧仓库两份中日文样本均出现额外空格，严格比对拒收。只在事先有独立转录时，chi_sim 或 jpn 样本可在上面的命令中另加 `--ocr-join-cjk`。该选项属于本次任务输入，复开后重新授权或执行须保持一致。原始文字已匹配则保留它。仅在汉字或假名后接汉字、假名或限定标点时尝试去掉间隔的 ASCII 空格，只有完整转录摘要严格相同才采用调整行。仍须逐行核对原图。

在预览中比对原始识别行、拟收录文字及位置。收录后重启无 OCR 许可的工作台，检索拟收录文字，点击“核对原件”复查原始识别行。用 30j 相同的环境运行 `python -B -m tests_browser.v4_cjk`。此演练只涵盖仓库中两份确定的单行样本，未验证一般中文、日文、表格、手写和扫描件。

## 附录 · 38f 冷备中的目标与标注

先在同一提交运行以下一次性合成样本。它们只创建临时实例，覆盖两级分支、修订后恢复及退出、六条标注停用前后的独立冷备。Linux 通过仍需单列 Windows 未验状态。

```bash
python -B -m unittest tests.test_v4_goals tests.test_v4_retrieval.Retrieval.test_nested_ties_abstain_cold_and_refuse_retired_feedback tests.test_v4_portability
```

仅对已授权的离线研发副本，在包外另存构建时的独立摘要。关闭写入，确认同级目录可容纳一次性恢复树。把包目录及原摘要作为两个位置参数传给 `python -B -m tests.probe_v4_cold_replay --offline-research-copy`。核对退出码为零、`activated=false`、`restored_copy_checked=true`。摘要不符或报告缺失时停止切换，保留旧副本。

将 `counts.growth` 与备份前记录的操作逐项比对。两级分支样本有一次创建、两次分支、一次编辑和两次退出。另一个样本的 `feedback.active_labels` 从 6 变成 0，`historical_sets` 从 0 变成 1，解释笔记仍为活跃。历史按版本计数，重复保留同组标注的版本可重复计入。`inactive_sets` 仅计非活跃笔记当前版本保存的组。停用和彻底清场须分别核对。计数不证明检索效果、跨模型迁移或真实资料已清除。只记录获准分享的汇总，不上传原文、目标、任务编号或副本。

## 附录 · 53j / 58l 满额后停用标注的回退限制

从 4bb2e83 起，已用完 32 次修订且仍有标注的记录可以再单独停用一次。恢复演练的 `counts.growth.reserved_exits` 统计已使用该保留操作的记录数，包括后来退出的整条记录。停用前后均保留原件和标注历史。

在包含 449e0cc167686928749ee27711afe80eab890c56 历史对象的隔离 Linux 检出执行 `python3 -B -m tests.probe_v4_feedback_compatibility`。程序只生成合成样本并在临时目录调用该固定版本的旧读取器。实测如下。

|合成记录|449e0cc 恢复演练|4bb2e83 加本次计数的恢复演练|仍有效的标注数|
|---|---|---|---|
|第 32 次修订保存四条标注|通过|通过|4|
|第 33 次操作单独停用|拒绝该历史|通过|0|

旧读取器尝试前后均核对原包和独立摘要。若该计数大于零，不得将此副本交给 449e0cc 接管。恢复较早的副本会重新带回当时仍有效的标注，也会丢失后续改动。保留最新原包，使用已在隔离副本验证能完整读取当前状态的版本。计数为零也不能证明其他格式可回退。未改变自动更新器，未在 Windows 上切换或回退。
