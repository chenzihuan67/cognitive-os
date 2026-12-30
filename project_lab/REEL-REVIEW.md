# 跨片画面空缺与双编码器同错

[参照验收](REEL-REVIEW.json) · [恢复后的实际对照](REEL-INTEGRATION.json) · [片段权限](INTERIOR-GAPS.md) · [公开试学记录](OWNER-CONTROLS.md)

补验结果见本文末尾。

在实验分支 96fc1ca 上，两个独立的离线小工具只使用已有公开计数和合成时标。云端 Linux 命令入口返回 HTTP 502。本轮在独立内存目录内用 V8 和受限的 CommonJS 加载器执行了脚本、两组测试和两个主入口。未验证 Node 命令行、Python 工作室、家庭显卡或 Windows。未向日常项目写入结果，未重训、重选样本或调用任何模型。

## 两个编码器同意时也会出错

[复核程序](agreement_review.cjs)读取固定的 [四组 92 题](OWNER-CONTROLS.json)和[同题变化](CUE-TRANSFER.json)。它逐格核对双侧结果、各自的正确、错误和暂缓数，分开计算两侧都错且答案不同、同答却错及其他冲突。只有同一个非空标签出错才计入同答却错。额外暂缓的来源总数必须和普通、严格两组之差一致。

| 阶段与规则 | 已答 | 同答却错 | 暂缓 | 暂缓中双侧均作答但冲突 |
|---|---:|---:|---:|---:|
| 增补前普通 | 28 | 13 | 64 | 2 |
| 增补前严格 | 15 | 6 | 77 | 0 |
| 增补后普通 | 27 | 6 | 65 | 13 |
| 增补后严格 | 16 | 6 | 76 | 10 |

严格规则下，增补后 single 组 32 题只答 6 题，5 题同答却错。patterns 组 12 题全暂缓，没有可计算的已答错误率。不同阶段与规则使用同一批题，不累加分母。

分组总数本身只能限制持续错误的范围。每组两次分别错 x 和 y 题、共 n 题，持续错误数至少为 max(0, x + y − n)，至多为 min(x, y)。四组相加，严格规则为 0 至 4 题。再对照已经封存的转换表，实际有 3 题持续错误，3 题由错转暂缓，3 题由暂缓转错，0 题由错转对。不能由此推断两次的错误标签完全相同，也不能用这些结果挑教学样例。

[31 个断言](test_agreement_review.cjs)含两侧都错但答案不同的合成正例，以及保持行列总数却超出组内上限的反例。程序只校验计数关系与已存来源标识，不能鉴别来源真实性。文件版本另按 GitHub blob 核对。公开样例回顾没有接入私人报告。

## 同一时间轴，两片素材各自判断

[独立参照](reel_reference.cjs)把每个刻度标上素材、剪辑窗口和授权区间。只有完全位于同一组刻度的帧才点亮画面。时标自身必须在同一区间内，只有画面无交集且两侧各有本段完整帧才计内部空缺。其他片段或相邻许可的帧不提供支持。

[合成素材](REEL-FIXTURES.json)各长 16 刻度，左片保留 [0,2)、[4,6)、[14,16)，右片保留 [0,2)、[10,12)、[14,16)。每片用 [2,4) 和 [12,14) 两条时标。在全局第 15、17 刻度分别切断左右边缘帧。下表为内部空缺数。所有组合都有四条完整时标且都与帧无正时长交集。

| 剪辑切点与许可切点 | 无 | 15 | 17 | 15、17 |
|---|---:|---:|---:|---:|
| 无 | 4 | 3 | 3 | 2 |
| 15 | 3 | 3 | 2 | 2 |
| 17 | 3 | 2 | 3 | 2 |
| 15、17 | 2 | 2 | 2 | 2 |

[792 个参照断言](test_reel_reference.cjs)包括上述 16 组、每片无切点或任选一个内切点的 256 种排列、跨片与逐片计数可加性、穿过时标的切口、局部授权缺失和局部重叠。只验证参照，不计作 Python 产品通过。

## 初次交接时的待验收项（下方已补验）

下列命令供有本地 Node 环境的后续开发复核，不需要向家庭设备下发。加载器和夹具都是离线的，无需安装新包。

```sh
node project_lab/agreement_review.cjs
node project_lab/test_agreement_review.cjs
node project_lab/reel_reference.cjs
node project_lab/test_reel_reference.cjs
```

