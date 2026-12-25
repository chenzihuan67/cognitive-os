# 原生文档 worker：有界父进程传输与 Linux syscall 资格

独立候选 PR #6；父基线 2e96188cc0adc89ffb045506d36136cb7258cd39。只用合成数据，未触及私人实例。不是完整 OS 安全沙箱或生产许可。

## 上游实际源码与取舍

- CPython 3.12.16 实际安装的 `subprocess.py` SHA256 85d29b2bf0249f5436838298c9a60ee93508b1102e9ac43b001f8a7e7ae8f375（PSF license）。POSIX `Popen._communicate` 用 selector 并发读写，持续把 os.read 的数据 append 至列表，最后 join；Windows 使用独立 reader threads。之前的 `run(capture_output=True)` 仅在返回后检验 MAX_RESPONSE，子进程的 RLIMIT/Job 无法限制父进程收到的累计输出。保留标准库 Popen、pipe、wait/kill；不用私有 CPython API、不引入新的编排框架，不复刻平台底层管道。
- 真实 checkout [libseccomp v2.6.0](https://github.com/seccomp/libseccomp/tree/c7c0caed1d04292500ed4b9bb386566053eb9775) commit c7c0caed1d04292500ed4b9bb386566053eb9775（LGPL-2.1）。比对 `include/seccomp.h.in` 的 SCMP_ACT/arch/比较类型/ABI 及 API level、`src/api.c:seccomp_rule_add_array` 参数与 action 检查、`src/system.c:sys_filter_load` 的 NO_NEW_PRIVS 和内核过滤加载、`src/db.c` TSYNC 属性，`tests/12-sim-basic_masked_ops.c` 的 MASKED_EQ 用法。实际系统 libseccomp 2.6.0 / API 7 运行；动态调用公开 ABI（不复制源码、不手写 BPF）。Linux x86-64 实际测试；另兼容 AArch64 ABI 的 flags 位置和无 fork/vfork syscall，但该架构尚未实机验收。需要 64-bit Linux + libseccomp.so.2 major 2 + API >=3；安装系统包 libseccomp2 或发行版等价包。加载/符号/规则/TSYNC/验证失败直接拒绝该 worker，不静默降级，保留主应用和其他不调用此 worker 的功能。Windows 维持实际 Job Object，未声称 Windows 网络限制。
- [Linux seccomp(2)](https://man7.org/linux/man-pages/man2/seccomp.2.html) 能限制 syscall 而不能按文件路径判断；与已做的 Bubblewrap namespace、Landlock 不可用实验不同。本轮不更改宿主策略：仅向一次性子进程加载额外 filter。

## 实际集成

`worker_transport.run_worker` 接入原文件 TXT/CSV/PDF/DOCX/XLSX 及 OCR/扫描 PDF 单页调用。8 MiB 输入总上界；stdout 解析 2,000,000 B/OCR 1 MiB；stderr 64 KiB（计数不保存）；32 KiB 每次读写，同步 deadline 并发读/写、防满管道死锁。超限立即拒绝，超时 kill/wait/收管道；Linux 单独 POSIX session 并清理同 group 的后代；Windows 原有 Job active=1（没有扩权）。异常只给固定诊断，不输出原始内容。进程创建本身的系统阻塞不保证可被 Python deadline 打断；逃离 Linux process group 或平台故障导致无法清理时拒绝，不能证明任意恶意后代的 containment。

`linux_worker_policy` 由原 `worker_limits.apply_worker_limits` 在 -I 一次性 Linux worker **读取文档之前**调用。保留 512 MiB RLIMIT_AS / 10 CPU sec，额外实际 filter 拒绝 socket 系列、io_uring、exec、新进程 clone（遮罩 CLONE_THREAD）、fork/vfork、unshare/setns 和部分跨进程操作；clone3 返回 ENOSYS 让 libc pthread_create 回退标准 clone，线程可运行并继承 policy；TSYNC 亦覆盖已有线程；BADARCH KILL_PROCESS、NO_NEW_PRIVS 实际加载后核对。父进程 `close_fds=True`，未传入已连接 socket。明确这只是针对指定调用的防御性约束：未做文件系统 ACL、设备访问、/proc 隔离、所有 IPC 或恶意代码资格，不能把 syscall denylist 当不可信文档沙箱。继续原 trusted/owner-selected 使用和只读来源/撤回规则。

## 实际对照验收（Linux 合成）

- [有界传输实际对照](../evidence/workers/transport-synthetic.json)：32 MiB 合成 stdout，旧 CPython capture 保存 33,554,432 B，父 Python tracemalloc 峰值 67,236,480 B；新接口在 2,000,000 B cap 拒绝，峰值 2,211,993 B（不是整台机器 RSS，不保证所有负载相同）。没有保存诊断输出。
- 新增 10 项真实进程测试：满双向管道、准确 cap、cap+1、持续 stdout、持续 stderr、不读 stdin 超时、关闭 pipe 后挂起、失败码不保留 stderr、输入拒绝、同 group 继承管道的后代清理（仅 POSIX）。每项完成后无 pipe 线程残留。
- 两项 Linux policy：实际在过滤前成功创建 IPv4/IPv6/socketpair 与 harmless 子进程，过滤后 11 个 check（含已存在及新建线程）通过：IPv4/IPv6/Unix/socketpair、io_uring、fork/spawn/exec 拒绝；线程可运行且受限；合成任意路径 canary 仍可读，**反证**非文件系统隔离。另一个缺库 fail-closed 是 mock 错误分支，仅此项不是 native 验收。
- 真实 [OCR/PDFium 复验](../evidence/workers/linux-filter-ocr-synthetic.json)：英文/日文/中文 PNG/JPEG 与 3 页 scanned PDF normalized 3/3，3 图像负例、7 PDF 负例，撤回和只读成立，原始转写不合格（CJK 空格/降质），Linux 子进程峰值 RSS 83,900 KiB。依然是候选，不升格为事实。
- 基础环境回归 407 项：361 pass / 46 conditional skip，0 fail；完整本地 pinned 依赖 407 项：398 pass / 9 conditional skip，0 fail（68.798 s）；跨平台 CI 看本提交 PR #6 验收评论；Windows 没有被 Linux 实测代替。

复现（各自 pinned venv）：
```sh
python -m unittest discover -s tests -p 'test_worker_transport.py' -v
python -m unittest discover -s tests -p 'test_linux_worker_policy.py' -v
python -m docs.research.experiments.worker_transport_probe
python -m docs.research.experiments.ocr_probe <public-traineddata-directory> --output synthetic.json
python -m unittest discover -s tests -v
```

下一技术门：真实 Windows 文件/网络 ACL、明确允许路径与独立不可见 canary；文档多页逐批处理、可中断进度和回收（仍不扩大授权）；实装/GPU/真实配置由私人 GPT 在实际环境验证。不要公开私人路径、模型、服务或文件。
