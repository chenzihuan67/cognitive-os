"""Standalone synthetic Studio trial. No discovery, downloads or network."""
import hashlib
import os
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

# The packer pins the complete payload list before any project import.
MANIFEST = "@KIT_HASH@"


def preflight(root):
    if MANIFEST.startswith("@"):
        return  # source tree
    try:
        raw = (root / "manifest.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != MANIFEST:
            raise ValueError()
        entries = json.loads(raw)
    except (OSError, ValueError):
        sys.exit("软件包清单缺失或损坏，请重新解压到新目录，保留原版。")
    for name, expected in entries.items():
        try:
            path = root / name
            if path.resolve() != path or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError()
        except (OSError, ValueError):
            sys.exit("组件缺失或已变化，请重新解压到新目录，保留原版。组件 " + name)


if __name__ == "__main__":
    if sys.version_info < (3, 11) or (os.name == "nt" and sys.version_info < (3, 13)):
        sys.exit("请使用已有的 Windows Python 3.13+ 或 Linux Python 3.11+。")
    root = Path(__file__).resolve().parent.parent
    preflight(root)
    sys.path.insert(0, str(root))

if __name__ == "__main__" and sys.argv[1:] == ["--host-check"]:
    from cognitive_os.host_check import cli
    raise SystemExit(cli())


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
    checkpoint = root / "checkpoint"
    anchor = instance_archive.build(config.parent, checkpoint)
    match = instance_archive.compare_studio(config.parent, checkpoint, anchor)
    require(match["state"] == "matched" and not match["activated"], "冷备与停写实例不一致")
    instance_archive.build(checkpoint, root / "restored", anchor, require_studio=True)
    restored = root / "restored" / "data" / "instance.toml"
    app = Studio(restored)
    require(app.result(task)[1] == data, "无插件恢复报表失败")
    desk = attach(app, restored)
    require(desk.version(first) == saved and desk.version(second)[0] == 0, "跨项目版本异常")
    require(desk.packs.status() == {"wechat": "absent", "douyin": "enabled"}, "模块状态异常")
    require(not desk.offers(app.snapshot()["projects"]), "授权不应恢复")
    yield "冷备恢复 · 已核对停写内容，报表、项目、模块状态一致，旧授权未恢复"
    check_lessons(root)
    yield "合成样例 · 重开后核对两份独立依据，停教后建议消失，校对保留"
    check_rollback(root, checkpoint, anchor, second, task, data)
    yield "升级与回退演练 · 旧成果可读，新增待审成果保存在救援副本，未切换实装"


def menu(ask=input, show=print):
    from mini_center.resume import console
    from project_lab.study_console import study
    console(ask=ask, show=show, study=study)


def check_study_entry():
    # Enter the actual front door and cancel before choosing any project.
    # --teaching and the direct seed API can both work with this route missing.
    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        require(len(prompts) <= 2, "学习菜单未正常返回")
        return "LEARN" if len(prompts) == 1 else ""

    menu(ask=answer, show=lambda _: None)
    require(len(prompts) == 2 and "LEARN" in prompts[0] and "NEW" in prompts[1]
            and "OPEN" in prompts[1], "未通过主菜单学习入口检查")


def check_saved_lesson(*, rebuild=False):
    """Rehearse the original text handle and first backup slot in the delivery sandbox."""
    from contextlib import closing
    import re
    import sqlite3
    from media_lab.portable import inspect_bundle, path_check, read
    from project_lab.project import Project, _gate, head
    from project_lab.study_console import seed
    from project_lab.recovery import recover

    # Deliberately freeze the v1 addresses independently of this candidate's
    # _new, _binding and _copy_location. Never look for an existing lesson.
    def encode(data):
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()

    base = Path(tempfile.gettempdir()).resolve()
    key = uuid.uuid4().hex
    root = base / ("studio-study-" + key)
    root.mkdir(mode=0o700)
    keys, owner = seed(root, "txt")
    folder = root / "study"
    files = []
    for name in ("study/project.id", "study/catalog.sqlite3", "study.head.sqlite3"):
        info = (root / name).stat()
        files.append([info.st_dev, info.st_ino])
    with owner._view.transaction() as (_, doc):
        items = [[k, row["assets"], row["profile"]] for k, row in sorted(doc["items"].items())]
        binding = digest(encode([owner._view.authority, doc["library"], "demo", items]))
    marker = encode(["study-v1", key, "txt", files, binding])
    with (root / "synthetic.marker").open("xb") as output:
        output.write(marker)
    checksum = digest(marker)
    handle = "L" + key + "." + checksum
    answer = "下一站南海站"
    revision = owner.correct(keys[0], 0, 0, answer, teach=True)
    taught = Project(folder, revision)
    address = digest(encode(["study-copy-v1", checksum, revision]))
    backup = base / ("studio-lesson-copy-" + address)
    taught.recovery_copy(backup)
    require(inspect_bundle(backup, revision)["format"] == "cos-media-public/1",
            "原有练习备份格式不可用")

    def check_gate(directory, active, retained=None):
        guard = path_check(directory / "study.head.sqlite3")
        with closing(sqlite3.connect(guard.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            require(db.execute("SELECT id,head,active FROM authority LIMIT 2").fetchall()
                    == [(1, stopped, active)], "练习授权状态错误")
            if retained is not None:
                require(_gate(db, standalone=True) == retained, "原练习授权记录已变化")

    def inspect_menu(actions, *decisions):
        # Fixed operations on the newly generated exercise only.
        require(decisions in ((), ("CHECK",), ("VERIFY 1",), ("PREPARE 1", "SWITCH 1")), "未知核对操作")
        steps = iter(actions)
        expected = iter(decisions)
        logs = []
        codes = set()

        def respond(prompt):
            action = next(steps, False)
            require(action is not False, "额外的练习交互")
            if action is not None:
                return action
            decision = next(expected, "")
            require(decision, "意外的确认操作")
            if decision == "SWITCH 1":
                pending = [s.split(" ", 1)[1] for s in logs if s.startswith("待切换重开号 ")]
                require(len(pending) == 1 and re.fullmatch(r"L[0-9a-f]{32}\.[0-9a-f]{64}", pending[0]),
                        "切换前没有重开号")
                check_gate(root, 1, original_gate)
                check_gate(base / ("studio-study-" + pending[0][1:33]), 0)
            match = re.fullmatch(decision + r"，输入本次确认码 ([0-9]{6})，其他输入取消 > ", prompt)
            require(match is not None and match[1] not in codes, "未核对本次练习副本")
            codes.add(match[1])
            return match[1]

        menu(ask=respond, show=logs.append)
        require(next(steps, False) is False and next(expected, None) is None, "练习核对未完成")
        return logs

    body = f"B1.1.{handle}.{revision}"
    receipt = body + "." + digest(body.encode("ascii"))[:12]

    def reopen(version, grants, expected):
        logs = inspect_menu(["OPEN", handle, "OPEN", "D", "CHECK", None, ""], "CHECK")
        verdicts = [line for line in logs if line.startswith(("副本与当前版相符", "未能核实当前版副本"))]
        require(logs.count("学习重开号 " + handle) == 2
                and "已结束连续复核。" in logs and head(folder) == version
                and any(f"已校对 1 条 · 教学 {grants} 条 · 待复核建议 0 条" in line for line in logs)
                and len(verdicts) == 1 and verdicts[0].startswith(expected), "未通过学习练习重开核对")
        issued = [line for line in logs if line.startswith("副本核对码 ")]
        require(issued == (["副本核对码 " + receipt] if version == revision else []), "副本版本不符")
        audit = inspect_menu(["LEARN", "VERIFY", receipt, None], "VERIFY 1")
        prefix = "副本已通过核对" if version == revision else "副本未通过核对"
        results = [line for line in audit if line.startswith(("副本已通过核对", "副本未通过核对"))]
        require(len(results) == 1 and results[0].startswith(prefix), "练习副本单独核对异常")
        current = Project(folder, version)
        require(current.teaching_grants("demo")["total"] == grants and len(current.find(answer)) == 1
                and read(root / "synthetic.marker", 1024) == marker, "重开改变了原练习")

    reopen(revision, 1, "副本与当前版相符 · 3 份素材")
    target = ("demo", keys[0], 0, 1)
    preview = taught.stop_teaching(*target)["preview"]
    stopped = taught.stop_teaching(*target, confirm=preview)["head"]
    reopen(stopped, 0, "未能核实当前版副本")
    # The old evidence must still be intact, but unusable as a current grant.
    inspect_bundle(backup, revision)
    try:
        recover(folder, revision, backup)
    except ValueError:
        pass
    else:
        raise ValueError("停教后仍认可旧练习副本")
    if not rebuild:
        return

    # Delivery only. Use a second, current copy under the disposable root.
    latest = base / ("studio-lesson-copy-" + digest(encode(["study-copy-v1", checksum, stopped])))
    current = Project(folder, stopped)
    with current._view.transaction() as (db, _):
        original_gate = _gate(db)
    current.recovery_copy(latest)
    body = f"B1.1.{handle}.{stopped}"
    selected = body + "." + digest(body.encode("ascii"))[:12]
    logs = inspect_menu(["LEARN", "REBUILD", selected, None, None], "PREPARE 1", "SWITCH 1")
    issued = [line.split(" ", 1)[1] for line in logs if line.startswith("待切换重开号 ")]
    require(len(issued) == 1 and issued[0] != handle and "学习重开号 " + issued[0] in logs,
            "新练习编号与切换前不符")
    confirmed = issued[0]
    require(re.fullmatch(r"L[0-9a-f]{32}\.[0-9a-f]{64}", confirmed), "新编号格式异常")
    target = base / ("studio-study-" + confirmed[1:33]) / "study"
    check_gate(root, 0, original_gate)
    check_gate(target.parent, 1)
    inspect_bundle(latest, stopped)
    restored = Project(target, stopped)
    require(restored._view.authority != owner._view.authority and
            restored.teaching_grants("demo")["total"] == 0 and len(restored.find(answer)) == 1,
            "重建后的练习状态不符")
    # The original text exercise has two lines per input. C numbers are assigned
    # in sorted item order, independently of the order of creation.
    row = 1 + 2 * sorted(keys).index(keys[0])
    opened = inspect_menu(["OPEN", confirmed, "OPEN", "C", f"H {row}", ""])
    require(opened.count("学习重开号 " + confirmed) == 2 and "已结束连续复核。" in opened,
            "无法继续重建后的练习")
    history = [line for line in opened if line.startswith("当前未授权教学\n")]
    require(len(history) == 1 and "当前修订 2 · 当时未授权" in history[0]
            and "历史修订 1 · 当时已授权" in history[0]
            and history[0].count(repr(answer)) == 2 and head(target) == stopped,
            "恢复后的校对和停教历史不符")
    try:
        head(folder)
    except ValueError:
        # Check the former authority independently of the old catalog.
        audit = inspect_menu(["LEARN", "VERIFY", selected, None], "VERIFY 1")
        require(any(line.startswith("副本未通过核对") for line in audit), "原练习副本未失效")
    else:
        raise ValueError("重建后原练习仍可进入")


def check_compiler_inputs():
    """Probe the local menu on a disposable workspace, never an official tool."""
    from mini_center import jobs, workspace

    handle = workspace.create()
    with workspace.reopen(handle) as (desk, slots):
        project = slots[0]
        plan = desk.preview(project, 0, "catalog", "blue")
        key = jobs.register(desk, project, plan)
        result = jobs.process(desk, project, key, "run")
        require(result["state"] == "saved" and result["current"], "合成任务未保存")
        steps = ["1"]
        for target in ("1", "2"):
            steps.extend(["A", target, "ALLOW", "D", target, "P", target, "PREPARE"])
        answers = iter([*steps, "", ""])
        workspace.run(desk, slots, lambda _: next(answers), lambda _: None)
        require(next(answers, None) is None and not desk.pending and not desk.staging, "准备流程异常")
    with workspace.reopen(handle) as (desk, slots):
        lines = []
        # Declining a comparison must keep the saved job and its inputs current.
        answers = iter(["1", "B all", "DECLINE", "P " + key, "CHECK", "", ""])
        workspace.run(desk, slots, lambda _: next(answers), lines.append)
        expected = {t: plan["targets"][t]["after"] for t in ("wechat", "douyin")}
        report = "\n".join(lines)
        require("离线模拟建议 · chat / messages / responses" in report and "未保存" in lines
                and desk.version(project) == plan["proposed"], "未通过建议对照与放弃检查")
        require(next(answers, None) is None and result["sha256"] == expected
                and "保存任务 " + key + " · 双端编译输入一致 · 未经官方编译" in report
                and all(workspace.NAMES[t] + " · 七文件工程与 ZIP 一致 · " + expected[t] in report
                        for t in expected)
                and not desk.pending and not desk.staging, "未通过双端输入重开核对")


def check_lessons(root):
    """Exercise the extracted review and owner modules on fresh synthetic data only."""
    from project_lab.project import Project, head
    from project_lab.study_console import seed, SCOPE

    check_study_entry()
    folder = root / "study"
    scope = SCOPE
    keys, _ = seed(root, "txt")

    def opened():
        return Project(folder, head(folder))

    for key in keys[:2]:
        opened().correct(key, 0, 0, "下一站南海站", teach=True)
    # Exercise the same entry and argument parser as the local owner. Calling
    # session() in-process would miss a broken or absent --teaching route.
    revision = head(folder)
    entry = Path(__file__).resolve()
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(root)))
    review = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(entry), "--teaching",
         str(folder), scope, "--expected", revision, "--session"],
        input="V\nR\nE 1\n\n", capture_output=True, encoding="utf8", timeout=6, env=env, cwd=root)
    require(review.returncode == 0 and not review.stderr and "2 份素材" in review.stdout and
            review.stdout.rstrip().endswith("已结束连续复核。") and head(folder) == revision,
            "未通过教学入口与只读复核检查")
    owner = Project(folder, revision)
    target = (scope, keys[0], 0, 1)
    plan = owner.stop_teaching(*target)
    saved = owner.stop_teaching(*target, confirm=plan["preview"])
    fresh = Project(folder, saved["head"])
    require(fresh.teaching_grants(scope)["total"] == 1 and
            fresh.review_queue(scope)["counts"]["total"] == 0 and
            len(fresh.find("下一站南海站")) == 2, "停教或校对重开异常")


