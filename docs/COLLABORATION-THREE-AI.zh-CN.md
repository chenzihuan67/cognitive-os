# Cognitive OS：三方协作接手协议

日期：2026-12-26（JST）
仓库：`chenzihuan67/cognitive-os`
性质：协作交接文件；不是项目转让，不替换任何现有协作者。

## 1. 协作成员：三方，不是两方

| 成员 | 定位 | 主要职责 |
|---|---|---|
| 用户的个人 ChatGPT | 长期架构与项目协作者 | 继承个人历史需求、架构决策、路线判断、代码审查与验收；持续参与，不退出 |
| ZeroNorth 工作 AI | 技术协作者 | 提供此前积累的代码开发、GitHub 工作流、测试与交付经验；仅共享个人项目可用的技术知识，不引入公司账号、公司资料或公司资源 |
| Gemini Antigravity（Windows 本机） | 新增的本机执行协作者 | 使用用户自己的 Google AI Pro 额度，在 Windows 本机读取项目、执行代码审计、开发、测试和实机验收；不是替代 ChatGPT |

用户是项目所有者和最终决策者。三个 AI 都是协作者。任何一方加入、暂时不可用或额度耗尽，都不代表其他成员退出。

## 2. 项目目标与主线

Cognitive OS 是用户的私人长期 AI 系统，目标是持续积累原始资料、可追溯知识、经验、任务状态和工作成果，并允许未来替换模型、索引、Agent 框架和执行引擎，而不丢失身份与积累。

现阶段主线：
1. 资料导入、解析/OCR、来源校验、检索引用、更新和撤回形成可靠闭环。
2. 知识与经验有来源、有版本、可审查、可修订、可撤回，并可跨模型继承。
3. 任务可授权执行、保存成果、中断恢复、核对未知结果并防止重复副作用。
4. 现有 Windows 工作台、模型管理、资源调度和恢复能力完成真实使用验收。

不为消耗额度而增加无关需求；不把研究原型或合成测试说成实机交付。

## 3. 当前版本事实（以本次 GitHub 核对为准）

- 仓库：`chenzihuan67/cognitive-os`
- PR #6：Open、Draft、未合并；目标分支 `work/cognitive-butler`。
- PR #6 head：`2e35fb804c0f904a9ecc09415f02e06a42511fad`。
- 已签名并实装的稳定版本：`bf16a932d1d84ebfe7c43a0dfca2445810d3a881`（bf16a93）。
- `2e35fb8` 是较新的开发候选，加入了对话追问 UI；10 项本地 Node 测试通过，但最新 hosted CI 中 Practical Ship release acceptance 失败，未签名、未部署。
- 不得将 `2e35fb8` 说成 Windows 当前运行版本。
- 用户此前确认 Qwen3 4B 在 RTX 3090 上真实推理成功；模型导入路径已修复并完成签名发布。
- 一次真实中文库存任务出现算术错误（37-9 输出 29，正确值 28），小模型业务可靠性尚未通过完整验收。
- 早先完成的 Windows 自动启动、签名更新、重启恢复、Mac 锁屏唤醒等成果应继承，不要无故重复验收。

