# cognitive-os
An extensible local platform for independent AI applications and private data.

## 开始使用

需要 Python 3.11 或更高版本，依赖均来自标准库。在 Windows CMD 中进入刚克隆的 cognitive-os 目录，执行：

```bat
py -3 check_instance.py examples\demo\instance.toml
py -3 init_instance.py "..\..\Instances\personal"
py -3 check_instance.py "..\..\Instances\personal\instance.toml"
```

上述相对位置适用于把仓库放在 `Projects/cognitive-os` 的布局。也可以传入自选的绝对路径。初始化器创建独立的私人实例及空登记册，重复执行会检查现有配置。合成示例可作为添加第一个项目时的参考。

## Git 管理范围

| 位置 | 保存内容 | 管理方式 |
|---|---|---|
| Projects/cognitive-os | 平台源码、接口说明、合成示例、测试 | 本仓库 |
| Instances/personal | 实例配置、来源资料、人工纠正与项目工作区 | 本机私有，独立备份 |
| Software | 各应用及其依赖 | 按上游项目独立更新 |
| Resources | 可共享的模型等大文件 | 由实例在本机管理 |

在仓库目录运行 `python -m unittest discover -s tests` 验证改动。公开示例统一放在 examples 下。新增运行适配器时将命令行、网页或桌面端共同需要的逻辑放在核心模块中。

[架构图与扩展边界](docs/architecture.md)
