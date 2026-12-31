"""Real workbench and private performance API; synthetic power samples only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import time

from playwright.sync_api import sync_playwright, expect
from cognitive_os.ship import workspaces
from cognitive_os.performance import Performance


def main():
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        with workspaces(Path(folder)/'private',observe_performance=False) as (server,url,_,_):
            end=int(time()); clock=[end-50]; power=[100]
            def probe():
                return {'status':'ok','devices':[{'index':0,'name':'GPU-TEST','power_w':power[0]}]}
            meter=Performance(Path(folder)/'perf-fixture.sqlite3',probe=probe,clock=lambda:clock[0])
            for offset,w in [(0,100),(10,300),(20,300),(50,200)]:
                clock[0]=end-50+offset;power[0]=w;meter.collect_once()
            server.remote_access.app.performance=meter
            thread=Thread(target=server.serve_forever);thread.start()
            try:
                binary=os.getenv('STUDIO_CHROMIUM_EXECUTABLE')
                browser=pw.chromium.launch(**({'executable_path':binary} if binary else {}))
                try:
                    page=browser.new_page(viewport={'width':1280,'height':900})
                    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                    page.goto(url)
                    expect(page.locator('#connection')).to_contain_text('本机已连接')
                    page.locator('#performanceLink').click()
                    # The actual link opens the same authenticated session or a new tab.
                    if len(page.context.pages)>1:page=page.context.pages[-1]
                    card=page.locator('#performanceEnergy')
                    expect(card).to_contain_text('1.39 Wh')
                    expect(card.locator('strong')).to_be_visible()
                    assert card.locator('strong').evaluate('(e)=>e.getBoundingClientRect().height>10')
                    assert page.locator('#performanceCurrent strong').evaluate_all('(rows)=>rows.every(e=>e.getBoundingClientRect().height>10)')
                    expect(card).to_contain_text('20 秒')
                    expect(card).to_contain_text('0.6%')
                    expect(card).to_contain_text('估算')
                    expect(card).to_contain_text('未观测部分未计入')
                    for width in (320,390,810,1280):
                        page.set_viewport_size({'width':width,'height':900})
                        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(width,page.evaluate('[innerWidth,document.documentElement.scrollWidth,document.body.scrollWidth]'),page.evaluate('Array.from(document.querySelectorAll("*")).filter(e=>e.getBoundingClientRect().right>innerWidth || e.scrollWidth>e.clientWidth+1).map(e=>[e.tagName,e.id,e.className,e.getBoundingClientRect().right,e.scrollWidth,e.clientWidth]).slice(0,15)'))
                    page.select_option('#performanceRange','86400')
                    expect(card).to_contain_text('<0.1%')
                    expect(card).to_contain_text('1.39 Wh')
                    if os.getenv('PERFORMANCE_SCREENSHOT_DIR'):
                        out=Path(os.environ['PERFORMANCE_SCREENSHOT_DIR']);out.mkdir(parents=True,exist_ok=True)
                        page.evaluate('document.fonts.ready')
                        page.screenshot(path=str(out/'desktop.png'),full_page=True)
                        page.set_viewport_size({'width':390,'height':900})
                        page.screenshot(path=str(out/'mobile.png'),full_page=True)
                    assert not errors,errors
                finally:browser.close()
            finally:server.shutdown();thread.join()
    print('PERFORMANCE_ENERGY_BROWSER_OK')


if __name__=='__main__':main()
