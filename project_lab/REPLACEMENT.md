# 先检查换模型对学习记录的影响

[运行记录](REPLACEMENT.json) · [项目说明](README.md) · [最初的异样本检验](TRANSFER.md)

当模型换代时，校对过的条目及来源应继续可用。旧模型和新模型可以在同一个项目里各有一份索引，向量维数不同也能共存。用户明确指定本次用哪个模型，不增加全局默认项或自动切换服务。以下操作只面向可信公开资料。在仓库根目录运行，项目当前版本和模型摘要均由本机所有者核对。

## 操作顺序

1. 用 `python -B -m project_lab "$ROOT" --expected "$HEAD" indexes` 查看每个模型摘要对应的行数、维数、缺失数、校验状态及向量负载字节数。该命令只用标准库。摘要在建索引时由编码器身份、维数和距离规则决定。内置的 ONNX 适配还包含已验证权重、运行时版本与预处理信息。自定义实现负责给出真实且充分区分的身份。
2. 通过原有 `index` 明确指定另一编码器。新旧索引分开保留。重跑会补齐同一摘要尚缺的向量，部分完成的模型不可参加对照。完整只表示当前条目均有对应向量、每行摘要和单位向量检查通过、维数一致。不能证明向量真的出自某个模型或适合特定用途。整个项目仍受 4096 个视觉单元、16384 条缓存记录的上限约束。
3. 在同一个版本上，用 `compare-lessons` 选择 4 至 32 个当前示例和 2 至 32 个已校对的考题。每项参数依次为条目标识、单元序号、当前修订号。至少两个相互竞争的已知类别，每类至少两个独立教学来源和一道考题。可另外加入未教过的类别。跨用途、关联来源、重复条目、歧义拼写及过期引用直接拒绝。需要 NumPy 和原有图片或视频解码器，两个原模型都可以不在场。
4. 逐条检查 `changes` 的下标，按输入的考题顺序从零开始。重点看丢失的正确答案、新增的错误和陌生类别的误答。纠正了历史错误和不再回答都可能让错误消失，两者可在每条 outcome 中分别核对。弱匹配继续暂缓。旧模型仍可通过原有命令明确选择。反向对照可以评估回切成本，任何一方的向量都不能喂给另一方。
5. 只有在明确放弃某套派生索引时，才对刚查看过的清单用 `plan-retirement` 生成计划，再用该计划的 binding 执行 `retire-index`。下列最后一行会实际移除指定缓存。既有更正、媒体和其他模型的缓存保持不变。将来复用需要重新取得相同模型并重建。不会删除模型文件，也不保证 SQLite 文件立刻缩小或安全擦除。

```sh
python -B -m project_lab "$ROOT" --expected "$HEAD" index siglip "$MODELS/siglip" --limit 64
python -B -m project_lab "$ROOT" --expected "$HEAD" indexes
python -B -m project_lab "$ROOT" --expected "$HEAD" compare-lessons "$OLD" "$NEW" \
  --example "$A1" 0 1 --example "$A2" 0 1 --example "$B1" 0 1 --example "$B2" 0 1 \
  --case "$QA" 0 1 --case "$QB" 0 1
PLAN=$(python -B -m project_lab "$ROOT" --expected "$HEAD" plan-retirement "$RETIRED" --inventory "$INVENTORY") || exit 1
BINDING=$(printf '%s' "$PLAN" | python -I -B -c 'import sys,json;print(json.load(sys.stdin)["binding"])') || exit 1
python -B -m project_lab "$ROOT" --expected "$HEAD" retire-index "$RETIRED" --inventory "$INVENTORY" --binding "$BINDING"
```

OLD、NEW 和 RETIRED 是 indexes 返回的 64 位十六进制 profile，INVENTORY 是整张清单的 inventory。清单摘要绑定当前项目版本和所有索引的内容。模型建索引本身不改变项目校对版本，所以单独核对清单。两者都是内容快照，同样的数据完整重建后可以得到原值。摘要不具备防篡改或防全盘回滚功能。移除操作在同一个 SQLite 事务内复查和执行。解码或模型推理期间不持有写事务。运行中的建索引任务之后仍可能重新生成派生数据，清理前先停止同一索引的生产者。

退役计划把当前本地项目位置、授权代次、索引退役次数、版本、清单摘要及目标模型绑定在一起。原来的 `retire-index` 命令如果只带清单摘要会被拒绝。Python 实验接口也需要保留计划，执行时传入同一份记录。先前由内容相同而复用旧请求的做法不再适用。

```python
plan = owner.plan_retirement(profile, catalog["inventory"])
# Only after deciding to remove this derived profile
result = owner.retire_index(**plan)
```

命令行已撤下旧的 `drop-index MODEL DIR`。这条命令可以被重放，对重建后的同内容索引造成误删。请统一使用上述计划操作，禁用旧写入进程。

异步调用者在决定时保存计划。提交时不得自动刷新绑定，退役失败后不得用新计划盲目重试。绑定用于发现过时的请求，不是授权凭据。读旧项目、查询清单和比较特征的接口保持不变。加载了编码器的所有者直接调用 `drop_index` 仍是立即清理操作，不能拿它代替有计划的退役请求。没有更改核心和磁盘格式。

## 真实与合成对照

