# 已知同源的资料只能贡献一份支持

一段录像切成七段，仍只来自一次录制。两种裁图也可能来自同一帧。原先不同的条目可以互相提供支持，完全相同的语音采样和非常近似的视觉向量才会被另外去重。现在可将已知相关的条目合组，并把这个约束带到替换后的索引、独立读取器和迁移后的项目。

**没有分组不代表来源独立。** 对没有线索的旧材料仍沿用原有保守检查。此功能无法识别所有翻拍、剪辑、重编码或文字改写。它不判断作者、人物身份、版权或内容真伪。

## 直接使用

项目仍按[原来的本地命令](README.md)提供根目录和本机已核对的版本。操作针对同一项目、同一用途的活动资料。所有 ID 都由本地持有人选择。

| 命令 | 效果 |
|---|---|
| `add-recording ORIGINAL.frames --part A.mp4 A.srt --part B.mp4 B.srt` | 一次导入整段录像。每个视频可省略字幕。逐帧核对[从未切分原片独立生成的参照文件](REEL.md)后，在一次事务里保存全部新条目和同源关系。可用 `--scope` 指定用途 |
| `relate A B --preview --term 蓝海站` | 在临时副本上检查原句与指定词语的建议变化。按条目和单元去重汇总。不运行视觉模型，不替持有人决定同源 |
| `relate A B` | 明确声明已知同源。提供 `--reference DIGEST` 则还要求给定顺序的画面与完整参照一致。两种操作都不会自动改正文句 |
| `origins A` | 查看所属组的活动成员、来源变更方式和版本。没有主动返回历史分组标识或暂停资料 ID |
| `separate A B --preview` | 查看解组会停用的教学授权和失效的画面引用计数，另可加 `--term` |
| `separate A B` | 对全组解组。保留原有校对，但停止原有文字教学授权，递增已标记画面的修订号。以后要使用这些示例，必须明确选择新的版本 |

- 新导入先在独立内存 SQLite 校验，不向项目写中途记录。要求所有资产是新的，不接受已经撤回、暂停、重复或部分入库的材料。未完成时先用 `head` 核对当前项目，已提交的批次不会再次追加。旧版本在写入前失效。一次提交不代表物理擦除或断电恢复保证。
- 明确同源的文字只计一份支持，目标所在组不能支持目标。仍需至少两组，词语迁移另需不同语境。任何当前反例都继续否决建议。语音同时考虑完整轨道的 16 kHz 单声道 PCM 相等关系，沿活动材料形成的间接联系也会合并。无可核实录音标记的语音不投票。暂停或撤回会改变活动关系，不能用当前结果推断过去的状态。
- 已有两条视觉建议路径都检查复核版本与来源。目标与示例同源、多个示例来自同一组时拒绝本次组合，避免自动挑选有利的样例。标签含义仍需复核。没有微调模型或写入核心记忆。
- 重新分组需选齐原组全部未撤回的成员。组内有暂停项时不允许改组。合并后再拆开会变成独立条目，不能自动恢复之前任意复杂的分组。每个条目最多保存 64 次分组变更。超限或无法追加停教修订时回滚。
- `origins` 可选历史字段保存在现有实验清单中，含操作类型和随机关联值，不保存原片路径或参照摘要。导出包仍含关系、明文和原件，按敏感程度保管。旧版严格 Python 读取器可能拒绝含新字段的包。更新后的独立 [Python](../media_lab/portable.py) 和 [Node](../media_lab/read-export.mjs) 读取器均能处理，Node 用 `node read-export.mjs 绝对目录 当前凭据 --origins 条目ID`。活动成员不因导出成为原项目的写入者。已导出副本无法由源项目撤回。

## 复核与反例

