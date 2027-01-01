"""Use the actual file chooser and owner HTTP interface on disposable data."""
from contextlib import ExitStack
import json
import os
from unittest.mock import patch
import time
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from cognitive_os import ship
from cognitive_os.task_core import Core, digest, document_domain as docs
from init_instance import initialize


def main():
    with TemporaryDirectory() as tmp, ExitStack() as stack, sync_playwright() as pw:
        root = Path(tmp)
        config = initialize(root / "library")
        core = Core(config, "owner")
        core.workflow("owner", docs.FLOW, docs.PROJECT, docs.GOAL)
        http, url, _, _ = stack.enter_context(ship.workspaces(config.parent, root, remote_port=0,
                                                              observe_performance=False))
        thread = Thread(target=http.serve_forever, args=(0.02,))
        thread.start()
        stack.callback(thread.join)
        stack.callback(http.shutdown)
        browser = pw.chromium.launch(executable_path=os.environ["STUDIO_CHROMIUM_EXECUTABLE"])
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(7000)
            page.goto(url)
            page.get_by_role("button", name="资料与引用", exact=True).click()
            panel = page.locator("#documentPanel")
            expect(panel).to_be_focused()

            def click(name):
                panel.get_by_role("button", name=name, exact=True).click()

            original = '\ufeff标题\r\n\r\n<em>公开样本</em> 信息检索 IR\r\n'.encode()
            path = root / "never-share-name.md"
            path.write_bytes(original)
            panel.get_by_label("来源代号").fill("fixture")
            panel.get_by_label("保留方式").select_option("temporary_study")
            panel.get_by_label("选择文件").set_input_files(path)
            with page.expect_request(lambda r: r.method == "POST" and '"submit"' in r.post_data) as req:
                click("登记资料")
            assert path.name not in req.value.post_data
            assert json.loads(req.value.post_data)["args"]["text"].encode() == original
            click("授权本机解析")
            click("执行解析")
            click("预览解析结果")
            expect(panel).to_contain_text("行 3 · <em>公开样本</em> 信息检索 IR")
            assert not panel.locator("em").count()
            count = panel.get_by_label("独立核对条数")
            count.fill("1")
            click("确认收录")
            expect(page.locator("#connection")).to_contain_text("资料操作未确认")
            count.fill("2")
            click("确认收录")
            panel.locator("[data-doc-state=accepted]").wait_for()
            page.reload()
            panel.get_by_label("检索已验收资料").fill("公开样本")
            click("检索原文")
            click("核对原件")
            expect(panel.locator("#citationResults")).to_contain_text(digest(original))
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 860})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            panel.get_by_label("保留的抽象经验").fill(original.decode("utf-8-sig"))
            panel.get_by_label("确认移除本次原件和解析全文").check()
            click("清场并保留摘要")
            expect(page.locator("#connection")).to_contain_text("检查摘要是否包含完整原文")
            panel.get_by_label("保留的抽象经验").fill("先核对原件")
            panel.get_by_label("确认移除本次原件和解析全文").check()
            with patch.object(docs, "event", side_effect=OSError("interrupted")):
                click("清场并保留摘要")
                expect(panel.get_by_label("确认移除本次原件和解析全文")).not_to_be_checked()
            page.reload()
            click("取回中断时的摘要")
            expect(panel.get_by_label("保留的抽象经验")).to_have_value("先核对原件")
            expect(panel).to_contain_text("未找到完整清场回执")
            page.once("dialog", lambda dialog: dialog.dismiss())
            click("撤销未提交的清场")
            expect(panel.get_by_label("保留的抽象经验")).to_have_value("先核对原件")
            page.once("dialog", lambda dialog: dialog.accept())
            click("撤销未提交的清场")
            expect(panel.get_by_label("保留的抽象经验")).to_be_editable()
            expect(panel.get_by_label("保留的抽象经验")).to_have_value("")
            panel.get_by_label("检索已验收资料").fill("公开样本")
            click("检索原文")
            expect(panel.locator("#citationResults")).to_contain_text("公开样本")
            panel.get_by_label("保留的抽象经验").fill("先核对原件")
            panel.get_by_label("确认移除本次原件和解析全文").check()
            click("清场并保留摘要")
            expect(panel).to_contain_text("已清场")
            page.reload()
            click("查看保留的经验")
            expect(panel).to_contain_text("先核对原件")
            click("收起保留的经验")
            expect(panel).not_to_contain_text("先核对原件")
            panel.get_by_label("检索已验收资料").fill("公开样本")
            click("检索原文")
            expect(panel).to_contain_text("没有匹配的已验收资料")
            assert path.read_bytes() == original
            assert panel.get_by_label("记录类型").count() == 0

            expect(panel.get_by_role("button", name="下载已收录原件")).to_have_count(0)
            # Independent long-term evidence. No automatic fact or private note.
            page.set_viewport_size({"width": 390, "height": 844})
            panel.get_by_label("来源代号").fill("long_lived")
            panel.get_by_label("选择文件").set_input_files(path)
            click("登记资料")
            click("授权本机解析")
            click("执行解析")
            click("预览解析结果")
            panel.get_by_label("独立核对条数").fill("2")
            click("确认收录")
            expect(panel.locator("[data-doc-state=accepted]")).to_have_count(2)
            with page.expect_download() as download:
                click("下载已收录原件")
            assert download.value.path().read_bytes() == original
            assert download.value.suggested_filename.endswith(".md")
            assert path.name not in download.value.suggested_filename
            expect(panel).to_contain_text("已核对原件 " + str(len(original)) + " 字节")
            panel.get_by_label("检索已验收资料").fill("公开样本")
            click("检索原文")
            click("核对原件")
            expect(panel.get_by_label("记录类型")).to_have_value("interpretation")
            panel.get_by_label("我的记录", exact=True).fill("一种暂定解释")
            click("保存我的记录")
            expect(page.locator("#connection")).to_contain_text("请先填写")
            assert panel.locator("[data-note-status]").count() == 0
            panel.get_by_label("已核实来源、类型与内容并同意长期保存").check()
            click("保存我的记录")
            panel.locator("[data-note-status=active]").wait_for()
            page.reload()
            recall = panel.locator("#selectedRecall")
            recall.locator("summary").click()
            click("仅查所选")
            expect(recall).to_contain_text("请选择 1–8 条")
            recall.get_by_role("checkbox").check()
            recall.get_by_label("查找字词").fill("公开样本")
            click("仅查所选")
            expect(recall).to_contain_text("原文匹配")
            expect(recall).to_contain_text(digest(original))
            assert not recall.locator("em").count()
            recall.get_by_label("查找字词").fill("暂定解释")
            expect(recall).not_to_contain_text(digest(original))
            click("仅查所选")
            expect(recall).to_contain_text("解释 · 记录匹配")
            recall.get_by_role("checkbox").uncheck()
            expect(recall).not_to_contain_text(digest(original))
            click("回查记录来源")
            expect(panel.locator("[data-note-status=active]")).to_contain_text(digest(original))
            panel.get_by_text("修订我的记录", exact=True).click()
            panel.get_by_label("修订后的正文").fill("仅适用于公开样本")
            panel.get_by_label("修订理由").fill("限定证据范围")
            click("保存修订")
            expect(page.locator("#connection")).to_contain_text("请修改正文")
            panel.get_by_label("已核对来源，保留旧版并修订正文").check()
            click("保存修订")
            panel.get_by_text("修订历史 · 当前第 2 版").wait_for()
            page.reload()
            panel.get_by_text("仅适用于公开样本", exact=True).first.wait_for()
            panel.get_by_text("修订历史 · 当前第 2 版").click()
            expect(panel.get_by_text("一种暂定解释", exact=True)).to_be_visible()
            expect(panel.get_by_text("修订理由 · 限定证据范围")).to_be_visible()
            click("回查记录来源")
            expect(panel.locator("[data-note-status=active]")).to_contain_text(digest(original))
            panel.get_by_label("新状态").select_option("retracted")
            panel.get_by_label("变更理由").fill("待更多样本验证")
            panel.get_by_label("确认变更，撤回或退出后不可恢复为有效").check()
            click("更新记录状态")
            expect(panel.locator("[data-note-status=retracted]")).to_contain_text("待更多样本验证")
            page.reload()
            expect(panel.locator("[data-note-status=retracted]")).to_contain_text("一种暂定解释")
            assert panel.get_by_label("新状态").count() == 0
            assert panel.get_by_label("修订后的正文").count() == 0
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            # Freeze an explicit interpretation before importing the comparison.
            panel.get_by_label("检索已验收资料").fill("信息检索")
            click("检索原文")
            click("核对原件")
            panel.get_by_text("可选 · 登记检索别名", exact=True).click()
            panel.get_by_label("原检索词").fill("信息检索")
            panel.get_by_label("候选别名").fill("IR")
            panel.get_by_label("我的记录", exact=True).fill("仅限检索技术，红外可能误中")
            panel.get_by_label("已核实来源、类型与内容并同意长期保存").check()
            click("保存我的记录")
            expect(panel).to_contain_text("检索建议 · 信息检索 或 IR")
            extra = "信息检索基础\nIR ranking\nIR 红外光谱".encode()
            other = root / "other.txt"
            other.write_bytes(extra)
            panel.get_by_label("来源代号").fill("second")
            panel.get_by_label("选择文件").set_input_files(other)
            click("登记资料")
            click("授权本机解析")
            click("执行解析")
            click("预览解析结果")
            panel.get_by_label("独立核对条数").fill("3")
            click("确认收录")
            expect(panel.locator("[data-doc-state=accepted]")).to_have_count(3)
            page.reload()
            click("对照其他长期资料")
            active = panel.locator("[data-note-status=active]")
            expect(active).to_contain_text("原词命中 · 1")
            expect(active).to_contain_text("别名新增 · 2")
            expect(active).to_contain_text("排除重复资料 0 份")
            expect(active).to_contain_text("IR 红外光谱")
            active.get_by_role("button", name="回查对照原件").last.click()
            expect(active).to_contain_text(digest(extra))
            for label, sample in (("rankone", "IR ranking web"), ("ranktwo", "IR ranking page"),
                                  ("heatone", "IR 红外信号"), ("heattwo", "IR 红外图像")):
                until = int(time.time()) + 120
                info = docs.submit(core, uuid4().hex, kind="txt", content_bytes=sample.encode(),
                                   deadline=until, source_label=label, retention="long_term")
                task = info["task"]
                docs.authorize(core, task, fingerprint=info["fingerprint"], pin=info["pin"],
                               until=until, confirmed=True)
                pending = docs.execute(core, task)
                docs.review(core, task, attempt=pending["attempt"], artifact_digest=pending["artifact_digest"],
                            expected_units=1, accept=True, confirmed=True)
            click("对照其他长期资料")
            click("试算本次标注")
            expect(active).to_contain_text("请选择至少四份不同原件")
            for label in ("rankone", "ranktwo", "heatone", "heattwo"):
                active.get_by_label("相关性 " + label).select_option("yes" if label.startswith("rank") else "no")
            click("试算本次标注")
            expect(active).to_contain_text("试算正确 4")
            expect(active).to_contain_text("未标注预测 · second")
            active.get_by_label("相关性 rankone").select_option("skip")
            expect(active).not_to_contain_text("试算正确 4")
            active.get_by_label("相关性 rankone").select_option("yes")
            click("试算本次标注")
            click("保存本次标注")
            expect(page.locator("#connection")).to_contain_text("请填写理由并确认长期保存")
            active.get_by_label("标注保存理由").fill("留作检索对照")
            active.get_by_label("确认长期保存标注和来源引用", exact=False).check()
            click("保存本次标注")
            expect(active).to_contain_text("已长期保存 4 条标注")
            page.reload()
            click("对照其他长期资料")
            active.get_by_label("相关性 rankone").select_option("yes")
            click("评估已存标注的两种方法")
            expect(active).to_contain_text("请只标注未参与训练的原件")
            active.get_by_label("相关性 rankone").select_option("skip")
            active.get_by_label("相关性 second").first.select_option("yes")
            click("评估已存标注的两种方法")
            expect(active).to_contain_text("已存标注选出双字，另测 1 份")
            expect(active).to_contain_text("另测正确 1")
            active.get_by_label("相关性 second").first.select_option("skip")
            expect(active).not_to_contain_text("另测正确 1")
            click("用已存标注核对当前资料")
            expect(active).to_contain_text("未标注 · 预测 · 可能相关")
            expect(active).to_contain_text("未标注 · 预测 · 可能误中")
            first = panel.get_by_label("第一条记录")
            second = panel.get_by_label("第二条记录")
            first.select_option(index=1)
            second.select_option(index=1)
            click("核对两份来源")
            expect(panel).to_contain_text("请选择两条不同的记录")
            second.focus()
            second.press("End")
            second.press("Tab")
            compare = panel.get_by_role("button", name="核对两份来源")
            expect(compare).to_be_focused()
            compare.press("Enter")
            expect(panel).to_contain_text("不能算作两份独立证据")
            expect(panel.locator("[aria-live=polite]").filter(has_text="不能算作")).to_contain_text("已撤回")
            assert not panel.locator("em").count()
            for width in (320, 390, 810, 1280):
                page.set_viewport_size({"width": width, "height": 860})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
            panel.get_by_label("新状态").select_option("retracted")
            panel.get_by_label("变更理由").fill("同名误中")
            panel.get_by_label("确认变更，撤回或退出后不可恢复为有效").check()
            click("更新记录状态")
            expect(panel.locator("[data-note-status=retracted]")).to_have_count(2)
            page.reload()
            expect(panel).to_contain_text("同名误中")
            assert not panel.get_by_role("button", name="对照其他长期资料").count()
            assert not panel.get_by_role("button", name="用已存标注核对当前资料").count()
        finally:
            browser.close()
    print("V4_DOCUMENTS_BROWSER_OK")


if __name__ == "__main__":
    main()
