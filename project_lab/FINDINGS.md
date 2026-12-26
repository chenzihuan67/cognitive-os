# 项目级可替换性、视频顺序和学习验证

[接口和边界](README.md) · [结构化测试结果](EVIDENCE.json) · [前一轮 30 场景、60 题](../media_lab/VAULT.md)

以下使用公开或合成的素材，没有调用家庭电脑。实验未投入日常使用。校准集只含两个运动主题，重复变换素材不能当成独立样本。下列顺序指各段最接近哪一个查询，不能证明模型理解了正在发生的动作。

## 画面顺序

先做[四秒段对照](order_trial.py)。每个模型在七个组合上扫描相同的 576 帧。有六处跨类剪接，分别落在第 4 秒或第 8 秒。固定阈值的变化检测找到了这六处。在同类重复片段和灰屏里没有新增切点。单帧闪变、旋转、变帧间隔、丢帧和切点撤回用[独立测试](test_changes.py)验证。两种模型用英文词查询时，CLIP 正确给出四个含两类对象的片段顺序，SigLIP 2 在倒序时没有结果。两个模型的中文检索都没达到连续段的条件。

[三秒段对照](reference_trial.py)将原片 1.5 至 4.5 秒区段取作目标，参考图改用影片开头或独立摄影作品。两种模型各建一次包含 85 个向量的索引，复用于同一组文字和图片对照。没有针对单个模型改变判定阈值。

| 三秒段查询 | SigLIP 2 正序、倒序、重复、插空 | CLIP 正序、倒序、重复、插空 | 两者各自拒绝单类或空白对照 |
|---|---:|---:|---:|
| 英文检索 | 2/4 | 4/4 | 5/5 |
| 中文检索 | 0/4 | 0/4 | 5/5 |
| 同片开头两张带标签的画面 | 4/4 | 4/4 | 5/5 |
| 两张独立拍摄的参考照片 | 0/4 | 4/4 | 5/5 |

