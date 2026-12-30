# 让草稿中的一行指向具体资料

[项目入口](README.md) · [原有来源清单](CITATIONS.md) · [核对页](SHEET.md) · [本轮记录](LINKS.json)

在受信任的公开实验项目中，所有者可以把一条草稿和几处来源临时放在一起。例如选中“背包朝哪边移动？”这句话，用影片上已经校正的字幕定位，查看起始、中间、末尾三帧。更正过的文字由当前项目读取。只保存位置时，问题和答案均不写入关联文件。

## 看示例

已有[视听实验依赖](../media_lab/README.md)的环境在仓库根运行下面一条。目录必须是新的，演示只使用生成的校准图形。省略输出目录则检查后自动清理。它也已包含在 Windows 单入口项目检查中。

```sh
python -B -m project_lab.sheet_trial --out local-review
```

生成的 `local-review/index.html` 含明文和九张缩略图。它是独立副本，撤回项目内资料后仍然可读。用完单独删除。不要用私人内容或把项目文件交给外部服务。

## 自选关联

1. 在同一项目和用途导入草稿 TXT 与来源。用现有的 `cite` 或 `lookup` 返回的 `sources` 字段选定证据。一个标记由条目 ID、单元和当前修订号组成。原稿中空白行也占字符位置，只有非空行分配单元号。
2. 用 `bind-note` 把一行和一至八个已选标记关联，保存返回的 JSON。不能引用草稿本身。结果里没有答案、原路径或自动提取的事实。项目、资料、修订和排列顺序由摘要绑定。摘要可重算，不能证明授权或防范拥有项目写入权的恶意程序。
3. `linked-notes` 一次读取同一份草稿的不超过八行，每行一次。它会重新核对当前项目版本、所有源文件摘要和用途。输出为按原稿顺序排列的 W3C AnnotationPage。保留原始文本位置、整图或时间及区域，校正后的文字不会被反写为原稿。JSON-LD 中的标准标识仅作标识使用。外部解析器应固定本地上下文并禁网。
4. `note-sheet` 只接受时间可定位到视频的来源。合计至多八个不同标记。多个问题共用一处证据时只解码一次。混有独立图片、普通文本、单独音轨等来源则拒绝导出整页。默认省略正文，画面本身仍可能有文字。显式加 `--include-text` 才写出当前问题和字幕或经校对的说明。写文件前再次核对实时快照。
5. 任意保存操作后，旧版关联不能直接打开。项目所有者可在新版本下明确调用 `refresh-note` 更新一个关联。要求相关完整条目仍活动且内容和历史一致。修改了相关条目的其他段落也需要重新选择。暂停和永久撤回都会拦截，恢复后要重新核对，不能按相同句子自动跳到另一个地方。已有明文副本不受控制。

以下示意使用 POSIX shell、UTF-8 和独立的空工作目录。变量来自同一个公开项目。文件重定向前启用防覆盖。单元与修订号要用当前真实值。

```sh
set -C
python -B -m project_lab "$ROOT" --expected "$HEAD" cite public --mark "$VIDEO" "$UNIT" "$REV" > sources.json
python -B -m project_lab "$ROOT" --expected "$HEAD" bind-note public "$DRAFT" 0 0 sources.json > note.json
python -B -m project_lab "$ROOT" --expected "$HEAD" linked-notes public note.json > page.json
python -B -m project_lab "$ROOT" --expected "$HEAD" note-sheet public new-folder note.json --include-text
```

## 选择和验证

- [Zotero Notes](https://www.zotero.org/support/notes) 提供笔记和来源之间的定位思路。[Hypothesis](https://github.com/hypothesis/client/blob/main/src/annotator/anchoring/html.ts) 支持多种网页定位。对有重复句的本地资料，要求明确重选更容易发现资料已换版。[Quarto](https://quarto.org/docs/authoring/cross-references.html) 适于成稿排版，暂时无需引入发布工具链。
- 直接采用 [W3C 标注模型](https://www.w3.org/TR/annotation-model/) 的 linking 动机。目标是草稿原文的一行，正文资源是选定来源。它表达人工选定的关联，不能证明内容属实、因果关系或作者身份。解析结果不充当项目读取凭证。复用了原有校验、解码、帧选择、CSS 摘要策略和原子发布逻辑。
- 独立检查使用固定 W3C 上下文、Linux 禁网进程和 RDFLib 7.6.0。两条标注有四处来源，含文本、图片、两个视频定位，解析为 48 个三元组。核对了目标字符范围、关联方向、来源和时间片段。Chromium 在 320、390、768、1240 像素宽度下离线加载生成的 HTML 内容，九张图均解码，无页面外发请求、水平溢出或脚本。没有用家庭电脑双击验证。
- 初次转义测试期望从原始字幕读回标签。实际导入器已将它转为纯文本，改用带字面标签的校正值检验导出。另测同句重复、跨用途、移交、暂停后恢复、永久撤回、改写一行、解码结束时撤回草稿，以及只在一次事务内共享文件校验。只有公开实验目录可用。没有调用正式的工作台、编辑用户原稿或写入长期记忆。
- 交叉组合试验让草稿和来源各自取保持、暂停、恢复、撤回、修改选中行、修改另一行六种状态。36 组中只有双方都没变时可直接打开。显式更新后只允许双方未变或已原样恢复的 4 组。其余 32 组均拒绝。含混合换行和重复句的 72 处位置均匹配独立计算。
- 本机由 Cognitive OS CPU 任务分批执行 273 项项目测试。272 通过，批次环境缺少 Node 路径的一项在完整环境单独通过。113 项视听测试全部通过。第二批复用第一批，完成后重启只读取四组记录。校验过程没调用生成模型。
- 对同一份标注图分别进行 JSON-LD、N-Triples、Turtle 序列化后重新读入，三次均保留 48 个三元组，逐次通过图同构检查。它验证本样例的关联关系，不能证明任意外部阅读器均能正确定位本地资料。

本轮离线包对应 `5f74c1c`。Linux 组装的 129 文件 ZIP 已重新解压核验，SHA-256 为 `727b6fd61777d2805a4e366c8b0e7f0732ee37c07246776cede0325337e79e27`。单独由[托管 Windows 生成的归档](https://github.com/chenzihuan67/cognitive-os/actions/runs/52045442996/artifacts/17950162007) 的 SHA-256 为 `dd893bb4366ae3192480196e48832ff4a03887363aa0028a59a65a372448886b`。两者的构建环境不同，下载校验不能混用。家庭 3090 没有参加本次验收。
