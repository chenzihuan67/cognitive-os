"""Actual local session refusal, and recoverable connection loss in browser.

No token recovery, process control, model download, inference or real owner data.
"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from cognitive_os.ship import workspaces


def check(page,url):
    # Direct old address without a session is actually rejected by the server.
    page.goto(url.split('#',1)[0])
    expect(page.locator('#connectionHelp')).to_be_visible()
    expect(page.locator('#connection')).to_have_text('会话已失效')
    expect(page.locator('#connectionHelpText')).to_contain_text('不需要重新安装软件')
    page.click('#connectionRetry')
    expect(page.locator('#connection')).to_have_text('会话已失效')
    expect(page.locator('#submit')).to_be_disabled()
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    page.set_viewport_size({'width':1280,'height':900})
    # Only the trusted launcher URL establishes a valid local session.
    page.goto(url)
    expect(page.locator('#connection')).to_contain_text('本机已连接')
    expect(page.locator('#connectionHelp')).to_be_hidden()
    page.get_by_role('button',name='开始对话 提问、写作、翻译').click()
    page.fill('#input','草稿不应因断线丢失')
    page.evaluate('''() => {
        const original=window.fetch;window.snapshotOffline=true;window.mutations=[];
        window.fetch=(url,options)=>{
          const body=JSON.parse(options.body);
          if(['project','submit','run','close'].includes(body.action))window.mutations.push(body.action);
          if(window.snapshotOffline&&body.action==='snapshot')return Promise.reject(Error('offline fixture'));
          return original(url,options);
        };
    }''')
    page.click('[data-view="tasks"]')
    page.click('#overviewRefresh')
    expect(page.locator('#connectionHelpTitle')).to_have_text('暂时无法连接本机工作台')
    expect(page.locator('#connection')).to_have_text('连接中断')
    page.click('#startWork')
    expect(page.locator('[data-start-kind="text"]')).to_be_disabled()
    page.evaluate('window.snapshotOffline=false')
    page.click('#connectionRetry')
    expect(page.locator('#connection')).to_contain_text('本机已连接')
    expect(page.locator('#connectionHelp')).to_be_hidden()
    page.click('#cancelCreate')
    expect(page.locator('#input')).to_have_value('草稿不应因断线丢失')
    assert page.evaluate('window.mutations')==[]


def main():
    with TemporaryDirectory() as folder,sync_playwright() as pw:
        with workspaces(Path(folder)/'private',observe_performance=False) as (server,url,_,_):
            thread=Thread(target=server.serve_forever);thread.start()
            try:
                binary=os.getenv('STUDIO_CHROMIUM_EXECUTABLE')
                browser=pw.chromium.launch(**({'executable_path':binary} if binary else {}))
                try:check(browser.new_page(viewport={'width':1280,'height':900}),url)
                finally:browser.close()
            finally:server.shutdown();thread.join()
    print('CONNECTION_RECOVERY_BROWSER_OK')


if __name__=='__main__':main()
