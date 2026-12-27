# 五帧保真与教学退步复核

[脱敏结果](RANGE-STEPS.json) · [此前的预处理对照](PREPROCESS-CHECK.md) · [项目交接](PROGRESS.md)

同一批 56 份已测公开视频。目的在于核对输入是否能复现、教学增补是否掩盖退步。没有新增测试题、推理服务或模型文件。

## 保持原显示结果

[代码 de7183f](https://github.com/chenzihuan67/cognitive-os/commit/de7183fa2ac47d461ae2d8f4df8a00b935a19020) 保留原生 8 位通道。先前未覆盖的 21 份素材，首帧均为全范围 `yuvj420p` 且未旋转。显式设置编码色彩范围，核对全程显示时间、像素格式、色彩元数据、原生平面和 RGB 摘要。格式混用、范围不明的全范围输入或尺寸变化均拒绝。普通范围部分允许保留原片上未标注的范围。只针对经过摘要核对的固定公开样本。

1. 独立读取原片，按时长的 10%、30%、50%、70%、90% 检查展示时间，核对原特征中的时戳，再按时戳重取原生解码帧。两个过程显示结果必须逐字节相同。
2. 使用 PyAV 和已有的 FFmpeg libx264，CRF 为 0，预设 veryfast，不用 B 帧。每份构造一秒一帧、五帧的无声衍生片。核对五个半开时间区间及解码结果，重复原件或重复衍生内容均拒绝。仅当全组每份都通过，且单份不超过 32 MiB、总计不超过 160 MiB 时，才尝试一个临时项目。素材限制不包含临时数据库、索引和模型内存。
3. 临时项目只用衍生图片序列，不混用原片。只对公开实验项目和固定标注进行索引与复核，核对编码器输出向量和教学汇总。只覆盖五个抽样时点，不能还原连续画面、原播放时间或原音轨。当前实现保留内存中的整组衍生片，不能据此判断在小内存设备上的性能。

已进入临时项目导入。当前交接点没有完整的组合验收回执，不计为通过。

## 一次增补一份资料时会不会退步

[复验代码 4b1783b](https://github.com/chenzihuan67/cognitive-os/commit/4b1783bb049c6dae6c8eebbb9b6d0cae380f2b6c) 使用同一批原片的已验证本地特征。固定原有 22 份教学资料，穷举其余 8 份的 256 个子集。每个子集只测一次，避免把不同加入顺序下的同一组资料反复计入。每次向一个集合只增加其中尚缺的一份，共 1,024 种变化。每次比较相同的 26 道旧题。先按教学来源和规则封存判断，再打开公开题目答案。仅用于分析退步风险，不据此选择保留哪组资料。

| 1,024 种增补中发生的情况 | 普通规则 | 严格规则 |
|---|---:|---:|
| 出现至少一道新错题 | 188 | 153 |
| 其中错误总数未增加 | 23 | 10 |
| 至少一道原本答对的题不再答对 | 143 | 451 |
| 其中正确总数未减少 | 75 | 160 |

表中每个数字按发生这种情况的增补次数计算。同一次变化可以同时失去正确答案、出现新错题，也可能在其他题上有进步。只看总分会漏掉这些情况。临时 Studio 已有的逐题退步计数需要保留。

在 256 × 26 个配对判断中，严格规则把普通规则的 700 个正确回答、192 个错误回答改成暂缓。仍有 512 个错误回答被两种规则一起保留。把错误改成暂缓不代表该题已经答对。两套规则都不能自动批准教学。不同组合共享样本，不能当作 6,656 道独立新题。没有调整线上规则。

另用成对枚举独立检查所有只差一个样例的集合，按题复核正确、错误、暂缓的转移，复算两端点与[原片对照](PREPROCESS-CHECK.md)一致。四个分片用 16 份本地检查点合并。每份检查输入、方法和结果摘要，汇总读取时不重复预测。

## 复验

在已经核验的隔离 Linux CPU 环境中，使用[预处理对照](PREPROCESS-CHECK.md)的公开素材目录、原片特征目录、两套模型和标注路径。为教学组合准备新的独立工作目录。先前的 47 项针对性测试来自三批共 39、2、6 项，测试名无重叠，各批经 Cognitive OS CPU 队列核对，按一次一项的上限暂停并重开接续。没有跳过，未计入此前 567 项的总数。

```sh
python -B -m project_lab.range_trial "$CLIPS" "$REFERENCE" "$MODELS" "$ANSWERS"
python -B -m project_lab.teaching_steps "$REFERENCE" "$WORK" predict
python -B -m project_lab.teaching_steps "$REFERENCE" "$WORK" score "$ANSWERS" "$SEAL"
python -B -m unittest -v project_lab.test_range_trial project_lab.test_teaching_steps project_lab.test_studio_lessons project_lab.test_display_planes project_lab.test_derivative_trial project_lab.test_representation_check
```

`SEAL` 取未指定分片的 `predict` 结果中 `seal` 的值。可先用 `predict --shard N` 并行计算四个分片，N 从 0 到 3，再用完整 `predict` 核验并汇总。没有额外模型调用。全组临时工作室实验使用已存在的两套本地编码器，另计。

素材为 Google DeepMind [Perception Test](https://github.com/google-deepmind/perception_test) 公开验证集，Copyright 2022 DeepMind Technologies Limited，适用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。本次抽帧、转码和计算特征，不分发原片、衍生片或模型。
