# 增减一份教学资料，会影响哪些题

[可复查记录](GROWTH.json) · [视觉异样本试验](TRANSFER.md) · [同题换模型](REPLACEMENT.md) · [项目说明](README.md)

原有视觉建议已经会检查胜出者是否依赖某一个样例。这个检查回答不了另一个问题。即使胜出者不变，去掉一份样例也可能让支持数量、距离或领先幅度发生变化，进而出现一次新误答或把一个正确建议变为暂缓。

## 如何使用

在已经有实验依赖的仓库根目录运行 `python -B -m project_lab.growth_trial`。演示会生成九张校准色块。用四份样例时，陌生色块被暂缓。加到五份时它被误判为已知类。第六份加入后又恢复暂缓。最后在临时项目中真实撤回第六份样例，误答与预览一致，旧项目快照不能使用。该反例是专门选择的回归样例。它也被纳入单入口 Windows 实验包。

实际项目调用仍限同一所有者的可信公开实验材料。对现存的完整索引，用 CLI 的 `lesson-effects PROFILE` 或以下 Python 接口。无需重新加载模型文件。首次建立索引仍需编码器。依赖解码、像素核验和 NumPy。

```python
from project_lab.project import Project

p = Project(root, expected)
report = p.lesson_effects(profile, examples, cases)
for row in report["stages"]:
    print(row["examples"], row["status"], row.get("changes"))
for row in report["without"]:
    print(row["omitted"], row["status"], row.get("changes"))
```

- 每个示例和考题都用 `(条目标识, 单元号, 当前修订号)` 标记，命令行用重复的 `--example ITEM UNIT REV` 和 `--case ITEM UNIT REV`。两边均需已校正的画面或图片。在正式检验时先保留未校正时的预测，之后再给考题录入答案。4 至 32 个示例，2 至 32 道题。已知类别限定为 2 至 8 类，每类至少两个独立示例和一道题。可另加未知类。检查到同一来源组重复、项目版本更换、用途不同、条目撤回、标签写法歧义或缓存缺损时拒绝使用。
- `stages` 从四份示例开始，按调用者提供的顺序逐份增加。每次使用的已知类别集合保持不变。某一类不足两份时标成 `insufficient_sources`，不评分、不把竞争类改算成未知类。首次可评分时没有对照值，之后和前一个可评分阶段比较。顺序代表此次选择，不推断原来的实际授课时间。
- `without` 从完整教学集合出发，每次仅略去一份，和完整集合比较。下标从 0 开始，指最初输入的示例序号。相同集合在一次回放中只计算一次。检查当前版本和索引清单后才返回。试验不改变校正、权限、索引或模型，不会依据考题答案自动删样本。
- 题号也从 0 开始。`lost` 和 `gained` 表示丢失和新增正确答案。`new_errors` 包括把未知类认成已知类。`errors_no_longer_returned` 包括先前答错、现在暂缓。核对 `cases` 可区分改对和停止作答。若仍旧答错但错在别的类别，当前统计不会当作一次新增错误。未答不算正确，来源不足不算成功拒答。文件只返回统计、题号、状态、原因和绑定摘要，不回显示例文字。

## 复用选择

