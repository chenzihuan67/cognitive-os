# cognitive-os
An extensible local platform for independent AI applications and private data.

## 需求与实际交付

[累计需求与能力交付台账](docs/PRODUCT-CAPABILITY-REGISTER.zh-CN.md) · [任务优先的工作台设计及使用验收](docs/TASK-FIRST-UX.zh-CN.md)。接手、迭代与验收时先读台账；既有要求按并集继承，实验不等于产品交付。

## Ship 实装入口（Windows）

[当前实装指南与历史需求对应表](docs/SHIP-RELEASE.zh-CN.md) · 双击 `start-ship.cmd`，同一私人实例统一入口访问工作台、资料、模型资产、对话和多模型实验室。不需要先下载模型，不会自动清理旧目录。实际版本及 CI 以 PR #6 验收记录为准。

## 开始使用

需要 Python 3.11 或更高版本，依赖均来自标准库。在 Windows CMD 中进入刚克隆的 cognitive-os 目录，执行：

```bat
py -3 check_instance.py examples\demo\instance.toml
py -3 init_instance.py "..\..\Instances\personal"
py -3 check_instance.py "..\..\Instances\personal\instance.toml"
```

上述相对位置适用于把仓库放在 `Projects/cognitive-os` 的布局。也可以传入自选的绝对路径。初始化器创建独立的私人实例及空登记册，重复执行会检查现有配置。合成示例可作为添加第一个项目时的参考。

## Git 管理范围

| 位置 | 保存内容 | 管理方式 |
|---|---|---|
| Projects/cognitive-os | 平台源码、接口说明、合成示例、测试 | 本仓库 |
| Instances/personal | 实例配置、来源资料、人工纠正与项目工作区 | 本机私有，独立备份 |
| Software | 各应用及其依赖 | 按上游项目独立更新 |
| Resources | 可共享的模型等大文件 | 由实例在本机管理 |

在仓库目录运行 `python -m unittest discover -s tests` 验证改动。公开示例统一放在 examples 下。新增运行适配器时将命令行、网页或桌面端共同需要的逻辑放在核心模块中。

[架构图与扩展边界](docs/architecture.md)

## 统一运行入口（第一阶段）

```bat
py -3 -m cognitive_os.cli check examples\demo\instance.toml
py -3 -m cognitive_os.cli plan examples\demo\instance.toml assistant
```

plan 只解析登记信息，不执行程序或创建目录。run 只允许在仓库之外的私人实例中运行已登记项目。首次运行前可在私人 instance.toml 中添加一个无资料授权的测试项目（保留已有配置，不重复添加同名表）：

```toml
[projects.smoke_test]
runtime = "external"
workspace = "projects/smoke_test"
read_collections = []
resources = []
```

```bat
py -3 -m cognitive_os.cli run "..\..\Instances\personal\instance.toml" smoke_test -- py -3 -c "from pathlib import Path; Path('result.txt').write_text('ok')"
```

结果保存在私人实例的 projects/smoke_test/result.txt。外部程序以当前用户权限执行；只能运行可信命令。资料授权与资源需求目前只是登记和计划，不是操作系统访问控制或 GPU 锁。命令行、计划输出可能包含本地路径，不应发布。GPU 协调、个人记忆数据库和完整应用 API 仍是后续扩展。

## 本机资源发现

```bat
py -3 -m cognitive_os.cli inventory --root "..\.." --disk C:/ --disk D:/ --disk E:/
```

只读输出 JSON，包括 CPU 逻辑核心数、Python、NVIDIA 显卡型号及实时显存、驱动版本、指定磁盘容量和候选软件路径。未发现的软件或设备不代表一定没有安装；CUDA 编译器仅检查 PATH，驱动存在不等于模型可运行。不会递归扫描文件、写入实例或上传报告。输出含本机路径，应保留在私人范围。

## 私人持久任务队列（手动执行）

在已有私人实例中登记 smoke_test（见上文），然后在 CMD 中执行：

```bat
py -3 -m cognitive_os.cli enqueue "..\..\Instances\personal\instance.toml" smoke_test -- py -3 -c "from pathlib import Path; Path('queued.txt').write_text('ok')"
py -3 -m cognitive_os.cli jobs "..\..\Instances\personal\instance.toml"
py -3 -m cognitive_os.cli work-once "..\..\Instances\personal\instance.toml"
py -3 -m cognitive_os.cli jobs "..\..\Instances\personal\instance.toml"
```

