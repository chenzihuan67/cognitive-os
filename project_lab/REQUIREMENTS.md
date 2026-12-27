# Cognitive OS 全部需求核对

2026-12-27 · 个人实验分支 `experiment/video-understanding-20261227` · [项目接续记录](PROGRESS.md) · [系统接入边界](SYSTEM-STATUS.md) · [恢复复验](INDEX-REPLAY.md) · [预处理复验](PREPROCESS-CHECK.md)

**算力协作已经用于项目开发。视听、教学与工作室仍处在实验阶段。** 固定测试通过并不意味着可以授权任意工作，也不能据此将私人资料交给实验代码。下表区分仓库实现、旧实机证据和当前验收。

## 原始八部分

| 范围 | 已核实 | 未完成或限制 |
|---|---|---|
| 一、双向算力协作 | [CPU 工具](../compute_lab/local.py)、本地 Ollama 和外部 CLI 的受限任务已接通。开发时使用 Cognitive OS 处理回归日志、分类、汇总及中断接续 | 新会话不会自动取得家庭电脑控制权。未证明订阅净节省 |
| 二、开工核验 | 核对[架构](../docs/architecture.md)、[三方协议](https://github.com/chenzihuan67/cognitive-os/blob/handoff/three-ai-collaboration-20261226/docs/COLLABORATION-THREE-AI.zh-CN.md)、[交接](https://github.com/chenzihuan67/cognitive-os/pull/6#issuecomment-8089048826)、实验分支和写锁。PR #6 候选 `c1c03fb9` 的 9 个拉取请求工作流成功 | 候选、实验分支、托管 Windows、家庭设备和已安装稳定版分别计证。当前增量跳过 CI，在隔离 Linux 环境测试 |
| 三、开源复用 | 沿用 JobQueue、Ollama、MCP 官方 SDK、原生客户端、FFmpeg、PyAV 与本地 ONNX。见下方选型说明 | 候选经过选型和必要源码抽查，未完成所有项目的独立安全审计 |
| 四、P0 至 P5 | 见下表，已核验家庭固定回执和当前分支实现 | 尚无任意工作流的跨机联调结论 |
| 五、早期研究 | 再查 `research/gemini-readonly-20261225` 与 `9f63beb61db29e9abdee2d73b76bf061d7ba3c56`，两者均返回 GitHub 422。实验树中没有对应的算术补丁 | 无法独立复验，原报告的测试数未计入。本地确定性计算沿用现成实现 |
| 六、无人值守 | 固定任务有防重、取消、超时、检查点、恢复及终态核对。实测用 CPU 队列处理本轮两份真实测试日志并恢复 | 只限授权清楚的操作。定时任务有间隔，无持续在线保证。未开放通用远程命令 |
| 七、安全边界 | 个人仓库、独立工作目录、单写者 CAS。本批仅在 `project_lab/` 变更。相对候选版本 `cognitive_os/` 零差异。未改 main、签名、合并、部署或增加付费 | 隔离实验不具备真实私人资料所需的密钥和系统级访问控制 |
| 八、交付 | [算力工具及运行方式](../compute_lab/README.md)、[视听入口](../media_lab/README.md)、[项目接口](README.md)、[证据](SOURCE-CHECK.json)和接续记录均在实验分支 | 没有发布稳定安装包。以后需家庭设备的项目级验收集中处理，当前不要求手动执行 |

## 算力阶段逐项核对

| 阶段 | 有效证据与验收范围 |
|---|---|
| P0 架构 | 复用原有能力，插件可分开移除。[卸载步骤](../compute_lab/README.md)和此前临时副本卸载对照已有记录。没有变更核心模型或记忆 |
| P1 本地输出 | [MCP](../compute_lab/mcp_server.py) 提供固定 CPU 工具，支持检索、日志筛选、归类、压缩、汇总、批处理和算术。回归由可信宿主运行。检索文件有白名单 |
| P2 参与自身迭代 | [开发入口](../compute_lab/iterate.py)、[独立队列](../compute_lab/independent.py)和[项目回归](regression.py)已用于开发。普通计算使用 CPU。小模型不负责最终验收 |
| P3 厂商中立 CLI | [注册接口](../compute_lab/dispatch.py)、[适配器](../compute_lab/providers.py)和[任务状态](../compute_lab/jobs.py)包含 Codex 与 Antigravity。家庭 Codex 有客户端协议证据，真实商业生成来自 Antigravity。Claude Code、Gemini CLI 保留扩展能力，未接实机 |
| P4 基础调度 | 先按任务、隐私、安装状态、许可和收费条件过滤，再比较可靠性与可用余量。识别限流、中断和重复。没有把不同订阅折算为通用算力单位 |
| P5 验收 | [家庭一次性检查](../compute_lab/WINDOWS_ONCE.md)历史终态 13 项通过，涵盖 3090、推理、显存、客户端、恢复等。[商业对照](../compute_lab/P5.md)的[历史完成提交](https://github.com/chenzihuan67/cognitive-os/commit/2d2b1607404bd70960669a5b57ad72736c72c6ab)和当前回执一致。AB、BA 两对共四个会话，双向工具调用、测量完整性、答案和前后读数检查通过。本轮只读复核，未重启客户端 |

P5 使用固定公开开发日志，详细耗时、令牌和余量留在本机。百分比粒度与结算延迟影响归因。维护和人工干预成本没有长期对照，不能声称订阅或总成本降低。旧家庭检查不能代替当前视听版本的显卡验收。

### 开源选型边界

- [官方 MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 与原生 CLI 沿用既有适配。客户端身份、计费、授权和额度仍由各自平台决定。
- [同名 qwen-local-mcp 候选](https://github.com/d1dac0/qwen-local-mcp)有编辑与命令能力，超出固定 CPU 工具需要。未确认是否为最初指名版本。保留现有受限实现。
- [PAL MCP Server](https://github.com/BeehiveInnovations/pal-mcp-server) 有许可条款与路径隔离待查，未引入。[RouteLLM](https://github.com/lm-sys/RouteLLM) 的大小模型路由不能代替订阅许可、余额与扣费策略。以上沿用早期选型记录，未重新执行第三方项目。
- 视听和学习沿用许可证与来源可核对的公开试验。编码器、推理运行时、应用程序与权重分别核对。未将更换模型的能力绑定到某个提供商。

## 后续追加目标

| 方向 | 当前能用 | 离目标还差什么 |
|---|---|---|
| 本地视听与多模态 | 公开图片、视频、音轨和文字有检索、时间定位与来源对照。[30 个场景 60 题](PERCEPTION.md)曾答对 41 题。新增[声音接缝复核](STUDIO-LESSONS.md)、832.8 秒街景的全帧核验及[视角跳变和接近阶段对照](MOTION-LESSONS.md) | 同一片的地标接近判断出现模型分歧。跨场景动作、语音及自然长片的因果理解仍未可靠。长片需要外部切分，不能把任意大文件直接送入工作室 |
| 学习与纠错 | [教学与反例](CURRENT-REVIEWS.md)、[扩充对照](TEACHING-TRIAL.md)和来源诊断可复算。[项目教学预览](MOTION-LESSONS.md)能标记新增错误及丢失的正确答案 | 新增示例在 24 段独立样本中多答对 3 段、多答错 1 段。未训练核心权重，不自动采纳 |
| 组件替换与恢复 | [预处理对照](PREPROCESS-CHECK.md)、[换编码器](REPLACEMENT.md)、[恢复](RECOVERY.md)、[迁移](STUDIO-TRANSFER.md)与索引退役均已有实验 | 尚不能保证任意模型、数据库、宿主和推理引擎无损互换。恢复后需要重新授权与重建 |
| 授权和私人用途隔离 | [区间与用途限制](REEL-GRANTS.md)、[项目隔离](ISOLATED-LESSONS.md)、[撤回](REVOCATION.md)有实验测试 | 明文、同一系统账户访问、已导出的副本、整机回滚与密钥管理仍有缺口。私人视频暂不接入 |
| 工作室和环境管理 | 临时 Studio 接收受限统计和[教学增补的答题与退步计数](STUDIO-LESSONS.md)。环境能力只作需求与接入调查 | 常驻工作室入口、设备暂停与忙闲保护、账号隔离、跨机调度、平台真实登录和编译都未完成。没有为此改造核心或接管设备 |
| 并行开发和交接 | 读操作、CPU 任务和独立对照可并行。写入由一名持锁者完成，每批回读后释放 | 可并行的数量由资源和依赖决定。不得为提高并发跳过协作协议 |
| 未来用途 | 保留可替换的基础接口 | 小说、生成式视频、真人形象按后续意向保留，未实施。其他对话中的虚拟商品项目不计入本项目 |
