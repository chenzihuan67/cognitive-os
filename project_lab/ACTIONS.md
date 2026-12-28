# 同一段录像里，模型能区分两个动作吗

**本地审阅工具。** 只对指定的一段公开测试视频比较两个事先写明的选项。返回各条件下的排序、对应的画面时钟、可选的声音证据。模型没有教学生效权，任何分数都不会增加来源票数。窗口由调用者提供。程序没有自主发现整部影片里的动作，也不能根据画面确认意图、身份或谁发出了声音。

## 新结果和仍未证明的能力

[视觉比较冻结版本](https://github.com/chenzihuan67/cognitive-os/commit/2577d4c81cf3040698c7de94e28dff3dde13beb5)从已有 94 条公共材料中选出 21 条有配对动作的原片。每类取不与另一类重叠、至少有 8 帧、最长的区间，同长时选更早的一个。只向模型传帧与两个固定选项。选样已经看过动作标注，不能代表未知分布。每片一正一反，这样两次总猜同一标签也能答对一半，却不能在同一片上两题都答对。

- video_2611 解码出 430 帧，标注为 429 帧。两题都不计分。其余 20 片 40 题中有一题因全局变化不足而保留，计入分母，未强制预测。
- FFprobe 独立核对全部 10,192 帧的时间戳和显示时长。三套模型各自的 320 个采样位置和 40 个正中位置均吻合。Cognitive OS Studio 用单独临时实例在本地 CPU 重算各条件的命中和配对数，结果一致，重算没有调用模型。公开数据见[试验记录](ACTIONS-REPORT.json)。
- 三种编码器另经同一个项目命令处理移动方块与音频脉冲组成的合成视频，均从二十个显示帧选八帧，完成三组打分，YAMNet 将一个短促音定位到原来的显示帧区间。没有确认动作、写入或保留实例。

| 视觉编码器 | 正序答对 | 中间帧答对 | 倒序仍按原题答对 | 正序两题都对 | 优于 / 相同 / 差于中间帧的片数 |
|---|---:|---:|---:|---:|---:|
| X-CLIP | 23/40 | 22/40 | 23/40 | 4/20 | 2 / 17 / 1 |
| CLIP 图像均值 | 23/40 | 24/40 | 23/40 | 3/20 | 1 / 17 / 2 |
| SigLIP 2 图像均值 | 21/40 | 21/40 | 21/40 | 2/20 | 1 / 18 / 1 |

**不把 X-CLIP 设为默认判断器。** 39 次参与比较的片段中，倒放没有翻转一次首选。开关 14 题只对 7 题，拍手和敲击 16 题对 11 题，真假拍手 10 题对 5 题。符合 `inspect` 的唯一一题还选错了。分数变化不足以证明理解了方向。video_9722 的一个 16 帧窗口被判为变化不足，缩至 32×32 后最大相邻帧平均差 0.59，六乘六分区中最强区域达 4.44。这是局部变化可能被整体平均稀释的反例。未在这组题上改阈值重算。

[声画对照](https://github.com/chenzihuan67/cognitive-os/commit/15b52bcd8e5ea46cf947e435add7b255ba46cc75)只使用已进入前次声音正式测量的 10 条时钟吻合的配对原片。沿用 0.1 阈值。每个窗口另取向后两秒、末尾不够时向前两秒的等长片段。仍用原窗口动作做参照。错位之后视频里其他动作也可能真实发出声音。

| 对照 | 指向拍手的窗口 | 其中真拍手 | 其中其他动作 | X-CLIP 和声音都指向拍手时正确 |
|---|---:|---:|---:|---:|
| 原时钟 | 6/20 | 5/10 | 1/10 | 5/5 |
| 错开两秒 | 4/20 | 1/10 | 3/10 | 1/4 |

共同支持只覆盖 5 个窗口，另有一个声画冲突。模型没有确定声音来自哪个人，不能只报告 5/5 或用静音推断假动作。运行时间含加载、三个条件和并发争用，不作速度排名。本次是真实 Linux CPU 推理，未重测家庭 3090，没有商业调用或订阅节省证据。

## 从项目调用

在专用的 Linux 进程中，用项目所有者刚核对的版本和一份活动视频。时间单位为毫秒，包含起点、不包含终点。以下三行展示各自独立的选项。只运行需要的那一行即可。

```sh
python -B -m project_lab "$ROOT" --expected "$HEAD" action "$ITEM" 1000 3000 direction --xclip "$XCLIP"
python -B -m project_lab "$ROOT" --expected "$HEAD" action "$ITEM" 1000 3000 contact --openclip32 "$MODELS/openclip32" --peaks
python -B -m project_lab "$ROOT" --expected "$HEAD" action "$ITEM" 1000 3000 impact --siglip "$MODELS/siglip" --yamnet "$YAMNET"
```

| 选择 | 第 0 项 | 第 1 项 |
|---|---|---|
| direction | 打开 | 关闭 |
| impact | 拍手 | 用物体敲击 |
| contact | 拍手 | 假装拍手 |

先解码并核对整个时钟。按八个等长时间区间的中心选实际显示帧，另取窗口正中时刻显示的帧。起始时间、方向、帧长或连续性不明确时拒绝。若八个位置选不出八帧，或画面过于单一、变化不足，保留原因和时间，不启动视觉模型。视频边界与[原解码器](../media_lab/decode.py)一致。取消、暂停、迁移或修改使旧版本失效后，调用者不能直接沿用旧结果。

- `forward` 按原时序，`static` 将正中画面重复八次，`reverse` 将八帧倒序。三者使用同一对英文描述。分数只能在本条件下比较两个选项，不能跨模型当作概率。平分不选。
- `inspect` 表示原时序与静帧的首选不同，开关题还要求倒放改变首选。真实拍手倒放仍可能像拍手，因此另两类题不要求翻转。此信号用于选片复核，不能当作动作已确认的证明。其他原因也保留原始排序，`verified` 和 `committed` 始终为假。
- 后两组可选同一文件的音轨。默认不分析声音。`--peaks` 只查突发声。`--yamnet` 只在有峰时给出[拍手声提示](IMPACTS.md)。以每秒 16,000 个采样点计算，窗口两端均向上取整，先裁切再查峰。边缘的分类窗口以零补齐。每个峰按有理数时间关联原始显示帧。无音轨、窗口不全、静音和未达到阈值都不构成反证。多音轨或歧义时钟仍拒绝。
- `sound_relation` 区分声画共同指向拍手、声画冲突、只有声音提示、没有支持。局部拍手声不能排除画外音。项目命令没有第二个音频文件入口。

## 复用和取舍

- [X-CLIP 论文](https://arxiv.org/abs/2208.02816)、[官方实现](https://github.com/microsoft/VideoX/tree/40f6d177e0a057a50ac69ac1de6b5938fd268601/X-CLIP)、[模型卡](https://huggingface.co/microsoft/xclip-base-patch32/tree/a2e27a78a2b5d802e894b8a1ef14f3a8ce490963)、[帧采样讨论](https://huggingface.co/microsoft/xclip-base-patch32/discussions/1)。模型卡声明 MIT。此处使用现有 Transformers 的 XCLIPModel，采用原仓库单视角验证中的短边 256、中心裁 224、ImageNet 归一化。选帧以实际显示时长为准，预处理实现和多裁切设置与原论文有区别。没有复现 Kinetics 排行榜。
- [本地清单](xclip.json) 只允许指定四个文件。核对大小和 SHA-256 后从同一份内存字节加载 Safetensors。旧权重中的两项位置序列须与运行库生成的张量类型、形状、数值一致。其他 591 项严格加载。对不同长度的文本使用批量分词和注意力掩码。无远程代码、pickle 或 torch.load。参考 [Transformers 安全建议](https://github.com/huggingface/transformers/blob/main/SECURITY.md) 和 [PyTorch 公告](https://github.com/pytorch/pytorch/security/advisories)。
- 直接复用[两套图像模型](../media_lab/vision.py)。图文归一化后平均八帧的余弦相似度，包含重复帧只算一次的局部缓存。这个基线在数学上不使用顺序，倒放后的分数必须一致。新实现只需在可信代码中提供 `identity` 和 `score(八张RGB图, 两个提示)`。CLI 无动态插件路径。模型缓存不进入项目，没有新数据库表。
- [TempCompass](https://arxiv.org/abs/2403.00476)、[TemporalBench](https://arxiv.org/abs/2410.10818) 和 [Winoground](https://arxiv.org/abs/2204.03162) 启发了同场景对照和成组评分。没有复制其题库或引用其得分。声音错位对照参考[多感官场景分析](https://arxiv.org/abs/1804.03641)和[声画事件定位](https://arxiv.org/abs/1803.08842)。只复用本项目已有的 SciPy 和 YAMNet。

## 复现条件

1. 专用 Linux x86-64 CPython 3.12 环境。网络准备与推理解耦。X-CLIP 用 [44 个 CPU 依赖](requirements-xclip-linux.txt)，两种图像模型沿用[现有试验](TRANSFER.md)，声音另需[信号处理](requirements-signal.txt)和[音频分类](requirements-yamnet-linux.txt)。只装二进制包，按哈希核对。模型目录由本机所有者预置，与清单同名且无链接。没有在仓库中分发它们。
2. 开发环境复用了已有包。单独验证列出的版本并在合成联测时换用 setuptools 84.2.1。初始离线环境是 78.1.0。清单基于索引摘要，未重新下载安装所有包。Pillow 13.0.0 仍有 [ImageMath 公告](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)。本路径不使用该运算。Linux CLI 复用系统的 seccomp 过滤，不能替代文件隔离。限已知公开材料，未批准导入私人或不受信任的内容。
3. 选自 [Perception Test](https://github.com/google-deepmind/perception_test) 验证集，Copyright 2022 DeepMind Technologies Limited，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。对公开索引做筛选、时间换算和统计，不分发原片。固定的外部 WAV 只在研究入口接受。已有资料可离线检查。需要补齐时单独使用 `project_lab.action_samples "$DATA" --fetch-public`，只取缺失的公开样本和索引文件。样本目录使用绝对路径。
4. 下方示例中 `VT` 指向原有 ONNX 环境，`XT` 指向单独的 X-CLIP 环境，`AT` 指向含 YAMNet 的环境。各预测入口均可恢复。视觉可加 `--limit 1` 检查中断。变更输入、脚本或依赖要更换空输出目录。评分快照只供本地审计，摘要校验不能验证文件来自哪台机器。

```sh
OUT="$DATA/actions"
mkdir -p "$OUT"
"$VT" -B -m project_lab.action_samples "$DATA"
"$VT" -B -m project_lab.action_plan "$DATA" | cmp - project_lab/actions.json
for T in openclip32 siglip
do
  "$VT" -B -m project_lab.action_trial "$DATA" "$OUT" "$T" "$MODELS/$T"
  "$VT" -B -m project_lab.action_score "$DATA" "$OUT" "$T" > "$OUT/grade-$T.json"
done
"$XT" -B -m project_lab.action_trial "$DATA" "$OUT" xclip "$XCLIP"
"$XT" -B -m project_lab.action_score "$DATA" "$OUT" xclip > "$OUT/grade-xclip.json"
"$AT" -B -m project_lab.action_sound_trial "$DATA" "$OUT" --weights "$YAMNET"
"$AT" -B -m project_lab.action_sound_trial "$DATA" "$OUT" > "$OUT/grade-sound.json"
"$VT" -B -m project_lab.action_audit "$DATA" "$OUT"
```

独立合成联测可使用 `python -B -m project_lab.action_smoke xclip "$XCLIP" "$YAMNET"`。在同一专用进程同时提供视觉和音频所需依赖。更换模型时用对应名称和目录。卸载只需停止命令，移除独立环境、实验缓存和可选的实验模块，不需要更改核心记忆。

## 回归和中断记录

较早三次提交的公共资格检查分别见 [视觉入口](https://github.com/chenzihuan67/cognitive-os/actions/runs/52026940816)、[同片声音](https://github.com/chenzihuan67/cognitive-os/actions/runs/52027520632) 和 [汇总复算](https://github.com/chenzihuan67/cognitive-os/actions/runs/52028151124)。CI 不下载 X-CLIP 或调用商业模型。

[最终分批回归](https://github.com/chenzihuan67/cognitive-os/actions/runs/52028873856) 在 Windows Server 2022 与 Ubuntu 24.04 各执行视听 113 项、项目 156 项。主机隔离用的是既有合成材料和小型模型。开发机曾在并行推理时遇到整批测试超过 180 秒，未计作成功。[分组恢复](README.md#开发回归和恢复)第一次完成 45 项，第二次复用首组并完成其余三组，第三次未重复执行。合计 155 通过、1 项因最小路径没有 Node 跳过。此项随后在本地单独执行通过，两个 CI 环境也通过了该项。
