# 私人本地 GPT · 实装验收入口（2026-12-21 JST）

本文件不是授权向公共仓库提交真实设备资料、运行配置、模型名称或实际文件。**阅读本文件 + [GitHub 接手总入口](HANDOFF-cognitive-os-2026-12-20.zh-CN.md) + [PR #6 最后验收评论](https://github.com/chenzihuan67/cognitive-os/pull/6)** 后，先核对最后 SHA/实际 CI，不依赖聊天中较旧的 SHA。没有任何必要将私人实例复制到公共仓库，项目源代码、技术研究和合成的公开证据则应继续公开。禁止并行写入相同分支；用 expected SHA 确认后推进。

## 1. 当前已经实际证实的技术

- 原 owner/broker/ledger 和确定性证据/表格查值保持权威。PydanticAI/Agents SDK/MCP、LangGraph 工作流、历史校验、解析器 Windows Job Object/Linux 限额、原文件存储和显式知识复用有独立跨平台 synthetic CI。公开小型语言模型实际合成题仍有失败，不能把模型任意输出当作已有工具成功回执。
- 固定空间模型资产：相同内容（完整 SHA 来源及副本）免第二份暂存，磁盘安全余量/回收引用/错误拒绝；流式 TXT 64 MiB/文件、128 MiB/批、限行/完整核验；正常解析/检索未扩权。
- 语义：明确 owner-reviewed revisions 上 2 CPU threads（GPU 无需占用）、真实公开 MiniLM ONNX/FastEmbed，相关候选非真值，近似数据 top1 9/12、无关或矛盾仍返回候选全部保留。只能做候选提示，不自动用作回答。独立 Windows/Linux 公开 CPU 验收已实际运行。
- OCR：实际 tesserocr/Pillow/PDFium，具有限额的独立 worker，PNG/JPEG 和显式 scanned PDF 页（不是整份自动批量），三语原始候选、坐标、源摘要；原文与 OCR 有差异，不自动转事实。图像严重模糊失败、保护文件/超限/withdrawn 拒绝。实际结果看最新 CI、[OCR 研究](raster-ocr-cpu-2026-12-21.md)。

## 2. 真实本地资格验收——仅在有权限的私人本地会话

1. 从已验收候选分支精确 checkout 到**独立目录**；现有私有实例、资产库、配置备份保持原地。先执行原项目 host-check 和 read-only inventory（RAM/VRAM/free disk），不在 GitHub 或共享聊天发布实际个人设备/模型/服务标识。云端无 NVIDIA 实机，不能证明实际硬件 CUDA 推理、上下文、并发、回收或长期负载。
2. 基础合成复跑：原项目 `python -m unittest discover -s tests -v`；现有各 pinned venv 隔离。不得将所有 SDK/解析/embedding/OCR 依赖灌入真实主环境，不能用不可控组合代替可复现版本。先验新资产 A/B `python -m docs.research.experiments.asset_stream_probe --expect-current`，再按上游固定 hash 显式下载公开小体积 CPU embedding 和 OCR public traineddata，跑文档中的两组语义/扫描图像 PDF 合成验收。任何失败都先留证据，不改变真实实例。
3. 本地真实容量阶段：依据 [resource envelope](fixed-resource-envelope-2026-12-20.md) 与 [recovery and public model ladder](resource-recovery-and-public-model-ladder-2026-12-20.md)，复用已有只读探针、唯一 owner reservation，单独测试 CPU/GPU 候选；每组真实设置至少三次完整 cold/warm/prefill/generation/unload，记录 worst peak 与余量和 release 证据；不把单个成功短测等同于长上下文合格。CPU 轻工作（文件、校验、OCR、embedding）不主动抢 GPU。RAM/VRAM 未知或不足则 defer/CPU 分离，不自动驱逐其他进程，不要求数年内换硬件。真实模型/端点/路径/输入原文等只在私人本地报告，不进入公共 GitHub；公共记录只放合成可复现实验/非可识别的通用档位、失败类别。
4. 权限边界阶段：Windows 原生 Job Object 确认资源限制不等于文件系统 ACL 或网络沙盒。当前云端 Linux Bubblewrap namespace 实际尝试被 host policy 阻断；Landlock ABI 版本探针 syscall(444,...,VERSION) 返回 ENOSYS (errno 38)，说明本次环境不能证明其能力，不代表所有 Linux 无 Landlock。不要绕过宿主保护，不宣称已具完整隔离。用私人本地独立合成目录、禁止访问的 canary、继承 env、外部网络/loopback、子进程及退出清理分别真实验证；Windows restricted token/AppContainer/ACL 依据实际环境另验，未知默认无任意文件或外部动作权限。
5. 只有真实硬件 capacity + 具体 workload 证据、来源/撤回/失败/幂等、OS 隔离资格均通过且私人 owner 确认后的路径，才考虑真正实例的默认启用/迁移。前置合成候选只读且独立；保留之前可用运行方式。不得为了“完整”删除原库或改线上。若真实设备未满足要求，保留 CPU/确定性回退和待办，而非强行升级。

## 3. 技术继续研究（不等于实装门已过）

- 小模型事实/引用与工具调用不稳定；语义近邻不是 truth（同类型的不同时间、数字、方向），保留 literal/独立证据，后续实际独立 holdout、结构化值/冲突拒绝、合成质量门。
- OCR 复杂版式、低分辨率/模糊、表格/扫描 PDF 长文多页处理与可中断调度，仍需扩展；单页限制故意避免一次吃满内存，不宣称全 PDF OCR 已商品化。
- 多源、较大知识库持续增量、向量库/可撤回索引的可靠性、分层存储和备份、端到端长期代理控制，仍以实证迭代而非把完整框架照搬。安全/真实环境资格优先，不必须每个候选都合并；不恢复旧的盲目自动授权。
- 如另一个会话/私人 GPT 已接手，本账号继续写前必须先核对 GitHub head/PR 与交接，防止冲突。不要重复要求用户提供已明确的约束。下一次真实需要用户/私人本地 GPT 的原因应具体到“本地访问/权限/运行目标/实际测量”，而不是要求重复说继续。

### 补充：进程传输及 Linux 原生 syscall 候选

最新 [进程边界研究](worker-process-boundary-2026-12-21.md) 解释 Linux libseccomp.so.2 前置条件与实际差分、Windows Job 与新共用父进程有界传输。运行两个专用测试及 parent memory probe 后再进行真实硬件合成资格。Linux filter 不是文件 ACL；用户设备若 Windows，必须真实验证 Windows 路径及网络权限，不得用 Linux 结果代替。不接受未知权限、无证据的自动扩权。

### 补充：逐页可恢复 PDF OCR

[Durable PDF job](durable-pdf-ocr-2026-12-21.md) 详细记录 CLI/限制/实际 crash-recovery/32 页压力验收。按文档先跑公开合成 fixture。真实资料仅在私人 lab 中 owner 选择页后运行；checkpoint 保存 derived candidate，不含原始 PDF 或工具路径。撤回后拒绝再读/advance；需清理衍生数据时显式 discard（不碰 Vault），未声称物理抹除或自动清理。
