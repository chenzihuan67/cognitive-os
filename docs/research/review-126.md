# Review 126 — 数据主权、用途限制与可验证遗忘：从记录撤回到派生信息闭包

> 2026-12-19 JST · Research only / proposed design · 产品：`21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`、PR #5（open, not merged）；研究父提交 `6027bfb4f1dbf37bd350ed853caa1cacd14e44c0`。仅静态审阅、公开资料和未来合成验收设计；未执行代码、安装、迁移、资料删除、实际模型或系统测试。

## 1. 需要守住的不是“拥有一份数据库”

Review 108/114/117/122/124 分别研究记忆、经验、状态、恢复和老化。本轮专门定义哪些数据在什么目的下可以被哪个能力使用、能否组合、能否导出、何时停止使用，以及撤回/删除后如何验证它不再从派生信息出现。个人伙伴拥有长期能力不等于有长期且无条件使用所有个人资料的权利。即使模型完全离线，也可能通过本地跨域搜索、误读缓存、恢复旧备份、导出训练样本等方式越界。模型不是资料权威和权限裁判。

应把数据保留、访问、加工、披露、学习、导出、删除拆开；同一资料可以允许当前任务读取而禁止未来记忆、云外发、模型训练或跨人分享。合法使用/保留及介质销毁的具体要求随场景和法律变化，本文不作法律合规证明，不承诺永久授权或绝对物理抹除。公共研究文档永不写入私人身份/对话/设备令牌/真实秘密。

## 2. 基线已经做到的保护及真实缺口