enqueue 只登记，不启动程序。work-once 前台执行一个任务；同一私人实例只允许一个队列任务处于 running。任务状态及命令保存在实例 .cognitive-os/jobs.sqlite3（不在 Git 仓库），子进程输出仍在终端。cancel INSTANCE JOB_ID 只取消 pending；异常退出可能留下 running，必须确认原 worker 及子进程全部结束后才可执行 mark-interrupted INSTANCE JOB_ID --confirm-worker-stopped。不会自动重试。jobs 返回状态而不返回命令参数；数据库仍可能含私人命令，不应上传。不要把密钥放在命令参数中。

队列尚不控制 GPU、手动 run 或其他外部程序；不是沙箱。没有后台服务、自动启动、超时终止或日志持久化。当前阶段使用标准库 SQLite，未来可替换存储实现。

## 浏览器控制台（初期操作 UI）

Windows 默认目录布局下双击 start-dashboard.cmd，或从仓库根目录执行：

```bat
py -3 -m cognitive_os.cli dashboard "..\..\Instances\personal\instance.toml" --root "..\.." --disk C:/ --disk D:/ --disk E:/
```

在 Chrome 打开 http://127.0.0.1:8765/ 。启动时若队列数据库不存在，会按现有队列逻辑初始化它；页面默认读取状态；显式点击按钮才登记项目、提交或执行任务。不启动模型或自动 Worker。每 10 秒自动刷新。/api/status 提供同一状态的 JSON。只监听 IPv4 loopback，拒绝其他 Host 和显式跨站请求；操作要求同源 Origin 与随机表单令牌，无外部静态资源。该服务没有用户认证，不是可部署到公网的 Web 服务。关闭 CMD 或 Ctrl+C 停止。可通过 --port 指定空闲端口，通过 --open 打开系统默认浏览器。

### 首次网页自检

点击“提交自检任务”，自动登记私人实例 smoke_test 项目并提交固定的 Python 自检任务；点击“执行下一项”，前台执行队列最早的等待任务。刷新后可查看状态；成功产物位于私人实例 projects/smoke_test/smoke-*.txt。也可先点击“登记测试项目”。重复登记不会覆盖原配置；不要同时手工编辑 instance.toml。页面不接受任意命令文本，但执行下一项也可能执行已由 CLI 登记的可信程序。仅在确认队列内容后执行。关闭服务前等待正在执行的任务完成。此阶段没有后台自动 Worker 或 GPU 调度。

## GPU 监测与首个模型适配器

控制台新增 GPU 利用率、温度和功耗（不支持的读数显示未知）及默认 Stable Diffusion 检查点目录的文件名、容量。发现文件不等于加载或验证模型；不扫描其他目录，不读取模型内容。

在可信的本机 AUTOMATIC1111 WebUI 中启用 --api（保留原启动参数），使用默认 127.0.0.1:7860，不添加 --listen 或 --share。启动后控制台显示 API ready；点击“提交 SD 样图推理”，再点击“执行下一项”。使用当前加载模型生成一张 512×512、12 步的固定蓝色陶瓷杯样图，保存到私人 projects/sd_sample/sample-*.png。WebUI 输出格式须为 PNG。不发送任何私人资料，不更改模型选项，不自动安装或启动 WebUI。API 调用超时不代表服务端推理已停止；失败后先检查 WebUI 再重试。GPU 使用由 WebUI 自身决定，尚无 GPU 预留、抢占或自动后台执行。仅使用本机可信 WebUI。

## 本地语言模型：Ollama

独立运行引擎放在 Software/Ollama，模型放在 Resources/Models/Ollama。Windows NVIDIA 独立 CLI 可从官方发布页下载 ollama-windows-amd64.zip，解压到 Software/Ollama（ollama.exe 应直接位于该目录）。运行仓库 start-ollama.cmd，保留该 CMD 服务窗口。启动脚本限制 loopback、关闭云端功能、单模型并行及 8192 tokens 上下文。

另开 CMD，用该目录下 ollama.exe 执行 pull qwen3.5:9b。模型下载需联网；推理接口仅访问 127.0.0.1:11434。若端口已有服务，不要继续下载或提交任务，先确认服务归属。控制台语言模型中心发现已安装模型后，提交固定中文自检，再执行下一项，结果保存于私人 projects/llm_sample/sample-*.json。请求完成后 keep_alive=0，要求 Ollama 卸载模型；不代表 GPU 调度已实现。模型、软件和私人结果均不进入公开仓库。CLI 可直接运行 ollama run qwen3.5:9b 体验多轮对话。暂未实现网页自由聊天、长期记忆、资料导入或后台 Worker。