[代码 abc6660](https://github.com/chenzihuan67/cognitive-os/commit/abc666011f36846e52d216df622bbb0dc86aae09) · [实测汇总](ORIGINS.json) · [工作流](https://github.com/chenzihuan67/cognitive-os/actions/runs/52023989611)

- **分段视频**。使用同一合成录像的前三段，在每段添加同一个地名和不同上下文。前两段设定同一更正。第三段原先可收到一条原句建议和两条词语建议，其中一条与原句落在相同单元。声明同源后三者均为零。另用新命令一次导入七段、4,320 帧，版本只前进一次。前两段获得更正后同源材料没有收到建议。重复使用旧版本被拒绝。
- **语音**。取原有 cue0 的合成音轨，用原音量、75% 和 50% 生成三个 WAV。完整 PCM 摘要均不同。固定的本地 tiny 转写在三条中均把“九点开门”记为“酒店开门”。前两条校对后会给第三条一份建议。预览判断将移除一条，实际也移除一条。三次推理处理同一段语音，不能视为三份自然语音测试。
- **视觉**。从[既有固定样本](transfer.json)的两个支持类别各用第一张，生成各取 90% 宽的左右裁图，以及未裁图。以裁图为示例时，每种编码器的两种建议算法各为两张原图给出了建议。声明同源后，SigLIP 2 与 OpenCLIP 的两条路径均拒绝这两组问题。每种编码器初始计算 6 张，复用全部 6 个索引，后续额外推理次数为零。仅测已知关系，不代表算法能自动发现同源。来源为 [DeepMind Perception Test](https://github.com/google-deepmind/perception_test)，Copyright 2022 DeepMind Technologies Limited，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，本地处理，未发布素材。
- **兼容与异常**。导出另一个四条目的项目，其中一条已暂停。移除原项目后，独立 Node 进程核对 3 个活动项，结果全部一致。被暂停的标识没有出现在导出清单，读取也被拒绝。另造删除半边分组转移的错误包，重算摘要后 Python 与 Node 均拒绝。这验证了清单一致性，不能抵御有权同时替换清单和可信凭据的人。还检查了并发更正、提交前抛错、撤回、修订容量已满和换目录时的行为。
- **回归**。Cognitive OS 本地受限队列完成视频 113 项，项目 129 项中 128 通过、1 跳过。该队列的 PATH 不含 Node。独立环境补跑该项通过，Windows 2022 和 Ubuntu 的托管日志亦逐项确认了该测试通过。未对个人设备、私人资料或商业模型发起请求。
- **剩余边界**。原有低层逐个导入接口无法猜测全部同源关系。持有人把已知同源的资料错当独立来源仍会高估支持。原片参照只覆盖标准化显示帧，不证明音轨、字幕或其他关联资料真实同源。该关系在学习时只用于减少支持。拆组需谨慎，特别是拆分后旧的拒绝条件也可能变化。

## 依据与复现

参考 [W3C PROV 来源和派生关系](https://www.w3.org/TR/prov-primer/) 与 [scikit-learn 按组隔离样本](https://scikit-learn.org/stable/modules/cross_validation.html#cross-validation-iterators-for-grouped-data) 及其[测试](https://github.com/scikit-learn/scikit-learn/blob/main/sklearn/model_selection/tests/test_split.py)。复用原项目的 SQLite 事务、临时会话、核对版本和影响预览。这里没有引入完整的溯源图服务或新的模型依赖。核对过 [VideoHash](https://github.com/akamhy/videohash) 的使用限制，该项目明确说明不能判断一段视频是否是另一段的组成部分。[ISCC](https://github.com/iscc/iscc-core) 等相似度标识也不能独立证明拍摄来源。

```sh
python -B -m unittest project_lab.test_origins project_lab.test_visual
python -B -m media_lab.audit --suite project_lab
python -B -m media_lab.audit --suite media_lab
```

已有[异样本实验](TRANSFER.md)的本地权重和公开中间帧时，可在独立的 Linux CPU 环境使用以下命令复核裁图试验。不会下载安装模型。

```sh
python -B -m project_lab.origin_trial "$DATA" "$MODELS" siglip
python -B -m project_lab.origin_trial "$DATA" "$MODELS" openclip32
```
