# Cognitive OS · 项目内的视听证据与纠错

[选定 Studio 项目复核](PROJECT-REVIEW.md) · [工作室先预览再复核](OWNER-REVIEW.md) · [连续画面与定格](PICTURE-HOLDS.md) · [CPU 分批复验](REVIEW-CHECKS.json)

[临时报告授权与到期](LIVE-GRANTS.md) · [当前各部分的接入状态](SYSTEM-STATUS.md) · [满容量撤回、按清单统计与更严格的场景复核](REVOCATION.md)

**[本轮结果、使用入口和未完成项](PROGRESS.md)** · [增减视觉教学样例的逐题影响](GROWTH.md)

[新视频上的教学与暂缓代价](SCENE-HOLDOUT.md) · [等量配对补测](SCENE-PAIRS.md)

[整片精确取帧与语音停教保护](DISPLAY-MARKS.md)

[为什么暂缓、该复核哪一帧、哪些样例会改变判断](SCENE-REVIEW.md)

[多帧视频样例复核、普通话对照和索引退役修复](VIDEO-LEARNING.md)

[把草稿和选定的来源放在一起核对](LINKS.md)

[新试验 · 反例影响、语音前文、跨合成器、项目恢复与离线核验](COUNTEREXAMPLES.md)

[双模型复核、五帧对照和短语音试验](QUALIFICATION.md)

