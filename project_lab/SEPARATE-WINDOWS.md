# 同一视频可以分别授权多个片段

[实现 0a450e1](https://github.com/chenzihuan67/cognitive-os/commit/0a450e17fc2328b56841a0533dd8236288d7d0fb) · [合成测试](test_coverage_ranges.py) · [脱敏汇总](SEPARATE-WINDOWS.json) · [原有计数](INDEXED-RANGES.md) · [原有时长](TRANSFER-CHECKS.md)

**分两段获准统计时，跨越两段分界的帧两边都不计。** 例如显示区间为 0 至 1 秒的一帧，授权前半秒和后半秒只能得到 0 帧。只有另行授权完整一秒才计为 1 帧。省略新选项时，原命令仍拒绝重复条目标识。

## 使用

需要所有者已知的当前版本、用途和明确批准的区间。以下只授权计数，时间按毫秒给出。若另有时长授权，可将子命令替换成 `coverage-duration`。

```bash
python -B -m project_lab "$ROOT" --expected "$HEAD" coverage-ranges public \
  --expires "$EXPIRES" --separate-windows \
  --window "$ITEM" 1 1001 1000 --window "$ITEM" 1001 2001 1000 \
  --window "$ITEM" 2501 3334 1000 --window "$ITEM" 3334 4501 1000
```

- Python 的 `submit_ranges`、`submit_duration` 及其 `check_ranges`、`check_duration` 入口可显式传入 `separate_windows=True`。一次总计 1 到 128 个区间，可以混合多个同用途视频。时间从 START / RATE 开始，到 STOP / RATE 前结束。重叠、重复、越界、跨用途或非活动来源拒绝整批。区间可以相邻，不能拼接。
- 复用标准库 Fraction 和现有显示时间。每条视频的授权按精确时间排序后，顺序遍历一次索引。用户给出不同顺序或等价时间分数时，同一临时会话内的相同授权复用原请求。分别批准和合并批准的请求身份不同。
- `active_items` 是不同素材数。只有计数请求返回 `indexed_positions`。时长请求对完整帧累计时长后再按纳秒给出上下界。未获批的间隔不计入请求时长。没有完整索引帧时不补帧。
- 计数与时长是两个独立请求，均要求未来的 UTC Unix 整秒截止时间。所有者负责验证项目、授权、来源与资料版本。临时 Studio 只接收固定字段和整数，没有原片读取、转录、视觉复核或训练权限。调试时也不向它发送时间码。
- 取消用于终止在途任务。到期或项目撤回后，实验接口拒绝再取原结果。已经交付的明文无法召回。仅限同一受信所有者的临时工作室，不能据此处理私人素材。

## 片段和音轨的独立对照

旧的 [Perception Test](https://github.com/google-deepmind/perception_test) 公开验证集，© 2022 DeepMind Technologies Limited，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。使用 22 段已核对摘要且未被排除的素材，在评分前固定上面四个新时间区间。原片、切片、校对、文件名、向量和项目标识均不随汇总分发。

| 试验 | 结果 |
|---|---|
| 仅索引，临时 Studio | 44 份计数或时长报告。498 个索引位置中 87 个完整落入授权。原片访问 0 次。逐帧整数交叉相乘与时长复算均一致 |
| 模拟错误地合并相邻片段 | 多算 10 个索引帧。若把中间空隙也填满，多算 35 个 |
| 另获整片许可，检查画面 | 从既有独立封包时钟核对 10,779 帧的时间线。88 个片段的五个显示时点共 440 处一致。按全部显示帧而非稀疏索引算，合并相邻段会多算 44 帧，连空隙一起算会多算 394 帧 |
| 另获整片许可，检查音轨 | 独立 FFmpeg 转 16 kHz 单声道浮点，量化为小端有符号 16 位。88 个分段共 1,408,000 个完整采样与所有者端输出的区间和摘要相符。44 个相邻切点音轨衔接，无重叠或缺口 |

整片验证与仅索引统计分开执行。真实原片经整片许可建有索引。限时统计步骤禁止访问素材，全部按索引计算。画面和采样对照仅验证定位与一致性，不能证明理解了动作或声音含义。

## 合成与恢复

- 用固定种子 9607414 在 2,048 组稀疏时间线上生成 132,096 个独立区间。100,559 个索引位置中命中 44,680 个，135 组没有命中。398 组使用大于 2 的 53 次方的时间基准。每组与逐帧逐区间的整数比较及精确时长复算相符，倒序且分数等比放大后身份不变。
- 用同一素材同时申请独立计数、时长和整片复核。在三组生成项目中替换、退役和重建编码器。15 次旧视觉复核被拒绝，12 次与编码器无关的限时统计仍可读取。项目恢复到新位置后 6 次旧统计请求被拒绝。分别永久撤回目标、教学来源或反例后，另 6 次统计及 3 次复核都被拒绝。项目版本变化会保守地让原统计失效。
- 并发相同范围与反序范围时，测量尚未完成的重复请求被拒绝，完成后复用。计数运行时取消，独立时长任务随后可运行、重开并接受。临时 Studio 的两份输入与两个文件均未检出 7 个预置明文标记。只检查了这些标记，不保证所有泄漏途径都不存在。

## 独立检查教学资料减少的代价

这项对照和上面的分段统计分开。重用[上一轮公开位置题](CURRENT-REVIEWS.md)的已有五帧特征，OpenCLIP ViT-B/32 与 SigLIP 2 各一路，未调用模型。保留当前有资格的 22 个教学来源。另有 36 个既有目标，其中 22 个较晚加入，14 个来自较早的非教学集。反例从这 14 个中排除目标，按原片摘要升序取前 10 个。逐次模拟某些教学来源不再可用，未改项目或真实授权。

- 先固定分组、判定与反例，再封存预测后评分。同一目标的答案不参与自身预测。普通和严格模式都先要求两路一致。严格模式还要求每一路每次少一个现有来源后，五个时点仍有四个支持候选。
- 一次移除一个来源，22 种情况。792 个评测位置中，普通规则 154 正确、0 错误、638 暂缓。严格规则 116 正确、0 错误、676 暂缓。两种模式各自加反例均未改变这些结果。额外 38 次暂缓只涉及 4 段目标，分别出现 3、7、11、17 次，分布在 21 种移除情况下。
- 一次移除两个来源，共 231 对，6 对因某类不足两个来源不可评测。下表中 216 个不可评测位置单列，其余 8,100 个位置反复使用相同 36 段目标。

| 规则 | 正确 | 错误 | 暂缓 | 不可评测 |
|---|---:|---:|---:|---:|
| 普通 | 1,582 | 14 | 6,504 | 216 |
| 严格 | 1,226 | 2 | 6,872 | 216 |
| 普通加反例 | 1,581 | 0 | 6,519 | 216 |
| 严格加反例 | 1,225 | 0 | 6,875 | 216 |

对两来源同时缺席的情况，用独立的批量矩阵运算复算每个类别中心和逐来源省略判定。两套编码器的普通与严格输出对 231 组均与项目实现一致。按原选择再用项目反例检查器核对，各组汇总一致。临时 Studio 只复算统计数字。

**不能把表中的零错答当作稳定结论。** 对普通规则的 1,596 次建议，进一步枚举每个目标可用的所有十反例组合。14 次错误来自 5 段视频，每次只有 1 至 3 个来源能拦住它，换一组反例都可能漏过。1,582 次正确中，1 次随反例选择有可能暂缓。数据已在过去开发中使用，均非独立盲测。未按这些结果调阈值或改变默认策略。

## 从当前实验分支复验

从仓库根目录，使用已有视听依赖。在 Linux 临时目录上运行命令，不读取用户媒体。

```bash
python -B -m unittest project_lab.test_coverage_ranges -v
```

[测试](test_coverage_ranges.py)包括半帧分界、间隔、128 个短片段、计数与时长分权、双项目、过期和回拨、取消、暂停恢复、迁出再迁回和撤回。上述命令只复跑仓库内的生成用例。另用以下对照检查可变帧率与四个旋转方向。预置每秒 16 刻，末帧到第 37 刻。20 个授权区间共选中 64 个索引位置中的 48 个，8 份报告均符合预期。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest.mock import patch
from project_lab.project import Project, create, head
from project_lab.test_changes import film
from project_lab.coverage import check_ranges, check_duration

ticks = [0, 1, 4, 5, 6, 10, 13, 14, 15, 17, 22, 27, 31, 32, 35, 36]
cuts = [(0, 2), (2, 6), (10, 15), (16, 31), (32, 37)]
with TemporaryDirectory() as name:
    root = Path(name).resolve() / "demo"
    create(root)
    for rotation in (0, 90, 180, 270):
        path = root.parent / "variable.mp4"
        film(path, ticks, [10, 240] * 8, rotation=rotation, patterned=True)
        item = Project(root, head(root)).add([path], "demo")
        owner = Project(root, head(root))
        windows = [(item, a, b, 16) for a, b in reversed(cuts)]
        options = dict(expires=int(time()) + 360, separate_windows=True)
        expected = [(a, b) for a, b in zip(ticks, ticks[1:] + [37])
                    if any(x <= a < b <= y for x, y in cuts)]
        with patch.object(type(owner._view), "asset", side_effect=AssertionError("media")):
            count = check_ranges(owner, "demo", windows, **options)
            length = check_duration(owner, "demo", windows, **options)
        assert count["totals"]["indexed_positions"] == len(expected) == 12
        ns = sum(b - a for a, b in expected) * 62500000
        assert length["totals"]["covered_ns_floor"] == length["totals"]["covered_ns_ceil"] == ns
```

公开对照需要原始授权文件、独立封包时钟和历史五帧特征。这里只保留分组汇总、选择方法、校验值和失败记录，不能靠上面的合成用例复原这些数据。

## Linux 回归与交接

在 `0a450e1` 按[现有步骤](INDEXED-RANGES.md#本轮回归与接续)运行项目 CPU 回归。并发解码时第二批第一次触及 180 秒上限，未登记为成功。原限时不变，减轻并发负载后，复用已完成的第一批并跑完余下三批。424 项中 423 项通过，隔离 PATH 中找不到 Node，1 项跳过。同机使用既有 Node 单独补测通过。重开后复用全部 4 批，队列模型调用为零。定向用例与回归有重叠，不另计入总数。上面的可变帧率示例也已从本文提取复跑。

这批没有触发托管 Windows 测试，没有使用家庭 GPU 或日常工作室，没有在新素材上确认语义准确率。当前改动只在项目实验。后续接手复查最新分支、PR #6、CI、交接和锁。下一轮语义试验需先固定目标与反例来源，避免复用本批得分选择阈值。
