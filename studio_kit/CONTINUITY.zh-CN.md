# Chat 与 Codex 共用的接续记录

只交接代码、证据和任务状态。登录会话、密钥、设备权限和本人文件不进入仓库。读本文及 project_lab/PROGRESS.md 末节，先查实验分支最新提交和单写者锁。历史记录不能证明此刻在线，不因连接状态未知而重装。

## 跨端接单与验收（接 15ffa87）

优先看 [接单与验收](WINDOWS-EXCHANGE.zh-CN.md) 和实验分支的 `studio_kit/WINDOWS-TASK.json`。先确认实际执行位置、任务来源和已有用户授权。仅 Windows 本机会话领取，云端只派发、审阅和验收。自动接续由各自客户端负责，仓库记录不能唤醒另一台机器。正在执行或已回传的任务不得重复执行。首单仅核对回执，暂不升级。

## Windows 本机已接续（2026-12-29，接 c6b33e3）

本机已读到 bf16a932、上一版 3aa3bad2。两版签名、文件和 qualified 记录通过。已选核心与实验插件在普通 Windows 临时工作区自检 verified，web_hook=false，沿用本机控制台。沙箱限制硬链接，详见 project_lab/PROGRESS.md 末节。未升级、未重启。下次优先核实已有备份和恢复条件，勿重复安装或将历史记录当作实时状态。

## Windows 本机从这里接续（接 65fb35c）

项目目标是复用已装的个人工作室，核实当前版本、更新条件、故障恢复和本机开发能力。沿用原签名、启动任务和回退机制。先完成独立工作，只有本人必须处理的事项才集中反馈。暂停小程序、商业 API 和学习等旁支。下文和早期进度中的授权、暂停和部署状态只描述当时的会话。以当前用户指示和实际可用的执行环境为准，文档不授予权限。

1. 先分清执行位置。能在桌面看到对话、网关登录页有响应、能读仓库，都不能证明命令在家庭 Windows 上运行。云端 Linux 不尝试本机路径。不要求用户转交旧聊天、登录材料或配置，不导入浏览器数据。个人工程以外的资料、其他项目、公司资源、额外费用和外部模型都不在范围内。
2. 本机会话只用用户明确选择的个人开发目录和已确认的 Ship 实例路径。只读比对个人仓库归属，不输出远程 URL 或账户信息。核对 `chenzihuan67/cognitive-os` 的 `experiment/video-understanding-20261227` 最新提交、本文件、`project_lab/PROGRESS.md` 末节、PR #6 和交接分支三方协议。受信的 Git 或 GitHub 客户端可按分支或提交直接读取文件，不需要把旧开发目录切换到实验分支。不要根据目录名推断版本，不扫描其他位置。
3. 在独立临时目录从同一已核实提交提取下列八个文件，保留相对路径。可用 git -c core.autocrlf=false archive 选择这些路径，避免 Windows 自动转换换行后与原始 blob 不一致。核对来源和内容，勿在旧工作树中覆盖文件。只用已有的可信本机 Python 3.11+。不安装依赖，不执行下载的项目脚本或原实例中的程序。

```text
check_instance.py
cognitive_os/__init__.py
cognitive_os/policy.py
cognitive_os/private_state.py
cognitive_os/ship_handoff.py
cognitive_os/ship_update.py
cognitive_os/vault_candidate.py
cognitive_os/vault_history.py
```

在这个临时目录，使用已确认的原实例绝对路径作为 `$instance`，执行一次固定检查。缺少必要条件时报告未核实，不自动初始化。不要使用旧版 `ship_update` 的构造流程代替此命令，它可能迁移版本库。

```powershell
python -E -B -S -X utf8 -m cognitive_os.ship_handoff --metadata-only --instance "$instance"
```

