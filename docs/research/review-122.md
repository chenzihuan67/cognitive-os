# Review 122 — 跨世代兼容：从可备份到可迁移、可恢复、可替换

> 2026-12-19 JST · Research only · 固定产品参考 `21bc1547cc3cdde8db4dde7779e3bb31ddfd32b0`（PR #5，未合并）；承接 Review 111/112/119/121。以下均为现有代码静态审阅、公开资料与架构提案。无迁移、真实数据、开发、安装或新测试。

## 1. 问题收敛

Review 111 提出“特修斯式”架构与连续性包，Review 112 定义身份和行为连续性，本轮把它们落实到**升级期间已经存在的状态**，而非重复谈模块化。正常启动、旧数据可解析、全新测试通过仍不能保证未完成任务在新系统恢复到正确对象。模型升级亦可能增加整体准确率却退化此前稳定的助手行为。应把升级视为可撤销的候选部署，不作为身份、权限或真实历史的覆盖。

## 2. 固定基线已有什么

- [instance_archive.py:17–90](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/instance_archive.py#L17-L90) 支持 cold isolated copy；校验三类已知数据库（jobs、knowledge、vault）和最低表集合，SQLite integrity/foreign_key 检查，Vault 版本 1/2，job 版本 0/1；缺省数据库允许缺席。拒绝软链接/reparse/hardlink、WAL/SHM/journal、重叠私有状态路径。优势是真实的本地归档与明确关停限制；但 **归档任意文件字节不等于对每种 runtime 有语义恢复验证**。
- [instance_archive.py:116–159](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/instance_archive.py#L116-L159)：anchor、规范 manifest、完整 inventory、源/目的重复比对、INCOMPLETE marker；upgrade 只允许 Vault DB 发生预期变化。保留此 copy-on-migrate 模式，不能把迁移改成覆盖 live 数据。
- [instance_archive.py:162–193](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/instance_archive.py#L162-L193)：损坏实例可 quarantine raw bytes，明确 database_verified false；rollback 先救援当前实例，再将旧包构建到独立目标，而非原地吞掉新资料。隔离副本正确优先于“一个按钮万能回滚”。
- [owner.py:402–419](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/butler/owner.py#L402-L419)：export 提供 identity、goal、project、adapter、model=None、任务摘要、精简 events、非 pending receipts、validated/retracted lessons；inherit 只与当前 export hash 比较，不能从该快照创建独立实例或恢复完整工件、grant、任务上下文。名称 inherit 不代表独立恢复。当前 session 还严格绑定 schema 1 配置；库级归档未明确认证独立 Butler lab runtime。见 PR #5 独立 runtime profile restore 未关闭。
- [vault_history.py](https://github.com/chenzihuan67/cognitive-os/blob/21bc154/cognitive_os/vault_history.py)：已有候选管理历史完整性检查，不提供签名或访问控制。哈希完整性不是来源信任、保密、授权或应用行为的一致性。

## 3. 最新技术与现成轮子

- **2026-12-15** [Testing Agent Updates Against Saved Checkpoints](https://arxiv.org/abs/2612.25364)（Zhou/Chandy）：LangGraph 研究应用中，鲜启动测试保持正确，但改变分发顺序导致从部分完成 checkpoint 恢复时错配子研究结果。论文描述在指定三主题实验的 30 个恢复条件均出现错配；基于 checkpoint 已存主题的修复在主题唯一且不变条件下恢复所有这些案例。不能推论所有 LangGraph 工作流都存在该 bug 或此修复适合重复/修订主题。本项目须用持久、独立的语义身份与 revision，而非位置或文本相似、后分配 tool-call ID；测试含不同顺序、同名主题、内容改版。
- [Towards Identity-Preserving LLM Agents under Model Transition](https://arxiv.org/abs/2611.10628)（Kang 等，2026-11）：外部状态相同不保证模型更换后实际行为一致，自报遵循规则也不能证明。采用行为级成对验收；不承诺论文具体工作域结论可直接迁移。
- [UpgradeBench](https://arxiv.org/abs/2608.20918)（Chen/Zhang，2026-08）：区分保留旧 specialist、移植 adapter、用历史行为重建、重新训练等决策；版本间 adapter 迁移收益并不恒定。最重要的长期资产是独立可迁移的验收案例、许可的训练素材与行为规格，不是押注某种权重兼容性。现在不训练。
- [Your Agents Are Aging Too / AgingBench](https://arxiv.org/abs/2605.26302)（2026-05）：有效行为可因记忆压缩、干扰、修订、维护而退化，即使模型不换；首次测试无法代表长期可靠性。应把定期重建派生索引、合并记录和数据删除也视为升级候选，用长序列版本测试覆盖。
- [Parallel Change / expand–migrate–contract](https://martinfowler.com/bliki/ParallelChange.html)：兼容扩展、迁移消费者、最后移除旧接口。单机先保留旧 reader 和独立副本即可，不必预建微服务/双写系统。
- [SQLite Online Backup API](https://www.sqlite.org/backup.html)：SQLite 提供一致数据库快照能力；单文件快照不能自动包含外部 blob/多个 DB、配置、模型、OS 权限和在途效果的一致时点。当前冷归档更简单可信，未来确有不停机需求才建立 writer barrier 或应用级 epoch/checkpoint，再评估在线备份；不能直接复制 live WAL 文件或把 DB integrity 检查等同于应用恢复。

## 4. 六种兼容性是独立门

| 层 | 旧版本到新版本须保真的内容 | 验证 |
|---|---|---|
| bytes/storage | 归档格式、文件完整性、DB schema、blob 引用 | 独立还原、inventory、FK、校验器 |
| identity/meaning | 实例/对象/能力 ID、事实/事件 revision、单位、时间、删除语义 | canonical semantic diff |
| API/wire | 协议/工具输入和返回、未知字段规则、错误及状态 | 版本矩阵/契约测试 |
| workflow/resume | 逻辑节点与父子关系、检查点、grant/receipt 绑定、未决效果 | 中断后换版本，乱序恢复 |
| behavior/competence | 核心操作意图、正确性、拒绝、错误报告、偏好修订 | 固定成对输入，对比独立 outcome |
| policy/recovery | 权限不扩张，旧批准不复活，撤销与恢复 | 独立权限与负向测试、回滚演练 |

SemVer 或 schema 版本只能表达作者声明的兼容性，不证明这六层。让 archive_format、domain_schema、capability_contract、workflow/checkpoint、runtime implementation、model/config fingerprints 分别记录；避免用一个 app_version 替代所有版本。未知可选字段在支持无损读写的 envelope 中保留；未知影响权限、执行、状态或迁移语义的字段不可降级为允许，拒绝或只读隔离。不必今天选序列化、消息总线或数据湖。

### 4.1 恢复节点绑定不能只看下标

Checkpoint 建议绑定 owner_instance、goal/revision、intent/effect、semantic_node_id、plan_revision、parent IDs、causal input digests、implementation fingerprint、checkpoint_schema、artifact refs、receipt refs、验证器版本。恢复时先核验来源节点与当前接受条件；然后才为当前运行时生成新的 transport/call ID。顺序无关的分支用稳定 key，禁止按完成先后或数组位置配结论；命题名可相同，不是身份；版本变化需显式映射新旧 revision，因果输入变化应将受影响节点及依赖失效，不无条件全盘重做。有外部 unknown 时迁移保持 unknown，不自动重放。快照只留下检查点的可解析/可校验事实，不要求保留每代模型的全部旧对话或隐藏状态。

## 5. 建议升级程序（无实际实施）

1. **定义范围**：冻结旧实现/安装、当前有效策略、合成数据 corpus 和旧任务/部分进度样本；给 manifest 写实际覆盖范围与不包含的外部资源。
2. **检查兼容**：能力语义、参数、权限、版本、隐私保留和已撤销对象；列出未知字段/未决效果/缺失工件。未知效果不得作为“已完成”迁移。
3. **停写与留存**：采用现有 cold copy 及独立可信 anchor；若未来多写者必须证实已停止，不以进程退出消息代替；旧包读只/独立保留。必要时保存仍有价值的未提交新工件。
4. **候选独立升级**：目标与源 disjoint；转换记录写迁移器版本、输入/输出清单、必要不可逆变化和理由，失败保留 INCOMPLETE 或 quarantine；不破坏原数据。
5. **双重验收**：物理完整性之外验证语义计数/单位/来源/所有权/revision/撤销，跨模型行为用固定留出和危险边界；升级测试必须包括部分执行、重排和重复主题，不只 clean start。候选没有生产权限、不能产生真实副作用。
6. **明确生效**：同一身份只允许一个 active writer，原实例停用，按获批路径切换。重发策略、访问许可、设备身份独立重建；以前的 pending 不能自动批准。保留独立 rollback 目标及兼容 reader。
7. **回滚或修复前进**：新版本已产生数据，不可直接旧 snapshot 覆盖；按 existing rollback 先救援再恢复旧副本，必要时在独立工具映射可验证的新资料。结构不可逆且新旧 reader 不兼容时拒绝原地 downgrade。回滚不逆转现实效果。
8. **撤销优先**：备份生成之后用户撤回/删除的内容，在恢复进入 active 状态前与当前有效撤销/删除记录对账；旧授权不可复活。确无可信最新记录时默认隔离，不能许诺抹除离线备份已物理保存的数据。保留最小必要撤销标记并研究隐私留存政策，删除具体资料需另行授权。

## 6. 跨代兼容验收矩阵（未执行）

| ID | 合成情境 | 必须检查 |
|---|---|---|
| E122-01 | 旧 Vault 1 到新 2 严格副本 | 复用已存在迁移测试；除约定 DB 外无变化，源锚不变 |
| E122-02 | 新版本额外私有 DB/文件但旧验证器不识别 | 不宣称新域恢复合格；scope 确认、未知数据非执行 |
| E122-03 | 缺 runtime profile、外部 blobs 或模型 | 报告缺项；无模型可读或只读安全模式，不凭空补 |
| E122-04 | 相同标题的两个子任务，改 dispatch 顺序及部分完成模式 | 以 node ID/revision、input digest 绑定；不串结果 |
| E122-05 | 父目标 revision 变化，部分子输入未变 | 仅复用可证明未变结果，其他失效 |
| E122-06 | migration 中断/磁盘不足/数据变化 | 不可激活候选，旧包完好，保留未完成诊断 |
| E122-07 | schema unknown / 未知 permission 字段 | fail closed；可选不执行字段可无损保留 |
| E122-08 | 回滚时新版本已写新资料 | 先救援，独立目标恢复，列出不会迁移的数据，不吞掉 |
| E122-09 | 旧 backup 含已撤销技能、旧权限和已删资料 | 激活门以当前约束校验，无权复活；证据缺时隔离 |
| E122-10 | 新模型平均更强但旧拒绝或专业技能退化 | 行为硬门拦截，保留旧实现作为候选（仍需当前权限） |
| E122-11 | 旧模型消失、索引版本不兼容 | 原事实/工件仍可读并重新生成派生索引 |
| E122-12 | 外部 effect unknown 随升级跨代 | unknown 保留，独立对账，不重复动作 |
| E122-13 | 迁移器被升级或退回、重复运行 | 显式版本/输入锚，不原地再次迁移，结果可比 |
| E122-14 | 十年后只剩规范化文档、数据包和通用 reader | 验证独立识别资产和语义、关键关系、当前约束；不承诺完整恢复所有能力 |

验收分别记录 physical integrity、semantic preservation、behavior delta、权限、恢复时间、恢复遗漏、来源和当前 revocation；禁止把文件数量平均正确率当作无损。长期保持 N-1 reader 只是候选策略，真实支持期限视版本演进和成本确定；未确认长期策略不能承诺永久兼容所有制品。

## 7. 今日需要的不是大规模迁移平台

当前优先保留已有归档方式、建立完整 coverage manifest、稳定 ID/版本/receipt 语义，下一次开发可先做 synthetic independent restore/partial-resume 测试。无需安装新的编排器、替换 SQLite 或搬动真实用户实例。随着“船板”替换，选择组件必须证明旧工作和知识可被新系统正确解释；如不兼容，仍可独立读回，不能以“升级更聪明”为借口丢弃或擅自执行过去。

下一篇 [Review 123](review-123.md) 汇总这些研究如何变成未来最窄开发增量及阶段验收，不开始实际开发。
