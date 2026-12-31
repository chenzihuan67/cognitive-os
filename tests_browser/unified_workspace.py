"""One-tab UX acceptance on a disposable actual Ship instance (no model inference)."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright, expect
from cognitive_os.ship import workspaces


def test(page, url):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(url)
    expect(page.locator("#connection")).to_contain_text("本机已连接")
    expect(page.locator("#welcome")).to_be_visible()
    # Preview all future rooms without any task, model or grant mutation.
    mutations=[]
    def capture(request):
        if request.method=="POST" and request.url.endswith("/api"):
            body=request.post_data_json
            if body.get("action") in ("project","submit","run","close","remoteOwner"):
                mutations.append(body["action"])
    page.on("request", capture)
    page.click("#welcomeRooms")
    expect(page.locator("#roomsPane")).to_be_visible()
    expect(page.locator("#roomCatalog > button")).to_have_count(7)
    for room in ("高级图像工作室","生成式视频工作室","音频工作室","资料理解与检索","经验与学习空间","常驻管家","算力协作中心"):
        page.locator("#roomCatalog").get_by_role("button", name=room+" 暂未开发 · 查看预留").click()
        expect(page.locator("#roomTitle")).to_have_text(room)
        expect(page.locator("#roomExecute")).to_be_disabled()
        for control in page.locator("#roomFields input, #roomFields select, #roomFields textarea").all():
            expect(control).to_be_disabled()
        expect(page.locator("#roomPreview")).to_contain_text("暂未开发")
    page.set_viewport_size({"width":390,"height":900})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width":1280,"height":900})
    assert mutations==[],mutations
    page.click("#roomBack")
    expect(page.locator("#welcome")).to_be_visible()
    expect(page.locator("#roomsPane")).to_be_hidden()
    if page.locator("#customProject").get_attribute("open") is None:
        page.locator("#customProject > summary").click()
    page.fill("#title", "合成验收")
    page.click("#create")
    expect(page.locator("#input")).to_be_visible()
    page.fill("#input", "仅界面测试，不执行模型")
    expect(page.locator("#submit")).to_be_disabled()
    # Task-first mode must neither run a model nor destroy the current draft.
    page.click("#startWork")
    expect(page.locator("#welcome")).to_be_visible()
    expect(page.locator("#compose")).to_be_hidden()
    expect(page.locator("#close")).to_be_hidden()
    page.click("#cancelCreate")
    expect(page.locator("#input")).to_have_value("仅界面测试，不执行模型")
    page.click("#startWork")
    page.get_by_role("button", name="处理表格 从 CSV 计算与生成结果").click()
    expect(page.locator("#projectName")).to_have_text("表格处理")
    expect(page.locator('[data-kind="report"]')).to_have_attribute("aria-pressed","true")
    expect(page.locator("#sample")).to_be_visible()
    expect(page.locator("#tasks")).to_contain_text("还没有任务")
    # Execute a real CPU report through the ordinary UI, not a synthetic result.
    page.click("#sample")
    page.click("#submit")
    expect(page.locator("#preview td").nth(1)).to_have_text("12")
    page.get_by_text("确认验收并保留").click()
    expect(page.locator("#panel")).to_be_hidden()
    page.click("#startWork")
    page.get_by_role("button", name="开始对话 提问、写作、翻译").click()
    expect(page.locator("#projectName")).to_have_text("日常对话")
    expect(page.locator('[data-kind="text"]')).to_have_attribute("aria-pressed","true")
    expect(page.locator("#tasks")).to_contain_text("还没有任务")
    page.fill("#input", "另一个项目的草稿")
    page.click('[data-view="library"]')
    expect(page.locator("#workspaceSummaryTitle")).to_have_text("全部项目的成果")
    expect(page.locator("#workspaceTotals")).to_contain_text("1")
    page.get_by_role("button", name="查看成果：表格处理",exact=True).click()
    expect(page.locator("#taskTitle")).to_contain_text("表格处理")
    expect(page.locator("#tasks article")).to_have_count(1)
    page.click('[data-view="tasks"]')
    expect(page.locator("#workspaceSummaryTitle")).to_have_text("全部项目的任务")
    page.get_by_role("button",name="查看任务：日常对话",exact=True).click()
    expect(page.locator("#tasks")).to_contain_text("还没有任务")
    page.click('[data-view="studio"]')
    expect(page.locator("#input")).to_have_value("另一个项目的草稿")
    page.click("#close")
    page.locator("#projects").get_by_role("button",name="表格处理",exact=True).click()
    page.click("#close")
    page.get_by_role("button",name="合成验收",exact=True).click()
    expect(page.locator("#input")).to_have_value("仅界面测试，不执行模型")

    page.click('[data-view="models"]')
    expect(page.locator("#modelCatalog")).to_contain_text("OpenAI")
    expect(page.locator("#modelCatalog .catalog-fit")).to_have_count(5)
    expect(page.locator("#modelCatalog")).to_contain_text("建议空闲显存不是运行保证")
    expect(page.locator("#panel")).not_to_be_visible()
    expect(page.locator("#assetPane")).to_be_hidden()
    expect(page.locator("#compose")).to_be_hidden()
    page.click('[data-model-tab="assets"]')
    expect(page.locator("#assetPane")).to_be_visible()
    expect(page.locator("#chatModels")).to_be_hidden()
    page.click('[data-model-tab="runtime"]')
    expect(page.locator("#compose")).to_be_visible()
    expect(page.locator("#assetPane")).to_be_hidden()
    page.click('[data-model-tab="catalog"]')
    expect(page.locator("#modelCatalog")).to_contain_text("OpenAI")
    page.click('[data-view="studio"]')
    expect(page.locator("#input")).to_have_value("仅界面测试，不执行模型")
    for width in (810, 390, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.click("#menu")
    page.click('[data-view="models"]')
    expect(page.locator("#modelCatalog")).to_contain_text("OpenAI")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1280, "height": 900})
    page.click("#vaultLink")
    page.get_by_role("link", name="返回 AI 工作台", exact=True).click()
    expect(page.locator("#connection")).to_contain_text("本机已连接")
    assert len(page.context.pages) == 1
    page.click("#close")
    expect(page.locator("#heading")).to_have_text("成果库")
    page.reload()
    expect(page.locator("#welcome")).to_be_visible()
    expect(page.locator("#compose")).to_be_hidden()
    if page.locator("#customProject").get_attribute("open") is None:
        page.locator("#customProject > summary").click()
    page.fill("#title", "下载暂停场景")
    page.click("#create")
    expect(page.locator("#input")).to_be_visible()
    # Deliberately inject the hold only into the disposable browser snapshot;
    # no actual model installation, grant or execution is requested.
    def hold(route):
        if route.request.post_data_json.get("action") == "snapshot":
            response = route.fetch()
            data = response.json()
            data["install_hold"] = "model_install_pending"
            route.fulfill(response=response, json=data)
        else:
            route.continue_()
    page.route("**/api", hold)
    page.reload()
    expect(page.locator("#blocker")).to_be_visible()
    page.click("#startWork")
    expect(page.locator("#welcomeAttention")).to_contain_text("模型安装需要处理")
    page.get_by_role("button",name="前往下载与许可",exact=True).click()
    expect(page.locator("#modelCatalog")).to_contain_text("OpenAI")
    page.click('[data-view="studio"]')
    expect(page.locator("#blocker")).to_be_visible()
    expect(page.locator("#input")).to_be_visible()
    expect(page.locator("#submit")).to_be_disabled()
    page.get_by_role("button", name="核对模型安装", exact=True).click()
    expect(page.locator("#modelCatalog")).to_contain_text("OpenAI")
    page.unroute_all(behavior="wait")
    assert not errors, errors


def main():
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        with workspaces(Path(folder) / "private", observe_performance=False) as (server, url, _, _):
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                binary = os.getenv("STUDIO_CHROMIUM_EXECUTABLE")
                browser = pw.chromium.launch(**({"executable_path": binary} if binary else {}))
                try:
                    test(browser.new_page(viewport={"width":1280,"height":900}), url)
                finally:
                    browser.close()
            finally:
                server.shutdown()
                thread.join()
    print("UNIFIED_WORKSPACE_BROWSER_OK")


if __name__ == "__main__":
    main()
