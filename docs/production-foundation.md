# 本人制作工作台的工程交接

基线 [b60245f](https://github.com/chenzihuan67/cognitive-os/commit/b60245f7084a0f7d37d27e83ecd3dc70b97cde45)。参考 [研究归档 048ebd6](https://github.com/chenzihuan67/cognitive-os/tree/048ebd6d348b52de25ff36fd4ab136fff64f832e/docs/research)，尤其 Review 32 的离场边界、v1.0、51–55、61–70 和 96–105。部分早期研究仅有摘要。未导入私人资料。旧模块零修改。

## 设计与边界

- 根据 66–70 的交接决定，旧任务记录不自动重放。Studio 独立账本由一个本机服务持有，SQLite 短事务竞争领取。已有私有路径检查、owner 策略、设备探测、Ollama 目录、端口定义与离线归档继续复用。独立 HTTP 调用补上有界读取、重定向拒绝和截断检查。服务部署与操作者必须可信。
- 此阶段成果是项目内有界副本。使用 SQLite 事务将状态、摘要、回执与小型字节一起提交，消除“文件已写但没有发布登记”的窗口。不得把项目库当长期档案。没有自动写入冻结储物间、本人立场、人格、方法、记忆或经验。下一阶段在个人明确许可下从已验收任务抽取候选，单独保留反例与测试。认知起源、主体连续性、分支继承、经验迁移与自主学习沿用 v1.0，尚未实施。
- 浏览器只传参数与副本，禁止自选命令、任意文件读取接口和可变目标 URL。GGUF 文件在单独本机选择框取得。执行者未获得管理 API 令牌。FFmpeg 及模型引擎仍依赖操作系统账户权限。项目间逻辑区分不能用于不同信任级别的操作者。
- 外部效果包括导入与模型驻留。撤权或删除待验回执无法撤销这些效果。调用结果异常保留未知状态，阻塞同一通道。手动停止依据尚非可信自动停机证明。检查和启动间仍可能发生外部变化，服务调用只有 socket 超时。无跨客户端全局调度、强制进程树回收、配额或内核级隔离。
- 旧实例升级、长历史分页、独立管理日志、离线旧副本防复活、真实断电、磁盘耗尽和大规模视频暂存仍待验证。任务及回执仅适合小批量，项目列表不是大规模索引。未接通 ComfyUI、生成式视频、外部交付、访客、长期学习或自动写入。禁止把本候选用作唯一副本。

## 验收依据

本次 Linux Python 3.12.16、SQLite 3.53.1，冻结基线 136 项通过。9f621aa 本地全量 151 项通过。新增测试覆盖跨连接竞争、执行中撤权、子进程直接退出、重开与未知占位、错误模型、显存未知、空产物、内容和回执损坏、重复请求、离线备份和恢复、启动重开、HTTP 会话、GGUF 传输前后失败。真实 FFmpeg 编码和解码合成图。Ollama 为本机 HTTP 模拟，图片为合成响应，GGUF 为模拟文件。无真实模型推理或 GPU 测量。

- [首轮 Windows 与 Linux 浏览器回归](https://github.com/chenzihuan67/cognitive-os/actions/runs/49115952274)
- [新增故障用例和完整回归](https://github.com/chenzihuan67/cognitive-os/actions/runs/49116225427)
- 重跑命令为 python -m unittest discover -s tests -v 以及装好 Playwright 和 Chromium 后的 python -m tests_browser.studio_smoke。CI 缺 FFmpeg 时跳过视频用例。本地 Chromium 下载受限，浏览器验证依靠 CI。
- 家用机待测顺序为 Windows 标准账户、重复启动、退出恢复、独立介质备份、实际驱动和单卡空闲量、模型来源与许可、GGUF 导入前后摘要、加载与卸载驻留、换模、峰值、首次推理和中断复核。随后验证可信服务的离线性、受限执行者、进程树回收和跨项目拒绝访问。完成前仅可用本人可信合成副本。

接口参考 [Ollama 导入](https://docs.ollama.com/import)、[Create](https://docs.ollama.com/api/create)、[Blob API](https://github.com/ollama/ollama/blob/main/docs/api.md)、[驻留](https://docs.ollama.com/api/ps)、[本地模式](https://docs.ollama.com/faq)。

## 浏览器异步复核

[cb173c3 的回归](https://github.com/chenzihuan67/cognitive-os/actions/runs/49116395541) 在 Ubuntu 出现点击后立即读取空预览的间歇性失败。改为等待实际预览节点，分别检查已知合计 12 与缺失 1。两个平台各连续执行三次，任何一次未通过均判失败。应用源码与 9f621aa 相同。
