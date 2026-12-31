# 从使用任务出发的工作台改版
## 问题不是颜色
97adf57 已把重复日常入口收拢，但把“新建项目”作为输入问题的前提，把下载、许可、任务状态及设备显示当作主要页面结构。对第一次使用者，“未选择项目”“结项”“模型文件”“加载与卸载”不能表达下一步。不能继续堆调试控件。

## 对照成熟产品（官方文档）
- [Jan 快速开始](https://docs.jan.ai/desktop/quickstart)：从第一个模型到聊天，下载页展示设备适配；模型在聊天内选择，项目是可选组织结构。
- [LM Studio 使用者/开发者模式](https://lmstudio.ai/docs/app/user-interface/modes)：普通使用不暴露所有参数，专业配置另有入口；[对话](https://lmstudio.ai/docs/app/basics/chat) 以连续对话和文件组织为主。
- [Msty 快速开始](https://docs.msty.ai/studio/v2/getting-started/quick-start)：先选目的、硬件适配模型、后台安装、再打开工作流程。下载无需阻塞使用。
- [Open WebUI 功能导航](https://docs.openwebui.com/features/)：日常对话、文件、知识、工作区、管理权区分。不能照搬其所有插件或直接开放私人权限。
- [UmbrelOS](https://umbrel.com/umbrelos)：桌面式应用、文件、资源等独立生活区，设备指标作为可读小组件而非入口阻塞；[文件](https://umbrel.com/support/files/using-files) 可直接导入和查找。
- [Steam 下载管理](https://help.steampowered.com/en/faqs/view/71AB-698D-57EB-178C)：下载是独立工作流，完成、进行中和等待同时可见；不必一直盯住下载页。
- [Stability Matrix 模型管理](https://github.com/LykosAI/StabilityMatrix/blob/main/docs/checkpoint-manager/overview.md)：模型发现与已装权重分别组织，共享文件和启动/运行区分。
- [Paperless-ngx 日常使用](https://docs.paperless-ngx.com/usage/)：上传直接、可检索、后续分类，导入动作不要求先安排复杂工作流。

## 本轮落地（保留旧执行合同）
1. 首页及“新建工作”先展示四个有动作含义的入口：开始对话、制作图片、制作静帧短片、处理表格；选择即为明确创建独立工作项目，不自动推理、下载或授权任何模型。可展开自定义项目名称。已有项目和草稿保持。
2. 首页独立提供模型中心、私人储物间，不要求先建立对话项目。高级设备/兼容入口继续收起；无法连接时不制造虚假按钮结果。
3. 创建新工作时隐藏旧项目的结项、历史和编辑器；返回当前项目保留原草稿。由既有 project API 创建项目，原执行权限、任务回执、模型文件校验不变。旧能力保留而非另造一个演示页面。

## 下阶段验收门（不是已实现）
- 首开即明确能做什么，常用目的 1 次选择到输入，不读文档不填无关技术词汇。模型缺失从原输入一步到安装，恢复后原草稿仍在。
- 聊天模型选择、回答与引用追问做成清楚连续的操作；逐项验证旧的审批和结果保存机制，不能假装已有自由多轮上下文。
- 下载独立状态入口，等待/下载/核验/完成、失败恢复、速度可得才展示。不能因此更改原权重来源和信任。
- 私人资料从文件入口直接进入 Vault，经验证的文件处理按授权范围加入正式工作流；实验性的多模态/学习/CLI 算力不伪装为按钮可用。
- 本机、远程、320/390/810/1280 宽度；初始为空、已有项目、已结项、无模型、下载暂停、远程会话过期；现有功能回归与真实 Windows 用户检验。所有项目均对照 [累计需求台账](PRODUCT-CAPABILITY-REGISTER.zh-CN.md)。

## 追加需求 47：可装修的扩展空间，不取消需求 1–46
对照 [Blender Workspaces](https://docs.blender.org/manual/en/5.2/interface/window_system/workspaces.html)、[InvokeAI Canvas](https://invoke-ai.github.io/InvokeAI-7/users-guide/canvas/introduction/)、[ComfyUI LoRA](https://docs.comfy.org/zh/tutorials/basic/lora) 与 [工作流](https://docs.comfy.org/basic-concepts/workflow)、[VS Code 贡献点](https://code.visualstudio.com/api/references/contribution-points)、[Unity 依赖状态](https://docs.unity3d.com/cn/2023.2/Manual/upm-ui-list.html)、[Apple 渐进展开](https://developer.apple.com/design/human-interface-guidelines/disclosure-controls)：
- 房间是用途和布局；具体模型、前端、推理引擎、资产和任务权限彼此独立。日常入口不被尚未完工的房间抢占。从首页或侧栏“扩展空间”独立看规划。
- 本轮有高级图像、生成式视频、音频、资料理解、学习、常驻管家、算力协作七个读得懂的**预留页面**。各有用途、预期画布/结果、灰色参数和启用前证据。图像预留基础模型、LoRA 组合、模型/编码侧强度、参考素材和工作流；当前已支持的 SDXL 单 LoRA 仍从原图片工具进入，不被未来页面遮蔽。
- `roomBlueprints` 是版本 1 的 UI 描述：稳定 room ID、标签、图标、说明、画布、字段类型、验收前提、可选既有入口。它没有执行命令、提供方 URL、真实模型 ID、许可或任务编号。所有预留控件 disabled，只能浏览，点击房间不创建项目、不请求模型、不读取资料、不写经验。仅明确的既有入口沿用原导航/授权。测试账号不展示扩展空间。
- 下一代模块资格验收后应由独立可信能力登记提供 **能力 ID + 契约版本 + 支持的输入、输出、资产角色与参数范围 + 资源测量 + 运行适配器 + 许可和实际状态**。UI 只使用这些经过核实的描述来表示可用性，不能仅把 disabled 改成 false 当作接入；未安装、待验证、不可用、待开发应分开。现有任务、资产和许可合同继续作为权威，不提前自研通用推理引擎或动态执行第三方前端代码。