[Windows 单入口项目验收](GROWTH.md#本轮验收) · [离线报告的核验范围](QUALIFICATION.md#家庭-windows-的证据边界)

[用两处标点复查中间运动](BRACKETS.md)

[按用途找文字和相似画面](LOOKUP.md)

[临时试学和隔离](SCRATCH.md)

[跨资料引用与撤回](CITATIONS.md)

[离线视频核对页](SHEET.md) · [逐点运动与遮挡](POINTS.md)

[多种纠正建议与批量预览](REVIEW.md)

[内容副本与损坏恢复](RECOVERY.md)

[重复线索与跨段时间查询](TRACES.md)

[模型替换、逐题回放与索引清理](REPLACEMENT.md)

[首尾状态与短时局部变化](TRANSITIONS.md) · [连续动作与声音](ACTIONS.md) · [疑似重复片段](OVERLAP.md) · [长片接续](REEL.md)

[同源资料去重计票](ORIGINS.md) · [两项目隔离校对与撤回](ISOLATED-LESSONS.md) · [音画对齐与开放标注](ALIGNMENT.md) · [实测与反例](FINDINGS.md) · [脱敏计数](EVIDENCE.json) · [视听插件](../media_lab/README.md) · [已有并行开发调查](../media_lab/PARALLEL.md)

**只用受信任的公开测试资料。** 这个可单独移除的 Python 插件把一段视频、一条更正和它对其他资料的影响放在同一个项目下。它复用现有解码、SQLite、版本检查、查询、语音与可替换视觉接口。没有注册后台服务、接入核心记忆或自动下载模型。

项目根必须由本机所有者确定。每个项目有独立目录、项目标识和同级 `名称.head.sqlite3` 文件。每次操作都需要指定项目的当前版本。项目之间可以同时使用同一份公开文件，各自的校对和撤回互不影响。项目内的 `scope` 用于划分教学用途，普通搜索会看到本项目全部活动资料。不同隐私域不要靠 `scope` 分隔。

## 无模型演示

在仓库根目录，Python 3.11+ 的标准库即可运行九次合成校对、迁移和撤回。演示在临时目录进行，先保存预测，再提供脚本设定的答案。没有修改测试以外的资料。

```sh
python -B -m project_lab.learning_trial
```

下面的示例从两个不同上下文学习一条替换建议，再用新句子检查，最后预览撤走其中一个来源的影响。目录自动清理。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from project_lab.project import Project, create, head

with TemporaryDirectory() as td:
    base = Path(td).resolve()
    root = base / "rail"
    file = base / "example.txt"
    create(root)
    for sentence in ("下一站蓝海站", "蓝海站到了", "到蓝海站换车"):
        file.write_text(sentence, encoding="utf-8")
        item = Project(root, head(root)).add([file], scope="rail")
        if sentence != "到蓝海站换车":
            owner = Project(root, head(root))
            owner.correct(item, 0, 0, sentence.replace("蓝", "南"), teach=True)
            source = item
    owner = Project(root, head(root))
    suggestion, = owner.propose("蓝海站")
    assert suggestion["text"] == "到南海站换车"
    impact = owner.preview_removal(source, term="蓝海站")
    assert impact["term"]["counts"]["removed"] == 1
    owner.trash(source)
    assert not Project(root, head(root)).propose("蓝海站")
```

交互命令使用 `python -B -m project_lab ROOT init` 新建，`python -B -m project_lab ROOT head` 核对版本。其余命令均使用 `python -B -m project_lab ROOT --expected VERSION 操作`。项目 ID 与版本用于发现配错目录或过期结果。版本变动需要重新查看相关记录，避免在另一个版本上自动重试原决定。

| 操作 | 能得到什么 |
|---|---|
| `add-recording ORIGINAL.frames --part A.mp4 --part B.mp4` | 按完整原片参照一次核对并保存。同一录像的分段只作为一个来源 |
| `action ITEM START_MS END_MS direction --xclip DIR` | [对照八帧、静帧和倒序](ACTIONS.md)，三种可换模型和可选的同片声音核对。限专用 Linux 进程和可信公开样本 |
| `overlap A B` 或 `overlap A B --units 0 0` | 复核疑似音频片段或裁图的位置。[比对试验](OVERLAP.md)只给线索，不自动分组 |
| `origins ITEM`、`relate A B`、`separate A B` | 查看同源组、声明同源或解组。先用 `--preview` 检查变动，详见[来源规则](ORIGINS.md) |
| `add FILE --scope rail` | 返回来源 ID。单独可加文本、图片、音频或短视频。视频可选 `--subtitles WORDS.srt`，语音模型目录和参数见视听插件 |
| `find TEXT` | 原件或当前校对，附来源、单元、版本和时间。加 `--suggest` 才显示同句复用建议 |
| `preview ITEM UNIT REV TEXT --teach --term TERM` | 只读模拟一次更正对同句建议和所选词条建议的影响。按新增、移除、内容改变和依据改变计数 |
| `correct ITEM UNIT REV TEXT` | 明确保存校对。文本需另外加 `--teach` 才可能支持其他单元，画面标签不可设成自动教学 |
| `teaching-grants SCOPE --offset 0 --limit 20` | 按用途查看当前仍获准教学的单元、修订、通道和时标，每页最多 20 条。清单不附文字，获准教学不保证已有建议 |
| `stop-teaching SCOPE ITEM UNIT REV [--term TERM]` | 预览停教对同句和可选词条建议的影响，返回 `preview`。原命令带上 `--confirm PREVIEW` 才保存。必须匹配原项目、版本、用途、单元、修订和词条。修改或迁移后重新预览 |
| `propose TERM` | 从同用途、同通道的不同来源和上下文向新句子提建议。最多展示 20 条，附来源与修订 |
| `confirm TERM ITEM UNIT TEXT` | 在同一版本再次计算。只有仍有支持、内容完全一致的建议才可保存。确认本身不提供新教学票 |
| `preview-removal ITEM --term TERM` | 模拟资料退出活动集合。撤走一条反对证据可能让先前被否决的建议重新出现 |
| `trash ITEM`、`pending`、`restore ITEM` | 暂停使用、只看待恢复 ID、原项目恢复。暂停时删除相应视觉向量并追加停教修订。恢复时不重开教学，向量要重建 |
| `withdraw ITEM --confirm ITEM` | 从活动或暂停状态永久撤回，删除项目内原件记录，拒绝相同字节再次入库。不能擦除外部原件、备份或其他项目副本 |
| `export-active DEST` | 用便携格式输出明文活动资料和拒绝清单。不会输出暂停原文或模型缓存，仍包含摘要和校对历史 |
| `handover DEST` | 同卷迁至新的空白位置，同时保留暂停、撤回与修订状态。成功后旧项目失效，视觉缓存不迁移 |

预览只计算建议的实际变化，统计包括展示页以外的结果，每种方式最多列 20 个受影响的单元。两个通道覆盖同一条记录时去重计数。预览不验证磁盘空间或保证写入成功。每单元最多 64 条普通修订，语音第 64 条禁止教学。满额时只允许追加一条原文停教记录。达到其他存储限制时，暂停或撤回仍可能回滚。检查当前版本后才能执行真实变更。系统不会根据预览自动编辑。

单条停教只追加同值、不参与教学的新修订。已校对的文字、时标、其他单元的授权及已采纳的答案保留。反对某种替换的校对仍可阻止错误泛化。未提供词条时 `effects.term` 为 null，不表示所有词条都没有变化。预览中的剩余修订次数仅表示修订上限，保存还要核实容量与项目状态。语音的最后一次普通修订不能教学。已满 64 条且最后一条仍用于教学时，允许第 65 条仅停教。停教不改变手动选择的视觉样例，不清除导出副本或既有校对历史。

### 工作室终端

用本机已核对的项目版本运行 `python -I -S -B -X utf8 studio_kit/start.py --teaching ROOT SCOPE --expected VERSION --correct`。按编号预览校对并保存，另行确认教学。已保存的校对可用 `G 编号` 预览授权。将 `--correct` 换成 `--suggestions` 可用 `E 编号` 只读核对出处和时标，直接输入编号可逐条采纳建议。去掉该选项进入停教列表。详见[工作室说明](../studio_kit/README.md)。

用 `--visual` 或连续模式的 V 单独标注图片和视频帧。Q 选定未标注目标后选择其他素材中的样例。K 与 `visual-lesson` 共用用途、来源、修订和类别规则，只查清单。L 可[用已有画面索引比对一次](../studio_kit/README.md#用已有画面索引比对一次)，需要本机所有者另行确认所选原图或完整视频的读取范围。标注和比对均不授予长期教学许可。

在 V 输入 `H 编号` 可[核对和改正已保存的画面标注](../studio_kit/README.md#核对和改正已保存的画面标注)。C 输入新文字，R 选本页修订。确认后追加修订，保留历史，旧证据失效。现有画面格式不能把首条标注清空。历史只记录文字和修订，不能推断原标注是否来自建议。

本机项目的 `review_evidence(scope, terms, page, index, *, offset=0, limit=20, source_offset=0, source_limit=8)` 使用 `review_queue` 返回的页戳、同一查询范围和从零起算的页内序号。按引用分页，每次最多 20 条。重新计算当前页后才取已授权来源。返回目标位置、候选和依据序号、匹配类型、各组素材与单元数量及本页引用位置，不返回正文。停教、版本变化、迁移或恢复后请重新查询。不会打开媒体或写入校对。

在本机工作室选用 `--session` 可以[在一次操作里连续复核](../studio_kit/README.md#在一次操作里连续复核)。沿用指定的项目、用途和初始版本。一次操作成功后只按其明确返回的版本重新打开，并复核原所有者绑定。只读或取消保留原版本，拒绝外部变更和过期选择。保留原单次命令。

在 `--correct` 当前页输入 `W 编号` 可只读[查看同句建议的判断依据](../studio_kit/README.md#查看同句建议的判断依据)。本机选择与项目版本和所有者绑定。`media_lab.library.exact_status` 复用同句校对和来源分组规则，仅给出原因及适用时的素材数与来源组数。没有词条推断，不新增网页接口或存储。

在 `--correct` 本页输入 `U 编号` 可预览单条文字撤回，包括误采纳的建议。确认后追加一条不参加教学的校对，保留原历史。详见[撤回一次文字变更](../studio_kit/README.md#撤回一次文字变更)。

在完整所有者的本机 `--correct` 入口输入 `T 编号`，再用 `B 编号` 比较同一素材两条记录的精确时间关系，或用 `F` 核对基准时段的完整索引帧覆盖。复用 `media_lab.align.relation` 的半开区间与 `coverage._complete_intervals` 的整帧规则。只读项目目录中的时标，不解码、不调用模型。受限复核面板仍只返回原授权范围内的汇总。详见[工作室操作说明](../studio_kit/README.md#比较同一素材里的两条记录)。

建议页沿用 `review-queue` 与 `review-picks`。页面校验值现绑定所属项目实例。旧版预览、迁移前或整项目恢复前的校验值均须作废，即使项目版本号不变也要重新预览。临时内存复核仍按独立会话区分。没有改变现存项目格式。

## 视频和可替换的视觉检索

依赖安装和模型文件固定清单见 [视听插件](../media_lab/README.md) 和 [models.json](../media_lab/models.json)。以下是同一项目所有者的操作，`MODEL` 可选 `siglip` 或 `openclip32`，每个模型用自己的只读文件目录。

| 操作 | 行为和限制 |
|---|---|
| `impacts ITEM --offset 0 --limit 32` | 定位短促声音与对应原片画面。可指定经核对的 `--yamnet MODEL`。所有候选均保留，详见[声音定位](IMPACTS.md) |
| `visual-lesson MODEL DIR ITEM UNIT --from-example A 0 1 …` | 每份教学材料指定一次选项，至少两类，每类至少两份已标记的独立来源。建议只供复核，详见[异样本实测](TRANSFER.md) |
| `camera ITEM` | 用选装 OpenCV 估计短片中背景整体运动，返回时间、跟踪覆盖数和候选结果。画面信息不足时返回空判断 |
| `event-frames SCOPE ITEM --allow-full-decode --event START STOP RATE` | [拥有整片读取权限时按事件取五个完整帧](EVENT-FRAMES.md)，只返回时间和摘要。可加 [`--pcm-proof`](EVENT-REVIEW.md) 单独核对相同时段的采样，或加 [`--expires UNIX`](CURRENT-REVIEWS.md) 指定截止时间，两者可合用 |
| `Project.event_lessons(...)` | [所有者明确选用两个本地编码器复核事件](EVENT-REVIEW.md)。仅开放 Python 接口，需要整片和本地编码权限。可指定[限时与独立反例](CURRENT-REVIEWS.md) |
| `coverage-duration SCOPE --expires UTC_SECONDS --window ITEM START STOP RATE` | [只汇总授权区域的完整帧覆盖时长和未覆盖时长](TRANSFER-CHECKS.md)，需要独立授权。可加 [`--separate-windows`](SEPARATE-WINDOWS.md) |
| `coverage-ranges SCOPE --expires UTC_SECONDS --window ITEM START STOP RATE` | [只统计完整落入授权片段的索引帧](INDEXED-RANGES.md)，不读取原片。可加 [`--separate-windows`](SEPARATE-WINDOWS.md) 分别检查同一素材的多个区间 |
| `coverage-selected SCOPE ITEM [ITEM ...]` | 按用途和清单选择。重开当前目录可复用请求，[换目录须重新提交](STUDIO-TRANSFER.md) |
| `coverage` | 将活动资料的固定计数交给独立的 Cognitive OS Studio 临时实例核对，详见[公开视频实测与限制](PERCEPTION.md) |
| `reel A B …`、`reel-otio A B …` | 跨片时间查询、接缝变化、完整画面参照校验与匿名时间线导出，详见[逐帧核对](REEL.md) |
| `changes ITEM --offset 0 --limit 32` | 逐帧读取原时间戳，用固定 FFmpeg 过滤器测量相邻变化。附切点所在的字幕、语音或 OCR 单元及修订。翻页会重新扫描，未保存常驻索引 |
| `timeline ITEM "两盏灯谁先亮"` | 复用已有有限问法和校准事件检测，需符合其场景，不能任意问答 |
| `index MODEL DIR --limit 16` | 分批编码，下一次从缺失帧继续。按模型、预处理及依赖版本隔离缓存。切换模型后独立重建 |
| `rank MODEL DIR QUERY` | 在本项目的活动记录里检索。索引不全时拒绝返回不完整的排名 |
| `contrast MODEL DIR ITEM archery tennis` | 查两个英文词的相对检索偏好随帧时间的变化，返回可信候选段与证据 |
| `examples MODEL DIR ITEM --first A 0 1 --second B 0 1` | 显式指定两份在当前项目、同用途下已标记的不同画面。每组依次为来源 ID、单元号和校对修订号。只查缓存向量并复核原片，不再调用编码器 |
| `plan-retirement PROFILE --inventory HASH` 和 `retire-index PROFILE --inventory HASH --binding BINDING` | [先核对计划再退役指定缓存](REPLACEMENT.md)。旧清理命令已撤下 |

示例检索用图像相似度定位，中文标签只用于区分两个例子。仅接受与目标不同的两个来源。两者标签相同或向量余弦相似度达到 0.98 时拒绝。单帧与示例的最高相似度至少 0.55，两项之差默认至少 0.05。RGB 三通道各自的范围都不超过 4 时不参与判定。文字检索的默认差值阈值为 0.015。这些只是开发集参数。

每段至少要有两次连续有效观测。相邻采样起点间隔超过 1.25 秒、证据不足或偏好改变都会断开。两种目标各只出现一段才给出 `ordered_pair`。重复出现时请逐段看 `runs`。时间表示为 `[起点, 终点, 分子, 分母]`，左闭右开，秒数等于时间戳乘分子再除分母。采样间发生的动作、人物身份和因果关系不能从这些结果推出。

## 隔离、恢复与卸载

- 项目复用 SQLite 附加数据库和回滚日志。迁移先构造未激活的接收端，再一次切换。中断后分别对两个目录运行 `head`，只继续能通过校验的一端。无法确认唯一活动端时保留现场。不要直接激活遗留副本。
- 项目门禁约束正常接口。它无法阻止同账号进程直接读取明文、管理员访问或整机回滚。暂停资料仍在磁盘，退出项目也不等同于物理擦除。**尚未批准接收私人视频**。托管 Windows 和 Linux 的临时隔离测试只覆盖其明确测试的路径。
- 不向陌生模型、远程工具或上传内容授予选目录、写权限或凭据。未使用任何原始个人资料。现有稳定版、核心、用户设备和中继均不依赖这个实验。
- 卸载时退出命令并移除 `project_lab/` 即可。视听插件可以单独使用。自行创建的目录、同级门禁文件、外部原件和明文导出独立保留。无需调整系统服务。


## 开发回归和恢复

只核对临时工作室时可用 `python -B -m project_lab.regression "$CHECK" --profile studio`。见[本地分批与中断恢复](LOCAL-STUDIO.md)。选择独立的空目录，避免混用全量回执。子集通过也保持 `complete=false`。

完整公共测试仍用 `python -B -m unittest discover -s project_lab -v`。并行推理占用 CPU 较高时，可在仓库外建一个本机所有者控制的专用空目录，用 `python -B -m project_lab.regression "$CHECK" --limit 1` 跑第一组，之后省略 `--limit 1` 即可接续。每个批次至多 180 秒，任务只运行固定公开测试。Cognitive OS 的 CPU 队列核对测试计数，分组日志只进临时实例。

- 项目测试进程按[已核对的模块](../media_lab/audit.py)分成 17 组。原 16 组的回执仍可保存查阅，不能导入新分组。启动前核对所有测试模块，拒绝遗漏、重复和未登记的模块。每组都保留 180 秒上限。超时、取消或输出超限时不记录该批成功。新增测试模块时需同步更新清单。这个方法另起进程，不能替代常规同进程发现测试。只有通过的整组计数才会写入本地 SQLite。意外退出只需补最后未提交的一组。并发竞争者不能同时运行同一批。
- 返回 `ran`、`reused` 和每组的通过、跳过与失败计数。未跑完或存在跳过时退出码为 2。已完成的组含跳过时仍会复用，不能用重复执行清除跳过。采用现有测试子进程最小环境，系统路径里没有 Node 时独立阅读器用例会跳过。使用原环境单独复验它。
- 分批版本、顺序、子进程系统路径中的 Node 状态、执行器、所选源码、固定输入摘要或依赖变化时拒绝沿用旧记录。旧四组回执不能拆算成新进度，请保留原目录，用空目录开始新版验收。没有覆盖所有外部工具和操作系统版本，换环境用新的空目录。摘要只检测误改，不能抵抗有本机写权限者重写记录。回归目录不存视频、模型和原始测试日志。回归批次不申请仓库开发写锁，也不能授权任何开发写入。
