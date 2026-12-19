# Review 125 — 低成本常驻与弹性算力：认知待机、唤醒经济性和可退出资源控制

> 2026-12-19 JST · Research only · 产品基线 work/cognitive-butler `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`。承接 Review 109/113/115/116/120/123/124。没有开启后台服务、硬件测量、GPU/模型测试、购买服务或修改配置。具体功率、延迟、成本、实际主机及预算均未知，以下仅提供估算与未来可证伪实验。

## 1. 保持存在不等于持续推理

私人智能助理的长远价值在于能够随时接续、对获准事件及时响应，而不必让大模型每分钟思考一次，尤其不应把“全天运行”偷换成“全天 GPU 高功耗”。今日目标先能经济地持续处理文件与工作流；明天才能扩展到主动建议、多媒体、设备等。资源不足时可部分退化，而非所有功能依赖同一进程和大模型常驻。把长期权威状态、可唤醒的执行者、UI 的在线体验解耦。

分清四个不同的唤醒成本：宿主休眠恢复/开机；服务进程启动；模型权重/KV 装载；任务推理、工具、验收和恢复。轻量事件监测也有 CPU、磁盘、网络和隐私成本；当前并不需要所有感知常开，实际常驻必须获得授权。无外部事件时，不需要唤醒 reasoning。

## 2. 固定基线已有相当合理的低配路径

