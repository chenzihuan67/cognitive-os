# 本地算力与外部 CLI 实验

私人 Codex 在 PR #6 候选 c1c03fb9ebe0457fce04fdcc5ead282f77092f15 上的独立插件。仅在可信、干净的实验副本中，从仓库根目录运行。Python 3.11+。没有自动安装、登录、服务、发布、记忆写入或默认商业推理。不要接入生产实例。

## 真实本地模型与额外验收

原有 mcp_server、relay_mcp 保持原权限。新增独立可选的标准输入输出服务。由可信宿主在仓库外指定一个全新专用状态目录、已安装的本地 Ollama 模型及固定任务。不得选择生产实例。安装依赖使用原隔离环境和官方 MCP SDK，不要将账号或令牌写入配置。

    python -B -m compute_lab.local_mcp --root /absolute/new/private-lab --task layout --model qwen3:0.6b

外部客户端可调用 cpu 及无参数的 advice。后者只向回环 Ollama 提交宿主指定的 check、review 或 layout。layout 先在 CPU 汇总固定公开回归样本，仅把计数交给本地模型建议下一项诊断。禁止商业回退、任意提示、文件路径、系统命令和由客户端选择模型。返回的文本只作建议，不能作为已验证的诊断、操作指令或最终验收。相同状态目录、标签及任务配置对应同一任务号，重启复用回执，包括不可用状态。变更模型内容后应使用新目录。使用专用客户端进程，避免把该服务作为它自己的提供方。

    python -B -m compute_lab.verify_local --model qwen3:0.6b

需要已安装的 Codex、SDK、模型及本地 Ollama。该命令明确允许一次本地 CPU 或 GPU 推理。Codex app-server 直接调用工具两次，随后 SDK 重新启动 MCP 服务并读回同一回执，核实只产生一个已完成队列任务。工具调用不等于 Codex 商业推理，不涉及个人订阅登录。命令不会拉取权重。

新回执带任务号、输入摘要及结果内容的完整性校验。若保存后终态更新前崩溃，同一任务再次 work 或 drain 时只补记终态，不重放。校验仅用于发现损坏或误拷贝，不能抵抗有权改写整个本地目录的操作者。缺少回执的 running 任务仍需核实进程和远程结果。旧无校验回执只在终态供宿主查看，local_mcp 返回 needs_review。外部调用取得成功响应后，先保存回执并完成持久化状态转换，再解除该提供方的暂停标志。若期间中断，保留暂停标志供本地核对。许可文件不可位于仓库内或通过文件符号链接提供，不能用日常用户主目录或仓库作为隔离登录目录。

### 对照实验

    python -B -m compute_lab.local_pair --model qwen3:0.6b --out /absolute/new/pair-results
    python -B -m compute_lab.pair series /absolute/paired-receipts

第一条只用于明确选择的本地实验，共八次本地生成，固定 11 行和扩增 110 行、AB 和 BA 两种顺序。A 读取原始公开标题，B 读取 CPU 已计算的统计结果，两组均校验最终 JSON。保持相同上下文、温度、输出上限、模型摘要及卸载策略。按项保存结果，在同一环境再次执行会复用已完成的项，结果未知时拒绝重试。真实日常计数直接用 CPU 即可。实验不经过付费模型或第二次 MCP 往返，不能推断订阅消耗或商业模型表现。

第二条只读同一模型的既有商业实验目录，每个子目录沿用 prepare 所定义的格式，另需 order 和回执中的 model_id 或 model。按规模分别统计两组正确数、顺序平衡、配对差中位数、缓存差异、面板漂移及缺失观测数量。拒绝重复会话、提示不一致或混合模型。工具轨迹依赖本地观测记录，输出不含会话号或原始回执。不会调用商业模型。维护成本另行记录依赖、修复和验收耗时，不能由令牌数折算。

## 开发自检和队列调度

### 在 Linux 上离线复核内置小程序的页面逻辑

在审阅过的完整源码根目录，用已有的系统工具手动选择独立组。

    python3 -E -B -S -X utf8 -m compute_lab.iterate --group mini

该组不接收项目、路径、脚本或网址。它在内存中生成微信和抖音的预约、三时段预约、目录以及两种配色。全部通过独立的原生标记、脚本和样式校验后，才逐份将已核对的固定页面脚本送入断网隔离进程。每个组合都从原生标记取按钮绑定，模拟 Page 和同步 setData，逐步比对写入次数、写入内容和页面状态，包括新开页面。不会加载工作区、外来工程、平台 SDK 或启动官方编译。

需要可信 Linux 系统提供 /usr/bin/bwrap、/usr/lib、/usr/lib64 和 PATH 中的 Node（已验 Node 24）。可执行文件的真实路径及上级目录须归 root 所有且组与其他用户不可写。子进程仅只读挂载系统库和 Node，不挂载源码或个人目录。工具不可用、用户命名空间无法确认文件归属或隔离启动失败时，保留未执行或未确认结果，不直接从宿主启动 Node。每次最多等待五秒，输出有上限。

按工作室 P 的双端核对页查找 suites 内同名项，例如 wechat/booking3/blue，并逐端对照完整 ZIP 的 sha256。结果只覆盖相同内容的内置逻辑。mismatch 的 step 从 1 开始，event 为按钮处理函数或 open。任一失败整组返回非零，未运行的组合保留 not_run。official_compilation 固定为 not_run。没有验证渲染、框架异步语义或实机。

### 工作室及核心回归

需要复查工作室时，可以在已经审核的完整源码副本中运行专用组。它只接受固定选项，试用压缩包不含源码测试。

    python -E -B -S -X utf8 -m compute_lab.iterate --group studio

