# 正式 Studio 的本地复核入口

2026-12-28 · 第一次接入 · 基线 36bb8ea · 仅在独立临时实例验收

可信的本机宿主可以显式启用已有复核面板。正常启动不加载两个实验包，数据库结构不变。示例中的 config 来自隔离实例，project_id 来自当前 Studio 已打开的项目，owner 为已经绑定版本的公开实验项目，grant 由本机所有者另行明确授权。不要从浏览器或媒体文件加载这些对象。

```python
from cognitive_os.studio import Studio

app = Studio(config, owner_reviews=True)
try:
    slot, show = app.select_owner_review(project_id, owner, grant)
    status = show()
finally:
    app.cancel_owner_review()
```

选择只产生本进程的项目序号和单次操作。调用 show 后仍需在本地面板确认启动。宿主切换或离开项目时应取消原选择。取消不会关闭项目，也无法撤销已经接受的常量回执。复核统计只在所有者面板显示。重开默认关闭。不同实例不共享内存选择。尚无浏览器入口、常驻项目自动关联或部署。

## Linux 定向验证

- `project_lab.test_studio_review.ProjectReview` 15/15。新测试从正式 Studio 进入，核对默认关闭、严格布尔开关、禁止通过 HTTP 分派表调用、同名项目切换、单次使用、片段授权不读原件、接受后重开、数据库不含指定素材标识与测试内容、显示时取消及迟到确认、另一项目拒绝。使用脚本驱动本地面板。
- `tests/test_studio.py` 的幂等与接受、撤销竞争、同名隔离、结构检查、回执损坏和无效输入 6/6。另在独立进程模拟两个实验包缺失，普通 Studio 可创建和关闭项目，显式启用时报依赖不可用。
- 未跑整套回归。未使用真实项目、私有资料或外部模型，未开远程端口。

## 本机启动器 · 21d09dc

可信宿主用已有实例和按顺序预授权的 1 至 9 个不同工作室项目调用。宿主须预先告知编号对应关系，编号仅本次有效，同名不合并。列表不合法时整体拒绝。

```python
from cognitive_os.studio_launch import review_projects

status = review_projects(config, [(project_id, owner, grant)])
```

菜单显示编号、用途、整片或索引范围与 UTC 截止时间。选中后重新核对原绑定并显示范围，S 才开始，A 仅确认报告，D 拒绝，C 取消，Q 退出。一次最多处理一项，过期、撤回或关闭时不自动更换或重发。只返回状态。未增加浏览器接口、服务启动或自动记忆。

有现有实验依赖的 Linux 前台终端可用 `python3 -B -m project_lab.owner_console --menu` 离线演练。仅创建临时合成项目，不接受路径。两项均为字幕，第一项另有画面对照权限。无参数保留原单项演练。

- 最终 LocalLauncher 5/5，覆盖同名项目、原绑定、重开、拒绝、取消、失效、组件不可用后恢复及等待中一项过期而另一项可用。早期 SwitchProject 子集另计。
- 30 行 100 列 Linux 伪终端实按 2、S、A，第二项显示一条时标并确认。另一次在第二项显示报告后由另一进程撤回素材，不再输入，返回 unavailable，重开仅有第二项 cancelled。两次均恢复终端属性并退出备用屏幕。第二次夹具收到多线程 forkpty 弃用警告，入口本身不 fork，后续优先用独立子进程。
- 未跑整套或家庭验收。下一步检查已打开的工作室与本机入口间的项目选择和取消，授权、路径与统计保持在所有者端。
