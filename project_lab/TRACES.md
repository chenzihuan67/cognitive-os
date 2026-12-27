# 在连续播放中找重复出现的线索

现在可以[另行比对完整音轨](INDEXED-RANGES.md)。用 `--pcm-proof` 建立参考，另一次用 `--pcm-reference HEX` 比对。播放窗口不会缩小素材读取范围。

[运行计数](TRACES.json) · [多段播放](REEL.md) · [原始声音实验](IMPACTS.md) · [项目操作](README.md)

同一句话在片头、片中和片尾都出现时，原有两条线索的顺序检查会诚实报告无法唯一定位。现在可在一个项目内查询所有符合次序和时间间隔的组合，或查两种信号真正重叠的区间。原有查询保持原样。只供受信公开实验资料使用。默认不运行模型。

## 示例

下面的第一条找“开始、就绪、再次开始”，前后两步可分别指定最小和最大间隔。第二条找字幕与声音脉冲同时出现的位置。需要原有视频环境，`pulse` 另外需要 [SciPy 依赖](requirements-signal.txt) 和每段视频自身唯一、可验证的音轨。没有音轨会拒绝声音查询。第三条查片段内部的画面变化后是否出现了指定画面校对。

```sh
python -B -m project_lab "$ROOT" --expected "$HEAD" trace "$A" "$B" \
  --cue subtitle 开始 --cue subtitle 就绪 --cue subtitle 开始 \
  --gap-ms 0 2000 --gap-ms 0 3000 --offset 0 --limit 8
python -B -m project_lab "$ROOT" --expected "$HEAD" trace "$A" \
  --cue subtitle 铃声 --cue pulse any --overlap
python -B -m project_lab "$ROOT" --expected "$HEAD" trace "$A" \
  --cue change any --cue frame 门已打开 --gap-ms 0 5000
```

批量入口可在一次重放里询问不同问题。每条查询各自分页。同一批次的所有查询共用片段次序、时间窗口、版本和变化阈值。

```python
from project_lab.project import Project

project = Project(root, expected)
start, ready = ("subtitle", "开始"), ("subtitle", "就绪")
queries = [
    dict(cues=[start, ready, start], gaps=[(0, 2000), (0, 3000)]),
    dict(cues=[ready, ("change", "any")], overlap=True),
    dict(cues=[start, start], offset=8, limit=8),
]
report = project.traces(keys, queries)
```

### 怎样解释结果

- 一次接受 1 至 12 个不同片段，同一项目、同一用途，沿用总计 15 分钟、36,000 帧及重放像素预算。顺序由所有者明确给出。提供 `--reference` 可与独立完整画面摘要比对。它没有校验音频来源、摄录连续性或现实中的因果关系。最后再检查一次项目版本。在运行中暂停、撤回或校对会使结果失效。
- 允许 1 至 8 个模式，每个模式 2 至 6 个事件。字幕、语音、OCR 和画面分别对应 `subtitle`、`speech`、`ocr`、`frame`，精确匹配当前有时间的文本。未经校对的语音与 OCR 保留候选身份。不会用学习建议替换检索内容。画面需要现有明确校对，命令不会自动识别动作。
- `pulse any` 是已有瞬态检测的一个采样位置，范围为 16 kHz 时钟下的一个样本。它不表示完整声响的持续时间。`change any` 是 FFmpeg scdet 或相邻差异的候选帧，跨段接缝不当成片内事件。活动线索可能只是噪声、光照或剪辑。
- 顺序模式要求前一事件结束后才允许下一事件开始，可首尾相接。间隔按毫秒闭区间给出，若传入，须每一步各一对。默认在整段播放范围内搜索，允许跳过其他事件，枚举所有组合。三次出现可以组成三对，不能把组合数当成实际事件数。重叠模式只接受两个不同通道，使用半开区间，交界点相接不算重叠。
- 可用 `--window 起点 终点 每秒刻度` 要求事件完整落在查询范围。画面变化还要求上一帧在范围内。时间窗口过滤检索结果，仍会解码全片，声音阈值和变化滤镜也会接触窗口外的数据。**窗口不提供访问隔离。**
- 页面以事件开始、结束和来源内顺序排列。返回每步的全局精确秒数分数、从零开始的首末展示帧和覆盖帧数。带校对的线索还有来源单元和修订。每页最多 16 条路径。总数与偏移按十进制字符串返回，避免跨语言大整数被舍入。若总数大于一，不替用户挑选唯一答案。分页重新读取项目和素材，需使用相同版本并核对 binding，避免拼接不同条件的结果。binding 只用于本地比较。
- 不向调用方开放数据库、任意过滤图或执行环境。移除实验插件不影响其他功能。不把身份、例句或媒体上传到查询服务。

## 确认计算有用