最初两个模型都将射箭中间的灰屏视为网球。若只比较两个向量，空白也可能出现较大的相对分差。现在用 Pillow [getextrema](https://pillow.readthedocs.io/en/stable/reference/Image.html#PIL.Image.Image.getextrema) 检测近乎常量的画面，保留时间戳并切断示例匹配。修复前的观察单列在证据中。对照包括相同目标中间插空、灰屏夹住网球、连续灰屏以及同类重复。尚无证据说明这个条件能剔除有纹理但无关的画面。低对比度的有效画面也可能被漏掉。

另一项[整片排名](model_trial.py)中，两种模型对两个中文词和两个英文词分别命中 4/4 与 3/4。完整排名与片中分段的结果不同，整体替换模型前需要逐项比较。两个模型都复用中断前的 2 个向量，在总数 19 时暂停射箭条目，保留网球 8 个，恢复时重建 11 个。重建前不允许将不完整索引当作完整排名。

## 学习及撤回

[九步试验](learning_trial.py)采用先预测再揭示脚本答案的顺序，包含迁移、另一用途的同名词、引文、重复词、原名和现名、当前反例。初次 3 条建议中有 2 条正确，错误项把历史说明中的旧站名也改成了新站名。加入同句两种写法并存时不建议的规则后，在相同材料上给了 2 条正确建议。第 9 条因前一条反例仍在而保持沉默，即使该条实际需要改动。这是精度与覆盖率的取舍。没有自动改写，也没有证明新领域的准确率。

为防止上下文过度计票，比较前后文时用 Unicode NFKC、大小写折叠及空白消除。原文和实际替换仍要求逐字匹配。同形异义、未标记引用、来自同一记录的不同剪辑及近重复仍可能误导系统。专门测试了技术名称中的数字、下划线、嵌套片段、不同全角写法和中英混排。项目内的校对记录可产生建议，用户单独确认的结果是独立校对，撤回早先来源不会抹掉它。

[预览](impact.py)基于当前授权的副本，复用实际校对与建议规则。模拟时不写入持久记录。即便内容不变，支持来源的修订变化也会报告。测试覆盖 27 条受影响记录超过展示上限、预览期间撤回、两条规则同时命中同一单元、移除与恢复反例导致的授权变化。并非每种可能的词条都会自动枚举，只分析同句规则和明确请求的一个词条。

## 实现选择与已有成果

- 复用仓库的 [Library](../media_lab/library.py)、[便携清单](../media_lab/portable.py)、[视觉检索](../media_lab/vision.py)、[示例校验](../media_lab/lessons.py)和 [CPU 测试调度与日志摘要](../media_lab/audit.py)。[SQLite 多库提交](https://www.sqlite.org/lang_attach.html)需要磁盘主库和非 WAL 日志模式。只接受同卷回滚日志和完整同步。故障测试在切换中途真实退出子进程，也覆盖并发撤回和暂停资料损坏。
- 时序按 [W3C Media Fragments](https://www.w3.org/TR/media-frags/) 的半开区间保留有理时间。直接使用现有 PyAV 中的 [FFmpeg scdet](https://ffmpeg.org/ffmpeg-filters.html#scdet)。查看[过滤器实现](https://github.com/FFmpeg/FFmpeg/blob/master/libavfilter/vf_scdet.c)后分别保留场景分数和相邻帧平均绝对差，避免忽略等强度连续闪变。变化候选不会自动成为动作标签。
- [TempCompass](https://arxiv.org/abs/2403.00476) 的反事实片段、[QVHighlights](https://arxiv.org/abs/2107.09609) 的时段定位、[Sentence Transformers](https://www.sbert.net/examples/sentence_transformer/applications/image-search/README.html) 的图图相似度、[Tip-Adapter](https://arxiv.org/abs/2207.09519) 和[原型网络](https://arxiv.org/abs/1703.05175)用于选择对照。仅复用已有向量和显式参考样本，没有复制其训练代码或复现论文指标。
- [River](https://riverml.xyz/latest/api/evaluate/progressive-val-score/) 用于确定先测后学的顺序。[Snorkel](https://snorkel.readthedocs.io/en/master/packages/_autosummary/labeling/snorkel.labeling.LFAnalysis.html) 提供覆盖、冲突及重叠的分析思路。这里只统计两类建议，不训练新的标签模型。没有引入这些项目的运行时依赖。
- 复用原有固定依赖。第三方源码、权重和测试媒体均未打包。更换二进制构建或再分发前需要重新核对对应授权和编解码器配置。

## 复现公开试验

在仓库根目录运行。第一组使用带固定视频依赖的独立环境。CPU 回归调用既有 Cognitive OS 队列，将两项日志整理任务分开执行并从断点恢复。核心和 Node 回归使用另一套符合 PDF 固定版本的既有隔离环境。默认环境中的 11 个 PDF 版本不符失败也列入证据。原系统回归覆盖这段时间未修改的目录。

```sh
python -B -m media_lab.audit
python -B -m media_lab.audit --suite project_lab
python -B -m project_lab.learning_trial
python -B -m compute_lab.iterate --group all
```

独立模型试验在 Linux x86-64 离线环境运行，要求既有的系统调用过滤策略加载成功。输入目录包括 [两段公开测试视频](https://huggingface.co/datasets/hf-internal-testing/fixtures_videos/tree/e975b1ee56569c79c512e86560b8dab6812d6739) 和 [固定文件](../media_lab/models.json) 中的 siglip、openclip32 子目录。两个子目录内均按文件名平铺。运行时不自动下载。图片目录可省略，省略时只做同片示例对照。

```sh
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 UCX_VFS_ENABLE=n
python -B -m project_lab.model_trial "$INPUTS"
for model in siglip openclip32
do
  python -B -m project_lab.order_trial "$INPUTS" "$model"
  python -B -m project_lab.reference_trial "$INPUTS" "$model" "$PHOTOS"
done
```

公开照片使用 Commons 页面列出的原件，并以本地文件的 SHA-256 再检查。两张照片均按 [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) 许可提供，只用于本地向量比较。没有在此分发原图或衍生图。

- `arch-other.jpg` 来自 [ArcheryGermanyEarly1980s-2.jpg](https://commons.wikimedia.org/wiki/File:ArcheryGermanyEarly1980s-2.jpg)，RX-Guru 原扫描，Saibo 衍生版本。
- `ten-other.jpg` 来自 [2013 Australian Open - Guillaume Rufin.jpg](https://commons.wikimedia.org/wiki/File:2013_Australian_Open_-_Guillaume_Rufin.jpg)，Brendan Dennis。