公开试验只使用 [Perception Test](https://github.com/google-deepmind/perception_test) 验证集上次已用的 44 个固定中点画面和地点答案。Copyright 2022 DeepMind Technologies Limited，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。重排为同项目索引的替换试验。媒体只在本地临时项目中处理，没有随结果提交。

在准备好原有公开缓存和两套 CPU 模型的 Linux 环境，执行下列命令。输入准备见 [TRANSFER.md](TRANSFER.md)。将两个模型的实时建议记录完之后才读取验证答案。随后在同一项目校对验证样本，再按每道题持有的参考来源单独复算。用于预测的函数只接收示例标签、示例和考题的向量及画面有效性。未知标签留到评分时才使用。

```sh
python -B -m project_lab.rehearsal_trial "$DATA" "$MODELS"
python -B -m unittest project_lab.test_indexes project_lab.test_rehearsal -v
```

这是历史回放与兼容检查，不能替代未来未见样本的验证。项目里的其他标签可能已影响人的选择。它不做持久训练、自动采用建议或模型部署。更换编码器以后，能重新计算建议并不能保证答案一致。

## 成熟实现与选择依据

- [Qdrant 模型迁移](https://qdrant.tech/documentation/tutorials-operations/embedding-model-migration/)介绍新旧向量并存、回填和撤回方法，并建议在迁移前先定评价指标。[Qdrant 别名测试](https://github.com/qdrant/qdrant/blob/59dc45d1027ff33546093a6448b28a53d719544b/tests/openapi/test_alias.py)与 [MLflow 版本别名](https://mlflow.org/docs/latest/ml/model-registry/workflow/)适用于需要稳定服务入口的系统。本插件由所有者直接选 profile，保留现有精确检索、事务与发布边界。
- [Hugging Face 缓存指南](https://huggingface.co/docs/huggingface_hub/en/guides/manage-cache)、[清理实现](https://github.com/huggingface/huggingface_hub/blob/main/src/huggingface_hub/utils/_cache_manager.py)及[共享文件保护测试](https://github.com/huggingface/huggingface_hub/blob/main/tests/test_utils_cache.py)启发了先查看再按摘要移除的过程。这里清理的是项目派生向量，复用已有 [SQLite 原子提交](https://www.sqlite.org/atomiccommit.html)。
- [BEIR 的评分代码](https://github.com/beir-cellar/beir/blob/main/beir/retrieval/evaluation.py)处理查询与文档自匹配问题。这里沿用本项目更严格的来源分组、拒答和当前版本检查。只算总分会掩盖某些已有答案消失的问题。
- 以上三个查阅源码的仓库 Qdrant、huggingface_hub、BEIR 均采用 Apache-2.0。仅参考公开接口和测试思路，没有复制实现、引入远端服务或新增运行依赖。

## 这次具体改变了哪些判断

用同一组 16 个示例、24 道已知类别题和 4 道其他类别题，两个模型分别先索引 9 张，恢复后各复用 9 张并补齐 35 张。每套都在未看到目标答案时通过原有建议入口逐题给出判断。之后按版本加入校对，在没有模型实例的情况下把两套索引合并到同一轮回放。匹配 56/56，正反方向的逐题结果一致。两个方向互换只改变比较的基准。

| 由 CLIP 换到 SigLIP 2 | 数量 | 本组题目下标 |
|---|---:|---|
| 原本正确，换后暂缓 | 4 | 13、18、26、27 |
| 原本暂缓，换后正确 | 2 | 5、16 |
| 原本错误，换后暂缓 | 3 | 0、11、24 |
| 新增错误 | 0 | 无 |

CLIP 答对 6、答错 3、暂缓 15。SigLIP 2 答对 4、答错 0、暂缓 20。两者额外的 4 个陌生类都暂缓。两套都答对的只有 2 个。有人更在意误报，有人更在意保留已会的答案。这里不替所有用途定义单一胜者。

- 本地正向合并回放检查了 44 个已导入画面一次，用时 2937 毫秒，额外模型推理 0 次。该时长不含原始导入、初始编码、校对和反向核验。仅记录当次并发环境的观察。
- 同源限制在旧版试验后有更新。旧文件被当前的代码摘要检查拒绝。另用旧提交 `5d71436` 六份脚本的摘要、输入摘要和缓存校验值核对历史记录，再按公开样本原始顺序独立提取每题的建议及拒答原因。两套新预测与历史摘要分别一致。没有把旧文件冒充新推理。
- 指定移除其中 44 条派生向量后，另一份清单逐字相同。在同卷新目录恢复项目，审核记录和项目版本一致，派生向量为零，旧位置不能继续工作。两地原始材料均为临时公开副本。本次没有操作用户设备。

[提交 db75d5c 的托管回归](https://github.com/chenzihuan67/cognitive-os/actions/runs/52032565356) 三项通过。Windows 与 Ubuntu 各运行视听 113 项、项目 184 项。Windows 两个 AppContainer 继续验证既有隔离路径。两种真实编码器的同项目对照在开发环境 Linux CPU 上执行。项目本地分批回归 183 项通过，最小环境缺少 Node 的一项已另行复验通过。先运行一批，再恢复三批，最后检查四批均被复用。没有支付新增费用或接触私人媒体。
