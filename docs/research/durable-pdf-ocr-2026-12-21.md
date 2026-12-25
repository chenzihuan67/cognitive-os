# 逐页 PDF OCR 持久任务候选 — 2026-12-21 JST

父基线 9fc344d39bd0acff848640de53d27582c8cca547（有界父进程传输、Linux libseccomp、Windows Job）；独立候选 PR #6。仍只在显式 owner 选择的、一次性文件 lab 副本上工作，不访问真实私人目录，不登录模型或外部服务。

## 复用与源码对照

- 现有 Vault `snapshot/resolve/checked_bytes`，明示选择和来源 hash、manifest、撤回、只读 transaction。现有 `file_ocr` / `ocr_worker` 的 Tesserocr 2.13.0、Pillow 13.0.0、pypdfium2 5.15.2 及 public data revision/hash 限额，继续用实际 worker，未重写 OCR。拆出 `validate_response` 由单页和恢复后的存储候选共用。无模型调用、无新索引。
- 已资格 LangGraph checkpoint SQLite 3.2.0 安装文件 `langgraph/checkpoint/sqlite/__init__.py` 实际 SHA256 9002925503e8bb11e71deba3df345b1d3cf13d898488bb866b36ff6731769e19，读 `SqliteSaver.setup` WAL、checkpoint/writes schema、`cursor` 锁/commit 和 put。一般计划有 owner review interrupt，需要 LangGraph；这里对固定页序只需单一事务、可恢复 cursor、候选持久。直接复用同一 SQLite/C Python DB API 不引入 LangGraph/消息/序列化依赖（实测无 PIL/Tesserocr/LangGraph 加载的 status CLI），避免图重放每次重算全部 OCR。实际 SQLite 3.55.0，source ID 2026-12-07 14:18:39 c63252be05c68d554991a6c822b67595ea358916c16f2c27d1c611000e56a985。复用 file_workflow 的 plan hash、owner occurrence、lab binding、local_file 校验，以及 Python/SQLite 事务；不手写日志或租约系统。
- 采用普通 SQLite DELETE rollback journal + synchronous FULL（相对 LangGraph WAL，每单页事务，简单读者 status/单写者互斥、限制 sidecar），不是对所有文件系统断电和恶意篡改的证明。跨 Vault 与 job DB 不存在分布式原子提交；每页开始和结束均重新读取 Vault 绑定，status/read/advance 再校验，下次访问拒绝任何已撤回来源。不可逆真实执行仍不在此 lane。

## 代码能力

`python -m cognitive_os.ocr_batch`：init / plan / status / advance / page / discard。单一 lab 内 `ocr-jobs.sqlite3` 仅存计划、每页一个 derived candidate、来源与 digest；不保存原 PDF bytes、traineddata path、凭证、模型或真实 private config。相同来源/选择/语言/公共 revision 的计划重用，不再创建重复任务。每页记录单独 transaction 原子提交；全局 SQLite BEGIN IMMEDIATE writer lease 一次只有一个 OCR worker，崩溃后未提交页重做，已提交页不会重算；status 可并发读取已提交 cursor。每页成功提交后 CLI stderr 只输出数字 JSON 进度。完成再 advance 返回同一回执，不调用 OCR；read page 单份验证 hash+geometry+source/labels，status 只读取小 metadata（不声称读过所有候选文本内容）。候选结果仍不等于真实转录、核验事实或工作授权。显式 discard（必须 job+完整 anchor）只删除衍生页/计划，即使来源已撤回也可做最小清理；无 Vault 写入、无自动销毁，SQLite secure_delete 不保证介质物理抹除，释放 DB 页供未来使用，不自动 VACUUM。

固定资源预算：只接原单页允许的 ≤4 MiB PDF、最多 32 页且明确升序选择、每页 native 512 MiB/10 CPU sec/20 wall/8 Mp/1 MiB 响应；单 DB max 128 MiB、16 jobs、每页候选 max 1 MiB+4 KiB、可用盘基本 reserve 64 MiB+2*max receipt；一页写完后不保留之前页的文本于进程内存。实际限制是在独立受信 lab 内，不保证外部并发写盘、恶意宿主/数据库或任意大量多个 lab；局部 SQL 事务、上界和清理不冒充完整系统全局调度。保留原独立单页工具。

## 实际验收

详见 [合成证据](../evidence/ocr/pdf-job-synthetic.json)。

- 13 专用语义/边界测试（多处 synthetic worker mock，因此不把它们称为 13 个 native OCR 测试）：中断失败保留首个 commit、顺序/范围/错绑定/错来源/几何/标签、撤回（包括 OCR 结束前）、写锁和并发 status、候选损坏/删尾、真实 OS 进程 hard exit 77 后恢复 sqlite、缺失/hardlink、盘余量/任务数、无默认 native import，计划复用/显式 discard。
- **实际 native PDF**：三页 scanned-only，无文本层。独立进程执行 native OCR 后、commit 之前 exit 77，cursor 0；完成第 1 页事务后 exit 78，cursor 1；再起进程只提交第 2、3 页，重复完成无新增。三页与单页原工具输出完全相同，normalized 3/3。无效 [1,4] 选择在 3 页 PDF 拒绝，cursor 0；来源撤回后 status/advance/page 全拒绝，显式 discard 仅删除 3 个候选，Vault hash 不变。相同 plan ID/anchor 复用。原始 PDF 和数据目录路径未出现在检查点。并非真实私人文件。
- **32 页实际上限压力**：源 PDF 362,548 B；全部 32 次真实 native OCR/commit、32 个不同 receipt、32 次进度报告，第 1/16/32 页文本 spot check 实际通过，7.283 s（此合成 Linux 机器，不是用户实机承诺），DB 65,536 B（含上一计划元数据），Vault 不变。32 页并非全量复杂文档 OCR 准确性资格，图片/语言质量仍受前述限制。
- 完整本地 pinned 回归 420 项（411 pass、9 conditional skip、0 fail，69.044 s）；Windows/Linux CI 数、准确 SHA 与 logs 在 PR #6 最新验收评论，不用本地测试代替 Windows 实际测试。真实 OCR workflow 各 OS 都运行完整 native 单页、multi-page crash/resume 和 32-page fixture。

## 复现

在专用 requirements-ocr-lab.txt venv、只用公开已校验数据目录运行：
```sh
python -m unittest discover -s tests -p 'test_ocr_batch.py' -v
python -m docs.research.experiments.ocr_batch_probe <public-traineddata-directory> --output synthetic.json
```
真实 lab 仅由私人 GPT 在有权限的独立目录执行。CLI 例（JOB/ANCHOR 源自 plan 输出）：
```sh
python -m cognitive_os.ocr_batch init LAB
python -m cognitive_os.ocr_batch plan LAB --select BATCH:1 --language eng --page 1 --page 3
python -m cognitive_os.ocr_batch advance LAB --job JOB --anchor ANCHOR --steps 32 --public-tessdata DATA
python -m cognitive_os.ocr_batch status LAB --job JOB --anchor ANCHOR
python -m cognitive_os.ocr_batch page LAB --job JOB --anchor ANCHOR --page 3
# 如明确决定只删除此项 derived job，才调用 discard；不删除 source。
```

下一步权限资格、真实 GPU/模型/硬件、私人文件的本地验收仍不可替代；不能把候选 OCR 输出接入自动授权或当真相。继续处理通用技术时先检查 PR #6 最新 SHA/CIs。