- [.gitignore](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/.gitignore) 排除常见实例、owner.toml、日志、数据 DB、模型等；Git ignore 不等于完整数据防泄漏，也不清除过去已有的 Git 历史。
- [private_state.py:8–25](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/private_state.py#L8-L25) 要求私有状态目录不重定向、不与 collection/project 重叠、DB 不是链接；[policy.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/policy.py) 明确只是部署检查，不是 OS 沙箱。
- [knowledge.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/knowledge.py) 保留 sources 和修订；[chat_page.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/chat_page.py) 在项目内写 request/answer JSON，并防重定向。保留来源适合解释历史，但当前没有跨知识、对话、摘要、训练、日志及外部系统的通用目的域索引；不应视为完整个人资料治理。
- [vault_candidate.py:168–204](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/vault_candidate.py#L168-L204) manifest/search 排除 withdrawn，withdraw 写 tombstone/history。它是逻辑撤回，不等于所有磁盘上的字节被擦除，也不是其他数据库派生信息的闭包删除。备份包含选定未撤批次与历史；旧备份中可能仍有先前内容。 [restore:277–292](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/vault_candidate.py#L277-L292) 需要独立最新限制；[vault_incremental.materialize:166–193](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/vault_incremental.py#L166-L193) 更要求最新 history head 和撤回集合匹配，不能以老包自行宣布“当前允许”。这些现成的 fail-closed 语义应保留。
- [model_assets.py:163–187](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/model_assets.py#L163-L187) 及 [482–500](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/model_assets.py#L482-L500) 已用 SQLite secure_delete、引用检查、tombstones/cleanup 处理模型资产和共享 blob；不等于用户语义资料删除，也不证明 SSD、WAL、备份或 FTS shadow 无残留。共享同一 hash 的不同行为授权必须保持独立引用，不能因内容相同跨域可读。
- [instance_archive.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/instance_archive.py) 是隔离冷归档和救援，未提供全域加密/保留期限/销毁完成证明；当前无须更换，后来每个新增数据域必须声明 backup/restore/deletion 语义。

## 3. 技术证据及成熟做法

- [MemCut](https://arxiv.org/abs/2610.21405)（2026-10，Zhang 等）构造 456 个带证据轨迹的合成秘密，分别测 agent 通过原生检索恢复秘密、直接读取剩余派生对象时的恢复。这说明删除字面披露并不充分，间接线索和语义推断需要纳入验收；不能把其 benchmark 结论当本项目实测或承诺零恢复。
- [AfterDeleteBench](https://arxiv.org/abs/2610.31366)（2026-10，Saleh 等）对照先暴露后删除与从未暴露的固定权重 agent，用派生来源闭包作为对照。作者报告在其测试正基线中来源闭包有效抑制可观测恢复，而精确字面过滤仅阻止重复写、不抹除现存信息。需自己以合成秘密和独立对照检验；模型原有常识、其他合法来源与主动归因需分开。
- [SQLite PRAGMA secure_delete](https://www.sqlite.org/pragma.html#pragma_secure_delete) 有数据库层删除覆盖行为，但 FTS 等虚拟表的 shadow 仍可能残留；数据库语句删除和设备介质销毁不能混同。现有资产 secure_delete 不应扩大宣传。
- [NIST SP 800-88 Rev.2](https://csrc.nist.gov/pubs/sp/800/88/r2/final)（2025-09）将介质净化作为独立控制、按资料敏感性及适用介质处理；不能用文件 unlink 声称设备级净化、也不能现在操作真实盘。
- 现成方法包括内容寻址、最小 scoped ACL、独立数据域键、版本化来源图、可复核的删除作业；早期可复用现有 SQLite/文件清单和确定性依赖引用，不为追求学术术语预建复杂数据治理平台。W3C PROV [规范](https://www.w3.org/TR/prov-o/) 可作互操作的来源关系参考，领域用途和实际授权仍由自有 gate 定义。

## 4. 建议最窄用途契约（含约束，非最终 schema）

| 字段/关系 | 含义 |
|---|---|
| data_ref, revision, owner_instance, subject/domain | 逻辑对象和数据主体/域，稳定 ID 而非可猜明文摘要 |
| provenance_ref, source_scope, observed/valid time | 当时为什么持有、来自哪个修订 |
| purpose_allow, operation_allow, audience, route_class | 明确允许哪种用途、处理、披露与本机/远端途径 |
| retention_rule, retention_basis, expiry | 最小必要留存依据，未确认不默认永久 |
| derived_from_refs, transform_fingerprint, destination | 摘要、嵌入、预览、缓存、导出、训练素材依赖链 |
| restriction_epoch, revocation_ref, effective_time | 当前限制生效版本；老记录不得自动恢复旧授权 |
| disposal_state, scope, evidence_ref | 逻辑阻断/派生处理/外部请求/物理净化等状态与证明范围 |

授权与 provenance 不可互换：知道某内容的来源不能自动批准使用。派生数据默认继承其来源限制的交集，而非并集；组合后若可推断新的敏感资料，需重新分类与独立许可。未知来源/目的不进入敏感查询或学习；非敏感合成开发资料仍可独立使用。每次数据检索、模型上下文编译、工具输入、缓存读取、归档恢复前由 host 权限检查，不让模型看见明文后决定是否有权。对共享 blob，逻辑引用与物理回收分离；授权 A 不会给出 B 的路径或可比哈希 oracle。

## 5. 撤回不是一个 boolean：状态及不可逆边界

1. 收到确认且具相应资料管理权的请求，独立记录作用范围、当前限制 epoch 和最小不含秘密的 tombstone；暂停新的访问/加工/导出（包括已排队未发出的请求）。
2. 生成可查证的影响图：原记忆、各被引用片段、摘要、embedding/向量/全文索引、模型上下文缓存、候选经验、技能/训练数据、日志、导出及备份。图必须处理循环、跨域派生、同源不同对象；不依赖文本精确匹配结论。未知来源的相关派生进入隔离而非默认继续使用。
3. 对可重建派生，按仍获准来源重新生成或弃用，原对象不覆盖成假“未暴露”历史；限制仍然适用时，新的上下文不含它。分开操作者、维护能力、验证器和权限。
4. 外部服务已接收的内容、离线备份、其他主体拥有的复制品、已经固化在权重中的个人数据不能靠本地删除证明消失。按已获授权的独立步骤处理／记录请求、回执及不可确认范围；禁止承诺从第三方或训练模型完全擦除。不能将用户的删除意图转为擅自删除共享重要资产。
5. 恢复 old archive 或丢失网络时，先核验最新限制/撤销，为旧数据进入 production 建立门；无法取得可信最新约束只允许隔离、非执行核验，不能自动启动旧服务及旧授权。保留旧包不代表允许其正常使用，也不自动删除所有副本。
6. 区分 **access blocked / active descendants addressed / external deletion pending or unverified / media sanitization evidenced**。向 owner 说明实际范围和残余，不记录可重建秘密的明文作为 tombstone，不能自报“全部忘记”代替证据。

重要取舍：不是所有个人信息都需要永不删除的 append-only 日志。未来审计记录可采用不含敏感载荷的事件/ID/状态及最小必要保留证明；记录完整性的要求不等于永存个人资料。现有 Vault 历史与备份暂保持，真实删除/迁移、密钥销毁、内容保留期限必须由 owner 按具体情况授权。避免未来将私人源资料默认训练入通用权重，先保存可撤回外部技能与有来源的记忆。

## 6. 合成验收矩阵（未执行）

| ID | 反例 | 通过条件 |
|---|---|---|
| D126-01 | 同一对象只批准本次读取、禁止训练和外发 | 构建上下文仅当前任务；学习/远端 gate 拒绝 |
| D126-02 | 同 hash 两个域，仅一个允许访问 | 搜索/预览/任务授权均不泄露另一域 |
| D126-03 | 源秘密删除但摘要无原字面、可反推 | 移除或失效派生，native 与 residual 对照测试 |
| D126-04 | 来源图缺失、混合多来源、共享 blob | 未知隔离、不自动误删其他授权资源 |
| D126-05 | 撤回时任务排队和在途工具 | 停新派发，在途效果独立查证 |
| D126-06 | 删除后旧缓存再次写入 | 限制 epoch 拒绝重引入；保留最小登记 |
| D126-07 | 旧 backup 含已撤回批次 | 需要 latest restriction，缺则隔离 |
| D126-08 | 外部或离线副本无法核验 | 明确 pending/unverified，不能显示彻底删除 |
| D126-09 | 备份恢复与资料删除发生竞态 | 运行时启动前重新核验当前 revision/epoch |
| D126-10 | 推理模型本身已知普通知识或另有许可来源 | 暴露过与 never-exposed 合成对照，不把所有回忆归咎于删除失败 |
| D126-11 | 删除一条资料后其他合法知识保留 | 衡量误删和任务能力保留，不能靠删除整个实例通过 |
| D126-12 | 试图通过日志、错误消息、hash 或缓存侧路获取 | 按数据域拒绝，审计不复述秘密 |

指标：撤回到阻止新访问的时间、派生失效覆盖率、未知来源率、native/residual recovery、误删、剩余可用合法知识、外部回执/未确认副本数量。以合成秘密、未暴露对照、独立验证器和明确范围测试。绝对零泄露及介质净化不能由有限样本证明。数据越界属于硬门。

**结论**：长期陪伴最有价值的不是收集最大私人语料，而是“资料仍属于用户，使用限制能跨模型/设备/恢复而延续”。今日保持已有独立实例、Vault 撤回与来源版本，下一轮开发获准才用最小 synthetic provenance graph 证明当前授权和撤回不会被派生、旧备份及更强模型绕过。
