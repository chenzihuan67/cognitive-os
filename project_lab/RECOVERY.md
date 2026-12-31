# 项目目录损坏时，怎样保留校对和撤回

**新版兼容提醒**　[新建、迁移或恢复的项目需要新版阅读器](TRANSFER-CHECKS.md)。旧实验目录仍可由新版读取。旧程序无法完成新目标上的恢复。

[脱敏演练记录](RECOVERY.json) · [项目操作与迁移](README.md) · [模型替换](REPLACEMENT.md)

**适用范围**是可信、本地的公开实验项目。支持当前项目目录中的 catalog.sqlite3 损坏或丢失，前提是原项目的 project.id、同级的项目名.head.sqlite3、可信的最新版本标识和相同版本的完整内容副本仍在。只处理实验插件的自有目录，没有接管用户设备的备份或恢复服务。

恢复副本是明文，可能包含原件和校对历史。禁止把它提交到仓库或传给模型。没有用真实个人资料验证。备份时保持原有的项目隔离，不在不同项目之间共享恢复目录。

## 可独立执行的模拟丢失演练

在仓库根目录用已有视听环境运行。试验只在临时目录工作，没有目录参数，也不查找用户项目。

```sh
python -B -m project_lab.recovery_trial
python -B -m unittest project_lab.test_recovery project_lab.test_move -v
```

合成演练使用五段短视频、字幕、校对、两份关联笔记、暂停资料和已撤回资料。把临时项目的主目录数据库移开，恢复到新位置，再放回旧文件检查能否绕过限制。恢复后检索到同一批六个有序组合，六条画面校对和来源关系保留。派生索引初始为空，先重建三条，再接续到八条。用固定网格特征复算方向以及逐例撤回预览，与损坏前一致。旧副本无法重新获得活动状态。

## 所有者在公开实验里使用的命令

```sh
python -B -m project_lab "$ROOT" --expected "$HEAD" recovery-copy "$BACKUP"
python -B -m project_lab "$ROOT" --expected "$HEAD" check-copy "$BACKUP"
```

- ROOT 为当前项目，HEAD 是独立保存并核对过的当前版本，BACKUP 为项目外尚不存在的专用目录。把版本保存在独立位置，不能把副本自己声明的版本当成授权。校对版本变动后应重新保存到新位置。
- 没有暂停项时，直接复用既有公开导出格式，旧的同版完整 `export-active` 也可核验。普通 `export-active` 始终只导出活动内容，不改变原有规则。
- 如有暂停项，完整副本默认拒绝创建。只有确实希望这些原件和历史也进入**单独的明文副本**时，才给 `recovery-copy` 加 `--include-paused`。此时 active 仍可单独用已有阅读器打开，paused 单独保存暂停的负载，最后发布 recovery.json。暂停内容仍禁止搜索和教学。明确恢复某一暂停项另走 `restore`。
- `check-copy` 验证项目信息、当前门禁、文件清单、逐件内容和保留状态，返回计数，不创建目标或切换项目。打开门禁时 SQLite 本身可能回滚未完成的事务。检查通过不代表未来操作一定有效，恢复前还会再次检查。
- 撤回后旧副本不能恢复为当前项目。任何人持有过去的明文副本，仍可能在插件之外读到其中数据，撤回不会擦除这些副本。

只有实际需要恢复时才执行下一条。它会将这个项目的活动权限移交给新位置。REBUILT 为同卷、尚不存在的独立路径。先停止本项目的其他本地写入，保留原现场，不删除或重命名日志文件。

```sh
python -B -m project_lab "$ROOT" --expected "$HEAD" recover-project "$BACKUP" "$REBUILT"
python -B -m project_lab "$REBUILT" head
```

