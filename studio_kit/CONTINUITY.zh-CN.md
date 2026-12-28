# Chat 与 Codex 共用的接续记录

只交接代码、证据和任务状态。登录会话、密钥、设备权限和本人文件不进入仓库。读本文及 project_lab/PROGRESS.md 末节，先查实验分支最新提交和单写者锁。历史记录不能证明此刻在线，不因连接状态未知而重装。

## 已有的家庭 Windows 证据

以下编号指向 [个人仓库 PR 6](https://github.com/chenzihuan67/cognitive-os/pull/6)。只描述记录当时的状态。

- [8005130328](https://github.com/chenzihuan67/cognitive-os/pull/6#issuecomment-8005130328) 已有实例启动、当前用户登录任务和签名版 1bd7537 启用。无法确定这次切换由何触发。
- [8006670766](https://github.com/chenzihuan67/cognitive-os/pull/6#issuecomment-8006670766) 通过原入口手动暂存签名版 a6588b3，监督进程完成切换并重新登录。
- [8021962355](https://github.com/chenzihuan67/cognitive-os/pull/6#issuecomment-8021962355) Windows 重启后短暂 502，恢复后正常双层认证、刷新合成结果，d02605b 就绪。
- [8022353061](https://github.com/chenzihuan67/cognitive-os/pull/6#issuecomment-8022353061) 已有监督进程自主拉取签名版 e9f0c1b 并就绪，外部 HTTPS 重新登录。未验真实模型推理。
- [8079686515](https://github.com/chenzihuan67/cognitive-os/pull/6#issuecomment-8079686515) 后续 Windows 协作者报告运行 bf16a932，候选 c1c03fb9 未部署。不能据此断定当前版本或两条记录描述同一实例。

## 复用顺序

1. 有现成授权连接的客户端只在获准时用已有 updateStatus 核对 active、previous、pending、trial、trusted、automatic、last_supervised_start 和 restart_hold。最近启动记录不证明现在在线。连接不明记 not_checked。不要索取登录材料，不把状态原文贴入仓库。
2. 安装沿用原签名、暂存、监督进程和回退。旧管理器与所选工作台是两份代码。当前实验提交未签名、未部署，不能交给旧更新器作为已批准版本。禁止用远程通道发送命令、传入路径、安装依赖或绕过签名。
3. 新管理工具在可信本机使用已有 ship_handoff。默认仍仅核对所选签名版本。可选固定自检命令为 `python -B -m cognitive_os.ship_handoff --instance "<已明确选择的可信实例目录>" --check-tools`。仅用于本人原有受信安装，不能选择外来目录。确认 CHECK 后复核版本，用已选核心和管理工具随附插件在临时合成工作区登记、派发、重开。子进程不接收实例目录或个人项目。结束再核对版本，变化则丢弃成功结果。没有服务启动、发布或正式项目写入。此入口不属于旧网页，不能假定已在家庭机安装。
4. verified 仅指当次合成任务通过。web_hook=false 时只可用本机控制台。B 缺可选组件时继续使用 E 和 J。现有 cos-tests-1 仅 accept、regression、mcp，relay_mcp 只读。远程开发、安装任意依赖、现场调试和小程序官方编译没有验收证据。当前任务禁止真实 Windows 调用、改通道或部署。
5. 交接时只记录版本、是否通过、未通过的固定阶段和下一项。原任务结果不明时先核对，不重发，不新建自动任务。

## 只核对版本（实验源码）

仅限已确认包含本次改动的新客户端，在新页面首次加载原控制台路径 `/remote-control#ship-status` 时生效。不要对旧客户端使用此链接，旧页面会忽略片段并照常读取工作台。已打开的普通控制台仅改变片段不会切换模式。原认证仍然必需。专页只调用 updateStatus，沿用原只读重试，不读取标签页待办、项目快照或设备诊断。普通控制台新增的单独版本按钮仅约束本次点击，不改变普通页面首次加载范围。

状态只反映这次查询。签名信任、允许自动更新、启动记录、待切换、试启动和重启暂缓均分别显示。不能据此判断当前 Codex 拥有连接或执行权限。此改动未部署。
