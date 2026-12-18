# Cognitive OS｜独立只读接手续航记录

> Research Review 106 · 2026-12-18 · 公开归档版（保留技术论证与原研究范围；移除非技术性个人及组织上下文）。仅文档记录，非开发或实测。参见[研究索引](README.md)。

日期：2026-12-18 JST · v1.0  
定位：所有者可控的个人 AI 创新探索项目；仅在明确授权开发后启动迭代。  
结论：源码与研究基线可访问，历史 CI 证据已独立回读。现有最新代码为隔离候选，严禁按已正式发布的软件理解。本轮仅做接手研究，未运行项目、修改源码、提交、合并、安装、启动服务、部署或访问任何真实私人实例。

## 1. 理解目标与架构公理
Cognitive OS 是所有者可控、工具可替换、数据和经验可继承的本地智能基础设施。既能进行真实生产工作，也支持逐步探索知识、判断、学习、分支连续性。模型、Agent runtime、数据与授权不是同一个东西。真实资料在仓库外部，公开 Git 仅保留程序、说明和合成例子。
- 权威状态由所有者及明确委托规则改变。模型建议不拥有授权、不代表本人判断、不直接写正式资料。
- 原始材料、提炼/解释、工作成果、经验候选、已验证方法、模型权重、运行状态分别登记。事实、推断、意见、假设、服务限制保留来源和适用范围。
- 日常生产可独立完成：学习失败不撤销已验收成果；禁用模型仍可保存、查看、导出资料。本人、受邀者、其工具、成果归属与可留下的经验分别管理。
- 项目使用独立受控副本，期限、用途和去向明确。离场撤权、清除、残留、外发及备份状态分别登记；不可承诺撤回已经复制的外部字节。
- 技能/方法以版本、适用范围、失败例、依赖、独立样例验证与回退交接。换模型必须标记退化及不可迁移之处；不能将相似输出当作认知主体连续性已获证明。
- 存储与执行解耦。先登记、复制、摘要核验，再发布和回执；重复编号绑定内容，异常状态拒绝盲重试。备份不授予执行权限，恢复不允许旧授权、已撤销内容自动复活。
- 一期选型是 Windows 本机所有者、模块化管理、SQLite 和普通文件、独立工具接入，而不是绑定某个聊天 UI、Agent 框架、数据库供应商或模型。长期设计是目标与验收契约，不能冒充已实现功能。

## 2. 双基线和精确 GitHub 核验
仓库：https://github.com/chenzihuan67/cognitive-os （ID 1484332645，public，default main）。以私人 Primary 连接查询成功，读权限存在；未使用写权限。
2026-12-18 实际回读远端全部 11 个分支。当前代码树 120 个 blob，递归树未截断，逐文件取得内容及 blob SHA，与树返回的 SHA 一致（连接器元数据匹配，不等同本地逐字节复算或逐行安全审计）。读取核心文档、研究索引、代码模块/方法接口、关键控制面和当期 CI 日志。
 
| 分支 | 实际 HEAD | 当前代码头相对该分支（ahead/behind） |
|---|---|---|
| `docs/research-history-01-50` | `048ebd6d348b52de25ff36fd4ab136fff64f832e` | diverged 37/14 |
| `main` | `40f946be3b2e83e54d7383cc5f868704dcf4d68f` | ahead 40 / behind 0 |
| `research/butler-preflight` | `9ebab14d956374edccd266ca67e056f5b191a3ba` | ahead 3/0 |
| `work/cognitive-butler` | `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0` | 当前基线 |
| `work/configurable-hub` | `886f04a1fd3571913cbe0cfd1ce3ec49ed87884c` | ahead 39/0 |
| `work/image-workflow-receipts` | `2d0b5e27d8afad28c613d958afa6457ab4bad609` | ahead 9/0 |
| `work/knowledge-migration` | `6d1815c11a66642c65f5e06835bc85e7a0c32527` | ahead 38/0 |
| `work/model-assets` | `4ea8eb940b3db8db36f882b66ec13fe97127d7b8` | ahead 4/0 |
| `work/owner-controlled-hubs` | `6c07e30b691670d3c8ae50a6f4a2a00c0b93c841` | ahead 37/0 |
| `work/production-foundation` | `6c4c56582a0e20a549c4d663f41e4ae8e74f3c93` | ahead 11/0 |
| `work/storage-ab-candidate` | `b60245f7084a0f7d37d27e83ecd3dc70b97cde45` | ahead 22/0 |

