# Cognitive OS 人工接力入口

Schema `handoff/1`。普通 Markdown，任何获准的 Codex、Antigravity、Gemini 等代理均可由人工接续，无需原对话、账户状态或代理记忆。仓库 `https://github.com/chenzihuan67/cognitive-os.git`，基线 ref `refs/heads/work/oss-adoption-20261220`，研究 ref `refs/heads/research/unified-task-core-20270101` 固定提交 `912afec1728c262d11d875e6127d957103fffc4e`，协调 ref `refs/heads/coordination/cognitive-os-writer`。

- 唯一滚动入口 [dev/unified-task-core-20270101-t0b / HANDOFF.md](https://github.com/chenzihuan67/cognitive-os/blob/dev/unified-task-core-20270101-t0b/HANDOFF.md)。每个可核验增量与本文件同一提交，当前检查点 SHA 取 GitHub 当前分支 HEAD，下面记录上一笔已回读提交，避免自引用。
- 基线、PR #6 草稿候选 `1a31a274f983b6ca3d4efb1be235dd1a3f24e91a`。保留 [研究八件套](https://github.com/chenzihuan67/cognitive-os/blob/912afec1728c262d11d875e6127d957103fffc4e/docs/research/unified-task-core-20270101/START.md)、其中 47 项累计矩阵和[原始登记](docs/PRODUCT-CAPABILITY-REGISTER.zh-CN.md)，新增要求只累加。既有研究及失败案例保持独立。
- 本分支仅隔离开发。禁止修改候选、main、工作流、签名发布或 Windows 实例。禁用私人数据、真实账户测试、付费调用、自动切换账号及绕过限制。E1 合成结果不能替代 E2/E3 或授权发布。

## 写入与中断恢复

以 [实时锁](https://github.com/chenzihuan67/cognitive-os/blob/coordination/cognitive-os-writer/COGNITIVE-OS-WRITER-CLAIM.json) 为唯一依据。T0b 已释放（6e3b18f）。T1a 读取与保护已释放（abd79fb）。写入增量本轮个人 ChatGPT 认领 `personal-dot-t1a-write-20270101-1808-fc6b0819`，CAS 7b4a4d0ffe962f576dd2a2c1440ac5671142468f。检查点记录生成时持锁，结束另行在协调分支 CAS 释放。
1. 只读核查最新用户授权、[三方协议](https://github.com/chenzihuan67/cognitive-os/blob/handoff/three-ai-collaboration-20261226/docs/COLLABORATION-THREE-AI.zh-CN.md)、PR #6、CI、锁、候选和开发 HEAD。检查最近提交的文件差异，复跑下列测试。远端未回读的本地工作均视为待核实。
2. CLAIMED 或归属不明时禁止写入，不按时间抢锁。中断时由所有者确认前任确实停止，原持有者释放或经明确授权按协议 CAS 交接。仅 RELEASED 才用最新 blob SHA 认领新的唯一 claimId 并回读。不同会话只经有合法授权的人工接力。
3. 每次写前核对锁与旧 HEAD，用 expected_sha 快进独立分支，每笔含 [skip ci]、本文件及该增量。逐文件回读和核对 HEAD 后再继续。资源不足时记下断点，完成后仅释放自有锁，回读确认。

### 冷启动（只读）

```sh
git clone --single-branch --branch dev/unified-task-core-20270101-t0b https://github.com/chenzihuan67/cognitive-os.git clean-core
cd clean-core
git log -1 --format='%H %P'
git status --porcelain
git ls-remote origin refs/heads/dev/unified-task-core-20270101-t0b refs/heads/coordination/cognitive-os-writer refs/heads/work/oss-adoption-20261220
cat HANDOFF.md
```

核对 HEAD、父提交与本文件的上一笔检查点、研究矩阵、锁及前任是否停止。在干净目录重跑末次关键验收。WIP 需先修复和补测，VERIFIED 仅针对所列范围，均不可发布。未确定写入先查远端内容，丢失的本地改动允许从下一任务重新计算。其他获准代理可隔离只读审查、独立测试，不并发写入。每个小单元先查锁和基线，再实现、实测、原子提交并回读。禁止强推。证据为本文件各节点实测摘要，测试源码见 `tests/test_task_core.py` 及各命令列出的模块。

## 验证与进度

- 交接七个清单项哈希全部一致，源码包 SHA256 `34ab3e2b80d7b5f29a667156c4fc03f4cdc539e90e2b665878a07fbabbac8a20`。原候选 PR 工作流 2 成功含 Practical Ship、5 失败、2 取消。未触发新 CI。
- 交接基线命令（仓库根目录，Python 3.12.16）

```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest tests.test_queue tests.test_studio tests.test_worker tests.test_demand_routing tests.test_ship_studio_hold tests.test_studio_recovery tests.test_studio_personal_models tests.test_instance_archive
```

- 原封不动基线实际复跑 246/246，83.198 s，失败、错误、跳过各 0。Linux 隔离环境 E1。

### 已核实的迁移反例

- `cli.py` 的 enqueue 接受本机显式 argv，另有 run 直接路径；`worker.BrowserWorker.claim_next` 只继续本会话许可且匹配队首的 ID。不能把任意 argv 暴露成通用提交工具，也不能以队列持久化推定开机后有权自动执行。
- `studio.check_queued` 检查原始事件、项目和输入；执行前回调会二次复核模型、引用与授权，`recover` 仅在独占锁下把 running 变成 unknown。`decide` 核对摘要及回执链。一次授权或仅检查输出哈希会弱化现有边界。
- `model_install_queue._run` 在未真正预留安装时可进入 waiting_engine 并暂停，真正拉取后的未确认状态另核对。不能把两者当同一种可重试失败。`ship.workspaces` 仍同时启动旧入口并用 `studio_busy` 协调。T0b 只在全新独立实例调用，禁止在旧产品旁启动第三个调度器。

### T0b-01 VERIFIED · E1 领取与资源

`cognitive_os/task_core/__init__.py` 为隔离本机服务，不注册生产启动。使用既有 state_database；有旧任务或远程数据库时拒开。项目工作流、显式逐任务批准、版本化能力、输入摘要、独立 CPU 槽、GPU 和引擎多锁、代际及事件。只允许本地尝试次数预算。不提供任意命令。
```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest -v tests.test_task_core
```
6/6 通过，失败、错误、跳过各 0，0.183 s。8 连接同请求、6 连接同任务、3 类竞争 GPU、事务故障回滚、身份与 pin、重开及旧库隔离。

### T0b-02 VERIFIED · 独立冷启动

只从 GitHub 新建目录，按冷启动步骤（clone 增加 `--depth 2`）恢复 [da73168a4ff8104ec7204b12afb278ab2388a983](https://github.com/chenzihuan67/cognitive-os/commit/da73168a4ff8104ec7204b12afb278ab2388a983)，父 a0990084ee4d1ffee37587d3a646249ba13bd840。status --porcelain 空，ls-remote 与 HEAD、候选、协调 e59a751 一致。读取远端 HANDOFF 末节后在干净工作树运行 T0b-01 命令，6/6 通过，0.141 s，失败、错误、跳过各 0。复验固定点可用 `git checkout --detach da73168a4ff8104ec7204b12afb278ab2388a983`（完整克隆）。未使用先前工作区文件，未实际切换账号或厂商。

### T0b-03 VERIFIED · E1 发送与恢复

T0b-01 命令 11/11 通过，0.182 s，失败、错误、跳过各 0。新增 tests/test_task_core.py Execution 5 项。发送前检查输入、身份、pin、有效期，四路同票只一次成功。未发送可结束，发送后超时或撤销保留租约；仅可信本机所有者经外部核实、明确确认，绑定当前任务、尝试和会话，留存证据摘要后释放。重试需新授权及剩余预算。身份由受信宿主传递，未提供网络认证或替人核实停止。

### T0b-04 VERIFIED · E1 回执与审查

T0b-01 命令 17/17 通过，0.354 s，失败、错误、跳过各 0。新增 Receipts 6 项涵盖 4 路相同回执、冲突、撤权前后、旧尝试迟到、错误身份与过期、损坏回执链、拒绝、独立复核和依赖解锁。可信同步驱动返回的摘要进入 review，独立所有者复核实际字节后才可 accepted。只保留摘要和不透明引用，原件由领域层保管。

### T0b-05 VERIFIED · 驱动与多进程 E1

T0b-01 命令 21/21 通过，0.730 s，失败、错误、跳过各 0。新增 Driver 4 项。复用 compute_lab/local.py 固定差值工具，37−9 得 28，原件由独立临时文件独占创建、重开读回并复核，实例中仅 tasks.sqlite3。4 个真实 Python 子进程竞争同一合成 GPU 只一方获得资源。实际子进程在发送后、存回执前 os._exit(73)，重开后由 running 转 unknown，保留租约。未接入真实 GPU、远端服务或账号。

### T0b-06 VERIFIED · E1 中断核对与事务故障

发现重启后所有者缺少读取旧会话编号的公开方法；新增仅所有者可见的 attempt_record，排除执行票和私有原文。T0b-01 命令 23/23 通过，0.731 s，失败、错误、跳过各 0。实际子进程退出后，通过 wait 返回、当前尝试与恢复出的会话编号核对，保存停止凭据摘要；另测发送与撤销竞争、写回执时抛异常后原子回滚和重放。

### T0b-07 VERIFIED · 隔离内核门槛

开发工作区 T0b-05 后启动原基线回归 246/246，86.187 s。独立克隆 `git fetch --depth=15 origin dev/unified-task-core-20270101-t0b` 后 `git checkout --detach ef16f544e185209b399f07160dcf85c2310d2437`，status 干净，`git diff --check 1a31a274f983b6ca3d4efb1be235dd1a3f24e91a HEAD` 无输出。执行 `PYTHONDONTWRITEBYTECODE=1 python -m unittest tests.test_task_core` 得 23/23、0.718 s，另跑上方基线命令 246/246、83.170 s，均零失败、错误、跳过。差异仅内核、固定 CPU 驱动、专项测试和本文件。与基线相比没有改动原入口。此为 E1 的最小协议闭环，节点注册和外部身份、长期执行器、跨产品迁移、安全认证及备份升级均未验收。

### T1a-01 VERIFIED 评估 · 迁入 WIP

```sh
PYTHONDONTWRITEBYTECODE=1 python -m tests.probe_task_migration
```
证据与临时实例生成见 tests/probe_task_migration.py。7 项准入检查，2 通过、5 未通过、0 跳过、0 异常，按设计退出 1。实际 CLI 子进程 enqueue → jobs → work-once → jobs 成功；冷备及恢复后重读新任务成功。未过项：
1. 原 jobs 查询未看到内核编号，独立创建 jobs.sqlite3。
2. ship.workspaces 的 Studio 快照未看到内核任务，启动旧控制台。
3. 安装队列 owner 状态未看到新任务。只读取合成任务状态，未请求下载。
4. 原 ship_update.update_hold 未识别新内核 unknown，不能依靠现有保护切换。
5. instance_archive.validate 未拒绝模拟的 tasks.sqlite3 版本 999。能复制文件不代表识别 schema。

以上仅隔离后端准入，未打开 GUI 或实机。准入不通过不得在产品实例启用。禁止把此探针对未来行为的 5 个失败并入已通过的基线统计。

### T1a-02 VERIFIED · 原路径独立对照

干净目录 checkout `c2a16ceca850b7e0ffe3c2cf23585204169e1f68`，git diff --check 相对基线无输出。
```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest -v tests.test_queue.QueueTests.test_restart_hold_requires_local_stopped_receipt_without_replay tests.test_studio.TestStudio.test_idempotency_and_acceptance tests.test_studio.TestStudio.test_revocation_race tests.test_ship_studio_hold.StudioHold.test_late_task_blocks_qualified_selection_and_stays_unresolved tests.test_studio_personal_models.LocalModels.test_model_queue_serial_download_and_waiting_cancel tests.test_studio_personal_models.LocalModels.test_model_queue_uncertain_install_blocks_later_jobs tests.test_studio_personal_models.LocalModels.test_model_queue_restart_is_explicit_and_never_replays_old_running tests.test_studio_personal_models.LocalModels.test_clean_retry_preserves_history_and_refuses_any_residue tests.test_studio_personal_models.LocalModels.test_model_queue_requires_exact_owner_confirmation
PYTHONDONTWRITEBYTECODE=1 python -m tests.probe_task_migration
```
旧路径关键子集 9/9 通过，2.683 s，失败、错误、跳过各 0。包含所有者停机、Studio 验收撤权、升级拦截、安装顺序、取消、不确定、显式恢复、清理和权限。这 9 项已包含在原 246 中，不另加。独立复跑准入仍为 2/7，5 未通过，0 跳过，退出 1，准确复现 T1a-01 的 5 个缺口。

### T1a-03 VERIFIED JS · 浏览器 WIP

干净工作树 c2a16ceca850b7e0ffe3c2cf23585204169e1f68。Node v24.24.0，`node --test tests/*.mjs` 实测 408/408，1775.465185 ms，失败、取消、跳过、todo 各 0。原工作台合成浏览器命令如下，复验时使用有授权且可启动的本地 Chromium。
```sh
export PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium
for name in unified_workspace connection_recovery download_queue_interaction unified_chat; do
  python -m "tests_browser.$name"
  echo "$name exit=$?"
done
```
4 个入口启动均失败（通过 0、启动错误 4、跳过 0，未执行页面断言）。本机 /usr/bin/chromium 指向缺失的 /usr/lib/chromium/chromium，独立临时目录尝试 `PLAYWRIGHT_BROWSERS_PATH="$PWD/../pw" python -B -m playwright install --only-shell chromium` 官方源 HTTP 403，未绕过。JS 结果不证明浏览器、真实 Windows、Mac/iPad、模型、GPU、远程账户、升级或部署验收。


### T1a-CLI-01 VERIFIED · 只读映射与旧写入隔离

全新浅克隆 69d29a7（父 0782349），核对实时 refs 与锁、工作树干净。冷启动 `python -B -m unittest tests.test_task_core` 23/23，0.611 s；`python -B -m tests.probe_task_migration` 2/7，5 阻塞，退出 1。获准在独立分支接线后进行以下测试。
```sh
python -B -m unittest tests.test_task_core tests.test_task_migration
PYTHONDONTWRITEBYTECODE=1 python -m tests.probe_task_migration
PYTHONDONTWRITEBYTECODE=1 python -m unittest tests.test_queue tests.test_studio tests.test_worker tests.test_demand_routing tests.test_ship_studio_hold tests.test_studio_recovery tests.test_studio_personal_models tests.test_instance_archive
```
27/27（2.990 s）及旧回归 246/246（83.432 s）通过，失败、错误、跳过各 0。迁入检查 3/7，4 阻塞，退出 1。CLI 的 jobs 对真实 SQLite 开只读事务，限定状态字段，保留任务与尝试编号；旧实例仍走原命令。核心实例 8 个旧命令及直接 JobQueue 拒绝写入。首次并发建库验证仅一方成功。Studio、安装、升级、备份版本仍 WIP，拒绝混用异常在探针计为阻塞。文件锁 Linux 已验，Windows 未验。

### T1a-Studio-01 VERIFIED · 本机只读工作台

新实例复用 ship.workspaces、Studio 原页面、环回服务器与原有会话和 Origin 校验。专用只读脚本展示原任务中心区域，禁止执行、远程、受管启动及正式健康验收，不启动旧控制台和第二个账本。旧实例走原路径。
```sh
node --check cognitive_os/task_core/overview.js
python -B -m unittest tests.test_studio.TestStudio.test_session tests.test_studio.TestStudio.test_http_model_lifecycle tests.test_studio.TestStudio.test_idempotency_and_acceptance tests.test_ship_studio_hold tests.test_studio_launch
```
语法通过；旧专项 15 项，14 通过、1 跳过（Windows console integration）、0 失败或错误，1.177 s。CLI-01 前两条命令实测 30/30、3.344 s，零失败、错误、跳过；探针 4/7，3 阻塞，退出 1。实际 HTTP GET 页面和脚本，POST 验证同一任务状态、拒绝错误会话与来源及未迁写入。未验浏览器渲染。

### T1a-Install-01 VERIFIED · 安装意图与进度读取

复用本机 personalModelQueueStatus、原 studio_install.reporting 观测回调和内核事件；五份合成意图按原登记顺序查询，对应同一任务编号。回调限当前安装尝试、已发送、授权有效且持票，未知字节留空，下载完毕不代表授权。未知或撤销待停止保留租约。旧 RemoteAccess 不得在内核实例创建另一条队列。未开放真实下载、权限授予、重试、取消、清理或恢复写入。
```sh
python -B -m unittest tests.test_studio_personal_models.LocalModels.test_pull_progress_accepts_only_pinned_manifest_layers tests.test_studio_personal_models.LocalModels.test_model_queue_serial_download_and_waiting_cancel tests.test_studio_personal_models.LocalModels.test_model_queue_uncertain_install_blocks_later_jobs tests.test_studio_personal_models.LocalModels.test_model_queue_restart_is_explicit_and_never_replays_old_running tests.test_studio_personal_models.LocalModels.test_clean_retry_preserves_history_and_refuses_any_residue tests.test_studio_personal_models.LocalModels.test_model_queue_requires_exact_owner_confirmation
```
原专项 6/6 通过，3.117 s。CLI-01 前两条命令 33/33 通过，3.157 s，零失败、错误、跳过。准入 5/7，2 阻塞，退出 1。node --check cognitive_os/task_core/overview.js 通过。原有模型校验、许可与恢复代码保留。

### T1a-Archive-01 VERIFIED · 冷备验证

instance_archive.validate 对固定 tasks.sqlite3 使用原只读冷备路径、SQLite 完整性和外键检查，核对版本 3、实际表与索引、单一权威、任务与尝试、精确租约、停止证据、验收回执。实际临时副本恢复后 unknown 与租约不变，原库字节未变。版本 999、丢失独占索引、部分资源、缺审核、混库均拒绝。CLI-01 前两条命令分别 38/38（2.595 s）与准入 6/7（1 项阻塞，退出 1）；`python -B -m unittest tests.test_instance_archive` 10/10（0.275 s），单测均零错误、失败、跳过。仅隔离冷备，不改旧实例。

### T1a-Hold-01 VERIFIED · 升级阻止条件

原 unresolved 入口使用只读快照，发现 admitted、running、unknown、cancel_requested、未结束尝试或未释放资源即阻止切换；混库、结构异常或缺少停止记录按不可用处理。未改签名、信任、发布或版本选择逻辑。
```sh
python -B -m unittest tests.test_ship_studio_hold tests.test_remote_update tests.test_demand_routing
```
旧升级、保护和调度测试 45/45，70.903 s。旧更新套件仅临时目录及内存生成的一次性测试密钥和合成包，无正式签名或部署。CLI-01 三条命令依次为专项 42/42（3.228 s），准入 7/7（退出 0），冻结回归 246/246（82.972 s），各组失败、错误、跳过均为 0，存在重叠不相加。7 项限状态投影和保护，不代表完整迁入。

### T1a-Integration-01 VERIFIED · 真实本机 CPU 与双入口联合验收

CLI-01 前两条命令分别 44/44 通过（4.179 s，0 失败、错误、跳过）和 7/7 通过。新增 tests.test_task_migration.StudioSession 两项：固定工具实际执行 84−37 得 47。CLI 子进程和工作台环回 HTTP 同时读取 queued、running、review、accepted，逐阶段对照任务和尝试，运行时阻止重复执行及升级。停止服务后冷备、恢复，从原件引用读回 47。安装状态接口还验证错误会话、伪造角色、未迁入写入拒绝。工作台与 CLI 仅并发读取，提交和运行从受信内核调用，并未完成两端写入。

### T1a-Audit-01 VERIFIED · 损坏账本的运行时拒绝

干净远端工作树 0f31aff，父 118c0c3。CLI-01 三条命令依次 44/44（6.356 s）、7/7、246/246（85.032 s），node --check 通过，node --test tests/*.mjs 408/408（2252.33838 ms），均零失败、错误、跳过。另在合成库注入故障复现：丢失 one_holder 仍可领取，删除 reviews 后 CLI 与成果仍认作已验收。修复后每次核心事务同一快照校验结构及所有者；恢复、工作台、CLI、读取成果和依赖放行复用独立验收校验，既有客户端不重建丢失的库。
```sh
python -B -m unittest tests.test_task_core tests.test_task_migration tests.test_instance_archive
python -B -m tests.probe_task_migration
```
修复后 57/57（含备份 10 项，5.311 s），准入 7/7，零失败、错误、跳过。新增 EvidenceDamage 3 项。

### T1a-Verify-01 VERIFIED · 当前验收范围与证据

干净远端工作树 9e7c524af05e98d55db9d77271222ffe3b3a9629（父 0f31aff7b6ec1a255c610dd49c537089017608b4）验证；相对 69d29a7 的 git diff --check 无输出，前后 git status --porcelain 为空。根目录运行 CLI-01 三条命令得到专项 47/47（4.127 s）、状态及保护准入 7/7、冻结回归 246/246（84.869 s）。node --check cognitive_os/task_core/overview.js 通过，旧 JavaScript 408/408（2271.101357 ms）。为使最后一项人工脚本核对可复验，本提交仅再添加合成 DOM 测试和本记录，不改变受测产品代码。
```sh
node --test tests/test_task_overview.mjs
node --test tests/*.mjs
```
新增用例单跑 1/1，通过后全组 409/409（2415.38789 ms），所有套件均零失败、错误、跳过。验证读请求、进度、未知态不沿用旧字节、会话拒绝清空列表。没有浏览器渲染证明。专项 47 项与累计 47 个需求是不同清单，后者仍以原矩阵为准。

**范围与限制**：新建统一实例由受信宿主显式创建。原 CLI jobs、本机 Studio 和模型队列都读取同一个权威，旧实例保持旧工作方式，不自动改库或迁移。安装进度仅接收受信回调；无实际安装、远端授权、真实 GPU、真实账号、Windows 控制台或发布实测。未迁入写操作拒绝。新旧入口尚未完全替代，不得据 7/7 提前退役旧系统。

### T1a-Write 冷启动 VERIFIED

从 86a1959d2248c3f9a6bdd737d57b505f1619240b（父 9e7c524）全新浅克隆，git status --porcelain 空，核对实时 refs、三方协议、47 项矩阵及锁。CLI-01 三条命令分别为 47/47（5.417 s）、7/7、246/246（82.818 s）。Verify-01 的脚本专项 1/1（130.808122 ms）及 Node 全组 409/409（1991.022729 ms），各组零失败、错误、跳过。

### T1a-Write-01a VERIFIED · 提交、显式批准和撤销

仅限受信本机宿主已明确创建的全新隔离工作流（owner / isolated_difference_v1 / cpu_lab / check_difference）。CLI 的 `python -B -m cognitive_os.cli cpu-task <instance.toml>` 从 stdin 接收固定 JSON，原 Studio 本机授权会话的 cpuTask 使用同一处理函数。只接受两整数、请求编号和截止时间，不接受角色、路径、命令、网址或任意能力。授权绑定输入规格、程序 pin、有效期、显式确认，在同一事务拒绝重复初次授权。原始整数仅保存在实例内固定目录。
```sh
python -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes
```
51/51 通过，5.943 s，0 失败、错误、跳过。新增 Submission 4 项，含 CLI 子进程与 HTTP 并发同请求、不同输入拒绝、重开旧会话失效、过期或错 pin、未登记实例和其他所有者拒绝。

### T1a-Write-01b VERIFIED · 固定 CPU 单次执行与复核

`python -B -m unittest -v tests.test_task_writes` 9/9（4.024 s），Write-01a 命令 56/56（9.234 s），原迁入探针 7/7。失败、错误、跳过均 0。CLI 与本机 Studio HTTP 同时执行同一申请，实际差值 84−37=47；只有一份 task、attempt、artifact 和 review。重开后按原件摘要回读，所有者独立输入预期值、尝试 ID、产物摘要并明确确认才接受。反方向执行与拒绝、损坏原件、错角色、失效许可、运行中撤权和迟到输出均测试。撤权后的在途任务仍保持租约直到正式核实。阶段证据限 API 与真实 CPU，尚未证明浏览器交互及设备。

### T1a-Write-01c VERIFIED · 原工作台固定 CPU 控件

在既有任务中心按已登记工作流启用，点击分别登记、核对、明确授权一次、执行、输入独立预期值并验收或拒绝；未登记仍只读。提交响应丢失后保留本次请求编号和时限供原样重投，不自动续跑。可主动撤销。命令与结果：
```sh
node --check cognitive_os/task_core/overview.js
node --test tests/test_task_overview.mjs
python -B -m unittest tests.test_task_writes tests.test_task_migration.StudioSession
```
语法通过，模拟 DOM 2/2（214.816254 ms），真实环回 HTTP 及 CLI 测试 14/14（5.872 s），0 失败、错误、跳过。真实浏览器仍未验。以下为仅供有本地浏览器的获准开发者在仓库根目录手工复验的临时启动方式，退出时丢弃合成实例，勿用真实数据或分享会话链接。
```sh
python -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
import webbrowser
from init_instance import initialize
from cognitive_os import ship
from cognitive_os.task_core import Core, cpu
with TemporaryDirectory() as tmp:
    config = initialize(Path(tmp) / "fixture")
    core = Core(config, cpu.OWNER)
    core.workflow(cpu.OWNER, cpu.FLOW, cpu.PROJECT, cpu.GOAL)
    with ship.workspaces(config.parent, Path(tmp), remote_port=0, observe_performance=False) as (server, url, _, _):
        webbrowser.open(url)
        server.serve_forever()
PY
```
跨入口自动验收以 tests/test_task_writes.py 为准。

### T1a-Write-01d VERIFIED · 进程退出与冷备原件

Write-01a 命令 58/58（9.467 s），0 失败、错误、跳过。tests/test_task_writes.py 中实际子进程经过 CLI、算完后在保存前退出 73，重开显式恢复为 unknown，拒绝重跑，核实相同会话已停后才解锁。instance_archive 只读验证新工作流的规范输入、受理产物、摘要及已接受的算术结果。真实冷备与还原成功，分别篡改输入和已接受原件后均未生成坏副本。

### 人工交接暂停 · T1a 整体 WIP，禁止发布

用户要求立即停止。本轮最后已验证代码远端 HEAD 为 `01693098a440cae66340e1430d5a83ae3cdf832a`，父提交 `62349c1afae03b5898bd2e388d90c1a8e17c3ba9`。本次只补记录。本文提交的完整 SHA 用 `git ls-remote origin refs/heads/dev/unified-task-core-20270101-t0b` 读取并与协调分支 RELEASED 记录的 experimentHead 核对。若不一致，先只读排查。

Write-01a 至 d 各笔代码、测试和记录均已远端逐文件回读。最终代码的专项证据为上列 58/58。WIP 未执行项包括该版本的独立冷启动、完整旧回归及 Node 全组重跑、真实浏览器与设备实测。前文冷启动统计仅适用于 86a1959。安装与许可的合成写入尚未开始，T1b 未评估。禁止自动继续，等获授权的接手人依本文重新核验。

### T1a-Install-Write-01 VERIFIED · 合成单核安装授权与资源互斥

由 Antigravity（`chenzihuan67`）从远端 HEAD `4023faa74c8ec807a71e6b3cff45791e8b9e5057`（父 `01693098a440cae66340e1430d5a83ae3cdf832a`）干净检出，核对 `coordination/cognitive-os-writer/COGNITIVE-OS-WRITER-CLAIM.json` 状态为 `RELEASED`（blob SHA `ce3b1ab92f4c2fbbbfbf3d5c7fd27ae2ce46082a`，`experimentHead` 一致），候选 `work/oss-adoption-20261220` 与 PR #6 仍在 `1a31a274f983b6ca3d4efb1be235dd1a3f24e91a`。冷启动复验 `python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes` 得 58/58（22.049 s），零失败、错误、跳过。随后按单写者 CAS 协议认领锁 `antigravity-t1a-t5-20261231-1850-62b64244`（协调提交 `bb364d623c01aec1f6d574cdfc0c88e853af2113`，新 blob SHA `9bc81bcbfd2639890ab15ea67f04317f27f024b6`），导入 `T1a-Install-Write-01.patch` 并复验。

在 `cognitive_os/task_core/installation.py` 新增固定合成清单工作流（`owner / isolated_install_v1 / install_lab / stage_synthetic_model`、`NODE=local-synthetic-installer`），仅接受固定小文件清单并绑定 `manifest_pin` 与 `fingerprint` 显式授权，单核执行读取本地合成小文件、校验摘要与大小、上报绑定进度并在完成后进入 `review`（不自动 `accepted`，不授予模型许可，不联网、不真实下载、不建旧库）。新增 `tests/test_task_install_writes.py` 覆盖显式授权、拒绝未确认/篡改/过期/未登记、同任务并发单次执行、双安装串行互斥、安装与 `gpu.text.v1` / `gpu.image.v1` 双向互斥且不产生部分租约、安装期间独立 CPU 槽可用、损坏小文件转 `unknown` 保留三把租约及运行中撤权转 `cancel_requested` 拒绝迟到完成直至显式 `confirm_stopped`。
```sh
python3 -B -m unittest -v tests.test_task_install_writes
python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes tests.test_task_install_writes
python3 -B -m tests.probe_task_migration
```
结果依次为 8/8（2.632 s）、66/66（24.381 s）、准入 7/7（退出 0），均零失败、错误、跳过；`git diff --check` 无输出。未改生产入口、主干、候选、Windows、签名、发布或 CI。

### T1a-Install-Write-02 VERIFIED · 合成安装独立复核、许可边界、安全清理与冷备核验

在 `cognitive_os/task_core/installation.py` 新增 `verify_staged`、独立复核 `review`（复验回执字节与暂存文件精确集合/大小/摘要，接受后仍不自动授予模型许可）、显式许可开关 `set_permission` / `permissions` / `verify_permission_file`（仅针对已 `accepted` 安装并绑定 `model` 与 `receipt_digest`，支持撤权与暂存篡改 fail-closed）以及安全失败清理 `cleanup_attempt`（仅允许已停止且无活动租约的 `failed` / `cancelled` 尝试，只删本尝试暂存文件，保留历史、清单、其他已接受模型与受保护同级文件）。在 `cognitive_os/task_core/archive.py` 新增 `validate_install` 与 `validate_install_permissions`，冷备核验覆盖清单、回执、已接受暂存文件及许可文件；篡改任一原件均拒绝生成坏副本。在 `tests/test_task_install_writes.py` 新增 `ReviewPermissionsArchiveAndCleanup` 4 项测试。
```sh
python3 -B -m unittest -v tests.test_task_install_writes
python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes tests.test_task_install_writes tests.test_instance_archive
python3 -B -m tests.probe_task_migration
```
结果依次为 12/12（5.256 s）、80/80（33.220 s，含冷备 10 项）、准入 7/7（退出 0），均零失败、错误、跳过；`git diff --check` 无输出。未改生产入口、主干、候选、Windows、签名、发布或 CI。

### T1b VERIFIED · 新空合成实例隔离联合验收与完整回归（E1/E2）

新增 `tests/test_t1b_isolated_verification.py` 在全新空合成实例上验证：
1. 同一所有者经 CLI `cpu-task` 与本机 Studio 环回 HTTP 并发提交及并发执行同一申请，仅产生唯一权威任务、单次尝试、单份产物与单次独立复核，无旧库（`jobs.sqlite3` / `studio.sqlite3` / `remote-access.sqlite3`）。
2. 合成安装运行期间持有 `engine:ollama` / `gpu:0` / `installer:0` 租约，阻止 `gpu.text.v1` 领取并触发 `ship_update.update_hold == "unresolved_tasks"`，同时独立 CPU 槽经 CLI/Studio 正常完成；安装中途失败进入 `unknown` 保持租约与升级阻止、冷备可保留未知态与租约、显式 `confirm_stopped` 后释放租约并清除升级阻止、安全清理仅删除失败尝试残留、完整冷备与还原保留已验证许可。
3. 错误会话/来源（HTTP 403）、未迁入写操作（HTTP 400）、旧 `JobQueue` 混用（`MixedAuthority`）及非所有者角色（`PermissionError`）均拒绝；五模型合成意图按登记顺序经 `personalModelQueueStatus` 只读可见，且未自动授予许可。

```sh
python3 -B -m unittest -v tests.test_t1b_isolated_verification
python3 -B -m tests.probe_task_migration
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_queue tests.test_studio tests.test_worker tests.test_demand_routing tests.test_ship_studio_hold tests.test_studio_recovery tests.test_studio_personal_models tests.test_instance_archive
node --check cognitive_os/task_core/overview.js && node --test tests/*.mjs
PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome bash -c 'for n in unified_workspace connection_recovery download_queue_interaction unified_chat; do python3 -m "tests_browser.$n"; done'
```
实测结果：T1b 专项 3/3（4.103 s）、准入 7/7、冻结旧回归 246 项（245 通过、1 跳过即 Windows 专属控制台用例，200.747 s，0 失败/错误）、Node 语法通过且 410/410（2986.42 ms）、Linux 本机 Chromium 浏览器套件 4/4 通过（`UNIFIED_WORKSPACE_BROWSER_OK` / `CONNECTION_RECOVERY_BROWSER_OK` / `DOWNLOAD_QUEUE_INTERACTION_BROWSER_OK` / `UNIFIED_CHAT_BROWSER_OK`）。以上属 Linux 隔离 E1/E2 证据，不替代真实 Windows、Mac/iPad、真实 3090 GPU 或旧实例实装验收。

### T3-MCP-01 VERIFIED · 本机 CLI stdio MCP 服务（E1/E2，远端隧道与外部账号阻塞）

在 `cognitive_os/task_core/mcp_server.py` 实现零外部依赖的本机 stdio MCP JSON-RPC 2.0 服务（`python3 -B -m cognitive_os.task_core.mcp_server --instance <instance.toml> [--allow-cpu-submit]`）。实例路径仅由本机宿主启动参数指定，工具入参不接受路径、角色、命令或网址；默认严格只读（`task_core_list_jobs`、`task_core_status`、`task_core_cpu_inspect`），仅显式开启 `--allow-cpu-submit` 时开放固定双整数差值登记 `task_core_cpu_submit` 且仅进入 `waiting_authorization`，不自动授权或执行；拒绝旧库实例、未知工具/方法及多余注入参数。新增 `tests/test_task_mcp.py` 经真实 CLI 子进程 stdio 端到端验证。
```sh
python3 -B -m unittest -v tests.test_task_mcp
```
实测 3/3 通过（1.159 s，0 失败/错误/跳过），`git diff --check` 无输出。

**真实阻塞登记（T2 / T3 远端部分）**：
- **T2 阻塞**：当前 Linux VM 经实查无 `nvidia-smi`（无 3090 GPU）、无 `ollama`、无原生 `codex` / `claude` / `agy` 外部代理客户端及真实账号额度凭据，无法执行真实外部代理参与、3090 空闲许可模型评估与真实账单/额度校验。
- **T3 远端阻塞**：私有 Secure MCP Tunnel、ChatGPT 自定义 MCP、个人 Dot 调用资格及真实 Windows 主机在本环境不可用，且禁止公网绕过身份或使用未授权账号。

### T4-Workbench-01 VERIFIED · 统一工作台只读聚合、节点、暂停原因、未知指标与未来置灰房间（E1/E2）

在 `cognitive_os/task_core/inspection.py` 新增只读 `workbench_summary(path)`，聚合活动执行节点与租约（`nodes`）、暂停/阻塞原因（`pause_reasons`：`unresolved_tasks`、`waiting_authorization`、`waiting_resource`、`pending_review`）、真实未知态 GPU/成本指标（`metrics`，无实机观测时明确标 `unknown`，不伪造数值）、任务接力摘要（`handoff`：`total_tasks`、`by_state`、`pending_review_ids`、`unresolved_ids`、`slots`）以及符合第 47 项需求的未来能力房间列表（`rooms`，未实现能力显式 `enabled: false`）。在 `cognitive_os/task_core/workspace.py` 将 `workbench` 纳入 `CoreWorkspace.snapshot()`，保留全部既有字段；在 `cognitive_os/task_core/overview.js` 渲染统一工作台只读摘要与置灰未开放房间按钮。新增 `tests/test_t4_workbench.py` 并在 `tests/test_task_overview.mjs` 新增合成 DOM 契约测试。
```sh
node --check cognitive_os/task_core/overview.js && node --test tests/test_task_overview.mjs && node --test tests/*.mjs
python3 -B -m unittest -v tests.test_t4_workbench
python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_task_mcp tests.test_t4_workbench
python3 -B -m tests.probe_task_migration
```
实测结果：语法通过、DOM 专项 3/3（154.63 ms）、Node 全组 411/411（2844.40 ms）、T4 HTTP 专项 1/1（0.308 s）、统一内核全专项 77/77（35.606 s）、迁入准入 7/7（退出 0），均零失败、错误、跳过；`git diff --check` 无输出。未改生产入口、主干、候选、Windows、签名、发布或 CI。

### 本轮安全收尾与全链阻塞清单（T1a → T5）

- **已完成（E1/E2 隔离实测）**：`T1a-Install-Write-01`、`T1a-Install-Write-02`、`T1b` 新空合成实例隔离联合验收与完整回归（含 246 冻结旧回归与 4/4 Linux Chromium 浏览器套件）、`T3-MCP-01` 本机 CLI stdio MCP 服务、`T4-Workbench-01` 统一工作台只读聚合与置灰未来房间。
- **剩余任务真实阻塞（不可伪造或绕过）**：
  1. **T2（外部代理与 3090 GPU）**：本 VM 无 NVIDIA 3090 GPU（无 `nvidia-smi`）、无 `ollama`、无原生 `codex`/`claude`/`agy` 客户端与真实账号额度凭据。
  2. **T3 远端（Secure MCP Tunnel / ChatGPT 自定义 MCP / Dot / Windows）**：缺少真实外部账户资格、组织权限与真实 Windows 主机。
  3. **T4 实机与 T5 真实用途领域接入**：真实 GPU 功耗/吞吐、Mac/iPad/Windows E3 跨设备验收，以及学习/视听/资料领域的真实模型与独立真实样本验收（按 ARCHITECTURE 第 5 节禁止为展示功能假接入）。

### A1 VERIFIED · 全域迁入缺口与 47 项需求代码证据矩阵

从远端 HEAD `48a7db1434f8e5abac1ef8fda92875bbc0e26b58` 核对 `RELEASED` 锁后，按 CAS 认领新锁 `antigravity-a1-a10-20261231-1912-62b64244`（协调提交 `911f22442a63f72fecfc105b0c4cfe1f3ea3b7d4`，blob SHA `635e3f489c6960de54a3115600526f7739928567`）。逐一审查 `cli.py`、`queue.py`、`studio.py`、`studio_server.py`、`remote_access.py`、`model_install_queue.py`、`demand_runtime.py`、`services.py`、`ship.py` 及 `cognitive_os/task_core/` 公开接口，产出代码到 47 项累计需求的实际证据与缺口矩阵 `docs/research/MIGRATION-GAP-MATRIX-A1.md`，明确 A2–A10 可执行缺口与真实硬件/账号 E3 阻塞边界。

### A2 VERIFIED · 统一任务内核生命周期控制贯通 CLI 与 CoreWorkspace

新增 `cognitive_os/task_core/control.py`（`command` / `install_command`），并在 `cognitive_os/cli.py`（`task-control`、`install-task`）与 `cognitive_os/task_core/workspace.py`（`taskControl`、`installTask`）共用同一套实现：覆盖 `events`、`attempt_record`、`result`、`recover`、`confirm_stopped`、`cancel` 以及合成安装 `inspect`、`authorize`、`review`、`set_permission`、`permissions`、`cleanup`、`cancel`。所有入口共享同一任务 ID、唯一 `tasks.sqlite3` 与资源租约，明确拒绝未迁入操作与旧库实例。
```sh
python3 -B -m unittest -v tests.test_a2_unified_lifecycle
python3 -B -m tests.probe_task_migration
```
实测 2/2 通过（3.761 s）、迁入准入 7/7，零失败/错误/跳过；`git diff --check` 无输出。

### A3 VERIFIED · 最薄 Ollama 安装与推理适配层（本地确定 HTTP 协议实测，非实机下载）

复用 `cognitive_os/ollama_adapter.py` 与 `studio_install.py` 的环回约束、摘要 pin 及 `UnconfirmedVersion` / `UnconfirmedModel` / `IncompleteText` 语义，新增 `cognitive_os/task_core/ollama_bridge.py`（`OllamaBridge`、`pull_task`、`infer_task`、`delete_stopped_model`、`engine_busy`）：仅允许 `127.0.0.1`/`localhost`，下载流式进度绑定当前尝试与租约、完成后停在 `review`（不自动接受/授权），流中断/错摘要/残缺响应均转 `unknown` 并保持租约直至显式 `confirm_stopped`；`delete_stopped_model` 仅允许已核实停止的失败/取消尝试。新增 `tests/test_a3_ollama_bridge.py` 以本地确定 `ThreadingHTTPServer` 实测。
```sh
python3 -B -m unittest -v tests.test_a3_ollama_bridge
```
实测 3/3 通过（0.928 s，0 失败/错误/跳过），`git diff --check` 无输出。本环境无真实 Ollama 引擎与 3090 GPU，实机验收步骤将统一纳入 A10 实机交接清单。

### A4 VERIFIED · 多节点协作基础、主体/额度隔离与 ACP stdio 适配器（E1/E2 离线协议与子进程生命周期实测）

新增 `cognitive_os/task_core/nodes.py`（`Principal`、`NodeRegistration`、`NodeRegistry`、`QuotaExhaustedError`、`NodeDriver`、`ACPStdioDriver`）：实现账号/计费主体隔离、滚动额度窗口与预算强制校验（额度耗尽抛 `QuotaExhaustedError` 绝不自动切号；`api_metered` 须双重显式批准）、零凭据复制的子进程隔离环境（仅保留最小系统环境变量）以及 ACP JSON-RPC 2.0 stdio（`initialize` → `session/new` → `session/prompt`）生命周期与崩溃/超时终止回收（转 `unknown` 持租约直至显式 `confirm_stopped`）。新增 `tests/test_a4_nodes_acp.py` 以真实 Python 子进程模拟 ACP 代理验证。
```sh
python3 -B -m unittest -v tests.test_a4_nodes_acp
```
实测 2/2 通过（1.197 s，0 警告/失败/错误/跳过），`git diff --check` 无输出。未调用任何真实付费或外部账号接口。

### A5 VERIFIED · 跨账号中立断点接力包与双模拟节点恢复（E1/E2）

新增 `cognitive_os/task_core/handoff.py`（`build_package`、`verify_package`，Schema `cognitive-os-handoff:1`）：只读汇总版本引用、输入与规范指纹、已完成验收证据、未完成任务池、活动租约、阻塞项、下一步与整包 SHA-256 摘要，不含任何凭据、执行票或私有原文；`verify_package` 对整包摘要及实时 `tasks.sqlite3` 双重 fail-closed 校核。新增 `tests/test_a5_handoff.py` 验证双模拟节点（`acct_a`/`node_a` 与 `acct_b`/`node_b`）先后接续、中途中止无末条回复、额度耗尽绝不自动切号、证据篡改（含重算整包摘要伪造）拒绝、显式核实停止后重授权与并发竞态单胜者恢复。
```sh
python3 -B -m unittest -v tests.test_a5_handoff
```
实测 1/1 通过（0.595 s，0 失败/错误/跳过），`git diff --check` 无输出。

### A6 VERIFIED · MCP 协议兼容升级、有界事件/回执/接力与隧道安全契约（E1/E2）

升级 `cognitive_os/task_core/mcp_server.py`（v2）：支持官方 MCP 协议版本协商（`2024-11-05` / `2025-03-26`）、`resources/list`、`prompts/list`、`structuredContent` 及可选 `bind_fastmcp()`（宿主安装官方 `mcp` SDK 时可直接挂载）；新增有界只读工具 `task_core_events`（含 `unknown`/`cancel_requested`）、`task_core_receipt`（拒绝已撤销/未知态）、`task_core_handoff`（零凭据接力包）与 `task_core_list_jobs(limit)` 截断标记；新增 `tunnel_readiness_check` 强制环回绑定、默认只读与禁明文凭据。扩充 `tests/test_task_mcp.py` 经真实 CLI 子进程 stdio 实测。
```sh
python3 -B -m unittest -v tests.test_task_mcp
```
实测 4/4 通过（1.881 s，0 失败/错误/跳过），`git diff --check` 无输出。未对公网开放、未绕过授权。

### A7 VERIFIED · 统一工作台多状态交互升级与真实 Chromium 多视口验收（Linux E2，非真实跨设备 E3）

升级 `cognitive_os/task_core/overview.js`：统一工作台面板新增执行节点/CPU 槽位、成果库（已验收/待验收计数）、暂停原因、显式未知 GPU/成本指标、空态卡片、全状态明确下一步操作提示（`waiting_authorization` / `queued` / `waiting_resource` / `running` / `unknown` / `cancel_requested` / `review` / `accepted` / `failed` / `cancelled` / 重连失效）以及置灰未来能力房间（含对话入口与外部代理/模型安装/视听学习）。新增 `tests_browser/task_core_workbench.py` 以本机真实 `/usr/bin/google-chrome`（Playwright）实测桌面（1280×800）、平板（820×1180）、窄屏（390×844）无横向溢出、空态、置灰未来房间、完整点击闭环（提交 → 核对 → 授权 → 执行 → 独立核算验收 → 成果库计数更新）与会话失效重连提示。
```sh
node --check cognitive_os/task_core/overview.js && node --test tests/test_task_overview.mjs
PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome python3 -m tests_browser.task_core_workbench
```
实测：语法通过、DOM 契约 3/3（183.36 ms）、真实 Chromium 多视口验收通过（`TASK_CORE_WORKBENCH_BROWSER_OK`），`git diff --check` 无输出。明确标注：仅 Linux Chromium 视口验收，不替代真实 Windows/Mac/iPad E3 跨设备验收。

### A8 VERIFIED · 独立临时实例可更新、可恢复与故障注入验证（E1/E2）

新增 `tests/test_a8_update_recovery_faults.py` 覆盖 4 类核心故障注入（均在独立临时目录，无真实签名发布与实机切换）：
1. 真实子进程 `os._exit(73)` 崩溃 → 冷启动重开 `recover` 转 `unknown` 持租约 → `ship_update.update_hold == "unresolved_tasks"` → 未知态冷备/还原保留未知与租约 → 显式 `confirm_stopped` 释放租约并解除升级阻止。
2. 恢复失败与版本一致性故障：错锚点摘要拒绝还原且不产生坏目录、篡改 `index.json` 拒绝还原、未来 schema `user_version=999` 与混库（注入 `jobs.sqlite3`）均触发 `instance_archive.build` 拒绝与 `ship_update.update_hold == "state_unavailable"`。
3. 失败安装残留文件清理：`cleanup_attempt` 仅删除失败尝试残留，随后冷备/还原与 `unresolved == False` 核验通过。
```sh
python3 -B -m unittest -v tests.test_a8_update_recovery_faults
python3 -B -m unittest tests.test_instance_archive tests.test_ship_studio_hold
```
实测：A8 专项 3/3（1.119 s）、冷备与升级保护既有套件 17/17（9.266 s），均零失败/错误/跳过；`git diff --check` 无输出。保留原签名信任链，未创建新发布。

### A9 VERIFIED · 盘活既有研究资产（隔离文档解析领域接入 `task_core`，E1/E2）

审查既有实验与领域资产后，选定已具备独立 `-I` 隔离工作进程与资源上限的 `cognitive_os/file_parsers.py`（零第三方依赖格式 `txt`/`md`/`csv`），新增 `cognitive_os/task_core/document_domain.py` 桥接至 `Core` 独立 CPU 槽（`cpu.digest.v1`、`isolated_document_extract_v1`），强制显式授权、源码 pin 校验、独立单元数复核与拒绝未认证格式（`pdf`/`docx`/`xlsx`/`exe`）。新增 `tests/test_a9_research_domain.py` 以仓库公开非敏感样本 `docs/architecture.md` 与确定 CSV 样本对照直接 `file_parsers.worker_extract` 复验结果完全一致。未将未验证的学习、视听或实验报告冒充产品能力。
```sh
python3 -B -m unittest -v tests.test_a9_research_domain
```
实测 2/2 通过（0.910 s，0 失败/错误/跳过），`git diff --check` 无输出。

### A10 VERIFIED · 终态全量复验与 Windows / RTX 3090 实机交接手册（E1/E2 完结，E3 待实机）

产出分权限、分风险的实机交接手册 `docs/research/E3-WINDOWS-3090-HANDOFF-A10.md`（覆盖八条日常产品路径与 47 项累计需求的 E1/E2 vs E3 边界，以及四档 Windows + RTX 3090 实机验收任务链与证据标准）。在最终代码树上完整重跑全部自动化与真实浏览器验收：
```sh
python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_task_mcp tests.test_t4_workbench tests.test_a2_unified_lifecycle tests.test_a3_ollama_bridge tests.test_a4_nodes_acp tests.test_a5_handoff tests.test_a8_update_recovery_faults tests.test_a9_research_domain
python3 -B -m tests.probe_task_migration
node --check cognitive_os/task_core/overview.js && node --test tests/*.mjs
PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome bash -c 'for n in unified_workspace connection_recovery download_queue_interaction unified_chat task_core_workbench; do python3 -m "tests_browser.$n" || exit 1; done'
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_queue tests.test_studio tests.test_worker tests.test_demand_routing tests.test_ship_studio_hold tests.test_studio_recovery tests.test_studio_personal_models tests.test_instance_archive
```
实测结果：
- 统一内核及 A2–A9 全专项：**91/91** 通过（49.851 s，0 失败/错误/跳过）
- 迁入准入探针：**7/7** 通过（退出 0）
- Node JS 全组：**411/411** 通过（2696.85 ms，0 失败/取消/跳过）
- Linux 本机真实 Chromium 浏览器套件：**5/5** 通过（`UNIFIED_WORKSPACE_BROWSER_OK`、`CONNECTION_RECOVERY_BROWSER_OK`、`DOWNLOAD_QUEUE_INTERACTION_BROWSER_OK`、`UNIFIED_CHAT_BROWSER_OK`、`TASK_CORE_WORKBENCH_BROWSER_OK`）
- 冻结旧基线回归：**246 项**（245 通过、1 跳过即 Windows 专属控制台用例，227.902 s，0 失败/错误）

未改生产入口、`main`、候选分支 `work/oss-adoption-20261220`、签名发布、Windows 实例或新增 CI。

### B1+B2 VERIFIED · 模型中心可操作流程与真实 Chromium 五模型连续登记（Linux E2）

按 CAS 认领 V3 阶段 B/C 写锁 `antigravity-v3-bc-20261231-1936-62b64244`（协调提交 `00033f9f330d6352e143ad0ea9bd161ac185b745`）。在 `cognitive_os/task_core/installation.py` 新增固定五模型合成目录（`SYNTHETIC_CATALOG`、`catalog_manifest`、`catalog_status`、`submit_catalog`，拒绝重复活动/已验收登记），经 `control.py`（`catalog`、`submit_catalog`）与 `inspection.py`（`model_install` 房间随工作流启用状态联动）接入 `overview.js` 模型中心面板（登记排队、显式授权、独立验收、许可开关、撤销排队、失败残留清理）。新增 `tests_browser/b2_model_center_queue.py` 在本机真实 Chromium 验证五模型连续登记、去重防护、显式授权与撤销，且仅存在唯一 `tasks.sqlite3`。
```sh
node --check cognitive_os/task_core/overview.js && node --test tests/test_task_overview.mjs
python3 -B -m unittest tests.test_t4_workbench tests.test_task_install_writes
PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome python3 -m tests_browser.b2_model_center_queue
```
实测：DOM 3/3（186.77 ms）、Python 13/13（7.031 s）、真实 Chromium 五模型连续登记通过（`B2_MODEL_CENTER_BROWSER_OK`），`git diff --check` 无输出。

### B3 VERIFIED · 统一内核 AI 对话后端与可交互界面（E1/E2）

新增 `cognitive_os/task_core/dialogue.py`（`isolated_dialogue_v1`、`gpu.text.v1`）：仅从 `installation.permissions` 核验的已许可本机模型中选择（支持手选 `manual` 与规则优先 `auto`，拒绝未许可模型），每轮对话作为 `tasks.sqlite3` 正式任务经 `parent_task` 串联连续会话，支持显式授权、可插拔执行器（实机接 `OllamaBridge`，E1/E2 用确定测试回调）、独立复核采纳、撤销保留历史与零旧库隔离；已接入 `CoreWorkspace`（`dialogueTask`）、`inspection.py`（`dialogue` 房间状态）与 `overview.js`（可输入与发送的对话面板）。
```sh
node --check cognitive_os/task_core/overview.js && node --test tests/test_task_overview.mjs
python3 -B -m unittest -v tests.test_b3_dialogue
```
实测：DOM 3/3（182.33 ms）、B3 专项 1/1（0.978 s，0 失败/错误/跳过），`git diff --check` 无输出。

### B4 VERIFIED · 资料与成果三条留存路径、检索、获准清场与冷备（E1/E2）

升级 `cognitive_os/task_core/document_domain.py` 并经 `documentTask` 接入 `CoreWorkspace`：显式区分三条留存路径（`long_term` 长期资料、`temporary_study` 临时学习、`pure_delegation` 纯委派），保留来源标签与版本；新增仅检索已验收单元的 `search` 与仅允许 `temporary_study` 已验收任务显式执行的 `clear_originals`（删除原始输入并固化抽象经验记录，拒绝清除 `long_term` 原件）。新增 `tests/test_b4_documents_assets.py` 经真实 Studio 环回 HTTP 与 `instance_archive.build` 冷备/还原验证。
```sh
python3 -B -m unittest -v tests.test_b4_documents_assets tests.test_a9_research_domain
```
实测 3/3 通过（2.319 s，0 失败/错误/跳过），`git diff --check` 无输出。

### B5+B6+B7 VERIFIED · 多节点接力 API、本机引擎实况核查与工作台/MCP 共用性能驾驶舱（E1/E2）

- **B5**：在 `CoreWorkspace` 接入 `handoffAction`（`build` / `verify` 中立跨账号交接包），供工作台直接生成与核验断点包。
- **B6 阻塞事实**：本 Linux VM 无 `ollama` 二进制与 NVIDIA GPU（已实查），不伪造实机下载或 GPU 推理；已保留 A3 `OllamaBridge` 环回协议适配与 A10 实机验收步骤。
- **B7**：新增 `cognitive_os/task_core/telemetry.py`（Schema `cognitive-os-telemetry:1`），经 `CoreWorkspace`（`performanceQuery`）与 `mcp_server.py`（`task_core_performance`）共用同一版本化只读查询接口，准确输出真实任务运行耗时、槽位与活动租约，并严格区分 `observed` 与 `unknown`（无 `performance.sqlite3` 观测时不伪造 GPU/功耗/成本数值）。
```sh
python3 -B -m unittest -v tests.test_b5_b7_telemetry_collab tests.test_task_mcp
```
实测 5/5 通过（2.348 s，0 失败/错误/跳过），工作台 HTTP 与 MCP stdio 返回逐字段完全一致；`git diff --check` 无输出。

### B8 VERIFIED · 真实 Chromium 多视口端到端闭环（模型中心 → 验收许可 → AI 对话 → 重连，Linux E2）

新增 `tests_browser/b8_eight_journeys.py`，在全新隔离实例同时启用固定 CPU、模型中心与 AI 对话工作流，以本机真实 `/usr/bin/google-chrome`（Playwright）验证桌面（1280×800）、平板（820×1180）、窄屏（390×844）无横向溢出、置灰未来房间、无许可提示、经页面完成安装独立验收与显式授予许可、随后解锁对话输入框并完成登记 → 显式授权 → 撤销轮次及会话失效重连提示，全程唯一 `tasks.sqlite3` 无旧库。
```sh
PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome python3 -m tests_browser.b8_eight_journeys
```
实测通过（`B8_EIGHT_JOURNEYS_BROWSER_OK`），`git diff --check` 无输出。仅 Linux Chromium 视口闭环，不替代真实 Windows/Mac/iPad E3。

### Phase C（C2 + C7/C9）与 V3 终态全量验收 VERIFIED（E1/E2 完结，E3 待实机）

- **C2 持久化工作流 DAG**：新增 `cognitive_os/task_core/workflow_dag.py`（`dag_snapshot`、`runnable_queue`、`cancel_cascade`），复用唯一 `tasks.sqlite3` 实现依赖门控、优先级/截止时间排序与取消向下游传递（保留已 `accepted` 成果，不另建调度器）。
- **C7/C9 认知资产核心与可验证学习边界**：新增 `cognitive_os/task_core/cognition.py`（`cognition-v1/` 独立持久化，可跨模型/冷备迁移），严格区分 `raw_evidence`、`fact`、`interpretation`、`opinion`、`abstract_experience` 五层（晋升 `fact`/`abstract_experience` 须显式 `confirmed=True`），支持已验收任务回执溯源校验、显式冲突标记（`conflicting`）、版本修订（`supersedes`）与不删历史的撤回/退出（`retracted`/`retired`）。
- **终态全量复验**：
```sh
python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_task_mcp tests.test_t4_workbench tests.test_a2_unified_lifecycle tests.test_a3_ollama_bridge tests.test_a4_nodes_acp tests.test_a5_handoff tests.test_a8_update_recovery_faults tests.test_a9_research_domain tests.test_b3_dialogue tests.test_b4_documents_assets tests.test_b5_b7_telemetry_collab tests.test_c2_c7_c9_workflow_cognition
python3 -B -m tests.probe_task_migration
node --check cognitive_os/task_core/overview.js && node --test tests/*.mjs
PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome bash -c 'for n in unified_workspace connection_recovery download_queue_interaction unified_chat task_core_workbench b2_model_center_queue b8_eight_journeys; do python3 -m "tests_browser.$n" || exit 1; done'
```
实测结果：
- 统一内核及 A/B/C 全专项：**96/96** 通过（53.044 s，0 失败/错误/跳过）
- 迁入准入探针：**7/7** 通过（退出 0）
- Node JS 全组：**411/411** 通过（2882.62 ms，0 失败/取消/跳过）
- Linux 本机真实 Chromium 浏览器套件：**7/7** 通过（`unified_workspace`、`connection_recovery`、`download_queue_interaction`、`unified_chat`、`task_core_workbench`、`b2_model_center_queue`、`b8_eight_journeys`）

未改生产入口、`main`、候选分支 `work/oss-adoption-20261220`、签名发布、Windows 实例或新增 CI。

### V4-00 VERIFIED · 干净恢复和实际路径审计

全新浅克隆 6ba300720bdc8248bee6fcbec785806b7cb7e0b3，父 f0f536df371202564287614b62686be93f4d52b3，树 c9aba0fa3315cb9134c771ac0a49abeaaaec541d。上述 V3 末尾四条命令，Python 96/96（14.905 s），探针 7/7，JS 411/411（1653.632498 ms），Chromium 7/7，均无失败或跳过。仅浏览器路径改为仓库外 @sparticuz/chromium@133.0.0 解压的 Linux Chromium 133.0.6943.0。前后 git status --porcelain 空。写锁认领 aa6c1ef7f270f8b50835dc440be8cb77f430d5c9，实时锁为准。核过 PR #6 草稿及原候选、47 项与八条路径。

V3 完结仅指测试集。tests_browser/b8_eight_journeys.py 从后端预置安装，页面对话仅到授权撤销。dialogue.command 和 control.install_command 均无执行入口，不能切换生产。无真实 GPU、Ollama 或设备证据。

### V4-06a VERIFIED · 合成模型许可与回复

`python3 -B -m unittest tests.test_b3_dialogue tests.test_task_install_writes tests.test_t1b_isolated_verification` 20/20（2.416 s），失败、错误、跳过 0。git diff --check 通过。每次许可写入用独立代次与原事件摘要约束，防旧文件回放和撤销重授复活。登记、授权、派发、回执与采纳复查。运行中失效保留两项租约和未知结果，允许拒绝过时回复。tests/test_b3_dialogue.py 新增四例，含写盘中断及 UTF-8 长度。旧许可历史可读，未带代次须明确撤销再授并新建轮次，不能沿用未验旧授权。若写盘中断，许可读取拒绝，需核实原件后由可信宿主重新显式撤销。

### V4-06b VERIFIED · Studio HTTP 受控执行

`python3 -B -m unittest tests.test_b3_dialogue tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_v4_dialogue tests.test_a3_ollama_bridge` 27/27（2.744 s），失败、错误、跳过 0。git diff --check 通过。测试 tests/test_v4_dialogue.py 通过 ship.workspaces 与两个真实 HTTP 服务验证，第二次请求携带同线程、同模型、同许可、已接受的完整问答，最多八轮、64 KiB 内容。上下文摘要随回复保存。客户端不得指定引擎、角色、路径或消息列表。宿主默认关闭，显式挂接的环回桥在 /api/chat 前后核对 /api/tags，错版、途中换版或残缺返回均拒绝产物和重放，保守保留租约，需人工核实停止。测试用合成模型清单摘要和本地协议服务，非真实推理，不能把合成许可转用于真实模型。

### V4-06c VERIFIED · 对话页面 E2

使用上列 Chromium，设置 STUDIO_CHROMIUM_EXECUTABLE 指向本机浏览器绝对路径，PYTHONDONTWRITEBYTECODE=1。 `python3 -m tests_browser.v4_dialogue`、`python3 -m tests_browser.b8_eight_journeys` 均通过，2/2。Node 全组初跑 410/411，动态控件误用固定 HTML 查询，改为在已渲染的行中定位，原测试未改。`node --check cognitive_os/task_core/overview.js && node --test tests/*.mjs` 复验 411/411（2412.710167 ms）无失败或跳过。键盘测试改用 :focus 等待，保持 CSP，采纳后等状态入库再刷新。

真实浏览器经本机协议夹具，授权、显式执行、显示摘要、重载后采纳、键盘引用追问、拒绝、新轮次不携带旧内容、异常返回保留租约，320/390/810/1280 宽度。草稿仅页面内刷新保留，关闭或整页重载未保存的草稿仍会丢失。未连接宿主时无执行操作。

### V4-03a VERIFIED · 合成队列与并发

`python3 -B -m unittest tests.test_v4_queue tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_b3_dialogue tests.test_v4_dialogue tests.test_task_core` 50/50，4.004 s，0 失败、错误、跳过。git diff --check 通过。tests/test_v4_queue.py 六方同时登记同型号，相同请求只返回一个编号，不同请求仅一个成功。CLI 子进程 install-task 的 run_catalog 只收已明确授权且顺序一致的最多五项快照，每次领取在同一写事务核对授权代次。按登记顺序串行执行固定微小合成文件复制和校验，重开验证每项字节及待验收状态。无自动许可，取消、重复、额外主机参数均拒绝。无网络、真实模型或常驻后台执行。

### V4-05a VERIFIED · 先验证整批再清理

`python3 -B -m unittest tests.test_v4_queue tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_b3_dialogue tests.test_v4_dialogue tests.test_a3_ollama_bridge` 31/31（2.784 s），失败、错误、跳过 0，git diff --check 通过。目录内新增旁档、同长替换末项时拒绝整批清理，首项保留。仅允许当前清单可核验的独立原件，删除前复查身份。原 A3 用停止证据即可删除任意名称的风险已收紧，默认禁止引擎删除，需受信宿主对本次尝试独占存储、核对原申请、节点、停止证据、版本与忙状态。仅在 A3 假服务验证正反例，无真实删除。缺真实独占存储证明与删除后复核，不提供此操作入口。

### V4-03b VERIFIED · 五项完整合成 UI 验收

使用上列 Chromium，设置 STUDIO_CHROMIUM_EXECUTABLE 指向本机浏览器绝对路径，PYTHONDONTWRITEBYTECODE=1。 `for n in v4_catalog b2_model_center_queue b8_eight_journeys v4_dialogue; do python3 -m "tests_browser.$n" || exit 1; done` 4/4 通过。06c 的 Node 命令 411/411（1770.922473 ms），0 失败或跳过。git diff --check 通过。v4_catalog 无后端预置申请，在页面逆序登记五个型号，反向逐一授权，重载后按登记顺序执行，逐项显示最近校验字节、验收与单独许可，重开后撤销一项。数据库核实五次尝试、五次审查、无残留租约及旧账本。仅本地合成文件，未验真实下载、引擎共享和后台长任务。

### V4-37a VERIFIED · 临时清场和冷备边界

`python3 -B -m unittest tests.test_v4_clearance tests.test_a9_research_domain tests.test_b4_documents_assets tests.test_task_migration tests.test_a8_update_recovery_faults` 最终 34/34（5.012 s），无失败、错误、跳过。初测 33/34 暴露升级保护读取了受限字段，已改为仅核对任务编号、尝试和文件存在性，原禁止读取载荷测试未放宽。git diff --check 通过。

tests/test_v4_clearance.py 实测原始输入及提取全文均移除，新冷备逐文件无测试原文，旧请求重投不能恢复文件，保留摘要和经确认的抽象记录。删除中断或旧 B4 仅清输入时，屏蔽原文检索，阻止备份和升级，需再次显式确认同一记录。相同内容独立任务互不删除，纯代办不进资产搜索。此处为当前实例的逻辑清场，不覆盖历史备份、底层介质、其他任务、本人填写的摘要。旧记录缺证或共享时须单独核实，不自动处理。

### V4-09a VERIFIED · 资料引用回查

`python3 -B -m unittest tests.test_v4_clearance tests.test_a9_research_domain tests.test_b4_documents_assets tests.test_task_migration tests.test_a8_update_recovery_faults tests.test_v4_sources` 36/36（6.158 s），无失败、错误、跳过，git diff --check 通过。tests/test_v4_sources.py 用独立 UTF-8 BOM、CRLF、空行、带逗号换行的 CSV、同来源冲突版本验证。命中项按任务、输入摘要、产物摘要、条目索引回到重读的原件行或 CSV 逻辑记录，并计算原始字节摘要。错配、角色字段、篡改和已清场引用拒绝。不自动判断哪一版本是真实事实。

### V4-09b VERIFIED · 本机资料与引用入口 E2

使用上列 Chromium，设置 STUDIO_CHROMIUM_EXECUTABLE 指向本机浏览器绝对路径，PYTHONDONTWRITEBYTECODE=1。 `for n in v4_documents v4_dialogue v4_catalog task_core_workbench; do python3 -m "tests_browser.$n" || exit 1; done` 4/4。`python3 -B -m unittest tests.test_t4_workbench tests.test_task_migration` 25/25（3.371 s）。06c Node 命令 411/411（2046.395847 ms）。均无失败、错误或跳过，git diff --check 通过。

仅显式开启 isolated_document_extract_v1 的隔离实例。tests_browser/v4_documents.py 经实际文件输入、工作台、子进程解析、错条数拒绝、显式收录、重载检索、原件摘要、确认清场及外部原文件不变。四宽度无整页横向滚动。只限可信 UTF-8 TXT/MD/CSV ≤256 KiB；未开放 PDF、任意路径或外传。导航按钮可跳转到启用的工作区。

### V4-32a VERIFIED · 来源绑定的所有者记录

`python3 -B -m unittest tests.test_v4_clearance tests.test_a9_research_domain tests.test_b4_documents_assets tests.test_task_migration tests.test_a8_update_recovery_faults tests.test_v4_sources tests.test_v4_notes tests.test_c2_c7_c9_workflow_cognition` 41/41（7.260 s），0 失败、错误、跳过。git diff --check 通过。仅本机 sourceNote 受理长期资料真实命中，要求明确确认类型与内容，绑定原文摘要、版本、位置和任务回执。拒绝远程角色、临时资料和未确认晋升。并发状态修改按旧摘要核对，仅一次成功。保留变更理由与旧摘要，撤回后拒绝恢复为有效。冷备核对记录身份、版本、来源及引用，篡改时停止。语义判断仍归所有者，未证明知识本身为真。

### V4-40a VERIFIED · 来源到解释再到撤回

使用上列 Chromium，设置 STUDIO_CHROMIUM_EXECUTABLE 指向本机浏览器绝对路径，PYTHONDONTWRITEBYTECODE=1。 `python3 -m tests_browser.v4_documents` 1/1 通过，06c 的 Node 命令 411/411（2672.195634 ms），无失败、错误或跳过。git diff --check 通过。从长期原件命中并回查后才出现记录选项，默认解释，未勾选不写入。实际在 390 宽度保存解释、重载核对原件、说明理由并撤回、再次重载核对不可重新激活。原文与个人解释分开显示，未自动把提取结果当事实。临时路径不显示长期记录按钮。

### V4-51a VERIFIED · 对话冷备核验

`python3 -B -m unittest tests.test_b3_dialogue tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_v4_dialogue tests.test_a3_ollama_bridge tests.test_task_migration` 52/52（7.037 s），0 失败、错误、跳过。git diff --check 通过。停服后从两轮对话构建冷备并还原，第二轮问题损坏或已采纳首轮回复缺失均阻止备份，未生成残缺副本。冷备复算已有上下文摘要，拒绝身份和父依赖不一致。明确引用的上一轮超出预算时拒绝静默省略。

### V4-R1 VERIFIED · 远端独立检出，全量指本节命令

`git clone --depth 16 --single-branch -b dev/unified-task-core-20270101-t0b https://github.com/chenzihuan67/cognitive-os.git v4-r1` 后在新目录确认 HEAD 2639ac153f878743a0a4ff1b62aa17c091536eff，父 d56d86755a8ed1d8ee36543e55e6a2d3f60bbae0，树 1770c31d85e3317dbbd6464c2e1d5808e3f717c7。git status --porcelain 测前和测后为空。相对 6ba300720bdc8248bee6fcbec785806b7cb7e0b3，git diff --check 通过，git diff --stat 为 24 文件、+1970/-174，含接力文件。Linux Chromium 133 同 V4-00，按环境替换下列可执行文件路径。

```sh
python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_task_mcp tests.test_t4_workbench tests.test_a2_unified_lifecycle tests.test_a3_ollama_bridge tests.test_a4_nodes_acp tests.test_a5_handoff tests.test_a8_update_recovery_faults tests.test_a9_research_domain tests.test_b3_dialogue tests.test_b4_documents_assets tests.test_b5_b7_telemetry_collab tests.test_c2_c7_c9_workflow_cognition tests.test_v4_dialogue tests.test_v4_queue tests.test_v4_clearance tests.test_v4_sources tests.test_v4_notes
python3 -B -m tests.probe_task_migration
node --check cognitive_os/task_core/overview.js && node --test tests/*.mjs
for n in unified_workspace connection_recovery download_queue_interaction unified_chat task_core_workbench b2_model_center_queue b8_eight_journeys v4_catalog v4_dialogue v4_documents; do PYTHONDONTWRITEBYTECODE=1 STUDIO_CHROMIUM_EXECUTABLE="$(realpath ../v4-browser/chrome)" python3 -m tests_browser.$n || exit 1; done
PYTHONDONTWRITEBYTECODE=1 python -m unittest tests.test_queue tests.test_studio tests.test_worker tests.test_demand_routing tests.test_ship_studio_hold tests.test_studio_recovery tests.test_studio_personal_models tests.test_instance_archive
```

按序通过 Python 118/118（18.888 s）、探针 7/7、Node 411/411（1888.28374 ms）、真实 Chromium 10/10、冻结 Python 246/246（82.851 s）。失败、错误、跳过均为零。与单项复验有重叠，不累计。见 [R1 逐项证据和仍缺条件](docs/research/V4-R1-47.md)，已核 47 个 ID 唯一连续、8 条路径和引用测试文件存在，不等于全部需求通过。无实机 E3、真实账号、下载、发布、签名或生产切换。

### V4-41a VERIFIED · 设备采样、任务归因

旧 B7 路径 performance.sqlite3 与既有采集器实际写出的 performance-v1.sqlite3 不符，工作台摘要也始终显示未知。现复用真实 v1 采样库、指标白名单和有效时间窗，区分最近探针与有界历史。失败、过期、未来时间、缺失或异常库不冒充当前值；同秒替换、0 值、多卡不折算为任务指标，费用未知。查询不启动探测器。
`python3 -B -m unittest tests.test_v4_telemetry tests.test_performance tests.test_b5_b7_telemetry_collab tests.test_t4_workbench tests.test_task_mcp` 16/16（1.641 s），06c Node 411/411（1955.435314 ms），V4-00 环境 `python3 -m tests_browser.task_core_workbench` 1/1，0 失败或跳过。git diff --check 通过。实际 Performance 文件和合成探针，Chromium 核对 0%、13.5 W 到失败未知，stdio MCP 核对多设备与工作台一致。未测真实设备，未默认启动新采集器。

### V4-13a VERIFIED · 父依赖与撤销事务

`python3 -B -m unittest tests.test_v4_workflow tests.test_task_core tests.test_c2_c7_c9_workflow_cognition tests.test_task_writes tests.test_v4_dialogue` 44/44（6.200 s），0 失败、错误、跳过，git diff --check 通过。仅指定 parent 的子任务也必须等待原件验收，失败原因可查，明确重授权成功后才放行。队列排除授权比任务早过期的情形。菱形依赖在同一写事务撤销，半途注入异常无部分撤销，拒绝错误角色及撤销后的新子项。排序是就绪建议，未保证任意负载下无饥饿。

### V4-26a VERIFIED · 官方 Python MCP 客户端离线互操作

已安装 requirements-oss-lab.txt 对应 mcp 1.29.0。`python3 -B -m unittest tests.test_v4_mcp_client tests.test_task_mcp tests.test_a2_unified_lifecycle tests.test_b5_b7_telemetry_collab` 初跑 7 通过、2 错误，发现协议已声明 cursor 但调用端仍拒绝，修复后 9/9（3.381 s），无失败、错误、跳过，git diff --check 通过。官方 ClientSession 启动真实 stdio 子进程，默认只读及显式允许 CPU 提交两种模式，提交仍待所有者授权。与工作台同一任务比对全部 66 个事件、尝试、回执及结果摘要，纠正旧接口误把纳秒时间当尝试号并截断至前 50 条的问题。默认读最近记录，显式 cursor=0 从头分页，纳秒字符串保精度。未验证实际账号、隧道、桌面应用或所有 SDK 实现。

### V4-02a VERIFIED · CPU 项目结项边界

`python3 -B -m unittest tests.test_v4_projects tests.test_task_writes tests.test_task_core tests.test_task_migration tests.test_task_mcp` 65/65（10.503 s），0 失败、错误、跳过。git diff --check 通过。复用 workflows、tasks、events 和现有产物。仅本机已启用差值能力。项目编号明确绑定任务，默认范围、错误项目、远程分发不得读项目原件。结项与新增提交竞争时只能一项生效；过期项目快照、未完成、未验收、未知、待停止、原件篡改均拒绝。验收后保持只读回查，冷备验证关闭记录。仅验证此领域和单一所有者，未实现多角色项目协作。

### V4-02b VERIFIED · 页面项目与结果下载

使用上列 Chromium，设置 STUDIO_CHROMIUM_EXECUTABLE 指向本机浏览器绝对路径，PYTHONDONTWRITEBYTECODE=1。 `for n in v4_projects task_core_workbench b8_eight_journeys; do python3 -m "tests_browser.$n" || exit 1; done` 3/3，02a Python 65/65（10.174 s），`node --test tests/*.mjs` 411/411（1838.59519 ms），0 失败、错误或跳过。git diff --check 通过。Chromium 390 宽度新建计算项目，显式授权执行 80−33、核算 47 并结项。新项目不显示另一项目计算，重载后由全局打开原项目，下载实际 JSON 并核对结果摘要和同一回执。仅本机计算项目，资料、模型与对话是独立空间，未把整个工作台宣称为项目隔离。

### V4-04a VERIFIED · 安装多层流量

`python3 -B -m unittest tests.test_a3_ollama_bridge tests.test_task_migration tests.test_v4_queue tests.test_task_install_writes` 45/45（5.007 s），0 失败、错误、跳过，git diff --check 通过。A3 本机协议夹具，复用 studio_install.descriptors，仅在清单摘要和宿主预期总大小核实后按层去重、保留已报告的最高完成字节。测试重复层、乱序、180 再 20 字节、无清单只能报告阶段、错大小和错摘要派发前拒绝。200/200 后在成功消息前断线，重开仍 unknown 且持租约，未重复请求。不表示实际 Ollama 下载或真实速率。

### V4-23a VERIFIED · 产品接力包快照

`python3 -B -m unittest tests.test_v4_handoff tests.test_a5_handoff tests.test_b5_b7_telemetry_collab tests.test_task_mcp tests.test_v4_mcp_client` 10/10（1.756 s），0 失败、错误、跳过，git diff --check 通过。Studio 工作区从同一只读事务重建完整投影，拒绝重算摘要后漏项、重复、隐藏租约、错版、授权或任务池变化。产品包 :2，旧 :1 必须从原 tasks.sqlite3 重建，不改库。expected_revision 需要调用方独立取得，缺省 revision_verified=false，未核验远端 Git；自由文本不可信，校验不授执行权。与本 Markdown 工程接力分离。

### V4-17a VERIFIED · 节点准入与预算

`python3 -B -m unittest tests.test_v4_nodes tests.test_a4_nodes_acp tests.test_a5_handoff tests.test_task_core tests.test_v4_workflow tests.test_v4_handoff` 35/35（1.343 s），0 失败、错误、跳过，git diff --check 通过。注册能力和每节点并发上限在 Core.claim 事务内核验，重启后未确认停止仍占容量。单个注册表内两节点竞争最后一个预算单位仅一次派发，重放、错输入和未领取不扣，跨协议误用拒绝。主机预算单位仅注册表生命周期内有效，实际费用未知，不能据此开启真实计费或跨进程预算续跑。

### V4-19a VERIFIED · ACP v1 文本子集

`python3 -B -m unittest tests.test_v4_nodes tests.test_a4_nodes_acp tests.test_a5_handoff tests.test_task_core tests.test_v4_workflow tests.test_v4_handoff tests.test_v4_acp` 41/41（1.579 s），0 失败、错误、跳过，git diff --check 通过。按 [初始化](https://agentclientprotocol.com/protocol/v1/initialization)、[建会话](https://agentclientprotocol.com/protocol/v1/session-setup)、[轮次](https://agentclientprotocol.com/protocol/v1/prompt-turn) 校正 A4/A5 的会话夹具。实际合成 stdio 子进程按步握手、对端发 sessionId、空临时 cwd、无 MCP 转授、重验授权、逐块收文本，拒绝错版、串会话、重复结束和非零退出。所有者取消后发 session/cancel，仍须核实停止才释放。临时目录不提供系统沙箱，argv 只准可信宿主选择，本阶段仅运行合成测试。同步调用，限文本子集，未验证 Antigravity 实机和真实计费。

### V4-34a VERIFIED · 别名检索对照和反例

`python3 -B -m unittest tests.test_v4_retrieval tests.test_v4_notes tests.test_v4_sources tests.test_b4_documents_assets tests.test_c2_c7_c9_workflow_cognition tests.test_butler_lesson_evidence` 23/23（3.722 s），0 失败、错误、跳过，git diff --check 通过。含独立复验旧 Butler lesson_evidence，移入不同任务、反例、可撤回和不自动应用原则，不引入 Butler 账本。先从已验收长期文本同一行登记本人解释“信息检索 / IR”，再建三个合成长期任务和两个排除样本。固定人工相关性标签下，基准查全 1/2、查准 1/1；扩展查全 2/2、查准 2/3，误中红外光谱。暂存与代办均排除，原查询不变，冷备校验通过，撤回后新旧版本均拒绝复用。仅本机显式词面检索，未训练模型，不支持泛化结论。

### V4-40b VERIFIED · 资料检索对照入口

`python3 -m tests_browser.v4_documents` 1/1（沿用 R1 Chromium 环境）及 34a 同命令 23/23（2.040 s），0 失败、错误、跳过，git diff --check、node --check cognitive_os/task_core/overview.js 通过。真实文件选择器登记同一行的两个词和解释；另导入三行文本，重载后手动对照原词 1 条、别名新增 2 条。回查红外误中原件摘要，320、390、810、1280 宽度无横向溢出，撤回重开保留理由且不可再对照。只覆盖长期 TXT/MD 的词面建议，未进行模型学习或自动注入。

### V4-R2 VERIFIED · 已测子集，整体 WIP，已停止开发

交接时最后代码提交 [9d80453e9fb260cf3906332d68dd55889a86cd6c](https://github.com/chenzihuan67/cognitive-os/commit/9d80453e9fb260cf3906332d68dd55889a86cd6c)，父 06a21d33ba27503e2c726609b2efda9f1d5223bb，tree 034386b66c26633e9968da5ea0faf1b7c458007d。本次仅更新 HANDOFF 与任务池。以独立分支实际 HEAD 为交接提交，锁释放后对照 experimentHead。无待推送实现，无需旧会话。保留 [47 项分级](docs/research/V4-R1-47.md) 和全部旧要求。

从远端新目录 git clone --depth 50 --single-branch -b dev/unified-task-core-20270101-t0b，检出干净。相对 6ba300720bdc8248bee6fcbec785806b7cb7e0b3 共 25 笔、44 文件、+3687 −427，git diff --check 通过。Linux Python 3.12.16，Node 24.24.0，Chromium 沿用 R1 环境。已结束各组 0 失败、错误、跳过，命令及证据如下。

- `python3 -B -m unittest tests.test_task_core tests.test_task_migration tests.test_task_writes tests.test_task_install_writes tests.test_t1b_isolated_verification tests.test_task_mcp tests.test_t4_workbench tests.test_a2_unified_lifecycle tests.test_a3_ollama_bridge tests.test_a4_nodes_acp tests.test_a5_handoff tests.test_a8_update_recovery_faults tests.test_a9_research_domain tests.test_b3_dialogue tests.test_b4_documents_assets tests.test_b5_b7_telemetry_collab tests.test_c2_c7_c9_workflow_cognition tests.test_v4_dialogue tests.test_v4_queue tests.test_v4_clearance tests.test_v4_sources tests.test_v4_notes tests.test_v4_telemetry tests.test_v4_workflow tests.test_v4_mcp_client tests.test_v4_projects tests.test_performance tests.test_v4_nodes tests.test_v4_acp tests.test_v4_retrieval tests.test_v4_handoff tests.test_butler_lesson_evidence` 165/165（20.155 s）。
- `python3 -B -m tests.probe_task_migration` 7/7。覆盖 CLI、Studio、安装同一权威、未知任务阻断升级、冷备回读和未来版本拒绝。
- `node --check cognitive_os/task_core/overview.js` 通过，`node --test tests/*.mjs` 411/411（1795.101161 ms）。
- 先设置 STUDIO_CHROMIUM_EXECUTABLE 到已获准的本地 Chromium，`for n in unified_workspace connection_recovery download_queue_interaction unified_chat task_core_workbench b2_model_center_queue b8_eight_journeys v4_catalog v4_dialogue v4_documents v4_projects; do PYTHONDONTWRITEBYTECODE=1 python3 -m tests_browser.$n || exit 1; done` 11/11 套件。
- WIP，`PYTHONDONTWRITEBYTECODE=1 python -m unittest tests.test_queue tests.test_studio tests.test_worker tests.test_demand_routing tests.test_ship_studio_hold tests.test_studio_recovery tests.test_studio_personal_models tests.test_instance_archive` 已启动，接到停止要求后中断，退出 130，无最终统计。246/246 仅属于 R1，不能计入 R2。

E3 全部未获实机证据，隔离分支不能替换正式版。真实 Windows / 3090 / Ollama、模型下载及清理、外部账号或计费、真实授权客户端、Mac/iPad、签名升级与回退均须另行授权和独立验证。未更改现行候选、主干、CI 或部署。A10 旧说明中的清理还需独占存储证明，不能只凭停机删除。

### V4-07a · 本机标签核验与 R2 补验

前任停止，协调分支 4285272 RELEASED，开发 HEAD b137022、父 9d80453、候选 1a31a27 和 PR #6 草稿一致。冷启动按 R2 末节四模块 14/14（3.688 s）、迁移 7/7，CAS 认领 309162e。Linux Python 3.12.14 在未改动的 b137022 独立目录重跑 R2 末条冻结命令（python3），246/246（116.104 s），前后干净。此结果仅补验交接版本。

另建工作树执行 `python3 -B -m unittest tests.test_a3_ollama_bridge tests.test_v4_dialogue` 13/13（4.729 s），无失败、错误、跳过，git diff --check 通过。按 [Ollama 列表](https://docs.ollama.com/api/tags) 使用 GET /api/tags，替换 /api/show 假定摘要，拉取前允许空目录，完成后和生成前后要求唯一精确本地版本，复用到对话和原有独占清理校验。环回夹具覆盖别名、重复、错版、远端条目、返回错误、查询间换版及撤权。未确认保持 unknown 和租约。前后采样无法排除期间换版再还原，不保证引擎原子锁定，未连接真实服务。

### V4-06d · 重新许可后的追问

复现同一模型撤权再许可后旧追问仍返回 200 并登记待授权任务。现拒绝失效同模型引用，提交事务前串行复核许可。工作台保留历史、撤销和拒绝操作，失效引用须点新对话解除，保留当前页草稿。B3 跨模型父任务依赖仍可登记与撤销，不授予跨模型上下文传输权。页面重载后未提交文本尚无恢复保证。

`python3 -B -m unittest tests.test_b3_dialogue tests.test_v4_dialogue tests.test_task_install_writes` 23/23（9.242 s），`node --test tests/*.mjs` 411/411（4446.599 ms），`STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_dialogue` 1/1。无失败、错误、跳过，JS 语法及 git diff --check 通过。仅合成模型和临时实例。

### V4-03c · 过期队列恢复

复现末项授权过期时整批报错但首项已有尝试。修复后派发前在同一只读事务核对所选队列顺序、版本和内核授权。每次实际领取继续复核。执行期间才过期仍可能部分完成，须按任务核对，不能重放。页面明确排除已过期项，撤销后可重登并单独授权，保留旧任务。无新增调度器。

`python3 -B -m unittest tests.test_v4_queue tests.test_task_install_writes tests.test_a3_ollama_bridge tests.test_task_migration` 49/49（13.574 s）。`STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_catalog` 1/1，过期项零尝试，重登后五项按序逐一验收。无失败、错误、跳过，JS 语法和 git diff --check 通过。仅固定合成文件，不含真实网络恢复。

### V4-33a · 来源记录的正文修订

仅当前有效的长期来源记录，原件复核、明确确认、非空变更理由、旧摘要一致才可修订正文。保留身份、类型、引用、检索规则及旧版，按文件原子替换。单条最多 32 次修订以限制回读开销，暂不合并分支。两方并改只有一方成功。撤回后保留历史、拒绝修改。校验各前版摘要，不证明作者身份或事实真伪。

`python3 -B -m unittest tests.test_v4_notes tests.test_v4_retrieval tests.test_v4_sources tests.test_v4_clearance tests.test_c2_c7_c9_workflow_cognition tests.test_instance_archive` 25/25（7.905 s）。初测恢复路径漏写 data，修正后实读恢复副本与撤回后完整记录一致，改写旧正文仅重算外层摘要时冷备拒绝。`STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_documents` 1/1，核对未确认拒绝、重载、新旧正文、理由、原件和撤回。无失败、错误、跳过，JS 语法和 git diff --check 通过。

### V4-22a · 跨进程宿主预算

隔离宿主显式传 NodeRegistry(budget_core=core)，在既有 tasks.sqlite3 同一事务领取、派发并登记预算事件。未绑定时保留原进程内语义。以相同主体标识和同一受信宿主策略为前提，使用墙钟滚动窗口，未来事件阻止执行。hb1_ 加 64 位小写十六进制会话标识用于核对派发与预算事件。未处理主机间时钟同步、策略持久化、不同实例统一结算或真实账户。实际费用未知。

`python3 -B -m unittest tests.test_v4_budget tests.test_v4_nodes tests.test_a4_nodes_acp tests.test_v4_acp tests.test_task_core tests.test_task_migration tests.test_instance_archive` 72/72（12.803 s），无失败、错误或跳过，git diff --check 通过。两个 spawn 进程竞争只一项进 review，另一项保持 queued，冷备恢复后额度仍耗尽。错输入和重放不扣，发前事件写失败整体回滚，发送超时保留租约和扣量，缺事件拒绝读取和备份。

### V4-25a · 本机计算按授权续领

可信宿主 cpu_batch.run 显式传选中快照、同一免费本机主体、确认和停止信号。限 1–64 项，按既有就绪顺序执行，续领前检查停止，领取事务核对授权修订。每次派发一主机单位，耗尽后停止，未知保留租约。独立 HTTP 授权、CLI 查结果及人工预期值验收。仅此宿主接口，未自动启动、转授、联网或改变单项操作。

`python3 -B -m unittest tests.test_v4_continuation tests.test_v4_budget tests.test_v4_nodes tests.test_task_writes tests.test_v4_projects tests.test_v4_acp tests.test_a4_nodes_acp` 32/32（10.510 s），失败、错误、跳过均零。初测在只读事务内嵌套模拟重授权造成数据库锁，改为读取后领取前变更，精确断言拒绝过期版本。84−37 实算 47，48 拒绝，重开不重置预算，未选任务零尝试，写盘故障不续领。git diff --check 通过。

### V4-57a · 实机前独占与冷备排练

修正 [A10 实机手册](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 的版本来源、误将停机等同于允许清理、误将参数检查等同于隧道可用等问题。默认无独占存储提供方，真实安装到许可桥接未完成。未对 Windows、GPU 或真实模型执行操作。

Linux Python 3.12.14 按 A10 第一档 unittest 命令（python3）共 41，40 通过、1 跳过（Windows console integration）、0 失败或错误，6.146 s。新用例使用 spawn、中文和空格路径，跨进程竞争只有一个任务权威，临时持锁进程终止后原权威能重开，冷备恢复工作流一致。未执行硬件 inventory。git diff --check 通过。独立检出 9d3674c 的综合验收另见后续记录，初测有计时和队列同步错误，尚未计为通过。

### V4-60a · R3 远端验证与测试时序修正

远端 depth 10 独立检出 9d3674c99611548cbf1954d90f688dfe4205b425，父 b8d8e92，树 f0736d202b71ca745b0af81c64e55a45c701788a，测试前后干净，相对 b137022 共 21 文件 +865/−147，git diff --check 通过。Linux Python 3.12.14、Node 24.22.3、Chromium 156.0.8078.79。R2 同命令迁移 7/7、JS 语法和 411/411（5303 ms）、STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium 的原 11 套 Chromium 全通过。64、47 个编号连续，八条路径存在。

并行首测 R2 专项末尾追加 tests.test_v4_budget tests.test_v4_continuation，177 通过 1 错误（86.656 s）。Studio 实时任务跨秒超出固定测试时钟查询范围。旧八模块 242 通过 4 错误（154.725 s），均在 closed_named_fixture 的 personalModelClose 遇到管理锁未释放。单跑两项复现 1 次。保留断言和生产行为，仅测试中使用相同实时时钟，暂停后限时等待夹具工作线程退出。修正后开发树串行按同命令实测 178/178（58.975 s）、旧八模块 246/246（117.930 s），五个原报错用例另连续三轮各 5/5，均无失败、错误或跳过。旧八模块本次含同步修正，未修改夹具的冻结版结果见 07a。本次回归范围不含独立的 57a 便携性测试。

### V4-08a · 多模型同题对照

只读回查已采纳的两个不同模型回执。对同一快照内的原件与采纳记录进行复核，依次重建实际上下文并核对其摘要。拒绝同模型、不同上下文、未采纳、原件损坏与错误版本。工作台按完整上下文列出可选对照，标注模型、任务、回复和摘要。只判断文字是否相同，不评优、不把对照自动写入长期资产。

`python3 -B -m unittest tests.test_v4_compare tests.test_v4_dialogue tests.test_b3_dialogue` 12/12（4.178 s），`node --test tests/*.mjs` 411/411（3016.906 ms），STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium，`python3 -B -m tests_browser.v4_compare`、`python3 -B -m tests_browser.v4_dialogue` 2/2，失败、错误、跳过均零，语法与 diff --check 通过。两个独立授权的合成模型由同一环回夹具响应，关闭工作台引擎后仍可对照，四宽度无整页溢出。未验真实推理质量。

### V4-47a · 会话内的草稿恢复

每个本机隔离 Studio HTTP 服务独立一份暂存文字，同一授权会话的标签页共享。显式暂存、恢复到空白新对话和确认清除，恢复不覆盖并发输入。只存单行文字，最多 16384 UTF-8 字节，无模型、授权、上下文或待发请求。刷新可恢复，提交不会清空暂存，关闭服务后不能恢复。无浏览器存储写入或新账本。

`python3 -B -m unittest tests.test_v4_drafts tests.test_v4_compare tests.test_v4_dialogue tests.test_task_migration tests.test_t4_workbench` 33/33（13.425 s）。同 08a 的 Chromium 命令运行 v4_drafts、v4_compare、v4_dialogue、task_core_workbench 4/4。增加响应延迟后 v4_drafts 再过，输入保留且零任务、零引擎调用。无失败、错误、跳过，语法与 git diff --check 通过。

### V4-38a · 跨版本与更换许可的资产连续性

本地需有 b13702239f67785b52839e1fdc36ff0c25d14bd1 对象。运行 `python3 -B -m tests.probe_v4_continuity` 退出 0，R2_TO_V4_OK sources=2 revisions=1 retracted=1 counterexamples=1 inference=0。只从固定提交 git archive 取历史代码，隔离子进程确认导入路径，在新临时实例用旧实现生成原件、两个资料版本、解释与撤回和冷备。新实现恢复后核对全部来源与搜索身份，撤旧合成模型许可并换另一合成模型，复核无变化。修订后第二次冷备恢复，前版摘要可追溯，撤回仍生效，IR 红外误中仍可复现。没有模型学习或跨真实设备证明。

`python3 -B -m unittest tests.test_v4_notes tests.test_v4_retrieval tests.test_v4_sources tests.test_task_install_writes tests.test_b3_dialogue` 26/26（7.924 s），无失败、错误、跳过，git diff --cached --check 通过。Git HTTPS 回读提示无法读取用户名，改用同一 GitHub 连接核对 refs、CAS 和回读文件。

### V4-44a · 工作台预算历史

仅显示绑定主机预算的派发，最近十项按登记倒序，每项含任务、尝试、时间和宿主单位，不投影主体、许可、正文或余额。核对失败与没有记录分开，真实费用始终未知。结果不明也计入已派发。

`python3 -B -m unittest tests.test_v4_budget tests.test_v4_continuation tests.test_v4_telemetry tests.test_t4_workbench tests.test_task_mcp` 15/15（8.158 s），`STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.task_core_workbench` 1/1。无失败、错误、跳过，JS 语法及 git diff --check 通过。11 笔取最后 10 条，缺记录或未来时间报不可用，320 宽度实际计算后重载核对。Git HTTPS 已恢复，已补抓 c2db3af 对照本地树。

### V4-23b · 接力快照与派发历史

新反例初跑 2/4 通过，尝试会话原地变化和预算事件改写均未使旧包失效。升级产品接力包到 cognitive-os-handoff:3，旧 :2 需从源账本重建，不改库。现于同一快照逐行计算有序摘要，覆盖任务、工作流、授权、尝试、回执、验收、停止、租约和事件，核验预算关联。包内不输出执行票或会话原文。工程 HANDOFF 协议未变，摘要不证明发送者身份。

`python3 -B -m unittest tests.test_v4_handoff tests.test_a5_handoff tests.test_b5_b7_telemetry_collab tests.test_task_mcp tests.test_v4_mcp_client tests.test_v4_budget` 16/16（5.597 s），无失败、错误、跳过，git diff --check 通过。

### V4-23c · 接力后续领边界

修复未授权、待验收和上游未采纳也列为 resumable_tasks 的问题。在校验包的同一账本快照内按核对时刻分开列出待核停、待审、截止、待授权、依赖阻塞和可重新尝试领取。授权提前过期进入待授权。不会重发或写库，实际领取仍需实时核验领域许可、节点、预算和资源。

23b 同命令附加 tests.test_v4_workflow，20/20（6.001 s），无失败、错误、跳过，git diff --check 通过。同一包在授权到期和任务截止两时点分别复核，原件待验收仍保留。

### V4-60b · R4 独立远端复验

新目录 git clone --depth 30 --single-branch -b dev/unified-task-core-20270101-t0b，干净 HEAD 2c474846d87057d8ad116f7c801ff2c0cf149216，父 b1f0504，树 6be7b02dcfe5dd22c1d1fd34575de6c597ed8747。相对 b137022 共 35 文件 +1727/−205，git diff --check 通过，结束后 status --porcelain 空。Linux Python 3.12.14、Node 24.22.3、Chromium 156.0.8078.79。以下四组并行运行，不包含下一节的 CSV 新增功能。

- R2 Python 专项命令末尾增加 tests.test_v4_budget tests.test_v4_continuation tests.test_v4_portability tests.test_v4_compare tests.test_v4_drafts，186/186（86.964 s）。
- R2 旧八模块（python3，含 60a 测试同步修正）246/246（159.614 s）。
- 迁移探针 7/7，tests.probe_v4_continuity 通过，R2 JS 语法和 411/411（6037.363 ms）。
- STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium，R2 原 11 套尾部追加 v4_compare v4_drafts，13/13。

各组 0 失败、错误、跳过。Windows 专项单独见 57a，不属于此组。

### V4-10a · 从已收录 CSV 生成可复核的汇总

仅本机已验收长期资料。复用旧 Studio report 的 id,amount 计算，独立从已验收逻辑记录核对每组行数、空值、带符号整数合计和原记录号。页面显式选择后生成只读视图，下载前重读原件，导出 JSON 附源版本和回执标识，合计用十进制字符串或 null。没有新执行账本、独立报告验收或自动晋升。

`python3 -B -m unittest tests.test_v4_csv tests.test_v4_sources tests.test_b4_documents_assets tests.test_v4_clearance tests.test_v4_notes` 14/14（9.853 s），`node --test tests/*.mjs` 411/411（5211.587 ms），同 60b Chromium 运行 v4_csv、v4_documents 2/2。无失败、错误、跳过，JS 语法及 diff --check 通过。320 宽度实际上传、授权、解析、收录、重载和下载，复核 9007199254740995、缺失与零、文件和来源摘要。不支持任意表头、小数或跨项目归档。

### V4-49a · 预留房间和能力门控

保留原七个预留方向，本机工作台显示禁用原因和缺少条件，只有明确支持且已启用的房间可跳转。结项项目无计算输入时跳转项目选择。登记同名工作流或通用图像任务不会启用未实现入口。预留名称只作展示，不转成操作。

`python3 -B -m unittest tests.test_t4_workbench tests.test_task_migration tests.test_v4_projects` 29/29（7.097 s），`node --test tests/*.mjs` 411/411（4157.397 ms），同 60b Chromium 运行 b8_eight_journeys、task_core_workbench、v4_projects 3/3，0 失败、错误、跳过，JS 语法与 diff --check 通过。键盘展开后七项按钮禁用，无请求，三种宽度未溢出。没有启用真实多模态或外部账号。

### V4-05b · 停机证据与清理绑定

清理前核对当前尝试、授权与输入、停机事件和摘要、租约释放时间、完成产物及拒验或撤回。未派发只允许无目录幂等。原合成反例篡改摘要仍删除文件，修正后七组不一致记录均保留原件，回环模拟篡改亦不发 DELETE。python3 -B -m unittest tests.test_v4_queue tests.test_task_install_writes tests.test_a3_ollama_bridge tests.test_task_migration tests.test_a8_update_recovery_faults 53/53，Chromium v4_catalog 通过。真实共享仓库无删除授权，未使用真实模型。

### V4-05c · 重登后找回旧尝试

模型中心分列失败、撤销后仍有目录的合成尝试，删除前确认模型、任务和尝试，回读后显示实际文件数。Chromium v4_catalog 390px 下拒验、重登、验收和授予新许可，取消旧清理保留文件，确认仅移除旧文件，刷新后新许可保留。tests.test_v4_queue 与 tests.test_task_install_writes 18/18、JS 411/411。无真实下载、目录清理或实机结论。

### V4-43a · 隔离工作台开页空闲

Linux 独立命令 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_idle。真实本地 Studio 默认轮询，打开合成 CPU 项目页，预热 2 秒后 3 个连续 10 秒窗。Python 进程含测试开销，单核 CPU 0.0235%、0.1062%、0.0958%，边界 RSS 37332–37352 KiB，新增连接和 /proc/self/io write_bytes 增量均为零。刷新可用，租约为空，线程退出。未计浏览器、驱动、引擎、GPU 或整机功耗，无长期或 Windows 低耗结论。

### V4-31a · 双记录回查

本人选择两条长期资料记录，逐项回读原文与位置、版本、摘要，最后同锁复核两条版本。重复选择、过期和读取中途撤回拒绝，旧记录标明撤回。同内容提示不能当两份独立证据，异内容不推断独立。tests.test_v4_notes 与 tests.test_v4_retrieval 9/9、JS 411/411，Chromium v4_documents 键盘 End/Tab/Enter 和四宽通过。不自动判断矛盾或更改状态。

### V4-60c / 39a · 独立检出与本人长期目标

R5 远端独立检出 8d4355d320f157b9b70338d2e140747f61c55de9，树 bdab0c15d016dffb5746c7d7b61e73487f2f48fa，前后干净。专项 192/192、旧版 246/246 (125.356s)、迁移 7/7、R2_TO_V4_OK、JS 411/411、Chromium 14/14（60b 加 v4_csv）。隔离复验不代表 E3。

其后 39a 在本机资料与引用页加入本人长期目标、理由、退出条件、按旧版恢复及终止历史。复用认知文件及摘要并发校验，64 版后保留退出，已退出只读。无自动模型采纳、调度或授权。tests.test_v4_goals、tests.test_v4_notes、tests.test_c2_c7_c9_workflow_cognition 共 12/12，含竞写、冷备复读、历史不一致拒绝；JS 411/411，Chromium v4_goals 与 v4_documents 通过。只证人工可逆，不代表自主发展。

### V4-14a · 就绪队列等待顺序

反例：持续新高优先级任务使旧任务无限后移。隔离策略初值为同工作流、同能力 8 次 admitted 后，按最后授权和全部依赖验收中的最晚事件排在未达阈值者之前。未到阈值沿用优先级、期限与登记顺序。重开保持，重新授权重算，未领取撤销不计，过期及依赖未完成排除，事件缺失拒绝。tests.test_v4_workflow、tests.test_c2_c7_c9_workflow_cognition、tests.test_v4_continuation、tests.test_v4_handoff、tests.test_task_core 共 38/38。只排序，不能扩大本人选集或预算，不证明跨能力、跨工作流或真实长期调度公平。

### V4-61a · 实装前逐路径核对

[前置条件与缺口](docs/research/V4-PREFLIGHT.md) 将 A–H 各路径对应到隔离证据和必须补验的实机结果。python3 -B -m tests.probe_v4_preflight 实测原始登记与 R1 编号和标题 47/47、任务 64、八路径与 A10 映射一致、所列模块存在。tests.test_v4_preflight 验证重复、漏项、改名、错链和模块缺失拒绝。只核索引，不代替运行证据。E3=UNVERIFIED，禁止据此切换。

### V4-56a · 旧入口依赖按命令加载

旧 cpu-task 在统一权威检查前导入 queue、worker、dashboard、demand_runtime、model_lab。按分支延迟加载后，python3 -B -S -m unittest tests.test_v4_cli_imports 真实子进程核对 cpu-task、jobs、task-control、install-task 和拒绝 work-once 均不再载入上述模块，不生成旧账本。单独导入 CLI 的项目子模块从 28 降为 6。与独立 8d4355d 对照顶层及 18 个子命令 --help 返回码、标准输出与错误逐字节相同。-S 迁移探针 7/7 含旧版子进程执行，CLI、旧队列、任务写入、生命周期、隔离验证、排队、恢复 32/32。未删旧依赖、实验包或发布文件，未证明全部命令行为等价。

### V4-29a · 从长期收录取回原件

资料与引用页仅对已验收长期资料提供本机下载。逐次核对任务、输入封装和验收摘要，浏览器独立计算封装及原文字节 SHA-256，下载使用任务号和固定扩展名，不复用原路径。TXT、带 BOM/CRLF 的 Markdown、跨行 CSV 逐字节核对，临时、纯代办、版本不符及额外路径拒绝。tests.test_v4_sources、tests.test_v4_clearance、tests.test_v4_csv、tests.test_b4_documents_assets 共10/10；Chromium v4_documents 下载与原始文件相同，JS 411/411，R2_TO_V4_OK。限已获准可信 UTF-8 样本，未开放任意格式。

### V4-30a · 验收前复核原件全文

注入同条数但重复文本的工作进程输出，旧版可错误验收。现收录前重新读取绑定的输入，核对每个非空行或 CSV 逻辑记录及顺序、类型和位置。五组同条数反例（含布尔位置、错行和跨行 CSV）均留在待验收并仍可明确拒绝。来源、汇总、清场、笔记、检索、B4 和 A9 共 22/22，R2_TO_V4_OK。复用标准库 CSV 语法，不是跨解析器独立实现，未扩大格式或信任范围。

### V4-47b · 局部错误隔离

模拟本机认知记录损坏，资料区读取 400 单独显示可定位的失败提示，任务、模型和已输入对话文字仍在，修复原记录后手动刷新恢复。403、连接失败或全局快照失败仍清空视图。Chromium v4_room_recovery 实测损坏、恢复及模拟 403，无推理调用；task_core_workbench、v4_drafts、v4_csv 及 411 项 JS 通过。仅隔离读取错误，不自动重发。

### V4-55a · 停机后升级暂停与冷备复核

已复现停机后释放时间不符仍放行、归档停机摘要与事件不符仍接受。现升级检查只读元数据，核对结束阶段、资源组、代次与释放时点，异常返回 state_unavailable。冷备另按任务能力核准租约并核对唯一停机事件、会话有无及完成产物。迁移、内核、A8、安装、交接、清场、预算、可移植性等 85/85；回环、目标与续领另 14/14，迁移 7/7 和 R2_TO_V4_OK。只验证暂停前置和归档拒绝，不修改签名信任、候选或真实更新。

### V4-06e · 历史与资料列表同一快照

原列表逐条重开权限门与数据库，四份资料 10 次只读打开。对话和资料现均一次工作流门控加一次列表快照，逐条保留任务 ID、输入、回执和文件核对，四项夹具各 2 次。tests.test_v4_sources、v4_dialogue、v4_compare、v4_notes、v4_retrieval、v4_clearance、v4_csv、B3 和 B4 共 34/34。未缓存授权或原件，不推断实机性能。

### V4-60d / 34b · R6 独立复验与检索样本去重

新目录 git clone --depth 50 --single-branch，固定 23ecac5ed590fcd9c633c1e300c07f1c21967fae，父 5a710a7，树 fdc9ca1effe4ce94fa375709c7ade3711c36829c。相对 b137022 共 28 笔，55 文件 +3304/-282，diff --check 及前后工作区干净。

- 60b 专项命令追加 tests.test_v4_csv tests.test_v4_goals tests.test_v4_preflight tests.test_v4_cli_imports，203/203（76.092 s）。旧八模块 246/246（151.599 s）。
- tests.probe_v4_preflight 映射齐全且 E3 未验，迁移 7/7，跨版 R2_TO_V4_OK，JS 语法与 411/411。
- 60b 浏览器序列末尾追加 v4_csv v4_goals v4_room_recovery，16/16。各组无失败、错误或跳过。43a 的短窗及 Windows 跳过项不计入本组。
- 之后的 06e 另见上文。本次 34b 原先可用同一原件换标签增加检索对照样本。按原件字节摘要排除解释来源副本与对照重复件，显示排除数。日常搜索仍保留全部来源。检索、笔记与来源 15/15、跨版探针、411 JS、Chromium v4_documents 通过。不同字节不证明来源独立或真实学习。

### V4-06f · 过期轮次恢复

刷新时检查轮次和授权期限。已过期轮次隐藏授权与执行，当前许可仍匹配时可手动复制原文为新对话草稿；不复制引用、授权或请求，不覆盖已有文字。Chromium v4_dialogue 验证过期提示、保留已有输入、空白处复制、撤销后草稿保留且未触发推理，后续双轮、重新许可、断流保护仍通过。JS 411/411。隔离合成，实际授权仍由服务端核验。

### V4-10b · 已验收长期 CSV 的独立成果版本

从 6ad308c 复核 5 项、v4_dialogue 与索引通过。独立保存汇总，版本由上一版摘要、来源和汇总共同绑定，唯一账本事件生效。并发续写单胜、事件失败不显示、撤回旧版后新版与原件保留、撤回最新版不能续接，冷备重读并拒绝损坏。下载时逐版复算。撤回只停止该版下载，不删除来源、重新计算能力或已下载副本。tests.test_v4_csv、v4_sources、v4_clearance、v4_handoff、task_migration 44/44，JS 411/411，Chromium v4_csv 320px 实际下载及撤回通过。限隔离 CSV，跨项目与其他成果未验。

关联原需求 07,08,15,16,17,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23d / 25b · 由交接包续领本机选集

可信宿主传入独立固定的 40 位版本、选中任务和免费本机预算，cpu_batch.resume 对真实账本验包并拒绝阻塞、活动租约及非就绪项。首次领取与扣账的同一事务内再次核对权威摘要，后续按实际修订、未决状态和预算逐项领取。停止和预算不足返回新包，待审核不自动采纳。交接文字不决定选集。37 项接力、预算、DAG、节点、协议及成果回归通过，新增独立 -S 子进程实际读取同一账本续领后 tests.test_v4_continuation 7/7。限合成差值，调用方负责固定真实版本；未开启常驻、远程或账号执行。

关联原需求 18,23,25,28,30,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18a · Codex app-server v2 官方离线通知

固定 [openai/codex cfbdbdcc4a6308425c91e70d30fca332f1bdd530](https://github.com/openai/codex/tree/cfbdbdcc4a6308425c91e70d30fca332f1bdd530/codex-rs/app-server-protocol/schema)，从 typescript/ServerNotification.ts 核对方法，python3 -B -m tests.probe_v4_codex_schema <schema/json/v2目录> 以 jsonschema 4.26.0、五个固定文件摘要和 Draft 7 验证六条合成通知，含 delta 两条，空参数反例拒绝。tests.test_v4_offline_receipts、v4_nodes、v4_acp 共12/12。仅回放单条纯文本最终答复的通知切片，核对线程、轮次、项、分片一致及结束状态，只返回摘要；不是握手、整场解析、真实连接、账户资格或费用证据。

关联原需求 18,25,31,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-20a · Claude Code 官方 SDK 离线回执

[Anthropic Python SDK 6194733ee06e0a032d1c34afaafe0363d23aeb1e](https://github.com/anthropics/claude-agent-sdk-python/tree/6194733ee06e0a032d1c34afaafe0363d23aeb1e/src/claude_agent_sdk) 三个源文件固定摘要。python3 -B -m tests.probe_v4_claude_sdk <src/claude_agent_sdk目录> 在临时目录仅载入官方类型、错误及消息解析器，合成 assistant/result 经 parse_message 实测通过。额外核对会话、单一提示 UUID、模型、终止原因和文本，success 但有错误、合并提示、取消、工具调用、错配拒绝。与 Codex 同文异回执，费用未知。离线、ACP、节点与续领 21/21。不启动 CLI，不接真实账户，仅单轮纯文本。

关联原需求 18,25,31,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02c · 跨项目查找计算成果

项目中可按项目或任务编号查询已验收计算，仅定位到所属项目原单，在原单核对后方可下载。按项目在页内保留未提交输入，待确认请求不切换范围，提交完成仅清空未再修改的输入，未提交时阻止误结项。重载后不持久化。tests.test_v4_projects 与 test_task_writes 14/14，JS 411/411，Chromium v4_projects 实测前导零、切换项目隔离、定位已结项原单、下载验算。仅同一本机所有者下的计算项目，未开放多角色或全局执行。

关联原需求 02,15,16,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01a / 11a · 实例目录更替后拒绝旧对象重建账本

临时中文、空格与 # 路径的旧目录原样移走，新目录建立统一权威。旧队列对象再读曾创建空 jobs.sqlite3 后报表不存在。现旧队列、Studio 及远程设置重开前复核模式，初始化外只以 mode=rw 打开既有文件。三旧对象均拒绝，统一库字节未变，备存旧目录仍在。迁移、旧队列、Studio、远程访问、Ship 暂停、冷备 125/125（89.820s），仪表盘及远程资料与安装设置 15/15，CLI 导入、可移植性及 A8 6/6，迁移探针 7/7。仅隔离替换演练，不授权迁移真实实例。

关联原需求 02,08,23,30,32,41，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07b · 重开后独立核对拉取回执

宿主 review_pull 校验任务、尝试、授权节点与固定模型摘要，复建并匹配拉取回执。采纳前仅查本地 /api/tags，换版保留待验收；查询中撤销不写入验收；明确拒绝不访问引擎。回环模拟重开后无重复 POST、DELETE 或自动许可。桥接、安装、排队、对话、交接 40/40，新增撤销竞态后桥接 11/11。未接真实存储、推理许可或 Windows。

关联原需求 20,21,30,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03d / 04b · 五模型顺序拉取与断流后续领

受信本机宿主 pull_selected 仅接收明确确认的 1–5 条有序授权快照，逐项核对版本和库存，已有模型、停止请求和引擎占用均停止推进。五个合成标签回环，第二项截断后重开账本，首项待验、第二项未知保留租约、后三项未派发。核实停止后另选后三项，首两项不重放。A3、安装写入及 V4 队列 32 项，迁移 7/7 通过。未接真实下载 UI、真实字节断点续传或 E3。

关联原需求 20,21,30,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06g · 发送前核对连续对话原文

登记或授权后可展开及收起同模型上下文。单快照按八轮和 65536 正文字节截断，显示实际条数、字节及更早内容省略提示。执行页面带回当前预览摘要，服务端重算并在领取时核对授权版本。授权竞争、错摘要均不发给模型。B3 与 V4 对话和对照 15 项、JS 411、v4_dialogue Chromium 通过。隔离合成引擎第二轮实际收到与预览相同的三条消息，不评价真实模型。

关联原需求 02,15,22,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34c · 本人标注别名命中，按原件留出验证

只对已核对的长期资料别名新增项试算。冻结样本摘要，排除同件和重复特征，正反各至少两份。去除别名后按相邻双字符集合的 Jaccard 相似度做最近邻分类，同分弃判。每份标注预测时排除自己，未标注预测另列且不计分。合成四份样本全收误中 2，留出正确 4。交叉错标后正确 0、漏掉 2、误中 2，未标注无相似项返回不确定。新增资料或撤回拒绝旧请求。检索、笔记、B4、C2/C7/C9 共 14 项、JS 411、v4_documents Chromium 通过。标注只在当前页面，未修改日常索引；不证明长期学习、元学习或跨模型泛化。

关联原需求 09,11,14,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-59a · 原要求与滚动任务双向核对

原交叉表 25 行有增量证据却缺对应任务编号，探针先复现第 02 行拒绝，再补齐索引。检查 47 项原名及 R1 等级、64 项覆盖、交接增量与交叉表双向一致、八路径和测试文件。test_v4_preflight 正常及 13 种损坏场景通过，probe_v4_continuity 冷读两份原件、修订与撤回通过。只保证索引一致，不将历史缺口或 E3 改成通过。

关联原需求 43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35a · 保存标注并核对后续资料

试算后另填理由与确认，按旧版摘要保存标注、方法与来源任务引用。本人手动复算，新增正反资料各一份分开判断，未把临时资料算入。修改解释停用原组，历史保留，撤回后关闭入口。首次直接读冷包按设计拒绝，继续按 continuity 的独立恢复流程，复算与原实例相同。替换标注回执后重新封装仍被备份检查拒绝。检索、笔记、C2/C7/C9、B4、目标 18 项，R2_TO_V4_OK、JS 411 和 Chromium v4_documents 通过。仍限本机词面检索，同一用途、样本超限拒绝，不证明跨用途或真实模型迁移。

关联原需求 03,08,11,13,14,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-14b · 明确选定的项目共用等待顺序

本机宿主 run_projects 逐项核实项目与任务快照，单次读事务只合并指定工作流的同能力领取事件。八次领取后老任务先于紧急新项，单项目查询仍隔离。不同项目同主体共用一份持久预算，预算用完不切主体，未选中项不派发。错误项目和空项目整批拒绝。V4 workflow、projects、continuation、budget、C2/C7/C9 共 22 项通过。仅限明确选择的本机计算，未做系统常驻、自动授权或跨设备调度。

关联原需求 16,23,24,28,30，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25c · 本机管家会话唤醒、停止与再接手

显式上下文 OwnerSession 固定本机免费主体与版本，一次只运行一个经选择的交接包。等待期间不循环扫账本，忙时拒绝叠加，停后禁止唤醒；持久预算事务内领取前重查停止信号，已派发工作照常收回执。上下文退出等待线程收尾。续领、项目、节点、预算与 ACP 共 29 项通过，包括入账前停止零租约、重开保留预算、交接旧包拒绝和空闲 100 ms 未调用 readonly。短窗只测读调用，不是系统服务、开机自启或长期功耗验收。

关联原需求 23,27,28,29,30，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60e / 47c · R7 独立综合复验与响应中断

从远端单分支 depth 64 克隆 515fdb22ea679c1645a4d4656ec36c5fea66d007，树 a69d8ca4c66fb11623d1749805dca9deb6ce9afa，相对 6ad308c 共 12 笔、34 文件 +1724/-87，diff --check 和前后工作区干净。Linux Python 3.12.14、Node 24.22.3。R6 专项追加 tests.test_v4_offline_receipts 共 227/227（105.072 s），旧八模块追加 tests.test_remote_access tests.test_remote_documents 共 287/287（250.071 s）。迁移 7/7，preflight、R2_TO_V4_OK、18a 与 20a 两套固定官方离线探针通过，JS 语法与 411/411、R6 Chromium 16/16 含八路径。14b、25c 在此固定提交之后，分别另测。

v4_dialogue 页面刷新时一次 BrokenPipeError。47c 先复现提交后回包断开触发服务器异常，再仅在响应写入捕获断管、重置和中止。三个注入场景中同请求重试各保留一条 submitted、无派发。task_writes、v4_dialogue、v4_projects、studio_recovery 共 41 项和 v4_dialogue Chromium 重跑通过，无断管日志。实机 E3 仍缺，未做切换。

关联原需求 15,23,30,32,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07c / 16a · 本机推理驻留与退出核对

generate 与 chat 都请求 keep_alive=0。发送前检查 /api/ps，拒绝挤掉已驻留的同一模型或同摘要别名。完整回复后重查标签，按旧 Studio 的等待节奏只读查询驻留，目标消失后再核版本。持续驻留、名称冲突、无效回报或退出时换版进入未知，保留租约，不重发或强制卸载。A3、V4 对话与对照、B3、A8 共 36 项及 Chromium v4_dialogue、v4_compare 通过。回环不能证明真实进程退出、显存归还或其他应用不会同时访问。

关联原需求 20,21,24,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27a / 28a · 旧资料候选复验与按列查值

旧检索候选初跑缺 Agents SDK，24 通过 1 跳过。独立 Linux Python 3.12 venv，按 docs/evidence/files/linux-wheel-hashes.json 全 47 个版本与 SHA256 安装 wheel（--require-hashes --only-binary=:all: --no-deps），pip check 无冲突，test_file_retrieval 25/25 含脚本 SDK、PDF、DOCX、XLSX。默认环境未改，Office 仍未接入工作台。

抽取旧 lookup_table 核心，旧路径保留文件授权与溯源。资料页只对已收录长期 CSV 按列查值，重验原件全部逻辑记录与回执，区分空白、大小写、重名列和重复键，不执行公式。改动后旧检索、V4 CSV、来源、B4、CLI 导入共 37 项，JS 411、Chromium v4_csv 通过。未调用外部模型。

关联原需求 06,07,10,15,34,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27b / 28b · 旧工作流和记忆候选复验与定向回忆

独立 venv 按 docs/evidence/memory/linux-wheel-hashes.json 的 packages 69 份固定版本与摘要安装，pip check 通过，test_file_memory 与 test_file_workflow 共 23/23（含 LangGraph 检查点、重开、撤回、进程异常）。复用旧 file_retrieval.matches 和记忆候选全选集复核做法，不带入另一任务或知识账本。资料页选择 1–8 条有效记录，核对每份来源与当前版本，再区分记录与原文的字面命中。并发撤回即使零命中也拒绝整组，改选清除旧结果，不发送模型。笔记、检索、清场、来源、B4、C2/C7/C9 共 25 项、JS 411、Chromium v4_documents 通过。未接语义模型，未证长期记忆质量。

关联原需求 03,06,07,09,14,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37b · 中断摘要回查与原文保护

临时资料未清场前拒绝把去空白和大小写归一后的完整原文留在摘要中。摘要写入后账本事务中断，页面可取回绑定任务、输入、回执及来源的摘要，明确标识未记录的决定，必须重新核对和确认。清场后可单独查看或收起摘要。清场、来源、B4、笔记、检索、CSV、交接 35 项、跨版冷读、JS 411、Chromium v4_documents 通过。仅检查完整字面复制，不识别局部摘录或语义泄露，旧备份和外部文件不动。

关联原需求 12,17,30,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37c · 放弃未提交的清场决定

写摘要后账本回滚时，若决定无法继续，原先只有原样重试。现在本人可先核对摘要再明确撤销。核对未提交状态、摘要、原件、回执与全部解析条目，先记录撤销递增版本再移除未提交摘要；拒绝旧版本继续清场。已提交的决定或 B4 已缺原件时不可撤销。清场、B4、来源、交接、检索、旧备份共 33 项、JS 411、Chromium v4_documents 取消、确认、重新检索与重新清场通过。仅限隔离实例。

关联原需求 12,17,30,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30b · 经宿主核准的文本 PDF 与逐页核对

独立 Python 3.12 venv 按 requirements-layout-lab.txt 安装 wheel，pip check 通过，浏览器使用 Playwright 1.62.0 和已有 Chromium。默认关，可信隔离宿主明确在 CoreWorkspace.trusted_pdf_digests 设置已核准公开样本的完整摘要集合，页面登记及领取前均核对，浏览器不能指定授权名单。仅长期、256 KiB、1–16 页。任务租约内先由 pypdf 抽取，再由独立 pdfplumber 布局进程逐页取词，验收比对原件摘要、页数、页号和有序词摘要。拒绝空白、缺页和同页错金额，回查与冷备不运行解析器。支持检索、原件下载、引文及记录。无 OCR、表格版式或内容真实性保证，隔离进程不是操作系统沙箱，禁止不可信文件。

test_v4_pdf_text、A9、V4 来源/笔记/检索/CSV/清场、B4 和旧 file_layout 共 42 项，R2_TO_V4_OK、JS 411、Chromium v4_documents 和 v4_pdf_text（320px）通过。撤回宿主许可后未启动解析；已收录原件仍可核对下载。

关联原需求 06,07,09,10,15,34,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-52a · 解析失败与未知效果分离

固定本机解析进程已由管道驱动 wait 回收、退出码 1 且无标准输出时，记录绑定任务、尝试、版本、会话和输入的 parser_rejected 证据。释放租约并标明未收录，不产生结果。真实缺引号 CSV 触发失败后冷备重开，错证据拒绝；传输超时仍未知且保留租约。布局 venv 运行 PDF、旧布局、来源、A9、B4、内核、交接、传输、A8 共 59 项，迁移 7/7、R2_TO_V4_OK、JS 411、Chromium v4_csv 通过。旧解析器程序摘要已变化，旧授权不沿用。

关联原需求 10,23,30,37,41，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-50b · 未派发资料的解析器换版与授权过期

同一资料仅在尚未尝试且解析器摘要变化或授权过期时显示重新授权。显示旧与当前摘要，独立确认，授权期限不得超过任务截止。事务内核对原授权版本，两个并发确认仅一个成功。旧页执行或省略版本均不能使用新授权，授权后不自动派发。过期任务只能重新登记。布局 venv 运行内核、写入、安装、PDF、来源、对话、B4、清场、续领 85 项，迁移 7/7、JS 411 和 Chromium v4_csv 取消、确认并执行通过。未恢复任何旧模型或外部付费许可。

关联原需求 02,10,23,30,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-44b · 驾驶舱最近尝试与时长

工作台最近十次尝试和性能查询共用计算逻辑，分别在同一次只读事务内核对状态、租约和未解决效果。记录领取至确认停止的墙钟时长，区分尝试交回结果与任务当前验收状态。运行中、未来或倒退时间显示未知，不换算单任务算力或成本。telemetry、T4、B5/B7、budget、MCP 两组共 17 项、JS 411、Chromium v4_projects 通过。

关联原需求 23,24,26,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-43b · 管家两次唤醒之间的空闲开销

Linux 隔离 STUDIO_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 -B -m tests_browser.v4_idle --session 通过。首项完成后三段 10 秒宿主单核占用 0.0817%、0.0242%、0.0455%，宿主写入和新增连接均为零，独立 Chromium 进程组单核占用 3.197%、0.1999%、3.0973%。账本不变，再唤醒后两项待复核。含测量扰动，未测 Windows、GPU、长期功耗或真实引擎。

关联原需求 24,26,27,29,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-21a · 两节点离线归档核对

offline_receipts.compare 对照独立留存的清单摘要，核对任务、请求原件、节点区分、会话、模型或轮次与两份通知原件，输出一致或分歧，不回显原文。限定文本子集，拒绝额外动作字段、时间倒置与非有限数。test_v4_offline_receipts、test_v4_nodes、test_v4_acp 共17通过，固定 Codex 五份 schema 六通知与 Claude SDK 消息探针通过。合成清单不能证明真实发送、节点身份、输出正确或计费。

关联原需求 18,20,25，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34d · 旧标注选择检索方法，另用独立原件评分

资料页可比较双字和完整词串两种近邻方法，按已存标注逐份留出正确数选择，同分保留双字。另测原件不参与选法，两种特征均排除重复、同一原件与无效标注，结果按正确、误中、漏掉、不确定列出。test_v4_retrieval 6 通过，合成用例反转另测标签后完整词串仍入选、另测从 2 对降至 0 对。node --check、隔离 Chromium v4_documents 通过，修改标注清除旧评分。不自动采纳，不证明同源改写独立、长期收益、通用元学习或模型训练。

关联原需求 09,11,14，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10c · 撤回最新版后续修

滚动缺口：撤回头版后无法继续同一系列。现在仅可明确选择同系列未撤回历史版，复核来源与当前撤回头版，另存含两条引用的新版本。已撤回版仍不可下载。test_v4_csv 与 test_b4_documents_assets 共7通过，覆盖错系列、过期请求、冷备校验和后续修订。JS 411、Chromium v4_csv 320px 撤回第二版、沿用第一版、重开下载第三版通过。R8 独立基线 ae09225 发现更新门禁读取解析退出敏感字段，已单独复现，待修。

关联原需求 07,08,15,16,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-54b / 55b · 更新检查恢复元数据边界

R8 ae09225 核心 248 中 1 失败，单独复现 UpdateHold.test_no_engine_payload_access_or_writes。52a 新增的回执重算查询即使没有解析记录也会申请读取节点、版本、会话及输入摘要。更新入口改用只读元数据检查，保留结束、租约、工作流、停止类型、错误状态与摘要格式核对；完整绑定仍由常规 unresolved 与冷备验证。无记录与确有解析拒绝均用 SQLite 授权器验证禁读列、无写入，错误状态或全零证据阻塞。test_task_migration、test_v4_sources、test_a8_update_recovery_faults、test_ship_studio_hold 46 项和迁移 7/7 通过。未执行更新。

关联原需求 02,30,37,39,41，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-36b / 60f · 检索标注迁入草稿消歧与 R8 复验

已存标注用于另一项本机编辑任务，近邻与朴素贝叶斯独立判断含别名的片段，分歧、无匹配或双字覆盖低于四分之一提示澄清，不写草稿或代改正文。保留无关词中偶遇 ra 两种判断同错的反例，阈值是保守提示规则，不是准确率。test_v4_retrieval 和 test_v4_notes 15、Chromium v4_documents、JS 411 通过。仅两个传统分类器，未证语言模型间迁移和长期成效。

R8 远端独立干净副本 ae09225 核心 247/248，唯一失败见 54b。旧版 287/287、JS 411、迁移7、Chromium 16 套含八路径，另布局及 PDF 9、PDF 浏览器1、资料25、记忆及工作流23通过。R2 连续性、双 SDK 离线和前置探针通过。修复后另拉 39f72ee 核心 250/250 和迁移7/7，两个副本均无工作区残留。不同提交分开计，均未验 E3。

关联原需求 11,13,14,15,30,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39b · 目标分支与独立退出

本人从当前版本另立不同方向，记录来源编号、版次和摘要。落盘前在同一排他锁内复核来源，原目标修订或退出不改已有分支。读取及冷备逐层核验历史前缀。test_v4_goals、test_c2_c7_c9_workflow_cognition、test_v4_notes、test_v4_retrieval 共22项通过，含预览后退出竞争、两层分支、篡改拒绝；JS 411、Chromium v4_goals 独立退出与重开通过。手动分支不代表自主发展，未派发任务。

关联原需求 03,04,14,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04c · 核验中断后的下载记录

阶段切换、流结束或断开前补记因限频未落盘的已知总量，仅回查同任务同尝试同授权版本的下载观察。未知与待取消在任务页分列最近阶段和历史字节，明确不可推断已安装、引擎停机或可续传。test_a3_ollama_bridge、test_task_migration、test_task_install_writes、test_v4_queue 64 通过，回环断流重开核实 110/200 与租约仍占用。Chromium v4_catalog 320px 重开与 JS 411 通过。未证明强杀进程前最后字节落盘或真实续传。

关联原需求 30,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03e / 04d · 批量下载清单与库存核对中停发

宿主可按已选任务提供清单原件与总量，整批预验，末项错版、错总量、未选任务均不发请求。两次库存核对后分别检查停止，领取前保留队列，已提交派发边界后保留未知及租约，不发拉取 POST。回环测试直接断流核实首项最近 75/200，后四项无进度。test_a3_ollama_bridge、test_v4_queue、test_task_install_writes、test_a8_update_recovery_faults、test_task_mcp、test_v4_mcp_client 47 通过。停止检查无法撤回已经发出的请求，真实引擎未接。

关联原需求 30,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-61b · 八路径逐项前置核对

原前置表未列 19 个任务，路径内原需求有 10 处没有相交的任务。更新至 7219c7c，区分 R8 初测与修复后复测。probe_v4_preflight、test_v4_preflight 通过，新增重复编号、单路径丢失原要求映射及整项漏列反例。检查范围覆盖 47、64 和八路径，未判定语义等价或实机通过。

关联原需求 43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11b / 44c · 工作台同一事务读取

工作台任务、工作流可用性、项目状态、租约、接力统计、最近尝试和预算共用同一权威只读事务。设备采样仍独立。资料列表与对话历史各将入口复核和原件读取并入一次事务。测试改数实际 SQLite 连接；临时 WAL 实例在读取任务后由另一连接取消，核对本次与下次快照分别一致。项目、迁移、工作台、MCP、遥测、对话、队列、资料及认知等 105 测试、迁移7、Chromium b8_eight_journeys、v4_dialogue、v4_documents 通过。不保证不同请求同一时点，未完成旧入口全量迁入。

关联原需求 02,23,26,32,45，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01b / 53b / 48b · 旧复核入口查统一历史

在本机统一实例用 task-review <instance> <job_id> --unified 或任务页查看验收历史。仅返回尝试、授权版本、裁决、核对标准、时间和摘要，不回传输入或会话。未带选项的旧行为保持，禁止从旧复核文件代替独立验收。冷备及查询对照所有历史裁决和事件，覆盖拒绝后重授再验收及篡改。两组 57 与 93（有重叠）、R2 连续性、迁移7、JS 411 通过。首轮 320px 长摘要溢出，限定换行后 Chromium task_core_workbench、v4_projects、v4_catalog 通过。未迁入旧自由文本评价写入。

关联原需求 02,07,08,16,23,32,33,34,40，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25d · 工作台明确选择与停止管家续领

仅本机可信宿主把 OwnerSession 绑定到同路径 CoreWorkspace.owner_session 时显示面板，默认未挂载。分项目核对现有授权、预算、账本、版本及会话，只有本人勾选并确认的计算可交给后台线程。不从浏览器选择主体、程序或费用。停止不撤销已派发工作。test_v4_continuation、test_v4_budget、test_v4_handoff、test_v4_projects、test_task_writes、test_task_migration 共67通过，追加跨项目反例后 SessionPanel 2通过。JS 411、Chromium v4_session 320px 超预算拒绝、刷新停发、首项待验收和剩三项未领通过。未接系统常驻或真实外部主体。

关联原需求 02,23,24,27,28,29,30,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-22b · 管家预算窗口与时序

持久预算核对领取、派发、计量和尝试结束的顺序，单独回填旧计量时间会拦截领取和冷备。重新开启会话且上限调低时，按现存记录计算至少一个单位可用所需的多笔到期时间。只作提示，不代领。test_v4_budget、test_v4_nodes、test_a4_nodes_acp、test_v4_continuation、test_v4_handoff、test_v4_telemetry 共32通过，JS 411、Chromium v4_session 新会话仍受限通过。未核供应商额度、费用或真实系统时钟漂移。

关联原需求 23,24,26,27,28,30，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-12b / 58b · 空白实验工作台与跨进程重开

[本机隔离工作台](docs/research/V4-PREFLIGHT.md) 提供 tests.v4_lab 启动方式。新建专用目录、同基线重开、会话互斥，默认关闭管家且不挂载真实模型或外部服务。test_v4_lab、test_v4_portability、test_v4_preflight 共5通过。Chromium v4_lab 在中文空格目录，两次独立进程及浏览器上下文核实 320px 登记目标、提交授权执行、退出、按原编号重开、独立验收和历史。只限合成实验，Git 基线标记不能证明完整性；非 Windows、真实用途或全路径 E3。发现默认差值任务验收后缺下载，接续修复。

关联原需求 05,15,16,27,32,33,38,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10d / 02d · 找回并导出未归入项目的已验收差值

默认计算现可从其他项目按编号找到；全局索引仅定位，回到原单重新核对任务、尝试、摘要及计算后才能导出。无项目时 JSON 明确为 null。Chromium v4_lab 跨进程、v4_projects 已结项、task_core_workbench 通过，实收 JSON 核对 84−37 与 80−33 及摘要，JS 411 通过。不同主体及 CSV 跨项目归属仍未验。

关联原需求 02,15,16,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-15b / 50c · 单项计算授权换版竞争

先在环回接口复现预检后重授，新授权第 2 版下旧请求仍执行成功。现将本人所见版本传至领取事务，旧请求在 HTTP 及 CLI 均被拒，保留排队且无尝试或租约；以新版本明确执行后得 47。test_task_writes、test_task_core、test_v4_projects、test_v4_continuation、test_task_migration、test_v4_lab 共85通过，迁移7通过。未覆盖全部外部效果。

关联原需求 02,16,23,28,30，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30c · 逐件批准的 DOCX 正文和简单表格

宿主默认关闭，登记与执行均检查原件摘要及依赖。隔离临时目录内 python-docx 与独立 XML 读法比对有序正文、表格行、位置和原件摘要，验证后才可引用、取回及冷恢复。合并单元格拒绝并释放占用。仅受信合成样本，不承诺修订、页眉、版面、恶意文件沙箱或 Windows。布局环境文档与资产等 36 项、JS 411 项、Chromium PDF 与 DOCX 两条路径通过，调整可选依赖跳过条件后 DOCX 4 项复过。

关联原需求 06,07,10,15,29,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30d / 28c · 受信工作簿可见表原行及精确查值

宿主逐件核准、登记和派发前重新查摘要，长期存储。openpyxl 和独立 XML 路径核对工作表名、稀疏行、顺序、简单内联文本和整数，公式只展示原文，按指定表和唯一列查值。隐藏表不参与检索，下载完整原件仍包含隐藏表，界面提示。合并或隐藏行拒绝，未覆盖共享字符串、复杂样式、恶意文档或真实 Windows。合成布局及资料 41 项，查值后相关 27 项与 JS 411 项、Chromium PDF/DOCX/XLSX/CSV 四路径通过，含冷备、错序、撤权和不可跨格式取值。

关联原需求 06,07,08,10,15,17,29,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-62a / 60g · 摘录副本及 R9 干净副本回归

所选 1–8 条有效记录按版本重核，导出当前正文、记录类别、所引原文单元及摘要，排除历史正文和其他记录。明示未加密，撤回不删除既有副本。副本仅在浏览器内计算摘要和比对，不自动导入、不核实事实。测试最初直接在归档 data 目录运行遭正确拒绝，改为先断言拒绝再从独立恢复目录重开；认知与资料 33 项、JS 411、Chromium v4_documents 下载及篡改检测通过。
R9 独立远端克隆 2eca247，差异检查干净，核心267、旧版287、JS411、迁移7、Chromium 18套含八路径、布局文档13及另两条浏览器路径、旧资料25与记忆工作流23通过。浅克隆补取 b137022 后 R2 连续性通过，两套官方固定版本离线契约通过。R9 不涵盖后续 526d638 和本次摘录改动。E3 仍缺 Windows/3090、真实引擎和获准外部账户。

关联原需求 06,07,08,09,14,15,17,34,42,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39c / 34e · 有效目标内的待核样本选择

本人选择目标和原词后，使用已存监督标注，在长期原件中按双字与整词判断相反、一方不确定、双方不确定依次选一条，排除训练来源、重复特征、缺双字上下文和纯委派材料。返回前同锁核对目标和解释版本，退出竞争拒绝。不写标注或目标，不代表长期自主发展、自动训练或模型质量收益。认知相关34项、JS411、Chromium v4_documents 和 v4_goals 通过；补充无可训练上下文反例后检索8项通过。

关联原需求 03,04,09,11,14,17，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-50d / 47d · 未派发计算重授

原程序换版或许可提前到期时，不再显示失效执行按钮。显示新旧摘要及期限，单独明确重授，原指纹、旧版、当前程序和许可版本均须吻合。同一事务仅一个竞争请求能成功，仍须另行执行，原截止不延长。过期任务提示撤销重登。核心及项目等 87 项、迁移 7 项、Chromium v4_projects 取消和确认后执行验收通过。JS 旧样本写死已过期时间且缺许可字段，保留截止反例，正常分支使用本次提交期限，复测 411 项通过。

关联原需求 15,16,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07d / 06h · 已验收拉取到本机对话临时许可

宿主独立决定，拉取验收不自动授权。核对标签、摘要、原任务、尝试、验收标准与证据，再查清单和最新决定。许可仅在当前适配器与同一账本有效，撤销无需联网，旧决定不得覆盖新决定。只手选简单本地明确标签，保留既有合成模型自动选择。每轮单独授权，撤权保留历史、断开引用；检查临时许可和历史冷备。A10 与预检同步。110 项、R2 连续性、迁移 7 项、JS 411、Chromium 对话/对照/草稿/目录/精确标签许可五套通过。只运行回环合成服务，未接实机授权界面、真实 Ollama 或 GPU。

关联原需求 02,03,15,20,29,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06i / 50e · 登记前选模许可竞争

复现页面选择后同名重授，旧请求曾在未见许可下登记为待授权，未派发推理。工作台自动及手选均携带所见模型和许可版本，精确标签强制核对，旧合成调用保留兼容。拒绝后保留文字，提示先查轮次、明确解除旧请求再重选，禁止自动补交。70 项、JS 411、Chromium v4_dialogue、v4_pull_permission、v4_compare、v4_drafts、b8_eight_journeys 通过，仅回环。

关联原需求 02,03,15,20,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04e / 07e · 已确认停止后的只读库存恢复

原拉取状态未知时拒绝恢复。旧尝试经所有者独立确认停止后，登记新库存核查任务，独立授权。领取前、租约内、验收时三次核对原标签与摘要，不 POST 或删除。首次缺失不消耗尝试，租约内换版保留 unknown 与租约，原下载仍记失败。核查验收凭证与拉取分离，另需 07d 宿主许可。冷备重算来源及验收证据，允许原任务事后撤销，篡改拒绝。A10 附预演与局限。129 项、迁移7、R2 连续性及预检反例通过。仅回环，不证明真实断点续传、权重完整或归属。

关联原需求 15,20,29,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05d / 52b · 恢复后清理冲突保护

两个合成反例曾在模拟独占声明下错误允许删除：原尝试已有已验收的库存恢复凭证，或首次清单查询期间新增同模型任务。现同时核对旧停止证据、同输入的活动或验收记录、关联恢复任务及租约；读取库存前和最终事务内都检查。独占存储仍是独立前提，无默认提供方。两例先失败再通过，相关 111 项、迁移7项通过。只用测试 HTTP 服务，无真实存储操作。

关联原需求 15,20,29,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10e · 独立修订并下载对话文字成果

从已采纳回复创建文字版，分离原文及本人修改。每版绑定来源任务、模型与回复摘要、前版，统一事件确认。支持重开、读取旧版另存、按版撤回与纯文本下载，不调用模型。拒绝跨任务、竞争保存、撤回后未重读即续写及前版篡改。保留撤回历史和已下载副本，限每版32 KiB，未保存编辑只留本页。冷备测试先验证关闭服务前不能备份，关闭后重开通过。67 项、R2 连续性、JS 411、Chromium v4_writing 四宽重开修订与导出通过。

关联原需求 05,07,08,15,16,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27c / 28d / 60h · 已核实解释定位与 R10 独立回归

复用旧目标目录标准化、逐项精确匹配。只列有效解释，匹配多条不选默认，回查原件后重新核对全部候选，退出竞争拒绝。不派发、不更改检索。目标绑定、认知等 34 项、JS 411、Chromium v4_documents 通过。
[R10 结果和复测命令](docs/research/V4-R10.md) 取独立远端 6da9f12，核心278、旧功能287、扩展旧模块225、JS411、迁移7、Chromium 19套含八路径、另3条文档路径、布局文档18、旧检索25、记忆工作流23、R2 连续性和固定双契约全部通过。运行后工作树干净。未包含 5842398 和本次增量，未触及实机及外部账号。

关联原需求 06,07,09,14,15,33,34,42,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25e / 14c · 续领预览分页与选择范围

保留每批最多64项，超过一页可前后定位，仅明确选择当前页任务。核对队列与交接包权威摘要、宿主预算、页码与页数。复用一个读取事务核实当前页程序与输入，换页清空选择，不后台派发。65 项实测末项单独续领，跨页、移位、非法页码拒绝。97 项、迁移7、JS411、Chromium v4_session 缩小页长核对换页与停止，v4_projects 通过。未验长时常驻。

关联原需求 15,16,23,27,28,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01c / 11c · 旧撤销与停机核实命令显式连接统一内核

旧 cancel、mark-interrupted 仅在显式 --unified 时走 task-control 已有实现。撤销不释放已派发租约。后者另需确认参数和受限标准输入的准确尝试、执行会话、证据摘要与明确停止核实，拒绝错会话、越界、替换操作与重复释放。无统一账本不创建、不回退；不改变未加参数的旧行为。70 项、迁移7项及预检通过，步骤见 V4-PREFLIGHT。未覆盖旧版任意命令派发或所有评价。

关联原需求 15,16,23,29,32,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-47e / 50f · 工作台核实异常执行停机

可写工作台核对当前尝试与修订，要求独立输入执行会话、完整外部 SHA256、确认停机并再次确认。错会话、超长摘要与取消确认保留两份租约。隔离对话最终落盘停机摘要，无额外模型调用。依赖所有者独立核实，未自动证明进程已停。Python 57、JS 411、Chromium 对话/目录/工作台三套通过，调整超长粘贴后重跑对话通过。

关联原需求 15,23,29,33,34,37,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-54c / 55c · 隔离回退复核任务及选择意图

先复现三个失败：手动与试用失败回退未拦未决任务，校验中新增未决任务未拦，手动回退误清新登记版本。现校验前后读取任务保护，选择事务核对 pending/trial。旧探针无实例配置，补空白合成配置保留原竞争断言，另测缺配置拒绝。七模块 123 通过，迁移 7/7。任务与选择分库，复核后并发启动仍需宿主约束，未做真实签名、切换或 Windows 验证。

关联原需求 23,30,37,39,41,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33b / 47f · 并发修订保留草稿与手工合并

页面内保留正文与理由，可主动核对最新有效记录及其原件，按新摘要重新确认提交，改字撤销确认。另一写入先到时不自动覆盖或重交。Chromium 真工作台模拟并发，核实第三版、合并到第四版、重载查前三版并撤回。资料与认知 33 项、JS 411 通过。仅在本页保留，刷新前须自行复制未提交内容，无自动分支合并。

关联原需求 03,07,09,14,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37d · 临时学习摘录及独立副本

先复现全角、空白和零宽格式夹杂的长摘录随摘要保留。新增 NFKC、大小写折叠及忽略空白与格式控制符后的完整原文、连续 32 字检查，失败不写标记。阈值是防误抄启发式，短摘录、改写与语义仍须本人判断。同源两任务逐一清场，第一份清除不影响另一份，全部清除后新冷备无测试原文。未销毁既有副本，未证物理擦除。Python 22、JS 411、Chromium 资料路径通过。

关联原需求 02,08,12,17,41，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-17b / 22c · 主体登记和本机预算时钟

先复现登记可在派发锁内并发完成、无效时间会清空用量并继续派发。节点和主体登记、检索与领取共享注册表锁，驱动调用仍在锁外。进程内预算一次决策只读一次时间，非有限值或倒退拒绝，窗口过期后也拦倒退。节点、离线协议、预算、接力和实验室七模块 28 通过。限本地主体，真实供应商计费和跨机能力待验。

关联原需求 18,23,24,25,28，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25f / 15c · 停止管家与领取提交互斥

注入记账时停止，先复现停止后仍调用一次驱动。宿主管家在最终检查到事务提交期间与停止互斥，停止先到则回滚领取、租约与预算，原包可再验。已派发则保留本项结果和用量，阻止下一项。锁不跨驱动调用。五模块 33 项及 Chromium 管家通过。仅适用于该本机管家，未接外部服务。

关联原需求 23,24,27,28,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06j / 08b · 多行提问与同题另选模型

对话输入及会话暂存支持 LF、缩进和空行，仍限 16384 UTF-8 字节。已采纳的首轮可手选另一许可模型，只复制原问题至空白新对话，不转发回复或引用。含 CR 的外部历史问题不显示该入口。须另登记、授权、执行和采纳。Chromium 核对发送的单条消息、双回执相同上下文、键盘操作与不覆盖已有草稿。Python 46、JS 411 和对照、暂存、对话、许可、局部恢复五套浏览器通过。仅合成双模型，未测真实质量。

关联原需求 02,15,20,22,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60i · R11 独立检出综合回归

[完整命令与范围](docs/research/V4-R11.md)。远端 622cedd87e9e46b426aac7fd1898174276605e74 较 6ad308c 前进 58 笔，运行后副本干净。核心 286、旧版 287、扩展 295、JS 411、迁移 7、R2 冷恢复、两套离线契约、20 套 Chromium 含八路径、另 3 条文档路径和可选依赖 18/25/23 通过。六组复查命令与实跑命令核对一致。e36a29f、7f71f15、004e23e 单列专项，未混入 R11。E3 未验。

关联原需求 23,30,37,39,42,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10f / 50g · 文字成果续修来源与撤回竞争

区分保存顺序 previous 与本次选择的 based_on。工作台保留来源摘要到本页草稿，提交时要求所选版仍有效且同一成果，已撤回则阻止续修。冷备按事件顺序复核，后来撤回不级联作废此前的独立版本。兼容无来源声明的旧版与自由输入，不能阻止手工复制文本。12 项 Python、411 项 JS、Chromium 文字成果撤回竞争和四宽检查通过。

关联原需求 07,08,14,15,16,33,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-44d / 48c · 多设备读数及历史

工作台直接使用只读快照，按设备序号与名称分列利用率、功耗、温度及显存。多设备不混加，失败后旧读数只在历史显示，历史最多 50 项指标，缺测与零分开。实际采集库配合成双卡探针、键盘及 320px 界面，含 8 条历史指标与设备名纯文本。Chromium 工作台、Python 14、JS 411 通过。无真实 3090 读数，亦不推导任务功耗。

关联原需求 24,26,29,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-57b / 58c / 61c · A10 最小披露预检

更新八路径前置证据至 R11 和后续专项。区分隔离测试与 Windows 集成更新管理进程 3.13+ 门槛。tests.probe_v4_a10 默认不读设备，另行授权的 Windows 参数才查询 nvidia-smi，仅保留匹配型号与白名单字段，不含本机路径，不判定 E3。Linux 3.12.14 默认实跑 unsupported_host、not_run，Windows 和设备返回值均模拟，未探测真实设备。七组 49 项通过、Windows 控制台 1 跳过，47×64 与八路径预检通过。

关联原需求 24,26,39,41,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-45b / 46b / 48d · 工作台分区定位与键盘返回

按本次实际界面补计算项目、成果、管家、目标、记录回查、耗时和设备采样定位。返回目录聚焦原按钮，不改会话地址、不发请求。试验发现已停止管家多出按钮，现隐藏其快捷入口并保持只读。Chromium 实验室、工作台、项目、资料通过，修正后再跑管家、局部恢复及实验室，JS 411 通过。320px 键盘跳转不丢计算输入，未测真实触屏。

关联原需求 15,26,27,32,33,34,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39d / 35b / 34f · 按本人目标逐条补标

核对推荐样本原件、独立判断并确认后才追加一条，保留旧标注和修订理由，后续选样排除训练原件。绑定推荐范围、目标版本和解释摘要，目标在写入前退出则拒绝。退出后既有证据可冷备，缺目标拒绝归档。Chromium 资料流程从四条补到五条、复用和撤回通过。恢复原有目标分支报错契约后 Python 34、JS 411 通过。限本人触发的本机监督学习，未证明长期自主成长。

关联原需求 03,04,07,11,14,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-32b / 51b · 认知状态变更逐次复核

原先改中间状态理由后重算外层摘要仍能载入。现按顺序复算历史每一步，拒绝理由、时间、摘要断链与终态后变更。界面展示历次决定，改变选择或理由撤销勾选。Python 35、R2 两份资料及撤回冷复验、JS 411、Chromium 资料路径通过，另验异常记录拒绝备份。这是版本一致性检查，不能证明作者身份或意见真伪。

关联原需求 03,07,08,09,14,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07f / 50h · 合成目录许可决定防过期

复现核验期间撤销被旧授予覆盖。工作台绑定最初展示的许可事件，事务内再次核对。另一窗口先授予再撤销，即使界面状态看似相同也须刷新。install-task 的 set_permission 首次可省略 expected_permission，已有决定时需传 catalog 或 inspect 返回的 permission_revision。宿主直接调用保留兼容，默认绑定本次检查前的事件。Python 37、JS 411、Chromium 目录、B2 和 B8 八路径通过。仅合成安装目录，实际标签许可仍是宿主独立入口。

关联原需求 02,20,21,22,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27d / 28e / 44e · 对话回执计量

从旧 Ollama 适配器与 Studio 复用 performance.capture/engine_response。完成聊天、核验版本与退出后，回复摘要覆盖白名单整数计数和纳秒耗时，回读按本轮计算解码速度。零时长不推测吞吐，旧回执仍可读。合成双轮与冷备复读，Python 58、JS 411，Chromium 对话及对照通过，修正大整数显示精度后另跑对话通过。没有真实引擎测速，不推导账单或任务功耗。

关联原需求 15,20,24,26,36,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-26b / 11d · MCP 超过百项的任务列表

task_core_list_jobs 返回 next_cursor，保持 installs_only 筛选并传入 cursor 可继续读取。以首次列表最后任务为边界，各页取当前状态，后加任务下一轮查看。拒绝错筛选、倒序和缺失锚点；提交开关只收布尔。101 项末页、取消和迟到登记实测。40 项通过，新增官方 FastMCP 进程内适配验证后 8 项复验通过，含官方 stdio 两种模式。SDK 有 lifespan 注解警告，无服务启动或远程验证。当前仍扫描全表。

关联原需求 18,23,25,26,30,31，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11e / 26c · MCP 同一时点核对任务与租约

先复现读取中途领取后返回无未决任务却存在活动租约。现状态、租约、工作流和安装许可共用一次权威只读事务，目录许可及事件也共用快照。升级门禁另查并标明 independent_recheck，不把展示值当许可。Python 79 通过，补空路径保护与单独门禁断言后重跑竞争和 Chromium 目录通过。仍限本机，文件与数据库不具跨存储原子性。

关联原需求 21,23,25,26,30,39，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09b / 29b · 原件检索翻页与清场

原先工作台只能到第 20 条。现按词和匹配原件版本核对页次，换词清除旧结果，清场后拒绝旧页。保留原 search 接口。41 条末页回查、纯代办排除，Chromium 21 行逐页定位并回查摘要，Python 35 和 JS 411 通过。页间不缓存原文，仍需扫描全部可查资料，未做大库性能验证。

关联原需求 06,07,10,12,15,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10g / 45c · 从工作台跨轮次定位文字版本

本人可按正文关键词查找，按保存顺序倒排，每页 20 条。结果仅返回版本引用，翻页核对查询和结果集合。定位重新读版本状态，保留页内编辑，已撤回版本不可定位。仍需扫描本地历史，大库性能未验。test_v4_writing、test_v4_dialogue、test_v4_compare、test_b3_dialogue 共 22 项，JS 411，Chromium v4_writing、v4_compare 通过，含双模型合成跨轮、并发撤回和四档宽度。未调用真实模型。

关联原需求 07,08,15,16,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60j · 独立副本 R12 回归

[命令、边界和结果](docs/research/V4-R12.md) 固定在 a1ba504，工作树干净。核心 303、旧功能 287、扩展 299、JS 411、迁移 7、Chromium 20 套另 3 路径、可选依赖 18/25/23、R2 冷恢复、双离线契约与追溯通过。存在 lifespan 注解警告。43e3fb1 起单验，本轮未实机，未证明全入口等价。

关联原需求 23,30,37,39,42,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-31b / 32c · 保存本人判断时的对照记录版本

在对照两份来源后填写理由并确认，只把第一条标为存在矛盾。写入时同锁复核双方版本，对方已撤回或退出则拒绝。保留当时对方的版本引用和状态变更历史，页面区分旧文字与现状，冷备校验对照版本仍存在。不自动裁决真伪或变更第二条。test_v4_notes、test_v4_goals、test_v4_retrieval、test_c2_c7_c9_workflow_cognition、test_v4_portability 共 31 项、JS 411 和 Chromium v4_documents 通过，含提交前退出、事后修订和错误引用。

关联原需求 07,09,14,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-62b · 用摘录副本找回本机选区

本人选择本地副本并点击恢复，浏览器只用现有有效记录构造请求，重新生成摘录核对完整字节摘要，全部一致才替换勾选。超限、无效 JSON、版本变化、内容不同保留原选择。不会上传副本或新建记录。test_v4_notes 12 项、JS 411 和 Chromium v4_documents 通过。限同一批仍有效记录，不支持异机导入。

关联原需求 03,07,08,15,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35c / 36c · 库增长后仍可按已存样本核对草稿

新增 21 行别名命中可复现草稿试算被对照窗口截断拒绝。改为核验解释来源并按已存标注定位原件，复用冷备中的原件去重和逐条绑定检查，返回前复核解释版本。未扫描无关资料，分类时退出则拒绝返回。test_v4_retrieval、test_v4_goals、test_v4_notes 和 test_c2_c7_c9_workflow_cognition 共 30 项及 R2 冷恢复通过。整库对照和补标仍保留截断保护，未证明跨生成模型迁移。

关联原需求 03,11,13,14,15，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34g / 36d · 另测样本逐种核对草稿建议

独立评估同时把未训练的原文当作草稿，分别统计近邻、朴素贝叶斯和界面建议的正确、误中、漏掉与不确定，超长单列不截取。合成 4 份中 1 份超长，另 3 份两个分类器各对 1、误中 1、漏掉 1，最终建议对 1、漏掉 1、弃答 1。反转评估标签不改变选法，未保存标签。test_v4_retrieval、test_v4_notes、test_v4_goals 共 29 项，JS 411 和 Chromium v4_documents 通过。不能推断真实写作准确率或通用元学习。

关联原需求 07,11,13,14,15，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25g / 47g · 停止后按原勾选范围查账

宿主只在会话内保留最近一次选择与批次号。工作台可按需核对当前项目这一批的统一账本状态，读取前后复核批次，拒绝旧会话、错项目和任意加项。停止后仅允许查账，已勾选不代表已派发。重开宿主须查任务清单。test_v4_continuation、test_v4_lab、test_v4_budget、test_v4_handoff 共 27 项、JS 411、Chromium v4_session 通过，320 像素实测运行中、停止后待验收与未派发并存。限本机差值计算。

关联原需求 16,23,27,28,29,30,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03f / 07g · 固定整批选择和目录快照

两项先失败后通过。合成安装执行前复制逐项选择，首项派发后即使调用者回填尾项新授权版本也拒绝沿用，原首项留待验收，尾项由本人重新选取。许可、许可版本及进度改在同一账本快照读取。test_v4_queue、test_task_install_writes、test_a3_ollama_bridge、test_v4_dialogue 共 59 项，迁移 7 项，Chromium b2_model_center_queue、v4_catalog、v4_pull_permission 通过。未使用真实模型。

关联原需求 20,21,23,30,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04f / 07h · 队首已有精确版本时沿用原任务只读核验

受信宿主可在 already_present 后由本人确认，以原任务指纹和未用授权版本改授库存检查。派发前后及独立验收核对精确标签、摘要和原授权，未派发前缺失不自动拉取，推理另授。回环五项中首项只 GET，重开验收后重选其余四项才 POST。原授权摘要损坏拒绝冷备。test_a3_ollama_bridge、test_v4_queue、test_v4_dialogue、test_instance_archive、test_v4_preflight 共 58 项、迁移 7 项和 Chromium v4_pull_permission 通过。[步骤](docs/research/V4-PREFLIGHT.md) 仅供隔离宿主，未接真实模型中心，未验证实机续传。

关联原需求 20,21,23,30,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06k / 47h · 登记断线后找回原轮次

历史读取可在同一快照标出原请求，页面同时核对正文、线程、父轮、期限、选模和许可。无法确认时冻结输入和选模，引用追问不再丢弃原请求，可按原编号重试或明确新开。超出 16 KiB 提前提示。test_v4_dialogue、test_v4_drafts、test_b3_dialogue、test_v4_compare 共 20 项、JS 411、Chromium v4_dialogue、v4_drafts、v4_compare、v4_room_recovery 通过，含服务端接收前后两次断线与同文不同编号。原请求仅页内保留，整页重载后需核对历史。

关联原需求 03,15,16,22,30,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-28f / 33c · 把旧知识修订的正文恢复能力接到资料页

沿用 knowledge.restore 追加版本和原版本核对规则，不接入旧库。仅有效记录可载入旧版，替换草稿需确认，保存时由服务端从核验历史取正文并记录来源版次。保留原件、变更理由和被替换版本，不恢复标注和状态。重复恢复、过时请求、撤回后提交以及篡改版次拒绝。test_v4_notes、test_v4_retrieval、test_v4_goals、test_knowledge_migration 共 36 项、JS 411、Chromium v4_documents 通过，补验恢复不复活标注和错误版次 2 项。未读真实私人记录。

关联原需求 03,07,08,09,14,34,37,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-40c · 从工作台查找有效记录

按本人核实的事实、解释或意见筛选，字面匹配当前有效正文，按新到旧每页 20 条。沿用旧检索的内存 FTS5 与短查询直接匹配。命中只返回记录及版本引用，两次核对选择集，定位前回查原件并再核对版本。无持久索引，撤回和跨页换版拒绝。test_v4_notes、test_v4_retrieval、test_v4_goals 共 31 项、JS 411、Chromium v4_documents 通过，覆盖并发撤回、跨页、特殊字符和键盘定位。大库和跨项目仍待验。

关联原需求 03,06,07,09,15,33,34,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27e / 60k / 61d · 独立副本 R13 扩展旧管家与知识回归

[完整命令和证据](docs/research/V4-R13.md) 固定 d30a782，工作树干净。核心 312、旧版 287、扩展 299、JS 411、迁移 7、Chromium 20 套及文档 3 路径、可选依赖 18/25/23、R2 和双契约均通过。另旧管家 79、独立 OpenAI Agents SDK 8、PydanticAI 8、旧知识迁移 6 及索引 6 通过。MCP 有 lifespan 注解警告。62d53de 和 91e4548 单验。隔离脚本无云端推理，不代表常驻服务或实机通过。

关联原需求 03,07,18,23,27,28,30,37,39,42,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18b / 20b · 官方固定版本双样本回放

Codex v2 单答复离线子集同时核对 full 与 notLoaded、线程轮次、根轮和客户端标识、秒与毫秒边界。拒绝摘要视图、混入其他项与倒置时间。Claude 增加独立事件编号、非负有限报价类型检查，报价不作真实账单。新用例修复前 13 个断言失败及 1 个错误，修复后 test_v4_offline_receipts、test_v4_acp、test_v4_nodes、test_v4_handoff 共 26 项通过。固定 18a 官方五份 schema 校验 12 个通知，20a 官方解析器独立读取两对消息。未启动真实客户端。

关联原需求 18,23,25,30,31,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-21b / 23e · 双节点离线对照核实交接包原任务

宿主调用 offline_receipts.compare_checkpoint，独立提供交接包摘要、完整开发版本及清单摘要。回放后按任务编号和请求字节摘要查验本机权威快照。并发撤销、错任务、换请求或过期快照拒绝，已验收任务保留自己的成果。仅返回摘要与本机状态，不推断节点身份、真实投递、费用或内容正确。test_v4_offline_receipts、test_v4_handoff、test_v4_continuation、test_a5_handoff 共 32 项及双固定版本离线探针通过。

关联原需求 16,18,23,25,30,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01d / 11f · 从旧队列命令登记并执行指定差值任务

[命令及输入](docs/research/V4-PREFLIGHT.md) 中 enqueue 和 work-once 显式 --unified 复用 cpu.command，按项目登记，授权后凭任务、修订和指纹执行一次，结果留待验收。拒绝命令参数、改操作、错项目和重复 JSON 字段，不回退旧队列。test_task_migration、test_task_writes、test_task_install_writes、test_v4_cli_imports、test_v4_projects、test_queue 共 74 项、迁移 7 项通过。限隔离差值，未开放任意命令。

关联原需求 15,16,23,28,30,31,32,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-26d / 11g · MCP 翻页按需保留当前页

逐条核验统一账本，仅保留本页和游标边界。跨页仍读当前状态，首查后新增项留给新查询；即便首屏外损坏也拒绝。test_task_mcp、test_v4_mcp_client、test_task_migration、test_t4_workbench、test_task_install_writes 共 58 项、迁移 7 项通过，MCP 注解仍有警告。python3 -B -m tests.probe_v4_listing 在隔离 512 项中查询首 10 项，核对内容一致，tracemalloc 峰值全列表 247154 字节、分页 15654 字节。仍扫描全表，不代表 RSS、速度或实机功耗。

关联原需求 18,23,26,29,31,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-26e / 44f · 按任务回查尝试耗时

工作台任务卡、MCP 标准输入输出与 FastMCP 共用按任务查询。仅取原账本内指定任务的尝试、总数和时长，不查整机读数，不回显输入或推断成本。界面复核任务现状与最近尝试编号。test_v4_telemetry、test_v4_mcp_client、test_task_mcp、test_t4_workbench、test_b5_b7_telemetry_collab 共 18 项，JS 411、Chromium task_core_workbench 通过。含第 11 项以前的尝试、320 像素键盘操作。MCP 注解警告仍在。

关联原需求 15,23,24,26,31,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-46c / 48e · 触控尺寸与授权详情可达性

Linux Chromium 粗指针模拟初始 320px 发现 37 处尺寸/位置不合测试目标，展开授权版本后目录按钮宽 449.25px。限定统一工作台单列换行，粗指针可点目标至少 44px，复选框可通过整行标签切换。v4_touch 在 320/390/820/844 宽校验初始布局，320 下点按目标确认与取消勾选、清空输入、84−37 一次授权执行并独立输入 47 验收，各步检查可见控件边界。另 task_core_workbench、b8_eight_journeys、v4_dialogue、v4_documents 和 JS 411 通过。未验实体触屏、软键盘及系统缩放。

关联原需求 15,32,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06l / 45d · 对话原文查找与分支往返

仅在本页历史快照按提问、可见回复或编号做字面查找，最近在前每页 10 轮。同线程按完整任务编号在上轮与直接追问之间双向定位，返回查找保留关键词。未改历史权限、引用选择或引擎输入。v4_dialogue 在 320 宽验证键盘跳转、两条分支、拒绝后回复不可搜而提问可搜、已采纳回复定位、未提交文字保留、11 条带标签样本翻页且不执行。v4_compare、v4_writing、v4_touch 及 JS 411 通过。全量历史仍需读取，非大库性能证明。

关联原需求 03,15,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06m / 47i · 撤销、失败和过期问题可重新起草

许可仍有效时可只取本轮提问，或明确恢复同线程、同许可、同模型回执的已采纳上轮引用。不带被拒回复，不替换非空草稿、引用或待核请求，不自动登记或执行。含回车符的外部提问暂不提供复制，以免文本框静默换行转换。Chromium v4_dialogue 验证撤销与拒绝、两种恢复、保护已有文字和引用、换许可后入口消失、无额外模型调用。Python 对话 13 与 JS 411 通过。

关联原需求 03,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35d / 39e · 单独停用一组学习标注

补标后显示上次所用目标当前是否已调整或退出。目标退出阻止用其补标，不自动清除本人长期标注。可明确填写理由确认，按当前版本单独停用全部标注，保留解释正文、别名、目标、原件和历史。沿用 32 次修订上限，满额只能通过记录状态停用整条。检索、笔记、目标 Python 共 31，通过过时版本、无效确认、目标退出、停用后复用及补标拒绝、冷备重建。Chromium v4_documents 实测 5 条停用、理由改动重置确认、刷新回查及后续整条撤回，JS 411 通过。不代表自动学习或消除外部副本。

关联原需求 02,03,04,08,11,14,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-31c / 35e · 检索原件单处复用已有标注

在长期资料核对原件后手选已存标注。仅复读定义来源、冻结样本和选中原件，逐项验证输入、成果和位置。训练原件与同内容副本、临时资料、原词同时命中均拒绝，特征与训练重复则弃答。不自动过滤、改文或增加标注。Python 检索和笔记 26 项含整库超 20 处、禁止整库扫描下独立复用正负样本及重复特征。v4_documents 真实浏览器选中 IR 红外光谱提示可能误中、改选清除，JS 411 通过。原检索仍读库，整库训练与对照上限不变。

关联原需求 06,07,11,13,14,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60l / 61e · R14 远端独立副本复测

[九组命令与结果](docs/research/V4-R14.md) 固定 6411848，核心 322、旧 287、扩展 299、旧管家及两框架 95、知识 12、可选 18/25/23、迁移 7、JS 411、Chromium 21 套及另三条文档路径通过。核对 R2 冷恢复、512 项分页探针、两份官方离线协议，前置检查仍 E3 未验。运行后工作树干净，保留 Pydantic Settings 的 lifespan 警告。ecb759d 起仅按专项记录。

关联原需求 15,23,32,33,34,40,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-24a / 25h / 52c · 双进程竞争与落盘后断点

两个独立 -S 子进程经同一包预检，选不同原单后同时续领。首次合跑暴露测试假设错误，胜方尚在执行时拒绝原因为未决工作，已交回时则为断点过时。只接受这两种明确拒绝，检查败方未经领取、更新断点后可续领且预算实扣两次。连续 8 次竞争通过。另一子进程写出文件但未交回执即退出 73，超时变未知，孤立输出不算成果，原资源保留，核对进程退出后按会话证明停机，原扣费单位不退，剩余 1 单位只能续领一项。接力、节点、A5 和续领共 28 项通过。这里是本机测试单位，无真实账号或费用。

关联原需求 23,24,25,27,28,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23f / 50i · 本机计算换版在接力核验中要求重授

复现换版后 4 个旧授权仍列为可续领的问题，原执行端会拒绝。核验快照对固定本机差值节点一次读取程序摘要，旧版列为需授权，不改包和账本。仅重授一单后新包只列该单可续领，旧包拒绝，实际消耗 1 个隔离预算单位。续领、接力包、节点、A5、项目、离线回执共 49 项和迁移 7 项通过。未覆盖外部程序或证明 Git 身份。

关联原需求 02,23,25,28,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23g / 26f · MCP 默认交接包摘要复查

task_core_handoff 保持仅给 revision_ref 时原样出包；提供完整 40 位开发版本与 package_digest 时重新生成默认包并按同一快照返回待授权、待验收、资源未决等实时分类，不接收原文、账号或授权指令。不同版本、过时摘要及额外字段在 stdio 接口拒绝。A10 增补只读复查与边界。官方 Python MCP 客户端两种启动模式、FastMCP、既有 MCP、接力、续领及离线回执共 44 项通过，补测 FastMCP 旧调用后三项客户端复跑通过，保留 lifespan 警告。仅适用于无自定义说明的默认包，不能验 Git 身份，不接真实远端。

关联原需求 18,23,25,26,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-19b / 52d · ACP 文本流异常帧拒绝交回

先复现末行缺换行、同一结果中两种停止理由、更新附带非有限数仍进复核。与离线回执共用逐帧严格 JSON 解码，并检查 ACP 换行边界。四个独立合成子进程用例还含片段后直接断流，均须未知且保留资源，原撤销通知仍不作已停止证明。ACP、节点、离线回执及 A5 共 31 项通过，固定 Codex 12 条与 Claude SDK 探针通过。未连接外部账号，未证明原生客户端兼容。

关联原需求 18,23,25,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-26g / 50j · MCP 本机请求与通知分离

复现开启隔离计算登记时无编号通知等被当成请求处理。仅接收完整 UTF-8 换行帧，单行含分隔符最多 1 MiB，超长整行跳过，重复字段、非有限数、非法编号、混合请求与结果均不调用工具。真实子进程验证异常后 ping 正常、无任务落账、独立合法编号 0 仅登记待授权。MCP、官方客户、ACP 与离线回执共 35 项通过，固定 Codex/Claude 探针通过。A10 已说明 stdio 范围，未接远端或真实账号。

关联原需求 02,18,23,25,28,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03g / 04g · 合成目录原排队项重授

固定清单、节点、程序摘要与任务指纹未变且未尝试，只有授权先到期而登记仍有效时，可核对原期限后明确重授至登记截止。按旧版号竞争仅一次生效，位置不变，旧队列快照拒绝，不自动复制、验收或许可。目录和安装写入 22 项、Chromium v4_catalog 五项中间一张到期、对话框取消及确认、五项复核、JS 411 通过。此处仅合成清单，未操作真实引擎。

关联原需求 15,21,22,33,34,35,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04h / 07i · Ollama 回环传输不完整不交回

新增 5 个 HTTP 反例均先复现，重复库存字段曾触发 POST、末行断开与双状态曾误认拉取成功、有效 JSON 但少于声明字节数的拉取及生成曾进复核。严格解码库存、清单、生成与 NDJSON，读完整体后才记下载完成，异常按未知保留资源。回环 A3、对话、目录、离线回执 66 项及 Chromium v4_pull_permission 通过。无真实权重或真实引擎，待 E3。

关联原需求 15,20,21,22,35,36,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01e / 04i · 旧 Ollama 入口与统一桥核对完整响应

旧适配器和下载回环先复现 8 个反例。共用独立脚本可用的严格 JSON 对象解码与声明长度检查，旧下载等待读完而非一见成功即返回，拒绝双终止、迟到错误及短包，保留原进度计量。A3、旧适配器、个人模型及连续对话组 215 项通过。补齐 Studio 工具读取后另测 105 项含同一回环用例、Studio、恢复、模型资产和官方安装模拟，组间有重叠。未走外网或真实安装。

关联原需求 15,20,21,22,32,35,36,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05e / 52e / 54d · 删除前落账与断线后只读复查

先复现删除回执丢失未阻止重启和引擎报成功但标签仍在。统一桥在原独占和引用保护之内，先落请求事件和元数据再派发，按原尝试仅一次，复读库存后才报标签不存在。未决时保护 GPU、重授、备份与升级。宿主独立确认清理停止后只读复查，原版本仍在则明确保留。旧入口同步核对删除短包和错误。A10 补充边界，无默认独占提供方，未删除任何真实模型。

初跑 104 项有两项升级门禁越界读事件，已修为同一事务投影未决元数据，平时按事件复核，结清后按原停机记录恢复。原约束未放宽，重跑 104 项和另 33 项通过，迁移 7、JS 411、Chromium task_core_workbench 通过。

关联原需求 02,08,21,23,32,37,39,40,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09c / 37e · 纯代办按原任务查看和清场

文本类纯代办明确提示未清场前仍保留内容。确认代办结果后可单独查看，按原件与成果摘要、勾选和二次确认清除该任务的原件及解析结果，不保存抽象经验或进入检索。只保留任务、来源代号、版本与核验信息。新任务同源分开保存，旧请求原样重放，旧共享对象拒删。中断保留升级和备份保护，重新确认后继续。其他任务、已有备份和物理介质不在清除范围内。

清场、B4、来源、CSV 共 27 项通过，补旧共享反例后清场 12 项通过，JS 411，Chromium v4_delegation 在 320 宽验证选文件、核对、收起、检索隔离、取消、中断、重新打开与完成。独立 R15 固定在更早的 b258121。

关联原需求 02,06,08,09,12,15,17,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37f / 47j · 旧共享原件提前提示

在资料摘要同一批次按输入对象标识统计引用数量。旧临时学习或纯代办多单共享时，解释无法单独清场，仍可核对代办结果。只取消不应提供的清除动作，未提交临时摘要仍可按原流程核对撤销。清场命令保留原事务内复核。Chromium v4_delegation 实测两类旧共享双单、纯代办查看及新独立原件中断恢复。清场、笔记、B4 共 27 项和 JS 411 通过，未实现多单共同清除。

关联原需求 02,06,08,12,17,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27f / 60m / 61f · R15 远端独立副本扩展回归

[V4-R15](docs/research/V4-R15.md) 固定 b258121，核心 340、旧版 287、扩展 299、旧工作区 167、资料库 73、旧管家与框架 95、知识 12、JS 411、迁移 7、Chromium 21 套及另三条文档路径通过。811a200 起另验，暂缓切换。

关联原需求 06,08,15,23,32,33,34,40,42,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37g / 40d · 清场后主动查找学习经验

按本人输入的短语查找已有清场回执且原件与解析件都已移除的抽象经验，每页 10 条，结果变动须重查。默认仅返回定位信息，主动查看再复核回执。未提交、中断清场与纯代办不参与。未自动学习，也不把抽象经验当原件。tests.test_v4_clearance、tests.test_v4_notes、tests.test_b4_documents_assets 共 28 项、JS 411 项、Chromium tests_browser.v4_documents 通过，含原文隔离、定位与改词清空。

关联原需求 03,12,15,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-29c / 30e / 31d · 表格原文按单元格查找

修复带引号、换行的 CSV 在 JSON 转义后漏检、序列化标点误中。CSV、可见 XLSX、DOCX 表格均按各单元格字面匹配，返回从 1 开始的列号，保留原逻辑行号、原件摘要及行回查。未改旧持久记录。布局环境 tests.test_v4_xlsx、test_v4_docx、test_v4_csv、test_v4_notes 共 30 项，JS 411 和 Chromium tests_browser.v4_csv 通过。别名实验独立核对。

关联原需求 06,07,10,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34h / 35f / 38b · 按真实单元格核对别名并保留旧标注历史

别名对照、目标选样与标注复用按解码单元格判断，旧版本冷备仍按原格式核验，实时判断须重新满足字面命中。布局环境 retrieval、notes、csv、docx、xlsx 共 43 项通过。python3 -B -m tests.probe_v4_table_history 需 c352878 历史对象，实际旧写入器生成的 4 条序列化误命中成功恢复，新对照 0 条，草稿拒用，单独停用后再冷备复读。R2 continuity 通过。未证明长期真实训练效果。

关联原需求 03,07,08,11,13,14,17，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39f / 45e · 目标分支与补标双向回查

按目标修订链的摘要定位分支来源和补标时的实际版本，支持从已退出目标返回独立分支或仍有效的标注记录。只定位当前快照，不重新授权。Chromium tests_browser.v4_goals、tests_browser.v4_documents 与 411 项 JS 通过，覆盖父目标恢复后分支、退出后仍可定位第 3 版、补标后退出回看第 1 版和单独停用。

关联原需求 03,04,11,14,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-08c / 44g · 同题回执计量与原轮次定位

离线对照读取各自已验收回执内的输出、输入、解码速度与耗时，区分零与缺测，支持定位原轮次。不自动排名，不推算费用。tests.test_v4_compare、test_v4_dialogue 共 14 项，JS 411 及 Chromium tests_browser.v4_compare 通过，使用合成回环响应。R16 独立副本固定 a5ac033，新增宿主检查发现 CLI 延迟导入不兼容，尚待修复。

关联原需求 15,20,22,26,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01f / 56b / 63a · 修复 R16 宿主检查误拒绝

独立 a5ac033 的 67 项宿主等专项有 4 失败、1 错误。legacy_controls_ready 仍取 CLI 顶层 draft_review、knowledge，两项已延迟导入，导致未抵达子进程核验即失败。CLI 与宿主共用按命令解析函数，核实来源、对象身份及签名，不运行评审。测试替换绑定、错误参数和统一账本拒绝抢先调用。tests.test_commercial_advice、commercial_protocols、runtime、services、resource_envelope、host_check 共 68 项通过（含模拟超时），test_v4_cli_imports 2 项与迁移 7 项通过，未改候选或实机。

关联原需求 23,32,39,40,42,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-38c / 39g / 62c · 升级后学习、撤销模型许可与分开退出

python3 -B -m tests.probe_v4_continuity 通过。用 b137022 写入合成实例，V4 恢复并更换合成模型许可、修订原解释。分支目标使用原解释的 4 条标注选样并追加第 5 条，撤销全部许可后恢复核对草稿结果及摘录，目标退出不连带停用标注，随后停用标注。第 4 次恢复核对退出、旧请求拒绝和 0 许可。未推理，未证明跨生成模型训练。

关联原需求 02,03,04,08,11,13,14,20,40，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09d / 45f / 62d · 资料目录与关联记录及成果定位

在本页元数据中按来源代号、版本、任务编号查找，按保留方式和收录、清场进度组合筛选，每页 10 条。按任务定位对应记录、成果历史或已撤回版本，不提供额外下载或恢复授权。JS 411 和 Chromium tests_browser.v4_documents、v4_csv、v4_delegation 通过，含 11 条纯代办翻页、清场筛选、键盘定位与撤回后不可下载。

关联原需求 06,07,15,16,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27g / 60n / 61g · R16 旧入口回归与修复后分版复验

[R16 记录](docs/research/V4-R16.md) a5ac033 核心 346、旧 287、扩展 299、浏览器 22 套及三条可选路径、JS 411、迁移 7 通过，另补 28 项旧任务及记忆相关测试。保留宿主 4 失败、1 错误与框架退出告警，框架低并发独立重跑 8 项未复现。修复版 02cfaa3 另验 84 项通过、交付 33 通过 3 Windows 跳过、版式及 OCR 协议等 40、流式 9、双回执浏览器、JS 和迁移通过。未做同版全部重验，未达 E3。

关联原需求 06,08,10,15,23,27,30,32,39,40,42,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-28g / 30f · 旧资料库 Linux 原生 OCR 复验

b10862f，独立 venv 按 requirements-ocr-lab.txt 安装 wheel，pip check 通过。以 python -B -m docs.research.experiments.fetch_public_ocr 取得固定 87416418 三份公开语言包，按大小与 SHA-256 复核。再用同目录的 ocr_probe 和 ocr_batch_probe 模块传入该目录与 --output，见[图片与扫描页](docs/evidence/ocr/v4-b10862f-linux.json)、[中断与 32 页](docs/evidence/ocr/v4-b10862f-batch-linux.json)。Tesseract 5.5.4 CPU 合成样本三语去空白相符，图片仅英语逐字一致，三份模糊样本全空。提交前后中断游标 0/1，续跑 2、3 页，重放幂等，32 页回执齐全，仅抽查 1、16、32。旧候选无权威，未接统一收录，不能当作原文核实或 E3。

关联原需求 06,07,10,30,37,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30g / 50k / 58d · 可复开实验工作台按原件授权

tests.v4_lab 启动可重复指定 --trusted-document 格式=摘要，限明确核准的合成 PDF、DOCX、XLSX，默认空，不继承上次许可。登记、展示可操作性、授权、续授和执行按具体原件核实。详见 [V4-PREFLIGHT](docs/research/V4-PREFLIGHT.md)。固定布局环境 16 项、JS 411 和 tests_browser.v4_lab_documents 四进程 Chromium 通过，重开时同格式错误摘要拒绝，三种原件逐字节回取核对。无系统级沙箱保证，未启用扫描件。

关联原需求 02,06,07,10,15,17,32,34,41,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-51c / 53c · 冷备复核被拒收的解析结果

已在一次性实例复现拒收结果被改写却可建立备份。现核对每笔历史结果的尝试编号和摘要，三种保留方式均拒绝损坏或缺失结果，已提交清场的验收结果仍按清场回执处理。tests.test_v4_sources、test_v4_clearance、test_instance_archive 共 33 项及 R2 四次冷恢复通过。拒收正文不加入检索。

关联原需求 06,07,08,17,37,40,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37h / 47k / 51d · 允许本人单独清场已拒收的临时和纯代办资料

限定单次已结束尝试与本人拒收回执，核对任务、输入和结果摘要后明确确认。保持失败状态和回执，不建学习记录，不碰长期资料、共享输入和既有备份。事件提交前和删掉原件后模拟中断均可恢复，冷备只在完整清场后允许缺少相应结果。tests.test_v4_clearance、test_v4_sources、test_instance_archive 共 34 项，JS 411 和 Chromium tests_browser.v4_delegation 通过。解析器拒绝尚需另验。

关联原需求 02,06,08,12,17,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37i / 47l / 54e · 解析失败且没有输出时的原件清场

核实唯一尝试和解析器退出证据，临时学习或纯代办本人确认后单独移除原件，不把退出凭证记作解析成果。无输出时另用任务级待清场标记保护升级，门禁不读输入摘要或正文。模拟事件写入前、删除原件前、清除标记前中断，均可继续。UpdateHold、v4_sources、v4_clearance 共 31 项，迁移 7 和 JS 411 通过。Chromium v4_csv 运行中备份被日志保护拒绝，关闭工作台后冷备复读通过。未知执行和长期原件不开放。

关联原需求 02,08,12,17,30,34,37,39，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10h / 46d · 文字成果两版对照

同一已采纳回复下，单次只读快照核实两个不同、未撤回的文字版本。浏览器再核对来源、摘要，标出首末差异之间的范围及字节数，切换版本清空旧对照，正文一致时明确说明。不替换编辑中的草稿或调用引擎。tests.test_v4_writing、test_v4_compare 共 6 项，JS 411、Chromium tests_browser.v4_writing 通过，含跨轮次、撤回竞争和纯文本显示。

关联原需求 07,15,16,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09e · 读取期间变更资料选择即取消登记

Chromium 延迟 File.arrayBuffer 后改动来源再改回，修复前捕获了提交。现将本次选择和读取时的来源、版本、保留方式绑定，任一改动即取消，要求重新确认。node --check 与 tests_browser.v4_documents 全程通过，三类字段各自改回均无提交，随后正常登记与原件核对通过。仅合成文件和本机 E2。

关联原需求 02,06,07,17,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23h / 26h · 管家核对本机默认接力包

宿主固定版本，本机所有者可查看全账本默认摘要，刷新后粘贴复核。只返回摘要、版本、未决标记与分类计数。缺摘要、错误会话、覆写版本和账本新增任务后旧摘要均拒绝，查询前后数据库字节相同。续领候选仍需复查权限、资源和预算。tests.test_v4_continuation、test_v4_handoff、test_v4_mcp_client、test_a5_handoff、test_b5_b7_telemetry_collab 共 28 项通过（Pydantic 注解警告），node --check、tests_browser.v4_session 320px 复核和原续领停止通过。无外部身份核验、传输或执行授权。

关联原需求 02,23,25,27,30,33,34,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-45g · 旧模型资产按单字段筛选并清除旧勾选

复现 ggufgguf 跨文件名和格式误命中，及更改关键词后等待 200 ms 期间旧批量按钮仍可用。现分开匹配名称、格式和摘要，跳过空页读取，输入即撤销旧结果显示和翻页，作废旧查询响应。tests.test_model_assets、test_studio_personal_models、test_studio 共 238 项，JS 411 项，tests_browser.studio_smoke 覆盖从重试到筛选、移入回收站与恢复。合成 model_asset_benchmark 验证 128 MiB，100001 项空查询及 sample-123 的 12 次中位数约 50、162 ms。负载不同，不推断加速比。未用真实模型。

关联原需求 15,21,33,34,37,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-27h / 60o / 61h · R17 独立回归与八路径边界

[完整命令与计数](docs/research/V4-R17.md) 固定 bf4df25，147 个 Python 测试模块，首次 1663 通过、1 项旧交付超时、7 项 Windows 跳过。同版原阈值独立重跑该组 24 项通过，累计 1664 通过。JS 411、迁移 7、Chromium 主组 22 套和旧组 7 套、可选文档、冷恢复和离线契约通过。另记录模型目录、资料库负载及管家两次唤醒间三段短窗。test_v4_preflight 与追溯探针通过。后续 187d8d7、66e559f、371612d 仅分项验证。整体不可实装。

关联原需求 08,15,16,21,23,24,25,27,29,30,32,37,39,40,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34i / 36e · 逐例核对检索和草稿评估

按提交次序返回两种检索方法、近邻、朴素贝叶斯和草稿建议的逐例判分，超长单列跳过。工作台从判分直达原出处的标注控件，改标清除旧判分。tests.test_v4_retrieval 13 项核对共错、弃答、逆序、逐例合计及不回传正文或任务号。node --check 和 tests_browser.v4_documents 完整通过。未存评估标签，未证明跨生成模型迁移。

关联原需求 07,11,13,14,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35g / 36f · 整库对照超限仍可单处另测

核对原件后可先独立给出相关或误中，再对所选位置核对两种检索与草稿分类结果。仅复用已核对标注及一处原件，重复特征、非布尔判断和原件不符拒绝，改选清除旧结果。tests.test_v4_retrieval 与 test_v4_notes 共 27 项通过，整库超限且禁止列库时仍通过，另测标注不落盘。node --check 及 tests_browser.v4_documents 通过。不能证明用户未曾看过建议或通用迁移。

关联原需求 02,07,11,13,14,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06n / 08d · 采纳后回查输入

本机回查已采纳轮次的多轮输入，复用双回执核对，按同一账本快照验证祖先和上下文摘要。旧记录无摘要不开放。tests.test_v4_compare、test_v4_dialogue、test_b3_dialogue 共 19 项通过，加损坏祖先断言后复跑 compare 通过。node --check 及 Chromium v4_compare、v4_dialogue 通过，移除引擎后回查三条消息与合成回环请求逐条相同，收起清空显示，调用数不变。未跨模型转发。

关联原需求 02,03,15,20,22,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10i / 47m · 文字保存丢回执后精确回读

模拟写前断网与已保存后中断响应。原版第 4 版已保存仍显示未确认。现只读核对预期版序、前版、续修来源、原轮次、摘要及完整正文，未匹配保留编辑，已匹配说明内容一致，不推断其他操作者身份。刷新失败单列。tests.test_v4_writing 5 项、node --check 和 Chromium v4_writing 通过，两次主动保存对应两个请求，仅新增一版，撤回竞争仍拒绝。

关联原需求 15,16,30,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10j / 47n · CSV 成果丢回执按操作回读

已落账后中断响应，原界面只报未确认。现按保存、撤回、历史另存分别查状态。写入核对原任务、汇总摘要、前版和恢复来源，再从可下载的有效版校验正文摘要与版号。撤回只读对应状态。复用资料面板摘要核验。tests.test_v4_csv 7 项、node --check、Chromium v4_csv 和 v4_documents 通过，三个写操作分别丢回执各只发送一次，撤回后不能下载。

关联原需求 07,15,16,30,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18c / 20c / 21c · 离线清单核对独立事件编号

既有清单兼容并标明未核事件。新增每侧可选 event_refs，Codex 只接受完整 client_turn_id、root_turn_id、item_id，Claude 只接受完整 assistant_uuid、result_uuid。按项目受限标识格式校验，不回显编号。分别替换五个编号并重算原始记录摘要，仍拒绝与原事件不符的样本。tests.test_v4_offline_receipts、test_v4_acp、test_v4_handoff 共 28 项通过，固定上游 Codex 五份 schema 12 条与 Claude SDK 两组解析通过。只核对本地输入，未证明投递、费用、身份所属或真实账户。

关联原需求 18,23,25,31,42,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23i / 24b · 接力进程离线核对

[复测与输入约定](docs/research/V4-PREFLIGHT.md) 增加现有隔离实例的命令行核对。标准输入最多 2 MiB，外部独立提供两个摘要与版本，只输出收据摘要、状态与核对结果。无派发、续领和自动验收。tests.test_v4_offline_receipts、test_v4_continuation 共 32 项及前置追溯测试通过。独立进程与库函数结果相同，错误摘要、双包、重复键、非法编码、超限、无账本、取消后旧包均无标准输出，读前后账本字节相同。未连接真实账号。

关联原需求 02,18,23,25,30,31,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-14d / 25i · 预算耗尽仍可查看待领队列

当前选择范围的本机宿主预算耗尽时，保留只读分页。按窗口预计下一单位可用时间区分任务可能到期、授权可能到期、预计仍有效。不给勾选、派发或自动重试。tests.test_v4_continuation、test_v4_budget 共 25 项，三个时限分支、零预算沿用最新预览仍拒绝续领且账本字节不变。node --check 与 Chromium v4_session 320px 换页无派发通过。仅本机单位估计。

关联原需求 23,24,26,27,29,30,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-56c / 63b · 旧工作台资源配对修复

独立检出 f9ec48e 的 tests.test_host_check 25 项中 4 失败。371612d 修复模型资产搜索并通过浏览器后，漏同步宿主的 studio.js 配对摘要。核对与 bf4df25 的脚本差异仅为该输入处理。按宿主约定更新开发分支 LF 摘要，保留严格匹配。tests.probe_v4_preflight 直接调用既有 studio_web_ready，修复前拒绝，修复后通过，另测错误摘要仍拒绝。tests.test_v4_preflight、test_host_check、test_studio_delivery 共 51 项通过。未改候选、CI 或签名。

关联原需求 21,32,39,40,42,44,45，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05f / 04j · 安装原单回查清理结果

工作台在同一只读事务中按任务和尝试显示清理未决、当时复查仍有标签或未见标签。不会把历史库存当作当前状态或声称共享文件已删除。没有新增删除入口。tests.test_a3_ollama_bridge、test_v4_queue、test_t4_workbench、test_a8_update_recovery_faults 共 50 项，node --check 和 Chromium v4_cleanup_history 320px 通过。合成回环模拟删除丢回执，宿主只读复查后刷新对应原单，只有一次 DELETE。无真实引擎或独占存储实测。

关联原需求 21,30,33,34,36,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60p / 61i · R18 两份独立检出

[命令与结果](docs/research/V4-R18.md) f9ec48e 核心 356、资产与旧 Studio 238、JS 411、迁移 7、浏览器 10 套通过，宿主 4、交付 7 失败。022d131 更新配对后独立复测 84 通过、3 Windows 跳过，另 39 项隔离升级回退通过。前置检查两项与探针通过。R17 旧交付超时在修复版未重现，未排除高负载影响。后续增量独立记录。

关联原需求 15,21,32,37,39,40,42,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-53d / 58e · 统一冷备恢复演练

[启动方法](docs/research/V4-PREFLIGHT.md) 复用已有离线冷备，在一次性目录按独立摘要恢复，重新核对原包和恢复副本，只输出统计。test_v4_portability、test_v4_csv、test_v4_goals、test_v4_writing、test_v4_clearance 共 34 项通过。覆盖原件变更、错误锚点、文字与 CSV 撤回、目标退出、两份纯代办清场零学习摘要、一份临时学习清场一份摘要、临时目录退出清理。新建空白实验实例另用两个真实命令串联通过。没有激活、启动服务或实机操作。

关联原需求 03,08,12,16,17,37,39,41,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37j / 40e · 已清场经验独立停用

本人查看后可确认停用，逐次核对原任务、输入及成果摘要、经验文字摘要和清场记录。当前版详情、列表及检索不再返回已停用正文，冷备保留原始核验记录并单列停用数。历史程序、已打开页面和旧副本可能仍显示内容，非物理擦除。tests.test_v4_clearance、test_b4_documents_assets、test_v4_sources、test_v4_portability、test_v4_csv 共 36 项，node --check 和 Chromium v4_documents 通过。覆盖取消确认、记录失败回滚、旧快照、重放、损坏退役记录与恢复核对。

关联原需求 02,03,08,12,14,17,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39h / 15d · 目标登记与分支断线重试

本人登记目标或另立分支使用本页请求编号，提交前绑定决定，丢回执后相同内容手动重试读取现状。已退出分支不复活，父目标已变化拒绝另立。旧调用继续兼容。tests.test_v4_goals 6 项通过，含并发登记、跨决定复用拒绝和独立退出。node --check、Chromium v4_goals 两次写后丢回执，各重试一次，仅一个原目标和一个分支。重载后仍应核对现有清单。

关联原需求 02,03,04,14,30,33,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-15e / 32d · 引用笔记与别名重试

同表单手动重试复用编号，变更后另存须再确认。核验原始来源、类型、内容及候选词，返回已修订或已撤回现状，无自动重发。兼容无编号旧调用，关闭表单后须先查记录。test_v4_notes、retrieval、goals 与 C2/C7/C9 共 36 项通过，含并发、换源拒绝与退出不复活。Chromium v4_documents 模拟已写入但回执丢失，重试只见一条，JS 语法通过。

关联原需求 03,07,09,14,15,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39i / 45h · 查找目标及退出依据

在本页已加载目标内筛选现状，默认最新版，可展开历史，按正文、退出条件或理由检索，每页十个版本并直达对应记录。Chromium v4_goals 在 390px 验证键盘定位已退出目标第 2 版、有效分支保持、11 个匹配结果翻页及清空回到 13 项。overview.js 语法通过。限当前快照，未验证大规模目标长期使用。

关联原需求 03,04,14,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-51e / 53e · 冷恢复按保留方式核对拒绝与清场

恢复工具按三种保留方式列总量、已清场、本人拒收、解析拒绝及两种拒绝中已清场的交集。只输出计数。clearance、sources、portability 共 28 项通过，含三份本人拒收仅两份可清场、长期解析失败保留、已验收代办清场与拒绝分开统计。未触及生产数据。

关联原需求 03,06,08,12,17,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34j / 35h · 单处复用按训练留出选择方法

修复单处建议固定双字而评估可选完整词串的不一致。保留旧双字字段，展示两种判断和各自逐份留出正确数。同分双字，重复特征不判断。test_v4_retrieval 13 项、Chromium v4_documents 与 JS 语法通过。首次样本两法同意，改用分歧样本验证双字漏掉而整词正确，反向判分不影响训练，另验停用竞争。只在本人点选时试算，未改变日常检索或证明通用元学习。

关联原需求 03,11,13,14,15,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35i / 33d · 单条标注复核与纠错

本人按序号核对原件及摘要并明确改判，仅复验本组训练原件。保留补标目标关联、理由、旧版和其他标注，历史显示判断变化。整库超限仍可操作，错误摘要、旧版本、每类少于两份均拒绝。检索、笔记和目标 35 项通过，含冷恢复。Chromium v4_documents 复验目标退出后纠正一条再停用整组，R2 连续性与旧表格回放、JS 语法通过。

关联原需求 03,07,08,11,14,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03h / 50l · 旧页面只撤销当时未领取的合成排队项

原通用取消在排队项已启动后可请求停止。模型中心的撤销排队改用专用操作，同一写事务核对授权修订、指纹、清单、状态和无尝试；保留通用取消入口。queue 与 task_install_writes 23 项通过，含换版、运行中与待验收拒绝。Chromium b2_model_center_queue 五项登记、另一视图授权后旧按钮撤销被拒、刷新后本人撤销通过，JS 语法通过。仅隔离合成安装。

关联原需求 02,21,23,30,34,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60q / 61j · R19 独立检出

[命令与范围](docs/research/V4-R19.md)。456d037 相对 6ad308c 共 145 笔，独立检出运行后干净。核心 361、资产 238、交付 24、宿主与可选文件 91 共 714 项 Python 通过，JS 411、迁移 7、Chromium 主组 23 套及可选文档、R2 冷恢复、离线双协议和 MCP 512 通过。保留 lifespan 警告。报告命令语法与前置单测通过。3097e15 起为分项验证，全部路径仍缺 E3。

关联原需求 15,23,30,37,40,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03i / 50m · 模型中心按所见清单授权与验收

在同一目录快照核对合成清单并读回当前回执，展开可见文件摘要、大小、原单和尝试。初次授权、验收、拒收及使用许可均提交页面所见证据，服务端继续复核。队列、安装与对话 28 项、JS 语法及 Chromium v4_catalog、b8_eight_journeys、b2_model_center_queue 通过，含拒收后重新登记换回执。未下载模型。

关联原需求 02,07,21,34,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-51f / 52f · 合成模型许可落账后缺件

用一次性副本注入许可事件落账后写文件失败，修复前活动许可为零但备份成功。现从账本反查每种合成许可最新文件，缺目录、缺撤销文件均拒绝备份，历史无事件文件仍按旧规则验证。本人以当前修订明确禁用后可冷备。安装、队列、迁移与可移植性 61 项，迁移探针 7 项通过。

关联原需求 02,08,21,30,37,41，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-47o / 50n · 合成模型许可中断后明确禁用

固定合成目录在决定文件缺失或只剩同任务可核验的旧文件时显示待核对，仅提供本人确认登记禁用，未自动重授。新授予前验证上次决定，普通权限读取仍拒绝旧副本，原对话授权不因重授复活。初测重授事务未设行映射导致 7 个错误，修正后安装、队列、B3/V4 对话与 MCP 共 50 项通过，Chromium v4_catalog 取消及确认禁用、JS 语法通过。任意损坏文件不走该恢复入口。

关联原需求 02,21,22,30,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05g / 16b · 模型清理与重启时复查驻留

宿主原有停止凭据与独占存储前提不变。清理前拒绝仍驻留、同摘要其他标签或歧义清单。收到删除回执且标签消失后若仍驻留则保留未决状态，重开只读核对库存与驻留，未重发删除。A3、A8、对话与对照 54 项通过，Chromium v4_cleanup_history 及 JS 语法通过。回环测试不能证明显存已归还或共享层物理清除。

关联原需求 02,20,21,24,30,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07j / 16c · 驻留检查期间换版停发

generate 与 chat 在驻留检查返回后、实际发送正文前再次核对精确标签和摘要，保留发送前授权复核、生成后及退出复核。回环模拟两次库存之间换版，生成与聊天均未发正文，状态未知并持有租约。A3、V4 对话和对照、B3 共 58 项通过。两次独立读取无法替代引擎原子锁版，仍需真实受控宿主。

关联原需求 02,20,21,22,24,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-51g / 05h · 合成安装回执与审核决定逐笔复核

修复前拒收回执损坏或验收证据被替换仍能生成冷备。现对拒收和完成后取消也复验回执，清理仅移除可验证的暂存内容，复算验收或拒收决定摘要。使用许可授予和活动许可读取核对验收证据，证据失配仍可禁用。安装、队列、B3/V4 对话、MCP、A8、A3 共 94 项通过，含拒收与取消清理后恢复。

关联原需求 02,07,08,16,21,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06o / 51h · 对话决定与上下文回查

按任务、尝试、回复摘要与是否采纳重算决定，核对审阅人和标准。串用其他任务的决定会阻止历史读出、继续追问和冷备，拒收的回复同样核验。B3、V4 对话与对照及 A3 共 59 项通过，R2 连续性和四轮冷恢复通过，未接真实引擎。

关联原需求 03,07,08,15,16,22,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09f / 51i · 收录条数与清场决定核对

已收录资料按输出条数、任务、尝试及回执摘要复算验收证据。错配阻止检索、冷备与清场。清场写事务再核对当前记录，部分清场仍有输出时核对条数。完整清场后不重建或新增保留条数，无法再独立复算该数量。资料、清场、笔记、B4 共 42 项，PDF/DOCX/XLSX 12 项，R2 冷恢复和旧表格回放通过。

关联原需求 06,07,08,10,12,17,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02e / 51j · 项目结项和已验收计算证据

差值结果按已验收数值、原任务、尝试及产物重算决定，错配阻止读出结果、项目结项和冷备。拒收后撤销仍须核对已有输出，原拒收人输入的预期值未保留，不能反算拒收理由。项目、旧写入、迁移、MCP 和实验启动共 68 项通过，含修复测试副本后重新结项。

关联原需求 07,08,15,16,23,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23j / 25j · 管家停发后保存可核对摘要

已停会话保留只读核对和目录定位。下载前复查宿主会话、开发版本与当前默认包，文件仅有 64 位摘要。续领和交接 24 项通过，JS 语法通过。Chromium v4_session 验证旧会话拒绝下载、停止后无派发入口、预算保留；v4_lab 三次独立进程重开，原任务待验收、摘要核对与后续独立验收通过。摘要无法恢复文件、认证远端或续授权。

关联原需求 08,15,23,25,27,28,30,33,34,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18d / 21d · Codex 用量通知

核对固定 cfbdbdcc 的 ServerNotification.ts 方法与新增 ThreadTokenUsageUpdatedNotification.json 摘要。限一次同线程同回合通知，分列 last 与 total，无记录不补零，拒绝错位、重复及非法计数。离线 15 项通过，固定上游六种通知三组 19 条经 Draft7 校验，前置检查通过。仅报告归档内计数，不核实实际服务或费用。

关联原需求 18,24,25,26,31,42,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-20d / 21e · Claude 离线用量口径

固定 6194733 官方 SDK 解析三对记录，分列消息、结果及单模型计数。拒绝混入其他模型、网页检索、未知字段及错误计数，不回显报价和供应方。离线 16 项通过，含双侧计数独立进程重放和账本只读检查，前置通过。费用未知，未接入客户端。

关联原需求 18,24,25,26,31,42,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11h / 01g · 验收历史复核原件

旧命令与工作台共用验收历史读取，在账本快照下复用冷备领域检查，覆盖差值、计算项目、对话、资料与合成安装。失配拒显，合法清场可查决策，不返回正文。通用任务仅查账本。项目、对话、资料、安装写入和迁移 77 项通过，Chromium v4_lab 三进程复开通过。

关联原需求 02,07,08,15,16,23,32,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25k / 45i · 从最近批次定位原单

按当前项目和会话批次重新查账，原单与两次查询状态一致才移动焦点。旧页换会话拒绝跳转。320px Chromium v4_session 键盘定位待验收和排队两单，保留未提交输入，未增加派发。续领与项目 29 项及 JS 语法检查通过。

关联原需求 15,16,23,27,28,32,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25l / 02f · 分项目说明续领落选原因

预览沿用接力包快照，交集筛选本地候选，按所选范围汇总待核停、待验收、到期、授权或程序版本、前置依赖和本次不可派发。未知和关闭项目拒绝预览，排除项不回传原单或输入。续领、接力包和项目 35 项通过，覆盖跨项目计数、换版、到期、无派发及账本未改。Chromium v4_session 及 JS 语法通过。

关联原需求 02,15,16,23,27,28,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-45j / 02g · 项目目录筛选与同前缀识别

按项目、任意所属计算任务编号或状态查找，未提交输入归入需处理，已结项只读。前八位相同时按钮使用完整编号。Chromium v4_projects 验证同前缀两项目、待授权任务反查、键盘进入、项目草稿及已结项下载，320px 无横向溢出，v4_lab 复开与 JS 语法通过。仅本机差值项目。

关联原需求 15,16,23,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60r / 61k · R20 独立复核

[四组命令与范围](docs/research/V4-R20.md)。独立检出 0ace954，375 核心、287 旧版及 130 项其他 Python 测试通过。JS 411、迁移 7、Chromium 主组 19 套及可选文档路径、R2 回放、固定双 SDK 离线探针通过。回归后该检出无改动。1a6f4c8 起分项另验，保留注解警告，未验 E3。

关联原需求 02,03,07,08,11,14,15,16,23,27,30,32,37,39,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34k / 35j · 独立另测后单处补标

已验收长期原件单处另测后，另填理由并确认才写入新训练版本。旧版保留，改选清除确认。新版按原件排除评估，保留每组 20 份上限，不自动应用。检索、笔记、目标、来源共 47 项通过，含超限、重复、陈旧及冷恢复。Chromium v4_documents 完成补标、整组停用和撤回，JS 语法、R2 连续性与表格历史回放通过。

关联原需求 02,03,07,08,11,13,14,15,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34l / 35k · 在大资料库手选训练原件

从已核对长期资料逐份暂选，至少两份相关、两份误中，最多 20 份。保存时重新验证定义、原件、上下文及解释版本。不能覆盖已有组，不自动改检索。检索 16 项通过，Chromium v4_sample 在已有 21 处命中之外另选四份原件，验证重复、变更撤销确认、重开及草稿复用。原 v4_documents 全流程与 JS 语法通过。

关联原需求 02,03,07,11,13,14,15,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-36g / 06p · 在未发送的对话里复用本机标注

对话和资料入口同时可用且有有效标注时，可选一组对输入框本机试算，复用草稿消歧规则。文字、模型或标注改变清除建议。320px Chromium v4_prompt_terms 切换两个合成模型，核对期间账本不变、无引擎请求。停用后旧页拒用，另行登记授权执行仅发原问题。v4_dialogue、v4_compare、v4_sample、v4_room_recovery 及 JS 语法通过。未验证生成模型自身学习或真实质量。

关联原需求 02,03,11,13,14,15,20,22,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07k / 04k · 可在本地判定的错误先于领取处理

单项拉取检查不可变输入、推理先解码 UTF-8，两条路径在领取前核对本机标签和账本输入摘要。错误输入不触发请求、不消耗尝试、不占引擎。正确原单可再执行。发送边界仍核授权，发送后不确定仍待核停。回环 Ollama、对话、同题对照 54 项通过，未接真实模型。

关联原需求 02,15,20,21,23,30,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04l / 51k · 只读找回已有模型的回执核对

库存恢复与原单改查库存共用回放。验收前拒绝错误原单引用，历史和冷备复核待审、采纳、拒收及拒收后撤销，现场使用仍须已采纳且另授许可。错引或决定失配拒绝，不联系引擎。Ollama 回环、迁移、安装、命令导入和移植 95 项及 Chromium v4_pull_permission 通过。直接拉取的摘要账本不能单独还原模型名，许可仍由宿主另核。

关联原需求 02,07,08,20,21,23,30,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23k / 11i · 本机接力摘要之外逐页复核凭据

管家按本人确认每页至多 8 项，复核已验收与待验收。账本与原件或清场凭据、仅账本分别计数，不返回编号和正文。前后复核版本与摘要，测试覆盖摘要未变而成果损坏、其他页仍可查、并发变更、停发和拒绝授权。接力、续领、迁移、MCP 63 项通过，补充通用和并发用例后接力组 6 项通过，保留 Pydantic 注解警告。Chromium v4_lab 三进程及 JS 语法通过，逐页结果不表示整库或现场引擎通过。

关联原需求 02,07,08,15,16,23,27,30,34,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18e / 21f · Codex 未成功终态单独诊断

固定版本单条异常通知与独立输入摘要核对。识别部分用量、频率、上下文、模型、授权和中断状态，不返回报错正文。独立进程不读实例，不生成成果，不证明停机、投递或费用。终态与双回执 19 项通过，官方固定 v2 schema 六类通知共 22 条样本通过。

关联原需求 02,18,23,25,30,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-20e / 21g · Claude 单条错误终态

新增固定 Python SDK 解析器四条异常合成样本，核对会话、唯一用户消息与结果事件编号。区分流式取消、工具取消、轮次上限和 subtype 为 success 但 is_error 为真的 HTTP 错误。不据此断言停机、生成模型、费用或投递。异常与双回执 21 项通过，两项固定上游探针通过。

关联原需求 02,18,23,25,30,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10k / 08e · 跨轮次核对文字成果

可跨检索选择不同轮次各一版，单快照复核采纳的回复、输入上下文、版本摘要及撤回状态。展示输入是否相同和本人编辑标记，按文字范围对照，不替换草稿、不评选模型。文字、同题、对话 21 项通过。Chromium 初测双轮次导致旧测试定位不唯一，按完整任务号定位后 v4_writing 和 v4_prompt_terms 通过，覆盖断开引擎、另页撤回和保稿。JS 语法通过。

关联原需求 07,15,16,19,20,22,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06q / 45k · 检索历史模型、状态和对话组

历史查找可叠加模型、状态、完整对话组以及原文或编号。任一轮可定位同组分支，切换条件重置分页。仅在当前已加载记录中筛选，不重新发送。Chromium v4_dialogue 及 v4_compare 通过，覆盖 320px、保稿、失败轮、两种历史模型、11 轮翻页与较早轮次回查，JS 语法通过。

关联原需求 03,15,20,22,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39j / 35l · 历史标注与目标互查

从目标历史定位旧标注并返回当时目标。解释仍有效时可按当前摘要、旧版摘要、版次和位置只读回查当时判断与来源。不会复用已停用标注。初测误取 integer 校验返回值，改为先读再校验后检索与笔记 31 项通过。Chromium v4_documents、JS 语法和 R2 四轮冷恢复通过，含双目标退出、旧标注回查后继续拒绝复用。

关联原需求 02,03,04,07,08,11,14,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34m / 39k · 按目标缩小待复核样本

先重建已存训练集并排除同原件，再对含目标词的别名新命中应用 20 处上限。候选摘要绑定解释、目标版本、原词和样本，范围变化需重核，满额不能追加。检索和目标 22 项、R2 四轮恢复、JS 语法和 Chromium v4_sample 通过。初测误期望两法都不确定，核实 zebra 与 ranking 共享 ra，双字判相关、整词弃答，改正断言后验证 21 处无关命中下另选补标。仅本人触发，未实现长期自主学习。

关联原需求 02,03,04,07,11,13,14,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60s / 61l / 63c · R21 多模态预留漏检修复

[R21](docs/research/V4-R21.md) 在 e91b321 首次 897/898 Python 通过，JS 411、迁移 7、主组 Chromium 25 套通过。原失败在同版单测复现。原需求 19 增加 08 文字对照后能掩盖 49 缺失。涉及 19 或 47 的路径单独要求 49，用原文档及原失败用例拷贝配修正探针重测通过。开发树两项预检测试覆盖 A、B、D 各自漏项。没有重跑全组或启用预留能力，E3 未验。

关联原需求 02,03,07,08,11,14,15,16,19,23,27,30,32,37,39,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-31e / 62e · 资料目录与检索逐份验证

目录摘要、限量搜索、分页和别名比较逐份读取。检索权限与记录共用一次只读快照。末条无关资料损坏时，取足首条仍拒绝。tests.probe_v4_document_listing 同一 12 份合成 TXT、1536 单元返回相等，目录全量对照与逐份验证的 Python 分配峰值为 2548007 与 504280 字节，检索为 2547081 与 710370。仍遍历全库，非 RSS 或 E3。来源、清场、检索、资料和笔记 59 项通过，Chromium v4_documents、v4_sample 与 v4_lab_documents 三格式四进程通过。

关联原需求 03,06,07,10,15,17,26,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-36h / 10l · 文字成果选段核词

对话与文字编辑共用本机标注试算。选段 1 至 1000 字，正文改动、标注或选区变化清除提示。Chromium v4_prompt_terms 在 320 宽度和两种合成模型下，核对超长正文内选段、未选和超长拒绝、停用拒绝、不写账、不增加模型调用，实际登记合成对话仍仅含本人问题。v4_writing、v4_sample 和 JS 语法通过。只证实本机标注跨用途复用，未证明生成模型间训练迁移或 E3。

关联原需求 02,11,13,14,15,16,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34n / 36i · 大资料库手选另测

已有训练组可以另选 1 至 20 份长期原件核对检索及草稿判断。只读已选来源，核对当前组与另测之间的原件字节、上下文、回执和状态，另测判断不参与选法或长期保存。tests.test_v4_retrieval 17 项通过，翻转判断改变得分但选法不变。Chromium v4_sample 覆盖整库超限、混入训练拒绝、两份逐例评分与返回，v4_documents 原有对照路径通过，JS 语法通过。此版未排除历史训练原件，不证明现实泛化或 E3。

关联原需求 03,07,11,13,14,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34o / 35m · 停用重建后的另测隔离

同一解释先用五份训练，停止后用其中四份重建。旧版第五份及改名重登的相同字节不能混入整组、手选或单处评分，也不再当作目标待标新原件。独立新原件仍可另测。检索、目标 24 项通过，JS 语法、Chromium v4_sample 及 R2 两原件与成长四轮冷恢复通过。只约束本解释的历版原件，不推断改写同源或跨解释使用，不证明实际迁移。

关联原需求 03,07,11,13,14,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02h / 11j / 47p · 计算项目核验后结项与失联找回

项目列表改称待核对结项。确认前只读重验任务、计算凭据和项目摘要，写入事务内再次验证。重复结项不跳过证据检查。冷备与在线共用结项事件核对。回执丢失只回查相同项目和摘要，不重发。项目 11 项、归档三组 40 项及 Chromium v4_projects、JS 语法通过。含发送前中断、提交后中断、伪造结项事件、输出损坏及一次性落账。仅隔离差值项目，未覆盖通用项目或 E3。

关联原需求 02,07,08,15,16,23,30,32,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03j / 04m · 模型排队登记失联按原编号回查

登记未确认时只读定位原请求、固定模型清单和截止时间。查无原单不自动重发，本页再次点击先查再沿用原编号。过期不自动换号。撤销后新登记不冒充旧单。队列与合成安装 27 项、JS 语法与 Chromium b2_model_center_queue 通过，拦截首次发送和第二次回执，两次显式点击编号相同，最终五个合成任务按序登记。页面重载后靠队列核对，非真实下载或 E3。

关联原需求 07,15,21,23,30,34,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18f / 20f / 21h · 断流及 API 异常的离线诊断

固定 Codex v2 探针 26 条，四类连接、断流与重试耗尽对象另校验命名分支，不依赖泛型对象兜底。HTTP 200 后断流仍拒收。固定 Claude SDK 解析六条异常，含 api_error 无状态和 529。离线终态与成功回执 23 项通过，不输出错误正文、不推定投递、停机或费用，不触发重试。未接真实客户端。

关联原需求 07,18,20,23,25,30,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-19c / 26i · ACP 消息边界与跨协议无效字符

初验 15 项中 4 项失败。ACP 接受夹带参数的应答、夹带应答结果的通知及残缺字符，MCP 未拦截转义后的孤立代理码元。现明确区分应答和通知，共用 JSON 解码器核对转义后的键及嵌套内容。有效代理对仍可交付，异常保留未知状态和租约。ACP、新旧节点、MCP、离线回执与终态 47 项通过，独立环境官方 MCP 客户端 3 项通过。仅离线子进程与合成记录。

关联原需求 07,18,23,25,30,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23l / 25m · 管家唤醒失联按预览与选择查回

预览绑定上次批次，锁内复核。即使派发前失败、账本完全未变，也不能重用原预览。仅限本次宿主会话最近一批，按项目、预览与有序任务原样查回，不推定已经执行。首次新增测试误用另一夹具方法，修正后续领与预算 28 项、JS 语法、Chromium v4_session 通过。浏览器丢回执仅发一次，运行中停止后首项待验收、次项仍排队。未注册常驻系统服务。

关联原需求 02,07,15,16,23,25,27,28,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10m / 09g / 62f · 文字成果附选定参考资料

可从未撤回的已保存版本跳到资料区，勾选 1–8 条当前记录，键盘返回原版本后确认下载 TXT。包含所选正文、记录类型与原文位置、原件和摘录摘要，不声称生成时引用过或已证实。导出前锁内复验记录与文字版本。写作与笔记 22 项、JS 语法、Chromium v4_prompt_terms 和 v4_writing 通过。320 宽实测文件摘要、正文与草稿隔离、训练样本和问题不进入副本，停用引擎仍可导出。副本不加密，撤回不删除已下载文件。

关联原需求 02,03,06,07,08,09,15,16,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-29d / 31f · 资料目录跨筛选核对两份原件

只允许已验收的长期资料，手选后复核封装与原件摘要。TXT、MD、CSV 按含换行的原文定位差异首末范围，每侧最多预览 500 码点，不推定版本先后。二进制只核对字节，关闭目录清除基准和结果。Chromium v4_originals 320 宽覆盖改名同内容、表情和 CRLF、长差异及损坏失效，v4_lab_documents 三格式四进程复核原件及二进制分支，v4_writing 复验共用差异算法。JS 语法和预检通过。

关联原需求 06,07,09,10,15,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-32e / 40f · 历史记录与变更理由单独查找

入口与有效记录检索分开。按当前状态筛选停用正文、旧版和理由，定位前重新核对记录版本及原件，历史不会自动复用。JS 语法和 Chromium v4_documents 通过。五版修订与两次状态变更形成 11 处历史，可翻页、键盘定位第三版和矛盾理由，撤回后无有效记录入口。只查当前实例已加载记录，不作事实裁决。

关联原需求 02,03,07,09,14,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09h / 46e / 37k · 长资料预览及代办结果翻页

超过 20 单元时按页显示，支持末页、键盘定位和已读取内容内查找。完整验收仍须独立核对原件。收起纯代办、确认清场或中途失败时清掉当前预览和筛选，未自动重试。JS 语法和 Chromium v4_delegation 通过，42 行翻页保留手填数量，拒绝和清场恢复后无资料搜索命中。只限制页面显示，宿主仍返回完整解析结果。

关联原需求 06,10,12,15,17,30,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37l / 47q · 清场经验停用的只读回执

确认停用时收起本页经验、关键词及命中。失联只读核对任务、原件引用、成果、经验摘要和停用事件，不回传经验正文或重发决定。清场 15 项含冷恢复、JS 语法和 Chromium v4_documents 通过。首次在写入前中断可手动重查，第二次落账后丢回执确认停用，重开后无检索命中。旧副本和其他已打开页面不受控。

关联原需求 02,03,07,12,14,17,23,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07l / 50o · 单独登记现有标签的库存核验

受控宿主可登记精确标签和预期摘要，不产生下载许可。仅观察节点允许执行，全授权历史不得混入下载节点，缺失不消耗尝试，验收时换版拒绝。独立验收后再授会话手选许可，权限不随冷备。A3、对话、实例归档共 66 项通过，回环检查只访问 /api/tags，包含撤权及损坏决定拒绝备份。只验假服务，不证明 Ollama 实装、模型文件或 3090。

关联原需求 02,07,08,20,21,22,23,24,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60t / 61m · R22 独立综合回归

[复查清单](docs/research/V4-R22.md) 固定 efd31f1，23 组退出码零，148 个模块 1713 通过、7 项 Windows 跳过。JS 411、迁移 7、主组 Chromium 25 套、旧组 7 套及可选文档路径通过。保留旧 TLS 两次写响应断线，未确定原因。预检另验 2 项。8a29743 起另验，仍缺实机。

关联原需求 02,03,07,08,11,14,15,16,23,27,29,30,32,37,39,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07m / 58f · 回环库存分步登记

tests.v4_local_model 仅复开同提交 Linux 实验目录，按请求号登记、离线查询、按指纹和修订号核对标签及清单、按尝试和回执验收或离线拒收。[A10 演练](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 含手工复查与重试。tests.test_v4_local_model、test_v4_lab、test_a3_ollama_bridge、test_v4_preflight 共 50 项通过，跨进程回环模拟只读 tags，无真实模型、下载或推理。

关联原需求 02,07,15,16,20,21,23,24,29,30,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06r / 07n / 50p · 本次会话独立手选与撤权

上条检查点误列 22，分单位预算未在这里变更。tests.v4_local_model chat 复核已验收回执、上次决定摘要和回环库存，排除合成目录授权，revoke 离线撤权。默认实验宿主仍不接引擎。[A10](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 补演练。test_v4_local_model、test_v4_lab、test_a3_ollama_bridge、test_b3_dialogue、test_v4_dialogue、test_v4_preflight 共 72 项通过。Chromium v4_local_model、v4_pull_permission、v4_dialogue 通过，退出时替换许可映射后复验 5 项和 v4_local_model 通过。仅模拟回环，两轮采纳与撤权后复开，未验证真实推理。

关联原需求 02,03,07,15,16,20,21,22,23,24,29,30,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06s / 38d · 许可变更后沿用单轮问答

已失效许可不能直接追问。手选当前目标后，复查已采纳上下文和当前许可，复制单轮问题、回复、来源标签与回复摘要到空白草稿，不继承父任务，不覆盖在编文字。仅转写文字，需自行核对历史内容，未证明跨模型学习。test_v4_local_model、test_v4_dialogue、test_v4_compare 20 项通过。Chromium v4_local_model、v4_compare、v4_drafts、v4_dialogue 通过，合成换许可后仅一条预览消息，无额外推理。

关联原需求 01,02,03,07,15,20,22,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25n / 45l · 未入选原因逐单核对

管家预览默认仍只给未入选数量。按需按项目和原预览只读分页显示编号、原因，重新核对状态后可键盘定位原单。预览摘要覆盖未入选明细，换项目、时限变化或旧预览拒绝。tests.test_v4_continuation 22 项通过，Chromium v4_session 320px 预算耗尽下保稿定位、预览变更和不派发通过。仅隔离本机计算。

关联原需求 02,15,16,23,27,28,29,30,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60u / 52g · 旧 TLS 演练断线与漏报

[R22 后续复查](docs/research/V4-R22.md) 记录诊断写回中断与离线断言误报。tests_browser.remote_smoke 新增后台失败传递、诊断回读及断网状态核对，合成故障验证有效。正常演练通过，700 毫秒延迟首次因一次后台断线失败，后续标记复查及延迟重测通过。间歇断线仍待观察。仅合成回环，未改产品或真实访问。

关联原需求 02,15,16,30,37,38,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30h / 28h · 复用旧 OCR 进行候选核对

png_text 复用旧受限进程，固定语言数据摘要，保留像素范围与候选标识。核对原件、行序、坐标与独立转录的 UTF-8 摘要，行间 LF，末尾不加换行。requirements-ocr-lab.txt 环境设置 V4_TEST_TESSDATA 为已核验的三语公开目录，test_v4_png_text、test_file_ocr、test_ocr_batch、test_independent_ocr 共 29 项通过，含原生英文合成 PNG 与禁用工作进程的离线重放。仅适配器，不证明正文事实、其他图像精度或收录完成。

关联原需求 01,06,07,09,10,19,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30i / 29e · 核准图片进入统一资料任务

宿主单独指定 PNG 摘要、语言及独立转录摘要，登记后绑定原件和参考，派发前重验许可。长期收录需本人核对条数、逐行匹配和回执验收。错版、未验收或拒收不进入检索。引用带像素区间与 OCR 候选标识，禁用识别进程后仍能回读和冷恢复。test_v4_png_text 4 项、layout 环境 PDF/DOCX/XLSX 12 项、清场、原件、CSV、实验与旧资料 40 项通过。仅合成英文 PNG，未接临时学习与代办。

关联原需求 01,02,06,07,08,09,10,15,16,17,19,23,41,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30j / 58g · 核准 PNG 预览与复开

[A10 演练](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 增加 --trusted-png 和 --ocr-data。预览标明 OCR 候选、像素位置、来源和转录摘要，错版不显示收录。test_v4_lab 4 项通过。Chromium v4_png_text 用 OCR venv 加 layout 环境的 Playwright，三个进程覆盖错版拒收、英文原生识别、无许可复开、检索及下载逐字节一致。v4_lab_documents 四进程三格式回归通过。非图像创作，未接实机。

关联原需求 02,06,07,08,09,10,15,17,19,33,34,41,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30k / 52h · 三语旧样本逐字复查

test_v4_png_text 在固定 OCR 环境 5 项通过，调用仓库原有三份合成图片和预先记录的 expected_text。英文逐字通过。中文“采购 预算 为 四 万 日 元 。”、日文“会 議 は 水曜 日 の 午後 三 時 で す 。”存在额外空格，严格验收正确拒绝两份，不能计作两份识别通过。额外将英文金额、日文时间、中文金额参考改错均拒绝。

关联原需求 06,07,09,10,19,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30l / 29f · 保留中日文原始候选并复核空格

上条下一任务中的 07 指累计需求来源保真，本次矩阵记入 29/30。宿主明确选择 cjk_v1 时，先核对原始行，仅在限定汉字、假名间或特定标点前移除半角空格后与预先独立提供的全文摘要完全一致时采用。原始行和坐标仍存回执，引用附原候选。默认严格比较不变。test_v4_png_text 7 项通过，包括旧中文及日文 PNG 在真实 CPU OCR 下收录、检索、原始候选核对与冷恢复。数字、拉丁字母、全角空格和替字不放宽。没有验证任意文档准确率。

关联原需求 01,06,07,08,09,10,15,19,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-30m / 58h · 中日文候选界面与复开

[A10](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 补 --ocr-join-cjk，授权前展示语言和空格策略，预览对照原始识别行、核对后拟收录文字，重开无 OCR 许可仍可检索和复查原始行。固定 OCR 环境 test_v4_lab 和 test_v4_png_text 共 11 项通过。Chromium v4_cjk、v4_png_text 各三进程、320px 通过。仅三份合成单行的路径验证，不推断一般文档精度。

关联原需求 01,06,07,08,09,10,15,19,33,34,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10n / 09i · 文字成果和摘录副本标明图片来源

文字成果导出标明 OCR 候选，核对空格的行同时附原始识别行。记录检索和副本确认提示区分来源。test_v4_png_text 与 test_v4_writing 首次 14 通过、1 例夹具未关闭工作台即冷备被拒，按原有规则关闭后原失败用例通过。Chromium v4_cjk、v4_writing 和 v4_documents 通过，含摘录原始行与来源核对，未向模型发送资料。

关联原需求 06,07,08,09,10,15,16,19,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34p / 39l / 63d · 重建后隔离历版重复训练上下文

原回归增加 IR ZEBRA! 在重建后误作独立另测，首次预期拒绝未发生。按任务、单元、方法复查历版标注，用分类器同一双字和整词表示核对，任一重复不算独立样本。目标选样先排除历版及当前训练重复项，再限制候选数量。test_v4_retrieval、test_v4_goals 共 24 项通过，补全整库、手选、单处、两组 21 条重复行后定向重跑 3 项及 Chromium v4_sample 通过。只限同一解释，不保证发现语义改写或其他解释泄漏。

关联原需求 03,04,07,09,11,13,14,15,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34q / 35n · 手选另测汇总与冷恢复复算

另测报告仅含样本数、方法选择、统计与证据摘要，不导出单例判断、任务号或正文。证据绑定解释版本、每例回执、判断和结果。本人确认下载前重算，浏览器内核对副本，不上传文件。test_v4_retrieval 大库定向测试及 Chromium v4_sample 320px 通过，冷恢复重选顺序变化仍一致，反转判断或副本多一个字节不一致。汇总可透露统计信息，不作为匿名证明、统计泛化或生成模型学习。

关联原需求 02,03,07,08,09,11,13,14,15,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60v / 61n · R23 独立变更复核

固定 c0b3dd3 七组退出为零，748 项 Python、411 项 JS、7 项迁移、主组 Chromium 27 套、可选资料与 OCR 及常速和延迟两轮模拟 TLS 通过。[复核范围与命令](docs/research/V4-R23.md) 保留 R22 断线记录，3f61d37 起另验。命令语法与预检单测 2 项通过。

关联原需求 02,03,07,08,10,11,14,15,16,23,27,29,30,32,37,38,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34r / 35o · 同批样本前后重算

显式确认前版摘要和当前版本后，两版独立选法再用相同另测判断计分，排除历史训练，不恢复旧版。只返回统计和转对、转错或不确定的变化计数。纠正一条标注后在同一新原件上实测漏掉转正确，反向判断可识别退步。错误版本、非布尔确认、训练原件、停用后拒绝，冷恢复结果一致。检索及预检 20 项通过。未验证真实泛化。

关联原需求 02,03,07,08,11,14,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34s / 40g · 另测界面复核补标前后

两版标注连续且方法兼容时，另测结果可另行确认同批对比，显示各版选法、正确、误中、漏掉、不确定及转变数量，提示反复调参影响独立性。清空样本移除结果，重算中改选不展示旧批结果。node --check 与 v4_sample 320px Chromium 通过，覆盖首版不显示、目标补标 4 到 5 条、重开、取消和确认、清空。

关联原需求 02,03,11,14,15,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-08f / 36j · 同题两份已采纳回复共用本机标注

显式选择一组可用标注，重核上下文与两份回执，逐份完整试算，超过 1000 字提示另选段，不向模型发送标注，不评优。切换标注或收起清空结果。v4_prompt_terms 初测定位器错误，修正作用域后与 v4_compare 两套 Chromium、test_v4_compare 1 项、JS 语法通过。合成双模型断开后实测两份均有判断，调用数与账本字节不变，停用后两份均拒绝。非生成模型训练或真实跨模型质量证明。

关联原需求 02,07,11,13,14,15,20,22,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23m / 25o · 会话重开后只读查勾选原单

最近勾选原先仅存在内存。新增本人显式获取编号与绑定项目、顺序、原单指纹的摘要，新会话按当前项目逐项查唯一账本。引用不含授权、输入或状态，不证明来源或派发。test_v4_continuation 22 项通过，含停止后提取、替换会话、旧会话失效、错项目、重复编号、混入其他任务、误作唤醒拒绝，复查前后账本字节不变。

关联原需求 02,07,23,24,27,28,30,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23n / 25p · 勾选清单在新会话找回原单

显式确认后下载最近勾选清单，仅含格式、编号与摘要，提醒未加密、无派发证明。换会话可选文件只读查当前状态，换文件清空旧结果。JS 语法、v4_session Chromium 通过，含首轮响应丢失找回、停止后下载两项、新会话查到一项待验收一项已排队、替换编号拒绝、账本字节不变。只验证同宿主换会话，未验设备接力。

关联原需求 02,07,23,24,27,28,30,33,34,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-24c / 25q / 52i · 落盘未回执退出后的选单复查

隔离子进程勾选两项，首项写出后暂停回执并取出清单，进程退出 73。另一进程以不同版本重开查清单，恢复前首项运行中、恢复后结果待核实，第二项始终排队。两次核对预算剩一、租约保留、无续领候选、账本字节不变。test_v4_continuation 23 项通过。此为合成差值任务，非真实外部执行。

关联原需求 23,24,27,28,30,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25r / 48f · 选单到原单键盘往返

内存批次和本人清单共用原单定位。每次定位前重查该批与目标状态，原单可返回对应行，未刷新任务或覆盖输入。node --check 与 v4_session Chromium 通过，含批次过期拒绝、换会话清单 Enter 定位并返回、保留差值输入及账本不变。

关联原需求 15,23,27,30,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06t / 08g · 同问不同历史的输入核对

最后问题完全相同而上下文不同的两份已采纳回执可独立核验各自历史，返回从末尾连续相同的消息数及前一条角色和截断标记，不带对话正文。不同历史仍拒绝同题评比。test_v4_compare、test_v4_dialogue、test_b3_dialogue 共 22 项通过，覆盖双模型各自追问、无历史、未采纳、摘要失配、祖先损坏、调用与账本不变。

关联原需求 02,07,15,20,22,23,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06u / 08h · 工作台解释末句相同但上下文不同

单列同问不同历史，选择两轮核对末尾连续一致条数、前一条角色、消息总数及更早输入省略提示，可定位原轮次，不排名。换选清空旧判断。node --check 与 v4_compare Chromium 通过，断开引擎后实测一条和三条消息的末句一致，键盘定位，调用数不变。

关联原需求 07,15,20,22,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39m / 47r · 目标登记失联后的只读核对

本人可按原始编号和完整决策核实首版，分支同时核对父目标编号与原版摘要。仅返回编号、现状和版数，不重试写入。原目标和分支都退出后仍能只读查证，原有过期分支拒写不变。test_v4_goals 7 项通过，含不存在、错内容、错理由、错来源和额外确认参数拒绝。

关联原需求 02,03,04,07,14,30,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39n / 40h · 在原页核对上次目标登记

登记或另立目标响应丢失时显示上次决定与只读核对入口。按上次内容查首版并显示现状、版数，保留用户后来修改的草稿。node --check 和 v4_goals Chromium 通过，登记与分支各模拟一次写入后断线，查证不增加提交次数，显式原样重试沿用原编号。

关联原需求 02,03,04,07,14,30,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-32f / 47s · 引用记录失联后只读核对

用上次记录或别名解释的完整决定、原请求编号与原文证据重建首版摘要。不存在不写入，错来源、内容、类型和别名不通过，修订和撤回后只返回现状与修订次数。test_v4_notes、test_v4_sources 和 test_v4_retrieval 共 45 项通过。

关联原需求 02,03,07,09,14,30,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-32g / 40i · 原件表单失联查证

保存断线后列出上次类型、内容及可选别名；本人点击后只读核实来源与首版决定，保留后续输入并显示记录当前状态。JS 语法与 v4_documents Chromium 通过，原件保存响应中断后实测仅发出一次 lookup_note，未重发保存，后续手动原样重试只保留一条记录。

关联原需求 02,03,07,09,14,30,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60w / 61o · R24 独立变更复核

固定 9d36db5 四组首次退出零，205 项 Python、411 项 JS、迁移 7、主组 Chromium 15 套、OCR 两套各三进程及冷恢复通过。[复查命令与限制](docs/research/V4-R24.md) 覆盖相对 R23 的 13 笔提交。fdfae29 起另验，命令语法及预检单测 2 项通过。

关联原需求 02,03,07,08,10,11,13,14,15,20,22,23,24,26,27,28,29,30,32,33,34,37,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06v / 44h · 对话筛选后的用量汇总

展开后按完整模型名、回执和许可分组。按指标分别显示有读数的轮数与总轮数，包含待验收回执，缺读数不补零，令牌数及纳秒用整数累计。JS 语法与 v4_compare Chromium 通过，11 次合成调用后断开引擎，覆盖翻页、重授分组、输入缺测、输出零、不同精度耗时、筛选与窄屏。未推算费用。

关联原需求 07,15,20,22,24,26,33,34,36,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-26j / 44i · 分设备指标按采样时间翻页

沿用只读性能查询，以设备序号和名称、指标、排他时间上限核对七天内已记录采样。缺项、失败和零值分开，不归因到任务，不探测硬件。test_v4_telemetry、test_task_mcp、test_b5_b7_telemetry_collab 15 项及独立 SDK test_v4_mcp_client 3 项通过，覆盖 stdio、FastMCP、本机共用数据、换卡、分页、无库不创建与错单位拒绝。设备为合成读数。

关联原需求 07,24,26,29,32,36,42,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-44j / 48g · 工作台查分设备历史

从当前及最近读数选择设备和指标，按时间翻页，显示本页最低最高与有读数次数，换选清除旧结果，提示同槽同名设备不能区分。首次 Chromium 旧定位器同时命中新增选择项，限定读数标题后 task_core_workbench 通过，覆盖 16 次采样、零功耗、缺测、采样失败、键盘翻页与 320px。node --check 通过，无真实 GPU 结论。

关联原需求 07,24,26,29,32,33,34,36,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01h / 11k · 旧控制台命令显式打开统一工作台

dashboard --unified 限已有统一实例配置，沿用本机工作台独占和动态环回端口，旧参数不可混用。无内核明确拒绝回落，未启用真实引擎、远程入口、管家或采样。仅交互终端显示地址，--open 不打印地址。原旧实例默认行为不变。迁移、CLI 导入、ship、实验入口和预检共 62 项，60 通过、2 项 Windows 条件跳过，迁移探针 7 项通过。替代浏览器打开调用实测本机 HTTP 同账本，未触及正式启动配置。

关联原需求 02,15,16,23,32,33,34,37,41,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01i / 11l · 独立终端与 Chromium 同原单复验

Linux 伪终端在含中文空格的隔离目录启动两次 dashboard --unified。CLI 同编号登记两次，首个 Chromium 核对授权，独立 CLI 执行并确认重复执行未派发，关闭后新工作台验收 47，CLI jobs 和 task-review 复核。v4_dashboard 通过，账本仅一次尝试、一条验收、未创建旧库。仅固定差值，非完整旧功能等价或 Windows 验收。

关联原需求 02,15,16,23,30,32,33,34,37,41,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02i / 10o · 结项后按页重建已验收差值成果

显式确认项目、结项摘要和页码，在同一只读快照先验证全项目的原件和决定，再按登记顺序输出已验收任务编号、两个输入整数、结果和成果摘要。每页至多 200 项，不列取消内容。test_v4_projects 12 项通过，含未结项和错摘要拒绝、负数、分页、页外凭据损坏拒绝、冷恢复字节一致。

关联原需求 02,07,08,15,16,23,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02j / 10p · 结项成果下载与本机复核

工作台已结项且有已验收成果时可选页下载 JSON，显示页数、范围和摘要，提醒文件含原始整数且未加密。重核时仅浏览器读取副本，工作台按原摘要重建，换页或文件清空上次结论。node --check 和 v4_projects Chromium 通过，含丢回执找回项目、重开、单项与清单一致、末尾增字节不符、越界页拒绝、320px。

关联原需求 02,07,08,15,16,23,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34t / 39o · 暂跳目标样本不参与训练

目标复核可按原排序选下一条候选，需同一目标、标注、原词和候选集摘要，补标另核候选位置、原件和判断。默认首条契约保留。检索及目标 25 项通过，含换排序位置、越界、错误摘要、冷恢复后只保存第二条、旧选择失效及目标退出竞争。未自动贴标。

关联原需求 02,03,04,07,08,11,14,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34u / 40j · 在待复核目标样本之间往返

按目标找到多条不确定样本时可以跳过、返回，暂跳不记录判断。已有未保存的判断或理由时先询问。node --check 与 v4_sample Chromium 通过，含两条推荐键盘往返、取消保留理由、确认切换清空，四条已存标注保持不变，核对第二条后补标到五条。

关联原需求 02,03,04,11,14,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35p / 37m · 清场经验复用前验收据

查找和读取保留经验不再初始化写入内核。新增复用读取，要求原件已清场、回执已登记且经验未停用。原有中断复查保留，不把中断摘要交给复用入口。test_v4_clearance 与 test_b4_documents_assets 共 17 项通过，含中断拒绝、错误摘要、无写入、冷恢复一致和停用后拒绝。

关联原需求 02,03,08,11,12,13,14,17,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35q / 36k / 37n · 在文字成果旁查阅本人清场经验

沿用资料区显式检索，点击后只读核对已清场且有效的经验。正文不进入检索，不自动附加或发送。发起停用即收起当前页面的经验，即使未能确认回执。node --check、v4_study_reference 和 v4_documents Chromium 通过，两份不同合成模型草稿查同一经验，无引擎调用增量，未保存输入保留。此为经验供本人参考，不证明模型已学习。

关联原需求 02,03,09,11,12,13,14,15,17,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-21i / 23o · 接力双回复对照独立本机裁决

仅本人已验收的差值任务按同一权威快照复核原数、裁决、指纹和落盘成果，再分别检查两端文本是否完全一致。默认与自建项目均验证两端同错、尾空格、待授权、待审与成果受损，原账本字节不变。offline_receipts、terminal、handoff、preflight 共 32 项通过。仅合成归档，无投递、自动验收或真实账户结论。

关联原需求 02,07,15,16,18,23,25,30,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04n / 14e · 重复下载进度仍需维持租约并检查撤销

先复现连续相同帧下按较早截止线恢复把活跃任务转为 unknown。改为读到下载流时按单调时钟间隔至少一秒复查授权，识别出的阶段维持原租约，不增加重复进度事件。合成回环验证存活、撤销后停止处理下一帧，仍待本人确认停止。A3、队列和适配器 68 项通过，收紧检查频率后专项及安装写入 17 项通过（含重复专项）。无帧时仍依赖读取超时，不证明外部引擎已停。

关联原需求 02,15,16,20,21,23,24,30,35,36,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11m / 14f · 统一恢复入口可固定心跳截止线

task-control 和 taskControl 使用同一可选纳秒十进制字符串，严格早于指定时刻才纳入恢复。缺省保留原全实例行为。A2、迁移与前置共 40 项通过，覆盖相等、续心跳、未来值、缺确认、首轮未决持锁与第二端重复返回零。截止线只筛选心跳，不证明进程停止。

关联原需求 02,15,16,23,30,32,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-14g / 47t · 单任务按尝试及心跳核对恢复

回环工作台和终端提供只读 recovery_target 与显式 recover_one。写事务重核任务、当前尝试、阶段和心跳，单项与整批沿用同一状态转换。并存 CPU 和安装任务，续心跳、阶段变化、跨任务错配、旧请求重放均拒绝。已派发转未知保留租约，未派发才按未发送结束。A2、任务内核、迁移与前置共 64 项通过。未核真实引擎。

关联原需求 02,15,16,23,30,32,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-47u / 48h · 工作台逐单查看心跳并处理未决

可写实例的安装与差值任务按尝试号显示最近心跳和处理后果。取消不改账本，确认后收起旧卡片操作，不自动重发或重载其他输入。320 像素 Chromium 键盘实测撤回确认、核对期间派发、刷新后转为未知并持锁，再次打开须核对停止证据。v4_recovery_target、task_core_workbench 两套通过，JS 语法通过。仅隔离工作台。

关联原需求 02,15,16,21,23,30,32,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34v / 40k · 对比两版标注时逐例返回原文

沿用相邻两版独立选法和历史训练排除，按另测输入顺序只返回两版判定类别。工作台逐条核对当前版与本次另测一致，再按键定位暂选原文。18 项检索与 Chromium v4_sample 通过，覆盖反向判断、交换样本次序、冷恢复、退出拒查与定位后清空。仅本机检索分类，未自动应用、未训练生成模型。

关联原需求 03,06,07,09,11,13,14,15,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60x / 61p · R25 综合回归与切换判断

[独立 Linux 副本 91fd21d](docs/research/V4-R25.md) 25 组退出码均为零，150 个 Python 模块各列一次，1736 通过、7 项 Windows 条件跳过，JS 411、迁移 7、主组 Chromium 28、旧组 6、可选文档与 OCR、常规和延迟 TLS 均通过。原 47 项与八路径仅复核已有证据，切换仍暂缓。性能为共享主机短窗，存在 Pydantic 注解警告。fcaa5e1 起分项另验。文档命令语法与前置两项通过。

关联原需求 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35r / 36l · 标注修订前后复核同一段草稿

compare_draft 要求本人确认相邻两版，核对各自原始证据，使用同一新片段独立计算近邻与朴素贝叶斯建议。仅返回判定、覆盖与提示，不回传草稿。检索和目标 25 项通过，含纠错前后近邻判定改变、与现用结果相符、过长和旧样本拒绝、冷恢复一致及退出拒绝。未证明生成模型训练或泛化提升。

关联原需求 03,06,07,09,11,13,14,15,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35s / 36m · 提问与写作中查看修订对用词建议的影响

对已选标注、当前文字先试算，再由本人决定是否查看相邻两版建议。写作只处理本人选段，改文或切换模型收起结果。JS 语法与 320 像素 Chromium v4_prompt_terms 通过，覆盖两种合成模型、取消、重核、撤回和未发送正文保护。没有额外模型调用，建议差异不代表准确率提高。

关联原需求 02,03,07,11,13,14,15,20,22,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-14h / 22d / 25s · 管家候选时限和可勾选数量

候选按原顺序显示本机授权和任务期限，标出本页最早到期项。等待预算时若任务与授权都会先过期，提示更早到期的授权。勾选实时显示可再选或超额项数，不改顺序、不代选、不消耗外部额度。续领、预算 29 项通过，320 像素 Chromium v4_session 与 JS 语法通过，含超额改选、唤醒失联和重开。

关联原需求 02,15,16,23,24,27,28,30,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10q / 47v · 本机会话内暂存未定稿编辑

与提问暂存独立，单槽绑定已采纳轮次和回执。本人确认后仅在当前宿主内存保留，重取时复核续修来源，来源撤回后仅可清除。写作、草稿、对话 23 项通过，补充异常任务与回执类型后专项通过。并发写入只接受一份，旧修订及别轮拒绝，账本字节不变，不等于持久版本或重启恢复。

关联原需求 02,07,15,16,23,30,32,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10r / 46f / 47w · 成果编辑跨页面取回

本人可在单轮文字成果中核对、暂存、恢复或清除未定稿编辑。回读期间有新输入则保留，来源已撤回拒绝恢复，清除不改编辑框。320 像素 Chromium v4_writing、v4_drafts、v4_prompt_terms 及 JS 语法通过。未写入浏览器持久存储，重开只限同一工作台服务，服务关闭前请另存正式版本。

关联原需求 02,07,15,16,30,32,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10s / 62g · 文字和附录下载后核对

浏览器读取本人指定的本地副本，逐字节比对所选版本正文或按原有勾选重建的附录。文件内容不进入请求，不改编辑。v4_prompt_terms、v4_writing 在 320 像素 Chromium 通过，验证正文、附录、额外换行和不同内容，JS 语法通过。仅核对本次重建，不认证文件来源。

关联原需求 02,06,07,08,09,15,16,17,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18g / 20g / 22e · 区分离线预算终止类型

六种 Codex 限额代码按固定 schema 枚举核对，和中断状态冲突拒绝。Claude 按固定 SDK 解析 error_max_budget_usd 合成结果，额外状态冲突拒绝。仅报告限定代码，费用未知，不接受正文、不切换主体、不重试。固定 Codex 31 条和 SDK 解析探针（含七条异常）通过，终态与离线回执 25 项通过，未接触实际账户。

关联原需求 02,15,16,18,23,24,25,27,28,30,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23p / 51l · 失败和撤销原单独立分页核对

本人按当前默认接力包摘要确认后，逐页检查失败及撤销任务的账本、可用领域证据，按最后尝试区分未领取、未发送、本人核停、解析拒绝与执行已结束。只显示计数，不将失败或取消算作完成。接力和续领 30 项通过，另补测失效会话、撤销后计算文件损坏与停发状态。无真实跨机结论。

关联原需求 02,07,08,15,16,23,25,27,30,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23q / 48i · 工作台接力复核覆盖失败与撤销

在默认包摘要下按本人确认逐页核对，仅显示本页状态和最后尝试来源数。320 像素 Chromium v4_session 与 JS 语法通过，验证空集合、变更后旧摘要拒绝、未领取与已执行后撤销分两页键盘往返、输入保留且无新派发。只查本机证据，不证明真实引擎停止。

关联原需求 02,07,08,15,16,23,25,27,30,33,34,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06w / 48j · 上下文逐轮定位与截断原因

预览和已采纳回查按实际消息顺序给出所用上轮编号，分别提示八轮与 64 KiB 限制。核对父子关系与原问答后键盘返回来源，再跳回同一按钮，收起时移除返回入口。来源编号不进入模型消息或输入摘要。对话、比较与写作 24 项，Chromium v4_compare、v4_dialogue 及 JS 语法通过。仅合成回环。

关联原需求 02,03,07,15,16,20,22,30,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09j / 31g · 指定单份资料检索

search_document 按任务、输入和成果摘要限制到已收录且未清场的一份原件，复用表格命中列与原文定位。即使全库命中完全相同也禁止混用翻页摘要。资料、CSV 和清场共 36 项通过，含不遍历无关资料、原件错配、纯代办、清场后拒绝与字节不变。未改变原有全库检索。

关联原需求 02,03,06,07,10,15,17,26,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-09k / 62h · 目录选定原件后原位检索

目录对已收录、未清场且非纯代办的资料提供单份检索。切换范围清除旧命中、保留关键词，返回检索框，命中绑定原任务和版本摘要。Chromium v4_documents 与 JS 语法通过，含筛选、键盘选定、原件定位与回全库。未启用未核验格式。

关联原需求 02,03,06,07,10,15,17,32,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33e / 48k / 63e · 记录冲突分开修改预览与窄屏修复

核对最新版本后可对同一基准的两处独立修改预览合并。相邻、重叠、重复边界与超长结果留给本人逐字核对。预览后改稿拒绝覆盖，放回编辑框仍须另行确认。320 像素初测发现冲突提示将页面撑至约 411 像素，修复统一工作台状态栏换行后 v4_note_merge 和 v4_touch 通过，JS 工作台 4 项通过。未判断语义冲突，不自动提交。

关联原需求 02,03,07,09,14,15,16,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10t / 28i · 从同一系列两份已存 CSV 重核分组变化

result_compare 在同一只读快照逐版核对原件、验收记录与成果字节。按完整 ID 每页 20 组，区分新增、移除、金额未知、零和部分缺失，只对双方完整金额求十进制整数差。相同汇总不能证明明细相同。拒绝跨系列、撤回、自比与翻页时原件损坏。tests.test_v4_csv、tests.test_v4_sources、tests.test_v4_portability 共 25 项通过，含恢复版与大整数。仅隔离数据，界面待接。

关联原需求 06,07,09,10,15,16,42，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10u / 48l · 窄屏比较已存汇总成果

从资料区选择同系列新版和较早版本。按 ID 展示双侧记录数、缺失、合计与差额，换选或关闭清空，响应绑定版本和页码。tests_browser.v4_csv 在 320 像素 Chromium 实测 21 组差异键盘往返、跨安全整数的负差额、撤回后隐藏比较及恢复后两版汇总相同。test_task_overview.mjs 4 项通过，实体设备未验。

关联原需求 07,10,15,16,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60y / 61q · R26 独立副本五组回归

[复现记录](docs/research/V4-R26.md) 固定 2ba7c2f，核心 423、旧版 287、JS 411、迁移 7、Chromium 30 套、双 TLS 及离线探针通过。保留 lifespan 警告。48db8b3 起分项另验。新增记录命令通过 Bash 语法检查，tests.test_v4_preflight 两项通过。实装仍暂缓。

关联原需求 07,15,16,20,23,30,32,37,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35t / 47x · 标注改判与整组停用失联回查

按提交前记录摘要查相邻版本，核对理由、正文、整组标注和目标，单条改判另核原件与位置。只回版本和后续次数等元数据，不重发。未查到则保留理由并撤销勾选。tests.test_v4_retrieval 18 项通过，含冷恢复后停用与再查旧改判。tests_browser.v4_documents 通过，注入请求未送达与两次写后断线，观察两次写分别只跟一次回查。未验跨设备。

关联原需求 07,11,14,30,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34w / 39p · 切换目标前保护本人判断

切换复核目标或改原词时可取消离开，取消恢复原值。重复核对同一推荐只定位已开的原件，避免覆盖已填判断和理由。提交时锁定相关字段。tests_browser.v4_sample 实测取消更换目标与原词、回到原件、取消及确认跳过再补标，node --check 通过。未跨重载保存。

关联原需求 11,14,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34x / 35u · 整组与单处按同一组训练标注选法

此前整组复用固定展示双字，单处可选完整词串。现逐份留出只用训练标注选法，保留双字原字段和两路预测。按任务与位置对齐，单路特征重复时不冒充预测。tests.test_v4_retrieval 18 项、tests_browser.v4_documents 与新增 v4_selection 通过，覆盖两路预测相反、单路重复、冷恢复及 320 像素。留出选法不等于独立另测，未自动改检索。

关联原需求 07,11,13,14,15,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35v / 62i · 资料增长后继续整组核对

现行单元格方法每页固定带回已存训练组，流式复验已收录长期资料，另取至多 20 处新命中。按原件去重并跳过双路均与训练特征重复处。翻页绑定标注版本与命中原件，变更后回首页。旧协议和标注上限保留。tests.test_v4_retrieval 18 项及 v4_selection、v4_sample 两套 Chromium 通过，覆盖冷恢复、同源排除、23 处翻页、增加至 24 处后拒绝旧快照与键盘焦点。每页仍扫描全库。

关联原需求 06,07,11,13,14,15,17,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39q / 47y · 目标变更断线后核对相邻决定

按上次提交前版本核对修订正文和退出条件、恢复目标版或退出动作，并核实本人理由。返回版本与后续变更数。无法确认则保留输入并取消勾选。tests.test_v4_goals 8 项和 tests_browser.v4_goals 通过，覆盖未送达、三次写后失联各只查一次、退出后回查旧决定与错误参数。未改变分支和原目标独立退出规则。

关联原需求 03,04,14,30,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06x / 10v · 已采纳问答导出和本机副本对照

回查输入后可确认下载未加密 JSON。只读重验本轮回执和实际消息，附来源编号、模型回执与截断原因，未包含未送入的历史。浏览器比对本地文件不上传。tests.test_v4_compare 2 项及 tests_browser.v4_compare 通过，覆盖断开引擎、原缩进和换行、同长度改一字节、320 像素、未采纳及历史回执损坏拒绝。没有新增推理。

关联原需求 03,07,08,10,15,16,20,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-38e / 07o · 换许可后核对十轮截断与带标签问答副本

tests.test_v4_compare、tests.test_v4_dialogue 与 A3 精确标签独立许可用例共 18 项通过。十轮合成回环中第十轮只带最近八轮和本轮提问，逐条核对实际输入，换许可和冷恢复后副本一致，旧父轮不得直接续问。带标签两轮在新宿主无临时许可，撤权后仍可只读重建。界面明确回复中可能引用更早资料。未调用真实模型。

关联原需求 01,03,07,08,20,22,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06y / 36n · 两模型都可用时主动换模型续谈

在已采纳轮次手选另一个模型，重验来源和目标许可后，只向空草稿复制这一轮问答。不会自动发出或沿用旧授权。tests_browser.v4_transfer 在 320 像素验证同模型拒绝、保护草稿、两轮后换模型单独登记与授权、空父轮及仅发一条本人编辑后的消息。v4_local_model、v4_compare 同过。仅合成回环文本接续，未证明真实模型学习迁移。

关联原需求 01,03,07,13,15,20,22,30,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-17c / 52j · 节点领取未分派即退出不再遗留占用

隔离子进程在分派前退出，修复前重开实测 admitted。NodeDriver 非持久预算路径把领取及分派登记放入同一事务，实际驱动调用仍在提交之后。分派登记前及登记后未提交时退出均回到原队列，无额外事件或占用，原任务可继续。tests.test_v4_nodes、test_a4_nodes_acp、test_a5_handoff、test_v4_acp、test_v4_budget、test_v4_continuation 共 53 项通过，含未知执行占用保护。未接真实外部节点。

关联原需求 16,23,24,25,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04o / 11n / 52k · 模型与资料领取分派同笔落账

Ollama 下载注入提交前故障，旧实现重开实测 admitted。新增 Core.claim_dispatch，下载、推理、库存、安装、解析与本机节点共用事务，外部调用在提交后。下载与推理分派已登记但未提交时抛错均保留原队列、无占用和网络请求，原推理任务仅执行一次。test_a3_ollama_bridge、test_v4_nodes、test_v4_queue、test_task_core、test_task_install_writes、test_v4_sources、test_v4_csv、test_b4_documents_assets、test_v4_lab 共 128 项通过。仅回环。

关联原需求 10,16,21,23,30,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11o / 15f / 52l · 差值与对话执行前复核失败不再消耗尝试

修复前两个注入用例均失败，差值第二次测量读错遗留 admitted，对话许可读取失败产生领取与取消事件。差值二次测量纳入事务，读错回滚，实测摘要不同仍记 not_sent。对话在许可变更共用锁内重新核对，随后领取分派同笔提交，发送前仍核对。test_task_core、test_v4_dialogue、test_task_writes、test_b3_dialogue、test_v4_compare、test_v4_nodes、test_v4_budget、test_v4_continuation 共 97 项通过，含审批版本竞争。

关联原需求 02,16,22,23,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18h / 20h / 21j · 离线区分拒绝、回滚失败和工具延后

固定 Codex v2 40 条通过，新增九类失败。Claude SDK 公开解析器核对七条异常及一条延后工具的合成样本。诊断只回分类，不返回入参或工具名，不确认停止、发起续领或接纳为成果。tests.test_v4_terminal、test_v4_offline_receipts 26 项通过，含混合终态和异常字段拒绝。未运行真实客户端或计费。

关联原需求 02,18,20,25,30,37,42,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-21k / 23r · 接力双记录与本人已采纳问答比对

本机交接包复查对话原单、输入对象、实际消息和验收回执，按协议分别返回与已采纳回复的字节一致性。两侧相同仍可能都不匹配，不认定正确或投递。未验收和缺少上下文摘要的旧 B3 回执仅保留原有双记录比较。tests.test_v4_offline_receipts、test_v4_compare、test_v4_handoff 共 28 项通过，含一端多空格、双方不符、旧回执、上游回复损坏和账本不变。只用隔离合成数据。

关联原需求 07,15,16,18,20,25,30,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-22f / 25t · 批中换版仅回退尚未送出的任务

第二项预算事件写入后、事务提交前模拟本机差值程序变更。修复前进入驱动才报错。现每项开始前检查实时摘要，提交前再测，变更时回滚本次尝试、租约与计量并返回 changed。保留第一项待验收和一单位已用预算，原程序恢复后凭新检查点可另行续领。提交后的独立执行检查仍保留。test_v4_continuation、test_v4_nodes、test_v4_budget、test_v4_handoff 共 44 项通过。未用真实费用。

关联原需求 16,20,23,24,25,27,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23s / 25u · 管家最近一批按勾选时授权与原单现状核对

仅在宿主会话内保存勾选时原单指纹和授权修订，查询时复核原项目与任务。原单仍排队但授权变更时，旧结果不再直接定位，重新核对显示两版。原无版本查询保持兼容。tests.test_v4_continuation 24 项及 tests_browser.v4_session 通过，覆盖停发后更新、320 像素键盘定位和无新增尝试。

关联原需求 02,16,23,25,27,30,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23t / 25v · 跨会话复核清单授权版本

保留 owner-selection:1。可另选第二版携带授权修订，摘要绑定项目、任务顺序、原单指纹、所列授权的程序摘要与期限。只读核对现状，摘要不证明派发或文件来源。tests.test_v4_continuation 24 项和 tests_browser.v4_session 通过，覆盖换宿主、勾选第 1 版后续到第 2 版、替换修订拒绝、旧清单兼容和账本不变。

关联原需求 02,16,23,25,27,30,33,34,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-44k / 26k · 七天设备目录与历史定位

此前设备一旦离开最近 50 条指标，界面就无法选择。现按需查已记录的槽位和名称，目录分页，可从该设备最后记录时刻向前查。工作台和 MCP 共用只读查询，不触发采样，不将整卡读数归到任务。test_v4_telemetry、test_task_mcp、test_v4_mcp_client 共 18 项通过，保留 lifespan 注解警告。tests_browser.task_core_workbench 在 320 像素键盘找到旧设备并核对合成 7.5 W，真实显卡未验。

关联原需求 24,26,29,31,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-44l / 48m · 设备历史可返回较新采样

在 320 像素 Chromium 用键盘往返。新采样进入后返回仍以原页首为界，同秒修正从 99 W 变为 77 W 时回读新值，切换设备清掉返回入口。只保存时间边界，不冻结历史。tests.test_v4_telemetry 8 项通过，覆盖未来时钟和恰好七天的边界，tests_browser.task_core_workbench 通过。隔离合成采样，无实机功耗结论。

关联原需求 24,26,29,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33f / 46g · 手动刷新前核对记录修订

工作台刷新按钮检测已折叠的正文修订和仅填写理由的输入，取消后展开并定位第一处，确认刷新不提交、不回填勾选。320 像素 Chromium tests_browser.v4_note_merge 通过，覆盖随后发生的并发修订、预览、保存和仅放弃理由时的摘要不变。仅限手动工作台刷新，未覆盖其它操作触发的重绘、浏览器重载或关页。

关联原需求 03,07,14,15,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33g / 46h · 登记目标时保留同版修订

工作台内部操作重绘时只把修订输入交给同一记录、同一摘要且仍可编辑的表单。重新勾选确认，不写浏览器存储，不对变版记录自动套用。320 像素 Chromium tests_browser.v4_note_merge 和 v4_goals 通过，覆盖登记目标、并发改版、合并、手动放弃与提交后清空。换版或读取失败时无法保留原输入，未提供跨页持久草稿。

关联原需求 03,07,14,15,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60z / 61r · 独立副本全组复核

[R27](docs/research/V4-R27.md) 固定 1ca2c40，25 组退出码零，150 模块 1753 项通过、Windows 专属 7 项跳过。JS 412、迁移 7、Chromium 主组 33、旧组 6、可选文档 2、OCR 2、双 TLS 通过。保存 Pydantic 警告及短时共享宿主数据。复查命令语法和 tests.test_v4_preflight 两项通过。52f57dd 起分项另验，八路径 E3 仍缺。

关联原需求 01,02,03,07,08,11,12,13,14,15,16,17,20,21,22,23,24,25,26,27,29,30,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-42a / 44m · 按同一尝试的事件拆分领取到停止时间

同一次权威只读快照检查唯一领取和进入运行事件、序号、时钟、停止回执。独立展示领取至运行和运行至停止，重复事件或时间越界时不拆分。含调度和等待，不推算 CPU、GPU 或费用。tests.test_v4_telemetry、tests.test_b5_b7_telemetry_collab 共 9 项，官方 MCP 客户端 3 项，320 像素 tests_browser.task_core_workbench 通过。

关联原需求 16,23,24,26,29,33,34,36，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39r / 50q · 长期目标退出前核对关联范围

按本页已核对的版本关联，提示有效直接分支数和上次补标关联的有效记录数。退出只影响目标本身。调整输入、切换恢复版本、撤销退出或登记失联后需重新确认。Chromium tests_browser.v4_goals、v4_sample、v4_documents 三套通过，含单分支、五条判断仍只计一份记录、退出后标注与原件回查。数字仅代表加载时状态。

关联原需求 03,04,11,14,28,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34y / 35w · 逐份隔离重选方法并对照固定方法

新增只读 nested_selection，核对已存原件及两种特征，两类各至少三份。每轮排除一份标注，其余样本内部逐份留出选择双字或完整词串，再用外层原件判分。逐轮对照两种固定方法、不确定和误中，未改日常检索。tests.test_v4_retrieval 20 项通过，含外层改判不改变该轮内部得分、方法和预测，全弃答、同分、历史摘要失效、冷恢复一致和停用拒绝。仅估计当前标注组，不替代新资料另测或通用元学习验收。

关联原需求 03,06,07,08,11,13,14,17,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34z / 40l · 从逐轮选法结果核对留出原件

工作台显示逐轮选法及固定双字、完整词串三组计数。展开一轮可查内部得分、判定和本人判断，现场按版本重新核对原件。少于每类三份时解释缺口。320 像素 Chromium tests_browser.v4_nested_selection 通过，覆盖键盘、六轮、停用后重新查证和复算时移除旧输出。v4_sample 通过，五份时无可执行入口。只读隔离复核，未自动改检索。

关联原需求 03,07,11,13,14,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04p / 14i · 拉取空白帧期间核对撤销

回环重现仅有空白帧时错过撤销、未知等待消息推迟随后有效进度续期。拆分授权检查与续期计时，空白和未知帧不续租，已撤销保留待确认状态，断流保留未知及租约。修复前两项失败，修复后 tests.test_a3_ollama_bridge、tests.test_ollama_adapter 共 60 项通过。只覆盖已收到完整行，静默阻塞仍受传输超时约束，未对真实引擎发请求。

关联原需求 21,23,24,30,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03k / 04q / 58i · 重开后核对拉取队尾

inspect_pull_selection 在一个只读快照中绑定原顺序、授权版、指纹和输入。回环第二项断流后重开，未知占用时不给候选，独立确认停止后仅列未动后三项；换版、过期、乱序、指针异常和中间已有尝试时拒绝或清空候选。核对无引擎请求和账本字节变化。更新 [A10](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md)。tests.test_a3_ollama_bridge 和 tests.test_v4_preflight 共 49 项通过。需宿主提供原选择，没有自动续传或实机授权。

关联原需求 21,23,24,30,32,35,36,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-03l / 48n · 本机工作台核对宿主原单

受信宿主可在内存绑定原选择，工作台复用同一账本快照，展示原授权、当前版、占用和候选队尾。网页不能提供选择或发起真实拉取。更新 A10。tests.test_a3_ollama_bridge、test_task_writes、test_unified_workspace 共 63 项通过。320 像素 Chromium tests_browser.v4_pull_selection 通过，验证第二项断流、键盘往返、确认停止后展示后三项、错误替换清空及无新增引擎请求。仅合成回环，未重启自动恢复。

关联原需求 21,23,24,30,32,33,34,35,36,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06z / 36o · 长回复按选段接续

在已采纳问答中只选回复片段，复制到另一许可模型的空白草稿，附原模型、回复摘要、UTF-8 偏移和长度。重新检查原轮次、许可及当前选择。320 像素 Chromium tests_browser.v4_transfer 通过，覆盖超过 16 KiB 的回环回复、截断代理对拒绝、延迟查询期间改选拒绝、原问题与上下文不带入，完整问答旧路径仍单独授权。未自动提交，未验真实模型效果。

关联原需求 03,07,13,15,20,22,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-36p / 40m · 新轮次授权前查证摘录

已登记问题中的标准选段可按来源模型、回执摘要、UTF-8 偏移与长度重新核对。唯一匹配且现场核对原输入后才提示一致，可键盘返回原轮次。只检查指定文字，不证明内容真实或新问题可信。Chromium tests_browser.v4_transfer 通过，覆盖长回复、改一字、截入多字节字符及核对不新增模型请求。手工删掉标头的普通文字不推断来源。

关联原需求 03,07,09,13,15,20,22,33,34,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-13b / 45m · 从未通过前置定位父任务和下游

工作台用同一任务快照核对同流程、先登记的依赖，父项兼依赖仅显示一次。未改流式列表、领取或撤销。tests.test_v4_workflow、test_t4_workbench、test_task_mcp、test_task_writes 共 29 项通过。Chromium v4_prerequisites 在 320 像素核对失败、上下游键盘往返、显式重授执行并验收、下游仍排队。v4_transfer、v4_dialogue 同过。仅直接关联，未实机。

关联原需求 15,16,23,30,32,33,34,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11p / 47z · 失败任务可核对事件

本机工作台按需读取同一任务库最近 12 条事件及更早分页。只显示已知事件分类、序号、时间和尝试，隐藏回执内容、主体摘要及未知事件原文。游标须属于本任务，返回前页也检查最新序号。tests.test_v4_workflow 7 项通过，覆盖其他任务变更不影响、跨任务游标拒绝、同任务新事件要求重查。Chromium v4_prerequisites 320 像素核对未发出、登记、键盘往返及重授后失效。原有完整事件接口未改。

关联原需求 02,16,23,30,32,33,34,36,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-26l · 官方客户端逐页核对精简事件

新增 task_core_timeline，完整 task_core_events 保留。官方客户端从最新页逐页读到首条，和工作台按页一致、与完整事件逆序逐序号核对。验证缺锚、错误游标、额外字段和命令覆盖拒绝，FastMCP 同源读取。隔离 SDK 环境 tests.test_task_mcp 和 tests.test_v4_mcp_client 共 11 项通过。精简仅限新入口，不改变已有完整读取权限。

关联原需求 02,18,23,26,30,31,36,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23u / 25w · 保留勾选时的程序摘要与授权时限

原版授权记录若被同版改写，详细进度曾仍返回成功。改为保留唤醒预览同快照中的程序摘要和有效期，详细进度及带版本清单导出逐项比对。合法新增授权版仍可核对历史。原简版清单、两字段选择接口保留。修复前隔离反例返回 200，修复后 tests.test_v4_continuation 25 项、Chromium v4_session 通过，兼容调整后 SessionPanel 7 项复验。未启用系统常驻或外部执行。

关联原需求 02,16,23,27,28,30,35,36,37,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-63f · R28 工作台简化 DOM 失配

R28 在 0308139 首跑 JS 409 通过、3 失败。独立 git archive 再现三处 rows.querySelectorAll 缺失，补齐测试 DOM 标签、子树查找及属性写入，保留旧断言。只改夹具后同一副本 JS 412 全过，补跑被中断的资料分配探针通过。开发树含任务事件页也通过全部 412 项。未改变产品代码，首跑失败保留。

关联原需求 15,32,33,34,40,43,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-22g / 25x · 后续领取事务重新核对任务指纹与授权时限

在首项已完成后、第二项检查和领取之间，同版更改授权时限。修复前第二项仍执行并计两单位，现逐项绑定批前指纹、时限和原有版本及程序，在预算事件与执行前不一致即回滚。首项仍待验，第二项无尝试无预算，无遗留租约。tests.test_v4_continuation、test_v4_budget、test_v4_nodes、test_a4_nodes_acp 共 41 项通过。仅持久预算本机差值流程，不代表真实费用。

关联原需求 02,16,23,24,25,27,28,30,35,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60aa / 61s · R28 变更复核与失败保留

[R28](docs/research/V4-R28.md) 独立副本 0308139，核心 443、旧组 287、迁移 7、Chromium 35 套、合成 TLS 常规及延迟通过。首跑 JS 409 通过、3 失败，整组返回 1。只替换 c7dca35 所载简化 DOM 夹具后 412 全过并补跑资料探针。复查脚本语法与 tests.test_v4_preflight 两项通过。33e648e 起另验，保留警告，未实机。

关联原需求 02,03,07,08,11,13,14,15,16,17,20,21,22,23,24,25,26,27,30,32,33,34,35,36,37,38,40,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-51m / 53f · 冷备逐笔核对任务登记与领取版本

修复前独立导出 c8190af，缺登记、登记指纹不符、授权版本错位、漏领取、授权晚于领取、授权时限为零共六个损坏样本均被接受。现按账本序号检查每个任务及每版授权和尝试，允许未领取即续授权。test_task_migration、test_instance_archive、test_v4_portability、test_v4_continuation、test_a3_ollama_bridge 共 123 项通过。R2 冷恢复、四次成长回放、旧表格回放及 7 项迁移通过。仅隔离副本。

关联原需求 01,02,03,08,16,23,30,37,39,40,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-51n / 53g · 历史尝试的撤销和停机顺序

0b49ad0 的隔离副本接受了 5 种缺失或错序的历史记录。现在按每次尝试核对领取、派发、失联、撤销请求、停机及复核，含拒收后撤回和未派发分支。迁移、清场、资料、对话、安装、桥接、续领与可移植性 176 项通过。另以历史 Git 对象复验 R2 成长四轮恢复与四份旧表，均通过。仅隔离 E2。

关联原需求 01,02,03,08,16,23,30,37,39,40,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-13c / 51o · 验收序号必须早于下游首次领取

在 e5a2e69 上分别把父项、独立依赖的验收事件移到领取之后，两份失序副本均被放行。现在按账本序号核对同流程前置项的已验收成果和回执，尚未领取可继续等待。工作流、迁移、任务核心和续领共 97 项通过。隔离 E2。

关联原需求 01,02,03,08,16,23,30,37,39,40,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04r / 44n · 按尝试读取历史阶段和下载字节

合成分层流中断重开后，时间线可回查未知字节、180/200、200/200，状态仍为未知。仅投影绑定本任务尝试、安装能力和规范编码的阶段与计数。外任务编号、重复键、越界数和额外字段均不展示。初测发现原始事件分页查询误带新别名，已恢复原查询。桥接、工作流、安装和 MCP 81 项通过，另含重叠的官方客户端环境 11 项通过。隔离 E2，未运行真实模型。

关联原需求 02,15,16,20,21,23,26,30,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04s / 44o · 任务卡回查安装阶段及字节

在 320 像素宽工作台按尝试展示历史记录，提示不能据此判断当前可续传。未绑定分层总额的流不显示 100/100，已记录的 110/200 和随后引擎核验按倒序可查，未决租约保留。解析器拒绝处理单列。收窄首测同时匹配原单和任务卡的定位后，Chromium v4_pull_selection、v4_catalog 与概览 JS 4 项通过。合成 E2。

关联原需求 02,15,16,20,21,23,26,30,32,33,34,35,36,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11q / 60ab · R29 工作台并发快照复验

a0460e9 独立项目组复现 1/12 失败。任务读取改用迭代器后，旧测试仍在未调用的 _jobs 注入取消，第二次快照仍为排队。现于汇总前提交取消，另连核实已取消并断言钩子只执行一次。第一份任务、接力和项目仍一致为排队，重读一致为已取消。a0460e9 仅换这一测试文件后 12 项通过，当前项目、工作流与 MCP 28 项通过。生产代码未改。R29 其余结果另计。

关联原需求 02,15,16,23,30,37,40,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34aa / 35x · 对照误中和漏掉的代价

各自将误中或漏掉计两分，其余错误与不确定计一分，正确零分，平分仍取双字。内层选法与外层判定分开，逐轮统计改选、各类结果和代价。八份反例中默认正确数选双字，两种假设下双字 10 分、完整词串 9 分，改判新样本不影响选法。复用与另测共享算法，不更改检索、不保存另测标注。检索学习 21 项通过。仅本机小样本 E2，不推断真实效果。

关联原需求 03,04,06,07,09,11,13,14,15,17,26,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34ab / 35y · 工作台回查错误代价对选法的影响

逐轮留出可展开两种代价假设，按相同计分对照默认和加权选法，显示换法轮数、漏掉、误中和不确定。复用页显示训练得分，另测页显示改选方法在新资料上的结果。只作比较，不切换检索。相同源码隔离副本 Chromium v4_nested_selection、v4_sample 与概览 JS 4 项通过，逐文件比对一致。仅合成 E2。

关联原需求 03,04,06,07,09,11,13,14,15,17,26,32,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-19d / 52m · ACP 初始化之后撤销不再创建会话

在隔离 stdio 子进程的初始化响应处撤销，旧版仍写出 session/new。现于启动进程和发送各请求前复核运行尝试、节点版本与授权，保留已经开始提示时的取消通知。测试捕获实际写入序列，防止误把子进程未及读取当成未发送。未决租约保留。隔离 ACP、节点、预算和续领 57 项通过，未接外部账号。

关联原需求 02,16,18,23,24,25,28,30,37,40,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-19e / 52n · 提示超时后限时通知取消

e630ba5 隔离子进程只收到初始化、建会话和提示，等待超时未获取消通知。现在在关闭进程前对当前提示最多通知一次，发送和等候合计限时 250 毫秒。超时继续上报，取消应答不当作停止证据，不登记成果，未知状态和租约保留。ACP 与节点 26 项通过，未使用真实代理。

关联原需求 02,16,18,23,24,25,28,30,37,40,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23v / 11r · 封包前核对每项尝试历史

33df8fb 上分别删除排队任务的授权事件、失联任务的派发事件，仍能生成新接力包。现复用冷备逐项核验并逐行读取任务，验收记录沿用核对后的成果与独立复核。缺任一事件拒绝封包，恢复原记录后原包可再次核验。接力、续领、预算、项目和可移植性 56 项通过。无凭据或任务正文进入包。

关联原需求 01,02,03,08,16,18,23,25,28,30,37,40,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25y / 11s · 续领中途授权记录丢失时阻止派发

在第二项检查之后、领取之前删除其授权事件，09c2e02 仍执行两次，直到收尾封包才报错。现由唯一任务核心在领取事务逐项检查，第一项仍待验收，第二项无尝试、无租约，仅第一项占用一单位本机预算。续领、任务、迁移、安装、桥接、节点、接力、工作流、项目、预算及 CLI 导入 198 项通过。仅隔离 E2。

关联原需求 01,02,03,08,16,18,23,24,25,28,30,37,40,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-54f / 53h · 停机来源与失败原因一致性

隔离副本上失败原因缺失、与停机记录不符、取消后仍带错误三种情况原先都未阻断升级。现升级保护只读停机及尝试元数据，冷备逐项检查复核同一约束。SQLite 读取限制与原文件比对确认未触及会话、输入、事件、成果或审阅正文。迁移、更新故障、任务核心、接力和清场 92 项通过，未执行真实升级。

关联原需求 01,02,03,08,16,23,30,37,39,40,41,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-38f / 58j · 冷备恢复中的成长轨迹

一次性离线复演新增目标各类步骤、笔记类型及状态、修订数和标注组汇总。两级分支与恢复退出逐项核对。独立副本区分活跃六条、单独停用后历史一组、整份笔记停用后非活跃一组。报告不输出原文或编号，A10 附录给出复验方法。目标、检索、可移植性、清场和来源 41 项通过，扩充整份停用分支后定向复测通过。Linux 合成 E2。

关联原需求 01,02,03,04,06,07,08,09,11,12,13,14,17,30,38,40,41,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-53i / 58k · 救援副本的未决执行与停机证据

冷备复演输出尝试数、未决数、各类停机回执和占用租约数。对同一任务在取消请求与本人核实停止后各取独立副本，先验后者再验前者，确认旧副本仍提示待核实。失联副本未激活，未输出尝试编号。冷备、移植、目标、表格及文字 39 项通过。仅隔离 E2。

关联原需求 01,02,03,08,16,23,30,37,39,40,41,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60ac / 61t · [R29 综合回归](docs/research/V4-R29.md)

独立副本 a0460e9 首跑 1780 项 Python，1772 通过、7 项 Windows 跳过、1 项工作台并发测试失败。仅替换 2b0c130 测试文件后项目组 12 项通过。JS 412、迁移 7、旧版 287、主组 Chromium 36 套、旧组 6 套与双合成 TLS 均通过。报告核对 150 模块及 25 组日志，预检 2 项与 47/64/8 链接通过。后续增量分计。仍缺 E3。

关联原需求 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-43c / 25z · [三版空闲复测与管家面板](docs/research/V4-IDLE.md)

R27、R29、6bc2d3d 正反顺序六次运行合计 18 窗，未复现宿主持续升高。新增 --panel 走 Chromium 两次明确勾选确认，50 毫秒服务等待下三窗 198、199、197 次循环，零页面请求、新连接或进程写入，原账本摘要未变。实验入口与预检 6 项通过。短窗不推算真实引擎功耗，E3 未验。

关联原需求 02,15,16,23,24,26,27,28,29,30,32,33,34,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-43d · [研发宿主空闲循环](docs/research/V4-IDLE.md)

两处隔离实验宿主关闭检查改用标准库默认的 500 毫秒间隔，收到请求仍即时唤醒，关闭等待可能增加约半秒。管家面板三窗服务器循环从 198/199/197 次降至各 20 次，零页面请求、新连接和写入，第二项确认前账本不变。实验室及库存 9 项、Chromium 面板、实验重开和合成库存对话均通过。未改正式宿主，未测实际能耗。

关联原需求 02,15,16,20,23,24,26,27,28,29,30,32,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06aa / 45n · 对话查找显示提问和回复命中片段

当前页每轮分列首个提问与回复命中，左右各最多 32 个 Unicode 码点，长查询高亮最多 52 个，不插入原文 HTML。超过 16 KiB 的回复含表情定位、只命中回复、拒收不可见、翻页和清空均已核对。Chromium v4_transfer、v4_dialogue、v4_compare 与概览 JS 4 项通过，未增加模型调用。隔离 E2。

关联原需求 02,03,07,15,16,20,22,32,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06ab / 36q · 按原文定位待摘录的回复选段

选段框支持前后查找与 Enter、Shift+Enter，显示 UTF-8 字节位置。查询改变、未命中或收起时清除选区，手动挪动选区移除旧位置提示。首测发现连续重复文字逆向定位中间重叠一字，改为从本段起点前找完整上一段。Chromium v4_transfer 复验长回复、表情、移动选区和注册后核对，JS 412 项通过。选中不会发送，填入和登记仍需本人操作。仅合成 E2。

关联原需求 02,03,07,13,15,16,20,22,32,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10w / 62j · 跨轮次正文查找复用已验证内容

21 版合成文字按字面查找，修复前读取正文 42 次，现为 21 次。保留整条版本链核验、撤回过滤、跨页快照和无正文结果；撤回版受损仍拒绝检索。文字、暂存和来源 22 项与 Chromium v4_writing 通过。隔离 E2。

关联原需求 02,03,06,07,08,15,16,26,33,34,40，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10x / 51p · 表格成果续版核对父版原件

fa40a0a 上父版原件损坏仍能续版，冷备两版对象各读取两次。现在先按原件复算当前父版再登记后继；损坏时没有新增事件，恢复原件后可正常登记。冷备每版仅取一次对象字节，继续独立复算源表。表格、来源、清场 40 项及 Chromium v4_csv 通过，另以历史 Git 对象复验四份旧表。隔离 E2。

关联原需求 02,03,06,07,08,09,10,15,16,26,37,40，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37o / 51q · 核对清场与验收顺序

将验收或拒收事件移至清场后，旧实现三种在线读取与冷备共四处漏检。现在要求对应尝试先有终态记录，清场限单条任务级凭证，停用在清场之后。clearance、task_migration、b4_documents_assets、sources 共 73 项通过，R2 连续性两组通过。隔离证据，不含设备清理。

关联原需求 01,02,03,06,07,08,09,10,11,12,14,17,30,37,40,41，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37p / 51r · 拒收后撤销仍可清场并冷恢复

原实现先撤销再清场两类拒收均被拒绝，反序则读不出记录并阻断冷备。现按当前尝试的失败事件与账本核实本人拒收或解析退出，保留 cancelled，匹配原凭证并再次确认才能清场。未评审直接撤销不能据此删除，已撤销不能重跑。clearance、sources、task_migration、b4_documents_assets 共 75 项通过，四种先后组合冷备重建与回放均保留拒收计数，无正文输出。

关联原需求 01,02,03,06,07,08,09,10,11,12,14,17,30,37,40,41，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10y / 51s · 成果首版须晚于对应验收

原尝试回执顺序完整但把验收移至首版之后，旧正文和表格仍可导出。现在两类历史都按来源任务首次出现核对当前尝试的验收序号，在线导出与冷备拒绝倒置，另测首存错回执不新增事件。csv、writing、compare、continuation、task_migration 共 95 项以及 Chromium v4_csv、v4_writing 通过。

关联原需求 02,03,06,07,08,09,10,15,16,26,37,40，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05i / 23w / 63g · 恢复清理失联时的接力与只读复查

R30 的 v4_cleanup_history 在复查时失败，独立复现接力包也失败。通用校验把临时标记当作永久停机原因。现仅限已失败或撤销的安装当前尝试，逐项匹配清理事件及唯一标记。未决时冷备、升级、再次删除继续阻止。61dd36b 独立副本仅替换 archive.py，原 A3 49 项通过。当前 A3、task_migration、v4_handoff 100 项含孤立标记拒绝及 Chromium v4_cleanup_history 通过。均为模拟服务，R30 首跑失败保留，不证明真实库存。

关联原需求 02,07,08,16,20,21,24,30,35,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05j / 51t · 清理请求须晚于该尝试的失败或撤销

调换失败与清理的先后，旧复查仍访问模拟库存。现按同一任务和尝试核对在先终态，顺序异常时复查不发请求，升级门禁保留。还原顺序后仅查库存，删除总计一次。已复查后再倒置也阻止冷备。A3、v4_handoff、a8_update_recovery_faults 合计 62 项通过。实机存储独占条件未验证。

关联原需求 02,07,08,16,20,21,24,30,35,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34ac / 48o · 逐份留出判断的两类原件依据

双字和完整词串各自记录相关、误中两组全部并列最相似项，用标注位置、交集数与并集数解释。无共同特征不指定原件，同分继续弃答。留出项不参与自身判断，改其标注不改变该轮依据。报告不含正文或任务号，展开后按版本核对原件，收起该轮清除正文。retrieval、notes 共 36 项通过，另以精确分数复核八份样本完整词串并列项。JS 412 项、320 像素 Chromium v4_nested_selection 键盘查阅两份并列原件、收起重开和停用拒读通过。只解释已保存样本，不自动应用，未证明跨模型泛化。

关联原需求 03,04,06,07,09,11,13,14,15,17,26,32,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39s / 50r · 退出目标确认与保存之间核对关联版本

工作台确认时绑定有效直接分支及上次补标关联记录的版本摘要，写锁内重查。即使数量不变，分支内容变化也拒绝旧确认，关联标注新增或分支退出须重查。目标退出仍不连带退出分支或清除学习记录。旧调用未传关联快照时保留原目标版本校验。goals、notes 与目标补标退出竞争共 25 项，JS 412 项和 Chromium v4_goals 丢失响应回查通过。

关联原需求 02,03,04,11,14,28,33,34,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-22h / 25aa · 本机多项计算分批等待预估

按同一账本中该主体仍在窗口内的实际用量逐次释放，当前页最多 64 项，合并相同等待秒数。工作台在预算不足时提示可覆盖项数与需分批范围。假设期间无新增消耗，按每项一个本机单位，不预留、不自动重试，不代表费用或授权。budget、continuation、nodes 共 40 项，JS 412 项和 Chromium v4_session 通过，含预算调低、调高、窗口边界和只读耗尽状态。

关联原需求 02,15,16,23,24,26,27,28,29,30,32,33,34,37,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35z / 47aa · 修订用满仍可单独停用标注

用第 32 次修订保存标注，原实现不显示单独停用，直接提交也报错。现为旧记录保留一次仅停用的最终转换，正文不变、不可恢复标注或新增普通修订。工作台在剩余空间不足时说明限制。新上限用例含历史原件、失联只读回查和冷备重建，另有 notes 15 项、JS 412 项通过。Chromium v4_nested_selection 双页核对一页停用，旧页重查拒绝并清空。新记录含第 33 次转换，旧校验器上限为 32，旧版本不兼容该记录，实装前需验证降级保护。

关联原需求 02,03,04,08,11,14,33,34,37,40，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-53j / 58l · 旧读取器与满额停用回退边界实测

新增 probe_v4_feedback_compatibility。固定 449e0cc 独立解释器能恢复 32 次修订的副本，拒绝 33 次操作的历史，两个原包复核未变。当前恢复演练均通过，活动标注从四条降为零，reserved_exits 从零变一。A10 与前置手册提示禁止旧读取器接管该副本，恢复旧包可能重新启用标注。仅限隔离演练，不改更新器，不证明任意版本可降级。

关联原需求 02,03,04,08,11,14,30,37,40,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60ad / 61u · R30 独立综合回归

[R30 完整报告](docs/research/V4-R30.md) 固定 61dd36b，25 组中 23 组退出码零。Python 首跑 1795 项，1784 通过、7 项 Windows 跳过、4 项清理校验报错。Chromium 主组先通过 7 套，第 8 套同因中断，另跑余下 28 套通过。独立副本仅替换 bc011e3 的 archive.py 后，原 A3 49 项及第 8 套通过。旧版 287、JS 412、迁移 7、旧浏览器 6 套、双合成 TLS、R2 连续性、固定离线契约及八路径隔离验证均记录。后续增量分项另验。E3 未验，暂缓实装。

关联原需求 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18i / 22i · 同轮多次用量通知的离线核对

新双观察样本通过固定 schema 后，原解析和接力比对均报错。现本地保守子集逐次核对线程和轮次，累计字段不丢失、不回退且总数递增，最后一次请求用量可变小。不合并观察、不估算费用，跨轮、重复、倒序或旧摘要不符拒绝。offline_receipts、terminal、handoff 共 37 项，固定 Codex 六文件 48 条和 Claude SDK 离线探针通过。未运行真实代理，不增加调用权限。

关联原需求 02,15,16,18,20,23,24,25,27,28,30,37,42,43,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-20i / 22j · 会话限额观察独立于任务结果

核对固定 SDK 的 RateLimitEvent，独立摘要绑定会话和事件，报告区分 allowed、allowed_warning 和 rejected。只读结构化计数与时间，屏蔽自由文本，不归属单条提示，不确认停止、授权消费或触发重试。固定 SDK 三状态解析通过。terminal、offline_receipts、handoff 38 项通过，含五窗口、越界数值、归属冲突及独立进程回读。未登录、未连接真实账户。

关联原需求 02,18,20,24,25,27,28,30,37,42,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-31h / 62k · 检索有效记录时逐条核对历史

搜索仅保留当前正文及排序引用，匹配后再逐条核验版本，退出目标的关联核对也不再持有全部历史。等时排序与旧版一致，未命中且跨类型记录的旧版损坏也会拒绝。notes、goals、旧认知工作流、目标补标退出 28 项通过。probe_v4_note_listing 在同一 48 条、288 次修订合成库上对照，两次返回一致，先完整收集与逐条读取的 Python 峰值分配为 1810999 和 415432 字节。仅测检索过程，未证明整页常驻内存。

关联原需求 03,06,07,09,11,14,15,17,26,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-40n / 45o · 有效记录显示实际命中位置

长记录命中超出开头 64 字符时，原列表只有开头。现与对话查找共用有界片段和文本高亮，定位前仍核对记录版本与来源。JS 412 项，Chromium v4_documents、v4_dialogue、v4_transfer 通过。实测表情长前缀、字面标签、定位原件、摘录核对及历史恢复，不改变正文。

关联原需求 03,06,07,09,15,17,32,33,34，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07p / 51u · 模型许可须晚于安装验收

把验收移到许可之后，模拟安装和回环 Ollama 各有在线与冷备两处漏检。现对每种许可逐任务检查在先验收、任务级事件和对应工作流，活动桥接还核对最新许可的任务归属。旧版未记许可事件的文件保留既有验证，冷备不继承临时授权。A3、task_install_writes、v4_local_model、v4_dialogue、v4_queue 共 100 项，R2 两组连续性及 Chromium v4_pull_permission、b2_model_center_queue 通过。未接入真实模型。

关联原需求 01,02,03,07,08,20,21,22,30,37，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02k / 51v · 核对全项目结项顺序

保持各任务本身顺序正确，仅将另一任务的结项提前到本项验收或撤销之前。原预检、导出与冷备各两处漏检。现要求所有任务终态都早于最早的结项事件，逐任务核对唯一终态、对应尝试及项目级决定。恢复顺序后可正常查阅。projects、continuation、task_migration 共 82 项和 Chromium v4_projects 通过。

关联原需求 02,07,08,15,16,23,33,34,37,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11t / 23x · 统一领取与接力复验结项

模拟项目关闭但仍排队，旧实现允许重封包和直接领取；跨任务结项顺序异常也能重封。现接力与冷备在同一读事务核对项目和结项凭证，拒绝开放项目上出现结项事件。统一领取写事务复核工作流开放且选中任务无结项凭证，异常不占租约。projects、handoff、continuation、task_core、task_migration、budget、a5_handoff 合计 123 项通过，迁移 7 项和 R2 连续性两组通过。

关联原需求 01,02,03,08,16,18,23,24,25,28,30,37,40,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06ac / 47ab · 超长直接引用在登记前拦截

原接口在直接问答与新问题超过 64 KiB 时仍返回 200，留下无法预览的任务。现在同模型登记在写入前核算 UTF-8 字节，超出一字节返回 400，账本原字节及目录清单不变，同一请求缩至恰好 65536 字节可登记、预览且仅省略更早历史。窄屏可取消引用保留原稿。compare、v4_dialogue、b3_dialogue、writing 共 35 项、JS 412 项和 Chromium v4_transfer、v4_dialogue 通过。合成回环 E2，未实测模型上下文窗口。

关联原需求 03,07,15,16,22,32,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06ad / 36r · 区分旧任务依赖与可执行的对话引用

隔离双模型复现旧依赖后追加同模型追问仍返回 200。带选模凭据的登记现与预览、执行和冷备复用同一上下文规则，逐轮核对原许可回执，拒绝直接跨模型和旧依赖混入的历史。保留 B3 无选模凭据的独立任务依赖。窄屏引用遇到跨模型依赖会保留草稿，新建无引用问题可登记。compare、v4_dialogue、b3_dialogue、writing 共 36 项、JS 412 项、Chromium v4_transfer 与 R2 连续和成长探针通过。合成 E2，未证真实生成模型迁移。

关联原需求 02,03,07,13,15,16,20,22,32,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35aa / 40o · 草稿建议回查两类近邻原件

资料、对话和文字成果选段均可按标注位置及交并计数回查并列近邻。试算不返回草稿或原文，展开后再按当前版本读取指定原件。改字清空，停用后旧按钮拒读。2/10 与 1/5 同分时弃答，双字近邻不解释贝叶斯权重。retrieval 22 项通过，另补同分断言单项复跑通过，JS 412 项及窄屏 Chromium v4_sample、v4_prompt_terms 通过，双合成模型切换及正文核对不增推理、不改账本。E2，未证真实生成模型迁移。

关联原需求 02,03,07,09,11,13,14,15,22,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35ab / 40p · 草稿纠错前后分别定位原件

对话与文字成果选段对照时，上一版按历史序号及修订摘要只读核对，当前版按当前摘要核对。窄屏 Chromium v4_prompt_terms 在两次合成选模下查到同一第五条原件从第 2 版误中改为第 3 版相关，成果选段也能查旧判断，不恢复标注、不改正文或账本、不额外调用模型。大库单条纠错专项与 JS 412 项通过。E2，建议改变不能证明准确率上升。

关联原需求 02,03,07,09,11,13,14,15,22,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-08i / 36s · 双回复分别核对近邻依据

同题同上下文的已采纳回复按各自模型标出近邻入口。合成回环固定两种词义，关掉推理服务后分别查到 ranking query 相关和红外信号误中原件。切走标注清除两份依据，停用拒绝重算。窄屏 Chromium v4_prompt_terms 核对两次请求消息一致、回查未新增推理和账本未改写，dialogue 与 compare 共 20 项、JS 412 项通过。合成 E2，不评价真实模型优劣。

关联原需求 02,03,07,09,11,13,14,15,20,22,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07q / 23y · 接力候选分清模型换版与本进程许可

复现重新许可后的旧轮次及精确标签的当前进程临时许可都列为可续领。接力投影现按同一账本核对待执行对话的节点、绑定、许可代次及回执，临时许可不跨宿主继承，原会话仍可正常预览执行。核对不请求引擎，不将问题或模型名放进包。handoff、A5、dialogue、续领、离线回执及 A3 共 124 项，JS 412 项与 Chromium v4_session 通过。E2 隔离回环，未跨真实账户。

关联原需求 02,03,07,15,16,20,22,23,25,32,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-22k / 25ab / 52o · 预算和派发时序在提交前核对

复现第二项写预算事件时墙钟回退，原逻辑会让第二次驱动执行，事后才发现账本时序异常。现在同一事务按尝试核对开始、准入、预算检查、派发、计量与当前时刻。三处时钟跳变都回滚且不留租约，批内首项仍待验收，重试第二项后合计两笔。节点、A4、预算、续领及接力 52 项隔离测试通过。只覆盖宿主工作单位，未使用真实账户或计费。

关联原需求 02,16,23,24,25,26,27,28,30,37,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01j / 44p · 旧入口和任务读数只用同一份有效回执

修正旧对话用布尔、负值、浮点或超范围数据计算速度，超大计数还会让正常回答抛异常。文本、向量和截断提示统一只认非负且浏览器精确可表示的整数。连续收到部分回执时清除上一份引擎读数，不把前一次令牌数与本次时长拼接。零令牌有效，零时长不报速度。performance、ollama_adapter、chat_page、v4_dialogue、studio 合计 101 项通过，再补截断提示断言后前两组 24 项通过。仅 E2 合成测量，真实设备速度未知。

关联原需求 07,15,20,24,26,32,36,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07r / 58m · 旧版模型安装验收拒绝截断与无效读数

离线复现布尔令牌、超范围显存、显式截断仍过关，空正文类型异常及负时长写入回执。开发分支沿用文本完成校验，令牌及显存须为正的精确整数，时长无效记未知，缺失结束原因不填 stop。11 种离线场景通过，remote_official_setup、remote_access 与 ollama_adapter 合计 58 项通过，新增结束原因记录后 setup 6 项复跑通过。[A10](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 列明驻留证据限制。未安装或访问真实设备。

关联原需求 07,15,20,21,24,26,36,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07s / 05k · 旧入口推理前重新核对授权，释放后复查驻留

合成故障复现探测后撤权、发送前后目录变化、驻留换版、共享和迟迟不释放均可能被旧入口误判。现发送前重核授权，失联、未完成或错名不追加卸载，目录变化或非单独原版驻留不释放。按名释放仅一次，延迟时只读复查，最后复核目录。remote_official_setup 与 remote_access 两项相关用例合计 10 项通过。[A10](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 记录非原子查询限制，仍需独占实机证据。E2，仅开发分支离线夹具。

关联原需求 02,07,15,20,21,24,28,30,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60ae / 61v · [R31 独立回归](docs/research/V4-R31.md)

固定 9b8f9a9 的独立 Linux 副本 25 组首次退出码均为零，150 个 Python 模块 1806 通过、7 项 Windows 跳过，旧版 287 和核心 485 项在内。JS 412、迁移 7、主组 Chromium 36 套和旧组 6 套、可选依赖与合成双 TLS 通过。旧读取器不兼容第 33 次停用修订。预检专项 2 项通过。1939541 起另作分项验证。八条路径仍缺 E3，未达正式安装条件。

关联原需求 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-54g / 51w · 租约心跳必须落在本次尝试期间

复现末次心跳早于领取、晚于停机和非数字时升级未拦。现等于开始或结束合法，越界或错误类型使升级状态不可用，冷备及接力拒绝，工作台仍可查异常读数并标记未决。升级保持元数据限制，SQLite 访问守卫与原文件字节核对通过。迁移、计量、接力、续领及 A3 共 139 项通过，保留其他租约检查后聚焦复跑 42 项及迁移 7 项通过。隔离 E2，未操作真实升级。

关联原需求 01,02,03,08,16,23,30,37,39,40,41,43，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-14j / 52p · 时钟回退不覆盖心跳，不提前释放

复现墙钟退后一纳秒仍能覆盖最近心跳。续租和停机现在按同一事务核对最近心跳与当前时刻。故障注入验证续租返回失败，旧心跳不动，重开不会误收，完成和人工确认都不能写入倒序停机，未知任务保留资源，时间恢复后持原证据正常确认。task_core、迁移、A2、预算、节点、续领、计量和接力 130 项通过。E2 隔离实例。

关联原需求 02,16,23,24,25,27,30,37,39,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-11u / 14k · 活动尝试与资源租约双向核对

复现整组租约丢失后第二项可重复领取、部分丢失后还能续租。领取在同一事务内核对每项活动尝试的状态、当前任务、授权版、指纹和能力对应资源。派发、发送前检查、心跳和停机按本次尝试复核，损坏时拒绝继续，不擅自重建租约。任务、迁移、A2/A3、对话、项目、预算、续领、节点及接力共 207 项、迁移 7 项、R2 连续与成长及 Chromium b8_eight_journeys 通过。E2 隔离实例。

关联原需求 02,16,20,21,23,24,25,27,28,30,37,39,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04t / 14l · 下载阶段与心跳识别同一帧

复现 pullingError、空后缀和错位层缩写仍会续租，旧入口把 10 字节误报为 81。统一桥和旧版下载现共用层状态匹配，支持已有 pulling 和 pulling layer 以及与帧内摘要相符的 12 位或完整层名。重复合法进度可续租，未知帧仍核对撤销，不得凭未知帧推进阶段。A3、旧模型管理及适配器共 223 项通过，隔离回环 E2。

关联原需求 07,15,20,21,24,26,30,35,36,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-04u / 47ac · 下载半行撤销与超时

回环服务撤权后保持半行不结束，旧实现 3 秒未返回。现每次收到不完整片段也复查授权计时，不认作进度。旧入口在半行和响应末尾核对截止时间。逐行上限含换行，完整多块传输进入待验收，缺尾块即使已见 success 也保留未决且不重发。A3、适配器与旧进度 73 项通过，Chromium v4_pull_selection 通过。无新数据时仍依赖套接字超时，未证远端已停。合成 E2。

关联原需求 02,07,15,20,21,24,26,30,35,36,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39t / 34ad · 目标选样不再只靠猜词

本人选定有效目标后，可按目标原文词串和相邻汉字对一次扫描获准长期资料。跳过别名本身、定义、历版训练原件和重复训练特征。核对前 64 个不同词，按原件覆盖优先列出最多 8 个命中 1 至 20 处的范围。只回传目标中的词和计数，选用后仍由本人另查分歧，未推断标签。检索与目标 31 项、JS 412、窄屏 Chromium v4_sample 通过，包含键盘选用和放弃换词保留判断。E2，不是常驻自主发展。

关联原需求 02,03,04,06,07,11,13,14,15,17,28,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-47ad / 39u · 目标补标失联后只读核对保存结果

核对原版本、判断、原件、理由及目标历史版本，仅返回版次和后续修订数。核对的是保存结果，无法据此还原当时搜索范围、排序或请求身份。未确认时保留理由并撤去勾选。检索及目标 31 项、JS 412 项、Chromium v4_sample 和 v4_documents 通过，含发送前断开、提交后丢响应、后续停用和错误绑定拒绝。Linux 合成资料 E2。

关联原需求 02,03,04,07,11,13,14,15,28,30,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-47ae / 34ae · 手选组与独立原件补标失联核对

首次手选对照完整有序标注组，独立追加核对原件、输入与解析摘要以及旧组，拒绝把布尔值当位置、数字当判断。只读核对保存结果，不能证明请求身份。独立追加另经冷恢复重查。三项检索专项、412 项 JS、Chromium v4_sample 和 v4_documents 通过，覆盖请求未到达及成功后丢回执，并检查追加、改判、停用各一次写入一次核对。Linux 合成资料 E2。

关联原需求 02,03,06,07,08,11,13,14,15,30,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37q / 47af · 临时学习清场断线时核对完成状态

提交前收起当前检索摘录并取消勾选，失联只核对本任务原件、解析摘要、清场修订号和本人摘要的散列。只有清场凭证成立且两份文件均已移除、经验未停用才确认，不回传正文、不自动重发。失败保留本页输入以便复核。20 项清场、412 项 JS 和 Chromium v4_documents 通过，含写前断线、已提交丢响应、删除中断与错误版本。仅本页与本隔离实例，未覆盖其他打开的页面、历史备份或物理擦除。

关联原需求 02,03,06,07,11,12,14,15,17,30,33,34,37,41,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34af / 47ag · 对照试算整组替换与失联复核

修改保存理由撤销勾选，提交时锁定本组选择。失联核对完整有序标注、理由和前版，不以当前检索窗口代替历史。只证实保存结果，不还原当时试算快照。检索新增专项覆盖连续两版、资料增长与串版拒绝。412 项 JS 及 Chromium v4_documents 通过，覆盖请求未到达和提交丢回执。Linux 合成资料 E2。

关联原需求 02,03,07,11,13,14,15,30,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35ac / 40q · 提问时按需查阅清场经验

只查本人保留的抽象经验，关键词单填，主动点开才显示。手选模型、同题另选和复制历史问题走同一变更通知。320px Chromium v4_study_reference 验证双模型查阅前后账本字节不变，查阅请求不带问题、登记不带经验及原文，切换清空，关闭引擎后两份成果仍可查阅。v4_compare、v4_dialogue、v4_prompt_terms 及 JS 412 项通过。隔离合成 E2，不涉及真实模型推理、自动学习或传递。

关联原需求 02,03,05,11,12,13,14,15,17,20,22,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-22l / 25ac · 最后一次停止检查后重验授权与计量时间

离线 Echo 复现旧行为，末次停止检查时将时钟推到授权截止后，调用一次且任务转未决并占一单位。现在线程等待停止锁和程序复测后，提交前复核当前授权，拒绝时钟早于预算事件。快进 600 秒和回退 60 秒均未调用驱动、无占用、预算未扣、保留排队，恢复时钟后可派发到待验收。预算、节点、续领及 A4 ACP 共 45 项通过。只覆盖同一持久预算事务，未验证真实计费或跨机时钟。

关联原需求 02,16,18,23,24,25,26,27,28,30,37,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60af / 61w · R32 独立回归和实装边界

[25 组命令与实测数](docs/research/V4-R32.md) 对应 63e49ff，150 模块 1831 项中 1824 通过、7 项 Windows 跳过。旧版 287、核心 500、JS 412、迁移 7、Chromium 36 主组与 6 旧组、双 TLS 通过。旧版 33 次停用修订不兼容，保留 Pydantic 警告。文档前置测试 2 项通过。3e0151c 起另验，含 9bd9bfc。真实设备和外部账户未验，E3 未通过。

关联原需求 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-17d / 50s · 通用驱动提交后传出输入前重验授权

领取已提交却在通用驱动接收输入前撤销，旧实现到迟到回执才报错。现在先重验同一运行尝试、节点、许可与租约。进程内和持久预算两种合成 Echo 在该窗口撤销均未调用驱动，保留已记单位、撤销未决状态和租约，按本次会话独立核停后才释放。节点、预算、ACP、A4 及续领共 63 项通过。只覆盖传入前检查，不能证明外部执行停止。

关联原需求 02,16,18,23,24,25,27,28,30,37,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-20j / 21l · Claude 助理错误消息独立观察

固定官方 Python SDK 6194733 的 AssistantMessageError 六种值和 parse_message 对照通过。只支持单提示、单文字块、明确会话、提示、模型和事件编号的错误消息。只报固定错误类别，即便 end_turn 且随后文本一致也不能作为成功凭证，不回传正文，不推断余额、费用或停机，不重发或换号。终态及回执 31 项通过。官方源码离线核验，未启动客户端。

关联原需求 02,18,20,23,24,25,26,30,37,40,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-18j / 21m · Codex v2 具名错误分支逐项离线核对

固定 cfbdbdc 的六份官方 schema，57 条合成通知通过。逐个对照 CodexErrorInfo 字符串枚举与具名对象分支，另验 activeTurnNotSteerable 的 review 和 compact。保留请求错误类别，拒绝失败码与中断混用。追加指令失败不证明原任务停机，不放行重发或正文。终态和回执 32 项通过。仅验证固定通知子集的结构和本地诊断，未启动客户端或证明实际投递。

关联原需求 02,18,20,23,24,25,26,30,37,40,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-17e / 22m · 进程内额度从派发时计窗

离线模拟等待 90 秒后派发，修复前 60 秒窗口已提前清空，且领取中时钟回退和非有限值均未阻止派发。现将再次取时放在任务事务提交前，异常时回滚，验证第 59 秒仍占用、第 60 秒才恢复。节点、预算、ACP、续领、A4 与核心共 92 项通过。进程内计量随注册表退出而结束，未替代持久额度或外部真实账单。

关联原需求 02,16,18,23,24,25,26,27,28,30,37,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10z / 62l · 汇总成果下载副本本机核对

表格成果逐版核对下载 JSON，先经现有只读接口重建及核验源表、历史与摘要，再在浏览器按长度和每个字节比较。选错同内容另存版、同长改字和旧页跨页撤回均不通过。CSV 13 项、JS 412 项通过。首次浏览器脚本使用单页上下文无法打开第二页，改为显式上下文后 320px Chromium v4_csv 全流程通过，查验请求只有操作和版本号，不上传副本。合成资料 E2。

关联原需求 02,06,07,08,10,15,16,33,34,37,41,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07t / 01k · 旧入口与统一桥接器拒绝含糊的本地模型标识

新专项修改前出现 15 处断言失败。库存及详情的远程字段只接受缺省或空字符串，清单字节须为正的精确整数，统一桥接器保留未提供大小的既有正常标签。驻留读数拒绝布尔与越界数。A3 回环、Studio、个人模型及所有者控制共 260 项，旧适配器 15 项通过，另复测驻留 5 项、Studio 及所有者控制 47 项（重叠不累计）。合成 HTTP 与本机隔离 E2，未连接真实 Ollama。

关联原需求 01,02,07,15,20,21,22,24,26,32,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-07u / 01l · 生成和驻留回执核对本地来源

旧文本、向量、Studio 生成和装卸、统一推理与对话拒绝带远程来源、错误字段或畸形远程标记的响应。直接推理只写入浏览器可精确表示的非负整数计数，异常值改为未知。新增三项修复前 11 处断言失败，修复后通过。A3、Studio、旧适配器及所有者控制共 123 项和 Chromium v4_pull_permission 通过。只覆盖合成与回环，不能证明真实服务来源或真实费用。

关联原需求 01,02,07,15,20,21,22,24,26,32,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05l / 16d · 清理后驻留检查期间库存变化保留未决

回环复现首次查无标签、驻留查询后标签重现却记录完成。现删除后和重启只读复查均核对驻留查询前后的独占库存，目标消失、重现、换摘要或同摘要别名冲突时继续未决。稳定后只读结算，整个模拟仅发一次 DELETE。不保证最后一次查询后的环境不变。初跑误列不存在的独立库存模块，改用含库存用例的 A3、安装写入、本地模型和升级恢复共 116 项，以及 Chromium v4_cleanup_history，通过。未接真实存储。

关联原需求 01,02,07,15,20,21,24,30,35,37,41,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-57c / 58n · 七项 Windows 跳过拆分复查

[A10](docs/research/E3-WINDOWS-3090-HANDOFF-A10.md) 新增只列计划与三组隔离验收入口。六个具名测试按条件分组，另一个依赖既有专用发布环境，明确排除。静态核对 7 个 ID 实际可载入，模拟成功、缺失、失败、跳过均按预期区分。Linux 实际调用 entry 返回 1 且未执行，默认预检不触碰硬件。A10、跨平台和前置测试共 11 项通过。Windows、DPAPI、控制台、原生进程限制与 RTX 3090 均未实测。

关联原需求 01,02,16,23,24,29,32,37,39,40,41,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-05m / 58o · 单独库存登记与常见标签引用阻断清理

修复前两个回环反例均越过拦截，模拟服务收到了删除请求。现对同一清单计算独立观察、旧版省略 latest、限定及显式标签的引用，检查登记中、已登记及恢复任务。回环无实际删除。A10 复验命令 7 项和 A3、安装写入、本地模型、A10 与前置共 94 项通过，重叠不累计。账本摘要不能枚举任意变体、外部引用或其他清单共享层，仍需独立独占证明。

关联原需求 01,02,07,15,20,21,24,30,35,37,41,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39v / 33h · 恢复前逐项核对目标与退出条件

选择旧版立即展示完整目标、退出条件和理由，分别注明变化。切换旧版取消勾选，恢复或退出若会舍弃正在编辑的目标或退出条件，先显式提示。目标 9 项、JS 412 项、Chromium v4_goals 通过，含 320px 同前缀长文本、只改退出条件、取消保留修订和丢响应回查。限本条当前编辑，刷新或其他操作仍可能丢失未保存内容。

关联原需求 02,03,04,07,14,15,28,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33i / 39w · 同版目标输入与未确认登记随本页重绘保留

同版保留其他目标和新增登记的文字、条件、理由、旧版选择及失联登记编号，清除勾选。主动刷新前可取消定位，另一页已改版不自动套用。初次 Chromium v4_goals、v4_note_merge 通过。JS 初跑简化 DOM 三处失败，拆开选择器后 412 项通过。随后 v4_goals 一次退出后请求序列断言失败，未记录实际序列，原因未确定。增强断言输出后同流程连续两次通过，未放宽顺序检查。浏览器整页重载仍清空输入，异版草稿待补只读找回。

关联原需求 02,03,04,07,14,15,28,30,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33j / 39x · 目标改版后只读找回旧输入

本页重绘发现目标改版时，按目标及历史摘要匹配旧输入，单独只读展示，可定位原版、保留到下一次修订或确认后单独清空。不会自动套用、恢复勾选或跨刷新保存。目标单测 9、JS 412 通过。Chromium 再次复现 request 监听只记到编辑而页面已显示核对结果，改在 HTTP 服务交付 local_request 时计数，保留失联后各次操作及回查顺序断言，连续两次 v4_goals 通过。仅合成数据。

关联原需求 02,03,04,07,14,15,28,30,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34ag · 核对哪些标注会改变选法

用固定方法逐份留出的正确数还原整组选法，平局仍用双字。按轮对比只用剩余原件选出的方法，可键盘定位改变选法的轮次并核对同一原件两种结果。未重新训练、保存或自动应用，稳定性不代表正确率。320 像素 Chromium v4_nested_selection 实测两组合成资料，6 份均选完整词串，8 份有 1 轮从双字改为完整词串，对应正确变为不确定。原件核对和停用失效仍通过，JS 412 通过。

关联原需求 03,07,09,11,14,33,34,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-39y / 46i · 编辑目标保留分行

目标、退出条件和理由改为多行输入，提交期间锁定可编辑栏。按控件初始值判别是否改动，未改字段沿用原文，避免单行控件吞掉换行及浏览器把旧 CRLF 转为 LF。新输入按浏览器换行和既有首尾去空白规则提交。JS 412 通过。新增 Chromium 断言首次误查引用笔记清单，改用 goal_list 后 v4_goals 通过，回读确认多行修订、理由和未动退出条件的 CRLF，含 320 像素窗口。

关联原需求 03,04,07,14,15,33,34,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-01m / 56d · 统一入口延迟旧控制台和远程服务依赖

统一实例核对及只开本机工作台无需加载旧控制台、旧工作进程和远程服务。保留旧实例分支，仍在构造旧 Studio 前导入。相同 -B -S 临时 CPU 工作流启动至打开本机端口时，项目子模块 48 降至 36。仍加载共享 Studio 及队列模块，不据此推断耗时。-S 下 test_v4_cli_imports、test_task_migration、test_ship 共 65 项，63 通过，Windows 托管入口和专用发布工作流两项跳过。另跑迁移探针 7/7。

关联原需求 01,02,23,29,32,38,40,44,45,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06ae / 07v · 纯正文回复须能再次发送

旧 Studio、独立适配器和统一推理拒绝带工具调用或含孤立代理码位的正文。对话同时核对外层与消息内层的错误和远程标记，工具调用只接受缺省或空列表，保留合法非 BMP 字符。合成回环验证失败不重发，生成未决仍持有租约。A3、旧适配器、V4 对话、Studio 和性能共 144 通过，补外层调用后定向 1 通过。非真实推理。

关联原需求 01,03,07,15,20,22,30,32,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60ag / 61x · R33 独立副本综合回归

[命令与各组结果](docs/research/V4-R33.md) 固定 1f8c46b，150 模块，25 组零退出。Python 1846 项中 1839 通过、7 个 Windows 条件跳过，另计 JS 412、迁移 7、主组 Chromium 36 套和旧组 6 套、两种合成 TLS。核心组仍有 lifespan 警告，宿主首个空闲短窗占比高于 R32。未测真实 Windows、3090、真实模型、账户及正式升级。7957ff9 起的变化另验。报告链接与前置测试 2 项通过。

关联原需求 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10aa · 旧版文字原样另存保留换行

区分文本框的 LF 显示和原文。读取旧版、本页重开后原样另存保留混合 CRLF、CR 和 LF。直接打开最新版未改不提交，编辑或会话暂存按 LF，非 LF 原文暂存前再次说明。v4_writing Chromium 合成双模型，5 版读入、6 版后续修至 7 版下载与 5 版原文字节一致，未再次推理。文字单测 10、JS 412 通过。

关联原需求 01,03,07,08,15,16,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10ab / 47ah · 文字成果撤回未确认时只读核对

撤回时核对版本摘要，响应丢失时按本轮版本号和完整摘要只读查撤回状态。不自动重交，保留本页编辑，清空失效查找结果并移除相应跨轮选择。Chromium v4_writing 模拟未送达与服务已落账后断线，分别确认原版仍有效和第 7 版已撤回。两次运行通过，第二次区分直接确认与回查提示后复跑。JS 412 通过。

关联原需求 02,03,07,14,15,16,30,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-43e · 空闲期间分线程测量

针对 R33 首窗高读数，Linux 合成任务依次运行 v4_idle --session 及 --panel，六个约 10 秒窗口服务循环各 20 次，页面请求、新连接、进程写入均为零。管家工作线程累计运行时间未增加，服务循环线程每窗 2.402 至 14.122 毫秒。两次唤醒与预算、待验收、无剩余租约核对通过。[逐窗记录](docs/research/V4-IDLE.md)。未能归因先前峰值，不推断真实功耗。

关联原需求 23,24,26,27,28,29,36,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-25ad / 47ai · 管家停止派发丢响应时只读核对

停止请求异常时仅读当前状态，须同一会话且已停止才确认。仅重建管家面板，保留工作台其他输入和目录定位，提醒其他任务仍显示原快照。320 像素 Chromium v4_session 实测未送达、已停后丢响应、宿主换为另一已停会话不得误认，已派发第一项仍可待验收，下一项无尝试。v4_lab 冷重开和 JS 412 通过后补清旧提示，再跑 v4_session 通过。仅本机合成差值计算。

关联原需求 02,15,16,23,25,27,28,30,33,34,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23z / 25ae · 旧勾选清单定位时复核当前授权

保留两种下载格式及旧调用默认返回。只读核对可请求同快照当前授权版，界面明确旧清单没有记录当时授权，不将当前版当成历史凭据。定位前再查同一原单、状态和授权版。Chromium v4_session 跨会话核对两种清单，保持排队中重授 2 到 3 版，旧定位拒绝，重新核对显示第 3 版且未派发。续领单测 28、JS 412 通过。

关联原需求 01,02,03,07,08,16,23,25,27,28,30,33,34,37,43,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-10ac / 48p / 62m · 单项计算副本核对

下载和复核共用原格式重建。重读任务、尝试、输入和验收回执，浏览器独立核算差值及结果摘要，再逐字节比较本地文件。Chromium v4_projects 真实下载、项目不同、空格不同三次仅查询原单，超限无请求，收起清空。首跑打开选择器后 320 像素横向溢出，限制计算卡片内宽度后全套通过。JS 412、v4_lab 冷重开通过。

关联原需求 02,07,08,15,16,23,32,33,34,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02l / 15g / 47aj · 跨页结项后可找回失联请求并离开

另一页结项后隐藏提交栏，待核对请求却仍会阻止切换项目。现在按原项目只读保留本页输入及编号，重验结项、请求完整规格和账本，确认清空本页后可离开。项目单测 16、JS 412 通过。Chromium 首测误等自动刷新，改为按原入口点击刷新，320 像素 v4_projects 实测提交回执丢失期间他页取消并结项，核对已取消原单、保留 007 原输入、取消及确认清空、返回全部任务且账本字节未变。

关联原需求 02,03,07,15,16,23,30,32,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-15h / 47ak · 未确认的计算请求可以单独查询

默认和项目工作流按原请求、输入、截止时间和所属范围只读核对登记身份，不续期、不派发、不验证结果。未找到时保留原编号，不断言请求未到。核对到原单后解除待确认，保留提交后编辑，包括数值相同的 81 改 0081。项目及任务写入 30 项通过，含过期查询和三类 HTTP 中断。JS 412、Chromium v4_projects 通过，补前导零场景后再跑均通过。

关联原需求 02,03,07,15,16,23,30,32,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35ad / 40r · 按登记顺序找回清场经验

资料区、提问和写作旁新增主动浏览入口。按清场事件倒序，每页 10 条，服务核对抽象记录，列表不返回经验正文，选中后再读。保留原关键词检索和非空限制。清场单测 20 项覆盖失效分页、未完成、停用、纯代办及无原文；JS 412 和 Chromium v4_study_reference 通过，320 像素键盘查阅、收起清空、两种合成模型的提问和写作未夹带经验。仍是本人记录和手动参考。

关联原需求 02,03,07,09,12,13,14,15,17,33,34,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-31i / 35ae / 62n · 资料与经验分页保持旧摘要

资料命中来源、清场经验、文字成果按 64 条分批核算 JSON 摘要，保留原字段顺序和旧快照值。文字成果仍逐版核验历史，匹配引用只返回请求页。逐条编码试验耗时较高，改批处理。tests.probe_v4_page_stamp 对照 0、1、63、64、65、10000 条，一万条合成引用仅构造摘要时 Python 峰值字节为成果 7075804 到 52066、来源 5985892 到 39898、经验 5525838 到 36386。不代表整库峰值或提速。完整 12 份 1536 单元检索探针分配 710706 字节。来源、写作、清场共 43 项通过。

关联原需求 01,03,07,08,12,15,16,26,29,40,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35af / 40s · 跨检索对照两条经验

在资料、提问和文字成果的经验区分别选择两条，服务同一只读快照重验清场、输入和成果标识、停用状态，再对照本人经验文字。收起清空选择，复查失败清空对照。未读取问题或作品，不发送给模型，不推断语义矛盾。清场测试 21、JS 412、320 像素 Chromium v4_study_reference 通过，按两组关键词选取并高亮差异，另一端停用后复查清空，额外模型调用为零。

关联原需求 02,03,07,09,12,13,14,15,17,33,34,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-37r / 40t · 经验复核失效时同步收起本页关联内容

单条读取、原单读取或双条对照复查失败时，按任务标识清除同页其他位置显示的相关经验和旧停用按钮。双条失败无法确定哪条失效时两者均收起，不改变账本和草稿。Chromium v4_study_reference 同开资料卡、检索、对照、写作参考后由另一端停用，再查对照时清空旧内容，写作输入仍在。JS 412 通过。未监听其他页面，须本页复查才发现变化。

关联原需求 02,03,07,12,13,14,17,33,34,37,44，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-06af / 38g · 在上下文截断处追溯未纳入的一轮

预览和已采纳回查沿最早入选轮次的父引用定位最近被截掉的一轮。只对同线程、模型、许可代次和回执的已采纳来源提供入口。核对入选消息角色与原文后再记录预览摘要。合成十一轮后重新授权、断开引擎，320px Chromium 键盘往返、收起清理、正文逐条等于实际八轮历史加当前问题，无额外调用。tests.test_v4_compare 与 tests.test_v4_dialogue 21 项、JS 412 项和 tests_browser.v4_compare 通过。未扩展发送范围，无法排除历史回复自行引用旧内容。

关联原需求 01,03,07,08,15,20,22,32,33,34,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-35ag / 37s · 临时学习清场核对 CSV 解码长摘录

用双引号字段复现本人摘要可留存解码后的长原文。原始字面检查之外，从绑定输入逐行核对解析展示形式和解码字段，同用规范化 32 字符门槛。拒绝时未落清场标记且原件和提取记录不变，短标签可用于重新概括。tests.test_v4_clearance、tests.test_v4_csv 共 35 项及 tests_browser.v4_csv 通过。只检查字面摘录，不追改已清场记录，不能识别全部改写或拼接，仍需本人判断。

关联原需求 02,03,06,07,10,12,14,17,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-20k / 18k · 后台任务通知与状态补丁分验，校准协议复查说明

固定官方 SDK 解析六种 task_updated 与三种 task_notification。按会话、后台任务、事件三项绑定，仅输出状态、类型与可选用量。缺身份、混用 killed 和 stopped 或不完整用量均拒绝。离线 CLI 不打开输出文件，不认定停止、交付或主任务完成。复跑固定 Codex v2 schema 57 条，其中 30 条异常，修正复查说明旧计数。tests.test_v4_terminal、tests.test_v4_offline_receipts 共 33 项，preflight 2 项和双官方探针通过。未启动真实客户端或接入外部账号。

关联原需求 07,16,18,23,25,26,30,31,36,37,42,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-20l · 后台任务开始与逐次进度离线回查

offline_terminal 增加显式 --task-history，单条模式保持原边界。固定 SDK 补验 task_started 与 task_progress。限定单任务单会话且已知工具编号一致，退出后的追加、重复编号、缺用量和超出 256 行均拒绝。逐项保留原始读数，不求和、不显示描述或工具名。tests.test_v4_terminal、tests.test_v4_offline_receipts、tests.test_v4_preflight 共 36 项含 CLI 子进程通过，固定 SDK 探针通过。只能证明输入样本在支持的范围内一致，不能证明事件无缺失、实际停机或接力交付。

关联原需求 07,16,18,23,25,26,30,31,36,37,42,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23aa / 25af · 资料候选复核原件和解析器

复现待派发 CSV 在解析程序换版后仍被列为续领候选。现在同一账本快照核对原件、授权节点和当前解析器版本，换版改列待授权，恢复版本重新核对即可，清单摘要和账本不变。原件损坏拒绝核对。界面预先说明读取范围，不传正文，不替代执行时的二进制来源许可、依赖和预算检查。tests.test_v4_handoff、tests.test_a5_handoff、tests.test_v4_continuation 38 项，JS 412 项和 tests_browser.v4_session 通过。

关联原需求 02,06,07,10,16,17,23,25,30,31,37,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23ab / 25ag · 合成安装候选核对清单和程序

复现安装程序版本变化后授权未同步却仍列为候选。将安装原单读取提取成同一事务可用的入口，封包与复核时验证绑定清单、节点和程序版本。程序变化改列待授权，清单损坏拒绝核对，不把模型名和清单写入包。tests.test_v4_queue、tests.test_task_install_writes、tests.test_v4_handoff、tests.test_a5_handoff 共 39 项和 JS 412 项通过。仅限隔离合成安装，未核验实际下载来源或真实模型许可。

关联原需求 02,07,16,20,21,23,25,30,31,37,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-02m / 21n / 25ah · 管家与双回执仅复核所需候选

跟查接力调用方发现，只预览本机计算和单条离线对照时也可能读取其他流程的资料。现在内部按计算流程或比对任务选择候选，所有账本历史、未决状态和整包摘要仍参与核对。测试拦截无关资料读取，验证预览、拒绝跨流程续领、选中计算续领、续领后整包相同与离线双端对照，旧整包仍拒绝。五模块 continuation、handoff、queue、offline_receipts、a5_handoff 共 72 项与 tests_browser.v4_session 通过。主动选择全包核对仍按说明验证各类候选。

关联原需求 02,06,07,16,17,18,23,25,30,31,37,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-60ah / 61y · R34 独立综合回归

[完整命令及组别](docs/research/V4-R34.md) 对应独立副本 21897b2，25 组首跑退出为零，150 模块共 1853 项，1846 通过、7 个 Windows 条件跳过。旧版 288、任务核心 521 已计入。另验 JS 412、迁移 7、主 Chromium 36 套、旧组 6 套、两种合成 TLS、可选依赖及性能窗口。preflight 2 项和链接探针通过。保留 lifespan 警告和实机边界。7112a68 至 33108d8 的九笔增量单独验证，未纳入本轮。47 项逐项保留原判定，E3 未验。

关联原需求 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-23ac / 25ai · 下载接力摘要时刷新动态计数

核对下载前最新七项计数，程序换版、时限变化造成分类计数不同即提示。只比较分类数量，不判断同数候选是否相同。320px Chromium 模拟计算程序换版再恢复，候选 4→0→4、待授权 0→4→0，两次下载仍为相同 64 字节摘要，未派发。tests_browser.v4_session、tests_browser.v4_lab 和 JS 412 项通过。

关联原需求 02,07,16,23,25,26,30,31,32,33,34,36,37,43,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33k · 记录旧版精确恢复多行正文

浏览器会统一 CR、CRLF 和 LF。比较草稿与分开修改时统一显示换行，未改动的旧版恢复仍按原版号交由后端保真处理。只改理由不生成修订，已有理由时载入旧版须确认。混合换行第 5 版与全 LF 第 6 版外观相同，经目标登记重绘后恢复，第 7 版正文逐字等于第 5 版且来源版号正确。tests.test_v4_notes 与 tests.test_v4_retrieval 共 39 项、JS 412 项、tests_browser.v4_note_merge 和 tests_browser.v4_documents 通过。手工改写仍按浏览器换行提交。

关联原需求 03,06,07,08,09,14,15,32,33,34,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-33l · 找回基于旧版的未提交修订

已加载记录的版本变化时，重绘可凭同条仍有效记录的历史摘要找回旧草稿和理由，按版只读展示，定位当时正文，不能直接提交到新版。保留保存冲突前的基版。320px Chromium 复测两处改动并存、取消或单独清空、保存冲突后找回、原记录撤回后不再显示。tests_browser.v4_note_merge 与 JS 412 项通过。只保留在当前页面，整页重载、撤回或无法验证时清空。

关联原需求 02,03,06,07,09,14,15,32,33,34,37,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34ah / 39z · 按实际待复核原件推荐目标原词

一次扫描长期资料，排除历版训练和重复特征后对同一单元仅打分一次。优先待复核原件多、明确分歧多的范围，已一致和无有效上下文不列为候选。界面区分总命中、待复核、分歧及剩余补标上限，不自动写入。实测 cat 命中两份仅一份分歧，fresh 命中但无候选，建议数与逐个打开一致。retrieval、goals、notes 共 48 项，JS 412 项及 v4_sample、v4_nested_selection、v4_transfer Chromium 通过。检索小样本，无自动长期学习或生成模型迁移证明。

关联原需求 03,04,06,07,09,10,11,13,14,15,26,33,34,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

### V4-34ai / 36t · 同批两版检索与草稿建议分开核对

沿用同一批未参与训练的资料，分别展示两版检索和草稿建议的逐例变化、转为正确和不再正确的数量。长于 1000 字的原文仅跳过编辑建议，不计为不确定。改判样本中上一版检索漏掉、草稿建议不确定，下一版两者均正确。核对颠倒顺序、反向判断、混合长短样本与冷恢复。tests.test_v4_retrieval 23 项、JS 412 项及 tests_browser.v4_sample 通过。只验证本机合成样本，不证明真实跨生成模型迁移。

关联原需求 03,06,07,09,11,13,14,15,26,32,33,34,44,46，详见 [47 项交叉证据](docs/research/V4-CROSS-47.md)。

## 当前检查点

上一笔已回读提交 603a86647ccc3e75fe079821928a72176f64fa8f。实时开发 HEAD 与协调锁为准，前任停止且 RELEASED 后才能 CAS 认领。[64 项矩阵](docs/research/V4-64.md)、[R1 固定证据](docs/research/V4-R1-47.md) 与 [47 项增量交叉证据](docs/research/V4-CROSS-47.md) 同时保留。整体 WIP，E3 未验，不可发布。本人要求有序暂停，本笔收尾后停止写入，写锁应以协调分支 RELEASED 的实际回读为准。等待本人明确恢复再认领。最近完整隔离回归 [R34](docs/research/V4-R34.md) 为 21897b2，后续增量按各段单验，未做新 HEAD 全量回归。64 项中 4 项限定范围通过、60 项部分，47 项与八路径保留，Windows/3090、真实模型及账户接力未验。下次从 03/04 拉取原单队尾核对继续，先验证历史授权或派发事件缺失能否误列为候选，以及分层高水位与实际可恢复字节的提示；两项仅为待验假设。其后按矩阵依赖继续。
