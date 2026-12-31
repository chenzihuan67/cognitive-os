# 物品上一个点的短期运动

## 评分前记录

- 复用 [Perception Test](https://github.com/google-deepmind/perception_test) 验证集。Copyright 2022 DeepMind Technologies Limited，原始非软件材料采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。仅发布筛选后的 ID、摘要及派生统计。排除大于 6 MiB、最长边超过 1280 或多于 900 帧的视频。73 段中只有 8 段符合本实验预算，均未在本工作区的前几组实验中使用。再按标签中非人物物品的首词白名单选取至少有两个可见时刻的点。固定 [360 个轨迹编号](point_sample.json)。筛选不保证物品都在移动，也不保证镜头里没有人。
- 独立 ffprobe 解码核对显示顺序时间摘要。每个点只提供首个可见时刻和当时坐标，横纵分别按显示宽高归一化。预测进程不读后续答案。每段解码一遍，若时钟、文件或版本不符则拒绝该批。8 份预测全部就绪后再在独立进程评分。仅限可信公开样本与独占工作目录。
- 对照一在原处保持可见。对照二用现有 OpenCV 金字塔 Lucas–Kanade 灰度光流，长边至多 384，窗口 21，最多 3 层下采样，检查越界、跟踪状态和反向误差不超过 1 像素。第三条路径额外要求初始 13×13 像素块标准差至少 5，每步相对初始块平均绝对差不超过 27。任一检查失败就终止，不跨失败区间重认物体。额外检查只会缩短轨迹。
- 每条轨迹分别排除起始帧和起始前帧。按 [TAP-Vid](https://arxiv.org/abs/2211.03726) 先把两轴缩放到 256，再对严格小于 1、2、4、8、16 像素的正确位置算 Jaccard。分母为真可见数加错误报出数，分子为正确报出数。先平均阈值，再对 8 段等权平均。另记录各帧可见数、报告数、不可见时仍报告的次数及相对起点至少移动 8 像素的真值子集中落在 4 像素内的命中。多帧与多点有关联，不作为独立统计样本。
- 只把严格检查的前缀以候选返回于本地项目接口，不做身份、因果、遮挡或物体语义推断。无教学、无模型调用。此子集不能与官方榜单直接比较。

## 固定后实测

[冻结版本 9aa5a7b](https://github.com/chenzihuan67/cognitive-os/commit/9aa5a7b8a18f814f7dc15e458c1eb773af540ac5) · [逐段分数、时钟、恢复和汇总](POINTS.json)

Linux CPU 实解 4,196 帧，所有显示时间与 ffprobe 一致。第一批预测 2 段，第二批复用 2 段再处理 6 段。共 172,062 个种子之后的位置，标注可见 131,432 个，其中 43,195 个离最初位置至少 8 像素。

| 预测 | 平均 Jaccard | 正确报出，小于 4 像素 | 报出但错误 | 不可见时仍报出 | 已移动子集命中 |
|---|---:|---:|---:|---:|---:|
| 始终留在原处 | 0.4198 | 77,428 | 94,634 | 40,630 | 0 |
| 双向光流 | **0.4814** | 71,919 | 9,094 | 3,236 | **14,320** |
| 光流加初始外观检查 | 0.4334 | 64,240 | 4,349 | 1,217 | 13,154 |

不可见时仍报出是错误报出的子集。静止点很多，始终报出原位置可以在单个阈值下得到更多命中，但同时报出大量错误位置。外观检查减少 4,745 次误报，少报 7,679 次正确位置。只在合成移动纹理上达到 48 帧小于 1 像素的误差，合成遮挡在第 21 帧停止。公开视频上严格检查有 85 条跟到片尾，155 条在光流检查停止，101 条因外观变化停止，19 条一开始纹理不足。**不能可靠恢复长遮挡，也不能保证跟到片尾的一定是同一物品。**

复核时只取已审阅的 [TAP-Vid 参考实现](https://github.com/google-deepmind/tapnet/blob/ceedd60bb9f6c9f7c74796e4445aff6c6ddf7c9b/tapnet/tapvid/evaluation_datasets.py) 中的 NumPy 评分函数（Apache 2.0，文件 blob `b81988156c1c5ac2d7f2c699bdf80f67f8ea9028`），独立用官方纵横坐标顺序重算，每段每种方案共 24 处差异最大 1.12 × 10⁻¹⁶ 以内。采用 `first` 模式逐点排除各自的起始帧和更早时间，避免旧示例中按视频处理不同查询起点造成的歧义。复用 [OpenCV 稀疏跟踪接口](https://docs.opencv.org/4.x/dc/d6b/group__video__track.html) 和[前后向检查思路](https://github.com/opencv/opencv/blob/4.x/samples/python/lk_track.py)，没有新权重。TAPNet 的模型可供后续离线对照。CoTracker 的 [CC BY-NC 4.0 条款](https://github.com/facebookresearch/co-tracker/blob/main/LICENSE.md) 不宜成为通用依赖。

## 运行方法

复用公开视听实验依赖和 [OpenCV 固定包](requirements-camera.txt)。在仓库根目录执行。第一行只测合成数据。第二行是本机所有者主动选定一个视频、显示帧及横纵坐标的用法。例子从第 12 帧开始，坐标为显示画面左起 25%、上起 50%。输出只含候选路径、时间和停止原因。无后续点时仅有输入起点。最多请求 300 步，完整时钟仍需核对。

```sh
python -B -m project_lab.point_trial
python -B -m project_lab "$ROOT" --expected "$HEAD" point "$ITEM" 12 250000 500000 --steps 90
```

公开研究流程用既有的本地 DATA 目录和另一个独立的空 OUT 目录，二者均为绝对路径。仅 `fetch` 主动下载固定验证集压缩包索引、指定视频和标注，已存在的文件先核验。坐标、原始标注和预测只留在本地。后续阶段不联网。

```sh
python -B -m project_lab.point_study "$DATA" fetch
python -B -m project_lab.point_study "$DATA" prepare
python -B -m project_lab.point_study "$DATA" predict "$OUT" --limit 2
python -B -m project_lab.point_study "$DATA" predict "$OUT"
python -B -m project_lab.point_study "$DATA" score "$OUT"
```

绑定清单、跟踪与评分程序、解码器、依赖版本和输入摘要。缓存校验针对误用与损坏，不能抵御能改写同一目录的攻击者。更换实现使用新目录。原输入权利归各自权利人所有。
