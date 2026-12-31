# 无自购域名的私人远程接入（候选）

本方案是 PR #6 的独立传输适配器。继续沿用现有 Windows 实例、Cloudflare Access JWT 验签、应用登录、角色、CSRF、任务回执和签名更新，不替换原有认证服务。

## 配置

1. 私人 Cloudflare 创建设备专用的 remotely-managed Tunnel。连接器须为 2025.7.0 或以上，使用 QUIC/auto（出站 UDP 7844）。不建立公开 hostname 路由或子网路由，不开启路由器入站端口。
2. Workers VPC 创建单独的 HTTP Service，指定上述 Tunnel，IPv4 127.0.0.1，HTTP 51191，避免配置任何其他服务端口。不得使用 VPC Network。若旧实例明确使用不同端口，先由所有者核对，再对应调整专用服务。
3. 创建专用 Worker，部署 worker.mjs，无静态 assets。绑定上述 VPC Service 为 COGNITIVE_ORIGIN。Disable preview URLs。配置 PUBLIC_HOST 为该 Worker 精确的 workers.dev 主机名，ACCESS_AUD 为此 Worker 的 Access Application Audience（64 字符）。默认缺少配置时返回 503，缺少 Access 上下文或 JWT 时返回 403，不转发。
4. 为此 Worker 启用 Cloudflare Access（含所有可达版本），默认拒绝，明确允许本人及批准测试身份。不要允许 Everyone、Bypass 或任意域邮件。仅在专用 Worker 上设置，不改账号级其他应用。将相同的 team slug、AUD 和 PUBLIC_HOST 填入本机原有远程设置。连接器 token、实际身份、私有地址、签名密钥仅在本人配置中使用。
5. 从精确候选解压至程序独立目录，正常退出旧进程，按 docs/REMOTE-SHIP.zh-CN.md 使用 start-existing-ship.cmd 保留原 instance.toml。连接器采用现有本机管理入口；不因公网配置另建空实例或覆盖旧签名选择。确认实际监听 127.0.0.1:51191。
6. 未登录浏览器不得获得应用内容。从真实外部浏览器完成 Access 与独立应用测试账号登录，在 /handoff 执行原自动验收，本机刷新核对同一回执。测试 4 MiB 分块上传、Range 下载、断线恢复和暂停访问。确认无效身份、源站错误、预览域名均拒绝。出现 502 时检查 connector/QUIC、VPC Service 目标与源站运行状态，避免重复任务。

## 限制

Workers VPC 是 Beta，当前官方文档说明 Beta 期间可免费使用，后续价格和能力可能改变。Workers Free 仍有配额。此适配器在 Node 的合成 VPC binding/Access context 测试通过，不证明实际 Cloudflare 路由、请求长度处理或真实身份有效。真实公网与 Windows 主机仍需现场验收。转发只使用绑定服务，无外网任意目标，不把 Access cookie 传给源站；Origin 仍验证 JWT 签名与应用权限。无自动重试或缓存。

本地测试：`node --test deploy/cloudflare-vpc/worker.test.mjs`。

官方依据：
- https://developers.cloudflare.com/workers-vpc/get-started/
- https://developers.cloudflare.com/workers-vpc/api/
- https://developers.cloudflare.com/workers/configuration/cloudflare-access/
- https://developers.cloudflare.com/workers/configuration/routing/workers-dev/

## 零付费备选：固定公钥身份网关（2026-12-24）

仅当个人 Zero Trust 免费开通要求支付方式而本人不接受时使用。本路径保留上述 Access
模式，默认关闭。它不是外部邮箱 OTP/MFA；是每个人独立的 256 位随机 HTTPS Basic
访问凭据，加现有 Cognitive OS 应用密码与绑定身份的角色、CSRF、会话和撤销。
不要把普通自选密码用于外层，不允许未知用户、匿名转发、客户端自行提供 JWT 或共享账户。
网关每次签发 30 秒 ES256 JWT；本机只信任本人固定 P-256 公钥及精确 audience、
精确服务身份，不访问自定义 JWKS 地址，不读取任何外部身份头或原有 Access 证书。
两层凭据均为知识/持有类，不宣称 MFA。Cognitive OS 仍是唯一业务权限判断来源。

1. 个人 Worker 部署本目录 worker.mjs，保留 PUBLIC_HOST、COGNITIVE_ORIGIN；预览 URL 保持关闭。未设置 GATEWAY_MODE 等配置时仍默认拒绝（503）。
2. 在自己 Windows 的可信独立 CMD 中，准备官方 Wrangler 并登录个人账户，先在个人控制台确认专用 Worker 已存在。使用装有 cryptography 的现有 Python 启动：
   `python deploy/cloudflare-vpc/provision-local.py --account-id <个人账号ID> --public-key "%LOCALAPPDATA%\CognitiveOS-Runtime\gateway-v1\public.pem"`。
   此脚本只更新指定 Worker 的四个 secrets，不写入 GitHub、公司账户、磁盘私钥或付款操作；它打印两份随机凭据和 audience 供本人保管，不要把窗口输出传给对话。保留本机公钥。若失败，先查 Worker 实际状态，不自动重复轮换。已存在公钥时拒绝覆盖。
3. 在同一 CMD 按脚本给出的 set 命令设置 COGNITIVE_GATEWAY_PUBLIC_KEY_FILE，再从精确候选程序目录执行 start-existing-ship.cmd。必须保留已有实例；如旧实例已经选择签名版本，按原签名升级流程，不绕过。
4. 仅本机所有者设置 team 为 cognitive-local-gateway、audience 为脚本新值、host 为实际 Worker 的 workers.dev 地址。从未配置过的实例可使用首次接手设置，测试邮箱留空，自动绑定 service:domainless-handoff。已有实例先按原管理页启用新认证，创建新限时接手账号（不覆盖旧账号）。启用后才创建独立个人账号 service:domainless-owner；网关模式拒绝反向角色绑定，旧 Access 模式仍仅允许 verified email 个人身份。不要覆盖已有账号或在不知情时更改旧 Access 配置。连接专用 Tunnel，确认唯一 loopback 服务。公钥环境变量必须随以后启动提供；没有公钥时拒绝远程启用。
5. 接收方独立浏览器先在 HTTPS 网页输入外层网关凭据，再进行原应用测试角色登录；无需修改本机公钥、AUD、Tunnel 或账号。网关签名会话仅有效 30 分钟（Secure、HttpOnly、SameSite=Strict、无续期），网关凭据轮换立即使相应旧会话失效，新的网关登录清除旧应用 Cookie。兼容现有显式 Basic 客户端，但匿名访问仅返回网页登录（401，无 Basic 弹窗）。不要保存凭据到第三方浏览器。验证匿名 401、错误凭据 401、正确网关凭据但未通过应用登录不能使用功能；真实 /handoff 回执及本机核对、分块上传与 Range 下载。撤销时本机暂停测试访问并从专用 Worker 移除或轮换相应网关凭据；退出应用并不清除外层会话，外层会话限时失效。实际换密钥时必须同步本机公钥与 AUD，失败时停用入口，不能退回未认证模式。
6. 只在个人 Workers Free 配额内使用。Workers VPC 目前是免费 Beta，Cloudflare 后续更改定价时先停止并复核。不需要 Zero Trust 付款激活。此模式未完成实机公网认证；其安全验证只限本地合成签名与固定代理测试。

额外离线测试：`node --test deploy/cloudflare-vpc/worker.test.mjs`，从仓库根目录
`python -m unittest discover -s deploy/cloudflare-vpc -p test_pinned_gateway.py`。
