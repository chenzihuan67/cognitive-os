# Cognitive OS · 多模态资料实验插件

只供受信的公开测试文件和合成样本使用。请勿导入私人或来源不明的文件。所有目录都由本机操作者选定，不提供网络服务或后台任务。独立目录隔离不了同一系统账户的权限。未接入生产实例。

从仓库根目录运行。以 Python 3.12 Linux x64 或 3.14 Windows x64 的独立环境为例，先安装 requirements-public.txt 中固定摘要的四个二进制包。纯文本、人工更正、撤回与冷读取只需 Python 3.11+ 标准库和支持 FTS5 的 SQLite。

```sh
python -I -B -m pip install --only-binary=:all: --require-hashes --no-deps -r media_lab/requirements-public.txt
python -B -m unittest discover -s media_lab -v
python -B -m media_lab.progressive
python -B -m media_lab /tmp/public-lab init
python -B -m media_lab /tmp/public-lab add /tmp/example.mp4 --subtitles /tmp/example.srt --scope travel
python -B -m media_lab /tmp/public-lab find 出发
python -B -m media_lab /tmp/public-lab after 出发 到达
python -B -m media_lab /tmp/public-lab export /tmp/portable-copy
```

对话或模型不能选库。仅在本机使用受信目录，不接受链接或上级路径。find 返回来源 ID、单元号、修订及原始半开时间区间。时间单位为后两项的比值。correct 使用当前修订号做比较更新，加 --teach 才能给同范围同通道的相同原词提供建议。两个不同来源同意才在 find --suggest 中展示，当前更正冲突即停止建议。withdraw 使相应来源、缓存和支持票失效。导出件是明文独立副本，撤回不会远程擦除。

只复制 portable.py 即可用标准库独立读取。用当前可信来源的 head 作 --expected，与备份一起存放的旧值无法防止整机回滚。恢复到新的空目录时，restore 也要求同一凭据。单个旧凭据无法代表现行授权。不要将该实验用于私人授权。

```sh
python -I -S -B media_lab/portable.py /tmp/portable-copy --expected CURRENT_HEAD --find 出发
python -B -m media_lab /tmp/new-lab restore /tmp/portable-copy --expected CURRENT_HEAD
```

关闭实验和删除代码目录即可卸载插件。自行保存的公开样本、测试库或导出件独立存在，卸载过程不触碰它们。生成模型、联网、自动替换、训练和对核心记忆写入均未启用。
