# 储物间 · 离线恢复与工作台候选版

本轮从 b8a99fb 开始。仅用于本机、单人、可信路径和可丢弃的副本。保留现有控制台默认行为。尚未批准用唯一原件替换现有实例。

## 选择恢复方式

| 目的 | 入口 | 范围 |
| --- | --- | --- |
| 导出已发布内容 | 工作台备份或 vault CLI | 各范围可见对象及管理快照，沿用此前的撤销检查 |
| 增量保管 | vault_incremental | 先做储物间全量导出，按范围复用对象，参见 [增量说明](storage-incremental-candidate.md) |
| 保住整个实例 | instance_archive | 包括隐藏目录、空目录、配置、任务及评价、知识及修订、学习笔记、项目、历史、暂存和撤销后仍存在的字节 |
| 升级失败 | rollback | 保留当前状态，再将原快照复制到独立目标，不执行任务或自动合并 |

整实例包未加密，可能包含凭据和已撤销内容。仅在受控介质保管。实例外部的程序、模型、外部数据库、系统密钥库、文件权限、时间戳、备用数据流均不在保证范围。文件级摘要无法发现备份开始前已经丢失的文件。须独立保留最新摘要、撤销清单和可信来源。恢复旧版本后先核对新增资料、权限和撤销记录，禁止直接启动旧任务。

## 演练

关闭控制台、工作进程、编辑器和所有外部写入程序，确认数据库已正常关闭。仅使用实例外且程序目录外的独立新目录，父目录要已存在。以下为 Windows PowerShell 示例，路径均指向合成副本。命令失败时停止，保留现场，另选空目标重试。

```powershell
$tool = @('-m','cognitive_os.instance_archive','--offline-research-copy')
$h = (python @tool backup D:\Lab\live D:\Lab\before | ConvertFrom-Json).sha256
if (!$h) { throw 'backup failed' }
python @tool verify D:\Lab\before $h
if ($LASTEXITCODE) { throw 'verify failed' }
python @tool restore D:\Lab\before D:\Lab\inspection $h
if ($LASTEXITCODE) { throw 'restore failed' }
python @tool upgrade D:\Lab\before D:\Lab\trial $h
if ($LASTEXITCODE) { throw 'upgrade failed' }
python @tool rollback D:\Lab\trial\data D:\Lab\before $h D:\Lab\rescue D:\Lab\previous
```

若目标是恢复 Studio，在上面的 `verify`、`restore`、`upgrade`、`rollback` 后加 `--require-studio`。例如，用已有可信摘要检查离线合成副本。

```powershell
$check = python @tool verify --require-studio D:\Lab\before $h | ConvertFrom-Json
if ($LASTEXITCODE -or $check.studio.status -ne 'verified') { throw 'Studio unavailable' }
if ($check.studio.unresolved) { throw 'Check interrupted work before proceeding' }
python @tool restore --require-studio D:\Lab\before D:\Lab\studio-copy $h
if ($LASTEXITCODE) { throw 'Studio restore failed' }
```

备份仍可保留损坏的 Studio 文件。返回的 `sha256` 绑定文件清单，`studio.status=not_checked` 表示尚未检查工作室数据库。`verify` 只读复用启动校验，核对版本、表、运行互斥索引、任务摘要与回执。已有工作室数据库但校验失败时返回 `blocked` 和非零退出码。通用实例没有工作室时返回 `absent`，明确要求 Studio 时拒绝。对已损坏的数据库，恢复、升级和回退均不会创建回退目标或启动程序。普通回退还校验当前实例的救援副本，失败时保留该副本。

`verified` 仅表示通过数据库与记录检查。另看 `pending_review` 待审核数量与 `unresolved` 正在运行或结果未知的数量。工具不会执行、批准或清除任务。未核实停止的任务应先查原执行结果，不能再次派发。这里不检查外部模型、运行程序签名或实机在线状态，也无法证明归档前没有丢失资料。

