# Studio 开发中心 · 原生小程序起步包

本阶段只交付合成预约页面源码。没有真实预约、支付、登录、AppID、平台上传、自动学习或第三方依赖安装。未编译、未验真机。不运行导入工程或外部安装脚本。普通 Studio 默认关闭，不导入 mini_center。

## 独立试用

在源码根目录用已有的 Studio Python 环境运行以下命令，平台可只选一个。

    python -m mini_center.launch wechat douyin

本机终端显示范围，输入 YES 才会创建全新的临时实例，复用 Studio 自带的本机回环页面。只允许该演示的快照、空诊断和下载操作。每端一次，五分钟内有效。回车退出并撤销剩余邀请，关闭临时页面服务，已下载的 ZIP 不受影响。浏览器无法指定文件、命令、账号或授予新许可。不要在临时实例存放个人资料。机器无人值守时请退出。打开页面后未退出终端时本机页面仍可能在运行。

## 现有隔离试验实例的本机管理

只对专用的合成试验实例操作。INSTANCE 代表该实例的 instance.toml。下列命令中 wechat 可换为 douyin。安装写入实际的固定 ZIP 资源包，无需安装 Node 或官方工具。卸载仅移除相应安装记录及包内容，保留独立模块库和原 Studio 项目，不保证物理擦除。

    python -m mini_center INSTANCE install wechat
    python -m mini_center INSTANCE status
    python -m mini_center INSTANCE disable wechat
    python -m mini_center INSTANCE enable wechat
    python -m mini_center INSTANCE uninstall wechat

同一可信本机宿主的集成示例，app 为已有 Studio，project 是本机选中的开放项目。安装不自动授予下载权，以下操作仅由本机在明确批准后调用。

    from mini_center import attach
    desk = attach(app, instance)
    desk.allow(project, "wechat", seconds=120)
    # 在本机 Studio 选择对应项目并刷新。若中止，在宿主调用
    desk.revoke(project, "wechat")

未选择的项目不会显示其他项目的按钮。许可属于本机实例和项目，不绑定单个标签页，切换项目隐藏入口，切回有效期内仍可用。一次下载由各本机页面共同竞争。重启不会恢复许可。终止、过期、版本变化或下载中断时请重新核对，不能自动重发。已交付的数据无法追回。停用与卸载都不会修改用户导出的文件。

## 证据和限制

- 基线 4807106，开发中心独立 SQLite 模块库与内存邀请。无原库迁移。模板以固定清单、路径、时间、内容生成。每次交付按本版生成物逐字节比对。版本变化须重新核对并重装。仅支持固定示例，不支持不可信代码执行。
- Linux 上 python -m unittest discover -s tests -p test_mini_center.py 共 12 项。原 Studio 子集 6 项另测。另在独立进程屏蔽整个模块后验证原项目创建、快照和结项。两个平台各四次独立 CLI 进程检查状态。Node 核对内置源码语法、按钮及模拟选择、重复提交和重置，未运行用户代码。
- python -m mini_center.offline_check 需要已有 Playwright 和 Chromium。拦截全部网络，仅使用合成快照与本地分派，检验同名切换、停用旧入口、重授、双 ZIP 字节、刷新、320 像素单平台演示。未启动真实服务、访问设备或运行官方 IDE。
- 当前云环境 bwrap 无法建立用户映射。保留静态导出，不以普通子进程代替隔离。下一阶段优先离线校验工程结构、差异与恢复，增加可用的受控模板选择。不得将模板导出视为 Taro 构建或官方验收。