该组在临时合成实例中分别检查冷备与恢复、回退中断和回执防重、升级暂缓、静态任务归档与防重、手动接管及历史变更核对、两端编译输入准备和重开、退出交接、回执重开、宿主自检、签名版本选择流程及网页上传续办、断线续办和升级状态。恢复测试只在本机回环地址短时运行合成接口。网页脚本在 Node 中使用模拟页面。没有连接家庭设备、签名、安装、编译或调用模型。原有默认组、核心工作流和 MCP 工具范围不变。

每组单独报告。进程必须成功退出，统计必须完整且达到该组最低用例数，跳过、待办和预期失败都不能充当通过。缺 Node 时三组网页检查显示 unavailable。一个分组失败后继续其余独立检查，最终返回非零。只核对固定模块及数量，不会借此验证源码的来源。请保留可信版本和本轮摘要，勿把本机回归作为 Windows 或正式交付回执。

日常改代码后，可信宿主可直接用 Cognitive OS 处理当前副本的真实回归。只在已审核的实验副本中用独立测试环境运行。不要对未知来源的代码运行测试。测试按当前系统用户权限执行，临时目录并不提供操作系统级隔离。

    python -B -m compute_lab.iterate

默认逐组运行插件 Python、核心 Python 和两个固定 Node 测试文件。仅修改插件时可加 `--group plugin`，需要复核核心和 Node 时用 `--group core`。插件测试完整覆盖需要独立环境的 mcp 1.29.0。可选依赖缺失或平台不匹配造成的跳过单列。实验分支 Windows 工作流复用同一核心回归入口。未更改家庭电脑的启动程序。

每组在独立临时目录设置用户环境，输出交给原有 JobQueue 做本地统计。结果仅含测试数量、耗时、日志字节数、固定 Windows 检查状态及必要的已知测试模块名。遇到多个子测试失败且总数无法核对时保留失败标题计数，拒绝推算通过数。进程退出异常、没有有效通过项、输出超限或汇总不可信均返回非零退出码，后续独立组仍可运行。只接受固定分组，不接受外部命令，不向 MCP 客户端开放整套测试，也不请求模型推理。详细错误在开发者按需单独复查对应模块时查看。

原有 MCP 白名单回归仍限队列和运行时两组。只有进程正常退出且单份 unittest 汇总确认至少 10 项全部通过才算成功。队列保存规范化统计，不保留任意错误尾行。

日常可用独立 Python 环境执行一条命令。它会在临时实例中运行队列及运行时回归、查找 work_once、统计 1100 行固定样本，重新打开队列并验证实际可用的两个客户端。不会提交商业推理请求。需要已安装的官方 MCP Python SDK 及相应原生 CLI。只在可信实验副本运行。

    python -B -m compute_lab.develop --strict

已安装客户端不全时可去掉 --strict，检查每项 status。可重复传 --log 本地文件，最多 16 项，每项 256 KiB。文件留在本地，临时实例保存处理中的明文，输出仅包含这些文件的数字摘要。triage 解析单次 unittest 汇总或 Node 的 TAP、ℹ 汇总。普通模式中，日志统计成功后还要另看 failed 和 skipped。严格模式也检查输入日志中是否出现失败或零项通过，遇到任一情况就返回非零退出码。日志中的常用 ANSI 颜色标记、UTF-8 BOM 和 Windows 换行可以保留。混合多个测试结果时请按每次运行分别提供日志。摘要只保留数量，不能恢复诊断详情。未知格式或数量冲突返回 invalid_evidence，后续任务可以继续。

filter 和 search 最多保留 20 条命中，每条最长 200 字符。裁剪后仍保留匹配的原文字段和原行号。compact 按去掉行首尾空白后的完整内容去重，最多给出 16 条样例，长行保留首尾。裁剪或省略时 truncated 为 true。

状态查询按任务号读取一行，不加载整张历史表。可在隔离副本运行 `python -B -m compute_lab.bench_status`，使用临时队列和模拟历史数据检查返回值、耗时和 Python 分配峰值。峰值仅指一次查询期间由 tracemalloc 记录的分配。没有已登录客户端或模型请求。

直接复用已有专用目录时，submit 多项后执行以下命令。默认每批最多 32 项，上限 128。drain 不跨过正在执行的任务，也不自动启动模型。stop 为 owner_required 时由宿主根据已有授权 work 指定任务，随后可再次 drain。结构化结果由 status 获取。用相同任务 ID 恢复。

    python -B -m compute_lab drain --root "$HOME/cos-compute-lab" --limit 32

client 操作只接受 {"provider":"codex"}、{"provider":"antigravity"} 或 {"provider":"sdk"}。Codex 启动独立 app-server，在无模型轮次的临时线程内调用白名单 MCP 工具。Antigravity 使用 acp initialize 和隔离的 mcp list，核对协议与配置，未创建登录会话。sdk 经 stdio 调用真实 CPU 工具。商业客户端不能从 MCP 反向触发 client、drain 或 advice。独立的 python -B -m compute_lab.exec_contract 使用真实 Codex exec 及一次性回环合成响应，校验 stdin、JSONL 与业务回显。无模型推理，不能作为订阅额度证据。

### 在等待外部授权时继续本地工作

已有队列的 FIFO、执行中屏障和审批要求保持原样。只对明确独立、没有前置依赖的工作使用下面的入口。它复用原 JobQueue，每批使用插件专用目录下独立的 cpu-批号 子目录，不读取主队列任务，不会把未授权任务改成其他任务。只接受 32 位小写十六进制批号。请使用有访问限制的私有状态目录，批次内的输入和结果明文保存在本地。

    echo '[{"op":"difference","data":{"values":[37,9]}},{"op":"layout_report","data":{"rows":110}}]' | python -B -m compute_lab.independent --root "$HOME/cos-compute-lab" --batch 1234567890abcdef1234567890abcdef
    python -B -m compute_lab.independent --root "$HOME/cos-compute-lab" --batch 1234567890abcdef1234567890abcdef --resume