- 命令入口可用时，先按已回读的最新实验 HEAD 恢复隔离副本。旧 Linux 副本可能仍在 0fc8765。不要重置有改动的目录。
- 对照导出的 boundaries，按 rate 将 cuts 作为全局窗口，grants 作为各片局部许可。用 Python 的 reel_coverage、coverage 和 Cues 核对单片、跨片、字幕、转写、单独许可及取消。不要直接把参照程序的输出当成实际值。
- 补查已声明但未命中窗口的素材在跨片报告显示时撤回，以及同目录同修订恢复后的旧申请。不得打开原片补帧，授权不足须暂缓。

## Linux 执行恢复后的补验

实验提交 e9fdba7。恢复时先确认旧目录干净，从 0fc8765 快进至 e7c9eb5 并对照完整 Git 树。Node v24.22.3 的两个离线主入口及两组脚本均执行成功。31 和 792 为同一批断言在 Node 中复验，不额外累加。

- **独立时标对照**。16 组接缝组合，另对每片的 16 种切口选择分别施加全局切点、素材局部切点或两者同时施加。共 784 行输入，按实际窗口和授权区间去重后每频道 772 组。对每组分别检查 Python 跨片投影、Python 逐片统计相加及独立 Node 刻度参照。字幕与转写两频道均无差异。这里的素材字典和转写时标为合成输入，未调用转写模型。
- **使用真实封装的合成视频**。两个 8 帧每秒的 MP4 各长一秒，分别在第 2 和第 5 帧改变亮度（从 0 计数）。首次因两个字幕附件字节相同被既有去重逻辑拒绝。改用不同占位文字，保留完全相同的时标，不修改去重规则。经 PyAV 建立索引后，复核期间禁止读取原片或回退解码。四次本地工作室复核按无切点、15、17 和两侧同时切分的顺序显示 4、3、3、2 条内部空缺。全部以模拟拒绝结束，未提交统计。
- **权限变化**。在临时 Studio 展示只落在第一片的报告。保持同一修订并迁回原路径后，旧确认和旧申请均被拒绝。新申请仍只计第一片。显示新报告时撤回未命中窗口的第二片，确认再次被拒绝，两个宿主标记均取消。已撤回的素材不能继续作为定位依据。
- **试学显示**。普通和严格同时答错的提示只用于双编码器配对复核。严格规则已逐题验证只能保留普通答案或暂缓。增补后严格模式错误数包含新类别误答，不等于跨两次持续错误。Linux 伪终端另用已封存 26 题的计数核对一条共同错误提示。该组没有并入 92 题，不代表重新推理。全暂缓时不计算已答正确率。
- 第 11 和 17 批分别通过 68 和 86 项，无失败或跳过，CPU 日志分类均经中断接续和临时目录清理。共登记 782 项，只执行以上两批。未修改常驻工作台或使用 Windows 与家庭显卡。

复核固定边界可在已有实验环境运行以下命令。

```sh
python -B -m unittest project_lab.test_reel_coverage.CueSeams project_lab.test_studio_review.FrameBreakdown project_lab.test_studio_review.DisplayLimits project_lab.test_studio_review.AnswerCoverage
```

### 重现跨实现对照

在仓库根目录、已有 Python 依赖和 Node 的隔离副本中执行。脚本只生成合成时间轴，逐项核对去重后的计数。输出依次为频道、不同输入组数和按内部空缺数分组的频次。

```sh
python -B - <<'PY'
import json
import subprocess
from collections import Counter
from project_lab.test_reel_coverage import CueSeams

driver = """
const { boundaries, request } = require("./project_lab/reel_reference.cjs");
const rows = boundaries();
for (let a=0; a<16; a++) for (let b=0; b<16; b++) {
  const m = [...(a ? [a] : []), ...(b ? [16+b] : [])];
  rows.push(request(m, []), request([], m), request(m, m));
}
console.log(JSON.stringify(rows));
"""
rows = json.loads(subprocess.check_output(["node", "-e", driver], timeout=15))
case = CueSeams("test_all_edge_splits_never_borrow_from_the_neighbor")
case.setUp()
for channel in ("subtitle", "speech"):
    seen, hist = set(), Counter()
    for row in rows:
        key = json.dumps([row["cuts"], row["grants"]])
        if key in seen:
            continue
        seen.add(key)
        got = case.compare(row["cuts"], row["grants"], channel)
        case.assertEqual(got, row["expected"])
        hist[got["interior_gap_cues"]] += 1
    case.assertEqual(len(seen), 772)
    print(channel, len(seen), sorted(hist.items()))
PY
```