升级只在副本调用现有储物间迁移，v1 使用可观察基线，v2 核对历史。旧包、试运行目录和救援包全部保留。输出 activated=false 表示工具没有切换运行实例。普通包中的 data 是可读目录，手动启动程序仍可能修改内容。不要直接打开唯一备份进行试运行。

若失败实例已损坏，明确使用 rollback --damaged 并指定新的救援和恢复目录。此时只核对可读取文件的字节，保存在 unverified 下，允许保留 SQLite 日志。QUARANTINE.json 不能作为正常恢复包。副本不完整、读失败或空间不足时不继续。无法解读的数据库仍需单独修复。

待验和已放行成果还要核对同一任务的状态变化。登记摘要、开始执行、待验成果摘要必须依次出现且各一次。放行后须另有唯一且一致的验收记录。已结项的成果还须保留结项回执，并已清除输入。引擎跟踪等附加记录不计为状态变化。回执异常时先保留原副本，不能以重新验收、再次执行或清除输入代替核实。此检查用于发现不一致，不证明历史未被整体替换。

### 回退中断后先核对现场

只用于已停写的隔离合成工作室。原实例、原备份、救援副本和目标目录必须彼此独立。旧备份必须使用当时另存的可信摘要。原实例仍须完整可读并与救援副本逐项一致。下列命令按指定目录核对，不搜索磁盘，不启动工作室。

    python -E -B -S -X utf8 -m cognitive_os.instance_archive --offline-research-copy resume-rollback CURRENT OLD SHA256 RESCUE TARGET

- 退出码为零且 `already_verified` 表示目标与原摘要相符，本次未复制。只证明当前可读。它不能证明中断前的同步已经完成。
- `ready_to_copy` 表示救援核对通过、目标尚不存在。要建立旧版副本，明确加上 `--copy-previous`。成功时显示 `copied`。同一目标再次核对不重复写入。所有结果均为 `activated=false`。
- `target_unconfirmed` 表示已有目标不能确认。保留整个目录和 `INCOMPLETE`，不要移除标记或覆盖原件。另选从未使用的新目标先只读核对。`copies_unconfirmed` 时需先核实停写状态、旧摘要和救援完整性，不要自动重发。
- `data` 和 `unverified` 在同级有 `INCOMPLETE` 或 `QUARANTINE.json` 时，工作室会在创建运行数据库、版本目录和普通整实例备份前拒绝使用。不要改名或移动内部文件夹以忽略标记。缺少标记本身也不能证明副本有效。
- 原操作使用 `--damaged` 时，续办也必须显式加上该选项。只比对隔离字节和清单，不能据此断言数据库完好。旧包有排队或待审任务且救援记录不可核实时，保留抢救内容并阻止生成回退目标。
- 恢复或升级时，源包内有正在运行或结果未知的工作室任务会阻止建立目标。回退还会复核普通救援包，旧排队或待审任务的编号、登记摘要、状态、成果摘要和所有者配置都须对应。发现已执行、已撤销、已验收或权限变化，保留救援包，不复活旧许可。单独 `restore` 不掌握较新实例的变更，不能用它代替回退核对或证明旧权限仍有效。

## 架构复核

