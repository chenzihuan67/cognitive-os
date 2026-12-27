# 用两处人工标点复查片段内的运动

## 先定样本，再看误差

- [上一轮](POINTS.md) 的单点光流在外观变化时容易过早停止。参考 [CVAT 的关键帧和 Outside](https://docs.cvat.ai/docs/annotation/manual-annotation/modes/track-mode-basics/)、[FiftyOne 线性插值](https://docs.voxel51.com/user_guide/annotation.html)、[SAM 2 的条件帧和反向传播](https://github.com/facebookresearch/sam2/blob/main/sam2/sam2_video_predictor.py) 和 [CoTracker 的双向查询](https://github.com/facebookresearch/co-tracker/blob/main/cotracker/predictor.py)，比较增加一个人工点的代价和作用。复用 [OpenCV](https://docs.opencv.org/4.x/dc/d6b/group__video__track.html) 及已有单步检查，不引入服务和权重，不复制受限模型代码。手工点既可能帮助定位也可能选错物品。
- [Perception Test](https://github.com/google-deepmind/perception_test) 验证集，Copyright 2022 DeepMind Technologies Limited，非软件资料按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用。只发布派生清单和统计，不放视频、标注或跟踪轨迹。最长边至多 1280，至多 900 帧。复用 8 段不超过 6 MiB 的开发样本，再独立报告 4 段 6 至 8 MiB 的新样本。按此前非人物物品词表选择序号，要求首次出现及 120 帧后都有可见标注。两组各有 281、121 对。以实际显示顺序选点，横纵坐标分别相对显示宽高。视频里仍可能有人。
- 两端都不计分，比较中间 119 帧。只向预测进程提供两个标点，不向它提供其余时间的标注。额外的终点是人为输入，**不能当作自动找回物品**。根据端点可见性筛选会偏向较易识别的片段。不与其他片长、单提示全片实验或公开榜单直接比较。
- 比较沿线性时间直线插值、由起点出发的严格单点跟踪、两侧均到达且落点一致、保留单侧可达前缀和双侧一致候选。两侧独立沿用外观、前后向误差和边界检查，不从失败点跨过去。两个预测坐标按两轴各缩放到 256 后，相距超过 4 像素时保留分歧状态，拒绝合并。都缺失时留空。提示点和候选必须分开标示。
- 记各片段 1、2、4、8、16 像素阈值下的 Jaccard，先均分阈值，再按视频等权。另计 4 像素阈值下的命中、错误报出、不可见时误报。重复点和相邻帧并不独立。对照方法的分数不能替代误报检查。
