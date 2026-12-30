# Cognitive OS · 多模态资料实验插件

[大清单与旧版兼容性](../project_lab/REVOCATION.md)说明最后一次停教的表示方法。旧版不能读取紧凑导出。新版独立阅读器与资料库仍可脱离项目插件运行。

新增[项目内视听证据、纠错影响和撤回](../project_lab/README.md)。隔离与并行阶段见 [隔离与复测](VAULT.md)、[并行开发调查与实测](PARALLEL.md) 和 [脱敏证据](VAULT.json)。此前记录见 [视频原声与例子学习](CUES.md)、[隔离推理、语音复核与时序缺口](ISOLATION.md) 和 [连续事件与反例](RELIABILITY.md)。早期数据见 [原测评](PILOT-REPORT.md) 和 [交接](HANDOFF.md)。

只供受信的公开测试文件和合成样本使用。请勿导入私人或来源不明的文件。所有目录都由本机操作者选定，不提供网络服务或后台任务。独立目录隔离不了同一系统账户的权限。未接入生产实例。

从仓库根目录运行。以 Python 3.12 Linux x64 或 3.14 Windows x64 的独立环境为例，先安装 requirements-public.txt 中固定摘要的四个二进制包。纯文本、人工更正、撤回与冷读取只需 Python 3.11+ 标准库和支持 FTS5 的 SQLite。

```sh
python -I -B -m pip install --only-binary=:all: --require-hashes --no-deps -r media_lab/requirements-public.txt
python -B -m unittest discover -s media_lab -v
python -B -m media_lab.progressive
python -B -m media_lab /tmp/public-lab init
python -B -m media_lab /tmp/public-lab add /tmp/example.mp4 --subtitles /tmp/example.srt --scope travel
python -B -m media_lab /tmp/public-lab find 出发
python -B -m media_lab /tmp/public-lab after 出发 到达
python -B -m media_lab /tmp/public-lab export /tmp/portable-copy
```

对话或模型不能选库。仅在本机使用受信目录，不接受链接或上级路径。find 返回来源 ID、单元号、修订及原始半开时间区间。时间单位为后两项的比值。correct 使用当前修订号做比较更新，加 --teach 才能给同范围同通道的相同原词提供建议。两个不同来源同意才在 find --suggest 中展示，当前更正冲突即停止建议。withdraw 使相应来源、缓存和支持票失效。导出件是明文独立副本，撤回不会远程擦除。

只复制 portable.py 即可用标准库独立读取。用当前可信来源的 head 作 --expected，与备份一起存放的旧值无法防止整机回滚。恢复到新的空目录时，restore 也要求同一凭据。单个旧凭据无法代表现行授权。不要将该实验用于私人授权。

```sh
python -I -S -B media_lab/portable.py /tmp/portable-copy --expected CURRENT_HEAD --find 出发
python -B -m media_lab /tmp/new-lab restore /tmp/portable-copy --expected CURRENT_HEAD
```

关闭实验和删除代码目录即可卸载插件。自行保存的公开样本、测试库或导出件独立存在，卸载过程不触碰它们。生成描述需显式选择本地适配器。没有自动联网下载模型、自动替换、训练和对核心记忆写入。

## 使用与边界

**阶段**　当前只面向公开、受信的短片和合成资料。尚未完成私人视频准入。普通插件进程仍以调用者身份运行。禁止在通用 MCP 或外部智能体中暴露这些入口。实验未注册生产服务，也不会扫描目录、改动已有模型或自动下载权重。

**学习**　`correct ITEM UNIT REVISION TEXT --teach` 对当前修订进行显式纠正。默认只影响这条记录。教学标志只允许用来生成可追溯的建议。同库来源按文件摘要去重，语义近重复仍可能被重复计算。当前规则没有推断身份、事实可信度或动机的权限。

例如在同一范围的两份字幕中，分别将“下一站蓝海站”更正为“下一站南海站”，将“蓝海站到了”更正为“南海站到了”。这时 `propose-term 蓝海站` 可以对第三份“明天去蓝海站换车”给出替换建议。要求不同来源、两个不同上下文、同一通道、原词只出现一次且两侧文字不变。发现不同更正、不可解释的上下文改变、反例或支持不足时停止。确认前查询和实际原文不变。采用者自己决定是否继续教学。语义、时间或地理范围变了仍有误用风险。

**恢复和换宿主**　库目录含 SQLite 和库标识。父目录同级的 `库名.head.sqlite3` 单独保存活动状态和最新凭据。两个文件使用回滚日志和同步提交。禁止手工替换库文件、改变日志模式、用网络盘或将凭据当秘密口令。保存时需要同步保存可信授权状态。单独退回目录、缺失凭据或交接后再打开旧库会被拒绝。所有文件与凭据同时回滚、同账户恶意直接读写文件、物理擦除和对离线副本追回均不在保护范围内。

