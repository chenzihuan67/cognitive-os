# Windows AppContainer 原生隔离资格探针（非生产集成）

父基线 3bc698bf6c572bcd6d69fe31f8f68e6a0081a58b。用户实际设备不接入；测试专用 Windows hosted runner，合成目录、合成文本与本机 loopback，绝不访问真实私人文件或外网。Windows 单 worker Job Object 既有实际内存/CPU/进程限制继续保留。此探针不替换解析器、不自动取得真实文件权限。

## 真实开源源码研究

实际 checkout Microsoft [SandboxSecurityTools](https://github.com/microsoft/SandboxSecurityTools/tree/8102bfc8dc3e244ec08e8204bd7d989e26a016e4) commit 8102bfc8dc3e244ec08e8204bd7d989e26a016e4, MIT。实际 `LaunchAppContainer/LaunchAppContainer/LaunchAppContainer.cpp` SHA256 833b26e3ea4524accea712cf2f01f52faf4941ee2feaf8199fcb0bd661484973。阅读 CreateAppContainerProfileWithMoniker / DeleteAppContainerProfileWithMoniker / LaunchProcess / wmain：
- 复用熟悉的 Win32 原生机制：CreateAppContainerProfile、SECURITY_CAPABILITIES 和 STARTUPINFOEX、UpdateProcThreadAttribute、原生进程 wait/exit code，不自己模拟 Windows 访问控制。正式 Win32 文档 [Implementing an AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer)、[SECURITY_CAPABILITIES](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-security_capabilities)、[CreateAppContainerProfile](https://learn.microsoft.com/en-us/windows/win32/api/userenv/nf-userenv-createappcontainerprofile)。
- 不直接分发/启动 upstream CLI：它在 HKCU Console 设置 LowBoxConsoleEnabled，传入现有 profile 时允许复用，启动未明确清除 inherited environment，源代码 cleanup 条件 `WaitForExit && RetainProfile` 与参数 `-r: Retain profile` 的描述方向不一致。我们无需这些行为；不修改共享账户注册表，不依赖 profile 复用，不启用任何 capability，明确删除独立生成的 profile。普通 AppContainer，不冒称 LPAC/Win32k lockdown。
- 本项目真实实现只有一份合成 C++17 probe（Windows SDK / native APIs），独立 Windows workflow 构建；不是通用 arbitrary executable 或 command launcher，不修改产品/parser/owner SDK。没有私有数据、没有下载外部二进制。权限 ACL 仅对自己创建的独立 scratch 写入，不改用户或系统现存目录 ACL。

## 验收条件与实现设计

- GUID 唯一 profile，拒绝复用；CapabilityCount=0。临时根目录允许 user/SYSTEM/admin 完全权限，特定 profile SID 只读/执行；两个目录及文件分别显式 protected DACL，合成 denied 文件仅普通 user/SYSTEM/admin，无 profile SID。copy 一个刚编译的 probe 到独立 allowed 目录，仅允许读/执行。正常 parent positive control 能读两个 canary、能连接自己刚监听的本机临时端口；native child 检查真实 TokenIsAppContainer、TokenCapabilities、TokenAppContainerSid、只读成功和不同目录 ACL 拒绝、readonly write 拒绝、loopback connect WSAEACCES、Job membership 和额外进程拒绝。
- CreateProcessW STARTUPINFOEX security attribute，无继承句柄，最小 env，CREATE_SUSPENDED 后绑定原生 Job（active 1、128 MiB commit、5 CPU s、kill-on-close），核对真实 membership 后 resume，15 s watchdog；不碰别的进程。child 返回位掩码，成功必须全部为零。清理只删除自己刚创建的 profile+scratch；任何失败记录固定阶段和 numeric code、进程 exit 与 cleanup，不发布真实 SID、临时路径或 endpoint。不修改宿主全局 network isolation 规则或申请 loopback exemption。
- 未通过真实 Windows native differential 时，不能表述为完整 OS ACL/network 已验收；即使探针通过，也仅为生成的单一 canary/loopback、无能力 AppContainer 与 Job 的**原生机制资格**。下一步才是实际 pinned Python / PDFium / OCR runtime 的最小权限打包、限定读路径、无继承 pipe、worker transport/容量与同一真实扫描 fixture 对比。还要测支持的 Windows 版本、文件系统、设备/IPC、继承、失败回收、任何 OS 边界未知均不接私人原文。Windows hosted runner 无法代替用户机器最终权限/驱动/模型容量验证。

执行记录：本地 Linux 环境无 MSVC/Win32 kernel，不能将源码审阅或编译猜测算实际通过。专用 `.github/workflows/windows-appcontainer-probe.yml` 构建并运行，输出 artifact `appcontainer-synthetic.json`；以本提交之 PR #6 实际 job log、退出码、artifact 为准。未合并 main 或部署。
