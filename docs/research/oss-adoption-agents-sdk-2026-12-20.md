# 2026-12-20 · 第二框架同场对比、依赖隔离与真实 SDK 复用

父提交 `0d352d948ab320e4d474075d48471f75bf1877cf`，PR #6（独立草稿）。第一阶段 PydanticAI 双平台 CI [push run](https://github.com/chenzihuan67/cognitive-os/actions/runs/50618180674) 与 [PR run](https://github.com/chenzihuan67/cognitive-os/actions/runs/50618195414) 的 Windows/Linux job 均 success。第二批不合并、不改变真实实例。与第一批相同 S1 合成模型，不使用 OpenAI API、实际 provider 或私人资料。

## 源代码及制品核查

- OpenAI Agents SDK MIT，[v0.28.0, bc66eb3](https://github.com/openai/openai-agents-python/tree/bc66eb31a815c818e1b5c22a712114dfd0e725a2)。实际 checkout。检查 [FunctionTool](https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/tool.py#L471)、[ScriptedModel / ModelStep](https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/testing/model.py#L249)、[Model interface](https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/models/interface.py)、[tracing setup](https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/tracing/setup.py) 与 [DefaultTraceProvider](https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/tracing/provider.py#L364)。
- 实际 pip resolver **拒绝**将新 SDK 和 MCP 1.29.0 安装在同一环境；0.28.0 声明 MCP >=1.30.0,<3，排除 2.0/2.1。没有强行升级已有环境或绕过依赖。为第二候选创建独立 venv，精确 pin 0.28.0 + MCP 1.30.0，pip check 通过。两个依赖清单不得混装。
- 从安装的 wheel 与 Git tag 的源码逐字节比较，6 个关键文件（models/interface.py、testing/model.py、tracing/setup.py、tracing/provider.py、tool.py、run.py）相同。
- 实际 wheel SHA-256：openai-agents 0.28.0 `5889af1399ebde27968b377fc46651f10431a6fe1a6e4ec539c7927e21802bf0`；MCP 1.30.0 `666edb5009503e1047c9d60346a756f94b261f05cc2625f23d41c728ffc484d0`；OpenAI SDK 3.74.1 `9ec74ea45877387c6eb84c18eeedf2b7ca1327cd164d1a3abe1cb0d36cd28c6a`。仅为此次 Linux 下载证据，非全平台供应链证明。[版本清单](../evidence/oss/agents-sdk-linux-packages.txt)。

## 实际复用与负例发现

1. 复用 SDK 自带 ScriptedModel、ModelStep.respond、function_call、assistant_message、Runner、FunctionTool；没有自己写一套智能体循环或测试模型。模型的固定脚本读取真实工具回执，走现成 SDK 调用生命周期。所有请示与批准仍在 owner 侧，UI、Vault、Studio、队列均不变。
2. 第一次运行失败并定位源码：即使 RunConfig.tracing_disabled=True、关闭 tracing 环境变量，lazy get_trace_provider() 仍会初始化默认网络 exporter 的 HTTP 客户端，当前环境因 SOCKS extras 未装报错。没有为了通过测试安装网络代理库或开启 SDK exporter。改为直接复用 upstream DefaultTraceProvider 的空处理器配置，set_disabled(True)、set_trace_provider，保证无 trace processor；同时 RunConfig 禁用 tracing，并显式提供拒绝一切 provider lookup 的 NoProvider。该措施只用于独立合成 lab 进程，不能当 OS 安全隔离。
3. 两个框架共享原 W5 suite，以及新抽出的多步 scenario/oracle。所有结果从 broker 提取，不使用 model 文本当证据。SDK 的工具调用失败会包装成 UserError：对照 source/实际异常后测试改为精确检查包装错误和调用次数，不吞异常、不重试、不降低 owner 限制。
4. 普通启动不 import SDK；独立候选 MCP 1.30.0 仅在其 venv 用于相同 MCP bridge 的验收，这不是主环境升级。两框架同一 schema SHA256 `39be5510ac1bd8481f3a6abaeffb5be1784919fdcbbbc84764912c637d98f824`。

## 同场对比实测

Linux CPython 3.12.16，单次运行的 wall-clock，仅包括试验环境启动/调用/重启等；两个不同 MCP 版本的 wall-clock **不能**作为严谨模型速度排名。本轮未真实推理。

| 框架 / 通道 | 同环境 direct ms | 实际框架 ms | 结果 |
|---|---:|---:|---|
| PydanticAI 2.83 / loopback (第一批) | 444 | 1350 | 6/6、9/9 工具、23 次 |
| PydanticAI / MCP 1.29 | 3184 | 3865 | 6/6、9/9 工具、23 次 |
| Agents SDK 0.28 / loopback | 402 | 1077 | 6/6、9/9 工具、23 次 |
| Agents SDK / MCP 1.30 | 3329 | 3005 | 6/6、9/9 工具、23 次 |

每行另通过同一 6 模型响应/5 broker 调用多步场景；重放、异域拒绝、owner 审批与独立报告验收、重启。两个环境另跑 8 项相应 SDK 专项各 8/8；完整回归各 295 项，288 pass / 7 skip（对方框架 6 项未装而跳过，另 1 Windows-only；对方 2 个无依赖门测试仍执行），没有删除任何既有测试。候选环境 PydanticAI 31.513s、Agents SDK 31.881s。失败原型和正式修正已如上记录。[Agents JSON](../evidence/oss/agents-sdk-differential-linux.json) · [PydanticAI JSON](../evidence/oss/pydanticai-differential-linux.json)。二者在同样的工具语义下通过，不证明模型判断质量、全部 SDK 能力、持续运行、GPU 或真实主机隔离。

## 采用与退出建议

保持 deterministic direct 路径为默认；此时两个框架都保留可选候选资格，不能因一次耗时优劣就强行选定主架构。第一候选不更改 MCP 旧版本，侵入小。第二候选有成熟 ScriptedModel 和 runner，但是另一个 MCP 版本和 provider SDK，且需要显式阻止默认 trace 初始化，额外依赖/退出成本更高。实际规划质量需要本地模型与真实模型任务语料验证。下一次扩大能力前，使用独立受控环境，严禁根据合成脚本结果声称真实模型合格。

第二候选复现：
```sh
python -m venv .agents-lab-venv
# 激活该独立环境，不能混装 requirements-oss-lab.txt
python -m pip install -r requirements-agents-lab.txt
python -m pip check
python -m unittest discover -s tests -v
python -m cognitive_os.butler qualify-agents-sdk --transport both
```

新 candidate CI 用不同 matrix job 环境分别装依赖，在 Windows/Linux 各自运行完整回归 + 同一协议和框架合成验收。删除任一候选 venv，原 direct / owner / Studio 工作流仍可独立运行。
