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

## 受控模板与项目快照（从 6e9dadc 接续）

上面的固定预约包仍为默认值。可信启动器也能选择商品目录和蓝色主题，两端使用同一配方。

    python -m mini_center.launch wechat douyin --template catalog --color blue

模板为 booking（预约）或 catalog（商品目录，含有货过滤），颜色为 jade（青绿）或 blue（蓝色）。演示实例退出即清理。下列版本管理命令只用于本机明确选定的独立合成实例，PROJECT 是本机宿主的项目编号。以从未保存过的项目为例。

    python -m mini_center.revisions INSTANCE PROJECT current
    python -m mini_center.revisions INSTANCE PROJECT save 0 catalog blue
    python -m mini_center.revisions INSTANCE PROJECT save 1 booking blue
    python -m mini_center.revisions INSTANCE PROJECT restore 2 1
    python -m mini_center.revisions INSTANCE PROJECT history

每次写入都要提供预期当前版本。0 表示尚未建档，默认预约配色，不是可恢复的历史记录。恢复第 1 版会追加第 3 版。history 查看最近 20 个已保存版本。历史保存受控配置与两端固定产物的联合摘要，不保存输入源码、下载许可、任意路径或原始项目内容。安装包仍是上一版的默认基准，平台卸载不删除历史。模板生成器或 ZIP 格式改变可能导致摘要不符，需先核验迁移。摘要用于发现记录矛盾，不防有权改库的人同时重写所有记录。损坏记录拒绝使用，不自动修库。

保存与恢复不会授权下载。宿主需先由本人明确核准，再对选中的每一端分别用 desk.allow(project, "wechat", 120, expected=3) 等操作。默认省略 expected 只可用于版本 0。换版、恢复和重开都不能沿用原许可。网页只收已许可的受控选项与一次性入口，文件名区分目标、模板、颜色、修订号。旧按钮在实际使用或刷新时失效，已发出的内容无法追回。

按 [验收约定](SNAPSHOT-PLAN.md) 使用 tests/test_mini_snapshots.py 共 9 项，通过默认产物摘要、八种组合、异常包、并发、结项、独立许可与恢复等检查。另有五个独立进程实测上述版本命令。mini_center.offline_check.main(versions=True) 以 320 像素宽离线 Chromium 校验另一实例连改两次后，v1 不下载，两端 v3 文件名、字节正确。仅静态 ZIP 校验和页面操作，不执行工程脚本，未开服务或进行官方验收。

### 保存或恢复前检查

在上述保存第 1 版之前、恢复到第 3 版之前，可分别执行以下两条本机命令。

    python -m mini_center.revisions INSTANCE PROJECT preview 0 catalog blue
    python -m mini_center.revisions INSTANCE PROJECT preview-restore 2 1

当前与拟议版本、两端内置文件相对名变化和前后 ZIP 摘要只返回给本机调用者。未安装时仍可比较内置配方，不代表该端可下载。预览不改版本、不安装平台、不产生或更新授权。若另一个实例已经保存，旧的预期版本无法再写入。两个新增定向测试验证了仅配色变化、切换模板、过期提交、已安装双端实际交付摘要和恢复预览。单独的跨进程 CLI 检查确认恢复预览与原版本拟议摘要一致。没有启动服务或执行工程代码。

### 交付时核对邀请（28e6862 后）

本地页面按邀请、响应和实际 ZIP 字节核对 SHA-256，下载前再检查该页面仍持有原邀请。使用内置 Web Crypto，缺失时停止下载。离线检查通过拦截的 https://studio.invalid 模拟安全上下文，不建立实际网络连接。mini_center.offline_check.main(delivery=True) 注入错误 ZIP，再延迟交付旧响应，刷新到新的授权后放回原响应。两次均未下载，新版单独下载通过。版本页面在摘要接入后复核了双端新格式。另有 4 项定向 Python 检查，不与上一版累加。

这些检查限于当前页面已获知的状态。它们不能追回已经交给浏览器的字节，也不能证明离线期间的外部状态。摘要只用于内容一致性核对。未在家庭电脑或官方工具中验收。

### 当前配方损坏时的显式恢复（30a5770 后）

普通 restore 仍要求当前版本可核验。若专用合成实例的第 2 版配置已损坏且第 1 版正常，本机已明确知道这两个版本号，可运行以下命令。

    python -m mini_center.revisions INSTANCE PROJECT recover 2 1

