# 在增补示例前检查退步，区分视频时钟与视角变化

2026-12-27 · Personal Codex · 基线 `f79a821` · [代码 e6e923b](https://github.com/chenzihuan67/cognitive-os/commit/e6e923bc1ae17e16229158051449f5bcbd1c9572) · [汇总证据](MOTION-LESSONS.json)

## 可以在独立项目里预演教学了

在所有者的临时项目中，`Project.preview_scene_lessons` 会把已校对的检测集单独留出，用已有示例、增补后的示例分别回答相同问题。报告包含答对、答错、暂缓的总数，以及丢失正确答案、获得正确答案、新增错误、不再回答错误的题目序号。新增错误或丢失正确答案都会标记退步。即使总分提高，也保留具体发生退步的序号。错误转成暂缓仍然没有答对。

```python
result = project.preview_scene_lessons(
    "public", first_profile, second_profile, examples, additions, cases,
    allow_full_decode=True, strict_frames=True, expires=deadline,
)
```

- 仅限单一可信所有者在隔离目录对公开或合成视频试用。参数中的三个列表均由所有者分别选择，每条为 `[素材键, 首单元, 首修订号, 尾单元, 尾修订号]`。序号从零开始。测试样本保留传入顺序，不能兼任示例。基线每类至少两个来源，增补限已有类别，合计最多 32 个来源。检测集至多 32 个，必须覆盖基线每个类别。未知类别单列。
- 两个本地编码器须事先建好索引。预览不调用模型，不保存新标签，不改变教学授权。授权读取的每份原片只打开一次以复核所选画面。只有片段权限时不能用此接口，默认拒绝解码。已有片段统计路径没有变化。
- `deadline` 为到期的 Unix 秒。可以传 `cancel` 无参数回调，在各素材读取和解码之间及返回前检查。已在执行的一次解码不会被强行杀掉。重放时加上 `expected_binding=result["binding"]`。项目、索引代次、资料用途、示例分组、测试顺序、严格模式和到期时间均参与核对。预览不返回标签文本或原片。无法使已导出的报告消失。

## 新的 12 对公开样本

来源为 Google DeepMind [Perception Test](https://github.com/google-deepmind/perception_test) 验证集，Copyright 2022 DeepMind Technologies Limited，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 复用。经过抽帧、转换及特征计算。只记录[编号及摘要](source_holdout.json)和汇总，不上传视频。

排除已知的 308 个旧编号和归档中同体积同 CRC 的候选，过滤不可用的时钟及体积。按厨房文件从小到大选取，再匹配大小最接近的未用居室样本。并列按 `street-12-20261227/` 加编号的 SHA-256 排序。匹配时用类别，随后预测过程不读答案。下载 24 个指定公开区间，共 127,118,678 字节，无替补。与已有 40 个示例及对照交叉核验摘要。两个编码器各处理每片五个时点，共新增 240 次图像编码。封存预测后再载入原标注评分，未将这 24 段用于教学。

| 规则 | 原 22 个示例 | 增至 30 个 | 增补后再要求两种单类增补也同意 |
|---|---|---|---|
| 普通 | 5 / 2 / 17 | 8 / 3 / 13 | 5 / 2 / 17 |
| 严格 | 3 / 2 / 19 | 3 / 1 / 20 | 1 / 1 / 22 |

每格依次为答对、答错、暂缓。普通规则多答对的 3 段均为厨房，新错的一段仍将居室判为厨房。严格规则少错的一段转为暂缓，同时一段答对转暂缓、另一段暂缓转答对。两类增补分别核对会漏掉原本能答对的题目。保留现有默认值。与前次 92 段回归及 60 题测评不合并。

对照预览使用上述特征另加两个原先已经测过的其他类别样本，才满足四类全覆盖。旧特征因版本不符被拒绝，使用原始公开片重新编码。普通和严格两组都触发退步提示。单独复算 24 段时与上表对应计数一致。这是特征层对照，额外两段不计入新样本。

## 临时项目的组合验收

另在一次性目录里跑了所有者接口。输入是已有四类基准中按摘要升序选出的居室和厨房各两份、上轮新增教学摘要最小的一份、本轮第一对检测视频。具体编号见汇总的 `project.sources`。用 `perception_trial.select` 固定五个展示时点，缩放至 224 × 224，按 1 帧每秒输出仅含画面的衍生短片。每段首尾写入一次已有标注，不开长期教学。依次用两个现成离线模型各索引 35 帧，预览普通与严格规则，退役并重建第一索引，再备份、迁移恢复、重建两个索引、撤回增补视频。

同一请求在原授权内可复算。重建和恢复后旧请求都被拒绝，恢复后新请求的结果一致，撤回后旧项目对象不可再用。两种规则的两个检查样本全部暂缓，没有回答正确率结论。临时目录已清理。以上是实际项目路径的开发验收，和 24 段原片的效果评分分开计算。

## 832.8 秒长片中能观察到什么

沿用 [Miles Brothers 的公开领域影片与校验清单](SOURCE-CHECK.md)。从未切分源文件的第一帧开始按零编号。此前确认的是所有帧和显示时刻一致。查看原版最后部分后，先标记切到站前与切回街景的第 24,107 和 24,344 帧，再计算匹配。中间缺少连续转弯的证据，不能据此复原调头轨迹。

- 在第 24,074 至 24,359 帧检查 285 个相邻间隔。两个标记均被两种方法准确命中。亮度差另外提示 1 处，光流另外提示 5 处。第 24,234 帧可见同一背景下车辆位置突然改变。额外提示不等同于视角切换，不自动据此切片。
- 固定 10 段各 8 秒的接近阶段，起点为第 480、520、560、600、640、680、720、745、768 和 792 秒。正放、反放、重复首帧分别检查。反放和静止是构造的对照。同一部影片的片段不能当成十个独立场景。
- 复用 OpenCV 的[角点和双向光流](https://docs.opencv.org/4.x/d4/dee/tutorial_optical_flow.html)。取画面上部特征间距的稳健变化，至少有四个可比较间隔才判断。确认的是图像扩张或收缩，相机变焦也可造成类似结果。不能单凭这个信号识别人、判断真实距离或事件起因。

| 方法 | 正放判断扩大 | 反放判断缩小 | 静止保留判断 |
|---|---|---|---|
| 上部特征间距 | 9/10 | 9/10 | 10/10 |
| 既有边缘仿射拟合 | 1/10 | 2/10 | 10/10 |
| CLIP 钟楼文本相对分数，首尾 | 3/10 | 3/10 | 10/10 |
| SigLIP 2 同一文本对，首尾 | 3/10 | 3/10 | 10/10 |
| CLIP 同样九个时点 | 5/10 | 5/10 | 10/10 |
| SigLIP 2 同样九个时点 | 2/10 | 2/10 | 10/10 |

九点文本与既有边缘方法是查看首轮结果后追加的对照。两模型的反放分数由同组图像反序计算，静止由相同输入的差为零得到。首轮和九点复核的首尾判断完全一致。上部跟踪正放和反放各有一次证据不足。以上结果只供诊断，未替换默认算法。下一轮宜选择另一来源、包含已知变焦或横移的连续场景，先固定标注再评分。

## 项目回归

在隔离 Linux 环境用 Cognitive OS 的 CPU 队列执行项目实验室四批测试，逐次接续并复查此前回执。共 500 项，其中 499 项通过、1 项跳过、0 失败。队列使用系统默认搜索路径，找不到用户环境的 Node。另用现有 Node v24.22.3 单独补跑了这一项，通过。原始队列的跳过数保留。不是全仓回归或家庭 GPU 结果。

独立补测命令为 `python -B -m unittest -v project_lab.test_origins.Origins.test_portable_group_and_incomplete_transition`。

## 复现与接续

在隔离的 Linux 测试目录中使用已有离线模型与公开素材。代码不自动下载模型或素材。项目预览不依赖 OpenCV。运动实验独立使用 opencv-python-headless 4.13.0.92，OpenCV 使用 Apache 2.0 许可证，轮包所含组件另见其第三方声明。

- `PARTS` 为[上轮复现方法](SOURCE-CHECK.md)生成并核对的十个公开片段，`MODELS` 含原先两套校验通过的 ONNX 权重。工作目录由单一可信所有者保管。
- `CLIPS` 放置 [plan()](source_holdout.py) 返回的 24 个新目标和 40 个旧示例及对照，按公开编号加 `.mp4` 命名。`ANSWERS` 为官方 `mc_question_valid_annotations.json`。已有 40 份旧特征时也可以直接将第二个 `features` 参数指向原工作目录，如本次实测。必须先检查资料有效、未撤回并校验原始文件。离线缓存不提供访问控制。
- 实测基于 Linux，本实验未触发 Windows 任务。复现需要加入独立的 PyAV、NumPy、Pillow、ONNX 和 OpenCV 环境。下面的 `ROOT` 应是仓库外独立空目录，使用项目根目录作为当前目录。最后一条回归命令也可每次附加 `--limit 1` 运行一组，未完成时退出码为 2，使用同一目录接续。

```sh
set -e
mkdir "$ROOT/grid" "$ROOT/features" "$ROOT/cpu"
python -B -m project_lab.street_motion "$PARTS" "$MODELS" "$ROOT/grid"
python -B -m project_lab.source_holdout measure "$ROOT/features" "$CLIPS" "$MODELS"
python -B -m project_lab.source_holdout predict "$ROOT/features" "$ROOT/features" > "$ROOT/seal.json"
seal=$(python -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["seal"])' "$ROOT/seal.json")
python -B -m project_lab.source_holdout score "$ROOT/features" "$ROOT/features" "$ANSWERS" --seal "$seal"
python -B -m unittest -v project_lab.test_lesson_preview project_lab.test_motion_holdout
python -B -m project_lab.regression "$ROOT/cpu"
```

这批仅变更个人实验分支的 `project_lab/`。未接入日常工作室，未申请操作家庭设备，未改核心、长期记忆、主分支、稳定版或 CI。