- [scikit-learn 学习曲线](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.learning_curve.html)及其 [BSD-3-Clause 源码](https://github.com/scikit-learn/scikit-learn/blob/1.7.2/sklearn/model_selection/_validation.py#L2060-L2063)按训练集前缀增加样本，[GroupKFold](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.GroupKFold.html)强调分组独立。这里沿用预先固定的考题，不重新划分，也不对已有模型调用 fit。
- [pyDVL 的留一法](https://pydvl.org/stable/value/loo/)明确指出边际作用随其他样例改变。某次略去后分数没变，不能推断这份资料无用。参照其穷举方法，直接复用当前项目的同源检查和受限建议。没有引入其训练框架或复制 GPL 实现。
- [Avalanche 的初始与后续表现对比](https://github.com/ContinualAI/avalanche/blob/master/avalanche/evaluation/metrics/forgetting_bwt.py)和 [River 的渐进式验证](https://riverml.xyz/latest/api/evaluate/progressive-val-score/)提示保留时间和先后关系。这里保存逐题变化。没有参数训练，不能把建议变化解释成神经网络遗忘。

## 固定样本复查

`python -B -m project_lab.growth_public "$DATA" "$MODELS"` 在专用 Linux 进程中使用原来的公开测试缓存和本地模型。来源为 [DeepMind Perception Test 验证集](https://github.com/google-deepmind/perception_test)，Copyright 2022 DeepMind Technologies Limited，依 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 选取中点画面和地点答案并生成统计。不分发媒体或用户原件。样本和输入准备见 [TRANSFER.md](TRANSFER.md)。考题已用于原有试验，不能当作新增的盲测成绩。

以 [transfer.json](transfer.json) 的顺序交替取两类各 8 个已标画面，每个模型固定 24 个已知类问题、4 个未知类问题。再按各类内部倒序交替取样。两种次序都测全部 13 个前缀以及 16 种单样例移除。回放只看已选样例的类别和向量，考题侧只给向量及画面有效性。最后在同一个临时项目内真正撤掉原顺序的最后一份来源。所有更改限临时公开项目。不给模型自动选最有利的样例顺序。

## 增减样例的结果

| 配置 | 24 题答对 | 24 题答错 | 24 题暂缓 | 另 4 题陌生类误答 |
|---|---:|---:|---:|---:|
| OpenCLIP，原序前 4 份 | 5 | 1 | 18 | 0 |
| OpenCLIP，原序前 5 份 | 7 | 6 | 11 | 2 |
| OpenCLIP，全部 16 份 | 6 | 3 | 15 | 0 |
| SigLIP 2，原序前 4 份 | 0 | 1 | 23 | 0 |
| SigLIP 2，原序前 5 份 | 7 | 5 | 12 | 2 |
| SigLIP 2，全部 16 份 | 4 | 0 | 20 | 0 |

两套模型在第 5 份加入后都多答对了题，也多答错了题。完整教学集合的结果和以前一致。按原序增加时，OpenCLIP 有 4 步答对总数相同但正确题目换了。倒序加入改变了中途选到的样例。全部用齐后，两套模型各自的逐题状态和暂缓原因在两种顺序下都一致。不能据此断定对新题有效。

逐份排除后，OpenCLIP 的正确数为 3 至 8，SigLIP 2 为 1 至 4。OpenCLIP 有 5 次答对总数不变却丢掉了原先的正确题，另有 2 次出现新的错误。SigLIP 2 有 11 次至少丢失一道正确题，没出现新增误答。两者每种移除下均暂缓四道陌生题。针对同一例的移除在两种输入顺序下共对照 896 个逐题结果，均一致。

- 在给考题添加校对之前，原有接口和已存历史结果相符。随后在同项目回放，56 个结果与之前的预测一致。最后一次真实撤回后，56 个结果与事前模拟一致。两套编码器共调用 88 次图像编码，计数由外部测量。重算没有再次推理。运行时提示无法持久保存设备标识，使用内存标识。模型运行在启用 Linux 系统调用限制的独立进程中，这不等于文件系统隔离。
- 在回放的每次预测中，额外用 NumPy 双精度矩阵实现从原单位向量重新求类中心、近邻数量、首位分差及各单样例缺失后的胜者。逐项比对 4,592 次。1,133 次返回建议，3,387 次因弱匹配暂缓，72 次因不稳定暂缓。该数字包含相同题目重复比较。没有调整门槛。实测进程启动后补充了响应对象之间的深复制和已撤回条目的异常说明，评分运算未调整。发布到实验分支的版本另有独立单元测试及托管检查。
- 两个合成项目各有相同九张图、相反的类别用词和同名草稿。只迁移其中一个，证据定位保持，缺索引时拒绝回放，重建九份向量后逐项一致。再撤回一个来源，预告的变化与实际一致。对方的草稿关联和整份学习结果保持不变。两边相互借用关联、跨项目教学、旧位置读取、缺失索引和撤回后的两种操作共七次均被拒绝。

## 本轮验收

代码为 [1639276](https://github.com/chenzihuan67/cognitive-os/commit/1639276980ff994fd560610c5d7c778abaa8b741)。[托管运行 52046507034](https://github.com/chenzihuan67/cognitive-os/actions/runs/52046507034) 在 Windows 2022 和 Ubuntu 24.04 各通过 281 项项目测试和 113 项视听测试。两端的环境版本和原始套件计数见 [GROWTH.json](GROWTH.json)。独立开发机中，Cognitive OS 的 CPU 队列按四批汇总，项目 280 项通过、1 项因 PATH 限制跳过，该项在带 Node 的环境中单独通过。视听 113 项通过。重开四批结果时无重跑，队列没有模型调用。

需要本机设备复核时，只用[这一个 Windows 包](https://github.com/chenzihuan67/cognitive-os/actions/runs/52046507034/artifacts/17950218293)。归档按工作流保留 30 天，可能要求 GitHub 登录。已装 CPython 3.14 x64 和 pip 的 Windows 上完整解压到本机新目录，只运行 **Check-Windows.cmd**。报告仅保存在本机，不自动回传。设备繁忙会等待，GPU 未验证仍可查看 CPU 检查。回执字段、清理及卸载见[使用说明](WINDOWS.md)，其中末尾的旧版构建链接仅供溯源。

| 文件来源 | 字节 | SHA-256 |
|---|---:|---|
| 托管 Windows 独立构建 | 143,666,736 | `49022e0f54ee72c30af1994a162a8768320a58a67ebfd700d9ac558ef7cf02a0` |
| 当前工作区 COS-Project-Windows-1639276.zip | 143,659,763 | `93e4338a0be1a718a384437eb746c9c4e69b9a99d49232095410f58e58793453` |

两份归档来自同一提交，压缩环境不同，校验值不能混用。工作区 ZIP 解压后，118 个文件与提交逐字节一致。另有清单、启动器、模型和 11 个固定依赖。托管 Windows 使用 CPU 跑启动器。Linux 使用自己的依赖离线加载工作区解压副本。两边均完成 MobileNetV2 实际推理、六次免重复推理的检索、撤回和四组项目流程。此前家庭 RTX 3090 的视听结果属于旧版。没有据此把本轮的家庭显卡项目检查标为通过。