默认一次完成最多 32 个独立操作，输入数组总计不超过 512000 字节。可用 --limit 限制本次开始的任务数。原子发布整个批次后才开始执行。重复提交相同批号必须匹配原内容和顺序。传 --resume 只使用已保存的批次。遇到已持久化结果会核对完整性，不会重做。没有可核对结果的执行中任务会阻止该批次继续，其他独立批次仍可运行。失败的日志项单独标记并继续后续计算。完成且无失败的退出码为 0，失败或拒绝为 1，分批未结束或正在执行为 2。

只接受单项 CPU 操作，不允许客户端、模型或嵌套批次。只有在可信副本上显式指定 --allow-tests 才能包含一次固定的队列和运行时测试，恢复时也必须显式允许。始终不接收任意命令。此入口只供可信宿主使用。

MCP 的 cpu 工具可用 op=bundle 和 data={"tasks":[{"op":"difference","data":{"values":[37,9]}},{"op":"layout_report","data":{}}]} 将 1 到 16 个独立计算合并成一次往返。它不持久化任务，不允许测试、推理、命令或嵌套。先检查所有输入，任务数组最多 256 KiB。结果值的 JSON 总预算为 64 KiB。查看每项 status，invalid_evidence 或 output_limit 不影响后续项。failed 表示未能得到结果值的项数，日志中的失败数仍看该项 value.failed。合并往返不会自动减少商业订阅用量。

### 路由和可插拔适配

CPU 请求只做输入校验后入队，领取后才做实际计算。低难度 advice 的 work --model auto 从本地 Ollama 目录筛选小于 8 GB 的已安装标签，优先已有显存驻留，再按体积和名称排序。最多核对三个候选的文本能力。继续使用原 ollama_adapter，仅对最终模型调用一次 generate_text。显存驻留不保证执行设备。该选项与 accept --model auto 的专用 Qwen 硬件验收分开。

高难度且公开的 auto 请求可在原有 --permit 文件内使用 {"offers":[...]}。每项保留单任务授权全部字段，另需 tasks（仅 check 或 review 的列表）、reliability_percent（1 至 100 的整数）、reserve（非负且与 remaining 同单位）、extra_fee_micros（只能是整数 0）。由可信宿主核实账号、能力、可靠性和额度后生成，调用方声明不能证明计费事实。未核实就不给许可。不得将真实许可放进仓库、MCP 或模型上下文。

先排除不匹配任务、已暂停、未安装、过期、不可用、收费或余量不足的候选，再按可靠性和各自相对剩余额度选择，平局以名称确定。调用后即使发生限流也不改投其他厂商。旧版单许可仍可用。费用和余量检查只约束本次调用，不保证账号没有其他并发消耗。

可信 Python 宿主可在进程内用 dispatch.register(name, Adapter) 注册已审计实现。接口为原生 binary 名称、args(固定提示) 返回参数数组和 stdin 字节、parse(输出) 返回答案和用量。默认探测 --help。不要从用户数据动态导入模块。另一个进程需要相同注册。退出进程即卸载注册，不影响核心。Claude Code 和 Gemini CLI 尚未登记或验证。

### 验收证据的适用范围

本分支中的旧版 Windows Relay 压缩包固定了各自源码，不会随分支更新。新功能从本实验分支源码执行，不需要安装接入包、启动常驻进程或更改用户全局配置。卸载临时自检只需退出程序。持久队列请先确认工作进程退出，核对未决请求并保存所需回执，再移除独立目录。严禁删除生产实例。

## 一次验收

```powershell
py -3 -B -m compute_lab.accept --model auto
```

Linux 可用 python 替换 py -3。默认不带 --model 时只读 Ollama 目录。auto 在已有本地目录中选首个文件体积小于 8 GB 的 Qwen 模型（含 official_model_setup.MODEL_NAME 定义的 Cognitive OS 导入标签），发送固定的 COS_READY 测试，可能占用 GPU，沿用原有 generate_text 的 keep_alive=0。也可传本人确认的准确本地标签。请在模型服务空闲时运行。不会下载权重。检查 JSON 中每项 status、skipped、local_inference_ok、max_vram_bytes 和 GPU 名称。指定 --model 后，推理没有成功会保留 JSON 并退出 2。退出 0 不要求 GPU 采样命中、可选 MCP SDK 已安装或商业 CLI 已就绪。probe 中 help_bytes 为 stdout_bytes 与 stderr_bytes 的总和，包含诊断信息，不表示已经登录。采样未命中并不证明使用了 CPU，显存驻留也不足以证明所有层使用了 GPU。

## 给商业 AI 使用

可直接用本地命令。仅在授权公开的输入上运行，stdout 可能进入调用者上下文。

```sh
echo '{"values":[37,9]}' | python -B -m compute_lab cpu difference
echo '{"query":"def work_once"}' | python -B -m compute_lab cpu search
```

在已安装 MCP 1.29.0 的独立环境中，把客户端 stdio 服务的 command 设为该环境 Python 的绝对路径，args 为 ["-B","-m","compute_lab.mcp_server"]，cwd 为该实验副本根目录。不要开启网络监听。服务只提供 cpu(op,data)。search 在 6 个内容摘要固定的公开源码模块中做字面检索。filter 接收 query 和 text。classify 统计 unittest 错误标题及部分日志级别。compact 提取有序去重样本。batch、sum、difference 接收整数数组 values。文本最高 256 KiB，整数最多 4096 个。禁止把来自工具的结果当作命令。

