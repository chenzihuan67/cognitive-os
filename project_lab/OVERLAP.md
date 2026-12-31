# 找到疑似裁图和音频片段

**这是供本地复查的线索。** 两个视频可以使用同一段片头，不代表来自同一次拍摄。两个不同的屏幕截图也可能包含完全相同的图标。程序不会自动合组、授权教学、写入知识库、确认身份或删除重复文件。

在同一个公开实验项目、同一用途中选择两份不同的活动资料。项目所有者核对版本后，可按[项目命令](README.md)调用。返回结果包含版本、两个选择、当前是否已分组及定位数据，不输出媒体、原文、标签或持久化特征。处理时不占用项目写事务，结束前再次核对版本。

| 操作 | 可核对的证据 |
|---|---|
| `overlap A B --units 0 0` | 比较每份资料指定的画面单元。可为图片或已索引的视频显示帧。依赖[可选 OpenCV](requirements-camera.txt) |
| `overlap A B` | 比较两份资料的完整音轨，支持已有音频条目或视频内的音轨。依赖[可选 SciPy](requirements-signal.txt)。无需转写视频。原有单独导入 WAV/FLAC 的语音模型要求不变 |

`possible` 表示有值得检查的位置，`source_index` 为 0 或 1，指向能容纳较小样本的那一项。尺寸相同或时长相同时用第一项作参照，顺序不能推断谁先创作。像素框 `box` 按显示方向给出左、上、右、下，右和下不计入。音频 `span` 在 16 kHz 单声道上表示起止采样点，右端不计入。若大段来自视频且显示时间覆盖完整区间，另给出首尾显示帧和相交帧数。声音尾部超出画面时不硬套画面。相关系数不是同源概率。

`inconclusive` 表示当前检验无法给出可靠位置，不证明来源独立。包括纯色、区域太小、多个可疑位置、颜色不符、太短或过静、重复声音、局部不符和有效声音过少。当前仅针对**保持像素比例的整块裁切**和**完整包含的同速音频**。没有旋转、镜像、画面缩放、时间拉伸或两边各缺一部分的保证。仅凭相似性不应决定学习权限。已另行核实的来源可以使用[同源分组](ORIGINS.md)。

## 验证方法与自查

[首版 1037ea4](https://github.com/chenzihuan67/cognitive-os/commit/1037ea4cccd9de75d13902d91248cf545c04169a) 先固定 44 个已有画面、24 条已有录音的变换与比较。素材来自 [DeepMind Perception Test](https://github.com/google-deepmind/perception_test) 验证集，Copyright 2022 DeepMind Technologies Limited，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 在本地裁切、压缩、改音量或倒放。[图片清单](transfer.json)与[音轨清单](impact.json)均核对固定摘要。按列表循环配对不同视频作为对照，不保证不同视频一定没有共同物件。这里没有测其他人群、私人内容或自然分布中的误报率。

- 首版在 44 张图上只找对 19 个矩形，JPEG 85 同样为 19 个。检查另 25 张图，每个所谓的竞争位置都在主位置 5 像素以内，处于同一连通区域且只有一个局部极大值。忽略主位置周围固定大小方框的规则会把单个较宽的峰误报为两个位置。
- [修正 91353fd](https://github.com/chenzihuan67/cognitive-os/commit/91353fd1eae530f85176fa95dc93b73f5d9d1a8c) 采用[局部极大值滤波](https://scikit-image.org/docs/stable/auto_examples/segmentation/plot_peak_local_max.html)，直接用现有 OpenCV 进行 3×3 膨胀。多个相近的极大值或并列平顶仍拒绝选择。原 44 张图每种裁切均定位 44/44。原尺寸裁切再按 80% 缩小的 44 例、与下一段视频比较的 44 例都没有被认作匹配。这批是开发样本。
- 在修改时另固定 24 个不同原片的中间画面，来源与前 44 个视频的 ID 和内容摘要不重合。它们先前已用于声音和时钟实验。采用偏心裁切且改变压缩质量，未压缩和 JPEG 80 均精确定位 24/24。把裁图并排复制两次时，24/24 都拒绝指定唯一位置。24 个不同原片配对均未报告匹配。
- 24 条音轨取中间约三分之二，偏移另加 17 个采样点。原幅度和半幅度量化版本分别精确定位 16/24，剩余 8 条因静音或有效声音太少而拒绝。倒放 24 条和不同原片配对 24 条都未报告匹配。保留拒绝条件，没有根据这批样本调低声音阈值。用合成数据另核对了 0.25 到 3.25 秒，按每秒十帧算，实际覆盖 31 帧，且未写入项目。

## 复用、成本和边界

直接复用 [OpenCV 模板匹配](https://docs.opencv.org/4.x/df/dfb/group__imgproc__object.html) 和 [形态学膨胀](https://docs.opencv.org/4.x/d9/d61/tutorial_py_morphological_ops.html)。预先拒绝低纹理模板，避免 [OpenCV #5688](https://github.com/opencv/opencv/issues/5688) 记录的纯色模板归一化问题。检验亮度局部峰值后，复核四块区域的 RGB 差异。每图上限三百万像素，最短边至少 64 像素。

音频复用项目现有 PyAV 严格解码和 [SciPy 相关运算](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.correlate.html)，选择较短音频能完整落入的偏移，逐个有效区间计算去均值归一化相关。再查不唯一的峰、信号自身的强重复、四分之一秒局部冲突和有效声音覆盖。至少两秒，源解码预算不变。另检查过 [Chromaprint](https://github.com/acoustid/chromaprint) 与 [FFmpeg 实现](https://github.com/FFmpeg/FFmpeg/blob/master/libavformat/chromaprint.c)。开发机上仅用现有程序对一条合成语音做本地对照。FFmpeg 7.1.5 的默认算法对两秒片段输出零个原始指纹值，17 秒静音产生 116 个相同值。这组观测不评价其他算法，也没有调用外部指纹服务。另一套依赖及二进制无需安装或分发。

全部定位都在本地 CPU 上完成，算法不需要模型。没有自动读取项目以外的照片或声音。没有证明家庭 GPU、商业模型、订阅节省、真实人物或私人素材安全。

## 复现

使用已有[公共依赖](../media_lab/requirements-public.txt)的独立环境。在支持的 Python 版本安装两项可选扩展后，前三条命令即可运行合成控制与范围检查。后面三条使用先前实验已有的公开资料目录，Linux 上阻断进程网络后运行。数据准备见[已有中间画面](TRANSFER.md)和[短促声音实验](IMPACTS.md)。[汇总](OVERLAP.json) 保留首版和修正后结果。

```sh
python -m pip install --only-binary=:all: --require-hashes --no-deps -r project_lab/requirements-camera.txt -r project_lab/requirements-signal.txt
python -B -m project_lab.overlap_trial controls
python -B -m unittest project_lab.test_overlap
python -B -m project_lab.overlap_trial images --data "$DATA"
python -B -m project_lab.overlap_trial held-images --data "$DATA"
python -B -m project_lab.overlap_trial audio --data "$DATA"
```
