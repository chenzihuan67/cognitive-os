# 固定硬件 · 模型资产与流式文本候选（2026-12-21 JST）

接续 `da793a6a9d9764eddb1728739c42dc1e6c1c283a`、PR #6。目标是在不升级通用桌面资源档位、不改变权限与原始文件的条件下减少重复存储写入，扩展有界文件检索。全程使用合成内容。未访问真实设备、实例、服务或用户文件。不是生产许可。

## 实际源码比较与复用取舍

| 上游（实际检出源码） | 源码观察、许可 | 这里的集成决定 |
|---|---|---|
| [restic 57c046d, repository.go L1048–1080](https://github.com/restic/restic/blob/57c046da833dc5e0f2215ade845ea54155c82b2c/internal/repository/repository.go#L1048-L1080) | BSD-2-Clause；saveBlob 先计算内容 hash、通过待提交索引判定已知 blob、仅按需保存。 | 复用现有 SQLite 唯一引用/索引、SHA-256、4 MiB 流式读、事务 cleanup；正常资产大小相同才预读 hash，已验证对象不产生第二个临时副本。保留原整对象格式，不引入 restic 仓库、加密或分块格式。 |
| [ripgrep 14.1.1 / 4649aa9, line_buffer.rs L1–110](https://github.com/BurntSushi/ripgrep/blob/4649aa9700619f94cf9c66876e9549d83420e16c/crates/searcher/src/line_buffer.rs#L1-L110) | MIT / Unlicense；64 KiB 缺省缓冲，支持 Error(usize) 分配限制和二进制处理模式；默认 eager 并非硬上限。 | 借鉴有界读取、超限拒绝；直接复用 Python buffered readline、UTF-8 codec、splitlines 与 SHA-256、已有 Vault snapshot 和 FileScope/真实 Agents SDK，而非让外部命令自行寻找路径或在首个匹配后停止。 |
| 项目已有 SQLite FTS5、Vault history、Agents SDK 0.28.0 | 已有实际 SDK/直接/FTS5 对照记录，固定依赖不变。 | 普通文件解析/FTS5、表格、workflow、memory 仍保持原限制。新增 `StreamRetrieval` 适配既有 FileScope；不向 SDK 暴露路径、摘要/清单权威或新权限。仅可信 caller 显式构建，不自动升级普通 Agent 的范围。 |

上游仅源码机制对照，**没有声称链接或运行 restic/ripgrep 二进制，也未复制其源码**。直接复用的是原来的 SQLite、Python 标准库、Vault 及已经实际集成的 SDK；不新增运行依赖。旧版 duplicate-copy 优化只省最终资产容量；新版确实也省临时写入。

## 固定空间和完整性

- 添加兼容 v1 的 SQLite size 索引（无 schema version 迁移）。候选必须先对原文件计算完整 SHA-256，再对已存对象完整计算并比对；尺寸本身不是身份。来源/目标的文件标识、大小、mtime/ctime、链接状态核对；损坏对象拒绝而非静默覆盖。缺失对象允许从本次精确验证原文重建。保留 sha/ref、回收站、部署 pin、分片依赖、原始文件、崩溃 cleanup。
- 新副本预检资产库所在卷的可用空间，最低 64 MiB、1% 容量、最多 8 GiB 保留量；每 64 MiB 再检查剩余量，fsync 后发布前再查。已验证复用保留 16 MiB 供元数据。不预约磁盘、不是并发 OS 硬限制，不靠删除文件解决 ENOSPC；稀疏文件按逻辑长度保守检查，仅计逻辑暂存量而非实际块写入。单 manager / 信任本地宿主假设不变。相同尺寸但不同 hash 的新文件需多读一遍；默认宁可增加读取校验成本，不写重复大数据。UI 显示阶段、逻辑暂存量、复用量及安全余量外预算。
- 独立 `--stream-text` owner lab 入口：1–8 个 TXT 文件，单文件 64 MiB、所选合计 128 MiB、物理行 64 KiB、逻辑行 16,384 字符、单文件最多 100 万行。预算为通用保守候选参数，非特定机器测量。默认普通入口 1 MiB 与 office/CSV 约束未变。UTF-8 BOM/CRLF/Unicode splitlines；NUL/非法 UTF8/超限整请求拒绝，不截断为假成功。一次完整逐行 SHA-256 后才返回，至多 5 个精确证据，匹配行总数和 truncation 明示。不储存语料常驻索引，不调用模型、不联网。每次刷新 Vault 事务、校验历史和已选来源，撤回后不能重读；session 所选清单/对象变化后永久关闭。无真实宿主隔离、无语义推理资格。
- 仍为一次性合成/owner-lab；不是将大文件处理自动启用到产品或放宽普通 parser 的资源限制。大 TXT 入库仍依赖既有 Vault 的复制/清单机制，不能证明并发磁盘硬上限。其他格式、多合成 GB 长期吞吐和坏盘、权限冲突等仍需另验。

## A/B 实际运行记录

同一 Linux 执行环境，同一可复现探针，旧树用 git archive 独立检出；每次 64 MiB 合成非零资产，首次 + 三次相同内容重导，记录 transfer target 的逻辑字节（不能推断实际 SSD 写放大）。轻负载、缓存/并行测试可影响延迟；不以此推导现场速度。

| 样本 | 旧版 | 本候选 |
|---|---:|---:|
| 首次暂存 | 67,108,864 bytes | 67,108,864 bytes |
| 三次重复暂存合计 | 201,326,592 bytes | 0 bytes |
| 最终唯一资产逻辑大小 | 67,108,864 bytes | 67,108,864 bytes |
| 重复耗时（ms，仅本次） | 76.65 / 61.52 / 81.92 | 102.53 / 99.26 / 96.89 |
| TXT 8,380,416 bytes、8192 行 | 原普通入口拒绝 | 全部核验；8192 匹配、5 证据；131.42 ms |
| TXT Python tracemalloc 峰值 | 不适用 | 43,203 bytes（仅 Python tracing，非总 RSS） |

原始合成 JSON：[baseline](../evidence/storage/asset-stream-baseline-da793a6.json)、[candidate](../evidence/storage/asset-stream-candidate.json)。低空间、ENOSPC、同尺寸不同内容、损坏副本、源变化、取消、缺失对象恢复均有新增测试；文件经 CLI 实际读写合成 lab、直接/stream/真实 SDK 对照、异种格式拒绝、非法编码/行长度、末尾被篡改、撤回、scope/selection 和可见证据边界。CI 增加基础环境专项及同一探针断言（无实际模型）；完整结果以当前 SHA 的 PR #6 验收评论为准。

## 复现（只用合成或明确的 lab 内拷贝）

```sh
python -m unittest discover -s tests -p "test_model_assets.py" -v
python -m unittest discover -s tests -p "test_file_stream.py" -v
python -m docs.research.experiments.asset_stream_probe --expect-current
python -m cognitive_os.file_cli init /tmp/butler-files-lab-stream-demo
# owner manually copies a known synthetic TXT to the lab inbox
python -m cognitive_os.file_cli ingest /tmp/butler-files-lab-stream-demo batch --stream-text
python -m cognitive_os.file_cli list /tmp/butler-files-lab-stream-demo batch
python -m cognitive_os.file_cli search /tmp/butler-files-lab-stream-demo --select batch:1 --query CANARY --stream-text
# optional actual SDK test in the isolated pinned memory/file-agent venv
python -m unittest discover -s tests -p "test_file_stream.py" -v
```

A/B: baseline checkout of exact SHA above; run new probe with `PYTHONPATH` set to the baseline checkout and no --expect-current argument. Never mount an actual instance into that probe. Stream is opt-in; no user/provider details or actual device identifiers in GitHub.