def check_rollback(root, checkpoint, anchor, project, original, data):
    """Make a new result after a copy upgrade and keep it separate on rollback."""
    trial = root / "trial"
    instance_archive.build(checkpoint, trial, anchor, upgrade=True, require_studio=True)
    current = trial / "data"
    app = Studio(current / "instance.toml")
    pending = app.submit(project, uuid.uuid4().hex, "report", b"id,amount\nB,7\n")
    app.run(pending)
    preview = app.result(pending, True)[1]
    require(json.loads(preview)["B"]["known_sum"] == 7, "待审报表不符")
    try:
        instance_archive.compare_studio(current, checkpoint, anchor)
    except instance_archive.StudioUnavailable as error:
        require(error.reason == "contents_differ", "未能确认冷备与当前实例的差异")
    else:
        raise ValueError("旧冷备未发现新任务")
    rescue, previous = root / "rescue", root / "previous"
    copies = instance_archive.rollback(current, checkpoint, anchor, rescue, previous, require_studio=True)
    require(copies["previous"] == anchor and not copies["quarantined"], "回退版本异常")
    check = instance_archive.resume_rollback(current, checkpoint, anchor, rescue, previous)
    require(check["state"] == "already_verified" and check["rescue"] == copies["rescue"],
            "无法重核回退副本")
    instance_archive.compare_studio(current, rescue, copies["rescue"])
    _, status = instance_archive.preflight(rescue, copies["rescue"], require_studio=True)
    require(status["pending_review"] == 1 and not status["unresolved"], "救援副本状态不符")
    saved = Studio(rescue / "data" / "instance.toml")
    require(saved.result(pending, True)[1] == preview, "救援副本待审成果丢失")
    prior = Studio(previous / "data" / "instance.toml")
    require(prior.result(original)[1] == data and
            all(row["id"] != pending for row in prior.snapshot()["tasks"]), "回退混入新版任务")


