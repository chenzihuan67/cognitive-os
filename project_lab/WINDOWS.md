# 一个入口验证项目、学习、视频与设备

**当前单入口归档和校验值见[最新验收](GROWTH.md#本轮验收)。下方 63b08f5 仅供复现早期试验。**

适用 Windows 11 x64，已安装 CPython 3.14 x64 和 pip。只使用合成资料。这个包不接触日常项目和素材库，不接收远程任务，不发送结果，不使用模型账号。由操作者自愿在自己的电脑上打开。无需管理员权限或常驻进程。此前的个人回执槽保持不变。

从最新实验运行中下载 **Cognitive-OS-Windows-Vision**，完整解压到本机可写的新文件夹。打开唯一的 **Check-Windows.cmd** 即可。包内有模型和 11 个依赖，前置校验检查缺失、篡改及计划外文件，随后仅用本地压缩包和固定散列安装到临时目录。解压目录之外的启动器、Python 安装和操作系统仍需可信。文件清单用于检出错误，不能替代发布者签名。

| 回执字段 | 如何判读 |
|---|---|
| `workbench.local` | 基础媒体套件、CPU 推理、真实分数复用、校对撤回、短时运动、项目恢复、离线核对页和临时清理都通过 |
| `workbench.rtx3090_project` | 确认唯一 RTX 3090，DirectML 节点执行证明有效，32 帧与 CPU 对照达标，且复用 GPU 产生的分数完成项目检索、替换和撤回 |
| `workbench.complete` | 两者都通过。仅看进程退出码不能确认显卡 |

结果在解压目录新建的 `media-result-*.json`。不覆盖旧报告。若设备繁忙，最多等 20 分钟，不会关游戏或强制占用显卡。临时目录正常退出后清理，强制关闭可能留下临时文件。保留所需报告然后删除解压目录即卸载。没有更改稳定版。显卡不符合条件时，其余 CPU 工作仍继续。

## 实际核验了什么

1. 使用已有的 MobileNetV2 分类图运行两段视频的 32 帧。以输入张量的摘要回查分数，未见输入、相同输入却输出矛盾都会被拒绝。项目抽取 7 帧，另外用两个同源 PNG 当参考。这是检查数据流的固定样例，不能证明视频问答准确率。
2. 每个设备单独建立索引，先做两项，再恢复。查两张图，改用已有颜色网格提取器，查两张图，再切回原模型并查两张图。必须仍匹配对应的参考、目标帧、字幕。第二名允许变化并单独计数，切回原模型时整组结果也必须还原。这六次查询不重算模型。撤去源视频后，两组旧引用都不得刷新。
3. 单独验证两点跟踪的 7 帧空缺、相反学习示例与撤回、目录损坏恢复、合成核对页。某项失败会保留未确认状态并继续其余项目。程序不会修改核心记忆、批准私人导入或启动云服务。
4. 另在独立目录仅保留视听插件，检索并撤回文字，运行原 CPU 32 帧基线。确认无需安装项目插件。原媒体构建方式仍可独立使用。

## 可复验记录

[代码](https://github.com/chenzihuan67/cognitive-os/tree/63b08f591108a2ffcc0e036496015958f7a003c7) · [证据](WINDOWS.json) · [包内说明](WINDOWS-OFFLINE.txt)

云端 Linux 构建的离线 ZIP 重新解压核验了 128 个文件及唯一启动入口，解压目录中的代码在限制网络的进程中使用 Linux 二进制依赖实测。运行时报告 ONNX 设备标识无法持久化，使用内存标识。第一次 GitHub 工作流因为 YAML 中 pip 参数末尾的冒号无法解析，已改为分行命令。Windows 由 GitHub 托管环境从同一代码构建并实际启动，对应压缩包和本地压缩包分开记录摘要。Windows CPU 通过不能替代家庭 3090 实测。

不自动更换现有设备后端。[微软 DirectML 说明](https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html)注明该后端处于维护阶段，新功能转向 [Windows ML](https://learn.microsoft.com/en-us/windows/ai/new-windows-ml/overview)。保留顺序执行、关闭内存模式优化、禁止 CPU 回落和 [运行时分析](https://onnxruntime.ai/docs/performance/tune-performance/profiling-tools.html)。将来替换后端仍需独立证明设备执行和结果。沿用 [pip 散列核验](https://pip.pypa.io/en/stable/topics/secure-installs/) 和二进制离线安装。原包内部许可、第三方通知及 MobileNet 许可保留，PyAV 和 OpenCV 内含 FFmpeg，若另行分发应复核[具体构建的许可与源码义务](https://ffmpeg.org/legal.html)。

- [本次托管 Windows 构建](https://github.com/chenzihuan67/cognitive-os/actions/runs/52044335352/artifacts/17949881462) 按工作流保留 30 天，下载可能需要个人 GitHub 登录。归档的 SHA-256 为 `7895f21ef09fc79bdac94fa82fa9824a4e22cfdcfa733d4ded6c166d8b371ac9`。
- Linux 组装的对应离线 ZIP 大小为 143,651,115 字节，SHA-256 为 `b4b892dc92c60d29132563020096336a2ad0350028c83879e2a95897ce375a80`。从这份 ZIP 解压的副本通过 7 帧检索复用、两个参考样本和四组项目检查。等长改写、文件改名、额外启动器都被拦住。旧报告中写入的成功字段无法使本轮通过。
