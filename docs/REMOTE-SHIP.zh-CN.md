# Cognitive OS · 远程 Ship 候选与实机接续（2026-12-23）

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

1. 在确认新的候选 CI 后，按原 Ship 交接文档保留现有实例，更新程序独立目录；不要使用新建/清空方式破坏原实例。执行 `start-remote-prerequisites.cmd`，它安装可选认证依赖，使用 Windows Package Manager 的 `Cloudflare.cloudflared`，若不可用打开官方安装说明。不会自动安装系统服务或开通公网。WinGet 可能要求 Windows 安装确认；如果已装连接器则不重复安装。用新程序启动现有实例。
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
