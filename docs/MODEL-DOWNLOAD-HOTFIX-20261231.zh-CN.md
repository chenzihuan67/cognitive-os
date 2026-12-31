# 模型安装热修复（2026-12-31）

基线：`7c121cb257880cecf7ffb0719c9f8cda6b3a9398`。本次只解决安装链路和必要的恢复/状态提示，不重新设计 UI、不改资产/权限/其他模块。整体 UI 和交互优化放到后续版本。

## 根因与兼容策略

Ollama v0.40.18 的 Windows 下载实现写入内容寻址的 manifest blob、`manifests-v2/ollama.com/library/.../` 普通文件以及 `manifests/registry.ollama.ai/library/.../` 降级兼容锚。旧工作台把任何双清单视为冲突。上游源码：<https://github.com/ollama/ollama/blob/v0.40.18/server/images.go>（`writePullDowngradeAnchor`）、<https://github.com/ollama/ollama/blob/v0.40.18/manifest/manifest.go>（`WriteLegacyAnchor`、`linkManifest`）。

仅接受新清单符合固定官方 SHA-256，旧清单精确等于其原内容及一条指向该新清单 blob 的描述符，blob 与新清单字节一致的组合。文件类型、路径、长度、链接、逐层 SHA-256、文件身份及最终引擎目录/能力检查仍保留。其余冲突拒绝。原单清单许可指纹保持不变。未接纳其他布局、任意试装件或新权限。

## 中断恢复

原工作台已有明确批准且存在中断记录的队列项，须由本机所有者再次明确点击「复核原文件并继续队列」。只核验固定版本、文件、引擎与许可；不调用 pull、不推理，核验通过后原子记账并继续已批准的 FIFO 等待项。未确认、文件缺失或损坏时继续暂停，其他模型不会误启动。更新/重启后不自动重放恢复操作。状态保留失败前阶段。已有签名更新的中断安装暂缓规则不变；必要时停止受管引擎并由本机所有者结束原核对，更新后再复核。

## 验收证据

- 五个固定官方 manifest 均重新从官方 registry 读取，SHA-256 与预设完全一致；没有下载模型权重到开发机。
- 208 项本地 Python 相关回归通过（含真实上游 Windows 双清单结构的合成文件、篡改拒绝、原队列恢复、签名更新/恢复）；400 项 JS 回归全部通过，含恢复按钮及确认载荷。
- 精确 ZIP 包启动检查通过（SHIP_HEALTH_OK）、工作台网页和内置 Studio 交付检查通过；前端脚本摘要同步更新。
- 这不代表 Windows 真实 GPU 推理或五款大模型均已装好。发布后必须核对 Windows 当前版本、原模型核验、队列后续四项、许可及至少一次真实推理，才能认定安装闭环成功。
