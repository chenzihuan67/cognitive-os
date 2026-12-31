# Cognitive OS 人工接力入口

- 唯一滚动入口 [dev/unified-task-core-20270101-t0b / HANDOFF.md](https://github.com/chenzihuan67/cognitive-os/blob/dev/unified-task-core-20270101-t0b/HANDOFF.md)。每个可核验增量与本文件同一提交，当前检查点 SHA 取 GitHub 当前分支 HEAD，下面记录上一笔已回读提交，避免自引用。
- 基线、PR #6 草稿候选 `1a31a274f983b6ca3d4efb1be235dd1a3f24e91a`。保留 [研究八件套](https://github.com/chenzihuan67/cognitive-os/blob/912afec1728c262d11d875e6127d957103fffc4e/docs/research/unified-task-core-20270101/START.md)、其中 47 项累计矩阵和[原始登记](docs/PRODUCT-CAPABILITY-REGISTER.zh-CN.md)，新增要求只累加。既有研究及失败案例保持独立。
- 本分支仅隔离开发。禁止修改候选、main、工作流、签名发布或 Windows 实例。禁用私人数据、真实账户测试、付费调用、自动切换账号及绕过限制。E1 合成结果不能替代 E2/E3 或授权发布。

## 写入与中断恢复

以 [实时锁](https://github.com/chenzihuan67/cognitive-os/blob/coordination/cognitive-os-writer/COGNITIVE-OS-WRITER-CLAIM.json) 为唯一依据。本轮个人 ChatGPT 认领 `personal-dot-t0b-20270101-1725-fc6b0819`，CAS e59a7519fee064d204fe708ea304db30c6340543。检查点记录生成时持锁，结束另行在协调分支 CAS 释放。
1. 只读核查最新用户授权、[三方协议](https://github.com/chenzihuan67/cognitive-os/blob/handoff/three-ai-collaboration-20261226/docs/COLLABORATION-THREE-AI.zh-CN.md)、PR #6、CI、锁、候选和开发 HEAD。检查最近提交的文件差异，复跑下列测试。远端未回读的本地工作均视为待核实。
2. CLAIMED 或归属不明时禁止写入，不按时间抢锁。中断时由所有者确认前任确实停止，原持有者释放或经明确授权按协议 CAS 交接。仅 RELEASED 才用最新 blob SHA 认领新的唯一 claimId 并回读。不同会话只经有合法授权的人工接力。
3. 每次写前核对锁与旧 HEAD，用 expected_sha 快进独立分支，每笔含 [skip ci]、本文件及该增量。逐文件回读和核对 HEAD 后再继续。资源不足时记下断点，完成后仅释放自有锁，回读确认。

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

## 当前检查点

上一笔已回读提交 `4ca5bcb1ed14e8348f924c25747ab941e51d200d`。T0b 准备完成。未实现内核、未迁入生产。下一项实现新实例的 SQLite 事务化领取、任务幂等、资源并发与权限测试。