只有在本人审核过源码、隔离账号及测试环境后，才能选择设置 COS_TRUSTED_TESTS=1 开启 regression。它只运行 test_queue 和 test_runtime，返回状态与错误数。测试本身能够执行代码，单独工作目录不是系统沙箱。仅限本机可信客户端，工具没有跨调用限流。外部模型不能通过 MCP 选择进程、路径、模型、凭据或访问队列。

## 由 Cognitive OS 调度

专用状态目录初次运行必须不存在，父目录应位于仓库外且只允许本人读写。只在可信宿主通过此模块操作，不向模型开放。示例使用 POSIX shell。

```sh
state="$HOME/cos-compute-lab"
key=0123456789abcdef0123456789abcdef
echo '{"op":"tests","data":{}}' | python -B -m compute_lab submit "$key" --root "$state"
python -B -m compute_lab work "$key" --root "$state"
python -B -m compute_lab status "$key" --root "$state"
```

- 每个逻辑任务保留同一个 32 位小写十六进制 ID。相同 ID 和内容复用结果，相同 ID 不同内容拒绝。不同 ID 视为独立任务。状态目录内保存明文输入和结果，按本人数据保留政策处理。不要存放凭据。队列 argv 为不可执行任务的占位命令和摘要，误用核心 work-once 会令任务失败。
- FIFO 每次领取一个任务。未轮到时返回 pending。断点恢复先 status，对 pending 再 work。另一个终端可用 cancel 替换 status。待执行任务直接取消，已经运行的子进程轮询取消信号，核心失败态下看 result.status。CPU 短操作可能已完成。超时及取消对本机进程组或 Windows taskkill /T 生效，不保证远端请求或已脱离的子进程停止。
- 崩溃后 running 阻止继续执行。核对回执、供应商状态及进程树，确认全部停止后才可用 confirm-stopped 替换 status。只标 interrupted，不会重放。非成功外部调用留下对应供应商的 .hold 文件，核对费用、重置时间和任务结果后由本人移除。不要自动清锁或重试。不要用 CLI 退出码代替任务状态。
- op 可为上述 CPU 操作、tests、probe 或 advice。probe 的 data 为 {"provider":"codex"} 或 {"provider":"antigravity"}，只检查帮助。Windows 只接受原生 exe。advice 只接受预设的公开测试任务，如 {"task":"check","difficulty":"low","provider":"auto","privacy":"local"}。check 校验固定回显，review 请求解释未知结果为何不能重试。禁止自定义提示、仓库内容及私有数据外发。
- auto 对低难度使用本地 Ollama，在 work 时传 --model 和已安装标签。高难度且 public 才可由宿主的单任务许可选择外部提供方。可显式指定 ollama、codex 或 antigravity。没有自动升级、备用付费路径或循环委派。新增提供方通过 dispatch.register 注册参数构造与结果解析，并补原生帮助探测、费用检查和拒绝测试。
- 商业调用默认阻断。仅当能独立证实个人订阅、余量、无收费回退、专用受限系统账号、可信原生程序及隔离登录配置时，可信宿主才可在 work 使用 --permit 指向仓库外的 JSON。字段见 jobs.permitted，包含本次 id、digest、provider、隔离 profile 绝对路径、未来 300 秒以内的 Unix 秒 expires、正整数 remaining，以及 personal_subscription_only、paid_fallback_disabled、reliable 三项真实确认。它是宿主声明，不是供应商账单验证、数字签名或 OS 沙箱。不能确认时不要授权。禁止个人日常 HOME、API key、未审查的 MCP 配置或公司账号。CLI 可能自行访问 OS 凭据或系统配置。外部回执必须人工复核。

## 验收记录与卸载

基线和边界见 docs/architecture.md 与三方交接。首版代码提交 b3c48fdbf10cce664218328da376c1337750b5e8。Linux Python 3.12.14 和 MCP 1.29.0 下 18 项通过，纯标准库 16 项通过、2 项 MCP 跳过。原有 Python 回归 574 项跳过 77，零错误和失败，Node 14/14。真实 MCP 客户端调用固定测试通过。另用临时模拟可执行程序验证两类 CLI 回传和重复抑制。只实际调用 Codex 帮助。首版 Linux 验收不覆盖真实商业推理、订阅用量、Windows 和 3090。未更改 main 或 PR 分支，未签名部署。

停用客户端条目，确认队列和进程已停止，撤销专用授权，保留待核对回执。移走 compute_lab 并按需归档独立状态目录。已在临时导出副本移走插件，原队列与运行时 10 项测试通过。无核心迁移。

## Windows 反馈修正

7770686 的 Windows 交接报告确认精确标签可完成本地回显，自动选择漏掉官方导入标签，且 agy 帮助写入标准错误。修正后可从仓库根目录使用 python -B -m unittest discover -s compute_lab -v 或上方一次验收命令。Linux 23 项通过，纯标准库 21 项通过、2 项可选协议测试跳过。修正后的 Windows 实机自动选择和 agy 输出分流仍需复验。

## Windows MCP 独立验收

在已审核的实验分支仓库根目录使用 Python 3.11+，运行一次即可。

```powershell
py -3 -I -B .\compute_lab\check_mcp.py
```

该命令新建临时虚拟环境，从 PyPI 安装 requirements-oss-lab.txt 指定的 mcp==1.29.0 及其依赖（仅二进制轮子，传递依赖未锁定）。需要网络和可用的 venv、pip。系统 Python 与商业客户端配置不变。仅做本地协议验证，不注册常驻服务。标准测试通过 SDK 的真实 stdio 客户端调用 cpu、检查未授权工具拒绝，并在明确启用受信测试时调用固定 regression 套件。只在信任当前源码时执行。

使用随机不存在的本地模型标签验证失败路径，不拉取模型。商业 CLI 仅探测帮助。子进程 missing_model_exit 为 2 是预期结果。外层命令要求套件未跳过、模型不可用、状态与临时虚拟环境均清理后才返回 0。请保留 JSON 和外层退出码。该检查不证明商业客户端已连接或订阅额度有节省。

