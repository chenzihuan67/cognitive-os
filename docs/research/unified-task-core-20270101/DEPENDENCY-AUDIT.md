# 冻结版本直接依赖审查

固定版本 1a31a274f983b6ca3d4efb1be235dd1a3f24e91a。完整源码归档解压 1219 ZIP 条目（含根目录），ZIP完整性通过。该 codeload ZIP 的 SHA256 为 34ab3e2b80d7b5f29a667156c4fc03f4cdc539e90e2b665878a07fbabbac8a20；与签名发布 ZIP 的二进制散列不是同一个指标。

扫描范围 649 个 Python 文件。直接匹配生产文件 17 个（OCR独立账本仅为名称命中）、tests/ 目录测试文件 33 个。直接命中不是完整调用图；另有 dashboard_actions、model_install_queue、studio_install、model_cleanup、remote_access、领域实验的间接调用，需按架构文档验收。

## 直接匹配文件
- cognitive_os/butler/archive_evidence.py
- cognitive_os/butler/owner.py
- cognitive_os/cli.py
- cognitive_os/dashboard.py
- cognitive_os/demand_runtime.py
- cognitive_os/host_check.py
- cognitive_os/instance_archive.py
- cognitive_os/ocr_batch.py
- cognitive_os/queue.py
- cognitive_os/ship.py
- cognitive_os/ship_update.py
- cognitive_os/studio.py
- cognitive_os/studio_server.py
- cognitive_os/worker.py
- compute_lab/jobs.py
- mini_center/__init__.py
- mini_center/workspace.py

## 直接匹配的测试
- tests/test_butler.py
- tests/test_butler_archive_evidence.py
- tests/test_butler_continuity.py
- tests/test_butler_lesson_evidence.py
- tests/test_chat_page.py
- tests/test_dashboard.py
- tests/test_demand_routing.py
- tests/test_host_check.py
- tests/test_instance_archive.py
- tests/test_knowledge_migration.py
- tests/test_mini_center.py
- tests/test_mini_host.py
- tests/test_mini_snapshots.py
- tests/test_mini_workspace.py
- tests/test_model_assets.py
- tests/test_model_lab.py
- tests/test_ollama_adapter.py
- tests/test_owner_control.py
- tests/test_performance.py
- tests/test_queue.py
- tests/test_remote_access.py
- tests/test_remote_update.py
- tests/test_ship_studio_hold.py
- tests/test_studio.py
- tests/test_studio_checkpoint.py
- tests/test_studio_comfy.py
- tests/test_studio_launch.py
- tests/test_studio_personal_models.py
- tests/test_studio_recovery.py
- tests/test_studio_resume.py
- tests/test_studio_xl.py
- tests/test_vault_cli.py
- tests/test_worker.py

## 真实重复的启动和升级边界
ship.workspaces 同时创建 Studio 和 dashboard；control.runtime.studio_busy 挂接 app.gpu_busy；ship_update.unresolved 逐个读取两个 SQLite 账本；模型下载也是独立 personal_model_queue 状态。旧 CLI、旧 dashboard、远程 Studio、模型安装器都必须通过共同资源权威。独立 OCR、资料、授权、性能表不是必须强行合并的同类任务权威。

## 冻结基线复验
执行：PYTHONDONTWRITEBYTECODE=1 python -m unittest tests.test_queue tests.test_studio tests.test_worker tests.test_demand_routing tests.test_ship_studio_hold tests.test_studio_recovery tests.test_studio_personal_models tests.test_instance_archive
结果：246/246通过，83.581 s，0失败、0跳过。云端隔离固定源码，不是家庭硬件验证。见 BASELINE-246.txt。

## 独立合成假设验证
authority_probe.py 只验证单SQLite资源占用、编号幂等、未知状态保留、精确旧尝试核对、晚到成果与验收分离。9/9通过，独立临时合成数据；其中确认停止的 proof 是故意简化的合成元组，不能当成实际系统授权或安全证明；不连接任何账号、MCP、模型、真实GPU或生产文件。见 PROBE-9.txt。