- [demand_runtime.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/demand_runtime.py)：IDLE_SECONDS=120、START_TIMEOUT=90；offline_models 读限定目录与 bounded manifest，不要求加载模型；只针对平台批准的 LLM job 适配器启动服务、manual pin 与 automatic 互斥；timer generation 防过期回调。API 不确定、engine 非 owned、正在运行的队列或已加载模型时不停止；无强制杀共享服务。这是明确且值得保留的保守设计。
- [ollama_adapter.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/ollama_adapter.py) 和 [model_router.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/model_router.py) 当前部分生成/路由使用 keep_alive=0、固定 context/predict 参数。它能避免不必要长期驻留，但多次紧邻调用可能重复装载；尚无能耗/等待基线，不能提前认定调整会省电。router 自身调用也产生唤醒和时间代价。
- [owner.py:130–161](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/owner.py#L130-L161) 提供 CPU/磁盘和 minute health、unknown GPU、None token/cost/peak_vram。heartbeat 前台运行并无自动推理；不要把空值替换成零消耗。已有 [resource.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/resource.py) 为合成 ticket/reservation，不能真实 start/stop GPU engine。
- [butler/preflight.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/preflight.py) 只访问获准隔离 Ollama 的 /api/version、/api/ps，观察 context_length 与 size_vram，qualified 恒 false；不等于高峰内存、可同时容纳其他服务、真实 GPU 已闲置。
- [PR #5](https://github.com/chenzihuan67/cognitive-os/pull/5) 不包含真实模型/显卡与生产硬件证据；历史 zero instrumented API calls 不是整机网络/能耗测量。

## 3. 当前已存在的轮子

- [Estimating the Energy of LLM Inference Services on Unmeasured GPUs / WattGPU+](https://arxiv.org/abs/2612.11374)（Argerich/Fürst/Patiño-Martínez，2026-12-07）：研究考虑请求率、模型/硬件与空闲功率，而非只看 token/J；作者指出零散请求下空闲成本主导整体能源，并提出用公开规格估计未测 GPU。其数据和误差不能代替住宅主机（OS、电源、CPU、屏幕、驱动、其他进程和工作负载各异）的实测。
- [Ollama FAQ](https://docs.ollama.com/faq)：keep_alive 可控制模型内存驻留，0 立即卸载；参数优先于服务默认设置。这是已有轮子，无需重写加载器。[List running models](https://docs.ollama.com/api/ps) 提供驻留清单，[Generate](https://docs.ollama.com/api/generate) 提供模型装载、prompt/token 计量和生成时间等字段。核实安装版本是否支持具体字段，缺项为 unknown；驻留清单不是其他进程是否使用 GPU、电源是否空闲的证明。
- [NVIDIA SMI documentation](https://docs.nvidia.com/deploy/nvidia-smi/index.html)：支持设备功耗观察，具体平均/瞬时字段及支持范围依设备驱动变化；板卡功耗不包含主机其他耗电，不应直接当账单功率。未来可与可信整机能量测量对照；不要求购买，且不能擅改功率上限。
- 先选择现有 provider 管理接口+只读观测，而不是引入 Kubernetes、云调度器、复杂多 GPU 池或专门监控平台。异构硬件将来有实际价值时，可添加实现特定的计量器；不把某厂商 API 当唯一标准。

## 4. 建议五级资源态（仅概念，非当前已有守护进程）

| 状态 | 有用功能 | 启动条件及降级/退出 |
|---|---|---|
| S0 off/cold | 持久实例与历史、独立工件/文档仍存在 | 用户/获准宿主启动；冷启后先恢复未决 |
| S1 awake control | 手动文件与目录、任务队列、纯确定性处理、只读状态 | 不要求模型；待机只允许授权的轻量活动 |
| S2 ready runtime | 获准服务启动可查询但无模型驻留 | 有需求才加载；owned、无工作且独立可停观测才停 |
| S3 active inference/tool | 加载经过批准的实现并有资源 ticket | 按任务预算、deadline、前台优先、权限、数据域准入；完成或失败保留 checkpoint，按证据释放 |
| S4 burst specialist | 已获准的暂时较重 CPU/GPU 或异构能力 | 有必要且足额才分配；超限停止新派发，不能凭超时认为安全停止；不默认跨网络或付费 |

S0 机器真正关机无法自行执行后台任务，不许诺睡眠/断电期间处理；将来若独立低功耗节点获准，也只能根据授权接收最小事件，唤醒其他执行者需要独立许可。S1 可为现有前台程序，未来的常驻形式与 OS 调度须实测。重资源拒绝时给出部分可用成果或明确延后，不偷偷用云替代。

### 4.1 经济模型（只用于计划对比）

一次任务的成本至少包括启动、模型 load、推理/工具、验收、失败重做、等待、驻留 idle；资源测量与实际用量及付费额度不同。单位统一：
- 电量 kWh = 积分功率 W × 时间 s / 3,600,000。整机增量相对实际 idle baseline；若原来主机关着，则要计整个新增运行负荷。
- 假设 30 天 24h，额外恒定 10 W = 7.2 kWh/月，40 W = 28.8 kWh/月，100 W = 72 kWh/月。只是算术示例，不代表任何特定主机实测或电价。
- 能源成本 = 实测 kWh × 获知的实际单位电价；云 API/订阅/设备/维护成本另计，不能推断某个 20 美元级别的目标一定可达。节省的现金与本就有余量的订阅额度不同。
- keep warm 若比冷路径多 ΔP W，下一次请求避免的净重新加载能量 E_load J，且其他条件相同，则最粗略的保温能耗平衡间隔约 t = E_load / ΔP 秒；仅在 ΔP>0、实测同设备同负载的情况下有意义。还需综合等待时间、温度、多应用竞争、机会成本、资源抢占与需求分布。不能单看均值；报告 p50/p95 及范围。
- 按完成且独立验收的任务计算 Wh/accepted task 与花费/accepted task；驳回、失败、无效后台循环、重复加载同样计入，不以高 token/s 掩盖低质量。token 账、时间账、能量账和权限独立。

### 4.2 有界 warm window 的比较

先保留当前 keep_alive=0 与 120 s conservative service idle 作为候选 baseline；比较有限窗口（例如 15/60/120 s，网格为未来实验参数，不是预设结论）、按作业批次且许可范围固定、owner 手动 pin 等。输入同一合成任务 trace，包含低频、短 burst、频繁跨 model 和 GPU 图像/文本竞争。逐次测 engine start、model load、p50/p95 latency、accepted、Wh、驻留时间、未完成及回收。先禁止并行不明资源，如果证明共享收益再引入；轮转切换不应造成已有用户服务被关闭。

调度决定仅有候选计划，资源管理器仍持有独立停止和安全准入权。lease 过期 -> unknown 而非 free，进程退出也不证明外部任务结束；只读 observer 有时间戳与准确范围。每个后台 agenda 的 hard budget、截止和恢复策略必须获 owner 允许。前台事件可合并/暂停背景研究但不能丢掉未知回执。记录原因、次优选择、为什么暂时不可用。

## 5. 未来合成 / 实测验收计划（均未执行）

| ID | 测什么 | 判据 |
|---|---|---|
| P125-01 | 无模型/全部服务停 | 可读资产、处理确定性任务；无启动副作用 |
| P125-02 | 空闲 8h 模拟事件流 | 不产生无意义推理与网络活动；健康不等于不停唤醒 |
| P125-03 | 过期 timer、突然出现新 job、共享服务已存在 | 不误关引擎，不把外部 engine 认成本地 owned |
| P125-04 | /api/ps 不可用、旧票复活、进程仍占用 GPU | unknown，阻止误放行与重试 |
| P125-05 | 高频/低频/Burst trace，冷/温策略 | 同等验收质量对比 p50/p95、load 次数、能量和失败 |
| P125-06 | 文本和图像跨 lane、另一应用竞争 | 一致资源票、可预期排队/退化，前台优先 |
| P125-07 | 超时/系统休眠/断电后恢复 | 从 durable checkpoint 继续，不后台重放未明效果 |
| P125-08 | 计量不支持字段或累计时钟异常 | 标 unknown，不能把不可测写成零 |
| P125-09 | 费用/硬件预算耗尽 | 不发超预算新任务，既有成果可读，独立任务等待/继续 |
| P125-10 | 浏览/感知事件频率突增 | 合并事件，限量队列，丢弃策略可说明，不采集额外隐私 |
| P125-11 | engine/profile 更换不支持同一 context | 降级画像，保留任务和数据，不宣称旧能力可用 |
| P125-12 | 合成高峰后引擎需释放 | 验证独立实际停机、无驻留/孤儿；不可用观测保留 unknown |

S1 合成先测逻辑：没有模型调用、延迟模拟、timer、故障、预算过滤等；S2 在 owner 授权的隔离机器上真实读取 energy/load、比较统计，单独报告测量边界和其他负载。S3 主人实际使用环境须另行许可；不要提前回答实机能否达到某个 VRAM、功耗或响应目标。无实测不取代实测。

## 6. 长远价值

前台感知“助手始终记得进度”与物理进程持续运行的时间比例不是同一件事。Cognitive OS 的持久性应来自可恢复状态；其智能则由当下资源允许的最合适能力提供。成熟后可将几分钟、几小时的重任务变成 budgeted job，利用闲置算力，保留可停止/恢复边界；硬件换代时只换观测和执行适配器，目标、资源政策、数据、经验、验收依然独立。如此既能维持今天小型工作台的低成本生存能力，又保留未来丰富的智能形态。不要现在开全天 GPU，不实现自动后台运行，不预设特定硬件或额外消费。

下一批研究候选：数据用途与撤销的端到端传播（重点是备份、缓存、模型适配与多设备）；互动/求助的注意力预算；异构能力接入的临界测试。没有实际开发授权之前，仅保存研究。
