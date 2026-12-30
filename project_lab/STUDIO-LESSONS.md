# 公开项目的临时教学报告与声画接缝

在 `1346d8e` 基础上完成 [临时 Studio 与对照](https://github.com/chenzihuan67/cognitive-os/commit/f952a0c70bd328d082887a3ddff09eba9a26b833) 和 [按原片检测声响](https://github.com/chenzihuan67/cognitive-os/commit/943e52f41610854be627f7ae1adf7ce995a5d744)。[结构化证据](STUDIO-LESSONS.json)保留失败和暂缓。仅使用隔离 Linux CPU。未接入日常工作室，未试用私人素材。

## 所有者决定能否读取原片

`Project.preview_scene_lessons` 的[选择与授权要求](MOTION-LESSONS.md)继续适用。新接口把受影响题号留在所有者一侧，只向临时 Studio 提交一行固定指标的整数汇总。相同项目、用途、索引清单及代次、样本分组、复核顺序、规则和到期时间才能复用。两个离线编码器必须不同，索引需已就绪。整片授权和截止时间缺一不可。只授权片段时继续使用[索引统计](INDEXED-RANGES.md)，不得进入本路径。

```python
from project_lab import coverage

with coverage.session() as jobs:
    q = jobs.submit_lesson_preview(
        owner, "public", first, second, examples, additions, cases,
        expires=deadline, allow_full_decode=True, strict_frames=True,
    )
    jobs.run(owner, q)
    jobs.reopen()
    jobs.accept(owner, q)
    totals = jobs.result(owner, q)["totals"]
    jobs.cancel(owner, q)
```

`deadline` 为 UTC Unix 秒，到该秒即失效。每个示例、增补或复核项由素材键、起点单元号与修订号、终点单元号与修订号组成。命令行入口为 `python -B -m project_lab ROOT --expected HEAD coverage-lessons SCOPE PROFILE_A PROFILE_B`，须提供 `--expires UNIX --allow-full-decode`，按上述五字段分别重复 `--example`、`--addition`、`--case`，可加 `--strict-frames`。基线至少 4 份，每类至少两份。仅增补已知类别。两组教学合计最多 32 份，复核组 1 至 32 份，需覆盖原类别。

- 所有者在读取前和登记前复核索引。初始取消回调中退役并重建索引时，旧请求在打开第一份素材前失败。重开同一临时会话不能撤销到期或结束访问。取消在检查点生效。已返回的副本不能召回。
- 使用[上批七份衍生短片](MOTION-LESSONS.md)跑了 4 个报告，普通与严格规则各暂缓两题。退役后两次、恢复后重建前后各一次、撤回后一次，共拒绝 5 次过时读取。对临时工作室的文件检索，未命中测试标签、指定键、模型标识、版本或项目路径。此项在增加两个已回答数指标前运行。只验证了所列内容，不能据此保证机密性。
- 56 份组合验收分别使用 22 个旧示例、8 个增补和 26 个已复核样本，其中 24 段来自[前次对照](source_holdout.json)，另补两段已测样本使四类齐全。每份公开原片按五个已验证展示时点抽帧，缩至 224 × 224，以每秒 1 帧生成无声衍生片。只在首尾录入既有标注。测试题没有进入示例。首轮在加载过程中接口发生变化，汇总调用失败，作废并改用固定代码目录。

两种本地编码器 OpenCLIP 和 SigLIP 2 各处理 280 帧。两次临时任务都完成运行、重开、验收、同请求复用与结束访问。项目版本未变，临时目录已清理。表格依次为答对、答错、暂缓。

| 规则 | 22 份示例 | 增补到 30 份 | 对同一批 26 题的影响 |
|---|---|---|---|
| 普通 | 4 / 1 / 21 | 5 / 1 / 20 | 多答对 1 题，原有 1 个错误仍在 |
| 严格 | 4 / 1 / 21 | 3 / 0 / 23 | 错题转为暂缓，另有 1 道正确题也转为暂缓，触发退步提示 |

严格组只答了 3 题，不能把零错误解释为整体优于普通组。给暂缓记 1 单位代价、答对记 0 时，严格组需要答错的代价大于 3 才在增补后的这批样本上占优。该换算仅用于说明取舍，不用作默认权重。衍生片的取样、压缩与可用性检查影响结果，不能将本表与 24 段原片成绩合并。

## 不能靠稀疏画面排除中断

复用 OpenCV 双向光流和现有 [FFmpeg scdet 与相邻差异](../media_lab/changes.py)。以 24 个已测片段的中间画面生成 320 × 240 灰度数组。按原片摘要排序，下一份来源用于切换对照。第一组每条 9 个观察点，静止、平移、数码放大、反序、换源、放大中换源各 24 条。平移每步 3 像素，缩放每步乘 1.02。任一步双向可追踪比例低于 0.28 或不足 12 点时，保留判断。

- 静止、平移均未被判为缩放。放大与反序各 24/24 符合预期。放大中换源的 24 条原本都报告整体放大，加入相邻检查后全部中止。单纯换源的 24 条也全部检出弱连接。
- 再构造 17 帧的连续放大，取偶数帧作 9 个观察点。在另一组仅替换零起算第 7 帧。最初误将缩放值传给旋转角，造成所有对照失效，已废弃。修正后强制逐像素比对 9 个取样点与另一实现。稀疏观察对两组都给出 24/24 放大。逐帧核查只在插入组的第 7 或第 8 帧命中，24/24 对照成对区分。未跨过变化拼接判断。缺少尺度读数也切断连续区间，至少有连续 4 步才给局部方向。
- [1906 年街景](SOURCE-CHECK.md)的 10 个旧窗口中，上部特征间距原先 9 个显示扩大。加入连续性要求后 3 个全段可用，另有 3 个只有局部证据。要求外围与上部在至少 4 个相同步骤同向、且外围没有反向票时，没有一段获两种方法共同支持。不能据此推断相机移动、距离或身份。
- 在先前标记的第 24,107 和 24,344 帧前后各 8 帧逐帧检查，两处都精确定位并中断了第 4 步。每个窗口向前移 20 帧的邻近对照均无变化候选。以上都是已知影片的回归，不能当成新场景召回率。规则未设为默认。

## 切分对声音的影响

复用[原有 24 组公开 WAV 与 MP4、SciPy 峰值和区间评分](IMPACTS.md)。按展示时长的四分位点向上取到帧起点，再向上取到 16 kHz 采样点，形成 72 个接缝。当前解码得到 10,193 帧和 5,465,307 个采样点。独立重算整段峰值及帧号，逐个与先前解码器版本的记录比对，24/24 一致。未沿用旧模型分数。

| 指标 | 整段计算 | 四段独立计算 |
|---|---:|---:|
| 声音峰 | 245 | 262 |
| 覆盖拍手声音标注 | 80/83 | 79/83 |
| 声音峰同时落入声音与动作标注 | 78 | 78 |
| 配对命中 | 81/88 | 76/88 |
| 多余候选对 | 335 | 386 |
| 无拍手标注却有候选对的片段 | 6/8 | 6/8 |

5 毫秒容差内一对一匹配 239 个峰，6 个消失，23 个新增，5 个匹配峰落到其他帧。距接缝 160 毫秒内各有 2 个消失和新增。远处也会受分段估计阈值、分析窗口落点和最短峰间隔影响。因有一段动作标注的帧数不符，继续排除该段的 6 个动作。所有负片都有声音峰。峰只表示复查线索。

## 用已授权原片复核

```python
report = owner.traces(
    ordered_parts, [dict(cues=[("pulse", "any"), ("pulse", "any")])],
    pulse_origin=original_key, allow_full_decode=True,
)
```

在现有 `trace` 命令后加 `--pulse-origin ORIGINAL --allow-full-decode`。只适用于同项目、同用途的独立原片和至少两份有序片段，必须有声音查询。不接受局部窗口。原片最长 120 秒，片段接缝必须能精确表示为 16 kHz 采样边界。复核显示画面和时钟摘要、未经 16 位量化的单声道浮点采样摘要、每段样本数，再计算一次原片峰值并按左闭右开分配。任一步不匹配即拒绝，不改用另一种检测。未指定时沿用分段检测。相同回放数据不能证明现实拍摄连续。

实际构造两秒的合成 MP4 与无损 ALAC 音轨，在接缝和两侧放入脉冲。整片 3 峰、独立两段 2 峰、核对原片后 3 峰，全局时间和帧号一致。只改一个采样点、改画面、改顺序、跨用途、隐式授权、撤回原片或分段均拒绝。24 组自然声音对照只验证分割、映射和计数，未将独立 WAV 冒充项目内封装轨道。

## 复验与来源

使用已有隔离环境、校验过的[模型](video_trial.py)、[街景分段](street_trial.json)、[公开语料](IMPACTS.md)及对应历史对照记录。公开样本由 `studio_trial.roles()` 和 `impact_trial.config()` 指定，无下载步骤。OpenCV 4.13.0，PyAV 19.1.0，SciPy 1.18.1。复验需原环境的本地依赖。历史记录仅作原片峰值位置复核。

```sh
python -B -m project_lab.studio_trial "$CLIPS" "$MODELS" "$ANSWERS"
python -B -m project_lab.motion_controls "$CLIPS" "$PARTS"
python -B -m project_lab.motion_spans "$CLIPS" "$PARTS"
python -B -m project_lab.peak_boundaries "$PERCEPTION"
```

七批 Linux 测试日志经 Cognitive OS CPU 队列核对，每批在首个任务后中断再接续，完成后复读。177 次通过，其中 5 项加强撤回检查后重跑。去重为 172 项通过、0 失败、0 跳过。完整模块名见汇总的 `tests.groups`，按包名运行 `python -B -m unittest -v project_lab.test_pulse_origin` 等。未运行全仓 CI、托管 Windows 或家庭 GPU。未改变核心、默认识别规则或线上版本。

- Google DeepMind [Perception Test](https://github.com/google-deepmind/perception_test)，Copyright 2022 DeepMind Technologies Limited，验证集按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 复用。抽帧、缩放、生成测试数组、切分采样并汇总。未分发原片。
- Miles Brothers，[A Trip Down Market Street Before the Fire](https://archive.org/details/TripDown1905)，1906，Prelinger Archives 公开领域标记，沿用已核验版本。