1. 旧储物间锁无法协调知识库、任务库和项目写入。正常模式拒绝 SQLite 日志残留、链接和特殊文件，复制前后重新枚举并校验目标。检测变动不能保证在线一致性，尤其无法识别写入后又还原的情况。
2. 发布前保留 INCOMPLETE 标记，校验已知库的结构、完整性、历史及可见对象。内部摘要证明内容一致性，无法证明签名或最新性。恢复不使用清单中的路径创建文件。回滚通过不同目录保留分叉，未经授权的自动合并可能复活撤销记录。
3. 每 128 个文件提交一次暂存点。第 137 项中断后检查已落盘的前 128 项，余下已存在对象重新核验，再补齐未复制项。发布仍在单一事务完成。新增批次索引，导出时由复制及最终检查核实对象，避免重复读取完整清单。
4. Windows 首轮 [31 项异常](https://github.com/chenzihuan67/cognitive-os/actions/runs/49110221954) 暴露只读句柄刷新失败。修复后[剩余路径重叠失败](https://github.com/chenzihuan67/cognitive-os/actions/runs/49110433414)，增加目标父目录规范化及文件系统身份检查。[两平台回归](https://github.com/chenzihuan67/cognitive-os/actions/runs/49110703379)及[跨版本演练](https://github.com/chenzihuan67/cognitive-os/actions/runs/49112234067)随后通过。最终状态请按分支提交查看 Actions。
5. 工作台继续保留原生表单。启用 python -m cognitive_os.cli dashboard INSTANCE_TOML --vault-research-copy 后打开 /vault。仅此页面增加同源脚本。拖放支持一个不超过 64 MiB 的文件，文件夹和大文件使用绝对路径。后台一次一个导入，进度反映实际阶段和文件数，刷新时可看状态。浏览器上传使用临时目录，中断后保留原件并改用新批次。路径任务可按原路径原编号续传。状态只驻留当前进程。备份和手动校验仍同步。按扩展名分类，8 MiB 以内文本完整核对后显示前 64 KiB，避免直接执行内容。

## 性能证据

[三轮原始记录](storage-evidence/linux.csv)。Linux 合成磁盘文件，每轮 10,000 个 4 KiB 文件，5,000 种内容，另加一个 256 MiB 文件和 10,000 版笔记。按旧版、新版交替运行，部分轮次有并发回归测试，未清空系统缓存。脚本在新版运行 python -m tests_browser.storage_benchmark full，旧版使用同一脚本加载旧源码并省略 full。中位数单位为秒，CPU 为进程时间。

| 操作 | 旧版耗时 | 新版耗时 | 新版 CPU |
| --- | ---: | ---: | ---: |
| 导入 | 4.529 | 4.287 | 4.281 |
| 核验 | 1.148 | 1.176 | 1.176 |
| 记录笔记 | 0.742 | 0.681 | 0.663 |
| 重放历史 | 0.113 | 0.117 | 0.116 |
| 储物间导出 | 5.097 | 3.071 | 3.066 |
| 实例备份 | — | 5.657 | 5.652 |
| 隔离恢复 | — | 6.036 | 6.020 |

新版实例普通文件合计 296,268,175 字节。进程峰值 RSS 中位数从 51,744 到 51,524 KiB，差异很小。单批核验和历史重放略慢。样本不能证明普遍提速。目录清单和历史仍随条目数增长，完整实例每份需要独立空间。

## 家庭实机验收

- 在 Windows 11 目标机用独立测试实例确认实际安装路径、中文日文长路径、NTFS 权限、杀毒软件占用和重启后的服务状态。
- 用独立硬盘完成备份、断开源盘、重新挂载和隔离恢复，逐份核对摘要、项目、学习记录、待处理任务和撤销清单。
- 只在可丢弃环境进行空间不足、意外中断、断电恢复与目录持久性验收。不得对生产盘做破坏性实验。
- 在目标硬盘上用同规模脱敏副本长时间运行，记录 I/O、峰值内存、界面延迟和备份窗口，再决定是否上线。

仍需工程验证的事项包括在线一致性、权限与外部资源迁移、自动切换和冲突合并、百万级历史及多日压力。云端 Windows Server 2022 的 Python 源码安装与升级演练不覆盖 Windows 11 安装器。

## 本轮代码冻结记录

[066f9fe 验收流水线](https://github.com/chenzihuan67/cognitive-os/actions/runs/49112517540) 在 Windows Server 2022 和 Ubuntu 24.04 各通过 136 项测试，分别用 Chromium 验证 1440×900、768×1024、390×844。Windows 通过重复初始化、以 b8a99fb 创建实例、用新代码升级并写入新文件、救援回滚及旧代码回读。另有 [1 GiB 文件及 10 万次学习修订演练](storage-evidence/scale.md)。这份记录只覆盖隔离副本。