## 无窗口启动与服务管理（第一阶段）

先停止旧版前台控制台和手动启动的 Ollama（等待所有推理完成）。从仓库双击 start-local.cmd：启动隐藏控制台并打开浏览器，启动器退出。旧 start-dashboard.cmd、start-ollama.cmd 仍可用于排障。网页“后台服务管理”可启动本机 Ollama，保留原模型目录和本地限制，显示由本控制台启动或外部启动。只允许停止本进程实际启动、仍存活的 Ollama 进程树，不接管外部服务，不按进程名杀进程。停止是强制停止，必须确认外部 API/CLI 推理已结束；浏览器操作与队列执行互斥，队列 running 时拒绝停止。关闭控制台按钮同时停止其管理的 Ollama；关闭浏览器不停止后台。控制台异常崩溃或被强制结束可能遗留 Ollama，需要人工核对。尚无自动重启、开机自启、Stable Diffusion 后台启停、GPU 调度或独立 Worker。服务与控制台日志保存在私人 .cognitive-os/logs 下；网页只读显示最近 32 KiB，不自动轮转，勿公开。现有 CMD 启动的外部服务仍需在原窗口停止。更新仓库前使用网页关闭控制台，不要在任务执行时更新。

## 多模型实验室

控制台进入“打开多模型实验室与结果”。选择已安装模型和中文生成或语义相似度测试；调用 /api/show 检查能力，不自动下载模型。文本测试固定题目、8192 上下文、最多1024生成 token；GPT-OSS 使用 low 思考，其他支持 thinking 的模型关闭思考以便快速自检。不同模型的思考策略不同，不应据此视为公平性能排名。向量测试只记录维数和两组余弦相似度，不是完整向量索引。点击提交并尝试立即执行：仅当本任务是 FIFO 队首且没有运行任务时执行，否则留在队列中。结果保存在既有私人 llm_sample 工作区，实验室提供只读 JSON 链接。旧固定自检与所有原有功能保留。尚无自由聊天、自动 GPU 调度、批量 Worker 或个人记忆库。

## 本地 AI 对话

打开 /chat（控制台 AI 对话），选择已安装的文本生成模型，输入最多 2000 字符。提交后沿用 FIFO，队首可立即执行，结束后直接显示回答；其他任务阻塞时保留 pending。请求和回答分别存于私人 projects/llm_chat，以任务 ID 关联，正文不放入命令行。暂为单轮、非流式问答，不使用历史上下文或工具，不自动写入长期记忆。请勿公开私人实例。基础执行自检移至 /diagnostics，原操作和任务记录保留。

## 非阻塞网页执行

网页对话和多模型测试提交后立即跳转，后台线程持有已原子领取的队列任务，推理时不占网页操作锁。只自动继续当前控制台会话明确批准的任务，不越过旧 FIFO 队首、不自动执行 CLI 登记的其他命令；旧任务仍需点击执行下一项。对话详情在 pending/running 时自动刷新，完成后显示答案。关闭控制台时拒绝正在运行的任务，前台 Ctrl+C 等待当前后台任务结束并停止后续自动领取。自动批准仅保存在当前进程内，重启后待处理任务需要手动启动。不是独立常驻 Worker、GPU 租约或自动重试系统。

## 按需 Ollama 与智能路由

默认对话选择“智能选择模型”。后台任务启动时才启动 Ollama，等待本机 API 就绪（90 秒上限），然后查询已安装模型的 completion 能力，由本地小模型输出 JSON 选择一个执行模型。候选范围仅限本地已验证的文本模型；非法选择或路由失败降级到路由模型。记录选择理由、实际模型、回答与性能；仍可手动指定。离线模型清单来源为此前 API 清单或标准本机 manifest，仅供选择，真实可用性在执行时校验。自动启动的 Ollama 在任务结束后请求卸载模型，120 秒无运行任务且 /api/ps 无已加载模型时停止。手动启动保留服务，可点击恢复按需管理；使用外部 CLI/API 时应手动保持服务，不能保证检测外部并发调用。外部启动的进程不会被自动接管或停止。只对平台内置语言模型任务自动启动服务；Stable Diffusion 仍需手动启动，未实现跨引擎路由或显存租约。原 FIFO、旧任务和本地数据边界不变。

### 固定路由枢纽

在私人 `instance.toml` 中加入以下配置，将名称替换为已安装的文本模型名称。

```toml
[routing]
hub_model = "qwen3.5:9b"
```