- `handover NEW_ROOT` 完成同卷交接。先在单独目录重建停用的新库，再核对旧版本，用一个 SQLite 多数据库事务切换两个活动标志。中途来源改变，旧库继续有效，目标保持停用。目标未通过时不允许人为打开标志。这个路径不迁移旧向量，需按所选模型重新建索引。
- `export` 产生受控明文副本，包含 evidence.json 和按摘要命名的原件。每个条目有逻辑 ID、范围、提取器标识、原始片段和人工修订链。校验算法为 SHA-256，采用规范化 UTF-8 JSON。原始时间为 [start,end,numerator,denominator]，使用左闭右开区间，秒数等于时间戳乘以后两项之比。OCR 会标明帧和原图区域。视频支持恒定的 90 度整数倍旋转。拒绝非零视频起点、未知时长或不支持的流。图像仍要求正常 EXIF 方向。未验证镜像矩阵。
- `restore` 是给受信操作者做独立副本恢复演练的显式入口，会产生另一套本地状态。日常迁移应使用 handover。历史副本没有自动传播撤权功能。升级到新存储后，必须在新系统中重建最新授权，才能开放。早期无独立凭据的实验目录不自动提权。
- `portable.py` 单独运行只需要 Python 标准库，可在没有原代码与 SQLite 数据库时验证并读取。独立读取器必须由操作者从另一个可信位置提供当前版本，不能证明提供的版本是最新的。不能把摘要当授权。
- 移除应用后库、同级凭据与备份仍独立存在。未授权清除之前不会自动擦除这些资料。

**处理限制**　单个文件 32 MiB，全部原件 160 MiB，128 个来源，120 秒视频，最多 7,200 帧和 12 亿解码像素。超限拒绝，生产环境仍需要系统级资源隔离。初始抽样使用每秒一帧、首尾帧与低分辨率亮度差补帧。当前使用可直接复用的 PyAV 数组计算亮度差，其阈值与研究阶段的 FFmpeg scene 分数不同。屏幕识别和生成描述都是对指定的单个帧执行。字幕与原片的对应关系由操作者提供，时间重叠不能证明语义相同。

### 可选离线能力

所有模型文件必须由操作者预先准备在模型各自的独立目录。models.json 和 caption-models.json 列出实际文件名、长度、版本与摘要。ONNX 文件放在对应目录根下，保留文件名。插件不会执行模型仓库中的程序。即使校验通过也仅可用于受信公开资料，第三方运行库的网络权限仍应由操作系统限制。

| 命令 | 用途 |
|---|---|
| `add MOVIE --subtitles CAPTIONS` | 录入一段明确选择的 MP4/MOV 与 SRT/VTT。也可单独导入图片、纯文本或字幕 |
| `add MOVIE --speech LOCAL_WHISPER_DIR --speech-model tiny` | 模型可选 tiny、base、small。省略型号默认 Tiny。字幕与原声分列。也接受 WAV、FLAC。全静音跳过推理。未通过中文语音精度验收 |
| `review-speech ITEM small SMALL_DIR --expected CURRENT_HEAD` | 对同一公开原件以指定模型重新转写，按时间重叠列出当前有效文本、修订号与候选。省略版本参数时仍校验处理期间版本未变。只读，不自动更正或教学 |
| `index siglip DIR --limit 16` | 按帧写入，可重复执行续跑。另一种已验证名称为 openclip32。索引按模型、维度、精度、处理方式及运行依赖版本分别保存 |
| `rank siglip DIR --query 射箭 --after 出发 --window 6` | 在字幕、语音或 OCR 命中结束后 6 秒内只看同一来源的画面。相似度只用于排序，不自动断言动作 |
| `rank siglip DIR --image QUERY.png` | 用参考照片寻找相似的画面。drop 命令只移除指定适配器的向量缓存 |
| `replay ITEM UNIT NEW.png` | 将原定位置的单帧导出到新的文件供本地核验，导出后不受撤权联动控制 |
| `strip ITEM UNIT NEW.png --radius 3` | 按真正的解码顺序取命中帧和前后邻帧，逐格记录时间。缺口、撤回或资料变化拒绝发布。片头或片尾不足时 complete 为 false，画面只作核验 |
| `ocr ITEM UNIT chi_sim TESSDATA` | 复用 Cognitive OS 原生受限工作进程。需要完整仓库、requirements-ocr-lab.txt 和其固定的三语 traineddata，重复空结果也会复用 |
| `describe ITEM UNIT smol DIR` | 只读地给一帧生成未核实的描述，也支持 florence。结果没有记忆、工具或授权接口 |
| `quote TEXT` | 按有效原词或更正做引用，拒绝越界选择、撤回和陈旧结果 |