只允许预期版本、最新记录与指针一致，且两处记录的摘要相同、当前配方无法核验、来源版本可核验的情况。正常版本、编号不符、指针矛盾、来源损坏都拒绝。追加第 3 版，旧行保留，历史中无法核对的配方显示为 [版本号, null, null]。重授前不能下载。没有自动选择历史版本、从缺失记录重建或修复 SQLite 文件的功能。最后定向检查 4 项通过，包含历史标注及明确恢复，并非全量。

## 本机合成项目控制台（从 d6940aa 接续）

Linux 离线入口只处理本工具新建并标记的合成工作区。不调用浏览器、真实诊断或开发者工具，不启动监听服务。

    python -m mini_center.workspace new
    python -m mini_center.workspace 完整重开号

第一条在系统临时目录创建两个编号固定的合成项目，初始安装两个起步包。第二条仅重开对应临时目录，不接受路径，不扫描其他实例。原 launch 演示仍在退出时清理。此入口为跨进程重开保留临时文件，系统清理临时目录后可能无法重开，不能作为长期存储。不要在其中放入实际资料。重开号只供本人本机使用。目录检查、文件身份、标记摘要与 Linux 文件锁用于防止误开、替换和重复启动，不能防御掌握同一本机账户的人。

- 选择项目 1 或 2。E 选择模板和配色，R 选择历史版本。核对双端变更路径和前后摘要，输入 SAVE 才追加版本。保存时在事务内再次核对差异。未变化时不追加。
- A 选择微信或抖音，核对项目、平台、版本和用途。输入 ALLOW 仅授权该端一次，120 秒有效。确认间重装、换版后需重选。C 撤销单端，D 经本机 Studio 调度复验后导出合成 ZIP 到该工作区，使用独占新文件名。导出失败不会自动重试。撤回不能收回已交付的文件。
- 回车切换项目会撤销离开项目的两端许可。退出与重开不恢复任何许可。完整页面的离线联动由检查夹具提供，控制台自身不启动网页。

定向验证：tests/test_mini_workspace.py 8 项通过。命令行跨进程保存、恢复和重新授权，同名目录替换与标记异常拒绝，确认期间版本或安装代次变化拒绝。mini_center.workspace_check 用重开的合成实例、Linux 伪终端和拦截全部请求的 Chromium 页面确认项目 1 的旧微信按钮不可用、项目 2 的抖音包单独交付、退出清空选择。初次检查的下载监听器不兼容 Playwright，换为普通回调后通过。未运行官方 IDE、真实网络或完整回归。

### 单端起步与模块管理（d34880d 后）

    python -m mini_center.workspace new --only wechat
    python -m mini_center.workspace new --only douyin

只在新建时接受 --only。已打开项目时 M 查看安装状态，选择平台及操作，I 安装、U 卸载、E 启用、D 停用，输入 APPLY 确认。作用范围是本次合成工作区的两个项目。实际修改前在同一写事务内重新比对原安装记录；模块已被重装时拒绝旧确认。安装操作不授予导出权。另一端既有许可不受影响，卸载保留项目版本与已导出内容。定向 3 项验证单端扩充再卸载、确认期间重装和拒绝停用。

### 静态导出中断（fdf1684 后）

本机控制台在同目录临时文件中写入、同步和回读，再用硬链接一次性建立独占 ZIP 文件名，最后同步父目录。需要支持硬链接的 Linux 文件系统。若系统不支持或操作未确认，不回退到直接写最终文件。授权按一次使用消耗，不能自动重发。进程突停可能留下隐藏的 .part 文件，重新打开时不扫描、不发布、不删除它们。已出现的 ZIP 由本人保留。

两个一次性子进程分别在建立链接前和建立链接后立即退出，退出码 75。重开时前者没有 ZIP，后者只有一个与微信默认包完全一致的 ZIP，均无旧授权。另查同名不覆盖、模拟同步失败与单端正常交付。3 项定向通过，进程中断不代表断电或设备异常验收。

### 核对分次交付（4dfad9c 后）

S 列出本次控制台为选中项目实际完成的最近一份微信、抖音交付记录。只比较交付版本号和对应 ZIP 摘要。结果 2/2 表示两个目标的控制台交付记录都与当前版本一致，不能证明副本仍存在、官方编译成功或真机可用。不会重新扫描目录，重开后显示无本次记录。与网页下载分开。两项定向测试覆盖跨版本、不同项目、重开、交付期间版本变化和写入失败。
