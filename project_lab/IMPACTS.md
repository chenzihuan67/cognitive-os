# 从短促声音定位到原片

## 评分前的约定

资料来自 [Perception Test](https://github.com/google-deepmind/perception_test) 公开验证集，Copyright 2022 DeepMind Technologies Limited，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 选样和汇总。用现成的拍手声、手部动作标注验证不同来源的时间关系。只有固定清单的公开测试接受独立 WAV，普通项目接口只读同一个视频内的声音和图像，避免依靠文件同名猜配对。

1. 声音、动作均有标注，排除上一次 36 段及查阅过的 video_6181、video_10909。无剪尾，最长边至多 1280，至多 900 帧，视频和 WAV 各小于 6 MiB。至多 25 个声音区间，限拍手、敲击、物体声、掉落、开关、滚动。排除包含讲话标签的记录。纯拍手、混合拍手都至少有两处拍手声和拍手动作。负例至少两处敲击且两套标注均无拍手。每层按 `cos-public-impact-1/` 加视频编号的 SHA-256 排序。前 2 份用于开发，其后 8 份用于测量。两组按同样规则分别打散。见 [固定输入摘要](impact.json)。
2. 对照把全部突发声当作候选。标准化到 16 kHz 单声道，取 25 毫秒窗口、5 毫秒步长，计算对数幅度谱的正向变化，再用 SciPy 查峰。候选至少相隔 160 毫秒。模型方法在峰周围取 0.975 秒声音窗口，中心间隔 240 毫秒，中心距峰小于 360 毫秒。多个峰复用同一窗口。只用 YAMNet 第 58 类 Clapping，最高分至少 0.1 才保留。这是开发样本选定的阈值，分数不代表概率。静音无需调用模型。
3. 声音命中按原始微秒区间左闭右开。同一标注有多个峰仍只覆盖一次。另报区间内外峰数、负例触发数，以及距起点至多 200 毫秒的一对一匹配数。声音标注可能包含一串动作或漏标，区间外峰不能一概断言是模型错误。
4. 画面按显示时间戳和真实帧时长定位，音画总长差超过 125 毫秒整段拒绝。落到视频末尾以后的峰标为未映射，不拉伸时间轴。动作区间使用官方帧号，本次计数假定包含首尾两帧。两类动作与声音区间各自统计。评分前核对容器，24 段中 1 段比动作标注多一帧，帧数不符时保留声音统计、排除动作对照。画面对应时间不能证明声音来自画面中的特定动作。
5. 两个方法共享解码和查峰，分开统计进程中用时。模型用时含评分与窗口复用，不含装载、预处理和解码。分批保存各段的时间、候选和模型分数，24 段齐全才读取答案。成绩仅是自定义小样本诊断，与整套挑战的检测指标不可比较。

## 实测与反例

两次在 Linux CPU 上独立运行，处理 24 段、10,193 帧、5,465,307 个单声道采样点。每次先完成 4 段，再从检查点接续另外 20 段。方法与样本在 [3f7f10f](https://github.com/chenzihuan67/cognitive-os/commit/3f7f10fb97e16fb8011243501bd4b365f5e49145) 先固定。以下是自定义的区间覆盖和点位检查，模型通过阈值只代表建议复查。

| 观察 | 全部突发声 | YAMNet 分数至少 0.1 |
|---|---:|---:|
| 候选数 | 245 | 77 |
| 覆盖拍手声音标注区间 | 80/83 | 64/83 |
| 区间内的点 | 85 | 67 |
| 区间外的点 | 160 | 10 |
| 距标注起点不超过 200 ms 的一对一匹配 | 78 | 62 |
| 触发的敲击负例 | 8/8 | 0/8 |
| 声画帧数可核对的候选 | 233 | 68 |
| 同时落入声音和拍手动作标注 | 78 | 60 |
| 覆盖拍手动作区间 | 80/84 | 62/84 |

在这批样本中，加模型减少了区间外的点，也少覆盖 16 个声音区间。需要回找漏检时仍要看全部突发声。项目命令默认不调用模型，显式选择时也只附分数，所有候选按时间保留。模型分数不改写资料，不用于学习标签。

- FFprobe 7.1.5 单独解码全部 10,193 帧，按独立的有理数时间比较逐个检查，245 个点都落在相同的显示帧。另以排序后一对一匹配重算起点统计。与测评器一致。23 段可核对动作帧数，1 段相差一帧，其 6 个动作标注排除在动作分母之外。这些检查无法证明采集设备、标注人员或两条源流严格同步。
- 回看模型输入契约时发现，原来 6 段的共 30 个重采样点超出 [-1, 1]，最大绝对值 1.366。[01b3262](https://github.com/chenzihuan67/cognitive-os/commit/01b3262e60ba445bffe80d41279266ed16ca7f38) 在模型入口限幅，不修改检测信号。全量重测有 5 个分数变化，最大差 0.08594。没有跨过原定阈值，帧号、事件位置和统计全部不变。[汇总](LESSONS-RESULTS.json) 保留前后两份。
- 修正后累计解码和音频读取 87.95 秒、信号处理与帧关联 11.54 秒、模型评分 533 个窗口 2.49 秒。另有回归并发，含首次延迟，机器与负载相关，未测家庭显卡、能耗和订阅额度。
- 合成复核使用 8 秒、80 帧、16 kHz 单声道无损音轨。四个脉冲含一个跨 FFT 分批边界测试，最大偏差 80 个采样点即 5 毫秒。没有额外模型调用。

## 工具与复现

[librosa 起点强度源码](https://github.com/librosa/librosa/blob/main/librosa/onset.py)展示了正频谱变化。用现有 NumPy 与 [SciPy 查峰](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.find_peaks.html) 实现有限窗口，直接使用 SciPy 分配求解器。参考 [DCASE DESED 评测实现](https://github.com/DCASE-REPO/DESED_task/blob/master/desed_task/evaluation/evaluation_measures.py) 的 200 毫秒容差和 [sed_eval](https://github.com/TUT-ARG/sed_eval) 的一对一匹配。这里不评价持续时长偏差，不声称是其正式成绩。

声音语义复用 [Google MediaPipe Audio Classifier](https://ai.google.dev/edge/mediapipe/solutions/audio/audio_classifier) 推荐的 [YAMNet 文件](https://huggingface.co/litert-community/MediaPipe-AudioClassifier-YAMNet/tree/fcd63e19bd0a7a0d3d8c9c070af1898f7dd29675)。模型卡为 Apache 2.0，本地 LiteRT CPU 读取固定 4,126,810 字节 TFLite，校验摘要与输入输出契约。内嵌类别表第 58 项为 Clapping。未执行外部仓库代码，不随项目分发权重。模型不是强制依赖。另一适配器需提供可区分的 identity 和 clapping(window) 方法。替换后须重新测量评分含义。

已有 [公共依赖](../media_lab/requirements-public.txt) 的独立 Python 环境，查峰另装 [SciPy](requirements-signal.txt)。在 Linux x86-64 CPython 3.12 复现实验的完整安装命令如下。用 --no-deps 固定依赖闭包，未选用仅支持 Python 3.11 以下的 backports.strenum 1.3.1。DATA 是已有独立目录，YAMNET 指向事先校验的本地模型文件。测试用 `fetch-public` 显式取得选中的公开片段、独立音轨和标注，已有相同输入不重新取。其余模式在阻断进程网络下运行。

```sh
python -m pip install --only-binary=:all: --require-hashes --no-deps -r media_lab/requirements-public.txt -r project_lab/requirements-signal.txt -r project_lab/requirements-yamnet-linux.txt
python -B -m project_lab.impacts_trial
python -B -m project_lab.impact_trial "$DATA" fetch-public
python -B -m project_lab.impact_trial "$DATA" predict --model "$YAMNET"
python -B -m project_lab.impact_trial "$DATA" grade
```
