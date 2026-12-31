# 一个入口如何同时推进多个模块

**建议把开发、验证和下一步的依赖调查重叠起来。** 先验证模块间最小的数据格式，允许各项用独立样本开工。等到需要相互调用时，再把有关的两项连起来测试。任何一项未通过，都只暂停依赖这项结果的功能。

## 能同时开始什么

下图的箭头表示后一个验收要用到前一个结果。每条线都可以先用公开合成样本或固定输入单独开发。图中“资料室”等名称是对现有能力及待做工作的说明，未注册新服务。

```mermaid
flowchart LR
  A[视听室 · 时间和内容] --> E[带出处的跨模态查询]
  B[资料室 · 来源与撤回] --> E
  B --> F[按项目校验访问权]
  C[项目工作间 · 项目与任务] --> F
  C --> G[创作室 · 文本与版本]
  D[学习与评测 · 纠错和反例] --> H[允许保存的项目学习记录]
  F --> H
  E --> I[带出处的创作引用]
  F --> I
  G --> I
  J[模型替换 · 同题比较] --> K[候选模型升级评审]
  D --> K
```

| 可以分头验证的部分 | 仓库已有基础 | 真正需要等待的地方 |
|---|---|---|
| 视听室内的图像、字幕、语音 | [解码](decode.py)、[时间线](locate.py)、[第二种语音引擎](vosk_review.py) | 同一条查询需要同步音画时才核对来源、音轨、时间基和版本。语音失效应允许纯画面查询 |
| 资料室 | [来源与撤回](../cognitive_os/vault_candidate.py)、[索引](../cognitive_os/knowledge_index.py)、[恢复](../docs/storage-rc.md) | 查询接入真实库之前必须用最新授权检查撤回、缓存和恢复。尚未开放私人导入 |
| 学习与评测 | [逐次纠错实验](progressive.py)、[证据复核](../cognitive_os/butler/lesson_evidence.py) | 测试建议质量无需等资料室。长期保存要绑定来源、项目授权、当前修订与撤回路径 |
| 项目工作间 | [项目和执行通道](../cognitive_os/studio.py)、[队列](../cognitive_os/queue.py) | 可先测两个项目同名、取消、崩溃恢复。逻辑项目编号不能代替文件访问隔离 |
| 模型替换和恢复 | [编码器](vision.py)、[语音复核](speech_review.py)、[独立读取器](portable.py) | 允许模型并列比较。实际替换要过同题回归、重建索引、保留修订与撤回、旧版回退 |
| 创作室 | [现有文本工作台](../START-HERE.md) | 纯文本草稿与版本可以独立试验。引用项目资料需要权限与来源。用到视频证据的功能才依赖视听室 |

**下一步建议优先验证两个项目的同名资料。** A、B 使用同一个标题，只有 A 的一条字幕被纠正。先在合成库证明 B 看不到 A 的内容或教学建议，再在 A 撤回来源，测试旧查询、检索缓存、导出和崩溃恢复。更换模型后应保留人工修订，且撤回的条目不得复活。即使语音短句仍然识别失败，这些检查也能独立开展。此处是后续验收目标，尚未宣称跨系统通过。

## 别的团队怎么分工