1. 独立门禁必须仍处于活动状态，并且版本、项目标识和暂停内容校验值匹配。恢复流程不打开损坏的源 catalog.sqlite3，不扫描被删除的页面，不从备份恢复门禁。拒绝缺失门禁、遗留的源目录数据库日志、软链接、硬链接文件及陈旧备份。
2. 在全新位置按原始字节重新构建。待接收项目保持未激活，逐件复核完整性，派生向量不迁移。先前的视觉建议要等所有者另选编码器并重建索引才能重新计算。
3. 再次取得原门禁并核对版本，同时检查临时目标。使用原有 SQLite 附加库及回滚日志方案，在同一次事务中撤销原位置并激活新位置。两位恢复者并发时，只有仍持有有效版本的一方能完成切换。中途发生新的撤回会让较早的恢复失效。
4. 进程异常终止、没有收到结果时，先检查新位置 `head` 和原位置的 `check-copy`。若新位置活动且版本一致，只继续使用新位置。若原位置仍通过检查而新位置未激活，可保留失败目录并另选全新目标重试。不能确认唯一活动端时停止写入。不要清空旧目录、删除日志、手工编辑门禁或激活未完成副本。未激活目录也可能含明文资料。

## 故障边界与反例

Linux 另外用四个独立进程，在待接收库附加后、内容写入后、两次权限更新后但尚未提交、提交后尚未回读四个位置分别强制退出。每次都移开源主库，用 1200×1200 的固定随机像素生成 4,327,296 字节的 PNG 并将其暂停，接收端 SQLite 缓存限制为五页。四次退出后分别观测到 0、2、3、0 个回滚日志。前三次原权限仍有效，最后一次只有新位置有效。完成后逐字节核对原暂停图片，四次均一致。

该演练覆盖进程异常退出，未模拟断电、磁盘固件撒谎、静默损坏或整机回滚。若原始授权也丢失、多个文件被同时恶意回滚、管理员能改写整个项目，插件无法证明哪个版本最新。它不能代替加密、独立访问控制或受保护的外部版本保管。

## 选择依据

- [SQLite 恢复文档](https://www.sqlite.org/recovery.html)明确指出修复损坏数据库时，已删除的资料可能重现。对有撤回约束的项目，优先用完整、当前并可验证的副本。[在线备份接口](https://sqlite.org/backup.html)适合复制单个库。本项目的有效性同时依赖独立门禁，继续复用当前可移植内容导出和冷迁移。
- [ATTACH 多文件事务](https://www.sqlite.org/lang_attach.html)、[超级日志](https://sqlite.org/tempfiles.html)与[损坏风险](https://sqlite.org/howtocorrupt.html)说明了同卷、磁盘主库、同步写入、拒绝 WAL 和保留原日志的理由。使用 Python 标准库 SQLite 和现有项目版本检查，没有新增服务。
- [RFC 8493 BagIt](https://www.rfc-editor.org/rfc/rfc8493) 的负载清单与标签校验、[OCFL](https://ocfl.io/1.1/spec/) 的完整性检查都可借鉴。查阅了 [bagit-python](https://github.com/LibraryOfCongress/bagit-python) 1.9.0 的源码和 CC0 说明。其原地整理、切换工作目录等行为不适用于正在运行的项目。沿用当前快照格式，没有声明符合 BagIt。
- 参考 [restic 的恢复与预检查](https://restic.readthedocs.io/en/stable/050_restore.html)及其 [Go 测试](https://github.com/restic/restic/blob/master/internal/restorer/restorer_test.go) 与 [Borg 的检查机制](https://borgbackup.readthedocs.io/en/stable/usage/check.html)。这两个工具可用于一般备份，不能替代本项目的授权核对。未复制其实现。

[提交 db0a006 运行记录](https://github.com/chenzihuan67/cognitive-os/actions/runs/52034905243) 三项通过。Windows 与 Ubuntu 各运行视听 113 项、项目 205 项。两个托管系统的模拟丢失演练结果一致，均通过切换已发生但事务尚未提交时强制退出后重试的测试。两个 Windows AppContainer 另行复核之前的隔离路径。本地通过 Cognitive OS CPU 分组回归 204 项，最小环境跳过的 Node 阅读器已另行补验，四阶段进度可复用。四个不同退出位置的附加演练只在 Linux 开发环境执行。
