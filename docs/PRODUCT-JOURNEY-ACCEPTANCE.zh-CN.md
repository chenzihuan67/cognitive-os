# 从能启动到能使用：产品任务路径验收

本阶段不是重写内核或新增一套实验。基准是 `0f351fb`，所有原始累计需求 01–47 保留，详见 [累计登记](PRODUCT-CAPABILITY-REGISTER.zh-CN.md)。以用户意图、真实执行和失败恢复作为验收单位，而不是界面截图数量、测试数量或代码量。以下来源是官方产品文档；没有宣称实际使用或用户口碑排名。

## 二次调研和适用范围

|参考|可迁移原则|不照搬的东西|
|---|---|---|
|[Apple Design Principles](https://developer.apple.com/design/human-interface-guidelines/design-principles/)、[Onboarding](https://developer.apple.com/design/human-interface-guidelines/onboarding)|首先进入任务，辅助信息就地提供；正常/失败流程都不丢工作|不要求私有工作台复制原生系统导航或增加长向导|
|[Apple Sidebars](https://developer.apple.com/design/human-interface-guidelines/sidebars)、[Toolbars](https://developer.apple.com/design/human-interface-guidelines/toolbars)|顶级区域是任务/结果等目标，项目作为可辨识的内容范围；触屏适应窄屏|不把旧命令入口全部塞入一级导航|
|[Linear My Issues](https://linear.app/docs/my-issues)、[Display Options](https://linear.app/docs/display-options)|跨项目关注正在发生、等待、失败和待验收；按明确范围进入原单|不从全局汇总跨项目直接执行、撤权或修改记录|
|[Carbon Empty States](https://www.carbondesignsystem.com/building-blocks/core/patterns/empty-states)、[Loading](https://www.carbondesignsystem.com/building-blocks/core/patterns/loading)|空、加载、错误、主动等待是不同状态；提供情境明确的下一步|不把无数据或未知当作零、失败或完成|
|[Jan Model Management](https://docs.jan.ai/desktop/manage-models)、[Model Settings](https://docs.jan.ai/desktop/model-parameters)|模型目录、设备匹配、对话模型选择分开；常用操作与高级参数分层|不绕过本机私有授权、文件来源和版本核验|
|[Steam Downloads](https://help.steampowered.com/en/faqs/view/71AB-698D-57EB-178C)、[Apple Progress Indicators](https://developer.apple.com/design/human-interface-guidelines/progress-indicators)|确定的进度展示字节和阶段；暂停时真实原因及恢复动作，历史独立|不伪造速度/百分比，不假装可中止未经本机核实的在途活动|

### 发现与本轮实际实现
- 原“任务中心/成果库”默认仍受当前项目限制，无法从一级导航发现别处的工作。新增只读全局索引，按已有账号可见快照统计等待、运行、待验收、需核对、已保留，并明确打开原项目；原作用域的任务/成果和权限检查保持。无项目也能看空状态、进入模型下载，不读取他人记录或自动运行任务。
- 下载异常在首页就能看到；本机引导直达“模型中心 → 下载与许可”，私人远程说明须由本机所有者核对，保持远程权限。未知状态不等于失败，仍需重新核对。CPU 任务保持原有资源约束而不是统一禁用。
- 暂停队列明确等待项数；需要核对原文件时不提供必然被后端拒绝的通用恢复按钮。已结束但未授权可明确选择保留未授权并处理其余项，或核对原文件；两条动作保持原有后端确认和不重复下载规则。不是清理或重装的后端变更。

## 任务路径、受影响需求与真实验收门

证据分级：E0=概念/文档，E1=自动单元/合成，E2=隔离真实应用与浏览器，E3=所有者实机和真实用途（设备、账号、输入、模型或文件、回执完整）。E2 不得替代 E3。

|路径|累计需求 ID|验收场景及必须观察的证据|尚缺|
|---|---|---|---|
|A 首次打开并开始工作|05,15,16,32,33,34,45,47|无需阅读术语说明即进入输入；退出/换页保存草稿；无模型有可执行下一步；房间已接入与未开发区分；320、390、810、1280 宽度|本机 Windows、真实手机/iPad 主观可发现性|
|B 对话/模型选择|15,19,20,21,22,24,34,36|下载完成、目录授权、选定版本、实际模型答复、历史引用、显存不足保留草稿；不自动换模型|当前真实 GPU 及多个已安装授权模型的全程 E3|
|C 模型下载/恢复|20,21,24,29,30,35,36,37|连续五项排队；确定下载、校验、许可各阶段；在中断时明确可采取动作；复核原文件/跳过未授权不得重复提交；有证据的清理才算干净|实际五模型队列全部完成、断点故障/干净重建的 E3|
|D 创作和成果|05,15,16,19,26,32,33,34|表格实际计算→验收→从其他项目找回→下载；原图片 / SDXL / LoRA；静帧短片清晰命名，不冒称真正生成式视频；各类成果导出|图片、视频、音频真实端到端；扩展页面非真实执行|
|E 私人资产|06,07,08,09,10,17,18,41|原件、来源、版本、权限、派生文件；检索、独立备份并恢复；长期/临时/纯委派区别；区分事实与解释|实机文档、多模态、冲突和迁移验证；禁止无授权外传|
|F 管家与执行能力|18,23,25,27,28,29,30,31|获准能力、可停止的任务、真实设备及适配器、延迟/消耗、重启恢复、回执完整；未知结果不重复执行|研究候选不能当实际常驻或自主跨设备操作|
|G 学习与持续成长|01,02,03,04,09,11,12,13,14,17|独立可继承数据；原证据与解释区分；同题未见样本、反例、跨模型迁移、撤回及复核；清场边界|真实长期认知和自主发展仍为未证实目标；不以报告代替学习证据|
|H 性能与升级|01,02,24,25,26,29,38,39,40,41,42,43,44,45,46|真实 GPU/功耗/吞吐采样和版本化查询；正常更新、重启、回退、权限隔离；可继续研究的架构和版本记录，全部现有需求验收|Windows / Mac / iPad 真实访问、签名更新后实跑；综合验收和设计评价|

在当前候选中 A、C 的导航与故障提示、D 的真实 CPU 表格和跨项目找回可继续达到 E2；其它路径必须保留之前证据边界。E3 缺失时不得声称全项目已好用。研究只为减少真实交互障碍，不为增加报告。


### 下载交互专项：背景更新不干扰正在做的事
参考 [W3C WCAG 4.1.3](https://www.w3.org/WAI/WCAG22/Understanding/status-messages)、[Carbon 通知](https://www.carbondesignsystem.com/building-blocks/core/patterns/notification/guidelines) 和 Jan 模型下载状态的设计。原下载状态轮询每 1.5 秒整体重建队列，历史展开和键盘焦点容易被打断，且早于取消操作发起的查询可能晚于取消回执返回。新版仅在显示证据变化时重绘，原历史展开和仍有效的同一操作焦点保留；读请求跨过本地确认动作后失效，下一次读取重新确认。状态读取中断明确标出上次记录，不把旧值冒充实时进展；非法字节范围不显示百分比。没有更改下载协议、许可、取消条件或自动清理策略。
新增 `tests_browser.download_queue_interaction` 在真实隔离工作台中模拟队列进度、失败读回、延迟旧回执和取消回执，验证稳定交互且无实际下载、授权、重复提交。此测试是 E2 的交互证据，不是 Windows 网络/模型实测。

### 会话失效与重开路径专项
对照 [Carbon 登录错误](https://www.carbondesignsystem.com/building-blocks/core/patterns/login)、[Apple Alerts](https://developer.apple.com/design/human-interface-guidelines/alerts)；原本机页面在旧会话的实际 403 后保留“连接中”，用户难以分辨是不是需要重装。真实浏览器先打开无会话的同源地址，再打开原启动器地址，发现 hash-only 同文档导航没有重新读取新会话片段。现在原启动器在同一标签重开时会重新加载提供的新片段（仍由服务器独立核验，不创建或恢复凭据）；同一片段只重新核对。当前会话读取失败显示明确指引，阻止未核验时新建工作和新任务提交，连接恢复后保留原草稿。真实 403、同标签新会话、断线后读取验证及原草稿保留均由 `tests_browser.connection_recovery` 验收；没有绕过远程身份、所有者签名或任务回执，也没有安装或删除文件。

整库回归还暴露了两个继承问题：升级恢复的两项测试没有构造后来新增的旧版本资格记录，且基线可复现。已改为真实的测试账本记录，另增无资格记录不得启动的负向断言，运行时资格和签名校验未变。可选 PDF 几何实验实测环境的 pdfplumber 0.11.9 与程序要求 0.11.11 不一致；程序应继续拒绝未限定的依赖版本，不能通过放宽校验骗取通过。可选实验需要按既有隔离版本清单单独验收。


### 模型目录的设备建议
参考 [Jan Model Management](https://docs.jan.ai/desktop/manage-models)、[LM Studio 内存评估](https://lmstudio.ai/docs/cli/local-models/load) 和 [Ollama 上下文长度](https://docs.ollama.com/context-length)。固定目录的 `suggested_free_mib` 沿用该精确模型已有启动建议，而不是从大小估计推理峰值；只在单卡已核实读数时比较最近检测的空闲显存，否则明确未知。达到建议值不是保证全 GPU、速度或长上下文，安装与授权状态不受此显示影响。原有下载、版本和执行前实际资源核验仍为权威。已结项项目不应成为开始新对话的死路，目录中原有新建对话入口也适用已结项情形。
