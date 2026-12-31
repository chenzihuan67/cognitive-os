# 两个项目可以在同一段视频上临时试学

只用受信任的公开样例。一个上下文有自己的 SQLite 内存库、项目随机标识和用途。关掉这次试学后，没有恢复入口。需要跨天保存、导出、手工确认或回收恢复时，另用[持久项目](README.md)。已经显式确认的独立校对可能在教师示例撤回后继续有效。临时试学适合需要随依据一起消失的候选。

在仓库根目录用已有媒体环境执行 `python -B -m project_lab.scratch_trial`。程序合成三段带字幕的短片，两个线程对同样的前两段给出不同站名，分别核对第三段的建议及三条时间证据。再交叉交换引用，只从一侧撤回一条例子。预期两次跨项目请求被阻止，最后的建议数为 0 和 1，没有自动改写。

只用 Python 3.11+ 标准库和支持 FTS5 trigram 的 SQLite，也可以试文字。

```python
from project_lab.scratch import temporary

with temporary("demo") as book:
    keys = []
    for i, s in enumerate(("next Echo", "Echo station", "near Echo")):
        k = book.add("txt", s.encode(), expected=book.current)
        keys.append(k)
        if i < 2:
            book.edit(k, 0, 0, s.replace("Echo", "North"), teach=True,
                      expected=book.current)
    stamp = book.current
    p = book.candidates(["Echo"], expected=stamp)
    a = book.inspect(["Echo"], p["page"], 0, expected=stamp)
    assert a["text"] == "near North" and not a["committed"]
    assert len(book.locate(a["sources"], expected=stamp)["items"]) == 3
    book.withdraw(keys[0], expected=stamp)
    assert not book.candidates(["Echo"], expected=book.current)["rows"]
```

- 每个上下文限单线程、24 份资料、合计 16 MiB。只收显式字节，单份至多 4 MiB，视频侧载字幕至多 64 KiB。格式限 txt、png、jpg、jpeg、mp4、mov，解码器仍有限制。没有新模型、远程入口、目录扫描或自动批准。
- 候选清单只给标识、位置和状态。每次查看都会按当前版本和指定词重新计算，存在分歧时不给唯一意见。变更资料后旧页和旧引用失效，包括无关变动。对照 [OpenFGA 读一致性](https://openfga.dev/docs/interacting/consistency) 的撤权问题，这里复用已有事务和版本校验，无需授权服务。引用带回目标和每条依据的位置，默认不抄录正文。
- 复用已有 transient、review、citations。按 [SQLite 内存库](https://www.sqlite.org/inmemorydb.html)、[临时文件](https://www.sqlite.org/tempfiles.html) 和 [PRAGMA](https://www.sqlite.org/pragma.html) 核验连接、临时存储与删除设置。退出和异常都会关库。调用者手里已有的明文、系统换页、崩溃转储、底层库缓存不受撤回控制。Python 对象边界也不能防同进程恶意代码。不要用于私人资料。
- [测试记录](SCRATCH.json) 包含合成短片、打断其中一个上下文后的检查和原有 [Linux Landlock](https://docs.kernel.org/userspace-api/landlock.html)、[Windows AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation) 受限进程内的合成文字练习。文件打开计数仅观察 Python 审计事件，不能证明所有本机代码从未落盘。托管 Windows 测试不代表家用显卡复验。
