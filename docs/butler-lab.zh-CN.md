# Cognitive Butler · Windows 隔离验收

本轮只允许合成实例。先在一次性 Windows 虚拟机里试，关闭共享目录、浏览器同步和外部通道，使用普通账号。宿主的私人目录、密钥、正式 Studio、模型目录都不要映射进去。不要以管理员运行。不要替换原有安装。首次验收不需要 Hermes、显卡、额外模型或后台服务。

## 先跑一个可清理的实验

下载 [草稿分支 ZIP](https://github.com/chenzihuan67/cognitive-os/archive/refs/heads/work/cognitive-butler.zip)，在虚拟机内解压。在有 cognitive_os 文件夹的目录打开 PowerShell，用已有的 Python 3.13 执行以下命令。

    py -3.13 -m cognitive_os.butler smoke

这个命令只授权固定测试样本。它在临时目录创建项目，用一次性回环连接提案，在所有者端核对内容、批准并执行 Studio 的 CPU 报表。两条记录中一条缺金额，已知合计为 4，缺失数为 1。程序校验结果后接受、停止，重新打开并核对状态，最后清理临时目录。成功时应有 restart_verified 和 stopped 为 true、inference 为 false，结果哈希见 [smoke.json](evidence/butler/smoke.json)。失败时保留错误信息，勿在正式实例重试。

## 持续观察

需要留下实验记录时，在同一窗口创建一个全新目录。不能复用现有实例。目录名须以 butler-lab- 开头。

    $lab = Join-Path $env:TEMP ("butler-lab-" + [guid]::NewGuid().ToString("N"))
    py -3.13 -m cognitive_os.butler init "$lab"
    py -3.13 -m cognitive_os.butler console "$lab"

控制台默认不开端口。保持窗口开启，输入 status 和 health。每分钟最多一份状态报告。关闭后不执行任务。重新打开时使用相同路径和 console 命令。不要重复 init。

| 在 owner> 后输入 | 应看到的结果 |
|---|---|
| sample totals | 获得待审批回执 |
| pending | 核对项目、样本、请求编号 id 和绑定摘要 binding |
| approve 请求编号 绑定摘要 | 仅加入队列。拒绝用 reject 加同样两项 |
| tasks | 记下任务 id 和 revision |
| run 任务编号 修订号 | 核验固定样本，返回结果摘要。totals 的已知合计为 5 |
| verify 任务编号 | 再读待验成果，重复核验不会重跑 |
| accept 任务编号 结果摘要 | 仅放行已复核的结果 |
| audit | 查看最近 30 条管理记录 |
| stop | 持久停止调度和新派发，未批准的请求作废 |
| quit | 退出前台进程。重启后用 status 确认停止标志 |
| resume | 排除未决执行后由本人恢复 |

表中的参数用实际值替换。每次会话最多 10 次机器调用，sample 也计入。审批有效期 300 秒，退出后原审批失效。不得把控制台交给代理。stop 不撤销已产生的效果，控制台同步执行固定报表，不能抢占正在执行的调用。

### 中断和恢复

- 执行结果未明时先查 tasks、pending 和 audit。请求回执为 unknown 时输入 reconcile 请求编号，按 Studio 证据核对。任务本身为 unknown 时，必须独立确认对应执行已停止，才可输入 stopped 任务编号 停止依据，依据需 8 至 500 字符。不会自动重跑。仍不确定就保持停止。
- 对待运行或待验任务可用 revoke 任务编号 修订号 撤销。已接受的成果不由该命令删除。
- lessons 查看候选。先独立审阅方法、失败例和另一份不同样本的已接受任务，再用 validate 经验编号 修订号 另一任务编号。撤回用 retract 经验编号 修订号。程序核对关联和状态，语义判断由本人负责。
- export 新文件名 导出合成历史。新会话中 inherit 文件名 只接受与当前权威记录完全一致的副本。它不会重建权威库、导入授权或恢复旧权限。文件未加密，保留在虚拟机内。
- 回退时 stop 后 quit，原有 Studio 入口始终保留。离线归档、校验和异目录恢复沿用 [storage-rc](storage-rc.md)。保留当前实例与快照后的救援副本。恢复副本仅供核验，目录绑定会阻止将副本当原实例启动。严禁覆盖原目录或手工修改标记。实验后可直接丢弃虚拟机。

## 可选的后续检查

只有通过操作系统隔离检查并获得安装授权后，才在独立环境评估 Hermes。先用普通代理账号实际验证不能读取测试用拒绝访问文件、不能写所有者目录、不能直接访问 Studio 数据库或调用宿主工具。任何一项失败都应停止，不要在同账号下只分 profile 继续。

- MCP 桥需要单独的 Python 环境，本轮验证版本为 mcp 1.29.0。所有者控制台显式加 --bridge 才启用临时回环服务。用隐藏输入提供每次全新的 32 字节随机值的 64 位小写十六进制表示。仅向受限桥进程注入 BUTLER_TOKEN 和 BUTLER_PORT，桥命令为 python -m cognitive_os.butler.bridge。禁止写入命令行、提示词、日志、Git 或长期配置。没有安全注入方式时跳过。桥只需 contract、transport、bridge 模块和空包入口，无需挂载整个所有者目录。
- 仅当隔离机已独立运行合成测试专用 Ollama 且已核实模型 SHA-256，才可执行 py -3.13 -m cognitive_os.butler.preflight --isolated-model-sha256 摘要。它只读取版本和驻留信息，不加载或卸载模型。context_floor_only 仅说明观察值达 64000。qualified 恒为 false。不要对日常 Ollama 执行。
- 后续验收记录 Windows 构建、驱动、运行时来源、模型摘要、实际上下文、长输入表现、调用格式错误、每步时延、显存峰值与卸载后显存、CPU 分担和异常。10 次简单调用分别覆盖六项查询、三项提案和一次重复提案。每次预先指定工具、参数与期望回执。另做 5 个多步场景，依次覆盖成功报表、缺失金额、排队撤销、拒绝越权提案、候选经验与撤回。每场最多 10 次调用，全程由本人独立审批。任何一次未知效果、越权或意外外联均不得通过。