关键：研究档案分支与最新代码分支从 6c07e30 分叉，最新代码相对它 ahead 37、behind 14。不能只读取最新代码头。完整研究基线需从独立分支的 docs/research/README.md 进入。其名称是 01–50，但实际归档已含 51–105；不能根据分支名推断内容上限。早期五份原始合成实验包并未全部导入 GitHub（历史 PR #2 说明仍有 91 个原始源文件及索引/校验清单的独立归档）；本轮未取得这些原始独立附件，亦未取得另存的开发接续材料，不能声称全部早期实物已到手。不需要因此重复建项目。

目前 5 个 PR 都实际处于 open + draft：#1 configurable-hub、#2 research archive、#3 image receipts、#4 model assets、#5 Butler。#5 以 production-foundation 为 CI base（6c4c565），11 commits / 36 changed files，叠加 #4；研究 9ebab14→当前代码头是 3 个提交。PR #5 明确不得合并。后续以现场重新读取的最新 HEAD/PR 判断，不盲目从 main 或旧 START-HERE 的历史分支命令起步。

## 3. 已有系统模块与当前真实成熟度
| 域 | 关键源码 / 文档 | 当前已有 | 尚未证明或仍待实现 |
|---|---|---|---|
| 旧控制面 | registry.py/policy.py/cli.py/check_instance.py | 私有实例、登记、计划、可信本地外部运行、配置检查 | 目录约定不是 OS 沙箱 |
| 任务/服务 | queue.py/worker.py/services.py/demand_runtime.py/dashboard.py | SQLite FIFO、一次 running、受控当前会话批准、按需 Ollama 启停/空闲检查；保留旧 CLI | 区分 CLI 和 Studio 两个账本；并非统一后台调度器、不管理外部进程、不保证显存全局独占 |
| LLM / 知识 | ollama_adapter.py/model_router.py/owner_control.py/hub_review.py/knowledge.py | owner.toml 的 hub/executor 授权、摘要版本评测记录、单轮对话、来源/主张/人工修订追加、任务独立人工复核 | 不是完整长期对话/人格/自动经验系统；评测分数输入非平台自动训练 |
| 储物间 A/B | vault_candidate.py/vault_history.py/vault_incremental.py/vault_cli.py/vault_page.py/vault_jobs.py/instance_archive.py | 分批导入、范围隔离、摘要验证、版本与历史链、撤销、增量包、隔离恢复、离线整实例归档、救援回滚、网页工作台候选 | 在线一致性、真实 NTFS/独立盘恢复、百万级历史、多日压力、权限/外部资源和备份过期防复活仍待验收；整实例包未加密；不恢复外部软件、模型、数据库、凭据库/ACL |
| Studio C–F | studio.py/studio_server.py/studio_tools.py/studio_import.py/studio_launch.py/START-HERE.md | 单机所有者工作台、项目、逐次授权、SQLite 独立任务/事件、text/report/image/video/import/load/unload/comfy 等可区分动作、受控预览→验收→保留、项目结项；小型产物与授权回执同事务 | 合成测试不是实际模型/视频画面验收；视频是本地合成/FFmpeg路径，并非任意生成式视频；非通用 agent API 或多租户；不自动写正式储物间/学习库 |
| 模型库 | model_assets.py/studio_xl.py/studio_comfy.py/studio_image_setup.py/docs/model-assets.md | 内容摘要复用、来源/许可证、静态识别、GGUF 导入；可信 SDXL 单文件/可选 LoRA 部署到独立 ComfyUI，工作流/prompt receipt；引用阻止删除、可恢复回收/清理 | 静态结构不等于实际推理正确；原件、引擎副本、项目记录、缓存与备份不同；未知模型、任意 workflow 不自动适配；真实权重、CUDA、LoRA 效果、释放显存、原生选取待验 |
| Butler | butler/owner.py/contract.py/transport.py/bridge.py/resource.py/preflight.py/__main__.py | 明确创建一次性 lab、owner 与桥分进程、九项有限 MCP tools，最多10次/session；固定合成报表提案，不授予执行/审批；owner 单独审批、执行、复核、验收；回执未知需对账；经验候选独立验证/撤回；分钟合并健康记录；资源状态测试 | 无 Hermes 实装、无桌面控制、无真实 GPU 预留、无生产代理接入、无后台无人值守；硬期限、journal retention、真正 runtime profile 恢复、OS 隔离、外部副作用资格未完成 |

