# 新误判来自哪里，长片能看到哪一步

2026-12-27 · 主试验代码 `08584db` · [完整需求核对](REQUIREMENTS.md) · [汇总证据](SOURCE-CHECK.json)

## 教学示例回归

材料来自 [Perception Test](https://github.com/google-deepmind/perception_test) 验证集，Copyright 2022 DeepMind Technologies Limited，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。复用已授权并校验摘要的 132 份公开特征，含 30 个教学来源、10 个反例与 92 个既往测评目标。没有新增图像编码，也没有用测评视频教学。

沿用[上次对照](TEACHING-TRIAL.md)。原有 22 个来源，新增厨房 4 个、居室 4 个。分别复算原组、扩充组、只加其中一类的两组，以及从扩充组逐个移除一份新样例的八组。先封存判断，再对照标注。独立矩阵复算核对了四种复核规则下的 4,416 个判断对应的汇总，共 144 个计数。仅供事后诊断，不能当作独立泛化测验。

| 规则 | 原 22 个 | 扩充至 30 个 | 扩充结果另要求两个单类增补组同意 |
|---|---|---|---|
| 普通 | 15 / 13 / 64 | 21 / 6 / 65 | 12 / 4 / 76 |
| 严格 | 9 / 6 / 77 | 10 / 6 / 76 | 7 / 3 / 82 |

- 每格依次为正确、错误、暂缓。各批抽样分布不同。普通规则新增的 1 个错误、严格规则新增的 3 个错误都把居室判断成厨房。两种规则的错例可能重叠。
- 只增加厨房来源仍有上述错误，只增加居室来源时这些错误没有出现。逐个移除新样例时，有一份厨房示例移除后使普通规则的新增错误转为暂缓。严格规则新增错误中两条在全部单独移除对照下仍然存在。不能据此认定该厨房示例本身标错。
- 严格规则的三条新错误中，之前两条因逐帧对示例敏感而暂缓，一条因汇总判断对示例敏感而暂缓。两类增补分别复核能减少部分错误，也会挡下普通规则的 9 个正确回答。因此这项检查只供诊断，没有启用为默认策略。

## 连续公开长片

[Miles Brothers，1906 年，A Trip Down Market Street Before the Fire](https://archive.org/details/TripDown1905)，Prelinger Archives 公开领域标记。固定使用 `TripDown1905_512kb.mp4`，来源和分段 SHA-256 见[清单](street_trial.json)。只检查画面，去除音轨。片目说明车辆驶向轮渡大楼后调头，没有逐帧的距离标注。

原片为 320 × 240，24,959 帧，精确帧周期 100/2997 秒，约 832.8 秒。先用未切分的文件产生逐帧参考，分 10 个关键帧片段，无重编码。照原有像素限制分两次分别检验 12,444 和 12,515 帧。两组临时项目的 YUV420P 内容、顺序和显示时钟全部匹配。接缝处重复时间、摘要错位、缺帧分别被拒绝。未提高原项目单文件、解码或单次播放限制。

在完整时间轴上等时分成十组，每组取五个时点。四条固定英文描述见[测评代码](street_trial.py)，分别描述有钟楼的街景、普通街景、空地、室内。取同一编码器内部的平均余弦相似度。场景检查至少八组偏向街景。方向检查要求最后两组的钟楼相对普通街景的平均分差高于最初两组。

| 本地 Linux CPU 模型 | 偏向街景 | 后段分差减前段分差 | 方向检查 |
|---|---:|---:|---|
| CLIP ViT-B/32 | 10/10 | +0.0126035 | 通过 |
| SigLIP 2 | 10/10 | −0.0012730 | 未通过 |

两套模型均先编码 10 个时点，重新启动后各补 40 个。再用空模型目录复跑，新增编码为零。反转分数顺序时差值变号。四选项里判为街景不代表识别出具体地点。方向是粗略代理指标，不能证明车辆运动方向、地标身份或事件因果。下一步应按独立时间标注区分接近、到达和调头，增加其他街景与反向片段，保留本次失败结果。

## 复算与限制

在仓库根目录，使用现有 Linux 公开试验依赖和固定模型。`SOURCE` 为上述公开原片，`ROOT` 是独立空目录，`MODELS` 含两套权重。`CLIPS` 仅放 [selection()](lesson_sensitivity.py) 返回的公开文件，以原公开编号加 `.mp4` 命名。`ANSWERS` 是官方 `mc_question_valid_annotations.json`。首次运行以下流程会本地构建缺失特征。已有特征可在核对来源、版本、授权与撤回状态后复用。工作目录须由单一可信所有者保管。

```sh
set -e
mkdir "$ROOT/parts" "$ROOT/cache" "$ROOT/features"
ffmpeg -nostdin -v error -n -protocol_whitelist file -threads 2 -i "$SOURCE" -map 0:v:0 -an -sn -dn -fps_mode passthrough -pix_fmt yuv420p -f framehash -hash sha256 "$ROOT/raw.frames"
python -B -m project_lab.street_reference "$SOURCE" "$ROOT/raw.frames"
ffmpeg -nostdin -v error -n -protocol_whitelist file -i "$SOURCE" -map 0:v:0 -an -sn -dn -c:v copy -f segment -segment_format mp4 -segment_format_options video_track_timescale=2997 -segment_times 83,166,249,332,415,498,581,664,747 -reset_timestamps 1 "$ROOT/parts/p%02d.mp4"
for n in 0 1; do python -B -m project_lab.street_trial verify "$ROOT/parts" "$n"; done
for tag in openclip32 siglip; do python -B -m project_lab.street_trial measure "$ROOT/parts" "$MODELS" "$ROOT/cache" "$tag"; done
python -B -m project_lab.lesson_sensitivity measure "$ROOT/features" "$CLIPS" "$MODELS"
python -B -m project_lab.lesson_sensitivity predict "$ROOT/features" > "$ROOT/seal.json"
seal=$(python -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["seal"])' "$ROOT/seal.json")
python -B -m project_lab.lesson_sensitivity score "$ROOT/features" "$ANSWERS" --seal "$seal"
python -B -m unittest -v project_lab.test_source_evidence project_lab.test_street_reference project_lab.test_scene_holdout project_lab.test_teaching_trial project_lab.test_reel project_lab.test_reel_coverage
python -B -m unittest -v compute_lab.test_p5 compute_lab.test_independent compute_lab.test_iteration compute_lab.test_dispatch
```

实测 FFmpeg 7.1.5，不同封装版本可能产生不同的片段字节，摘要不符时停止。独立矩阵与额外负面对照是临时验收，仓库留汇总。Linux CPU 视听 42 项、算力 49 项通过，无跳过。前 41 项视听与 49 项算力日志交给 Cognitive OS 做分类、核对和断点接续，逐帧参考验证另测 1 项。本批未跑全库、托管 Windows 或家庭 GPU，未发起远程推理。
