# 恢复两组 Linux 实验

以独立、干净的实验目录为准。先核对实验分支、PR #6、锁与本机工作树。保留原环境中的改动，不在常驻 Studio 中回放。若有更晚的有效验收交接，只补未完成的阶段。

## 本次证据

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
