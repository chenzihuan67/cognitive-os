# 用两处人工标点复查片段内的运动

## 先定样本，再看误差

- [上一轮](POINTS.md) 的单点光流在外观变化时容易过早停止。参考 [CVAT 的关键帧和 Outside](https://docs.cvat.ai/docs/annotation/manual-annotation/modes/track-mode-basics/)、[FiftyOne 线性插值](https://docs.voxel51.com/user_guide/annotation.html)、[SAM 2 的条件帧和反向传播](https://github.com/facebookresearch/sam2/blob/main/sam2/sam2_video_predictor.py) 和 [CoTracker 的双向查询](https://github.com/facebookresearch/co-tracker/blob/main/cotracker/predictor.py)，比较增加一个人工点的代价和作用。复用 [OpenCV](https://docs.opencv.org/4.x/dc/d6b/group__video__track.html) 及已有单步检查，不引入服务和权重，不复制受限模型代码。手工点既可能帮助定位也可能选错物品。
- [Perception Test](https://github.com/google-deepmind/perception_test) 验证集，Copyright 2022 DeepMind Technologies Limited，非软件资料按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用。只发布派生清单和统计，不放视频、标注或跟踪轨迹。最长边至多 1280，至多 900 帧。复用 8 段不超过 6 MiB 的开发样本，再独立报告 4 段 6 至 8 MiB 的新样本。按此前非人物物品词表选择序号，要求首次出现及 120 帧后都有可见标注。两组各有 281、121 对。以实际显示顺序选点，横纵坐标分别相对显示宽高。视频里仍可能有人。
- 两端都不计分，比较中间 119 帧。只向预测进程提供两个标点，不向它提供其余时间的标注。额外的终点是人为输入，**不能当作自动找回物品**。根据端点可见性筛选会偏向较易识别的片段。不与其他片长、单提示全片实验或公开榜单直接比较。
- 比较沿线性时间直线插值、由起点出发的严格单点跟踪、两侧均到达且落点一致、保留单侧可达前缀和双侧一致候选。两侧独立沿用外观、前后向误差和边界检查，不从失败点跨过去。两个预测坐标按两轴各缩放到 256 后，相距超过 4 像素时保留分歧状态，拒绝合并。都缺失时留空。提示点和候选必须分开标示。
- 记各片段 1、2、4、8、16 像素阈值下的 Jaccard，先均分阈值，再按视频等权。另计 4 像素阈值下的命中、错误报出、不可见时误报。重复点和相邻帧并不独立。对照方法的分数不能替代误报检查。

## 结果与反例

[跟踪、筛选与评分冻结版本](https://github.com/chenzihuan67/cognitive-os/commit/959cef60ee97bf27744ddfcf1b7e0bd0809a8da7) · [逐段分数和回归记录](BRACKETS.json)

| 操作 | 8 段开发样本平均 Jaccard | 4 段新样本平均 Jaccard | 新样本命中 | 新样本误报 | 其中不可见误报 |
|---|---:|---:|---:|---:|---:|
| 首尾直线插值 | 0.7490 | 0.5877 | 10,585 | 3,814 | 1,034 |
| 仅起点 | 0.6517 | 0.4790 | 6,519 | 718 | 135 |
| 仅双侧一致 | 0.6061 | 0.3564 | 4,640 | 17 | 0 |
| 双侧一致或只有单侧可达 | 0.7989 | 0.6525 | 10,182 | 598 | 305 |

新样本 14,399 个待判位置中有 13,365 个标注可见。两侧吻合的 4,657 个位置仍有 17 个错误。保留单侧建议后可以多找到 5,542 个位置，也增加 581 次误报。比直线插值少了 3,216 次误报，也少了 403 次命中。按视频逐段看，仅 2 段新片优于直线插值，另 2 段更差，其中 `video_1258` 从 0.8891 降至 0.6740。**单侧建议必须单独标记，不能把轨迹当作事实，不能根据同组平均分替换单点功能。** 这里不识别身份、不推断用户意图，也不把提示点存入长期记忆。

事后另沿用单点实验的位移分组。把两轴缩放到 256，在新视频标注可见且离起点至少 8 像素的 2,998 个位置中，双侧一致或单侧可达命中 1,309，直线插值命中 636，仅起点命中 650。离起点较近的 10,367 个位置中，分别命中 8,873、9,949、5,869。这个分组需要事后读取真值，不能在预测时据此挑选更好的答案。

12 段共 6,988 帧，逐帧对照 ffprobe 显示时钟，12 段均为固定时间间隔。先预测 3 段后重开并复用已有 3 份，再预测 9 段。另用 [TAP-Vid 参考实现](https://github.com/google-deepmind/tapnet/blob/ceedd60bb9f6c9f7c74796e4445aff6c6ddf7c9b/tapnet/tapvid/evaluation_datasets.py) 和独立合并程序，把每条轨迹裁到自己的第一个端点起算，在最后一个端点前结束。“first” 排除首帧。共 48 个分数，最大差异小于 1.12 × 10⁻¹⁶。校验摘要用于发现意外改动，不能鉴别恶意写入者。

首次全量回归中，两个旧的公开分段读取测试因新增关键字参数而报错。已在 [50a27e7](https://github.com/chenzihuan67/cognitive-os/commit/50a27e7699022114413d84459766d4fe6d733b06) 恢复原四参数调用，限制额外样本范围并增加越限拒绝测试。未改动基准算法、输入、预测或评分，重新打开后原 12 份预测校验通过。

另对 2 至 120 帧的区间交换首尾和两条候选路径。将输出时间倒转并互换“前段支持”和“后段支持”后，73,780 处合成位置和状态与原结果完全一致。这只核验合并过程的对称性。

## 使用和复验

同一项目内选一个已知公开短片。起点、终点为从 0 起算的显示帧号，横纵位置分别为实际显示宽高的百万分数，两帧相距 2 至 120 帧。一次只处理一个短区间，结果中 `mark` 是两个显式给定位置，`earlier` 和 `later` 是单侧，`both` 是双方吻合，`conflict` 和 `missing` 不返回位置。显示时钟不连续或资料已变动时拒绝。多组研究输入共享一次顺序解码和最多 121 帧缩小灰度画面。

```sh
python -B -m project_lab.bracket_trial
python -B -m project_lab "$ROOT" --expected "$HEAD" bracket "$ITEM" --first 0 125000 500000 --last 47 675781 500000
```

复用媒体环境及固定的 [CPU OpenCV](requirements-camera.txt)。DATA、OUT 是两个独立的本地绝对路径目录。只有显式 `fetch` 会按固定清单联网取缺少的公开资料，已有文件先核对摘要。沿用单点实验的 DATA 即可复用已有 8 段。预测仅加载标点、视频和程序绑定。全组提交且校验通过之后才由独立评分阶段读取中间标注。

```sh
python -B -m project_lab.bracket_study "$DATA" fetch
python -B -m project_lab.bracket_study "$DATA" prepare
python -B -m project_lab.bracket_study "$DATA" predict "$OUT" --limit 3
python -B -m project_lab.bracket_study "$DATA" predict "$OUT"
python -B -m project_lab.bracket_study "$DATA" score "$OUT"
```
