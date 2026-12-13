"""Run with python -m tests_browser.studio_smoke."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright, expect
from init_instance import initialize
from cognitive_os.studio_server import Studio,server

with TemporaryDirectory() as tmp, sync_playwright() as p:
    app = Studio(initialize(Path(tmp)/'demo'))
    http,url = server(app)
    Thread(target=http.serve_forever,daemon=True).start()
    try:
        browser = p.chromium.launch()
        page = browser.new_page()
        errors = []
        page.on("pageerror",lambda e: errors.append(str(e)))
        page.set_default_timeout(5000)
        page.goto(url)
        page.wait_for_selector('#status:has-text("已连接")')
        page.fill('#title','项目 A')
        page.click('#create')
        page.wait_for_selector('#project option',state='attached')
        page.click('#submit')
        page.get_by_role("button",name="执行").click()
        page.get_by_text("预览并验收").click()
        expect(page.locator("#preview pre")).to_contain_text('"known_sum": 12')
        expect(page.locator("#preview pre")).to_contain_text('"missing": 1')
        for w in [375,768,1280]:
            page.set_viewport_size(dict(width=w,height=800))
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),w
        page.get_by_text('确认验收并保留').click()
        with page.expect_download() as download:
            page.get_by_text('下载成果').click()
        assert '"missing": 1' in download.value.path().read_text()
        page.on("dialog",lambda d:d.accept())
        page.click('#close')
        page.wait_for_selector('#status:has-text("已结项")')
        page.reload()
        page.get_by_text('下载成果').wait_for()
        assert not errors,errors
        print('PASS: Chromium project, report, preview, acceptance, download, closure, reload; 375/768/1280')
        browser.close()
    finally:
        http.shutdown()
        http.server_close()
