# 工作台交互改版

继承 3139d4f 和 [Review 56](https://github.com/chenzihuan67/cognitive-os/blob/048ebd6d348b52de25ff36fd4ab136fff64f832e/docs/research/review-56-60.md)。保留实例、队列、执行适配器、验收、未知占位和恢复语义。未调整数据库格式、储物间和权限策略。

| 遇到的困难 | 实现 | 验证点 |
|---|---|---|
| 默认 CSV 让人误交示例 | 文本优先，工具与主按钮使用具体动作名称，示例必须主动导入 | 新项目无自动输入，切换工具保留草稿 |
| 模型刷新后重选重填 | 提交仍逐次授权。项目内核对模型名与完整摘要，预填可以展开改 | 摘要变化清空，跨项目隔离，旧任务只恢复草稿 |
| 必须在大段 JSON 中寻找判断依据 | 设备摘要与原始数据分开。任务显示当前动作、时间、状态及处理入口 | 已提交、运行、待验收、已保留、未确认停止分别处理 |
| 看不懂模型原始标记、验收后难找 | 结果阅读器支持基础标题、粗体、列表和表格合计。原文与回执可展开 | 模型内容只通过文本节点输出，预览不算验收，保留后下载原件 |
| 两个控制台难辨、旧版运行状态难查 | 明确窗口标题，可选联合启动，显示启动时读取的 Git 短版本 | 不抢占已用端口，不杀外部服务，无自动下载 |

交互参考包括 [NN/g 可用性原则](https://www.nngroup.com/articles/ten-usability-heuristics/) 的状态可见性与减少记忆负担、[LM Studio Chat](https://lmstudio.ai/docs/app/basics/chat) 的本地模型入口、[Carbon 空状态](https://carbondesignsystem.com/patterns/empty-states-pattern/) 与 [W3C 对话框交互](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/)。采用系统原生 dialog、键盘焦点和明确的退出选项。

测试入口为 python -m unittest discover -s tests -v 和 python -m tests_browser.studio_smoke。浏览器连接真实临时工作台和 SQLite，模型响应与设备为合成数据。检查 320、375、768、1024、1440 像素布局。CI 仅生成合成项目截图，不采集个人页面。首次回归发现 Windows 服务探测可能落后于草稿恢复，现对显式刷新重新取样。浏览器验证和本地服务模拟不保证家庭主机驱动、实际 Ollama 进程或数据迁移已验收。
