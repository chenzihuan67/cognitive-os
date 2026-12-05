# 实例架构

```mermaid
flowchart TD
    CLI["本地 CLI"] --> Core["实例控制面"]
    UI["未来的图形界面"] -.-> Core
    Core --> Registry["项目、资源与资料授权登记"]
    Core --> Plan["统一运行计划"]
    Plan --> Policy["部署边界检查"]
    Policy --> Runner["外部程序适配器"]
    Runner --> App["可信本地程序 / 私人工作区"]
    Plan -.-> Resources["未来资源协调与队列"]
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
- cli.py 提供 check / plan / run，未来 UI 应调用同一控制面而非复制运行逻辑。
- 资源协调、后台任务、隔离执行、数据授权强制执行、个人建模和持久化均尚未实现。新增运行类型需要显式扩展登记 schema 与适配器。

暂不指定 LLM 引擎、向量库、消息队列或 UI 技术；这些组件不拥有私人原始资料。
