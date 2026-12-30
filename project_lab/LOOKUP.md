# 用文字、照片或视频帧找回可复核的来源

在一个公开测试项目里，先选用途，再取匹配项。普通 `find` 仍查整个项目。新命令 `lookup` 不包含尚未确认的学习建议，默认不给正文。命中后可以把 `sources` 原样交给 [resolve](CITATIONS.md) 取得时间、图片或文字位置。要求精确项目版本。用途只负责筛选，同一所有者仍能查看其他用途，私人和公开材料必须分开。

```python
from project_lab.project import Project, head

p = Project(root, head(root))  # root 指向已有公开测试项目
hits = p.lookup("sports", text="球场", limit=8)
if hits["sources"]:
    page = p.resolve("sports", hits["sources"])
```

- 已用本地编码器建立索引时，可按项目里的图片或视频帧检索。指定当前条目编号、单元序号、修订号，以及 [indexes](REPLACEMENT.md) 中要使用的一个 profile。例子 `p.lookup("sports", sample=(item, unit, revision), profile=profile)`。可以同时传 `text="球场"`，仅接受同画面的校对、直接对应画面的 OCR，或在该帧开始时间仍有效的字幕和语音。边界按有理数比较，左闭右开。OCR 跨汉字空格仍标明 `ocr_spacing`，避免冒充原文。文字查询复用 SQLite FTS5 三元组和短词字面查询。
- 只取活动资料。画面检索排除样例所属来源组，其他每组保留得分最高的一个单元，按已归一化向量的内积排序，同分用条目标识和单元序号排序。来源组依赖已有声明，不自动推断身份。分数只给候选排序，**即使没有正确答案也可能给出相似画面**。查找不学习，输出不能证明动作、人物或地点。引用验证来源和版本，不证明相似度本身。
- 单次至多 15 条，`offset` 分页，`more` 表示还有结果。同次事务中校验样例、当前用途内全部预期向量的摘要、维数与范数、返回条目的实际源文件，缺失即拒绝。已撤回的条目不会重新出现。确认旧命中须重新解析，已复制的文本、位置和导出页无法远程收回。
- 查询只用标准库和现成 SQLite。可直接运行 `python -S -B -m project_lab "$ROOT" --expected "$HEAD" lookup sports --sample "$ITEM" 0 0 --profile "$PROFILE"`。标识来自此前导入及建索引的结果。建索引仍需原环境，查询无需权重。移除插件前按原项目流程导出活动资料和修订。没有后台监听、数据库迁移或云端同步。

## 为什么这样取结果

两份各含 120 行相同检索词的文本，先在全项目取 20 条甚至 100 条再过滤，排序靠后的用途中没有一条留下。限定用途后能分页看到全部 120 条。参考 [过滤顺序与漏检](https://learn.microsoft.com/en-us/azure/search/vector-search-filters)、[pgvector 的精确与近似搜索](https://github.com/pgvector/pgvector#querying)、[Qdrant 的按文档分组](https://qdrant.tech/documentation/search/search/)、[Milvus 分组搜索](https://milvus.io/docs/grouping-search.md) 及 [SQLite FTS5](https://www.sqlite.org/fts5.html#the_trigram_tokenizer)。保留现有索引 4096 帧上限，做精确扫描。没有引入向量服务器或直接相加不同模态的得分。代价是随候选量及维数线性增加。

## 可复核样例

```sh
python -B -m project_lab.lookup_trial
python -B -m project_lab.lookup_trial "$INPUTS" "$PHOTOS"
```

第二条仅适合 Linux，要求[同一批预先校验的素材和模型](FINDINGS.md)。用两张来自其他拍摄者的公开照片分别寻找射箭或网球视频。每个模型建立 21 个向量，删除编码器实例后再查。OpenCLIP 与 SigLIP 的 4 次查询中，目标视频均排第一，未分发图片。照片归属和 CC BY-SA 3.0 许可见上方链接。素材仅两个主题，且之前已用于开发，不能外推一般准确率。400 组含交叠和相邻提示的合成时钟、22,954 个时间点也用独立整数比较逐一核对，[记录与环境边界](LOOKUP.json)。
