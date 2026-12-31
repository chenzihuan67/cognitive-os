# Cognitive OS · 私人性能观测 v1

本模块是下一版程序的独立观测插件，不是运行授权或资产权威，也没有引入新模型。现阶段只采样、记录、查询、可视化；不开发 AI 分析 Agent，不连接外部遥测 SaaS，不触发任何推理/下载/资产迁移。实际 Windows GPU 数据需在安装下一候选版本后验收。

## 设计依据（查阅官方资料）

- [NVIDIA DCGM exporter](https://docs.nvidia.com/datacenter/cloud-native/gpu-telemetry/latest/dcgm-exporter.html) 与 [官方 GPU dashboard](https://docs.nvidia.com/reference-architectures/observability-guide/custom-dashboards)：设备利用率、温度、功率、显存的时序跟踪是资源层能力；这里复用现成只读 nvidia-smi，不安装企业集群。
- [Ollama /api/generate](https://docs.ollama.com/api/generate)、[vLLM per-request metrics](https://docs.vllm.ai/en/v0.36.0/features/per_request_metrics/)：输入/输出 token、实际推理总时长、生成阶段时长、吞吐应从引擎原始响应计算，而不是根据文本长度估算。非流式接口不伪造首 token 时延。
- [Dify 日志](https://docs.dify.ai/en/self-host/use-dify/monitor/logs)、[Dashboard](https://docs.dify.ai/en/self-host/use-dify/monitor/analysis)：任务层耗时和模型使用趋势与硬件层分开。这里不复制会话正文或推广分析服务。
- [OpenTelemetry metrics](https://opentelemetry.io/docs/specs/otel/metrics/data-model/) 与 [resources](https://opentelemetry.io/docs/specs/otel/resource/)：测量、单位、来源、资源身份及时间戳独立；[Prometheus query API](https://prometheus.io/docs/prometheus/latest/querying/api/) 的范围查询思想；[Grafana MCP query metrics](https://grafana.com/docs/grafana/latest/ai-tools/mcp/guides/query-metrics-with-prometheus/) 展示后续 AI 可复用范围查询而无需重做图表后台。将来如需 [MCP](https://modelcontextprotocol.io/docs/2026-07-28/learn/architecture) 或本地 Agent 工具，独立授予读权限，复用此领域接口，而非暴露 SQLite 任意 SQL。
- [NVIDIA App 监控交互](https://www.nvidia.com/en-us/geforce/news/nvidia-app-download-and-features/) 与 [Grafana stat](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/visualizations/stat/) / [time series](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/visualizations/time-series/) 的实用原则：先显示此刻概况，再看走势和局部可追溯记录。UI 继承 Cognitive OS 绿色调，使用私人驾驶舱式仪表卡而不是管理员表格；图中断点、未知、过期等状态明确标注。

## 运行与边界

- `start-ship.cmd` 的实例独立背景观察器约每 10 秒采样；不锁 GPU 执行通道，不调用 Ollama 做观测推理，不加载权重。只读原 GPU probe，单次探测超时 10 秒；正常退出停止采样。签名更新的 disposable health probe 不调用设备监测。
- 本机私有 `.cognitive-os/performance-v1.sqlite3`：独立 SQLite WAL（写入不等待历史图浏览；正常关闭后不保留 WAL 旁车），保存最近 7 天观测及至多 10,000 个任务结果指标。任务记录仅在 Studio 任务被领取后，实际结束（或已知终态）时记录测量。丢失电源/进程时没有虚构的完成记录，仍以原任务账本 recovery 状态为准。无提示词、响应内容、文件路径、文档、密钥、原始异常信息。观察器损坏不阻塞主工作、也不触发重放。
- 设备功率是整张显卡的 W 实测，与 GPU 利用率、温度、显存总/空闲/已用分辨；不是各模型的专属功耗或积分能耗。身份是当前 GPU 槽位与型号，不冒充 UUID；尚不覆盖 CPU/RAM、其他进程、独立控制面所有任务。模型实际调用时的 Studio 已登记模型名和 pin 仅用于区分样本。
- 模型速度 = 实际 `eval_count / eval_duration`（ns 换算）；若引擎不报告字段则无值。Studio 领取后至实际终态的 elapsed（单调时钟）和引擎 reported total（含加载/推理）分别呈现，不能混作首 token 时延或以吞吐判定模型质量。模型比较只统计当前所示、执行时完成了 Studio 版本与许可复核的文本样本（outcome=review，截断时标明）；失败、未知或撤回任务可保留原始引擎指标，但登记的请求模型与 pin 不冒充已证实版本，不混入模型比较。任务输出/验收仍由原状态管理。
- 本机原 Studio 会话及已认证私人远程账号可读 `/performance`；测试远程账号看不到入口，页面与 API 均拒绝。此模块不扩大任何原有许可，历史数据保留与任务授权、模型许可、原资料和结项成果的生命周期独立。不会写公共仓库或传给 AI。

## 版本化查询

UI 与未来经用户授权的 AI 共用同一只读领域查询 `performance.read(app, **args)`，现通过已有认证 POST `/api` 传入：

```json
{"action":"performanceRead","args":{"window_seconds":3600,"buckets":180,"task_limit":80}}
```

也支持 `start` / `end` Unix UTC 秒（最长 7 天，end 不得在未来），或省略时间为最近一小时。最多每条序列 360 个桶、最多 200 条任务记录。`include_series:false` 仅返回最新真实采样及任务记录（历史序列为 null），UI 长时间窗口据此降低完整历史扫描频率；当前卡仍约十秒刷新，图表单独标记最近读取时间。机器时间不需要与浏览器一致。返回 `schema_version:1`、`available`、实际查询范围和分桶步长、采样周期、retention、collector 的最近尝试时间/状态/过期标记、最新真实观察、活跃/待核对任务、时序与任务记录。GPU 时序字段包括 `resource,label,metric,unit,source,points`，每个桶有 `first_stamp,last_stamp,minimum,maximum,average,count`，不补零；任务有开始/结束/类型/模型 pin/结果状态及数值指标数组。后台查询结果与图表共享同一个数据定义。未来扩展 metric/resource 类型、源适配器、查询器、UI 或 AI 分析时可以增加版本或兼容字段；旧的资料、任务和资产不动。没有任意 SQL、上传接口或新的远程管理能力。

## 验收范围

先验证合成采样：无 GPU/探测失败/无数据/过期/采样中断均不会显示假成功；固定桶数及权限；任务状态保持、无敏感内容及重启后保留；本地、私人远程读授权，测试账号拒绝。随后在下一版的用户 Windows RTX 3090 实机确认活动/空闲曲线、模型实际输出 token 和速度、后台观察开销以及短长窗口响应。未经实机验收不宣称实际硬件性能、功耗或驻留结果。

开发环境合成容量验证（不是 Windows 性能声明）：1 张卡、7 天、6 项/10 秒，共 362,880 个数值观测，SQLite 文件约 50.3 MiB，180 桶全段查询约 0.71 秒。默认一小时窗口较轻；长范围每 20–60 秒完整读取，短间隔只读当前及任务。

## 时段能耗估算与窄屏可读性（下一阶段，基于 0339ea9）

参考 [NVML 设备查询](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html) 与 [NVIDIA AIPerf GPU 遥测](https://docs.nvidia.com/aiperf/dev/tutorials/metrics-analysis/gpu-telemetry-with-ai-perf)：硬件累计能耗计会随驱动重载而重置，且取决于设备支持；目前未获得目标 Windows / RTX 3090 的真实计数器，不能宣称计量能耗。复用现有 NVIDIA-SMI 功率样本，参考 [InfluxDB 时序积分](https://docs.influxdata.com/flux/v0/stdlib/universe/integral/) 的梯形积分思路，对同槽位、同型号和同来源的相邻有效样本计算 (W1+W2)/2 × 秒/3600。只累计完全落在窗口内的两点，两个探测须成功，不能跨显式失败、缺功率、设备身份变化或超过采样周期两倍的间隙；不外推头尾，不填零。槽位与型号不是物理 GPU UUID。零读数合法；异常超大值和不完整两点不计入。没有有效区间时估算值为 null，不代表零用电。

原有只读 `schema_version:1` 响应新增可选 `estimated_gpu_energy` 列表，字段包括资源、来源、样本和有效区间数、`estimated_wh`、`observed_seconds`、`window_seconds`、`coverage_fraction`、算法与范围标识。保留旧字段，无数据库迁移、额外采样、外部上传、训练或 AI 调用；轻量刷新时该字段为 null，不重新扫描历史。驾驶舱同一查询显示 Wh/kWh、实际覆盖时间/比例、估算和非整机/非单模型说明。未来经授权的 AI 可复用该查询；不伪造单模型能耗、电费或账单。硬件计数器支持情况应另做实机检验。

合成 7 天 362,886 个观测值，150W 恒定功率、完整 604,800 秒窗口得到 25.2kWh，完整查询约 1 秒，轻量查询约 1 毫秒（隔离云端，不是本机性能）。实际浏览器从工作台进入、选择一小时/24小时、显示正确电量和覆盖率，320/390/810/1280 宽度无横向溢出，修正旧头部 nowrap 和字体回退导致的指标可见性问题。用户真机和 NVML 能量计仍待验收。
