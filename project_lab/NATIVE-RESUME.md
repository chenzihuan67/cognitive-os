# 恢复两组 Linux 实验

以独立、干净的实验目录为准。先核对实验分支、PR #6、锁与本机工作树。保留原环境中的改动，不在常驻 Studio 中回放。若有更晚的有效验收交接，只补未完成的阶段。

## 2026 年 12 月 28 日原生验收

**两组均已在云端 Linux CPU 通过。** [脱敏回执](NATIVE-RESULTS.json)把基础版本与补测分开。原目录停在 4ba59fd，未改动。独立副本按 0be00a0 的 14 个变更文件逐个核对 blob，再对照完整 Git 树。实际测试使用已有隔离解释器、合成素材和允许复验的公开时钟。

- 0be00a0 的 Node 控制用例 40 条通过。实际运行的五个阶段均返回 pass，采样检查 8,209 条、学习稳定性 51 条。两个单独的 Python 用例均实际运行。354 对公开时标用第一步返回的新 seal 复验，详见[逐对结果](SAMPLING-CHANGES.md)。合成协议示例碰巧给出了同一组合，另按整帧与声音的相对位置独立核实了方向。
- 同一版本的 Cognitive OS CPU 队列第 4 批 47/47，第 17 批 90/90，零跳过。队列断点重开与临时目录清理均通过。上述两个 Python 用例已包含在这两批中。
- 7c76c19 增补非空转写，8ccb908 提取共用夹具并补测切换。后者针对两项变更运行 2/2，不重复计入前一版本。真实合成影片导入、音轨解码、索引与临时 Studio，五个语段的时间和内容由测试替身给出，没有运行语音识别模型。
- 相邻的两个一秒片段共命中 3 条。跨越切点左右各一个采样的语段不能计入，恰好从总区间右端开始的另一条也不算。原票据不能改成合并区间。另行明确授权单一两秒区间后才返回 4 条。撤销已接受的转写报告不影响独立的声音报告。撤回来源后声音结果失效。
- 在同名的两个临时宿主项目之间，从转写预览切到整片声音时，旧确认关闭。第二项在授权到期时确认，返回 unavailable。两项均取消，面板清空。以脚本驱动面板输入，检查标题、计数、样本文字和标识的显示边界。没有测试家庭 Windows、GPU、日常工作台或整套回归。

单独复核新增两项可用以下命令。

```sh
python3 -B -m unittest -v \
  project_lab.test_studio_review.Sound.test_indexed_speech_at_touching_cuts_can_end_without_revoking_sound \
  project_lab.test_studio_review.Sound.test_switch_visible_speech_to_sound_then_expire_before_accepting
```

## 此前执行器不可用时的记录

从 5b7f9ad 接续。云端管理面报告已连接，实际 Linux 执行入口在进程创建前不可用。另一会话的定时触发已结束，未取得可核验的运行结果。不据此推断它是否执行了测试。

275c01a 的[调度检查](test_resume_checks.cjs)在隔离 V8 的内存目录中用合成回执通过 40 条断言。另用内存替身检查主入口的参数、进程信号、超时设置、退出状态和脱敏共 13 条。这里没有启动 Linux、Node、Python、工作室或 GPU，没有读取公开时钟缓存。原验收仍未通过实跑确认。合成转换数只用于验证识别逻辑。

## 运行与接续

使用现有实验 venv，确认 PATH 中的 python3 指向该 venv，隔离模式可直接导入实验需要的依赖。使用支持 Object.hasOwn 的近期 Node。所有命令均在独立副本根目录执行。

```sh
node project_lab/test_resume_checks.cjs
node project_lab/resume_checks.cjs "$PERCEPTION" "$CLOCKS"
```

只传两个明确授权的公开实验缓存的绝对路径。缺缓存时省去两个参数，前四阶段仍会执行。若上一轮已完成其余阶段，仅重跑待验项，例如 `node project_lab/resume_checks.cjs --only=replay "$PERCEPTION" "$CLOCKS"` 或 `node project_lab/resume_checks.cjs --only=grants`。不向程序提供任意命令、私有目录、媒体原件或历史回执。

|阶段|通过依据|
|---|---|
|sampling|原生 Node 采样测试与固定汇总、两套规则和各项范围相符|
|agreement|原生 Node 学习复核测试和 118 题的稳定性显示与封存计数相符|
|transition|单独运行采样转换 Python 测试，恰为一项，未跳过|
|grants|临时 Studio 同一合成片的整段声音与限时转写授权不可互换，重开、取消、撤回及禁止限时解码均由原测试验证|
|replay|核实原时钟和算法封存后以新 seal 运行第二个独立进程，核对 354 对与原汇总一致，五种转换须同时可行|

[原始协议](SAMPLING-CHANGES.md)中的 80 张表细分先后方向。向外只保留五类合计。合计不能逐列任选，原误判数等于转为重叠、转为缺口与持续误判三者之和。新增的缺口及重叠都不能来自负数个缺帧样本。该核验不能从旧汇总反推真实逐对变化。

程序只核对 69 个规定文件是否在位。PERCEPTION 下包括非学习组的 34 份 state-ref 参考时钟和两份完整的动作、声音标注。CLOCKS 下需 33 份取帧检查点。video_981 的参考时钟保留，帧数不匹配由原程序核实并排除。路径和内容绑定仍由原 Python 实验检查。没有缓存时不下载或重解码。

完整运行仅 pass 退出 0。单项通过为 selected_pass，不能充当整组通过。缺缓存、缺解释器、超时、跳过、异常及核对不符均不能通过。程序只返回阶段状态和必要计数。诊断个别失败时使用原实验的独立命令，勿把原始输出或本机路径写入公共交接。

## 受影响的 CPU 验收

具备依赖时再分别复用已有 CPU 队列和清理检查。第 4、17 批使用从零开始的下标 3、16。下列命令分别报告两个批次，避免一批异常遮住另一批。不当作全量回归。

```sh
python3 -I -B - <<'PY'
import json, sys
sys.path.insert(0, ".")
from media_lab import audit
from project_lab.regression import validate

failed = False
for number, module in [(4, "event_paths"), (17, "studio_review")]:
    try:
        if "project_lab.test_" + module not in audit.PROJECT_BATCHES[number - 1]:
            raise ValueError("batch changed")
        counts = validate(audit.run("project_lab", project_batch=number - 1))
        ok = counts["skipped"] == counts["expected_or_todo"] == 0
        print(json.dumps(dict(batch=number, passed=counts["passed"], total=counts["total"], ok=ok)))
        failed |= not ok
    except Exception:
        print(json.dumps(dict(batch=number, ok=False)))
        failed = True
sys.exit(int(failed))
PY
```

只记录真实提交、执行类型、阶段状态、通过或跳过数和获准的脱敏统计。未使用托管任务，不上传 Actions 产物。需要写回时按单写者协议再次核对和认领。
