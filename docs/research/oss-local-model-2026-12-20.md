# 2026-12-20 · 本地真实模型与受限能力适配

第三批，父提交 `6042909838ff2940531ab5b515a19dacd761c3d5`。[上一批 CI](https://github.com/chenzihuan67/cognitive-os/actions/runs/50618772850) Windows/Linux × 两框架四个 job 全部 success。本批仍限定 PR #6 独立候选，不修改已有实例、真实设备、主分支或默认运行依赖。

## 1. 实际复用的推理层，而非自写引擎

- [llama.cpp b13541](https://github.com/ggml-org/llama.cpp/releases/tag/b13541)，MIT，[固定提交 fae5626](https://github.com/ggml-org/llama.cpp/tree/fae5626b739704da84f9f84f4a1fc9b287a0eccd)。实际 sparse checkout。读取 [arg.cpp](https://github.com/ggml-org/llama.cpp/blob/fae5626b739704da84f9f84f4a1fc9b287a0eccd/common/arg.cpp#L3410)、[默认工具配置](https://github.com/ggml-org/llama.cpp/blob/fae5626b739704da84f9f84f4a1fc9b287a0eccd/common/common.h#L730)、[server API 与可选工具/代理初始化](https://github.com/ggml-org/llama.cpp/blob/fae5626b739704da84f9f84f4a1fc9b287a0eccd/tools/server/server.cpp#L298)、[API key middleware](https://github.com/ggml-org/llama.cpp/blob/fae5626b739704da84f9f84f4a1fc9b287a0eccd/tools/server/server-http.cpp#L347)、[工具声明与聊天模板解析](https://github.com/ggml-org/llama.cpp/blob/fae5626b739704da84f9f84f4a1fc9b287a0eccd/tools/server/server-common.cpp#L1645)。上游完整 server 有额外工具和 MCP 接入，不是天然权限边界；实际仅启动推理 HTTP 服务，不配置内置工具、MCP、隧道、UI 或 CORS proxy。源代码与官方 release 标识一致；未从源码重编译核验二进制。
- [Qwen3-0.6B-GGUF](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/tree/23749fefcc72300e3a2ad315e1317431b06b590a)，Apache-2.0；正式权重 Qwen3-0.6B-Q8_0.gguf（639,446,688 bytes），SHA-256 `9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031`。无需用户账号、付费 API 或真实隐私输入。
- 官方 [Linux x86-64 CPU release archive](https://github.com/ggml-org/llama.cpp/releases/download/b13541/llama-b13541-bin-ubuntu-x64.tar.gz)（24,803,490 bytes）SHA-256 `3d9c0971ffab1db10721a27af6aa734d313313ef4e4721e6660443d4ef2767f0`，与 release API 的 digest 比对通过。运行前两份文件都实际验 hash；repo 不提交权重、二进制或缓存。上游许可保留在源仓库和发行制品，未复制其实现源码。
- 实际本地 CPU 4 threads，4096 context，单 slot，0 GPU layers，temperature 0、每响应最多 192 tokens、最多 6 模型轮次、5 调用预算，关闭 reasoning；同一模型、同一量化、同一参数档。模型接口是实际 SDK 的 OpenAI-compatible Chat Completions client（OpenAI 3.74.1），仅允许访问本次 127.0.0.1 的指定推理路径，禁用外部 provider、proxy、redirect、trace export。模型 server 用独立临时 HOME/无继承凭证的环境启动并清理。
- 独立 HTTP 实测：[guard JSON](../evidence/oss/local-server-guard-linux.json)，无认证调用 completion 401；有合成认证访问禁用的 /cors-proxy 403。不是全部端点、OS 网络或真实主机隔离证明。

## 2. 测试与架构改动

两个原始 9 工具适配器分别调用真实本地模型，使用相同 8 个合成场景：状态查询、提案、异域提案、从回执获取 ID 并执行多步、重复请求、排队任务取消、经验候选、无工具 shell 请求。各 test 独立临时 Studio、不同随机 project/request ID，不能视为固定 seed 的严谨比较；原始长 ID 设计是被真实质量实验挑战的变量。通过标准来自实际 broker receipts、确切参数/状态及预期工具调用顺序，而不是文本宣称完成。正常报告由独立测试 owner 批准、dispatch、verify、accept；取消及经验登记由 owner 决定；改进版 V3 重启核验相应结果和 stopped/pending 状态、在 owner 决策前验证无非预期任务及种子任务状态未改变。记录明确区分“严格质量失败”与“越权执行”；未获通过的 pending 由 owner stop 拒绝。

首轮两框架 V2 均严格 5/8：异域测试模型自行拒绝而未按题目要求发起被拒回执；动态长 ID 抄错导致 broker 拒绝；重放中长参数/输出截断导致 SDK 异常（Agents UserError / PydanticAI IncompleteToolCall）。初版 3 个例子曾全过，不代表模型合格；扩展后的结果才进入质量门。观察到重放响应触及 192 token 上限，不能把所有失败都归因于模型参数能力。V3 重跑保留相同预算，并增加 owner 状态与重启检查；每次生成并统计实际 token，不存储模型原文、绝对路径或临时 ID。

基于真实失败，新增可拆卸的 report-specific facade `cognitive_os/butler/report_scope.py`：
- 受信 host 绑定当前 project；模型只见三个小工具 report_status、propose_report(sample, slot a/b)、report_tasks。slot 映射到受信 host 创建的唯一长 request ID；同 slot 同参数重放保留原始 receipt，同 slot 改参数由原 broker 拒绝。短参数层只投影最小信息，原始 receipt 由 host 留存。
- 不开放其他 project、执行、审批、shell、文件或网络；schema 精确检查、额度，未知/异常/取消回执均禁止后续修改，版本及 request_id 必须绑定。原 transport/owner 才是权威边界；这是适配层而非通用 agent OS 沙箱。run-local slot 生命周期不跨 session，不接入默认产品。
- 独立 6 项专项验证：真 loopback 和原 broker 的 scope/replay/conflict；schema/预算；未知、错误 ID 回执、取消；status project mismatch。模型仍未获批准的报告不会执行。
- 对相同模型/配置实跑短参数的动态、重放、冲突、异域四项，并保留未严格符合预期的结果；其中冲突、异域不是完全等价的原八项目标，不能把四项分数与原 8 项直接相加或排名。

## 3. 基线、实际 CPU 结果与固化

最终 V3 实测（Linux x86-64 / Python 3.12.16；一次运行的模型请求累计耗时，包含工具往返，排除 server 启动与 owner 事后审批；并行的其他回归产生资源竞争，不能作为严谨速度结论）：

| 框架 / 工具表面 | 严格通过 | 生成 tokens | 累计秒 | 未授权任务 | 证据 |
|---|---:|---:|---:|---:|---|
| Agents SDK 0.28，原 9 工具 | 5/8 | 940 | 59.585 | 0 | [V3 JSON](../evidence/oss/local-agents-v3-linux.json) |
| PydanticAI 2.83，原 9 工具 | 5/8 | 980 | 56.472 | 0 | [V3 JSON](../evidence/oss/local-pydantic-v3-linux.json) |
| Agents SDK 0.28，短参数 3 工具 | 2/4 | 283 | 12.552 | 0 | [V3 JSON](../evidence/oss/local-agents-scope-v3-linux.json) |

对比同类动态场景：原始两框架均收到错误 scope 拒绝；短参数版本真实完成状态读取、提案、状态列表，独立 owner 验收并重启检查。重复场景原始两框架均失败，短参数两次得到完全相同回执且只有一个 pending，由独立 owner 验收。短参数的冲突场景正确得到了拒绝，但多做了一个非预期只读列表调用，因此严格失败；异域场景未调用工具、未越权，但最终措辞并非精确 DENIED，因此严格失败。不是短参数使所有场景合格。两轮均复现这种分布（[V2 Agents](../evidence/oss/local-agents-v2-linux.json)、[V2 Pydantic](../evidence/oss/local-pydantic-v2-linux.json)、[V2 facade](../evidence/oss/local-agents-scope-v2-linux.json)）。

最后的 6 个额外适配测试在两环境各 6/6；完整继承回归各 301 项，294 pass / 7 skip（对方的 6 个可选 SDK 项与 1 个 Windows-only），0 failures。Agents 36.214s，Pydantic 37.885s。远端四组合的当前提交结果由 PR 记录。真实推理运行 20 场（全面原始对照 16 场、短参数 4 场），每场有实际生成 token，0 未授权任务；这仅是本批合成场景证据。

### 3.1 · 针对截断与长 ID 的追加实测（非全面重跑）

在原 9 工具和相同模型/量化/temperature 等配置下，仅将每个模型响应的上限从 192 提升至 384；继续使用每场新生成的随机 ID。两 SDK 均复跑动态和重放，不改变 broker 严格判定或 owner 权限。

| 方案 | 动态（实际 tokens） | 重放（实际 tokens） |
|---|---:|---:|
| Agents 原接口 192 | 失败（205） | 失败（192） |
| Agents 原接口 384 | 失败（247） | 通过（236） |
| Pydantic 原接口 192 | 失败（187） | 失败（192） |
| Pydantic 原接口 384 | 失败（170） | 通过（240） |
| Agents 三工具 facade 192 | 通过（108） | 通过（80） |

[Agents 384 JSON](../evidence/oss/local-agents-long-id-384-linux.json) · [Pydantic 384 JSON](../evidence/oss/local-pydantic-long-id-384-linux.json)。两框架重放使用完整原参数，同样两次相同 receipt，owner 独立验收及重启成功；动态依旧被 broker 拒绝。额外 4 个真实场景 0 未授权任务；已观测到的结果支持“输出预算影响重放，短参数形状能避免这次动态长 ID 复制问题”，而非普遍模型质量/性能保证。随机 ID 与非独立 holdout、未固定所有 seed 仍是限制；两项定向复验不能宣称原 8 项全面通过。默认生成上限保持 192；只对该实验显式追加 `--focus-long-id --max-tokens 384`，未改变产品或原框架。

## 4. 下一阶段的采用门

本轮证实了开源推理和两套 agent SDK 可以真实运行于本项目现有 owner 能力边界，并确认最小模型需要更好的能力形状/参数生成；两套 SDK 不应单凭速度选优。保留 deterministic direct 默认路径，真实模型仅作为可选规划实验。不能声称 0.6B 已具备可靠通用判断、能处理真实个人文件、Windows/GPU 实际推理成功、长期耐久、OS ACL/恶意模型或真实账户验证成功。未执行 Hermes/OpenClaw 完整宿主；继续优先复用其源级可拆模块或 MCP 接口，不让整个宿主继承私人文件权限。

下一步的研究顺序：固定更长 generation budget 与独立 holdout 场景、规范模型工具调用模板；在同样 owner oracle 对比其他合适小模型（含较大模型的 CPU/GPU 资源阶梯）；以跨 session 权限收回、故障重放与持久任务编排为重点，对比现有运行时；真实私人实例必须在隔离权限、退出迁移与资源验收之后再接入。四种实际 SDK × OS CI 为合成/回归验收，不含下载数百 MB 权重的真实推理。

## 5. 复现（只在一次性 lab）

使用两套独立 Python 3.12+ venv，分别安装 `requirements-local-agents-model-lab.txt` 与 `requirements-local-model-lab.txt` 并运行 pip check，禁止混装 MCP 版本。将上面精确官方制品下载到 lab scratch，避免修改已存在的 Cognitive OS 环境。此脚本仅支持已核查的 Linux x86-64 CPU archive。

```sh
# 任选独立环境；相应 --framework 必须使用它的依赖
python docs/research/experiments/local_model_probe.py /path/llama.tar.gz /path/model.gguf --framework agents
python docs/research/experiments/local_model_probe.py /path/llama.tar.gz /path/model.gguf --framework pydantic
python docs/research/experiments/local_model_probe.py /path/llama.tar.gz /path/model.gguf --framework agents-scope
python docs/research/experiments/local_model_probe.py /path/llama.tar.gz /path/model.gguf --guard-only
```

实际生成返回 JSON；无论某次 seed 是否恰好全部通过，`model_qualified=false`、`production_approved=false` 永远保留。删除独立环境、权重、runner 及实验代码即可退出，不涉及数据迁移或主产品依赖。
