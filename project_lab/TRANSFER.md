# 视觉学习的异样本检验

[上一轮](PERCEPTION.md) 中两个模型对地点题都只答对 16/30，尤其容易选厨房。我们把部分已揭示的答案作为新的公开教学材料，另找没有在该试验出现过的视频检验。保留所有旧分数。来源为 [Perception Test 验证集](https://github.com/google-deepmind/perception_test)，Copyright 2022 DeepMind Technologies Limited，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 选用标注、推导统计，仓库只含清单和摘要。

## 预先约定

1. 以 `cos-public-examples-1/` 加视频 ID 的 SHA-256 排序。已知居室和厨房各取 8 段，作为 16 个标注过的独立来源。新样本排除已看过的 36 段、另外预留的 30 段声画材料、video_6181 及 video_10909。选择无剪尾、最长边至多 1280、最多 900 帧、MP4 小于 6 MiB、具备地点题的短片。在未用样本中符合限制的移动镜头厨房片只有 1 段。因此正式测试限静态或轻微抖动的镜头，每类 12 段。室外另取 4 段作未知类检查，不限镜头。固定清单见 [transfer.json](transfer.json)。去除字节重复不能保证场地或人物独立。
2. 每个原片只取显示时间中点的一个画面，按 PNG 单独导入临时项目。冻结样本和方法后，将两个编码器分开实测。每个编码器先建 12 项索引，重新打开后续建其余 32 项。随后禁止再次调用模型。测试资料没有校对标签。用于可复现教学的是公开答案，未使用人名和个人视频。
3. 对同一个画面比较固定原英文提示的两个选项、已有的双来源相似度建议、归一化类中心的强制选择、加审核条件的类中心建议。强制选择只用于诊断。建议要求与胜出类中心余弦相似度至少 0.70，领先至少 0.04，至少两例与目标的相似度达到 0.55。逐一删去任意一份教学样例，胜者都不能变化或打平。近重复、空白、校对版本过期或缓存损坏时不应给出建议。
4. 分别统计 24 个已知类别画面的正确、错误、未答及 4 个室外画面的拒答。未答不记为正确。不能把两类强制选择当作安全开放分类。每个模型还要验证撤回后旧项目版本与新版本都不能复用被撤资料。临时目录须清理。两次测量完整才能取回答案核分。

## 在新视频上的结果

每种编码器各建了 44 份图像向量，12 份在恢复时命中缓存。两边的当前答案都能在不重新运行模型的情况下用原索引计算。删除一份例子后，两个版本都无法再使用原来的教学组合。删除模型索引时各清理剩余 43 份向量。临时项目已移除。

| 模型与方式 | 答对 | 答错 | 保留判断 | 另 4 张室外图拒答 |
|---|---:|---:|---:|---:|
| SigLIP 2 固定文字二选一 | 15 | 9 | 0 | 0 |
| SigLIP 2 原有双例建议 | 0 | 0 | 24 | 4 |
| SigLIP 2 按类中心强制选择 | 16 | 8 | 0 | 0 |
| SigLIP 2 受限建议 | 4 | 0 | 20 | 4 |
| CLIP 固定文字二选一 | 15 | 9 | 0 | 0 |
| CLIP 原有双例建议 | 0 | 0 | 24 | 4 |
| CLIP 按类中心强制选择 | 15 | 9 | 0 | 0 |
| CLIP 受限建议 | 6 | 3 | 15 | 4 |

强制选择时，两套编码器的居室命中都从 3/12 变为 8/12，厨房命中则从 12/12 降至 8/12 和 7/12。这种学习能改变错误分布。在本组，SigLIP 2 净增加 1 个正确答案，CLIP 持平。建议模式里有错误且覆盖有限，不能据此授予自动更正或批量归档权限。只测试每段一个画面，不说明连续动作识别也有改善。详细汇总见 [证据](LESSONS-RESULTS.json)。

## 复用和复现

参考 [Prototypical Networks](https://arxiv.org/abs/1703.05175)、[SimpleShot](https://arxiv.org/abs/1911.04623) 和 [scikit-learn NearestCentroid](https://scikit-learn.org/stable/modules/generated/sklearn.neighbors.NearestCentroid.html)。在现有 `media_lab.lessons` 的观察、签出版本和余弦向量上用 NumPy 求均值并重新归一化。对照 [Tip-Adapter](https://arxiv.org/abs/2207.09519) 的图像缓存思路，本试验没有引入另一个训练流程或在验证答案上搜索最优权重。未复制其代码或参数。

Linux，Python 3.12，Pillow 13.0.0、PyAV 19.1.0、NumPy 2.5.5、ONNX Runtime 1.32.0、tokenizers 0.23.3。复用 [上轮目录和权重](PERCEPTION.md)。输入检查绑定了原片和实际 PNG 的摘要。编码库变化后应先核对导出，不能直接接受新摘要。需要已有上轮的选择题标注文件。以下仅为复现说明。

```sh
python -B -m project_lab.transfer_trial "$DATA" prepare
python -B -m project_lab.transfer_trial "$DATA" siglip --models "$MODELS"
python -B -m project_lab.transfer_trial "$DATA" openclip32 --models "$MODELS"
python -B -m project_lab.transfer_trial "$DATA" grade --models "$MODELS"
```

若缺公开片段，可将第一条的 `prepare` 换成 `fetch-public`。从固定官方源按范围补齐缺失视频，再核对原片和抽帧。其余模式在 Linux 阻断进程联网。测试输出按模型独立保存，数据或方法变化需要空目录。索引分批恢复发生在同一个临时实例内。异常关机时没有将本次实例持久化。真实项目不会在启动时自动读入这些资料。
