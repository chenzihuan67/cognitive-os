# 在同一条时间线上复核画面、字幕和语音

[时间对照和冷读取结果](ALIGNMENT.json) · [项目使用方法](README.md) · [原始六个合成片段说明](../media_lab/CUES.md)

## 如何查证

在本机选择明确的项目、当前版本和一个活动片段。查询只接受某一单元当前值的完整匹配。遇到同一句出现多次，会返回 `ambiguous` 和有限的候选位置。可用 `--select UNIT REV` 指定原有单元和修订。没有命中返回 `missing`。字幕不能代替原声，建议也不能代替当前校对。

```sh
python -B -m project_lab ROOT --expected VERSION align ITEM subtitle 换车 --context-ms 500
python -B -m project_lab ROOT --expected VERSION align ITEM speech 九点开门 --select UNIT REV
python -B -m project_lab ROOT --expected VERSION marker ITEM UNIT REV
```

- `align` 支持带时间的字幕、原声转写、已有 OCR 或帧标签。逐帧复核首尾、原始覆盖帧数、相邻帧和变化候选。默认前后各 1 秒，上限各 10 秒。每组默认列 16 项，可用 `--limit` 设为 1 至 64。计数完整，实际展示截断时有 `more`。
- `linked` 只列同一片段内其他有文字的定时单元，默认不输出原文。先列与选中单元有正时长交集的项。相邻两项的左端等于前一项右端时分列为 `ends_at_start` 或 `starts_at_end`。单独列出严格位于之前或之后的项。即便上下文设为 0，仍可见相接的边界。 `seconds` 的两个整数是秒数的分子和分母，有交集时为重叠时长，其他情况为间隔。
- `changes` 中是时刻，恰好落在结束点的变化记为 `at_end`。所有判断先用原始有理数时钟完成。只记录钟表关系及文字是否相同，不能证明事件因果、实际说话人或字幕内容正确。
- 对有语音记录的片段，重新解码音轨核对原采样位置和 16 kHz 单声道记录摘要。旧库缺少依据、返回位置超过音轨、采样时间不连续时拒绝对齐。不会重新调用模型补全。时间戳精度不足的文件即便可播放，也可能不符合这项精确复核。此前的接近 50 毫秒容差已从这个实验插件的通用音频读取路径移除。

## 独立读取标注

`marker` 只生成一份 JSON 标注，不写盘。默认只有时间位置。可加 `--include-text` 带出所选字幕或明确校对后的当前正文。未经校对的语音识别与 OCR 文本不能直接作为标注正文。标注引用的是已存位置，精确核对原件需先用 `align`。标注里的标识和时间仍可能暴露关联信息，不应公开发布。外部保存的副本不会随源项目撤回。

[W3C Web Annotation](https://www.w3.org/TR/annotation-model/#fragment-selector) 的 `SpecificResource` 指向项目条目 UUID。标注 ID 绑定生成时的版本、条目、单元、修订和是否带正文。时间选择器采用 [Media Fragments](https://www.w3.org/TR/media-frags/) 的十进制秒，起点向下、终点向上取整到微秒，以保留小于一微秒的窗口。精确帧时钟仍在原清单。标注没有本地路径和可执行动作。UUID 只在持有对应导出件的本地工具中能定位原件。

独立的 Node 读取器在核对活动资料导出的摘要及文件后，也能生成相同标注。使用先前在可信位置取得的当前版本，拒绝拿备份内自己的旧版本代替。读取器要求整数在 JavaScript 安全整数范围内，标注时间运算使用 BigInt。

```sh
node media_lab/read-export.mjs ABSOLUTE_EXPORT VERSION --marker ITEM UNIT REV
python -B -m project_lab.marker_trial
python -B -m unittest project_lab.test_align project_lab.test_marker
```

## 观察与限制

1. 真实 ALAC 封装的 16、44.1 与 48 kHz 音轨分别加入一采样点的间隙、重叠、约 45 毫秒与 100 毫秒的间隙。原实现错误地接受其中 9 条。修复后拒绝全部 12 条，并保留 3 条正常对照。另用每 127 个采样点含一个脉冲的一秒测试信号，组合 4 种封装与编码方式（MP4/AAC、MOV/AAC、FLAC、WAV/PCM）、3 种采样率和单声道、双声道。24 条都输出 16,000 个采样点。时间比较用重采样前的样本数，避免把重采样缓冲引起的延迟误判成空白。依据包括 [PyAV 音频时间戳规则](https://pyav.org/docs/stable/api/audio.html)、[时间基说明](https://pyav.org/docs/stable/api/time.html)及 [FFmpeg 重采样器](https://ffmpeg.org/ffmpeg-resampler.html)。
2. [六个现有片段](alignment_trial.py)各 136 帧，复用同一条合成原声。Tiny 和 Small 交替使用，字幕相对之前测得的原声转写窗口分别前移 1 毫秒、不移动、后移 1 毫秒。六次都检出了应有的短交集或相接边界。两个模型仍将“九点开门”听成“酒店开门”。脚本更正并迁移后，双向核对得到相同的对应关系，撤回后不能再查询。系统另用 [ffprobe](https://ffmpeg.org/ffprobe.html) 7.1.5 分别枚举视频帧和音频样本，全部六份的覆盖帧数与插件一致。Tiny 的窗口涉及 17 帧，Small 的窗口涉及 13 帧。两者转写时间边界有差别，没有独立人工逐字时间真值。
3. [标注互操作试验](marker_trial.py)先移除原测试项目，再在独立目录中用单个 Node 文件与导出件重建三种标注。三份逐字段相同。两次版本配错、过期修订、未经校对的帧文字和被改动的原件都被拒绝。另使用 BSD-3-Clause 的 [RDFLib 7.6.0](https://pypi.org/project/rdflib/7.6.0/) 作一次性独立消费验证。将 [W3C 上下文](https://www.w3.org/ns/anno.jsonld) 固定到本地，在阻断网络的环境中解析三个 JSON-LD 图，核对类型、动机、目标、时间选择器值、媒体规范链接和正文。没有添加运行时依赖。这个检查只覆盖所用字段。
4. 复用了 [W3C 时间本体](https://www.w3.org/TR/owl-time/) 的区间关系概念，对照了 [OpenTimelineIO 的时间区间语义](https://github.com/AcademySoftwareFoundation/OpenTimelineIO/blob/main/src/opentime/timeRange.h)。对 1,296 种离散区间组合独立枚举交集，另测了 90 kHz 的单刻度与非整数帧间隔。仍限公开受信短片，暂不支持任意长片、跨机时钟同步或家庭私人视频。

复现真实转写对照需要此前已固定摘要的六个合成 MP4，以及已校验的 Tiny 和 Small 文件目录。在隔离 Linux 环境中执行以下命令。试验本身没有联网获取文件的能力。

```sh
python -B -m project_lab.alignment_trial FIXTURE_DIRECTORY TINY_DIRECTORY SMALL_DIRECTORY
```
