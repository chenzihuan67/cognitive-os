# Cognitive OS 家庭 Windows 合并验收

把 ZIP 全部解压到一个新文件夹，用当前 Windows 普通用户双击根目录唯一的 Start-Windows.cmd。无需管理员权限、转发日志、启动旧包或登录第二个账号。窗口结束后自动关闭。旧版固定任务 4、5 和桥接服务不需要变更。

## 一次运行的范围

1. 使用已有 Python 和隔离 MCP 环境。优先使用 D 盘 cos-personal-mcp，其次使用现有桥接 venv，再退到系统 Python。缺少前提时保留可完成的结果。临时目录中的程序解压前核对 SHA-256。
2. 在临时目录中校验并复制现有 Antigravity 1.6.4。离线协议测试优先复用 PATH 中通过 SHA-256 核对的官方 Codex 0.180.0 原生客户端。缺少时临时下载官方 npm 的 Windows x64 归档（173,135,347 字节），验证大小和固定 SHA-512 后只解包指定路径的 codex.exe，再核对官方 SHA-256。不运行安装器。结束时清理临时程序，保留本机验收记录。
3. 验证 CPU 源码检索、1,100 行样本汇总、队列分段续跑、队列及运行时固定回归、MCP SDK、Antigravity ACP、Codex app-server 和临时队列移除。另跑 12 步 MCP 取消与断点恢复，在独立临时配置下用真实 agy 和本地模拟服务完成两次工具调用、无工具回显及 A/B 对照。离线部分不使用个人登录或商业推理。
4. 只在本机 Ollama 空闲且存在适用的小模型时验证推理。不下载模型，不强制卸载。分别记录 RTX 3090、正确回显、同一模型摘要匹配且显存占用大于零。游戏可能占用显存，选择空闲时启动即可。
5. 个人商业验证复用已有 v4 唯一占位。仅在前三次都在提交前停止、个人登录与订阅可核实、环境和权限隔离、没有额外扣费回退、两个额度窗口达到保留条件时，才允许一次无工具的 COS_READY。没有第二次生成或商业任务委派。任何占位后中断都不得重发。此项可能消耗个人订阅内的额度。
6. 本机在 %LOCALAPPDATA%\CognitiveOS-Personal-1 保存 windows-once.json 及已有的 echo.sqlite。前者复用本次诊断，后者防止重放。不要删除或修改防重放记录。代码不会创建启动项或更改稳定版及系统配置。

## 自动回传和判定

个人 GitHub CLI 仅向 chenzihuan67/cognitive-os 的 coordination/compute-relay-v1 分支发送固定枚举。compute-once.json 的 done 表示本次 13 个本地检查全部通过，partial 需逐项核对。compute-echo-v4.json 独立记录商业回显，只有 verified 和 complete 同时出现才通过。两种记录都不包含原始请求、回复、路径、标识、用量或账号资料。只接受预留的空状态或完全相同的已送达结果。程序不从 GitHub 获取任务、配置或执行指令。

退出码 0 表示两份结果均通过并确认送达，2 表示至少一项未通过或未确认送达。缺少记录不代表失败。旧 GPU 结果、托管 Windows 和本地模拟服务都不能代替本次实测。真实商业多轮测试按当前授权排除，不据此估算订阅节省。

## 开发复验

从干净的实验分支运行 python -B -m compute_lab.build_windows COS-Windows.zip。托管 Windows 工作流验证同一份包，使用 --smoke 及已核对的依赖，仅连接本地模拟服务，不运行 GPU、个人账号或 GitHub 状态写入。校验值见实验分支 Windows 工作流的 Windows ZIP SHA256。若要移除便携程序，只需删除解压文件夹。