1. 用 300 组固定随机时间轴、嵌套区间、同起点和空集，对照逐一枚举。另在 4096 个重复线索上直接读取最后一组六步匹配，组合数超过 JavaScript 安全整数范围。顺序查询按后续路径数建立前缀和，在有序起点中二分，不预先展开每条路径。求重叠数量时从开始时间早于区间尾的个数里扣除已结束的个数。返回某一页时才展开相应路径。
2. 两段实际封装的合成 MP4，各 8 秒，共 160 帧。每段只解码一次视频和一次音频，六个查询得到 8、2、1、0、28、0 个组合。8 个脉冲和字幕逐一重合并落在预期帧。跨片顺序、无匹配和最后一页均通过。用同一入口对缺音轨、重复条目、时间越界、用途混合和并发校对做拒绝测试。
3. 复用 [REEL.md](REEL.md) 中带两次白色遮挡的七段测试图案，原片 360.36 秒、4320 帧。每段重复添加 10 至 1100、2210 至 3200、4560 至 5300 毫秒的“开始、就绪、开始”标记。两步分别精确间隔 1110 和 1360 毫秒，命中 7 次。另在原时钟第 720、901、2879、3001 帧起点附近各放置 60 毫秒标记。交界处 720 被排除，其余三处与片内变化重合。14 个“开始”可形成 3003 组六步组合，分页查询结果一致。全片逐帧摘要与 FFmpeg 参照吻合，6 条模式共用一次重放，独立按 FFprobe 时钟用 intervaltree 核对返回的 147 个帧覆盖范围。
4. 复查旧公开试验的音频事件。来源为 [DeepMind Perception Test](https://github.com/google-deepmind/perception_test) 验证集，Copyright 2022 DeepMind Technologies Limited，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。只对之前 24 条固定录音重新配对，不重新推理或下载录音。先固定两次脉冲之间的空隙在 200 至 1500 毫秒，再分别匹配原标注的两次起点。两点必须依次落在对应的两个标注区间内。用 SciPy 进行一对一最大匹配。同一个端点可属于多对，结果不可直接推导出独立拍手次数。此处只评估已有声音候选，不代表真实项目里有拍手识别命令。

| 方法 | 参考对命中 | 多报组合 | 漏失组合 | 至少命中一对的正例 | 组合完全正确的正例 | 8 段敲击中出现误报 |
|---|---:|---:|---:|---:|---:|---:|
| 仅瞬态 | 81/88 | 335 | 7 | 15/15 | 5/15 | 6 |
| 沿用旧 YAMNet 分数至少 0.1 | 55/88 | 23 | 33 | 13/15 | 6/15 | 0 |

另有一段包含拍手标注但没有满足间隔的参考对。两行都不足以确认任意拍手序列。当前保留原始候选，拒绝自动写入动作结论。

## 复现与复用

```sh
python -B -m unittest project_lab.test_event_paths project_lab.test_traces -v
python -B -m project_lab.trace_trial
python -B -m project_lab.trace_trial --public-timing "$DATA"
```

最后一条要求 [原始公开试验](IMPACTS.md) 的已匹配 timing 缓存及原依赖。合成试验无需这些记录。已有验证针对文件及选定顺序，不涉及实时摄像头。

- 参考 [Flink CEP 的松散匹配](https://nightlies.apache.org/flink/flink-docs-stable/docs/libs/cep/)、[跳过策略](https://github.com/apache/flink/blob/master/flink-libraries/flink-cep/src/main/java/org/apache/flink/cep/nfa/aftermatch/AfterMatchSkipStrategy.java)和[时间窗口测试](https://github.com/apache/flink/blob/master/flink-libraries/flink-cep/src/test/java/org/apache/flink/cep/nfa/NFAITCase.java)，也比较了 [Trino 行模式匹配](https://trino.io/docs/current/sql/match-recognize.html)。本地有界文件不需要部署流处理集群。沿用原有时钟、编解码、FFmpeg 滤镜、SciPy、标准库 Fraction 和 bisect。
- 对照 [W3C 定时媒体事件](https://www.w3.org/TR/media-timed-events/)、[WebVTT](https://www.w3.org/TR/webvtt1/) 和 [pyannote 的 Timeline](https://github.com/pyannote/pyannote-core/blob/develop/src/pyannote/core/timeline.py) 的相交逻辑。Flink 和 Trino 相关源码采用 Apache-2.0，pyannote-core 为 MIT。没有复制代码。
- 独立比对使用 [intervaltree 3.2.1](https://pypi.org/project/intervaltree/3.2.1/) 和 sortedcontainers 2.4.0，均为 Apache-2.0，隔离环境按轮子摘要安装。在相邻不重叠、时长 1001/30000 秒的 4096 帧上，对照 2400 次窗口共 77939 个命中，结果相同。该次运行树构建 294 毫秒、树查询 3012 毫秒，按已有顺序二分并枚举帧号 73 毫秒。该观察只适用于这组工作负载。两库均未加入运行依赖。

[提交 078d47f 的三项托管测试](https://github.com/chenzihuan67/cognitive-os/actions/runs/52033746413) 均通过。Ubuntu 和 Windows 各运行视听 113 项、项目 193 项，两端的六种脉冲与字幕查询结果和本地一致。两个 Windows AppContainer 复核既有隔离边界，新增命令运行于托管公开测试进程。开发环境的 Cognitive OS CPU 队列运行视听 113 项全部通过，项目 192 项通过，最小运行环境缺少 Node 的一项单独补验通过。重复接续直接命中四批检查点，未重跑。
