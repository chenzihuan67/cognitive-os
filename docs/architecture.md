# 实例架构

```mermaid
flowchart TD
    CLI["本地 CLI"] --> Core["实例控制面"]
    UI["未来的图形界面"] -.-> Core
    Core --> Registry["项目、资源与资料授权登记"]
    Core -.-> Runner["运行适配器与资源协调"]
    Runner -.-> Personal["个人建模应用"]
    Runner -.-> Lab["独立实验应用"]
    Personal -.-> Data["授权资料与人工纠正"]
    Lab -.-> Work["实验私有工作区"]
```

实线为首版登记检查路径。虚线是预留扩展。应用可以独立运行，也可以通过适配器调用。GPU 声明描述资源需求，实际调度和权限执行由未来的运行层承担。

真实实例位于代码仓库之外。项目和资料以稳定 ID 引用，路径相对于实例文件。原始材料、人工纠正和可重建索引分别保存。实验产物由用户选择后导入资料集。

Python 3.11+ 可从仓库根目录运行 `python check_instance.py examples/demo/instance.toml`。检查器只读，目录可在部署时创建。