配置只影响提交时选择“智能选择模型”的新对话。手动指定执行模型时直接调用该模型。
删除 `hub_model` 会恢复临时默认策略。指定的枢纽缺失或缺少文本能力时，自动路由任务会报错。
当只有一个经过验证的文本模型时，任务直接交给它。

## 枢纽池、任务复核与知识修订

私人实例的 `[routing]` 可配置 `hub_pool = ["local-a", "local-b"]`。顺序表示实例所有者的优先级。每次自动路由只使用第一个通过本地文本能力验证的成员；提交时保存成员列表。旧 `hub_model`、无配置的默认策略、手选执行模型与旧任务继续可用。两个配置键互斥。

`python -m cognitive_os.cli model-info MODEL` 查询本地模型的提供方、摘要版本、能力和许可证。未知来源或许可证显示为 null。

知识操作使用 `python -m cognitive_os.cli knowledge INSTANCE OPERATION [input.json]`。输入文件使用 UTF-8。以下各行是独立操作的输入示例，编号需使用上一条操作的实际返回值。

| 操作 | 输入 |
|---|---|
| source | `{"origin":"合成观察笔记","original":"样品灯为蓝色。"}` |
| sources | 无参数，列出原始资料 |
| review | `{"entry":"lamp","expected_revision":0,"source":1,"claim":"样品灯为蓝色","evidence":"灯为蓝色","kind":"fact","status":"self_reported","scope":"该样品","value_premise":"无"}` |
| history | `{"entry":"lamp"}` |
| restore | `{"entry":"lamp","expected_revision":2,"target":1}` |

正式知识需显式 review。evidence 必须能在对应原文中逐字找到，文字匹配无法验证主张的真实性。kind 支持 fact、inference、opinion、hypothesis、service_constraint。status 支持 verified、self_reported、inferred、unknown。修订和恢复均追加版本，expected_revision 防止覆盖别人的编辑。输入文件、来源正文和审查记录应放在私人实例。

`python -m cognitive_os.cli task-review INSTANCE JOB_ID [input.json]` 读取复核历史或追加对已结束任务的人工复核。例如 `{"expected_revision":0,"outcome":"partial","constraints":["须提供两份结果"],"evidence":"仅收到第一份结果"}`。可用结论为 completed、partial、failed、refused。执行状态、退出码和错误独立保留。复核通过任务 ID 关联原任务；没有人工复核的任务不会获得推测的业务结论。

[本轮迁移基线、验证与回退](docs/migration-2026-12-06.md)

### 实例所有者控制的枢纽

在私人实例的 instance.toml 旁创建 owner.toml，控制对话枢纽和执行模型的授权。外部模型只能提交候选建议。以下模型名均为占位符，请用实际本机名称。

```toml
subject = "local-owner"
goal = "按我的任务目标和明确约束分配文本工作"
hubs = ["hub-a", "hub-b"]
executors = ["writer-a", "writer-b"]
```

hubs 支持增删、重排和清空。单成员固定枢纽，多成员默认按顺序选可用成员。executors 独立授权，手选执行模型同样受它约束。启用 owner.toml 后它优先于旧 routing 配置。每个新对话保存提交时的策略快照；排队后策略被编辑或删除会使该请求在执行检查时停止。变更不能中断已发出的推理请求。暂时停用时将列表清空；移走策略文件会让新请求恢复旧模式。

可选的评测模式读取所有者认可的同一评测集的结果，按分数降序选择，平分时保留所有者顺序。只接受与当前本机模型摘要一致的记录。此版本消费已完成的评测，不会自动生成成绩。分数用于常规任务的结构化路由质量与资源成本。以下为合成数据。

```toml
[evaluation]
suite = "routing-zh-ja-v1"
members.hub-a = {digest="example-digest-a", score=85}
members.hub-b = {digest="example-digest-b", score=90}
```

`python -m cognitive_os.cli hub-review INSTANCE SOURCE_ID` 通过运行中的本地 Ollama 审查已登记来源，输出草稿，逐字核对引文。草稿包含枢纽、策略版本、主张类型、核实状态、范围、价值前提、假设和外部约束。所有者复核后可补上 entry 与 expected_revision，通过已有 knowledge review 收录。来源正文始终作为文本传递。模型没有编辑授权表、执行 shell 或发布正式知识的接口。subject 用于私人记录；本机文件系统账户仍负责保护配置。本策略覆盖内置对话和来源审查，模型实验室、可信 CLI 外部程序与操作系统权限各有独立边界。

## 储物间候选版

[离线备份、升级回滚、工作台及验收记录](docs/storage-rc.md) · 仅在合成副本启用。
