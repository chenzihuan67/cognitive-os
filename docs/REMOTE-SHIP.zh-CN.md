# Cognitive OS · 远程 Ship 候选与实机接续（2026-12-23）

## 私人远程模型就绪检查（2026-12-24）

私人远程工作台的设备详情、模型操作区及远程对话/实验室/控制台区分：本机配置目录未发现引擎、安装未启动、启动中、端口占用、API 已连接但没有合格模型、模型已安装但未批准。只有私人账号获得该摘要；测试账号模型名称与摘要的独立许可不变。公网仍只访问认证的应用 API，不暴露 Ollama 端口。

通过“启动已安装引擎”复用现有本机控制台服务管理器，仅启动原来配置的软件根下的 Ollama，绑定 loopback、不使用云模型、不启动推理。不会从网络自动下载、接受客户端程序路径、停止外部进程或更改模型授权。启动后保持原手动服务状态，待本机控制台正常退出时收尾。启动结果不确定时刷新读取状态，不重放操作。无引擎时不可宣称导入成功；远程已登记导入任务在引擎不可用时保留原 ID 和排队状态，服务恢复后由原任务执行。




## Windows 一次性本机所有者接续

在确认原任务结束、正常停止旧工作台，并已由所有者把发布 seed 录入专用 GitHub environment 的前提下，使用本次候选的独立程序目录和既有 Python 环境。

```powershell
python -m cognitive_os.owner_bootstrap --instance "<原实例目录>" --public-key "<发布公钥 hex>" --gateway-key "<原网关 PEM>" --expected-host "<原 HTTPS 主机名>" --software-root "<原软件根>" --hours 8760 --launch-and-logon
```

本命令只允许 Windows 本机运行，核对既有独立实例、专用已验证连接器、个人 admin 及原始固定网关身份设置，并取得现有受控启动器排他锁；不覆盖不同的原发布公钥。不改变角色、账号密码、模型范围、网关或测试账号期限。明确传入的小时数仅更新原个人 admin 和入口有效期，默认调用者须显式决定，最大 8760。若已持久保存连接器 token 则直接复用；否则隐藏输入原专用 token 一次，验证边缘就绪后 DPAPI 保存，不打印 token。注册当前用户登录触发、Limited 权限、无保存登录密码的任务（已存在不同任务则拒绝覆盖），随后以更新过的稳定受控启动器运行原实例并跟随签名发布。任务注册失败只报告并启动当前会话，不声称 Windows 重启恢复已验收。Windows 登入前不会启动。真实 Windows 尚需单独验收。

## 所有者一次授权后的自动签名发布通道（2026-12-24）

