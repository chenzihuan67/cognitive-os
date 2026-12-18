# Review 123 — 从长期研究到最小可验收开发路线：依赖约束、证据门与暂停点

> 2026-12-19 JST · Documentation only / development hold. 产品参考：work/cognitive-butler `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`，main `40f946be3b2e83e54d7383cc5f868704dcf4d68f`，研究父提交 `b0ebaf323a1dd79dd15eec8dba79070177dd9054`。以 Review 106–122 及固定产品源码为依据，既不重新启动项目也不实施路线。没有任何新增运行、测试、合并、发布、安装、迁移或真实实例访问。

## 1. 基线验收证据重新对账

2026-12-19 重新读 GitHub PR/Actions 元数据，而不是把历史交接摘要当当下实测。以下只转述历史结果，**两种 CI 都绑定完整产品 SHA**。PR #5 仍 open、未合并，描述明确 Do not merge。

| 证据 | GitHub 已记录历史结果 | 不能代表 |
|---|---|---|
| [常规 CI #49227435351](https://github.com/chenzihuan67/cognitive-os/actions/runs/49227435351) | success；PR 描述 Windows 217 执行、215 passed、2 skipped；Ubuntu 217 执行、214 passed、3 skipped；两端 Studio browser 三轮；保留原有 195 项、另 22 项 | 两端各 217 全通过；全部真实硬件或模型检验 |
| [Butler integration #49227435453](https://github.com/chenzihuan67/cognitive-os/actions/runs/49227435453) | success；两端专项 22/22，含实际 MCP SDK 1.29.0 stdio、Vault browser、Studio report smoke；PR 记录对应同摘要 | 应将两份测试相加当 239 个独立用例；Hermes/实际模型已验收 |
| [PR #5 详细记录](https://github.com/chenzihuan67/cognitive-os/pull/5) | 本地前后崩溃窗口、重复请求、malformed loopback frame、分页/合成报表与 SDK 客户端；Linux 另行 test_video | 网络完全隔绝、完整生产部署、外部副作用已验收 |

原先“Linux 216 通过/1 skip”概括与本次读到的 PR 常规 CI 详细计数不同；不能混用。专项 MCP 覆盖常规 skip，Linux 另有独立视频检查，但不在此虚构新的合并测试数。下轮真正开始开发须核对原日志/用例清单，保存两 suite 的完整 baseline 及跳过原因。CI 历史成功不等于现在重新跑过。原始链接以完整 SHA / run ID 为准。

PR 明确未完成：Hermes 安装与认证、Windows ACL 证明、HCU、provider account、external channel、付费 API、真实推理/GPU、正式升级和部署。合成 GPU reservation、前台 health，实际 wall time、journal 保留、runtime provenance、独立 runtime profile restore、external effect qualification 仍开放。

## 2. 禁止遗忘现有的可复用成果

| 现有模块 | 可继承 | 当前开放边界（本轮静态判断） |
|---|---|---|
| instance、Vault、assets、archive | 独立实例、模型资产引用、候选/撤回、独立冷归档/救援 | 各 runtime scope/profile、长期语义迁移、撤销一致性 |
| JobQueue、Studio | 持久状态、lane、owner policy、input/spec、artifact、结果复核 | 独立 workflow 恢复、设备状态、不可知远程效果 |
| Butler owner/contract/transport | allowlist、request ID、绑定批准、期限、会话 stop、reconcile、实验历史、候选 lesson | 真模型/代理、进程级 ACL、持久后台 supervisor、能力画像 |
| model_provider/router/owner_control | 薄 provider 接口、安装目录过滤、owner 枢纽与 executor | 跨能力/版本校准、模型指纹、计量、无模型有用路径的广泛验收 |
| butler/resource + preflight | 合成 ticket/unknown、只读模型驻留观测 | 独立真实观测器、硬件锁及外部服务停机证据 |

特别核验：
- [tests/test_butler.py:test_archive](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/tests/test_butler.py#L219-L239) 已验证 archive rollback/rescue 的旧/新 Studio 工件可读；并预期复制出来的旧 lab session 启动报 ValueError。这本身是目录绑定保护，不是已经独立恢复可运行 Butler 实例。保留旧 test，而非删保护换取“恢复成功”。
- [Studio.run](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/studio.py#L177-L244) 已有不同 lane、授权再查、结果尺寸检查/摘要、撤销后丢弃结果和 GPU unknown；不另写一个走捷径的 executor。它对部分异常/非 GPU lane 的 failed 分类不能无条件推广至外部 side effects；Review 121 是在未来扩展时约束，不要求现阶段重写正常报表。
- [Butler preflight](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/preflight.py) 读取 /api/version 和 /api/ps、预期 digest 和 context，qualified 恒 false；context_floor_only 不是长上下文正确率、模型性能、显卡验收。
- [Windows 隔离验收文档](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/docs/butler-lab.zh-CN.md) 已给出前台 CPU 合成 smoke，明确无需 Hermes/显卡、不得复用原有实例、不得真实运行外部工具。

## 3. 低配今日与长远目标之间的架构依赖

建议把已有核心抽象为几条稳定的语义接口：事实/资产、目标与意图、能力、授权、执行/回执、独立验收、持久版本/恢复。保留常驻自有状态的最小权威：实例边界、有效策略、事件/修订、工件身份与 receipt、归档与验证依据。大模型、UI、编排器、搜索/向量索引、模型厂商、特定数据库进程都只是可换的实现；从现有 Python/SQLite 起步即可，未证明需求前不能引入重服务和空壳接口。

依赖顺序（逻辑，不是新类名或开发承诺）：

| 研究簇 | 真正先决条件 | 最窄可保留的长期能力 |
|---|---|---|
| 106–110 基线、记忆、工作台、路由 | 原功能与独立实例保持 | 可用的资产/工作流，低配无模型 |
| 111–113 身份、具身感知 | 语义身份、来源、授权及时间 | 同一身份跨媒介表现，不要求物理设备 |
| 114–115 经验、主动议程 | 验收证据、任务检查点、停机和预算 | 有依据地学习、合适时提出建议 |
| 116–120 动态推理、世界状态、目标、技能、自知 | 版本指纹、语义契约、分离 permission 与 competence | 换模型、合成技能、识别不确定、精准求助 |
| 121–122 恢复与演进 | durable intent/receipt、archive scope、stable node identity | 跨代未完成工作不串、不丢、不重做危险动作 |

这些研究并非全部实现要求。先用真实独立价值驱动最小切片；其他未来能力只登记连接边界与验收，不为幻想提前开发。新模型如果特别强，可以减少委派/学习/路由复杂度但必须同样满足 owner grant、验证、回执、独立恢复。新范式如非聊天、非文字、设备交互也应接到同一身份、知识和权限，而不改变其权威。

## 4. 未来开发授权后建议的最小增量队列

| 阶段 | 目标与退出条件（未实施） | 直接复用 | 暂缓 |
|---|---|---|---|
| D0 基线再现 | 精确 checkout 指定 SHA；读取 PR、历史 CI、原单元/浏览器/专项组；双端合成回归、明确 skip | 现有 workflows、docs/butler-lab | 不合并、不安装代理或真 GPU |
| D1 可追溯的本地价值 | report/资产流程保留；证明输入、约束、结果及版本关联；列真实 unknown；所有模型禁用的操作路径仍可用 | Studio/queue/owner、Vault、policy | 不做新的通用框架 |
| D2 恢复纵切片 | synthetic lost receipt/interrupt/reorder、独立候选恢复语义验收，原目录仍受保护；明确权威恢复流程而非绕过目录标记 | 已有 crash/rollback tests、Review 121/122 | 不碰私有实例，不接真实第三方 |
| D3 可测能力与可复用经验 | 被动 capability evidence；已有确定性 report＋候选 lesson，反例对照、版本失效、适当求助，现有授权不扩大 | owner event verification、Review 114/119/120 | 不训练、不自动修改权限或自写代码 |
| D4 有界主动服务 | 本地合成 agenda 只读提案、有限预算、可暂停、checkpoint、独立分支继续、stop 标记；计划/观察/动作分开 | health、queue、Review 115/118/121 | 不默认常驻、多账号、通知/外网 |
| D5 实机或新能力 | 仅批准的干净环境和模型/设备；先 ACL 与网络限制、真实观测、限额，验证模型/能力/恢复；未通过不得试真实用户实例 | Windows lab、preflight、provider | 生产数据、商业部署、外部效果各需明确新许可 |

D0–D2 依赖优先级建议不是用户已批准的开发命令。实际确认开发时从最新产品基线接续，用小 PR 固定范围、提交及测试证据；不能合并 main、不能把所有历史研究一次变成大重构。本报告不创建开发分支、issue、PR 或更改 CI。

## 5. 所有增量共用四种证据级别

| 级别 | 能证明 | 不能证明 |
|---|---|---|
| S0 静态/公开研究 | 源码存在、设计风险与文献方向 | 执行正确 |
| S1 离线合成 | 已规定输入与环境下的可复现功能、失败/恢复 | 实际目标硬件/隐私边界/模型质量 |
| S2 隔离真实环境 | 获批 OS、模型、引擎及资源约束的实测 | 所有主人资料、所有设备及第三方接受 |
| S3 主人实际验收 | 指定用途、实际配置、授权与结果满足要求 | 任意其他版本或未来场景 |

所有运行记录绑定 commit、环境、版本、fixture/corpus、验收器、结果、跳过、未知、资源成本、数据来源范围；不同等级不可互换。新的工具/模型/插件要记录许可与接入范围，候选原始来源、版本、可卸载与失效路径，数据保留必须独立。平均成功率不可冲淡越权、重复不可逆效果、撤销失效、错配或丢失资料等硬门。持续比较 baseline、candidate、no-model/no-skill 对照；只报告已测到的证据。

## 6. 研究工作的自我停止逻辑（本轮仅作建议）

为了不让负责人不断回答“继续”，研究按可独立完成的批次推进：检索并存可核验来源、核对固定源码、标注新增观点与先前记录、定义可证伪的假设/反例、落到 GitHub 研究分支、核验写入与代码不变。每一批完成后，下轮可以自己研究相邻的未决问题；无需因章节结尾、可自行调查的信息或无关假设选择而打断。若一个问题等待主人，仍可继续所有不依赖该问题的只读研究，不承诺无限期运行。

真正需要 owner 的事项：
- 要改变生产代码、运行新测试/安装依赖、访问实际系统/数据、使用付费额度/外部服务、迁移/发布/扩大授权；
- 不可能从现有公共或已授权的资料解决而且改变方向的关键价值取舍；
- 需要实机证据时不能伪造结果或无限延伸纯理论来替代。

阶段代码目标、真实硬件指标、数据留存期限及高风险动作边界尚未由 owner 确认，留作对应关口确认，而不是当前提前索要全部答案。若下轮仍处纯研究，仅新增文档归档，不消费模型 API、额外服务或修改真实实例。不能因为项目愿景而把“持续研究”误解成“允许实际开发”。

## 7. 下一批真正值得深入的开放问题

1. [长期系统老化、记忆维护、自我诊断与衰退检测](review-124.md)：如何区分正确事实被压缩、检索被干扰、旧知识未失效、模型行为退化。承接 Review 122 引用的 AgingBench，但专注长期运行而非迁移。
2. [真实个人硬件的冷/热分层、资源能耗/成本与工作时间约束](review-125.md)，研究无模型待机、低配路径、用户交互优先和最小唤醒；不假定必须全天运行大模型。
3. 面向家庭与办公的个人智能系统长期隐私/数据生命周期：来源许可、用途、导出/删除/传播失效、离线恢复与跨设备安全，公开研究中避免个人数据。
4. 人机协作和主动性：如何用低注意力、少量精确问题帮助主人，同时避免失控；研究实用任务与可审计注意力队列，不追求拟人表现或未经同意的行为观测。

结论：先实现可实际独立工作的“小木板”，守住这些可检验的边界。将来可逐块替换而不是围绕当前模型筑死系统；研究不能保证未来每项技术或行为兼容，却能让不兼容被发现、隔离、修复或安全退回。当前仍处 development hold；唯一已请求的持久变更是独立 GitHub 研究文档记录及索引。
