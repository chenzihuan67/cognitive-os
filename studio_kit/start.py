"""Standalone synthetic Studio trial. No discovery, downloads or network."""
import json
from pathlib import Path
import sys
import tempfile
import uuid

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from init_instance import initialize
from cognitive_os import instance_archive
from cognitive_os.studio import Studio
from cognitive_os.studio_tools import digest, require


def report(app, project):
    request = uuid.uuid4().hex
    task = app.submit(project, request, "report", b"id,amount\nA,37\nA,-9\nB,\n")
    app.run(task)
    data = app.result(task, True)[1]
    rows = json.loads(data)
    require(rows["A"]["known_sum"] == 28 and rows["B"]["missing"] == 1, "合成报表不符")
    app.decide(task, "accept", digest(data))
    return task, data


def check(root):
    config = initialize(root / "fresh")
    app = Studio(config)
    require(app._owner_desk is None and not hasattr(app, "_mini_desk"), "默认加载了插件")
    projects = [app.project("合成项目 " + str(i)) for i in (1, 2)]
    task, data = report(app, projects[0])
    yield "工作室 · 新实例报表 37 − 9 = 28，缺失值 1 项，已复核"
    from mini_center import workspace, attach
    app = workspace.Rehearsal(config, owner_reviews=True)
    desk = attach(app, config)
    for target in workspace.TARGETS:
        desk.packs.change("install", target)
    first, second = projects
    review = desk.preview(first, 0, "catalog", "blue")
    saved = desk.save(first, 0, "catalog", "blue", reviewed=review)
    app.selection = "1", first
    for target in workspace.TARGETS:
        desk.allow(first, target, 120, expected=1, preview=desk.grant_preview(first, target))
        path = workspace.export(desk, first, "1", target)
        require(digest(path.read_bytes()) == review["targets"][target]["after"], "交付不一致")
    desk.packs.change("uninstall", "wechat")
    desk.allow(first, "douyin", 120, expected=1)
    app.cancel_owner_review()
    yield "同一实例 · 复核入口已加载，双端静态包核对通过，微信模块已从副本卸载"
    anchor = instance_archive.build(config.parent, root / "checkpoint")
    instance_archive.build(root / "checkpoint", root / "restored", anchor)
    restored = root / "restored" / "data" / "instance.toml"
    app = Studio(restored)
    require(app.result(task)[1] == data, "无插件恢复报表失败")
    desk = attach(app, restored)
    require(desk.version(first) == saved and desk.version(second)[0] == 0, "跨项目版本异常")
    require(desk.packs.status() == {"wechat": "absent", "douyin": "enabled"}, "模块状态异常")
    require(not desk.offers(app.snapshot()["projects"]), "授权不应恢复")
    yield "冷备恢复 · 报表、项目、模块状态一致，旧授权未恢复"


def main():
    if sys.argv[1:] == ["--plan"]:
        from mini_center.proposal import request
        try:
            print(json.dumps(request(sys.stdin.buffer.read(1025))))
        except (TypeError, ValueError, RecursionError):
            print('{"error":"invalid proposal"}')
            sys.exit(2)
        return
    require(sys.argv[1:] in ([], ["--check"]), "未知选项")
    print("Cognitive OS · 独立试用 / 只使用合成数据 / 无外部服务")
    with tempfile.TemporaryDirectory(prefix="cos-check-") as folder:
        for result in check(Path(folder).resolve()):
            print(result)
    if sys.argv[1:] == ["--check"]:
        return
    require(not sys.argv[1:], "未知选项")
    if input("输入 NEW 打开独立项目控制台（保留临时副本和导出），回车结束 > ") != "NEW":
        return
    from mini_center import workspace, attach
    root = Path(tempfile.mkdtemp(prefix="cos-trial-")).resolve()
    config = initialize(root)
    app = workspace.Rehearsal(config)
    slots = [app.project("合成项目 " + str(i)) for i in (1, 2)]
    print("新工作区", root, "· M 安装模板，E 编辑，A 授权，D 导出。系统可清理临时目录。")
    workspace.run(attach(app, config), slots)


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        sys.exit(1)
    except Exception as error:
        print("试用未完成，请保留原版。错误类型", type(error).__name__)
        sys.exit(2)