* 独立分支 [release/cognitive-os-signer](https://github.com/chenzihuan67/cognitive-os/tree/release/cognitive-os-signer) 仅包含签名代码、发布 workflow 和 `request.json`，不包含普通开发 workflow。签名器只读取完整 commit，要求 PR #6 协调记录已 RELEASED、候选分支头和当前请求完全一致；不 checkout 或执行待签代码。签名后发布 `ship-signed-<commit>` prerelease 的三个公开源码发布资产（不设为正式 latest，不改 main）。
* 所有者一次配置 GitHub 公开仓库 environment `cognitive-os-release-signing`，部署分支限制为 **精确** `release/cognitive-os-signer`、无 tag，不设每次人工审核；在该 environment（不是 repo secrets）设置 `COGNITIVE_SHIP_SIGNING_SEED`，值为 32 字节 Ed25519 seed 的 64 位小写 hex。匹配公钥设置在本机现有发布信任中。签名 seed 不在源码、日志、聊天或 Windows Ship 版本目录中。普通候选分支不能读取 environment secret；GitHub 仓库管理员仍是信任主体，独立签名分支的程序不得在普通发布中变更。
* 使用本次稳定启动器并显式传入 `--follow-signed-releases`，例如 `start-managed-ship.cmd --instance "<原实例目录>" --follow-signed-releases`。只在本机已经允许自动更新、存在信任且没有待切换/试启动版本时，每 60 秒最多查询一次固定公开 GitHub 通道。只从固定 HTTPS GitHub 资源读取小型请求、清单、签名和最多 8 MiB 压缩包，经过现有签名与归档核验后暂存；原启动器负责排空、试启动、确认、回滚。无需远程上传三文件或再次输入密钥。删除该参数或关闭本机自动更新即可停止跟随。原有手动签名更新兼容。
* 安全边界：发布权限代表能签署在当前 Ship Windows 用户权限下执行的代码；不可将该信任交给公司、测试账号或任意第三方。公开仓库 Actions 标准 runner 无额外订阅费用，但用户仍应保留现有费用上限。尚需实配 environment、信任公钥、恢复许可，并从真实 Windows 验证至少一次发布、连接恢复、回滚。没有实际签名密钥前不会发送有效发布请求。

## 签名试启动与重连验收（2026-12-24）

* 受控启动器在候选进程报告就绪前，若本机设置中仍有有效的已授权远程入口，须核对已恢复的 listener 和身份校验器。对于已有本机托管连接器配置，还须等待其 loopback `/ready` 返回边缘就绪（最多 30 秒）；连接器退出、凭据未保存或超时均拒绝该次试启动，沿用签名版本选择的原回滚逻辑。独立外置连接器仅核对本机入口，不假称外网已恢复。
* 所有者需一次明确启用入口重启恢复、本机托管 Tunnel 的 Windows DPAPI 保存及重启恢复，以及审查过的发布公钥/自动切换许可。固定公钥网关须在启动环境中继续提供原有 `COGNITIVE_GATEWAY_PUBLIC_KEY_FILE`（现有 PEM 路径），不生成或替换原网关密钥，不向远程角色开放本机所有者设置。进程重启后登录会话仍须重新认证。系统重启后还需由 Windows 当前用户登录并启动原受控启动器，或由本机所有者另行设置当前用户登录启动任务；不自动注册 SYSTEM 服务。
* 签名私钥须留在所有者控制的可信发布环境；现有本机加密 PEM 签名器仍有效。远程候选编写权限不是签名授权，不能用 PR 可写权限代替发布密钥。真实 Windows 上还需验证候选切换后重新登录、独立外网实际请求、原数据与权限，以及至少一次可控回滚。不要在签名信任、恢复前置配置不完整时远程关闭最后一个工作的连接器。

## 现有 Windows 实例快速接手 · 2026-12-23 晚间

本轮直接继承 PR #6 的 `1c70412`。候选版本与测试结果见 [PR #6 验收记录](https://github.com/chenzihuan67/cognitive-os/pull/6)。已有配置照常使用。无需清空目录或迁移资料。

### 先打开原来的工作台

1. 将已验收版本解压到单独的程序目录，核实旧任务结束，正常关闭旧工作台。保留原程序和实例。需要带 Tk 的 Python 3.11 或以上版本。
2. 双击 **`start-existing-ship.cmd`**。确认显示的是原来的实例目录。如果不是，选择“否”定位原来的 `instance.toml`。取消即可退出。这个入口只接续已有实例。找不到正确目录时不要另建空实例冒充原实例。
3. 缺少远程依赖时，窗口会先征求本机确认，再准备独立 Python 环境并按需通过 WinGet 安装连接器。安装完成后自动复查。若安装后仍找不到连接器，请重开窗口刷新 PATH。启动沿用原有入口恢复和签名更新设置。存在待处理更新时，管理程序可能在启动前切换版本。上次试运行未确认时，管理程序可能按原规则回退。解压新程序不会覆盖已选版本，程序变更仍须走已授权的签名流程。
4. 使用自定义路径时，沿用原有参数，例如 `start-existing-ship.cmd --instance "D:\AI\Instances\CognitiveOS" --software-root "D:\AI" --disk D:/ --remote-port 51191`。只检查时在命令后加 `--check`，不会安装、创建实例或启动工作台。退出码 1 表示实例或运行环境需要检查，2 表示找不到连接器。已有独立连接器或使用独立 Python 的用户仍可按原方式启动。

这里的 `--check` 只检查实例配置、版本记录和运行环境。即使退出码为 0，也未核验签名、确认运行版本或验证回退。已有版本目录但记录缺损时，请保留原目录。普通启动未确认所选版本的合格登记会停止。未完成的试运行仍交由原管理程序核对恢复条件。确认期间若选择、更新请求或登记状态发生变化，入口会停止，避免沿用旧确认。

### 可选的 Windows 离线认证依赖

标准 Windows x64 CPython 3.11–3.14 可将配套压缩包中的 `offline-wheels` 文件夹解压到 `start-existing-ship.cmd` 旁。程序目录和实例目录保持分离。仅在需要准备依赖时读取此目录。离线安装使用程序内 `requirements-remote-win.lock` 核对所选包的 SHA-256，不访问包索引。目录不完整或摘要不符会停止。有可用环境时直接沿用，不强制重装。此包不含 Python、Tk、连接器或任何配置。缺少连接器时仍需要联网安装或使用已有连接器。公网认证和外部访问需要网络。

### 接手失败与断线

* 在本机远程访问设置中刷新，查看最近入口事件及时间。事件仅在进程内保留阶段和时间。没有事件时先检查 Access 是否允许该身份、域名和隧道路由。提示 Host 或身份异常时核对配置，切勿关闭身份校验。入口事件可能来自其他请求。只有接收方当前会话与本机显示的同一份验收回执可用于核对接手。
* 远程工作台、对话和实验室提交或执行任务时，本标签页临时保留操作名和任务编号。响应中断后会只读核对原编号，刷新或原标签页重新登录后可继续查看。不要重复提交。排队任务可从原条目执行，执行中请等待，完成后查看成果，状态未知时由本机核实。关闭标签页或禁止会话存储后请在原项目中核对。清除提示不会删除任务。
* 自动验收最终确认应答中断时会查询本次会话的回执。若在更早阶段断线，先核对项目和资料记录。新的验收会建立另一组合成记录。更换浏览器或重启服务需要重新登录与验收。

### 初次开通测试访问

先由本机所有者完成下文所述的专用 Cloudflare Access 身份策略、域名和 Tunnel 路由。不要将本机管理端口映射到公网。

* 打开本机“远程访问设置”。从未配置的实例可用“首次接手设置”一次提交 HTTPS 根地址、团队名或团队网址、应用 AUD、独立测试邮箱、测试密码和有效时长。需明确确认外部保护。成功后账号名为 `handoff`，默认 8 小时，最多 168 小时。只启用受认证的回环入口。端口绑定失败时新账号会回滚。
* 使用下方“公网连接器”连接本人核过的专用 Tunnel。已有账号、已有入口或曾登记测试范围时，快速入口不会覆盖旧配置。首次快捷设置不授权模型、共享引擎释放或重启后自动恢复。如需这些权限，由本人在本机另外设置。
* 复制测试接手地址，在接收方独立浏览器完成双重登录和下文验收。云端对话不能仅凭网址接管设备。此权限仅限获准的应用操作。不要传送账号密码、连接器令牌、签名私钥或本机管理链接。
* 控制台正忙时远程 GPU 操作会立即拒绝。请先核对任务状态，避免重复提交。已批准的纯向量模型现在也能请求卸载。引擎应答后最多额外读取五次驻留状态，查询间隔合计三秒，接口响应时间另计。摘要不匹配或仍在驻留时不能报告成功。不自动抢占或卸载其他模型。

## 接手与验收详细步骤 · 2026-12-23

从 PR #6 的 `5b0dc1f` 继续。保留已有实例、资料、模型及宿主软件。不要重置。实际候选提交及对应 Windows、Linux 结果以 [PR #6 最新验收记录](https://github.com/chenzihuan67/cognitive-os/pull/6) 为准。以下步骤优先于文末的早期说明。

目标是让已授权的操作方通过浏览器使用正在家中电脑上运行的 Cognitive OS。只有接收方所在的浏览器完成登录，接收方才能操作。本人在家庭电脑上登录、复制链接、看到连接器已就绪，这些动作都不会向另一个浏览器传递会话。

### 本机准备

1. 用候选代码中的 `start-remote-prerequisites.cmd` 准备独立的 Python 环境。需要带 Tk 的 Python 3.11 以上版本。脚本在 `%LOCALAPPDATA%\CognitiveOS-Runtime\remote-v1` 创建虚拟环境，检查依赖与受控启动器，查找或通过 WinGet 安装官方连接器。可用 `start-remote-prerequisites.cmd --check` 复查已有环境，不安装任何软件。退出码 1 表示运行环境不完整，2 表示未找到连接器。检测到程序文件仍需在本机核实发布方和摘要。
2. 首先独立确认旧实例路径和原程序已正常退出。用 `start-managed-ship.cmd` 沿用原参数，包括自选实例的 `--instance`、`--software-root`、`--disk` 和 `--remote-port`。它在准备后优先使用上面的解释器，未准备时兼容原 Python 路径。默认位置是 `%LOCALAPPDATA%\CognitiveOS-Ship-v1`。如果原有实例在别处，必须传原目录。离线启动入口 `start-ship.cmd` 不变。可选文档授权、签名和验证命令也应使用受控启动器实际使用的 Python。此环境不会自动继承原 Python 中额外安装的实验依赖。
3. 依照下文“首次配置”的第 2 至 4 项使用本人控制的 HTTPS 域名、Cloudflare Access 和专用 Tunnel。使用默认拒绝策略，只放行明确的身份。单独为接收方建立可在浏览器验证的测试身份与限时测试账号，和本人私人身份分开。账号、身份、域名、密钥、连接器令牌和本机日志不要写入公共仓库。无需向任何人发送管理凭据。
4. 打开本机“远程访问设置”，查看“远程接手 · 测试工作区”。检查依赖、账号、入口、连接器和会话。只把“复制接手地址”得到的网址通过私下渠道交给被授权的操作方。格式是 `https://<受保护的主机名>/handoff`，不含密码、会话、查询参数或本机端口。不要分享本机启动窗口的链接。

### 操作方验收与停用

1. 使用接收方能操作的独立浏览器打开地址。需要本人认证时，先交由本人在该浏览器内完成 Access 与测试登录，再交还浏览器。不要保存密码或在此浏览器中打开私人应用。接手入口拒绝私人账号。测试账号共享同一测试区，不能视为多租户间隔离。
2. 进入控制台后点“开始自动验收”。这一操作创建一个合成项目和一份合成资料。浏览器检查管理请求被拒、报表合计和缺失值、成果摘要、结项回读、分段下载字节和检索来源。服务端在同一个会话内依次核对创建、提交、运行、保留、结项、读回指定报表、归档指定内容、检索、完整范围下载和确认。单次核对限五分钟。短回执编号用于双方核对，不能登录或授权。只在本机刷新状态后出现相同编号才算对应会话已通过。仍需从真实外网验证线路，回执不证明操作者身份、GPU 或本机硬件性能。
3. 通过后可操作测试范围内的项目、任务、成果与储物间。使用获准的本机模型仍需精确摘要、许可、资源及运行前检查。签名升级沿用本机信任与受控启动器。测试会话无桌面、任意命令、私人目录、签名私钥或本机权限设置能力。
4. 连接中断时先刷新并核对已有任务和成果，避免重复提交。会话最长八小时，账号、入口或 Access 有效期也可能更短。重启、撤销或到期后重新登录验收。接手地址本身不能恢复权限。本机“暂停全部测试访问”会撤销全部测试会话、禁用测试账号并保留原记录和私人访问。已受理的任务可能完成。恢复需本机重新设置测试账号。结束测试并清理是另一个操作。
5. 若老版本的本地队列中断记录阻塞签名更新，必须在本机独立核实原 worker 和子进程均已停止，再执行 `python -m cognitive_os.cli mark-interrupted <实例的instance.toml> <任务编号> --confirm-worker-stopped`。这会为确切的运行记录另存停机确认，保留 interrupted 和原有评审。普通评审不能解除阻塞，远程测试账号不能确认停机。Studio 的 unknown 仍按原流程独立核实。

### 同轮可靠性修复

* 本机模型导入逐次显示读取原件、暂存、复核已有副本的字节和本阶段剩余时间。失败或取消后只重新确认尚未登记的文件，重新核实文件身份，按文件从头读取。清除清单、开始其他资产操作或重启后需重新选择。远程上传仍使用原有分块与摘要规则。
* 本地模型选择把当前可用执行模型放入结构化输出约束，复核重复字段、异常终止和模型摘要变化。所有者策略下无效提案会停止。无策略模式保留原有已验证默认模型回退。目标匹配中模型弃答不会再计作与空选择一致。原有精确别名和人工确认边界不变。
* 本地已登记长任务在推进前持久化下一轮次，恢复后轮到其他任务。没有推进的检查点不计成功。受阻、待复核和终态任务在本轮停下。可选 `pump --seconds` 在轮次之间检查预算，不会强制打断正在进行的步骤。没有新增常驻代理或扩大远程执行权限。

## 上轮接续 · 2026-12-23 下午

基于 PR #6 的 `f71f2ea83740a1438cd767c779b0c37627e069c7`。该基线最后一项 Windows CPU 检索已完成，9 条 Actions 均成功。下文早期限制及失败记录作为历史保留。新提交的实际验收见 [PR #6](https://github.com/chenzihuan67/cognitive-os/pull/6) 中对应 SHA 的记录。保留当前实装和数据目录。不要执行早期“干净重置”建议。

### 对现有实例的变化

* 远程储物间现在支持多选、按 4 MiB 分块、浏览器逐块 SHA-256、持久化偏移、重复块比对、暂停及重选同一文件续传。数据写入并同步磁盘后才提交偏移。进度分为计算摘要、上传及后台核验。收到 Vault 原有校验回执后再清掉暂存。归档被打断时选“继续归档”，沿用原批次核对已发布内容。重启会清除登录会话，需重新登录。
* 本人单文件上限 8 GiB，最多 4 份同时暂存，合计上限 16 GiB。公司测试区沿用总计 200 份、128 MiB 的历史限额，包含已预留的分块和已撤回的历史记录。旧 8 MiB JSON 接口保留兼容。下载先逐字节核对已选归档对象，支持 HTTP 单段 Range 和浏览器直接保存。长时间校验碰到网关超时时可能需稍后重试。仅本机可以结束测试，撤销会话、撤回测试记录并清理未完成副本，遇到在途任务须等待后再确认。不回收私人区或把历史撤回声称为安全擦除。
* 兼容早期自定义批次和直接归档的单个文件。按显示名称搜索，按原始文件出现记录校验来源。纯 TXT 检索使用既有 UTF-8 全文扫描，最多 8 份、每份 64 MiB、合计 128 MiB。显示命中位置、摘录和来源摘要。Markdown、CSV 及混合检索保留小文件解析限制。
* 远程控制台新增“开始自动验收”，仅显示给公司测试角色。已登录的浏览器一次操作检查权限拒绝、真实 CPU 报表、成果摘要、结项、资料检索和分段下载。保留一个测试项目、一个测试文件及回执至本机清理。不会自动加载模型。公网验收时需在不同网络的真实客户端打开本人的受保护 HTTPS 域名完成验证。独立合成 HTTPS 测试不能证明真实公网或 GPU。
* 启动器用单个待切换版本、试启动标记和独占控制锁管理签名更新。新版本取代待处理旧版本，已验收的历史记录不重新排队。签名和文件重新验证后才能切换。遇到未核实任务、正在核验的上传、入口未开启恢复，或本机管理的连接器没有持久恢复配置时会暂缓自动重启。控制台显示原因。启用恢复仍由本人本机决定。若本机不希望保存连接器凭据，可在关闭远程入口后本地更新。
* 请用本次代码作为稳定的受控启动器入口，保留原实例路径。原 `--software-root`、`--disk` 及 `--remote-port` 参数可随本机 `start-managed-ship.cmd` 传入，切换后的子进程继续使用原路径和端口。稳定启动器自身需要本机更新一次，单独更换子程序无法更新已经运行的旧启动器。自动回退范围仅为兼容代码，真实模型、外部副作用及数据迁移须单独核对。

### 可选的 Windows 文档隔离

默认关闭。只有本机批准并实际通过三份合成文档的对照和损坏文件拒绝后，才允许对明确选中的 PDF 文字层、DOCX 正文和 XLSX 可见单元格作小文件内容检索。沿用每份 1 MiB 以及原页数、行数、字符和 ZIP 展开限制。不执行宏或表格公式。此授权不包含 OCR、长期代理、任意命令、全程序或显卡。

1. 使用独立、干净的 Windows Python 3.13（建议按现有 CI），以运行 Ship 的同一解释器安装 `requirements-file-lab.txt` 和 `requirements-remote.txt`。使用仓库 [.github/workflows/windows-appcontainer-probe.yml](../.github/workflows/windows-appcontainer-probe.yml) 中既有的 Convira 固定提交、两份源文件哈希和 VS 2022 原生编译命令，核实本机生成的 `convira_sbx_launch.exe` 和 SHA-256。只信任自己审查的构建。
2. 在本机对现有实例运行 `python -m cognitive_os.windows_documents --instance "<现有实例目录>" enable "<已核实的启动器完整路径>" <本机核实的SHA256>`。只有合成验收完成才写入实例本地许可。撤销用同一命令的 `disable` 子命令，省去启动器和摘要。运行环境或脚本改变后需本机重新验收。远端不能提供程序、命令或目录。
3. 每次使用独立的临时运行时副本，只向 AppContainer 授予副本和固定脚本的读权限，传入选中资料字节。复核启动器和运行时指纹、Windows 令牌和权限、Job 限制、输出结构与清理。失败时拒绝请求。无普通解析回退。生产使用还需要实机 ACL 和安装环境实测。

依据包括 [Microsoft AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation)、[Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) 以及 [Convira 固定源码](https://github.com/Convira/convira-sandbox/tree/9013c323725155f1e2e3e95c597715c172dff0c1)。当前仍需本人私有环境完成真实身份与公网、Windows 设备和 GPU 授权与实装。公司测试账号不持有本人签名私钥，尚未取得任意新代码自主执行资格。

## 以下为首轮记录

## 交付目标与不变约束

继承 PR #6 的实际 Ship 基线 `99c1279880d8896319d7ee5cd6ebb67ba00a0fad`（原树 `a83e216f502bbd38b3671034ad7324ea969094a3`）。保留原来统一入口、私人实例目录、Studio、控制台、模型库和资料库；不重置实例，不把原 localhost 服务暴露到公网。两种远程角色分别是本人长期私人使用、空白实例的公司开发测试。本人只要经受保护的 HTTPS 网址进入网页，不需要远程桌面。测试完成后可以撤销公司账号而继续本人的远程使用。

这是公开通用代码候选，尚非公网实装成功。本机账户、域名、模型和真实密钥均由本人/私人 GPT 在本机配置；此文只有合成示例。不要自动合并、公开私人配置或接触私人设备。

## 本轮实际集成

* `remote_access.py` / `remote_identity.py`：独立 localhost 认证入口（默认关闭，默认 Tunnel 目标 `127.0.0.1:51191`）；用 PyJWT 核验 Cloudflare Access 签发的应用 JWT、精确 issuer/audience、签名和有效时限。另有应用账号 PBKDF2 密码校验、Secure/HttpOnly/SameSite Cookie、绑定身份的 CSRF、角色、到期、会话撤销、审计和请求大小/并发限制。不转发原 Studio owner token 或 dashboard 路由。
* `remote_tunnel.py`：复用 Cloudflare 官方连接器与 Windows DPAPI。本机 owner 设置页管理专用连接器、已验证的可执行文件 SHA-256、启动/停止、连接器就绪状态、可选 DPAPI 凭据保存、重启恢复；token 不放进 argv 或日志，不使用无认证 quick tunnel。边缘连接就绪不等于已通过外网业务验收。
* 既有 Studio 数据库：独立公司测试项目/任务编号，保留 CPU 报表，文本、图像、短片、加载/卸载、GGUF 导入、SDXL 工作流等原 adapters。远程聊天/模型实验室使用同一任务账本并新增 embedding 对照任务；模型摘要核验、用户策略、结果审核和未知作用的本机处理不取消。批准公司自导入模型和共享图片引擎释放是本机显式可选权限。
* `remote_assets.py`：客户端文件分块上传、持久 offset、幂等重试、发布方精确 SHA-256，复用既有内容验证、去重、模型资产登记、回收站与部署 adapters。已明确准许的原有资产仅可按范围使用/校验，公司自产资产可管理。单次块 4 MiB，每角色暂存上限 64 GiB、不允许服务器任意路径或桌面文件选择器。角色资产库索引不返回私有资产目录。
* Vault：同一实例的独立 `remote-test` 与 `private` scope，合成资料上传/归档/查找/校验/下载；绑定 occurrence 的 TXT/Markdown/CSV 原文检索复用现有 file retrieval，保留 source/manifest hash 和定位。退出测试可删除测试账号、已停止且完全归属测试的项目、撤回测试 Vault 收据、取消未完成暂存；保留私人账号和资料。Vault 证据链采用撤回，不冒称物理安全擦除，返回需要本机核对的共用模型与未完成操作。
* `ship_update.py` / `release_sign.py` / `start-managed-ship.cmd`：Ed25519 信任密钥只由本机 owner 配置，精确 commit/tree/ZIP 摘要、解包路径和 Windows 大小写碰撞校验、独立版本目录、完整文件复验、签名版本暂存、用真正 Ship + Vault 的一次性实例健康探针、受控启动器私有 stdin 排空并重启、原子代码版本选择及启动失败回退。原完整实例没有迁移或删除。更新请求不存在任意 URL/程序/命令/目标路径。正常本机 `start-ship.cmd` 仍可使用。

## 首次配置（必须由本机 owner / 私人 GPT 操作一次）

1. 在确认新的候选 CI 后，按原 Ship 交接文档保留现有实例，更新程序独立目录；不要使用新建/清空方式破坏原实例。执行 `start-remote-prerequisites.cmd`，它安装可选认证依赖，使用 Windows Package Manager 的 `Cloudflare.cloudflared`，若不可用则提示官方安装地址。不会自动安装系统服务或开通公网。WinGet 可能要求 Windows 安装确认；如果已装连接器则不重复安装。用新程序启动现有实例。
2. 使用本人控制的 Cloudflare 账户、域名和专用 remotely-managed Tunnel。在 Cloudflare 后台创建唯一 HTTPS 主机名、Access 自托管应用（默认拒绝、本人身份与公司测试身份分别批准）和唯一公网路由，源站 `http://127.0.0.1:51191`。禁止其他本机服务、私网路由、绕过 Access、路由器入站端口及共享其他项目的 Tunnel。为自动化测试可使用独立 Access service token；不要给公司 GPT Cloudflare 管理员/Tunnel connector token。
3. 原本机 Studio owner 的“远程访问设置”：填写 HTTPS 主机名（只填域名，不含协议、路径）、Access team slug、应用 AUD，在角色区分别创建个人账号及最长七天的公司测试账号，绑定相应的精确 Access 身份（`email:fixture@example.invalid` 或 `service:fixture.access` 为合成示例）。应用密码至少 16 字符。选择已核实许可的模型与摘要；空白测试期可主动授权公司自导入权重和共享图片引擎释放。只有本人确认 Access 策略及唯一 HTTP 源站后才启用入口。
4. 本机检查 Cloudflare 连接器实际安装路径及 SHA-256，输入专用 Tunnel token，按需选择 Windows DPAPI 保存及重启恢复、连接 Tunnel。连接状态只是本机 process/edge readiness，实际公网必须用不同网络的浏览器登录，确认真实 HTTPS、Access 登录、应用登录、下载和负例。用户以后只需收藏自己的 HTTPS 地址，PC 和 Cognitive OS 必须运行，网络正常；电脑关机或离线不能访问。账号不共用，私人模型 pin 只留本机。
5. 为签名更新，在本机可信位置（不在 repo 或测试账号的控制范围）执行 `python -m cognitive_os.release_sign generate <本机密钥文件>`，私钥加密保存，将显示的 public key hex 填进本机“受控版本更新”设置。对已审核的完整 SHA 执行 `python -m cognitive_os.release_sign sign <本机密钥文件> <完整提交SHA> <新的输出目录>`，生成 `release.json`、`release.sig`、`release.zip` 三文件。真实私钥、口令和真实服务凭据不得上传、提交或打印。在受控启动器 `start-managed-ship.cmd` 中运行原实例，可由远程控制页提交已签名三文件，启动器验证、试运行及排空后自动切换。未获信任的候选不能运行。

签名更新的安全边界：当前 Python 程序仍以启动该应用的 Windows 用户身份运行。签署任意程序就授予该程序该用户的权限；不能把可签任意代码的私钥交给不受信任的远程测试账号。公司 GPT 完全自主签署和执行未经 owner 审核的新版本，需要将全应用（含 GPU、本地推理服务）迁入经真实 Windows 验收的独立低权限运行环境。已有 AppContainer worker 资格不是整机 GPU 应用的资格。此项仍是接续目标，不为完成自动部署而解除此边界。代码版本回退不等同于未来不兼容 schema 的数据迁移回退；当前签名流只接受 `ship-v1` 兼容约定。

## 本轮验收与尚未通过的项目

* Linux 执行器：真实 HTTP、真实 RSA JWT 验签（JWKS 用合成 key fixture，不接真实 Cloudflare）、真实 SQLite/Studio CPU 报表、真实 Vault 存取和原文检索、真实模型资产字节续传、角色越权负例、真实签名 ZIP 验证、真实临时 Ship 启动、真实受控子进程重启/切换/回退。连接器进程生命周期测试用受控合成进程替代真实 cloudflared；绝不报告真实公网通过。
* 全量基础环境回归有原基线即可复现的 layout worker 版本拒绝（同执行器原精确基线 15 项中的 11 个错误、1 跳过）；本机可选依赖与 layout 锁定版本不同，包索引不能提供完整锁定依赖，未改动 layout 测试或规避契约。以实际最新 CI 为准。
* Playwright 真实客户端的 HTTPS edge fixture + 真实远程 origin 自动测试已加到原 Linux/Windows Ship workflow；当前执行器缺 Chromium，安装尝试失败，不能称浏览器本地验收通过。Windows DPAPI 在 Linux 是明确条件跳过，须检查 Windows CI。
* 私人/公司浏览器访问真实固定 HTTPS 网址、真实 Cloudflare 服务 token / MFA、连续连接、移动端、Windows 权重加载和卸载、实际 GPU 推理、部署回退的真实本机效果仍待本人私有、本机或远程测试账号执行；不允许用合成数据冒称已经完成。
* 保留全部原有本机功能。公网操作尚未达全部本机功能等价：现有 Vault 远程单文件上限 8 MiB、内容检索原始 parser 上限 1 MiB；大规模批量资料分块/流式传输和长时检索须继续集成。复杂 PDF/Office/OCR parser 的原代码明确不是不可信文件的 OS sandbox，现有复杂/合并版式、长期智能体和知识库在本机继续保留；远程高风险 parser/长期代理的隔离授权及实际 GPU host 资格尚需完成。共享已部署模型和不可安全删除的 Vault 历史也须在退休回执中进一步确认，不把删除显示为安全擦除。上述是未完工作的明确范围，不是取消需求。

## 官方源码/接口依据

* Cloudflare Tunnel: https://developers.cloudflare.com/tunnel/reference/run-parameters/
* Cloudflare Tunnel 下载: https://developers.cloudflare.com/tunnel/downloads/
* Cloudflare Access token 验证: https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/
* PyJWT: https://pyjwt.readthedocs.io/
* Windows DPAPI: https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata
* Windows AppContainer: https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation
* GitHub/WinGet 官方包清单： https://github.com/microsoft/winget-pkgs/tree/master/manifests/c/Cloudflare/cloudflared

验收仅记录公共代码、合成证据和具体缺项。实际公网地址、账号、模型名、密钥、Windows 私有路径均不写 GitHub。

### 首轮真实 CI 发现（保留原始记录）

远端首轮 `23a0334b3b0bd4b4ccd4a432cb31a6e58b9e7520`，Practical Ship run [51169683392](https://github.com/chenzihuan67/cognitive-os/actions/runs/51169683392)：Ubuntu job 158035970620 实际全通过，包含原工作台真实 Chromium、新 HTTPS fixture 浏览器和认证/更新专项；Windows job 158035970796 在既有 launcher 同实例持久化测试失败，`selection.sqlite3` 有未关闭的 SQLite 连接导致 WinError 32。修复 ReleaseStore 构造器使用显式 closing（保留原事务和测试），Linux 原 Ship 两项通过。最终候选 Windows 以修复后精确 HEAD 的 CI 为准。
