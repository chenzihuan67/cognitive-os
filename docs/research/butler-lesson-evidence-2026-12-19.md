# 2026-12-19 W4：合成经验证据闭环（可反驳而不自动执行）

基线：`e6e88b0c3fb1c8c25fe3246b0d9bc84821b5364a`，tree `0601169b43aecdfec2d1712cafade86b1b140ef6`。W3 的新实例重提案与权限独立机制保留。

## 实现与边界

- 原 lesson 验证仅对比另一 accepted 样本类型。现在要求 candidate 文字、反例、来源/替换、修订、原请求参数和请求/审批/回执事件完全对应；来源若已接受则检查其报表语义与历史见证，若失败则只核查登记和 queued/running/failed 事件，明确记录失败非成功。
- 验证必须另一实际语义核验通过的 accepted 报告、不同任务、不同固定样本。在同一事务写验证绑定；替换旧经验时旧 tombstone、新验证和摘要不可部分写入。保留可随时撤回的原机制，不用证据核验阻止安全撤回。
- 新增 owner-only lesson-evidence 与只读 inspect-lessons-archive，复用 W2 归档 SHA-256、SQLite 与合成任务覆盖验证。经验以 candidate/proposal_only、validated/context_bound、旧 legacy_association_rechecked、retracted 区分。旧经验保持标记，新上下文不匹配禁止回退到 legacy；同时修复 report capsule 的同类降级缺口。
- 证据报告不回传候选方法/反例原文字、凭据、任意文件路径。文字是待人复核的信息，仅保留摘要及依赖任务关系，不证明真实语义、泛化、原因或采纳资格。没有自动注入/执行/学习、未导入旧记忆或授权。仍不宣称完整归档语义认证。
- 仅合成安全边界；不访问真实文件、真实模型、生产数据/实例或用户机器。原 9 个 bridge 工具保持原样。

## 验收

新增 13 项经验专项：源离线只读核验、失败见证、相同样本/待审拒绝、审批/文字/输出篡改、旧版经验及撤回、新报表和经验拒绝降级、替换与回滚、缺失经验检测。另原 Butler 22 项无修改。完整回归结果如下。

W3 [Butler](https://github.com/chenzihuan67/cognitive-os/actions/runs/50344798004) 与 [Production foundation](https://github.com/chenzihuan67/cognitive-os/actions/runs/50344798077) 两套远端 CI 均 completed/success。

| 环境 | 总数 | 通过 | 跳过 | 失败 |
|---|---:|---:|---:|---:|
| Linux Python 3.12 完整回归 | 275 | 274 | 1 | 0 |
| Linux Python 3.13 完整回归 | 275 | 273 | 2 | 0 |
| Python 3.12 Butler 专项 | 80 | 80 | 0 | 0 |
| 新经验专项（包含于上行） | 13 | 13 | 0 | 0 |

上一轮 262 项逐项保留、无移除；原始 217 项全部保留。Windows console 专属 test 跳过，Python 3.13 环境另缺 MCP SDK。本地 smoke 原合成摘要一致、restart_verified=true、inference=false。本地浏览器环境缺 Chromium 二进制，依赖对应 CI；无实际 GPU、OS 隔离、模型、家庭数据验收。
