from playwright.sync_api import sync_playwright
from pathlib import Path
checks=[]
with sync_playwright() as pw:
    b=pw.chromium.launch(executable_path='/usr/bin/chromium',args=['--no-sandbox'])
    for w,h in [(1440,900),(768,1024),(390,844)]:
        page=b.new_page(viewport={'width':w,'height':h})
        errors=[]; page.on('pageerror',lambda err:errors.append(str(err)))
        page.set_content(Path(__file__).with_name('workbench.html').read_text(encoding='utf-8'))
        for section in ['home','library','projects','tasks','resources','experience','settings']:
            page.locator(f'nav button[data-page="{section}"]').click()
            assert page.locator('#'+section).is_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        checks.append(f'{w}x{h}: 7 pages navigation and viewport width PASS')
        page.locator('[data-page="resources"]').click()
        page.locator('#discover').click(); assert page.locator('#enable').is_disabled()
        page.locator('#probe').click(); page.locator('#enable').click()
        page.locator('#change').click(); assert page.locator('#enable').is_disabled()
        assert '旧授权' in page.locator('#resource').inner_text()
        page.locator('[data-page="home"]').click()
        page.locator('#goal').fill('新任务');page.locator('#submit').click()
        assert '单任务演示' in page.locator('#notice').inner_text()
        page.locator('[data-page="tasks"]').click()
        assert page.locator('#task-id').inner_text()=='T-1'
        page.locator('#cancel').click()
        page.locator('[data-page="home"]').click()
        page.locator('#goal').fill('');page.locator('#submit').click()
        assert '请输入' in page.locator('#notice').inner_text()
        page.locator('#goal').fill('合成测试任务');page.locator('#mode').select_option(label='指定：样例文本模型')
        page.locator('#submit').click()
        assert page.locator('#control').inner_text()=='草案'
        assert page.locator('#task-id').inner_text()=='T-2'
        assert '指定' in page.locator('#task-mode').inner_text()
        page.locator('#approve').click();page.locator('#simulate').click()
        page.locator('#finish').click();assert page.locator('#delivery').inner_text()=='未验收'
        page.locator('#verify').click();assert '未外发' in page.locator('#delivery').inner_text()
        page.locator('[data-page="library"]').click();page.locator('#asset-task').click()
        page.locator('#approve').click();page.locator('#simulate').click();page.locator('#cancel').click()
        assert page.locator('#control').inner_text()=='取消请求中'
        page.locator('#reconcile').click(); assert page.locator('#control').inner_text()=='已取消'
        assert not errors,errors
        checks.append(f'{w}x{h}: discovery/probe/approval/change, draft/verify/cancel, no JS errors PASS')
        page.close()
    b.close()
print('\n'.join(checks))
