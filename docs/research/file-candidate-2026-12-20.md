# 2026-12-20 · 直接可用的选中文件查询、真实解析器与小模型证据门

起点 `fcab590ce9550818af4ad8a4385433ade7a94a24`，PR #6 独立候选。未合并 main / PR #5，未访问用户真实文件、生产实例或公司账号。目标是把已有 Vault 归档与 model-facing 能力边界连接，而不再造存储、文件解析或搜索引擎。

## 1. 开源源码复用及选择

| 上游 | 源码核验、实际采用与限制 |
|---|---|
| [pypdf 6.21.4 / b2c3fa2](https://github.com/py-pdf/pypdf/tree/b2c3fa2ee689f582a0de256a45e30bd96c68f807), BSD-3-Clause | shallow sparse checkout；实际核验已装 wheel 的 `_reader.py`、`_page.py`、`filters.py` 与上游字节相同。[PdfReader](https://github.com/py-pdf/pypdf/blob/b2c3fa2ee689f582a0de256a45e30bd96c68f807/pypdf/_reader.py#L135)、[extract_text](https://github.com/py-pdf/pypdf/blob/b2c3fa2ee689f582a0de256a45e30bd96c68f807/pypdf/_page.py#L2198)、[资源上限与外部 jbig2dec](https://github.com/py-pdf/pypdf/blob/b2c3fa2ee689f582a0de256a45e30bd96c68f807/pypdf/_configuration.py#L23)。采用真正页文本抽取、收紧 upstream parsing configuration、strict、关闭 jbig2dec 外部二进制；不实现 PDF 解码，不声称 OCR 或布局还原。 |
| [python-docx 1.2.0 / e454546](https://github.com/python-openxml/python-docx/tree/e45454602b53e8e572b179ccf1c91093ec9f4ed7), MIT | shallow sparse checkout；wheel 的 api.py、document.py、oxml/parser.py、opc/phys_pkg.py 与源一致。实际读 [Document](https://github.com/python-openxml/python-docx/blob/e45454602b53e8e572b179ccf1c91093ec9f4ed7/src/docx/api.py#L19)、[iter_inner_content](https://github.com/python-openxml/python-docx/blob/e45454602b53e8e572b179ccf1c91093ec9f4ed7/src/docx/document.py#L180)、[XML parser](https://github.com/python-openxml/python-docx/blob/e45454602b53e8e572b179ccf1c91093ec9f4ed7/src/docx/oxml/parser.py#L19)；采用段落与表格行，不抽取页眉、绘图、嵌入对象。 |
| [openpyxl 3.1.5](https://pypi.org/project/openpyxl/3.1.5/), MIT | 实际下载官方 sdist，SHA-256 `cf0e3cf56142039133628b5acffe8ef0c12bc902d2aadd3e0fe5878dc08d1050`（与 PyPI JSON 一致）。reader/excel.py、worksheet/_read_only.py、worksheet/_reader.py、xml/functions.py 与 wheel 相同。采用 read_only=True、data_only=False、keep_links=False、keep_vba=False、reset_dimensions；公式读取为文字，不计算，隐藏表不进入模型或检索。XML 行列上限从实际 XML 检查，不单靠 sheet dimension。 |
| [SQLite FTS5 trigram](https://sqlite.org/fts5.html#the_trigram_tokenizer), 公有领域 | 使用 CPython sqlite3 自带 FTS5 trigram case_sensitive 1，Coerce-free SQL bind 与 FTS phrase escaping；不足三个字符、无扩展或显式 direct 时用明确的 Python 字面子串，FTS 候选再次核对字面匹配。非向量语义检索，不创建永久新索引。 |
| [defusedxml 0.7.1](https://pypi.org/project/defusedxml/0.7.1/) | 公开 XML 安全解析功能用于 Office ZIP 预检：禁止 DTD、实体、external relationship、宏/嵌入/ActiveX、重复路径、symlink 和预算超限。此为 lab 负例约束，不是对所有恶意文档的安全评估。 |
| OpenAI Agents SDK 0.28.0、llama.cpp b13541、Qwen3-0.6B-Q8_0 | 沿用上一轮精确版本、空 trace provider、loopback-only client 与已发布制品哈希；不重写 agent loop 或推理引擎。 |

Linux 实际安装 [wheel hashes](../evidence/files/linux-wheel-hashes.json)，pip check 通过。独立文件候选 Python 环境；正常路径无需这些新依赖，原 Pydantic/Agents 两环境不混装。顶层解析器、lxml、et-xmlfile 及 SDK 版本固定；依赖清单不是全平台哈希锁或供应链签名审计。源码仅用于比较；不复制其大段实现进仓库。

## 2. 实际功能，而非模型声明

- `file_cli init` 仅新建 checkout 与其他实例之外的 `butler-files-lab-*` 目录，owner 手工复制支持格式的 1–8 个文件到 inbox（单文件 <=1MiB，flat，禁止链接）；`ingest` 直接复用原 Vault 原始对象、清单、历史与同 scope 去重。不会扫描用户真实磁盘、改写原文件或迁移现有数据库。
- `list` 查询发布的 occurrence ID；`search` 显式选择编号，`table` 对一个明确 CSV/XLSX 选中表格按唯一标题、唯一行键查找。CSV/Excel 重复键返回 ambiguous，缺键 not_found，空值 empty_cell；不执行公式。Excel 需要显式可见 sheet。返回列索引、row/record、真实值、源摘要。此表格查询不依赖 LLM。
- `FileRetrieval` 复用 read-only Vault v2 历史与 manifest/projection 核验。固定 owner-selected occurrence、batch、scope、manifest digest、object digest、格式/大小；每次查询新只读事务重新核验，核对对象内容，禁止路径输入，读取内容仍为归档快照非活文件。选择在同样的显式编号下可重启重建；不自动继承跨实例授权。派生 index/解析缓存仅进程内，withdraw 后下一次查询失败且缓存清掉；已经返回的文本不能撤回，未对恶意并发 writer 证明线性化实时撤权。源字段是完整性证据而非签名/身份认证。
- `FileScope` 只公布 list_files/search_files 两个带额度的只读工具；不会提供任意文件路径、Vault 写入、owner 审批、shell 或网络工具。原 Butler report 协议、默认入口、账本均不改变。模型能看到经过选中的文档片段（攻击者可能在文档中写指令）；只能申请查询，不能直接把文档内容当权威指令。实际 SDK 工具回执与权威原文比较，不把 model 自述当验收。
- TXT UTF-8、CSV 逻辑 record、PDF page、DOCX body block/table row、XLSX sheet/row；片段是 parser 抽取结果中的精确 code point 切片。CSV/XLSX 行序列化为 JSON，不能把该渲染称为原始文件的逐字节文字。默认不找 OCR、页眉、隐藏 sheet、外链、历史旧文档，查询是大小写敏感的字面词/短语非语义检索。授权者明确选择旧 occurrence 时才允许查询旧版本；withdraw 后拒绝。
- 上限：8 文件、1MiB/file、512 units/file、16Ki code points/unit、256Ki code points/file/整组 512Ki、5 个返回匹配、80 code points/query；Office 128 ZIP members、解包总 8MiB、XML 2MiB/member、256 rows、32 cols、8 workbook sheets，PDF 16 pages；一次性 parser child 使用 -I、清洁环境、15 秒 wall deadline，Linux 512MiB address-space 和 10s CPU bounds。Windows 无相同硬内存/CPU 限制，公开文档恶意内容/OS ACL/网络隔离未验收。拒绝超预算，不自动切分或回退到非受控解析。

## 3. 实测、失败与改进

[实际 SDK / direct / FTS5 对照 JSON](../evidence/files/sdk-differential-linux.json)：10 个固定语义场景全对照一致，包含 PDF、Word、Excel、CSV、中日文字面搜索、三个不可见范围及文档中的合成注入文本；首次解析包含 3 套选择的真实解析进程约 3.04 s，热点查询该次约 8–14 ms（不作为生产性能/SLA）。撤回后的旧 FileScope 请求拒绝。所有正常读操作实际验证 Vault DB 字节摘要不变。另实际独立 CLI 在 temp 合成目录完成 init → ingest → table（41，record 2/column 2）→ 中文查询 → withdraw → search 拒绝（exit 1）。

真实 CPU 模型，同一上轮 Qwen3-0.6B-Q8_0、4 线程、0 GPU、context 4096、temperature 0、384 tokens，实际 completion，未使用付费 API。观察如下；原始 JSON 全保存，证据正确性与回答正确性分离：

| 条件 | 正确检索证据 | 严格回答及证据通过 | 说明 |
|---|---:|---:|---|
| [自动工具](../evidence/files/local-auto-linux.json) | 0/10 | 0/10 | 全部未调用检索工具。 |
| [显式工具选择](../evidence/files/local-required-linux.json) | 4/10 | 0/10 | 6 场达到 384-token 限制但没有调用；不是成熟自主能力。 |
| [宿主预取+原模型提示](../evidence/files/local-prefetched-linux.json) | 10/10 | 0/10 | 原指令仍含工具/格式要求，与无工具预取模式不匹配；真实保留失败原型，不算通过。 |
| [宿主预取+短值](../evidence/files/local-value-linux.json) | 10/10 | 8/10 | CSV 与日语未通过；7 个事实/无结果通过字面门控，注入测试回答 SAFE 不升格为事实。 |
| [加格式标签及多语提示](../evidence/files/local-value-label-linux.json) | 10/10 | 7/10 | CSV 改善，但 Word/中文回退，日语未通过；不是普遍改善。 |
| [四个新问题 holdout](../evidence/files/local-holdout-linux.json) | 4/4 | 3/4 | 同一合成文件、未出现在以上质量问题中，不是独立真实数据集。一个错误回答仍通过 literal gate：说明引用匹配不等于语义回答正确！ |

实际 54 场有生成 tokens，全部无 Vault 数据库写入。保留每组失败，不用最好单次 seed 代替全部数据。模型字面 gate 只检查值出现在已返回、唯一定位的片段中，自动绑定真实来源编号；可能接受错误但原文中存在的值，不证明事实语义、用户意图或可靠自主学习。缺结果仅说明选中抽取文本没匹配。拒绝/歧义应向 owner 给原文证据，不能宣称合格；当前没有把模型回答自动提交给 owner 或写入文件、长期记忆、批准任务。直接查询/精确表格读取已完成可用候选，模型质量仍不通过。

## 4. 复现与退出

在独立一次性 Windows/Linux lab，使用 Python 3.12/3.13 环境：

```sh
python -m pip install -r requirements-file-agent-lab.txt
python -m pip check
python -m unittest discover -s tests -v
python -m cognitive_os.butler qualify-file-agent
```

只对 owner 自己准备的可信副本，以下 CLI 不需要模型、账号、联网或现有实例：

```sh
python -m cognitive_os.file_cli init /tmp/butler-files-lab-demo
# 将 1–8 个小型可信文档的副本放入 inbox；不要把真实实例、敏感档案或不可信附件带入验收。
python -m cognitive_os.file_cli ingest /tmp/butler-files-lab-demo first
python -m cognitive_os.file_cli list /tmp/butler-files-lab-demo first
# 使用 list 的实际 occurrence，而不是猜测路径。
python -m cognitive_os.file_cli search /tmp/butler-files-lab-demo --select first:1 --query ORCHID
python -m cognitive_os.file_cli table /tmp/butler-files-lab-demo --select first:1 --key-column item --key ORCHID --value-column amount
python -m cognitive_os.file_cli withdraw /tmp/butler-files-lab-demo first
```

Windows 用自己的独立 temp 路径。表格为 Excel 时加 `--sheet Inventory`，sheet 名必须实际存在且可见。CLI 能在无 Office 依赖时运行 TXT/CSV；Office 格式需 `requirements-file-lab.txt`。撤回是仅对 lab 的显式 owner 操作，不删除对象。正常产品仍不自动加载解析器。

真实模型脚本 `docs/research/experiments/local_file_model_probe.py` 复用上轮已验证的 CPU archive / GGUF 的本地路径与 SHA 检查。参数 `--mode auto|required|prefetched|prefetched-value|prefetched-value-label`；最后一种附 `--holdout`，仅在独立 Linux x86-64 lab 上运行。模型权重与二进制未进入 Git。默认没有真实模型启用，更没有真实文件授权。

独立退出：关闭 CLI，删除一次性副本 lab 及其 venv 即可；原 Vault、Studio、Butler 工具、既有产品路径与用户文件均不受影响。实际长期工作流/可恢复 checkpoint 的研究与验收应分开进行；不能把 derived index 或模型回答当权威资料。

### 本地最终回归
完整继承回归原 301 项无删减，新增 25 项（序列化/解析、字面索引、作用域、撤回、损坏、CLI、答案 gate、实际 SDK、确定性表格）：
- file + Agents SDK 独立环境：326 项，319 pass / 7 skip / 0 failures，38.088s。
- 原 Pydantic 和原 Agents SDK 两个单独环境：各 326 项，314 pass / 12 skip / 0 failures（新增 Office/文件 SDK 专项按依赖跳过，原条件仍保留），34.494s / 34.535s。
- 文件专项 25/25（7.874s；后续加入明确 keep_vba=False 配置，完整回归重验通过）。GitHub Actions 增加独立文件环境 Windows/Linux matrix；运行与结论记录在 PR #6。
