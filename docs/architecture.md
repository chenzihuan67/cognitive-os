# 实例架构

```mermaid
flowchart TD
    CLI["本地 CLI"] --> Core["实例控制面"]
    UI["Chrome / 本地只读控制台"] --> Status["状态快照 API"]
    Status --> Core
    Core --> Registry["项目、资源与资料授权登记"]
    Core --> Queue["私人持久任务队列"]
    Queue --> Plan
    Core --> Plan["统一运行计划"]
    Plan --> Policy["部署边界检查"]
    Policy --> Runner["外部程序适配器"]
    Runner --> App["可信本地程序 / 私人工作区"]
    Plan -.-> Resources["未来资源协调"]
    Runner -.-> Personal["个人建模应用"]
    Runner -.-> Lab["独立实验应用"]
    Personal -.-> Data["原始证据 / 推导结果 / 人工确认"]
    Lab -.-> Work["实验私有工作区"]
```

实线为已实现的控制面与手动运行路径，虚线为预留扩展。应用可以独立运行，也可以通过适配器调用。GPU 声明描述资源需求，实际调度和权限执行由未来的运行层承担。

真实实例位于代码仓库之外。项目和资料以稳定 ID 引用，路径相对于实例文件。原始材料、人工纠正和可重建索引分别保存。实验产物由用户选择后导入资料集。

Python 3.11+ 可从仓库根目录运行 `python check_instance.py examples/demo/instance.toml`。检查器只读，目录可在部署时创建。

## 运行层边界

- registry.py 将现有 v1 实例解析为运行计划，旧配置和检查脚本兼容。
- policy.py 检查仓库外实例和项目工作区边界；不是安全沙箱。
- adapters/ 约定 (plan, argv) -> exit code，首个适配器手动启动可信外部程序，不经过 shell。
- cli.py 提供 check / plan / run，浏览器控制台复用登记、资源发现与队列读取逻辑，不复制运行层。
- 资源协调、后台任务、隔离执行、数据授权强制执行和个人建模均尚未实现。新增运行类型需要显式扩展登记 schema 与适配器。

暂不指定 LLM 引擎、向量库、消息队列或 UI 技术；这些组件不拥有私人原始资料。

## 资源发现（只读）

inventory.py 将本机观测转换为独立的版本化 JSON 报告。它与实例声明分离：声明代表需求，观测代表当前设备状态。未来调度器可消费观测，但显存读数不是预留或锁；不得直接假设显存可用。软件发现仅检查 PATH 和用户提供的工作区中的候选位置。报告默认仅输出到终端，不进入公开仓库。

## 持久化任务控制面

CLI 的 enqueue / jobs / work-once / cancel / mark-interrupted 调用 queue.py。任务状态在私人实例的独立 SQLite 数据库中持久化。FIFO claim 使用事务，同一实例最多一个队列任务 running；任务执行复用既有 registry、policy 和 adapter，运行前重新验证项目。异常退出保留 running 以防重复运行，用户确认进程停止后可显式标为 interrupted。不自动重试，不自动启动 worker。该约束不涵盖手动 run 或其他实例，不代表 GPU 资源锁。个人记忆与任务状态是独立存储域。

## 浏览器优先

初期采用 Chrome 作为显示终端，标准库 HTTP 服务与静态服务端渲染 HTML 构成可替换的监视界面。dashboard.py 聚合实际资源观测、私人实例登记、任务队列与代码建设状态，GET /api/status 暴露版本化状态快照。仅监听 127.0.0.1，不开放任务写入接口，不引入专用桌面 GUI 或前端框架。未来可接入成熟 Web UI，不需要迁移私人数据。完整业务 API、GPU 自动调度和个人建模仍未实现。
