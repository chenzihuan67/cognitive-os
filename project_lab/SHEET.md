# 把视频标记做成本地核对页

在仓库根目录使用有现成视听依赖的 Python。第一条命令用合成视频生成演示，输出到新的 example 目录。用本地浏览器打开其中的 index.html 即可。去掉输出参数可在临时目录自检并清理。

```sh
python -B -m project_lab.sheet_trial --out example
```

对于**受信任的公开实验项目**，以下写法导出两条选定标记。使用项目当前的版本、资料编号、单元编号及修订号。输出必须是项目外从未存在的新目录。相邻画面和文字字段默认关闭。

```sh
python -B -m project_lab "$ROOT" --expected "$HEAD" sheet "$OUT" --mark "$ITEM" 3 0 --mark "$ITEM" 8 1
```

- 每次 1 到 8 条标记，只允许当前项目中同一用途的活动视频。片段按第一次出现排序，片段内按显示时间排序。对每条标记取与时间区间相交的第一帧、覆盖时间中点的帧以及最后一帧。采用左闭右开区间，重复位置合为一张图。每个视频只解码一次。页面帧号是片段内从 0 开始的显示序号，不用平均帧率倒推。
- `--neighbors` 额外导出标记外前后一帧，绝不跨片段。只有明确使用 `--include-text` 时才输出本次选择的当前文字。字幕可以直接选，转写、图像和 OCR 要先校对。双向控制字符等以码位表示，候选、来源与已校对分别标明。图像本身仍可能包含文字和人物。
- 这里产生**独立的明文副本**，没有自动同步和自动撤回。校验快照、内容和视频时钟，写文件前重新验证当前权限，并在同一事务中发布。需要本地支持硬链接的卷。中途断电可能留下暂存目录，之前已经授权生成的副本也可能仍能读取。删除副本由本地所有者控制，不能依靠撤回原件删除它。没有授予私人资料使用权限。
- 生成页只包含受限尺寸 JPEG、页内样式和转义的说明，不含脚本、链接、表单、音轨、源文件名或项目路径。静态样式使用内容摘要。页内内容安全策略仅允许内嵌图片和指定样式。摘要用作一致性检查，不证明网页未被外部替换。

## 验证

[实现 55f4bac](https://github.com/chenzihuan67/cognitive-os/commit/55f4bac97487af0ede800e6f5a3ea9a8cd8c2340) · [证据](SHEET.json) · [托管测试](https://github.com/chenzihuan67/cognitive-os/actions/runs/52038078007)

- 合成视频三段 72 帧，核对全程播放摘要、九幅图以及字幕更正后旧句不再导出。另测单帧标记、跨段边界、旋转、变帧时长、不同用途、旧修订、同名目标、输出中断以及解码期间撤回。
- 在独立离线 Chromium 进程中加载生成的 HTML 内容，检查 320、390、768、1240 像素宽度。普通九图页与含双向控制符、标签和超长文字的五图页均显示全部图片，未观察到外部请求、横向溢出或脚本执行。托管浏览器策略拦截本地文件 URL，所以这只验证内容渲染，没有在家庭电脑双击打开。
- 复用 [PyAV](https://pyav.org/)、已有播放时钟、[Pillow](https://pillow.readthedocs.io/en/stable/reference/ImageOps.html)、[html.escape](https://docs.python.org/3/library/html.html) 和内容存储校验。查阅 [FFmpeg tile](https://ffmpeg.org/ffmpeg-filters.html#tile)、[PySceneDetect 选帧源码](https://github.com/Breakthrough/PySceneDetect/blob/main/scenedetect/output/image.py)（BSD 三条款）和 [vcsi](https://github.com/amietn/vcsi)（MIT）。项目已按时间轴验证所有帧，直接复用当前解码过程能避免二次寻址和向第三方工具传入文件路径。参考 [vcsi 路径歧义反馈](https://github.com/amietn/vcsi/issues/145) 与 [PySceneDetect 空场景报错记录](https://github.com/Breakthrough/PySceneDetect/issues/653)，拒绝空列表和 URL 输入。文本安全、图文对应分别参考 [OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html) 与 [W3C](https://www.w3.org/WAI/tutorials/images/complex/)。
- 使用[逐点试验同一验证集](POINTS.md)的 video_9375 和 video_10717，在两条实际视频上分别附加一条从 2.211 到 9.321 秒的测试字幕。解码 353 和 632 帧，五个位置分别为 65、66、173、279、280 和 65、66、172、279、280。与独立 ffprobe 时间逐项吻合。用 FFmpeg 从原始文件独立按帧号取出的 RGB 缩略图与页面 JPEG 相比，单帧平均绝对差最高为 2.26 / 255。两段中点相差一帧，不能直接拿另一条视频的帧序号套用。未发布任何原始帧。
- Ubuntu 3.12 和托管 Windows 3.14 各完成 113 项视听、223 项项目测试，包括运动控制和合成页面。另用 Cognitive OS 的 CPU 队列完成视听 113 项和项目 222 项，队列环境缺少 Node 跳过的 1 项单独通过。四批回归第一次完成一批、恢复复用一批再执行三批，最后仅检查缓存。
