# 在选定的 Studio 项目中复核视听资料

[验收数据](PROJECT-REVIEW.json) · [所有者复核接口](studio_project.py) · [原有授权方式](OWNER-REVIEW.md) · [统计与恢复](LOCAL-STUDIO.md)

**接通了本地项目接口。** 实际运行使用新建的隔离 Studio 实例、现有 CPU 任务和真实项目编号。没有改动日常工作台页面，没有连接家庭实例或允许私人素材。这里只支持同一可信所有者进程中的公开项目。

## 如何调用

宿主在本地选择一个已打开的 Studio 项目。将它的编号、对应的 Studio 对象、持有当前授权的媒体项目和独立的申请交给 [review](studio_project.py)。下面的例子中，app 为隔离实例，project_id 来自本机项目选择器，owner 是公开媒体项目对象，key 是选定影片编号。review_locally 是本地所有者的复核函数，须明确返回布尔值。不要从任务输入导入回调。

```python
from time import time
from project_lab.studio_project import review

grant = dict(kind="cues", scope="public", expires=int(time()) + 120,
             channel="subtitle", compare_frames=True, allow_full_decode=False,
             separate_windows=True, windows=[[key, 2211, 9321, 1000]])
result = review(app, project_id, owner, grant, decide=review_locally)
```

- 宿主沿用 Studio 的 `project`、`report`、`run` 和 `decide`。按编号选择项目，重名不影响归属。提交前检查所有来源的用途。即使某一段不在最终窗口内，也不允许把其他用途的条目混入时间轴。
- 宿主任务固定为 `owner review`，输入为常量 `owner_review,1`，连同表头交给既有 CPU 工具。它使选中项目能管理在途申请。片段、文字、标签、特征、授权摘要和真实统计都不作为宿主任务输入。真实统计由可丢弃实例复算，所有者回调只收到汇总副本。拒绝后只返回拒绝状态，接受只认可报告，始终不采纳教学。
- 从宿主撤销在途任务时，在下一个检查点停止。最初的申请和代次贯穿整个过程，逐个向量、解码前后、返回及接受前都检查授权。中断只撤销这次创建的任务。同名项目和其他任务不受影响。原生调用执行期间无法保证立即停止。
- 选定项目保留任务时间、状态、项目关联和常量回执。原生工作台可以独立接受该常量任务，即使结项也能读取常量。因此**宿主显示接受并不证明真实复核通过**，旧回执也不授予再次取数的权限。提早在宿主接受时，插件拒绝交付汇总。真正的复核以本次所有者调用的返回为准。两个数据库之间没有分布式事务。
- 限定片段只用现有索引。整片声音分析和双规则试学要求独立的整片授权。回调曾看到的汇总无法追回。宿主的普通项目记录、所有者进程以及操作系统账号仍须受信任。没有实现跨账号密钥隔离、跨进程永久防重放或断电时自动恢复。进程硬终止遵循宿主原有中断恢复流程，插件不会接管其他请求。

## 何时可以说明零命中

默认只报告窗内完整的字幕或转写条数，不能推断窗口以外的索引状态。在 `cues` 和 `reel_cues` 显式增加 `allow_channel_presence=True` 后，额外授权检查所选频道在涉及影片的整个索引中是否有记录。只报告三类影片的合计，按实际投影计数，每片只数一次。新增统计与原统计独立撤销，等价的时间轴与直接选片共享撤销。

|字段|含义|
|---|---|
|`items_with_match`|至少一条记录完整落入某个获准窗口|
|`items_without_match`|该频道有记录，但没有完整落入获准窗口的记录|
|`items_without_rows`|该频道在现有索引中无记录，无法判断未处理、处理为空或根本没有音轨|

三项之和等于 `active_items`。不报告窗外内容、数量或位置。统计器不检查正文，所有者的完整清单校验仍会加载正文。严禁以缺少记录为由扩大窗口、读取其他频道或改用整片解码。