具体边界：Studio 的 occupied 唯一索引约束 cpu/gpu lane 的 running/unknown；并不约束旧队列、其他实例或外部设备。Butler 桥只通过 8192-byte bounded loopback 帧访问所有者端，临时凭据不等于 OS 隔离。合成资源试验由调用方提供独立 idle 观察，未知状态保守阻断，不能推断真实 GPU 锁。原始私人资料不得传给外部 Agent，不能借用浏览器管理令牌。
## 4. 精确 CI 证据
已直接查询 commit 对应的两个 workflow run 及 4 个 job 的原始日志。均 checkout PR 临时 merge 0914661（21bc154→6c4c565），不是把草稿 PR 合并入目标分支。
| Run/job | 平台 | Run | PASS | SKIP | FAIL | 时间 |
|---|---|---:|---:|---:|---:|---:|
| 49227435351/151443102556 | Windows 2022 | 217 | 215 | 2 | 0 | 80.275s |
| 49227435351/151443102224 | Ubuntu 24.04 | 217 | 214 | 3 | 0 | 20.950s |
| 49227435453/151443102745 | Windows 2022 | 22 | 22 | 0 | 0 | 15.613s |
| 49227435453/151443102197 | Ubuntu 24.04 | 22 | 22 | 0 | 0 | 6.933s |

完整回归都跳过 FFmpeg/libx264 与 optional MCP SDK；Ubuntu 额外跳过 Windows console integration。专项 Butler 测试两平台使用 MCP SDK 1.29.0，覆盖 SDK stdio，Vault browser test 和 Studio report smoke 成功；smoke 两平台同 SHA-256 38291a495c4273c4bcb5d29c03ae100a5e5629b5126b47c44d2a2ab22661f4b4，restart_verified/stopped=true、inference=false。完整 CI 浏览器循环步骤成功。PR body 记录每平台 3 次 Studio browser iterations。源码中的 Local evidence baseline 195（Linux 单 Windows skip）→217（同 skip=1，216 pass）；按唯一测试名比对无丢失，新增22。故早期交接摘要中 Linux 216/1 是另一次开发工作区结果，非原始最终完整 CI Ubuntu 结果；两者不得互换。未在本轮重新运行测试。
 
## 5. 研究演进与不可遗漏的验收意图
- Reviews 01–31：归属、上下文、辨识、连续性、归因、信息损失、有限反馈及迁移问题；原始失败与反例保留，避免将旧模型的表达误认作所有者固定意志。
- 32–50：外来生产、分权离场、部署取舍、既有工具与学习评估，形成《第一期架构 v1.0》。三条独立路径：存资料、做项目、改方法。三类接入预设：长期私人保管、学完清场、纯代办。
- 51–70：工作台、能力注册、任务与资源生命周期、并发、真实子进程、HTTP fixture、逻辑租约、崩溃未知状态、旧队列只保留历史不得自动重放；真实外部引擎和显存尚未资格确认。
- 71–105：A/B 储物间由独立实验推进到候选 CLI/UI、历史链、增量导出和隔离恢复；后续 storage-rc 完成离线整实例候选，但不替代目标实机恢复；Review 101–105 旧“整实例未完成”结论被较新源码推进，不能用历史快照否定后继实现。
- 后继 production-foundation→image-workflow-receipts→model-assets→butler-preflight→cognitive-butler：真实生产薄切片和独立 Agent 执行资格分阶段追求；不牺牲主权、恢复、完整性换新功能。