4. 仅核对归属标记和版本库。检查配置文件类型，不打开其内容，不读取业务库、密钥、个人项目、诊断日志或发布包。只支持原版普通 SQLite 回滚日志布局。遇到 WAL、残留日志、重定向、归属不符、锁定或记录异常时保留原状，不重发、不做恢复。退出码 1 且 `unavailable` 表示无法核实。
5. 退出码 0 且 `recorded` 表示读到同一事务的版本记录。active 和 previous 只显示前八位，空值表示没有对应选择。last_matches_selection 用完整提交号比较，空值表示无从比较。pending、trial、legacy_request 任一为真需先核清原切换状态。automatic 只代表开关，last_start 只代表上次启动记录。另可按确切任务名 `Cognitive OS Managed Ship` 只查状态，不读取启动参数、不重启。签名、备份、可回退性、在线状态、实际开发权限都需要单独证据。不要凭 ready 或 CI 通过就执行升级。
6. 在已授权的本机开发目录内继续独立调试和合成验证。实际更新前核实目标、原信任链、现有备份与回退条件，禁止用未签名实验代码覆盖安装。不要新建远控或修改原通道。写入前遵守 `handoff/three-ai-collaboration-20261226` 分支 `docs/COLLABORATION-THREE-AI.zh-CN.md` 单写者协议，仅在 RELEASED 时按最新 blob 一次 CAS、认领回读，冲突停止。所有实验和协调提交带 `[skip ci]`，复核锁和预期 HEAD，提交回读、交接并释放自有锁。不得修改 main、稳定分支或 CI。把非敏感进度留在本项目，避免下次重新询问。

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
4. verified 仅指当次合成任务通过。web_hook=false 时只可用本机控制台。B 缺可选组件时继续使用 E 和 J。现有 cos-tests-1 仅 accept、regression、mcp，relay_mcp 只读。远程开发、安装任意依赖、现场调试和小程序官方编译没有验收证据。该轮离线验证未调用真实 Windows、改通道或部署。
5. 交接时只记录版本、是否通过、未通过的固定阶段和下一项。原任务结果不明时先核对，不重发，不新建自动任务。

## 只核对版本（实验源码）

仅限已确认包含本次改动的新客户端，在新页面首次加载原控制台路径 `/remote-control#ship-status` 时生效。不要对旧客户端使用此链接，旧页面会忽略片段并照常读取工作台。已打开的普通控制台仅改变片段不会切换模式。原认证仍然必需。专页只调用 updateStatus，沿用原只读重试，不读取标签页待办、项目快照或设备诊断。普通控制台新增的单独版本按钮仅约束本次点击，不改变普通页面首次加载范围。

状态只反映这次查询。签名信任、允许自动更新、启动记录、待切换、试启动和重启暂缓均分别显示。不能据此判断当前 Codex 拥有连接或执行权限。此改动未部署。

## 旧工作室接手结论（接 949ebbd）

核对了 PR #6 记录对应的 e9f0c1b 和 bf16a932 源码。旧版的页面和接口要分开判断。

| 能力 | 可复用的范围 | 限制 |
|---|---|---|
| 只查更新状态 | 已经具备有效授权的受信客户端只调用 updateStatus，参数为空 | 两版普通控制台均先请求 diagnostics 和 snapshot。不能用旧网页打开新片段来保证只读版本 |
| 签名安装 | updateStage 仅暂存通过原信任校验的发布包。自动切换还要经过本机监督进程、暂缓检查和资格检查 | 信任文件存在不等于本次验签通过。automatic 不代表监督进程当前运行或启用了发布跟随 |
| 引擎 | 两版可启动原配置下的已有引擎，bf16a932 另有个人角色专用的固定引擎和模型配置流程 | 无通用开发依赖安装器。本轮未调用 |
| 调试与开发 | 既有应用任务状态和限定诊断，另有固定测试 relay | 没有任意工程变更、调试器控制或远程 host-check。测试角色的接手回执也不授予这些能力 |

受信宿主可以复用源码模块 `studio_kit.ship_status.read_status(call)`。只向宿主委托一次固定操作，传输和身份校验仍由原客户端负责。模块不提供网络、地址、认证、文件、提交任务或重试入口。只保留版本及固定状态，丢弃发布列表和异常原文。服务端会核对运行中任务、传输及重启恢复设置，并按原机制记录调用。若不允许这些状态检查，不能发起实机查询。

- reported 表示收到格式有效的结果。blocked 是保守暂缓判断。no_pending 表示没有待切换项。qualification_unconfirmed 表示仍须由原管理程序核验。没有任何结果能证明设备持续在线或本会话已获开发授权。
- 真实连接前只需一次协调。由本人在原有受信客户端完成正常登录并允许该客户端仅核对版本及更新状态。不要发送口令、密钥、登录会话或私人内容。如果当前客户端没有对本会话开放的受信接口，普通网页登录不会赋予 Codex 权限。后续安装需要受信签名交付和明确部署许可，开发与调试还需单独限定工程和允许的操作。当前不做这些更改。
