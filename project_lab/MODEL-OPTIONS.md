# 本地模型预选与占用核对

[固定版本和文件](MODEL-OPTIONS.json) · [Linux 本地回归](MODEL-STORAGE-CHECKS.json) · [项目状态](SYSTEM-STATUS.md)

目前只核对了公开仓库的版本、文件名、逻辑长度和上游公布的 LFS SHA-256。未下载权重、启动服务或接入日常工作台。各组仓库的许可标签均为 Apache-2.0，正式采用前还需核对具体权重、附加文件和运行时条款。

| 拟比较用途 | 文件来源与快照 | 合计 GB |
|---|---|---:|
| 轻量文字与图片 | [mistralai/Ministral-3-3B-Instruct-2512-GGUF](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF/tree/eb599d408350ea2bb60452cb86be7c7b2fc28227) | 2.989 |
| 轻量视听 | [ggml-org/gemma-4-E2B-it-GGUF](https://huggingface.co/ggml-org/gemma-4-E2B-it-GGUF/tree/2a8538c2e2d4687953a86c422c7c623cfd022880) | 3.399 |
| 日常文字与图片 | [mistralai/Ministral-3-8B-Instruct-2512-GGUF](https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512-GGUF/tree/0102285ad796bd99af90f58de616092e5630e970) | 6.057 |
| 视听理解 | [ggml-org/gemma-4-12B-it-GGUF](https://huggingface.co/ggml-org/gemma-4-12B-it-GGUF/tree/501d13dba70e3c02b1b12c78fd9e6b08ad413960) | 7.379 |
| 文本推理与工具对照 | [ggml-org/gpt-oss-20b-GGUF](https://huggingface.co/ggml-org/gpt-oss-20b-GGUF/tree/41e8a94d15d62070b36cf4553a0250717ecf46b8) | 12.110 |
| 较大图文任务 | [ggml-org/gemma-4-26B-A4B-it-GGUF](https://huggingface.co/ggml-org/gemma-4-26B-A4B-it-GGUF/tree/1ca99aae748b4b01f609fa51eb23682ee5f00b85) | 15.425 |
| 单卡容量试验 | [ggml-org/gemma-4-31B-it-GGUF](https://huggingface.co/ggml-org/gemma-4-31B-it-GGUF/tree/f39d380138390ea246513ff0f087352f3cfc3a1b) | 18.802 |

全选共 13 件，66,159,205,664 字节，约 61.62 GiB。Ministral 选 Q4_K_M 与 BF16 投影文件，Gemma 选 Q4_0 与 Q8_0 投影文件，gpt-oss 选 MXFP4 文本模型。文件大小不含运行时、缓存和重复副本。空闲时不必加载任何模型。低功耗、日常和容量上限需要分别实测，文件小也不保证速度、低功耗或完整功能。

在 24 GiB 设备上，先以短上下文、单个模型和公开输入验证加载、正确性、显存峰值、卸载和故障退出，再考虑更大的上下文或模型。优先验证 [llama.cpp](https://github.com/ggml-org/llama.cpp) 的独立 GGUF 路径。图形客户端可另测 LM Studio。运行时、投影器和具体输入模态的兼容性需要逐项验证。候选用途不代表引擎已经支持音轨或连续视频。

Claude、OpenAI 与 Gemini 在线服务应单独列出，取决于账号、客户端权限、费用和用途授权。这里的本地 Gemma 和 gpt-oss 均不能证明商业服务可用。没有外发、计费回退或自动切换。

## 离线核对

在实验副本的仓库根目录运行。第一行仅显示计划，后两行由所有者显式指定一个专用且静止的平铺目录。示例目录需替换为实际的模型文件夹。

```sh
python -B -m project_lab.model_storage
python -B -m project_lab.model_storage --directory ./models --json
python -B -m project_lab.model_storage --directory ./models --verify
```

- 默认不查询模型目录。选定目录后只统计第一层，拒绝文件系统根目录。链接、子目录等只计跳过项目。未登记普通文件只统计数量和扫描时的逻辑总长度，统计期间文件变化可能影响总量。这里没有测量物理占用、可回收空间或其他目录。
- 文件名和大小都匹配时仍标为未校验。显式加 `--verify` 才逐块读取这些文件并与公布的摘要比对。只在七组全齐且匹配时返回 0。缺文件或不匹配返回 2，单组是否完整可看 JSON 中各自的 `verified`。摘要相符只表示字节匹配，无法判定内容可信。
- 尚未接入对话查询。没有递归扫描、自动安装、搬移、删除或持久化。将来面向聊天只应在明确授权下提供版本、用途和占用摘要，不能把个人路径、未登记文件名或原始文件发给模型。

在 8c9708b，CPU 队列第 16、11 批共 118 项通过，无跳过。另用小型合成目录验证计划、目录统计、缺件和缺参数四种命令行结果。未验证 Windows 或显卡占用。