- **明确哪些是必需依赖。** Home Assistant 把 [必需依赖和可选的先后顺序](https://developers.home-assistant.io/docs/creating_integration_manifest/) 分开，[启动代码](https://github.com/home-assistant/core/blob/1ce107a3acc0a160c57ab9aeef23542bb72c66ae/homeassistant/setup.py#L239-L293) 并行等待相互独立的依赖，[Hassfest](https://github.com/home-assistant/core/blob/1ce107a3acc0a160c57ab9aeef23542bb72c66ae/script/hassfest/dependencies.py#L259-L275) 检查未声明的跨模块使用。这里可以复用分类思路，保留现有 Python 接口。
- **先让使用方写清需要什么。** Backstage 的 [GitHub 目录模块](https://github.com/backstage/backstage/blob/3e3339ea3a85d2a0d5994d9ffd78101526098c9f/plugins/catalog-backend-module-github/src/module/githubCatalogModule.ts#L38-L56) 声明扩展点，[测试](https://github.com/backstage/backstage/blob/3e3339ea3a85d2a0d5994d9ffd78101526098c9f/plugins/catalog-backend-module-github/src/module/githubCatalogModule.test.ts#L43-L75) 先用替身调度器和配置。[Pact](https://docs.pact.io/getting_started/how_pact_works) 再由真实提供方验证消费方的期望。这里可用现有 unittest 和合成记录，先约定来源 ID、项目、版本、时间段及拒绝原因。替身通过不算实机通过。
- **只有依赖产物的步骤才等待。** Immich 的[识别任务](https://github.com/immich-app/immich/blob/9fb8ce76f51f86d7d84e876dc7628e8fc3f00278/server/src/services/person.service.ts#L574-L592) 在特定路径等待缩略图及检测队列，[测试](https://github.com/immich-app/immich/blob/9fb8ce76f51f86d7d84e876dc7628e8fc3f00278/server/src/services/person.service.spec.ts#L1338-L1360) 覆盖重复排队。只参考依赖处理。其[远程推理说明](https://docs.immich.app/guides/remote-machine-learning/)提示会传出预览图，这不符合本实验的私人资料边界。
- **限制并发和检查组合结果。** [Haystack](https://docs.haystack.deepset.ai/docs/asyncpipeline) 依据输入就绪情况并行执行，设置并发上限。[GitLab merge trains](https://docs.gitlab.com/ci/pipelines/merge_trains/) 在组合后的版本上测试。这里可以在实验分支验证组合结果，未启用自动合并、部署或新服务。

## 此仓库能直接使用的工作方式

1. 一个对话维护任务和结果。一个写入者持有 [CAS 协议第 4.2 节](https://github.com/chenzihuan67/cognitive-os/blob/245dab4060b5cb0ab42451d2d7d8b4aa3bb000bb/docs/COLLABORATION-THREE-AI.zh-CN.md#L63-L75) 的写锁，持续做独立小改动。其他程序可以同时运行只读研究和独立测试。工作目录分开仍要遵守写锁。
2. 测试绑定已提交版本，使用互不共享的临时实例。下一项写入继续时，上一项在 CI 的独立检出上测试。记录提交号与失败条件。新提交影响接口时，在组合后的版本重新验证受影响项目。绝不把旧提交的通过计作新提交通过。
3. 资源分开处理。Studio 按通道限制 running 和 unknown 任务。通用 JobQueue 的同实例领取仍只允许一个 running。实验中的独立测试进程不改变两者。单卡重推理优先排队，CPU 解码和隔离回归可重叠。
4. 如果将来需要多个独立编码者并发写入，需先变更协作协议，明确独立目录、分支、共享接口归属及集成顺序。现有协议继续生效。[Git worktree](https://git-scm.com/docs/git-worktree) 能隔离检出目录，无法替代写入授权。[Codex 子助手](https://developers.openai.com/codex/subagents/) 可以分摊独立分析，也增加上下文和消耗。本次对照只用本地进程。

## 实际并发对照

在 Linux 的同一份 [fc330cc](https://github.com/chenzihuan67/cognitive-os/commit/fc330cc95c6bf4df97c7ac52a5c08485d076373e) 上，用相同 Python 环境和独立临时目录运行 3 组测试。每次都重新启动测试进程。先串行，再并行两次，最后串行。每轮核对用例名摘要与计数。

| 每轮 | 视听 | 资料和知识 | 工作台和队列 | 整轮实际耗时 |
|---|---:|---:|---:|---:|
| 串行 1 | 7.90 秒 | 19.71 秒 | 4.83 秒 | 32.46 秒 |
| 并行 1 | 15.57 秒 | 28.85 秒 | 8.69 秒 | 28.86 秒 |
| 并行 2 | 18.18 秒 | 30.56 秒 | 10.32 秒 | 30.57 秒 |
| 串行 2 | 9.92 秒 | 22.30 秒 | 5.56 秒 | 37.79 秒 |

每轮 38 + 65 + 23 = 126 项通过，无跳过。串行均值 35.12 秒，并行均值 29.71 秒，耗时降低 15.4%。并行时资料组自身用时反而上升，整轮仍取决于最慢的一组。样本小，系统负载未固定。没有测量多个编程助手、订阅额度或整个开发周期。

[原始计时和用例摘要](VAULT.json)中的 parallel.lanes 列出全部测试模块。复现时在同一干净检出中，对每组使用独立 HOME、TMPDIR，限制 OMP_NUM_THREADS 和 OPENBLAS_NUM_THREADS 为 1。分别启动一个 Python 进程用 unittest 加载该组全部模块，串行等每组结束，或同时启动三组后等待全部结束。以单调时钟记录整轮。该对照与插件单测有交集，数量不能相加。

## 以实际边界决定拆分

功能清单和测试分组不规定最终模块数。建议按理解证据、保存及复核知识、组织项目任务、运行算力与工具四个方向审查需求，权限和可替换性贯穿全部方向。实现时有独立信任边界或替换需要才新增接口。共用授权和原子事务的数据尽量放在一起，模型和可重建索引不持有最终决定权。

另一次并发检查使用五组独立临时目录，选取已存在的测试。视听 17 项、储存 15 项、纠正与迁移 10 项、项目与启动 6 项、模型资产回收 3 项通过。另 1 项 Windows 控制台创建测试在 Linux 跳过。五组各自的运行区间有 2.41 秒重合，不代表五个编程助手或五套系统已经交付。

- [现有资产回收测试](../tests/test_model_assets.py#L51-L69)已区分恢复、最后引用和永久清理。[Nextcloud](https://docs.nextcloud.com/server/latest/user_manual/en/files/deleted_file_management.html)和[其恢复测试](https://github.com/nextcloud/server/blob/d3832c59d39fe644eec4d324f8517be60aa0d5f1/apps/files_trashbin/tests/TrashbinTest.php#L367-L540)考虑原目录丢失与命名冲突。跨项目资料不能自动退回公共根目录。可恢复的误删与撤销授权应独立判定，恢复不得复活撤权。
- [OpenFGA 一致性说明](https://openfga.dev/docs/interacting/consistency)说明权限变化后仅依赖缓存可能返回过期结果。沿用本地授权前后核验，拒绝旧版本。注意 [SQLite 读事务快照](https://sqlite.org/isolation.html) 不能替代一次新的读操作。
- [River 逐次验证](https://riverml.xyz/latest/api/evaluate/progressive-val-score/)先预测、评分，再学习。应当记录更正前结果、不同来源上的泛化、冲突停止和撤回效果，避免用同一条更正前后的命中率证明泛化。未在本项目启用自动训练或远程授权服务。
