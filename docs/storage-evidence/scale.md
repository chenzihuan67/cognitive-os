# 追加压力演练

测试对象为 066f9fe 的同一文件树。Linux 临时目录中独立运行一次。以下脚本在仓库根目录以标准输入运行，需 Python 3.11 以上且不启用 -O。每行数值为耗时秒数及进程截至该点的峰值 RSS（KiB）。[原始输出](scale.txt)

单个 1 GiB 文件，100,000 个版本的同一条学习笔记。写入阶段未包含历史重放。重放之后峰值从 15,316 升至 105,120 KiB，历史核验耗时 1.819 秒。备份 11.345 秒，恢复 10.103 秒，独立检查 4.047 秒。回读恢复副本时再次核实版本数量及文件摘要。实例备份量约为整体文件大小的量级，未测独立物理介质吞吐。单次样本仅用于发现瓶颈。

后续优先验证分段读取和分批比对历史投影。任何缓存都要能发现旧历史被修改、投影缺失及撤销变化，不能仅凭最后一条记录跳过校验。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import resource
from init_instance import initialize
from cognitive_os.vault_cli import opened
from cognitive_os.instance_archive import build, checked
with TemporaryDirectory() as tmp:
    root=Path(tmp)
    cfg=initialize(root/'instance')
    source=root/'large'
    with source.open('wb') as f:
        for i in range(1024):f.write(i.to_bytes(4,'little')*262144)
    def timed(label,op):
        a=perf_counter()
        result=op()
        print(label,round(perf_counter()-a,3),resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,flush=True)
        return result
    with opened(cfg) as v:
        timed('1GiB', lambda:v.ingest('large','private',source))
        def notes():
            for i in range(100000):v.note('method','n',{'value':i})
        timed('100k',notes)
        assert timed('history',v.history)['notes']==100000
    h=timed('backup',lambda:build(cfg.parent,root/'a'))
    assert timed('restore',lambda:build(root/'a',root/'b',h))==h
    timed('verify',lambda:checked(root/'b',h))
    with opened(root/'b/data/instance.toml') as v:
        assert v.history()['notes']==100000
        v.verify('large')
    print('PASS')
```