def main():
    if sys.argv[1:] == ["--delivery-check"]:
        # A fixed, content-free result for the updater. No instance argument,
        # caller-supplied project, user prompt or external provider.
        from mini_center.advice import offline_check
        with tempfile.TemporaryDirectory(prefix="cos-delivery-") as tmp:
            for _ in check(Path(tmp).resolve()):
                pass
            # Only this standalone child changes its temporary workspace root.
            original = tempfile.tempdir
            try:
                tempfile.tempdir = tmp
                check_compiler_inputs()
                check_saved_lesson(rebuild=True)
            finally:
                tempfile.tempdir = original
            sample = offline_check("all")
            require(sample["transport"] == "memory" and sample["external_requests"] == 0 and
                    set(sample["protocols"]) == {"chat", "messages", "responses"}, "离线协议检查未完成")
            from cognitive_os.host_check import legacy_controls_ready, studio_web_ready
            core = Path(__file__).resolve().parents[1]
            require(studio_web_ready(core) and legacy_controls_ready(core, propagate_timeout=True),
                    "原控制台入口检查未通过")
        print("STUDIO_DELIVERY_V1_OK")
        return
    if sys.argv[1:2] == ["--teaching"]:
        from project_lab.teaching import studio
        studio(sys.argv[2:])
        return
    if sys.argv[1:2] == ["--advice-check"]:
        from mini_center.advice import offline_check
        if len(sys.argv) > 3 or (len(sys.argv) == 3 and sys.argv[2] not in ("all", "chat", "messages", "responses")):
            sys.exit("仅限离线检查，可选 all、chat、messages 或 responses。")
        print(json.dumps(offline_check(*sys.argv[2:])))
        return
    if sys.argv[1:] == ["--job"]:
        from mini_center.jobs import request
        try:
            receipt = request(sys.stdin.buffer.read(513))
        except Exception:
            print('{"state":"unavailable"}')
            sys.exit(2)
        print(json.dumps(receipt))
        return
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
    try:
        menu()
    except FileNotFoundError:
        sys.exit("工作区标记或文件缺失。没有创建替代库，可用回退码恢复到新副本。")
    except BlockingIOError:
        sys.exit("工作区正由另一个窗口使用，请先退出该窗口。")
    except (OSError, ValueError):
        sys.exit("工作区忙、编号不符或组件不完整。请核对编号或使用回退码，未自动重试。")


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        sys.exit(1)
    except Exception as error:
        if sys.argv[1:] == ["--delivery-check"] and isinstance(error, subprocess.TimeoutExpired):
            print("STUDIO_DELIVERY_V1_TIMEOUT", flush=True)
            sys.exit(1)
        print("试用未完成，请保留原版。错误类型", type(error).__name__)
        sys.exit(2)
