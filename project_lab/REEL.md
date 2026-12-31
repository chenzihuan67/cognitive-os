# 跨片查询与逐帧核对

现在可以[另行比对完整音轨](INDEXED-RANGES.md)。用 `--pcm-proof` 建立参考，另一次用 `--pcm-reference HEX` 比对。播放窗口不会缩小素材读取范围。

[代码 eaf2a8f](https://github.com/chenzihuan67/cognitive-os/commit/eaf2a8fd121b5119df34dbc6f13d95d7ce6ece8e) · [计数与时间](REEL.json) · [实验分支检查](https://github.com/chenzihuan67/cognitive-os/actions/runs/52022465461)

## 可以回答什么

给定本项目、同一用途下的一组有序短片，可以查某个播放区间落在哪些片段和显示帧里、两条精确文字证据哪条先出现、拼接处有没有强画面变化。命令不修改项目，不跨项目发现资料，不调用生成模型。

- 默认只知道指定的播放顺序。要验证一段录像切分后能否还原，需要另外提供**从未切分原片独立产生**的显示帧参照。核对所有显示帧的内容、尺寸、顺序和有理数起止时间。仅比较 YUV420P 的 8 位画面。声音、容器、色彩标签、其他位深或分辨率转换损失、原片拍摄是否中断都不在此证明范围。
- 每段必须有从零开始、严格连续的显示帧时间。保留原来每段最多 120 秒、32 MiB 和其余输入限制。一次读取 2 到 12 个不同的活动视频，合计最多 900 秒、36,000 帧、15 亿像素，逐帧检查 180 秒处理预算。偶数宽高。项目总量仍限制在 160 MiB。任一预算都可先触发。该功能不打开网络播放列表，不自动拆分超大文件。
- 数字区间左闭右开。播放时间以 `rate` 为每秒刻度数，片段 `start`、`end` 在这个时间轴上。帧区间格式为 `[开始,结束,分子,分母]`，时间等于刻度乘分子除以分母。命令行会把超出 53 位精度的整数写成十进制字符串。读取者请用任意精度整数，避免先转浮点数。Python API 直接给整数。
- 同一个 FFmpeg scdet 图贯穿接缝，滤镜只用帧序。变化位置用原始有理数时间回查。检测值可能来自光线、快速运动或剪辑，不能自动充当动作、人物或因果标签。
- `--cue` 恰好给两次，分别指定通道和完整文字。支持字幕、已有语音、OCR 和经复核的画面文字。对有语音记录的片段，另核对原音轨采样和本地摘要。只有两条都各自唯一才比较，缺失或重复返回 `unresolved`。按当前复核版本匹配，不使用模型建议。查询窗口独立于两条文字所在的位置，变化列表分页也独立于查询窗口。
- 读取结束前再次核对版本。暂停、撤回或并发更正会让旧查询失效。本命令不新增教学样本，也无法识别任意两个分别导入的片段是否实为同一原件。**不要把同一录像的多个切片当作独立教学来源。** 仅使用受信任的公开素材。

## 一个可复现的跨段用例

在隔离的公开实验目录里，已有[公共依赖](../media_lab/requirements-public.txt)时，可直接运行以下代码。另一个进程会在原项目删除后读取无路径、无媒体的 OTIO 时间线，只验证时间和片段顺序。固定的 OpenTimelineIO 依赖为 Linux x86-64 CPython 3.12 的可选包。未装该包仍可使用普通跨段查询。

```sh
python -m pip install --only-binary=:all: --require-hashes --no-deps -r project_lab/requirements-otio.txt
python -B -m project_lab.reel_trial
python -B -m unittest project_lab.test_reel project_lab.test_changes
```

已有项目的调用形式如下。参数中的 ID 按预期的播放顺序给出。示例变量由本地持有人提供。检查时使用 60.059 到 60.061 秒这个窗口。

```sh
python -B -m project_lab "$ROOT" --expected "$VERSION" reel "$ITEM_A" "$ITEM_B" --window 60059 60061 1000 --cue subtitle "第一句" --cue subtitle "第二句"
python -B -m project_lab "$ROOT" --expected "$VERSION" reel-otio "$ITEM_A" "$ITEM_B"
```

OTIO 使用空媒体引用，只给匿名顺序和时长。命令输出标准 JSON，持有人可自行保存为 .otio。精确导出要求公共时基小于 2³¹。若时基过大，默认拒绝。只有显式加 `--round-us` 才对**每个全局端点**取最近的微秒，并在导出中留下说明。各段时长由相邻端点相减得到，避免累计误差。若端点重叠仍拒绝导出。已导出的时间线不会随源项目一起撤回。卸载无需更改项目或核心。

## 真实分段与反例

用 FFmpeg 7.1.5 生成 360.36 秒的测试图案，包含两次白色遮挡，每秒 12000/1001 帧。按 56 秒目标复制视频流，实际首段 60.06 秒。实验命令如下，使用新的空目录，输入为自己生成的合成画面。

```sh
ffmpeg -v error -nostdin -f lavfi -i 'testsrc2=size=256x144:rate=12000/1001' -frames:v 4320 -vf "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='between(n,720,900)+between(n,2879,3000)'" -an -c:v libx264 -preset veryfast -threads 2 -crf 28 -g 144 -bf 0 -sc_threshold 0 -pix_fmt yuv420p -video_track_timescale 12000 original.mp4
ffmpeg -v error -nostdin -i original.mp4 -map 0:v -c copy -f segment -reset_timestamps 1 -segment_time 56 -segment_list parts.csv -segment_list_type csv 'part-%02d.mp4'
ffmpeg -v error -nostdin -i original.mp4 -map 0:v:0 -an -fps_mode passthrough -enc_time_base demux -threads 1 -pix_fmt yuv420p -f framehash -hash sha256 demux.frames
python -B -m project_lab.framecheck demux.frames
```

在仓库根使用最后一条命令时传入实际的绝对文件路径。用返回的 `reference` 作为 `reel` 或 `reel-otio` 的 `--reference`。不能把重放自身的摘要当成独立参照。解析器只接受单个视频流的 FFmpeg framehash v2 特定格式，检查序号时间、长度和画面尺寸，输入最多 6 MiB。参照文件须由可信本机独立生成，摘要不证明发送者身份。某些可变帧率或编码器输出会在生成参照时改变时间，必须先与原片 FFprobe 显示时间核对。

最终 CLI 从同项目的 7 个片段还原 4,320 帧，逐帧参照相符。所有显示时间另由 FFprobe 对照。四次大幅变化分别在原片第 720、901、2879、3001 帧，从 0 计。第一处在接缝上。跨接缝的 2 毫秒覆盖相邻两帧。两条人工放置的字幕间隔精确为 47.66 秒。去掉一段、交换开头两段、重复一段均拒绝，标准输出未泄露部分结果。另一个 Python 进程在删除临时项目后读回所有七段 OTIO 时长和顺序。没有合并内容或继承权限。

## 九段实拍素材暴露的问题

采用[已固定的公开片段](perception.json)中按文件名排序的前九段。来源为 [DeepMind Perception Test](https://github.com/google-deepmind/perception_test)，Copyright 2022 DeepMind Technologies Limited，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用。仅在本地缩至 320×180、移除音轨，以原时间基输出 H.264，并加人工定位字幕。不发布源画面。另与原始 1280×720 视频逐一比较时间。这是九段独立视频按指定顺序播放，无法由它们证明原始拍摄连续。

1. 初版用统一时钟直接传入滤镜。前三段的时间基分母为 15002、15011、30289，公共刻度超出了带符号 32 位整数范围，实际拒绝了重放。
2. 阅读 [FFmpeg scdet 源码](https://github.com/FFmpeg/FFmpeg/blob/master/libavfilter/vf_scdet.c) 确认分数来自相邻画面的差值及其变化。改用帧序驱动这个固定滤镜，并逐帧核对输出序号。显示证据保留独立的原始有理数时间。
3. 九段共 148.427747 秒，公共刻度有 37 位十进制数字。4,455 帧起止时间全部与 FFprobe 的独立计算一致。第一段到末段定位字幕的间隔正确。接缝两侧的 2 毫秒窗口命中两帧。精确 OTIO 导出拒绝此时基，显式微秒模式独立读回所有边界，最大绝对误差 0.335 微秒。
4. 读取 [PyAV 19.1.0 源码包](https://pypi.org/project/av/19.1.0/#files) 后确认默认使用线程本地重格式化器。调整缩放线程前，用两种分辨率共 312 帧比较默认、显式复用和单线程模式，各自像素摘要一致。将变化检测的 192×108 缩放限定为单线程。另在九段实拍时间核对中观察到，完整重放从 21.820 秒变为 13.683 秒，帧时钟、字幕间隔及候选数量均相同。这是两次观察，机器负载、缓存和其他进程均可影响时间。不据此推算家庭显卡速度或订阅变化。

## 采用的上游方案

- [FFmpeg 分段器](https://ffmpeg.org/ffmpeg-formats.html#segment) 以可切入的关键帧为边界。实验直接复用分段器和 framehash。时间回查采用 [PyAV 时间模型](https://pyav.org/docs/stable/api/time.html)。参考 [RFC 8216 第 3 节](https://www.rfc-editor.org/rfc/rfc8216#section-3) 对顺序和时间连续性的区分，不加载 HLS 列表。
- 直接复用 [OpenTimelineIO 的轨道与片段](https://opentimelineio.readthedocs.io/en/latest/tutorials/time-ranges.html) 和 [RationalTime](https://opentimelineio.readthedocs.io/en/latest/api/python/opentimelineio.opentime.html)。[上游许可 Apache 2.0](https://github.com/AcademySoftwareFoundation/OpenTimelineIO/blob/main/LICENSE.txt)。跨工具保留时间编排，不让外部剪辑工具决定访问路径、教学或资料保留策略。
- [本地回归](../media_lab/audit.py) 复用 Cognitive OS 的 CPU 队列，在两个日志处理任务之间关停并恢复。视频 113 项、项目 115 项通过，无失败或跳过。以上结果不包括家庭实机、私人素材、长片语义问答或付费模型。