**公开对照**　复用 [Perception Test](https://github.com/google-deepmind/perception_test) 验证集[八份原片](point_sample.json)，Copyright 2022 DeepMind Technologies Limited，非软件材料遵循 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。按文件编号字符串排序，相邻两片组成一对，末片接首片。每一对另开媒体项目，第一片加人工字幕 [2211,9321) 毫秒，第二片不附字幕。完整导入有单独授权，限定统计期间禁止媒体读取和整片分析。全部 32 份复核通过同一个隔离宿主项目。重开后 32 份持久回执内容相同，预设的素材与统计标记未出现。

|授权频道与窗口|完整记录|有命中 / 有索引无命中 / 无记录|
|---|---:|---|
|字幕 [2212,9321)，默认权限|0|不披露|
|字幕 [2212,9321)，增加索引状态许可|0|0 / 1 / 1|
|字幕 [2211,9321)，增加索引状态许可|1|1 / 0 / 1|
|转写 [2211,9321)，增加索引状态许可|0|0 / 0 / 2|

## 试学能否经受样例撤回

`paired` 的所有者结果新增 `error_changes`。分别列出增补前后均错、改对、错转暂缓和新错。前后均错不保证错误答案相同。显式增加 `check_removals=True` 时，在同一份已授权的内存特征上每次暂时去掉一个新增样例，重新做双规则判断，不再解码或调用模型。原申请不能追加这项分析。每个新增答对的题目只要在任一次撤下后失去正确答案，就计入 `fragile_gain` 一次。`gain_lost_to_wrong` 只计其中曾转为错误的题。`fragile_gain_detected` 表示至少一种规则发现了这种退步。它不批准采纳，也不代表实际删除了样例。

[离线诊断](lesson_stability.py)核对[旧五组的预测封存](CUE-TRANSFER.json)，不重做预测或逐条增补试验。旧测试的答案以前已打开过。本轮先封存按题汇总，再用同一摘要读取原公开标注，结果属于回顾性分析。所有输入都是序号固定的公开快照，不得据此挑选样例。

|同一题在 256 种组合中的表现|普通|严格|
|---|---:|---:|
|所有组合都暂缓|51|72|
|全部给出同一个答案|12|7|
|同一答案和暂缓交替|55|39|
|至少两种不同的非空答案|0|0|
|其中始终同答却始终答错|2|2|
|全部增补后比基础组新增答对|12|4|
|新增答对中，撤下一项可能失去正确答案|10|2|

前四行各列合计 118。后面是另行交叉统计。观察到的丢失都转为暂缓。现有分类器本来就会暂缓部分不稳定建议，错答转移为零不能独立证明安全。另用原 26 题的公开向量重算两套规则及八次单例撤下，结果与旧预测一致。附加 92 题使用既有封存回放。没有训练模型、写入记忆或接触私人材料。

## 复验

以下命令只在已备好可选依赖的实验目录中执行。第一组使用合成数据。后两条复用已有公开快照，四个目录依次是原生特征、附加特征、附加预测分块、原 26 题预测分块。查看首轮输出的 seal 后，才可交给评分入口。

```sh
python -B -m unittest project_lab.test_studio_review.ProjectReview project_lab.test_studio_review.HostLessons project_lab.test_studio_lessons.Removals project_lab.test_teaching_steps.Stability
python -B -m project_lab.lesson_stability "$REFERENCE" "$FEATURES" "$WORK" "$PREVIOUS"
python -B -m project_lab.lesson_stability "$REFERENCE" "$FEATURES" "$WORK" "$PREVIOUS" --seal "$SEAL" --answers "$ANSWERS"
```

## 版本与证据范围

全部检查在 Linux CPU 上执行，测试用 Python 3.12.14。各版本有重叠测试，不能相加。数据文件保存各阶段源码树、分组计数和脱敏汇总。

- 在工作室接口的固定源码副本上，Cognitive OS 本地队列第 3、11、15、17 批共 172 项通过，另运行 8 对公开影片。随后加入离线诊断，在 [46fc56b](https://github.com/chenzihuan67/cognitive-os/commit/46fc56b8fdeeea61a9b7deaf1a181f6cb319f8ac) 的源码上第 6 批 60 项通过。
- 增加撤下样例检查后，第 2、7、15、17 批 130 项通过。随后补入提交前的用途核对、入队中断清理和四项测试。在 [af40a8d](https://github.com/chenzihuan67/cognitive-os/commit/af40a8db57057fbb8165d92a52c0414d9080b1a6) 的最终源码副本上，定向运行项目复核、宿主试学和撤下样例三组共 17 项，全部通过。没有重跑整个项目的全部测试。
- 独立 Linux 进程在宿主运行常量任务时触发 SIGINT，重开后该任务已取消，另一项目可完成操作。另在同一隔离 Studio 项目中使用合成素材，依次接受声音、时长、单片时标、跨片时标和双规则试学五份申请。重开后撤回素材，旧申请不能提交，宿主正常结项。五条宿主回执只含相同常量，临时目录已清理。
