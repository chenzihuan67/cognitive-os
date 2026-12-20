# 公共后续开发：版式、可靠性、规模化知识、长程代理（2026-12-21 JST）
用户明确要求本会话继续公共通用技术难点，不将这些难点推给私人 GPT。继承 5592dba；独立 PR #6，非默认生产，禁止真实用户数据、模型、地址、凭证、硬件识别信息。以下按实际证据增量维护，不将未来计划当已验收。

## A. 复杂版式候选：实际复用 PDFPlumber
实际 checkout [MIT PDFPlumber af4c1b149d736e876197c345a6b0378d17b3d189](https://github.com/jsvine/pdfplumber/tree/af4c1b149d736e876197c345a6b0378d17b3d189)；读取 page.py 的 find_tables/extract_words、table.py 的 TableFinder/Table.extract、utils/text.py。源实现由字符盒与线交点推断网格，非事实理解；Table.extract 用字符中心落入 cell 的规则，missing cell 为 None，与空单元格不同。对照原 pypdf 页级文字：跨列/绘制顺序与行列关系不必相同。选择几何候选，不替换旧文本抽取、OCR 或宣称自然阅读顺序。固定 pdfplumber 0.11.11、pdfminer.six 20260107、Pillow 13.0.0、PDFium 5.15.2，独立 optional requirements，复用既有 native limits/有界 transport、Vault immutable selection/snapshot。单 1 MiB/16 页中的显式一页；24k chars/256 edges/2,048 words/8 tables/64×32 grid，内存由现有 worker 的 512 MiB commit/10 CPU s 保证（Linux RLIMIT_AS、seccomp 与 Win Job）；无原名、无路径输入给 worker，非完整 hostile-doc sandbox。页面词盒与表格 cell bbox，缺失/merged slots 不推断，重复表头/行、页越界、撤回和异域均拒绝。结果始终 layout_verified=false / claim_truth_verified=false。复杂无框线、旋转、多语言断行、扫描表格和合并单元格仍需独立证明。
实际 synthetic differential：四项测试成功，逆序绘制两个列与表格、几何位置正确、指定 ORCHID 行 amount=41（非邻行 99）绑定 cell bbox 与来源；重复行、None grid、坏 PDF、撤回及越界真实拒绝。CI 新增 Windows/Linux matrix，等待实际结果。

## B–D. 研究方向（未完成）
- 小模型：语法约束不等于事实；从 owner 定义的 query/结构化 source 生成确定性答案候选，拒绝冲突、证据伪造和错误引用；真实公开小模型与原 gate 比较。
- 持久知识候选：复用 SQLite FTS5 trigram（不重复建立内存索引），限定 owner-selected 来源，逐源事务、更新、撤回与 provenance 检验、规模实测。
- 长程代理：复用现有 LangGraph/SQLite，不开放 arbitrary shell/file/network 或自动批准；明确目标/预算、可中断恢复、证据级停止/冲突规则、失败回滚。

## C1. 持久 FTS5 合成知识候选，已实际集成与压力测试
实际 checkout [SQLite bc35c61923c2a6fdd3dc9805f8d7a39af5b9d382](https://github.com/sqlite/sqlite/tree/bc35c61923c2a6fdd3dc9805f8d7a39af5b9d382)（public domain），阅读 ext/fts5/fts5_tokenize.c 的 trigram/case_sensitive 处理和 ext/fts5/fts5_main.c 的 integrity-check 命令。运行复用 Python sqlite3 3.55.0 FTS5，不声称该 checkout 就是所装 SQLite 二进制的精确 build。继承 file_retrieval.matches 的 case-sensitive literal/quoted bound MATCH；当前实现每次在 :memory: 重建索引且最多 8 文件，不适合长程复用。新独立 owner-only SQLite DB：单明确 Vault occurrence 事务添加、同源幂等、单一 derived FTS 文本+元数据、不复制原文件、4,096 sources/1M units/512 MiB DB cap/128 MiB disk reserve、SQL progress budget、最多 64 候选/5 实际回执，短 CJK 字符用有界 instr fallback。没有任意 FTS DSL 或原始查询执行。每个命中先检查 Vault 已验证历史和撤回状态、绑定 manifest/source SHA、实际重新受限解析并比对原 unit/ordinal/location/digest/text。不会把 index 当真值，也不宣称全库无结果（complete=false；候选窗口可能漏结果）。源变更或篡改拒绝回执，撤回先立即阻断读，owner 可显式 prune derived，不删除 Vault，不声称物理抹除。现有 reviewed memory 机制不替换，索引内容只是 owner 选定来源的候选，不代表 owner-reviewed facts。
本地 4 项测试全通过，含重复添加不重新解析、短/长/多语/大小写/引号差分、外域/未选取/withdrawn、伪造索引 text、单源事务注入异常回滚和容量拒绝。
实跑 250 个文件×400 units = 100,000 单元，SQLite 文件 43,155,456 bytes，构建 20.052 s；12 查询核对直接扫描完全一致，FTS SQL median 1.358ms vs 同库全 text instr scan 23.013ms，重新验证来源后的完整 search median 66.915ms。不是私人硬件或通用性能保证。撤回整批 10 sources，prune 前已经无命中，prune 后 96,000 units。实际脚本 `python -m docs.research.experiments.knowledge_scale_probe`；CI 使用相同默认 100k。更大/长期增量、海量向量索引、排序和关键字短语综合仍待扩展；本候选优先固定资源、精确来源。
