# 剪辑点与声响分析窗口

[代码 ec85fb6](https://github.com/chenzihuan67/cognitive-os/commit/ec85fb6654cf3c2e818055bde0b525433ece554e) · [脱敏证据](SOUND-WINDOWS.json) · [单个采样的分数时间](PREPROCESS-CHECK.md)

一个声响峰本身可以落在剪辑点右侧，检测它的两次局部分析仍可能需要左侧的声音。现在可在临时 Studio 比较同一条完整视频的两套切点。只比较，不修改原片，不自动选择切法。本次在隔离 Linux CPU 验证。

## 项目入口

已有可信单用户公开实验项目中，使用当前项目版本、指定用途和一条视频。以下为参数示例，第一套切点是第 5、15 帧的起点，第二套是第 6、16 帧的起点。从第 0 帧开始计数。期限为 UTC Unix 整秒，到时失效。

```sh
python -B -m project_lab "$ROOT" --expected "$HEAD" coverage-sound-windows public "$ITEM" --first 5 --first 15 --second 6 --second 16 --expires "$END" --allow-full-decode
```

- 必须显式同意解码完整视频和内置音轨。两套切点必须不同，各有 1 到 127 个严格递增的内部帧序号。只读一个项目内的一条活动视频，所有者端共用一次完整声轨检测。不借用区间计数的授权，不读取独立字幕，不传递声音、原始帧号、声响位置、路径或项目标签。
- 可用 `coverage.session()` 中的 `submit_sound_windows` 分步执行、重开、复核和撤销。临时 Studio 的 CPU 任务只接收固定英文指标名和整数。复用时重新核对授权、取消和项目状态。同一活跃所有者句柄与临时会话都记住已经观察到的时间。旧版本在两个临时会话中复现过墙钟回拨使过期结果再次可读，现已增加交叉复核。此机制不提供可信硬件时钟，也不延续跨进程授予的权限。
- 过期时拒绝继续交付。已开始的一次解码可能执行到下一个检查点，无法收回已经导出的副本。恢复至相同内容也需要新授权。检测结果不代表实际动作发生或拍摄过程连续。

## 读数

以 `a_` 和 `b_` 区分两套方案。每个峰按下表顺序只计入首个适用类别。`peaks` 是同一批峰的数量，`changed` 统计两套方案分类变化的峰数。

| 指标 | 条件 |
|---|---|
| outside | 一个采样格未完全落在画面时长内 |
| straddle | 采样格跨过分界线 |
| edge | 采样格可归属，但取窗越过原始音频范围或画面终点 |
| crossing | 未命中上述条件，两次局部分析的并集跨过内部剪辑点 |
| contained | 整个局部分析范围在同一个分段内 |

沿用 [spectral flux 检测器](../media_lab/impacts.py)，音轨按 16 kHz 处理。相邻两个 400 点窗相隔 80 点，峰 p 对应的局部取窗并集为半开区间 `[p-280, p+200)`，共 30 毫秒。边缘补零同时跨剪辑点时只记在 edge。阈值和峰间距仍依赖完整轨道，所以 contained 也不能作为片段解码的许可或独立复现的证明。

## 实际对照

固定按画面播放时长四等分，取不早于分点的第一帧。第二套把这三个切点分别往后移动一帧。没有按检测结果调整切点。

| 素材 | 份数 | 声响峰 | A 局部跨界 | B 局部跨界 | 分类变化 |
|---|---:|---:|---:|---:|---:|
| 公开 WAV 和视频配对 | 24 | 245 | 3 | 0 | 3 |
| 公开原片内置 AAC，临时项目和 Studio | 4 | 39 | 1 | 0 | 1 |

两组评价分别保留。24 对来自固定公开验证组，未把独立录音当作内置音轨。另在 56 份固定公开原片中按原件摘要排序选取 44.1 kHz、48 kHz 各两份。候选池分别为 18、38 份。4 份均完成项目导入、重开复核、请求复用、取消、旧结果拒绝与临时清理。复核时独立检查了两个局部分析窗与切点的位置关系，沿用同一声响检测器，不构成独立声学真值。两个小样本不足以证明后移一帧普遍更好。

复用本机已有的 PyAV、NumPy、SciPy、FFmpeg 和 Cognitive OS CPU 报告任务。使用 [Perception Test](https://github.com/google-deepmind/perception_test) 公开验证集，Copyright 2022 DeepMind Technologies Limited，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。本次进行解码、重采样和切点分析，不分发输入。

```sh
python -B -m project_lab.sound_window_trial "$PERCEPTION"
python -B -m project_lab.sound_studio_trial "$CLIPS"
python -B -m unittest -v project_lab.test_sound_windows project_lab.test_sample_projection project_lab.test_derivative_trial
```

## 回归证据

原四批运行器曾遇到未完成的长批次。新版先对照 16 组固定模块与完整测试发现结果，使用原有 180 秒限时和 Cognitive OS CPU 队列。每次只跑一个新批次，重新打开已有记录，最终再开一次检查没有重复运行。

- [d2aa1c7](https://github.com/chenzihuan67/cognitive-os/commit/d2aa1c7b5309e3e58fa580877ff329b537dfaac0) 共 587 项，586 通过、1 跳过。系统隔离路径缺少 Node。单独使用已有 Node 24.22.3 验证导出读取器通过。第 17 次重开复用 16 批，执行 0 批。保留原始跳过。
- 音频新增与关联测试 36 项通过。此前另两批及一次 CLI 复验有重叠，未叠加。另有原项目统计、教学与回归的 85 项针对性测试通过，版本与覆盖面不同，不合计为总数。
- [eba4035](https://github.com/chenzihuan67/cognitive-os/commit/eba4035f8d21caecc04b5e696fd8111babf333e3) 复现并修正旧库缺失首批时先写入新批次、同名包可代替受审模块两个问题。复核 Node 只使用绝对目录中的指定可执行文件。针对性 16 项通过。包含新增声音测试的完整回归另计。609 个测试名与模块清单逐项吻合，608 通过，1 项因隔离路径无 Node 而跳过。单独复验时 16 项包含该独立读取器。第 17 次重开复用 16 组，未重新执行。该结果对应 eba4035，不能作为之后索引修改的整套验收。