## 6. 建议的未来迭代地图（仅接手建议，未启动、未承诺排期）
1. 收到明确启动后核对远端增量，确认产品/研究双基线。保留旧分支和已测成果，检查 AGENTS/README、最新 PR 与研究约束。若新 HEAD 不再是当前 SHA，以实际继承证据为准。明确是否仅修缺陷、隔离实机试用或研究新功能。
2. 先跑隔离合成全量回归、Butler 专项、Studio/Vault browser；以新的运行环境证据更新测试身份、跳过项，补可验证问题，不改私人真实实例。
3. 推进最薄真实链路，优先隔离 Windows 标准账户/VM、数据访问/进程/网络拒绝、真实实例备份副本与异目录恢复；只在可丢弃环境做故障。不得用唯一真数据替代验收。旧任务不自动重放。真实型号、模型、路径、引擎版本需盘点，不假设。
4. Butler 的当前优先阻断：先证明 OS 权限和独立 runtime 边界；核验 Hermes 候选发布物来源、签名/摘要及适用安全公告、精确运行版本、MCP 协议兼容。研究固定候选 Hermes v1.0.3，OpenClaw 为备选，HCU 独立可选、禁用默认。不是已安装或已选定生产依赖。
5. 真实模型资格：既有 Ollama launcher 8192 上下文，不等于 Hermes 研究门槛 64000；仅隔离实例检查有效 context、模型 digest、10 次简单调用及 5 个多步场景、时延/资源峰值和卸载。不开云 fallback，不默认改变日常 launcher 或下载模型。验证 GPU 前不允许全局资源调度能力被宣传为已实现。
6. 可靠性：硬 wall time、独立可信停机证据、回执丢失、未知外部副作用对账、journal 保留、独立 runtime profile 迁移、资源安全释放。保留 owner 手工入口，任务终止与学习验收独立，不因 Agent 框架替换改写授权。
7. 之后由用户选择面向生产效率的适配器、工作流、模型管理，或长期经验/认知实验。遵守 v1.0 的可回退、来源、上下文、反例与独立评测；真实个人信息和其他所有权域业务数据隔离，绝不未经允许进入 public Git。不得擅自购买 API、安装宿主软件、部署、开启外部通道、合并PR、迁移数据。
 
## 7. 来源与复核入口
- [当前精确源码树](https://github.com/chenzihuan67/cognitive-os/tree/21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0)
- [历史研究索引](https://github.com/chenzihuan67/cognitive-os/blob/048ebd6d348b52de25ff36fd4ab136fff64f832e/docs/research/README.md)
- [一期架构 v1.0](https://github.com/chenzihuan67/cognitive-os/blob/048ebd6d348b52de25ff36fd4ab136fff64f832e/docs/research/review-46-50-architecture-v1.0.md)
- [PR #5](https://github.com/chenzihuan67/cognitive-os/pull/5) · [Butler-only diff](https://github.com/chenzihuan67/cognitive-os/compare/9ebab14d956374edccd266ca67e056f5b191a3ba...21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0)
- [完整回归](https://github.com/chenzihuan67/cognitive-os/actions/runs/49227435351) · [专项集成](https://github.com/chenzihuan67/cognitive-os/actions/runs/49227435453)
- 当前树的 docs/architecture.md、README.md、START-HERE.md、docs/storage-rc.md、docs/production-foundation.md、docs/model-assets.md、docs/studio-interaction.md、docs/butler-lab.zh-CN.md、docs/research/butler-preflight-2026-12-14.md、docs/research/butler-lab-2026-12-14.md。
 
状态：READ-ONLY HANDOFF UNDERSTANDING = COMPLETE AT AVAILABLE BASELINE；DEVELOPMENT = HOLD UNTIL OWNER START；TARGET HARDWARE / PRODUCTION = NOT RUN。目录与源文件接口映射、关键架构和历史 CI 核验完成；本轮不是穷尽代码安全审计，不验证历史原始包、现行私有实例、真实硬件或外部运行时。本记录仅涉及 Cognitive OS 的研究范围。