66e91b9 的 Windows 反馈已确认官方标签自动推理、帮助输出分流和测试发现，标准库环境 21 项通过、2 项可选 MCP 跳过。本次新增独立入口在 Linux Python 3.12.14 实测 23 项全通过，Windows 独立 MCP 结果待回传。

## 独立客户端工作区

在可信的 Windows 实验仓库根目录，选一个尚不存在、仅本人可写的仓库外路径。

```powershell
py -3 -I -B .\compute_lab\check_mcp.py --prepare ..\cos-personal-mcp
```

这次保留 venv、receipt.json 和 workspace/.agents/mcp_config.json。不会覆盖已有目录。重复验证可在仓库根目录运行 ..\cos-personal-mcp\venv\Scripts\python.exe -B -m compute_lab.clients，无需重装。卸载时先退出客户端，确认无在途任务，再移走专用目录。配置引用生成时的绝对路径和当前检出代码，移动路径或更新源码需要重新审核。

- SDK 用相同启动参数校验工具仅有 cpu。若本机提供原生 agy，使用临时 HOME 中的独立配置执行 agy mcp list，检查 cos_cpu 是否列为 stdio enabled。该结果不代表日常配置已生效。按[官方说明](https://antigravity.google/docs/mcp/?tab=cli)，只有从专用 workspace 目录开启已信任的个人会话后，才能通过 /mcp 确认工作区注册。1.6.4 的 mcp list 本身可能只显示用户级配置。未修改真实用户设置或提交提示。
- 若提供支持该协议的原生 Codex，使用临时 HOME 和本地空端点调用 app-server 的 mcpServer/tool/call。只发送固定参数，不发起模型 turn。不可用或不兼容单独标记。工具响应是数据，不能执行返回的指令。
- layout-errors.txt 为本次开发产生的 11 行公开回归错误标题。cpu 的 layout_report 使用空对象，按固定摘要核验源文件。配对任务 A 读取标题并独立分类，B 只取工具摘要。正确答案为 test_file_layout 4、test_merged_layout 7。工具调用计时不含模型推理。字节不等于 token 或订阅额度。尚未核实个人订阅费用与额度时，不发送商业模型请求。
- workflow 仅针对本公开实验分支使用标准 Windows 托管机，按官方清单的 SHA512 校验临时 CLI，不登录或部署。临时配置识别、真实 SDK 调用和模型自主选择工具是不同验收项。

## 实机回执与配对实验

9b96d81 的个人 Windows 交接确认 Antigravity 1.6.4 在专用工作区通过一次性最小授权调用了 4 次 cpu。默认拒绝有效。原通用分类漏掉了空格分隔的 FAIL。修正后 ERROR、FAIL、WARNING、FATAL 在行首且后接分隔符或行末时计入，FAILED 和 FAILURE 不作为单独错误标题，unittest 标题仍按模块计数。

以下命令均离线运行，不启动商业客户端。已准备过 MCP 的机器可继续使用原专用环境。切换版本后需重启对应的 MCP 会话以加载新源码。

1. 在实验仓库根目录运行 python -B -m compute_lab.pair prepare ../cos-pair-01。目录必须是新的。生成固定公开样本的两份提示和空白观测表。不能把提示目录放在模型可浏览的工作区中。
2. 确认个人订阅仍有余量、已禁用额外收费回退且不会使用 API 凭据后才做真实测试。不确定时停在离线准备。使用同一账号、版本、模型、推理强度和空白上下文，确保无其他并发请求。每组新建独立会话，仅读取相应提示，禁止访问答案、文件、终端、网络工具或其他智能体。A 无工具，B 仅批准 mcp(cos_cpu/cpu)，实际只调用一次 layout_report。用 CLI 的 JSON 输出保存为 A.json、B.json，保存在配对目录内。不得提交原始回执、设置或会话 ID。
3. 本地核对实际工具轨迹后填写 notes.json。same_account_model_settings 和 no_concurrent_usage 必须属实。A.tools 为 []，B.tools 为 ["cos_cpu/cpu:layout_report"]。两组 interventions 为实际人工干预次数，remaining_percent 为同一口径的 [开始剩余百分比,结束剩余百分比]。不可见或跨刷新时保留 null。自动评分依赖操作人核实工具轨迹，无法仅靠最终回答证明工具来源。
4. 运行 python -B -m compute_lab.pair score ../cos-pair-01。只汇总正确性、用时、可见 Token、人工干预和观测到的剩余额度变化。A_minus_B 为有符号差值，quota_used_pp 单位为百分点。负数表示 B 较多。仅在正确性一致且两组正确时讨论效率。模板固定和 SDK 维护成本另记，单个小样本不能推断长期节省。重复时使用独立新目录并交换顺序。

## 离线批处理与额度口径

在 Windows 双击 compute_lab/Offline.cmd，或从仓库根目录运行 python -B -S -m compute_lab.batch。仅需 Python 标准库，报告另存到用户目录 CognitiveOS-reports。不会调用商业模型或读取账号。可显式传 --receipts 指定原有 11 行实验目录进行本机重算，只保存汇总结果。

11 行来自真实测试标题，110、550、1100 行是同一固定样本加批次号的扩增数据，不能当作独立故障。每组在本地 CPU 重复 11 次，报告中位耗时。MCP 的 layout_report 可选 rows 参数，仅接受以上四档。SDK 和 Codex 客户端检查同步覆盖四档。pair prepare 的 --rows 选项只生成材料，没有自动推理、重试或费用。商业实验的输入规模受 CLI 参数与模型限制，未验证大提示时不可使用命令行拼接发送。

A_minus_B.total_tokens 只做供应商总数的差，不重复加缓存读取或思维量。display_delta_A_minus_B_pp 为各组额度表面板变化的差，quota_attributable 恒为 false，A_minus_B.quota_used_pp 留空。notes.order 可记 AB 或 BA，若有首尾读数，display_gap_pp 报告两次会话间的显示漂移。自动评分分别标记缓存读取不一致和结构化回答冲突。不要用额外的 schema 后处理轮次代替原始输出。单轮不能证明额度拐点。对确定性聚合直接采用 CPU，已有摘要时无需再次委派模型。

## Windows fixed test relay (cos-tests-1)

Extract the reviewed snapshot to a permanent personal folder. Double-click
**Start.cmd** in the bundle (in a checkout, **compute_lab\Start.cmd**).
Requires the existing D:\AI\Projects\cos-personal-mcp\venv, agy.exe, and a
personal GitHub CLI login for chenzihuan67 with contents write access.
Do not provide API keys. Uses no AI turns, installs nothing and opens no port.
Leave the visible console running. Close it to disconnect. To uninstall, close
the isolated workspace, remove the extracted copy and, after all jobs are
terminal, %LOCALAPPDATA%\CognitiveOS-TestRelay-v1. No startup task is installed.
Public Git history remains. Relaunching from the same path keeps replay protection.

The foreground worker checks the **public** coordination/compute-relay-v1
branch of chenzihuan67/cognitive-os every minute (connection errors back off
to 15 minutes). Only compute-relay.json changes, with blob SHA preconditions.
Only repo writers can enqueue. The repository and all its writers must be
trusted to request the fixed, bundled tests. They cannot specify code, paths,
arguments, URLs, models, prompts or updates. Public fields include sequence,
deadline, profile, transient random claim, status and pass/fail/unavailable
per check. No private logs, identities of devices or billing details. Commit
times are public. This tests the bundled version only, never a new remote HEAD.
Use a single machine. Keep the local files and executable search path trusted.

Dispatchers use the personal GitHub connector. Read the branch file first.
After done or interrupted only, increment seq, replace expires with a Unix UTC
deadline within eight days and CAS update the file with a [skip ci] message.
Never modify a running slot. Example shape (replace expired values):

    {"catalog":"cos-tests-1","seq":2,"job":"accept","expires":1700000000,"state":"pending"}

- regression runs the bundled queue and runtime suites.
- mcp checks the Antigravity CLI registry in a disposable profile and exercises
  CPU arithmetic and four log sizes with the official stdio SDK.
- accept combines them. Success requires done and all requested checks pass.

The SQLite journal retries delivery without rerunning tests. After an ambiguous
crash a matching running claim becomes interrupted. New reservations allow at most three claim attempts
for the identical pending blob with the same random claim. A durable barrier
precedes execution. Legacy ambiguous entries still fail closed. Expired tasks
are never executed. These data records do not authorize source writes. Source
changes still require the separate project writer lock.

Antigravity can read the latest local result through cos_cpu/test_status and
use cos_cpu/cpu in %LOCALAPPDATA%\CognitiveOS-TestRelay-v1\workspace.
The status tool cannot submit tasks. The worker does not control an open chat,
log in as the user or ask a model to process a prompt. Running Start.cmd
--verify performs only the offline checks and never accesses GitHub.

### Optional Windows sign-in launch

The experimental Connect-Windows.cmd first checks its pinned local cache,
then an adjacent Windows-Bridge-v2.zip. Both must match the same SHA-256 as
the published blob. A bad local copy stops the launcher. With neither copy,
the single-file launcher reads the pinned blob. Existing installed bridges
are never updated by this change.

Use a personal, non-elevated Windows session. Download install_windows.py
from a reviewed commit. Run py -3 -I -B install_windows.py --install-and-start.
The installer uses the adjacent Windows-Relay-retry1.zip or downloads the
same GitHub snapshot and verifies SHA-256 before extraction. It checks the
personal gh login, repository permissions and the existing isolated MCP
environment. It starts a visible console and adds one current-user Startup
entry named Cognitive OS - fixed tests.cmd. No system service, privileged
account, unattended model calls or network listener is installed.

Run py -3 -I -B install_windows.py --disable to remove only that matching
entry. Close the visible worker to stop it. Retain the journal until the
mailbox is terminal. Remove the dedicated folder under LOCALAPPDATA when
uninstalling. The --smoke option uses a temporary profile without changing
real startup settings or contacting the mailbox.

### 家庭 Windows 一次性验收

第 4、5 号固定测试已经回传。第 4 号识别 RTX 3090 并完成本地推理，未确认当次显存。第 5 号确认自动领取。两次 agy_mcp 使用真实 CLI、回环模拟模型与真实 CPU 工具。旧桥仅执行固定测试，不能接收提示、程序、更新或商业调用。以下程序必须在个人 Windows 会话本地启动一次。保持原桥、全局配置、写锁和稳定版不变。

- 从实验分支干净检出目录用 python -I -B compute_lab/build_personal.py ../checks.zip 构建。解压交付包后以普通用户双击 Run-Checks.cmd，保留旁边的 application.zip。启动器在临时目录校验并解包，复用既有 mcp 1.29.0 环境和官方 1.6.4 Windows x64 agy。没有安装、开机任务或云端下发。不要删除进度目录重跑。
- 电脑空闲时，用已安装的本地 Qwen 回显 COS_READY。保留模型 12 秒并立即核对 /api/ps 的名称、摘要和显存。多卡、模型占用、采样缺失或零值均不签发显存通过。等待 Ollama 自身释放，避免卸载其他作业。
- 真实调用只经 agy 原生登录。检查程序摘要、用户设置、全局定制、登录状态、个人 Google AI Pro 或 Ultra 标识和一致的个人 Gmail，以及 Gemini 五小时和周两个窗口。每次提交前两者均须至少剩余 20%，且不临近重置。额外扣费开启、API 凭据环境、身份或用量无法确认时停止。每次使用临时 --settings 显式禁用 useG1Credits。仅调用现有订阅，仍会消耗订阅额度。CLI 可能保留自己的会话历史和正常的系统元数据。工具策略拒绝文件读写、命令、网址访问，工作目录不含仓库或私人文件。该入口不开放给队列、MCP 或其他模型。
- 总上限四个独立会话，按 AB、BA 依次运行相同 110 行样本（公开回归标题重复十次），固定 gemini-4-neon-high 和 high。A 直接计数，B 仅一次 cos_cpu/cpu 的 layout_report。检查原生 stream-json 的许可模式、模型、工具、参数、真实工具返回和最终答案。SQLite 先预留再执行，中断或结果不明时拒绝重试。初次结束后再次打开只尝试投递已有结论。
- 本地 %LOCALAPPDATA%\CognitiveOS-Personal-1\report.json 保存显存字节、正确率、耗时、Token、缓存和面板变化。SQLite 保存断点和会话摘要。外部并发、计量延迟不受控制。跨重置不计差，不推断订阅节省。程序仅以个人 gh 身份对 coordination/compute-relay-v1 上独立的 compute-personal.json 用最新 blob 做条件写入。公开层只有固定检查状态与原因码，无账号、原文、路径、Token、额度或原始回执。退出码 0 为全部通过且回读确认，2 为部分通过或受阻且回读确认，3 为尚未确认投递。
- 验证用例见 test_personal.py。Windows CI 在临时用户目录执行同一压缩包 --smoke，使用真实 agy 和本地模拟响应端，不接触家庭登录、显卡或回传文件。使用结束后可移除解压目录。保留本地记录可防止重复消费。停用旧桥仍按原有 Disable-Windows.cmd 说明操作。

参考 [Antigravity 计费规则](https://antigravity.google/docs/plans/)、[无头执行与事件](https://antigravity.google/docs/cli/headless/)、[权限](https://antigravity.google/docs/permissions/)、[定制加载路径](https://antigravity.google/docs/customization-discovery/)。用量结构与公开的 [TaskbarQuota 用例](https://github.com/zioder/TaskbarQuota/blob/HEAD/tests/TaskbarQuota.Tests/AntigravityProviderTests.cs) 和 [agy-hud 用例](https://github.com/franksde/agy-hud/blob/HEAD/test/usageCommand.test.ts) 交叉核对，未引入其代码或依赖。真实账户字段仍须在家庭机器验证。

### 家庭验收回传恢复（Personal-Checks-v2）

沿用同一个 Windows 用户锁、进度库和 compute-personal.json。运行时先找 v1 或 v2 已保存的终态，找到后只补交相同结果。远端已有终态时也不再启动检查。首次本地执行会先写入 started，经本机确认后再执行。显卡的三个状态码单独回传为 gpu_checked，随后才进入原有个人订阅检查。启动状态的归属不明、终态冲突或身份不符时禁止接管。仅报告状态的网络操作可在 4、12、30 秒后重试，每次重新核对写入人、回执和 blob。没有任何从 GitHub 读取待执行命令的接口。模型请求从不随投递重发。

程序优先使用解压后的 application.zip。单独启动 Run-Checks.cmd 时，若旁边没有该文件，才从个人仓库读取固定 v2 文件，内层压缩包必须匹配启动器内置的 SHA-256 才会解压运行。未安装 SDK 时可用现有 Windows Python 3.11+ 补交现有回执，不会触发安装。CI 同时测试本次从源码构建的包和随附的固定交付件。

### 分开验证额度、商业模型和工具调用

常规计算的默认路径仍是 CPU。读取订阅状态不会启动模型。个人 Windows 入口 `compute_lab.model_check` 默认只检查登录、当前额度及额外扣费开关。只有宿主独立选择 `--echo` 才可能向同一账号发送一次固定的 COS_READY 验证请求。没有仓库内容、日志或待办，禁用全部 MCP、命令、文件和网址权限。接受回显还要求指定模型、单轮、无工具轨迹、有效用量和正确响应。单独记录本地尝试，结果不明时拒绝重放。此入口不接收远程指令，不写家庭回执，不启动 GPU 测试或配对实验，不通过普通任务自动触发。

额度解析支持 `agy usage --json` 的直接 groups 和 command.data.groups 格式、以及 `agy usage` 的 Quota 表。只读取同一 Gemini Models 分组的五小时与每周窗口。模型名由实际会话核对，不依赖用量说明的措辞。表内 JST 使用 UTC+9；其他未知时区不猜测。日期缺失仅在满额时可作尚未开始计时处理。拒绝重复、禁用和矛盾的额度数据。读取失败或不支持的结构最多追加一次普通用量查询，不以生成请求试探。账户与付费条件独立核验，只有百分比不能授权推理。

诊断区分 CLI 读取失败（usage_read）、普通表格缺失或无效（usage_table）、数据冲突（usage_conflict）、账号（identity）、订阅（plan）、额外扣费（credits）、余量（reserve）和刷新边界（reset）。旧版 meter 记录保留原义。旧验收包和既有终态不会被源码更新改写。历史调用和配对结果只能说明对应版本及样本的行为。离线回环不证明商业模型实测或订阅节省。

参考 [官方 CLI 用量说明](https://antigravity.google/docs/cli/commands/usage/) 和 [CodexBar 公开用量样例](https://github.com/steipete/CodexBar/blob/HEAD/Tests/CodexBarTests/AntigravityCLIUsageReportTests.swift)。回归测试使用合成时间和数值。

### Windows 单次直调与未提交恢复

当前 v4 单文件只恢复前三次均在提交前停止的情况。必须在同一用户下依次找到 held/profile、held/usage_table 和 held/identity 三条记录及完整但为空的 model_check 表。恢复时保留旧行，另存 v4 结果，并继续使用同一张请求占位表。若先前已提交、占位、记录不明或缺失，禁止从恢复入口再次生成。

实测 agy 1.6.4 在隔离空目录运行用量查询后，会生成 0 字节的 `~/.gemini/config/mcp_config.json`。此时原生工具报告没有已配置的 MCP 服务。旧封装误将空文件解析为 JSON，在旧综合验收中显示 meter，在 v1 直调中显示 profile。该现象可复现，历史回执不足以唯一确定家庭主机的触发项。现在只对这个默认位置的 0 字节普通文件按无服务处理，不写入或删除配置。拒绝链接、其他位置的空 MCP 文件、无效非空 JSON 和启用的服务。查询前后都核验配置。新增脱敏原因码区分环境、设置、权限、自定义内容与 MCP，分别为 profile_env、profile_settings、profile_permissions、profile_custom、profile_mcp。

在实验目录运行 `python -B -m compute_lab.build_echo Verify-Antigravity.cmd` 可生成一个可读文件。构建使用现有校验函数及固定参数，没有网络下载。文件只需在已有个人登录的 Windows 用户下启动一次。它复用 Python 3.11+ 和已校验的 agy 1.6.4，不安装软件、不启动桥接服务、不读取任务、不改变登录、启动项或全局设置。传入 `--self-test` 仅检查封装，不访问账号，也不提交回显。

本机先检查账号、设置及最新额度。直调使用 `agy login --status` 和官方推荐的脚本接口 `agy usage --json`。依据 JSON 对象中 Gemini 的两个窗口计算余量，不依赖终端列宽和显示时区。对于没有套餐名的个人账户，另核对两个第三方模型窗口作为内含额度证据，不调用这些模型。空输出或空对象仅允许再读一次 `agy usage --output-format text`。如有禁用、重复、矛盾或不完整的数据，停止验证。多流混杂不作为有效 JSON。子进程单独关闭 CLI 自动更新，并在用量查询后再次核对原生文件。没有显示套餐名称时，仅当原生登录独立标明单一个人 Gmail，且 Gemini 和 Claude/GPT 两组都完整显示按周及五小时的内含额度时，才允许使用这一特征核验。依据 [官方用量页面](https://antigravity.google/docs/cli/commands/usage/) 和 [套餐规则](https://antigravity.google/docs/plans/)，团队版的第三方模型按量结算。百分比本身不能核验身份。拒绝第三方计费、组织账号、额外积分开关和额度不明情形。保留至少 20% 的调用前余量门槛，禁止跨临近刷新窗口启动。只在新空目录进行一次指定模型的 COS_READY 回显，禁用命令、文件、网络工具和 MCP。检查同一个会话内的事件、零工具、单轮、正确回答和正的用量字段。调用不通过调度器，不执行实际工作。

本地 `%LOCALAPPDATA%\CognitiveOS-Personal-1\echo.sqlite` 在请求前占位。任何不明结果均不重放。状态传输发生在检查之后，通过个人 gh 仅向协调分支的 compute-echo-v4.json 写入 catalog、state、reason 三个固定枚举字段。必须匹配空白回执和最新 blob，不覆盖已有终态。网络超时仅重试投递。verified/complete 表示这次本机单轮回显通过，held 表示未提交新请求，unconfirmed 表示无法确认回显。此文件不接受命令，旧任务和旧验收结果均保留。托管测试只使用合成账号与本地回环，不证明订阅实测。

v2 回执中的 usage_table 只表明用量表未被接受，无法据此判断账号、可用额度或原始输出格式。v3 的 usage_shape 表示未识别输出格式，usage_windows 表示找不到完整窗口，usage_conflict 表示读到相互冲突、无效或禁用的信息。结构化输入对照 [Google 官方说明](https://antigravity.google/docs/cli/commands/usage/)、[CodexBar 用例](https://github.com/steipete/CodexBar/blob/HEAD/Tests/CodexBarTests/AntigravityCLIUsageReportTests.swift) 和 [agy-hud 用例](https://github.com/franksde/agy-hud/blob/HEAD/test/usageCommand.test.ts) 验证。单测只包含自行构造的数据，不收集个人账号输出。

v3 的 identity 同时覆盖原生登录状态读取失败和账号核验未通过。旧格式未覆盖个人 Gmail 后的 `(Google OAuth).`，用合成样本可复现误拒。v4 仅对 `Signed in as` 行增加这一种确切后缀，继续独立核对个人账号及内含额度。拒绝未知后缀和组织、企业或 API Key 身份。登录命令不成功返回 login_read，个人登录行格式不符返回 login_format，其他身份冲突保留 identity。只回传枚举，不能从旧状态反推出用户实际输出。参考 [官方认证说明](https://antigravity.google/docs/cli/reference/)、[官方仓库公开报告 #2646](https://github.com/google-antigravity/antigravity-cli/issues/2646) 与 [1.6.4 的用例报告](https://github.com/EstebanForge/pi-extensions/issues/81)。公开报告仅作格式样本。

### 本地长时间运行验收

准备好已有的 MCP SDK 后，运行 `python -B -m compute_lab.soak` 快速核对 12 个步骤。添加 `--90min` 可在同一条真实 stdio 连接中检验长时间空闲后的响应、跨 5 分钟的合成许可失效、取消持久化、队列重开、封存结果中断后的恢复和状态清理。每一步都对比独立预期值，输出一行 JSON。合成许可只经过资格检查，不用于派发。所有数据、队列与客户端均在本机，禁止推理，未测商业响应时间和订阅费用。