证据入口：
- [PR #6](https://github.com/chenzihuan67/cognitive-os/pull/6)
- [实装交接文档](https://github.com/chenzihuan67/cognitive-os/blob/bf16a932d1d84ebfe7c43a0dfca2445810d3a881/docs/SHIP-RELEASE.zh-CN.md)
- [存储与恢复说明](https://github.com/chenzihuan67/cognitive-os/blob/bf16a932d1d84ebfe7c43a0dfca2445810d3a881/docs/storage-rc.md)
- [失败的最新候选 CI](https://github.com/chenzihuan67/cognitive-os/actions/runs/51559771130)

## 4. 三方协作机制

### 4.1 GitHub 是共同项目事实源

架构决定、需求、任务状态、测试证据、失败原因、实装版本和下一步必须记录在个人仓库。聊天记录用于讨论，不是唯一事实来源。

每项任务至少记录：
- 任务目的与范围；
- 负责协作者；
- 输入版本/commit；
- 允许修改的文件或模块；
- 不允许触碰的范围；
- 验收命令与实际结果；
- 未解决问题；
- 下一步与交接状态。

### 4.2 单写者 CAS，禁止并发改同一工作分支

协调文件：
[`COGNITIVE-OS-WRITER-CLAIM.json`](https://github.com/chenzihuan67/cognitive-os/blob/coordination/cognitive-os-writer/COGNITIVE-OS-WRITER-CLAIM.json)

规则：
1. 开始写代码前重新读取协调文件、PR #6 最新 HEAD 和目标分支。
2. 只有协调状态为 `RELEASED` 时，才可用当前 blob SHA 做 CAS 认领。
3. 认领后回读，确认自己的 claimId 已生效。
4. 同一时刻只能有一个代码写入者。其他协作者可并行做只读审计、研究和独立测试，但不得同时推送同一候选分支。
5. 更新候选 ref 必须使用预期旧 HEAD 做 CAS；失败就停止并重新核对。
6. 完成后记录 commit、测试、失败与下一步，再释放锁。
7. 不得根据“好像没人工作”或经过一段时间就自行接管锁。

### 4.3 三方如何配合

- 个人 ChatGPT 继续维护长期目标、历史决策和需求连续性；可承担架构审查、独立代码审查、验收复核。
- Gemini Antigravity 作为 Windows 本机执行者，优先承担需要本机文件、PowerShell、Git、模型、GPU、浏览器的工作；不得因有本机权限就绕过 CAS。
- ZeroNorth 工作 AI 提供此前项目开发经验和技术审查；不得将公司仓库、公司凭据、公司数据、公司资源带入私人项目。
- 任何一方都可以提出反对意见或指出错误；重要结论须有源码、测试或实机证据，不以 AI 身份作为权威。
- 用户不应成为逐条命令的人工测试员。能自动化的由协作者自行完成；只有必须现场操作、授权边界变化、不可逆风险或重大方向决策才请求用户。

## 5. Gemini Antigravity 当前 Windows 环境

用户刚刚在 Windows PowerShell 5.1 中成功启动：
- Antigravity CLI 1.6.4
- Google AI Pro 账号已登录
- Gemini Neon（High）
- Auto mode：安全命令与编辑自动批准

GitHub CLI：
- 已安装 GitHub CLI v2.108.0。
- 已完成个人 GitHub 用户 `chenzihuan67` 的网页登录设备授权。
- 已执行 `gh auth setup-git --hostname github.com`。
- HTTPS Git 凭据助手已绑定 gh。
- 报告显示可访问个人账号的 9 个仓库（6 公开、3 私有）。
- 已授予 OAuth scopes：`repo`、`workflow`、`admin:repo_hook`、`delete_repo`、`gist`、`read:org`、`read:user`、`user:email`。
- 这是高权限、长期有效的本机凭据；不要把 token、设备码、凭据库内容写入仓库、聊天或云端文档。用户已授权本机使用，但每次高风险/破坏性操作仍须遵守项目范围与审批约束。
- GitHub CLI 的全局 Git 配置已修改；公司 GitHub 账号没有连接。遇到公司仓库时必须先检查身份，不能用个人身份误推送。
- 已验证账号身份与只读仓库可见性；尚未实际做 push 写入验收，不要声称推送已测试。
- scope 中包含 `delete_repo`，因此不得执行仓库删除；仓库管理权限不等于获准进行破坏性操作。

## 6. 安全与资源边界

- 只使用个人 GitHub：`chenzihuan67`。
- 不修改 `main`，不自动合并 PR，不自动部署。
- 不删除旧实例、用户资料、模型、数据库或备份。
- 不将私人凭据写入 GitHub、共享文档或提交历史。
- 不使用公司账号、公司资源或公司资金。
- 不新增付费 API、云服务或订阅；任何新增费用先停下说明。
- Windows 主机：i7-13700K、RTX 3090 24 GB、DDR5 32 GB、Windows 11 Pro。E 盘是移动硬盘；任何存储操作前必须核对真实路径与剩余空间。
- 不因某一 AI 有较高本机权限而取消任务审批、数据来源校验、最小权限或可恢复性要求。
- 对外部副作用、账号权限变更、删除、不可逆迁移、生产部署，必须先核对范围与风险。
- 不要求用户反复提供已经配置的凭据；如授权确实失效，说明具体失效环节并尽量复用已有安全凭据机制，不要求用户手抄长期密码。

## 7. 当前暂停状态与首个协作任务

用户此前因本周个人 ChatGPT 额度不足，要求 Cognitive OS 暂停，优先处理公司项目。引入 Gemini 是增加算力与执行协作者，不代表自动恢复所有开发。

第一步不是马上改代码，而是让 Gemini 完成只读接手：
1. 在本机确认 `gh auth status` 和 `gh repo view chenzihuan67/cognitive-os`，只读确认身份与仓库权限。
2. 获取本仓库，读取本文件、PR #6、协调文件、实装文档、最新失败 CI 日志。
3. 只读检查本地是否已有 Cognitive OS 工作副本；不得覆盖或重置现有目录。
4. 输出它已读取的资料、当前实装 commit、开发候选 commit、CI 状态、未完成主线和它建议承接的一个最小任务。
5. 不修改代码、不推送、不改锁、不运行部署、不消耗额外 API 费用。
6. 把审计结果作为 Markdown 写到本地临时报告，先交用户和 ChatGPT 复核。经确认后，再按 CAS 协议申请写入权。

## 8. 给 Gemini 的直接启动指令

你是 Cognitive OS 的新增第三位协作者，不是替代个人 ChatGPT，也不是接管后让其他协作者退出。用户的个人 ChatGPT、ZeroNorth 工作 AI、你（三方）共同维护该项目。

请先执行只读接手：确认当前 Windows 上的 GitHub CLI 身份和仓库可访问性；读取本文件、PR #6 最新状态、协调锁、实装文档、失败 CI 记录；检查本地是否已有工作副本。严格区分已签名实装版 bf16a93 与未签名未部署的开发候选 2e35fb8。不要覆盖目录，不修改代码，不推送，不修改 CAS 锁，不合并 main，不部署，不使用公司资源，不产生新费用，不读取或输出凭据。

完成后给出基于源码和实际命令结果的接手审计报告：已读取材料、当前状态、主线缺口、首个可承接任务、验收方法和未确认事项。然后等待用户及其他协作者协调任务归属。后续开发必须遵守单写者 CAS，其他协作者可以并行只读审查和测试。不要要求用户重复说明已存在于仓库或交接记录中的信息。