研究实测运行环境分别为 Python 3.12、ONNX Runtime 1.32.0、tokenizers 0.23.3、faster-whisper 1.2.1、CTranslate2 4.9.5，以及另一套 CPU PyTorch 2.10.0、torchvision 0.25.0、Transformers 5.27.1、num2words 0.5.14。保持模型环境可独立卸载，不修改基础安装。Windows 单次检查包含基础轮子和 MobileNetV2 实际推理，不含这些大型可选模型。

## 开发回路

`python -B -m media_lab.audit` 通过现有 compute_lab 运行受信的公开测试、统计日志、暂停并恢复任务，再检查结果可重复读取。此命令只给开发者使用。缺少可选媒体依赖或发生跳过时返回非零。它不把模型推理或私人资料交给商业智能体。

公开对照入口分别为 media_lab.compare、media_lab.caption_trial、media_lab.order_trial 和 media_lab.roundtrip，使用 --help 查看路径参数。来源为 [Hugging Face 固定公开夹具](https://huggingface.co/datasets/hf-internal-testing/fixtures_videos/tree/e975b1ee56569c79c512e86560b8dab6812d6739) 的 archery.mp4、tennis.mp4。测试只读取画面，不分发视频。media_lab.assessment 对本地已记录的结果进行离线比较，不自动安装、授权或提升模型。用于预留集的判分函数只允许生成评审意见。现已用独立脚本完成 30 个受控合成场景的实测。详见最新报告。

学习顺序参考 [River 渐进评估](https://github.com/online-ml/river/blob/main/river/evaluate/progressive_validation.py)，资料版本和处理器出处参考 [OpenLineage](https://github.com/OpenLineage/OpenLineage/blob/main/spec/facets/DatasetVersionDatasetFacet.json)。迁移复用 [SQLite 附加数据库事务](https://www.sqlite.org/lang_attach.html) 和标准 JSON。安全验收复用仓库现有 Convira 固定版本、原生 Windows Job、受限 OCR、GitHub 托管 AppContainer 合成视频解码与 CPU 推理探针。该探针只在一次性 CI 运行，禁止在家庭设备上手工启动。它不会将整个 Python 应用变成沙箱。

### Windows 一键诊断

使用 Windows x64 上现有的 CPython 3.14 和 pip。将完整包解压至新目录。纯本地检查用最外层 Check-Windows.cmd。个人授权回传用 Check-and-Report.cmd。两个入口只选一个。若改用 GitHub 的源码包，只运行 media_lab 目录中的同名脚本。源码模式从 PyPI 和 Hugging Face 分别获取固定摘要的轮子和一个视觉模型，离线包复用内置文件。依赖只安装到本次临时目录。纯本地检查不上传结果。两个入口都不会注册启动项、扫描目录或访问私人视频。停止后检查当前目录的 media-result-*.json。历史报告各自保留。

个人回传入口只允许 chenzihuan67 的 GitHub CLI 将本次四项状态和汇总结论写入单独的公开回执。实际报告不发送。不接收远程任务。显卡繁忙时最多等待 20 分钟。详见 [Windows 包说明](WINDOWS.txt)。

程序从两段合成视频中解出全部 32 帧，以未改动的 MobileNetV2 图像分类器逐帧生成 1,000 类分数。CPU 作对照。Windows 先读 nvidia-smi，再按 DXGI 枚举顺序选择唯一匹配的 RTX 3090。若遥测缺失、显存余量低于 4096 MiB，或 GPU 忙碌度达到 60%，跳过 GPU 计算。DirectML 单独禁用 CPU 回退，核对节点执行记录和适配器。每帧与 CPU 输出的余弦相似度至少 0.999 且第一名完全相同才将 gpu_verified 置为 true。检测出硬件不代表执行过模型。资源读数只反映采样瞬间，未测峰值。两段示例用于设备一致性，不以分类标签评估图片内容。

### 从视频原声定位后续画面

在明确选择的公开 MP4 或 MOV 上先用 `add` 的 `--speech` 参数录入本机转写。将 ITEM 换成本次来源标识。日常查询只读已存的转写和更正。只接受一处完整匹配的有效转写段，不自动从字幕猜测语音，不在查询期间调用模型。手工缩小时间窗可消除重复口令歧义。

```sh
python -B -m media_lab ROOT add SOURCE.mp4 --speech TINY_DIR --speech-model tiny
python -B -m media_lab ROOT timeline ITEM "听到「出发」后，哪盏灯先亮" "听到「开始」后，方块第1次进入盒子是什么时候"
python -B -m media_lab ROOT head
python -B -m media_lab ROOT timeline ITEM "听到「九点开门」后，哪盏灯先亮" --suggest --expected CURRENT_HEAD
```

最后一条才允许使用同库同范围的教学建议。需要两个不同音轨的明确教学，返回 `suggestion`，并列出作为依据的单元和修订。原始转写和已更正记录不受影响。相同音轨的不同封装只占一票。旧记录可继续查阅，缺少音轨摘要时不会用于语音建议。仅能发现解码后值完全一致的音轨。说话人、语义重复、局部拷贝和有损转码均无独立性保证。

### 连续画面及例子学习

在同一个已选合成视频中按原始时钟查询。下例使用紫色标记和青色边框，较长的纯测量查询可用 `timeline` 一次提交 1 至 16 个问题，整个批次共享一次解码。结束前检查当前版本，期间有修改就丢弃整批结果。左闭右开窗口只保留完整的证据片段，查询次数或第几次进出时，时窗内须有完整连续的方块和边框轨迹。丢失标记或边界接触被截断时拒答。可以缩小到证据完整的时段。未观察到完整进出不能推断次数为零。没有跨请求缓存。

```sh
python -B -m media_lab ROOT timeline ITEM "方块进入盒子几次" "方块第2次进入盒子是什么时候" "前48秒，方块第2次进入盒子是什么时候" "第72秒到第96秒，方块进入还是离开盒子"
```

可选语音匹配使用 `dtaidistance==2.5.1`，单声道、16 kHz、16 位 PCM WAV。仅在独立环境中明确提供可信公开文件。每条示例只含一段短音，提供 2 至 24 种不同标签、最多 16 个反例。反例和正例只作用于本次声学候选比较，不写库。命中需要同时满足距离及竞争差距。此命令不输出自由转写。

```sh
python -B -m media_lab.speech_events demo.wav --example 开始 begin.wav --example 结束 end.wav --reject similar.wav
```

开发复现使用固定合成文件、模型及字体，条件见 [实验记录](RELIABILITY.md)。命令从源码根目录执行，使用已准备的本地绝对路径。只读输入，结果文件必须尚不存在。请逐项核对 JSON 中的命中和缺证结果，运行完成不代表所有题目通过。

```sh
python -B -m media_lab.window_trial SUITE REFS SIGLIP OCR WHISPER_TINY FONT NEW_JSON
```


- `trace ITEM purple --zone cyan` 使用可见色标查看进入或离开。必须看到同一稳定边界与连续轨迹。颜色、几何变化、跳帧或突然跳位可导致拒答。这是校准场景工具，普通背包、人与车未做通用追踪。
- `locate ITEM "两盏灯谁先亮"` 在一个显式选择的短片上执行有限中文查询。可选参数为 `--model siglip --folder DIR`、`--image QUERY.png`、`--tessdata DIR` 和 `--alphabet-font FILE.ttc`。要求已验证的公开资源。需要保留原图的查询上限 240 帧、累计 3200 万像素。校准运动与颜色顺序查询仅保留逐帧测量，仍遵守 120 秒和解码预算。此入口用于画面、字幕、受限 OCR 和校准轨迹。另支持在同一视频内从完整转写段定位后续事件。跨文件合成评估使用单独的 pilot 入口。所有文本仅作数据。连续画面和单帧检索的置信度不可直接互换。
- `suggest-image siglip DIR ITEM UNIT --expected HEAD --example ID,UNIT,REV --example ID,UNIT,REV --example ID,UNIT,REV` 只以本次选定的视觉单元人工修订为样例。要求至少两个不同来源支持同一标签，并与至少一种竞争标签比较。近乎相同的向量不重复投票。换编码器后需重新索引。阈值是实验参数，不保证普适，不能解释成概率。
- `propose-term TERM` 返回当前依据与版本。所有者确认时执行 `confirm-term TERM ITEM UNIT TEXT --expected HEAD`。在提交事务内重新计算建议，过期、撤回或内容不符会被拒绝。采纳不会自动变成下一次推广的支持票。
- `node media_lab/read-export.mjs ABSOLUTE_EXPORT CURRENT_HEAD TEXT` 仅用 Node 内置模块读取可信的规范化导出，不依赖 Python 或原数据库。外部最新凭据仍必需。它只执行只读查询及摘要、版本和修订检查，不能替代权限系统或完整导入校验。

### 学习和项目的区别

两个互不相干的实验项目使用不同的库根目录。没有全局词典。即使两库中出现完全一样的内容，训练样例和候选也不会通过上述查询相互传递。同一个库的 scope 仅限定学习适用范围，检索仍会看到库内其他 scope，不能将 scope 当成项目访问控制。当前没有跨库共享、独立 Windows 身份或生产 Studio 直连。

明确引用原文时更保守。带常见引号、书名号或反引号的内容不用于新的自动推广建议，人工更正仍可在当前条目查询。未配对引号同样处理，英文撇号也可能降低建议数量。此规则无法识别所有需要照录的未加引号内容。人工修订冲突保留否决权。删除反例后，若其余支持仍充分，建议可再次出现。
