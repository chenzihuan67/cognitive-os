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
